# -*- coding: utf-8 -*-
import os
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGraphicsScene,
    QGraphicsView,
    QVBoxLayout,
    QWidget,
)
from PySide6.QtMultimedia import QVideoFrame, QVideoSink
from PySide6.QtMultimediaWidgets import QGraphicsVideoItem
from PySide6.QtCore import QRectF, QSizeF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from src.core.logger import logger
from src.ui.theme_manager import theme


class _VideoPreviewGraphicsView(QGraphicsView):
    """QGraphicsView tăng tốc phần cứng: nền video do QGraphicsVideoItem vẽ bằng GPU, overlay chỉ vẽ text."""

    def __init__(self, scene: QGraphicsScene, owner: "VideoPreviewWidget"):
        super().__init__(scene, owner)
        self._owner = owner
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setAlignment(Qt.AlignCenter)
        self.setRenderHint(QPainter.Antialiasing, False)
        self.setViewportUpdateMode(QGraphicsView.MinimalViewportUpdate)
        self.setOptimizationFlag(QGraphicsView.DontAdjustForAntialiasing, True)
        self.setOptimizationFlag(QGraphicsView.DontSavePainterState, True)
        self.setAttribute(Qt.WA_OpaquePaintEvent, True)
        self.setAcceptDrops(True)

        # Cache font & màu để drawForeground không cấp phát mỗi khung hình
        self._font_ph = QFont("Segoe UI, SF Pro Display, Arial", 11)
        self._font_sub = QFont("Segoe UI, SF Pro Text, Inter, Arial", 13, QFont.DemiBold)
        self._fm_sub = QFontMetrics(self._font_sub)
        self._pill_bg = QColor(10, 10, 14, 215)
        self._pill_border = QColor(255, 255, 255, 45)
        self._shadow_pen = QColor(0, 0, 0, 180)
        self._bg_video = QColor("#000000")
        self._drag_over = False

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            self._drag_over = True
            self.viewport().update()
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
        self._drag_over = False
        self.viewport().update()
        super().dragLeaveEvent(event)

    def dropEvent(self, event):
        self._drag_over = False
        self.viewport().update()
        if event.mimeData().hasUrls():
            paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
            if paths:
                self._owner.files_dropped.emit(paths)
            event.setDropAction(Qt.CopyAction)
            event.accept()
        else:
            event.ignore()

    def drawBackground(self, painter: QPainter, rect: QRectF):
        bg = self._bg_video if self._owner._has_video else theme.qcolor("#121214")
        painter.fillRect(rect, bg)

    def drawForeground(self, painter: QPainter, rect: QRectF):
        sr = self.sceneRect()
        w = sr.width()
        h = sr.height()
        if w <= 1.0 or h <= 1.0:
            return

        if not (self._owner._has_video and self._owner._has_received_frame):
            painter.setPen(theme.qcolor("#86868b"))
            painter.setFont(self._font_ph)
            fname = os.path.basename(self._owner._video_file_name) if self._owner._video_file_name else ""
            if self._owner._has_video:
                ph_text = f"Đang đồng bộ khung hình: {fname}" if fname else "Đang tải luồng Video Preview..."
            else:
                ph_text = (
                    f"Tệp âm thanh thuần: {fname}"
                    if fname
                    else "Chưa có nguồn Video Preview\n(Nhấn F hoặc F11 để bật Toàn màn hình)"
                )
            painter.drawText(QRectF(0.0, 0.0, w, max(20.0, h - 50.0)), Qt.AlignCenter, ph_text)

        text = self._owner._current_text
        if text:
            painter.setRenderHint(QPainter.Antialiasing, True)
            painter.setFont(self._font_sub)
            fm = self._fm_sub

            max_bubble_w = max(200.0, w * 0.85)
            lines = text.split("\n")
            text_w = min(max_bubble_w, max(fm.horizontalAdvance(line) for line in lines))
            text_h = fm.height() * len(lines)

            pad_x = 18.0
            pad_y = 7.0
            bubble_w = text_w + (pad_x * 2.0)
            bubble_h = text_h + (pad_y * 2.0)
            bubble_x = (w - bubble_w) / 2.0
            bubble_y = h - bubble_h - 22.0

            bubble_rect = QRectF(bubble_x, bubble_y, bubble_w, bubble_h)
            painter.setBrush(self._pill_bg)
            painter.setPen(self._pill_border)
            painter.drawRoundedRect(bubble_rect, 8.0, 8.0)

            text_rect = QRectF(bubble_x + pad_x, bubble_y + pad_y, text_w, text_h)
            painter.setPen(self._shadow_pen)
            painter.drawText(text_rect.translated(0.0, 1.0), Qt.AlignCenter, text)
            # Nền video luôn tối ở mọi theme: "#ffffff" sẽ bị dịch thành surface (tối) ở theme tối
            painter.setPen(theme.qcolor("on_video"))
            painter.drawText(text_rect, Qt.AlignCenter, text)

        if self._drag_over:
            painter.setRenderHint(QPainter.Antialiasing, True)
            painter.fillRect(QRectF(0.0, 0.0, w, h), QColor(217, 119, 87, 32))
            pen = QPen(theme.qcolor("primary"), 2.0, Qt.DashLine)
            painter.setPen(pen)
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(QRectF(8.0, 8.0, max(10.0, w - 16.0), max(10.0, h - 16.0)), 8.0, 8.0)
            painter.setFont(self._font_sub)
            painter.setPen(theme.qcolor("on_video"))
            painter.drawText(QRectF(0.0, 0.0, w, h), Qt.AlignCenter, "Thả Media / Phụ đề vào Preview")


class VideoPreviewWidget(QWidget):
    """
    Component Khung Xem Trước Video Studio Chuẩn Enterprise (GPU QGraphicsVideoItem Edition):
    - Video render hoàn toàn bằng C++/GPU qua QGraphicsVideoItem + QOpenGLWidget, không giữ Python GIL mỗi frame.
    - Overlay phụ đề & trạng thái rỗng vẽ nhẹ trên drawForeground.
    """
    files_dropped = Signal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._is_fullscreen = False
        self._has_video = False
        self._has_received_frame = False
        self._current_text = ""
        self._video_file_name = ""

        self.setObjectName("videoPreviewFrame")
        self.setAttribute(Qt.WA_OpaquePaintEvent, True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAcceptDrops(True)

        self._scene = QGraphicsScene(self)
        self._video_item = QGraphicsVideoItem()
        self._video_item.setAspectRatioMode(Qt.KeepAspectRatio)
        self._video_item.setVisible(False)
        self._scene.addItem(self._video_item)

        self._view = _VideoPreviewGraphicsView(self._scene, self)
        self._view.setFocusPolicy(Qt.NoFocus)
        if os.environ.get("QT_QPA_PLATFORM", "").lower() != "offscreen":
            try:
                from PySide6.QtOpenGLWidgets import QOpenGLWidget
                gl_vp = QOpenGLWidget()
                self._view.setViewport(gl_vp)
                self._view.setViewportUpdateMode(QGraphicsView.FullViewportUpdate)
            except Exception as ex:
                logger.debug(f"[VideoPreview] Fallback CPU viewport (không nạp được OpenGL): {ex}")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._view)

        self.video_sink: QVideoSink = self._video_item.videoSink()
        self._first_frame_connected = False
        self._connect_first_frame_signal()

        self._setup_shortcuts()

    def _connect_first_frame_signal(self):
        if not self._first_frame_connected:
            self.video_sink.videoFrameChanged.connect(self._on_first_frame)
            self._first_frame_connected = True

    def _disconnect_first_frame_signal(self):
        if self._first_frame_connected:
            try:
                self.video_sink.videoFrameChanged.disconnect(self._on_first_frame)
            except (RuntimeError, TypeError):
                pass
            self._first_frame_connected = False

    def _setup_shortcuts(self):
        # Toàn bộ phím tắt toàn màn hình (F / F11 / Esc / F12) đi qua ShortcutDispatcher ở MainWindow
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
        self._sync_scene_geometry()
        self._view.viewport().update()
        return self._is_fullscreen

    def _on_first_frame(self, frame: QVideoFrame):
        if self._has_received_frame:
            self._disconnect_first_frame_signal()
            return
        if frame is not None and frame.isValid():
            self._has_received_frame = True
            # Ngắt ngay sau khung hình đầu để Python không bị gọi lại ở mỗi frame 30-60fps
            self._disconnect_first_frame_signal()
            self._view.viewport().update()

    def _sync_scene_geometry(self):
        w = max(1.0, float(self.width()))
        h = max(1.0, float(self.height()))
        new_rect = QRectF(0.0, 0.0, w, h)
        if self._scene.sceneRect() != new_rect:
            self._scene.setSceneRect(new_rect)
            self._video_item.setPos(0.0, 0.0)
            self._video_item.setSize(QSizeF(w, h))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._sync_scene_geometry()

    def dump_panoramic_diagnostics(self):
        diag = [
            "================ [PANORAMIC PREVIEW DIAGNOSTICS] ================",
            f"Widget Size: {self.width()}x{self.height()} | Fullscreen: {self._is_fullscreen}",
            f"Has Video Source: {self._has_video} | Source File: '{self._video_file_name}'",
            f"First Frame Received: {self._has_received_frame}",
            f"Viewport Class: {self._view.viewport().__class__.__name__}",
            f"Current Subtitle Text: '{self._current_text}'",
            f"Native Window ID (HWND): {int(self.winId())}",
            "==================================================================",
        ]
        diag_str = "\n".join(diag)
        print(diag_str, flush=True)
        logger.info(diag_str)

    def set_subtitle_text(self, text: str):
        clean_text = (text or "").strip()
        if self._current_text != clean_text:
            self._current_text = clean_text
            self._view.viewport().update()

    @property
    def video_output_widget(self):
        """Trả về QVideoSink của QGraphicsVideoItem để QMediaPlayer truyền luồng khung hình trực tiếp."""
        return self.video_sink

    def set_has_video(self, has_video: bool, file_name: str = ""):
        self._has_video = has_video
        self._video_file_name = file_name
        if not has_video:
            self._has_received_frame = False
            self._disconnect_first_frame_signal()
        else:
            if not self._has_received_frame:
                self._connect_first_frame_signal()
        self._video_item.setVisible(bool(has_video))
        self._view.viewport().update()
