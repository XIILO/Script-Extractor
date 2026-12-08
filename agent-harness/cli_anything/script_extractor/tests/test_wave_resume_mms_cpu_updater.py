# -*- coding: utf-8 -*-
import hashlib
import io
import json
import math
import os
import sys
import threading
import time
import zipfile
from pathlib import Path
from unittest.mock import patch

import av
import numpy as np
import pytest
from PySide6.QtWidgets import QApplication

REPO_ROOT = Path(__file__).resolve().parents[4]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def _ensure_qapp():
    return QApplication.instance() or QApplication([])


def _make_sample_mp4(mp4_path: Path, frames: int = 40) -> str:
    with av.open(str(mp4_path), "w", format="mp4") as ct:
        aus = ct.add_stream("pcm_s16be", rate=48000)
        aus.layout = "stereo"
        for idx in range(frames):
            amp = 4000.0 + (idx % 10) * 800.0
            t = np.linspace(0.0, 0.02, 960, endpoint=False)
            sig = (np.sin(2.0 * math.pi * 440.0 * t) * amp).astype(np.int16)
            stereo = np.column_stack([sig, sig]).reshape(1, -1)
            af = av.AudioFrame.from_ndarray(stereo, format="s16", layout="stereo")
            af.sample_rate = 48000
            for pkt in aus.encode(af):
                ct.mux(pkt)
        for pkt in aus.encode():
            ct.mux(pkt)
    return str(mp4_path)


def test_waveform_progressive_pauses_and_resumes_identically(tmp_path):
    from src.audio import media_io

    p1 = _make_sample_mp4(tmp_path / "base.mp4", frames=60)
    p2 = _make_sample_mp4(tmp_path / "paused.mp4", frames=60)

    expected = media_io.extract_waveform_peaks_progressive(p1, num_peaks=80)
    assert expected is not None and len(expected) == 80

    pause_flag = {"on": True}
    pause_hits = {"n": 0}

    def _is_paused():
        if pause_flag["on"]:
            pause_hits["n"] += 1
            if pause_hits["n"] >= 3:
                pause_flag["on"] = False
                return False
            return True
        return False

    resumed = media_io.extract_waveform_peaks_progressive(p2, num_peaks=80, is_paused=_is_paused)
    assert pause_hits["n"] >= 3
    assert resumed is not None
    np.testing.assert_allclose(resumed, expected, atol=1e-3)


_TEST_BAR_HOLDER = []


def test_audio_station_clip_move_keeps_inflight_waveform_job(tmp_path):
    _ensure_qapp()
    from src.core.sequence import media_key
    from src.ui.components.audio_station_bar import AudioStationBar

    clip_path = _make_sample_mp4(tmp_path / "move_clip.mp4", frames=20)
    with patch("src.ui.components.audio_station_bar.AudioEngine") as mock_eng_cls:
        mock_eng = mock_eng_cls.return_value
        mock_eng.load.return_value = True
        mock_eng.get_position_ms.return_value = 0
        bar = AudioStationBar()
        _TEST_BAR_HOLDER.append(bar)
        try:
            seq = bar.timeline_canvas.sequence
            segs = AudioStationBar._build_clip_segments([clip_path])
            mk = media_key(clip_path)
            dur_ms = segs[0]["media_dur_ms"]
            n_peaks = max(400, min(24_000, dur_ms // 15))

            # Giả lập sóng âm đang nạp dở (inflight): kéo/dời clip sang start_ms mới không được đổi _wave_gen hay nhân đôi job
            bar._inflight_peaks.add((mk, n_peaks))
            wgen_before = bar._wave_gen
            seq.set_media_clips(segs)
            with patch.object(bar._bg_pool, "start") as mock_start:
                bar.rebuild_playback()
                assert bar._wave_gen == wgen_before
                assert mock_start.call_count == 0  # Không spawn lại _PeaksWorker từ 0%

                # Dời clip sang mốc 5.0s trên timeline
                seq.all_clips()[0]["start_ms"] = 5000
                seq.all_clips()[0]["end_ms"] = 5000 + dur_ms
                bar.rebuild_playback()
                assert bar._wave_gen == wgen_before
                assert (mk, n_peaks) in bar._inflight_peaks
                assert mock_start.call_count == 0
        finally:
            bar.close_station()
            bar._bg_pool.waitForDone(1000)


def test_mms_ctc_aligner_forces_pure_cpu_and_float32_log_softmax(tmp_path):
    from src.engines.ctc_aligner import CTCForcedAligner

    # 1. _log_softmax phải giữ nguyên float32 (không bị ép lên float64)
    logits = np.random.randn(50, 32).astype(np.float32)
    lp = CTCForcedAligner._log_softmax(logits)
    assert lp.dtype == np.float32

    # 2. _get_or_load phải gọi create_ort_session với prefer_gpu=False
    model_dir = tmp_path / "mms_fa"
    model_dir.mkdir()
    (model_dir / "model_uint8.onnx").write_bytes(b"fake_onnx")
    (model_dir / "vocab.json").write_text(json.dumps({"<blank>": 0, "a": 1}), encoding="utf-8")

    captured = {}

    class _FakeInput:
        name = "input_values"

    class _FakeSess:
        def get_inputs(self):
            return [_FakeInput()]

    def _fake_create_ort(model_path, sess_options=None, prefer_gpu=True, tag="ORT"):
        captured["prefer_gpu"] = prefer_gpu
        captured["opts"] = sess_options
        return _FakeSess(), "CPUExecutionProvider"

    class _FakeSessOpts:
        def __init__(self):
            self.intra_op_num_threads = 0
            self.inter_op_num_threads = 0
            self.execution_mode = None
            self.enable_cpu_mem_arena = False
            self.enable_mem_pattern = False
            self.graph_optimization_level = None
            self.entries = {}

        def add_session_config_entry(self, k, v):
            self.entries[k] = v

    class _FakeOrt:
        SessionOptions = _FakeSessOpts

        class ExecutionMode:
            ORT_SEQUENTIAL = "ORT_SEQUENTIAL"

        class GraphOptimizationLevel:
            ORT_ENABLE_ALL = "ORT_ENABLE_ALL"

    CTCForcedAligner._session_cache.clear()
    with patch.dict(sys.modules, {"onnxruntime": _FakeOrt}), \
         patch("src.engines.ort_providers.create_ort_session", _fake_create_ort):
        aligner = CTCForcedAligner(str(model_dir), cpu_threads=4)
    assert captured["prefer_gpu"] is False
    assert captured["opts"].intra_op_num_threads == 4
    assert captured["opts"].inter_op_num_threads == 1
    assert captured["opts"].execution_mode == "ORT_SEQUENTIAL"
    assert captured["opts"].enable_cpu_mem_arena is True
    assert captured["opts"].enable_mem_pattern is True
    assert aligner._input_name == "input_values"


def test_premiere_bridge_and_settings_removed(tmp_path):
    from src.core.system_settings import SystemSettings, SystemSettingsManager
    from src.ui.components.system_settings_dialog import SETTINGS_PAGES

    assert not (REPO_ROOT / "src" / "services" / "api_server.py").exists()
    page_titles = [title for _icon, title in SETTINGS_PAGES]
    assert "Premiere" not in page_titles
    assert not hasattr(SystemSettings(), "enable_api_server")
    assert not hasattr(SystemSettings(), "api_server_port")

    # Cấu hình cũ còn lưu enable_api_server vẫn nạp êm không lỗi
    cfg_file = tmp_path / "system_settings.json"
    cfg_file.write_text(
        json.dumps({"enable_api_server": True, "api_server_port": 8765, "max_history_steps": 42}),
        encoding="utf-8",
    )
    mgr = SystemSettingsManager()
    orig_path, orig_settings = mgr.config_path, mgr.settings
    try:
        mgr.config_path = str(cfg_file)
        mgr.settings = SystemSettings()
        mgr.load()
        assert mgr.settings.max_history_steps == 42
    finally:
        mgr.config_path = orig_path
        mgr.settings = orig_settings


def test_updater_per_file_hash_full_ast_resume_and_3way_swap(tmp_path, monkeypatch):
    from src.services import updater_service as us

    # 1. Kiểm chứng từ chối tệp .py bất kỳ bị lỗi cú pháp (không chỉ main_window/version)
    bad_syntax_zip = tmp_path / "bad_syntax.zip"
    with zipfile.ZipFile(bad_syntax_zip, "w") as zf:
        zf.writestr("src/core/version.py", 'APP_VERSION = "2.1.80"\n')
        zf.writestr("src/services/broken_mod.py", "def broken(:\n    pass\n")
    with pytest.raises(ValueError, match="broken_mod.py"):
        us.stage_patch_from_zip(str(bad_syntax_zip), str(tmp_path / "b1"))

    # 2. Kiểm chứng từ chối khi SHA-256 từng tệp trong patch_meta.json không khớp
    bad_hash_zip = tmp_path / "bad_hash.zip"
    ver_src = 'APP_VERSION = "2.1.80"\n'
    with zipfile.ZipFile(bad_hash_zip, "w") as zf:
        zf.writestr("src/core/version.py", ver_src)
        zf.writestr(
            "patch_meta.json",
            json.dumps({
                "version": "2.1.80",
                "min_runtime_abi": 1,
                "file_hashes": {"src/core/version.py": "0" * 64},
            }),
        )
    with pytest.raises(ValueError, match="SHA-256"):
        us.stage_patch_from_zip(str(bad_hash_zip), str(tmp_path / "b2"))

    # 3. Kiểm chứng HTTP Range resume khi rớt mạng giữa chừng + bắt buộc có patch_sha256
    valid_zip = tmp_path / "valid_patch.zip"
    real_ver_hash = hashlib.sha256(ver_src.encode("utf-8")).hexdigest()
    with zipfile.ZipFile(valid_zip, "w") as zf:
        zf.writestr("src/core/version.py", ver_src)
        zf.writestr(
            "patch_meta.json",
            json.dumps({
                "version": "2.1.80",
                "min_runtime_abi": 1,
                "changelog": "Bản vá an toàn",
                "file_hashes": {"src/core/version.py": real_ver_hash},
            }),
        )
    zip_bytes = valid_zip.read_bytes()
    zip_sha = hashlib.sha256(zip_bytes).hexdigest()

    meta_preview = us.inspect_patch_zip(str(valid_zip))
    assert meta_preview["version"] == "2.1.80"
    assert meta_preview["changelog"] == "Bản vá an toàn"

    # Từ chối HTTP patch không có SHA-256
    unsigned_info = us.UpdateInfo(
        version="2.1.80", min_runtime_abi=1, published_at="", changelog="",
        patch_url="https://example.com/patch.zip", patch_sha256="", patch_size_bytes=len(zip_bytes),
        is_newer=True, requires_full_reinstall=False,
    )
    with pytest.raises(ValueError, match="SHA-256"):
        us.stage_patch_from_url(unsigned_info, str(tmp_path / "b_unsigned"))

    # Giả lập rớt mạng sau nửa đầu -> lần 2 gửi Range và nhận 206 Partial Content
    half = len(zip_bytes) // 2
    calls = []

    class _FakeResp:
        def __init__(self, payload: bytes, status: int, total_cl: int, drop_after: bool = False):
            self._buf = io.BytesIO(payload)
            self.status = status
            self.headers = {"Content-Length": str(total_cl)}
            self._drop = drop_after
            self._read_once = False

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self, n: int = -1) -> bytes:
            if self._drop and self._read_once:
                raise OSError("Simulated mid-stream disconnect")
            self._read_once = True
            return self._buf.read(n)

    def _fake_urlopen(req, timeout=60, retries=3, cancel_event=None):
        rng = req.get_header("Range")
        calls.append(rng)
        if rng is None:
            return _FakeResp(zip_bytes[:half], 200, len(zip_bytes), drop_after=True)
        assert rng == f"bytes={half}-"
        return _FakeResp(zip_bytes[half:], 206, len(zip_bytes) - half, drop_after=False)

    monkeypatch.setattr(us, "_urlopen_with_retry", _fake_urlopen)
    monkeypatch.setattr(time, "sleep", lambda _s: None)

    signed_info = us.UpdateInfo(
        version="2.1.80", min_runtime_abi=1, published_at="", changelog="",
        patch_url="https://example.com/patch.zip", patch_sha256=zip_sha, patch_size_bytes=len(zip_bytes),
        is_newer=True, requires_full_reinstall=False,
    )
    base_target_dir = tmp_path / "b_resume"
    app_new, staged_v = us.stage_patch_from_url(signed_info, str(base_target_dir))
    assert staged_v == "2.1.80"
    assert calls == [None, f"bytes={half}-"]

    # 4. Kiểm chứng script hoán đổi 3 bước & rollback backup version
    swap_ps1 = us.launch_swap_and_restart(str(base_target_dir), exe_path="C:\\App\\SE.exe", pid=9999, spawn=False)
    ps_text = Path(swap_ps1).read_text(encoding="utf-8-sig")
    assert "app_bak_prev" in ps_text
    assert "--after-update" in ps_text

    bak_src = base_target_dir / "app_bak" / "src" / "core"
    bak_src.mkdir(parents=True)
    (bak_src / "version.py").write_text('APP_VERSION: str = "2.1.70"\n', encoding="utf-8")
    assert us.get_rollback_backup_version(str(base_target_dir)) == "2.1.70"
    rb_ps1 = us.launch_rollback_and_restart(str(base_target_dir), exe_path="C:\\App\\SE.exe", pid=9999, spawn=False)
    assert "--after-rollback" in Path(rb_ps1).read_text(encoding="utf-8-sig")
