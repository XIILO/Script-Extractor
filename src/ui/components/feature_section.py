# -*- coding: utf-8 -*-
from PySide6.QtWidgets import (
    QFrame, QVBoxLayout, QHBoxLayout, QLabel, QWidget, QSizePolicy
)
from PySide6.QtCore import Qt, Signal
from src.ui.icons import get_icon
from src.ui.components.apple_switch import AppleSwitch


class FeatureSection(QFrame):
    """
    Component Khung Tính Năng Lũy Tiến Đạt Chuẩn Quy Cách Giao Diện (Design System Spec):
    - Chiều cao Header cố định 32px, bo góc 8px, viền mờ 1px chuẩn Apple HIG.
    - Đóng mở tức thì 0ms, bảo toàn trục căn lề của các controls con bên trong.
    """
    state_changed = Signal(bool)

    def __init__(self, title: str, icon_name: str = "sliders", is_enabled: bool = True, parent=None):
        super().__init__(parent)
        self.setObjectName("cardFrame")
        self.title_text = title
        self.icon_name = icon_name
        self._is_enabled = is_enabled

        # Sửa thành Minimum để đảm bảo Card có thể tự do phình to ôm trọn nội dung,
        # triệt tiêu hoàn toàn lỗi lẹm viền (bottom clipping)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)

        self._main_layout = QVBoxLayout(self)
        self._main_layout.setContentsMargins(0, 0, 0, 0)
        self._main_layout.setSpacing(0)

        # --- HEADER BAR ---
        self.header_frame = QFrame(self)
        self.header_frame.setFixedHeight(34) # Nới rộng không gian thở
        # Xóa bỏ background trắng rác và border-radius thừa gây lỗi nhòe đồ họa
        self.header_frame.setStyleSheet("QFrame { background: transparent; border: none; }")

        header_lay = QHBoxLayout(self.header_frame)
        header_lay.setContentsMargins(10, 0, 10, 0)
        header_lay.setSpacing(8)

        self.chk_enable = AppleSwitch(self.header_frame)
        self.chk_enable.setChecked(is_enabled)
        self.chk_enable.toggled.connect(self._on_checkbox_toggled)
        header_lay.addWidget(self.chk_enable)

        self.lbl_icon = QLabel(self.header_frame)
        self.lbl_icon.setPixmap(get_icon(icon_name, "#48484a", 14).pixmap(14, 14))
        header_lay.addWidget(self.lbl_icon)

        self.lbl_title = QLabel(title, self.header_frame)
        self.lbl_title.setStyleSheet("font-weight: 600; font-size: 12px; color: #1d1d1f;")
        header_lay.addWidget(self.lbl_title)

        header_lay.addStretch()

        self.lbl_status = QLabel("Đang bật" if is_enabled else "Đã tắt", self.header_frame)
        self.lbl_status.setStyleSheet(
            "font-size: 11px; font-weight: 500; color: " + ("#1d1d1f;" if is_enabled else "#8e8e93;")
        )
        header_lay.addWidget(self.lbl_status)

        self._main_layout.addWidget(self.header_frame)

        # [Vách ngăn chống Lem Góc]: Đường kẻ 1px thụt lề, không bao giờ chạm viền cha
        self.separator_line = QFrame(self)
        self.separator_line.setFrameShape(QFrame.HLine)
        self.separator_line.setStyleSheet("background-color: #E5E1D8; border: none; margin-left: 2px; margin-right: 2px;")
        self.separator_line.setFixedHeight(1)
        self._main_layout.addWidget(self.separator_line)

        # --- BODY CONTAINER ---
        self.content_area = QWidget(self)
        self.content_area.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        self.inner_widget = QWidget(self.content_area)
        self.inner_widget.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        self.body_layout = QVBoxLayout(self.inner_widget)
        self.body_layout.setContentsMargins(6, 6, 6, 14) # Tăng lề đáy chống chạm viền
        self.body_layout.setSpacing(6)

        area_layout = QVBoxLayout(self.content_area)
        area_layout.setContentsMargins(0, 0, 0, 0)
        area_layout.setSpacing(0)
        area_layout.addWidget(self.inner_widget, 0, Qt.AlignTop)

        self._main_layout.addWidget(self.content_area)
        self._apply_expansion_state(is_enabled)

    def is_checked(self) -> bool:
        return self.chk_enable.isChecked()

    def set_checked(self, checked: bool):
        self.chk_enable.setChecked(checked)

    def set_content_layout(self, layout):
        QWidget().setLayout(self.body_layout)
        self.body_layout = layout
        self.body_layout.setContentsMargins(6, 6, 6, 14) # Tăng lề đáy chống chạm viền
        self.inner_widget.setLayout(self.body_layout)

    def _on_checkbox_toggled(self, checked: bool):
        self._is_enabled = checked
        self.lbl_status.setText("Đang bật" if checked else "Đã tắt")
        self.lbl_status.setStyleSheet(
            "font-size: 11px; font-weight: 500; color: " + ("#1d1d1f;" if checked else "#8e8e93;")
        )
        self._apply_expansion_state(checked)
        self.state_changed.emit(checked)

    def _apply_expansion_state(self, is_open: bool):
        if is_open:
            self.content_area.setMaximumHeight(16777215)
            self.content_area.setVisible(True)
            self.separator_line.setVisible(True)  # Hiện đường phân cách an toàn
            self.updateGeometry() # Yêu cầu Qt tính toán lại layout ngay lập tức
        else:
            self.content_area.setMaximumHeight(0)
            self.content_area.setVisible(False)
            self.separator_line.setVisible(False) # Giấu đường phân cách đi
            self.updateGeometry()
