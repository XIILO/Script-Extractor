# -*- coding: utf-8 -*-
from PySide6.QtCore import Qt, Signal, QSize
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QVBoxLayout, QGridLayout, QToolButton,
    QWidget, QProgressBar, QPushButton
)
from src.ui.icons import get_icon


class StudioFootBar(QFrame):
    """
    Component Thanh Dock Chân Trang Studio (NLE Independent Toggle Activity Bar):
    - Cơ chế Toggle độc lập: Chỉ kích hoạt duy nhất tab được chọn, không kéo theo tab khác.
    - Tích hợp nút Cài đặt Hệ thống (Settings) trực quan bên cạnh nút hành động chính.
    """
    page_toggle_requested = Signal(int)
    settings_clicked = Signal()

    BAR_HEIGHT = 48
    BTN_WIDTH = 64
    BTN_HEIGHT = 38
    ICON_SIZE = 20

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("davinciFootBar")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setFixedHeight(self.BAR_HEIGHT)
        self._buttons: list[QToolButton] = []
        self._build_ui()

    def _build_ui(self):
        grid_layout = QGridLayout(self)
        grid_layout.setContentsMargins(0, 0, 0, 0)
        grid_layout.setSpacing(0)
        grid_layout.setColumnStretch(0, 1)
        grid_layout.setColumnStretch(1, 0)
        grid_layout.setColumnStretch(2, 1)

        # --- LEFT DIV ---
        self.left_container = QWidget(self)
        self.left_layout = QHBoxLayout(self.left_container)
        self.left_layout.setContentsMargins(0, 0, 0, 0)
        self.left_layout.setSpacing(10)
        self.left_layout.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        grid_layout.addWidget(self.left_container, 0, 0)

        # --- CENTER DIV (Progress Bar Top, Capsule Bottom) ---
        pages_meta = [
            ("folder_open", "Tài nguyên & Cấu hình AI (Ctrl+Alt+1)", 0, "first"),
            ("type", "Kịch bản (Ctrl+Alt+2)", 1, "middle"),
            ("volume_2", "Âm thanh (Ctrl+Alt+3)", 2, "middle"),
            ("scissors", "Dựng phim (Ctrl+Alt+4)", 3, "last")
        ]
        capsule_w = self.BTN_WIDTH * len(pages_meta)

        self.center_container = QWidget(self)
        self.center_container.setFixedSize(capsule_w, self.BAR_HEIGHT)
        
        self.center_layout = QVBoxLayout(self.center_container)
        self.center_layout.setContentsMargins(0, 0, 0, 0)
        self.center_layout.setSpacing(3)
        self.center_layout.setAlignment(Qt.AlignCenter)

        self.progress_bar = QProgressBar(self.center_container)
        self.progress_bar.setFixedSize(capsule_w, 4)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setStyleSheet("""
            QProgressBar {
                background-color: #EAE6DF;
                border: none;
                border-radius: 2px;
            }
            QProgressBar::chunk {
                background-color: #D97757;
                border-radius: 2px;
            }
        """)
        self.center_layout.addWidget(self.progress_bar)

        self.capsule = QFrame(self.center_container)
        self.capsule.setObjectName("davinciCapsule")
        self.capsule.setAttribute(Qt.WA_StyledBackground, True)
        self.capsule.setFixedSize(capsule_w, self.BTN_HEIGHT)

        capsule_layout = QHBoxLayout(self.capsule)
        capsule_layout.setContentsMargins(0, 0, 0, 0)
        capsule_layout.setSpacing(0)

        for icon_name, tooltip, page_idx, pos_role in pages_meta:
            btn = QToolButton(self.capsule)
            btn.setToolButtonStyle(Qt.ToolButtonIconOnly)
            btn.setIcon(get_icon(icon_name, "#48484a", self.ICON_SIZE))
            btn.setIconSize(QSize(self.ICON_SIZE, self.ICON_SIZE))
            btn.setToolTip(tooltip)
            btn.setCheckable(True)
            btn.setFixedSize(self.BTN_WIDTH, self.BTN_HEIGHT)
            btn.setProperty("dockPosition", pos_role)
            btn.setProperty("icon_name", icon_name)
            btn.clicked.connect(lambda _, idx=page_idx: self._on_button_clicked(idx))
            capsule_layout.addWidget(btn)
            self._buttons.append(btn)

        self.center_layout.addWidget(self.capsule)
        grid_layout.addWidget(self.center_container, 0, 1, Qt.AlignCenter)

        # --- RIGHT DIV ---
        self.right_container = QWidget(self)
        self.right_layout = QHBoxLayout(self.right_container)
        self.right_layout.setContentsMargins(0, 0, 0, 0)
        self.right_layout.setSpacing(8)
        self.right_layout.setAlignment(Qt.AlignRight | Qt.AlignVCenter)

        # Nút Cài đặt Hệ thống (Settings Button)
        self.btn_settings = QPushButton(self.right_container)
        self.btn_settings.setObjectName("btnSystemSettings")
        self.btn_settings.setFixedSize(38, 38)
        self.btn_settings.setIcon(get_icon("sliders", "#48484a", 17))
        self.btn_settings.setIconSize(QSize(17, 17))
        self.btn_settings.setToolTip("Cài đặt Hệ thống & Thành phần (Settings)")
        self.btn_settings.setStyleSheet("""
            QPushButton#btnSystemSettings {
                background-color: #f5f5f7;
                border: 1px solid #d2d2d7;
                border-radius: 6px;
            }
            QPushButton#btnSystemSettings:hover {
                background-color: #e8e8ed;
                border-color: #b0b0b5;
            }
            QPushButton#btnSystemSettings:pressed {
                background-color: #dcdce0;
            }
        """)
        self.btn_settings.clicked.connect(self.settings_clicked.emit)
        self.right_layout.addWidget(self.btn_settings)

        grid_layout.addWidget(self.right_container, 0, 2)

    def add_left_widget(self, widget: QWidget):
        self.left_layout.addWidget(widget)

    def add_right_widget(self, widget: QWidget):
        self.right_layout.addWidget(widget)

    def _on_button_clicked(self, page_index: int):
        self.page_toggle_requested.emit(page_index)

    def is_button_checked(self, page_index: int) -> bool:
        if 0 <= page_index < len(self._buttons):
            return self._buttons[page_index].isChecked()
        return False

    def set_button_checked(self, page_index: int, is_active: bool):
        if 0 <= page_index < len(self._buttons):
            btn = self._buttons[page_index]
            btn.blockSignals(True)
            btn.setChecked(is_active)
            icon_nm = btn.property("icon_name")
            if icon_nm:
                btn.setIcon(get_icon(icon_nm, "#D97757" if is_active else "#48484a", self.ICON_SIZE))
            btn.style().unpolish(btn)
            btn.style().polish(btn)
            btn.blockSignals(False)

    def set_active_page(self, page_index: int):
        """Cổng tương thích ngược cho việc set active đơn lẻ."""
        for idx, btn in enumerate(self._buttons):
            self.set_button_checked(idx, idx == page_index)
