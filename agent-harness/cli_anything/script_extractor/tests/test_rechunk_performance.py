# -*- coding: utf-8 -*-
"""Kiểm thử hồi quy cho tối ưu hoá Rechunk, đề mục Cài đặt -> Rechunk duy nhất và gom cửa sổ CTC."""
from __future__ import annotations

import os
from unittest.mock import patch

import numpy as np
from PySide6.QtWidgets import QApplication, QMenu

from src.core.system_settings import SystemSettings, SystemSettingsManager
from src.core.types import SubtitleBlock, Word
from src.engines.ctc_aligner import CTCForcedAligner
from src.services.subtitle_document_service import SubtitleDocumentService
from src.ui.components.caption_menu import populate_caption_edit_menu
from src.ui.components.system_settings_dialog import (
    RECHUNK_PAGE_INDEX,
    SETTINGS_PAGES,
    SYSTEM_PAGE_INDEX,
    SystemSettingsDialog,
)
from src.ui.panels.scripteditor.rechunk_dialog import RechunkEngineDialog
from src.ui.panels.whisper_panel import WhisperPanel
from src.ui.theme import APP_QSS
from src.ui.theme_manager import theme


def test_unified_rechunk_config_defaults_and_persistence(tmp_path):
    cfg_path = str(tmp_path / "sys_cfg.json")
    mgr = SystemSettingsManager.__new__(SystemSettingsManager)
    mgr.config_path = cfg_path
    mgr.settings = SystemSettings()

    cfg = mgr.get_rechunk_config(has_audio=True, vad_available=True, mms_available=True)
    assert cfg["mode"] == "smart"
    assert cfg["auto_rechunk_after_generate"] is True
    assert cfg["use_mms_align"] is False
    assert cfg["offset_start_ms"] == 0
    assert cfg["offset_end_ms"] == 0
    assert cfg["snap_mode"] == "out"
    assert cfg["snap_gap_ms"] == 800

    assert mgr.save_rechunk_config({
        "mode": "text",
        "max_words": 10,
        "max_chars_per_line": 32,
        "max_lines": 1,
        "use_punctuation": False,
        "offset_start_ms": -50,
        "offset_end_ms": 300,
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
    assert loaded["offset_start_ms"] == -50
    assert loaded["offset_end_ms"] == 300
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


def test_single_source_rechunk_settings_page_and_compact_card():
    app = QApplication.instance() or QApplication([])
    if not getattr(theme, "_installed", False):
        theme.install(app, APP_QSS, "light")

    assert SETTINGS_PAGES[RECHUNK_PAGE_INDEX][1] == "Rechunk"

    # 1. WhisperPanel không còn trùng Forced Alignment / Dời điểm đầu-cuối
    ai_panel = WhisperPanel()
    assert not hasattr(ai_panel, "chk_forced_alignment")
    assert not hasattr(ai_panel, "spin_off_start")
    assert not hasattr(ai_panel, "spin_off_end")
    ai_panel.close()
    ai_panel.deleteLater()

    # 2. SystemSettingsDialog: trang Hệ thống sạch, trang Rechunk có đủ thông số thẳng cột
    sys_dlg = SystemSettingsDialog(start_page=RECHUNK_PAGE_INDEX)
    sys_dlg._ensure_page_built(SYSTEM_PAGE_INDEX)
    assert not hasattr(sys_dlg, "chk_auto_rechunk")
    assert not hasattr(sys_dlg, "cmb_snap_mode")
    assert not hasattr(sys_dlg, "spin_snap_gap")

    sys_dlg.resize(900, 680)
    sys_dlg.show()
    app.processEvents()
    try:
        sys_dlg.rc_mode_group.button(0).setChecked(True)
        app.processEvents()
        ctrls = [
            sys_dlg.spin_rc_dwell,
            sys_dlg.spin_rc_drop,
            sys_dlg.spin_rc_cap,
            sys_dlg.spin_rc_off_start,
            sys_dlg.spin_rc_off_end,
            sys_dlg.cmb_rc_snap_mode,
            sys_dlg.spin_rc_snap_gap,
        ]
        xs = {c.mapTo(sys_dlg, c.rect().topLeft()).x() for c in ctrls}
        ws = {c.width() for c in ctrls}
        assert len(xs) == 1
        assert len(ws) == 1

        # Đổi qua lại giữa Nhịp thở / Hiển thị / Ngữ nghĩa: stack đứng đúng trục Y, không nhảy bề rộng, chiều cao co gọn
        from PySide6.QtCore import QEventLoop, QTimer
        scroll = sys_dlg.pages.widget(RECHUNK_PAGE_INDEX)
        body = scroll.widget()
        snapshots = {}
        for mode_idx in (0, 1, 2):
            sys_dlg.rc_mode_group.button(mode_idx).setChecked(True)
            loop = QEventLoop()
            QTimer.singleShot(230, loop.quit)
            loop.exec()
            app.processEvents()
            snapshots[mode_idx] = (
                body.height(),
                sys_dlg._rc_mode_stack.geometry().y(),
                sys_dlg._rc_mode_stack.geometry().height(),
                sys_dlg._rc_mode_stack.width(),
            )
        assert snapshots[0][1] == snapshots[1][1] == snapshots[2][1]
        assert snapshots[0][3] == snapshots[1][3] == snapshots[2][3]
        assert snapshots[0][0] > snapshots[1][0] > snapshots[2][0]
        assert snapshots[0][2] > snapshots[1][2] > snapshots[2][2]
    finally:
        sys_dlg.close()
        sys_dlg.deleteLater()
        app.processEvents()

    # 3. Thẻ Rechunk trong tab Kịch bản gọn nhẹ, không nhân đôi ô cấu hình và phát tín hiệu mở Cài đặt
    dlg = RechunkEngineDialog(
        has_audio=True,
        scope_options=[("selected", "2 khối đang chọn"), ("all", "Toàn bộ (5 khối)")],
        default_scope="selected",
    )
    opened = []
    dlg.open_settings_requested.connect(lambda: opened.append(True))
    dlg.resize(300, dlg.sizeHint().height())
    dlg.show()
    app.processEvents()
    try:
        assert not hasattr(dlg, "cmb_preset")
        assert not hasattr(dlg, "spin_smart_dwell")
        assert dlg.lbl_summary_title.text().strip()
        assert dlg.lbl_summary_detail.text().strip()
        dlg.btn_config.click()
        assert opened == [True]
    finally:
        dlg.close()
        dlg.deleteLater()
        app.processEvents()


def test_rechunk_applies_timestamp_offsets_without_overlap():
    blocks = [
        SubtitleBlock.from_seconds(1.0, 2.0, "Cau mot"),
        SubtitleBlock.from_seconds(2.5, 4.0, "Cau hai"),
    ]
    out, old_n, new_n = SubtitleDocumentService.rechunk_blocks(
        blocks,
        [],
        method="text",
        max_words=15,
        offset_start_ms=-100,
        offset_end_ms=1000,
        auto_snap=False,
    )
    assert old_n == 2 and new_n == 2
    assert out[0].start_ms == 900
    # Không được đè qua đầu khối 2 (2500 - 100 = 2400)
    assert out[0].end_ms == 2400
    assert out[1].start_ms == 2400
    assert out[1].end_ms == 5000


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
