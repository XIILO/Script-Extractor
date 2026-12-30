# -*- coding: utf-8 -*-
"""Kiểm thử hồi quy cho tối ưu hoá Rechunk, đề mục Cài đặt -> Rechunk duy nhất và gom cửa sổ CTC."""
from __future__ import annotations

import os
import time
from unittest.mock import patch

import numpy as np
from PySide6.QtCore import QAbstractAnimation
from PySide6.QtWidgets import QApplication, QMenu

from src.core.system_settings import SystemSettings, SystemSettingsManager
from src.core.types import SubtitleBlock, Word
from src.engines.ctc_aligner import CTCForcedAligner
from src.services.subtitle_document_service import SubtitleDocumentService
from src.ui.components.caption_menu import populate_caption_edit_menu
from src.ui.components.system_settings_dialog import (
    RECHUNK_PAGE_INDEX,
    SETTINGS_PAGES,
    SHORTCUTS_PAGE_INDEX,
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
    assert cfg["use_mms_align"] is True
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
        theme.install(app, APP_QSS)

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
        scroll = sys_dlg.pages.widget(RECHUNK_PAGE_INDEX)
        body = scroll.widget()
        stack = sys_dlg._rc_mode_stack

        def wait_stack_animation(timeout_s: float = 3.0) -> None:
            """Chờ animation chuyển trang (165ms) chạy xong — thay cho sleep cứng, hết flaky khi máy tải."""
            deadline = time.monotonic() + timeout_s
            while time.monotonic() < deadline:
                app.processEvents()
                if stack._anim.state() != QAbstractAnimation.Running:
                    return
                time.sleep(0.005)
            raise AssertionError("Animation chuyển trang Rechunk không kết thúc trong 3s")

        snapshots = {}
        for mode_idx in (0, 1, 2):
            sys_dlg.rc_mode_group.button(mode_idx).setChecked(True)
            wait_stack_animation()
            app.processEvents()
            snapshots[mode_idx] = (
                body.height(),
                stack.geometry().y(),
                stack.geometry().height(),
                stack.width(),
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


def test_word_timing_store_upgrades_to_mms_and_attaches(tmp_path, monkeypatch):
    from src.services import word_timing_store

    audio = tmp_path / "clip.wav"
    audio.write_bytes(b"RIFF" + b"\x00" * 2048)
    cache_root = tmp_path / "cache"
    monkeypatch.setattr(word_timing_store, "cache_dir", lambda name: str(cache_root / name))

    # 1. Lưu mốc ban đầu từ Whisper DTW
    whisper_chunks = [{
        "start": 1.0,
        "end": 3.0,
        "text": "Vâng hôm nay đi",
        "words": [
            Word(start=1.0, end=1.4, word="Vâng"),
            Word(start=1.4, end=1.9, word="hôm"),
            Word(start=1.9, end=2.4, word="nay"),
            Word(start=2.4, end=3.0, word="đi"),
        ],
    }]
    word_timing_store.save(str(audio), whisper_chunks, source="whisper")
    _, src1, _ = word_timing_store.load_with_meta(str(audio))
    assert src1 == "whisper"

    # 2. Nâng cấp bằng MMS vào đúng vùng đó -> cache chuyển sang 'mms' và tự nâng cấp khối đang mang mốc 'whisper'
    mms_blk = SubtitleBlock.from_seconds(
        1.1, 2.85, "Vâng hôm nay đi",
        words=[
            Word(start=1.10, end=1.35, word="Vâng"),
            Word(start=1.55, end=1.82, word="hôm"),
            Word(start=1.85, end=2.25, word="nay"),
            Word(start=2.40, end=2.85, word="đi"),
        ],
        words_source="mms",
    )
    assert word_timing_store.update_range(str(audio), [mms_blk], source="mms") is True
    _, src2, ranges2 = word_timing_store.load_with_meta(str(audio))
    assert src2 == "mms" and len(ranges2) == 1

    old_whisper_blk = SubtitleBlock.from_seconds(
        1.0, 3.0, "Vâng hôm nay đi",
        words=whisper_chunks[0]["words"],
        words_source="whisper",
    )
    upgraded = word_timing_store.attach_words([old_whisper_blk], str(audio))
    assert upgraded[0].words_source == "mms"
    assert abs(upgraded[0].words[1].start - 1.55) < 1e-3


def test_split_merge_and_live_text_trim_preserve_exact_word_timestamps():
    from src.ui.viewmodels.script_editor_vm import ScriptEditorViewModel

    _app = QApplication.instance() or QApplication([])
    words = [
        Word(start=1.00, end=1.40, word="Vâng,"),
        Word(start=2.20, end=2.60, word="hôm"),
        Word(start=2.65, end=3.00, word="nay"),
        Word(start=3.10, end=3.50, word="chúng"),
        Word(start=3.55, end=4.00, word="ta"),
        Word(start=4.10, end=4.60, word="đi"),
    ]
    blk = SubtitleBlock.from_seconds(1.00, 4.60, "Vâng, hôm nay chúng ta đi", words=words, words_source="mms")

    # 1. Tách tại con trỏ trước chữ "hôm" (không phải tỷ lệ ký tự!): khối 1 end=1400ms, khối 2 start=2200ms
    split_pos = blk.text.index("hôm")
    parts = SubtitleDocumentService.split_block([blk], 0, cursor_position=split_pos)
    assert len(parts) == 2
    assert parts[0].end_ms == 1400
    assert parts[1].start_ms == 2200
    assert parts[0].words_source == "mms" and len(parts[0].words) == 1
    assert parts[1].words_source == "mms" and len(parts[1].words) == 5

    # 2. Gộp lại bằng Ctrl+J -> giữ nguyên toàn bộ 6 mốc từ + words_source="mms"
    merged_list, focus_idx = SubtitleDocumentService.merge_blocks(parts, {0, 1})
    assert focus_idx == 0 and len(merged_list) == 1
    m = merged_list[0]
    assert m.words is not None and len(m.words) == 6
    assert m.words_source == "mms"
    assert abs(m.words[1].start - 2.20) < 1e-3

    # 3. Sửa tay trên UI: xoá chữ đầu "Vâng," -> start tự dời đúng tới 2200ms (start của "hôm") và phát signal
    vm = ScriptEditorViewModel()
    vm._blocks = [SubtitleBlock.from_dict(m.to_dict())]
    timing_events = []
    vm.single_block_timing_updated.connect(lambda idx, s, e: timing_events.append((idx, s, e)))

    vm.update_block_content_from_ui(0, m.start, m.end, "hôm nay chúng ta đi")
    assert vm.blocks[0].start_ms == 2200
    assert vm.blocks[0].end_ms == 4600
    assert len(vm.blocks[0].words) == 5
    assert timing_events == [(0, 2200, 4600)]

    # 4. Xoá chữ cuối "đi" -> end tự co về 4000ms (end của "ta")
    cur_s, cur_e = vm.blocks[0].start, vm.blocks[0].end
    vm.update_block_content_from_ui(0, cur_s, cur_e, "hôm nay chúng ta")
    assert vm.blocks[0].start_ms == 2200
    assert vm.blocks[0].end_ms == 4000
    assert len(vm.blocks[0].words) == 4

    # 5. Sửa chính tả chữ đầu ("hôm" -> "Hôm") -> KHÔNG bị dời mốc, vẫn giữ đủ 4 mốc từ
    cur_s2, cur_e2 = vm.blocks[0].start, vm.blocks[0].end
    vm.update_block_content_from_ui(0, cur_s2, cur_e2, "Hôm nay chúng ta")
    assert vm.blocks[0].start_ms == 2200
    assert vm.blocks[0].end_ms == 4000
    assert len(vm.blocks[0].words) == 4


def test_rechunk_text_mode_runs_mms_and_persists_to_cache(tmp_path, monkeypatch):
    from src.services import word_timing_store

    audio = tmp_path / "sample.wav"
    audio.write_bytes(b"RIFF" + b"\x00" * 4096)
    cache_root = tmp_path / "cache"
    monkeypatch.setattr(word_timing_store, "cache_dir", lambda name: str(cache_root / name))

    samples = np.zeros(16000 * 6, dtype=np.float32)
    b_mms = SubtitleBlock.from_seconds(
        0.5, 2.0, "Mot hai ba",
        words=[
            Word(start=0.5, end=0.9, word="Mot"),
            Word(start=0.95, end=1.4, word="hai"),
            Word(start=1.45, end=2.0, word="ba"),
        ],
        words_source="mms",
    )
    b_whisper = SubtitleBlock.from_seconds(
        2.5, 4.5, "Bon nam sau bay",
        words=[
            Word(start=2.5, end=3.0, word="Bon"),
            Word(start=3.0, end=3.5, word="nam"),
            Word(start=3.5, end=4.0, word="sau"),
            Word(start=4.0, end=4.5, word="bay"),
        ],
        words_source="whisper",
    )

    called_texts = []

    class _FakeAligner:
        def __init__(self, *a, **kw):
            pass

        @classmethod
        def is_available(cls, *_a, **_kw):
            return True

        @classmethod
        def default_model_dir(cls, *_a, **_kw):
            return str(tmp_path)

        def align_blocks(self, _audio, subset, **_kw):
            called_texts.extend(b.text for b in subset)
            return [
                SubtitleBlock.from_seconds(
                    2.6, 4.3, "Bon nam sau bay",
                    words=[
                        Word(start=2.60, end=2.95, word="Bon"),
                        Word(start=3.05, end=3.40, word="nam"),
                        Word(start=3.50, end=3.85, word="sau"),
                        Word(start=3.95, end=4.30, word="bay"),
                    ],
                    words_source="mms",
                )
            ]

    with patch("src.audio.media_io.decode_pcm16_range", return_value=samples), \
         patch("src.engines.ctc_aligner.CTCForcedAligner", _FakeAligner):
        out, old_n, new_n = SubtitleDocumentService.rechunk_blocks(
            [b_mms, b_whisper],
            [str(audio)],
            method="text",
            max_words=10,
            use_mms_align=True,
            mms_only_missing_words=True,
            auto_snap=False,
        )

    # Khối đã chuẩn MMS bị bỏ qua, khối còn mốc whisper được nâng cấp MMS và lưu ngược vào cache
    assert called_texts == ["Bon nam sau bay"]
    assert old_n == 2 and new_n >= 1
    assert all(b.words_source == "mms" for b in out)
    cached_words, src, ranges = word_timing_store.load_with_meta(str(audio))
    assert src == "mms" and len(ranges) >= 1
    assert any(abs(w.start - 2.60) < 1e-3 and w.word == "Bon" for w in cached_words)


def test_settings_schema_migration_enables_mms_once(tmp_path):
    import json
    from src.core.system_settings import SystemSettingsManager

    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    cfg_file = cfg_dir / "system_settings.json"
    # Giả lập file cũ từ bản <= v2.1.50 chưa có settings_schema_version và đang lưu use_mms_align=False
    cfg_file.write_text(json.dumps({"rechunk_config": {"use_mms_align": False, "mode": "smart"}}), encoding="utf-8")

    mgr = SystemSettingsManager.__new__(SystemSettingsManager)
    mgr._initialized = False
    mgr.__init__(base_dir=str(tmp_path))
    assert mgr.settings.settings_schema_version == 3
    assert mgr.settings.rechunk_config["use_mms_align"] is True

    # Sau khi đã lên schema mới, nếu người dùng chủ động tắt MMS thì phải giữ False vĩnh viễn
    mgr.settings.rechunk_config["use_mms_align"] = False
    mgr.save()
    mgr2 = SystemSettingsManager.__new__(SystemSettingsManager)
    mgr2._initialized = False
    mgr2.__init__(base_dir=str(tmp_path))
    assert mgr2.settings.rechunk_config["use_mms_align"] is False


def test_word_timing_store_update_range_preserves_middle_between_disjoint_blocks(tmp_path, monkeypatch):
    from src.services import word_timing_store

    audio = tmp_path / "long.wav"
    audio.write_bytes(b"RIFF" + b"\x00" * 4096)
    cache_root = tmp_path / "cache"
    monkeypatch.setattr(word_timing_store, "cache_dir", lambda name: str(cache_root / name))

    word_timing_store.save(
        str(audio),
        [
            {"start": 1.0, "end": 2.0, "text": "dau", "words": [Word(1.0, 2.0, "dau")]},
            {"start": 25.0, "end": 26.0, "text": "giua", "words": [Word(25.0, 26.0, "giua")]},
            {"start": 50.0, "end": 51.0, "text": "cuoi", "words": [Word(50.0, 51.0, "cuoi")]},
        ],
        source="whisper",
    )

    b_start = SubtitleBlock.from_seconds(1.1, 1.9, "dau", words=[Word(1.1, 1.9, "dau")], words_source="mms")
    b_end = SubtitleBlock.from_seconds(50.1, 50.9, "cuoi", words=[Word(50.1, 50.9, "cuoi")], words_source="mms")
    assert word_timing_store.update_range(str(audio), [b_start, b_end], source="mms") is True

    words, _src, ranges = word_timing_store.load_with_meta(str(audio))
    # Từ ở giữa (25s) phải còn nguyên, không bị khoảng bao [1.1..50.9] xoá nhầm
    assert any(w.word == "giua" and abs(w.start - 25.0) < 1e-3 for w in words)
    assert any(w.word == "dau" and abs(w.start - 1.1) < 1e-3 for w in words)
    assert any(w.word == "cuoi" and abs(w.start - 50.1) < 1e-3 for w in words)
    assert len(ranges) == 2


def test_whisper_kwargs_disables_hallucination_threshold_when_dtw_off():
    from src.core.types import ProcessingOptions
    from src.engines.whisper_engine import WhisperEngine

    assert ProcessingOptions().forced_alignment is True
    kw_no_dtw = WhisperEngine._build_whisper_kwargs(ProcessingOptions(word_timestamps=False))
    assert kw_no_dtw["word_timestamps"] is False
    assert kw_no_dtw["hallucination_silence_threshold"] is None

    kw_dtw = WhisperEngine._build_whisper_kwargs(ProcessingOptions(word_timestamps=True))
    assert kw_dtw["word_timestamps"] is True
    assert kw_dtw["hallucination_silence_threshold"] == 2.0


def test_edge_cases_snap_fillers_whitespace_guard_multiline_and_translation():
    from src.ui.viewmodels.script_editor_vm import ScriptEditorViewModel

    _app = QApplication.instance() or QApplication([])

    # 1. Snap không được làm mất words_source='mms'
    b1 = SubtitleBlock.from_seconds(1.0, 2.0, "Mot hai", words=[Word(1.0, 1.4, "Mot"), Word(1.5, 2.0, "hai")], words_source="mms")
    b2 = SubtitleBlock.from_seconds(2.4, 3.5, "Ba bon", words=[Word(2.4, 2.9, "Ba"), Word(3.0, 3.5, "bon")], words_source="mms")
    snapped, cnt = SubtitleDocumentService.snap_adjacent_blocks([b1, b2], max_gap_ms=800, mode="out")
    assert cnt == 1
    assert snapped[0].words_source == "mms" and snapped[1].words_source == "mms"

    # 2. Xoá từ đệm ở đầu câu ("À, hôm nay đi") -> giữ mốc MMS & tự co start tới "hôm"
    bf = SubtitleBlock.from_seconds(
        1.0, 4.0, "À, hôm nay đi",
        words=[Word(1.0, 1.5, "À,"), Word(2.1, 2.6, "hôm"), Word(2.7, 3.2, "nay"), Word(3.3, 4.0, "đi")],
        words_source="mms",
    )
    cleaned, rem, dropped = SubtitleDocumentService.remove_fillers([bf])
    assert rem == 1 and not dropped
    assert cleaned[0].text == "hôm nay đi"
    assert cleaned[0].start_ms == 2100
    assert cleaned[0].words_source == "mms" and len(cleaned[0].words) == 3

    # 3. Đang gõ dở (xoá chữ đầu nhưng còn khoảng trắng dẫn đầu " hôm nay đi") -> chưa co mốc quá sớm
    bw = SubtitleBlock.from_seconds(
        1.0, 4.0, "Vâng hôm nay đi",
        words=[Word(1.0, 1.5, "Vâng"), Word(2.1, 2.6, "hôm"), Word(2.7, 3.2, "nay"), Word(3.3, 4.0, "đi")],
        words_source="mms",
    )
    _wu, t_changed = SubtitleDocumentService.reconcile_block_text_edit(bw, " hôm nay đi")
    assert t_changed is False
    assert bw.start_ms == 1000

    # 4. Tịnh tiến nguyên khối trên Timeline -> mốc từng từ cũng dời theo delta
    vm = ScriptEditorViewModel()
    vm._blocks = [SubtitleBlock.from_dict(b1.to_dict())]
    assert vm.update_block_timing(0, 3000, 4000) is True
    assert abs(vm.blocks[0].words[0].start - 3.0) < 1e-3
    assert abs(vm.blocks[0].words[1].end - 4.0) < 1e-3

    # 5. align_blocks giữ nguyên ngắt dòng (\n) của phụ đề 2 dòng
    aligner = CTCForcedAligner.__new__(CTCForcedAligner)
    aligner._vocab = {c: idx + 1 for idx, c in enumerate("abcdefghijklmnopqrstuvwxyz")}
    aligner._blank_id = 0
    aligner._run_window_log_probs = lambda _a, s, e: np.full((max(20, int(round((e - s) * 50))), 30), -4.0, dtype=np.float32)
    ml = SubtitleBlock.from_seconds(0.5, 2.5, "hello world\nsecond line")
    out_ml = aligner.align_blocks(np.zeros(16000 * 4, dtype=np.float32), [ml])
    assert "\n" in out_ml[0].text
    assert out_ml[0].words_source == "mms"


def test_razor_cut_at_playhead_snaps_split_block_to_exact_word_start():
    words = [
        Word(start=1.00, end=1.40, word="Vâng,"),
        Word(start=2.20, end=2.60, word="hôm"),
        Word(start=2.65, end=3.00, word="nay"),
        Word(start=3.10, end=3.60, word="đi"),
    ]
    blk = SubtitleBlock.from_seconds(1.00, 3.60, "Vâng, hôm nay đi", words=words, words_source="mms")

    # 1. Playhead ở 1650ms (trong khoảng nghỉ giữa "Vâng," và "hôm") -> khối sau tự nhảy về đúng 2200ms (start của "hôm")
    parts, new_idx = SubtitleDocumentService.split_block_at_time([blk], 1650)
    assert new_idx == 1 and len(parts) == 2
    assert parts[0].text == "Vâng," and parts[0].end_ms == 1400
    assert parts[1].text == "Hôm nay đi" and parts[1].start_ms == 2200
    assert parts[1].words[0].word == "Hôm" and parts[1].words_source == "mms"

    # 2. Playhead ở 2300ms (trước tâm của "hôm" tại 2400ms) -> vẫn tách "Hôm" sang khối 2 và dịch start về đúng 2200ms
    parts2, _ = SubtitleDocumentService.split_block_at_time([blk], 2300)
    assert parts2[0].end_ms == 1400
    assert parts2[1].start_ms == 2200
    assert parts2[1].text == "Hôm nay đi"

    # 3. Khối không có word timestamps -> fallback sạch về đúng vị trí playhead 1650ms
    plain = SubtitleBlock.from_seconds(1.00, 3.60, "Vâng, hôm nay đi")
    p_parts, _ = SubtitleDocumentService.split_block_at_time([plain], 1650)
    assert p_parts[0].end_ms == 1650 and p_parts[1].start_ms == 1650


def test_mms_auto_download_atomic_and_sha256_verified(tmp_path, monkeypatch):
    import hashlib
    import io
    import pytest
    from src.engines import ctc_aligner

    monkeypatch.setattr(ctc_aligner.time, "sleep", lambda _s: None)

    vocab_bytes = b'{"<blank>": 0, "a": 1}'
    model_bytes = b"ONNX_FAKE_PAYLOAD_" * 128
    fake_files = (
        ("vocab.json", "vocab.json", hashlib.sha256(vocab_bytes).hexdigest(), len(vocab_bytes)),
        ("model_uint8.onnx", "onnx/model_uint8.onnx", hashlib.sha256(model_bytes).hexdigest(), len(model_bytes)),
    )
    monkeypatch.setattr(ctc_aligner, "MMS_FA_FILES", fake_files)

    class _Resp(io.BytesIO):
        def __init__(self, data: bytes):
            super().__init__(data)
            self.headers = {"Content-Length": str(len(data))}

        def __enter__(self):
            return self

        def __exit__(self, *a):
            self.close()

    def _fake_urlopen(req, timeout=30.0):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        return _Resp(vocab_bytes if url.endswith("vocab.json") else model_bytes)

    monkeypatch.setattr(ctc_aligner.urllib.request, "urlopen", _fake_urlopen)

    models_root = str(tmp_path / "models")
    assert CTCForcedAligner.is_available(models_root) is False
    out_dir = CTCForcedAligner.ensure_downloaded(models_root)
    assert CTCForcedAligner.is_available(models_root) is True
    assert not any(f.endswith(".part") for f in os.listdir(out_dir))

    # Kiểm tra lỗi SHA-256 không để lại tệp hỏng
    bad_root = str(tmp_path / "bad_models")
    monkeypatch.setattr(
        ctc_aligner,
        "MMS_FA_FILES",
        (("vocab.json", "vocab.json", "0" * 64, len(vocab_bytes)),),
    )
    with pytest.raises(ValueError):
        CTCForcedAligner.ensure_downloaded(bad_root)
    assert CTCForcedAligner.is_available(bad_root) is False


def test_block_edit_config_split_modes_offsets_snap_and_merge_rules():
    words = [
        Word(start=1.00, end=1.40, word="Vâng,"),
        Word(start=2.20, end=2.60, word="hôm"),
        Word(start=2.65, end=3.00, word="nay"),
        Word(start=3.10, end=3.60, word="đi"),
    ]
    blk = SubtitleBlock.from_seconds(1.00, 3.60, "Vâng, hôm nay đi", words=words, words_source="mms")

    # 1. Cắt chỉ nửa phải ("right"): nửa trái giữ nguyên playhead 1650ms, nửa phải dịch tới 2200ms
    p_right, _ = SubtitleDocumentService.split_block_at_time([blk], 1650, edit_config={"split_align_target": "right"})
    assert p_right[0].end_ms == 1650 and p_right[1].start_ms == 2200

    # 2. Cắt chỉ nửa trái ("left"): nửa trái co về 1400ms, nửa phải giữ nguyên playhead 1650ms
    p_left, _ = SubtitleDocumentService.split_block_at_time([blk], 1650, edit_config={"split_align_target": "left"})
    assert p_left[0].end_ms == 1400 and p_left[1].start_ms == 1650

    # 3. Giữ nguyên tại playhead ("none"): cả hai dừng ở 1650ms
    p_none, _ = SubtitleDocumentService.split_block_at_time([blk], 1650, edit_config={"split_align_target": "none"})
    assert p_none[0].end_ms == 1650 and p_none[1].start_ms == 1650

    # 4. Cả hai nửa + Offset đầu nửa phải (-50ms) & Offset đuôi nửa trái (+100ms) + không viết hoa
    p_off, _ = SubtitleDocumentService.split_block_at_time(
        [blk], 1650,
        edit_config={
            "split_align_target": "both",
            "split_offset_start_ms": -50,
            "split_offset_end_ms": 100,
            "split_capitalize_second": False,
        },
    )
    assert p_off[0].end_ms == 1500
    assert p_off[1].start_ms == 2150
    assert p_off[1].text.startswith("hôm")

    # 5. Khít mép sau khi cắt (split_keep_gap_snap=True, snap_mode="out"): đuôi nửa trái chạm đúng start nửa phải 2200ms
    p_snap, _ = SubtitleDocumentService.split_block_at_time(
        [blk], 1650,
        edit_config={"split_align_target": "both", "split_keep_gap_snap": True, "snap_mode": "out"},
    )
    assert p_snap[0].end_ms == 2200 and p_snap[1].start_ms == 2200

    # 6. Gộp khối chế độ "tight_mms" + offset + không hạ chữ thường + kẹp chống đè khối lân cận
    prev_b = SubtitleBlock.from_seconds(0.0, 1.05, "Trước")
    b_a = SubtitleBlock.from_seconds(1.05, 1.80, "Vâng,", words=[Word(1.10, 1.40, "Vâng,")], words_source="mms")
    b_b = SubtitleBlock.from_seconds(1.80, 3.90, "Hà Nội", words=[Word(2.20, 2.60, "Hà"), Word(2.65, 3.20, "Nội")], words_source="mms")
    next_b = SubtitleBlock.from_seconds(3.35, 4.50, "Sau")
    merged, f_idx = SubtitleDocumentService.merge_blocks(
        [prev_b, b_a, b_b, next_b],
        {1, 2},
        edit_config={
            "merge_timing_mode": "tight_mms",
            "merge_offset_start_ms": -100,   # 1100 - 100 = 1000 -> bị kẹp >= prev_b.end_ms (1050)
            "merge_offset_end_ms": 300,      # 3200 + 300 = 3500 -> bị kẹp <= next_b.start_ms (3350)
            "merge_lowercase_joined": False,
        },
    )
    assert f_idx == 1 and len(merged) == 3
    assert merged[1].start_ms == 1050
    assert merged[1].end_ms == 3350
    assert merged[1].text == "Vâng, Hà Nội"

    # 7. Tắt edit_auto_trim_edges -> xoá từ đầu đồng bộ words nhưng giữ nguyên start/end
    blk_edit = SubtitleBlock.from_dict(blk.to_dict())
    _wu, t_chg = SubtitleDocumentService.reconcile_block_text_edit(
        blk_edit, "hôm nay đi", allow_edge_trim=False
    )
    assert t_chg is False
    assert blk_edit.start_ms == 1000 and len(blk_edit.words) == 3


def test_block_edit_settings_tab_roundtrip(tmp_path):
    from src.core.system_settings import SystemSettingsManager
    from src.ui.components.system_settings_dialog import SystemSettingsDialog, BLOCK_EDIT_PAGE_INDEX

    _app = QApplication.instance() or QApplication([])
    mgr = SystemSettingsManager()
    orig_be = dict(mgr.settings.block_edit_config)
    orig_save = mgr.save
    try:
        mgr.save = lambda: True
        dlg = SystemSettingsDialog(start_page=BLOCK_EDIT_PAGE_INDEX)
        assert dlg.cmb_be_split_align.currentData() == orig_be.get("split_align_target", "both")

        dlg.cmb_be_split_align.setCurrentIndex(dlg.cmb_be_split_align.findData("right"))
        dlg.spin_be_split_off_start.setValue(-40)
        dlg.spin_be_split_off_end.setValue(120)
        dlg.chk_be_split_snap.setChecked(True)
        dlg.chk_be_split_cap.setChecked(False)
        dlg.cmb_be_merge_timing.setCurrentIndex(dlg.cmb_be_merge_timing.findData("tight_mms"))
        dlg.spin_be_merge_off_start.setValue(-20)
        dlg.spin_be_merge_off_end.setValue(80)
        dlg.chk_be_merge_lower.setChecked(False)
        dlg.chk_be_edit_trim.setChecked(False)
        dlg._action_save()

        saved = mgr.get_block_edit_config()
        assert saved["split_align_target"] == "right"
        assert saved["split_offset_start_ms"] == -40
        assert saved["split_offset_end_ms"] == 120
        assert saved["split_keep_gap_snap"] is True
        assert saved["split_capitalize_second"] is False
        assert saved["merge_timing_mode"] == "tight_mms"
        assert saved["merge_offset_start_ms"] == -20
        assert saved["merge_offset_end_ms"] == 80
        assert saved["merge_lowercase_joined"] is False
        assert saved["edit_auto_trim_edges"] is False
        dlg.close()
    finally:
        mgr.settings.block_edit_config = orig_be
        mgr.save = orig_save


def test_in_out_region_jobs_respects_marked_language_regions_and_clip_lang():
    from src.services import timeline_mapping

    clips = [{"path": "ep1.MOV", "start_ms": 0, "end_ms": 68000, "in_ms": 0, "speed": 1.0, "disabled": False}]

    # 1. Vùng In/Out trùng đúng vùng ngôn ngữ "en" đã đánh dấu -> phải giữ lang="en", không bị reset về None
    jobs_exact = timeline_mapping.in_out_region_jobs(
        clips, 30798, 49293,
        regions_provider=lambda _p: [(30798, 49293, "en")],
        clip_lang_provider=lambda _p: None,
    )
    assert len(jobs_exact) == 1
    assert jobs_exact[0]["lang"] == "en"
    assert jobs_exact[0]["s"] == 30798 and jobs_exact[0]["e"] == 49293

    # 2. Vùng In/Out bao trùm cả phần chưa đánh dấu và vùng "en" -> tự tách thành 3 việc đúng ngôn ngữ
    jobs_split = timeline_mapping.in_out_region_jobs(
        clips, 20000, 55000,
        regions_provider=lambda _p: [(30798, 49293, "en")],
        clip_lang_provider=lambda _p: "vi",
    )
    assert [(j["s"], j["e"], j["lang"]) for j in jobs_split] == [
        (20000, 30798, "vi"),
        (30798, 49293, "en"),
        (49293, 55000, "vi"),
    ]


def test_prompt_echo_filtered_and_no_synthetic_prompt_when_dtw_off():
    from src.core.types import ProcessingOptions
    from src.engines.whisper_engine import WhisperEngine
    from src.processors.text_sanitizer import TextSanitizer

    # Khi tắt DTW (mặc định với MMS-300M), không bơm câu dẫn mẫu (tránh Whisper v3 turbo nhại lại prompt)
    opts_mms = ProcessingOptions(language_code="vi", word_timestamps=False, custom_initial_prompt="")
    assert WhisperEngine._build_initial_prompt(opts_mms) is None
    # Từ khoá người dùng tự nhập vẫn được truyền đầy đủ
    opts_custom = ProcessingOptions(language_code="vi", word_timestamps=False, custom_initial_prompt="Premiere Pro")
    assert WhisperEngine._build_initial_prompt(opts_custom) == "Premiere Pro"

    # Bộ lọc TextSanitizer luôn chặn câu nhại lại prompt hệ thống
    assert TextSanitizer.is_hallucination("Xác, dấu câu rõ ràng, ngữ pháp hoàn chỉnh.") is True
    assert TextSanitizer.is_hallucination("Thì chúng ta đã có từ vựng liên quan đến education.") is False


def test_edit_session_anchor_restores_exact_mms_and_marks_interpolated():
    from src.ui.viewmodels.script_editor_vm import ScriptEditorViewModel

    _app = QApplication.instance() or QApplication([])
    vm = ScriptEditorViewModel()
    orig_words = [
        Word(start=1.00, end=1.35, word="Hôn"),
        Word(start=1.38, end=1.70, word="nay"),
        Word(start=1.75, end=2.15, word="tời"),
        Word(start=2.20, end=2.60, word="đẹp"),
    ]
    blk = SubtitleBlock.from_seconds(1.00, 2.60, "Hôn nay tời đẹp", words=orig_words, words_source="mms")
    vm._blocks = [blk]
    vm.current_file_path = "dummy.srt"

    # 1. Xoá hẳn từ giữa bị sai chính tả ("tời") rồi gõ lại ("trời") trong cùng phiên sửa:
    #    Edit-Session Anchor phải khôi phục đúng mốc MMS [1.75, 2.15] thay vì nội suy lại
    vm.update_block_content_from_ui(0, "00:00:01,000", "00:00:02,600", "Hôn nay đẹp")
    assert len(vm.blocks[0].words) == 3
    assert vm.blocks[0].words_source == "mms"

    vm.update_block_content_from_ui(0, "00:00:01,000", "00:00:02,600", "Hôn nay trời đẹp")
    assert len(vm.blocks[0].words) == 4
    assert vm.blocks[0].words[2].word == "trời"
    assert abs(vm.blocks[0].words[2].start - 1.75) < 1e-6
    assert abs(vm.blocks[0].words[2].end - 2.15) < 1e-6
    assert vm.blocks[0].words_source == "mms"

    # 2. Xoá hẳn từ đầu ("Hôn") làm start co về 1.38s, sau đó gõ lại ("Hôm"):
    #    Anchor phải tự khôi phục cả start_ms=1000 lẫn mốc MMS [1.00, 1.35] của từ đầu
    vm.update_block_content_from_ui(0, "00:00:01,000", "00:00:02,600", "nay trời đẹp")
    assert vm.blocks[0].start_ms == 1380

    vm.update_block_content_from_ui(0, "00:00:01,380", "00:00:02,600", "Hôm nay trời đẹp")
    assert vm.blocks[0].start_ms == 1000
    assert vm.blocks[0].words[0].word == "Hôm"
    assert abs(vm.blocks[0].words[0].start - 1.00) < 1e-6
    assert abs(vm.blocks[0].words[0].end - 1.35) < 1e-6
    assert vm.blocks[0].words_source == "mms"

    # 3. Xoá hẳn từ cuối ("đẹp") làm end co về 2.15s, rồi gõ lại ("đẹp!"):
    #    Anchor phải khôi phục end_ms=2600 và mốc [2.20, 2.60]
    vm.update_block_content_from_ui(0, "00:00:01,000", "00:00:02,600", "Hôm nay trời")
    assert vm.blocks[0].end_ms == 2150

    vm.update_block_content_from_ui(0, "00:00:01,000", "00:00:02,150", "Hôm nay trời đẹp!")
    assert vm.blocks[0].end_ms == 2600
    assert abs(vm.blocks[0].words[-1].start - 2.20) < 1e-6
    assert abs(vm.blocks[0].words[-1].end - 2.60) < 1e-6
    assert vm.blocks[0].words_source == "mms"

    # 4. Chèn thêm từ mới ("rất") chưa từng có mốc MMS:
    #    Nội suy mượt ngay lập tức VÀ đánh dấu words_source == "interpolated" để MMS biết cần căn lại
    vm.update_block_content_from_ui(0, "00:00:01,000", "00:00:02,600", "Hôm nay trời rất đẹp!")
    assert len(vm.blocks[0].words) == 5
    assert vm.blocks[0].words[3].word == "rất"
    assert vm.blocks[0].words_source == "interpolated"
    assert SubtitleDocumentService._needs_mms_alignment(vm.blocks[0], only_missing_or_whisper=True) is True


def test_align_blocks_mms_updates_only_selected_blocks_non_destructively(tmp_path, monkeypatch):
    from src.audio import media_io
    from src.services import word_timing_store

    audio = tmp_path / "sample.wav"
    audio.write_bytes(b"RIFF" + b"\x00" * 4096)
    cache_root = tmp_path / "cache"
    monkeypatch.setattr(word_timing_store, "cache_dir", lambda name: str(cache_root / name))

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
            # Giả lập MMS căn lại đúng từng từ của khối 1 (giữ nguyên \n), mép hơi lố ra ngoài để kiểm tra kẹp hàng xóm
            # Chú ý local_shift = win_s = max(0, 2.05 - 1.5) = 0.55s -> 1.35+0.55=1.90s (<2.00s) và 3.40+0.55=3.95s (>3.80s)
            b = subset[0]
            return [
                SubtitleBlock.from_seconds(
                    1.35, 3.40, b.text,
                    words=[
                        Word(start=1.35, end=1.70, word="Hôm"),
                        Word(start=1.75, end=2.10, word="nay"),
                        Word(start=2.15, end=2.55, word="rất"),
                        Word(start=2.60, end=3.40, word="đẹp"),
                    ],
                    source=b.source,
                    words_source="mms",
                )
            ]

    b0 = SubtitleBlock.from_seconds(
        0.50, 2.00, "Khối trước",
        words=[Word(0.50, 1.10, "Khối"), Word(1.15, 2.00, "trước")],
        words_source="mms",
        source=str(audio),
    )
    b1 = SubtitleBlock.from_seconds(
        2.05, 3.70, "Hôm nay\nrất đẹp",
        words=[
            Word(2.05, 2.40, "Hôm"),
            Word(2.40, 2.75, "nay"),
            Word(2.75, 3.10, "rất"),
            Word(3.10, 3.70, "đẹp"),
        ],
        words_source="interpolated",
        source=str(audio),
    )
    b2 = SubtitleBlock.from_seconds(
        3.80, 5.00, "Khối sau",
        words=[Word(3.80, 4.30, "Khối"), Word(4.35, 5.00, "sau")],
        words_source="mms",
        source=str(audio),
    )

    samples = np.zeros(16000 * 6, dtype=np.int16)
    with patch.object(media_io, "decode_pcm16_range", return_value=samples), \
         patch("src.engines.ctc_aligner.CTCForcedAligner", _FakeAligner):
        out, aligned = SubtitleDocumentService.align_blocks_mms([b0, b1, b2], [str(audio)], target_indices={1})
    assert aligned == 1
    assert len(out) == 3

    # Khối 0 và 2 không nằm trong vùng chọn -> giữ nguyên tuyệt đối
    assert out[0].start_ms == 500 and out[0].end_ms == 2000 and out[0].text == "Khối trước"
    assert out[2].start_ms == 3800 and out[2].end_ms == 5000 and out[2].text == "Khối sau"

    # Khối 1: giữ nguyên chữ gốc kể cả dấu xuống dòng \n, cập nhật words_source="mms", kẹp mép không đè khối 0 (2000ms) và khối 2 (3800ms)
    assert out[1].text == "Hôm nay\nrất đẹp"
    assert out[1].words_source == "mms"
    assert out[1].start_ms == 2000
    assert out[1].end_ms == 3800
    assert [w.word for w in out[1].words] == ["Hôm", "nay", "rất", "đẹp"]
    # 2.15 + 0.55 (local_shift) = 2.70s; 2.55 + 0.55 = 3.10s; và mọi từ nằm gọn trong [2.00s, 3.80s]
    assert abs(out[1].words[2].start - 2.70) < 1e-3 and abs(out[1].words[2].end - 3.10) < 1e-3
    assert out[1].words[0].start >= 2.00 - 1e-6 and out[1].words[-1].end <= 3.80 + 1e-6

    # Kiểm tra đã lưu vào word_timing_store với nguồn "mms"
    cached_words, cached_src, _ranges = word_timing_store.load_with_meta(str(audio))
    assert cached_src == "mms"
    assert any(w.word == "rất" and abs(w.start - 2.70) < 1e-3 for w in cached_words)


def test_abstract_model_labels_and_hover_execution_plan():
    from src.engines.model_manager import ModelManager
    from src.core.types import VAD_MODELS, WHISPER_LANGUAGE_OPTIONS
    from src.ui.components.panel_footer import ExecutionPlan, PanelFooter

    _app = QApplication.instance() or QApplication([])

    # 1. Tên hiển thị model phải trừu tượng cao, tuyệt đối không lộ tên kỹ thuật nội bộ
    raw = [
        "CTranslate2 - Whisper_v3 - large-turbo-v3",
        "CTranslate2 - Whisper_v3 - small",
        "CTranslate2 - Whisper_v3 - large-v3",
    ]
    dmap = ModelManager.build_display_names(raw)
    assert len(set(dmap.values())) == 3
    forbidden = ("whisper", "ctranslate", "large", "turbo", "small", "mms", "firered", "onnx")
    for disp in dmap.values():
        low = disp.lower()
        assert not any(tok in low for tok in forbidden), f"Lộ tên model kỹ thuật: {disp}"

    for lbl in list(VAD_MODELS.keys()) + list(WHISPER_LANGUAGE_OPTIONS.keys()):
        low = lbl.lower()
        assert not any(tok in low for tok in ("whisper", "firered", "onnx", "mms")), f"Lộ tên model: {lbl}"

    # 2. ExecutionPlan hiển thị rõ các bước khi hover thanh tiến trình & chuyển bước chính xác theo trạng thái
    plan = ExecutionPlan(
        title="Kế hoạch trích xuất phụ đề (2 tệp)",
        steps=[
            ("prep", "Chuẩn bị & giải mã âm thanh"),
            ("vad", "Lọc tạp âm & phân tách đoạn thoại"),
            ("asr", "Nhận dạng giọng nói sang văn bản"),
            ("align", "Căn chỉnh mốc thời gian từng từ"),
            ("export", "Hoàn tất & đồng bộ lên Timeline"),
        ],
        meta=[("Thiết bị", "GPU tăng tốc"), ("Ngôn ngữ", "Tự động nhận diện")],
        files=["clip_01.mp4", "clip_02.mp4"],
    )
    footer = PanelFooter("Hủy", "Hủy", lambda: None)
    footer.set_execution_plan(plan)
    footer.set_activity("Đang lọc tạp âm và phân tách đoạn thoại...", 20)
    plan.advance_from_message("Đang căn chỉnh mốc từng từ chính xác...", 72)
    plan.update_file_status("clip_01.mp4", "done")
    plan.update_file_status("clip_02.mp4", "processing")
    footer.refresh_plan_tooltip()

    tip = footer.progress.toolTip()
    assert tip == footer.lbl_status.toolTip() == footer.activity_box.toolTip()
    assert "Kế hoạch trích xuất phụ đề (2 tệp)" in tip
    assert "Căn chỉnh mốc thời gian từng từ" in tip
    assert "72%" in tip
    assert "Hàng đợi tệp (1/2)" in tip
    assert "clip_02.mp4" in tip
    assert not any(tok in tip.lower() for tok in ("whisper", "mms", "firered", "ctranslate", "onnx"))
    # Các bước trước 'align' đã xong, 'align' đang chạy, 'export' còn chờ
    assert [s.status for s in plan.steps] == ["done", "done", "done", "active", "pending"]
    footer.clear_activity()
    assert footer._plan is None


def test_settings_dialog_without_parent_teardown_does_not_corrupt_heap():
    """Hồi quy 0xC0000374: hộp thoại không cha đã dựng trang Hệ thống/Phím tắt mà để Python GC hủy thì
    hỏng heap 100% (tái hiện tất định: close() rồi gc.collect()). Đi qua destroy_leftover_settings_dialogs
    trước GC thì tiến trình phải thoát sạch."""
    import subprocess
    import sys
    from pathlib import Path

    here = Path(__file__).resolve()
    repo = here.parents[4]  # tests -> script_extractor -> cli_anything -> agent-harness -> gốc repo
    assert (repo / "src" / "ui").is_dir()
    # Mỗi trang 1 tiến trình: điểm phát hiện hỏng heap phụ thuộc bố cục bộ nhớ, gộp chung dễ che lỗi.
    # Đặt SE_SKIP_DIALOG_CLEANUP=1 để thấy bản đỏ (trang Phím tắt crash 0xC0000374 khi không dọn).
    script = (
        "import os, sys, gc, importlib.util\n"
        f"sys.path.insert(0, {str(repo)!r})\n"
        "from PySide6.QtWidgets import QApplication\n"
        "app = QApplication([])\n"
        f"spec = importlib.util.spec_from_file_location('_se_conftest', {str(here.with_name('conftest.py'))!r})\n"
        "mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)\n"
        "mod.install_settings_dialog_tracking()\n"
        "from src.ui.components.system_settings_dialog import SystemSettingsDialog\n"
        "dlg = SystemSettingsDialog(start_page=int(sys.argv[1]))\n"
        "dlg.close()\n"
        "if os.environ.get('SE_SKIP_DIALOG_CLEANUP') != '1':\n"
        "    assert mod.destroy_leftover_settings_dialogs(app) == 1\n"
        "del dlg\n"
        "gc.collect(); app.processEvents()\n"
        "print('teardown-ok', flush=True)\n"
    )
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONIOENCODING="utf-8")
    cfg = repo / "config" / "system_settings.json"
    backup = cfg.read_bytes() if cfg.exists() else None
    try:
        for page in (SYSTEM_PAGE_INDEX, SHORTCUTS_PAGE_INDEX):
            proc = subprocess.run(
                [sys.executable, "-c", script, str(page)], cwd=str(repo), env=env,
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300,
            )
            assert proc.returncode == 0 and "teardown-ok" in proc.stdout, (
                f"page={page} rc={proc.returncode}\n{proc.stdout[-800:]}\n{proc.stderr[-1500:]}"
            )
    finally:
        # Mở hộp thoại ghi lại system_settings.json: trả về đúng trạng thái cũ (kể cả khi trước đó chưa có tệp)
        if backup is not None:
            cfg.write_bytes(backup)
        elif cfg.exists():
            cfg.unlink()


def test_destroy_leftover_settings_dialogs_only_touches_parentless_dialogs():
    from PySide6.QtWidgets import QWidget
    import sys
    from pathlib import Path
    from src.ui.components.system_settings_dialog import SystemSettingsDialog, SYSTEM_PAGE_INDEX

    # Dùng đúng module conftest pytest đã nạp (bộ theo dõi WeakSet nằm trong đó)
    conftest_path = Path(__file__).with_name("conftest.py").resolve()
    conftest_mod = next(
        m for m in list(sys.modules.values())
        if getattr(m, "__file__", None) and Path(m.__file__).resolve() == conftest_path
    )
    destroy_leftover_settings_dialogs = conftest_mod.destroy_leftover_settings_dialogs

    app = QApplication.instance() or QApplication([])
    host = QWidget()
    owned = SystemSettingsDialog(host, start_page=0)
    loose = SystemSettingsDialog(start_page=SYSTEM_PAGE_INDEX)
    try:
        assert destroy_leftover_settings_dialogs(app) == 1
        assert owned.parent() is host                  # hộp thoại có cha (như trong app) không bị đụng tới
        assert destroy_leftover_settings_dialogs(app) == 0
    finally:
        host.deleteLater()
        app.processEvents()
    del loose


def test_shortcut_settings_live_key_combo_search():
    from PySide6.QtCore import Qt, QEvent
    from PySide6.QtGui import QKeyEvent
    from src.ui.components.system_settings_dialog import SystemSettingsDialog, SHORTCUTS_PAGE_INDEX

    _app = QApplication.instance() or QApplication([])
    dlg = SystemSettingsDialog(start_page=SHORTCUTS_PAGE_INDEX)
    try:
        def _visible_keys():
            out = []
            for _lbl, _card, entries in dlg._shortcut_group_widgets:
                for row, key_name, _disp, _kse in entries:
                    if not row.isHidden():
                        out.append(key_name)
            return out

        # 1. Bấm trực tiếp Ctrl+J ngay trong ô tìm kiếm (chế độ mặc định) -> chỉ hiện 'join_blocks'
        ev_ctrl_j = QKeyEvent(QEvent.KeyPress, Qt.Key_J, Qt.ControlModifier)
        dlg.txt_shortcut_filter.keyPressEvent(ev_ctrl_j)
        assert dlg.txt_shortcut_filter.text() == "Ctrl+J"
        assert _visible_keys() == ["join_blocks"]

        # 2. Bấm Space (khi đang ở kết quả bắt phím) -> chỉ hiện 'play_pause'
        ev_space = QKeyEvent(QEvent.KeyPress, Qt.Key_Space, Qt.NoModifier, " ")
        dlg.txt_shortcut_filter.keyPressEvent(ev_space)
        assert dlg.txt_shortcut_filter.text() == "Space"
        assert _visible_keys() == ["play_pause"]

        # 3. Bật chế độ 'Bắt phím' rồi bấm phím đơn C -> chỉ hiện 'razor_cut' (không lẫn chữ 'c' tiếng Việt)
        dlg.btn_shortcut_capture.setChecked(True)
        assert dlg.txt_shortcut_filter.capture_mode is True
        ev_c = QKeyEvent(QEvent.KeyPress, Qt.Key_C, Qt.NoModifier, "c")
        dlg.txt_shortcut_filter.keyPressEvent(ev_c)
        assert dlg.txt_shortcut_filter.text() == "C"
        assert _visible_keys() == ["razor_cut"]

        # 4. Bấm Esc thoát chế độ bắt phím, xoá lọc và gõ văn bản tiếng Việt bình thường
        ev_esc = QKeyEvent(QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier)
        dlg.txt_shortcut_filter.keyPressEvent(ev_esc)
        assert dlg.txt_shortcut_filter.capture_mode is False
        dlg.txt_shortcut_filter.setText("gộp")
        assert "join_blocks" in _visible_keys()
    finally:
        dlg.close()


def test_marker_track_marquee_select_drag_copy_paste_and_batch_delete():
    from PySide6.QtCore import QPointF
    from src.ui.components.visual_timeline import VisualTimelineCanvas

    _app = QApplication.instance() or QApplication([])
    c = VisualTimelineCanvas()
    c.resize(1000, 260)
    c.duration_ms = 10_000
    c.view_start_ms = 0.0
    c.zoom_level = 1.0
    m1 = {"start": 1000, "end": 1000, "name": "M1", "color": "#ff9f0a", "note": "", "locked": False}
    m2 = {"start": 3000, "end": 4200, "name": "M2", "color": "#30d158", "note": "fix", "locked": False}
    m3 = {"start": 6000, "end": 6000, "name": "M3", "color": "#0a84ff", "note": "", "locked": True}
    m4 = {"start": 8500, "end": 8500, "name": "M4", "color": "#ff453a", "note": "", "locked": False}
    c.sequence.markers = [m1, m2, m3, m4]

    lane_y = c.RULER_HEIGHT + 6.0
    # 1. Kéo bôi vùng chọn thống nhất trên track Marker từ 500ms (x=50) đến 6500ms (x=650) -> chọn M1, M2, M3 (bỏ qua M4)
    c._begin_marquee(QPointF(50.0, lane_y), additive=False)
    c._update_marquee(QPointF(650.0, lane_y), additive=False)
    sel_objs = [m for m, _cl in c.selected_markers]
    assert sel_objs == [m1, m2, m3]
    assert c._marquee_rect is not None

    # 2. Kéo bôi thêm (additive=True) phủ M4 -> tổng 4 marker được chọn
    c._begin_marquee(QPointF(800.0, lane_y), additive=True)
    c._update_marquee(QPointF(900.0, lane_y), additive=True)
    assert len(c.selected_markers) == 4
    c._marquee_origin = c._marquee_rect = None

    # 2b. Kéo 1 khung bôi đen xuyên từ track Caption lên track Marker -> chọn đồng thời cả phụ đề lẫn marker
    c.sub_blocks = [(800, 1800), (7000, 8000)]
    c.sub_texts = ["Cau 1", "Cau 2"]
    c._rebuild_sub_index()
    c._relayout()
    cap_top, cap_bottom = c._row(c._active_caption_track())
    cap_y = (cap_top + cap_bottom) * 0.5
    c._begin_marquee(QPointF(50.0, cap_y), additive=False)
    c._update_marquee(QPointF(450.0, lane_y), additive=False)
    assert [m for m, _cl in c.selected_markers] == [m1, m2]
    assert c.selected_blocks == {0}
    c._marquee_origin = c._marquee_rect = None
    c.clear_selection()
    assert c.selected_markers == [] and c.selected_blocks == set()
    c._set_selected_markers([(m1, None), (m2, None), (m3, None), (m4, None)])

    # 3. Kéo nhóm các marker đang chọn (M1, M2, M4 không khoá dịch +500ms; M3 khoá đứng yên)
    c._select_marker_for_interaction((m1, None, 1000.0, 1000.0, "body"), 100.0)
    c._drag_marker(150.0)  # +50px trên 1000px = +500ms
    assert m1["start"] == 1500 and m2["start"] == 3500 and m2["end"] == 4700 and m4["start"] == 9000
    assert m3["start"] == 6000  # bị khoá -> không đổi

    # 4. Copy & Paste nhiều marker đang chọn tại playhead 2000ms
    c._set_selected_markers([(m1, None), (m2, None)])
    copy_msg = c.copy_selection()
    assert "2 marker" in copy_msg
    c.current_pos_ms = 2000
    paste_msg = c.paste_at_playhead()
    assert "2 marker" in paste_msg
    assert len(c.sequence.markers) == 6

    # 5. Xoá hàng loạt (Delete): chọn M1 (mở), M2 (mở), M3 (khoá) -> xoá M1 & M2, giữ nguyên M3
    c._set_selected_markers([(m1, None), (m2, None), (m3, None)])
    assert c.delete_selection() is True
    assert m1 not in c.sequence.markers and m2 not in c.sequence.markers
    assert m3 in c.sequence.markers


def test_rechunk_and_asr_clamp_trailing_caption_to_media_duration(tmp_path):
    """Tạo phụ đề / rechunk (kể cả offset_end_ms > 0) không đẩy khối cuối vượt quá thời lượng clip thực."""
    import wave
    from types import SimpleNamespace
    from src.core.types import ProcessingOptions
    from src.services.subtitle_service import SubtitleService

    wav_path = str(tmp_path / "sample_3s.wav")
    with wave.open(wav_path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(b"\x00\x00" * 48000)  # Đúng 3000ms

    blocks = [
        SubtitleBlock("00:00:00,200", "00:00:01,500", "First line here."),
        SubtitleBlock("00:00:01,600", "00:00:02,800", "Second line ending near clip end."),
    ]
    out_blocks, _, _ = SubtitleDocumentService.rechunk_blocks(
        blocks,
        [wav_path],
        method="text",
        max_words=10,
        max_lines=2,
        offset_end_ms=2000,
    )
    assert out_blocks and out_blocks[-1].end_ms <= 3000

    # SubtitleService.transcribe_to_chunks kẹp theo get_accurate_audio_duration_ms dù info.duration hơi dài hơn
    from src.processors.chunk_builder import ChunkBuilder
    fake_engine = SimpleNamespace(
        transcribe=lambda *_a, **_kw: (
            [SimpleNamespace(start=0.2, end=4.8, text="Hello world", words=[])],
            SimpleNamespace(language="en", duration=5.0),
        )
    )
    svc = SubtitleService(fake_engine, ChunkBuilder())
    with patch("src.services.subtitle_service.AcousticAligner.load_audio_samples", return_value=None):
        chunks, _dur = svc.transcribe_to_chunks(
            wav_path,
            ProcessingOptions(language_code="en", forced_alignment=False, timestamp_offset_end=2.0),
        )
    assert chunks and chunks[-1]["end"] <= 3.001








