# -*- coding: utf-8 -*-
"""Unit tests cho cascade Xuất SRT trên menu chuột phải, xuất mốc MMS (API) & nút Done / In progress ở thẻ dự án Home."""
from __future__ import annotations

import os
from unittest.mock import patch

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QMenu

from src.core import cache_store
from src.core.sequence import Sequence
from src.core.types import SubtitleBlock, Word
from src.services import project_service, word_timing_store
from src.services.subtitle_document_service import SubtitleDocumentService
from src.ui.components.visual_timeline import VisualTimelineCanvas
from src.ui.components.welcome_dashboard import WelcomeDashboard


def test_export_mms_timings_includes_block_and_raw_mms_words(tmp_path, monkeypatch):
    monkeypatch.setattr(cache_store, "cache_dir", lambda name: str(tmp_path / name))
    audio_file = tmp_path / "lesson.wav"
    audio_file.write_bytes(b"0" * 1024)

    w1 = Word(0.50, 0.85, "hello", probability=0.94)
    w2 = Word(0.90, 1.30, "world", probability=0.88)
    w3 = Word(2.00, 2.40, "today", probability=0.91)
    word_timing_store.save(str(audio_file), [{"words": [w1, w2, w3]}], source="mms")

    blocks = [
        SubtitleBlock.from_seconds(0.50, 1.30, "hello world", words=[w1, w2], source=str(audio_file), words_source="mms"),
        SubtitleBlock.from_seconds(2.00, 2.40, "today", words=[w3], source=str(audio_file), words_source="mms"),
    ]

    # Xuất vùng [400ms, 1500ms) và dời gốc về 0 (origin_ms=400)
    payload = SubtitleDocumentService.export_mms_timings(
        blocks,
        audio_list=[str(audio_file)],
        in_ms=400,
        out_ms=1500,
        origin_ms=400,
    )
    assert payload["schema"] == "script_extractor_mms_timings_v1"
    assert payload["block_count"] == 1
    assert payload["blocks"][0]["start_ms"] == 100
    assert payload["blocks"][0]["end_ms"] == 900
    assert payload["blocks"][0]["words"][0] == {"word": "hello", "start_ms": 100, "end_ms": 450, "probability": 0.94}
    assert payload["raw_mms_word_count"] == 2
    assert [w["word"] for w in payload["raw_mms_words"]] == ["hello", "world"]
    assert payload["raw_mms_words"][0]["start_ms"] == 100

    compact = SubtitleDocumentService.export_mms_timings(
        blocks,
        audio_list=[str(audio_file)],
        in_ms=400,
        out_ms=1500,
        origin_ms=400,
        compact=True,
    )
    assert compact["schema"] == "script_extractor_mms_timings_v2"
    assert compact["mode"] == "compact"
    assert compact["range_ms"] == [0, 1100]
    assert compact["origin_ms"] == 400
    assert compact["block_count"] == 1
    assert compact["raw_mms_word_count"] == 2
    assert "raw_mms_words" not in compact
    assert compact["blocks"][0]["start_ms"] == 100
    assert compact["blocks"][0]["end_ms"] == 900
    assert compact["blocks"][0]["words"][0] == {
        "word": "hello",
        "start_ms": 100,
        "end_ms": 450,
        "probability": 0.94,
    }
    assert compact["clips"] == [{"id": 0, "name": "lesson.wav"}]
    assert compact["blocks"][0]["clip_id"] == 0


def _walk_menu_actions(menu: QMenu):
    for act in menu.actions():
        if act.isSeparator():
            continue
        yield act
        if act.menu() is not None:
            yield from _walk_menu_actions(act.menu())


def test_timeline_right_click_export_menu_cascades_srt_without_mms():
    _app = QApplication.instance() or QApplication([])
    c = VisualTimelineCanvas()
    c.sequence.audio_main.clips = [{"path": "a.mp4", "start_ms": 0, "end_ms": 10_000, "has_video": True, "has_audio": True}]
    c.sub_blocks = [(500, 1500), (2000, 3000)]
    c.sub_disabled = []
    c.duration_ms = 10_000

    emitted: list[tuple] = []
    c.export_requested.connect(lambda s, e, fmt, rb: emitted.append((s, e, fmt, rb)))

    # 1. Toàn timeline: một nhánh "Xuất SRT" chứa đúng 2 format; không còn MMS gốc.
    m_full = QMenu()
    c._fill_export_menu(m_full)
    srt_roots = [a for a in m_full.actions() if a.text() == "Xuất SRT"]
    assert len(srt_roots) == 1 and srt_roots[0].menu() is not None
    srt_menu = srt_roots[0].menu()
    assert [a.text().split(" (")[0] for a in srt_menu.actions()] == ["SRT thường", "SRT từng từ"]
    assert not any("MMS gốc" in a.text() for a in _walk_menu_actions(m_full))

    normal_act = next(a for a in srt_menu.actions() if a.text().startswith("SRT thường"))
    word_act = next(a for a in srt_menu.actions() if a.text().startswith("SRT từng từ (MMS)"))
    assert normal_act.isEnabled() and word_act.isEnabled()
    normal_act.trigger()
    assert emitted[-1] == (None, None, "srt", False)
    word_act.trigger()
    assert emitted[-1] == (None, None, "srt_words", False)

    # 2. Có vùng In/Out: mỗi format rẽ nhánh mốc giờ, vẫn cùng một nhóm Xuất SRT.
    m_io = QMenu()
    c._fill_export_menu(m_io, in_ms=400, out_ms=2500)
    srt_root = next(a for a in m_io.actions() if a.text() == "Xuất SRT")
    normal_sub = next(a for a in srt_root.menu().actions() if a.text().startswith("SRT thường")).menu()
    word_sub = next(a for a in srt_root.menu().actions() if a.text().startswith("SRT từng từ (MMS)")).menu()
    assert normal_sub is not None and word_sub is not None
    assert len(normal_sub.actions()) == 2 and len(word_sub.actions()) == 2
    normal_zero = next(a for a in normal_sub.actions() if "00:00" in a.text())
    normal_zero.trigger()
    assert emitted[-1] == (400, 2500, "srt", True)
    word_zero = next(a for a in word_sub.actions() if "00:00" in a.text())
    word_zero.trigger()
    assert emitted[-1] == (400, 2500, "srt_words", True)


def test_caption_block_menu_single_srt_cascade_without_duplicates_or_mms():
    _app = QApplication.instance() or QApplication([])
    c = VisualTimelineCanvas()
    c.sub_blocks = [(500, 1500), (2000, 3000)]
    c.sub_disabled = []
    c.duration_ms = 5000
    c.resize(1000, 300)
    c._set_selection([], {0})

    timeline_emitted: list[tuple] = []
    blocks_emitted: list[tuple] = []
    c.export_requested.connect(lambda s, e, fmt, rb: timeline_emitted.append((s, e, fmt, rb)))
    c.export_blocks_requested.connect(lambda idx, fmt, rb: blocks_emitted.append((idx, fmt, rb)))

    cap_top, cap_bottom = c._row(c._active_caption_track())
    menu = QMenu()
    c._populate_central_menu(
        menu,
        x=100, y=int((cap_top + cap_bottom) / 2), click_ms=1000,
        track=c._active_caption_track(), hit=None, block_idx=0, hit_marker=None, in_active_io=False,
    )

    export_roots = [a for a in menu.actions() if a.text().startswith("Xuất")]
    assert len(export_roots) == 1 and export_roots[0].text() == "Xuất SRT"
    srt_menu = export_roots[0].menu()
    assert [a.text() for a in srt_menu.actions()] == ["SRT thường", "SRT từng từ (MMS)"]
    assert not any("MMS gốc" in a.text() for a in _walk_menu_actions(menu))

    for idx, fmt_act in enumerate(srt_menu.actions()):
        fmt = ("srt", "srt_words")[idx]
        fmt_menu = fmt_act.menu()
        assert [a.text() for a in fmt_menu.actions()] == ["Đang chọn (1 câu)", "Toàn bộ (2 câu)"]
        sel_sub = fmt_menu.actions()[0].menu()
        assert sel_sub is not None and len(sel_sub.actions()) == 2
        next(a for a in sel_sub.actions() if "00:00" in a.text()).trigger()
        assert blocks_emitted[-1] == ({0}, fmt, True)
        fmt_menu.actions()[1].trigger()
        assert timeline_emitted[-1] == (None, None, fmt, False)


def test_export_word_chunks_clips_in_out_and_reports_missing_blocks():
    from io import StringIO

    from src.processors.subtitle_formatter import SubtitleFormatter

    blocks = [
        SubtitleBlock.from_seconds(
            0.30, 1.60, "hello, world! again",
            words=[Word(0.35, 0.55, "hello,"), Word(0.90, 1.30, "world!"), Word(1.45, 1.70, "again")],
            words_source="mms",
        ),
        SubtitleBlock.from_seconds(1.20, 1.40, "no word timings", words=None),
        SubtitleBlock.from_seconds(0.80, 0.90, "disabled", words=[Word(0.80, 0.90, "x")]),
    ]
    blocks[2].disabled = True

    chunks, fallback_blocks = SubtitleDocumentService.export_word_chunks(
        blocks, in_ms=400, out_ms=1500, origin_ms=400
    )
    assert fallback_blocks == 1
    assert chunks == [
        {"start": 0.0, "end": 0.15, "text": "hello,"},
        {"start": 0.5, "end": 0.9, "text": "world!"},
        {"start": 0.8, "end": 1.0, "text": "no word timings"},
        {"start": 1.05, "end": 1.1, "text": "again"},
    ]

    buf = StringIO()
    SubtitleFormatter.to_srt(buf, chunks)
    srt = buf.getvalue()
    assert "00:00:00,000 --> 00:00:00,150" in srt
    assert "hello," in srt and "world!" in srt and "again" in srt
    assert "no word timings" in srt

    timeline_chunks, timeline_fallback = SubtitleDocumentService.export_word_chunks(
        blocks, in_ms=400, out_ms=1500, origin_ms=None
    )
    assert timeline_fallback == 1
    assert timeline_chunks[0] == {"start": 0.4, "end": 0.55, "text": "hello,"}
    assert timeline_chunks[-1] == {"start": 1.45, "end": 1.5, "text": "again"}

    # Không có vùng In/Out và không rebase: giữ giờ timeline gốc.
    full_chunks, full_fallback = SubtitleDocumentService.export_word_chunks(
        blocks, block_indices={0}, origin_ms=None
    )
    assert full_fallback == 0
    assert full_chunks[0]["start"] == 0.35
    assert full_chunks[-1]["end"] == 1.70


def test_export_mms_compact_respects_in_out_timeline_and_rebase(tmp_path, monkeypatch):
    monkeypatch.setattr(word_timing_store, "cache_dir", lambda name: str(tmp_path / name))
    audio_file = tmp_path / "lesson.wav"
    audio_file.write_bytes(b"0" * 1024)
    w1 = Word(0.50, 0.85, "hello", probability=0.94)
    w2 = Word(0.90, 1.30, "world", probability=0.88)
    word_timing_store.save(str(audio_file), [{"words": [w1, w2]}], source="mms")
    blocks = [
        SubtitleBlock.from_seconds(
            0.30, 1.60, "hello world", words=[w1, w2], source=str(audio_file), words_source="mms"
        ),
    ]

    timeline = SubtitleDocumentService.export_mms_timings(
        blocks, audio_list=[str(audio_file)], in_ms=400, out_ms=1500, origin_ms=None, compact=True
    )
    assert timeline["origin_ms"] == 0
    assert timeline["range_ms"] == [400, 1500]
    assert timeline["blocks"][0]["start_ms"] == 400
    assert timeline["blocks"][0]["end_ms"] == 1500
    assert timeline["raw_mms_word_count"] == 2
    assert timeline["blocks"][0]["words"][0]["start_ms"] == 500
    assert timeline["blocks"][0]["words"][1]["end_ms"] == 1300

    rebased = SubtitleDocumentService.export_mms_timings(
        blocks, audio_list=[str(audio_file)], in_ms=400, out_ms=1500, origin_ms=400, compact=True
    )
    assert rebased["origin_ms"] == 400
    assert rebased["range_ms"] == [0, 1100]
    assert rebased["blocks"][0]["start_ms"] == 0
    assert rebased["blocks"][0]["end_ms"] == 1100
    assert rebased["blocks"][0]["words"][0]["start_ms"] == 100
    assert rebased["blocks"][0]["words"][1]["end_ms"] == 900


def test_export_mms_compact_clip_table_for_multiple_clips(tmp_path, monkeypatch):
    from src.services.asset_service import AssetService

    monkeypatch.setattr(word_timing_store, "cache_dir", lambda name: str(tmp_path / name))
    a_file = tmp_path / "Cấu hình A - Tập 1.wav"
    b_file = tmp_path / "Cấu hình B - Tập 2.wav"
    a_file.write_bytes(b"0" * 1024)
    b_file.write_bytes(b"0" * 1024)
    word_timing_store.save(
        str(a_file), [{"words": [Word(0.10, 0.30, "alpha"), Word(0.50, 0.70, "beta")]}], source="mms"
    )
    word_timing_store.save(
        str(b_file), [{"words": [Word(0.20, 0.40, "gamma"), Word(0.60, 0.80, "delta")]}], source="mms"
    )
    monkeypatch.setattr(
        AssetService,
        "clip_windows",
        staticmethod(lambda _paths: [(str(a_file), 1000, 1000, 1.0), (str(b_file), 2000, 1000, 1.0)]),
    )
    blocks = [
        SubtitleBlock.from_seconds(
            1.10, 1.70, "alpha beta",
            words=[Word(1.10, 1.30, "alpha"), Word(1.50, 1.70, "beta")],
            source=str(a_file), words_source="mms",
        ),
        SubtitleBlock.from_seconds(
            2.20, 2.80, "gamma delta",
            words=[Word(2.20, 2.40, "gamma"), Word(2.60, 2.80, "delta")],
            source=str(b_file), words_source="mms",
        ),
    ]
    payload = SubtitleDocumentService.export_mms_timings(
        blocks, audio_list=[str(a_file), str(b_file)], in_ms=1000, out_ms=3000, origin_ms=0, compact=True
    )
    assert payload["block_count"] == 2
    assert payload["raw_mms_word_count"] == 4
    assert payload["range_ms"] == [1000, 3000]
    assert payload["clips"] == [
        {"id": 0, "name": "Cấu hình A - Tập 1.wav"},
        {"id": 1, "name": "Cấu hình B - Tập 2.wav"},
    ]
    assert [blk["clip_id"] for blk in payload["blocks"]] == [0, 1]
    assert [blk["start_ms"] for blk in payload["blocks"]] == [1100, 2200]
    assert [blk["end_ms"] for blk in payload["blocks"]] == [1700, 2800]
    assert "raw_mms_words" not in payload


def test_project_status_persistence_and_dashboard_grayout_reopen(tmp_path):
    _app = QApplication.instance() or QApplication([])
    proj_path = str(tmp_path / "Class01.sesproj")
    seq = Sequence("Timeline")
    assert project_service.save_project(proj_path, [], {}, seq) is True
    assert project_service.inspect_project_preview(proj_path)["status"] == "in_progress"

    # Đánh dấu Done -> lưu bền vững vào .sesproj & cache preview cập nhật ngay
    assert project_service.set_project_status(proj_path, "done") is True
    assert project_service.inspect_project_preview(proj_path)["status"] == "done"
    assert project_service.load_project(proj_path)["status"] == "done"

    # save_project thông thường vẫn giữ trạng thái Done đã chọn
    assert project_service.save_project(proj_path, [], {}, seq) is True
    assert project_service.inspect_project_preview(proj_path)["status"] == "done"

    # Chuyển lại In progress
    assert project_service.set_project_status(proj_path, "in_progress") is True
    assert project_service.inspect_project_preview(proj_path)["status"] == "in_progress"

    # Kiểm tra UI WelcomeDashboard: grayout khi Done, mở lại khi user bấm chuyển sang In progress
    dash = WelcomeDashboard()
    try:
        item = project_service.inspect_project_preview(proj_path)
        item.update({"path": proj_path, "name": "Class01", "modified": "08/12/2026 12:00"})
        dash.set_recent_projects([item])
        dash.resize(960, 640)
        dash.show()
        _app.processEvents()
        card = dash._row_cards[0]

        opened: list[str] = []
        toggled: list[tuple[str, str]] = []
        dash.open_recent_requested.connect(opened.append)
        dash.project_status_toggled.connect(lambda p, st: toggled.append((p, st)))

        # Đang In progress -> bấm vào thẻ mở được
        assert card.property("done") is False
        assert card.btn_status.text() == "In progress"
        ev_open = QMouseEvent(
            QMouseEvent.Type.MouseButtonRelease,
            QPoint(12, 12), QPoint(12, 12),
            Qt.LeftButton, Qt.NoButton, Qt.NoModifier,
        )
        card.mouseReleaseEvent(ev_open)
        assert opened == [proj_path]

        # Bấm nút đánh dấu Done -> grayout và không mở khi click nhầm lên thẻ
        card.btn_status.click()
        assert toggled[-1] == (proj_path, "done")
        assert card.property("done") is True
        assert card.btn_status.text() == "Done"
        assert card.thumb_view._is_done is True
        opened.clear()
        card.mouseReleaseEvent(ev_open)
        assert opened == []

        # Bấm nút chuyển lại In progress -> hết grayout và mở lại được bình thường
        card.btn_status.click()
        assert toggled[-1] == (proj_path, "in_progress")
        assert card.property("done") is False
        assert card.btn_status.text() == "In progress"
        assert card.thumb_view._is_done is False
        card.mouseReleaseEvent(ev_open)
        assert opened == [proj_path]
    finally:
        dash.close()


def test_caption_block_time_header_has_no_arrow():
    """Khối phụ đề trong tab Biên tập không hiển thị mũi tên '-->' giữa hai ô thời gian."""
    from PySide6.QtWidgets import QLabel

    from src.ui.components.virtual_list import VirtualBlock

    _app = QApplication.instance() or QApplication([])
    block = VirtualBlock()
    try:
        assert block.entry_start is not None and block.entry_end is not None
        assert not any(lbl.text() == "-->" for lbl in block.findChildren(QLabel))
    finally:
        block.deleteLater()
