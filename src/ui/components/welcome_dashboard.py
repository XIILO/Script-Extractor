# -*- coding: utf-8 -*-
import os
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QFrame, QSizePolicy,
    QScrollArea, QLineEdit, QMenu, QToolButton
)
from PySide6.QtCore import Qt, Signal, QSize, QEvent
from src.ui import design_tokens as T
from src.ui.icons import get_icon
from src.ui.theme_manager import theme
from src.core.utils import open_directory
from src.engines.base_engine import BaseCTranslate2Engine
from src.services.project_service import projects_root


class _ProjectRowCard(QFrame):
    """Thẻ 1 dự án gần đây: bấm để mở, chuột phải hoặc nút hành động để đổi tên / mở thư mục / xóa."""
    open_requested = Signal(str)
    rename_requested = Signal(str)
    open_folder_requested = Signal(str)
    delete_requested = Signal(str)
    forget_requested = Signal(str)

    def __init__(self, item: dict, is_active: bool = False, parent=None):
        super().__init__(parent)
        self.path = item["path"]
        self.setObjectName("dashboardProjectRow")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(64)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 10, 12, 10)
        lay.setSpacing(12)

        self.icon_tile = QLabel(self)
        self.icon_tile.setObjectName("dashboardIconTile")
        self.icon_tile.setFixedSize(38, 38)
        self.icon_tile.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.icon_tile)

        info_lay = QVBoxLayout()
        info_lay.setContentsMargins(0, 0, 0, 0)
        info_lay.setSpacing(3)

        title_row = QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.setSpacing(8)
        lbl_name = QLabel(item["name"], self)
        lbl_name.setObjectName("dashboardRowTitle")
        title_row.addWidget(lbl_name)
        if is_active:
            lbl_badge = QLabel("Đang mở", self)
            lbl_badge.setObjectName("dashboardActiveBadge")
            title_row.addWidget(lbl_badge)
        title_row.addStretch(1)
        info_lay.addLayout(title_row)

        parent_dir = os.path.dirname(self.path)
        lbl_meta = QLabel(f"{parent_dir}  ·  {item['modified']}", self)
        lbl_meta.setObjectName("dashboardRowMeta")
        lbl_meta.setToolTip(self.path)
        info_lay.addWidget(lbl_meta)
        lay.addLayout(info_lay, 1)

        self.btn_rename = QToolButton(self)
        self.btn_rename.setObjectName("dashboardRowAction")
        self.btn_rename.setFixedSize(28, 28)
        self.btn_rename.setCursor(Qt.PointingHandCursor)
        self.btn_rename.setToolTip("Đổi tên dự án")
        self.btn_rename.clicked.connect(lambda: self.rename_requested.emit(self.path))
        lay.addWidget(self.btn_rename)

        self.btn_folder = QToolButton(self)
        self.btn_folder.setObjectName("dashboardRowAction")
        self.btn_folder.setFixedSize(28, 28)
        self.btn_folder.setCursor(Qt.PointingHandCursor)
        self.btn_folder.setToolTip("Mở thư mục chứa")
        self.btn_folder.clicked.connect(lambda: self.open_folder_requested.emit(self.path))
        lay.addWidget(self.btn_folder)

        self.btn_delete = QToolButton(self)
        self.btn_delete.setObjectName("dashboardRowDangerAction")
        self.btn_delete.setFixedSize(28, 28)
        self.btn_delete.setCursor(Qt.PointingHandCursor)
        self.btn_delete.setToolTip("Xóa dự án khỏi ổ đĩa")
        self.btn_delete.clicked.connect(lambda: self.delete_requested.emit(self.path))
        lay.addWidget(self.btn_delete)

        self.btn_forget = QToolButton(self)
        self.btn_forget.setObjectName("dashboardRowAction")
        self.btn_forget.setFixedSize(28, 28)
        self.btn_forget.setCursor(Qt.PointingHandCursor)
        self.btn_forget.setToolTip("Xoá khỏi danh sách gần đây")
        self.btn_forget.clicked.connect(lambda: self.forget_requested.emit(self.path))
        lay.addWidget(self.btn_forget)

        self.refresh_icons()

    def refresh_icons(self):
        self.icon_tile.setPixmap(get_icon("layout", "primary", 18).pixmap(18, 18))
        self.btn_rename.setIcon(get_icon("edit", "text_secondary", 14))
        self.btn_folder.setIcon(get_icon("folder_open", "text_secondary", 14))
        self.btn_delete.setIcon(get_icon("trash", "danger", 14))
        self.btn_forget.setIcon(get_icon("close", "text_muted", 14))

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.rect().contains(event.pos()):
            child = self.childAt(event.pos())
            if child in (self.btn_rename, self.btn_folder, self.btn_delete, self.btn_forget):
                super().mouseReleaseEvent(event)
                return
            self.open_requested.emit(self.path)
            return
        super().mouseReleaseEvent(event)

    def contextMenuEvent(self, event):
        menu = QMenu(self)
        menu.addAction(get_icon("folder_open", "text_secondary"), "Mở dự án", lambda: self.open_requested.emit(self.path))
        menu.addAction(get_icon("edit", "text_secondary"), "Đổi tên dự án…", lambda: self.rename_requested.emit(self.path))
        menu.addAction(get_icon("folder", "text_secondary"), "Mở thư mục chứa", lambda: self.open_folder_requested.emit(self.path))
        menu.addSeparator()
        menu.addAction(get_icon("close", "text_secondary"), "Xoá khỏi danh sách", lambda: self.forget_requested.emit(self.path))
        menu.addAction(get_icon("trash", "danger"), "Xóa dự án…", lambda: self.delete_requested.emit(self.path))
        menu.exec(event.globalPos())


class _NewProjectInlineCard(QFrame):
    """
    Thẻ tạo dự án mới dạng hàng ngang gọn gàng (68px), căn lề trái/phải và lưới icon 38x38
    khớp tuyệt đối 1:1 với các thẻ _ProjectRowCard bên dưới.
    Tương thích giao diện .present(form, on_accept=...) / .close_card() của InlineCard.
    """
    closed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("inlineCard")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._current_dialog = None
        self._on_accept = None
        self._icon_name = "folder_plus"

        outer = QVBoxLayout(self)
        # Căn thẳng tuyệt đối với self.cards_layout (lề trái 0, lề phải 4px khớp vùng cuộn thẻ dự án)
        outer.setContentsMargins(0, 0, 4, 4)
        outer.setSpacing(0)

        self.surface = QFrame(self)
        self.surface.setObjectName("dashboardNewProjectCard")
        self.surface.setFixedHeight(66)
        outer.addWidget(self.surface)

        row = QHBoxLayout(self.surface)
        row.setContentsMargins(14, 10, 12, 10)
        row.setSpacing(14)

        self.icon_tile = QLabel(self.surface)
        self.icon_tile.setObjectName("dashboardIconTile")
        self.icon_tile.setFixedSize(38, 38)
        self.icon_tile.setAlignment(Qt.AlignCenter)
        row.addWidget(self.icon_tile)

        info_col = QVBoxLayout()
        info_col.setContentsMargins(0, 0, 0, 0)
        info_col.setSpacing(2)
        self.lbl_title = QLabel("Dự án mới", self.surface)
        self.lbl_title.setObjectName("dashboardRowTitle")
        self.lbl_hint = QLabel("Lưu tại Documents/ScriptExtractorStudio", self.surface)
        self.lbl_hint.setObjectName("dashboardRowMeta")
        info_col.addWidget(self.lbl_title)
        info_col.addWidget(self.lbl_hint)
        row.addLayout(info_col)

        row.addSpacing(6)

        self.edit = QLineEdit(self.surface)
        self.edit.setObjectName("dashboardNewProjectInput")
        self.edit.setFixedHeight(32)
        self.edit.setMinimumWidth(220)
        self.edit.setMaximumWidth(320)
        self.edit.setPlaceholderText("Nhập tên dự án...")
        self.edit.returnPressed.connect(self._handle_confirm)
        self.edit.installEventFilter(self)
        row.addWidget(self.edit, 1)

        self.btn_confirm = QPushButton("Tạo dự án", self.surface)
        self.btn_confirm.setObjectName("primaryButton")
        self.btn_confirm.setCursor(Qt.PointingHandCursor)
        self.btn_confirm.setFixedHeight(30)
        self.btn_confirm.setMinimumWidth(92)
        self.btn_confirm.clicked.connect(self._handle_confirm)
        row.addWidget(self.btn_confirm)

        self.btn_cancel = QPushButton("Huỷ", self.surface)
        self.btn_cancel.setObjectName("dashboardSecondaryBtn")
        self.btn_cancel.setCursor(Qt.PointingHandCursor)
        self.btn_cancel.setFixedHeight(30)
        self.btn_cancel.setMinimumWidth(56)
        self.btn_cancel.clicked.connect(self.close_card)
        row.addWidget(self.btn_cancel)

        row.addStretch()

        self.btn_close = QToolButton(self.surface)
        self.btn_close.setObjectName("dashboardRowAction")
        self.btn_close.setCursor(Qt.PointingHandCursor)
        self.btn_close.setFixedSize(28, 28)
        self.btn_close.setIconSize(QSize(14, 14))
        self.btn_close.setToolTip("Đóng (Esc)")
        self.btn_close.clicked.connect(self.close_card)
        row.addWidget(self.btn_close)

        self._refresh_icons()
        theme.theme_changed.connect(lambda _m: self._refresh_icons())
        self.hide()

    def _refresh_icons(self):
        self.icon_tile.setPixmap(get_icon(getattr(self, "_icon_name", "folder_plus"), "primary", 18).pixmap(18, 18))
        self.btn_close.setIcon(get_icon("close", "text_muted", 14))

    def eventFilter(self, obj, event):
        if obj is self.edit and event.type() == QEvent.KeyPress and event.key() == Qt.Key_Escape:
            self.close_card()
            return True
        return super().eventFilter(obj, event)

    def present(self, dialog: QWidget, on_accept=None, title: str | None = None,
                icon_name: str | None = None, hint: str | None = None, ok_text: str | None = None):
        self._current_dialog = dialog
        self._on_accept = on_accept
        win_title = (title or getattr(dialog, "windowTitle", lambda: "")() or "Dự án mới").strip()
        self.lbl_title.setText(win_title)
        self._icon_name = icon_name or "folder_plus"
        self.lbl_hint.setText(hint or "Lưu tại Documents/ScriptExtractorStudio")
        btn_ok = getattr(dialog, "btn_ok", None)
        btn_label = ok_text or (btn_ok.text() if isinstance(btn_ok, QPushButton) and btn_ok.text() else "Tạo dự án")
        self.btn_confirm.setText(btn_label)
        self._refresh_icons()
        default_text = ""
        if hasattr(dialog, "edit") and isinstance(dialog.edit, QLineEdit):
            default_text = dialog.edit.text()
        self.edit.setText(default_text)
        self.show()
        self.edit.setFocus()
        self.edit.selectAll()

    def _handle_confirm(self):
        val = self.edit.text().strip()
        if not val:
            self.edit.setFocus()
            return
        dlg = self._current_dialog
        cb = self._on_accept
        if dlg is None:
            return
        if hasattr(dlg, "edit") and isinstance(dlg.edit, QLineEdit):
            dlg.edit.setText(val)
        # Gọi tạo dự án TRƯỚC khi đóng thẻ: chuyển cảnh chụp màn hình lúc thẻ còn nguyên, rồi thẻ đóng cùng lúc
        # đổi sang workspace phía sau lớp phủ (đóng trước thì hàng thẻ biến mất, danh sách nhảy lên trước khi phủ).
        self._current_dialog = self._on_accept = None
        if cb is not None:
            cb(dlg)
        self._current_dialog = dlg
        fx = getattr(self.window(), "_fx", None)
        if fx is not None and hasattr(fx, "defer"):
            fx.defer(self.close_card)
        else:
            self.close_card()

    def close_card(self):
        if self._current_dialog is not None:
            dlg = self._current_dialog
            self._current_dialog = None
            self._on_accept = None
            dlg.deleteLater()
        if self.isVisible():
            self.hide()
            self.closed.emit()


class WelcomeDashboard(QWidget):
    """
    Trang chủ bố cục Studio 2 cột full-bleed:
    - Trái: thanh điều hướng thương hiệu, trạng thái phần cứng, hành động dự án và tiện ích hệ thống.
    - Phải: danh sách dự án gần đây dạng thẻ kèm thanh tìm kiếm và trạng thái rỗng.
    """
    new_project_requested = Signal()
    open_project_requested = Signal()
    open_recent_requested = Signal(str)
    rename_project_requested = Signal(str)
    delete_project_requested = Signal(str)
    forget_recent_requested = Signal(str)
    resume_workspace_requested = Signal()
    settings_requested = Signal()
    theme_toggle_requested = Signal()

    RAIL_WIDTH = 280

    def __init__(self, parent=None):
        super().__init__(parent)
        self._recent_items: list[dict] = []
        self._row_cards: list[_ProjectRowCard] = []
        self._active_project_path: str | None = None
        self._has_active_content = False
        self._build_ui()
        theme.theme_changed.connect(self._on_theme_changed)

    def _build_ui(self):
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ---- Cột trái: Rail điều hướng & hành động dự án
        rail = QFrame(self)
        rail.setObjectName("dashboardRail")
        rail.setAttribute(Qt.WA_StyledBackground, True)
        rail.setFixedWidth(self.RAIL_WIDTH)
        r_lay = QVBoxLayout(rail)
        r_lay.setContentsMargins(T.SPACING_LG, T.SPACING_LG, T.SPACING_LG, T.SPACING_MD)
        r_lay.setSpacing(T.SPACING_SM)

        brand_row = QHBoxLayout()
        brand_row.setContentsMargins(0, 0, 0, 0)
        brand_row.setSpacing(12)
        self.brand_icon = QLabel(rail)
        self.brand_icon.setObjectName("dashboardBrandIcon")
        self.brand_icon.setFixedSize(36, 36)
        self.brand_icon.setAlignment(Qt.AlignCenter)
        brand_row.addWidget(self.brand_icon)

        brand_text = QVBoxLayout()
        brand_text.setContentsMargins(0, 0, 0, 0)
        brand_text.setSpacing(2)
        title = QLabel("Script Extractor", rail)
        title.setObjectName("dashboardTitle")
        subtitle = QLabel("Phụ đề AI · Kịch bản · Dựng phim", rail)
        subtitle.setObjectName("dashboardSubtitle")
        subtitle.setWordWrap(True)
        brand_text.addWidget(title)
        brand_text.addWidget(subtitle)
        brand_row.addLayout(brand_text, 1)
        r_lay.addLayout(brand_row)

        r_lay.addSpacing(T.SPACING_XS)
        cuda_ready = BaseCTranslate2Engine.is_cuda_available()
        self.lbl_telemetry = QLabel("GPU NVIDIA CUDA" if cuda_ready else "Chế độ CPU", rail)
        self.lbl_telemetry.setObjectName("dashboardTelemetryOk" if cuda_ready else "dashboardTelemetryWarn")
        r_lay.addWidget(self.lbl_telemetry, alignment=Qt.AlignLeft)

        r_lay.addSpacing(T.SPACING_MD)

        self.btn_new = QPushButton("  Dự án mới", rail)
        self.btn_new.setObjectName("primaryButton")
        self.btn_new.setCursor(Qt.PointingHandCursor)
        self.btn_new.setFixedHeight(38)
        self.btn_new.setIconSize(QSize(16, 16))
        self.btn_new.clicked.connect(self.new_project_requested.emit)
        r_lay.addWidget(self.btn_new)

        self.btn_open = QPushButton("  Mở dự án…", rail)
        self.btn_open.setObjectName("dashboardSecondaryBtn")
        self.btn_open.setCursor(Qt.PointingHandCursor)
        self.btn_open.setFixedHeight(36)
        self.btn_open.setIconSize(QSize(16, 16))
        self.btn_open.clicked.connect(self.open_project_requested.emit)
        r_lay.addWidget(self.btn_open)

        self.btn_resume = QPushButton("  Tiếp tục dự án hiện tại", rail)
        self.btn_resume.setObjectName("dashboardResumeBtn")
        self.btn_resume.setCursor(Qt.PointingHandCursor)
        self.btn_resume.setFixedHeight(36)
        self.btn_resume.setIconSize(QSize(16, 16))
        self.btn_resume.clicked.connect(self.resume_workspace_requested.emit)
        self.btn_resume.hide()
        r_lay.addWidget(self.btn_resume)

        r_lay.addStretch(1)

        root_dir = projects_root()
        self.btn_root_dir = QToolButton(rail)
        self.btn_root_dir.setObjectName("dashboardUtilityBtn")
        self.btn_root_dir.setText("  Thư mục dự án")
        self.btn_root_dir.setToolTip(root_dir)
        self.btn_root_dir.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.btn_root_dir.setIconSize(QSize(16, 16))
        self.btn_root_dir.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.btn_root_dir.setCursor(Qt.PointingHandCursor)
        self.btn_root_dir.clicked.connect(lambda: os.makedirs(root_dir, exist_ok=True) or open_directory(root_dir))
        r_lay.addWidget(self.btn_root_dir)

        self.btn_theme = QToolButton(rail)
        self.btn_theme.setObjectName("dashboardUtilityBtn")
        self.btn_theme.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.btn_theme.setIconSize(QSize(16, 16))
        self.btn_theme.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.btn_theme.setCursor(Qt.PointingHandCursor)
        self.btn_theme.clicked.connect(self.theme_toggle_requested.emit)
        r_lay.addWidget(self.btn_theme)

        self.btn_settings = QToolButton(rail)
        self.btn_settings.setObjectName("dashboardUtilityBtn")
        self.btn_settings.setText("  Cài đặt")
        self.btn_settings.setToolTip("Cài đặt hệ thống & phím tắt")
        self.btn_settings.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.btn_settings.setIconSize(QSize(16, 16))
        self.btn_settings.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.btn_settings.setCursor(Qt.PointingHandCursor)
        self.btn_settings.clicked.connect(self.settings_requested.emit)
        r_lay.addWidget(self.btn_settings)

        root.addWidget(rail)

        # ---- Vùng chính bên phải: Dự án gần đây
        main = QWidget(self)
        main.setObjectName("dashboardMain")
        main.setAttribute(Qt.WA_StyledBackground, True)
        main.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        m_lay = QVBoxLayout(main)
        m_lay.setContentsMargins(32, 28, 32, 24)
        m_lay.setSpacing(16)

        header_row = QHBoxLayout()
        header_row.setContentsMargins(0, 0, 0, 0)
        header_row.setSpacing(10)
        heading = QLabel("Dự án gần đây", main)
        heading.setObjectName("dashboardSectionTitle")
        header_row.addWidget(heading)

        self.lbl_count = QLabel("0", main)
        self.lbl_count.setObjectName("dashboardCountBadge")
        header_row.addWidget(self.lbl_count)
        header_row.addStretch(1)

        self.txt_search = QLineEdit(main)
        self.txt_search.setObjectName("dashboardSearch")
        self.txt_search.setPlaceholderText("Tìm dự án...")
        self.txt_search.setClearButtonEnabled(True)
        self.txt_search.setFixedWidth(240)
        self.txt_search.textChanged.connect(lambda _t: self._rebuild_cards())
        header_row.addWidget(self.txt_search)
        m_lay.addLayout(header_row)

        self.inline_card = _NewProjectInlineCard(main)  # Đặt tên dự án mới ngay tại đây (không popup)
        m_lay.addWidget(self.inline_card)

        self.scroll = QScrollArea(main)
        self.scroll.setObjectName("dashboardScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.cards_host = QWidget(self.scroll)
        self.cards_host.setObjectName("dashboardCardsHost")
        self.cards_layout = QVBoxLayout(self.cards_host)
        self.cards_layout.setContentsMargins(0, 0, 4, 0)
        self.cards_layout.setSpacing(8)
        self.cards_layout.addStretch(1)
        self.scroll.setWidget(self.cards_host)
        m_lay.addWidget(self.scroll, 1)

        self.empty_box = QFrame(main)
        self.empty_box.setObjectName("dashboardEmpty")
        self.empty_box.setAttribute(Qt.WA_StyledBackground, True)
        e_lay = QVBoxLayout(self.empty_box)
        e_lay.setContentsMargins(24, 32, 24, 32)
        e_lay.setSpacing(10)
        e_lay.setAlignment(Qt.AlignCenter)

        self.empty_icon = QLabel(self.empty_box)
        self.empty_icon.setObjectName("dashboardEmptyIcon")
        self.empty_icon.setFixedSize(48, 48)
        self.empty_icon.setAlignment(Qt.AlignCenter)
        e_lay.addWidget(self.empty_icon, alignment=Qt.AlignCenter)

        self.lbl_empty_title = QLabel("Chưa có dự án nào", self.empty_box)
        self.lbl_empty_title.setObjectName("dashboardCardTitle")
        self.lbl_empty_title.setAlignment(Qt.AlignCenter)
        e_lay.addWidget(self.lbl_empty_title)

        self.lbl_empty_desc = QLabel("Tạo một dự án mới để bắt đầu trích xuất phụ đề và dựng phim.", self.empty_box)
        self.lbl_empty_desc.setObjectName("dashboardCardDesc")
        self.lbl_empty_desc.setWordWrap(True)
        self.lbl_empty_desc.setAlignment(Qt.AlignCenter)
        e_lay.addWidget(self.lbl_empty_desc)

        self.btn_empty_new = QPushButton("Tạo dự án mới", self.empty_box)
        self.btn_empty_new.setObjectName("primaryButton")
        self.btn_empty_new.setCursor(Qt.PointingHandCursor)
        self.btn_empty_new.setFixedHeight(34)
        self.btn_empty_new.clicked.connect(self.new_project_requested.emit)
        e_lay.addSpacing(4)
        e_lay.addWidget(self.btn_empty_new, alignment=Qt.AlignCenter)
        m_lay.addWidget(self.empty_box, 1)

        root.addWidget(main, 1)
        self._refresh_icons()

    def set_active_project(self, path: str | None, has_content: bool = False):
        self._active_project_path = path
        self._has_active_content = has_content
        self.btn_resume.setVisible(bool(path or has_content))
        self._rebuild_cards()

    def set_recent_projects(self, items: list[dict]):
        """items: [{'path', 'name', 'modified'}] mới nhất trước (project_service.recent_projects)."""
        self._recent_items = list(items)
        self._rebuild_cards()

    def _rebuild_cards(self):
        for card in self._row_cards:
            self.cards_layout.removeWidget(card)
            card.deleteLater()
        self._row_cards.clear()

        query = self.txt_search.text().strip().lower()
        filtered = [
            it for it in self._recent_items
            if not query or query in it["name"].lower() or query in it["path"].lower()
        ]
        self.lbl_count.setText(str(len(filtered)))

        active_key = os.path.normcase(os.path.abspath(self._active_project_path)) if self._active_project_path else None
        for it in filtered:
            is_active = bool(active_key and os.path.normcase(os.path.abspath(it["path"])) == active_key)
            card = _ProjectRowCard(it, is_active=is_active, parent=self.cards_host)
            card.open_requested.connect(self.open_recent_requested.emit)
            card.rename_requested.connect(self.rename_project_requested.emit)
            card.open_folder_requested.connect(lambda p: open_directory(p))
            card.delete_requested.connect(self.delete_project_requested.emit)
            card.forget_requested.connect(self.forget_recent_requested.emit)
            self.cards_layout.insertWidget(self.cards_layout.count() - 1, card)
            self._row_cards.append(card)

        has_cards = bool(filtered)
        self.scroll.setVisible(has_cards)
        self.empty_box.setVisible(not has_cards)
        if not has_cards:
            if query and self._recent_items:
                self.lbl_empty_title.setText("Không tìm thấy dự án phù hợp")
                self.lbl_empty_desc.setText("Thử từ khoá khác hoặc xoá bộ lọc tìm kiếm.")
                self.btn_empty_new.setVisible(False)
            else:
                self.lbl_empty_title.setText("Chưa có dự án nào")
                self.lbl_empty_desc.setText("Tạo một dự án mới để bắt đầu trích xuất phụ đề và dựng phim.")
                self.btn_empty_new.setVisible(True)

    def _refresh_icons(self):
        dark = theme.mode == "dark"
        self.brand_icon.setPixmap(get_icon("waveform", "primary", 20).pixmap(20, 20))
        self.btn_new.setIcon(get_icon("file_plus", "on_primary", 16))
        self.btn_open.setIcon(get_icon("folder_open", "text_secondary", 16))
        self.btn_resume.setIcon(get_icon("arrow_right_circle", "primary", 16))
        self.btn_root_dir.setIcon(get_icon("folder", "text_secondary", 16))
        self.btn_theme.icon_name = "sun" if dark else "moon"
        self.btn_theme.setText("  Giao diện sáng" if dark else "  Giao diện tối")
        self.btn_theme.setIcon(get_icon(self.btn_theme.icon_name, "text_secondary", 16))
        self.btn_settings.setIcon(get_icon("settings", "text_secondary", 16))
        self.empty_icon.setPixmap(get_icon("folder_open", "text_muted", 22).pixmap(22, 22))
        for card in self._row_cards:
            card.refresh_icons()

    def _on_theme_changed(self, _mode: str):
        self._refresh_icons()
