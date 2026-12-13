# -*- coding: utf-8 -*-
"""Thư viện lớp phủ Gaussian Blur + chuyển cảnh mượt cho widget nặng khi kéo giãn (PySide6).

Thiết kế dạng module độc lập, không phụ thuộc cứng vào ứng dụng, có thể tái sử dụng cho mọi
widget nặng (video preview, waveform, timeline, biểu đồ, 3D viewport):
- ``ResizeVeilStyle``: cấu hình màu nền, độ mờ, thời lượng fade-in/out, gradient cinema.
- ``ResizeVeil``: widget lớp phủ hỗ trợ ``fit_to()``, ``set_snapshot()``, ``fade_in()``, ``fade_out()``.
- ``ResizeVeilController``: bộ điều phối gọn nhẹ gắn vào bất kỳ cặp ``(host, target)`` nào.
- ``make_blurred_pixmap`` / ``make_preview_pixmap``: hàm tiện ích Gaussian blur thuần QPainter.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QObject,
    QPoint,
    QRect,
    QRectF,
    Qt,
    QTimer,
    QVariantAnimation,
)
from PySide6.QtGui import (
    QColor,
    QImage,
    QLinearGradient,
    QPainter,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import QApplication, QSplitter, QWidget

try:
    from src.ui.theme_manager import theme as _app_theme
except Exception:  # pragma: no cover — cho phép dùng độc lập ngoài dự án
    _app_theme = None

__all__ = [
    "DEFAULT_STYLE",
    "FADE_IN_MS",
    "FADE_OUT_MS",
    "MAX_BLUR_WIDTH",
    "MAX_PREVIEW_WIDTH",
    "ResizeVeil",
    "ResizeVeilController",
    "ResizeVeilStyle",
    "SplitterHoldWatcher",
    "make_blurred_pixmap",
    "make_preview_pixmap",
]

MAX_BLUR_WIDTH = 96
MAX_PREVIEW_WIDTH = 640
FADE_IN_MS = 45
FADE_OUT_MS = 110
DEFAULT_SETTLE_MS = 90
DEFAULT_RESUME_HOLD_MS = 36


@dataclass(frozen=True)
class ResizeVeilStyle:
    """Cấu hình trực quan có thể tùy biến khi tái sử dụng ResizeVeil cho các view khác nhau."""

    backdrop: QColor | None = None
    border_color: QColor | None = None
    blur_width: int = MAX_BLUR_WIDTH
    preview_width: int = MAX_PREVIEW_WIDTH
    fade_in_ms: int = FADE_IN_MS
    fade_out_ms: int = FADE_OUT_MS
    fade_in_start: float = 0.45
    settle_ms: int = DEFAULT_SETTLE_MS
    resume_hold_ms: int = DEFAULT_RESUME_HOLD_MS
    vignette_alphas: tuple[int, int, int] = (24, 54, 112)
    overlay_gradient_alphas: tuple[int, int, int] = (32, 10, 38)


DEFAULT_STYLE = ResizeVeilStyle()


def _separable_gaussian_pass(src: QImage, step: int, fill_color: QColor | Qt.GlobalColor = Qt.black) -> QImage:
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
    horiz.fill(fill_color)
    p = QPainter(horiz)
    p.setRenderHint(QPainter.SmoothPixmapTransform, True)
    for dx, alpha in taps:
        p.setOpacity(alpha)
        p.drawImage(dx, 0, src)
    p.end()

    out = QImage(src.size(), QImage.Format_ARGB32_Premultiplied)
    out.fill(fill_color)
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
    backdrop: QColor | Qt.GlobalColor = Qt.black,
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
    small = img.scaledToWidth(w1, Qt.SmoothTransformation)
    if small.isNull():
        return None
    # Bước dày liên tiếp (1 -> 2 -> 3) trên ảnh <=96px: Gaussian blur sâu, mịn đều tuyệt đối, không bị sọc lưới
    blurred = _separable_gaussian_pass(small, step=1, fill_color=backdrop)
    blurred = _separable_gaussian_pass(blurred, step=2, fill_color=backdrop)
    blurred = _separable_gaussian_pass(blurred, step=3, fill_color=backdrop)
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
    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        style: ResizeVeilStyle | None = None,
        top_level_overlay: bool = False,
    ):
        self._top_level_overlay = bool(top_level_overlay)
        if self._top_level_overlay:
            flags = (
                Qt.Tool
                | Qt.FramelessWindowHint
                | Qt.WindowTransparentForInput
                | Qt.WindowDoesNotAcceptFocus
                | Qt.NoDropShadowWindowHint
            )
            super().__init__(parent, flags)
            self.setAttribute(Qt.WA_ShowWithoutActivating, True)
            self.setAttribute(Qt.WA_OpaquePaintEvent, True)
        else:
            super().__init__(parent)
            self.setAttribute(Qt.WA_NoSystemBackground, True)
            self.setAttribute(Qt.WA_TranslucentBackground, True)

        self._style: ResizeVeilStyle = style or DEFAULT_STYLE
        self._opaque_backdrop = self._top_level_overlay
        self._sharp_pixmap: QPixmap | None = None
        self._blurred_pixmap: QPixmap | None = None
        self._veil_opacity: float = 0.0
        self._fading_out: bool = False
        self._fade_out_callback = None
        self._theme_connected = False

        # Không nhận chuột: mọi cú kéo vẫn tới splitter/preview bên dưới
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

        self._anim = QVariantAnimation(self)
        self._anim.valueChanged.connect(self._on_anim_value)
        self._anim.finished.connect(self._on_anim_finished)
        self.hide()

    def _connect_theme(self) -> None:
        if not self._theme_connected and _app_theme is not None:
            _app_theme.theme_changed.connect(self._on_theme_changed)
            self._theme_connected = True

    def set_style(self, style: ResizeVeilStyle) -> None:
        """Cập nhật cấu hình màu sắc/blur/fade cho lớp phủ."""
        self._style = style
        if self.isVisible():
            self.update()

    def _resolve_border_color(self, alpha: int) -> QColor:
        if self._style.border_color is not None:
            c = QColor(self._style.border_color)
            c.setAlpha(max(0, min(255, int(alpha))))
            return c
        if _app_theme is not None:
            return _app_theme.qcolor("outline_variant", alpha)
        return QColor(255, 255, 255, max(0, min(255, int(alpha))))

    def _resolve_backdrop(self) -> QColor | Qt.GlobalColor:
        return self._style.backdrop if self._style.backdrop is not None else Qt.black

    def fit_to(self, target: QWidget, host: QWidget | None = None) -> QRect:
        """Căn lớp phủ khớp 100% pixel-for-pixel theo ``target``."""
        if self._top_level_overlay:
            rect = QRect(target.mapToGlobal(QPoint(0, 0)), target.size())
            self.setGeometry(rect)
            return rect
        container = host if host is not None else self.parentWidget()
        if container is None:
            rect = QRect(QPoint(0, 0), target.size())
        else:
            top_left = target.mapTo(container, QPoint(0, 0))
            rect = QRect(top_left, target.size()).intersected(container.rect())
        self.setGeometry(rect)
        return rect

    def _on_theme_changed(self, *_args) -> None:
        if self.isVisible():
            self.update()

    def _disconnect_theme(self) -> None:
        if self._theme_connected and _app_theme is not None:
            try:
                _app_theme.theme_changed.disconnect(self._on_theme_changed)
            except (RuntimeError, TypeError):
                pass
            self._theme_connected = False

    def _on_anim_value(self, value) -> None:
        self._veil_opacity = max(0.0, min(1.0, float(value)))
        if self._top_level_overlay:
            self.setWindowOpacity(self._veil_opacity)
        else:
            self.update()

    def _on_anim_finished(self) -> None:
        if not self._fading_out:
            return
        self._fading_out = False
        cb = self._fade_out_callback
        self._fade_out_callback = None
        if self._top_level_overlay or not self._opaque_backdrop:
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
        backdrop = self._resolve_backdrop()
        self._blurred_pixmap = make_blurred_pixmap(
            source, target_width=self._style.blur_width, backdrop=backdrop
        )
        self._sharp_pixmap = (
            make_preview_pixmap(source, max_width=self._style.preview_width)
            if self._opaque_backdrop
            else None
        )
        self.update()

    def clear_snapshot(self) -> None:
        """Giải phóng ảnh mờ ngay khi kết thúc kéo giãn."""
        self._blurred_pixmap = None
        self._sharp_pixmap = None

    def fade_in(self, duration_ms: int | None = None) -> None:
        """Hiện lớp phủ nhanh và mượt (OutCubic), bắt đầu từ mức đủ mờ ngay khung đầu."""
        dur = self._style.fade_in_ms if duration_ms is None else int(duration_ms)
        self._fading_out = False
        self._fade_out_callback = None
        if self._anim.state() == QVariantAnimation.Running:
            self._anim.stop()

        start_op = max(self._veil_opacity, max(0.0, min(1.0, float(self._style.fade_in_start))))
        if self._top_level_overlay:
            self._veil_opacity = 1.0 if dur <= 0 else start_op
            self.setWindowOpacity(self._veil_opacity)
            if not self.isVisible():
                self.show()
            self.update()
        elif not self._opaque_backdrop:
            self.raise_()
            self.show()

        if self._veil_opacity >= 0.99 or dur <= 0:
            self._veil_opacity = 1.0
            if self._top_level_overlay:
                self.setWindowOpacity(1.0)
            self.update()
            return
        self._veil_opacity = start_op
        self._anim.setDuration(dur)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.setStartValue(start_op)
        self._anim.setEndValue(1.0)
        self._anim.start()

    def fade_out(self, on_finished=None, duration_ms: int | None = None) -> None:
        """Tắt lớp phủ mượt mà (InOutCubic) rồi mới ẩn/giải phóng snapshot."""
        dur = self._style.fade_out_ms if duration_ms is None else int(duration_ms)
        if self._anim.state() == QVariantAnimation.Running:
            self._anim.stop()
        should_hide = self._top_level_overlay or not self._opaque_backdrop
        if (not self.isVisible() and should_hide) or self._veil_opacity <= 0.01 or dur <= 0:
            self._fading_out = False
            self._fade_out_callback = None
            self._veil_opacity = 0.0
            if self._top_level_overlay:
                self.setWindowOpacity(0.0)
            if should_hide:
                self.hide()
            self.clear_snapshot()
            if on_finished is not None:
                on_finished()
            return
        self._fading_out = True
        self._fade_out_callback = on_finished
        self._anim.setDuration(dur)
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

    def showEvent(self, event):  # noqa: N802 (API Qt)
        super().showEvent(event)
        self._connect_theme()

    def hideEvent(self, event):  # noqa: N802 (API Qt)
        super().hideEvent(event)
        self._disconnect_theme()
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
            # Ở chế độ top_level_overlay: DWM fade toàn cửa sổ qua setWindowOpacity => vẽ blur ở full 1.0
            eff = 1.0 if self._top_level_overlay else op
            painter.fillRect(rect, self._resolve_backdrop())
            if not self._top_level_overlay and eff < 0.99 and self._sharp_pixmap is not None and not self._sharp_pixmap.isNull():
                painter.drawPixmap(self._fit_pixmap_rect(rect, self._sharp_pixmap), self._sharp_pixmap)
            if eff > 0.01 and self._blurred_pixmap is not None and not self._blurred_pixmap.isNull():
                painter.save()
                painter.setOpacity(eff)
                painter.drawPixmap(self._fit_pixmap_rect(rect, self._blurred_pixmap), self._blurred_pixmap)
                painter.restore()
            # Lớp gradient tối cinema dịu mắt (giữ nguyên tông màu video, hòa mượt vào viền đen letterbox)
            if eff > 0.01:
                a0, a1, a2 = self._style.vignette_alphas
                cx, cy = rect.width() * 0.5, rect.height() * 0.5
                radius = max(1.0, max(rect.width(), rect.height()) * 0.72)
                vignette = QRadialGradient(cx, cy, radius)
                vignette.setColorAt(0.0, QColor(0, 0, 0, int(a0 * eff)))
                vignette.setColorAt(0.65, QColor(0, 0, 0, int(a1 * eff)))
                vignette.setColorAt(1.0, QColor(0, 0, 0, int(a2 * eff)))
                painter.fillRect(rect, vignette)
                painter.setPen(QPen(self._resolve_border_color(int(70 * eff)), 1))
                painter.setBrush(Qt.NoBrush)
                painter.drawRect(QRectF(rect).adjusted(0.5, 0.5, -0.5, -0.5))
            return

        # Chế độ lớp phủ trong suốt đặt trên host: gradient tối cinema rất nhẹ, KHÔNG phủ trắng đục
        if op <= 0.01:
            return
        if self._blurred_pixmap is not None and not self._blurred_pixmap.isNull():
            painter.save()
            painter.setOpacity(op)
            painter.drawPixmap(self._fit_pixmap_rect(rect, self._blurred_pixmap), self._blurred_pixmap)
            painter.restore()

        g0, g1, g2 = self._style.overlay_gradient_alphas
        grad = QLinearGradient(0.0, 0.0, 0.0, float(rect.height()))
        grad.setColorAt(0.0, QColor(0, 0, 0, int(g0 * op)))
        grad.setColorAt(0.5, QColor(0, 0, 0, int(g1 * op)))
        grad.setColorAt(1.0, QColor(0, 0, 0, int(g2 * op)))
        painter.fillRect(rect, grad)
        painter.setPen(QPen(self._resolve_border_color(int(75 * op)), 1))
        painter.setBrush(Qt.NoBrush)
        painter.drawRect(QRectF(rect).adjusted(0.5, 0.5, -0.5, -0.5))


class SplitterHoldWatcher(QObject):
    """Theo dõi trạng thái nhấn-giữ (press/hold) trên các tay kéo ``QSplitterHandle``.

    Khi người dùng bấm giữ thanh kéo resize, gọi ``on_hold_start`` ngay lập tức và giữ trạng thái
    ``is_held = True`` cho tới khi thả chuột (hoặc mất grab/cửa sổ ẩn) mới gọi ``on_hold_end``.
    Giúp lớp phủ mờ ổn định tuyệt đối, không chập chờn khi kéo chậm hoặc dừng tay giữa chừng.
    """

    def __init__(
        self,
        parent: QObject | None = None,
        *,
        on_hold_start: Callable[[], None] | None = None,
        on_hold_end: Callable[[], None] | None = None,
    ):
        super().__init__(parent)
        self._on_hold_start = on_hold_start
        self._on_hold_end = on_hold_end
        self._handles: list[QWidget] = []
        self._held = False

    @property
    def is_held(self) -> bool:
        return self._held

    def attach(self, splitter: QSplitter) -> None:
        """Gắn bộ lọc sự kiện lên toàn bộ tay kéo (handle) của một ``QSplitter``."""
        for idx in range(splitter.count()):
            handle = splitter.handle(idx)
            if handle is not None and handle not in self._handles:
                handle.installEventFilter(self)
                self._handles.append(handle)

    def detach_all(self) -> None:
        """Gỡ toàn bộ bộ lọc sự kiện an toàn khi đóng/hủy."""
        for handle in self._handles:
            try:
                handle.removeEventFilter(self)
            except RuntimeError:
                pass
        self._handles.clear()
        self._held = False

    def eventFilter(self, obj, event):  # noqa: N802 (API Qt)
        if obj in self._handles:
            et = event.type()
            if et == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
                if not self._held:
                    self._held = True
                    if self._on_hold_start is not None:
                        self._on_hold_start()
            elif et == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton:
                if self._held:
                    self._held = False
                    if self._on_hold_end is not None:
                        self._on_hold_end()
            elif et in (QEvent.UngrabMouse, QEvent.Hide, QEvent.WindowDeactivate):
                if self._held:
                    self._held = False
                    if self._on_hold_end is not None:
                        self._on_hold_end()
        return super().eventFilter(obj, event)


class ResizeVeilController(QObject):
    """Bộ điều phối tái sử dụng cho mọi cặp ``(host, target)`` cần phủ mờ khi kéo giãn.

    Cách dùng cho bất kỳ widget nặng nào (timeline, waveform, video, chart)::

        ctrl = ResizeVeilController(
            host=container,
            target=heavy_widget,
            capture_fn=heavy_widget.grab,
            on_suspend=heavy_widget.pause_heavy_paint,
            on_resume=heavy_widget.resume_heavy_paint,
        )
        ctrl.attach_splitter(splitter)  # tự động hold-to-veil + trigger khi kéo
    """

    def __init__(
        self,
        host: QWidget,
        target: QWidget,
        *,
        capture_fn: Callable[[], QImage | QPixmap | None] | None = None,
        on_suspend: Callable[[], None] | None = None,
        on_resume: Callable[[], None] | None = None,
        style: ResizeVeilStyle | None = None,
    ):
        super().__init__(host)
        self._host = host
        self._target = target
        self._capture_fn = capture_fn
        self._on_suspend = on_suspend
        self._on_resume = on_resume
        self._style = style or DEFAULT_STYLE
        self._active = False
        self._held = False

        self.veil = ResizeVeil(host, style=self._style)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.settle)
        self._hold_watcher = SplitterHoldWatcher(
            self,
            on_hold_start=self.begin_hold,
            on_hold_end=self.end_hold,
        )
        self._splitters: list[QSplitter] = []

    @property
    def is_active(self) -> bool:
        return self._active

    @property
    def is_held(self) -> bool:
        return self._held

    def attach_splitter(self, splitter: QSplitter) -> None:
        """Gắn một ``QSplitter``: giữ chuột là bật lớp phủ liên tục, nhả chuột mới fade-out."""
        self._hold_watcher.attach(splitter)
        if splitter not in self._splitters:
            splitter.splitterMoved.connect(self._on_splitter_moved)
            self._splitters.append(splitter)

    def _on_splitter_moved(self, *_args) -> None:
        self.trigger()

    def begin_hold(self) -> None:
        """Khóa lớp phủ ở trạng thái bật liên tục trong suốt lúc người dùng giữ tay kéo."""
        self._held = True
        self._timer.stop()
        self.trigger()

    def end_hold(self) -> None:
        """Người dùng đã nhả tay kéo: thả khóa và bắt đầu fade-out mượt."""
        if not self._held:
            return
        self._held = False
        self.settle()

    def trigger(self) -> None:
        """Gọi mỗi khi splitter/cửa sổ đổi kích thước: tự căn khớp, chụp 1 lần và fade-in."""
        self.veil.fit_to(self._target, self._host)
        if not self._active:
            self._active = True
            if self._capture_fn is not None:
                self.veil.set_snapshot(self._capture_fn())
            if self._on_suspend is not None:
                self._on_suspend()
        self.veil.fade_in()
        if not self._held:
            self._timer.start(self._style.settle_ms)

    def settle(self) -> None:
        """Kết thúc kéo giãn: nếu vẫn đang nhấn giữ chuột thì tiếp tục giữ lớp phủ, nhả mới fade-out."""
        self._timer.stop()
        if not self._active:
            return
        if self._held or bool(QApplication.mouseButtons() & Qt.LeftButton):
            if not self._held:
                self._timer.start(self._style.settle_ms)
            return
        self.veil.fade_out(on_finished=self._finish_resume)

    def _finish_resume(self) -> None:
        if not self._active:
            return
        self._active = False
        if self._on_resume is not None:
            self._on_resume()

    def dispose(self) -> None:
        """Dừng timer, gỡ bộ lọc splitter và giải phóng lớp phủ ngay lập tức."""
        self._timer.stop()
        self._held = False
        self._active = False
        self._hold_watcher.detach_all()
        for sp in self._splitters:
            try:
                sp.splitterMoved.disconnect(self._on_splitter_moved)
            except (RuntimeError, TypeError):
                pass
        self._splitters.clear()
        self.veil.snap_hidden()
        self.veil.close()
