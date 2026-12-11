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
    QAbstractItemView, QHBoxLayout, QHeaderView, QLabel, QPushButton,
    QToolButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from src.core.utils import open_directory
from src.services import export_service as X
from src.ui import design_tokens as T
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
    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(T.SPACING_MD, T.SPACING_SM + 4, T.SPACING_MD, T.SPACING_SM + 4)
        root.setSpacing(T.SPACING_SM)

        # Hàng công cụ: tổng kết + mở thư mục xuất + quét lại
        tools = QHBoxLayout()
        tools.setContentsMargins(0, 0, 0, 0)
        tools.setSpacing(T.SPACING_SM)

        self.lbl_summary = QLabel("Chưa có bản xuất nào", self)
        self.lbl_summary.setObjectName("dashboardCreateHint")
        self.lbl_summary.setWordWrap(True)
        tools.addWidget(self.lbl_summary, 1)

        self.btn_open_root = QToolButton(self)
        self.btn_open_root.setObjectName("dashboardUtilityBtn")
        self.btn_open_root.setFixedSize(T.CONTROL_HEIGHT + 4, T.CONTROL_HEIGHT + 4)
        self.btn_open_root.setIconSize(QSize(15, 15))
        self.btn_open_root.setCursor(Qt.PointingHandCursor)
        self.btn_open_root.setToolTip("Mở thư mục xuất của dự án")
        self.btn_open_root.clicked.connect(self._open_exports_root)
        tools.addWidget(self.btn_open_root)

        self.btn_refresh = QToolButton(self)
        self.btn_refresh.setObjectName("dashboardUtilityBtn")
        self.btn_refresh.setFixedSize(T.CONTROL_HEIGHT + 4, T.CONTROL_HEIGHT + 4)
        self.btn_refresh.setIconSize(QSize(15, 15))
        self.btn_refresh.setCursor(Qt.PointingHandCursor)
        self.btn_refresh.setToolTip("Quét lại thư mục xuất")
        self.btn_refresh.clicked.connect(self.reload)
        tools.addWidget(self.btn_refresh)
        root.addLayout(tools)

        self.tree = QTreeWidget(self)
        self.tree.setObjectName("exportHistoryTree")
        self.tree.setColumnCount(2)
        self.tree.setHeaderLabels(["Tệp", "Xuất lúc"])
        self.tree.setRootIsDecorated(False)
        self.tree.setUniformRowHeights(True)
        self.tree.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tree.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tree.setIconSize(QSize(16, 16))
        self.tree.setWordWrap(False)
        self.tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeToContents)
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

        actions = QHBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(T.SPACING_SM)

        self.btn_open_file = QPushButton("Mở tệp", self)
        self.btn_open_file.setObjectName("dashboardSecondaryBtn")
        self.btn_open_file.setCursor(Qt.PointingHandCursor)
        self.btn_open_file.setFixedHeight(T.CONTROL_HEIGHT + 4)
        self.btn_open_file.clicked.connect(self._open_selected_file)
        actions.addWidget(self.btn_open_file, 1)

        self.btn_reveal = QPushButton("Hiện trong thư mục", self)
        self.btn_reveal.setObjectName("dashboardSecondaryBtn")
        self.btn_reveal.setCursor(Qt.PointingHandCursor)
        self.btn_reveal.setFixedHeight(T.CONTROL_HEIGHT + 4)
        self.btn_reveal.clicked.connect(self._reveal_selected)
        actions.addWidget(self.btn_reveal, 1)
        root.addLayout(actions)

        self.lbl_folder = QLabel("", self)
        self.lbl_folder.setObjectName("dashboardCreateHint")
        self.lbl_folder.setWordWrap(True)
        self.lbl_folder.setTextInteractionFlags(Qt.TextSelectableByMouse)
        root.addWidget(self.lbl_folder)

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
        self.destroyed.connect(lambda *_: self._disconnect_theme_slot(self._theme_slot))

    @staticmethod
    def _disconnect_theme_slot(slot):
        try:
            theme.theme_changed.disconnect(slot)
        except (RuntimeError, TypeError, SystemError):
            pass

    def _refresh_icons(self, _mode: str = ""):
        self.btn_open_root.setIcon(get_icon("folder_open", "text_secondary", 15))
        self.btn_refresh.setIcon(get_icon("refresh", "text_secondary", 15))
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
            row.setText(1, self._format_time(entry.get("exported_at")))
            row.setToolTip(1, entry.get("path") or "")
            row.setData(0, Qt.UserRole, entry)
        self._refresh_icons()

        stats = X.summary(self._entries)
        counts = stats["counts"]
        if stats["total"]:
            lines = [f"{stats['total']} bản xuất  ·  {X.format_size(stats['size'])}",
                     f"Video {counts.get(X.KIND_VIDEO, 0)}  ·  Âm thanh {counts.get(X.KIND_AUDIO, 0)}"
                     f"  ·  Phụ đề {counts.get(X.KIND_SUBTITLE, 0)}"]
            if stats["missing"]:
                lines.append(f"{stats['missing']} tệp đã mất")
            self.lbl_summary.setText("\n".join(lines))
        else:
            self.lbl_summary.setText("Chưa có bản xuất nào" if self._project_path
                                     else "Dự án chưa được lưu")

        root = X.project_exports_root(self._project_path)
        self.lbl_folder.setText(f"Thư mục: {root}" if root else
                                "Lưu dự án (.sesproj) để mọi bản xuất nằm trong thư mục dự án.")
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
