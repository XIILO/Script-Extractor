# -*- coding: utf-8 -*-
from PySide6.QtWidgets import (
    QWidget, QFrame, QHBoxLayout, QLabel, QPushButton,
    QGraphicsDropShadowEffect, QSizePolicy
)
from PySide6.QtCore import Qt, QTimer, QPoint
from PySide6.QtGui import QColor

from src.ui.icons import get_icon
from src.ui.theme_manager import theme


class ToastItem(QWidget):
    """
    Card thông báo nổi đồng bộ với theme hệ thống:
    - Bề mặt nổi (`@{surface}`) + viền mảnh (`@{outline_variant}`) + bóng đổ mềm.
    - Icon badge bo góc dùng cặp màu ngữ nghĩa (`success` / `info` / `warning` / `danger` + `*_container`).
    - Tự động cập nhật màu icon và bóng đổ khi chuyển Light/Dark theme.
    """
    SHADOW_PAD = (8, 4, 8, 12)  # (trái, trên, phải, dưới) chừa chỗ cho blur/offset của bóng đổ
    MIN_CARD_W = 260
    MAX_CARD_W = 400

    LEVEL_CONFIG = {
        "success": ("check_circle", "success"),
        "info": ("info", "info"),
        "warning": ("alert_triangle", "warning"),
        "error": ("alert_circle", "danger"),
    }

    def __init__(self, message: str, level: str = "info", duration_ms: int = 3000, on_dismiss=None, parent=None):
        super().__init__(parent)
        self.level = level if level in self.LEVEL_CONFIG else "info"
        self.message = message
        self.on_dismiss = on_dismiss
        self.timer: QTimer | None = None
        self._dismissed = False
        self._icon_name, self._role = self.LEVEL_CONFIG[self.level]

        self.setAttribute(Qt.WA_TranslucentBackground, True)

        outer = QHBoxLayout(self)
        outer.setContentsMargins(*self.SHADOW_PAD)
        outer.setSpacing(0)

        self.card = QFrame(self)
        self.card.setObjectName("toastCard")
        self.card.setMinimumWidth(self.MIN_CARD_W)
        self.card.setMaximumWidth(self.MAX_CARD_W)
        self.card.setMinimumHeight(44)

        self._shadow = QGraphicsDropShadowEffect(self.card)
        self._shadow.setBlurRadius(20)
        self._shadow.setOffset(0, 5)
        self.card.setGraphicsEffect(self._shadow)

        card_layout = QHBoxLayout(self.card)
        card_layout.setContentsMargins(10, 9, 8, 9)
        card_layout.setSpacing(10)

        # Badge icon với nền container ngữ nghĩa theo theme
        self.icon_badge = QFrame(self.card)
        self.icon_badge.setObjectName("toastIconBadge")
        self.icon_badge.setProperty("toastLevel", self.level)
        self.icon_badge.setFixedSize(26, 26)
        badge_layout = QHBoxLayout(self.icon_badge)
        badge_layout.setContentsMargins(0, 0, 0, 0)
        badge_layout.setAlignment(Qt.AlignCenter)

        self.lbl_icon = QLabel(self.icon_badge)
        self.lbl_icon.setFixedSize(15, 15)
        self.lbl_icon.setAlignment(Qt.AlignCenter)
        self.lbl_icon.setStyleSheet("border: none; background: transparent;")
        badge_layout.addWidget(self.lbl_icon)
        card_layout.addWidget(self.icon_badge, 0, Qt.AlignVCenter)

        self.lbl_msg = QLabel(message, self.card)
        self.lbl_msg.setObjectName("toastMessage")
        self.lbl_msg.setWordWrap(True)
        self.lbl_msg.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.lbl_msg.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        card_layout.addWidget(self.lbl_msg, 1, Qt.AlignVCenter)

        self.btn_close = QPushButton(self.card)
        self.btn_close.setObjectName("toastCloseBtn")
        self.btn_close.setFixedSize(24, 24)
        self.btn_close.setCursor(Qt.PointingHandCursor)
        self.btn_close.setToolTip("Đóng thông báo")
        self.btn_close.clicked.connect(self.dismiss)
        card_layout.addWidget(self.btn_close, 0, Qt.AlignVCenter)

        outer.addWidget(self.card)

        self._apply_theme_visuals()
        theme.theme_changed.connect(self._on_theme_changed)

        # Tính chiều rộng card tự nhiên theo nội dung (trong khoảng 260..400px) trước khi wrap
        fm = self.lbl_msg.fontMetrics()
        longest_line = max((fm.horizontalAdvance(line) for line in message.splitlines()), default=0)
        # 10 (trái) + 26 (badge) + 10 + 10 + 24 (đóng) + 8 (phải) + 8 (đệm) = 96px
        natural_w = longest_line + 96
        card_w = max(self.MIN_CARD_W, min(self.MAX_CARD_W, natural_w))
        self.card.setFixedWidth(card_w)
        self.adjustSize()

        if duration_ms > 0:
            self.reset_timer(duration_ms)

    def _apply_theme_visuals(self):
        self.lbl_icon.setPixmap(get_icon(self._icon_name, self._role, 15).pixmap(15, 15))
        self.btn_close.setIcon(get_icon("close", "text_muted", 12))
        if theme.mode == "dark":
            self._shadow.setColor(QColor(0, 0, 0, 115))
        else:
            self._shadow.setColor(QColor(20, 20, 19, 34))

    def _on_theme_changed(self, _mode: str):
        if not self._dismissed:
            self._apply_theme_visuals()

    def reset_timer(self, duration_ms: int):
        if duration_ms <= 0:
            if self.timer is not None:
                self.timer.stop()
            return
        if self.timer is None:
            self.timer = QTimer(self)
            self.timer.setSingleShot(True)
            self.timer.timeout.connect(self.dismiss)
        self.timer.start(duration_ms)

    def dismiss(self):
        if self._dismissed:
            return
        self._dismissed = True
        try:
            theme.theme_changed.disconnect(self._on_theme_changed)
        except (RuntimeError, TypeError):
            pass
        if self.timer is not None:
            self.timer.stop()
        if self.on_dismiss:
            self.on_dismiss(self)
        self.deleteLater()

    def _on_dismiss_finished(self):
        pass


class ToastManager(QWidget):
    MAX_VISIBLE = 3

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, False)
        self.setWindowFlags(Qt.SubWindow | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self._active_toasts: list[ToastItem] = []

    def show_toast(self, level: str, message: str, duration_ms: int = 3000):
        for existing in self._active_toasts:
            if existing.level == level and existing.message == message:
                existing.reset_timer(duration_ms)
                existing.raise_()
                return
        while len(self._active_toasts) >= self.MAX_VISIBLE:
            victim = next((t for t in self._active_toasts if t.level != "error"), self._active_toasts[0])
            victim.dismiss()
        toast = ToastItem(
            message=message,
            level=level,
            duration_ms=duration_ms,
            on_dismiss=self._remove_toast,
            parent=self.parentWidget()
        )
        self._active_toasts.append(toast)
        toast.show()
        self.reposition_toasts()

    def clear_levels(self, *levels: str):
        for t in [x for x in self._active_toasts if x.level in levels]:
            t.dismiss()

    def _remove_toast(self, toast: ToastItem):
        if toast in self._active_toasts:
            self._active_toasts.remove(toast)
            self.reposition_toasts()

    def reposition_toasts(self):
        parent = self.parentWidget()
        if not parent:
            return

        # Góc trên phải, ngay dưới menu bar: bù SHADOW_PAD để mép card thực khớp lề 16px và cách nhau 8px
        p_w = parent.width()
        pad_l, pad_t, pad_r, pad_b = ToastItem.SHADOW_PAD
        card_margin_right = 16
        card_margin_top = 16
        card_spacing = 8
        menu_bar = parent.menuBar() if hasattr(parent, "menuBar") else None
        menu_h = menu_bar.height() if menu_bar and menu_bar.isVisible() else 0
        curr_y = menu_h + card_margin_top - pad_t

        for toast in reversed(self._active_toasts):
            x = p_w - toast.width() - (card_margin_right - pad_r)
            toast.move(QPoint(x, curr_y))
            toast.raise_()
            card_h = toast.height() - pad_t - pad_b
            curr_y += card_h + card_spacing
