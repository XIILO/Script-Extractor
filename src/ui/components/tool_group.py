# -*- coding: utf-8 -*-
"""Cụm nút toolbar: các nút cùng chức năng nằm chung 1 khối nền bo góc (Gestalt: vùng chung).

Tách nhóm bằng khối nền thay cho vạch dọc: mắt thấy ngay nút nào đi với nút nào mà không thêm đường kẻ.
Cùng hình khối với SegmentedControl (#segmentedControl) để toolbar và tab con trông một hệ.
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QPushButton, QSizePolicy

TOOL_BUTTON_SIZE = 30


class ToolGroup(QFrame):
    def __init__(self, *buttons: QPushButton, parent=None):
        super().__init__(parent)
        self.setObjectName("toolGroup")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.setSpacing(2)
        for btn in buttons:
            btn.setParent(self)
            btn.setFixedSize(TOOL_BUTTON_SIZE, TOOL_BUTTON_SIZE)
            lay.addWidget(btn)
