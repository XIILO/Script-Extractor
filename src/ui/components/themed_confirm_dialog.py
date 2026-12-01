# -*- coding: utf-8 -*-
"""
Hộp thoại xác nhận / lưu thay đổi chuẩn design system (Sáng & Tối).
Thay thế QMessageBox mặc định của hệ điều hành bằng thẻ bo góc hiện đại, hỗ trợ phím tắt Enter / Esc.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QPoint
from PySide6.QtGui import QColor, QKeyEvent
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from src.ui.icons import get_icon
from src.ui.theme_manager import theme


class ThemedConfirmDialog(QDialog):
    """
    Hộp thoại xác nhận 2 hoặc 3 lựa chọn chuẩn theme hệ thống:
    - Kết quả trả về qua `.choice`: "save" | "discard" | "cancel" (hoặc "accept" | "cancel").
    """

    SAVE = "save"
    DISCARD = "discard"
    CANCEL = "cancel"

    def __init__(
        self,
        parent: QWidget | None,
        *,
        title: str,
        message: str,
        detail: str = "",
        icon_name: str = "save",
        tone: str = "primary",          # "primary" | "warning" | "danger"
        primary_text: str = "Lưu",
        discard_text: str | None = "Không lưu",
        cancel_text: str = "Hủy",
    ):
        super().__init__(parent)
        self.choice: str = self.CANCEL
        self._drag_offset: QPoint | None = None
        self._tone = tone

        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setModal(True)
        self.setMinimumWidth(420)
        self.setMaximumWidth(480)

        self._build_ui(
            title=title,
            message=message,
            detail=detail,
            icon_name=icon_name,
            tone=tone,
            primary_text=primary_text,
            discard_text=discard_text,
            cancel_text=cancel_text,
        )
        self._apply_styles()

    def _build_ui(
        self,
        *,
        title: str,
        message: str,
        detail: str,
        icon_name: str,
        tone: str,
        primary_text: str,
        discard_text: str | None,
        cancel_text: str,
    ):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 16, 16, 16)
        outer.setSpacing(0)

        self.card = QFrame(self)
        self.card.setObjectName("confirmCard")
        shadow = QGraphicsDropShadowEffect(self.card)
        shadow.setBlurRadius(28)
        shadow.setOffset(0, 8)
        shadow.setColor(QColor(0, 0, 0, 75 if theme.mode == "dark" else 42))
        self.card.setGraphicsEffect(shadow)
        outer.addWidget(self.card)

        card_lay = QVBoxLayout(self.card)
        card_lay.setContentsMargins(0, 0, 0, 0)
        card_lay.setSpacing(0)

        # --- Thân nội dung ---
        body = QWidget(self.card)
        body_lay = QHBoxLayout(body)
        body_lay.setContentsMargins(20, 20, 16, 18)
        body_lay.setSpacing(14)
        body_lay.setAlignment(Qt.AlignTop)

        # Badge icon bên trái
        self.icon_badge = QLabel(body)
        self.icon_badge.setObjectName("confirmIconBadge")
        self.icon_badge.setFixedSize(40, 40)
        self.icon_badge.setAlignment(Qt.AlignCenter)
        icon_role = "danger" if tone == "danger" else ("warning" if tone == "warning" else "on_primary_container")
        self.icon_badge.setPixmap(get_icon(icon_name, icon_role, 20).pixmap(20, 20))
        body_lay.addWidget(self.icon_badge, 0, Qt.AlignTop)

        # Cột tiêu đề + mô tả
        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(6)

        title_row = QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.setSpacing(8)

        self.lbl_title = QLabel(title, body)
        self.lbl_title.setObjectName("confirmTitle")
        self.lbl_title.setWordWrap(True)
        title_row.addWidget(self.lbl_title, 1)

        self.btn_close = QPushButton(body)
        self.btn_close.setObjectName("confirmCloseBtn")
        self.btn_close.setFixedSize(26, 26)
        self.btn_close.setCursor(Qt.PointingHandCursor)
        self.btn_close.setToolTip("Đóng (Esc)")
        self.btn_close.setIcon(get_icon("close", "text_muted", 13))
        self.btn_close.clicked.connect(lambda: self._finish(self.CANCEL))
        title_row.addWidget(self.btn_close, 0, Qt.AlignTop)
        text_col.addLayout(title_row)

        self.lbl_message = QLabel(message, body)
        self.lbl_message.setObjectName("confirmMessage")
        self.lbl_message.setWordWrap(True)
        text_col.addWidget(self.lbl_message)

        if detail:
            self.lbl_detail = QLabel(detail, body)
            self.lbl_detail.setObjectName("confirmDetailChip")
            self.lbl_detail.setWordWrap(True)
            text_col.addSpacing(4)
            text_col.addWidget(self.lbl_detail)

        body_lay.addLayout(text_col, 1)
        card_lay.addWidget(body)

        # --- Chân nút hành động ---
        self.footer = QFrame(self.card)
        self.footer.setObjectName("confirmFooter")
        foot_lay = QHBoxLayout(self.footer)
        foot_lay.setContentsMargins(16, 12, 16, 12)
        foot_lay.setSpacing(8)

        self.btn_discard: QPushButton | None = None
        if discard_text:
            self.btn_discard = QPushButton(discard_text, self.footer)
            self.btn_discard.setObjectName("confirmDiscardBtn")
            self.btn_discard.setCursor(Qt.PointingHandCursor)
            self.btn_discard.setAutoDefault(False)
            self.btn_discard.clicked.connect(lambda: self._finish(self.DISCARD))
            foot_lay.addWidget(self.btn_discard)

        foot_lay.addStretch(1)

        self.btn_cancel = QPushButton(cancel_text, self.footer)
        self.btn_cancel.setObjectName("confirmCancelBtn")
        self.btn_cancel.setCursor(Qt.PointingHandCursor)
        self.btn_cancel.setAutoDefault(False)
        self.btn_cancel.clicked.connect(lambda: self._finish(self.CANCEL))
        foot_lay.addWidget(self.btn_cancel)

        self.btn_primary = QPushButton(primary_text, self.footer)
        self.btn_primary.setObjectName("confirmDangerBtn" if tone == "danger" else "confirmPrimaryBtn")
        self.btn_primary.setCursor(Qt.PointingHandCursor)
        self.btn_primary.setDefault(True)
        self.btn_primary.setAutoDefault(True)
        self.btn_primary.clicked.connect(lambda: self._finish(self.SAVE))
        foot_lay.addWidget(self.btn_primary)

        card_lay.addWidget(self.footer)
        self.btn_primary.setFocus()

    def _apply_styles(self):
        badge_bg = (
            "@{danger_container}" if self._tone == "danger"
            else "@{warning_container}" if self._tone == "warning"
            else "@{primary_container}"
        )
        qss = f"""
        QFrame#confirmCard {{
            background-color: @{{surface}};
            border: 1px solid @{{outline_variant}};
            border-radius: 12px;
        }}
        QLabel#confirmIconBadge {{
            background-color: {badge_bg};
            border-radius: 10px;
        }}
        QLabel#confirmTitle {{
            color: @{{text}};
            font-size: 15px;
            font-weight: 600;
            background: transparent;
        }}
        QLabel#confirmMessage {{
            color: @{{text_secondary}};
            font-size: 13px;
            background: transparent;
        }}
        QLabel#confirmDetailChip {{
            color: @{{text_muted}};
            background-color: @{{surface_low}};
            border: 1px solid @{{outline_variant}};
            border-radius: 6px;
            padding: 6px 10px;
            font-size: 12px;
        }}
        QPushButton#confirmCloseBtn {{
            background: transparent;
            border: none;
            border-radius: 6px;
        }}
        QPushButton#confirmCloseBtn:hover {{
            background-color: @{{surface_high}};
        }}
        QFrame#confirmFooter {{
            background-color: @{{surface_low}};
            border-top: 1px solid @{{outline_variant}};
            border-bottom-left-radius: 12px;
            border-bottom-right-radius: 12px;
        }}
        QPushButton#confirmDiscardBtn {{
            background: transparent;
            color: @{{text_secondary}};
            border: 1px solid transparent;
            border-radius: 7px;
            padding: 7px 12px;
            font-size: 13px;
            font-weight: 500;
        }}
        QPushButton#confirmDiscardBtn:hover {{
            background-color: @{{danger_container}};
            color: @{{danger}};
        }}
        QPushButton#confirmCancelBtn {{
            background-color: @{{surface}};
            color: @{{text}};
            border: 1px solid @{{outline_variant}};
            border-radius: 7px;
            padding: 7px 14px;
            font-size: 13px;
            font-weight: 500;
        }}
        QPushButton#confirmCancelBtn:hover {{
            background-color: @{{surface_high}};
            border-color: @{{outline}};
        }}
        QPushButton#confirmPrimaryBtn {{
            background-color: @{{primary}};
            color: @{{on_primary}};
            border: none;
            border-radius: 7px;
            padding: 7px 16px;
            font-size: 13px;
            font-weight: 600;
        }}
        QPushButton#confirmPrimaryBtn:hover {{
            background-color: @{{primary_hover}};
        }}
        QPushButton#confirmPrimaryBtn:pressed {{
            background-color: @{{primary_pressed}};
        }}
        QPushButton#confirmDangerBtn {{
            background-color: @{{danger}};
            color: @{{on_primary}};
            border: none;
            border-radius: 7px;
            padding: 7px 16px;
            font-size: 13px;
            font-weight: 600;
        }}
        QPushButton#confirmDangerBtn:hover {{
            background-color: @{{danger}};
            opacity: 0.9;
        }}
        """
        self.setStyleSheet(theme.translate(qss))

    def _finish(self, choice: str):
        self.choice = choice
        if choice == self.CANCEL:
            self.reject()
        else:
            self.accept()

    def keyPressEvent(self, event: QKeyEvent):
        if event.key() == Qt.Key_Escape:
            self._finish(self.CANCEL)
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_offset is not None and (event.buttons() & Qt.LeftButton):
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._drag_offset = None
        super().mouseReleaseEvent(event)

    @classmethod
    def ask_save(
        cls,
        parent: QWidget | None,
        *,
        title: str,
        message: str,
        detail: str = "",
        icon_name: str = "save",
        primary_text: str = "Lưu",
        discard_text: str = "Không lưu",
        cancel_text: str = "Hủy",
    ) -> str:
        dlg = cls(
            parent,
            title=title,
            message=message,
            detail=detail,
            icon_name=icon_name,
            tone="primary",
            primary_text=primary_text,
            discard_text=discard_text,
            cancel_text=cancel_text,
        )
        dlg.exec()
        return dlg.choice

    @classmethod
    def ask_confirm(
        cls,
        parent: QWidget | None,
        *,
        title: str,
        message: str,
        detail: str = "",
        icon_name: str = "stop",
        tone: str = "warning",
        primary_text: str = "Tiếp tục",
        cancel_text: str = "Hủy",
    ) -> bool:
        dlg = cls(
            parent,
            title=title,
            message=message,
            detail=detail,
            icon_name=icon_name,
            tone=tone,
            primary_text=primary_text,
            discard_text=None,
            cancel_text=cancel_text,
        )
        dlg.exec()
        return dlg.choice == cls.SAVE
