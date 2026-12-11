# -*- coding: utf-8 -*-
"""Kiểm thử hồi quy cho phím tắt chỉnh sửa khối (Ctrl+B / Ctrl+J) và bố cục skeleton lớp phủ."""
from __future__ import annotations

from PySide6.QtCore import QRect, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractButton, QApplication, QListWidget, QPushButton, QScrollArea, QVBoxLayout, QWidget

from src.core.types import SubtitleBlock
from src.ui.components.transition_veil import SnapshotTransition
from src.ui.input_focus import is_typing_in_text_input
from src.ui.main_window import AppWindow
from src.ui.shortcut_engine import has_command_modifier


def _get_app():
    return QApplication.instance() or QApplication([])


def test_has_command_modifier():
    assert has_command_modifier("Ctrl+B") is True
    assert has_command_modifier("Ctrl+J") is True
    assert has_command_modifier("Alt+M") is True
    assert has_command_modifier("F5") is True
    assert has_command_modifier("Ctrl+Shift+X") is True
    assert has_command_modifier("C") is False
    assert has_command_modifier("Space") is False
    assert has_command_modifier("Shift+K") is False
    assert has_command_modifier("") is False


def test_settings_overlay_uses_same_duration_as_pages():
    """Mở Cài đặt phải dùng cùng thời lượng chuyển cảnh như các tab (trước đây hardcode 280ms → hiện nhanh hơn)."""
    from src.ui.components import transition_veil as veil

    assert veil.SETTINGS_MS == veil.PAGE_MS == veil.PANEL_MS == veil.TRANSITION_MS

    app = _get_app()
    win = AppWindow()
    try:
        win.resize(1280, 800)
        win.show()
        win.show_workspace()
        win._fx.flush()
        durations = []

        # Ghi lại thời lượng mà mỗi đường mở/đóng Cài đặt truyền cho lớp phủ (không chạy callback để khỏi đệ quy)
        win._fx.run = lambda apply, duration_ms, **_kw: durations.append(duration_ms)

        win._toggle_system_settings()
        assert durations == [veil.SETTINGS_MS], durations

        durations.clear()
        win._open_system_settings_dialog(0)
        assert durations == [veil.SETTINGS_MS], durations

        durations.clear()
        win._settings_open = True  # giả lập đang mở để đi vào nhánh đóng
        win._finish_settings(True)
        assert durations == [veil.SETTINGS_MS], durations
    finally:
        win.close()


def test_split_and_merge_shortcuts_while_cursor_in_text_area():
    app = _get_app()
    win = AppWindow()
    try:
        win.resize(1280, 800)
        win.show()
        win.show_workspace()
        win._show_page(1)
        win._fx.flush()
        QApplication.processEvents()

        blocks = [
            SubtitleBlock(start="00:00:01,000", end="00:00:05,000", text="Xin chao cac ban day la cau dau tien."),
            SubtitleBlock(start="00:00:05,200", end="00:00:09,000", text="Day la khoi thu hai de gop."),
        ]
        win.script_editor_panel.load_blocks_direct(blocks, "Test")
        QApplication.processEvents()
        QTest.qWait(40)

        vl = win.script_editor_panel.virtual_list
        vl._on_block_clicked(0, "normal")
        QApplication.processEvents()

        blk0 = next(w for w in vl.block_pool if w.isVisible() and w.current_idx == 0)
        blk0.text_area.setFocus()
        cur = blk0.text_area.textCursor()
        cur.setPosition(16)
        blk0.text_area.setTextCursor(cur)
        QApplication.processEvents()

        assert is_typing_in_text_input() is True

        # Ctrl+B phải tách đúng tại vị trí con trỏ (16) dù đang focus trong ô chữ
        QTest.keyClick(QApplication.focusWidget(), Qt.Key_B, Qt.ControlModifier)
        QApplication.processEvents()
        assert len(win.script_editor_panel.vm.blocks) == 3
        assert win.script_editor_panel.vm.blocks[0].text == "Xin chao cac ban"
        assert win.script_editor_panel.vm.blocks[1].text == "Day la cau dau tien."

        # Chọn lại 2 khối đầu và nhấn Ctrl+J trong khi con trỏ vẫn nằm trong ô chữ
        vl._on_block_clicked(0, "normal")
        vl._on_block_clicked(1, "ctrl")
        QApplication.processEvents()
        assert len(vl.selected_indices) == 2

        QTest.keyClick(QApplication.focusWidget(), Qt.Key_J, Qt.ControlModifier)
        QApplication.processEvents()
        assert len(win.script_editor_panel.vm.blocks) == 2
        assert "Xin chao cac ban" in win.script_editor_panel.vm.blocks[0].text
        assert "day la cau dau tien." in win.script_editor_panel.vm.blocks[0].text.lower()
    finally:
        win._fx._teardown()
        win.close()
        win.deleteLater()
        app.processEvents()


def test_skeleton_preserves_opaque_scroll_children_and_list_rows():
    app = _get_app()
    host = QWidget()
    host.resize(640, 420)
    scroll = QScrollArea(host)
    scroll.setGeometry(180, 10, 440, 380)
    scroll.setWidgetResizable(True)
    inner = QWidget()
    lay = QVBoxLayout(inner)
    lay.setContentsMargins(16, 16, 16, 16)
    btn = QPushButton("Nut trong ScrollArea", inner)
    btn.setMinimumHeight(40)
    lay.addWidget(btn)
    scroll.setWidget(inner)

    nav = QListWidget(host)
    nav.setGeometry(10, 10, 160, 380)
    nav.addItems(["Giao dien", "Cau hinh AI", "Phim tat"])

    host.show()
    app.processEvents()

    veil = SnapshotTransition(host)
    try:
        veil._region = QRect(0, 0, host.width(), host.height())
        veil._settle_layouts()
        _regions, items = veil._skeleton_blocks()
        assert len(items) >= 4  # 3 dòng QListWidget + nút bên trong QScrollArea
        out_rows = []
        row_count = veil._view_rows(nav, host, QRect(0, 0, 640, 420), out_rows)
        assert row_count == 3
        assert len(out_rows) == 3

        btn_tl = btn.mapTo(host, btn.rect().topLeft())
        btn_expected = QRect(btn_tl, btn.size())
        assert any(rect.toRect().center() == btn_expected.center() for rect, _r, _k in items)
    finally:
        veil._teardown()
        veil.deleteLater()
        host.close()
        host.deleteLater()
        app.processEvents()
