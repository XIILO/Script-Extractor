# -*- coding: utf-8 -*-
"""Lớp phủ mờ cho preview trong lúc kéo giãn.

Pattern của các trình phát lớn: khi người dùng đang kéo/đổi kích thước, không vẽ lại nội dung
từng khung (vừa đắt vừa nhoè), mà phủ một lớp mờ lên và tạm dừng các luồng xử lý nặng của preview;
khi thả tay mới layout + vẽ lại đúng một lần.
"""
from __future__ import annotations

from PySide6.QtCore import QRect, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QWidget


MAX_BLUR_WIDTH = 96


def make_blurred_pixmap(
    source: QImage | QPixmap | None,
    target_width: int = 72,
) -> QPixmap | None:
    """Tạo bản thu nhỏ làm mờ cực nhẹ (<0.3ms, giới hạn <=96px ~20KB), không chặn luồng UI.

    Bước 1 hạ nhanh xuống kích thước nhỏ bằng FastTransformation (tránh lọc cả khung 4K trên UI thread);
    bước 2 làm mềm trên ảnh tí hon (~2.800 pixel) bằng SmoothTransformation.
    """
    if source is None or source.isNull():
        return None
    img = source.toImage() if isinstance(source, QPixmap) else source
    if img.isNull() or img.width() <= 0 or img.height() <= 0:
        return None

    capped = max(16, min(int(target_width), MAX_BLUR_WIDTH))
    w1 = max(16, min(capped, img.width()))
    small = img.scaledToWidth(w1, Qt.FastTransformation)
    if small.isNull():
        return None
    # Nhịp làm mềm trên ảnh tí hon (<100px): tạo hiệu ứng kính mờ mượt mà không tốn CPU
    w2 = max(12, w1 // 2)
    if small.width() > w2:
        soft = small.scaledToWidth(w2, Qt.SmoothTransformation)
        if not soft.isNull():
            small = soft.scaled(small.size(), Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    return QPixmap.fromImage(small)


class ResizeVeil(QWidget):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._opaque_backdrop = False
        self._blurred_pixmap: QPixmap | None = None
        # Không nhận chuột: mọi cú kéo vẫn tới splitter/preview bên dưới
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.hide()

    def set_opaque_backdrop(self, enabled: bool) -> None:
        """Chuyển sang chế độ nền đặc (dùng làm trang thay thế QVideoWidget khi đang kéo giãn)."""
        self._opaque_backdrop = bool(enabled)
        self.setAttribute(Qt.WA_OpaquePaintEvent, self._opaque_backdrop)
        self.setAttribute(Qt.WA_NoSystemBackground, not self._opaque_backdrop)
        self.setAttribute(Qt.WA_TranslucentBackground, not self._opaque_backdrop)

    def set_snapshot(self, source: QImage | QPixmap | None) -> None:
        """Lưu đúng một ảnh mờ tĩnh của khung hình trước khi kéo giãn."""
        self._blurred_pixmap = make_blurred_pixmap(source)
        self.update()

    def clear_snapshot(self) -> None:
        """Giải phóng ảnh mờ ngay khi kết thúc kéo giãn."""
        if self._blurred_pixmap is not None:
            self._blurred_pixmap = None

    def hideEvent(self, event):  # noqa: N802 (API Qt)
        super().hideEvent(event)
        self.clear_snapshot()

    def paintEvent(self, event):  # noqa: N802 (API Qt)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)

        rect = self.rect()
        if rect.width() <= 0 or rect.height() <= 0:
            return

        if self._opaque_backdrop:
            painter.fillRect(rect, QColor(14, 14, 18))
            if self._blurred_pixmap is not None and not self._blurred_pixmap.isNull():
                pw = self._blurred_pixmap.width()
                ph = self._blurred_pixmap.height()
                if pw > 0 and ph > 0:
                    scale = min(rect.width() / pw, rect.height() / ph)
                    dw = max(1, int(pw * scale))
                    dh = max(1, int(ph * scale))
                    target = QRect((rect.width() - dw) // 2, (rect.height() - dh) // 2, dw, dh)
                    painter.drawPixmap(target, self._blurred_pixmap)
            # Lớp kính mờ phủ lên ảnh blur để dịu mắt và ẩn hoàn toàn độ phân giải thấp
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(12, 12, 16, 105))
            painter.drawRect(rect)
            sheen = rect.adjusted(12, 12, -12, -12)
            if sheen.width() > 20 and sheen.height() > 20:
                painter.setPen(QPen(QColor(255, 255, 255, 22), 1))
                painter.setBrush(QColor(255, 255, 255, 10))
                painter.drawRoundedRect(QRectF(sheen), 10.0, 10.0)
            return

        # Chế độ lớp phủ trong suốt đặt trên media_studio (giữ tương thích main_window._resize_veil)
        box = rect.adjusted(1, 1, -1, -1)
        path = QPainterPath()
        path.addRoundedRect(QRectF(box), 10.0, 10.0)
        painter.setClipPath(path)

        if self._blurred_pixmap is not None and not self._blurred_pixmap.isNull():
            painter.drawPixmap(box, self._blurred_pixmap)

        painter.setPen(Qt.NoPen)
        # Lớp phủ kính mờ nhẹ: giữ rõ nền blur bên dưới thay vì phủ đen đặc
        painter.setBrush(QColor(0, 0, 0, 72))
        painter.drawRoundedRect(box, 10, 10)
        painter.setBrush(QColor(255, 255, 255, 14))
        inner = rect.adjusted(18, 88, -18, -88)
        if inner.width() > 0 and inner.height() > 0:
            painter.drawRoundedRect(inner, 8, 8)
