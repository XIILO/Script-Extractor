# -*- coding: utf-8 -*-
import os
from PySide6.QtWidgets import (
    QApplication,
    QLabel,
    QStackedLayout,
    QWidget,
)
from PySide6.QtMultimedia import QVideoFrame, QVideoSink
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtCore import Qt, Signal, QEvent, QPoint, QRect, QRectF, QSize, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QTextOption
from src.core.logger import logger
from src.ui.components.resize_veil import (
    DWM_APPLY_DELAY_MS,
    DWM_RELEASE_FADE_MS,
    DwmSurfaceGuard,
    ResizeVeil,
)
from src.ui.theme_manager import theme


class _SubtitleOverlay(QWidget):
    """
    Phụ đề nổi trên Video Preview. QVideoWidget là bề mặt GPU vẽ đè mọi widget con cùng cấp, nên lớp này là cửa sổ
    Tool trong suốt (owned bởi cửa sổ chính): luôn nằm trên video, không nhận chuột/focus, thu nhỏ theo cửa sổ chính.
    Kiểu chữ: cỡ chữ theo chiều cao vùng hình, nền tối mờ bo góc nhẹ, chữ trắng có bóng mảnh.
    """

    MAX_WIDTH_RATIO = 0.78
    BOTTOM_MARGIN_RATIO = 0.06
    BG_COLOR = QColor(12, 12, 16, 135)

    def __init__(self, owner: QWidget):
        super().__init__(owner, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowTransparentForInput
                         | Qt.WindowDoesNotAcceptFocus | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._text = ""
        self._font = QFont(self.font())
        self._font.setWeight(QFont.Weight.Medium)
        self._pad_x = 10.0
        self._pad_y = 4.0
        self._lines: list[str] = []

    def set_text(self, text: str):
        self._text = text
        self.update()

    def place(self, video_rect_global: QRect):
        """Đặt khối chữ ở đáy vùng hình thật (đã trừ viền đen letterbox), căn giữa."""
        if not self._text or video_rect_global.width() < 40 or video_rect_global.height() < 40:
            self.hide()
            return
        vh = video_rect_global.height()
        self._scale_to(vh)
        fm = QFontMetricsF(self._font)
        max_text_w = video_rect_global.width() * self.MAX_WIDTH_RATIO - 2 * self._pad_x
        self._lines = self._wrap(self._text, fm, max_text_w)
        line_h = fm.height()
        text_w = max(fm.horizontalAdvance(ln) for ln in self._lines)
        box_w = int(text_w + 2 * self._pad_x + 2)
        box_h = int(line_h * len(self._lines) + 2 * self._pad_y + 1)
        x = video_rect_global.center().x() - box_w // 2
        y = video_rect_global.bottom() - int(vh * self.BOTTOM_MARGIN_RATIO) - box_h
        self.setGeometry(x, y, box_w, box_h)
        if not self.isVisible():
            self.show()
        self.update()

    def _scale_to(self, video_h: int):
        """Cỡ chữ và đệm theo chiều cao vùng hình."""
        px = max(11.0, min(22.0, video_h * 0.032))
        self._font.setPixelSize(int(round(px)))
        self._pad_x = round(px * 0.65)
        self._pad_y = round(px * 0.25)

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
        if not self._text:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        radius = min(6.0, r.height() / 4.0)
        bg = QPainterPath()
        bg.addRoundedRect(r, radius, radius)
        p.fillPath(bg, self.BG_COLOR)
        p.setFont(self._font)
        fm = QFontMetricsF(self._font)
        line_h = fm.height()
        opt = QTextOption(Qt.AlignHCenter | Qt.AlignVCenter)
        opt.setWrapMode(QTextOption.NoWrap)
        y = self._pad_y
        shadow = QColor(0, 0, 0, 170)
        fg = QColor(255, 255, 255, 240)
        for ln in self._lines:
            row = QRectF(0, y, r.width(), line_h)
            p.setPen(shadow)
            p.drawText(row.translated(0, 1), ln, opt)
            p.setPen(fg)
            p.drawText(row, ln, opt)
            y += line_h
        p.end()


class VideoPreviewWidget(QWidget):
    """
    Khung Xem Trước Video Studio (Direct3D 11 / RHI GPU QVideoWidget):
    - Video được QMediaPlayer đẩy trực tiếp lên bề mặt phần cứng GPU qua QVideoWidget (không qua QGraphicsScene CPU).
    - Overlay phụ đề chỉ dùng một QLabel nhẹ, chỉ cập nhật khi câu thoại đổi (0% CPU/GIL trong lúc phát).
    """

    files_dropped = Signal(list)
    subtitle_double_clicked = Signal(object)  # QRect toàn cục của vùng phụ đề đang hiển thị

    def __init__(self, parent=None):
        super().__init__(parent)
        self._is_fullscreen = False
        self._has_video = False
        self._is_blank = False
        self._has_received_frame = False
        self._current_text = ""
        self._video_file_name = ""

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
        self._subtitle_label.setWordWrap(True)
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
        self._sub_overlay.hide()
        self._transition_opacity: float | None = None
        self._subtitle_editing = False
        self._watched_window = None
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
        if self._subtitle_label.isVisible():
            max_w = max(200, int(w * 0.85))
            self._subtitle_label.setMaximumWidth(max_w)
            self._subtitle_label.adjustSize()
            bw = min(max_w, self._subtitle_label.width())
            bh = self._subtitle_label.height()
            bx = max(0, (w - bw) // 2)
            by = max(8, h - bh - 22)
            self._subtitle_label.setGeometry(bx, by, bw, bh)
            self._subtitle_label.raise_()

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
        if self._resize_suspended or self._subtitle_editing:
            overlay.hide()
            return
        on_video = self._stack.currentIndex() == 1
        if not (self._current_text and on_video and self.isVisible() and not self.window().isMinimized()):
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
        overlay.set_text(self._current_text)
        overlay.place(QRect(self.mapToGlobal(r.topLeft()), r.size()))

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
        if self._is_fullscreen:
            self.setWindowFlags(Qt.Widget)
            self.showNormal()
            self._is_fullscreen = False
        else:
            self.setWindowFlags(Qt.Window)
            self.showFullScreen()
            self._is_fullscreen = True
        self._layout_overlays()
        self._watch_top_window()
        self._place_sub_overlay()
        return self._is_fullscreen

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

        Cùng cỡ chữ, tâm và mép đáy với phụ đề đang hiện (_SubtitleOverlay trên video, QLabel trên trang nền)."""
        if self._stack.currentIndex() == 1:
            area, ov = self._video_rect(), self._sub_overlay
            ov._scale_to(area.height())
            font, bg, radius, pad_x, pad_y = QFont(ov._font), ov.BG_COLOR, 6, int(ov._pad_x), int(ov._pad_y)
            max_w = int(area.width() * ov.MAX_WIDTH_RATIO)
            bottom = area.bottom() - int(area.height() * ov.BOTTOM_MARGIN_RATIO)
        else:
            area = self.rect()
            self._subtitle_label.ensurePolished()
            font, bg, radius, pad_x, pad_y = QFont(self._subtitle_label.font()), QColor(10, 10, 14, 215), 8, 19, 8
            max_w = max(200, int(area.width() * 0.85))
            bottom = area.height() - 21
        fm = QFontMetricsF(font)
        max_text_w = max(40, max_w - 2 * pad_x)
        paras = text.split("\n")
        # +3: chỗ cho con trỏ, tránh ngắt dòng sớm hơn phụ đề thật vì làm tròn
        text_w = min(max_text_w, max(24, max(int(fm.horizontalAdvance(p)) for p in paras))) + 3
        rows = sum(len(_SubtitleOverlay._wrap(p, fm, max_text_w)) for p in paras)
        w, h = text_w + 2 * pad_x, int(fm.height() * rows) + 2 * pad_y + 1
        top_left = QPoint(area.center().x() - w // 2, bottom - h)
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
        if self._resize_suspended or self._subtitle_editing:
            self._sub_overlay.hide()
            self._subtitle_label.hide()
            return
        text = self._current_text
        on_video = self._stack.currentIndex() == 1
        self._watch_top_window()
        self._place_sub_overlay()
        if text and not on_video:
            self._subtitle_label.setText(text)
            self._subtitle_label.show()
            self._layout_overlays()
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
