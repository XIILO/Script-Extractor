# -*- coding: utf-8 -*-
import os
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QComboBox, QLineEdit,
    QMenu, QFileDialog, QMessageBox, QDialog, QLabel,
    QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView, QApplication,
    QFrame
)
from PySide6.QtCore import Qt, Signal

from src.core.event_bus import event_bus
from src.core.utils import open_directory
from src.services.asset_service import AssetService
from src.ui.icons import get_icon
from src.ui.theme_manager import theme
from src.ui.components.tool_group import ToolGroup
from src.core.queue_manager import QueueManager
from src.ui.viewmodels.file_queue_vm import FileQueueViewModel
from src.ui.viewmodels.queue_state_policy import QueueStatePolicy
from src.ui.components.asset_tree_widget import AssetTreeWidget


class BatchRenameDialog(QDialog):
    """Hộp thoại Đổi tên hàng loạt Clip theo chuẩn DaVinci Resolve Production Scheme."""
    def __init__(self, target_items: list, parent=None):
        super().__init__(parent)
        self.target_items = target_items
        self.setWindowTitle("Đổi tên hàng loạt")
        self.resize(600, 420)
        self._build_ui()
        self._update_preview()

    def _build_ui(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.setSpacing(8)

        f_lay = QHBoxLayout()
        f_lay.addWidget(QLabel("Tiền tố:"))
        self.txt_prefix = QLineEdit()
        self.txt_prefix.setPlaceholderText("VD: Ep01_")
        self.txt_prefix.textChanged.connect(self._update_preview)
        f_lay.addWidget(self.txt_prefix)

        f_lay.addWidget(QLabel("Số bắt đầu:"))
        self.txt_start_num = QLineEdit("1")
        self.txt_start_num.setFixedWidth(45)
        self.txt_start_num.textChanged.connect(self._update_preview)
        f_lay.addWidget(self.txt_start_num)

        f_lay.addWidget(QLabel("Hậu tố:"))
        self.txt_suffix = QLineEdit()
        self.txt_suffix.setPlaceholderText("VD: _Take")
        self.txt_suffix.textChanged.connect(self._update_preview)
        f_lay.addWidget(self.txt_suffix)
        lay.addLayout(f_lay)

        rep_lay = QHBoxLayout()
        rep_lay.addWidget(QLabel("Tìm kiếm:"))
        self.txt_find = QLineEdit()
        self.txt_find.setPlaceholderText("Ký tự cần thay")
        self.txt_find.textChanged.connect(self._update_preview)
        rep_lay.addWidget(self.txt_find)

        rep_lay.addWidget(QLabel("Thay bằng:"))
        self.txt_replace = QLineEdit()
        self.txt_replace.setPlaceholderText("Ký tự mới")
        self.txt_replace.textChanged.connect(self._update_preview)
        rep_lay.addWidget(self.txt_replace)
        lay.addLayout(rep_lay)

        self.table = QTableWidget(len(self.target_items), 2)
        self.table.setHorizontalHeaderLabels(["Tên gốc hiện tại", "Tên mới dự kiến"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setMinimumHeight(140)
        self.table.setMaximumHeight(200)
        lay.addWidget(self.table, 1)

        btn_box = QHBoxLayout()
        btn_box.addStretch()
        self.btn_cancel = QPushButton("Hủy")
        self.btn_cancel.clicked.connect(self.reject)
        self.btn_apply = QPushButton("Áp dụng đổi tên")
        self.btn_apply.setObjectName("primaryButton")
        self.btn_apply.clicked.connect(self.accept)
        btn_box.addWidget(self.btn_cancel)
        btn_box.addWidget(self.btn_apply)
        lay.addLayout(btn_box)

    def _update_preview(self):
        prefix = self.txt_prefix.text()
        suffix = self.txt_suffix.text()
        find_s = self.txt_find.text()
        rep_s = self.txt_replace.text()
        try:
            start_idx = int(self.txt_start_num.text().strip())
        except ValueError:
            start_idx = 1

        for row, it in enumerate(self.target_items):
            orig = it.text(0)
            name_no_ext, ext = os.path.splitext(orig)
            cand = name_no_ext
            if find_s:
                cand = cand.replace(find_s, rep_s)
            num_str = f"{start_idx + row:02d}"
            new_n = f"{prefix}{cand}_{num_str}{suffix}{ext}" if prefix or suffix or self.txt_start_num.text() != "" else f"{cand}{ext}"
            self.table.setItem(row, 0, QTableWidgetItem(orig))
            self.table.setItem(row, 1, QTableWidgetItem(new_n))

    def get_new_names(self) -> list[str]:
        return [self.table.item(r, 1).text() for r in range(self.table.rowCount())]


class FileQueuePanel(QWidget):
    switch_to_caption_requested = Signal()
    file_selected = Signal(str)
    add_to_timeline_requested = Signal(list)
    insert_at_playhead_requested = Signal(list)
    create_sequence_requested = Signal(list)
    media_info_requested = Signal(str)
    caption_open_requested = Signal(str, str)       # (file phụ đề, media nguồn)
    caption_to_timeline_requested = Signal(str, bool, str)  # (file phụ đề, tạo track mới?, vị trí: ""|"from_start"|"from_playhead")
    regenerate_requested = Signal(list)
    queue_state_changed = Signal()
    tree_structure_changed = Signal(list)

    def __init__(self, queue_manager: QueueManager, parent=None):
        super().__init__(parent)
        self._is_running = False
        self.vm = FileQueueViewModel(queue_manager=queue_manager, parent=self)
        self._build_ui()
        self._bind_signals()

    def _build_ui(self):
        # Nút icon dùng style chung QPushButton#actionBtn trong theme.py

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # 1. Div Toolbar Chứa Buttons
        self.toolbar_frame = QFrame(self)
        self.toolbar_frame.setProperty("class", "studio-toolbar")
        self.toolbar_frame.setFixedHeight(42)

        btn_bar = QHBoxLayout(self.toolbar_frame)
        btn_bar.setContentsMargins(16, 0, 16, 0)
        btn_bar.setSpacing(8)

        # --- LEFT TOOLBOX: Thêm, Gom nhóm, Sắp xếp ---
        self.btn_add = QPushButton(self.toolbar_frame)
        self.btn_add.setObjectName("actionBtn")
        self.btn_add.setFixedSize(32, 32)
        self.btn_add.setToolTip("Thêm Media (Ctrl+O)")
        self.btn_add.clicked.connect(self._action_add_files)

        self.btn_group = QPushButton(self.toolbar_frame)
        self.btn_group.setObjectName("actionBtn")
        self.btn_group.setFixedSize(32, 32)
        self.btn_group.setToolTip("Gom nhóm Bin (Ctrl+G)")
        self.btn_group.clicked.connect(self.group_selected_items)

        self.btn_sort = QPushButton(self.toolbar_frame)
        self.btn_sort.setObjectName("actionBtn")
        self.btn_sort.setFixedSize(32, 32)
        self.btn_sort.setToolTip("Sắp xếp")
        self.btn_sort.clicked.connect(self._show_sort_menu)

        self.sort_menu = QMenu(self)
        self._current_sort_mode = "Tên A → Z"
        sort_options = [
            "Tên A → Z",
            "Tên Z → A",
            "Sửa đổi: Mới nhất",
            "Sửa đổi: Cũ nhất",
            "Dung lượng: Lớn → Nhỏ",
            "Dung lượng: Nhỏ → Lớn"
        ]
        for opt in sort_options:
            act = self.sort_menu.addAction(opt)
            act.triggered.connect(lambda checked=False, text=opt: self._apply_sort(text))

        btn_bar.addWidget(ToolGroup(self.btn_add, self.btn_group, self.btn_sort, parent=self.toolbar_frame))

        # Ô tìm kiếm nằm cùng hàng giữa cụm công cụ trái và nút Xoá phải
        self.txt_search = QLineEdit(self.toolbar_frame)
        self.txt_search.setObjectName("mediaPoolSearch")
        self.txt_search.setPlaceholderText("Tìm media...")
        self.txt_search.setClearButtonEnabled(True)
        self.txt_search.setFixedHeight(32)
        btn_bar.addWidget(self.txt_search, 1)

        # Xoá đứng riêng sát mép phải: tránh bấm nhầm cạnh nút thường
        self.btn_delete = QPushButton(self.toolbar_frame)
        self.btn_delete.setObjectName("actionBtn")
        self.btn_delete.setFixedSize(32, 32)
        self.btn_delete.setToolTip("Xoá khỏi Pool (Delete)")
        self.btn_delete.clicked.connect(self.handle_smart_delete)
        btn_bar.addWidget(self.btn_delete)
        layout.addWidget(self.toolbar_frame)

        # 2. Asset Tree Table tiếp giáp trực tiếp bên dưới
        self.tree_widget = AssetTreeWidget(queue_manager=self.vm.queue_manager, parent=self)
        self.tree_widget.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree_widget.customContextMenuRequested.connect(self._show_queue_context_menu)
        self.txt_search.textChanged.connect(self.tree_widget.filter_items)
        # Đổi tên hàng loạt / tên dự án mở thành thẻ ngay trên Media Pool (không popup)
        from src.ui.components.inline_card import InlineCard
        self.inline_card = InlineCard(self)
        layout.addWidget(self.inline_card)
        layout.addWidget(self.tree_widget, 1)

        self._refresh_toolbar_icons()
        theme.theme_changed.connect(self._on_theme_changed)
        self.destroyed.connect(self._disconnect_theme_signal)

    def _refresh_toolbar_icons(self):
        self.btn_add.setIcon(get_icon("file_plus", "text_secondary", 16))
        self.btn_group.setIcon(get_icon("folder_open", "text_secondary", 16))
        self.btn_sort.setIcon(get_icon("sliders", "text_secondary", 16))
        self.btn_delete.setIcon(get_icon("trash", "text_secondary", 15))

    def _on_theme_changed(self, _mode: str):
        self._refresh_toolbar_icons()

    def _disconnect_theme_signal(self):
        try:
            theme.theme_changed.disconnect(self._on_theme_changed)
        except (RuntimeError, TypeError):
            pass

    def _bind_signals(self):
        self.vm.queue_manager.signals.file_added.connect(self._on_item_added)
        self.vm.queue_manager.signals.file_removed.connect(self._on_item_removed)
        self.vm.queue_manager.signals.queue_cleared.connect(self._on_queue_cleared)
        self.vm.queue_manager.signals.override_updated.connect(self.tree_widget.update_override)
        self.tree_widget.file_selected.connect(self.file_selected.emit)
        self.tree_widget.caption_activated.connect(self.caption_open_requested.emit)
        self.tree_widget.external_files_dropped.connect(self.import_paths)
        self.tree_widget.import_requested.connect(self._action_add_files)
        self.tree_widget.itemSelectionChanged.connect(self._update_control_states)
        self.tree_widget.tree_structure_changed.connect(self.tree_structure_changed.emit)
        self._update_control_states()

    def _apply_sort(self, sort_mode: str):
        self._current_sort_mode = sort_mode
        self.tree_widget.sort_tree(sort_mode)

    def _on_item_added(self, path: str, name: str):
        self.tree_widget.add_file_item(path, name)
        self.tree_widget.sort_tree(getattr(self, "_current_sort_mode", "Tên A → Z"))
        self._update_control_states()

    def _on_item_removed(self, path: str):
        self.tree_widget.remove_file_item(path)
        self._update_control_states()

    def _on_queue_cleared(self):
        self.tree_widget.clear_all_items()
        self._update_control_states()

    def _update_control_states(self):
        total = len(self.tree_widget.queue_items)
        selected = self.tree_widget.selectedItems()
        valid_sel = [it for it in selected if it.data(0, Qt.UserRole)]
        state = QueueStatePolicy.evaluate(
            total_files=total,
            selected_file_count=len(valid_sel),
            is_running=self._is_running
        )
        self.btn_add.setEnabled(state.can_add)
        # Nút xoá theo đúng vùng chọn: không chọn gì thì mờ (không còn "xoá toàn bộ")
        n_del = sum(len(x) for x in self._delete_targets())
        self.btn_delete.setEnabled(n_del > 0 and not self._is_running)
        self.btn_delete.setToolTip(f"Xoá {n_del} mục đang chọn khỏi Pool [Delete]" if n_del
                                   else "Chọn clip, nhóm hoặc phụ đề để xoá khỏi Pool")
        self.btn_group.setEnabled(state.can_group)
        self.btn_group.setToolTip(state.group_tooltip)
        self.btn_sort.setEnabled(state.can_sort)
        self.btn_sort.setToolTip(state.sort_tooltip)
        self.queue_state_changed.emit()

    def get_ordered_audio_paths(self, only_selected: bool = False) -> list[dict]:
        """Duyệt Media Pool theo thứ tự hiển thị (chỉ clip đang chọn khi only_selected)."""
        tasks = []
        raw_items = self.tree_widget.get_ordered_audio_paths(only_selected=only_selected)
        for item in raw_items:
            if isinstance(item, dict):
                tasks.append({"path": item["path"]})
            elif isinstance(item, str):
                tasks.append({"path": item})
        return tasks

    def set_file_status(self, audio_path: str, status_code: str, detail: str | None = None):
        self.tree_widget.set_file_status(audio_path, status_code, detail)

    def reset_all_status(self):
        self.tree_widget.reset_all_statuses()
        self._update_control_states()

    def set_running_lock(self, is_running: bool):
        self._is_running = is_running
        self.btn_add.setEnabled(not is_running)
        self.btn_delete.setEnabled(not is_running)
        self.btn_group.setEnabled(not is_running)
        self.btn_sort.setEnabled(not is_running)
        self._update_control_states()

    def import_paths(self, paths: list[str]) -> tuple[list[str], list[str]]:
        """Nạp file từ ngoài vào Media Pool O(K + N): lọc đúng định dạng Video/Audio & Phụ đề (.srt/.vtt)."""
        from src.core.queue_manager import SUPPORTED_AUDIO_EXTENSIONS
        from src.ui.components.asset_tree_widget import CAPTION_EXTS
        media_paths: list[str] = []
        caption_paths: list[str] = []
        seen: set[str] = set()

        def _classify(fp: str):
            norm = os.path.normcase(os.path.normpath(fp))
            if norm in seen:
                return
            seen.add(norm)
            low = fp.lower()
            ext = os.path.splitext(low)[1]
            if ext in CAPTION_EXTS:
                caption_paths.append(fp)
            elif low.endswith(SUPPORTED_AUDIO_EXTENSIONS):
                media_paths.append(fp)

        for raw in paths:
            p = AssetService.clean_unicode_path(raw)
            if os.path.isdir(p):
                for root, _dirs, files in os.walk(p):
                    for fn in sorted(files):
                        _classify(os.path.join(root, fn))
            elif os.path.isfile(p):
                _classify(p)

        if media_paths:
            self.vm.add_dropped_paths(media_paths)
        added_caps = self.tree_widget.add_caption_files(caption_paths) if caption_paths else 0
        if added_caps:
            self._update_control_states()
            if not media_paths:
                event_bus.notify.emit("info", f"Đã nạp {added_caps} tệp phụ đề vào Media Pool.", 1800)
        return media_paths, caption_paths

    def _action_add_files(self):
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "Chọn Video / Audio / Phụ đề vào Media Pool",
            "",
            "Tài nguyên dự án (*.mp4 *.mkv *.mov *.avi *.webm *.mp3 *.wav *.m4a *.flac *.srt *.vtt);;Tất cả (*.*)",
        )
        if files:
            self.import_paths(files)

    def _show_sort_menu(self):
        self.sort_menu.exec_(self.btn_sort.mapToGlobal(self.btn_sort.rect().bottomLeft()))

    def group_selected_items(self):
        if self._is_running: return
        selected = self.tree_widget.ordered_selected_items()
        valid_items = [it for it in selected if it.data(0, Qt.UserRole)]
        if self.vm.validate_group_creation(len(valid_items), "Bin mới"):
            group = self.tree_widget.create_group("Bin mới", valid_items)
            self.vm.notify_group_created("Bin mới", len(valid_items))
            self.tree_widget.rename_inline(group)

    def _action_ungroup_selected(self):
        if self._is_running: return
        selected = self.tree_widget.ordered_selected_items()
        group_items = [it for it in selected if not it.data(0, Qt.UserRole) and not self.tree_widget.is_special(it)]
        if group_items:
            self.tree_widget.ungroup_items(group_items)
            self.vm.notify_ungrouped()

    def _delete_targets(self) -> tuple[list[str], list[str], list[tuple[str, str]]]:
        """
        Mục đang chọn sẽ bị xoá: (clip - gồm mọi clip trong nhóm đang chọn, phụ đề nạp độc lập, (phụ đề, media) của
        phụ đề kèm media). Chỉ theo vùng chọn (bấm, Ctrl/Shift, quét khung) như Premiere.
        """
        from src.ui.components.asset_tree_widget import ROLE_KIND, ROLE_REF, KIND_CAP
        paths, standalone, sidecars = [], [], []
        for it in self.tree_widget.ordered_selected_items():
            if it.data(0, ROLE_KIND) == KIND_CAP:
                ref = it.data(0, ROLE_REF)
                if isinstance(ref, (tuple, list)) and ref:
                    if self.tree_widget.is_standalone_caption(ref[0]):
                        standalone.append(ref[0])
                    elif len(ref) > 1 and ref[1]:
                        sidecars.append((ref[0], ref[1]))
            elif self.tree_widget.is_special(it):
                continue
            elif it.data(0, Qt.UserRole):
                paths.append(it.data(0, Qt.UserRole))
            else:  # Nhóm (bin): xoá cả các clip bên trong
                paths += [it.child(c).data(0, Qt.UserRole) for c in range(it.childCount()) if it.child(c).data(0, Qt.UserRole)]
        paths = list(dict.fromkeys(paths))
        # Clip bị xoá thì phụ đề kèm nó tự biến mất khỏi Pool, không cần gỡ riêng
        sidecars = [(s, m) for s, m in dict.fromkeys(sidecars) if m not in paths]
        return paths, list(dict.fromkeys(standalone)), sidecars

    def handle_smart_delete(self):
        """Delete / nút thùng rác: chỉ xoá mục đang chọn; không chọn gì thì không làm gì (trước đây hỏi xoá cả Pool)."""
        if self._is_running:
            return
        paths, standalone, sidecars = self._delete_targets()
        if not (paths or standalone or sidecars):
            return
        if paths:
            self.vm.remove_files(paths)
        for cp in standalone:
            self.tree_widget.remove_caption_file(cp)
        for srt, media in sidecars:
            # Phụ đề kèm media: gỡ khỏi media, file trên đĩa giữ nguyên (tạo phụ đề vùng sau đó không nạp lại phụ đề cũ)
            self.vm.queue_manager.detach_caption(media, srt)
        if sidecars:
            self.tree_widget.refresh_caption_bin()
            self.tree_widget.reset_all_statuses()
            event_bus.notify.emit("info", f"Đã gỡ {len(sidecars)} phụ đề khỏi Pool (file trên đĩa giữ nguyên).", 2500)
        self._update_control_states()

    def _action_merge_selected_audio(self):
        if self._is_running: return
        selected = self.tree_widget.ordered_selected_items()
        file_items = [it for it in selected if it.data(0, Qt.UserRole)]
        paths = [it.data(0, Qt.UserRole) for it in file_items]
        if len(paths) < 2:
            event_bus.notify.emit("warning", "Vui lòng chọn ít nhất 2 clip để gộp (Merge)!", 2500)
            return
        first_dir = os.path.dirname(paths[0])
        default_out = os.path.join(first_dir, "merged_clip.wav")
        save_path, _ = QFileDialog.getSaveFileName(
            self, "Lưu clip âm thanh gộp", default_out, "WAV Audio (*.wav);;All Files (*.*)"
        )
        if not save_path: return
        import shutil
        from src.audio import media_io
        from src.ui.background import run_in_background

        def merge() -> bool:
            # Giải mã toàn bộ clip mất nhiều giây với video dài: chạy nền
            merged_temp = media_io.concatenate_audio_files(paths)
            if not merged_temp or not os.path.exists(merged_temp):
                return False
            shutil.copy2(merged_temp, save_path)
            return True

        def done(ok: bool):
            if ok:
                self.vm.add_dropped_paths([save_path])
                event_bus.notify.emit("success", f"Đã gộp thành công {len(paths)} clip: {os.path.basename(save_path)}", 3500)
            else:
                QMessageBox.critical(self, "Lỗi gộp clip", "Không thể gộp các clip đã chọn.")

        event_bus.notify.emit("info", f"Đang gộp {len(paths)} clip...", 2000)
        run_in_background(merge, done, lambda e: QMessageBox.critical(self, "Lỗi gộp clip", f"Không thể gộp:\n{e}"))

    def _action_relink_selected(self):
        selected = self.tree_widget.ordered_selected_items()
        file_items = [it for it in selected if it.data(0, Qt.UserRole)]
        paths = [it.data(0, Qt.UserRole) for it in file_items]
        if not paths:
            all_ordered = self.tree_widget.get_ordered_audio_paths()
            paths = [it["path"] if isinstance(it, dict) else str(it) for it in all_ordered]
        missing = [p for p in paths if not os.path.exists(p)]
        if not missing:
            event_bus.notify.emit("info", "Tất cả các clip đều Online (Tồn tại đầy đủ).", 2000)
            return
        target_dir = QFileDialog.getExistingDirectory(
            self, f"Chọn thư mục mới để khôi phục {len(missing)} clip Offline"
        )
        if not target_dir: return
        relinked = AssetService.relink_missing_files(missing, target_dir)
        if relinked:
            self.tree_widget.apply_relink_mapping(relinked)
            event_bus.notify.emit("success", f"Đã khôi phục liên kết thành công {len(relinked)}/{len(missing)} clip!", 3500)
        else:
            QMessageBox.warning(self, "Không tìm thấy", "Không tìm thấy tệp trùng tên trong thư mục được chọn.")

    def _open_batch_rename_dialog(self):
        selected = self.tree_widget.ordered_selected_items()
        file_items = [it for it in selected if it.data(0, Qt.UserRole)]
        if not file_items:
            event_bus.notify.emit("warning", "Vui lòng chọn ít nhất 1 clip để đổi tên hàng loạt.", 2000)
            return
        diag = BatchRenameDialog(file_items, self)
        self.inline_card.present(diag, on_accept=lambda d: self._apply_batch_rename(file_items, d.get_new_names()))

    def _apply_batch_rename(self, file_items: list, new_names: list):
        self.tree_widget.history.save_snapshot(self.tree_widget._export_tree_state())
        for it, new_n in zip(file_items, new_names):
            if new_n.strip():
                it.setText(0, new_n.strip())
        self.tree_widget.notify_structure_changed()
        event_bus.notify.emit("success", f"Đã cập nhật tên cho {len(file_items)} clip!", 2500)

    def _action_dispatch_autoedit(self, paths: list[str]):
        if not paths: return
        overrides = self.vm.queue_manager.get_overrides()
        has_sub, sub_file = AssetService.has_valid_subtitles(paths[0], overrides)
        srt_text = ""
        if has_sub and sub_file:
            try:
                with open(sub_file, "r", encoding="utf-8-sig", errors="replace") as f:
                    srt_text = f.read()
            except Exception:
                pass
        event_bus.dispatch_to_autoedit.emit(paths, srt_text)

    def _show_special_menu(self, item, pos):
        """Menu cho tài nguyên Phụ đề nằm cùng cấp trong Media Pool."""
        from src.ui.components.asset_tree_widget import ROLE_KIND, ROLE_REF, KIND_CAP
        kind = item.data(0, ROLE_KIND)
        menu = QMenu(self)
        if kind == KIND_CAP:
            srt, media = item.data(0, ROLE_REF)
            tl_sub = menu.addMenu(get_icon("plus", "#48484a"), "Đưa lên Timeline")
            tl_sub.addAction(
                "Tạo track phụ đề mới (C+) · Từ đầu (00:00)",
                lambda s=srt: self.caption_to_timeline_requested.emit(s, True, "from_start"),
            )
            tl_sub.addAction(
                "Tạo track phụ đề mới (C+) · Từ Playhead",
                lambda s=srt: self.caption_to_timeline_requested.emit(s, True, "from_playhead"),
            )
            tl_sub.addSeparator()
            tl_sub.addAction(
                "Nạp vào track phụ đề đang chọn · Từ đầu (00:00)",
                lambda s=srt: self.caption_to_timeline_requested.emit(s, False, "from_start"),
            )
            tl_sub.addAction(
                "Nạp vào track phụ đề đang chọn · Từ Playhead",
                lambda s=srt: self.caption_to_timeline_requested.emit(s, False, "from_playhead"),
            )
            menu.addAction(get_icon("file_text", "#48484a"), "Mở trong trình biên tập", lambda s=srt, m=media: self.caption_open_requested.emit(s, m))
            menu.addSeparator()
            menu.addAction(get_icon("folder", "#48484a"), "Mở thư mục chứa tệp", lambda s=srt: open_directory(s))
            menu.addAction(get_icon("copy", "#48484a"), "Sao chép đường dẫn", lambda s=srt: QApplication.clipboard().setText(s))
            menu.addSeparator()
            act_del = menu.addAction(get_icon("trash", "#48484a"), "Xoá khỏi Pool\tDelete", self.handle_smart_delete)
            if not self.tree_widget.is_standalone_caption(srt):
                act_del.setToolTip("Gỡ phụ đề khỏi media; file trên đĩa giữ nguyên")
        if not menu.isEmpty():
            menu.exec_(self.tree_widget.viewport().mapToGlobal(pos))

    def _add_language_menu(self, menu, paths: list[str]):
        """Ngôn ngữ của clip: Whisper chỉ nghe một ngôn ngữ mỗi lần chạy, đánh dấu trước để mỗi clip được nhận dạng đúng."""
        from src.core.types import LANGUAGES, LANGUAGE_MULTI, LANGUAGE_AUTO_VAD
        current = {self.tree_widget.get_language(p) for p in paths}
        sub = menu.addMenu(get_icon("globe", "#48484a"), "Ngôn ngữ")
        seen = set()
        options = (
            [
                ("Theo cài đặt chung", None),
                ("Tự động đa ngôn ngữ (VAD)", LANGUAGE_AUTO_VAD),
                ("Tự động từng đoạn (30s)", LANGUAGE_MULTI),
            ]
            + [(k, v) for k, v in LANGUAGES.items() if v]
        )
        for label, code in options:
            if code in seen:
                continue
            seen.add(code)
            act = sub.addAction(label, lambda c=code: self.tree_widget.set_language(paths, c))
            act.setCheckable(True)
            act.setChecked(current == {code})

    def _show_queue_context_menu(self, pos):
        if self._is_running:
            return
        item_at_pos = self.tree_widget.itemAt(pos)
        if not item_at_pos:
            menu = QMenu(self)
            menu.addAction(get_icon("file_plus", "#48484a"), "Nhập Media...\tCtrl+O", self._action_add_files)
            all_paths = [t["path"] for t in self.get_ordered_audio_paths()]
            has_offline = any(not os.path.exists(p) for p in all_paths)
            act_rel = menu.addAction(
                get_icon("link", "#48484a"),
                "Tìm tệp mất (Relink)..." if has_offline else "Tìm tệp mất (tất cả Online)",
                self._action_relink_selected,
            )
            act_rel.setEnabled(has_offline)
            menu.addAction(get_icon("refresh-cw", "#48484a"), "Làm mới Phụ đề", self.tree_widget.refresh_caption_bin)
            menu.exec_(self.tree_widget.viewport().mapToGlobal(pos))
            return

        if self.tree_widget.is_special(item_at_pos):
            if not item_at_pos.isSelected():
                self.tree_widget.clearSelection()
                item_at_pos.setSelected(True)
            self._show_special_menu(item_at_pos, pos)
            return
        is_group_clicked = (item_at_pos.data(0, Qt.UserRole) is None)
        if is_group_clicked or not item_at_pos.isSelected():
            self.tree_widget.clearSelection()
            item_at_pos.setSelected(True)
            self.tree_widget.setCurrentItem(item_at_pos)
        items = self.tree_widget.ordered_selected_items()
        if not items:
            return

        menu = QMenu(self)
        file_items = [it for it in items if it.data(0, Qt.UserRole)]
        group_items = [it for it in items if not it.data(0, Qt.UserRole) and not self.tree_widget.is_special(it)]
        paths = [it.data(0, Qt.UserRole) for it in file_items]
        regen_paths = list(paths)
        for g in group_items:
            regen_paths += [g.child(i).data(0, Qt.UserRole) for i in range(g.childCount()) if g.child(i).data(0, Qt.UserRole)]
        tree_order = [t["path"] for t in self.get_ordered_audio_paths()]
        regen_paths = sorted(dict.fromkeys(regen_paths), key=lambda p: tree_order.index(p) if p in tree_order else len(tree_order))

        seq_paths = list(regen_paths)
        if seq_paths:
            tl_sub = menu.addMenu(get_icon("plus", "#48484a"), "Đưa lên Timeline")
            tl_sub.addAction("Nối cuối Timeline", lambda p=seq_paths: self.add_to_timeline_requested.emit(p))
            tl_sub.addAction("Chèn tại Playhead", lambda p=seq_paths: self.insert_at_playhead_requested.emit(p))
            tl_sub.addSeparator()
            tl_sub.addAction("Tạo Sequence mới", lambda p=seq_paths: self.create_sequence_requested.emit(p))

            regen_label = "Tạo phụ đề" if len(seq_paths) == 1 else f"Tạo phụ đề ({len(seq_paths)} clip)"
            menu.addAction(get_icon("sparkles", "#48484a"), regen_label, lambda p=seq_paths: self.regenerate_requested.emit(p))
            self._add_language_menu(menu, seq_paths)
            menu.addSeparator()

        if file_items or seq_paths:
            manage_sub = menu.addMenu(get_icon("sliders", "#48484a"), "Quản lý tệp")
            if not is_group_clicked and file_items:
                manage_sub.addAction(get_icon("edit", "#48484a"), "Đổi tên hàng loạt...", self._open_batch_rename_dialog)
            has_offline = any(not os.path.exists(p) for p in seq_paths)
            act_relink = manage_sub.addAction(
                get_icon("link", "#48484a"),
                "Tìm tệp mất (Relink)..." if has_offline else "Tìm tệp mất (Online)",
                self._action_relink_selected,
            )
            act_relink.setEnabled(has_offline)
            act_merge = manage_sub.addAction(
                get_icon("layers", "#48484a"),
                "Gộp Audio..." if len(file_items) >= 2 else "Gộp Audio (chọn ≥ 2 clip)",
                self._action_merge_selected_audio,
            )
            act_merge.setEnabled(not is_group_clicked and len(file_items) >= 2)
            if not is_group_clicked and len(paths) == 1:
                manage_sub.addSeparator()
                manage_sub.addAction(get_icon("info", "#48484a"), "Thông tin Media", lambda p=paths[0]: self.media_info_requested.emit(p))

        if not is_group_clicked and file_items:
            menu.addAction(get_icon("folder", "#48484a"), "Mở thư mục", lambda p=paths[0]: open_directory(p))
            menu.addAction(get_icon("copy", "#48484a"), "Sao chép đường dẫn", lambda p=paths[0]: (
                QApplication.clipboard().setText(p),
                event_bus.notify.emit("info", "Đã sao chép đường dẫn.", 1500),
            ))

        menu.addSeparator()
        if not is_group_clicked and file_items:
            menu.addAction(get_icon("folder-plus", "#48484a"), f"Gom nhóm ({len(file_items)} clip)\tCtrl+G", self.group_selected_items)
        if group_items:
            menu.addAction(get_icon("folder-minus", "#48484a"), "Rã nhóm\tCtrl+Shift+G", lambda: (
                self.tree_widget.ungroup_items(group_items),
                self.vm.notify_ungrouped(),
            ))
        menu.addAction(get_icon("trash", "#48484a"), "Xoá khỏi Pool\tDelete", self.handle_smart_delete)

        if not menu.isEmpty():
            menu.exec_(self.tree_widget.viewport().mapToGlobal(pos))
