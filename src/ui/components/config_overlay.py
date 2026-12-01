# -*- coding: utf-8 -*-
from PySide6.QtWidgets import (
    QFrame, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QWidget
)
from PySide6.QtCore import Qt, QPoint, QRect
from src.ui.icons import get_icon
from src.ui.geometry import ConcentricTokens


class ConfigDrawerOverlay(QFrame):
    """
    Khung Floating Popover Cấu hình chuẩn Apple macOS Studio:
    - Áp dụng nguyên tắc Concentric Border Radius:
      Khung ngoài R_outer (12px), đệm 6px -> Header box R_inner (6px).
    - Header box đệm 4px -> Close button tròn hoặc R_inner (2px) triệt tiêu lệch tâm hình học.
    """
    DRAWER_WIDTH = 430

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedWidth(self.DRAWER_WIDTH)
        self.setAttribute(Qt.WA_StyledBackground, True)

        # R_outer = 12px theo chuẩn ConcentricTokens.POPOVER_OUTER_R
        self.setStyleSheet(f"""
            ConfigDrawerOverlay {{
                background-color: #ffffff;
                border: 1px solid rgba(0, 0, 0, 0.16);
                border-radius: {ConcentricTokens.POPOVER_OUTER_R}px;
            }}
        """)

        layout = QVBoxLayout(self)
        # Padding 6px đồng bộ với ConcentricTokens.POPOVER_PADDING
        layout.setContentsMargins(ConcentricTokens.POPOVER_PADDING, ConcentricTokens.POPOVER_PADDING, ConcentricTokens.POPOVER_PADDING, ConcentricTokens.POPOVER_PADDING)
        layout.setSpacing(6)

        # Header Bar: Áp dụng R_inner = 12px - 6px = 6px (ConcentricTokens.POPOVER_INNER_R)
        header_box = QWidget(self)
        header_box.setStyleSheet(f"""
            background: #f5f5f7;
            border: 1px solid rgba(0, 0, 0, 0.06);
            border-radius: {ConcentricTokens.POPOVER_INNER_R}px;
        """)
        h_lay = QHBoxLayout(header_box)
        h_lay.setContentsMargins(10, 5, 8, 5)

        lbl_icon = QLabel(header_box)
        lbl_icon.setPixmap(get_icon("sliders", "#48484a", 15).pixmap(15, 15))
        lbl_icon.setStyleSheet("background: transparent; border: none;")
        h_lay.addWidget(lbl_icon)

        lbl_title = QLabel("Cài đặt Cấu hình AI", header_box)
        lbl_title.setStyleSheet("color: #1d1d1f; font-weight: 600; font-size: 13px; background: transparent; border: none;")
        h_lay.addWidget(lbl_title, 1)

        btn_close = QPushButton(header_box)
        btn_close.setIcon(get_icon("close", "#86868b", 13))
        btn_close.setFixedSize(22, 22)
        btn_close.setCursor(Qt.PointingHandCursor)
        btn_close.setStyleSheet("""
            QPushButton {
                border: none;
                background: transparent;
                border-radius: 11px;
            }
            QPushButton:hover {
                background-color: rgba(0, 0, 0, 0.08);
            }
            QPushButton:pressed {
                background-color: rgba(0, 0, 0, 0.14);
            }
        """)
        btn_close.clicked.connect(self.hide_animated)
        h_lay.addWidget(btn_close)

        layout.addWidget(header_box)

        self.body_container = QWidget(self)
        self.body_layout = QVBoxLayout(self.body_container)
        self.body_layout.setContentsMargins(0, 0, 0, 0)
        self.body_layout.setSpacing(0)
        layout.addWidget(self.body_container, 1)

        self.hide()

    def set_content_widget(self, widget: QWidget):
        self.body_layout.addWidget(widget)

    def calculate_target_geometry(self, anchor_widget: QWidget | None = None) -> QRect:
        parent = self.parentWidget()
        if not parent:
            return QRect(0, 0, self.DRAWER_WIDTH, 500)

        p_w = parent.width()
        p_h = parent.height()
        w = self.DRAWER_WIDTH

        if anchor_widget and anchor_widget.isVisible():
            btn_pos = anchor_widget.mapTo(parent, QPoint(0, 0))
            x = max(12, min(btn_pos.x() + anchor_widget.width() - w, p_w - w - 12))
            y = btn_pos.y() + anchor_widget.height() + 6
        else:
            x = p_w - w - 16
            y = 42

        bottom_limit = p_h - 56
        h = max(320, min(680, bottom_limit - y))
        return QRect(x, y, w, h)

    def reposition_to_anchor(self, anchor_widget: QWidget | None = None):
        if not self.isVisible():
            return
        target_rect = self.calculate_target_geometry(anchor_widget)
        self.setGeometry(target_rect)
        self.raise_()

    def show_animated(self, anchor_widget: QWidget | None = None):
        target_rect = self.calculate_target_geometry(anchor_widget)
        self.setGeometry(target_rect)
        self.show()
        self.raise_()

    def hide_animated(self):
        self.hide()

    def toggle_visibility(self, anchor_widget: QWidget | None = None):
        if self.isVisible():
            self.hide_animated()
        else:
            self.show_animated(anchor_widget)
