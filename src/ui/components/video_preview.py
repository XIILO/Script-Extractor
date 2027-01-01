# -*- coding: utf-8 -*-
import os
from PySide6.QtWidgets import (
    QApplication,
    QLabel,
    QMenu,
    QStackedLayout,
    QWidget,
)
from PySide6.QtMultimedia import QVideoFrame, QVideoSink
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtCore import Qt, Signal, QEvent, QPoint, QPointF, QRect, QRectF, QSize, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen, QTextOption
from src.core.logger import logger
from src.core.system_settings import DEFAULT_PREVIEW_CAPTION_STYLE, SystemSettingsManager
from src.ui.components.resize_veil import (
    DWM_APPLY_DELAY_MS,
    DWM_RELEASE_FADE_MS,
    DwmSurfaceGuard,
    ResizeVeil,
)
from src.ui.icons import get_icon
from src.ui.theme_manager import theme

_FONT_WEIGHT_MAP = {
    "normal": QFont.Weight.Normal,
    "medium": QFont.Weight.Medium,
    "semibold": QFont.Weight.DemiBold,
    "bold": QFont.Weight.Bold,
}


def normalize_preview_caption_style(style: dict | None) -> dict:
    """Chuẩn hoá dict cấu hình hiển thị phụ đề trên khung xem & toàn màn hình."""
    return SystemSettingsManager._coerce("preview_caption_style", style if isinstance(style, dict) else {})


def apply_caption_font_style(font: QFont, style: dict, video_h: int, *, is_fullscreen: bool = False) -> tuple[QFont, float, float]:
    """Tính QFont + (pad_x, pad_y) từ cấu hình người dùng và chiều cao vùng hình."""
    out = QFont(font)
    family = str(style.get("font_family", "") or "").strip()
    if family:
        out.setFamily(family)
    out.setWeight(_FONT_WEIGHT_MAP.get(str(style.get("font_weight", "semibold")), QFont.Weight.DemiBold))
    out.setItalic(bool(style.get("italic", False)))
    max_base = 52.0 if is_fullscreen else 22.0
    base_px = max(11.0, min(max_base, float(max(40, video_h)) * 0.032))
    pct = max(60, min(220, int(style.get("font_size_pct", 100) or 100)))
    px = max(9.0, min(96.0, base_px * (pct / 100.0)))
    out.setPixelSize(int(round(px)))
    pad_x = round(px * 0.65)
    pad_y = round(px * 0.25)
    return out, float(pad_x), float(pad_y)


def caption_bg_qcolor(style: dict) -> QColor:
    if not style.get("bg_enabled", True):
        return QColor(0, 0, 0, 0)
    col = QColor(str(style.get("bg_color", "#0C0C10") or "#0C0C10"))
    if not col.isValid():
        col = QColor("#0C0C10")
    op = max(0, min(100, int(style.get("bg_opacity", 55) or 0)))
    col.setAlpha(int(round(op * 255.0 / 100.0)))
    return col


def caption_fg_qcolor(style: dict) -> QColor:
    col = QColor(str(style.get("text_color", "#FFFFFF") or "#FFFFFF"))
    if not col.isValid():
        col = QColor("#FFFFFF")
    op = max(20, min(100, int(style.get("text_opacity", 96) or 96)))
    col.setAlpha(int(round(op * 255.0 / 100.0)))
    return col


def paint_styled_caption(
    p: QPainter,
    box_rect: QRectF,
    lines: list[str],
    font: QFont,
    pad_y: float,
    style: dict,
) -> None:
    """Hàm vẽ phụ đề dùng chung giữa _SubtitleOverlay (Preview/Fullscreen) và khung xem thử trong Cài đặt."""
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.TextAntialiasing, True)

    bg_col = caption_bg_qcolor(style)
    if bg_col.alpha() > 0:
        r = box_rect.adjusted(0.5, 0.5, -0.5, -0.5)
        raw_radius = float(max(0, int(style.get("bg_radius", 6) or 0)))
        radius = min(raw_radius, r.height() / 2.0)
        bg = QPainterPath()
        bg.addRoundedRect(r, radius, radius)
        p.fillPath(bg, bg_col)

    p.setFont(font)
    fm = QFontMetricsF(font)
    line_h = fm.height()
    fg = caption_fg_qcolor(style)
    use_shadow = bool(style.get("shadow_enabled", True))
    use_outline = bool(style.get("outline_enabled", False))
    outline_w = max(1, min(6, int(style.get("outline_width", 2) or 2)))
    outline_col = QColor(str(style.get("outline_color", "#000000") or "#000000"))
    if not outline_col.isValid():
        outline_col = QColor("#000000")
    outline_col.setAlpha(fg.alpha())

    y = box_rect.top() + pad_y
    if use_outline:
        ascent = fm.ascent()
        pen_outline = QPen(outline_col, float(outline_w) * 2.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        for ln in lines:
            txt_w = fm.horizontalAdvance(ln)
            tx = box_rect.left() + (box_rect.width() - txt_w) / 2.0
            baseline = y + ascent + (line_h - (ascent + fm.descent())) / 2.0
            if use_shadow:
                sp = QPainterPath()
                sp.addText(QPointF(tx, baseline + 1.5), font, ln)
                p.fillPath(sp, QColor(0, 0, 0, min(170, fg.alpha())))
            path = QPainterPath()
            path.addText(QPointF(tx, baseline), font, ln)
            p.strokePath(path, pen_outline)
            p.fillPath(path, fg)
            y += line_h
    else:
        opt = QTextOption(Qt.AlignHCenter | Qt.AlignVCenter)
        opt.setWrapMode(QTextOption.NoWrap)
        shadow = QColor(0, 0, 0, min(170, fg.alpha()))
        for ln in lines:
            row = QRectF(box_rect.left(), y, box_rect.width(), line_h)
            if use_shadow:
                p.setPen(shadow)
                p.drawText(row.translated(0, 1), ln, opt)
            p.setPen(fg)
            p.drawText(row, ln, opt)
            y += line_h


class _SubtitleOverlay(QWidget):
    """
    Phụ đề nổi trên Video Preview & Toàn màn hình. QVideoWidget là bề mặt GPU vẽ đè mọi widget con cùng cấp,
    nên lớp này là cửa sổ Tool trong suốt (owned bởi cửa sổ đỉnh hiện tại): luôn nằm trên video, không nhận chuột/focus.
    """

    MAX_WIDTH_RATIO = 0.78
    BOTTOM_MARGIN_RATIO = 0.06
    BG_COLOR = QColor(12, 12, 16, 135)

    def __init__(self, owner: QWidget):
        super().__init__(owner, self._tool_flags(is_fullscreen=False))
        self._apply_transparent_attrs()
        self._text = ""
        self._style = dict(DEFAULT_PREVIEW_CAPTION_STYLE)
        self._is_fullscreen = False
        self._font = QFont(self.font())
        self._font.setWeight(QFont.Weight.DemiBold)
        self._pad_x = 10.0
        self._pad_y = 4.0
        self._lines: list[str] = []

    @staticmethod
    def _tool_flags(*, is_fullscreen: bool):
        flags = (
            Qt.Tool
            | Qt.FramelessWindowHint
            | Qt.WindowTransparentForInput
            | Qt.WindowDoesNotAcceptFocus
            | Qt.NoDropShadowWindowHint
        )
        if is_fullscreen:
            flags |= Qt.WindowStaysOnTopHint
        return flags

    def _apply_transparent_attrs(self) -> None:
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    def sync_owner_window(self, owner: QWidget, *, is_fullscreen: bool) -> None:
        """Gắn lại cửa sổ Tool với HWND đỉnh mới sau khi đổi chế độ toàn màn hình / cửa sổ thường."""
        self._is_fullscreen = bool(is_fullscreen)
        target_flags = self._tool_flags(is_fullscreen=self._is_fullscreen)
        if self.parentWidget() is not owner or self.windowFlags() != target_flags:
            was_vis = self.isVisible()
            self.setParent(owner, target_flags)
            self._apply_transparent_attrs()
            if was_vis:
                self.show()

    def set_style(self, style: dict) -> None:
        self._style = normalize_preview_caption_style(style)
        self.BG_COLOR = caption_bg_qcolor(self._style)
        self.MAX_WIDTH_RATIO = max(0.40, min(0.95, int(self._style.get("max_width_pct", 78)) / 100.0))
        self.BOTTOM_MARGIN_RATIO = max(0.02, min(0.30, int(self._style.get("margin_v_pct", 6)) / 100.0))
        self.update()

    def set_text(self, text: str):
        self._text = text
        if self.isVisible():
            self.update()

    def place(self, video_rect_global: QRect, text: str | None = None):
        """Đặt khối chữ trên vùng hình thật (đã trừ viền đen letterbox), căn giữa theo vị trí đã chọn."""
        if text is not None:
            self._text = text
        if not self._style.get("enabled", True) or not self._text or video_rect_global.width() < 40 or video_rect_global.height() < 40:
            self.hide()
            return
        vh = video_rect_global.height()
        self._scale_to(vh)
        fm = QFontMetricsF(self._font)
        max_w_ratio = max(0.40, min(0.95, int(self._style.get("max_width_pct", 78)) / 100.0))
        max_text_w = max(40.0, video_rect_global.width() * max_w_ratio - 2 * self._pad_x)
        self._lines = self._wrap(self._text, fm, max_text_w)
        line_h = fm.height()
        outline_extra = (
            float(max(1, min(6, int(self._style.get("outline_width", 2) or 2)))) * 2.0
            if self._style.get("outline_enabled", False)
            else 0.0
        )
        text_w = max(fm.horizontalAdvance(ln) for ln in self._lines) + outline_extra
        box_w = int(text_w + 2 * self._pad_x + 2)
        box_h = int(line_h * len(self._lines) + 2 * self._pad_y + outline_extra * 0.5 + 1)
        x = video_rect_global.center().x() - box_w // 2
        margin_px = int(vh * (max(2, min(30, int(self._style.get("margin_v_pct", 6)))) / 100.0))
        pos = str(self._style.get("position", "bottom") or "bottom")
        if pos == "top":
            y = video_rect_global.top() + margin_px
        elif pos == "middle":
            y = video_rect_global.center().y() - box_h // 2
        else:
            y = video_rect_global.bottom() - margin_px - box_h
        target = QRect(x, y, box_w, box_h)
        if self.isVisible():
            if self.geometry() != target:
                self.setUpdatesEnabled(False)
                try:
                    self.setGeometry(target)
                finally:
                    self.setUpdatesEnabled(True)
            self.raise_()
            self.repaint()
        else:
            self.setGeometry(target)
            self.show()
            self.raise_()
            self.repaint()

    def _scale_to(self, video_h: int):
        """Cỡ chữ và đệm theo chiều cao vùng hình và tuỳ chọn người dùng."""
        self._font, self._pad_x, self._pad_y = apply_caption_font_style(
            self.font(),
            self._style,
            video_h,
            is_fullscreen=self._is_fullscreen,
        )

    @staticmethod
    def _wrap(text: str, fm: QFontMetricsF, max_w: float) -> list[str]:
        lines: list[str] = []
        for para in text.split("\n"):
            cur = ""
            for word in para.split():
                trial = f"{cur} {word}" if cur else word
                if cur and fm.horizontalAdvance(trial) > max_w:
                    lines.append(cur)
                    cur = word
                else:
                    cur = trial
            if cur:
                lines.append(cur)
        return lines or [""]

    def paintEvent(self, event):
        if not self._text or not self._style.get("enabled", True):
            return
        p = QPainter(self)
        paint_styled_caption(p, QRectF(self.rect()), self._lines, self._font, self._pad_y, self._style)
        p.end()


class VideoPreviewWidget(QWidget):
    """
    Khung Xem Trước Video Studio (Direct3D 11 / RHI GPU QVideoWidget):
    - Video được QMediaPlayer đẩy trực tiếp lên bề mặt phần cứng GPU qua QVideoWidget (không qua QGraphicsScene CPU).
    - Overlay phụ đề dùng _SubtitleOverlay đồng bộ cấu hình chữ/nền/vị trí trên cả khung xem và chế độ Toàn màn hình.
    """

    files_dropped = Signal(list)
    subtitle_double_clicked = Signal(object)  # QRect toàn cục của vùng phụ đề đang hiển thị
    fullscreen_changed = Signal(bool)
    caption_settings_requested = Signal()
    caption_visibility_toggled = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._is_fullscreen = False
        self._fs_deactivated_by_os = False
        self._fullscreen_transitioning = False
        self._has_video = False
        self._is_blank = False
        self._has_received_frame = False
        self._current_text = ""
        self._video_file_name = ""
        try:
            self._caption_style = SystemSettingsManager().get_preview_caption_style()
        except Exception:
            self._caption_style = dict(DEFAULT_PREVIEW_CAPTION_STYLE)

        self.setObjectName("videoPreviewFrame")
        self.setAttribute(Qt.WA_OpaquePaintEvent, True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAcceptDrops(True)

        self._stack = QStackedLayout(self)
        self._stack.setContentsMargins(0, 0, 0, 0)
        self._stack.setStackingMode(QStackedLayout.StackOne)

        # Trang 0: Placeholder khi chưa có video hoặc là tệp âm thanh thuần
        self._placeholder_label = QLabel(self)
        self._placeholder_label.setAlignment(Qt.AlignCenter)
        self._placeholder_label.setWordWrap(True)
        self._placeholder_label.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._placeholder_label.setStyleSheet(
            "background-color: #121214; color: #86868b; font-size: 14px; padding: 16px;"
        )
        self._stack.addWidget(self._placeholder_label)

        # Trang 1: Bề mặt phát video phần cứng trực tiếp trên GPU (không dùng QStyleSheet để tránh ép CPU backing store)
        self._video_widget = QVideoWidget(self)
        self._video_widget.setAspectRatioMode(Qt.KeepAspectRatio)
        self._video_widget.setFocusPolicy(Qt.NoFocus)
        self._video_widget.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        from PySide6.QtGui import QColor, QPalette
        pal = self._video_widget.palette()
        pal.setColor(QPalette.Window, QColor("#000000"))
        self._video_widget.setPalette(pal)
        self._video_widget.setAutoFillBackground(True)
        self._stack.addWidget(self._video_widget)

        # Trang 2: Khoảng đen thuần (chuẩn Premiere khi playhead ở trên clip bị Disable, track ẩn, hoặc khoảng trống)
        self._black_widget = QWidget(self)
        self._black_widget.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._black_widget.setPalette(pal)
        self._black_widget.setAutoFillBackground(True)
        self._stack.addWidget(self._black_widget)

        # Trang 3 trong _stack: lớp phủ Gaussian Blur nội tuyến DUY NHẤT (cùng tiến trình vẽ với VideoPreviewWidget)
        # => luôn khớp 100% vị trí/kích thước (không lệch DPI, không trễ HWND, không hở mép, không chớp hand-off).
        self._freeze_veil = ResizeVeil(self)
        self._freeze_veil.set_opaque_backdrop(True)
        self._stack.addWidget(self._freeze_veil)
        self._stack.setCurrentIndex(0)
        self._dwm_guard: DwmSurfaceGuard | None = None

        self._resize_suspended = False
        self._resize_suspend_external = False
        self._suspend_pending_cover = False
        self._auto_resize_timer = QTimer(self)
        self._auto_resize_timer.setSingleShot(True)
        self._auto_resize_timer.timeout.connect(self._on_auto_resize_settled)

        self.video_sink: QVideoSink = self._video_widget.videoSink()
        self._first_frame_connected = False
        self._connect_first_frame_signal()

        # Overlay phụ đề nổi phía trên video
        self._subtitle_label = QLabel(self)
        self._subtitle_label.setAlignment(Qt.AlignCenter)
        self._subtitle_label.setWordWrap(False)
        self._subtitle_label.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._subtitle_label.setStyleSheet(
            "background-color: rgba(10, 10, 14, 215); "
            "color: #ffffff; "
            "border: 1px solid rgba(255, 255, 255, 45); "
            "border-radius: 8px; "
            "padding: 7px 18px; "
            "font-size: 16px; "
            "font-weight: 600;"
        )
        self._subtitle_label.hide()
        self._sub_overlay = _SubtitleOverlay(self)
        self._sub_overlay.set_style(self._caption_style)
        self._sub_overlay.hide()
        self._apply_subtitle_label_style()
        self._transition_opacity: float | None = None
        self._subtitle_editing = False
        self._watched_window = None
        self._fs_reposition_timer = QTimer(self)
        self._fs_reposition_timer.setSingleShot(True)
        self._fs_reposition_timer.timeout.connect(self._reposition_after_fullscreen)
        if self.video_sink is not None:
            self.video_sink.videoSizeChanged.connect(self._place_sub_overlay)

        # Overlay viền kéo thả file
        self._drop_overlay = QLabel("Thả Media / Phụ đề vào Preview", self)
        self._drop_overlay.setAlignment(Qt.AlignCenter)
        self._drop_overlay.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._drop_overlay.setStyleSheet(
            "background-color: rgba(217, 119, 87, 36); "
            "color: #ffffff; "
            "border: 2px dashed #d97757; "
            "border-radius: 8px; "
            "margin: 8px; "
            "font-size: 16px; "
            "font-weight: 600;"
        )
        self._drop_overlay.hide()

        self._refresh_placeholder_text()
        self._setup_shortcuts()

    def _connect_first_frame_signal(self):
        if self.video_sink is not None and not self._first_frame_connected:
            self.video_sink.videoFrameChanged.connect(self._on_first_frame)
            self._first_frame_connected = True

    def _disconnect_first_frame_signal(self):
        if self.video_sink is not None and self._first_frame_connected:
            try:
                self.video_sink.videoFrameChanged.disconnect(self._on_first_frame)
            except (RuntimeError, TypeError):
                pass
            self._first_frame_connected = False

    def _on_first_frame(self, frame: QVideoFrame):
        if self._has_received_frame:
            self._disconnect_first_frame_signal()
            return
        if frame is not None and frame.isValid():
            self._has_received_frame = True
            self._disconnect_first_frame_signal()

    def _refresh_placeholder_text(self):
        fname = os.path.basename(self._video_file_name) if self._video_file_name else ""
        if self._has_video:
            self._placeholder_label.setText(
                f"Đang tải luồng Video: {fname}" if fname else "Đang tải luồng Video Preview..."
            )
        elif fname:
            self._placeholder_label.setText(f"Tệp âm thanh thuần: {fname}")
        else:
            self._placeholder_label.setText(
                "Chưa có nguồn Video Preview\n(Nhấn F hoặc F11 để bật Toàn màn hình)"
            )

    def _layout_overlays(self):
        w = max(1, self.width())
        h = max(1, self.height())
        if self._drop_overlay.isVisible():
            self._drop_overlay.setGeometry(0, 0, w, h)
            self._drop_overlay.raise_()
        if self._subtitle_label.isVisible() and self._current_text:
            self._place_subtitle_label()

    def _place_subtitle_label(self):
        """Tính vị trí & cỡ khung _subtitle_label theo đúng phép đo _SubtitleOverlay, cập nhật nguyên tử tránh nhảy dòng."""
        if not self._current_text or not self._caption_style.get("enabled", True):
            self._subtitle_label.hide()
            return
        w = max(1, self.width())
        h = max(1, self.height())
        if getattr(self, "_last_label_h", -1) != h:
            self._last_label_h = h
            self._apply_subtitle_label_style()
        style = self._caption_style
        pad_x = int(getattr(self, "_label_pad_x", 14))
        pad_y = int(getattr(self, "_label_pad_y", 6))
        border_px = int(getattr(self, "_label_border_px", 1))
        font = getattr(self, "_label_font", self.font())
        max_w_ratio = max(0.40, min(0.95, int(style.get("max_width_pct", 78)) / 100.0))
        max_w = max(200, int(w * max_w_ratio))
        max_text_w = max(40.0, float(max_w - 2 * pad_x - 2 * border_px))
        fm = QFontMetricsF(font)
        lines = _SubtitleOverlay._wrap(self._current_text, fm, max_text_w)
        wrapped = "\n".join(lines)
        text_w = max(fm.horizontalAdvance(ln) for ln in lines)
        bw = min(max_w, max(24, int(text_w + 2 * pad_x + 2 * border_px + 2)))
        bh = int(fm.height() * len(lines) + 2 * pad_y + 2 * border_px + 2)
        bx = max(0, (w - bw) // 2)
        margin_px = max(8, int(h * (max(2, min(30, int(style.get("margin_v_pct", 6)))) / 100.0)))
        pos = str(style.get("position", "bottom") or "bottom")
        if pos == "top":
            by = margin_px
        elif pos == "middle":
            by = max(8, (h - bh) // 2)
        else:
            by = max(8, h - bh - margin_px)
        lbl = self._subtitle_label
        target = QRect(bx, by, bw, bh)
        lbl.setUpdatesEnabled(False)
        try:
            lbl.setMaximumWidth(max_w)
            if lbl.text() != wrapped:
                lbl.setText(wrapped)
            if lbl.geometry() != target:
                lbl.setGeometry(target)
            if not lbl.isVisible():
                lbl.show()
            lbl.raise_()
        finally:
            lbl.setUpdatesEnabled(True)
        lbl.repaint()

    def _apply_subtitle_label_style(self):
        """Đồng bộ QSS cho _subtitle_label (trạng thái audio/nền đen) theo cấu hình phụ đề hiện tại."""
        style = self._caption_style
        font, px, py = apply_caption_font_style(self.font(), style, max(320, self.height()), is_fullscreen=self._is_fullscreen)
        px_size = max(12, font.pixelSize())
        self._label_font = QFont(font)
        self._label_font.setPixelSize(px_size)
        self._label_pad_x = max(10, int(px) + 4)
        self._label_pad_y = max(4, int(py) + 2)
        fg = caption_fg_qcolor(style)
        bg = caption_bg_qcolor(style)
        self._label_border_px = 1 if bg.alpha() > 0 else 0
        radius = min(14, max(0, int(style.get("bg_radius", 6) or 0)))
        border = "1px solid rgba(255, 255, 255, 45)" if bg.alpha() > 0 else "none"
        weight_css = {
            "normal": "400",
            "medium": "500",
            "semibold": "600",
            "bold": "700",
        }.get(str(style.get("font_weight", "semibold")), "600")
        italic_css = "italic" if style.get("italic", False) else "normal"
        fam_css = f"font-family: '{font.family()}'; " if style.get("font_family") else ""
        self._subtitle_label.setStyleSheet(
            f"background-color: rgba({bg.red()}, {bg.green()}, {bg.blue()}, {bg.alpha()}); "
            f"color: rgba({fg.red()}, {fg.green()}, {fg.blue()}, {fg.alpha()}); "
            f"border: {border}; "
            f"border-radius: {radius}px; "
            f"padding: {self._label_pad_y}px {self._label_pad_x}px; "
            f"{fam_css}"
            f"font-size: {px_size}px; "
            f"font-weight: {weight_css}; "
            f"font-style: {italic_css};"
        )

    def get_caption_style(self) -> dict:
        return dict(self._caption_style)

    def set_caption_style(self, style: dict) -> None:
        self._caption_style = normalize_preview_caption_style(style)
        self._sub_overlay.set_style(self._caption_style)
        self._apply_subtitle_label_style()
        self._apply_subtitle()

    def _reposition_after_fullscreen(self):
        if self._resize_suspended:
            return
        self._apply_subtitle_label_style()
        self._layout_overlays()
        self._apply_subtitle()

    AUTO_RESIZE_SETTLE_MS = 90

    def _target_stack_index(self) -> int:
        if not self._has_video:
            return 0
        return 2 if self._is_blank else 1

    def _capture_freeze_snapshot(self):
        """Chụp đúng một khung hình hiện tại trước khi ẩn bề mặt GPU."""
        if self._stack.currentIndex() != 1 or self.video_sink is None:
            return None
        try:
            frame = self.video_sink.videoFrame()
            if frame is not None and frame.isValid():
                img = frame.toImage()
                if not img.isNull():
                    return img
        except Exception:
            return None
        return None

    def _on_auto_resize_settled(self):
        if self._resize_suspend_external:
            return
        if bool(QApplication.mouseButtons() & Qt.LeftButton):
            self._auto_resize_timer.start(self.AUTO_RESIZE_SETTLE_MS)
            return
        self.end_resize_suspend()

    def _ensure_dwm_guard(self) -> DwmSurfaceGuard:
        if self._dwm_guard is None:
            self._dwm_guard = DwmSurfaceGuard(self)
        return self._dwm_guard

    def _enter_resize_suspend(self, external: bool):
        if external:
            self._resize_suspend_external = True
            self._auto_resize_timer.stop()
        if self._resize_suspended:
            # Nếu đang ở giai đoạn fade-out hoặc hồi phục mà người dùng kéo/bấm tiếp: hủy hồi phục, giữ trang blur
            if self._dwm_guard is not None and not self._suspend_pending_cover:
                self._dwm_guard.cancel()
            if not self._suspend_pending_cover:
                self._video_widget.setUpdatesEnabled(False)
                self._stack.setCurrentIndex(3)
                self._freeze_veil.fade_in()
            return

        snapshot = self._capture_freeze_snapshot()
        self._freeze_veil.set_snapshot(snapshot)
        self._resize_suspended = True
        self._sub_overlay.hide()
        self._subtitle_label.hide()

        # Nếu QVideoWidget native (trang 1) đang hiện trên màn hình thật: che DWM trước 24ms rồi mới ẩn HWND
        # để Windows không lộ 1 frame trống của backing store trước khi _freeze_veil kịp vẽ.
        if self.isVisible() and not self.window().isMinimized() and self._stack.currentIndex() == 1:
            self._suspend_pending_cover = True
            guard = self._ensure_dwm_guard()
            guard.cover_then(self._freeze_veil._sharp_pixmap, self._on_dwm_covered_for_suspend)
            return

        self._suspend_pending_cover = False
        self._video_widget.setUpdatesEnabled(False)
        self._stack.setCurrentIndex(3)
        self._freeze_veil.fade_in()

    def _on_dwm_covered_for_suspend(self):
        """Lớp chắn DWM đã lên màn hình: ẩn QVideoWidget vô hình phía sau, ép _freeze_veil vẽ ngay rồi bỏ chắn."""
        self._suspend_pending_cover = False
        if not self._resize_suspended:
            if self._dwm_guard is not None:
                self._dwm_guard.cancel()
            return
        self._video_widget.setUpdatesEnabled(False)
        self._stack.setCurrentIndex(3)
        self._freeze_veil.fade_in()
        self._freeze_veil.repaint()
        if self._dwm_guard is not None:
            # Gỡ cứng (fade 0) ngay sau 8ms lộ frame đen của HWND vừa ẩn khi nhả nút activity bar:
            # giữ đủ 1 nhịp ghép DWM rồi tan mượt về _freeze_veil bên dưới.
            self._dwm_guard.hold_and_fade_out(hold_ms=DWM_APPLY_DELAY_MS, fade_ms=DWM_RELEASE_FADE_MS)

    def _begin_dwm_guarded_resume(self):
        """_freeze_veil đã tan về ảnh nét tại kích thước cuối: che DWM rồi mới đánh thức QVideoWidget phía sau."""
        if not self._resize_suspended:
            return
        target_idx = self._target_stack_index()
        if self.isVisible() and not self.window().isMinimized() and target_idx == 1:
            guard = self._ensure_dwm_guard()
            guard.cover_then(self._freeze_veil._sharp_pixmap, self._wake_gpu_behind_guard)
            return
        self._finalize_resize_resume()

    def _wake_gpu_behind_guard(self):
        """Đánh thức QVideoWidget D3D11 phía sau lớp chắn DWM (mọi chớp đen/nhảy góc của swapchain đều bị che kín)."""
        if not self._resize_suspended:
            if self._dwm_guard is not None:
                self._dwm_guard.cancel()
            return
        self._video_widget.setUpdatesEnabled(True)
        self._stack.setCurrentIndex(self._target_stack_index())
        self._video_widget.setGeometry(self.rect())
        self._video_widget.update()
        if self._dwm_guard is not None:
            self._dwm_guard.hold_and_fade_out(
                hold_ms=28,
                fade_ms=32,
                on_finished=self._finalize_resize_resume,
            )
        else:
            self._finalize_resize_resume()

    def _finalize_resize_resume(self):
        """Hoàn tất toàn bộ chuyển cảnh: giải phóng snapshot và hiện lại phụ đề/overlay đúng vị trí cuối."""
        if not self._resize_suspended:
            return
        self._resize_suspended = False
        self._suspend_pending_cover = False
        self._freeze_veil.snap_hidden()
        self._video_widget.setUpdatesEnabled(True)
        self._stack.setCurrentIndex(self._target_stack_index())
        self._video_widget.update()
        self._apply_subtitle()
        self._layout_overlays()
        self._place_sub_overlay()

    def _cleanup_resize_suspend(self):
        """Giải phóng timer, lớp chắn DWM, ảnh mờ và khôi phục trạng thái QVideoWidget an toàn khi ẩn/đóng."""
        self._auto_resize_timer.stop()
        self._suspend_pending_cover = False
        if self._dwm_guard is not None:
            self._dwm_guard.cancel()
        self._freeze_veil.snap_hidden()
        if self._resize_suspended:
            self._resize_suspended = False
            self._resize_suspend_external = False
            self._video_widget.setUpdatesEnabled(True)
            self._stack.setCurrentIndex(self._target_stack_index())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if getattr(self, "_fullscreen_transitioning", False):
            self._layout_overlays()
            self._place_sub_overlay()
            return
        if self._resize_suspended:
            if self._suspend_pending_cover:
                # Kích thước đã đổi thật (ví dụ giật mạnh viền cửa sổ OS): chuyển ngay sang _freeze_veil để QVideoWidget không bị resize
                self._suspend_pending_cover = False
                if self._dwm_guard is not None:
                    self._dwm_guard.cancel()
                self._video_widget.setUpdatesEnabled(False)
                self._stack.setCurrentIndex(3)
                self._freeze_veil.fade_in()
            if not self._resize_suspend_external:
                self._auto_resize_timer.start(self.AUTO_RESIZE_SETTLE_MS)
            return   # đang kéo giãn: trang blur nội tuyến tự khớp 100% geometry của _stack, 0 lag DWM
        old_size = event.oldSize()
        if (
            self.isVisible()
            and self._stack.currentIndex() == 1
            and old_size.isValid()
            and old_size != event.size()
        ):
            # Kéo trực tiếp splitter nội bộ (dọc/ngang) mà main_window chưa kịp gọi begin_resize_suspend
            self._resize_suspended = True
            self._suspend_pending_cover = False
            snapshot = self._capture_freeze_snapshot()
            self._freeze_veil.set_snapshot(snapshot)
            self._sub_overlay.hide()
            self._subtitle_label.hide()
            self._video_widget.setUpdatesEnabled(False)
            self._stack.setCurrentIndex(3)
            self._freeze_veil.fade_in()
            self._auto_resize_timer.start(self.AUTO_RESIZE_SETTLE_MS)
            return
        self._layout_overlays()
        self._place_sub_overlay()

    def begin_resize_suspend(self):
        """Phủ mờ Gaussian nội tuyến khít 100% và ẩn QVideoWidget GPU khi preview đang bị kéo giãn."""
        self._enter_resize_suspend(external=True)

    def end_resize_suspend(self):
        """Kéo giãn xong: cross-fade mượt về ảnh nét rồi dùng DwmSurfaceGuard đánh thức QVideoWidget không chớp."""
        self._auto_resize_timer.stop()
        self._resize_suspend_external = False
        if not self._resize_suspended:
            return
        if self._suspend_pending_cover:
            self._suspend_pending_cover = False
            if self._dwm_guard is not None:
                self._dwm_guard.cancel()
            self._finalize_resize_resume()
            return
        if self.isVisible() and not self.window().isMinimized():
            # keep_snapshot: giữ ảnh nét cho DwmSurfaceGuard ở pha đánh thức GPU; nếu bị xóa trước callback,
            # lớp chắn tô nền đen kín khung hình ~80ms (đúng khung chớp đen trong video bằng chứng).
            # _finalize_resize_resume() -> snap_hidden() mới giải phóng.
            self._freeze_veil.fade_out(on_finished=self._begin_dwm_guarded_resume, keep_snapshot=True)
        else:
            self._finalize_resize_resume()

    def moveEvent(self, event):
        super().moveEvent(event)
        if self._resize_suspended:
            return
        self._place_sub_overlay()

    def showEvent(self, event):
        super().showEvent(event)
        self._watch_top_window()
        if not self._resize_suspended:
            self._place_sub_overlay()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._cleanup_resize_suspend()
        self._sub_overlay.hide()

    def closeEvent(self, event):
        self._cleanup_resize_suspend()
        if getattr(self, "_watched_window", None) is not None:
            try:
                self._watched_window.removeEventFilter(self)
            except RuntimeError:
                pass
            self._watched_window = None
        if self._dwm_guard is not None:
            self._dwm_guard.close()
            self._dwm_guard = None
        self._freeze_veil.close()
        self._sub_overlay.hide()
        super().closeEvent(event)

    def _watch_top_window(self):
        top = self.window()
        if top is self._watched_window:
            return
        if self._watched_window is not None:
            self._watched_window.removeEventFilter(self)
        self._watched_window = top
        if top is not None:
            top.installEventFilter(self)

    def eventFilter(self, obj, event):
        watched = getattr(self, "_watched_window", None)
        if watched is not None and obj is watched:
            et = event.type()
            if et in (QEvent.Move, QEvent.Resize, QEvent.Show, QEvent.WindowStateChange, QEvent.LayoutRequest):
                self._place_sub_overlay()
            elif et == QEvent.WindowActivate:
                self._fs_deactivated_by_os = False
                if not self._resize_suspended:
                    self._apply_subtitle()
            elif et == QEvent.WindowDeactivate:
                if self._is_fullscreen:
                    self._fs_deactivated_by_os = True
                    self._sub_overlay.hide()
            elif et == QEvent.Hide:
                self._cleanup_resize_suspend()
                self._sub_overlay.hide()
        return super().eventFilter(obj, event)

    def _video_rect(self) -> QRect:
        """Vùng hình thật trong widget (KeepAspectRatio): bỏ phần viền đen trên/dưới hoặc hai bên."""
        w, h = self.width(), self.height()
        vs = self.video_sink.videoSize() if self.video_sink is not None else None
        if vs is None or vs.width() <= 0 or vs.height() <= 0:
            return QRect(0, 0, w, h)
        scale = min(w / vs.width(), h / vs.height())
        vw, vh = int(vs.width() * scale), int(vs.height() * scale)
        return QRect((w - vw) // 2, (h - vh) // 2, vw, vh)

    def paint_snapshot(self, painter, host) -> None:
        """Ghép frame video + phụ đề đang hiện vào ảnh chụp của host (grab() không chụp được bề mặt GPU)."""
        if not self.isVisible() or self._stack.currentIndex() != 1 or self.video_sink is None:
            return
        frame = self.video_sink.videoFrame()
        if frame.isValid():
            img = frame.toImage()
            if not img.isNull():
                vw = self._video_widget
                painter.fillRect(QRect(vw.mapTo(host, QPoint(0, 0)), vw.size()), Qt.black)
                r = self._video_rect()
                painter.drawImage(QRect(self.mapTo(host, r.topLeft()), r.size()), img)
        ov = self._sub_overlay
        if ov.isVisible():
            painter.drawPixmap(host.mapFromGlobal(ov.pos()), ov.grab())

    def sync_transition_opacity(self, alpha: float | None) -> None:
        """Đồng bộ độ đục khối phụ đề nổi theo chuyển cảnh mở dự án / chuyển màn hình."""
        self._transition_opacity = alpha
        self._place_sub_overlay()

    def _place_sub_overlay(self):
        overlay = getattr(self, "_sub_overlay", None)
        if overlay is None:
            return
        if self._resize_suspended or self._subtitle_editing or not self._caption_style.get("enabled", True):
            overlay.hide()
            return
        on_video = self._stack.currentIndex() == 1
        top_win = self.window()
        win_hidden = top_win is None or top_win.isMinimized() or (self._is_fullscreen and self._fs_deactivated_by_os)
        if not (self._current_text and on_video and self.isVisible() and not win_hidden):
            overlay.hide()
            return
        alpha = getattr(self, "_transition_opacity", None)
        if alpha is not None and alpha <= 0.01:
            overlay.hide()
            return
        target_op = 1.0 if alpha is None else max(0.01, min(1.0, float(alpha)))
        if abs(overlay.windowOpacity() - target_op) > 1e-3:
            overlay.setWindowOpacity(target_op)
        r = self._video_rect()
        overlay.place(QRect(self.mapToGlobal(r.topLeft()), r.size()), text=self._current_text)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            self._drop_overlay.show()
            self._layout_overlays()
            event.setDropAction(Qt.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if event.mimeData().hasUrls():
            event.setDropAction(Qt.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dragLeaveEvent(self, event):
        self._drop_overlay.hide()
        super().dragLeaveEvent(event)

    def dropEvent(self, event):
        self._drop_overlay.hide()
        if event.mimeData().hasUrls():
            paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
            if paths:
                self.files_dropped.emit(paths)
            event.setDropAction(Qt.CopyAction)
            event.accept()
        else:
            event.ignore()

    def _setup_shortcuts(self):
        pass

    def apply_shortcuts(self, shortcuts: dict[str, str] | None = None):
        pass

    def _exit_fullscreen_only(self):
        if self._is_fullscreen:
            self.toggle_fullscreen()

    def toggle_fullscreen(self) -> bool:
        self._fs_reposition_timer.stop()
        self._cleanup_resize_suspend()
        self._fullscreen_transitioning = True
        self._fs_deactivated_by_os = False
        try:
            if self._is_fullscreen:
                self.setWindowFlags(Qt.Widget)
                self.showNormal()
                self.show()
                self._is_fullscreen = False
                top = self.window()
                if top is not None and top is not self:
                    top.activateWindow()
            else:
                self.setWindowFlags(Qt.Window)
                self.showFullScreen()
                self.activateWindow()
                self.setFocus()
                self._is_fullscreen = True
            self._sub_overlay.sync_owner_window(self, is_fullscreen=self._is_fullscreen)
            self._apply_subtitle_label_style()
            self._layout_overlays()
            self._watch_top_window()
            self._apply_subtitle()
            self._fs_reposition_timer.start(50)
        finally:
            self._fullscreen_transitioning = False
        self.fullscreen_changed.emit(self._is_fullscreen)
        return self._is_fullscreen

    def contextMenuEvent(self, event):
        menu = QMenu(self)
        fs_label = "Thoát toàn màn hình (F / Esc)" if self._is_fullscreen else "Toàn màn hình (F)"
        fs_icon = "fullscreen_exit" if self._is_fullscreen else "fullscreen"
        menu.addAction(get_icon(fs_icon, theme.get("text_main"), 14), fs_label, self.toggle_fullscreen)

        act_toggle_sub = menu.addAction("Hiện phụ đề trên khung xem")
        act_toggle_sub.setCheckable(True)
        act_toggle_sub.setChecked(bool(self._caption_style.get("enabled", True)))

        def _on_toggle_sub(checked: bool):
            updated = dict(self._caption_style)
            updated["enabled"] = bool(checked)
            self.set_caption_style(updated)
            self.caption_visibility_toggled.emit(bool(checked))

        act_toggle_sub.toggled.connect(_on_toggle_sub)
        menu.addSeparator()
        menu.addAction(
            get_icon("sliders", theme.get("text_main"), 14),
            "Cài đặt hiển thị phụ đề...",
            self.caption_settings_requested.emit,
        )
        menu.exec(event.globalPos())
        event.accept()

    def dump_panoramic_diagnostics(self):
        diag = [
            "================ [PANORAMIC PREVIEW DIAGNOSTICS] ================",
            f"Widget Size: {self.width()}x{self.height()} | Fullscreen: {self._is_fullscreen}",
            f"Has Video Source: {self._has_video} | Source File: '{self._video_file_name}'",
            f"First Frame Received: {self._has_received_frame}",
            f"Video Output Class: {self._video_widget.__class__.__name__}",
            f"Current Subtitle Text: '{self._current_text}'",
            f"Native Window ID (HWND): {int(self.winId())}",
            "==================================================================",
        ]
        diag_str = "\n".join(diag)
        print(diag_str, flush=True)
        logger.info(diag_str)

    def subtitle_anchor_rect(self) -> QRect:
        """Vùng phụ đề đang hiển thị (toạ độ toàn cục) để neo hộp sửa chữ."""
        if self._sub_overlay.isVisible():
            return self._sub_overlay.geometry()
        if self._subtitle_label.isVisible():
            return QRect(self._subtitle_label.mapToGlobal(QPoint(0, 0)), self._subtitle_label.size())
        return QRect(self.mapToGlobal(QPoint(0, 0)), self.size())

    def set_subtitle_editing(self, editing: bool):
        """Đang sửa chữ ngay trên phụ đề: ẩn phụ đề gốc vì ô sửa đứng đúng chỗ của nó."""
        self._subtitle_editing = bool(editing)
        self._apply_subtitle()

    def subtitle_edit_box(self, text: str) -> tuple[QRect, QFont, QColor, int, int, int]:
        """(khung toàn cục, font, nền, bo góc, đệm ngang, đệm dọc) của phụ đề nếu nội dung là `text`.

        Cùng cỡ chữ, tâm và vị trí với phụ đề đang hiện (_SubtitleOverlay trên video, QLabel trên trang nền)."""
        style = self._caption_style
        margin_ratio = max(2, min(30, int(style.get("margin_v_pct", 6)))) / 100.0
        pos = str(style.get("position", "bottom") or "bottom")
        radius = min(14, max(0, int(style.get("bg_radius", 6) or 0)))
        if self._stack.currentIndex() == 1:
            area, ov = self._video_rect(), self._sub_overlay
            ov.set_style(style)
            ov._scale_to(area.height())
            font, bg, pad_x, pad_y = QFont(ov._font), caption_bg_qcolor(style), int(ov._pad_x), int(ov._pad_y)
            if bg.alpha() <= 0:
                bg = QColor(12, 12, 16, 150)
            max_w = int(area.width() * ov.MAX_WIDTH_RATIO)
        else:
            area = self.rect()
            self._apply_subtitle_label_style()
            self._subtitle_label.ensurePolished()
            font, px_f, py_f = apply_caption_font_style(self.font(), style, max(320, area.height()), is_fullscreen=self._is_fullscreen)
            bg = caption_bg_qcolor(style)
            if bg.alpha() <= 0:
                bg = QColor(10, 10, 14, 180)
            pad_x, pad_y = max(10, int(px_f) + 4), max(4, int(py_f) + 2)
            max_w_ratio = max(0.40, min(0.95, int(style.get("max_width_pct", 78)) / 100.0))
            max_w = max(200, int(area.width() * max_w_ratio))
        fm = QFontMetricsF(font)
        max_text_w = max(40, max_w - 2 * pad_x)
        paras = text.split("\n")
        # +3: chỗ cho con trỏ, tránh ngắt dòng sớm hơn phụ đề thật vì làm tròn
        text_w = min(max_text_w, max(24, max(int(fm.horizontalAdvance(p)) for p in paras))) + 3
        rows = sum(len(_SubtitleOverlay._wrap(p, fm, max_text_w)) for p in paras)
        w, h = text_w + 2 * pad_x, int(fm.height() * rows) + 2 * pad_y + 1
        margin_px = int(area.height() * margin_ratio)
        if pos == "top":
            top_y = area.top() + margin_px
        elif pos == "middle":
            top_y = area.center().y() - h // 2
        else:
            top_y = area.bottom() - margin_px - h
        top_left = QPoint(area.center().x() - w // 2, top_y)
        return QRect(self.mapToGlobal(top_left), QSize(w, h)), font, bg, radius, pad_x, pad_y

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton and self._current_text:
            self.subtitle_double_clicked.emit(self.subtitle_anchor_rect())
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def set_subtitle_text(self, text: str):
        clean_text = (text or "").strip()
        if self._current_text == clean_text:
            return
        self._current_text = clean_text
        self._apply_subtitle()

    def _apply_subtitle(self):
        """
        Trên trang video, QVideoWidget là bề mặt GPU vẽ đè mọi widget anh em (QLabel overlay bị che kín dù isVisible):
        dùng cửa sổ nổi _SubtitleOverlay. Trang placeholder / nền đen không có bề mặt GPU nên dùng QLabel.
        """
        if self._resize_suspended or self._subtitle_editing or not self._caption_style.get("enabled", True):
            self._sub_overlay.hide()
            self._subtitle_label.hide()
            return
        text = self._current_text
        on_video = self._stack.currentIndex() == 1
        self._watch_top_window()
        self._place_sub_overlay()
        if text and not on_video:
            self._place_subtitle_label()
        else:
            self._subtitle_label.hide()

    @property
    def video_output_widget(self):
        """Trả về QVideoWidget phần cứng để QMediaPlayer render trực tiếp bằng GPU (D3D11/RHI)."""
        return self._video_widget

    def set_video_blank(self, blank: bool):
        """Hiện nền đen thuần khi playhead nằm trên clip bị Disable/ẩn hoặc khoảng trống."""
        b = bool(blank)
        if self._is_blank == b:
            return
        self._is_blank = b
        if not self._resize_suspended:
            self._stack.setCurrentIndex(self._target_stack_index())
            self._apply_subtitle()

    def set_has_video(self, has_video: bool, file_name: str = ""):
        self._has_video = bool(has_video)
        self._video_file_name = file_name
        self._refresh_placeholder_text()
        if not self._has_video:
            self._is_blank = False
            self._has_received_frame = False
            self._disconnect_first_frame_signal()
        elif not self._has_received_frame:
            self._connect_first_frame_signal()
        if not self._resize_suspended:
            self._stack.setCurrentIndex(self._target_stack_index())
            self._apply_subtitle()
