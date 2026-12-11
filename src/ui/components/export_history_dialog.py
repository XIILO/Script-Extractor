# -*- coding: utf-8 -*-
"""Hộp thoại "Lịch sử xuất": xem trực quan mọi bản đã xuất của dự án đang mở.

Dữ liệu lấy từ ``src.services.export_service`` (chỉ mục ``<dự án>/exports/export_history.json`` + đối chiếu
tệp thật trên đĩa). Mỗi dòng là một bản xuất: tên tệp, loại (Video/Âm thanh/Phụ đề), thời điểm, dung lượng;
bản mà tệp đã bị xoá được đánh dấu "(thiếu tệp)". Mở tệp bằng nháy đúp hoặc nút "Mở tệp".
"""
from __future__ import annotations

import os
import time
import weakref

from PySide6.QtCore import QSize, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QHBoxLayout, QHeaderView, QLabel, QPushButton,
    QToolButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
)

from src.core.utils import open_directory
from src.services import export_service as X
from src.ui import design_tokens as T
from src.ui.icons import get_icon
from src.ui.theme_manager import theme

_KIND_ICON = {X.KIND_VIDEO: "video", X.KIND_AUDIO: "music", X.KIND_SUBTITLE: "file_text"}


class ExportHistoryDialog(QDialog):
    """Bảng lịch sử xuất của một dự án (hoặc của mọi tệp trong thư mục xuất khi dự án chưa lưu)."""

    export_revealed = Signal(str)

    def __init__(self, parent=None, project_path: str | None = None):
        super().__init__(parent)
        self._project_path = project_path
        self._entries: list[dict] = []
        self.setWindowTitle("Lịch sử xuất")
        self.setModal(True)
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowContextHelpButtonHint)
        self.resize(900, 580)
        self.setMinimumSize(660, 440)
        self._build_ui()
        self._connect_theme()
        self.reload()

    # ------------------------------------------------------------------ giao diện
    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(T.SPACING_LG, T.SPACING_LG, T.SPACING_LG, T.SPACING_MD)
        root.setSpacing(T.SPACING_MD)

        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(12)

        self.icon_box = QLabel(self)
        self.icon_box.setObjectName("dashboardIconTile")
        self.icon_box.setFixedSize(38, 38)
        self.icon_box.setAlignment(Qt.AlignCenter)
        head.addWidget(self.icon_box)

        titles = QVBoxLayout()
        titles.setContentsMargins(0, 0, 0, 0)
        titles.setSpacing(2)
        self.lbl_title = QLabel("Lịch sử xuất", self)
        self.lbl_title.setObjectName("dashboardRowTitle")
        titles.addWidget(self.lbl_title)
        self.lbl_sub = QLabel("", self)
        self.lbl_sub.setObjectName("dashboardRowMeta")
        self.lbl_sub.setWordWrap(False)
        titles.addWidget(self.lbl_sub)
        head.addLayout(titles, 1)

        self.btn_open_root = QPushButton("  Mở thư mục xuất", self)
        self.btn_open_root.setObjectName("dashboardSecondaryBtn")
        self.btn_open_root.setCursor(Qt.PointingHandCursor)
        self.btn_open_root.setFixedHeight(T.CONTROL_HEIGHT + 6)
        self.btn_open_root.setIconSize(QSize(14, 14))
        self.btn_open_root.clicked.connect(self._open_exports_root)
        head.addWidget(self.btn_open_root)

        self.btn_refresh = QToolButton(self)
        self.btn_refresh.setObjectName("dashboardUtilityBtn")
        self.btn_refresh.setFixedSize(T.CONTROL_HEIGHT + 6, T.CONTROL_HEIGHT + 6)
        self.btn_refresh.setIconSize(QSize(15, 15))
        self.btn_refresh.setCursor(Qt.PointingHandCursor)
        self.btn_refresh.setToolTip("Quét lại thư mục xuất")
        self.btn_refresh.clicked.connect(self.reload)
        head.addWidget(self.btn_refresh)
        root.addLayout(head)

        self.lbl_summary = QLabel("", self)
        self.lbl_summary.setObjectName("dashboardCreateHint")
        root.addWidget(self.lbl_summary)

        self.tree = QTreeWidget(self)
        self.tree.setObjectName("exportHistoryTree")
        self.tree.setColumnCount(4)
        self.tree.setHeaderLabels(["Tệp", "Loại", "Xuất lúc", "Dung lượng"])
        self.tree.setRootIsDecorated(False)
        self.tree.setUniformRowHeights(True)
        self.tree.setAlternatingRowColors(False)
        self.tree.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tree.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tree.setIconSize(QSize(16, 16))
        self.tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        for col in (1, 2, 3):
            self.tree.header().setSectionResizeMode(col, QHeaderView.ResizeToContents)
        self.tree.itemDoubleClicked.connect(self._on_item_activated)
        self.tree.itemSelectionChanged.connect(self._sync_buttons)
        root.addWidget(self.tree, 1)

        self.lbl_empty = QLabel(
            "Chưa có bản xuất nào.\nMọi tệp xuất (video, audio, phụ đề) sẽ nằm trong thư mục "
            "exports của dự án.", self)
        self.lbl_empty.setObjectName("dashboardCardDesc")
        self.lbl_empty.setAlignment(Qt.AlignCenter)
        self.lbl_empty.setWordWrap(True)
        self.lbl_empty.hide()
        root.addWidget(self.lbl_empty, 1)

        foot = QHBoxLayout()
        foot.setContentsMargins(0, 0, 0, 0)
        foot.setSpacing(T.SPACING_SM)
        self.lbl_folder = QLabel("", self)
        self.lbl_folder.setObjectName("dashboardCreateHint")
        self.lbl_folder.setTextInteractionFlags(Qt.TextSelectableByMouse)
        foot.addWidget(self.lbl_folder, 1)

        self.btn_open_file = QPushButton("Mở tệp", self)
        self.btn_open_file.setObjectName("dashboardSecondaryBtn")
        self.btn_open_file.setCursor(Qt.PointingHandCursor)
        self.btn_open_file.setFixedHeight(T.CONTROL_HEIGHT + 6)
        self.btn_open_file.clicked.connect(self._open_selected_file)
        foot.addWidget(self.btn_open_file)

        self.btn_reveal = QPushButton("Hiện trong thư mục", self)
        self.btn_reveal.setObjectName("dashboardSecondaryBtn")
        self.btn_reveal.setCursor(Qt.PointingHandCursor)
        self.btn_reveal.setFixedHeight(T.CONTROL_HEIGHT + 6)
        self.btn_reveal.clicked.connect(self._reveal_selected)
        foot.addWidget(self.btn_reveal)

        self.btn_close = QPushButton("Đóng", self)
        self.btn_close.setObjectName("primaryButton")
        self.btn_close.setCursor(Qt.PointingHandCursor)
        self.btn_close.setFixedHeight(T.CONTROL_HEIGHT + 6)
        self.btn_close.setMinimumWidth(96)
        self.btn_close.clicked.connect(self.accept)
        foot.addWidget(self.btn_close)
        root.addLayout(foot)

        self._refresh_icons()
        self._sync_buttons()

    def _connect_theme(self):
        # weakref + ngắt đúng slot khi huỷ (mẫu của script_export_dialog): không giữ hộp thoại sống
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
        self.icon_box.setPixmap(get_icon("history", "primary", 18).pixmap(18, 18))
        self.btn_open_root.setIcon(get_icon("folder_open", "text_secondary", 14))
        self.btn_refresh.setIcon(get_icon("refresh", "text_secondary", 15))
        for item, entry in self._iter_items():
            item.setIcon(0, get_icon(_KIND_ICON.get(X.normalize_kind(entry.get("kind")), "file_text"),
                                     "text_muted" if not entry.get("exists", True) else "primary", 16))

    # ------------------------------------------------------------------ dữ liệu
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
            row.setToolTip(0, entry.get("path") or "")
            kind = X.normalize_kind(entry.get("kind"))
            row.setText(1, X.KIND_LABELS.get(kind, kind))
            row.setText(2, self._format_time(entry.get("exported_at")))
            row.setText(3, X.format_size(entry.get("size")))
            mode = entry.get("mode") or ""
            if mode:
                row.setToolTip(1, mode)
            row.setData(0, Qt.UserRole, entry)
        self._refresh_icons()
        stats = X.summary(self._entries)
        counts = stats["counts"]
        self.lbl_summary.setText(
            f"{stats['total']} bản xuất  ·  Video {counts.get(X.KIND_VIDEO, 0)}"
            f"  ·  Âm thanh {counts.get(X.KIND_AUDIO, 0)}"
            f"  ·  Phụ đề {counts.get(X.KIND_SUBTITLE, 0)}"
            f"  ·  Tổng {X.format_size(stats['size'])}"
            + (f"  ·  {stats['missing']} tệp đã mất" if stats["missing"] else "")
        )
        root = X.project_exports_root(self._project_path)
        self.lbl_folder.setText(f"Thư mục xuất: {root}" if root else
                                "Dự án chưa được lưu — chưa có thư mục xuất riêng.")
        has_rows = bool(self._entries)
        self.tree.setVisible(has_rows)
        self.lbl_empty.setVisible(not has_rows)
        self.lbl_sub.setText(self._subtitle_text())
        if self.tree.topLevelItemCount():
            self.tree.setCurrentItem(self.tree.topLevelItem(0))
        self._sync_buttons()

    def _subtitle_text(self) -> str:
        name = ""
        if self._project_path:
            name = os.path.splitext(os.path.basename(self._project_path))[0]
        return f"Dự án: {name}" if name else "Chưa mở dự án nào"

    @staticmethod
    def _format_time(ts) -> str:
        try:
            return time.strftime("%d/%m/%Y %H:%M", time.localtime(float(ts)))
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
        can_open = bool(entry and entry.get("exists", True))
        self.btn_open_file.setEnabled(can_open)
        self.btn_reveal.setEnabled(bool(entry))

    def _on_item_activated(self, _item, _col=0):
        self._open_selected_file()

    def _open_selected_file(self):
        entry = self._selected_entry()
        if not entry:
            return
        path = entry.get("path") or ""
        if path and os.path.isfile(path):
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))
            self.export_revealed.emit(path)

    def _reveal_selected(self):
        entry = self._selected_entry()
        if not entry:
            return
        path = entry.get("path") or ""
        folder = path if os.path.exists(path) else os.path.dirname(path)
        if folder and open_directory(folder):
            self.export_revealed.emit(folder)

    def _open_exports_root(self):
        root = X.project_exports_root(self._project_path)
        if root and os.path.isdir(root) and open_directory(root):
            self.export_revealed.emit(root)
