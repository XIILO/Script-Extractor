# -*- coding: utf-8 -*-
import os
from typing import List, Optional, Any
from PySide6.QtWidgets import (
    QTreeWidget, QTreeWidgetItem, QAbstractItemView, QHeaderView,
    QStyledItemDelegate, QStyle, QStyleOptionViewItem
)
from PySide6.QtCore import Qt, QTimer, Signal, QUrl, QSize, QRectF
from PySide6.QtGui import QFont, QColor, QPainter, QFontMetrics
from src.ui.icons import get_icon
from src.services.asset_service import AssetService
from src.core.history_manager import GenericHistoryManager
from src.core.event_bus import event_bus
from src.ui.theme_manager import theme
from src.ui.design_tokens import TABLE_ROW_INDENT

# Mục đặc biệt ghim đầu Media Pool. Code cũ coi "UserRole = None" là thư mục (bin) nên mọi chỗ duyệt cây
# phải loại các mục này ra bằng ROLE_KIND, không thì mục phụ đề bị gom nhóm, sắp xếp, xoá như clip.
ROLE_KIND = Qt.UserRole + 3
ROLE_REF = Qt.UserRole + 4
ROLE_STATUS_TONE = Qt.UserRole + 5
KIND_CAP_BIN, KIND_CAP = "cap_bin", "caption"
CAPTION_EXTS = {".srt", ".vtt"}


def _pill_colors(tone: str) -> tuple[QColor, QColor]:
    mapping = {
        "primary": ("primary_container", "on_primary_container"),
        "success": ("success_container", "success"),
        "info": ("info_container", "info"),
        "warning": ("warning_container", "warning"),
        "danger": ("danger_container", "danger"),
    }
    bg_role, fg_role = mapping.get(tone, ("surface_high", "text_secondary"))
    return theme.qcolor(bg_role), theme.qcolor(fg_role)


class GroupChildDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index):
        sz = super().sizeHint(option, index)
        return QSize(sz.width(), max(30, sz.height()))

    def paint(self, painter, option, index):
        is_selected = bool(option.state & QStyle.State_Selected)
        is_hovered = bool(option.state & QStyle.State_MouseOver)

        if index.column() == 4:
            # Vẽ nền dòng chuẩn (hover / selected) rồi vẽ status pill gọn thay cho chữ thô
            opt = QStyleOptionViewItem(option)
            opt.text = ""
            super().paint(painter, opt, index)
            text = (index.data(Qt.DisplayRole) or "").strip()
            if text:
                tone = index.data(ROLE_STATUS_TONE) or "neutral"
                bg, fg = _pill_colors(tone)
                painter.save()
                painter.setRenderHint(QPainter.Antialiasing, True)
                font = QFont(option.font)
                font.setPixelSize(10)
                font.setWeight(QFont.Weight.DemiBold)
                painter.setFont(font)
                fm = QFontMetrics(font)
                pad_x = 7
                pill_h = 18
                max_w = max(24, option.rect.width() - 8)
                elided = fm.elidedText(text, Qt.ElideRight, max(12, max_w - pad_x * 2))
                pill_w = min(max_w, fm.horizontalAdvance(elided) + pad_x * 2)
                px = option.rect.left() + 4
                py = option.rect.top() + (option.rect.height() - pill_h) // 2
                painter.setPen(Qt.NoPen)
                painter.setBrush(bg)
                painter.drawRoundedRect(QRectF(px, py, pill_w, pill_h), 9.0, 9.0)
                painter.setPen(fg)
                painter.drawText(QRectF(px, py, pill_w, pill_h), Qt.AlignCenter, elided)
                painter.restore()
            return

        super().paint(painter, option, index)

    def sizeHint(self, option, index):
        sz = super().sizeHint(option, index)
        if index.column() == 4:
            text = (index.data(Qt.DisplayRole) or "").strip()
            if text:
                font = QFont(option.font)
                font.setPixelSize(10)
                font.setWeight(QFont.Weight.DemiBold)
                w = QFontMetrics(font).horizontalAdvance(text) + 24
                sz.setWidth(max(56, min(108, w)))
            else:
                sz.setWidth(56)
        return sz

class AssetTreeWidget(QTreeWidget):
    file_selected = Signal(str)
    import_requested = Signal()
    tree_structure_changed = Signal(list)
    caption_activated = Signal(str, str)     # Bấm đúp file phụ đề: (đường dẫn phụ đề, media nguồn)
    external_files_dropped = Signal(list)    # Kéo thả file trực tiếp từ Explorer vào Media Pool

    def __init__(self, queue_manager=None, parent=None):
        super().__init__(parent)
        self.setObjectName("mediaPoolTree")
        self.queue_manager = queue_manager
        self.queue_items: dict[str, QTreeWidgetItem] = {}
        self._file_counter = 0
        self.history = GenericHistoryManager()
        self._last_highlighted_item: Optional[QTreeWidgetItem] = None
        self._refresh_cached_icons()

        # [Sửa lỗi Bo góc]: Xóa khung; không đặt setStyleSheet trần trên viewport() để tránh kế thừa xuống QToolTip
        self.setFrameShape(QTreeWidget.NoFrame)
        # Viewport KHÔNG được trong suốt: không ai vẽ nền bên dưới nó nên vùng trống giữ nguyên điểm ảnh cũ của
        # backing store (mở dự án từ trang chủ thì nút "Dự án mới", "Thư mục dự án"... của trang chủ còn dính lại
        # trong Media Pool). Nền do stylesheet QTreeWidget#mediaPoolTree tô (@surface), panel đã bo góc 0px.

        self._selection_debounce_timer = QTimer(self)
        self._selection_debounce_timer.setSingleShot(True)
        self._selection_debounce_timer.setInterval(15)
        self._selection_debounce_timer.timeout.connect(self._dispatch_multi_selection)
        self._selection_dispatch_pending = False

        self._auto_fit_timer = QTimer(self)
        self._auto_fit_timer.setSingleShot(True)
        self._auto_fit_timer.setInterval(20)
        self._auto_fit_timer.timeout.connect(self._do_auto_fit_columns)

        self._cap_bin: Optional[QTreeWidgetItem] = None
        self._caption_files: list[tuple[str, str]] = []
        self._caption_items: dict[str, QTreeWidgetItem] = {}
        self._standalone_captions: dict[str, str] = {}  # norm_key -> original path (O(1) lookup)

        self._renaming: Optional[QTreeWidgetItem] = None
        self._init_layout()
        self._ensure_special_bins()
        self.itemSelectionChanged.connect(self._on_item_selection_changed)
        self.itemChanged.connect(self._on_item_renamed)
        theme.theme_changed.connect(self._on_theme_changed)
        self.destroyed.connect(self._disconnect_theme_signal)

    def _refresh_cached_icons(self):
        self._icon_play_highlight = get_icon("play", "primary", 14)
        self._icon_video_default = get_icon("video", "text_secondary", 14)
        self._icon_audio_default = get_icon("volume_2", "text_secondary", 14)

    def _on_theme_changed(self, _mode: str):
        self._refresh_cached_icons()
        for fp, it in self.queue_items.items():
            if it is self._last_highlighted_item:
                it.setIcon(0, self._icon_play_highlight)
            else:
                meta = it.data(0, Qt.UserRole + 1) or {}
                is_vid = meta.get("media_type") == "VIDEO"
                it.setIcon(0, self._icon_video_default if is_vid else self._icon_audio_default)
            it.setForeground(1, theme.qcolor("text_muted"))
        for i in range(self.topLevelItemCount()):
            top = self.topLevelItem(i)
            kind = top.data(0, ROLE_KIND)
            if kind == KIND_CAP:
                top.setIcon(0, get_icon("file_text", "info", 14))
                top.setForeground(1, theme.qcolor("text_muted"))
            elif not self.is_special(top) and not top.data(0, Qt.UserRole):
                top.setIcon(0, get_icon("folder_open", "primary", 14))
        self.viewport().update()

    def _disconnect_theme_signal(self):
        try:
            theme.theme_changed.disconnect(self._on_theme_changed)
        except (RuntimeError, TypeError):
            pass

    def filter_items(self, query: str):
        """Lọc hiển thị các clip / sequence / phụ đề theo từ khoá tìm kiếm."""
        q = query.strip().lower()

        def _apply(item: QTreeWidgetItem) -> bool:
            matched_self = (not q) or (q in item.text(0).lower())
            any_child = False
            for c in range(item.childCount()):
                if _apply(item.child(c)):
                    any_child = True
            visible = matched_self or any_child
            item.setHidden(not visible)
            if q and any_child:
                item.setExpanded(True)
            return visible

        for i in range(self.topLevelItemCount()):
            top = self.topLevelItem(i)
            if top.data(0, ROLE_KIND) == KIND_CAP_BIN and not self._caption_files:
                top.setHidden(True)
                continue
            _apply(top)

    def _on_item_selection_changed(self):
        self._selection_debounce_timer.start()

    def _dispatch_multi_selection(self):
        # Đang giữ chuột trái có thể là bắt đầu kéo clip lên timeline: chờ nhả chuột, kéo đi thật thì bỏ
        from PySide6.QtWidgets import QApplication
        if QApplication.mouseButtons() & Qt.LeftButton:
            self._selection_dispatch_pending = True
            return
        media = [it.data(0, Qt.UserRole) for it in self.selectedItems() if it.data(0, Qt.UserRole)]
        if len(media) == 1:
            self.file_selected.emit(media[0])

    def notify_structure_changed(self):
        self.tree_structure_changed.emit(self._export_tree_state())

    def _visual_order_map(self) -> dict[int, int]:
        """Ánh xạ id(item) -> vị trí hiển thị từ trên xuống dưới theo thứ tự cây hiện tại."""
        order: dict[int, int] = {}
        idx = 0

        def _walk(item: QTreeWidgetItem):
            nonlocal idx
            order[id(item)] = idx
            idx += 1
            for c in range(item.childCount()):
                _walk(item.child(c))

        for i in range(self.topLevelItemCount()):
            _walk(self.topLevelItem(i))
        return order

    def order_items_visually(self, items: List[QTreeWidgetItem]) -> List[QTreeWidgetItem]:
        """Sắp xếp danh sách mục theo đúng thứ tự hiển thị từ trên xuống dưới trên Media Pool."""
        if len(items) <= 1:
            return list(items)
        order = self._visual_order_map()
        seen: set[int] = set()
        unique: List[QTreeWidgetItem] = []
        for it in items:
            key = id(it)
            if key not in seen:
                seen.add(key)
                unique.append(it)
        fallback = len(order)
        unique.sort(key=lambda it: order.get(id(it), fallback))
        return unique

    def ordered_selected_items(self) -> List[QTreeWidgetItem]:
        """Các mục đang chọn theo đúng thứ tự hiển thị (không phụ thuộc thứ tự click / quét chuột)."""
        return self.order_items_visually(self.selectedItems())

    def get_target_action_items(self) -> List[QTreeWidgetItem]:
        """Các clip đang chọn theo đúng thứ tự hiển thị (Media Pool không còn checkbox: thao tác áp lên vùng chọn như Premiere)."""
        return [it for it in self.ordered_selected_items() if it.data(0, Qt.UserRole) is not None]

    def mousePressEvent(self, event):
        if event.button() == Qt.RightButton:
            item = self.itemAt(event.pos())
            if item and not item.isSelected():
                self.clearSelection()
                item.setSelected(True)
                self.setCurrentItem(item)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        if self._selection_dispatch_pending:
            self._selection_dispatch_pending = False
            self._dispatch_multi_selection()

    def startDrag(self, supported_actions):
        self._selection_dispatch_pending = False
        super().startDrag(supported_actions)

    def mimeData(self, items):
        # Luôn sắp xếp theo đúng thứ tự hiển thị trên Media Pool (Qt truyền items theo thứ tự chọn/quét chuột)
        ordered_items = self.order_items_visually(list(items))
        # Kèm đường dẫn file (media, phụ đề, hoặc toàn bộ mục con khi kéo cả Bin) để Timeline / Preview nhận kéo thả
        mime = super().mimeData(ordered_items)
        urls = []
        seen: set[str] = set()

        def _collect(it: QTreeWidgetItem):
            fp = it.data(0, Qt.UserRole)
            if fp:
                k = os.path.normcase(os.path.normpath(fp))
                if k not in seen:
                    seen.add(k)
                    urls.append(QUrl.fromLocalFile(fp))
                return
            if it.data(0, ROLE_KIND) == KIND_CAP:
                ref = it.data(0, ROLE_REF)
                if isinstance(ref, (tuple, list)) and ref and ref[0]:
                    k = os.path.normcase(os.path.normpath(ref[0]))
                    if k not in seen:
                        seen.add(k)
                        urls.append(QUrl.fromLocalFile(ref[0]))
                return
            for c in range(it.childCount()):
                ch = it.child(c)
                if not ch.isHidden():
                    _collect(ch)

        for it in ordered_items:
            _collect(it)
        mime.setUrls(urls)
        return mime

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            item = self.itemAt(event.pos())
            kind = item.data(0, ROLE_KIND) if item else None
            if kind == KIND_CAP:
                srt, media = item.data(0, ROLE_REF)
                self.caption_activated.emit(srt, media)
                event.accept()
                return
            if item is None:
                self.import_requested.emit()
                event.accept()
                return
        super().mouseDoubleClickEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.queue_items and not self._caption_items:
            vp = self.viewport().rect()
            painter = QPainter(self.viewport())
            painter.setRenderHint(QPainter.Antialiasing, True)
            cx, cy = vp.center().x(), vp.center().y() - 18
            painter.setPen(Qt.NoPen)
            painter.setBrush(theme.qcolor("surface_low"))
            painter.drawEllipse(cx - 22, cy - 22, 44, 44)
            get_icon("folder_open", "text_muted", 20).paint(painter, cx - 10, cy - 10, 20, 20)

            title_font = QFont(painter.font())
            title_font.setPixelSize(13)
            title_font.setWeight(QFont.Weight.DemiBold)
            painter.setFont(title_font)
            painter.setPen(theme.qcolor("text_secondary"))
            painter.drawText(QRectF(16, cy + 28, max(80, vp.width() - 32), 20), Qt.AlignCenter, "Chưa có tài nguyên nào")

            hint_font = QFont(painter.font())
            hint_font.setPixelSize(11)
            hint_font.setWeight(QFont.Weight.Normal)
            painter.setFont(hint_font)
            painter.setPen(theme.qcolor("text_muted"))
            painter.drawText(
                QRectF(20, cy + 50, max(80, vp.width() - 40), 34),
                Qt.AlignHCenter | Qt.AlignTop | Qt.TextWordWrap,
                "Kéo thả Video / Audio / Phụ đề vào đây hoặc nhấp đúp để nạp",
            )

    def _init_layout(self):
        self.setHeaderLabels(["Tên Clip", "Thời lượng", "Định dạng", "Dung lượng", "Trạng thái"])
        # Cắt giữa: tên clip quay hàng loạt thường chỉ khác nhau ở số đuôi (Clip_01, Clip_02...)
        self.setTextElideMode(Qt.ElideMiddle)
        # Mốc chung của mọi bảng trong panel bên (token T.TABLE_ROW_INDENT):
        # nội dung dòng = indentation 8 + padding item 4 = 12px, trùng mốc chữ header.
        self.setIndentation(TABLE_ROW_INDENT)
        self.setUniformRowHeights(True)
        self.setRootIsDecorated(True)
        header = self.header()
        header.setMinimumSectionSize(44)
        header.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.ResizeToContents)

        # Mặc định hiển thị tối đa 3 trường: Tên Clip (Cố định), Thời lượng, Trạng thái
        self.setColumnHidden(2, True)
        self.setColumnHidden(3, True)

        # Bật Context Menu trên Header cho phép Bật/Tắt ẩn hiện từng cột
        header.setContextMenuPolicy(Qt.CustomContextMenu)
        header.customContextMenuRequested.connect(self._show_header_context_menu)

        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.InternalMove)
        self.setDefaultDropAction(Qt.MoveAction)
        self.setDropIndicatorShown(True)
        self.setItemDelegate(GroupChildDelegate(self))

    def auto_fit_columns(self):
        self._auto_fit_timer.start()

    def _do_auto_fit_columns(self):
        if not self.isColumnHidden(1): self.resizeColumnToContents(1)
        if not self.isColumnHidden(2): self.resizeColumnToContents(2)
        if not self.isColumnHidden(3): self.resizeColumnToContents(3)
        if not self.isColumnHidden(4): self.resizeColumnToContents(4)

    def _show_header_context_menu(self, pos):
        """Menu Tùy biến Cột Chuẩn DaVinci Resolve: Tối đa 3 trường (Tên Clip luôn cố định)."""
        from PySide6.QtWidgets import QMenu
        from PySide6.QtGui import QAction
        menu = QMenu(self)
        menu.setStyleSheet("QMenu { font-size: 13px; }")

        lbl_title = menu.addAction("CHỌN TỐI ĐA 3 CỘT")
        lbl_title.setEnabled(False)
        menu.addSeparator()

        # Cột 0: Tên Clip (Bắt buộc, Cố định)
        # Dấu tích do Qt vẽ (checkable + checked) thay cho ký tự ✓ gõ vào nhãn: thẳng hàng với các cột bên dưới
        act_name = QAction("Tên clip", menu)
        act_name.setCheckable(True)
        act_name.setChecked(True)
        act_name.setEnabled(False)
        menu.addAction(act_name)
        menu.addSeparator()

        columns_meta = [
            (1, "Thời lượng"),
            (2, "Định dạng"),
            (3, "Dung lượng"),
            (4, "Trạng thái")
        ]

        for col_idx, col_name in columns_meta:
            is_visible = not self.isColumnHidden(col_idx)
            act = QAction(col_name, menu)
            act.setCheckable(True)
            act.setChecked(is_visible)

            def _make_toggle_handler(c_idx):
                def _handler(checked):
                    if checked:
                        # Giới hạn tối đa 2 cột phụ (kèm Tên Clip = 3 trường)
                        active_sub_cols = [c for c, _ in columns_meta if c != c_idx and not self.isColumnHidden(c)]
                        if len(active_sub_cols) >= 2:
                            self.setColumnHidden(active_sub_cols[0], True)
                        self.setColumnHidden(c_idx, False)
                    else:
                        self.setColumnHidden(c_idx, True)
                    self.auto_fit_columns()
                return _handler

            act.toggled.connect(_make_toggle_handler(col_idx))
            menu.addAction(act)

        menu.addSeparator()
        act_default = menu.addAction("Khôi phục mặc định")
        def _reset_to_default_cols():
            self.setColumnHidden(1, False)
            self.setColumnHidden(2, True)
            self.setColumnHidden(3, True)
            self.setColumnHidden(4, False)
            self.auto_fit_columns()
        act_default.triggered.connect(_reset_to_default_cols)

        menu.exec_(self.header().mapToGlobal(pos))

    def dragEnterEvent(self, event):
        if event.source() is None and event.mimeData().hasUrls():
            event.acceptProposedAction()
            return
        super().dragEnterEvent(event)

    def dragMoveEvent(self, event):
        if event.source() is None and event.mimeData().hasUrls():
            event.acceptProposedAction()
            return
        super().dragMoveEvent(event)

    def dropEvent(self, event):
        if event.source() is None and event.mimeData().hasUrls():
            paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
            if paths:
                self.external_files_dropped.emit(paths)
            event.acceptProposedAction()
            return
        super().dropEvent(event)
        self.auto_fit_columns()
        self.history.save_snapshot(self._export_tree_state())
        self.notify_structure_changed()

    def _export_tree_state(self) -> List[dict]:
        state = []
        standalone = self._standalone_captions
        for i in range(self.topLevelItemCount()):
            item = self.topLevelItem(i)
            kind = item.data(0, ROLE_KIND)
            if kind == KIND_CAP:
                ref = item.data(0, ROLE_REF)
                srt = ref[0] if isinstance(ref, (tuple, list)) and ref else ""
                key = os.path.normcase(os.path.normpath(srt)) if srt else ""
                if key and key in standalone:
                    state.append({"type": "caption", "path": srt, "name": item.text(0)})
                continue
            if self.is_special(item):
                continue
            fp = item.data(0, Qt.UserRole)
            if fp:
                state.append({
                    "type": "file",
                    "path": fp,
                    "name": item.text(0),
                    "meta": item.data(0, Qt.UserRole + 1),
                    "color_tag": item.data(0, Qt.UserRole + 2),
                })
            else:
                children = []
                for c in range(item.childCount()):
                    ch = item.child(c)
                    if ch.data(0, ROLE_KIND) == KIND_CAP:
                        ref = ch.data(0, ROLE_REF)
                        srt = ref[0] if isinstance(ref, (tuple, list)) and ref else ""
                        key = os.path.normcase(os.path.normpath(srt)) if srt else ""
                        if key and key in standalone:
                            children.append({"type": "caption", "path": srt, "name": ch.text(0)})
                        continue
                    children.append({
                        "type": "file",
                        "path": ch.data(0, Qt.UserRole),
                        "name": ch.text(0),
                        "meta": ch.data(0, Qt.UserRole + 1),
                        "color_tag": ch.data(0, Qt.UserRole + 2),
                    })
                state.append({
                    "type": "group",
                    "name": item.text(0),
                    "expanded": item.isExpanded(),
                    "children": children
                })
        return state

    def _import_tree_state(self, state: List[dict], overrides: Optional[dict] = None):
        self.setUpdatesEnabled(False)
        try:
            self.clear()
            self._cap_bin = None
            self.queue_items.clear()
            self._caption_items.clear()
            self._standalone_captions.clear()
            if overrides is not None and self.queue_manager:
                self.queue_manager.replace_overrides(overrides)
            active_paths = set()
            for node in state:
                ntype = node.get("type")
                if ntype == "file":
                    fp = node["path"]
                    active_paths.add(fp)
                    self._create_and_add_item(fp, node["name"], node.get("meta"), node.get("color_tag"))
                elif ntype == "caption":
                    cp = node.get("path", "")
                    if cp:
                        self._standalone_captions[os.path.normcase(os.path.normpath(cp))] = cp
                        self._upsert_caption_item(cp, "", parent=None)
                elif ntype == "group":
                    group_item = QTreeWidgetItem([node["name"], "--:--", f"{len(node.get('children', []))} clips", "--", "Bins"])
                    group_item.setData(0, Qt.UserRole, None)
                    self._apply_group_style(group_item)
                    for ch_node in node.get("children", []):
                        if ch_node.get("type") == "caption":
                            cp = ch_node.get("path", "")
                            if cp:
                                self._standalone_captions[os.path.normcase(os.path.normpath(cp))] = cp
                                self._upsert_caption_item(cp, "", parent=group_item)
                        else:
                            ch_fp = ch_node["path"]
                            active_paths.add(ch_fp)
                            self._create_and_add_item(ch_fp, ch_node["name"], ch_node.get("meta"), ch_node.get("color_tag"), parent_group=group_item)
                    self.addTopLevelItem(group_item)
                    group_item.setExpanded(node.get("expanded", True))
                    self._recalc_group_metrics(group_item)
            if self.queue_manager:
                self.queue_manager.replace_paths(active_paths)
            self._ensure_special_bins()
            self.refresh_caption_bin()
            self.auto_fit_columns()
        finally:
            self.setUpdatesEnabled(True)

    def _create_and_add_item(self, file_path: str, name: str, meta: Optional[dict] = None, color_tag: Optional[str] = None, parent_group: Optional[QTreeWidgetItem] = None) -> QTreeWidgetItem:
        from src.audio import media_io
        has_saved_info = bool(
            isinstance(meta, dict)
            and meta.get("duration_str")
            and meta.get("media_type")
            and meta.get("format")
            and meta.get("size_str")
        )
        if has_saved_info:
            meta = dict(meta)
            is_online = os.path.exists(os.path.normpath(file_path))
            meta["is_online"] = is_online
            # Chỉ probe lại container nếu trước đây offline (chưa có duration_ms) nay đã online trở lại
            if is_online and not meta.get("duration_ms"):
                info = AssetService.get_media_inspector_info(file_path)
                meta.update(info)
            else:
                info = meta
                if is_online and info.get("duration_ms"):
                    media_io.seed_media_cache(file_path, int(info["duration_ms"]))
        else:
            meta = meta or AssetService.get_file_metadata(file_path, self._file_counter)
            info = AssetService.get_media_inspector_info(file_path)
            meta.update(info)
            if info.get("duration_ms"):
                media_io.seed_media_cache(file_path, int(info["duration_ms"]))
        icon_name = "video" if info["media_type"] == "VIDEO" else "volume_2"

        # Tự động gán Color Tag tuần tự nếu chưa có nhằm tạo bảng màu trực quan đồng bộ NLE
        if not color_tag:
            nle_palette = ["#007aff", "#ff9500", "#af52de", "#34c759", "#ff2d55", "#5856d6", "#00c7be", "#ffcc00"]
            color_tag = nle_palette[self._file_counter % len(nle_palette)]

        item = QTreeWidgetItem([
            name,
            info["duration_str"],
            f"{info['media_type']} ({info['format']})",
            info["size_str"],
            ""
        ])
        item.setIcon(0, self._icon_video_default if info["media_type"] == "VIDEO" else self._icon_audio_default)
        item.setData(0, Qt.UserRole, file_path)
        item.setData(0, Qt.UserRole + 1, meta)
        item.setData(0, Qt.UserRole + 2, color_tag)
        item.setFlags(item.flags() & ~Qt.ItemIsDropEnabled & ~Qt.ItemIsUserCheckable)
        item.setForeground(1, theme.qcolor("text_muted"))
        item.setTextAlignment(1, Qt.AlignRight | Qt.AlignVCenter)
        self._apply_idle_status(item)
        item.setToolTip(0, f"Đường dẫn: {file_path}")
        if parent_group:
            parent_group.addChild(item)
        else:
            self.addTopLevelItem(item)
        self.queue_items[file_path] = item
        return item

    def undo(self) -> bool:
        current = self._export_tree_state()
        prev = self.history.get_undo_state(current)
        if prev is not None:
            self.history.is_restoring = True
            self._import_tree_state(prev)
            self.history.is_restoring = False
            event_bus.notify.emit("info", "Đã hoàn tác (Undo) thay đổi Media Pool.", 2000)
            self.notify_structure_changed()
            return True
        return False

    def redo(self) -> bool:
        current = self._export_tree_state()
        nxt = self.history.get_redo_state(current)
        if nxt is not None:
            self.history.is_restoring = True
            self._import_tree_state(nxt)
            self.history.is_restoring = False
            event_bus.notify.emit("info", "Đã làm lại (Redo) thay đổi Media Pool.", 2000)
            self.notify_structure_changed()
            return True
        return False

    def add_file_item(self, file_path: str, base_name: str):
        self.history.save_snapshot(self._export_tree_state())
        self._file_counter += 1
        self._create_and_add_item(file_path, base_name)
        self.refresh_caption_bin()
        self.auto_fit_columns()
        self.notify_structure_changed()

    def _find_item_by_path(self, file_path: str) -> Optional[QTreeWidgetItem]:
        """
        Bộ tìm kiếm Node đa tầng: Chống triệt để lỗi lệch dấu / và \ trên Windows.
        """
        if not file_path:
            return None
        if file_path in self.queue_items:
            return self.queue_items[file_path]

        try:
            norm_target = os.path.normcase(os.path.normpath(os.path.abspath(file_path)))
            for k, it in self.queue_items.items():
                if os.path.normcase(os.path.normpath(os.path.abspath(k))) == norm_target:
                    return it
        except Exception:
            pass

        target_base = os.path.basename(file_path).lower()
        if target_base:
            for k, it in self.queue_items.items():
                if os.path.basename(k).lower() == target_base:
                    return it
        return None

    def remove_file_item(self, file_path: str):
        self.history.save_snapshot(self._export_tree_state())
        item = self.queue_items.pop(file_path, None)
        if not item:
            return
        parent = item.parent()
        if parent:
            parent.removeChild(item)
            if parent.childCount() == 0:
                idx = self.indexOfTopLevelItem(parent)
                if idx != -1: self.takeTopLevelItem(idx)
            else:
                self._recalc_group_metrics(parent)
        else:
            idx = self.indexOfTopLevelItem(item)
            if idx != -1: self.takeTopLevelItem(idx)
        self.refresh_caption_bin()
        self.notify_structure_changed()

    def clear_all_items(self):
        self.history.save_snapshot(self._export_tree_state())
        self.clear()
        self._cap_bin = None
        self.queue_items.clear()
        self._caption_items.clear()
        self._standalone_captions.clear()
        self._file_counter = 0
        self._ensure_special_bins()
        self.refresh_caption_bin()
        self.notify_structure_changed()

    def update_override(self, file_path: str, override: dict):
        item = self.queue_items.get(file_path)
        if not item:
            return
        self.auto_fit_columns()

    def set_file_status(self, audio_path: str, status_code: str, detail: Optional[str] = None):
        item = self._find_item_by_path(audio_path)
        if not item:
            return
        if status_code == "processing":
            item.setText(4, "Đang chạy")
            item.setData(4, ROLE_STATUS_TONE, "warning")
        elif status_code == "done":
            item.setText(4, "Hoàn tất")
            item.setData(4, ROLE_STATUS_TONE, "success")
        elif status_code == "error":
            item.setText(4, "Lỗi")
            item.setData(4, ROLE_STATUS_TONE, "danger")
            item.setToolTip(4, detail or "Lỗi không xác định")
        elif status_code == "cancelled":
            item.setText(4, "Đã dừng")
            item.setData(4, ROLE_STATUS_TONE, "neutral")

    def reset_all_statuses(self):
        for item in self.queue_items.values():
            self._apply_idle_status(item)
        self.auto_fit_columns()

    def _apply_idle_status(self, item: QTreeWidgetItem):
        """Trạng thái khi không chạy: Bỏ qua / Offline / Có phụ đề / Online."""
        fp = item.data(0, Qt.UserRole)
        meta = item.data(0, Qt.UserRole + 1) or {}
        sub_file = None
        if not meta.get("is_online", True):
            text, tone = "Offline", "danger"
        else:
            from src.core.system_settings import SystemSettingsManager
            auto_srt = getattr(SystemSettingsManager().settings, "auto_import_srt_with_media", True)
            if auto_srt:
                # Cho người dùng thấy clip nào đã có SRT cạnh tệp: mở tab Biên tập sẽ tự nạp, khỏi phải trích xuất lại
                overrides = self.queue_manager.get_overrides() if self.queue_manager else {}
                sub_file = AssetService.has_valid_subtitles(fp, overrides)[1]
            text, tone = ("Phụ đề", "info") if sub_file else ("Online", "success")
        # Ngôn ngữ đánh dấu riêng cho clip (trích xuất dùng ngôn ngữ này thay cấu hình chung)
        lang = meta.get("language")
        def _lang_tag(code: str) -> str:
            if code == "auto_vad":
                return "Đa ngữ (VAD)"
            if code == "multi":
                return "Đa ngữ"
            return code.upper()
        tags = [_lang_tag(lang)] if lang else []
        regions = meta.get("language_regions")
        if regions:
            tags.append(f"{len(regions)} vùng")
        item.setText(4, " · ".join([text] + tags))
        item.setData(4, ROLE_STATUS_TONE, tone)
        tips = []
        if sub_file:
            tips.append(f"Phụ đề: {sub_file}")
        if lang:
            tips.append(f"Ngôn ngữ: {_lang_tag(lang)}")
        if regions:
            tips.append(f"Vùng ngôn ngữ: {len(regions)} vùng")
        item.setToolTip(4, "\n".join(tips))

    def _apply_group_style(self, group_item: QTreeWidgetItem):
        bold_font = QFont()
        bold_font.setBold(True)
        group_item.setFont(0, bold_font)
        group_item.setIcon(0, get_icon("folder_open", "primary", 14))
        group_item.setData(4, ROLE_STATUS_TONE, "neutral")
        group_item.setForeground(1, theme.qcolor("text_muted"))
        group_item.setTextAlignment(1, Qt.AlignRight | Qt.AlignVCenter)
        group_item.setFlags((group_item.flags() | Qt.ItemIsDropEnabled) & ~Qt.ItemIsUserCheckable)

    def _recalc_group_metrics(self, group_item: QTreeWidgetItem):
        tot_dur_ms = 0
        tot_bytes = 0
        count = group_item.childCount()
        for c in range(count):
            ch = group_item.child(c)
            m = ch.data(0, Qt.UserRole + 1) or {}
            tot_dur_ms += m.get("duration_ms", 0)
            tot_bytes += m.get("size_bytes", 0)
        group_item.setText(1, AssetService.format_duration(tot_dur_ms))
        group_item.setText(2, f"{count} clips")
        group_item.setText(3, AssetService.format_bytes(tot_bytes))
        group_item.setText(4, "Bins")

    def create_group(self, group_name: str, valid_items: List[QTreeWidgetItem]):
        self.history.save_snapshot(self._export_tree_state())
        group_item = QTreeWidgetItem([group_name, "", "", "", "Bins"])
        group_item.setData(0, Qt.UserRole, None)
        self._apply_group_style(group_item)
        first_item = valid_items[0]
        first_parent = first_item.parent()
        insert_idx = self.indexOfTopLevelItem(first_item) if not first_parent else self.indexOfTopLevelItem(first_parent)
        if insert_idx == -1: self.addTopLevelItem(group_item)
        else: self.insertTopLevelItem(insert_idx, group_item)
        for it in valid_items:
            p = it.parent()
            if p: p.removeChild(it)
            else: self.takeTopLevelItem(self.indexOfTopLevelItem(it))
            group_item.addChild(it)
        group_item.setExpanded(True)
        self._recalc_group_metrics(group_item)
        self.clearSelection()
        group_item.setSelected(True)
        self.notify_structure_changed()
        return group_item

    def ungroup_items(self, group_items: List[QTreeWidgetItem]):
        self.history.save_snapshot(self._export_tree_state())
        for g in group_items:
            if g.data(0, Qt.UserRole) is not None or self.is_special(g): continue
            g_idx = self.indexOfTopLevelItem(g)
            children = [g.child(i) for i in range(g.childCount())]
            for child in reversed(children):
                g.removeChild(child)
                self.insertTopLevelItem(g_idx + 1, child)
            if g_idx != -1: self.takeTopLevelItem(g_idx)
        self.notify_structure_changed()

    def highlight_playing_clip(self, file_path: str):
        """Highlight trực quan clip đang phát trên Media Pool siêu nhẹ O(1), thuần túy UI không kích hoạt re-load."""
        if not file_path or not self.isVisible():
            return
        target_item = self._find_item_by_path(file_path)
        # So danh tính: dòng cũ có thể đã bị xoá khi Media Pool dựng lại cây, '==' gọi xuống C++ và văng RuntimeError
        if not target_item or self._last_highlighted_item is target_item:
            return

        # 1. Khôi phục Icon ban đầu cho clip trước đó mà không đổi Font (chống Layout Reflow)
        if self._last_highlighted_item is not None:
            try:
                prev_meta = self._last_highlighted_item.data(0, Qt.UserRole + 1) or {}
                orig_icon = self._icon_video_default if prev_meta.get("media_type") == "VIDEO" else self._icon_audio_default
                self._last_highlighted_item.setIcon(0, orig_icon)
            except RuntimeError:
                pass

        # 2. Đặt Icon Play nổi bật duy nhất cho clip hiện tại
        self._last_highlighted_item = target_item
        target_item.setIcon(0, self._icon_play_highlight)

    def apply_relink_mapping(self, mapping: dict[str, str]):
        self.history.save_snapshot(self._export_tree_state())
        for old_p, new_p in mapping.items():
            it = self.queue_items.pop(old_p, None)
            if it:
                it.setData(0, Qt.UserRole, new_p)
                it.setText(0, os.path.basename(new_p))
                info = AssetService.get_media_inspector_info(new_p)
                meta = it.data(0, Qt.UserRole + 1) or {}
                meta.update(info)
                it.setData(0, Qt.UserRole + 1, meta)
                it.setText(1, info["duration_str"])
                it.setText(3, info["size_str"])
                it.setToolTip(0, f"Đường dẫn: {new_p}")
                self.queue_items[new_p] = it
                if self.queue_manager:
                    self.queue_manager.relink_file(old_p, new_p)
                self._apply_idle_status(it)
        self.refresh_caption_bin()
        self.auto_fit_columns()

    def get_ordered_audio_paths(self, only_selected: bool = False) -> List[Any]:
        """Clip theo thứ tự hiển thị; only_selected: chỉ clip đang chọn (chọn cả bin = mọi clip trong bin)."""
        tasks = []
        for i in range(self.topLevelItemCount()):
            top_item = self.topLevelItem(i)
            if self.is_special(top_item):
                continue
            fp = top_item.data(0, Qt.UserRole)
            if fp:
                if only_selected and not top_item.isSelected():
                    continue
                tasks.append({"path": fp})
            else:
                for c in range(top_item.childCount()):
                    ch = top_item.child(c)
                    child_fp = ch.data(0, Qt.UserRole)
                    if child_fp:
                        if only_selected and not (ch.isSelected() or top_item.isSelected()):
                            continue
                        tasks.append({"path": child_fp})
        return tasks

    def sort_tree(self, sort_mode: str):
        self.history.save_snapshot(self._export_tree_state())
        reverse = sort_mode in ("Tên Z → A", "Sửa đổi: Mới nhất", "Dung lượng: Lớn → Nhỏ")
        def item_sort_key(item: QTreeWidgetItem):
            meta = item.data(0, Qt.UserRole + 1) or {}
            text = item.text(0)
            return AssetService.get_sort_value(text, meta, sort_mode)
        self.setUpdatesEnabled(False)
        try:
            expanded_states = {id(self.topLevelItem(i)): self.topLevelItem(i).isExpanded() for i in range(self.topLevelItemCount())}
            selected_ids = {id(it) for it in self.selectedItems()}
            for i in range(self.topLevelItemCount()):
                p = self.topLevelItem(i)
                if not p.data(0, Qt.UserRole) and not self.is_special(p) and p.childCount() > 1:
                    children = [p.takeChild(0) for _ in range(p.childCount())]
                    children.sort(key=item_sort_key, reverse=reverse)
                    p.addChildren(children)
                    for ch in children:
                        if id(ch) in selected_ids:
                            ch.setSelected(True)
            top_items = [self.takeTopLevelItem(0) for _ in range(self.topLevelItemCount())]
            top_items.sort(key=item_sort_key, reverse=reverse)
            for it in top_items:
                self.addTopLevelItem(it)
                if id(it) in expanded_states:
                    it.setExpanded(expanded_states[id(it)])
                if id(it) in selected_ids:
                    it.setSelected(True)
        finally:
            self.setUpdatesEnabled(True)
        self.notify_structure_changed()

    # ---------------- Ngôn ngữ từng clip ----------------
    def get_language(self, file_path: str) -> Optional[str]:
        item = self._find_item_by_path(file_path)
        return (item.data(0, Qt.UserRole + 1) or {}).get("language") if item else None

    def set_language(self, paths: List[str], code: Optional[str]):
        """Whisper chỉ nhận một ngôn ngữ mỗi lần chạy: đánh dấu trước để clip tiếng Anh không bị ép nghe thành tiếng Việt."""
        self.history.save_snapshot(self._export_tree_state())
        for p in paths:
            item = self._find_item_by_path(p)
            if not item:
                continue
            meta = dict(item.data(0, Qt.UserRole + 1) or {})
            if code:
                meta["language"] = code
            else:
                meta.pop("language", None)
            item.setData(0, Qt.UserRole + 1, meta)
            self._apply_idle_status(item)
        self.auto_fit_columns()
        self.notify_structure_changed()  # Ngôn ngữ nằm trong meta: dự án cần tự lưu lại

    def get_language_regions(self, file_path: str) -> list:
        """[[start_ms, end_ms, lang], ...] theo giờ của media (không phụ thuộc vị trí/tốc độ clip trên timeline)."""
        item = self._find_item_by_path(file_path)
        return list((item.data(0, Qt.UserRole + 1) or {}).get("language_regions", [])) if item else []

    def set_language_region(self, file_path: str, start_ms: int, end_ms: int, lang: Optional[str]):
        """Gán ngôn ngữ cho [start_ms, end_ms) của media; lang None = xoá. Vùng cũ chồng lên bị cắt bớt/tách đôi."""
        item = self._find_item_by_path(file_path)
        if not item or end_ms <= start_ms:
            return
        self.history.save_snapshot(self._export_tree_state())
        meta = dict(item.data(0, Qt.UserRole + 1) or {})
        kept = []
        for s, e, l in meta.get("language_regions", []):
            if e <= start_ms or s >= end_ms:
                kept.append([s, e, l])
                continue
            if s < start_ms:
                kept.append([s, start_ms, l])
            if e > end_ms:
                kept.append([end_ms, e, l])
        if lang:
            kept.append([int(start_ms), int(end_ms), lang])
        kept.sort()
        if kept:
            meta["language_regions"] = kept
        else:
            meta.pop("language_regions", None)
        item.setData(0, Qt.UserRole + 1, meta)
        self._apply_idle_status(item)
        self.auto_fit_columns()
        self.notify_structure_changed()

    # ---------------- Sửa tên tại chỗ ----------------
    def rename_inline(self, item: QTreeWidgetItem):
        """Sửa tên ngay trên dòng (bin, sequence) thay cho hộp nhập tên."""
        # setFlags cũng phát itemChanged: đánh dấu "đang sửa" SAU khi đổi cờ, không thì lần phát đó bị hiểu là sửa xong
        item.setFlags(item.flags() | Qt.ItemIsEditable)
        self._renaming = item
        self.scrollToItem(item)
        self.editItem(item, 0)

    def rename_sequence_inline(self, seq):
        for i in range(self._seq_bin.childCount() if self._seq_bin else 0):
            it = self._seq_bin.child(i)
            if it.data(0, ROLE_REF) is seq:
                it.setText(0, seq.name)
                self.rename_inline(it)
                return

    def _on_item_renamed(self, item: QTreeWidgetItem, column: int):
        # itemChanged cũng phát khi code đổi chữ cột khác (trạng thái, thời lượng): chỉ nhận lần sửa tên đang mở
        if column != 0 or item is not self._renaming:
            return
        self._renaming = None
        item.setFlags(item.flags() & ~Qt.ItemIsEditable)
        name = item.text(0).strip()
        if not name:
            item.setText(0, "Bin mới")
        self.notify_structure_changed()

    # ---------------- Tài nguyên Phụ đề (cùng cấp trong Media Pool như Premiere Pro) ----------------
    @staticmethod
    def is_special(item: QTreeWidgetItem) -> bool:
        return bool(item.data(0, ROLE_KIND))

    def _make_special(self, texts: list, kind: str, icon: str, ref=None, parent=None) -> QTreeWidgetItem:
        it = QTreeWidgetItem(texts)
        it.setData(0, Qt.UserRole, None)
        it.setData(0, ROLE_KIND, kind)
        if ref is not None:
            it.setData(0, ROLE_REF, ref)
        it.setIcon(0, get_icon(icon, "info" if kind == KIND_CAP else "text_secondary", 14))
        it.setForeground(1, theme.qcolor("text_muted"))
        it.setTextAlignment(1, Qt.AlignRight | Qt.AlignVCenter)
        # Phụ đề nằm cùng cấp và kéo thả được lên Timeline / Preview / vào Bin như Premiere Pro
        flags = Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsDragEnabled
        it.setFlags(flags)
        if parent is not None:
            parent.addChild(it)
        else:
            self.addTopLevelItem(it)
        return it

    def _ensure_special_bins(self):
        # Không còn nhóm bin Phụ đề riêng: phụ đề hiển thị trực tiếp cùng cấp với media
        self._cap_bin = None

    def _upsert_caption_item(self, srt: str, media: str, parent: Optional[QTreeWidgetItem] = None) -> QTreeWidgetItem:
        key = os.path.normcase(os.path.normpath(srt))
        ext = os.path.splitext(srt)[1].lstrip(".").upper() or "SRT"
        existing = self._caption_items.get(key)
        if existing is not None:
            existing.setData(0, ROLE_REF, (srt, media))
            existing.setText(0, os.path.basename(srt))
            existing.setText(2, ext)
            existing.setText(4, ext)
            tip = f"Phụ đề: {srt}" + (f"\nMedia: {media}" if media else "")
            existing.setToolTip(0, tip)
            return existing
        it = self._make_special([os.path.basename(srt), "", ext, "", ext],
                                KIND_CAP, "file_text", (srt, media), parent)
        it.setData(4, ROLE_STATUS_TONE, "info")
        tip = f"Phụ đề: {srt}" + (f"\nMedia: {media}" if media else "")
        it.setToolTip(0, tip)
        it.setToolTip(4, f"Phụ đề {ext}: {os.path.basename(srt)}")
        self._caption_items[key] = it
        return it

    def add_caption_file(self, srt_path: str) -> bool:
        """Thêm một file phụ đề (.srt/.vtt) trực tiếp vào Media Pool."""
        return self.add_caption_files([srt_path]) > 0

    def add_caption_files(self, srt_paths: list[str]) -> int:
        """Nạp hàng loạt file phụ đề O(K + N): chỉ cập nhật UI và phát tín hiệu 1 lần."""
        added = 0
        self.setUpdatesEnabled(False)
        try:
            for srt_path in srt_paths:
                if not srt_path or not os.path.isfile(srt_path):
                    continue
                if os.path.splitext(srt_path)[1].lower() not in CAPTION_EXTS:
                    continue
                key = os.path.normcase(os.path.normpath(srt_path))
                is_new = key not in self._standalone_captions and key not in self._caption_items
                self._standalone_captions[key] = srt_path
                self._upsert_caption_item(srt_path, "", parent=None)
                if is_new:
                    added += 1
        finally:
            self.setUpdatesEnabled(True)
        if added:
            self.auto_fit_columns()
            self.notify_structure_changed()
            self.viewport().update()
        return added

    def remove_caption_file(self, srt_path: str) -> bool:
        """Xoá file phụ đề độc lập khỏi Media Pool trong O(1)."""
        key = os.path.normcase(os.path.normpath(srt_path))
        self._standalone_captions.pop(key, None)
        it = self._caption_items.pop(key, None)
        if it is not None:
            parent = it.parent()
            if parent is not None:
                parent.removeChild(it)
            else:
                idx = self.indexOfTopLevelItem(it)
                if idx >= 0:
                    self.takeTopLevelItem(idx)
            self.notify_structure_changed()
            self.viewport().update()
            return True
        return False

    def is_standalone_caption(self, srt_path: str) -> bool:
        if not srt_path:
            return False
        return os.path.normcase(os.path.normpath(srt_path)) in self._standalone_captions

    def refresh_caption_bin(self):
        """Đồng bộ file phụ đề (sinh từ media trong pool nếu bật auto_import_srt_with_media + phụ đề nạp độc lập)."""
        from src.core.system_settings import SystemSettingsManager
        auto_srt = getattr(SystemSettingsManager().settings, "auto_import_srt_with_media", True)
        overrides = self.queue_manager.get_overrides() if self.queue_manager else {}
        desired: dict[str, tuple[str, str]] = {}
        if auto_srt:
            for path in self.queue_items:
                sub = AssetService.has_valid_subtitles(path, overrides)[1]
                if sub:
                    desired[os.path.normcase(os.path.normpath(sub))] = (sub, path)
        for key, srt in self._standalone_captions.items():
            if key not in desired:
                desired[key] = (srt, "")
        self._caption_files = list(desired.values())

        # Gỡ các mục phụ đề không còn tồn tại trong danh sách mong muốn
        for key in list(self._caption_items.keys()):
            if key not in desired:
                it = self._caption_items.pop(key)
                parent = it.parent()
                if parent is not None:
                    parent.removeChild(it)
                else:
                    idx = self.indexOfTopLevelItem(it)
                    if idx >= 0:
                        self.takeTopLevelItem(idx)

        # Thêm hoặc cập nhật các mục phụ đề trực tiếp cùng cấp
        for key, (srt, media) in desired.items():
            self._upsert_caption_item(srt, media, parent=None)
        self.viewport().update()

    def _render_special_bins(self):
        self.refresh_caption_bin()
