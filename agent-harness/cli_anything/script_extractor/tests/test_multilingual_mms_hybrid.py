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
