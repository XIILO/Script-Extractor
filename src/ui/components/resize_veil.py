# -*- coding: utf-8 -*-
"""Lớp phủ mờ cho preview trong lúc kéo giãn.

Pattern của các trình phát lớn: khi người dùng đang kéo/đổi kích thước, không vẽ lại nội dung
từng khung (vừa đắt vừa nhoè), mà phủ một lớp mờ lên và tạm dừng các luồng xử lý nặng của preview;
khi thả tay mới layout + vẽ lại đúng một lần.
"""
from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QRect, QRectF, Qt, QVariantAnimation
from PySide6.QtGui import (
    QColor,
    QImage,
    QLinearGradient,
    QPainter,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import QWidget

from src.ui.theme_manager import theme

MAX_BLUR_WIDTH = 220
MAX_PREVIEW_WIDTH = 640
FADE_IN_MS = 95
FADE_OUT_MS = 120


def _separable_gaussian_pass(src: QImage, step: int) -> QImage:
    """Một lượt lọc Gaussian tách trục ngang + dọc thuần QPainter (không dùng QGraphicsScene)."""
    # Trọng số chuông Gaussian chuẩn hóa (0.12, 0.23, 0.30, 0.23, 0.12) => alpha cộng dồn chính xác
    taps = (
        (-2 * step, 1.00),
        (-step, 0.657),
        (0, 0.462),
        (step, 0.261),
        (2 * step, 0.120),
    )
    horiz = QImage(src.size(), QImage.Format_ARGB32_Premultiplied)
    horiz.fill(Qt.black)
    p = QPainter(horiz)
    p.setRenderHint(QPainter.SmoothPixmapTransform, True)
    for dx, alpha in taps:
        p.setOpacity(alpha)
        p.drawImage(dx, 0, src)
    p.end()

    out = QImage(src.size(), QImage.Format_ARGB32_Premultiplied)
    out.fill(Qt.black)
    p = QPainter(out)
    p.setRenderHint(QPainter.SmoothPixmapTransform, True)
    for dy, alpha in taps:
        p.setOpacity(alpha)
        p.drawImage(0, dy, horiz)
    p.end()
    return out


def make_blurred_pixmap(
    source: QImage | QPixmap | None,
    target_width: int = MAX_BLUR_WIDTH,
) -> QPixmap | None:
    """Tạo đúng 1 bản Gaussian Blur tĩnh (chạy 1 lần lúc bắt đầu kéo, giới hạn <=220px).

    Thuần QImage + QPainter (tách trục ngang/dọc), không dùng QGraphicsScene/QGraphicsBlurEffect
    nên an toàn tuyệt đối với GC PySide6 và đạt <1ms trên UI thread.
    """
    if source is None or source.isNull():
        return None
    img = source.toImage() if isinstance(source, QPixmap) else source
    if img.isNull() or img.width() <= 0 or img.height() <= 0:
        return None

    capped = max(32, min(int(target_width), MAX_BLUR_WIDTH))
    w1 = max(32, min(capped, img.width()))
    small = img.scaledToWidth(w1, Qt.FastTransformation)
    if small.isNull():
        return None
    blurred = _separable_gaussian_pass(small, step=2)
    blurred = _separable_gaussian_pass(blurred, step=4)
    return QPixmap.fromImage(blurred)


def make_preview_pixmap(
    source: QImage | QPixmap | None,
    max_width: int = MAX_PREVIEW_WIDTH,
) -> QPixmap | None:
    """Tạo bản sao gọn (<=640px) chỉ dùng trong nhịp cross-fade vào/ra để không bị giật khung."""
    if source is None or source.isNull():
        return None
    img = source.toImage() if isinstance(source, QPixmap) else source
    if img.isNull() or img.width() <= 0 or img.height() <= 0:
        return None
    if img.width() > max_width:
        img = img.scaledToWidth(max_width, Qt.FastTransformation)
    return QPixmap.fromImage(img)


class ResizeVeil(QWidget):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._opaque_backdrop = False
        self._sharp_pixmap: QPixmap | None = None
        self._blurred_pixmap: QPixmap | None = None
        self._veil_opacity: float = 0.0
        self._fading_out: bool = False
        self._fade_out_callback = None
        self._theme_connected = False

        # Không nhận chuột: mọi cú kéo vẫn tới splitter/preview bên dưới
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WA_TranslucentBackground, True)

        self._anim = QVariantAnimation(self)
        self._anim.valueChanged.connect(self._on_anim_value)
        self._anim.finished.connect(self._on_anim_finished)

        theme.theme_changed.connect(self._on_theme_changed)
        self._theme_connected = True
        self.hide()

    def _on_theme_changed(self, *_args) -> None:
        if self.isVisible():
            self.update()

    def _disconnect_theme(self) -> None:
        if self._theme_connected:
            try:
                theme.theme_changed.disconnect(self._on_theme_changed)
            except (RuntimeError, TypeError):
                pass
            self._theme_connected = False

    def _on_anim_value(self, value) -> None:
        self._veil_opacity = max(0.0, min(1.0, float(value)))
        self.update()

    def _on_anim_finished(self) -> None:
        if not self._fading_out:
            return
        self._fading_out = False
        cb = self._fade_out_callback
        self._fade_out_callback = None
        if not self._opaque_backdrop:
            self.hide()
        self.clear_snapshot()
        if cb is not None:
            cb()

    def set_opaque_backdrop(self, enabled: bool) -> None:
        """Chuyển sang chế độ nền đặc (dùng làm trang thay thế QVideoWidget khi đang kéo giãn)."""
        self._opaque_backdrop = bool(enabled)
        self.setAttribute(Qt.WA_OpaquePaintEvent, self._opaque_backdrop)
        self.setAttribute(Qt.WA_NoSystemBackground, not self._opaque_backdrop)
        self.setAttribute(Qt.WA_TranslucentBackground, not self._opaque_backdrop)

    def set_snapshot(self, source: QImage | QPixmap | None) -> None:
        """Lưu đúng một ảnh mờ tĩnh (+ bản gọn để cross-fade) của khung hình trước khi kéo giãn."""
        self._blurred_pixmap = make_blurred_pixmap(source)
        self._sharp_pixmap = make_preview_pixmap(source) if self._opaque_backdrop else None
        self.update()

    def clear_snapshot(self) -> None:
        """Giải phóng ảnh mờ ngay khi kết thúc kéo giãn."""
        self._blurred_pixmap = None
        self._sharp_pixmap = None

    def fade_in(self, duration_ms: int = FADE_IN_MS) -> None:
        """Hiện lớp phủ mượt mà (OutCubic), đảo chiều êm nếu đang fade-out dở."""
        self._fading_out = False
        self._fade_out_callback = None
        if not self._opaque_backdrop:
            self.raise_()
            self.show()
        if self._anim.state() == QVariantAnimation.Running:
            self._anim.stop()
        if self._veil_opacity >= 0.99 or duration_ms <= 0:
            self._veil_opacity = 1.0
            self.update()
            return
        self._anim.setDuration(int(duration_ms))
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.setStartValue(self._veil_opacity)
        self._anim.setEndValue(1.0)
        self._anim.start()

    def fade_out(self, on_finished=None, duration_ms: int = FADE_OUT_MS) -> None:
        """Tắt lớp phủ mượt mà (InOutCubic) rồi mới ẩn/giải phóng snapshot."""
        if self._anim.state() == QVariantAnimation.Running:
            self._anim.stop()
        if (not self.isVisible() and not self._opaque_backdrop) or self._veil_opacity <= 0.01 or duration_ms <= 0:
            self._fading_out = False
            self._fade_out_callback = None
            self._veil_opacity = 0.0
            if not self._opaque_backdrop:
                self.hide()
            self.clear_snapshot()
            if on_finished is not None:
                on_finished()
            return
        self._fading_out = True
        self._fade_out_callback = on_finished
        self._anim.setDuration(int(duration_ms))
        self._anim.setEasingCurve(QEasingCurve.InOutCubic)
        self._anim.setStartValue(self._veil_opacity)
        self._anim.setEndValue(0.0)
        self._anim.start()

    def snap_hidden(self) -> None:
        """Dừng animation ngay lập tức và giải phóng tài nguyên (dùng khi ẩn/đóng widget)."""
        if self._anim.state() == QVariantAnimation.Running:
            self._anim.stop()
        self._fading_out = False
        self._fade_out_callback = None
        self._veil_opacity = 0.0
        self.clear_snapshot()

    def hideEvent(self, event):  # noqa: N802 (API Qt)
        super().hideEvent(event)
        self.snap_hidden()

    def closeEvent(self, event):  # noqa: N802 (API Qt)
        self.snap_hidden()
        self._disconnect_theme()
        super().closeEvent(event)

    @staticmethod
    def _fit_pixmap_rect(bounds: QRect, pixmap: QPixmap) -> QRect:
        pw, ph = pixmap.width(), pixmap.height()
        if pw <= 0 or ph <= 0:
            return bounds
        scale = min(bounds.width() / pw, bounds.height() / ph)
        dw = max(1, int(pw * scale))
        dh = max(1, int(ph * scale))
        return QRect((bounds.width() - dw) // 2, (bounds.height() - dh) // 2, dw, dh)

    def paintEvent(self, event):  # noqa: N802 (API Qt)
        rect = self.rect()
        if rect.width() <= 0 or rect.height() <= 0:
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        op = self._veil_opacity

        if self._opaque_backdrop:
            # Nền đen chuẩn bề mặt video (khớp 100% với QVideoWidget ở cả Light & Dark, không chớp trắng)
            painter.fillRect(rect, Qt.black)
            if op < 0.99 and self._sharp_pixmap is not None and not self._sharp_pixmap.isNull():
                painter.drawPixmap(self._fit_pixmap_rect(rect, self._sharp_pixmap), self._sharp_pixmap)
            if op > 0.01 and self._blurred_pixmap is not None and not self._blurred_pixmap.isNull():
                painter.save()
                painter.setOpacity(op)
                painter.drawPixmap(self._fit_pixmap_rect(rect, self._blurred_pixmap), self._blurred_pixmap)
                painter.restore()
            # Lớp gradient tối cinema dịu mắt (giữ nguyên tông màu video, hòa mượt vào viền đen letterbox)
            if op > 0.01:
                cx, cy = rect.width() * 0.5, rect.height() * 0.5
                radius = max(1.0, max(rect.width(), rect.height()) * 0.72)
                vignette = QRadialGradient(cx, cy, radius)
                vignette.setColorAt(0.0, QColor(0, 0, 0, int(18 * op)))
                vignette.setColorAt(0.65, QColor(0, 0, 0, int(42 * op)))
                vignette.setColorAt(1.0, QColor(0, 0, 0, int(92 * op)))
                painter.fillRect(rect, vignette)
                painter.setPen(QPen(theme.qcolor("outline_variant", int(70 * op)), 1))
                painter.setBrush(Qt.NoBrush)
                painter.drawRect(QRectF(rect).adjusted(0.5, 0.5, -0.5, -0.5))
            return

        # Chế độ lớp phủ trong suốt đặt trên media_studio: gradient tối cinema rất nhẹ, KHÔNG phủ trắng đục
        if op <= 0.01:
            return
        if self._blurred_pixmap is not None and not self._blurred_pixmap.isNull():
            painter.save()
            painter.setOpacity(op)
            painter.drawPixmap(self._fit_pixmap_rect(rect, self._blurred_pixmap), self._blurred_pixmap)
            painter.restore()

        grad = QLinearGradient(0.0, 0.0, 0.0, float(rect.height()))
        grad.setColorAt(0.0, QColor(0, 0, 0, int(36 * op)))
        grad.setColorAt(0.5, QColor(0, 0, 0, int(12 * op)))
        grad.setColorAt(1.0, QColor(0, 0, 0, int(42 * op)))
        painter.fillRect(rect, grad)
        painter.setPen(QPen(theme.qcolor("outline_variant", int(75 * op)), 1))
        painter.setBrush(Qt.NoBrush)
        painter.drawRect(QRectF(rect).adjusted(0.5, 0.5, -0.5, -0.5))
