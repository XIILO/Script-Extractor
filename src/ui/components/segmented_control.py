# -*- coding: utf-8 -*-
"""Nút phân đoạn: chọn 1 trong vài lựa chọn, thấy hết các lựa chọn cùng lúc (QSS #segmentedControl)."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QPushButton, QButtonGroup, QSizePolicy

# Khoảng đệm đều 4 phía giữa khung xám và viên nút trắng
SEGMENT_INSET = 3


class SegmentedControl(QFrame):
    def __init__(self, labels, button_height: int = 32, expand: bool = False, parent=None):
        super().__init__(parent)
        self.setObjectName("segmentedControl")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setSizePolicy(QSizePolicy.Expanding if expand else QSizePolicy.Maximum, QSizePolicy.Fixed)
        # Khung cao đúng nút + đệm 2 bên: nút luôn nằm giữa theo chiều dọc, không lệch lên/xuống
        self.setFixedHeight(button_height + 2 * SEGMENT_INSET)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(SEGMENT_INSET, SEGMENT_INSET, SEGMENT_INSET, SEGMENT_INSET)
        lay.setSpacing(2)
        # id nút = vị trí trong labels
        self.group = QButtonGroup(self)
        for idx, label in enumerate(labels):
            btn = QPushButton(label, self)
            btn.setObjectName("segmentButton")
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setFixedHeight(button_height)
            # QSS min-height (của theme chung) ghi đè setFixedHeight khi polish: chốt chiều cao ngay trong QSS của nút
            btn.setStyleSheet(f"min-height: {button_height}px; max-height: {button_height}px;")
            self.group.addButton(btn, idx)
            lay.addWidget(btn, 1 if expand else 0, Qt.AlignVCenter)
