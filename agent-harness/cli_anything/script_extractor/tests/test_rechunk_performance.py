# -*- coding: utf-8 -*-
"""Kiểm thử hồi quy cho tối ưu hoá tốc độ Rechunk, cấu hình tập trung tại RechunkEngineDialog và gom cửa sổ CTC."""
from __future__ import annotations

import os
from unittest.mock import patch

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMenu

from src.core.system_settings import SystemSettingsManager
from src.core.types import SubtitleBlock, Word
from src.engines.ctc_aligner import CTCForcedAligner
from src.services.subtitle_document_service import SubtitleDocumentService
from src.ui.components.caption_menu import populate_caption_edit_menu
from src.ui.components.system_settings_dialog import SystemSettingsDialog
from src.ui.panels.scripteditor.rechunk_dialog import RechunkEngineDialog


def test_unified_rechunk_config_defaults_and_persistence(tmp_path):
    cfg_path = str(tmp_path / "sys_cfg.json")
    mgr = SystemSettingsManager.__new__(SystemSettingsManager)
    mgr.config_path = cfg_path
    from src.core.system_settings import SystemSettings
    mgr.settings = SystemSettings()

    cfg = mgr.get_rechunk_config(has_audio=True, vad_available=True, mms_available=True)
    assert cfg["mode"] == "smart"
    assert cfg["auto_rechunk_after_generate"] is True
    assert cfg["use_mms_align"] is False
    assert cfg["snap_mode"] == "out"
    assert cfg["snap_gap_ms"] == 800

    assert mgr.save_rechunk_config({
        "mode": "text",
        "max_words": 10,
        "max_chars_per_line": 32,
        "max_lines": 1,
        "use_punctuation": False,
        "snap_mode": "center",
        "snap_gap_ms": 650,
        "auto_rechunk_after_generate": False,
    })
    mgr2 = SystemSettingsManager.__new__(SystemSettingsManager)
    mgr2.config_path = cfg_path
    mgr2.settings = SystemSettings()
    mgr2.load()
    loaded = mgr2.get_rechunk_config(has_audio=True, vad_available=True, mms_available=True)
    assert loaded["mode"] == "text"
    assert loaded["max_words"] == 10
    assert loaded["max_chars_per_line"] == 32
    assert loaded["max_lines"] == 1
    assert loaded["use_punctuation"] is False
    assert loaded["snap_mode"] == "center"
    assert loaded["snap_gap_ms"] == 650
    assert loaded["auto_rechunk_after_generate"] is False


def test_caption_menu_removes_quick_presets_and_keeps_scopes():
    _app = QApplication.instance() or QApplication([])
    menu = QMenu()
    scopes = {
        "selected": {0, 1},
        "selected_label": "2 câu đang chọn",
        "has_in_out": True,
        "in_out": {0, 1, 2},
        "in_out_span": "0.0s – 5.0s",
        "all_count": 5,
    }
    populate_caption_edit_menu(menu, scopes, lambda *_a: None)
    titles = [act.text() for act in menu.actions() if not act.isSeparator()]
    assert not any("Tái cấu trúc nhanh" in t for t in titles)
    rechunk_acts = [act for act in menu.actions() if act.text().startswith("Chia lại câu")]
    assert len(rechunk_acts) == 1
    sub_titles = [a.text() for a in rechunk_acts[0].menu().actions() if not a.isSeparator()]
    assert any("2 câu đang chọn" in t for t in sub_titles)
    assert any("In/Out" in t for t in sub_titles)
    assert any("Toàn bộ" in t for t in sub_titles)


def test_rechunk_dialog_consolidated_aligned_and_settings_clean():
    app = QApplication.instance() or QApplication([])
    sys_dlg = SystemSettingsDialog()
    sys_dlg._ensure_page_built(3)
    assert not hasattr(sys_dlg, "chk_auto_rechunk")
    assert not hasattr(sys_dlg, "cmb_snap_mode")
    assert not hasattr(sys_dlg, "spin_snap_gap")
    sys_dlg.close()
    sys_dlg.deleteLater()
    app.processEvents()

    dlg = RechunkEngineDialog(
        has_audio=True,
        scope_options=[("selected", "2 khối đang chọn"), ("all", "Toàn bộ (5 khối)")],
        default_scope="selected",
    )
    dlg.btn_grp.button(0).setChecked(True)
    dlg.resize(320, dlg.sizeHint().height())
    dlg.show()
    app.processEvents()
    try:
        # Không còn dropdown preset nền tảng trong Chuẩn hiển thị
        assert not hasattr(dlg, "cmb_preset")
        # Đảm bảo toàn bộ placeholder màu QSS dịch hợp lệ qua ThemeManager (vd @{outline_variant})
        from src.ui.theme_manager import theme
        for w in dlg.findChildren(type(dlg._divider(dlg))):
            if w.styleSheet():
                assert "@{" not in theme.translate(w.styleSheet())
        # Các ô nhập bên phải cùng 1 bề rộng thẳng hàng
        ctrls = [dlg.spin_smart_dwell, dlg.spin_smart_drop, dlg.spin_smart_cap, dlg.cmb_snap_mode, dlg.spin_snap_gap]
        xs = {c.mapTo(dlg, c.rect().topLeft()).x() for c in ctrls}
        ws = {c.width() for c in ctrls}
        assert len(xs) == 1
        assert len(ws) == 1
    finally:
        dlg.close()
        dlg.deleteLater()
        app.processEvents()


def test_mms_only_missing_words_skips_already_aligned_blocks(tmp_path):
    wav_path = str(tmp_path / "dummy.wav")
    with open(wav_path, "wb") as f:
        f.write(b"RIFF")

    blocks = [
        SubtitleBlock.from_seconds(
            0.0,
            2.0,
            "Xin chao cac ban",
            words=[
                Word(start=0.0, end=0.4, word="Xin"),
                Word(start=0.4, end=0.8, word="chao"),
                Word(start=0.8, end=1.2, word="cac"),
                Word(start=1.2, end=1.8, word="ban"),
            ],
        ),
        SubtitleBlock.from_seconds(2.2, 4.2, "Day la cau chua co moc tu"),
    ]
    samples = np.zeros(16000 * 5, dtype=np.int16)

    called_texts = []

    class _FakeAligner:
        def __init__(self, *_a, **_kw):
            pass

        @staticmethod
        def is_available(_root):
            return True

        @staticmethod
        def default_model_dir(root):
            return os.path.join(root, "aligner", "mms_fa")

        def align_blocks(self, _audio, subset):
            called_texts.extend(b.text for b in subset)
            return [
                SubtitleBlock.from_seconds(
                    2.2,
                    4.2,
                    subset[0].text,
                    words=[
                        Word(start=2.2, end=2.5, word="Day"),
                        Word(start=2.5, end=2.7, word="la"),
                        Word(start=2.7, end=3.0, word="cau"),
                        Word(start=3.0, end=3.3, word="chua"),
                        Word(start=3.3, end=3.5, word="co"),
                        Word(start=3.5, end=3.8, word="moc"),
                        Word(start=3.8, end=4.1, word="tu"),
                    ],
                )
            ]

    with patch("src.audio.media_io.decode_pcm16_range", return_value=samples), \
         patch("src.engines.ctc_aligner.CTCForcedAligner", _FakeAligner):
        SubtitleDocumentService.rechunk_blocks(
            blocks,
            [wav_path],
            method="smart",
            use_mms_align=True,
            mms_only_missing_words=True,
            auto_snap=False,
        )

    assert called_texts == ["Day la cau chua co moc tu"]


def test_viterbi_align_single_pass_and_grouped_windows():
    T, V = 40, 10
    lp = np.full((T, V), -5.0, dtype=np.float32)
    lp[:15, 1] = -0.1
    lp[15:20, 0] = -0.1
    lp[20:35, 2] = -0.1
    lp[35:, 0] = -0.1
    spans = CTCForcedAligner._viterbi_align(lp, [1, 2], blank_id=0)
    assert len(spans) == 2
    assert spans[0][0] <= spans[0][1] <= spans[1][0] <= spans[1][1]
    assert spans[0][2] > 0.5 and spans[1][2] > 0.5

    aligner = CTCForcedAligner.__new__(CTCForcedAligner)
    aligner._vocab = {c: idx + 1 for idx, c in enumerate("abcdefghijklmnopqrstuvwxyz")}
    aligner._blank_id = 0

    run_calls = []

    def fake_run(_audio, s_pad, e_pad):
        run_calls.append((s_pad, e_pad))
        frames = max(20, int(round((e_pad - s_pad) * 50)))
        mat = np.full((frames, 30), -4.0, dtype=np.float32)
        mat[:, 0] = -0.5
        return mat

    aligner._run_window_log_probs = fake_run
    audio = np.zeros(16000 * 10, dtype=np.float32)
    blocks = [
        SubtitleBlock.from_seconds(0.5, 2.0, "hello world"),
        SubtitleBlock.from_seconds(2.3, 4.0, "test block"),
    ]
    out = aligner.align_blocks(audio, blocks)
    assert len(run_calls) == 1
    assert len(out) == 2
    assert len(out[0].words) == 2
    assert len(out[1].words) == 2
    assert 0.2 <= out[0].words[0].start <= out[0].words[-1].end <= 2.35
    assert 2.0 <= out[1].words[0].start <= out[1].words[-1].end <= 4.35
