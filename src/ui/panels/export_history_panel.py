# -*- coding: utf-8 -*-
"""Panel "Lịch sử xuất" — một trang trong side_stack (giống Media/Kịch bản), không phải hộp thoại rời.

Dữ liệu lấy từ ``src.services.export_service`` (chỉ mục ``<dự án>/exports/export_history.json`` + đối chiếu
tệp thật trên đĩa). Mỗi dòng là một bản xuất: tên tệp, thời điểm; icon theo loại (video/âm thanh/phụ đề);
bản mà tệp đã bị xoá được đánh dấu "(thiếu tệp)" và không mở được.
"""
from __future__ import annotations

import os
import time
import weakref

from PySide6.QtCore import QSize, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView, QFrame, QHBoxLayout, QHeaderView, QLabel, QPushButton,
    QSizePolicy, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from src.core.utils import open_directory
from src.services import export_service as X
from src.ui import design_tokens as T
from src.ui.components.tool_group import ToolGroup
from src.ui.icons import get_icon
from src.ui.theme_manager import theme

_KIND_ICON = {X.KIND_VIDEO: "video", X.KIND_AUDIO: "music", X.KIND_SUBTITLE: "file_text"}


class ExportHistoryPanel(QWidget):
    """Bảng lịch sử xuất của dự án đang mở, hiển thị trực tiếp trong panel bên."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._project_path: str | None = None
        self._entries: list[dict] = []
        self._build_ui()
        self._connect_theme()
        self.reload()

    # ------------------------------------------------------------------ giao diện
    def _tool_button(self, icon_name: str, tooltip: str, slot) -> QPushButton:
        """Nút icon 32px trong toolbar — cùng khuôn với cụm công cụ của tab Media."""
        btn = QPushButton(self.toolbar_frame)
        btn.setObjectName("actionBtn")
        btn.setFixedSize(32, 32)
        btn.setToolTip(tooltip)
        btn.setCursor(Qt.PointingHandCursor)
        btn.setProperty("iconName", icon_name)
        btn.clicked.connect(slot)
        return btn

    def _build_ui(self):
        # Tràn viền như tab Media: không lề ngoài, toolbar sát trên, bảng dữ liệu ngay dưới
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # 1. Toolbar công cụ (cùng class studio-toolbar, cao 42px như Media Pool)
        self.toolbar_frame = QFrame(self)
        self.toolbar_frame.setProperty("class", "studio-toolbar")
        self.toolbar_frame.setFixedHeight(42)
        bar = QHBoxLayout(self.toolbar_frame)
        bar.setContentsMargins(16, 0, 16, 0)
        bar.setSpacing(8)

        self.btn_open_root = self._tool_button(
            "folder_open", "Mở thư mục xuất của dự án", self._open_exports_root)
        self.btn_refresh = self._tool_button(
            "refresh", "Quét lại thư mục xuất", self.reload)
        bar.addWidget(ToolGroup(self.btn_open_root, self.btn_refresh, parent=self.toolbar_frame))

        # Tổng kết 1 dòng nằm giữa toolbar (thay khối chữ 2 dòng chiếm chỗ trước đây)
        self.lbl_summary = QLabel("Chưa có bản xuất nào", self.toolbar_frame)
        self.lbl_summary.setObjectName("panelToolbarHint")
        self.lbl_summary.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        bar.addWidget(self.lbl_summary, 1)

        self.btn_open_file = self._tool_button(
            "play", "Mở tệp đã chọn (Enter)", self._open_selected_file)
        self.btn_reveal = self._tool_button(
            "folder", "Hiện trong thư mục", self._reveal_selected)
        # Hai nút sát mép phải đứng riêng (như nút Xoá của tab Media), không gom khối để nhường chỗ cho dòng tổng kết
        bar.addWidget(self.btn_open_file)
        bar.addWidget(self.btn_reveal)
        root.addWidget(self.toolbar_frame)

        # 2. Bảng dữ liệu tràn viền, cùng chuẩn lưới với #mediaPoolTree
        self.tree = QTreeWidget(self)
        self.tree.setObjectName("exportHistoryTree")
        self.tree.setColumnCount(3)
        self.tree.setHeaderLabels(["TỆP", "DUNG LƯỢNG", "XUẤT LÚC"])
        self.tree.setRootIsDecorated(False)
        self.tree.setUniformRowHeights(True)
        self.tree.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tree.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tree.setIconSize(QSize(16, 16))
        self.tree.setWordWrap(False)
        self.tree.setFrameShape(QFrame.NoFrame)
        # Cùng mốc với #mediaPoolTree (token T.TABLE_ROW_INDENT): nội dung dòng 12px = mốc chữ header
        self.tree.setIndentation(T.TABLE_ROW_INDENT)
        header = self.tree.header()
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        header.setStretchLastSection(False)
        # Cột số: header canh phải cùng trục với giá trị bên dưới
        self.tree.headerItem().setTextAlignment(1, Qt.AlignRight | Qt.AlignVCenter)
        self.tree.headerItem().setTextAlignment(2, Qt.AlignRight | Qt.AlignVCenter)
        self.tree.itemDoubleClicked.connect(self._on_item_activated)
        self.tree.itemSelectionChanged.connect(self._sync_buttons)
        root.addWidget(self.tree, 1)

        self.lbl_empty = QLabel(
            "Chưa có bản xuất nào.\nMọi tệp xuất (video, audio, phụ đề) sẽ nằm trong thư mục exports "
            "của dự án.", self)
        self.lbl_empty.setObjectName("dashboardCardDesc")
        self.lbl_empty.setAlignment(Qt.AlignCenter)
        self.lbl_empty.setWordWrap(True)
        root.addWidget(self.lbl_empty, 1)

        self._refresh_icons()

    def _connect_theme(self):
        self_ref = weakref.ref(self)

        def _on_theme(_mode: str = ""):
            obj = self_ref()
            if obj is not None:
                try:
                    obj._refresh_icons()
                except RuntimeError:
                    pass

        self._theme_slot = _on_theme
        theme.theme_changed.connect(self._theme_slot)
        self.destroyed.connect(self._on_destroyed)

    def _on_destroyed(self, *_args):
        """Widget bị huỷ: ngắt kết nối tín hiệu theme toàn cục để không rò rỉ slot."""
        self._disconnect_theme_slot(self._theme_slot)

    @staticmethod
    def _disconnect_theme_slot(slot):
        try:
            theme.theme_changed.disconnect(slot)
        except (RuntimeError, TypeError, SystemError):
            pass

    def _refresh_icons(self, _mode: str = ""):
        for btn in (self.btn_open_root, self.btn_refresh, self.btn_open_file, self.btn_reveal):
            name = btn.property("iconName") or ""
            if name:
                btn.setIcon(get_icon(name, "text_secondary", 16))
        for item, entry in self._iter_items():
            item.setIcon(0, self._kind_icon(entry))

    def _kind_icon(self, entry: dict):
        kind = X.normalize_kind(entry.get("kind"))
        role = "text_muted" if not entry.get("exists", True) else "primary"
        return get_icon(_KIND_ICON.get(kind, "file_text"), role, 16)

    # ------------------------------------------------------------------ dữ liệu
    def set_project(self, project_path: str | None):
        """Gắn dự án đang mở và nạp lại lịch sử (gọi mỗi lần panel được hiện)."""
        self._project_path = project_path
        self.reload()

    def reload(self):
        self._entries = X.load_history(self._project_path)
        self._fill()

    def _fill(self):
        self.tree.clear()
        for entry in self._entries:
            row = QTreeWidgetItem(self.tree)
            missing = not entry.get("exists", True)
            title = entry.get("name") or os.path.basename(entry.get("path") or "")
            row.setText(0, f"{title}   (thiếu tệp)" if missing else title)
            kind = X.normalize_kind(entry.get("kind"))
            detail = [X.KIND_LABELS.get(kind, kind), X.format_size(entry.get("size"))]
            if entry.get("mode"):
                detail.append(str(entry["mode"]))
            detail.append(entry.get("path") or "")
            row.setToolTip(0, "\n".join(detail))
            row.setText(1, X.format_size(entry.get("size")))
            row.setText(2, self._format_time(entry.get("exported_at")))
            row.setToolTip(1, entry.get("path") or "")
            row.setTextAlignment(1, Qt.AlignRight | Qt.AlignVCenter)
            row.setTextAlignment(2, Qt.AlignRight | Qt.AlignVCenter)
            row.setData(0, Qt.UserRole, entry)
        self._refresh_icons()

        stats = X.summary(self._entries)
        counts = stats["counts"]
        if stats["total"]:
            text = f"{stats['total']} bản xuất · {X.format_size(stats['size'])}"
            if stats["missing"]:
                text += f" · {stats['missing']} tệp đã mất"
            self.lbl_summary.setText(text)
            self.lbl_summary.setToolTip(
                f"Video {counts.get(X.KIND_VIDEO, 0)} · Âm thanh {counts.get(X.KIND_AUDIO, 0)}"
                f" · Phụ đề {counts.get(X.KIND_SUBTITLE, 0)}")
        else:
            self.lbl_summary.setText("Chưa có bản xuất nào" if self._project_path
                                     else "Dự án chưa được lưu")
            self.lbl_summary.setToolTip("")

        has_rows = bool(self._entries)
        self.tree.setVisible(has_rows)
        self.lbl_empty.setVisible(not has_rows)
        if self.tree.topLevelItemCount():
            self.tree.setCurrentItem(self.tree.topLevelItem(0))
        self._sync_buttons()

    @staticmethod
    def _format_time(ts) -> str:
        try:
            return time.strftime("%d/%m %H:%M", time.localtime(float(ts)))
        except (TypeError, ValueError, OSError):
            return ""

    def _iter_items(self):
        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            entry = item.data(0, Qt.UserRole)
            if isinstance(entry, dict):
                yield item, entry

    # ------------------------------------------------------------------ thao tác
    def _selected_entry(self) -> dict | None:
        item = self.tree.currentItem()
        entry = item.data(0, Qt.UserRole) if item is not None else None
        return entry if isinstance(entry, dict) else None

    def _sync_buttons(self):
        entry = self._selected_entry()
        self.btn_open_file.setEnabled(bool(entry and entry.get("exists", True)))
        self.btn_reveal.setEnabled(bool(entry))

    def _on_item_activated(self, _item, _col=0):
        self._open_selected_file()

    def _open_selected_file(self):
        entry = self._selected_entry()
        path = (entry or {}).get("path") or ""
        if path and os.path.isfile(path):
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def _reveal_selected(self):
        entry = self._selected_entry()
        if not entry:
            return
        path = entry.get("path") or ""
        folder = path if os.path.exists(path) else os.path.dirname(path)
        if folder:
            open_directory(folder)

    def _open_exports_root(self):
        """Mở thư mục xuất (chỉ đọc): chưa có exports thì mở luôn thư mục dự án, không tạo tệp/thư mục lạ."""
        root = X.project_exports_root(self._project_path)
        if root and os.path.isdir(root):
            open_directory(root)
            return
        project_dir = os.path.dirname(os.path.abspath(self._project_path)) if self._project_path else ""
        if project_dir and os.path.isdir(project_dir):
            open_directory(project_dir)
