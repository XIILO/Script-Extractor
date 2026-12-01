# -*- coding: utf-8 -*-
"""
================================================================================
ENTERPRISE DESIGN PRINCIPLE: CASCADING HIERARCHICAL STUDIO MENU BAR (ICONLESS)
================================================================================
Triết lý thiết kế Menu Bar Studio chuẩn NLE Typography (Text-Only Precision):
- Loại bỏ 100% icon khỏi Menu Bar và Cascading Submenus để đạt độ tinh gọn tối đa.
- Giữ menu cấp 1 cố định, nhất quán, căn lề văn bản hoàn hảo.
- Tự động đồng bộ trạng thái Enabled/Disabled theo ngữ cảnh thời gian thực.
================================================================================
"""
import os
from typing import Callable, Dict, List, Optional
from PySide6.QtWidgets import QMenuBar, QMenu
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtCore import Qt
from src.core.utils import open_directory
from src.services.autoedit import config as autoedit_config


class StudioMenuManager:
    """
    Bộ điều phối Menu Bar phân cấp (Cascading) chuyên nghiệp - Text-Only Edition:
    Cung cấp giao diện menu tinh gọn, trực quan và bảo vệ toàn vẹn phím tắt hệ thống.
    """
    def __init__(self, main_window):
        self.win = main_window
        self.menu_bar: QMenuBar = main_window.menuBar()
        self._current_tab_index: int = 0
        self._init_all_actions()

    def _init_all_actions(self):
        """Khởi tạo toàn bộ các Action hệ thống và gắn trực tiếp vào Window để bảo vệ phím tắt."""
        # --- Dự án (.sesproj) ---
        self.act_new_project = QAction("Dự án mới...", self.win)
        self.act_new_project.triggered.connect(self.win._new_project)
        self.win.addAction(self.act_new_project)

        self.act_open_project = QAction("Mở dự án...", self.win)
        self.act_open_project.triggered.connect(self.win._open_project_dialog)
        self.win.addAction(self.act_open_project)

        self.act_save_project = QAction("Lưu dự án", self.win)
        self.act_save_project.triggered.connect(self.win._save_all)
        self.win.addAction(self.act_save_project)

        self.act_save_project_as = QAction("Lưu dự án thành...", self.win)
        self.act_save_project_as.triggered.connect(lambda: self.win._save_project(save_as=True))
        self.win.addAction(self.act_save_project_as)

        self.act_home = QAction("Về trang chủ", self.win)
        self.act_home.triggered.connect(self.win.show_dashboard)
        self.win.addAction(self.act_home)

        # --- Tệp tin (File Actions) ---
        self.act_add_media = QAction("Thêm tệp Media vào Pool...", self.win)
        self.act_add_media.triggered.connect(self.win._action_add_and_sync_files)
        self.win.addAction(self.act_add_media)

        self.act_open_script = QAction("Mở tệp kịch bản...", self.win)
        self.act_open_script.triggered.connect(lambda: self.win.script_editor_panel._open_file_dialog())
        self.win.addAction(self.act_open_script)

        # Ctrl+S đã thuộc Lưu dự án (kèm phụ đề); mục này chỉ mở hộp thoại xuất ra định dạng khác / nơi khác
        self.act_save_script = QAction("Xuất kịch bản...", self.win)
        self.act_save_script.triggered.connect(lambda: self.win.script_editor_panel._save_file())
        self.win.addAction(self.act_save_script)

        self.act_save_as_script = QAction("Lưu kịch bản thành tệp mới...", self.win)
        self.act_save_as_script.triggered.connect(lambda: self.win.script_editor_panel._save_as_file())
        self.win.addAction(self.act_save_as_script)


        self.act_export_xml = QAction("Xuất Timeline XML...", self.win)
        self.act_export_xml.triggered.connect(lambda: getattr(self.win.auto_edit_panel, "export_xml", lambda: None)())
        self.win.addAction(self.act_export_xml)

        self.act_out_dir = QAction("Mở thư mục kết quả", self.win)
        self.act_out_dir.triggered.connect(self.win._open_output_dir)
        self.win.addAction(self.act_out_dir)

        self.act_close_script = QAction("Đóng kịch bản hiện tại", self.win)
        self.act_close_script.triggered.connect(lambda: self.win.script_editor_panel._eject_script())
        self.win.addAction(self.act_close_script)

        self.act_exit = QAction("Thoát ứng dụng", self.win)
        self.act_exit.triggered.connect(self.win.close)
        self.win.addAction(self.act_exit)

        # --- Chỉnh sửa (Edit Actions) ---
        self.act_undo = QAction("Hoàn tác", self.win)
        self.act_undo.triggered.connect(self.win._handle_context_undo)
        self.win.addAction(self.act_undo)

        self.act_redo = QAction("Làm lại", self.win)
        self.act_redo.triggered.connect(self.win._handle_context_redo)
        self.win.addAction(self.act_redo)

        # Media Pool Submenu Actions
        self.act_group = QAction("Gom clip thành Bins / Nhóm", self.win)
        self.act_group.triggered.connect(lambda: self.win.queue_panel.group_selected_items())
        self.win.addAction(self.act_group)

        self.act_ungroup = QAction("Rã nhóm", self.win)
        self.act_ungroup.triggered.connect(lambda: self.win.queue_panel._action_ungroup_selected())
        self.win.addAction(self.act_ungroup)

        self.act_merge = QAction("Gộp clip đã chọn", self.win)
        self.act_merge.triggered.connect(lambda: self.win.queue_panel._action_merge_selected_audio())
        self.win.addAction(self.act_merge)

        self.act_rename = QAction("Đổi tên hàng loạt...", self.win)
        self.act_rename.triggered.connect(lambda: self.win.queue_panel._open_batch_rename_dialog())
        self.win.addAction(self.act_rename)

        self.act_relink = QAction("Liên kết lại tệp...", self.win)
        self.act_relink.triggered.connect(lambda: self.win.queue_panel._action_relink_selected())
        self.win.addAction(self.act_relink)

        # Script Submenu Actions (phím đi qua eventFilter để không nuốt chữ khi đang soạn thảo)
        self.act_razor = QAction("Cắt tại playhead", self.win)
        self.act_razor.triggered.connect(lambda: self.win.script_editor_panel._action_cut_at_playhead())
        self.win.addAction(self.act_razor)

        self.act_split = QAction("Tách khối tại con trỏ", self.win)
        self.act_split.triggered.connect(lambda: self.win.script_editor_panel._action_split_block())
        self.win.addAction(self.act_split)

        self.act_join = QAction("Gộp khối đã chọn", self.win)
        self.act_join.triggered.connect(lambda: self.win.script_editor_panel._action_merge_blocks())
        self.win.addAction(self.act_join)

        self.act_del_block = QAction("Xóa các khối đang chọn", self.win)
        self.act_del_block.triggered.connect(lambda: self.win.script_editor_panel._action_delete_blocks())
        self.win.addAction(self.act_del_block)

        self.act_find = QAction("Tìm và Thay thế...", self.win)
        self.act_find.triggered.connect(self.win._handle_ctrl_f)
        self.win.addAction(self.act_find)

        self.act_rechunk = QAction("Tái cấu trúc khối...", self.win)
        self.act_rechunk.triggered.connect(lambda: self.win.script_editor_panel._open_rechunk_dialog())
        self.win.addAction(self.act_rechunk)

        self.act_restore_orig = QAction("Khôi phục kịch bản gốc ban đầu", self.win)
        self.act_restore_orig.triggered.connect(lambda: self.win.script_editor_panel._restore_original())
        self.win.addAction(self.act_restore_orig)

        # --- Tác vụ (Tools Actions) ---
        self.act_run_ai = QAction("Trích xuất phụ đề", self.win)
        self.act_run_ai.triggered.connect(self.win._handle_f5_action)
        self.win.addAction(self.act_run_ai)

        self.act_norm_sfx = QAction("Chuẩn hóa toàn bộ SFX", self.win)
        self.act_norm_sfx.triggered.connect(lambda: self.win.audio_panel._batch_normalize_all_sfx())
        self.win.addAction(self.act_norm_sfx)

        self.act_recompute_tl = QAction("Tính toán lại Timeline", self.win)
        self.act_recompute_tl.triggered.connect(self.win._handle_ctrl_r)
        self.win.addAction(self.act_recompute_tl)

        self.act_open_autoedit_out = QAction("Mở thư mục chứa File Dựng", self.win)
        self.act_open_autoedit_out.triggered.connect(lambda: open_directory(autoedit_config.OUTPUT_DIR))
        self.win.addAction(self.act_open_autoedit_out)

        # Cài đặt Premiere Extension 1-Chạm
        self.act_install_premiere = QAction("Cài đặt Extension vào Premiere Pro...", self.win)
        self.act_install_premiere.triggered.connect(self.win._action_install_premiere_extension)
        self.win.addAction(self.act_install_premiere)

        self.act_pref = QAction("Cài đặt Cấu hình AI...", self.win)
        self.act_pref.triggered.connect(self.win._toggle_config_overlay)
        self.win.addAction(self.act_pref)

        # Cài đặt Hệ thống toàn diện (System Settings)
        self.act_sys_settings = QAction("Cài đặt...", self.win)
        self.act_sys_settings.triggered.connect(lambda: self.win._open_system_settings_dialog())
        self.win.addAction(self.act_sys_settings)

        # --- Hiển thị (View Actions) ---
        self.act_toggle_mode = QAction("Chuyển chế độ Khối / Soạn thảo Văn bản", self.win)
        self.act_toggle_mode.triggered.connect(lambda: self.win.script_editor_panel._toggle_editor_view())
        self.win.addAction(self.act_toggle_mode)

        self.act_toggle_meta = QAction("Bật / Tắt Metadata Header", self.win)
        self.act_toggle_meta.triggered.connect(lambda: self.win.script_editor_panel._on_toggle_metadata_clicked())
        self.win.addAction(self.act_toggle_meta)

        self.act_ai_panel = QAction("Bật / Tắt Khung Trợ lý AI", self.win)
        self.act_ai_panel.triggered.connect(self.win._toggle_ai_panel)
        self.win.addAction(self.act_ai_panel)

        self._action_base_texts: Dict[QAction, str] = {}
        self.apply_shortcuts()

    def apply_shortcuts(self, shortcuts: dict[str, str] | None = None):
        """Đồng bộ nhãn phím tắt từ SystemSettings lên Menu Bar (điều phối qua ShortcutDispatcher)."""
        from src.core.system_settings import SystemSettingsManager, DEFAULT_SHORTCUTS
        sc = shortcuts if shortcuts is not None else SystemSettingsManager().settings.shortcuts
        mapping = (
            (self.act_new_project, "new_project"),
            (self.act_open_project, "open_project"),
            (self.act_save_project, "save_project"),
            (self.act_home, "go_home"),
            (self.act_add_media, "add_media"),
            (self.act_open_script, "open_script"),
            (self.act_save_as_script, "save_as_script"),
            (self.act_export_xml, "export_xml"),
            (self.act_close_script, "close_script"),
            (self.act_exit, "exit_app"),
            (self.act_undo, "undo"),
            (self.act_group, "group_clips"),
            (self.act_ungroup, "ungroup_clips"),
            (self.act_find, "find_or_speed"),
            (self.act_run_ai, "run_ai"),
            (self.act_recompute_tl, "recompute_or_regen"),
            (self.act_sys_settings, "open_settings"),
            (self.act_toggle_mode, "toggle_editor_mode"),
            (self.act_toggle_meta, "toggle_metadata"),
            (self.act_ai_panel, "toggle_ai_panel"),
        )
        for act, key in mapping:
            base = self._action_base_texts.setdefault(act, act.text().split("\t", 1)[0])
            seq = sc.get(key) or DEFAULT_SHORTCUTS[key]
            act.setShortcut(QKeySequence())
            act.setText(f"{base}\t{seq}" if seq else base)

        redo_base = self._action_base_texts.setdefault(self.act_redo, self.act_redo.text().split("\t", 1)[0])
        redo_seq = sc.get("redo") or DEFAULT_SHORTCUTS["redo"]
        self.act_redo.setShortcuts([])
        self.act_redo.setText(f"{redo_base}\t{redo_seq}" if redo_seq else redo_base)

    def register_tab_provider(self, tab_index: int, provider_func: Callable[[QMenuBar], List[QMenu]]):
        pass

    def setup_menubar(self):
        """Dựng cấu trúc MenuBar cố định 5 mục chuẩn DaVinci Resolve."""
        self.menu_bar.clear()

        # 1. TỆP TIN (không dùng '&' mnemonic để Alt+... từ PowerToys không nhảy focus lên menu bar)
        self.menu_file = self.menu_bar.addMenu("Tệp tin")
        self.menu_file.aboutToShow.connect(self._sync_file_menu)

        # 2. CHỈNH SỬA
        self.menu_edit = self.menu_bar.addMenu("Chỉnh sửa")
        self.menu_edit.aboutToShow.connect(self._sync_edit_menu)
        self.menu_edit.aboutToHide.connect(self._restore_edit_shortcuts)

        # 3. HIỂN THỊ
        self.menu_view = self.menu_bar.addMenu("Hiển thị")
        self.menu_view.aboutToShow.connect(self._sync_view_menu)

        # 4. TÁC VỤ
        self.menu_tools = self.menu_bar.addMenu("Tác vụ")
        self.menu_tools.aboutToShow.connect(self._sync_tools_menu)

        # 5. TRỢ GIÚP
        self.menu_help = self.menu_bar.addMenu("Trợ giúp")
        act_about = QAction("Thông tin phần mềm", self.win)
        act_about.triggered.connect(self.win._show_about_dialog)
        self.menu_help.addAction(act_about)

    def switch_tab_context(self, tab_index: int):
        self._current_tab_index = tab_index

    def _sync_file_menu(self):
        self.menu_file.clear()
        is_running = self.win.task_manager.is_running
        has_script = self.win.script_editor_panel.vm.has_content() if hasattr(self.win, "script_editor_panel") else False

        # Dự án như Premiere: mới / mở / gần đây / lưu
        from src.services import project_service
        self.menu_file.addAction(self.act_new_project)
        self.menu_file.addAction(self.act_open_project)
        menu_recent = self.menu_file.addMenu("Dự án gần đây")
        recent = project_service.recent_projects()
        for it in recent:
            menu_recent.addAction(it["name"], lambda p=it["path"]: self.win._open_project(p)).setToolTip(it["path"])
        menu_recent.setEnabled(bool(recent))
        self.menu_file.addAction(self.act_save_project)
        self.menu_file.addAction(self.act_save_project_as)
        self.menu_file.addAction(self.act_home)
        self.menu_file.addSeparator()

        # Submenu: Nhập tài nguyên (Iconless)
        menu_import = self.menu_file.addMenu("Nhập tài nguyên")
        menu_import.setEnabled(not is_running)
        menu_import.addAction(self.act_add_media)
        menu_import.addAction(self.act_open_script)
        self.menu_file.addSeparator()

        # Lưu kịch bản
        self.act_save_script.setEnabled(not is_running and has_script)
        self.menu_file.addAction(self.act_save_script)

        # Submenu: Xuất bản (Iconless)
        menu_export = self.menu_file.addMenu("Xuất bản")
        menu_export.setEnabled(not is_running)
        self.act_export_xml.setEnabled(False)
        menu_export.addAction(self.act_export_xml)
        self.act_save_as_script.setEnabled(has_script)
        menu_export.addAction(self.act_save_as_script)
        self.menu_file.addSeparator()

        # Thư mục kết quả
        has_out_dir = bool(self.win.last_output_dir and os.path.exists(self.win.last_output_dir))
        self.act_out_dir.setEnabled(has_out_dir)
        self.menu_file.addAction(self.act_out_dir)
        self.menu_file.addSeparator()

        # Đóng kịch bản & Thoát
        self.act_close_script.setEnabled(has_script)
        self.menu_file.addAction(self.act_close_script)
        self.menu_file.addAction(self.act_exit)

    def _restore_edit_shortcuts(self):
        # Luôn bật lại action sau khi đóng menu để phím tắt Ctrl+Z / Ctrl+Y không bao giờ bị vô hiệu hóa
        self.act_undo.setEnabled(True)
        self.act_redo.setEnabled(True)

    def _sync_edit_menu(self):
        self.menu_edit.clear()
        is_running = self.win.task_manager.is_running

        can_u = self.win._can_undo_any()
        can_r = self.win._can_redo_any()

        self.act_undo.setEnabled(not is_running and can_u)
        self.act_redo.setEnabled(not is_running and can_r)
        self.menu_edit.addAction(self.act_undo)
        self.menu_edit.addAction(self.act_redo)
        self.menu_edit.addSeparator()

        # Submenu: Quản lý Clip (Iconless)
        menu_clips = self.menu_edit.addMenu("Quản lý clip")
        if hasattr(self.win, "queue_panel"):
            selected = self.win.queue_panel.tree_widget.selectedItems()
            valid_selected = [it for it in selected if it.data(0, 0x0100)]
            group_selected = [it for it in selected if not it.data(0, 0x0100)]
            total_files = len(self.win.queue_panel.tree_widget.queue_items)
            self.act_group.setEnabled(not is_running and len(valid_selected) >= 2)
            self.act_ungroup.setEnabled(not is_running and len(group_selected) >= 1)
            self.act_merge.setEnabled(not is_running and len(valid_selected) >= 2)
            self.act_rename.setEnabled(not is_running and len(valid_selected) >= 1)
            self.act_relink.setEnabled(not is_running and total_files > 0)
        menu_clips.addAction(self.act_group)
        menu_clips.addAction(self.act_ungroup)
        menu_clips.addAction(self.act_merge)
        menu_clips.addSeparator()
        menu_clips.addAction(self.act_rename)
        menu_clips.addAction(self.act_relink)

        # Submenu: Thao tác Kịch bản (Iconless)
        menu_script = self.menu_edit.addMenu("Kịch bản")
        has_script = self.win.script_editor_panel.vm.has_content() if hasattr(self.win, "script_editor_panel") else False
        sel_indices = getattr(self.win.script_editor_panel.virtual_list, "selected_indices", set()) if hasattr(self.win, "script_editor_panel") else set()
        self.act_razor.setEnabled(not is_running and has_script)
        self.act_split.setEnabled(not is_running and has_script and len(sel_indices) == 1)
        self.act_join.setEnabled(not is_running and has_script and len(sel_indices) >= 2)
        self.act_del_block.setEnabled(not is_running and has_script and len(sel_indices) >= 1)
        self.act_find.setEnabled(not is_running and has_script)
        self.act_rechunk.setEnabled(not is_running and has_script)
        self.act_restore_orig.setEnabled(not is_running and has_script)
        menu_script.addAction(self.act_razor)
        menu_script.addAction(self.act_split)
        menu_script.addAction(self.act_join)
        menu_script.addAction(self.act_del_block)
        menu_script.addSeparator()
        menu_script.addAction(self.act_find)
        menu_script.addAction(self.act_rechunk)
        # Preset một bấm: áp dụng ngay trên phạm vi hiện tại (khối đang chọn → In/Out → toàn bộ)
        from src.ui.panels.scripteditor.rechunk_dialog import QUICK_RECHUNK_LABELS
        menu_quick = menu_script.addMenu("Tái cấu trúc nhanh")
        for kind, label in QUICK_RECHUNK_LABELS:
            act_quick = menu_quick.addAction(
                label, lambda k=kind: self.win.script_editor_panel.rechunk_quick(k))
            act_quick.setEnabled(not is_running and has_script)
        menu_script.addAction(self.act_restore_orig)

    def _sync_view_menu(self):
        from src.core.system_settings import SystemSettingsManager, DEFAULT_SHORTCUTS
        sc = SystemSettingsManager().settings.shortcuts

        def _seq(key: str) -> str:
            return sc.get(key) or DEFAULT_SHORTCUTS[key]

        self.menu_view.clear()
        # Submenu: Phân hệ làm việc (Iconless)
        menu_workspaces = self.menu_view.addMenu("Trang làm việc")
        menu_workspaces.addAction(f"Media\t{_seq('page_media')}", lambda: self.win._switch_category(0))
        menu_workspaces.addAction(f"Kịch bản\t{_seq('page_script')}", lambda: self.win._switch_category(1))
        act_audio_ws = menu_workspaces.addAction("Âm thanh (tạm khóa)")
        act_audio_ws.setEnabled(False)
        act_auto_ws = menu_workspaces.addAction("Dựng phim (tạm khóa)")
        act_auto_ws.setEnabled(False)
        menu_workspaces.addSeparator()
        menu_workspaces.addAction(f"Trang chủ\t{_seq('go_home')}", self.win.show_dashboard)
        self.menu_view.addSeparator()

        has_script = self.win.script_editor_panel.vm.has_content() if hasattr(self.win, "script_editor_panel") else False
        self.act_toggle_mode.setEnabled(has_script)
        self.act_toggle_meta.setEnabled(has_script)
        self.menu_view.addAction(self.act_toggle_mode)
        self.menu_view.addAction(self.act_toggle_meta)
        self.menu_view.addSeparator()
        self.menu_view.addAction(self.act_ai_panel)

    def _sync_tools_menu(self):
        self.menu_tools.clear()
        is_running = self.win.task_manager.is_running
        total_files = len(self.win.queue_panel.tree_widget.queue_items) if hasattr(self.win, "queue_panel") else 0

        self.act_run_ai.setEnabled(not is_running and total_files > 0)
        self.menu_tools.addAction(self.act_run_ai)
        self.menu_tools.addSeparator()

        # Submenu: Xử lý Âm thanh (tạm khóa)
        menu_audio = self.menu_tools.addMenu("Xử lý Âm thanh (tạm khóa)")
        menu_audio.setEnabled(False)
        menu_audio.addAction(self.act_norm_sfx)

        # Submenu: Dựng phim tự động (tạm khóa)
        menu_autoedit = self.menu_tools.addMenu("Dựng phim tự động (tạm khóa)")
        menu_autoedit.setEnabled(False)
        menu_autoedit.addAction(self.act_recompute_tl)
        menu_autoedit.addAction(self.act_open_autoedit_out)
        self.menu_tools.addSeparator()

        # Cài đặt Premiere Extension & Cấu hình
        self.act_install_premiere.setEnabled(not is_running)
        self.menu_tools.addAction(self.act_install_premiere)
        self.menu_tools.addAction(self.act_pref)
        self.menu_tools.addSeparator()
        self.menu_tools.addAction(self.act_sys_settings)
