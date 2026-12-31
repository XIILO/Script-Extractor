# -*- coding: utf-8 -*-
"""Unit tests cho Romanizer đa ngôn ngữ (Hàn/Kana Nhật/Nga/Hy Lạp) + cầu nối Hybrid LLM ngữ nghĩa."""
from __future__ import annotations

import wave
from unittest.mock import patch

import numpy as np

from src.core.types import SubtitleBlock, Word
from src.engines.ctc_aligner import CTCForcedAligner
from src.processors.romanizer import romanize_to_ascii
from src.services.subtitle_document_service import SubtitleDocumentService


def test_romanizer_handles_korean_japanese_kana_russian_and_greek():
    assert romanize_to_ascii("안녕하세요") == "annyeonghaseyo"
    assert romanize_to_ascii("한국어") == "hangukeo"
    assert romanize_to_ascii("ありがとう") == "arigatou"
    assert romanize_to_ascii("コーヒー") == "koohii"
    assert romanize_to_ascii("きって") == "kitte"
    assert romanize_to_ascii("привет мир") == "privet mir"
    assert romanize_to_ascii("καλημέρα") == "kalimera"


def test_ctc_aligner_supports_korean_kana_russian_and_skips_pure_hanzi():
    aligner = CTCForcedAligner.__new__(CTCForcedAligner)
    aligner._vocab = {c: idx + 1 for idx, c in enumerate("abcdefghijklmnopqrstuvwxyz")}
    aligner._blank_id = 0

    assert aligner.is_alignable_text("안녕하세요 반갑습니다") is True
    assert aligner.is_alignable_text("ありがとう ございます") is True
    assert aligner.is_alignable_text("Привет мир") is True
    # Chữ Hán thuần không có từ điển phiên âm -> trả False để không đoán bừa
    assert aligner.is_alignable_text("你好世界今天天气很好") is False

    assert aligner._normalize_word("안녕") == "annyeong"
    assert aligner._normalize_word("ありがとう") == "arigatou"
    assert aligner._normalize_word("Привет") == "privet"

    # Căn chỉnh một câu tiếng Hàn và một câu tiếng Nhật Kana không dấu cách
    lp = np.full((80, 30), -4.0, dtype=np.float32)
    lp[:, 0] = -0.4
    aligner._run_window_log_probs = lambda _a, s, e: np.full((max(30, int((e - s) * 50)), 30), -4.0, dtype=np.float32)

    audio = np.zeros(16000 * 4, dtype=np.float32)
    ko_words = aligner.align_segment(audio, 0.2, 1.8, "안녕하세요 반갑습니다")
    assert [w.word for w in ko_words] == ["안녕하세요", "반갑습니다"]
    assert all(w.probability is not None for w in ko_words)

    ja_words = aligner.align_segment(audio, 0.2, 1.8, "ありがとう。")
    assert [w.word for w in ja_words] == ["あり", "が", "と", "う。"] or len(ja_words) >= 4
    assert all(w.probability is not None for w in ja_words)


def test_hybrid_llm_bridge_runs_for_overlong_blocks_and_falls_back_to_dp(tmp_path):
    sr = 16000
    dur = 3.0
    t = np.linspace(0.0, dur, int(sr * dur), endpoint=False)
    sig = 0.35 * np.sin(2 * np.pi * 400.0 * t)  # Nói liền 1 hơi không có khoảng lặng
    wav_path = tmp_path / "fast_continuous.wav"
    with wave.open(str(wav_path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes((sig * 32767).astype(np.int16).tobytes())

    toks = ["w1", "w2", "w3", "w4", "w5", "w6", "w7", "w8", "w9", "w10"]
    words = [Word(0.1 + i * 0.22, 0.28 + i * 0.22, tok) for i, tok in enumerate(toks)]
    blk = SubtitleBlock.from_seconds(0.1, 2.5, " ".join(toks), words=words, words_source="mms")

    # 1. LLM trả về phân đoạn hợp lệ -> giữ nguyên kết quả LLM
    fake_llm_out = [
        SubtitleBlock.from_seconds(0.1, 1.1, "w1 w2 w3 w4 w5", words=words[:5], words_source="mms"),
        SubtitleBlock.from_seconds(1.2, 2.5, "w6 w7 w8 w9 w10", words=words[5:], words_source="mms"),
    ]
    with patch("src.processors.semantic_rechunker.rechunk_by_llm", return_value=fake_llm_out) as mock_llm:
        out_llm, _, _ = SubtitleDocumentService.rechunk_blocks(
            [blk], [str(wav_path)],
            method="smart", pause_ms=80, energy_drop_ratio=0.5,
            hybrid_max_words=6, hybrid_use_llm=True,
            use_mms_align=False, auto_snap=False,
        )
    assert mock_llm.called
    assert [b.text for b in out_llm] == ["w1 w2 w3 w4 w5", "w6 w7 w8 w9 w10"]

    # 2. LLM mất kết nối / lỗi -> tự fallback sạch về DP, không ném exception
    with patch("src.processors.semantic_rechunker.rechunk_by_llm", side_effect=RuntimeError("LLM offline")):
        out_fb, _, _ = SubtitleDocumentService.rechunk_blocks(
            [blk], [str(wav_path)],
            method="smart", pause_ms=80, energy_drop_ratio=0.5,
            hybrid_max_words=6, hybrid_use_llm=True,
            use_mms_align=False, auto_snap=False,
        )
    assert len(out_fb) >= 2
    assert " ".join(b.text for b in out_fb).replace("\n", " ").lower() == " ".join(toks)


def test_hybrid_use_llm_settings_ui_and_summary_roundtrip(tmp_path):
    from PySide6.QtWidgets import QApplication
    from src.core.system_settings import SystemSettingsManager
    from src.ui.components.system_settings_dialog import SystemSettingsDialog, RECHUNK_PAGE_INDEX
    from src.ui.panels.scripteditor.rechunk_dialog import format_rechunk_summary

    _app = QApplication.instance() or QApplication([])
    mgr = SystemSettingsManager()
    orig_path, orig_settings = mgr.config_path, mgr.settings
    try:
        mgr.config_path = str(tmp_path / "sys_hybrid_llm.json")
        mgr.reset_to_defaults()
        dlg = SystemSettingsDialog(start_page=RECHUNK_PAGE_INDEX)
        try:
            dlg._ensure_page_built(RECHUNK_PAGE_INDEX)
            assert dlg.chk_rc_hybrid_llm.isChecked() is False
            assert dlg.chk_rc_hybrid_llm.isEnabled() is True

            dlg.spin_rc_cap.setValue(0)
            assert dlg.chk_rc_hybrid_llm.isEnabled() is False

            dlg.spin_rc_cap.setValue(10)
            assert dlg.chk_rc_hybrid_llm.isEnabled() is True
            dlg.chk_rc_hybrid_llm.setChecked(True)
            dlg._action_save()
        finally:
            dlg.close()

        rc = mgr.get_rechunk_config(has_audio=True, vad_available=True, mms_available=True)
        assert rc["hybrid_max_words"] == 10
        assert rc["hybrid_use_llm"] is True
        _title, detail = format_rechunk_summary(rc)
        assert "Hybrid ≤ 10 từ (AI)" in detail
    finally:
        mgr.config_path = orig_path
        mgr.settings = orig_settings


def test_onnx_cpu_session_options_and_engine_spec_matcher(tmp_path):
    import os
    import onnxruntime as ort
    from src.engines.model_manager import EngineSpec
    from src.engines.ort_providers import build_onnx_session_options

    opts = build_onnx_session_options(cpu_threads=6, max_threads=2, allow_spinning=False)
    assert opts.intra_op_num_threads == 2
    assert opts.inter_op_num_threads == 1
    assert opts.execution_mode == ort.ExecutionMode.ORT_SEQUENTIAL
    assert opts.graph_optimization_level == ort.GraphOptimizationLevel.ORT_ENABLE_ALL

    vn_dir = tmp_path / "Thư mục model ONNX"
    vn_dir.mkdir()
    (vn_dir / "model_int8.onnx").write_bytes(b"onnx")
    (vn_dir / "tokens.txt").write_text("a\n", encoding="utf-8")

    spec = EngineSpec(
        "OnnxTest",
        "onnx_test",
        "unused.bin",
        lambda: None,
        matcher=lambda d: os.path.isfile(os.path.join(d, "model_int8.onnx")) and os.path.isfile(os.path.join(d, "tokens.txt")),
    )
    assert spec.matches_dir(str(vn_dir)) is True


def test_vad_and_aligner_managers_modular_injection_and_release():
    import numpy as np
    from src.core.types import ProcessingOptions
    from src.engines.base_engine import BaseForcedAligner, BaseVadEngine
    from src.engines.ctc_aligner import CTCForcedAligner
    from src.engines.model_manager import AlignerManager, VadManager
    from src.engines.whisper_engine import WhisperEngine

    assert AlignerManager.supports_language(language="vi") is True
    assert AlignerManager.supports_language(language="ja") is False
    assert CTCForcedAligner.supports_language_code("en") is True
    assert CTCForcedAligner.supports_language_code("zh") is False

    released = {"vad": 0, "aligner": 0}

    class _FakeVad(BaseVadEngine):
        def detect_speech_timestamps(self, audio_f32, **_kwargs):
            return [(0.5, 1.5)]

        def release(self):
            released["vad"] += 1

    fake_vad = _FakeVad()
    whisper = WhisperEngine(vad_engine=fake_vad)
    intervals = whisper._detect_vad_intervals(np.zeros(32000, dtype=np.float32), ProcessingOptions(), lambda *_a: None)
    assert intervals == [(0.5, 1.5)]

    vm = VadManager()
    vm._vad = fake_vad
    vm._vad_key = ("firered", True)
    assert vm.get_vad() is fake_vad
    vm.release()
    assert released["vad"] == 1

    class _FakeAligner(BaseForcedAligner):
        def align_segments(self, audio_16k, segments):
            return segments

        def align_blocks(self, audio_16k, blocks):
            return blocks

        def release(self):
            released["aligner"] += 1

    am = AlignerManager()
    am._aligner = _FakeAligner()
    am._aligner_key = ("mms_fa", "root", 0)
    am.release()
    assert released["aligner"] == 1

    # Kiểm tra refcount cache của CTCForcedAligner khi giải phóng an toàn
    CTCForcedAligner.clear_cache()
    key = ("C:\\temp\\Thư mục ảo", 2)
    CTCForcedAligner._session_cache[key] = ("sess", "input", {}, 0)
    CTCForcedAligner._session_refs[key] = 2
    a1 = CTCForcedAligner.__new__(CTCForcedAligner)
    a1.model_dir, a1.cpu_threads, a1._released = key[0], key[1], False
    a2 = CTCForcedAligner.__new__(CTCForcedAligner)
    a2.model_dir, a2.cpu_threads, a2._released = key[0], key[1], False
    a1.release()
    assert key in CTCForcedAligner._session_cache
    a2.release()
    assert key not in CTCForcedAligner._session_cache


def test_subtitle_service_delegates_vad_and_aligner_managers(tmp_path, monkeypatch):
    import numpy as np
    from src.core.types import ProcessingOptions, TranscriptionInfo, TranscriptionSegment, Word
    from src.engines.base_engine import BaseForcedAligner, BaseSpeechEngine, BaseVadEngine
    from src.processors.chunk_builder import ChunkBuilder
    from src.services.subtitle_service import SubtitleService

    class _FakeVad(BaseVadEngine):
        def detect_speech_timestamps(self, audio_f32, **_kwargs):
            return [(0.5, 2.0)]

        def release(self):
            pass

    class _FakeVadMgr:
        def __init__(self):
            self.calls = 0

        def get_vad(self, **_kwargs):
            self.calls += 1
            return _FakeVad()

    class _FakeAligner(BaseForcedAligner):
        def align_segments(self, audio_16k, segments):
            return [
                TranscriptionSegment(
                    start=sg.start,
                    end=sg.end,
                    text=sg.text,
                    words=[Word(start=sg.start, end=sg.end, word=sg.text.strip())],
                )
                for sg in segments
            ]

        def align_blocks(self, audio_16k, blocks):
            return blocks

    class _FakeAlignerMgr:
        @classmethod
        def supports_language(cls, aligner_id=None, language=None):
            return (language or "").lower() not in {"ja", "zh"}

        def get_aligner(self, **_kwargs):
            return _FakeAligner()

    class _FakeStt(BaseSpeechEngine):
        def transcribe(self, audio_path, options, on_progress=None, cancel_event=None):
            return [TranscriptionSegment(start=0.5, end=1.2, text="xin chao")], TranscriptionInfo(language="vi", duration=2.5)

        def release(self):
            pass

    audio_file = tmp_path / "mẫu tiếng việt.wav"
    audio_file.write_bytes(b"RIFF")

    monkeypatch.setattr("src.processors.acoustic_aligner.AcousticAligner.load_audio_samples", staticmethod(lambda _p: np.zeros(40000, dtype=np.float32)))
    monkeypatch.setattr("src.audio.media_io.get_envelope", lambda _p: None)
    monkeypatch.setattr("src.services.subtitle_service.get_accurate_audio_duration_ms", lambda _p: 2500)

    vad_mgr = _FakeVadMgr()
    svc = SubtitleService(_FakeStt(), ChunkBuilder(), vad_manager=vad_mgr, aligner_manager=_FakeAlignerMgr())
    assert svc._speech_seconds(np.zeros(40000, dtype=np.float32), 0.0, 2.5, ProcessingOptions()) == 1.5
    assert vad_mgr.calls == 1

    chunks, dur = svc.transcribe_to_chunks(str(audio_file), ProcessingOptions(language_code="vi", forced_alignment=True))
    assert dur == 2.5
    assert len(chunks) == 1
    assert chunks[0]["text"].lower() == "xin chao"
    assert chunks[0]["words_source"] == "mms"


def test_kaldi_fbank_inplace_cmvn_and_base_onnx_engine(tmp_path):
    import numpy as np
    from src.engines.base_engine import BaseOnnxEngine
    from src.engines.firered_vad import FireRedVadEngine, extract_kaldi_fbank

    pcm = np.sin(np.linspace(0.0, 20.0, 16000, dtype=np.float32)) * 0.85
    fb = extract_kaldi_fbank(pcm)
    assert fb.dtype == np.float32
    assert fb.shape == (98, 80)

    vad = FireRedVadEngine(prefer_gpu=False)
    vad._means = np.zeros(80, dtype=np.float32)
    vad._inv_std = np.full(80, 0.5, dtype=np.float32)
    cmvn_fb = vad.extract_fbank(pcm)
    assert cmvn_fb.dtype == np.float32
    assert np.allclose(cmvn_fb, fb * 0.5, atol=1e-5)

    vn_dir = tmp_path / "Mô hình ONNX"
    vn_dir.mkdir()
    (vn_dir / "model.onnx").write_bytes(b"x")
    validated = BaseOnnxEngine.validate_model_files(str(vn_dir), ("model.onnx",))
    assert validated.endswith("Mô hình ONNX")


def test_subtitle_service_capability_vad_chunking_and_batch_release(tmp_path, monkeypatch):
    import numpy as np
    from src.core.types import ProcessingOptions, TranscriptionInfo, TranscriptionSegment, Word
    from src.engines.base_engine import BaseForcedAligner, BaseSpeechEngine, BaseVadEngine, EngineCapabilities
    from src.processors.chunk_builder import ChunkBuilder
    from src.services.subtitle_service import SubtitleService

    released = {"vad": 0, "aligner": 0}

    class _FakeVad(BaseVadEngine):
        def detect_speech_timestamps(self, audio_f32, **_kwargs):
            return [(1.0, 2.5)]

        def release(self):
            pass

    class _FakeVadMgr:
        def get_vad(self, **_kwargs):
            return _FakeVad()

        def release(self):
            released["vad"] += 1

    class _FakeAligner(BaseForcedAligner):
        def align_segments(self, audio_16k, segments):
            return [
                TranscriptionSegment(
                    start=sg.start,
                    end=sg.end,
                    text=sg.text,
                    words=[Word(start=sg.start, end=sg.end, word=sg.text.strip())],
                )
                for sg in segments
            ]

        def align_blocks(self, audio_16k, blocks):
            return blocks

    class _FakeAlignerMgr:
        @classmethod
        def supports_language(cls, aligner_id=None, language=None):
            return (language or "").lower() not in {"ja", "zh"}

        def get_aligner(self, **_kwargs):
            return _FakeAligner()

        def release(self):
            released["aligner"] += 1

    class _FakeOnnxStt(BaseSpeechEngine):
        capabilities = EngineCapabilities(
            provides_word_timestamps=False,
            supports_language_probe=False,
            supports_language_regions=False,
            needs_vad_chunking=True,
            supports_non_latin_words=False,
        )

        def __init__(self):
            self.calls = 0

        def transcribe(self, audio_path, options, on_progress=None, cancel_event=None):
            self.calls += 1
            return [TranscriptionSegment(start=0.1, end=0.9, text="xin chao")], TranscriptionInfo(language="vi", duration=1.5)

        def release(self):
            pass

    audio_file = tmp_path / "bài test onnx.wav"
    audio_file.write_bytes(b"RIFF")

    monkeypatch.setattr("src.services.subtitle_service.probe_media_file", lambda _p: (True, None))
    monkeypatch.setattr("src.processors.acoustic_aligner.AcousticAligner.load_audio_samples", staticmethod(lambda _p: np.zeros(48000, dtype=np.float32)))
    monkeypatch.setattr("src.audio.media_io.get_envelope", lambda _p: None)
    monkeypatch.setattr("src.services.subtitle_service.get_accurate_audio_duration_ms", lambda _p: 3000)

    stt = _FakeOnnxStt()
    svc = SubtitleService(stt, ChunkBuilder(), vad_manager=_FakeVadMgr(), aligner_manager=_FakeAlignerMgr())
    assert svc._probe_language(np.zeros(16000, dtype=np.float32), ProcessingOptions(), "test", lambda *_a: None, None) == (None, False)

    outs = svc.process_files([str(audio_file)], ProcessingOptions(language_code=None, forced_alignment=True), lambda *_a: None)
    assert stt.calls == 1
    assert len(outs) == 1
    assert released["vad"] == 1
    assert released["aligner"] == 1


def test_silero_vad_and_sensevoice_onnx_inference_mocked(tmp_path, monkeypatch):
    import numpy as np
    from src.core.types import ProcessingOptions
    from src.engines.firered_vad import SileroVadEngine
    from src.engines.onnx_asr_engine import OnnxSenseVoiceEngine, _apply_lfr, _ctc_greedy_decode, is_sensevoice_dir

    # 1. SileroVAD stateful inference
    class _FakeVadInp:
        def __init__(self, name):
            self.name = name

    class _FakeVadSess:
        def get_inputs(self):
            return [_FakeVadInp("input"), _FakeVadInp("state"), _FakeVadInp("sr")]

        def run(self, _out, feed):
            assert feed["input"].shape == (1, 576)
            assert feed["state"].shape == (2, 1, 128)
            return [np.array([[0.9]], dtype=np.float32), np.zeros((2, 1, 128), dtype=np.float32)]

    svad = SileroVadEngine(prefer_gpu=False)
    svad._session = _FakeVadSess()
    svad._loaded_dir = str(tmp_path)
    monkeypatch.setattr(svad, "_ensure_loaded", lambda **_kwargs: None)
    spans = svad.detect_speech_timestamps(np.ones(16000, dtype=np.float32) * 0.5, threshold=0.4, min_speech_duration_ms=100)
    assert spans and spans[0][0] == 0.0 and spans[0][1] > 0.8

    # 2. SenseVoice LFR + CTC decode + engine transcribe
    fbank = np.ones((14, 80), dtype=np.float32)
    lfr = _apply_lfr(fbank, 7, 6)
    assert lfr.shape == (3, 560)
    vocab = {0: "<blank>", 1: "<|en|>", 2: "<|Speech|>", 3: "▁hello", 4: "▁world"}
    text, lang = _ctc_greedy_decode(np.array([1, 2, 3, 3, 0, 4]), vocab)
    assert text == "hello world"
    assert lang == "en"

    sv_dir = tmp_path / "SenseVoice ONNX"
    sv_dir.mkdir()
    (sv_dir / "model.int8.onnx").write_bytes(b"onnx")
    (sv_dir / "tokens.txt").write_text("<blank> 0\n<|en|> 1\n▁xin 2\n▁chao 3\n", encoding="utf-8")
    assert is_sensevoice_dir(str(sv_dir)) is True

    class _FakeSvInp:
        def __init__(self, name, typ):
            self.name = name
            self.type = typ

    class _FakeSvMeta:
        custom_metadata_map = {"lfr_window_size": "7", "lfr_window_shift": "6", "lang_auto": "0", "with_itn": "14"}

    class _FakeSvSess:
        def get_modelmeta(self):
            return _FakeSvMeta()

        def get_inputs(self):
            return [
                _FakeSvInp("x", "tensor(float)"),
                _FakeSvInp("x_length", "tensor(int32)"),
                _FakeSvInp("language", "tensor(int64)"),
                _FakeSvInp("text_norm", "tensor(int64)"),
            ]

        def run(self, _out, feed):
            assert feed["x"].ndim == 3 and feed["x"].shape[2] == 560
            logits = np.full((1, 4, 4), -10.0, dtype=np.float32)
            logits[0, 0, 1] = 5.0
            logits[0, 1, 2] = 5.0
            logits[0, 2, 0] = 5.0
            logits[0, 3, 3] = 5.0
            return [logits]

    monkeypatch.setattr("src.engines.ort_providers.create_ort_session", lambda *a, **kw: (_FakeSvSess(), "CPUExecutionProvider"))
    sv_eng = OnnxSenseVoiceEngine()
    assert sv_eng.capabilities.needs_vad_chunking is True
    segs, info = sv_eng.transcribe(np.ones(16000, dtype=np.float32) * 0.4, ProcessingOptions(model_size=str(sv_dir)))
    assert len(segs) == 1 and segs[0].text == "xin chao"
    assert info.language == "en"


def test_model_catalog_download_cancel_and_whisper_panel_ui(tmp_path, monkeypatch):
    import io
    import threading
    from PySide6.QtWidgets import QApplication
    from src.engines import model_manager as mm
    from src.ui.panels.whisper_panel import WhisperPanel

    assert len(mm.list_builtin_stt_models()) >= 6
    assert any(s["id"] == "sensevoice-small-int8" for s in mm.list_builtin_stt_models())
    assert {s["id"] for s in mm.list_builtin_vad_models()} >= {"firered", "silero"}

    models_root = tmp_path / "Gói AI tiếng Việt"
    assert mm.vad_model_missing_bytes("silero", models_dir=str(models_root)) > 0

    class _FakeResp(io.BytesIO):
        headers = {"Content-Length": "4"}

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            self.close()

    monkeypatch.setattr("huggingface_hub.hf_hub_url", lambda repo_id, filename: f"https://example.test/{repo_id}/{filename}")
    monkeypatch.setattr(mm.urllib.request, "urlopen", lambda req, timeout=30.0: _FakeResp(b"ONNX"))

    # Hủy giữa chừng: phải ném ModelDownloadCancelled và không để lại file đích
    ev = threading.Event()
    ev.set()
    try:
        mm.download_vad_model(model_id="silero", models_dir=str(models_root), cancel_event=ev)
        assert False, "Expected ModelDownloadCancelled"
    except mm.ModelDownloadCancelled:
        pass
    assert mm.vad_model_missing_bytes("silero", models_dir=str(models_root)) > 0

    # Tải hoàn tất rồi xóa sạch
    dst = mm.download_vad_model(model_id="silero", models_dir=str(models_root))
    assert mm.vad_model_missing_bytes("silero", models_dir=str(models_root)) == 0
    assert mm.delete_vad_model("silero", models_dir=str(models_root)) is True
    assert mm.vad_model_missing_bytes("silero", models_dir=str(models_root)) > 0

    # Kiểm tra UI WhisperPanel có catalog tải model STT & VAD
    _app = QApplication.instance() or QApplication([])
    wp = WhisperPanel(available_models={})
    try:
        assert wp.combo_stt_family.count() == len(mm.STT_FAMILIES)
        tinyasr_count = sum(1 for s in mm.BUILTIN_STT_MODELS if s["family"] == "tinyasr")
        assert wp.combo_stt_family.currentData() == "tinyasr"
        assert wp.combo_models.count() == tinyasr_count
        idx_w = wp.combo_stt_family.findData("whisper")
        wp.combo_stt_family.setCurrentIndex(idx_w)
        whisper_count = sum(1 for s in mm.BUILTIN_STT_MODELS if s["family"] == "whisper")
        assert wp.combo_models.count() == whisper_count
        assert str(wp.combo_models.currentData()).startswith("catalog:")
        assert wp.btn_model_download.isEnabled() is True
        assert wp.btn_model_delete.isEnabled() is False
        assert wp._collect_raw_ui_values()["model_label"] == ""
        assert not hasattr(wp, "sec_vad")
        assert not hasattr(wp, "combo_vad_model")
    finally:
        wp.close()


def test_moonshine_onnx_engine_and_cascading_stt_families(tmp_path, monkeypatch):
    import json
    import numpy as np
    from PySide6.QtWidgets import QApplication
    from src.core.types import ProcessingOptions
    from src.engines import model_manager as mm
    from src.engines.onnx_asr_engine import OnnxMoonshineEngine, is_moonshine_dir
    from src.ui.panels.whisper_panel import WhisperPanel

    # 1. Catalog có đủ họ Whisper, EraX, Moonshine, SenseVoice + Aligner MMS/Native
    fams = {s.get("family") for s in mm.list_builtin_stt_models()}
    assert {"whisper", "erax", "moonshine", "sensevoice"} <= fams
    assert any(s["id"] == "moonshine-tiny-vi" for s in mm.list_builtin_stt_models())
    assert {s["id"] for s in mm.list_builtin_aligner_models()} >= {"mms_fa", "stt_native"}
    assert mm.aligner_model_missing_bytes("stt_native", models_dir=str(tmp_path)) == 0

    # 2. OnnxMoonshineEngine inference giả lập encoder + decoder greedy loop
    ms_dir = tmp_path / "Moonshine VI"
    ms_dir.mkdir()
    (ms_dir / "encoder_model_int8.onnx").write_bytes(b"enc")
    (ms_dir / "decoder_model_int8.onnx").write_bytes(b"dec")
    (ms_dir / "config.json").write_text(
        json.dumps({"model_type": "moonshine", "bos_token_id": 1, "eos_token_id": 2, "decoder_start_token_id": 1, "max_position_embeddings": 194}),
        encoding="utf-8",
    )
    (ms_dir / "tokenizer.json").write_text("{}", encoding="utf-8")
    assert is_moonshine_dir(str(ms_dir)) is True

    class _FakeInp:
        def __init__(self, name):
            self.name = name

    class _FakeEnc:
        def get_inputs(self):
            return [_FakeInp("input_values")]

        def run(self, _out, feed):
            assert feed["input_values"].ndim == 2
            return [np.zeros((1, 8, 64), dtype=np.float32)]

    class _FakeDec:
        def __init__(self):
            self.step = 0

        def get_inputs(self):
            return [_FakeInp("input_ids"), _FakeInp("encoder_hidden_states")]

        def run(self, _out, feed):
            seq = feed["input_ids"].shape[1]
            logits = np.full((1, seq, 5), -10.0, dtype=np.float32)
            nxt = 3 if self.step == 0 else (4 if self.step == 1 else 2)
            logits[0, -1, nxt] = 5.0
            self.step += 1
            return [logits]

    class _FakeTok:
        @staticmethod
        def from_file(_path):
            class _T:
                def decode(self, ids, skip_special_tokens=True):
                    return " ".join({3: "xin", 4: "chào"}.get(i, "") for i in ids)
            return _T()

    monkeypatch.setattr("tokenizers.Tokenizer", _FakeTok)
    sessions = iter([(_FakeEnc(), "CPUExecutionProvider"), (_FakeDec(), "CPUExecutionProvider")])
    monkeypatch.setattr("src.engines.ort_providers.create_ort_session", lambda *a, **kw: next(sessions))

    eng = OnnxMoonshineEngine()
    assert eng.capabilities.needs_vad_chunking is True
    segs, _info = eng.transcribe(np.ones(16000, dtype=np.float32) * 0.3, ProcessingOptions(model_size=str(ms_dir)))
    assert len(segs) == 1 and segs[0].text == "xin chào"
    eng.release()

    # 3. Cascading STT family -> variant trên WhisperPanel
    _app = QApplication.instance() or QApplication([])
    wp = WhisperPanel(available_models={})
    try:
        idx_ms = wp.combo_stt_family.findData("moonshine")
        assert idx_ms >= 0
        wp.combo_stt_family.setCurrentIndex(idx_ms)
        variants = [str(wp.combo_models.itemData(i)) for i in range(wp.combo_models.count())]
        assert any("moonshine-tiny-vi" in v for v in variants)
        assert not any("whisper-" in v for v in variants)
    finally:
        wp.close()
        wp.deleteLater()
        _app.processEvents()


def test_stt_model_info_and_capability_inferred_settings_ui():
    from PySide6.QtWidgets import QApplication
    from src.engines import model_manager as mm
    from src.ui.panels.whisper_panel import WhisperPanel

    info_ms = mm.describe_stt_selection("catalog:moonshine-tiny-vi", {})
    assert "ONNX Runtime" in info_ms["runtime"]
    assert "Tiếng Việt" in info_ms["languages"]
    assert "MB" in info_ms["size"]

    _app = QApplication.instance() or QApplication([])
    wp = WhisperPanel(available_models={})
    try:
        # 1. Chọn Whisper -> hiện đầy đủ Beam/Prompt/Compute Type
        wp.combo_stt_family.setCurrentIndex(wp.combo_stt_family.findData("whisper"))
        assert wp.sec_dec.isHidden() is False
        assert wp.sec_prompt.isHidden() is False
        assert wp._row_compute.isHidden() is False
        assert wp._row_device.isHidden() is False
        assert "CTranslate2" in wp.lbl_stt_model_info.text()

        # 2. Chuyển sang Moonshine ONNX -> ẩn Beam/Prompt/Compute Type, vẫn hiện chọn Thiết bị (GPU/CPU) và Luồng CPU
        wp.combo_stt_family.setCurrentIndex(wp.combo_stt_family.findData("moonshine"))
        assert wp.sec_dec.isHidden() is True
        assert wp.sec_prompt.isHidden() is True
        assert wp._row_compute.isHidden() is True
        assert wp._row_device.isHidden() is False
        assert wp._row_cpu_threads.isHidden() is False
        assert wp.spin_threads.isEnabled() is True
        assert "ONNX Runtime" in wp.lbl_stt_model_info.text()
        assert "Tiếng Việt" in wp.lbl_stt_model_info.text()
    finally:
        wp.close()
        wp.deleteLater()
        _app.processEvents()


def test_stt_api_config_persistence_and_remote_engine_mocked(tmp_path, monkeypatch):
    import threading
    import numpy as np
    import pytest
    from src.core.types import ProcessingOptions
    from src.engines import model_manager as mm
    from src.engines import remote_speech_engine as rse
    from src.engines.base_engine import TranscriptionCancelled

    uni_dir = tmp_path / "Dự án Tiếng Việt"
    uni_dir.mkdir(parents=True, exist_ok=True)

    # 1. Groq yêu cầu API key; custom self-host cho phép key trống
    with pytest.raises(ValueError):
        rse.save_stt_api_config(
            str(uni_dir),
            provider_id="groq",
            base_url="https://api.groq.com/openai/v1",
            model_name="whisper-large-v3-turbo",
            api_key="",
        )

    saved = rse.save_stt_api_config(
        str(uni_dir),
        provider_id="groq",
        base_url="https://api.groq.com/openai/v1",
        model_name="whisper-large-v3-turbo",
        api_key="gsk-test-secret",
    )
    assert saved["provider"] == "groq"
    loaded = rse.load_stt_api_config(str(uni_dir))
    assert loaded["api_key"] == "gsk-test-secret"
    assert loaded["model_name"] == "whisper-large-v3-turbo"

    # 2. ModelManager phân giải model ảo api:groq sang RemoteSpeechEngine
    mgr = mm.ModelManager(str(uni_dir))
    engine = mgr.get_engine("api:groq")
    assert isinstance(engine, rse.RemoteSpeechEngine)

    # 3. Hủy ngay khi cancel_event đã set -> raise TranscriptionCancelled, không gọi HTTP
    ev = threading.Event()
    ev.set()
    with pytest.raises(TranscriptionCancelled):
        engine.transcribe(np.zeros(1600, dtype=np.float32), ProcessingOptions(), cancel_event=ev)

    # 4. Mock httpx.Client cho OpenAI/Groq verbose_json và Deepgram /listen
    class _FakeResp:
        def __init__(self, status_code: int, payload: dict):
            self.status_code = status_code
            self._payload = payload
            self.text = str(payload)

        def json(self):
            return self._payload

    calls = []

    class _FakeClient:
        def __init__(self, timeout=None):
            self.timeout = timeout

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, **kwargs):
            calls.append((url, kwargs))
            if "/listen" in url:
                return _FakeResp(
                    200,
                    {
                        "metadata": {"duration": 1.25},
                        "results": {
                            "channels": [{"detected_language": "vi"}],
                            "utterances": [
                                {
                                    "start": 0.0,
                                    "end": 1.2,
                                    "transcript": "Xin chào Deepgram",
                                    "words": [
                                        {"start": 0.0, "end": 0.4, "word": "xin", "punctuated_word": "Xin"},
                                        {"start": 0.4, "end": 1.2, "word": "chào", "punctuated_word": "chào"},
                                    ],
                                }
                            ],
                        },
                    },
                )
            return _FakeResp(
                200,
                {
                    "language": "vi",
                    "duration": 1.5,
                    "segments": [
                        {
                            "start": 0.0,
                            "end": 1.5,
                            "text": "Xin chào Groq",
                            "words": [
                                {"start": 0.0, "end": 0.5, "word": "Xin"},
                                {"start": 0.5, "end": 1.5, "word": "chào"},
                            ],
                        }
                    ],
                },
            )

    monkeypatch.setattr(rse.httpx, "Client", _FakeClient)
    pcm = np.zeros(16000, dtype=np.float32)

    segs, info = engine.transcribe(
        pcm,
        ProcessingOptions(
            model_size="api:groq",
            stt_api_provider="groq",
            stt_api_base_url="https://api.groq.com/openai/v1",
            stt_api_model="whisper-large-v3-turbo",
            stt_api_key="gsk-test-secret",
            language_code="vi",
        ),
    )
    assert len(segs) == 1
    assert segs[0].text == "Xin chào Groq"
    assert segs[0].words and len(segs[0].words) == 2
    assert info.language == "vi"
    assert calls[0][0].endswith("/audio/transcriptions")
    assert calls[0][1]["data"]["timestamp_granularities[]"] == ["segment", "word"]

    segs_dg, info_dg = engine.transcribe(
        pcm,
        ProcessingOptions(
            model_size="api:deepgram",
            stt_api_provider="deepgram",
            stt_api_base_url="https://api.deepgram.com/v1",
            stt_api_model="nova-3",
            stt_api_key="dg-secret",
            language_code="multi",
            custom_initial_prompt="Antigravity, Remotion",
        ),
    )
    assert len(segs_dg) == 1
    assert segs_dg[0].text == "Xin chào Deepgram"
    assert info_dg.language == "vi"
    assert calls[1][0].endswith("/listen")
    assert calls[1][1]["params"]["language"] == "multi"
    assert calls[1][1]["params"]["keyterm"] == ["Antigravity", "Remotion"]

    # 5. Deepgram auto_vad dùng detect_language=true và OpenAI tự chia đoạn khi >600s
    engine.transcribe(
        pcm,
        ProcessingOptions(
            model_size="api:deepgram",
            stt_api_provider="deepgram",
            stt_api_base_url="https://api.deepgram.com/v1",
            stt_api_model="nova-3",
            stt_api_key="dg-secret",
            language_code="auto_vad",
        ),
    )
    assert calls[2][1]["params"]["detect_language"] == "true"

    monkeypatch.setattr(rse, "MAX_OPENAI_CHUNK_SAMPLES", 8000)
    long_pcm = np.zeros(12000, dtype=np.float32)  # 2 chunk (0.5s + 0.25s)
    chunk_segs, _info_long = engine.transcribe(
        long_pcm,
        ProcessingOptions(
            model_size="api:groq",
            stt_api_provider="groq",
            stt_api_base_url="https://api.groq.com/openai/v1",
            stt_api_model="whisper-large-v3-turbo",
            stt_api_key="gsk-test-secret",
        ),
    )
    assert len(chunk_segs) == 2
    assert chunk_segs[1].start >= 0.5


def test_stt_and_llm_mode_switch_ui(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication
    from src.engines import remote_speech_engine as rse
    from src.ui.components.system_settings_dialog import AI_PAGE_INDEX, SystemSettingsDialog
    from src.ui.panels.whisper_panel import WhisperPanel

    base_dir = tmp_path / "app_cfg"
    base_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(WhisperPanel, "_stt_config_base_dir", staticmethod(lambda: str(base_dir)))

    _app = QApplication.instance() or QApplication([])
    wp = WhisperPanel(available_models={})
    try:
        # 0. Đồng nhất toàn bộ thẻ sang #settingsCard (không dùng CollapsibleSection/#datagridSection ở Settings)
        from PySide6.QtWidgets import QFrame
        assert wp.findChildren(QFrame, "datagridSection") == []
        assert len(wp.findChildren(QFrame, "settingsCard")) == 4
        assert not hasattr(wp, "sec_vad")

        # 1. Mặc định ở Local: ẩn dòng API, hiện dòng Local
        assert wp.seg_stt_source.group.checkedId() == 0
        assert wp._stt_local_rows[0][0].isHidden() is False
        assert wp._stt_api_rows[0][0].isHidden() is True

        # 2. Bật Kết nối API (mặc định Groq): ẩn Endpoint URL thừa, giữ API key & model dropdown
        wp.seg_stt_source.group.button(1).click()
        wp.txt_stt_api_key.setText("gsk-ui-secret")
        assert wp._stt_local_rows[0][0].isHidden() is True
        assert wp.lbl_stt_model_info.isHidden() is True
        assert wp._stt_api_provider_row[0].isHidden() is False
        assert wp._stt_api_url_row[0].isHidden() is True
        assert wp._stt_api_model_row[0].isHidden() is False
        assert wp._stt_api_key_row[0].isHidden() is False
        assert wp.txt_stt_api_model.count() >= 2
        assert wp.sec_hw.isHidden() is True
        assert wp.sec_dec.isHidden() is True
        assert wp.sec_prompt.isHidden() is False

        # Đổi sang Custom -> tự hiện lại Endpoint URL; merge model từ /models
        wp.combo_stt_api_provider.setCurrentIndex(wp.combo_stt_api_provider.findData("custom"))
        assert wp._stt_api_url_row[0].isHidden() is False
        wp.txt_stt_api_model.merge_discovered_models(["faster-whisper-large-v3"])
        assert wp.txt_stt_api_model.findText("faster-whisper-large-v3") >= 0
        wp.combo_stt_api_provider.setCurrentIndex(wp.combo_stt_api_provider.findData("groq"))
        wp.txt_stt_api_key.setText("gsk-ui-secret")

        cfg = wp.get_config()
        assert cfg["stt_source"] == "api"
        assert cfg["model_size"] == "api:groq"
        assert "stt_api_key" not in cfg
        assert wp.save_stt_api_config() is True
        assert rse.load_stt_api_config(str(base_dir))["api_key"] == "gsk-ui-secret"

        # 3. Quay về Local vẫn giữ nguyên key đã nhập
        wp.seg_stt_source.group.button(0).click()
        assert wp._stt_local_rows[0][0].isHidden() is False
        assert wp._stt_api_rows[0][0].isHidden() is True
        assert wp.txt_stt_api_key.text() == "gsk-ui-secret"
    finally:
        wp.close()
        wp.deleteLater()
        _app.processEvents()

    # 4. LLM Mode Switch trên SystemSettingsDialog Tab 3 (cách ly state khỏi config thật trên đĩa)
    from src.core.system_settings import SystemSettings
    dlg = SystemSettingsDialog(None, ai_panel=None, start_page=AI_PAGE_INDEX, llm_base_dir=str(base_dir))
    orig_mgr_settings = dlg.manager.settings
    try:
        dlg.manager.settings = SystemSettings(translate_engine="builtin", translate_builtin_model="gemma-4-e2b")
        dlg._load_page_values(AI_PAGE_INDEX)
        dlg._switch_ai_type(3)
        assert dlg.seg_llm_source.group.checkedId() == 0
        assert dlg._llm_local_row.isHidden() is False
        assert dlg._llm_local_perf_card.isHidden() is False
        assert all(r.isHidden() for r in dlg._llm_api_rows)
        p_idx = dlg.cmb_tr_engine.findData("provider")
        assert p_idx >= 0 and dlg.cmb_tr_engine.view().isRowHidden(p_idx) is True

        dlg.seg_llm_source.group.button(1).click()
        assert dlg.cmb_llm_provider.findData("builtin") == -1
        assert dlg.cmb_tr_engine.currentData() == "provider"
        assert dlg._llm_local_row.isHidden() is True
        assert dlg._llm_local_perf_card.isHidden() is True
        # Mặc định LM Studio: hiện Địa chỉ Server, ẩn API Key không cần thiết
        assert dlg._llm_provider_row.isHidden() is False
        assert dlg._llm_url_row.isHidden() is False
        assert dlg._llm_key_row.isHidden() is True
        assert dlg._llm_test_row.isHidden() is False

        # Chọn Google Gemini (Cloud): ẩn Base URL chuẩn, hiện API key + dropdown model Gemini
        dlg.cmb_llm_provider.setCurrentIndex(dlg.cmb_llm_provider.findData("gemini"))
        assert dlg._llm_url_row.isHidden() is True
        assert dlg._llm_key_row.isHidden() is False
        assert dlg.txt_llm_model.text() == "gemini-2.5-flash"
        assert dlg.txt_llm_model.count() >= 3

        dlg.seg_llm_source.group.button(0).click()
        assert str(dlg.cmb_tr_engine.currentData() or "").startswith("builtin")
        assert dlg._llm_local_row.isHidden() is False
        assert dlg._llm_local_perf_card.isHidden() is False
        assert all(r.isHidden() for r in dlg._llm_api_rows)
    finally:
        dlg.manager.settings = orig_mgr_settings
        dlg.close()
        dlg.deleteLater()
        _app.processEvents()


def test_stt_api_offline_auto_fallback_to_local(tmp_path, monkeypatch):
    import numpy as np
    import pytest
    from src.core.types import ProcessingOptions, TranscriptionInfo, TranscriptionSegment
    from src.engines import model_manager as mm
    from src.engines import remote_speech_engine as rse

    # 1. Tạo thư mục model local giả (Whisper tiny) trên đường dẫn có dấu tiếng Việt
    models_root = tmp_path / "Mô hình Cục bộ"
    fake_whisper_dir = models_root / "ctranslate2" / "Whisper_v3" / "tiny"
    fake_whisper_dir.mkdir(parents=True, exist_ok=True)
    (fake_whisper_dir / "model.bin").write_bytes(b"stub")

    monkeypatch.setattr(rse.RemoteSpeechEngine, "_resolve_models_dir", staticmethod(lambda: str(models_root)))

    # 2. Giả lập mất mạng ở httpx.Client.post -> ConnectError
    class _OfflineClient:
        def __init__(self, timeout=None):
            self.timeout = timeout

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, **kwargs):
            raise rse.httpx.ConnectError("Network unreachable")

    monkeypatch.setattr(rse.httpx, "Client", _OfflineClient)

    fallback_called = {}

    class _FakeLocalEngine:
        def transcribe(self, audio_path, opts, on_progress=None, cancel_event=None):
            fallback_called["model_size"] = opts.model_size
            return [TranscriptionSegment(start=0.0, end=1.0, text="Chạy local dự phòng")], TranscriptionInfo(
                language="vi", duration=1.0
            )

        def release(self):
            pass

    orig_get_engine = mm.ModelManager.get_engine

    def _patched_get_engine(self, raw_key):
        if str(raw_key).lower().startswith("api:"):
            return orig_get_engine(self, raw_key)
        fallback_called["requested_raw_key"] = raw_key
        return _FakeLocalEngine()

    monkeypatch.setattr(mm.ModelManager, "get_engine", _patched_get_engine)

    engine = rse.RemoteSpeechEngine()
    notes = []
    segs, info = engine.transcribe(
        np.zeros(1600, dtype=np.float32),
        ProcessingOptions(
            model_size="api:groq",
            stt_api_provider="groq",
            stt_api_base_url="https://api.groq.com/openai/v1",
            stt_api_model="whisper-large-v3-turbo",
            stt_api_key="gsk-test",
        ),
        on_progress=lambda m, _p=None: notes.append(m),
    )
    assert len(segs) == 1 and segs[0].text == "Chạy local dự phòng"
    assert str(fake_whisper_dir) == fallback_called["model_size"]
    assert any("tự động chuyển sang mô hình local" in n for n in notes)

    # 3. Khi máy trống không có model local nào -> báo lỗi rõ ràng
    empty_models = tmp_path / "EmptyModels"
    empty_models.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(rse.RemoteSpeechEngine, "_resolve_models_dir", staticmethod(lambda: str(empty_models)))
    with pytest.raises(RuntimeError, match="dự phòng"):
        engine.transcribe(
            np.zeros(1600, dtype=np.float32),
            ProcessingOptions(
                model_size="api:groq",
                stt_api_provider="groq",
                stt_api_base_url="https://api.groq.com/openai/v1",
                stt_api_model="whisper-large-v3-turbo",
                stt_api_key="gsk-test",
            ),
        )


def test_stt_source_persists_and_cached_dialog_reopen_works(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication
    from src.engines import remote_speech_engine as rse
    from src.ui.components.system_settings_dialog import AI_PAGE_INDEX, SystemSettingsDialog
    from src.ui.panels.whisper_panel import WhisperPanel

    base_dir = tmp_path / "persisted_cfg"
    base_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(WhisperPanel, "_stt_config_base_dir", staticmethod(lambda: str(base_dir)))

    _app = QApplication.instance() or QApplication([])
    wp1 = WhisperPanel(available_models={})
    try:
        wp1.seg_stt_source.group.button(1).click()
        wp1.txt_stt_api_key.setText("gsk-persist-restart")
        assert wp1.save_stt_api_config() is True
    finally:
        wp1.close()
        wp1.deleteLater()
        _app.processEvents()

    # 1. Mở WhisperPanel mới hoàn toàn (giống khởi động lại app) -> giữ nguồn Dùng API bất chấp preset mặc định
    wp2 = WhisperPanel(available_models={})
    dlg = SystemSettingsDialog(None, ai_panel=wp2, start_page=AI_PAGE_INDEX, llm_base_dir=str(base_dir))
    try:
        assert wp2.seg_stt_source.group.checkedId() == 1
        assert wp2.txt_stt_api_key.text() == "gsk-persist-restart"

        # 2. Sửa nháp key rồi Hủy (reject) -> phải hoàn nguyên đúng key trên đĩa và không khóa vĩnh viễn nút Kiểm tra kết nối
        wp2.txt_stt_api_key.setText("gsk-unsaved-dirty")
        dlg.reject()
        assert wp2.txt_stt_api_key.text() == "gsk-persist-restart"

        dlg.prepare_open(AI_PAGE_INDEX)
        stale_stt_seq = wp2._stt_api_probe_seq - 1
        wp2._on_stt_api_test_done((True, "stale", []), seq=stale_stt_seq)
        assert "stale" not in wp2.lbl_stt_api_status.text()

        wp2._on_stt_api_test_done((True, "STT Live OK", ["whisper-large-v3-turbo"]), seq=wp2._stt_api_probe_seq)
        assert "STT Live OK" in wp2.lbl_stt_api_status.text()
        assert wp2.btn_stt_api_test.isEnabled() is True

        dlg._on_llm_api_test_done((True, "LLM Live OK", ["gemini-2.5-flash"]), seq=dlg._llm_probe_seq)
        assert "LLM Live OK" in dlg.lbl_llm_status.text()
        assert dlg.btn_llm_api_test.isEnabled() is True

        # 3. Đổi về Local không có key cũng vẫn lưu stt_source="local" an toàn
        wp2.seg_stt_source.group.button(0).click()
        assert wp2.save_stt_api_config() is True
        assert rse.load_stt_api_config(str(base_dir))["stt_source"] == "local"
    finally:
        dlg.close()
        dlg.deleteLater()
        wp2.close()
        wp2.deleteLater()
        _app.processEvents()


def test_tinyasr_catalog_family_and_unicode_dir_scan(tmp_path):
    """TinyASR được đăng ký đầy đủ trong ModelManager, nhận diện đường dẫn tiếng Việt có khoảng trắng và hiển thị đúng UI."""
    from src.engines import model_manager as mm
    from src.engines.tinyasr_engine import (
        TinyASREngine,
        _match_pack_language,
        _piece_words_to_segment,
        is_tinyasr_dir,
    )

    assert any(fid == "tinyasr" for fid, _ in mm.STT_FAMILIES)
    assert mm.classify_stt_family("TinyASR - TinyASR - vi") == "tinyasr"
    assert "TinyASR" in mm.ModelManager.abstract_display_name("TinyASR - TinyASR - vi")

    vi_spec = mm.get_stt_model_spec("tinyasr-vi")
    assert vi_spec["family"] == "tinyasr"
    assert vi_spec["engine_label"] == "TinyASR"
    assert vi_spec["repo_id"] == "TelegramMessenger/TinyASR"

    en_spec = mm.get_stt_model_spec("tinyasr-en-es-it-pt")
    assert en_spec["family"] == "tinyasr"
    assert any("tinylid.bin.gz" in local for _r, local, _s in en_spec["files"])
    all_tiny = [m for m in mm.list_builtin_stt_models() if m["family"] == "tinyasr"]
    assert len(all_tiny) == 38
    assert mm.get_stt_model_spec("tinyasr-th-lo")["raw_key"] == "TinyASR - TinyASR - th-lo"

    caps = mm.capabilities_for_selection("catalog:tinyasr-vi")
    assert caps.provides_word_timestamps is True
    assert caps.supports_language_probe is True
    assert caps.supports_language_regions is True
    assert caps.needs_vad_chunking is False
    assert caps.supports_beam_decoding is True
    assert caps.supports_initial_prompt is True
    assert caps.supports_gpu_acceleration is False

    # Kiểm tra quét thư mục có dấu tiếng Việt + khoảng trắng
    models_root = tmp_path / "thư mục mô hình"
    pack_dir = models_root / "tinyasr" / "TinyASR" / "vi"
    pack_dir.mkdir(parents=True)
    (pack_dir / "vi.tzf.gz").write_bytes(b"fake")
    assert is_tinyasr_dir(str(pack_dir)) is True
    assert is_tinyasr_dir(str(tmp_path / "không tồn tại")) is False

    mgr = mm.ModelManager(models_dir=str(models_root))
    found = mgr.scan_available_models()
    assert "TinyASR - TinyASR - vi" in found
    assert mm.ModelManager.spec_for_model(str(pack_dir)).label == "TinyASR"
    assert isinstance(mm.ModelManager.spec_for_model(str(pack_dir)).create(), TinyASREngine)

    # Kiểm tra khớp ngôn ngữ gói TinyASR
    assert _match_pack_language("VI", ["vi"]) == "vi"
    assert _match_pack_language("zh-CN", ["zh"]) == "zh"
    assert _match_pack_language("en-US", ["en", "es", "it", "pt"]) == "en"
    assert _match_pack_language("auto", ["en", "es"]) is None
    assert _match_pack_language("fr", ["vi"]) is None

    # Kiểm tra ghép Word & dấu câu từ output JSON của tinyasr_file_next
    seg = _piece_words_to_segment([
        {"text": "Xin", "start": 0.1, "end": 0.3},
        {"text": "chào", "start": 0.32, "end": 0.6},
        {"text": ",", "start": 0.6, "end": 0.65, "join": True},
        {"text": "Việt", "start": 0.7, "end": 0.9},
        {"text": "Nam!", "start": 0.92, "end": 1.2},
    ])
    assert seg is not None
    assert seg.text == "Xin chào, Việt Nam!"
    assert [w.word for w in seg.words] == ["Xin", "chào,", "Việt", "Nam!"]
    assert seg.start == 0.1 and seg.end == 1.2
    assert _piece_words_to_segment([]) is None
    assert _piece_words_to_segment([{"text": "\n", "start": 0.0, "end": 0.0, "join": True}]) is None


def test_tinyasr_engine_edge_cases_and_live_dll(tmp_path):
    """Kiểm tra nhánh biên (cancel, thiếu tệp, audio rỗng) và nạp thật `tinyasr.dll` khi có sẵn trên máy."""
    import os
    import threading
    import numpy as np
    import pytest
    from src.core.types import ProcessingOptions
    from src.engines.base_engine import TranscriptionCancelled
    from src.engines.tinyasr_engine import TinyASREngine, resolve_tinyasr_dll

    engine = TinyASREngine()
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(TranscriptionCancelled):
        engine.transcribe(np.zeros(1600, dtype=np.float32), ProcessingOptions(model_size=str(tmp_path)), cancel_event=cancel)

    with pytest.raises(FileNotFoundError):
        engine.transcribe(np.zeros(1600, dtype=np.float32), ProcessingOptions(model_size=str(tmp_path / "missing")))

    # Nếu đã có tinyasr.dll và gói vi.tzf.gz trong models/ thì chạy kiểm chứng thật
    dll = resolve_tinyasr_dll()
    vi_dir = os.path.join(os.getcwd(), "models", "tinyasr", "TinyASR", "vi")
    if dll and os.path.isfile(os.path.join(vi_dir, "vi.tzf.gz")):
        segs, info = engine.transcribe(
            np.zeros(16000, dtype=np.float32),
            ProcessingOptions(model_size=vi_dir, language_code="vi", cpu_threads=2),
        )
        assert info.language == "vi"
        assert info.duration == 1.0
        assert list(segs) == []
        # Audio rỗng
        empty_segs, empty_info = engine.transcribe(
            np.zeros(0, dtype=np.float32),
            ProcessingOptions(model_size=vi_dir, language_code="vi", cpu_threads=2),
        )
        assert list(empty_segs) == []
        assert empty_info.duration == 0.0
        engine.release()
        engine.release()  # gọi lại lần 2 vẫn an toàn


def test_tinyasr_mixed_language_routing_and_valley_snap(tmp_path):
    """Kiểm tra quét gói anh em, gộp EN vào VI, lọc đảo nhiễu ngắn và hít biên về tâm khe nghỉ."""
    import numpy as np
    from src.engines.tinyasr_engine import (
        _snap_region_boundaries_to_valleys,
        _windows_to_language_regions,
        discover_sibling_packs,
    )

    root = tmp_path / "mô hình" / "TinyASR"
    for pack in ("vi", "zh", "en-fa", "en-es-it-pt"):
        d = root / pack
        d.mkdir(parents=True)
        (d / f"{pack}.tzf.gz").write_bytes(b"fake")

    siblings = discover_sibling_packs(str(root / "vi"))
    assert siblings["vi"].endswith("vi")
    assert siblings["zh"].endswith("zh")
    # Tiếng Anh phải ưu tiên gói chuẩn en-es-it-pt thay vì en-fa
    assert siblings["en"].endswith("en-es-it-pt")

    # Cửa sổ trượt mô phỏng VI + EN + ZH + 1 nhiễu TH ngắn (p=0.60)
    preds = [
        (0.0, 1.4, "vi", 0.95),
        (1.0, 2.4, "vi", 0.92),
        (2.0, 3.4, "en", 0.88),     # gộp vào vi (EN-tolerant)
        (3.5, 4.9, "vi", 0.91),
        (5.6, 7.0, "zh-Hans", 0.97),
        (6.0, 7.4, "zh-Hans", 0.96),
        (6.4, 7.8, "zh-Hans", 0.94),
        (7.5, 8.9, "vi", 0.93),
        (9.0, 10.4, "th", 0.60),    # nhiễu ngắn <1s, p<0.85 -> phải bị lọc
        (10.0, 11.4, "vi", 0.94),
    ]
    regions = _windows_to_language_regions(preds, total_sec=12.0, bin_sec=0.35)
    langs_seq = [lg for _s, _e, lg in regions]
    assert langs_seq == ["vi", "zh", "vi"]

    # Hít biên về tâm khoảng lặng phẳng [6.20s..6.80s] giữa 2 khối tiếng ồn lớn
    sr = 16000
    sig = np.full(sr * 10, 0.5, dtype=np.float32)
    sig[int(6.2 * sr): int(6.8 * sr)] = 0.0
    snapped = _snap_region_boundaries_to_valleys(sig, [(0, 6950, "vi"), (6950, 10000, "zh")], sr=sr, search_ms=750)
    assert len(snapped) == 2
    assert 6350 <= snapped[0][1] <= 6650
    assert snapped[1][0] == snapped[0][1]


def test_whisper_panel_removes_language_combo_and_defaults_auto_multilingual():
    """WhisperPanel bỏ ô chọn Ngôn ngữ gốc và luôn bật mặc định tự động nhận diện + xử lý đa ngôn ngữ."""
    from PySide6.QtWidgets import QApplication
    from src.ui.panels.whisper_panel import WhisperPanel

    _app = QApplication.instance() or QApplication([])
    wp = WhisperPanel(available_models={})
    try:
        assert not hasattr(wp, "combo_lang")
        cfg = wp.get_config()
        assert cfg["language_code"] is None
        assert cfg["auto_vad_language"] is True
        assert cfg["multilingual"] is False

        # Nạp preset cũ có language_code='vi' hoặc multilingual=True -> UI bỏ qua và vẫn xuất cấu hình tự động đa ngôn ngữ
        wp._apply_config_to_ui({"language_code": "vi", "multilingual": True})
        cfg2 = wp.get_config()
        assert cfg2["language_code"] is None
        assert cfg2["auto_vad_language"] is True
        assert cfg2["multilingual"] is False

        # Vẫn giữ tương thích khi caller ngoài truyền ngôn ngữ tường minh vào VM
        from src.core.types import LANGUAGES
        vi_label = next(k for k, v in LANGUAGES.items() if v == "vi")
        explicit = wp.vm.build_processing_config({"language": vi_label})
        assert explicit["language_code"] == "vi"
        assert explicit["auto_vad_language"] is False
    finally:
        wp.close()
        wp.deleteLater()
        _app.processEvents()


def test_vad_settings_moved_to_ai_vad_tab_and_synced_with_whisper_panel(tmp_path, monkeypatch):
    """Toàn bộ cài đặt VAD (bật/tắt, chọn/tải model, ngưỡng, silence, pad) nằm ở tab 'Lọc thoại (VAD)' và đồng bộ 2 chiều."""
    import json
    from PySide6.QtWidgets import QApplication
    from src.core.system_settings import SystemSettings, SystemSettingsManager
    from src.ui.components.system_settings_dialog import AI_PAGE_INDEX, SystemSettingsDialog
    from src.ui.panels.whisper_panel import WhisperPanel

    cfg_path = tmp_path / "cfg" / "system_settings.json"
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    # Tương thích cài đặt cũ chưa có stt_vad_config
    cfg_path.write_text('{"show_info_toasts": false}', encoding="utf-8")

    mgr = SystemSettingsManager()
    orig_path = mgr.config_path
    orig_settings = mgr.settings
    monkeypatch.setattr(mgr, "config_path", str(cfg_path))
    monkeypatch.setattr(mgr, "settings", SystemSettings())
    mgr.load()
    assert mgr.settings.stt_vad_config["enabled"] is False
    assert mgr.settings.stt_vad_config["model"] == "firered"

    app = QApplication.instance() or QApplication([])
    wp = WhisperPanel(available_models={})
    dlg = SystemSettingsDialog(None, ai_panel=wp, start_page=AI_PAGE_INDEX, llm_base_dir=str(tmp_path))
    try:
        assert not hasattr(wp, "sec_vad")
        assert hasattr(dlg, "chk_ai_vad_enabled")
        assert hasattr(dlg, "cmb_ai_vad_model") and dlg.cmb_ai_vad_model.count() >= 2
        assert hasattr(dlg, "spin_ai_vad_threshold")
        assert hasattr(dlg, "spin_ai_vad_silence")
        assert hasattr(dlg, "spin_ai_vad_pad")

        # Mặc định tắt -> 3 ô thông số lọc bị khoá
        assert dlg.chk_ai_vad_enabled.isChecked() is False
        assert dlg.spin_ai_vad_threshold.isEnabled() is False

        # Bật VAD + chọn Silero + chỉnh tham số -> đồng bộ ngay vào WhisperPanel & lưu xuống đĩa
        dlg.chk_ai_vad_enabled.setChecked(True)
        assert dlg.spin_ai_vad_threshold.isEnabled() is True
        idx_silero = dlg.cmb_ai_vad_model.findData("silero")
        dlg.cmb_ai_vad_model.setCurrentIndex(idx_silero)
        dlg.spin_ai_vad_threshold.setValue(0.65)
        dlg.spin_ai_vad_silence.setValue(250)
        dlg.spin_ai_vad_pad.setValue(150)

        wcfg = wp.get_config()
        assert wcfg["vad_filter"] is True
        assert wcfg["vad_model"] == "silero"
        assert abs(wcfg["vad_threshold"] - 0.65) < 1e-6
        assert wcfg["vad_min_silence_duration_ms"] == 250
        assert wcfg["speech_pad_ms"] == 150

        dlg._action_save()
        saved = json.loads(cfg_path.read_text(encoding="utf-8"))
        assert saved["stt_vad_config"] == {
            "enabled": True,
            "model": "silero",
            "threshold": 0.65,
            "min_silence_ms": 250,
            "speech_pad_ms": 150,
        }
    finally:
        dlg.close()
        dlg.deleteLater()
        wp.close()
        wp.deleteLater()
        app.processEvents()
        mgr.config_path = orig_path
        mgr.settings = orig_settings


def test_tinyasr_filters_short_highconf_noise_keeps_sustained_en_and_caches_long_scan(tmp_path):
    """Kiểm tra TinyLID lọc đảo nhiễu 1-2 bin, giữ tiếng Anh dài >=3.5s và quét đủ file >45s có cache."""
    import numpy as np
    from src.engines.tinyasr_engine import (
        TinyASREngine,
        _filter_short_regions_post_snap,
        _windows_to_language_regions,
    )
    from src.core.types import ProcessingOptions

    preds = [
        *[(0.35 * i, 1.4 + 0.35 * i, "vi", 0.96) for i in range(8)],
        # Đảo nhiễu 'lo' 1 bin & 'km' 2 bin dù conf >= 0.85 vẫn phải bị loại
        (3.5, 4.9, "lo", 0.89),
        (6.0, 7.4, "km", 0.92),
        (6.7, 8.1, "km", 0.72),
        # Cụm EN ngắn (~1.05s) -> gộp vào 'vi'
        (9.0, 10.4, "en", 0.90),
        (9.35, 10.75, "en", 0.91),
        (9.70, 11.10, "en", 0.88),
        *[(11.5 + 0.35 * i, 12.9 + 0.35 * i, "vi", 0.95) for i in range(8)],
        # Cụm EN dài (~3.85s >= 3.5s) -> giữ thành vùng 'en' riêng
        *[
            (15.0 + 0.35 * i, 16.4 + 0.35 * i, "en", 0.95)
            for i in range(11)
        ],
        *[(19.5 + 0.35 * i, 20.9 + 0.35 * i, "vi", 0.96) for i in range(6)],
    ]
    regions = _windows_to_language_regions(preds, total_sec=22.0, bin_sec=0.35)
    assert [lg for _s, _e, lg in regions] == ["vi", "en", "vi"]
    assert (regions[1][1] - regions[1][0]) >= 3500

    # Hậu kiểm sau hít biên: đảo co xuống <850ms phải bị gộp về ngôn ngữ chủ đạo
    post = _filter_short_regions_post_snap([(0, 10000, "vi"), (10000, 10580, "km"), (10580, 20000, "vi")])
    assert post == [(0, 20000, "vi")]

    # Kiểm tra probe_languages trên file dài >45s không cắt xuống 12 cửa sổ & tái sử dụng cache cho detect_language_regions
    root = tmp_path / "mô hình" / "TinyASR"
    for p in ("vi", "zh"):
        d = root / p
        d.mkdir(parents=True)
        (d / f"{p}.tzf.gz").write_bytes(b"fake")
    eng = TinyASREngine()
    calls = {"max_win": [], "detect": 0}
    orig_ensure_lid = eng._ensure_lid_locked
    eng._ensure_lid_locked = lambda *_a, **_kw: 123  # mock handle

    def _fake_detect(_lh, _slice, _cand):
        calls["detect"] += 1
        return "zh" if len(calls["max_win"]) == 0 and 60 <= calls["detect"] <= 68 else "vi", 0.95

    eng._detect_lid_window_locked = _fake_detect
    audio = np.full(16000 * 60, 0.2, dtype=np.float32)  # 60s > 45s
    opts = ProcessingOptions(model_size=str(root / "vi"))

    probed = eng.probe_languages(audio, opts)
    first_count = calls["detect"]
    assert first_count > 50  # Quét dày cả file 60s thay vì 12 cửa sổ
    assert any(lg == "zh" for _s, _e, lg, _p in probed)

    regs = eng.detect_language_regions(audio, opts)
    assert calls["detect"] == first_count  # Cache hit tuyệt đối cho bước phân vùng ngay sau đó
    assert any(lg == "zh" for _s, _e, lg in regs)


def test_whisper_engine_prefers_tinylid_and_falls_back_to_8s_windows(monkeypatch):
    """WhisperEngine ưu tiên TinyLID khi khả dụng và giữ fallback cửa sổ <=8s nếu thiếu TinyLID."""
    import numpy as np
    from src.engines.whisper_engine import WhisperEngine
    from src.core.types import ProcessingOptions

    we = WhisperEngine()
    sample = np.full(16000 * 6, 0.2, dtype=np.float32)

    class _StubScanner:
        def detect_language_regions(self, *_a, **_kw):
            return [(0, 3000, "vi"), (3000, 6000, "zh")]

        def probe_languages(self, *_a, **_kw):
            return [(0.0, 1.4, "vi", 0.96), (3.0, 4.4, "zh", 0.95)]

    we._tinylid_checked = True
    we._tinylid_scanner = _StubScanner()
    we._tinylid_dir = "fake_lid"
    assert we.detect_language_regions(sample, ProcessingOptions()) == [(0, 3000, "vi"), (3000, 6000, "zh")]
    assert [r[2] for r in we.probe_languages(sample, ProcessingOptions())] == ["vi", "zh"]

    # Khi thiếu TinyLID -> fallback chia đoạn thoại <= 8.0s thay vì 25.0s
    we._tinylid_scanner = None
    we._tinylid_dir = None
    seen_wins = []
    monkeypatch.setattr(we, "_detect_vad_intervals", lambda *_a, **_kw: [(0.0, 20.0)])
    monkeypatch.setattr(
        we,
        "_detect_on_windows",
        lambda _a, wins, *_r, **_kw: seen_wins.extend(wins) or [(s, e, "vi", 0.95) for s, e in wins],
    )
    regs_fb = we.detect_language_regions(np.full(16000 * 20, 0.2, dtype=np.float32), ProcessingOptions())
    assert all((e - s) <= 8.0 + 1e-6 for s, e in seen_wins)
    assert regs_fb == [(0, 20000, "vi")]


def test_tinylid_edge_cases_unicode_path_cancel_and_release(tmp_path):
    """Kiểm tra các nhánh biên: đường dẫn tiếng Việt có dấu, cancel_event, mảng rỗng và giải phóng tài nguyên."""
    import threading
    import numpy as np
    from src.engines.tinyasr_engine import (
        TinyASREngine,
        _filter_short_regions_post_snap,
        _windows_to_language_regions,
        find_default_tinylid_dir,
    )
    from src.engines.whisper_engine import WhisperEngine
    from src.engines.base_engine import TranscriptionCancelled
    from src.core.types import ProcessingOptions, RuntimePaths

    assert _windows_to_language_regions([], total_sec=10.0) == []
    assert _filter_short_regions_post_snap([]) == []

    # Đường dẫn tiếng Việt có dấu + khoảng trắng khi dò TinyLID
    vn_dir = tmp_path / "Thư mục tiếng Việt" / "tinyasr" / "TinyASR" / "gói thử"
    vn_dir.mkdir(parents=True)
    (vn_dir / "tinylid.bin.gz").write_bytes(b"fake")
    orig_detect = RuntimePaths.detect
    try:
        RuntimePaths.detect = staticmethod(lambda: RuntimePaths(app_dir=str(tmp_path), model_dir=str(tmp_path / "Thư mục tiếng Việt")))
        # Khi không có tinyasr.dll cạnh gói hoặc src/_native -> xử lý an toàn không văng lỗi
        resolved = find_default_tinylid_dir()
        assert resolved is None or "tinyasr" in resolved.lower()
    finally:
        RuntimePaths.detect = orig_detect

    # Hủy giữa chừng bằng cancel_event
    ev = threading.Event()
    ev.set()
    we = WhisperEngine()
    try:
        we.probe_languages(np.zeros(16000, dtype=np.float32), ProcessingOptions(), cancel_event=ev)
        assert False, "Phải ném TranscriptionCancelled"
    except TranscriptionCancelled:
        pass

    # Giải phóng tài nguyên scanner TinyLID khi gọi release()
    released = {"done": False}

    class _DummyLid:
        def release(self):
            released["done"] = True

    ta = TinyASREngine()
    ta._lid_scan_cache[("k",)] = [(0.0, 1.0, "vi", 0.9)]
    ta.release()
    assert len(ta._lid_scan_cache) == 0

    we._tinylid_checked = True
    we._tinylid_scanner = _DummyLid()
    we._tinylid_dir = "fake"
    we.release()
    assert released["done"] is True and we._tinylid_scanner is None


def test_whisper_panel_defaults_to_tinyasr_and_recovers_missing_whisper_preset():
    """Khi không có model Whisper trên máy hoặc preset cũ trỏ tới Whisper đã xóa, UI mặc định chọn TinyASR vi."""
    from PySide6.QtWidgets import QApplication
    from src.engines import model_manager as mm
    from src.ui.panels.whisper_panel import WhisperPanel

    assert mm.STT_FAMILIES[0][0] == "tinyasr"

    _app = QApplication.instance() or QApplication([])
    avail = {
        "TinyASR - TinyASR - zh": {"path": "/models/tinyasr/TinyASR/zh"},
        "TinyASR - TinyASR - vi": {"path": "/models/tinyasr/TinyASR/vi"},
    }
    wp = WhisperPanel(available_models=avail)
    try:
        # Preset cũ trỏ tới model Whisper đã bị xóa -> phải tự rơi về TinyASR - TinyASR - vi
        wp._apply_config_to_ui({"model_label": "CTranslate2 - Whisper_v3 - large-turbo-v3", "model_size": "/deleted"})
        assert wp.combo_stt_family.currentData() == "tinyasr"
        assert wp.combo_models.currentData() == "TinyASR - TinyASR - vi"
    finally:
        wp.close()
        wp.deleteLater()
        _app.processEvents()


def test_onnx_gpu_unlock_auto_device_dml_options_and_silero_vad(tmp_path, monkeypatch):
    """Mở khóa GPU cho các ONNX engine (auto/cuda -> GPU, cpu -> CPU), DirectML tắt mem_pattern, giữ nguyên TinyASR CPU."""
    import json
    from types import SimpleNamespace
    import onnxruntime as ort
    from src.core.types import ProcessingOptions
    from src.engines import ort_providers
    from src.engines.firered_vad import SileroVadEngine
    from src.engines.onnx_asr_engine import OnnxMoonshineEngine, OnnxSenseVoiceEngine
    from src.engines.tinyasr_engine import TinyASREngine

    # 1. resolve_prefer_gpu
    for val in (None, "", "auto", "cuda", "dml"):
        assert ort_providers.resolve_prefer_gpu(val) is True
    for val in ("cpu", " CPU "):
        assert ort_providers.resolve_prefer_gpu(val) is False

    # 2. DirectML options (enable_mem_pattern=False, ORT_SEQUENTIAL) + fallback CPU khi DML lỗi
    monkeypatch.setattr(ort, "get_available_providers", lambda: ["DmlExecutionProvider", "CPUExecutionProvider"])
    assert ort_providers.is_gpu_provider_available() is True

    captured_calls = []

    class _FakeSess:
        def __init__(self, prov):
            self._prov = prov

        def get_providers(self):
            return [self._prov]

    def _fake_infer_session(model_path, sess_options=None, providers=None):
        captured_calls.append((providers, sess_options))
        if providers and providers[0] == "DmlExecutionProvider":
            assert sess_options is not None
            assert sess_options.enable_mem_pattern is False
            assert sess_options.execution_mode == ort.ExecutionMode.ORT_SEQUENTIAL
            if "fail_dml" in model_path:
                raise RuntimeError("DML init error")
            return _FakeSess("DmlExecutionProvider")
        return _FakeSess("CPUExecutionProvider")

    monkeypatch.setattr(ort, "InferenceSession", _fake_infer_session)
    base_opts = ort_providers.build_onnx_session_options(cpu_threads=2)
    sess_ok, prov_ok = ort_providers.create_ort_session("ok.onnx", sess_options=base_opts, prefer_gpu=True, tag="Test")
    assert prov_ok == "DmlExecutionProvider" and sess_ok.get_providers() == ["DmlExecutionProvider"]
    sess_fb, prov_fb = ort_providers.create_ort_session("fail_dml.onnx", sess_options=base_opts, prefer_gpu=True, tag="Test")
    assert prov_fb == "CPUExecutionProvider" and sess_fb.get_providers() == ["CPUExecutionProvider"]

    # 3. SenseVoice & Moonshine: capabilities + device="auto" -> True, device="cpu" -> False & reload
    assert OnnxSenseVoiceEngine.capabilities.supports_gpu_acceleration is True
    assert OnnxMoonshineEngine.capabilities.supports_gpu_acceleration is True

    ort_calls = []

    class _DummyOnnxSess:
        def get_modelmeta(self):
            return SimpleNamespace(custom_metadata_map={})

    def _fake_create_ort(model_path, sess_options=None, prefer_gpu=True, tag="ORT"):
        ort_calls.append((tag, prefer_gpu))
        return _DummyOnnxSess(), ("DmlExecutionProvider" if prefer_gpu else "CPUExecutionProvider")

    monkeypatch.setattr(ort_providers, "create_ort_session", _fake_create_ort)

    sv_dir = tmp_path / "sensevoice"
    sv_dir.mkdir()
    (sv_dir / "model.int8.onnx").write_bytes(b"fake")
    (sv_dir / "tokens.txt").write_text("0 <unk>\n", encoding="utf-8")
    sv = OnnxSenseVoiceEngine()
    sv._ensure_loaded(str(sv_dir), ProcessingOptions(device="auto", cpu_threads=2))
    sv._ensure_loaded(str(sv_dir), ProcessingOptions(device="cpu", cpu_threads=2))
    assert ("SenseVoiceONNX", True) in ort_calls and ("SenseVoiceONNX", False) in ort_calls

    ms_dir = tmp_path / "moonshine"
    ms_dir.mkdir()
    (ms_dir / "encoder_model_int8.onnx").write_bytes(b"fake")
    (ms_dir / "decoder_model_int8.onnx").write_bytes(b"fake")
    (ms_dir / "config.json").write_text(json.dumps({"bos_token_id": 1, "eos_token_id": 2}), encoding="utf-8")
    (ms_dir / "tokenizer.json").write_text("{}", encoding="utf-8")
    import tokenizers
    monkeypatch.setattr(tokenizers.Tokenizer, "from_file", staticmethod(lambda _p: SimpleNamespace()))
    ms = OnnxMoonshineEngine()
    ms._ensure_loaded(str(ms_dir), ProcessingOptions(device="auto", cpu_threads=2))
    ms._ensure_loaded(str(ms_dir), ProcessingOptions(device="cpu", cpu_threads=2))
    assert ("MoonshineEnc", True) in ort_calls and ("MoonshineEnc", False) in ort_calls

    # 4. SileroVadEngine mặc định prefer_gpu=True, ép False khi tắt
    vad_dir = tmp_path / "silero"
    vad_dir.mkdir()
    (vad_dir / "silero_vad.onnx").write_bytes(b"fake")
    svad_gpu = SileroVadEngine()
    assert svad_gpu._prefer_gpu is True
    svad_gpu._ensure_loaded(model_dir=str(vad_dir))
    svad_cpu = SileroVadEngine(prefer_gpu=False)
    svad_cpu._ensure_loaded(model_dir=str(vad_dir))
    assert ("SileroVAD", True) in ort_calls and ("SileroVAD", False) in ort_calls

    # 5. Kiến trúc cố hữu vẫn giữ nguyên CPU
    assert TinyASREngine.capabilities.supports_gpu_acceleration is False







