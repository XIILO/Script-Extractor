# -*- coding: utf-8 -*-
"""
Khung app theo design system: thanh điều hướng trái (SidebarNav). Không có top bar: hành động và
tiến trình nằm ở chân từng trang (PanelFooter).

SidebarNav giữ API của StudioFootBar cũ (page_toggle_requested / set_button_checked / is_button_checked);
main_window quyết định trang nào đang mở (mỗi lúc 1 trang trong panel bên).
"""
from PySide6.QtCore import Qt, Signal, QSize
from PySide6.QtWidgets import (
    QFrame, QVBoxLayout, QToolButton, QLabel, QSizePolicy
)

from src.ui import design_tokens as T
from src.ui.icons import get_icon
from src.ui.theme_manager import theme

NAV_ICON_SIZE = 18


class _NavButton(QToolButton):
    def __init__(self, icon_name: str, label: str, tooltip: str, checkable: bool, parent=None):
        super().__init__(parent)
        self.setObjectName("sidebarNavItem")
        self.icon_name = icon_name
        self.label = label
        # Qt không có thuộc tính khoảng cách icon-chữ cho QToolButton qua QSS; khoảng trắng đầu là cách đơn giản nhất
        self.setText(f"  {label}")
        self.setToolTip(tooltip)
        self.setCheckable(checkable)
        self.setCursor(Qt.PointingHandCursor)
        self.setIconSize(QSize(NAV_ICON_SIZE, NAV_ICON_SIZE))
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.set_collapsed(False)
        self.refresh_icon()

    def set_collapsed(self, collapsed: bool):
        self.setToolButtonStyle(Qt.ToolButtonIconOnly if collapsed else Qt.ToolButtonTextBesideIcon)
        self.setProperty("collapsed", collapsed)
        self._repolish()

    def set_active(self, active: bool):
        self.blockSignals(True)
        self.setChecked(active)
        self.blockSignals(False)
        self.setProperty("active", active)
        self.refresh_icon()
        self._repolish()

    def refresh_icon(self):
        # Icon giữ màu thường cả khi đang chọn: trạng thái chọn chỉ thể hiện bằng nền + chữ
        self.setIcon(get_icon(self.icon_name, "text_secondary", NAV_ICON_SIZE))

    def _repolish(self):
        # Đổi dynamic property phải polish lại thì QSS [active="true"] mới áp dụng
        self.style().unpolish(self)
        self.style().polish(self)


class SidebarNav(QFrame):
    page_toggle_requested = Signal(int)   # 0 Media, 1 Kịch bản, 2 Âm thanh, 3 Dựng phim, 4 Lịch sử xuất
    home_requested = Signal()
    settings_clicked = Signal()

    HISTORY_PAGE = 4

    PAGES = (
        ("folder_open", "Media", "Media Pool & Cấu hình AI (Shift+P / Ctrl+Alt+1)"),
        ("type", "Kịch bản", "Biên tập kịch bản (Shift+T / Ctrl+Alt+2)"),
        ("volume_2", "Âm thanh", "Trạm âm thanh (tạm khóa)"),
        ("scissors", "Dựng phim", "Dựng phim tự động (tạm khóa)"),
        ("history", "Lịch sử xuất", "Lịch sử xuất của dự án (nút ở chân thanh bên)"),
    )
    DISABLED_PAGES = {
        2: "Trạm âm thanh (tạm khóa — đang tập trung vào Media Pool & Kịch bản)",
        3: "Dựng phim tự động (tạm khóa — đang tập trung vào Media Pool & Kịch bản)",
    }
    # Trang chỉ mở từ nút riêng ở chân thanh bên (không có mục trong nhóm "Không gian làm việc")
    UTILITY_PAGES = {HISTORY_PAGE}

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("sidebar")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self._collapsed = False
        self._buttons: list[_NavButton] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(T.SPACING_SM, T.SPACING_MD, T.SPACING_SM, T.SPACING_MD)
        layout.setSpacing(T.SPACING_XS)

        self.lbl_brand = QLabel("Script Extractor", self)
        self.lbl_brand.setObjectName("sidebarBrand")
        layout.addWidget(self.lbl_brand)
        layout.addSpacing(T.SPACING_SM)

        self.btn_home = _NavButton("home", "Trang chủ", "Màn hình bắt đầu", checkable=False, parent=self)
        self.btn_home.clicked.connect(self.home_requested.emit)
        layout.addWidget(self.btn_home)

        self.lbl_section = QLabel("KHÔNG GIAN LÀM VIỆC", self)
        self.lbl_section.setObjectName("sidebarSection")
        layout.addSpacing(T.SPACING_SM)
        layout.addWidget(self.lbl_section)

        for idx, (icon_name, label, tooltip) in enumerate(self.PAGES):
            btn = _NavButton(icon_name, label, tooltip, checkable=True, parent=self)
            if idx in self.DISABLED_PAGES:
                # Trạm âm thanh & Dựng phim: ẩn hoàn toàn khỏi UI (vẫn giữ chỉ số trang để không lệch API)
                btn.setEnabled(False)
                btn.setVisible(False)
                btn.setToolTip(self.DISABLED_PAGES[idx])
            elif idx in self.UTILITY_PAGES:
                # Lịch sử xuất: chỉ có nút riêng ở chân thanh bên, không lặp lại trong nhóm trang
                btn.setVisible(False)
                btn.setToolTip(tooltip)
            else:
                btn.clicked.connect(lambda _=False, i=idx: self.page_toggle_requested.emit(i))
            layout.addWidget(btn)
            self._buttons.append(btn)

        layout.addStretch(1)

        # Nút Lịch sử xuất chiếm đúng vị trí cũ của nút đổi giao diện sáng/tối (đổi theme nay nằm trong Cài đặt)
        self.btn_history = _NavButton("history", "Lịch sử xuất", "Lịch sử xuất của dự án",
                                      checkable=False, parent=self)
        self.btn_history.clicked.connect(lambda: self.page_toggle_requested.emit(self.HISTORY_PAGE))
        layout.addWidget(self.btn_history)

        self.btn_settings = _NavButton("settings", "Cài đặt", "Cài đặt hệ thống & phím tắt", checkable=False, parent=self)
        self.btn_settings.clicked.connect(self.settings_clicked.emit)
        layout.addWidget(self.btn_settings)

        self.btn_collapse = _NavButton("panel_left_close", "Thu gọn", "Thu gọn / mở rộng thanh bên", checkable=False, parent=self)
        self.btn_collapse.setObjectName("sidebarCollapse")
        self.btn_collapse.clicked.connect(lambda: self.set_collapsed(not self._collapsed))
        layout.addWidget(self.btn_collapse)

        # Thu gọn chỉ ẩn chữ, vẫn giữ chỗ: nếu không các nút bên dưới nhảy lên, mắt mất điểm neo khi bật/tắt.
        # Ignored ngang để chữ dài không đòi rộng hơn sidebar thu gọn.
        for lbl in (self.lbl_brand, self.lbl_section):
            sp = lbl.sizePolicy()
            sp.setRetainSizeWhenHidden(True)
            sp.setHorizontalPolicy(QSizePolicy.Ignored)
            lbl.setSizePolicy(sp)

        self.set_collapsed(True)
        self.apply_shortcuts()
        theme.theme_changed.connect(self._refresh_icons)

    def apply_shortcuts(self, shortcuts: dict[str, str] | None = None):
        from src.core.system_settings import SystemSettingsManager, DEFAULT_SHORTCUTS
        sc = shortcuts if shortcuts is not None else SystemSettingsManager().settings.shortcuts

        def key_of(k: str) -> str:
            return sc.get(k) or DEFAULT_SHORTCUTS[k]

        self.btn_home.setToolTip(f"Màn hình bắt đầu ({key_of('go_home')})")
        self.btn_settings.setToolTip(f"Cài đặt hệ thống & phím tắt ({key_of('open_settings')})")
        self.btn_history.setToolTip("Lịch sử xuất của dự án (thư mục exports)")
        tips = (
            f"Media Pool & Cấu hình AI ({key_of('page_media')} / Ctrl+Alt+1)",
            f"Biên tập kịch bản ({key_of('page_script')} / Ctrl+Alt+2)",
            self.DISABLED_PAGES.get(2, f"Trạm âm thanh ({key_of('page_audio')} / Ctrl+Alt+3)"),
            self.DISABLED_PAGES.get(3, f"Dựng phim tự động ({key_of('page_autoedit')})"),
        )
        for btn, tip in zip(self._buttons, tips):
            btn.setToolTip(tip)

    # --- API giữ tương thích StudioFootBar ---
    def is_button_checked(self, page_index: int) -> bool:
        return 0 <= page_index < len(self._buttons) and self._buttons[page_index].isChecked()

    def set_button_checked(self, page_index: int, is_active: bool):
        if 0 <= page_index < len(self._buttons):
            self._buttons[page_index].set_active(is_active)
        if page_index == self.HISTORY_PAGE:
            self.btn_history.set_active(is_active)

    def set_settings_active(self, active: bool):
        self.btn_settings.set_active(active)

    # --- Thu gọn ---
    def set_collapsed(self, collapsed: bool):
        self._collapsed = collapsed
        self.setFixedWidth(T.SIDEBAR_WIDTH_COLLAPSED if collapsed else T.SIDEBAR_WIDTH)
        self.lbl_brand.setVisible(not collapsed)
        self.lbl_section.setVisible(not collapsed)
        for btn in self._all_buttons():
            btn.set_collapsed(collapsed)
        self.btn_collapse.icon_name = "panel_left_open" if collapsed else "panel_left_close"
        self.btn_collapse.refresh_icon()

    def _sync_theme_button(self):
        """Giữ cho tương thích cũ: nút đổi theme đã chuyển vào Cài đặt > Giao diện."""
        return

    def _all_buttons(self):
        return [self.btn_home, *self._buttons, self.btn_history, self.btn_settings, self.btn_collapse]

    def _refresh_icons(self):
        for btn in self._all_buttons():
            btn.refresh_icon()
