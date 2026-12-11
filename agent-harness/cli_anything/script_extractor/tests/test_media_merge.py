# -*- coding: utf-8 -*-
"""Xuất GỘP nhiều clip video + nhiều file âm thanh trong vùng In/Out thành một tệp (src/services/media_merge)."""
import os
import wave

import numpy as np
import pytest

av = pytest.importorskip("av")

from src.audio import media_io  # noqa: E402
from src.services import media_merge, timeline_mapping  # noqa: E402

SR = 48000


def _tone(freq: float, sec: float, sr: int = SR) -> np.ndarray:
    t = np.arange(int(sec * sr)) / sr
    return (0.4 * np.sin(2 * np.pi * freq * t)).astype(np.float32)


def _make_video(path, sec, w, h, fps, rgb, freq):
    """MP4 H.264 + AAC: hình một màu, tiếng một tần số."""
    with av.open(path, "w") as ct:
        vs = ct.add_stream("libx264", rate=fps)
        vs.width, vs.height, vs.pix_fmt = w, h, "yuv420p"
        a_st = ct.add_stream("aac", rate=SR)
        a_st.layout = "mono"
        img = np.zeros((h, w, 3), dtype=np.uint8)
        img[:] = rgb
        for i in range(int(sec * fps)):
            f = av.VideoFrame.from_ndarray(img, format="rgb24")
            f.pts = i
            f.time_base = av.time_base * 0 + __import__("fractions").Fraction(1, fps)
            for p in vs.encode(f):
                ct.mux(p)
        tone = _tone(freq, sec)
        for a in range(0, len(tone), 1024):
            blk = tone[a:a + 1024]
            fr = av.AudioFrame.from_ndarray(blk.reshape(1, -1), format="fltp", layout="mono")
            fr.sample_rate = SR
            fr.pts = a
            for p in a_st.encode(fr):
                ct.mux(p)
        for p in vs.encode(None):
            ct.mux(p)
        for p in a_st.encode(None):
            ct.mux(p)
    return str(path)


def _make_wav(path, sec, freq):
    pcm = (_tone(freq, sec) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())
    return str(path)


def _clip(path, start, dur, has_video, speed=1.0, in_ms=0):
    return {"path": path, "name": path.replace("\\", "/").rsplit("/", 1)[-1], "start_ms": start,
            "end_ms": start + int(dur / speed), "in_ms": in_ms, "speed": speed, "has_video": has_video,
            "src_dur_ms": dur, "media_dur_ms": dur}


def _jobs(clips, mode, in_ms, out_ms):
    jobs, _skipped, _speed = timeline_mapping.media_export_jobs(
        clips, mode, in_ms, out_ms, media_io.resolve_media_path, media_io.probe_media_streams)
    return jobs


def _decode_audio(path) -> np.ndarray:
    """Mono float32 @48k của tệp kết quả."""
    out = []
    with av.open(path) as ct:
        st = next(s for s in ct.streams if s.type == "audio")
        res = av.AudioResampler(format="fltp", layout="mono", rate=SR)
        for fr in ct.decode(st):
            for rf in res.resample(fr):
                out.append(rf.to_ndarray()[0])
    return np.concatenate(out)


def _peak_hz(sig: np.ndarray, t0: float, t1: float) -> float:
    seg = sig[int(t0 * SR):int(t1 * SR)]
    spec = np.abs(np.fft.rfft(seg * np.hanning(len(seg))))
    return float(np.argmax(spec) * SR / len(seg))


def _rms(sig, t0, t1) -> float:
    seg = sig[int(t0 * SR):int(t1 * SR)]
    return float(np.sqrt(np.mean(seg ** 2))) if len(seg) else 0.0


def _frame_rgb(path, at_s):
    with av.open(path) as ct:
        st = next(s for s in ct.streams if s.type == "video")
        ct.seek(int(at_s / st.time_base), stream=st, backward=True)
        for fr in ct.decode(st):
            if fr.time >= at_s - 1e-3:
                return fr.to_ndarray(format="rgb24").reshape(-1, 3).mean(axis=0)
    return None


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    d = tmp_path_factory.mktemp("merge_media")
    return {
        "v1": _make_video(str(d / "v1.mp4"), 3, 64, 48, 10, (230, 20, 20), 440),    # đỏ, 440Hz
        "v2": _make_video(str(d / "v2.mp4"), 3, 96, 64, 15, (20, 20, 230), 880),    # xanh dương, khác cỡ/fps, 880Hz
        "a1": _make_wav(d / "a1.wav", 2, 220),                                      # chỉ có tiếng, 220Hz
        "dir": d,
    }


def _timeline(media):
    # V1/A1: v1 [0,3000)   gap 1s   v2 [4000,7000);  A2: a1 [1000,3000) chồng lên v1
    return [_clip(media["v1"], 0, 3000, True), _clip(media["v2"], 4000, 3000, True), _clip(media["a1"], 1000, 2000, False)]


def test_merge_video_and_audio_across_clips(media):
    clips = _timeline(media)
    jobs = _jobs(clips, "media_copy", 500, 6500)
    assert len(jobs) == 3
    dst = str(media["dir"] / "merged.mp4")
    ok, res, info = media_merge.export_merged(jobs, "media_copy", dst, 500, 6500)
    assert ok, res
    assert info["t0"] == 500 and info["duration_ms"] == 6000

    with av.open(dst) as ct:
        assert abs(float(ct.duration) / av.time_base - 6.0) < 0.25
        assert any(s.type == "video" for s in ct.streams) and any(s.type == "audio" for s in ct.streams)

    # Hình: giờ tệp 1.0s = timeline 1.5s (v1, đỏ); 3.2s = timeline 3.7s (khe trống, đen); 4.5s = timeline 5.0s (v2, xanh)
    r, g, b = _frame_rgb(dst, 1.0)
    assert r > 150 and b < 80
    assert max(_frame_rgb(dst, 3.2)) < 40
    r, g, b = _frame_rgb(dst, 4.5)
    assert b > 150 and r < 80

    # Tiếng: tệp 0.1-0.4s = timeline 0.6-0.9s chỉ có v1 (440); khe 3.1-3.4s im lặng; 4.2-5.5s chỉ có v2 (880)
    sig = _decode_audio(dst)
    assert _peak_hz(sig, 0.1, 0.4) == pytest.approx(440, abs=15)
    assert _rms(sig, 3.1, 3.4) < 0.02
    assert _peak_hz(sig, 4.2, 5.5) == pytest.approx(880, abs=15)
    # Tệp 1.0-1.8s = timeline 1.5-2.3s: v1 (440) CỘNG a1 (220) -> cả hai tần số cùng có mặt
    seg = sig[int(1.0 * SR):int(1.8 * SR)]
    spec = np.abs(np.fft.rfft(seg * np.hanning(len(seg))))
    freqs = np.fft.rfftfreq(len(seg), 1 / SR)
    floor = float(np.median(spec)) * 20
    assert spec[np.argmin(abs(freqs - 440))] > floor and spec[np.argmin(abs(freqs - 220))] > floor


def test_merge_audio_only_wav_and_mp3(media):
    jobs = _jobs(_timeline(media), "audio_wav", 500, 6500)
    wav = str(media["dir"] / "merged.wav")
    ok, res, info = media_merge.export_merged(jobs, "audio_wav", wav, 500, 6500)
    assert ok, res
    with wave.open(wav) as w:
        assert w.getframerate() == SR and w.getnchannels() == 2
        assert abs(w.getnframes() / SR - 6.0) < 0.02
    mp3 = str(media["dir"] / "merged.mp3")
    ok, res, _ = media_merge.export_merged(jobs, "audio_mp3", mp3, 500, 6500)
    assert ok, res
    assert abs(len(_decode_audio(mp3)) / SR - 6.0) < 0.2


def test_merge_video_only_has_no_audio_and_layers_top_wins(media):
    # v2 đè lên v1 ở vùng chồng; layer_of: v2 lớp 2, v1 lớp 1
    clips = [_clip(media["v1"], 0, 3000, True), _clip(media["v2"], 1000, 3000, True)]
    jobs = _jobs(clips, "video_only", None, None)
    dst = str(media["dir"] / "layers.mp4")
    layer = lambda j: 2 if j["path"] == media["v2"] else 1  # noqa: E731
    ok, res, info = media_merge.export_merged(jobs, "video_only", dst, None, None, layer_of=layer)
    assert ok, res
    assert info["t0"] == 0 and info["t1"] == 4000
    with av.open(dst) as ct:
        assert not any(s.type == "audio" for s in ct.streams)
    assert _frame_rgb(dst, 0.5)[0] > 150            # trước 1s: chỉ v1 (đỏ)
    r, g, b = _frame_rgb(dst, 2.0)                  # vùng chồng: v2 (xanh) nằm trên
    assert b > 150 and r < 80


def test_merge_respects_muted_and_hidden(media):
    jobs = _jobs(_timeline(media), "media_copy", 0, 7000)
    dst = str(media["dir"] / "muted.mp4")
    # a1 và v1 bị tắt tiếng; v2 bị ẩn hình
    ok, res, _ = media_merge.export_merged(
        jobs, "media_copy", dst, 0, 7000,
        audible=lambda j: j["path"] == media["v2"],
        layer_of=lambda j: None if j["path"] == media["v2"] else 1)
    assert ok, res
    sig = _decode_audio(dst)
    assert _rms(sig, 0.2, 2.8) < 0.02               # v1 + a1 đã tắt tiếng
    assert _peak_hz(sig, 4.2, 6.5) == pytest.approx(880, abs=15)
    assert max(_frame_rgb(dst, 5.0)) < 40            # v2 ẩn -> màn đen


def test_merge_speed_change_matches_timeline_length(media):
    # a1 (2s) chạy 2x -> chiếm 1s trên timeline
    clips = [_clip(media["a1"], 0, 2000, False, speed=2.0)]
    jobs = _jobs(clips, "audio_wav", None, None)
    wav = str(media["dir"] / "speed.wav")
    ok, res, info = media_merge.export_merged(jobs, "audio_wav", wav)
    assert ok, res
    assert info["duration_ms"] == 1000
    with wave.open(wav) as w:
        assert abs(w.getnframes() / SR - 1.0) < 0.02


def test_merge_refuses_overwriting_source_and_empty(media):
    jobs = _jobs(_timeline(media), "audio_wav", None, None)
    ok, msg, _ = media_merge.export_merged(jobs, "audio_wav", media["a1"])
    assert not ok and "ghi đè" in msg
    ok, msg, _ = media_merge.export_merged([], "audio_wav", str(media["dir"] / "x.wav"))
    assert not ok


# ---------------------------------------------------------------------------
# Tích hợp GUI: Timeline > Xuất với vùng In/Out chạm nhiều clip -> hỏi Gộp/Tách, xuất 1 tệp
# ---------------------------------------------------------------------------
def _gui_window(monkeypatch, media, answer):
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QFileDialog
    from src.ui import background
    from src.ui.main_window import AppWindow

    app = QApplication.instance() or QApplication([])
    win = AppWindow()
    seq = win.media_studio.timeline_sequence
    v1, v2 = _clip(media["v1"], 0, 3000, True), _clip(media["v2"], 4000, 3000, True)
    seq.set_media_clips([v1, v2])
    a2 = seq.add_track("audio")
    a2.clips = [_clip(media["a1"], 1000, 2000, False)]
    asked = []
    # win.close() khi timeline có clip sẽ bật hộp thoại "Lưu dự án trước khi thoát?" (modal) và treo test chờ người bấm
    monkeypatch.setattr(win, "_confirm_leave_project", lambda exiting=False: True)
    monkeypatch.setattr(win, "_ask_merge_export", lambda n: asked.append(n) or answer)
    monkeypatch.setattr(background, "run_in_background",
                        lambda fn, ok, bad: ok(fn()))   # chạy đồng bộ cho test
    return app, win, asked, QFileDialog


def test_gui_export_region_with_many_clips_merges_into_one_file(monkeypatch, media):
    app, win, asked, QFileDialog = _gui_window(monkeypatch, media, True)
    dst = str(media["dir"] / "gui_merged.mp4")
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: (dst, "")))
    try:
        win._export_timeline_media("media_copy", 500, 6500, None)
        assert asked == [3]                       # v1, v2 và a1 đều chạm vùng
        with av.open(dst) as ct:
            assert abs(float(ct.duration) / av.time_base - 6.0) < 0.25
        assert _frame_rgb(dst, 1.0)[0] > 150      # có hình v1
        assert _peak_hz(_decode_audio(dst), 4.2, 5.5) == pytest.approx(880, abs=15)
        assert win._media_export_busy is False
    finally:
        win.close()


def test_gui_export_audio_many_clips_one_wav(monkeypatch, media):
    app, win, asked, QFileDialog = _gui_window(monkeypatch, media, True)
    dst = str(media["dir"] / "gui_merged.wav")
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: (dst, "")))
    try:
        win._export_timeline_media("audio_wav", 0, 7000, None)
        with wave.open(dst) as w:
            assert abs(w.getnframes() / SR - 7.0) < 0.02
    finally:
        win.close()


def test_gui_split_choice_still_exports_one_file_per_clip(monkeypatch, media):
    app, win, asked, QFileDialog = _gui_window(monkeypatch, media, False)
    out_dir = media["dir"] / "split_out"
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", staticmethod(lambda *a, **k: str(out_dir)))
    try:
        win._export_timeline_media("audio_wav", 0, 7000, None)
        files = sorted(p.name for p in out_dir.iterdir())
        assert len(files) == 3 and all(f.endswith(".wav") for f in files)
    finally:
        win.close()


def test_gui_cancel_choice_exports_nothing(monkeypatch, media):
    app, win, asked, QFileDialog = _gui_window(monkeypatch, media, None)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: pytest.fail("không được mở hộp lưu")))
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", staticmethod(lambda *a, **k: pytest.fail("không được mở hộp chọn thư mục")))
    try:
        win._export_timeline_media("media_copy", 0, 7000, None)
        assert win._media_export_busy is False
    finally:
        win.close()


# ---------------------------------------------------------------------------
# Đường NHANH: clip xếp khít, cùng thông số -> nối gói tin (không dựng lại, đúng từng bit)
# ---------------------------------------------------------------------------
@pytest.fixture(scope="module")
def same_spec(tmp_path_factory):
    d = tmp_path_factory.mktemp("merge_copy")
    return {
        "p1": _make_video(str(d / "p1.mp4"), 3, 64, 48, 10, (230, 20, 20), 440),   # đỏ
        "p2": _make_video(str(d / "p2.mp4"), 3, 64, 48, 10, (20, 230, 20), 880),   # xanh lá, cùng thông số
        "dir": d,
    }


def _packets_equal(src_paths, dst) -> int:
    """Tổng số gói tin video của các nguồn == của tệp gộp (chứng tỏ không mã hoá lại)."""
    def count(path):
        with av.open(path) as ct:
            st = next(s for s in ct.streams if s.type == "video")
            return sum(1 for p in ct.demux(st) if p.dts is not None)
    return count(dst) - sum(count(p) for p in src_paths)


def test_fast_copy_concat_when_clips_are_packed(same_spec):
    clips = [_clip(same_spec["p1"], 0, 3000, True), _clip(same_spec["p2"], 3000, 3000, True)]
    jobs = _jobs(clips, "media_copy", None, None)
    dst = str(same_spec["dir"] / "fast.mp4")
    import time
    t = time.time()
    ok, res, info = media_merge.export_merged(jobs, "media_copy", dst)
    assert ok, res
    assert info["method"] == "copy"
    assert time.time() - t < 3.0
    assert _packets_equal([same_spec["p1"], same_spec["p2"]], dst) == 0   # không thêm/bớt/mã hoá lại
    with av.open(dst) as ct:
        assert abs(float(ct.duration) / av.time_base - 6.0) < 0.3
    assert _frame_rgb(dst, 1.5)[0] > 150 and _frame_rgb(dst, 4.5)[1] > 150   # clip 1 đỏ, clip 2 xanh lá
    sig = _decode_audio(dst)
    assert _peak_hz(sig, 0.5, 2.5) == pytest.approx(440, abs=15)
    assert _peak_hz(sig, 3.5, 5.5) == pytest.approx(880, abs=15)
    # Chỗ nối: hình/tiếng không trôi lệch (độ dài tiếng ≈ độ dài hình)
    assert abs(len(sig) / SR - 6.0) < 0.3


def test_fast_copy_video_only_has_no_audio_stream(same_spec):
    clips = [_clip(same_spec["p1"], 0, 3000, True), _clip(same_spec["p2"], 3000, 3000, True)]
    jobs = _jobs(clips, "video_only", None, None)
    dst = str(same_spec["dir"] / "fast_v.mp4")
    ok, res, info = media_merge.export_merged(jobs, "video_only", dst)
    assert ok, res
    assert info["method"] == "copy"
    with av.open(dst) as ct:
        assert not any(s.type == "audio" for s in ct.streams)


@pytest.mark.parametrize("why,build", [
    ("khe trống", lambda m: [_clip(m["p1"], 0, 3000, True), _clip(m["p2"], 4000, 3000, True)]),
    ("đổi tốc độ", lambda m: [_clip(m["p1"], 0, 3000, True, speed=2.0), _clip(m["p2"], 1500, 3000, True)]),
    ("chồng nhau", lambda m: [_clip(m["p1"], 0, 3000, True), _clip(m["p2"], 2000, 3000, True)]),
])
def test_falls_back_to_reencode_when_not_packed(same_spec, why, build):
    jobs = _jobs(build(same_spec), "media_copy", None, None)
    dst = str(same_spec["dir"] / f"fb_{abs(hash(why))}.mp4")
    ok, res, info = media_merge.export_merged(jobs, "media_copy", dst)
    assert ok, res
    assert info["method"] == "reencode"


def test_region_cut_mid_gop_is_exact_via_reencode(same_spec):
    # In ở 1.25s: clip 1 chỉ có keyframe mỗi ~1s nên 1.25s không rơi đúng keyframe -> phải dựng lại để chính xác
    clips = [_clip(same_spec["p1"], 0, 3000, True), _clip(same_spec["p2"], 3000, 3000, True)]
    jobs = _jobs(clips, "media_copy", 1250, 5000)
    dst = str(same_spec["dir"] / "mid.mp4")
    ok, res, info = media_merge.export_merged(jobs, "media_copy", dst, 1250, 5000)
    assert ok, res
    assert info["method"] == "reencode"
    with av.open(dst) as ct:
        assert abs(float(ct.duration) / av.time_base - 3.75) < 0.25   # đúng độ dài vùng, không lệch theo GOP


def test_different_resolution_cannot_copy(same_spec, media):
    clips = [_clip(same_spec["p1"], 0, 3000, True), _clip(media["v2"], 3000, 3000, True)]   # 64x48 và 96x64
    jobs = _jobs(clips, "media_copy", None, None)
    dst = str(same_spec["dir"] / "diffres.mp4")
    ok, res, info = media_merge.export_merged(jobs, "media_copy", dst)
    assert ok, res
    assert info["method"] == "reencode"


def test_muted_track_forces_reencode_not_wrong_copy(same_spec):
    clips = [_clip(same_spec["p1"], 0, 3000, True), _clip(same_spec["p2"], 3000, 3000, True)]
    jobs = _jobs(clips, "media_copy", None, None)
    dst = str(same_spec["dir"] / "mutedcopy.mp4")
    ok, res, info = media_merge.export_merged(jobs, "media_copy", dst, audible=lambda j: j["path"] != same_spec["p1"])
    assert ok, res
    assert info["method"] == "reencode"
    assert _rms(_decode_audio(dst), 0.2, 2.8) < 0.02      # clip 1 bị tắt tiếng thật sự


# ---------------------------------------------------------------------------
# Xuất "Audio gốc" (Stream Copy): container đích phải chứa được codec gốc
# ---------------------------------------------------------------------------
def _make_video_pcm(path, sec, codec, freq=440):
    """MP4 H.264 + PCM thô: PCM big-endian (máy quay) không ghi được vào WAV, chỉ MOV/Matroska nhận."""
    with av.open(path, "w") as ct:
        vs = ct.add_stream("libx264", rate=10)
        vs.width, vs.height, vs.pix_fmt = 64, 48, "yuv420p"
        a_st = ct.add_stream(codec, rate=SR)
        a_st.layout = "stereo"
        img = np.zeros((48, 64, 3), dtype=np.uint8)
        for i in range(int(sec * 10)):
            f = av.VideoFrame.from_ndarray(img, format="rgb24")
            f.pts = i
            for p in vs.encode(f):
                ct.mux(p)
        mono = _tone(freq, sec)
        pcm = np.stack([mono, mono]) * 32767 * 0.5
        pcm = pcm.astype(np.int16)
        for a in range(0, pcm.shape[1], 1024):
            blk = np.ascontiguousarray(pcm[:, a:a + 1024])
            if blk.shape[1] == 0:
                continue
            fr = av.AudioFrame.from_ndarray(blk, format="s16p", layout="stereo")
            fr.sample_rate = SR
            fr.pts = a
            for p in a_st.encode(fr):
                ct.mux(p)
        for p in vs.encode(None):
            ct.mux(p)
        for p in a_st.encode(None):
            ct.mux(p)
    return str(path)


@pytest.fixture(scope="module")
def pcm_sources(tmp_path_factory):
    d = tmp_path_factory.mktemp("audio_copy_pcm")
    return {
        "be": _make_video_pcm(d / "cam_be.mp4", 3, "pcm_s16be"),      # big-endian (máy quay)
        "le": _make_video_pcm(d / "cam_le.mp4", 3, "pcm_s16le"),
        "dir": d,
    }


def test_probe_audio_ext_only_offers_container_that_can_stream_copy(pcm_sources, media):
    be = media_io.probe_media_streams(pcm_sources["be"])
    le = media_io.probe_media_streams(pcm_sources["le"])
    aac = media_io.probe_media_streams(media["v1"])
    assert be["audio_codec"] == "pcm_s16be" and be["audio_ext"] == ".mov"   # WAV không chứa được s16be
    assert le["audio_codec"] == "pcm_s16le" and le["audio_ext"] == ".wav"
    assert aac["audio_codec"] == "aac" and aac["audio_ext"] == ".m4a"


def test_audio_copy_camera_bigendian_pcm_keeps_original_codec(pcm_sources):
    src = pcm_sources["be"]
    probe = media_io.probe_media_streams(src)
    dst = str(pcm_sources["dir"] / f"be_copy{probe['audio_ext']}")
    ok, res = media_io.extract_audio_media(src, 500, 2000, dst, audio_format="copy")
    assert ok, res
    with av.open(dst) as ct:
        st = ct.streams.audio[0]
        assert st.codec_context.name == "pcm_s16be"           # Stream Copy, không mã hoá lại
        assert st.codec_context.sample_rate == SR
        assert abs(float(ct.duration) / av.time_base - 1.5) < 0.1
    sig = _decode_audio(dst)
    assert _peak_hz(sig, 0.1, 1.4) == pytest.approx(440, abs=15)   # đúng nội dung đoạn In/Out
    assert _rms(sig, 0.1, 1.4) > 0.1


def test_audio_copy_falls_back_to_wav_when_container_cannot_hold_codec(pcm_sources):
    # Người dùng tự đặt tên .wav cho nguồn PCM big-endian: phải ghi WAV giải mã thay vì báo lỗi
    dst = str(pcm_sources["dir"] / "be_to_wav.wav")
    ok, res = media_io.extract_audio_media(pcm_sources["be"], 500, 2000, dst, audio_format="copy")
    assert ok, res
    with wave.open(dst) as w:
        assert w.getframerate() == SR and w.getnchannels() == 2
        assert abs(w.getnframes() / SR - 1.5) < 0.02          # cắt đúng mẫu, không lệch gói tin
    assert _peak_hz(_decode_audio(dst), 0.1, 1.4) == pytest.approx(440, abs=15)


def test_audio_copy_never_overwrites_source(pcm_sources):
    src = pcm_sources["le"]
    before = open(src, "rb").read()
    ok, msg = media_io.extract_audio_media(src, 300, 1500, src, audio_format="copy")
    assert not ok and "ghi đè" in msg
    assert open(src, "rb").read() == before                   # tệp nguồn nguyên vẹn


def test_audio_copy_video_only_source_errors_and_leaves_no_file(pcm_sources):
    """Nhánh biên: nguồn không có tiếng -> báo lỗi rõ ràng, không tạo tệp rác."""
    src = str(pcm_sources["dir"] / "no_audio.mp4")
    with av.open(src, "w") as ct:
        vs = ct.add_stream("libx264", rate=10)
        vs.width, vs.height, vs.pix_fmt = 64, 48, "yuv420p"
        for i in range(20):
            f = av.VideoFrame.from_ndarray(np.zeros((48, 64, 3), np.uint8), format="rgb24")
            f.pts = i
            for p in vs.encode(f):
                ct.mux(p)
        for p in vs.encode(None):
            ct.mux(p)
    probe = media_io.probe_media_streams(src)
    assert probe["has_audio"] is False
    dst = str(pcm_sources["dir"] / f"no_audio_out{probe['audio_ext']}")
    ok, res = media_io.extract_audio_media(src, 0, 1000, dst, audio_format="copy")
    assert not ok and "âm thanh" in res
    assert not os.path.exists(dst)                            # không để lại tệp dở


def test_audio_copy_container_helper_handles_none_and_unknown_codec():
    # Hàm thuần: None / rỗng / codec lạ không được ném lỗi, luôn trả về 1 container hợp lệ
    assert media_io._audio_copy_container(None) == ".mka"
    assert media_io._audio_copy_container("") == ".mka"
    assert media_io._audio_copy_container("dts") == ".mka"
    assert media_io._audio_copy_container("aac") == ".m4a"
    assert media_io._audio_copy_container("pcm_s16be") == ".mov"
    assert media_io._audio_copy_container("pcm_s16le") == ".wav"


def test_slice_audio_frame_handles_planar_and_packed():
    """Hàm cắt mẫu ở biên In/Out phải đúng với cả bộ đệm planar lẫn packed."""
    n = 256
    # planar: (kênh, mẫu)
    planar = av.AudioFrame.from_ndarray(
        np.tile(np.arange(n, dtype=np.float32), (2, 1)), format="fltp", layout="stereo")
    planar.sample_rate = SR
    out = media_io._slice_audio_frame(planar, 64, 192)
    assert out.samples == 128 and out.sample_rate == SR
    assert np.allclose(out.to_ndarray(), planar.to_ndarray()[:, 64:192])

    # packed: (1, mẫu * kênh) -> phải cắt theo mẫu, không cắt theo trục hàng
    packed = av.AudioFrame.from_ndarray(
        np.arange(2 * n, dtype=np.int16).reshape(1, -1), format="s16", layout="stereo")
    packed.sample_rate = SR
    out = media_io._slice_audio_frame(packed, 64, 192)
    assert out.samples == 128
    assert np.array_equal(out.to_ndarray().reshape(-1), packed.to_ndarray().reshape(-1)[128:384])

    # Chỉ số ngoài biên / khoảng rỗng: kẹp lại, không ném lỗi và không tạo frame rỗng
    clamped = media_io._slice_audio_frame(planar, 200, 9999)
    assert clamped.samples == n - 200
    empty = media_io._slice_audio_frame(planar, 100, 100)
    assert empty.samples == planar.samples                     # khoảng rỗng: trả nguyên frame, không ném
    beyond = media_io._slice_audio_frame(packed, 5000, 6000)
    assert beyond.samples == packed.samples                    # vượt hẳn độ dài: kẹp về cuối, không ném


def test_audio_copy_rejects_empty_or_inverted_range(pcm_sources):
    src = pcm_sources["le"]
    for start, end in ((1500, 1500), (2000, 1000)):
        dst = str(pcm_sources["dir"] / f"bad_range_{start}_{end}.wav")
        ok, msg = media_io.extract_audio_media(src, start, end, dst, audio_format="copy")
        assert not ok and "In/Out" in msg
        assert not os.path.exists(dst)                        # không tạo tệp rỗng


def test_wav_trim_stays_sample_exact_for_planar_source(media):
    """Nguồn AAC (fltp, planar) — đường cũ — vẫn cắt đúng mẫu sau khi thêm nhánh packed."""
    dst = str(media["dir"] / "planar_trim.wav")
    ok, res = media_io.extract_audio_media(media["v1"], 500, 2000, dst, audio_format="wav")
    assert ok, res
    with wave.open(dst) as w:                                  # v1 là AAC mono -> WAV mono, giữ số kênh nguồn
        assert w.getframerate() == SR and w.getnchannels() == 1
        assert abs(w.getnframes() / SR - 1.5) < 0.02           # không dư/thiếu do cắt nhầm trục
    assert _peak_hz(_decode_audio(dst), 0.1, 1.4) == pytest.approx(440, abs=15)
