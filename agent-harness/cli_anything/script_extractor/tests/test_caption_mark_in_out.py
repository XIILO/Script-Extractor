# -*- coding: utf-8 -*-
"""Kiểm thử hồi quy cho chức năng tạo khối phụ đề mới trên Timeline bằng phím 1 (Mark In) -> phím 3 (Mark Out)."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from src.core.system_settings import DEFAULT_SHORTCUTS
from src.core.types import SubtitleBlock
from src.ui.components.media_studio_panel import MediaStudioPanel
from src.ui.components.system_settings_dialog import SHORTCUT_LABELS
from src.ui.panels.scripteditor.panel import ScriptEditorPanel
from src.ui.theme import APP_QSS
from src.ui.theme_manager import theme


def _get_app() -> QApplication:
    app = QApplication.instance() or QApplication([])
    if not getattr(theme, "_installed", False):
        theme.install(app, APP_QSS, "light")
    return app


def test_caption_mark_shortcuts_registered_without_conflict():
    assert DEFAULT_SHORTCUTS["caption_mark_in"] == "1"
    assert DEFAULT_SHORTCUTS["caption_mark_out"] == "3"
    assert "caption_mark_in" in SHORTCUT_LABELS
    assert "caption_mark_out" in SHORTCUT_LABELS
    # Không trùng với bất kỳ phím tắt mặc định nào khác (chuỗi rỗng = chưa gán, không tính)
    seqs = [v for v in DEFAULT_SHORTCUTS.values() if v]
    assert len(seqs) == len(set(seqs))


def test_caption_mark_in_out_creates_block_and_validates_edges():
    app = _get_app()
    studio = MediaStudioPanel()
    editor = ScriptEditorPanel(media_studio=studio)
    canvas = studio.audio_station.timeline_canvas
    canvas.set_duration(20000)

    try:
        # 1. Bấm 3 trước khi bấm 1 -> báo nhắc, không tạo khối
        msg_no_in = canvas.set_caption_mark_out(3000)
        assert msg_no_in
        assert len(editor.vm.blocks) == 0

        # 2. Bấm 1 tại 2000ms -> di chuyển playhead tới 5500ms -> bấm 3 -> tạo khối #1 [2000, 5500]
        canvas.set_position(2000)
        assert canvas.set_caption_mark_in() == ""
        assert canvas._pending_caption_in == 2000

        # Bấm 3 trùng vị trí -> giữ nguyên điểm đầu để người dùng dời playhead
        assert canvas.set_caption_mark_out(2000)
        assert canvas._pending_caption_in == 2000

        # Bấm 3 khoảng quá ngắn (<50ms) -> giữ nguyên điểm đầu
        assert canvas.set_caption_mark_out(2030)
        assert canvas._pending_caption_in == 2000

        canvas.set_position(5500)
        assert canvas.set_caption_mark_out() == ""
        app.processEvents()

        assert canvas._pending_caption_in is None
        assert len(editor.vm.blocks) == 1
        assert editor.vm.blocks[0].start_ms == 2000
        assert editor.vm.blocks[0].end_ms == 5500
        assert canvas.sub_blocks == [(2000, 5500)]
        assert canvas.selected_blocks == {0}

        # 3. Đánh dấu ngược (phím 1 tại 9000ms, dời lùi về 5500ms chạm mép khối 1, bấm 3) -> tạo khối liền kề [5500, 9000]
        canvas.set_position(9000)
        assert canvas.set_caption_mark_in() == ""
        canvas.set_position(5500)
        assert canvas.set_caption_mark_out() == ""
        app.processEvents()

        assert len(editor.vm.blocks) == 2
        assert [(b.start_ms, b.end_ms) for b in editor.vm.blocks] == [(2000, 5500), (5500, 9000)]
        assert canvas.selected_blocks == {1}

        # 4. Khoảng chồng lên khối hiện có -> từ chối và giữ nguyên điểm đầu
        assert canvas.set_caption_mark_in(4000) == ""
        err_overlap = canvas.set_caption_mark_out(6500)
        assert err_overlap
        assert canvas._pending_caption_in == 4000
        assert len(editor.vm.blocks) == 2

        # 5. Esc (clear_selection) huỷ điểm đầu đang chờ
        canvas.clear_selection()
        assert canvas._pending_caption_in is None

        # 6. Track đang khoá hoặc ẩn -> từ chối
        active_cap = canvas._active_caption_track()
        active_cap.locked = True
        assert canvas.set_caption_mark_in(10000)
        active_cap.locked = False
        active_cap.hidden = True
        assert canvas.set_caption_mark_in(10000)
        active_cap.hidden = False

        # 7. Undo trả lại đúng trạng thái trước khi tạo khối thứ 2
        assert editor.vm.undo(0) == ("block", True)
        app.processEvents()
        assert len(editor.vm.blocks) == 1
        assert (editor.vm.blocks[0].start_ms, editor.vm.blocks[0].end_ms) == (2000, 5500)
    finally:
        editor.close()
        studio.close()
        editor.deleteLater()
        studio.deleteLater()
        app.processEvents()
