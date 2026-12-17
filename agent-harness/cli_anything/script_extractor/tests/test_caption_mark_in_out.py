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
        theme.install(app, APP_QSS)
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


def test_double_click_caption_requests_edit_on_timeline():
    from PySide6.QtCore import QPoint
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtTest import QTest

    from src.core.sequence import Sequence
    from src.ui.components.visual_timeline import VisualTimelineCanvas

    app = _get_app()
    seq = Sequence("DoubleClick")
    seq.caption_main.subtitle_blocks = [SubtitleBlock.from_seconds(1.0, 3.0, "Xin chào")]
    canvas = VisualTimelineCanvas()
    try:
        canvas.set_sequence(seq)
        canvas.set_subtitle_blocks(seq.caption_main.subtitle_blocks)
        canvas.set_duration(4000)
        canvas.resize(1000, 320)
        canvas.show()
        app.processEvents()

        requested = []
        canvas.caption_text_edit_requested.connect(lambda idx, rect: requested.append((idx, rect)))

        cap_top, cap_bottom = canvas._row(seq.caption_main)
        x = int((2000 - canvas.view_start_ms) / max(1.0, canvas.view_duration_ms) * canvas.width())
        y = int((cap_top + cap_bottom) / 2)
        # Gửi thẳng sự kiện double-click (QTest.mouseDClick để lại trạng thái chuột ảnh hưởng test timing sau).
        ev = QMouseEvent(
            QMouseEvent.MouseButtonDblClick, QPoint(x, y), Qt.LeftButton, Qt.LeftButton, Qt.NoModifier
        )
        app.sendEvent(canvas, ev)
        app.processEvents()

        assert requested and requested[0][0] == 0
        assert requested[0][1].width() >= 40 and requested[0][1].height() >= 24
    finally:
        canvas.hide()
        canvas.close()
        canvas.deleteLater()
        app.processEvents()
        QTest.qWait(100)
        app.processEvents()


def test_double_click_preview_requests_edit_only_with_subtitle():
    from PySide6.QtCore import QPoint
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtTest import QTest

    from src.ui.components.video_preview import VideoPreviewWidget

    app = _get_app()
    preview = VideoPreviewWidget()
    try:
        preview.resize(640, 360)
        preview.set_subtitle_text("Xin chào")
        preview.show()
        app.processEvents()

        preview_requested = []
        preview.subtitle_double_clicked.connect(lambda rect: preview_requested.append(rect))

        def _dblclick():
            ev = QMouseEvent(
                QMouseEvent.MouseButtonDblClick,
                QPoint(preview.width() // 2, preview.height() // 2),
                Qt.LeftButton, Qt.LeftButton, Qt.NoModifier,
            )
            app.sendEvent(preview, ev)
            app.processEvents()

        _dblclick()
        assert preview_requested and preview_requested[0].width() > 0

        # Không có phụ đề đang hiện thì không mở sửa từ preview.
        preview.set_subtitle_text("")
        preview_requested.clear()
        _dblclick()
        assert preview_requested == []
    finally:
        preview.hide()
        preview.close()
        preview.deleteLater()
        app.processEvents()
        QTest.qWait(100)
        app.processEvents()


def test_caption_quick_edit_dialog_ctrl_enter_accepts():
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QDialog

    from src.ui.panels.scripteditor.panel import _CaptionTextEditDialog

    app = _get_app()
    dlg = _CaptionTextEditDialog("Chữ cũ")
    try:
        dlg.show()
        app.processEvents()
        dlg.edit.setPlainText("Chữ mới")
        QTest.keyClick(dlg.edit, Qt.Key_Return, Qt.ControlModifier)
        app.processEvents()
        assert dlg.result() == QDialog.Accepted
        assert dlg.text() == "Chữ mới"
    finally:
        dlg.close()
        dlg.deleteLater()
        app.processEvents()


def test_caption_quick_edit_commit_auto_syncs_and_undo(monkeypatch):
    from PySide6.QtWidgets import QDialog

    import src.ui.panels.scripteditor.panel as panel_mod

    app = _get_app()
    studio = MediaStudioPanel()
    editor = ScriptEditorPanel(media_studio=studio)
    canvas = studio.audio_station.timeline_canvas
    canvas.set_duration(6000)

    class FakeDialog:
        def __init__(self, text, parent=None, anchor=None):
            self._text = text

        def exec(self):
            return QDialog.Accepted

        def text(self):
            return "Xin chào đã sửa"

    monkeypatch.setattr(panel_mod, "_CaptionTextEditDialog", FakeDialog)
    try:
        blocks = [
            SubtitleBlock.from_seconds(1.0, 3.0, "Xin chào"),
            SubtitleBlock.from_seconds(3.5, 5.0, "Câu hai"),
        ]
        editor.load_blocks_direct(blocks, "Test")
        editor._update_timeline_blocks()
        canvas.set_position(1500)
        app.processEvents()

        # Đi đường double-click preview: lấy block tại playhead rồi mở dialog.
        editor._on_preview_subtitle_double_clicked(None)
        app.processEvents()
        assert editor.vm.blocks[0].text == "Xin chào đã sửa"
        assert editor.virtual_list._blocks[0].text == "Xin chào đã sửa"
        assert canvas.sub_texts[0] == "Xin chào đã sửa"
        assert studio.video_preview._current_text == "Xin chào đã sửa"

        # Undo trả lại chữ cũ và đồng bộ lại timeline.
        editor.vm.undo(0)
        app.processEvents()
        assert editor.vm.blocks[0].text == "Xin chào"
        assert canvas.sub_texts[0] == "Xin chào"
    finally:
        editor.close()
        studio.close()
        editor.deleteLater()
        studio.deleteLater()
        app.processEvents()
