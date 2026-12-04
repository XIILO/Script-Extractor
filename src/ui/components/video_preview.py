# -*- coding: utf-8 -*-
import os
from PySide6.QtWidgets import (
    QLabel,
    QStackedLayout,
    QWidget,
)
from PySide6.QtMultimedia import QVideoFrame, QVideoSink
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtCore import Qt, Signal
from src.core.logger import logger
from src.ui.theme_manager import theme


class VideoPreviewWidget(QWidget):
    """
    Khung Xem Trước Video Studio (Direct3D 11 / RHI GPU QVideoWidget):
    - Video được QMediaPlayer đẩy trực tiếp lên bề mặt phần cứng GPU qua QVideoWidget (không qua QGraphicsScene CPU).
    - Overlay phụ đề chỉ dùng một QLabel nhẹ, chỉ cập nhật khi câu thoại đổi (0% CPU/GIL trong lúc phát).
    """

    files_dropped = Signal(list)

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
        self._stack.setCurrentIndex(0)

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

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._layout_overlays()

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

    def set_subtitle_text(self, text: str):
        clean_text = (text or "").strip()
        if self._current_text == clean_text:
            return
        self._current_text = clean_text
        self._apply_subtitle()

    def _apply_subtitle(self):
        """
        Trên trang video, QVideoWidget là bề mặt GPU vẽ đè mọi widget anh em (QLabel overlay bị che kín dù isVisible):
        giao chữ cho QVideoSink tự vẽ vào khung hình. Trang placeholder / nền đen không có bề mặt GPU nên dùng QLabel.
        """
        text = self._current_text
        on_video = self._stack.currentIndex() == 1
        if self.video_sink is not None:
            want = text if on_video else ""
            if self.video_sink.subtitleText() != want:
                self.video_sink.setSubtitleText(want)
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
        if not self._has_video:
            self._stack.setCurrentIndex(0)
        elif b:
            self._stack.setCurrentIndex(2)
        else:
            self._stack.setCurrentIndex(1)
        self._apply_subtitle()

    def set_has_video(self, has_video: bool, file_name: str = ""):
        self._has_video = bool(has_video)
        self._video_file_name = file_name
        self._refresh_placeholder_text()
        if not self._has_video:
            self._is_blank = False
            self._has_received_frame = False
            self._disconnect_first_frame_signal()
            self._stack.setCurrentIndex(0)
        else:
            if not self._has_received_frame:
                self._connect_first_frame_signal()
            self._stack.setCurrentIndex(2 if self._is_blank else 1)
        self._apply_subtitle()
