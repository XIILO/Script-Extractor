# -*- coding: utf-8 -*-
import os
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QLabel,
    QTreeWidget, QTreeWidgetItem, QHeaderView, QAbstractItemView, QFileDialog
)
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QPainter
from src.ui.icons import get_icon
from src.services.asset_service import AssetService

SUPPORTED_EXTS = ('.mp4', '.mkv', '.mov', '.avi', '.webm', '.mp3', '.wav', '.m4a', '.flac', '.aac', '.ogg')


class StudioWorkingQueue(QWidget):
    """
    Component Hàng Chờ Phiên Làm Việc Tinh Gọn (Task Working Queue):
    - Chỉ giữ các nút thiết yếu có ICON chuẩn Studio 28x28 (Thêm ngoài, Xóa, Đảo chọn).
    - Kiểm tra chính xác trạng thái kịch bản qua AssetService.has_valid_subtitles().
    - Hỗ trợ Kéo thả (Drag & Drop) đảo thứ tự ưu tiên thực thi tự do.
    """
    file_selected = Signal(str)
    item_double_clicked = Signal(str, object)
    order_changed = Signal()
    selection_changed = Signal()
    external_file_imported = Signal(list)

    def __init__(self, queue_manager=None, parent=None):
        super().__init__(parent)
        self.queue_manager = queue_manager
        self.setAcceptDrops(True)
        self._build_ui()

    def _build_ui(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)

        # Toolbar Tinh Gọn 100% Icon Đơn Sắc (Không có nút text thừa)
        tb = QHBoxLayout()
        tb.setContentsMargins(0, 0, 0, 0)
        tb.setSpacing(4)

        self.btn_add_ext = QPushButton()
        self.btn_add_ext.setIcon(get_icon("file_plus", "#48484a", 14))
        self.btn_add_ext.setFixedSize(28, 28)
        self.btn_add_ext.setToolTip("Nạp thêm tệp từ máy tính (Tự động cập nhật vào Media Pool)")
        self.btn_add_ext.clicked.connect(self._action_import_external)
        tb.addWidget(self.btn_add_ext)

        self.btn_toggle_all = QPushButton()
        self.btn_toggle_all.setIcon(get_icon("check", "#48484a", 14))
        self.btn_toggle_all.setFixedSize(28, 28)
        self.btn_toggle_all.setToolTip("Đảo chọn / Chọn tất cả clip trong hàng chờ")
        self.btn_toggle_all.clicked.connect(self._toggle_selection_all)
        tb.addWidget(self.btn_toggle_all)

        self.btn_remove_item = QPushButton()
        self.btn_remove_item.setIcon(get_icon("trash", "#48484a", 14))
        self.btn_remove_item.setFixedSize(28, 28)
        self.btn_remove_item.setToolTip("Xóa clip đang chọn khỏi hàng chờ này")
        self.btn_remove_item.clicked.connect(self._remove_selected)
        tb.addWidget(self.btn_remove_item)

        self.lbl_summary = QLabel("0 / 0 clip")
        self.lbl_summary.setStyleSheet("color: #86868b; font-size: 11.5px; font-weight: 500; margin-left: 6px;")
        tb.addWidget(self.lbl_summary)

        tb.addStretch(1)
        lay.addLayout(tb)

        # Cây Hàng Chờ Re-orderable Tinh Gọn
        self.tree = QTreeWidget(self)
        self.tree.setHeaderLabels(["Clip làm việc (Kéo thả đổi thứ tự)", "Thời lượng", "Kịch bản"])

        h = self.tree.header()
        h.setMinimumSectionSize(60)
        h.setSectionResizeMode(0, QHeaderView.Stretch)
        h.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        h.setSectionResizeMode(2, QHeaderView.ResizeToContents)

        self.tree.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tree.setUniformRowHeights(True)
        self.tree.setDragEnabled(True)
        self.tree.setAcceptDrops(True)
        self.tree.setDragDropMode(QAbstractItemView.InternalMove)
        self.tree.setDefaultDropAction(Qt.MoveAction)
        self.tree.setDropIndicatorShown(True)

        self.tree.currentItemChanged.connect(self._on_current_changed)
        self.tree.itemDoubleClicked.connect(self._on_item_double_clicked)
        self.tree.itemChanged.connect(self._on_item_changed)

        lay.addWidget(self.tree, 1)

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.tree.topLevelItemCount() == 0:
            painter = QPainter(self.tree.viewport())
            painter.setPen(QColor("#86868b"))
            font = painter.font()
            font.setPixelSize(13)
            painter.setFont(font)
            painter.drawText(
                self.tree.viewport().rect(),
                Qt.AlignCenter,
                "Hàng chờ đang trống\n(Chuyển từ Media Pool hoặc kéo thả tệp từ ngoài vào đây)"
            )

    def dropEvent(self, event):
        if event.mimeData().hasUrls():
            raw_paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
            valid = [p for p in raw_paths if os.path.isfile(p) and p.lower().endswith(SUPPORTED_EXTS)]
            if valid:
                self.import_external_files(valid)
                event.acceptProposedAction()
                return
        super().dropEvent(event)
        self.order_changed.emit()

    def _action_import_external(self):
        files, _ = QFileDialog.getOpenFileNames(
            self, "Nạp tệp vào hàng chờ", "", "Media Files (*.mp4 *.mkv *.mov *.avi *.webm *.mp3 *.wav *.m4a *.flac)"
        )
        if files:
            self.import_external_files(files)

    def import_external_files(self, paths: list[str]):
        added = []
        for p in paths:
            norm_p = os.path.normpath(p)
            if os.path.isfile(norm_p):
                self.add_clip(norm_p)
                if self.queue_manager:
                    self.queue_manager.add_file(norm_p)
                added.append(norm_p)
        if added:
            self.external_file_imported.emit(added)
            self.selection_changed.emit()
            self.order_changed.emit()

    def add_clip(self, file_path: str, is_checked: bool = True) -> QTreeWidgetItem:
        norm_p = os.path.normpath(file_path)
        for i in range(self.tree.topLevelItemCount()):
            it = self.tree.topLevelItem(i)
            if it.data(0, Qt.UserRole) == norm_p:
                it.setCheckState(0, Qt.Checked if is_checked else Qt.Unchecked)
                return it

        info = AssetService.get_media_inspector_info(norm_p)
        icon_name = "video" if info["media_type"] == "VIDEO" else "volume_2"
        base_name = os.path.basename(norm_p)

        # Kiểm tra tính hợp lệ thực sự của tệp phụ đề
        overrides = self.queue_manager.get_overrides() if self.queue_manager else {}
        has_sub, sub_file = AssetService.has_valid_subtitles(norm_p, overrides)

        status_text = "● Đã có SRT" if has_sub else "Chưa trích xuất"
        item = QTreeWidgetItem([base_name, info["duration_str"], status_text])
        item.setIcon(0, get_icon(icon_name, "#1d1d1f", 14))
        item.setData(0, Qt.UserRole, norm_p)
        item.setData(0, Qt.UserRole + 1, info)
        item.setData(0, Qt.UserRole + 2, sub_file)
        item.setFlags((item.flags() | Qt.ItemIsUserCheckable) & ~Qt.ItemIsDropEnabled)
        item.setCheckState(0, Qt.Checked if is_checked else Qt.Unchecked)
        item.setToolTip(0, f"Đường dẫn: {norm_p}")

        if has_sub:
            item.setForeground(2, QColor("#34c759"))
            item.setToolTip(2, f"Kịch bản: {os.path.basename(sub_file)}")
        else:
            item.setForeground(2, QColor("#8e8e93"))
            item.setToolTip(2, "Chưa tạo phụ đề cho clip này")

        self.tree.addTopLevelItem(item)
        self._update_summary()
        return item

    def set_clips(self, paths: list[str]):
        self.tree.blockSignals(True)
        self.tree.clear()
        for p in paths:
            if p and os.path.exists(p):
                self.add_clip(p)
        self.tree.blockSignals(False)
        self._update_summary()
        self.order_changed.emit()
        self.selection_changed.emit()

    def get_ordered_paths(self, only_checked: bool = True) -> list[str]:
        paths = []
        for i in range(self.tree.topLevelItemCount()):
            it = self.tree.topLevelItem(i)
            if not only_checked or it.checkState(0) == Qt.Checked:
                fp = it.data(0, Qt.UserRole)
                if fp:
                    paths.append(fp)
        return paths

    def get_all_paths(self) -> list[str]:
        return self.get_ordered_paths(only_checked=False)

    def _toggle_selection_all(self):
        self.tree.blockSignals(True)
        any_unchecked = any(self.tree.topLevelItem(i).checkState(0) != Qt.Checked for i in range(self.tree.topLevelItemCount()))
        target_state = Qt.Checked if any_unchecked else Qt.Unchecked
        for i in range(self.tree.topLevelItemCount()):
            self.tree.topLevelItem(i).setCheckState(0, target_state)
        self.tree.blockSignals(False)
        self._update_summary()
        self.selection_changed.emit()

    def _remove_selected(self):
        selected = self.tree.selectedItems()
        if selected:
            for it in selected:
                idx = self.tree.indexOfTopLevelItem(it)
                if idx != -1:
                    self.tree.takeTopLevelItem(idx)
            self._update_summary()
            self.selection_changed.emit()
            self.order_changed.emit()

    def _on_item_changed(self, item: QTreeWidgetItem, column: int):
        if column == 0:
            self._update_summary()
            self.selection_changed.emit()

    def _on_current_changed(self, current: QTreeWidgetItem, previous: QTreeWidgetItem):
        if current:
            fp = current.data(0, Qt.UserRole)
            if fp:
                self.file_selected.emit(fp)

    def _on_item_double_clicked(self, item: QTreeWidgetItem, column: int):
        fp = item.data(0, Qt.UserRole)
        extra = item.data(0, Qt.UserRole + 1)
        if fp:
            self.item_double_clicked.emit(fp, extra)

    def _update_summary(self):
        total = self.tree.topLevelItemCount()
        checked = len(self.get_ordered_paths(only_checked=True))
        self.lbl_summary.setText(f"{checked} / {total} clip")
