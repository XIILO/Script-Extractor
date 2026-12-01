# -*- coding: utf-8 -*-
"""Chân panel cố định: hành động chính của riêng trang + dòng trạng thái/tiến trình.

Thay cho top bar cũ (1 nút đổi nghĩa theo trang + vùng thông báo + chip GPU): hành động nằm cạnh nội dung
nó tác động, và tiến trình hiện ở chân của MỌI trang nên chuyển trang khi đang chạy vẫn thấy.
"""
from typing import Callable, Optional
from PySide6.QtCore import Qt, QEvent
from PySide6.QtWidgets import QFrame, QVBoxLayout, QLabel, QProgressBar, QPushButton, QSizePolicy

from src.ui import design_tokens as T

PROGRESS_BUSY = -1  # Không biết tiến độ: thanh chạy qua lại


class PanelFooter(QFrame):
    def __init__(self, text: str, tooltip: str, on_click: Callable[[], None], parent=None):
        super().__init__(parent)
        self.setObjectName("panelFooter")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self._activity = ""
        self._hint = ""

        lay = QVBoxLayout(self)
        lay.setContentsMargins(T.SPACING_MD, T.SPACING_SM, T.SPACING_MD, T.SPACING_MD)
        lay.setSpacing(T.SPACING_XS + 2)

        self.lbl_status = QLabel(self)
        self.lbl_status.setObjectName("panelFooterStatus")
        # Thông điệp dài (tên tệp) không được đẩy rộng panel
        self.lbl_status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        lay.addWidget(self.lbl_status)

        self.progress = QProgressBar(self)
        self.progress.setObjectName("panelFooterProgress")
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(3)
        self.progress.hide()
        lay.addWidget(self.progress)

        self.button = QPushButton(text, self)
        self.button.setObjectName("primaryButton")
        self.button.setCursor(Qt.PointingHandCursor)
        self.button.setFixedHeight(T.CONTROL_HEIGHT + 4)
        self.button.setToolTip(tooltip)
        self.button.clicked.connect(on_click)
        lay.addWidget(self.button)
        self._refresh()

    def set_hint(self, text: str):
        """Dòng phụ khi rảnh (VD thiết bị đang dùng); bị thay bởi trạng thái tiến trình khi đang chạy."""
        self._hint = text
        self._refresh()

    def set_activity(self, text: str, progress: Optional[int] = None):
        """progress: None = ẩn thanh, PROGRESS_BUSY = chưa rõ tiến độ, 0..100 = phần trăm."""
        self._activity = text
        if progress is None:
            self.progress.hide()
        else:
            if progress == PROGRESS_BUSY:
                self.progress.setRange(0, 0)
            else:
                self.progress.setRange(0, 100)
                self.progress.setValue(progress)
            self.progress.show()
        self._refresh()

    def clear_activity(self):
        self.set_activity("", None)

    def set_button_visible(self, visible: bool):
        self.button.setVisible(visible)
        self._refresh()

    def _refresh(self):
        text = self._activity or self._hint
        self.lbl_status.setText(text)
        self.lbl_status.setToolTip(text)
        self.lbl_status.setVisible(bool(text))
        # isHidden() = trạng thái tự thân, không phụ thuộc cha đang ẩn hay hiện.
        # Không gọi setVisible(True) khi chưa có parent (sẽ bật thành cửa sổ mini top-level bị chớp lúc khởi động!).
        want_visible = bool(text) or not self.button.isHidden() or not self.progress.isHidden()
        if self.parent() is None:
            if not want_visible:
                self.hide()
        else:
            self.setVisible(want_visible)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.ParentChange and self.parent() is not None:
            self._refresh()
