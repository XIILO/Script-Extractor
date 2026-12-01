# -*- coding: utf-8 -*-
from PySide6.QtWidgets import QFrame, QHBoxLayout, QPushButton, QMenu
from PySide6.QtCore import Signal
from src.ui.icons import get_icon
from src.ui.components.tool_group import ToolGroup


class ScriptEditorToolbar(QFrame):
    """Thanh Toolbar điều khiển kịch bản (Apple NLE Pro Header Bar) 42px."""

    export_requested = Signal()
    open_file_requested = Signal()
    link_source_requested = Signal()
    snap_requested = Signal()
    rechunk_requested = Signal()
    case_transform_requested = Signal(str)
    clean_fillers_requested = Signal()
    toggle_metadata_requested = Signal()
    restore_original_requested = Signal()
    send_autoedit_requested = Signal()
    find_replace_requested = Signal()
    toggle_view_requested = Signal()
    sync_timeline_toggled = Signal(bool)
    eject_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setProperty("class", "studio-toolbar")
        self.setFixedHeight(42)
        self._has_content = False
        self._show_metadata = False
        self._sc_labels: dict[str, str] = {}
        self.scope_info_provider = None
        self._build_ui()
        self.apply_shortcuts()

    def _build_ui(self):
        # Base styling cho các nút Action chuẩn macOS / Resolve flat design
        # Nút icon dùng style chung QPushButton#actionBtn trong theme.py

        toolbar = QHBoxLayout(self)
        toolbar.setContentsMargins(16, 0, 16, 0)
        toolbar.setSpacing(8)

        # --- [LEFT TOOLBOX: Workspace Actions] ---
        self.btn_file_menu = QPushButton(self)
        self.btn_file_menu.setObjectName("actionBtn")
        self.btn_file_menu.setIcon(get_icon("file_text", "#48484a", 16))
        self.btn_file_menu.setFixedSize(32, 32)
        self.btn_file_menu.setToolTip("Thao tác Tệp kịch bản (Lưu, Mở, Xuất...)")
        self.btn_file_menu.clicked.connect(self._show_file_menu)

        self.btn_format_menu = QPushButton(self)
        self.btn_format_menu.setObjectName("actionBtn")
        self.btn_format_menu.setIcon(get_icon("type", "#48484a", 16))
        self.btn_format_menu.setFixedSize(32, 32)
        self.btn_format_menu.setToolTip("Định dạng & Tái cấu trúc phụ đề (Re-chunk, Snap, Viết hoa, Dọn từ đệm...)")
        self.btn_format_menu.clicked.connect(self._show_format_menu)

        self.btn_find_rep = QPushButton(self)
        self.btn_find_rep.setObjectName("actionBtn")
        self.btn_find_rep.setIcon(get_icon("search", "#48484a", 15))
        self.btn_find_rep.setFixedSize(32, 32)
        self.btn_find_rep.setToolTip("Tìm và Thay thế (Ctrl+F)")
        self.btn_find_rep.clicked.connect(self.find_replace_requested.emit)

        toolbar.addWidget(ToolGroup(self.btn_file_menu, self.btn_format_menu, self.btn_find_rep, parent=self))
        toolbar.addStretch(1)

        # --- [RIGHT TOOLBOX: Pipeline & UI Actions] ---
        right_layout = QHBoxLayout()
        right_layout.setSpacing(8)

        self.btn_send_autoedit = QPushButton("Dựng tự động", self)
        self.btn_send_autoedit.hide()

        self.btn_sync_timeline = QPushButton(self)
        self.btn_sync_timeline.setObjectName("actionBtn")
        self.btn_sync_timeline.setCheckable(True)
        self.btn_sync_timeline.setChecked(True)
        self.btn_sync_timeline.setFixedSize(32, 32)
        self.btn_sync_timeline.setStyleSheet(
            "QPushButton#actionBtn:checked { background-color: @{primary_container}; }"
            "QPushButton#actionBtn:checked:hover { background-color: @{surface_high}; }"
        )
        self.btn_sync_timeline.toggled.connect(self._on_sync_toggled)

        self.btn_toggle_view = QPushButton(self)
        self.btn_toggle_view.setObjectName("actionBtn")
        self.btn_toggle_view.setIcon(get_icon("eye", "#48484a", 16))
        self.btn_toggle_view.setFixedSize(32, 32)
        self.btn_toggle_view.setToolTip("Chuyển chế độ Khối / Soạn thảo Văn bản (Ctrl+Alt+T)")
        self.btn_toggle_view.clicked.connect(self.toggle_view_requested.emit)
        right_layout.addWidget(ToolGroup(self.btn_sync_timeline, self.btn_toggle_view, parent=self))

        self.btn_eject = QPushButton(self)
        self.btn_eject.setObjectName("actionBtn")
        self.btn_eject.setIcon(get_icon("trash", "text_secondary", 15))
        self.btn_eject.setFixedSize(32, 32)
        self.btn_eject.setToolTip("Đóng kịch bản hiện tại (Ctrl+W)")
        self.btn_eject.clicked.connect(self.eject_requested.emit)
        # Đóng kịch bản đứng riêng ngoài cụm, sát mép phải: tránh bấm nhầm
        right_layout.addWidget(self.btn_eject)

        toolbar.addLayout(right_layout)

    def apply_shortcuts(self, shortcuts: dict[str, str] | None = None):
        from src.core.system_settings import SystemSettingsManager, DEFAULT_SHORTCUTS
        sc = shortcuts if shortcuts is not None else SystemSettingsManager().settings.shortcuts
        for key in ("find_or_speed", "toggle_editor_mode", "close_script", "save_as_script", "open_script", "toggle_metadata"):
            self._sc_labels[key] = sc.get(key) or DEFAULT_SHORTCUTS[key]
        self.update_states(self._has_content, self._show_metadata)

    def update_states(self, has_content: bool, show_metadata: bool):
        self._has_content = has_content
        self._show_metadata = show_metadata
        empty_tip = "Chưa có kịch bản nào được mở trong trình biên tập"
        find_key = self._sc_labels.get("find_or_speed", "Ctrl+F")
        mode_key = self._sc_labels.get("toggle_editor_mode", "Ctrl+Alt+T")
        close_key = self._sc_labels.get("close_script", "Ctrl+W")

        self.btn_format_menu.setEnabled(has_content)
        self.btn_format_menu.setToolTip("Định dạng & Tái cấu trúc phụ đề (Re-chunk, Snap, Viết hoa...)" if has_content else empty_tip)
        self.btn_send_autoedit.setEnabled(has_content)
        self.btn_find_rep.setEnabled(has_content)
        self.btn_find_rep.setToolTip(f"Tìm và Thay thế ({find_key})" if has_content else empty_tip)
        self.btn_toggle_view.setEnabled(has_content)
        self.btn_toggle_view.setToolTip(f"Chuyển chế độ Khối / Soạn thảo Văn bản ({mode_key})" if has_content else empty_tip)
        self.btn_sync_timeline.setEnabled(has_content)
        self._refresh_sync_button(self.btn_sync_timeline.isChecked())
        self.btn_eject.setEnabled(has_content)
        self.btn_eject.setToolTip(f"Đóng kịch bản hiện tại ({close_key})" if has_content else empty_tip)

    def _refresh_sync_button(self, checked: bool):
        color = "primary" if checked else "#48484a"
        self.btn_sync_timeline.setIcon(get_icon("link", color, 15))
        if self._has_content:
            state = "Đang bật: tự cuộn & chọn khối theo Timeline" if checked else "Đang tắt: bấm để đồng bộ lại với Timeline"
            self.btn_sync_timeline.setToolTip(f"Đồng bộ phụ đề Timeline ↔ Kịch bản ({state})")
        else:
            self.btn_sync_timeline.setToolTip("Chưa có kịch bản nào được mở trong trình biên tập")

    def _on_sync_toggled(self, checked: bool):
        self._refresh_sync_button(checked)
        self.sync_timeline_toggled.emit(checked)

    def _show_file_menu(self):
        from src.core.system_settings import SystemSettingsManager, DEFAULT_SHORTCUTS
        sc = SystemSettingsManager().settings.shortcuts
        save_key = sc.get("save_as_script") or DEFAULT_SHORTCUTS["save_as_script"]
        open_key = sc.get("open_script") or DEFAULT_SHORTCUTS["open_script"]
        menu = QMenu(self)
        act_export = menu.addAction(get_icon("save", "#48484a"), f"Xuất...\t{save_key}", self.export_requested.emit)
        act_export.setEnabled(self._has_content)
        menu.addSeparator()
        menu.addAction(get_icon("folder", "#48484a"), f"Mở tệp...\t{open_key}", self.open_file_requested.emit)
        act_link = menu.addAction(get_icon("link", "#48484a"), "Liên kết nguồn...", self.link_source_requested.emit)
        act_link.setEnabled(self._has_content)
        menu.exec_(self.btn_file_menu.mapToGlobal(self.btn_file_menu.rect().bottomLeft()))

    def _show_format_menu(self):
        from src.core.system_settings import SystemSettingsManager, DEFAULT_SHORTCUTS
        sc = SystemSettingsManager().settings.shortcuts
        meta_key = sc.get("toggle_metadata") or DEFAULT_SHORTCUTS["toggle_metadata"]
        menu = QMenu(self)
        has_content = self._has_content
        scope_label, is_locked = ("Toàn bộ", False)
        if callable(self.scope_info_provider):
            try:
                scope_label, is_locked = self.scope_info_provider()
            except Exception:
                pass
        can_mutate = has_content and not is_locked

        # 1. Timing & Pacing
        act_snap = menu.addAction(get_icon("minimize-2", "#48484a"), "Snap khít", self.snap_requested.emit)
        act_snap.setEnabled(can_mutate)
        act_rechunk = menu.addAction(get_icon("layers", "#48484a"), "Chia lại câu...", self.rechunk_requested.emit)
        act_rechunk.setEnabled(can_mutate)
        menu.addSeparator()

        # 2. Typography
        case_title = f"Kiểu chữ ({scope_label})" if has_content else "Kiểu chữ"
        if is_locked:
            case_title = "Kiểu chữ (đang khoá)"
        case_menu = menu.addMenu(get_icon("type", "#48484a"), case_title)
        case_menu.setEnabled(can_mutate)
        case_menu.addAction("Viết hoa đầu câu", lambda: self.case_transform_requested.emit("sentence"))
        case_menu.addAction("Viết Hoa Từng Từ", lambda: self.case_transform_requested.emit("title"))
        case_menu.addAction("VIẾT HOA", lambda: self.case_transform_requested.emit("upper"))
        case_menu.addAction("viết thường", lambda: self.case_transform_requested.emit("lower"))
        menu.addSeparator()

        # 3. Content Cleaning
        act_filler = menu.addAction(get_icon("wind", "#48484a"), "Dọn từ đệm...", self.clean_fillers_requested.emit)
        act_filler.setEnabled(can_mutate)
        menu.addSeparator()

        # 4. Structure & History
        meta_label = "Ẩn Metadata Header" if self._show_metadata else "Hiện Metadata Header"
        act_meta = menu.addAction(get_icon("code", "#48484a"), f"{meta_label}\t{meta_key}", self.toggle_metadata_requested.emit)
        act_meta.setEnabled(has_content)
        act_restore = menu.addAction(get_icon("rotate-ccw", "#48484a"), "Khôi phục gốc", self.restore_original_requested.emit)
        act_restore.setEnabled(can_mutate)

        menu.exec_(self.btn_format_menu.mapToGlobal(self.btn_format_menu.rect().bottomLeft()))
