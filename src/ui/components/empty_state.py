# -*- coding: utf-8 -*-
"""Trạng thái rỗng dùng chung: phủ lên một vùng nội dung khi chưa có dữ liệu, nói rõ bước tiếp theo."""
from typing import Callable, Optional
from PySide6.QtCore import Qt, QEvent, QObject
from PySide6.QtWidgets import QFrame, QVBoxLayout, QLabel, QPushButton, QWidget

from src.ui import design_tokens as T
from src.ui.icons import get_icon


class EmptyState(QFrame):
    """Tự bám kích thước widget cha (host) và tự ẩn/hiện qua set_visible_for(has_data)."""

    def __init__(self, host: QWidget, icon_name: str, title: str, hint: str,
                 action_text: Optional[str] = None, on_action: Optional[Callable[[], None]] = None):
        super().__init__(host)
        self.setObjectName("emptyState")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self._host = host

        lay = QVBoxLayout(self)
        lay.setAlignment(Qt.AlignCenter)
        lay.setSpacing(T.SPACING_SM)

        icon = QLabel(self)
        icon.setObjectName("emptyStateIcon")
        icon.setFixedSize(48, 48)
        icon.setAlignment(Qt.AlignCenter)
        icon.setPixmap(get_icon(icon_name, "text_muted", 22).pixmap(22, 22))
        lay.addWidget(icon, alignment=Qt.AlignCenter)

        lbl_title = QLabel(title, self)
        lbl_title.setObjectName("emptyStateTitle")
        lbl_title.setAlignment(Qt.AlignCenter)
        lay.addWidget(lbl_title)

        lbl_hint = QLabel(hint, self)
        lbl_hint.setObjectName("emptyStateHint")
        lbl_hint.setAlignment(Qt.AlignCenter)
        lbl_hint.setWordWrap(True)
        lbl_hint.setMaximumWidth(280)
        lay.addWidget(lbl_hint, alignment=Qt.AlignCenter)

        if action_text and on_action:
            lay.addSpacing(T.SPACING_XS)
            btn = QPushButton(action_text, self)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setFixedHeight(T.CONTROL_HEIGHT + 4)
            btn.clicked.connect(on_action)
            lay.addWidget(btn, alignment=Qt.AlignCenter)

        host.installEventFilter(self)
        self.setGeometry(host.rect())
        self.raise_()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self._host and event.type() == QEvent.Resize:
            self.setGeometry(self._host.rect())
        return False

    def set_visible_for(self, has_data: bool):
        self.setVisible(not has_data)
        if not has_data:
            self.raise_()
