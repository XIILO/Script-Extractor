# -*- coding: utf-8 -*-
"""Lớp phủ mờ cho preview trong lúc kéo giãn.

Pattern của các trình phát lớn: khi người dùng đang kéo/đổi kích thước, không vẽ lại nội dung
từng khung (vừa đắt vừa nhoè), mà phủ một lớp mờ lên và tạm dừng các luồng xử lý nặng của preview;
khi thả tay mới layout + vẽ lại đúng một lần.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QWidget


class ResizeVeil(QWidget):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        # Không nhận chuột: mọi cú kéo vẫn tới splitter/preview bên dưới
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.hide()

    def paintEvent(self, event):  # noqa: N802 (API Qt)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(Qt.NoPen)
        # Hai lớp: nền tối vừa + quầng sáng mờ ở giữa, đọc ra như "tấm kính mờ" thay vì khung đen
        painter.setBrush(QColor(0, 0, 0, 110))
        painter.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 10, 10)
        painter.setBrush(QColor(255, 255, 255, 12))
        inner = self.rect().adjusted(18, 88, -18, -88)
        if inner.width() > 0 and inner.height() > 0:
            painter.drawRoundedRect(inner, 8, 8)
