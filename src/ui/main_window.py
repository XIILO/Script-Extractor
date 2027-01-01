# -*- coding: utf-8 -*-
from __future__ import annotations
import os
import sys
import threading
import time
from collections import deque
from src.services.asset_service import AssetService
from src.ui.icons import get_icon
from src.ui.input_focus import is_typing_in_text_input
from src.ui.shortcut_engine import ShortcutBinding, ShortcutDispatcher, clean_modifiers, has_command_modifier
from src.ui.geometry import StudioTokens
from src.ui.components.media_studio_panel import MediaStudioPanel
from src.ui.components.resize_veil import ResizeVeil, ResizeVeilStyle, SplitterHoldWatcher
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QHBoxLayout, QVBoxLayout, QSplitter,
    QMessageBox, QStackedWidget,
    QApplication, QLineEdit, QTextEdit, QPlainTextEdit, QSizePolicy
)
from PySide6.QtCore import Qt, QTimer, QEvent, QKeyCombination, QEasingCurve, QPoint, QRect, Signal
from src.ui.components.transition_veil import SnapshotTransition, THEME_MS, PAGE_MS, PANEL_MS, SETTINGS_MS
from src.ui.theme_manager import theme
from PySide6.QtGui import QAction, QKeySequence

from src.core.types import RuntimePaths, ProcessingOptions
from src.core.event_bus import event_bus
from src.core.logger import logger
from src.core.utils import open_directory
from src.core.task_manager import TranscriptionTaskManager
from src.core.queue_manager import QueueManager
from src.ui.ui_manager import UIManager
from src.ui.panels.file_queue_panel import FileQueuePanel
from src.ui.panels.ai_chat_panel import AIChatPanel
from src.ui.panels.script_editor_panel import ScriptEditorPanel
from src.ui.panels.audio_panel import AudioPanel
from src.ui.panels.auto_edit_panel import AutoEditStudioPanel
from src.ui.components.toast_notification import ToastManager
from src.ui.components.config_overlay import ConfigDrawerOverlay
from src.ui.components.welcome_dashboard import WelcomeDashboard
from src.ui.components.app_shell import SidebarNav
from src.ui.components.panel_footer import PanelFooter, ExecutionPlan, PROGRESS_BUSY
from src.ui.components.panel_header import PanelHeader
from src.ui.menu_manager import StudioMenuManager

APP_TITLE = "Script Extractor Studio"


class AppWindow(QMainWindow):
    SIDE_PANEL_MIN_W = 320   # Nấc hẹp nhất của panel bên (Media / Kịch bản): đủ đọc tên clip + cột thời lượng
    MEDIA_MIN_W = 400        # Bề rộng tối thiểu của vùng preview/timeline khi panel bên trượt ra
    # Panel bên trượt ra/vào bằng easing in/out (không lò xo, không nhún quá đích).
    SIDE_MORPH_MS = 220          # tổng thời gian trượt
    SIDE_MORPH_LEAD_IN_S = 0.028 # 28ms đầu giữ nguyên bề rộng cho DwmSurfaceGuard che kín QVideoWidget trước khi xê dịch
    SIDE_MORPH_TICK_MS = 8       # nhịp tự vẽ: 8ms ~ 125Hz, gấp đôi driver 16ms mặc định của Qt
    RESIZE_VEIL_SETTLE_MS = 100  # thả tay/ngừng kéo bao lâu thì fade-out lớp phủ và vẽ lại đúng một lần
    MAX_WIDGET_W = 16777215  # QWIDGETSIZE_MAX (PySide6 không xuất hằng này ra QtWidgets)

    # Hiệu ứng lò xo chỉ đổi KÍCH THƯỚC panel: không thêm màu/chữ/style mới nên Light & Dark giữ nguyên,
    # mọi màu nền/viền vẫn lấy từ theme.py như trước.
    _default_models_setup_done = Signal(object)

    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"Dự án chưa đặt tên — {APP_TITLE}")
        self.resize(1440, 860)
        self.setMinimumSize(1100, 680)
        self.setAcceptDrops(True)

        self.paths = RuntimePaths.detect()
        self.task_manager = TranscriptionTaskManager(self.paths.model_dir)
        self.queue_manager = QueueManager()
        self.available_models = self.task_manager.get_available_models()
        self.toast_manager = ToastManager(self)

        self.last_output_dir = None
        self.is_script_committed = False
        self._current_selected_paths = []
        self._last_side_width = self.SIDE_PANEL_MIN_W   # Mở lên ở nấc nhỏ nhất, đủ nhìn; người dùng kéo rộng thì nhớ trong phiên
        self._side_timer: QTimer | None = None
        self._side_ease = QEasingCurve(QEasingCurve.InOutCubic)
        self._side_from = 0.0          # bề rộng lúc bắt đầu lượt trượt hiện tại
        self._side_duration_ms = self.SIDE_MORPH_MS
        self._side_started_at = 0.0    # mốc thời gian (perf_counter) của lượt trượt
        self._side_morph_target = 0
        self._side_auto_collapsed = False   # panel bị tự thu vì cửa sổ hẹp (để mở lại khi rộng ra)
        self._side_previous_page: int | None = None
        self._side_last_button: int | None = None   # nút activity bar vừa kích hoạt animation hiện tại
        self._side_inner_frozen = False             # nội dung panel đang bị đóng băng ở bề rộng tối thiểu
        self._active_page: int | None = None

        event_bus.notify.connect(self._on_notify)
        # Nối vào phương thức của QObject (không dùng lambda): tín hiệu phát từ luồng nền sẽ được Qt chuyển về luồng giao diện
        event_bus.activity.connect(self._on_activity)
        event_bus.dispatch_to_caption.connect(self._on_dispatch_to_caption)
        event_bus.dispatch_to_audio.connect(self._on_dispatch_to_audio)
        event_bus.dispatch_to_autoedit.connect(self._on_dispatch_to_autoedit)
        self._default_setup_cancel = threading.Event()
        self._default_models_setup_done.connect(self._on_default_models_setup_done)

        self.task_manager.signals.started.connect(self._sync_primary_action_state)
        self.task_manager.signals.progress.connect(self._update_progress)
        self.task_manager.signals.finished.connect(self._on_worker_finished)
        self.task_manager.signals.error.connect(self._on_worker_error)
        self.task_manager.signals.file_status.connect(self._on_file_status)

        from src.audio import media_io
        from src.core.system_settings import SystemSettingsManager
        media_io.set_temp_cleanup_enabled(SystemSettingsManager().settings.auto_cleanup_temp_files)

        self._setup_ui()
        self._setup_modular_menu_bar()
        self._sync_primary_action_state()
        # Icon nút chính + nút "Lịch sử xuất" được tô màu theo theme lúc tạo: đổi theme phải tô lại
        from src.ui.theme_manager import theme
        theme.theme_changed.connect(self._on_theme_changed_shell)
        self.show_dashboard()

        self._pending_auto_spellcheck_ranges: list[tuple[int, int]] | None = None
        QApplication.instance().installEventFilter(self)
        QTimer.singleShot(3000, self._schedule_deferred_housekeeping)
        QTimer.singleShot(2500, self._prewarm_local_llm_on_startup)
        QTimer.singleShot(4500, self._ensure_default_models_on_startup)

    def _prewarm_local_llm_on_startup(self, *, force: bool = False) -> None:
        """Kích hoạt sẵn model LLM trên máy ngay khi mở app (nếu đã tải và bật giữ ấm) để không phải chờ lượt gọi đầu."""
        if not force and (os.environ.get("STT_NO_UPDATE_CHECK") or os.environ.get("PYTEST_CURRENT_TEST")):
            return
        from src.core.system_settings import SystemSettingsManager
        from src.services import local_llm

        settings = SystemSettingsManager().settings
        keep_warm = bool(getattr(settings, "keep_local_llm_warm", True))
        local_llm.set_idle_keep_alive(keep_warm)
        if keep_warm and getattr(settings, "translate_engine", "builtin") != "provider":
            mid = local_llm.resolve_model_id(getattr(settings, "translate_builtin_model", None))
            local_llm.prewarm_async(mid)

    @staticmethod
    def _schedule_deferred_housekeeping():
        """Dọn tệp WAV tạm tồn đọng và cắt tỉa cache đĩa quá hạn/quá dung lượng trên luồng nền."""
        import threading

        def _work():
            try:
                from src.audio import media_io
                media_io.cleanup_stale_temp_wavs()
            except Exception:
                pass
            try:
                from src.core import cache_store
                cache_store.prune_all_disk_caches()
            except Exception:
                pass

        threading.Thread(target=_work, name="deferred-housekeeping", daemon=True).start()

    def _setup_ui(self):
        self.stack = QStackedWidget(self)
        self.setCentralWidget(self.stack)

        self.welcome_dashboard = WelcomeDashboard(self.stack)
        self.welcome_dashboard.new_project_requested.connect(self._new_project)
        self.welcome_dashboard.open_project_requested.connect(self._open_project_dialog)
        self.welcome_dashboard.open_recent_requested.connect(self._open_project)
        self.welcome_dashboard.rename_committed.connect(self._rename_project)
        self.welcome_dashboard.delete_project_requested.connect(self._delete_project)
        self.welcome_dashboard.forget_recent_requested.connect(self._forget_recent_project)
        self.welcome_dashboard.project_status_toggled.connect(self._set_project_status)
        self.welcome_dashboard.resume_workspace_requested.connect(self.show_workspace)
        self.welcome_dashboard.settings_requested.connect(lambda: self._open_system_settings_dialog(0))
        self.stack.addWidget(self.welcome_dashboard)

        self.workspace_widget = QWidget(self.stack)
        self.workspace_widget.setObjectName("centralWidget")

        # Khung: [Sidebar | nội dung]. Không có top bar: hành động + tiến trình nằm ở chân từng trang
        shell_layout = QHBoxLayout(self.workspace_widget)
        shell_layout.setContentsMargins(0, 0, 0, 0)
        shell_layout.setSpacing(0)

        self._fx = SnapshotTransition(self)
        # Lớp phủ mờ khi kéo giãn preview (tạo ở đây chỉ để giữ chỗ; __init__ gắn vào media_studio sau)
        self._resize_veil: ResizeVeil | None = None
        self._resize_veil_held: bool = False
        self._splitter_hold_watcher: SplitterHoldWatcher | None = None
        self._resize_veil_timer = QTimer(self)
        self._resize_veil_timer.setSingleShot(True)
        self._resize_veil_timer.timeout.connect(self._end_preview_resize)
        self._fx.add_snapshot_painter(self._paint_video_into_snapshot)
        self.sidebar_nav = SidebarNav(self.workspace_widget)
        self.sidebar_nav.page_toggle_requested.connect(self._handle_nav_toggle)
        self.sidebar_nav.home_requested.connect(self.show_dashboard)
        self.sidebar_nav.settings_clicked.connect(self._toggle_system_settings)
        shell_layout.addWidget(self.sidebar_nav)

        self.content_stack = QStackedWidget(self.workspace_widget)
        shell_layout.addWidget(self.content_stack, 1)

        self.main_h_splitter = QSplitter(Qt.Horizontal, self.content_stack)
        self.main_h_splitter.setHandleWidth(1)
        self.content_stack.addWidget(self.main_h_splitter)

        self.settings_host = QWidget(self.content_stack)
        self.settings_host_layout = QVBoxLayout(self.settings_host)
        self.settings_host_layout.setContentsMargins(0, 0, 0, 0)
        self.settings_host_layout.setSpacing(0)
        self.content_stack.addWidget(self.settings_host)

        self._settings_dialog = None
        self._settings_open = False
        self._settings_return_home = False

        # =====================================================================
        # PANEL BÊN (kiểu VS Code): luôn nằm cạnh sidebar, nội dung đổi theo mục đang chọn.
        # Thay cho 2 cánh trái/phải cũ: bấm nút bên trái mà panel bật ra bên phải làm mắt phải đi tìm.
        # =====================================================================
        self.side_panel = QWidget(self.main_h_splitter)
        self.side_panel.setMinimumWidth(self.SIDE_PANEL_MIN_W)
        self.side_panel.setObjectName("sidePanel")
        self.side_panel.setAttribute(Qt.WA_StyledBackground, True)
        side_layout = QVBoxLayout(self.side_panel)
        side_layout.setContentsMargins(0, 0, 0, 0)
        side_layout.setSpacing(0)

        # Trợ lý AI nằm dưới nội dung trang để dùng được ở mọi bước
        self.side_splitter = QSplitter(Qt.Vertical, self.side_panel)
        self.side_splitter.setHandleWidth(1)
        side_layout.addWidget(self.side_splitter, 1)
        self.side_stack = QStackedWidget(self.side_splitter)
        self.side_splitter.addWidget(self.side_stack)

        # --- PRE-INIT MEDIA STUDIO (PREVIEW TRUNG TÂM) ---
        self.media_studio = MediaStudioPanel(self.main_h_splitter)
        self._fx.add_overlay_sync(self.media_studio.video_preview.sync_transition_opacity)
        # Lớp phủ điều phối trong media_studio để trong suốt (VideoPreviewWidget._freeze_veil vẽ duy nhất 1 lớp
        # blur nội tuyến => tránh chồng 2 lớp tối / chớp hand-off khi ẩn-hiện).
        from PySide6.QtGui import QColor
        self._resize_veil = ResizeVeil(
            self.media_studio,
            style=ResizeVeilStyle(
                border_color=QColor(0, 0, 0, 0),
                overlay_gradient_alphas=(0, 0, 0),
            ),
        )
        sp_center = QSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        sp_center.setHorizontalStretch(6)
        self.media_studio.setSizePolicy(sp_center)
        self.media_studio.active_clip_changed.connect(lambda p: self.queue_panel.tree_widget.highlight_playing_clip(p))
        self.media_studio.clips_moved.connect(self._on_timeline_clips_moved)
        self.media_studio.link_requested.connect(self._on_timeline_link_requested)
        self.media_studio.clips_added.connect(self._on_timeline_clips_added)
        self.media_studio.clip_speed_changed.connect(self._on_timeline_clip_speed_changed)
        self.media_studio.preview_files_dropped.connect(self._on_preview_files_dropped)
        self.media_studio.files_dropped_to_pool.connect(self._on_external_files_to_pool)
        self.media_studio.caption_dropped.connect(self._on_caption_dropped_to_timeline)
        self.media_studio.caption_track_focused.connect(self._on_caption_track_focused)
        self.media_studio.blocks_moved_to_track.connect(self._on_blocks_moved_to_track)
        self.media_studio.video_preview.caption_settings_requested.connect(self._open_preview_caption_settings)
        self.media_studio.video_preview.caption_visibility_toggled.connect(self._on_preview_caption_visibility_toggled)
        self._last_focused_caption_track = self.media_studio.timeline_sequence.caption_main

        # Trang 0 - Media Pool. Cấu hình AI đã chuyển vào hộp thoại Cài đặt
        self.queue_panel = FileQueuePanel(self.queue_manager, self.side_stack)
        self.queue_panel.switch_to_caption_requested.connect(self._focus_script_editor)
        self.queue_panel.file_selected.connect(self._on_queue_file_selected)
        self.queue_panel.add_to_timeline_requested.connect(self._add_clips_to_timeline)
        self.queue_panel.insert_at_playhead_requested.connect(self._insert_clips_at_playhead)
        self.queue_panel.create_sequence_requested.connect(self._create_sequence_from_clips)
        self.queue_panel.media_info_requested.connect(self._show_media_info)
        self.queue_panel.caption_open_requested.connect(self._open_caption_file)
        self.queue_panel.caption_to_timeline_requested.connect(self._on_caption_menu_to_timeline)
        self.queue_panel.regenerate_requested.connect(self._regenerate_clips)
        self.queue_manager.signals.file_added.connect(lambda *_: self._sync_primary_action_state())
        self.queue_manager.signals.file_removed.connect(lambda *_: self._sync_primary_action_state())
        self.queue_manager.signals.queue_cleared.connect(self._sync_primary_action_state)
        self.queue_panel.queue_state_changed.connect(self._sync_primary_action_state)

        self.project_path: str | None = None
        self._loading_project = False
        self._autosave_timer = QTimer(self)
        self._autosave_timer.setSingleShot(True)
        self._autosave_timer.setInterval(1500)
        self._autosave_timer.timeout.connect(lambda: self.project_path and self._save_project())
        canvas = self.media_studio.audio_station.timeline_canvas
        for sig in (self.media_studio.timeline_changed, self.media_studio.clips_moved, self.media_studio.clips_added,
                    self.media_studio.clip_speed_changed, self.media_studio.link_requested,
                    self.queue_panel.tree_structure_changed, canvas.track_state_changed, canvas.tracks_changed):
            sig.connect(self._schedule_autosave)

        # Một instance sống suốt phiên (trích xuất và Local API đọc cấu hình từ đây); hộp thoại Cài đặt
        # mượn để hiển thị rồi trả lại, nên cấu hình không mất khi đóng hộp thoại
        self.dynamic_panel = UIManager.create_panel(self, base_dir=self.paths.base_dir, available_models=self.available_models)
        self.dynamic_panel.hide()
        self.whisper_panel = self.dynamic_panel
        self.media_footer = PanelFooter("Hủy tiến trình", "Hủy tiến trình trích xuất AI đang chạy", self._on_main_action_clicked, parent=self.side_stack)
        self.media_footer.set_button_visible(False)
        self.btn_run = self.media_footer.button
        self.media_page = self._wrap_page(self.queue_panel, self.media_footer, toolbar=self.queue_panel.toolbar_frame)

        # Trang 1 - Kịch bản
        self.script_editor_panel = ScriptEditorPanel(media_studio=self.media_studio, parent=self.side_stack)
        # Lịch sử hoàn tác riêng của timeline (Ctrl+Z khi đang thao tác trên timeline)
        from src.ui.timeline_history import TimelineHistory
        self.timeline_history = TimelineHistory(self.media_studio, self.script_editor_panel.vm)
        canvas_h = self.media_studio.audio_station.timeline_canvas
        canvas_h.edit_begin.connect(self.timeline_history.begin)
        canvas_h.language_regions_provider = self.queue_panel.tree_widget.get_language_regions
        canvas_h.language_region_requested.connect(self._on_language_region_requested)
        canvas_h.generate_regions_requested.connect(self._generate_marked_regions)
        canvas_h.generate_in_out_requested.connect(self._generate_in_out)
        canvas_h.generate_marker_region_requested.connect(self._generate_marker_region)
        canvas_h.ai_fix_markers_requested.connect(self._ai_fix_subtitles_by_markers)
        canvas_h.export_requested.connect(
            lambda s, e, f, rb: self._export_timeline_captions(s, e, f, rebase=rb))
        canvas_h.export_media_requested.connect(self._export_timeline_media)
        canvas_h.export_blocks_requested.connect(self._export_selected_captions)
        canvas_h.export_clip_with_captions_requested.connect(
            lambda s, e, cl: self._export_timeline_media("media_copy", s, e, cl, with_captions=True))
        canvas_h.split_media_in_out_requested.connect(self._split_media_in_out)
        self._media_export_busy: bool = False
        canvas_h.generate_clips_requested.connect(self._regenerate_clips)
        canvas_h.caption_action_requested.connect(self._on_timeline_caption_action)
        self.script_editor_panel.vm.rechunk_finished.connect(self._on_rechunk_timeline_unlock)
        self.script_editor_panel.vm.mms_align_finished.connect(self._on_rechunk_timeline_unlock)
        # commit chạy SAU mọi xử lý của thao tác (dời phụ đề theo clip...) nên hoãn tới vòng sự kiện kế
        self.media_studio.selection_deleted.connect(self._on_timeline_selection_deleted)
        self.media_studio.blocks_lock_changed.connect(self._on_timeline_blocks_lock_changed)
        self.media_studio.blocks_disabled_changed.connect(self._on_timeline_blocks_disabled_changed)
        for sig in (self.media_studio.clips_moved, self.media_studio.clips_added, self.media_studio.clip_speed_changed,
                    self.media_studio.selection_deleted, canvas_h.markers_changed, canvas_h.clips_trimmed,
                    self.media_studio.link_requested, canvas_h.track_state_changed, canvas_h.tracks_changed,
                    canvas_h.subtitles_batch_changed, self.media_studio.blocks_moved_to_track,
                    self.media_studio.blocks_pasted, self.media_studio.blocks_duplicated,
                    self.media_studio.caption_block_created):
            sig.connect(lambda *_: QTimer.singleShot(0, self.timeline_history.commit))

        # Điều phối lịch sử Undo/Redo toàn cục theo đúng thứ tự thời gian giữa các vùng
        self._undo_order: deque[str] = deque(maxlen=100)
        self._redo_order: deque[str] = deque(maxlen=100)
        # Gộp bản ghi phụ của CÙNG một thao tác (script + timeline khi cắt caption) -> 1 bước undo
        from src.ui.undo_coalesce import UndoGestureCoalescer
        self._undo_gesture = UndoGestureCoalescer()
        self._replaying_history: bool = False
        self.queue_panel.tree_widget.history.on_snapshot_saved = lambda: self._record_history_domain("pool")
        self.script_editor_panel.vm.history.on_snapshot_saved = lambda: self._record_history_domain("script")
        self.timeline_history.on_committed = self._on_timeline_history_committed
        self.timeline_history.on_restored = self._on_timeline_history_restored

        self.script_editor_panel.ai_panel_toggle_requested.connect(self._toggle_ai_panel)
        self.script_editor_panel.autoedit_transition_requested.connect(self._action_transition_to_autoedit)
        self.script_editor_panel.regenerate_requested.connect(self._handle_regenerate_request)
        self.script_editor_panel.rechunk_settings_requested.connect(self._open_rechunk_settings)
        self.script_editor_panel.translate_requested.connect(self.translate_subtitles)
        self.script_editor_panel.translate_language_requested.connect(
            lambda idxs, lang: self.translate_subtitles(idxs, language_code=lang)
        )
        self.script_editor_panel.spellcheck_requested.connect(self.spellcheck_subtitles)
        event_bus.script_modified.connect(self._sync_primary_action_state)
        script_page = self._wrap_page(self.script_editor_panel, toolbar=self.script_editor_panel.toolbar)
        self.script_editor_panel.vm.dirty_changed.connect(
            lambda dirty: script_page.header.set_dot(dirty, "Có thay đổi chưa lưu (Ctrl+S)"))

        self.ai_chat_panel = AIChatPanel(self.side_splitter, base_dir=self.paths.base_dir)
        self.ai_chat_panel.hide()
        self.side_splitter.addWidget(self.ai_chat_panel)

        # Trang 2 - Âm thanh, trang 3 - Dựng phim
        self.audio_panel = AudioPanel(media_studio=self.media_studio, queue_manager=self.queue_manager, queue_panel=self.queue_panel, parent=self.side_stack)
        # Trang Âm thanh không có hành động chính (đã bỏ Xuất media sạch); chân trang vẫn giữ để hiện tiến trình chung
        self.audio_footer = PanelFooter("", "", lambda: None, parent=self.side_stack)
        self.audio_footer.set_button_visible(False)
        self.audio_page = self._wrap_page(self.audio_panel, self.audio_footer, toolbar=self.audio_panel.top_bar)
        self.auto_edit_panel = AutoEditStudioPanel(base_dir=self.paths.base_dir, ai_chat_panel=self.ai_chat_panel, parent=self.side_stack)
        self._wrap_page(self.auto_edit_panel)

        # Trang 4 - Lịch sử xuất (mở từ nút ở chân thanh bên, cùng vị trí cũ của nút đổi theme)
        from src.ui.panels.export_history_panel import ExportHistoryPanel
        self.export_history_panel = ExportHistoryPanel(self.side_stack)
        # Toolbar đưa lên tầng 2 của header (như tab Media) để chỉ còn MỘT đường kẻ dưới cùng
        self._wrap_page(self.export_history_panel, toolbar=self.export_history_panel.toolbar_frame)

        self._footers = (self.media_footer, self.script_editor_panel.footer, self.audio_footer, self.auto_edit_panel.footer)
        self._active_plan: ExecutionPlan | None = None
        self._translator = None  # TranslateController, tạo khi dùng lần đầu

        # === LẮP RÁP: PANEL BÊN -> PREVIEW CENTER (MAX) ===
        self.main_h_splitter.addWidget(self.side_panel)
        self.main_h_splitter.addWidget(self.media_studio)
        # Panel bên không ăn phần dư khi cửa sổ to ra (maximize): toàn bộ dành cho preview + timeline
        self.main_h_splitter.setStretchFactor(0, 0)
        self.main_h_splitter.setStretchFactor(1, 1)
        self.main_h_splitter.setSizes([self.SIDE_PANEL_MIN_W, 1080])
        # Kéo tay chia panel cũng phải đi qua lớp phủ mờ (không chỉ lúc trượt panel)
        self.main_h_splitter.splitterMoved.connect(self._on_splitter_moved)
        # Kéo panel bên hẹp hết cỡ rồi thả chuột = thu gọn thật (một trạng thái thu gọn duy nhất cho mọi kịch bản)
        self._side_handle = self.main_h_splitter.handle(1)
        self._side_handle.installEventFilter(self)
        # Giữ chặt lớp phủ mờ trong suốt lúc người dùng bấm-giữ tay kéo splitter (không chập chờn khi kéo chậm)
        self._splitter_hold_watcher = SplitterHoldWatcher(
            self,
            on_hold_start=self._on_splitter_hold_start,
            on_hold_end=self._on_splitter_hold_end,
        )
        self._splitter_hold_watcher.attach(self.main_h_splitter)
        for sp in self.media_studio.findChildren(QSplitter):
            self._splitter_hold_watcher.attach(sp)

        from src.engines.base_engine import BaseCTranslate2Engine
        cuda_ok = BaseCTranslate2Engine.is_cuda_available()
        self.media_footer.set_hint("Thiết bị: GPU CUDA" if cuda_ok else "Thiết bị: CPU")
        status_text = "Khởi động hệ thống: Sẵn sàng GPU CUDA" if cuda_ok else "Khởi động hệ thống: Chế độ CPU"
        QTimer.singleShot(500, lambda: event_bus.notify.emit("success", status_text, 4000))

        self.stack.addWidget(self.workspace_widget)
        self.stack.setCurrentIndex(0)
        self.config_overlay = ConfigDrawerOverlay(self.workspace_widget)

        self._show_page(None)
        QTimer.singleShot(3500, self._check_updates_on_startup)

    def _setup_modular_menu_bar(self):
        self.menu_manager = StudioMenuManager(self)
        self.menu_manager.setup_menubar()
        self.menu_manager.switch_tab_context(self._get_effective_tab_index())
        self._apply_all_shortcuts()

        # Ẩn Menu Bar để tối ưu không gian hiển thị (toàn bộ phím tắt đi qua ShortcutDispatcher)
        self.menuBar().hide()

    def _apply_all_shortcuts(self):
        from src.core.system_settings import SystemSettingsManager
        sc = SystemSettingsManager().settings.shortcuts
        self.menu_manager.apply_shortcuts(sc)
        self.media_studio.audio_station.apply_shortcuts(sc)
        self.media_studio.video_preview.apply_shortcuts(sc)
        self.sidebar_nav.apply_shortcuts(sc)
        self.script_editor_panel.toolbar.apply_shortcuts(sc)
        self._rebuild_shortcut_dispatch(sc)

    def _rebuild_shortcut_dispatch(self, cfg_sc: dict):
        """Biên dịch toàn bộ phím tắt vào ShortcutDispatcher duy nhất (chống xung đột & hỗ trợ PowerToys)."""
        from src.core.system_settings import DEFAULT_SHORTCUTS

        def key_of(k: str) -> str:
            return cfg_sc.get(k) or DEFAULT_SHORTCUTS.get(k, "")

        dispatcher = ShortcutDispatcher()
        station = self.media_studio.audio_station
        video_preview = self.media_studio.video_preview
        used_seqs = {QKeySequence(v).toString() for v in cfg_sc.values() if v}

        # 1. Menu & Dự án (hoạt động cả khi đang gõ)
        menu_specs = (
            ("new_project", self._new_project, False),
            ("open_project", self._open_project_dialog, False),
            ("save_project", self._save_all, False),
            ("go_home", self.show_dashboard, False),
            ("add_media", self._action_add_and_sync_files, False),
            ("open_script", lambda: self.script_editor_panel._open_file_dialog(), False),
            ("save_as_script", lambda: self.script_editor_panel._save_as_file(), False),
            ("export_xml", lambda: getattr(self.auto_edit_panel, "export_xml", lambda: None)(), False),
            ("close_script", lambda: self.script_editor_panel._eject_script(), False),
            ("exit_app", self.close, False),
            ("undo", self._handle_context_undo, True),
            ("redo", self._handle_context_redo, True),
            ("group_clips", lambda: self.queue_panel.group_selected_items(), False),
            ("ungroup_clips", lambda: self.queue_panel._action_ungroup_selected(), False),
            ("find_or_speed", self._handle_ctrl_f, False),
            ("run_ai", self._handle_f5_action, False),
            ("recompute_or_regen", self._handle_ctrl_r, False),
            ("open_settings", lambda: self._open_system_settings_dialog(), False),
            ("toggle_editor_mode", lambda: self.script_editor_panel._toggle_editor_view(), False),
            ("toggle_metadata", lambda: self.script_editor_panel._on_toggle_metadata_clicked(), False),
            ("toggle_ai_panel", self._toggle_ai_panel, False),
        )
        for name, cb, allow_rep in menu_specs:
            dispatcher.bind(
                key_of(name),
                ShortcutBinding(cb, skip_if_typing=False, req_media=False, allow_repeat=allow_rep),
            )
        if QKeySequence(key_of("redo")).toString() == "Ctrl+Y" and "Ctrl+Shift+Z" not in used_seqs:
            dispatcher.bind(
                "Ctrl+Shift+Z",
                ShortcutBinding(self._handle_context_redo, skip_if_typing=False, allow_repeat=True),
            )

        # 2. Chuyển trang nhanh & Dev X-Ray
        for idx in range(3):
            dispatcher.bind(
                f"Ctrl+Alt+{idx + 1}",
                ShortcutBinding(lambda i=idx: (self.show_workspace(), self._show_page(i)), skip_if_typing=False),
            )
        dispatcher.bind("Ctrl+Alt+D", ShortcutBinding(self._toggle_system_xray, skip_if_typing=True))
        # Đang gõ chữ thì để ô nhập tự chọn hết chữ / xoá chữ như mọi ứng dụng
        dispatcher.bind(key_of("select_all"), ShortcutBinding(self._handle_select_all, skip_if_typing=True))
        dispatcher.bind(key_of("delete_selection"), ShortcutBinding(self._handle_context_delete, skip_if_typing=True))
        if QKeySequence(key_of("delete_selection")).toString() == "Del" and "Backspace" not in used_seqs:
            dispatcher.bind("Backspace", ShortcutBinding(self._handle_context_delete, skip_if_typing=True))
        dispatcher.bind(
            key_of("timeline_copy"),
            ShortcutBinding(lambda: self._handle_timeline_clipboard("copy"), skip_if_typing=True, predicate=self._timeline_has_focus),
        )
        dispatcher.bind(
            key_of("timeline_cut"),
            ShortcutBinding(lambda: self._handle_timeline_clipboard("cut"), skip_if_typing=True, predicate=self._timeline_has_focus),
        )
        dispatcher.bind(
            key_of("timeline_paste"),
            ShortcutBinding(lambda: self._handle_timeline_clipboard("paste"), skip_if_typing=True, predicate=self._timeline_has_focus),
        )

        # 3. Phát lại, Âm thanh & Toàn màn hình (chuẩn transport J/K/L, Shift+K, Ctrl+Space của Premiere Pro)
        playback_specs = (
            ("play_pause", self._handle_global_space_playback, False, False, True),
            ("play_pause_k", station.shuttle_stop, True, False, True),
            ("step_backward", station.shuttle_backward, True, False, True),
            ("step_forward", station.shuttle_forward, True, False, True),
            ("play_around", station.play_around, True, False, True),
            ("play_in_out", station.play_in_to_out, True, False, True),
            ("toggle_mute", station._toggle_mute, True, False, True),
            ("step_backward_fast", lambda: station._step_position(-5000), True, True, True),
            ("step_forward_fast", lambda: station._step_position(5000), True, True, True),
            ("zoom_in", lambda: station.timeline_canvas.zoom_in(), True, True, False),
            ("zoom_out", lambda: station.timeline_canvas.zoom_out(), True, True, False),
            ("zoom_reset", lambda: station.timeline_canvas.reset_zoom(), True, False, False),
        )
        for name, cb, req_m, allow_rep, allow_fs in playback_specs:
            seq_str = key_of(name)
            # Phím có Ctrl/Alt/Meta (Ctrl+Space, Alt+M, Ctrl+=, Ctrl+-, Ctrl+0) không chèn ký tự khi gõ
            skip_t = not has_command_modifier(seq_str)
            dispatcher.bind(
                seq_str,
                ShortcutBinding(cb, skip_if_typing=skip_t, req_media=req_m, allow_repeat=allow_rep, allow_in_fullscreen=allow_fs),
            )
        if QKeySequence(key_of("zoom_in")).toString() == "Ctrl+=" and "Ctrl++" not in used_seqs:
            dispatcher.bind(
                "Ctrl++",
                ShortcutBinding(lambda: station.timeline_canvas.zoom_in(), skip_if_typing=False, req_media=True, allow_repeat=True),
            )

        toggle_fs_seq = key_of("toggle_fullscreen")
        dispatcher.bind(
            toggle_fs_seq,
            ShortcutBinding(video_preview.toggle_fullscreen, skip_if_typing=not has_command_modifier(toggle_fs_seq), allow_in_fullscreen=True),
        )
        dispatcher.bind("F11", ShortcutBinding(video_preview.toggle_fullscreen, skip_if_typing=False, allow_in_fullscreen=True))
        dispatcher.bind("F12", ShortcutBinding(video_preview.dump_panoramic_diagnostics, skip_if_typing=False, allow_in_fullscreen=True))

        # 4. Timeline & Kịch bản & Điều hướng trang
        # Phím có Ctrl/Alt/Meta hoặc Fx được phép chạy kể cả khi con trỏ nằm trong ô chữ khối phụ đề
        # (nếu người dùng tự đổi sang phím chữ đơn như 'C' hay 'V' thì tự động nhường khi đang gõ chữ)
        timeline_specs = (
            ("caption_mark_in", lambda: self._timeline_trim(lambda c: c.set_caption_mark_in()), True, False),
            ("caption_mark_out", lambda: self._timeline_trim(lambda c: c.set_caption_mark_out()), True, False),
            ("razor_cut", self._safe_razor_cut, False, False),
            ("jump_prev", lambda: self._jump_subtitle_boundary("prev"), True, True),
            ("jump_next", lambda: self._jump_subtitle_boundary("next"), True, True),
            ("jump_start", lambda: self._jump_timeline_edge(False), True, False),
            ("jump_end", lambda: self._jump_timeline_edge(True), True, False),
            ("split_block", lambda: getattr(self.script_editor_panel, "_action_split_block", lambda: None)(), False, False),
            ("join_blocks", lambda: getattr(self.script_editor_panel, "_action_merge_blocks", lambda: None)(), False, False),
            ("tool_select", lambda: self.media_studio.set_timeline_tool("select"), True, False),
            ("tool_track_forward", lambda: self.media_studio.set_timeline_tool("track_fwd"), True, False),
            ("tool_track_backward", lambda: self.media_studio.set_timeline_tool("track_bwd"), True, False),
            ("toggle_snap", self.media_studio.toggle_timeline_snap, True, False),
            ("zoom_fit_toggle", lambda: self.media_studio.toggle_timeline_fit(), True, False),
            ("mark_in", lambda: station.timeline_canvas.set_mark_in(), True, False),
            ("mark_out", lambda: station.timeline_canvas.set_mark_out(), True, False),
            ("clear_in_out", lambda: station.timeline_canvas.clear_marks(), True, False),
            ("trim_start_to_playhead", lambda: self._timeline_trim(lambda c: c.trim_to_playhead("in")), True, False),
            ("trim_end_to_playhead", lambda: self._timeline_trim(lambda c: c.trim_to_playhead("out")), True, False),
            ("edge_to_playhead", lambda: self._timeline_trim(lambda c: c.move_selected_edge_to_playhead()), True, False),
            ("toggle_enable", lambda: self._timeline_trim(lambda c: c.toggle_selection_disabled()), True, False),
            ("add_marker", lambda: self._timeline_trim(lambda c: c.add_marker()), True, False),
            ("marker_in", lambda: self._timeline_trim(lambda c: c.set_marker_in()), True, False),
            ("marker_out", lambda: self._timeline_trim(lambda c: c.set_marker_out()), True, False),
            ("toggle_in_out", lambda: station.timeline_canvas.toggle_mark_in_out(), True, False),
            ("toggle_marker_region", lambda: self._timeline_trim(lambda c: c.toggle_marker_region()), True, False),
            ("next_marker", lambda: self._jump_marker("next"), True, True),
            ("prev_marker", lambda: self._jump_marker("prev"), True, True),
            ("page_media", lambda: (self.show_workspace(), self._show_page(0)), False, False),
            ("page_script", lambda: (self.show_workspace(), self._show_page(1)), False, False),
            ("page_audio", lambda: (self.show_workspace(), self._show_page(2)), False, False),
            ("page_autoedit", lambda: (self.show_workspace(), self._show_page(3)), False, False),
        )
        for name, cb, req_m, allow_rep in timeline_specs:
            seq_str = key_of(name)
            dispatcher.bind(
                seq_str,
                ShortcutBinding(
                    cb,
                    skip_if_typing=not has_command_modifier(seq_str),
                    req_media=req_m,
                    allow_repeat=allow_rep,
                ),
            )

        # 5. Phím điều hướng chuẩn cố định (chỉ gán nếu chưa bị phím cấu hình chiếm)
        dispatcher.bind("Left", ShortcutBinding(lambda: station._step_position(-1000), skip_if_typing=True, req_media=True, allow_repeat=True, allow_in_fullscreen=True))
        dispatcher.bind("Right", ShortcutBinding(lambda: station._step_position(1000), skip_if_typing=True, req_media=True, allow_repeat=True, allow_in_fullscreen=True))
        dispatcher.bind("Home", ShortcutBinding(lambda: station.seek(0), skip_if_typing=True, req_media=True, allow_in_fullscreen=True))
        dispatcher.bind("End", ShortcutBinding(lambda: station.seek(station.audio_engine.real_duration_ms), skip_if_typing=True, req_media=True, allow_in_fullscreen=True))

        self._shortcut_dispatcher = dispatcher

    def _handle_ctrl_r(self):
        # Ctrl+R theo ngữ cảnh: Kịch bản = tạo lại đoạn đang chọn, Dựng phim = tính lại timeline
        idx = self._get_effective_tab_index()
        if idx == 1:
            self.script_editor_panel._action_regenerate_range()
        elif idx == 3:
            self.auto_edit_panel.trigger_recompute(immediate=True)

    def _handle_f5_action(self):
        if self._get_effective_tab_index() == 1 and self.script_editor_panel.vm.has_content():
            return
        self._start_processing()

    def _handle_global_space_playback(self):
        focused = QApplication.focusWidget()
        if isinstance(focused, (QLineEdit, QTextEdit, QPlainTextEdit)):
            return
        if self._get_effective_tab_index() == 3:
            return
        if hasattr(self, "media_studio") and self.media_studio and self.media_studio.isVisible():
            self.media_studio.toggle_play()

    def _selection_context(self) -> str:
        """
        Nơi Delete / Ctrl+A tác động: "timeline" (vừa bấm vào timeline), "script" (danh sách khối), "pool" (Media Pool)
        hoặc "". Theo trang ĐANG HIỆN chứ không theo _get_effective_tab_index: hàm đó coi panel thu gọn / trang Kịch
        bản trống là Media Pool, nên Delete từng xoá ngầm clip trong Media Pool đang bị ẩn.
        """
        if self._timeline_has_focus():
            return "timeline"
        if self._active_page == 1:
            return "script" if self.script_editor_panel.vm.has_content() else ""
        return "pool" if self._active_page == 0 else ""

    def _handle_select_all(self):
        """Ctrl+A: chọn tất cả ở nơi đang thao tác (ô nhập chữ tự giữ Ctrl+A: binding bỏ qua khi đang gõ)."""
        ctx = self._selection_context()
        if ctx == "timeline":
            self.media_studio.audio_station.timeline_canvas.select_all()
        elif ctx == "script":
            self.script_editor_panel.virtual_list.select_all()
        elif ctx == "pool":
            self.queue_panel.tree_widget.selectAll()

    def _handle_timeline_clipboard(self, clip_op: str):
        if not self._timeline_has_focus():
            return
        canvas = self.media_studio.audio_station.timeline_canvas
        if clip_op == "copy":
            msg = canvas.copy_selection()
        elif clip_op == "cut":
            msg = canvas.cut_selection()
        else:
            msg = canvas.paste_at_playhead()
        if msg:
            event_bus.notify.emit("info", msg, 1800)

    def _handle_context_delete(self):
        if isinstance(QApplication.focusWidget(), (QLineEdit, QTextEdit, QPlainTextEdit)):
            return
        # Delete theo nơi đang thao tác: trước đây đi theo tab bên trái, đang mở Media Pool mà bôi đen trên timeline rồi
        # bấm Delete là xoá nhầm clip trong Media Pool
        ctx = self._selection_context()
        if ctx == "timeline":
            if not self.media_studio.audio_station.timeline_canvas.delete_selection():
                event_bus.notify.emit("info", "Chưa chọn clip hay khối phụ đề nào trên timeline.", 1500)
        elif ctx == "pool":
            self.queue_panel.handle_smart_delete()
        elif ctx == "script":
            self.script_editor_panel._action_delete_blocks()

    def _fx_wrap(self) -> bool:
        """Đúng khi lời gọi này là lời gọi ngoài cùng: hàm gọi sẽ tự chạy lại chính nó bên dưới lớp chuyển cảnh."""
        fx = getattr(self, "_fx", None)
        if fx is None or fx.active:
            return False
        fx.flush()   # Thay đổi trước còn chờ lớp phủ lên hình: áp nó trước để giữ đúng thứ tự
        return True

    # ---- Vùng thật sự thay đổi của từng kịch bản: chỉ phủ + dựng lại đúng vùng đó ----
    #  Đổi tab panel bên (panel đang mở)    -> chỉ panel bên; preview, media track, sidebar giữ nguyên, video vẫn chạy
    #  Mở lại panel đang thu gọn            -> không phủ: lò xo trượt panel ra đã là hiệu ứng của chính nó
    #  Thu gọn panel                        -> không phủ: lò xo trượt panel vào, không có nội dung mới nào cần nạp
    #  Đang ở Cài đặt -> bấm tab / đóng      -> vùng nội dung (preview bị Cài đặt che nên thật sự hiện lại); sidebar giữ
    #  Cài đặt mở từ / về Dashboard          -> cả cửa sổ (đổi cả khung)
    #  Dashboard <-> Workspace, đổi theme   -> cả cửa sổ
    def _page_switch_scope(self, page_index):
        """Trả về vùng phủ cho việc đổi trang panel bên, hoặc False nếu không cần hiệu ứng."""
        if self._settings_open:
            return self.content_stack
        if self.stack.currentIndex() != 1:
            return None
        if page_index is None:
            return False
        if self._side_morph_running():
            # Đang trượt bề rộng: phủ thêm lớp snapshot lên panel đang co giãn = chớp/nháy và xé hình.
            # Chính animation bề rộng đã là hiệu ứng chuyển cảnh.
            return False
        if not self._side_collapsed():
            return self.side_panel
        # Mở lại panel đang thu gọn: chính lò xo lo phần trượt ra. Trước đây phủ thêm lớp skeleton ~1s
        # đúng khung panel sắp hiện; lò xo xong sau vài trăm ms nên lớp phủ còn đè lên video/media = "bóng ma".
        return False

    def _settings_scope(self):
        if self.stack.currentIndex() != 1 or self._settings_return_home:
            return None
        return self.content_stack

    def _paint_video_into_snapshot(self, painter):
        vp = getattr(getattr(self, "media_studio", None), "video_preview", None)
        if vp is not None:
            vp.paint_snapshot(painter, self)

    def show_dashboard(self):
        if self._fx_wrap():
            return self._fx.run(self.show_dashboard, PAGE_MS)
        if self._settings_open:
            self._settings_return_home = False
            self._cancel_settings()
        from src.services import project_service
        self.welcome_dashboard.set_recent_projects(project_service.recent_projects())
        self.welcome_dashboard.set_active_project(self.project_path, self._project_has_content())
        self.stack.setCurrentIndex(0)
        self.menuBar().hide()

    # ---------------- Dự án (.sesproj) ----------------
    def _project_has_content(self) -> bool:
        seq = self.media_studio.timeline_sequence
        return (
            not self.queue_manager.is_empty()
            or bool(seq.all_clips())
            or any(bool(getattr(t, "subtitle_blocks", None)) for t in seq.caption_tracks())
        )

    def _update_window_title(self):
        from src.services import project_service
        name = project_service.project_name(self.project_path) if self.project_path else "Dự án chưa đặt tên"
        self.setWindowTitle(f"{name} — {APP_TITLE}")

    def _confirm_leave_project(self, exiting: bool = False) -> bool:
        """
        Rời dự án hiện tại (mở/tạo dự án khác, thoát). Dự án đã có file thì tự lưu luôn; dự án chưa đặt tên mà có
        nội dung thì hỏi, vì đóng là mất. Kịch bản sửa dở cũng hỏi lưu như khi đổi sequence.
        """
        if not self._confirm_leave_timeline_script(exiting=exiting):
            return False
        if self.project_path:
            return self._save_project()
        if not self._project_has_content():
            return True
        from src.ui.components.themed_confirm_dialog import ThemedConfirmDialog
        n_pool = len(self.queue_panel.tree_widget.queue_items) + len(self.queue_panel.tree_widget._caption_items)
        n_clips = len(self.media_studio.timeline_sequence.all_clips())
        detail = f"Dự án chưa đặt tên · {n_pool} tài nguyên trong Pool · {n_clips} clip trên Timeline"
        ans = ThemedConfirmDialog.ask_save(
            self,
            title="Lưu dự án trước khi thoát?" if exiting else "Lưu dự án hiện tại?",
            message="Dự án hiện tại chưa được lưu thành tệp. Bạn có muốn lưu lại các thay đổi không?",
            detail=detail,
            icon_name="save",
            primary_text="Lưu & Thoát" if exiting else "Lưu dự án",
            discard_text="Không lưu",
            cancel_text="Hủy",
        )
        if ans == ThemedConfirmDialog.CANCEL:
            return False
        return self._save_project() if ans == ThemedConfirmDialog.SAVE else True

    def _ask_project_name(self, title: str, on_name, ok_text: str = "Tạo dự án"):
        """
        Hỏi tên dự án bằng thẻ ngay trên giao diện (trang chủ, hoặc đầu Media Pool khi đang làm việc), không popup.
        App tự tạo thư mục dự án; on_name(tên) chạy khi người dùng bấm đồng ý.
        """
        from src.services import project_service
        from src.ui.components.inline_card import NameForm
        form = NameForm(title, f"Tên dự án (app tự tạo thư mục trong {project_service.projects_root()}):",
                        project_service.suggest_project_name(), ok_text=ok_text)
        if self.stack.currentIndex() == 0:
            card = self.welcome_dashboard.inline_card
        else:
            self._show_page(0)
            card = self.queue_panel.inline_card
        card.present(form, on_accept=lambda f: on_name(f.value()))

    def _create_project_file(self, name: str) -> str:
        from src.services import project_service
        try:
            path = project_service.create_project_folder(name)
        except OSError as ex:
            event_bus.notify.emit("error", f"Không tạo được thư mục dự án: {ex}", 4000)
            return ""
        event_bus.notify.emit("success", f"Đã tạo thư mục dự án: {os.path.dirname(path)}", 3000)
        return path

    def _reset_workspace(self):
        """Dọn sạch Media Pool, timeline, kịch bản để nạp dự án khác (không ghi gì xuống đĩa)."""
        from src.core.sequence import Sequence
        self._loading_project = True
        try:
            self.queue_manager.clear_all()
            # Undo Media Pool không được quay về pool của dự án trước
            self.queue_panel.tree_widget.history.clear_history()
            self.media_studio.replace_timeline(Sequence("Timeline"))
            self.script_editor_panel.vm.eject_script()
            self._set_editor_sources([])
            self.script_editor_panel._update_editor_control_states()
            self.timeline_history.reset()
            self._undo_order.clear()
            self._redo_order.clear()
            self._undo_gesture.reset()
        finally:
            self._loading_project = False

    def _new_project(self):
        if not self._confirm_leave_project():
            return

        def create(name: str):
            path = self._create_project_file(name)
            if not path:
                return

            def apply():
                self._reset_workspace()
                self.project_path = path
                self._write_project()
                self._update_window_title()
                self.show_workspace()
                self._show_page(0)
            # Một lần chuyển cảnh cho cả chuỗi: chụp màn hình NGAY lúc bấm "Tạo dự án" (trước khi thẻ nhập tên ẩn và
            # workspace vẽ lại), rồi mới dọn workspace + đổi trang phía sau lớp phủ. Trước đây show_workspace() xếp
            # chuyển cảnh nhưng _show_page(0) ngay sau đó flush() áp dụng luôn: media track/preview lộ ra tức thì,
            # chỉ cột trái có chuyển cảnh, còn dọn workspace thì chạy thẳng trên màn hình (giật).
            if self._fx_wrap():
                self._fx.run(apply, PAGE_MS)
            else:
                apply()
        self._ask_project_name("Dự án mới", create)

    def _open_project_dialog(self):
        from PySide6.QtWidgets import QFileDialog
        from src.services import project_service
        base = os.path.dirname(self.project_path) if self.project_path else os.path.join(os.path.expanduser("~"), "Documents")
        path, _ = QFileDialog.getOpenFileName(self, "Mở dự án", base, project_service.PROJECT_FILTER)
        if path:
            self._open_project(path)

    def _open_project(self, path: str):
        from src.services import project_service
        if not os.path.isfile(path):
            event_bus.notify.emit("warning", f"Không còn tệp dự án: {path}", 3500)
            project_service.forget_recent(path)
            self.welcome_dashboard.set_recent_projects(project_service.recent_projects())
            return
        if self.project_path and os.path.normcase(os.path.abspath(path)) == os.path.normcase(os.path.abspath(self.project_path)):
            self.show_workspace()
            return
        if not self._confirm_leave_project():
            return
        data = project_service.load_project(path)
        if data is None:
            from src.ui.components.themed_confirm_dialog import ThemedConfirmDialog
            ThemedConfirmDialog.ask_warning(self, title="Mở dự án", message="Tệp dự án hỏng hoặc không đúng định dạng.")
            return
        if getattr(self, "_project_open_pending", False):
            return
        # Như các app lớn (Figma, Linear, YouTube): phủ ảnh màn hiện tại, nạp dự án phía sau lớp phủ, rồi tan vào
        # skeleton dựng từ chính cây widget của workspace vừa nạp (đúng từng panel, toolbar, track thật - không phải
        # bố cục giả cố định), chờ khung video ra frame đầu rồi mới lộ. Lần đầu khung video GPU khởi tạo Direct3D
        # chặn UI ~0.5s: xảy ra sau lớp phủ thay vì lộ ra màn hình.
        self._project_open_pending = True
        if self._fx_wrap():
            vp = self.media_studio.video_preview
            self._fx.run(lambda: self._apply_opened_project(path, data), PAGE_MS,
                         ready=lambda: (not vp._has_video) or vp._has_received_frame)
        else:
            self._apply_opened_project(path, data)

    def _apply_opened_project(self, path: str, data: dict):
        try:
            self._apply_opened_project_inner(path, data)
        finally:
            self._project_open_pending = False

    def _apply_opened_project_inner(self, path: str, data: dict):
        from src.services import project_service
        from src.audio import media_io
        self._loading_project = True
        self.setUpdatesEnabled(False)
        try:
            timeline = data["timeline"]
            saved_active_cap = timeline.active_caption_track
            saved_cap_blocks = {id(ct): list(getattr(ct, "subtitle_blocks", []) or []) for ct in timeline.caption_tracks()}
            for c in timeline.all_clips():
                c_path = c.get("path", "")
                c_dur = int(c.get("media_dur_ms") or c.get("src_dur_ms") or 0)
                if c_path and c_dur > 0:
                    media_io.seed_media_cache(c_path, c_dur)

            tree = self.queue_panel.tree_widget
            tree.history.clear_history()
            tree._import_tree_state(data["media_pool"], overrides=data["output_overrides"])
            self.media_studio.replace_timeline(timeline)
            # replace_timeline -> audio_loaded có thể kích hoạt _on_audio_loaded ghi đè blocks cũ vào track đang active: khôi phục đúng blocks của dự án
            for ct in timeline.caption_tracks():
                restored = saved_cap_blocks.get(id(ct))
                if restored:
                    ct.subtitle_blocks = restored
                elif ct.caption_source and os.path.isfile(ct.caption_source):
                    parsed = self._parse_caption_file(ct.caption_source)
                    if parsed:
                        ct.subtitle_blocks = parsed

            main_cap = timeline.caption_main
            # Trỏ active_cap về main_cap TRƯỚC khi nạp main_cap để tín hiệu blocks_updated không ghi đè sang C2/C3
            timeline.set_active_caption_track(main_cap)
            if getattr(main_cap, "subtitle_blocks", None):
                if saved_active_cap is main_cap:
                    cap_src = getattr(main_cap, "caption_source", "") or ""
                    if cap_src:
                        self.script_editor_panel.load_blocks_direct(
                            list(main_cap.subtitle_blocks), timeline.name or "Phụ đề",
                            save_path=cap_src,
                        )
                        self._set_editor_sources([])
                    else:
                        self.script_editor_panel.load_blocks_direct(
                            list(main_cap.subtitle_blocks), f"{main_cap.name} · Phụ đề Timeline",
                            save_path=None,
                        )
                        self._set_editor_sources(timeline.dialogue_paths())
                    self.script_editor_panel._update_timeline_blocks()
                    self._last_focused_caption_track = main_cap
                else:
                    # Editor chưa nạp C1 nên không đặt _last_focused_caption_track = main_cap (tránh ghi đè C1 bằng rỗng khi focus sang C2)
                    self._last_focused_caption_track = None
            else:
                self._load_sequence_script(replace_editor=True)
                main_cap.subtitle_blocks = list(self.script_editor_panel.vm.blocks)
                self._last_focused_caption_track = main_cap

            if saved_active_cap is not main_cap and saved_active_cap in timeline.tracks:
                timeline.set_active_caption_track(saved_active_cap)
                self._on_caption_track_focused(saved_active_cap)
            if not timeline.all_clips():
                all_cap_blocks = [b for ct in timeline.caption_tracks() for b in (getattr(ct, "subtitle_blocks", None) or ())]
                self.media_studio.audio_station.timeline_canvas.ensure_caption_duration(all_cap_blocks, keep_view=False)
            self._reset_timeline_history()

            keep_paths = set(self.queue_manager.paths()) | {c.get("path", "") for c in timeline.all_clips() if c.get("path")}
            media_io.prune_caches(keep_paths)
        finally:
            self._loading_project = False
            self.setUpdatesEnabled(True)
        self.project_path = path
        project_service.remember_recent(path)
        self._update_window_title()
        self._sync_primary_action_state()
        missing = [p for p in self.queue_manager.paths() if not os.path.exists(p)]
        if missing:
            event_bus.notify.emit("warning", f"{len(missing)} media không còn ở vị trí cũ (Offline). Chỉnh sửa > Quản lý clip > Liên kết lại.", 4500)
        self.show_workspace()
        self._show_page(0)

    def _sync_editor_to_active_caption_track(self, *, commit_ime: bool = False) -> None:
        panel = getattr(self, "script_editor_panel", None)
        studio = getattr(self, "media_studio", None)
        if panel is None or studio is None:
            return
        if commit_ime:
            panel.commit_pending_edits()
            if panel.editor_stack.currentIndex() == 1:
                panel._doc_sync_timer.stop()
                panel.vm.sync_blocks_from_document_text(panel.doc_editor.toPlainText())
        seq = studio.timeline_sequence
        active_cap = getattr(seq, "active_caption_track", None)
        if active_cap is not None and active_cap in getattr(seq, "tracks", ()):
            active_cap.subtitle_blocks = list(panel.vm.blocks)

    def _is_project_only_caption_track(self, track) -> bool:
        seq = self.media_studio.timeline_sequence
        if track is None or getattr(track, "caption_source", ""):
            return False
        return track is not getattr(seq, "caption_main", None) or not seq.dialogue_paths()

    def _save_project(self, save_as: bool = False) -> bool:
        """
        save_as: hỏi tên bằng thẻ rồi lưu vào thư mục dự án mới (bất đồng bộ). Dự án chưa đặt tên cần lưu ngay
        (thoát, chuyển dự án) thì tự đặt tên 'Dự án chưa đặt tên N', không hỏi.
        """
        from src.services import project_service
        if save_as:
            def chosen(name: str):
                path = self._create_project_file(name)
                if path:
                    self.project_path = path
                    self._write_project(flush_edits=True)
            self._ask_project_name("Lưu dự án thành", chosen, ok_text="Lưu")
            return True
        if not self.project_path:
            path = self._create_project_file(project_service.suggest_project_name("Dự án chưa đặt tên"))
            if not path:
                return False
            self.project_path = path
        return self._write_project(flush_edits=True)

    def _save_all(self):
        """
        Ctrl+S: lưu dự án kèm mọi track phụ đề (C1/C2/C3...).
        Track có tệp nguồn (C1 gắn media hoặc track có caption_source) thì ghi cả ra tệp SRT;
        track dịch/timeline chưa có tệp riêng được lưu trực tiếp trong tệp dự án .sesproj.
        """
        panel, vm = self.script_editor_panel, self.script_editor_panel.vm
        seq = self.media_studio.timeline_sequence
        active_cap = getattr(seq, "active_caption_track", None)
        has_project = self._project_has_content() or bool(self.project_path)
        in_project_only_track = has_project and self._is_project_only_caption_track(active_cap)
        saved_captions = False
        if vm.blocks and vm.is_dirty:
            self._sync_editor_to_active_caption_track(commit_ime=True)
            mode, text = panel.editor_stack.currentIndex(), panel.doc_editor.toPlainText()
            if in_project_only_track:
                # Track dịch/phụ đề phụ chưa gắn file SRT riêng: lưu vào .sesproj, không ghi đè SRT gốc của C1 và không bật hộp Xuất
                ok, info = True, None
            elif self._editor_follows_timeline():
                ok, info = vm.save_multi_clip_session(mode, text)  # Tách phụ đề về đúng SRT của từng clip
            elif vm.current_file_path:
                ok, info = vm.save_to_disk(vm.current_file_path, mode, text)
            else:
                # Kịch bản rời, chưa có tệp và không thuộc clip nào: phải để người dùng chọn nơi lưu
                ok, info = False, None
                panel._open_export_dialog()
            saved_captions = ok
            if not ok and info is not None:
                event_bus.notify.emit("error", f"Không lưu được phụ đề: {info}", 3500)
        if not self.project_path:
            if not self._project_has_content():
                if saved_captions:
                    event_bus.notify.emit("success", "Đã lưu phụ đề.", 2000)
                return
            self._save_project(save_as=True)  # Dự án chưa có tên: hỏi tên như Premiere
            return
        if self._write_project(flush_edits=True):
            if in_project_only_track and vm.is_dirty:
                vm._last_saved_state = [b.to_dict() for b in vm.blocks]
                vm._set_dirty(False)
            event_bus.notify.emit("success", "Đã lưu dự án và phụ đề." if saved_captions else "Đã lưu dự án.", 2000)

    def _write_project(self, *, flush_edits: bool = False) -> bool:
        from src.services import project_service
        self._sync_editor_to_active_caption_track(commit_ime=flush_edits)
        ok = project_service.save_project(
            self.project_path, self.queue_panel.tree_widget._export_tree_state(), self.queue_manager.get_overrides(),
            self.media_studio.timeline_sequence)
        if ok:
            project_service.remember_recent(self.project_path)
            self._update_window_title()
            if flush_edits:
                panel = self.script_editor_panel
                active_cap = getattr(self.media_studio.timeline_sequence, "active_caption_track", None)
                if panel.vm.is_dirty and self._is_project_only_caption_track(active_cap):
                    panel.vm._last_saved_state = [b.to_dict() for b in panel.vm.blocks]
                    panel.vm._set_dirty(False)
        else:
            event_bus.notify.emit("error", "Không lưu được dự án.", 3500)
        return ok

    def _schedule_autosave(self, *_args):
        # Như Premiere: dự án đã có file thì tự lưu sau mỗi thay đổi (gom các thay đổi liên tiếp, lưu 1 lần)
        if getattr(self, "_loading_project", False) or not self.project_path:
            return
        # Thư mục dự án vừa bị xoá/đổi tên ngoài app: đừng cố lưu (trước đây bắn "Không lưu được dự án" liên tục)
        if not os.path.isdir(os.path.dirname(os.path.abspath(self.project_path))):
            return
        self._autosave_timer.start()

    def _forget_recent_project(self, path: str):
        from src.services import project_service
        project_service.forget_recent(path)
        self.welcome_dashboard.set_recent_projects(project_service.recent_projects())

    def _set_project_status(self, path: str, status: str):
        from src.services import project_service
        if project_service.set_project_status(path, status):
            self.welcome_dashboard.set_recent_projects(project_service.recent_projects())

    def _is_active_project_path(self, path: str) -> bool:
        return bool(
            self.project_path
            and path
            and os.path.normcase(os.path.abspath(path)) == os.path.normcase(os.path.abspath(self.project_path))
        )

    def _refresh_dashboard_projects(self):
        from src.services import project_service
        self.welcome_dashboard.set_recent_projects(project_service.recent_projects())
        self.welcome_dashboard.set_active_project(self.project_path, self._project_has_content())

    def _rename_project(self, path: str, new_name: str = ""):
        from src.services import project_service

        if not os.path.isfile(path):
            event_bus.notify.emit("warning", f"Không còn tệp dự án: {path}", 3500)
            project_service.forget_recent(path)
            self._refresh_dashboard_projects()
            return

        new_name = str(new_name or "").strip()
        old_name = project_service.project_name(path)
        if not new_name or new_name == old_name:
            self._refresh_dashboard_projects()
            return

        was_active = self._is_active_project_path(path)
        if was_active and self._autosave_timer.isActive():
            self._autosave_timer.stop()
            self._write_project()
        try:
            new_path = project_service.rename_project(path, new_name)
        except FileExistsError as ex:
            event_bus.notify.emit("warning", str(ex), 3500)
            self._refresh_dashboard_projects()
            return
        except OSError as ex:
            event_bus.notify.emit("error", f"Không đổi được tên dự án: {ex}", 4000)
            self._refresh_dashboard_projects()
            return
        if was_active:
            self.project_path = new_path
            self._update_window_title()
        self._refresh_dashboard_projects()
        final_name = project_service.project_name(new_path)
        if final_name != old_name:
            event_bus.notify.emit("success", f"Đã đổi tên dự án thành '{final_name}'.", 2500)

    def _delete_project(self, path: str):
        # Hoãn sang nhịp event-loop kế tiếp: nếu xoá ngay trong signal của thẻ dự án thì bước
        # dựng lại danh sách sẽ huỷ chính thẻ đang phát signal -> Qt treo/không tắt được app.
        QTimer.singleShot(0, lambda: self._delete_project_now(path))

    def _delete_project_now(self, path: str):
        from src.services import project_service
        from src.ui.components.themed_confirm_dialog import ThemedConfirmDialog

        if not os.path.isfile(path):
            project_service.forget_recent(path)
            self._refresh_dashboard_projects()
            event_bus.notify.emit("info", "Dự án không còn trên đĩa, đã xóa khỏi danh sách gần đây.", 3000)
            return

        name = project_service.project_name(path)
        managed = project_service.is_managed_project_folder(path)
        if managed:
            detail = (
                f"Thư mục dự án sẽ bị xóa vĩnh viễn:\n{os.path.dirname(path)}\n"
                "(Các tệp video/âm thanh gốc nằm ngoài thư mục này vẫn được giữ nguyên.)"
            )
        else:
            detail = (
                f"Tệp dự án sẽ bị xóa vĩnh viễn:\n{path}\n"
                "(Các tệp video/âm thanh gốc vẫn được giữ nguyên.)"
            )

        confirmed = ThemedConfirmDialog.ask_confirm(
            self,
            title="Xóa dự án",
            message=f"Bạn có chắc muốn xóa dự án \"{name}\"?",
            detail=detail,
            icon_name="trash",
            tone="danger",
            primary_text="Xóa dự án",
            cancel_text="Hủy",
        )
        if not confirmed:
            return

        was_active = self._is_active_project_path(path)
        if was_active:
            # Dừng tự lưu và bỏ đường dẫn TRƯỚC khi dọn workspace: tránh mọi lượt lưu rơi vào thư mục sắp xoá
            self._autosave_timer.stop()
            self.project_path = None
            self._reset_workspace()
            self._update_window_title()
            self._sync_primary_action_state()

        try:
            project_service.delete_project(path)
        except OSError as ex:
            event_bus.notify.emit("error", f"Không xóa được dự án: {ex}", 4000)
            self._refresh_dashboard_projects()
            return

        self._refresh_dashboard_projects()
        event_bus.notify.emit("success", f"Đã xóa dự án '{name}'.", 2500)

    def show_workspace(self):
        if self._fx_wrap() and self.stack.currentIndex() != 1:
            return self._fx.run(self.show_workspace, PAGE_MS)
        self.stack.setCurrentIndex(1)
        self.menuBar().hide()
        self._sync_splitter_sizes()

    def _sync_splitter_sizes(self):
        if self._side_morph_running():
            return   # Đang trượt: từng khung hình tự đặt kích thước, không giật về đích giữa chừng
        total_w = self.main_h_splitter.width() or self.width() or 1440
        side_w = self._last_side_width if self.side_panel.isVisible() else 0
        if side_w:
            # Cửa sổ hẹp: panel không được chiếm quá phần còn lại sau khi chừa vùng preview/timeline
            side_w = min(side_w, max(self.SIDE_PANEL_MIN_W, total_w - self.MEDIA_MIN_W))
        self.main_h_splitter.setSizes([side_w, max(self.MEDIA_MIN_W, total_w - side_w)])

    SIDE_MIN_OPEN_PX = 40   # Panel bên hẹp hơn mức này coi như đã thu gọn

    def _side_morph_running(self) -> bool:
        timer = self._side_timer
        return timer is not None and timer.isActive()

    def _side_width_budget(self) -> int:
        """Bề rộng tối đa panel bên được phép chiếm, luôn chừa MEDIA_MIN_W cho preview/timeline (0 = chưa bố cục)."""
        total = self.main_h_splitter.width() or self.width() or 0
        return max(0, total - self.MEDIA_MIN_W)

    def _apply_side_responsive(self):
        """Cửa sổ hẹp thì panel bên nhường chỗ: hạ bề rộng, không đủ chỗ thì tự thu (mở lại khi rộng ra)."""
        if not self.isVisible() or self.stack.currentIndex() != 1:
            return
        budget = self._side_width_budget()
        if 0 < budget < self.SIDE_PANEL_MIN_W:
            if self._active_page is not None:
                self._side_previous_page = self._active_page
                self._side_auto_collapsed = True
                self._show_page(None)
            return
        if self._active_page is None:
            if self._side_auto_collapsed and self._side_previous_page is not None:
                page = self._side_previous_page
                self._side_auto_collapsed = False
                self._side_previous_page = None
                self._show_page(page)
            return
        target = min(self._last_side_width, budget)
        if target != self._last_side_width:
            self._last_side_width = target
            self._morph_side_width(target)

    def _on_splitter_hold_start(self):
        """Người dùng bấm giữ tay kéo resize: bật và khóa lớp phủ liên tục cho tới khi nhả chuột."""
        self._resize_veil_held = True
        self._resize_veil_timer.stop()
        self._begin_preview_resize()

    def _on_splitter_hold_end(self):
        """Người dùng nhả tay kéo resize: thả khóa và fade-out lớp phủ mượt mà."""
        if not self._resize_veil_held:
            return
        self._resize_veil_held = False
        self._end_preview_resize()

    def _on_splitter_moved(self, *_args):
        """Người dùng kéo tay chia panel: che mờ preview như khi trượt panel."""
        self._begin_preview_resize()

    def _begin_preview_resize(self):
        """Đang kéo/đổi kích thước: phủ mờ khít preview, fade-in êm và tạm ẩn GPU, chờ thả tay mới vẽ lại."""
        veil = getattr(self, "_resize_veil", None)
        preview = getattr(getattr(self, "media_studio", None), "video_preview", None)
        if veil is None or preview is None:
            return
        # Căn lớp phủ khớp 100% pixel-for-pixel theo kích thước video_preview qua API thư viện ResizeVeil.fit_to
        veil.fit_to(preview, self.media_studio)
        preview.begin_resize_suspend()
        preview.sync_transition_opacity(0.35)   # phụ đề mờ nhẹ để lớp phủ hiện rõ, không chớp hình
        veil.fade_in()
        if self._resize_veil_held:
            self._resize_veil_timer.stop()
        else:
            self._resize_veil_timer.start(self.RESIZE_VEIL_SETTLE_MS)

    def _end_preview_resize(self):
        """Thả tay: fade-out lớp phủ mượt mà, trả độ sáng và khôi phục preview đúng một lần."""
        if self._resize_veil_held or self._side_morph_running() or bool(QApplication.mouseButtons() & Qt.LeftButton):
            if not self._resize_veil_held:
                self._resize_veil_timer.start(self.RESIZE_VEIL_SETTLE_MS)
            return
        veil = getattr(self, "_resize_veil", None)
        if veil is not None:
            veil.fade_out()
        preview = getattr(getattr(self, "media_studio", None), "video_preview", None)
        if preview is not None:
            preview.sync_transition_opacity(None)
            preview.end_resize_suspend()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # Bố cục thích ứng: cửa sổ hẹp thì panel bên hạ bề rộng hoặc tự thu, không đè lên preview
        self._apply_side_responsive()
        self._begin_preview_resize()

    def _apply_side_width(self, width_px: int):
        """Đặt bề rộng panel bên và chia lại splitter trong cùng một khung hình (lúc chạy animation lẫn lúc chốt)."""
        w = max(0, int(width_px))
        # Khi bề rộng = 0 (nhịp lead-in 28ms đầu), ẩn luôn 1px handle để media_studio không nhích dù chỉ 1px
        want_handle = 0 if w == 0 else 1
        if self.main_h_splitter.handleWidth() != want_handle:
            self.main_h_splitter.setHandleWidth(want_handle)
        # Trong lúc trượt phải bỏ nấc tối thiểu 320px, nếu không splitter sẽ chặn không cho panel hẹp lại
        self.side_panel.setMinimumWidth(0 if w < self.SIDE_PANEL_MIN_W else self.SIDE_PANEL_MIN_W)
        self.side_panel.setMaximumWidth(w)
        # Đóng băng nội dung ở đúng bề rộng tối thiểu khi panel đang hẹp hơn: layout bên trong (danh sách
        # khối, timecode, toolbar) không phải chia lại mỗi khung hình — đây là thứ làm UI thread bận nên
        # Qt bỏ khung hình, khiến preview nhảy cóc lúc thu. Phần dư bị panel cắt, không lộ ra ngoài.
        # Chỉ đổi trạng thái một lần: gọi setFixedWidth mỗi khung hình vẫn ép layout lại (đốt đúng khung hình giữa đường).
        frozen = w < self.SIDE_PANEL_MIN_W
        if frozen != self._side_inner_frozen:
            self._side_inner_frozen = frozen
            if frozen:
                self.side_splitter.setFixedWidth(self.SIDE_PANEL_MIN_W)
            else:
                self.side_splitter.setMinimumWidth(0)
                self.side_splitter.setMaximumWidth(self.MAX_WIDGET_W)
        # Bỏ qua khung hình trùng bề rộng: mỗi lần setSizes là một lượt bố cục lại preview video (nguồn gốc chớp hình)
        if self.main_h_splitter.sizes()[:1] == [w]:
            return
        # Cửa sổ chưa bố cục xong (splitter còn rộng ~0) thì lấy bề rộng cửa sổ làm mốc, tránh chia sai tỉ lệ
        total = max(self.MEDIA_MIN_W, self.main_h_splitter.width() or self.width() or 1440)
        self.main_h_splitter.setSizes([w, max(self.MEDIA_MIN_W, total - w)])

    def _finish_side_morph(self):
        """Chốt trạng thái sau khi trượt: về 0 thì ẩn panel, ngược lại trả panel về đúng nấc tối thiểu."""
        if self.main_h_splitter.handleWidth() != 1:
            self.main_h_splitter.setHandleWidth(1)
        if int(self._side_morph_target) <= 0:
            self.side_panel.hide()
            self.side_panel.setMinimumWidth(self.SIDE_PANEL_MIN_W)
            self.side_panel.setMaximumWidth(self.MAX_WIDGET_W)
            total = max(self.MEDIA_MIN_W, self.main_h_splitter.width() or self.width() or 1440)
            self.main_h_splitter.setSizes([0, max(self.MEDIA_MIN_W, total)])
            return
        self.side_panel.setMinimumWidth(self.SIDE_PANEL_MIN_W)
        self.side_panel.setMaximumWidth(self.MAX_WIDGET_W)
        self._sync_splitter_sizes()

    def _on_side_morph_tick(self):
        """Một nhịp tự vẽ: nội suy bề rộng theo thời gian thực với đường cong easing (không phụ thuộc driver Qt)."""
        elapsed = time.perf_counter() - self._side_started_at
        if elapsed <= 0.0:
            # Đang trong 28ms lead-in: chờ DwmSurfaceGuard phủ xong trên DWM trước khi dịch chuyển 1 pixel đầu tiên
            return
        progress = elapsed / (self._side_duration_ms / 1000.0)
        if progress >= 1.0:
            self._stop_side_morph()
            self._begin_preview_resize()
            self._apply_side_width(self._side_morph_target)
            self._finish_side_morph()
            # Chốt xong bố cục cuối cùng: giữ veil thêm ~12ms cho khung cuối ổn định rồi fade-out 1 lần
            if not self._resize_veil_held:
                self._resize_veil_timer.start(12)
            return
        eased = self._side_ease.valueForProgress(progress)
        value = self._side_from + (self._side_morph_target - self._side_from) * eased
        self._begin_preview_resize()   # che mờ preview: nội dung đang đổi bề rộng không phải vẽ lại từng khung
        self._apply_side_width(int(round(value)))

    def _side_tick_interval_ms(self) -> int:
        """Nhịp vẽ khớp tần số quét màn hình: 100Hz -> 10ms, 120Hz -> 8ms, 240Hz -> 4ms.

        Vẽ nhanh hơn tần số quét là công vô ích (VSync gộp khung lại); chậm hơn thì mắt thấy giật.
        """
        screen = self.screen()
        rate = float(screen.refreshRate() or 0.0) if screen is not None else 0.0
        if rate <= 0:
            return self.SIDE_MORPH_TICK_MS
        return max(4, min(16, int(round(1000.0 / rate))))

    def _morph_side_width(self, target_px: int):
        """Panel bên trượt ra/vào bằng easing in/out thay vì ẩn/hiện tức thì (bấm activity bar không còn giật cục)."""
        target = max(0, int(target_px))
        budget = self._side_width_budget()
        if target > 0 and budget >= self.SIDE_PANEL_MIN_W:
            # Không mở rộng quá chỗ còn lại sau khi chừa vùng preview/timeline
            target = min(target, budget)
            self._last_side_width = target
        if self._side_morph_running():
            # Đổi đích giữa đường: rebase tại bề rộng hiện tại, giữ tỉ lệ thời gian còn lại
            # (không restart, không nhảy hình), đúng ý "đổi ý thì chuyển hướng".
            now = time.perf_counter()
            progress = min(1.0, (now - self._side_started_at) / (self._side_duration_ms / 1000.0))
            self._side_from = float(self.side_panel.width())
            self._side_duration_ms = max(self.SIDE_MORPH_TICK_MS, int(self.SIDE_MORPH_MS * (1.0 - progress)))
            self._side_started_at = now
            self._side_morph_target = target
            return
        self._side_morph_target = target
        current = float(self.side_panel.width()) if self.side_panel.isVisible() else 0.0
        if not self.isVisible() or abs(current - target) <= 0.5:
            if target > 0 and not self.side_panel.isVisible():
                self.side_panel.setMinimumWidth(0)
                self.side_panel.setMaximumWidth(0)
                self.side_panel.show()
            self._apply_side_width(target)
            self._finish_side_morph()
            return
        # Bật lớp phủ blur + DwmSurfaceGuard TRƯỚC khi side_panel.show() làm xê dịch splitter
        self._begin_preview_resize()
        if target > 0 and not self.side_panel.isVisible():
            # Đóng băng nội dung panel và hiện ở bề rộng 0 + handleWidth=0 (0.0px xê dịch trong 28ms lead-in!)
            if not self._side_inner_frozen:
                self._side_inner_frozen = True
                self.side_splitter.setFixedWidth(self.SIDE_PANEL_MIN_W)
            self.main_h_splitter.setHandleWidth(0)
            self.side_panel.setMinimumWidth(0)
            self.side_panel.setMaximumWidth(0)
            self.side_panel.show()
            total = max(self.MEDIA_MIN_W, self.main_h_splitter.width() or self.width() or 1440)
            self.main_h_splitter.setSizes([0, max(self.MEDIA_MIN_W, total)])
            current = 0.0
        timer = self._side_timer
        if timer is None:
            timer = QTimer(self.side_panel)   # Cha là panel: Qt hủy panel là timer chết theo
            timer.setTimerType(Qt.PreciseTimer)
            timer.timeout.connect(self._on_side_morph_tick)
            self._side_timer = timer
        self._side_from = current
        self._side_duration_ms = self.SIDE_MORPH_MS
        self._side_started_at = time.perf_counter() + self.SIDE_MORPH_LEAD_IN_S
        timer.start(self._side_tick_interval_ms())

    def _stop_side_morph(self):
        """Dừng lượt trượt (khi tới đích hoặc khi cửa sổ đóng): không để callback chạm widget sắp hủy."""
        timer = self._side_timer
        if timer is not None:
            timer.stop()

    def _snap_side_morph(self):
        """Chốt ngay về trạng thái đích khi cửa sổ bị ẩn giữa lúc trượt (không để panel kẹt nửa đường)."""
        if not self._side_morph_running():
            return
        self._stop_side_morph()
        self._apply_side_width(self._side_morph_target)
        self._finish_side_morph()

    def _dispose_side_morph(self):
        """Đóng cửa sổ thật sự: dừng timer, tháo slot và trả timer cho Qt hủy (không còn callback sau đó)."""
        timer = self._side_timer
        if timer is None:
            return
        timer.stop()
        try:
            timer.timeout.disconnect(self._on_side_morph_tick)
        except (RuntimeError, TypeError):
            pass
        self._side_timer = None
        timer.deleteLater()

    def _side_collapsed(self) -> bool:
        return not self.side_panel.isVisible() or self.side_panel.width() < self.SIDE_MIN_OPEN_PX

    def _normalize_side_panel(self):
        """Panel bị kéo về ~0px vẫn 'đang hiện' với Qt: đưa về đúng trạng thái thu gọn (ẩn, bỏ chọn tab) để bấm tab
        lần sau mở lại đúng độ rộng cũ, và mọi kịch bản chỉ còn một kiểu thu gọn."""
        if self.side_panel.isVisible() and self.side_panel.width() < self.SIDE_MIN_OPEN_PX and self._active_page is not None:
            self._show_page(None)

    def _handle_nav_toggle(self, page_index: int):
        """Bấm lại mục đang mở thì thu panel; bấm mục khác thì đổi nội dung panel."""
        if not self._fx.active:
            self._fx.flush()   # _active_page phải là trạng thái thật trước khi quyết định thu hay mở
        if page_index in SidebarNav.DISABLED_PAGES:
            return
        if self._side_morph_running() and page_index == self._side_last_button:
            # Bấm lặp vào đúng nút vừa bấm: không có chức năng gì (chỉ đảo trạng thái liên tục) nên bỏ qua
            # trong lúc animation còn chạy, để panel không nhấp nháy. Bấm sang nút KHÁC vẫn được nhận:
            # đó là đổi ý thật, animation tự chuyển hướng (retarget) chứ không khởi động lại.
            return
        self._side_last_button = page_index
        if self._fx_wrap() and self._settings_open:
            # Đóng cài đặt + đổi trang trong cùng một lần crossfade
            return self._fx.run(lambda: self._handle_nav_toggle(page_index), PAGE_MS, scope=self.content_stack)
        if self._settings_open:
            self._settings_return_home = False
            self._cancel_settings()
            self._show_page(page_index)
            return
        if self._side_collapsed():
            # Panel đang thu (kể cả bị kéo hẹp hết cỡ): bấm tab nào cũng là mở tab đó ra
            self._show_page(page_index)
            return
        self._show_page(None if page_index == self._active_page else page_index)

    def _show_page(self, page_index: int | None):
        """Điểm duy nhất đổi trang panel bên (0 Media, 1 Kịch bản, 2 Âm thanh, 3 Dựng phim, None = thu gọn)."""
        if page_index in SidebarNav.DISABLED_PAGES:
            return
        reopen = page_index is not None and self._side_collapsed()
        if self._fx_wrap() and (page_index != self._active_page or self._settings_open or reopen):
            scope = self._page_switch_scope(page_index)
            if scope is not False:
                return self._fx.run(lambda: self._show_page(page_index), PANEL_MS, scope=scope)
        if self._settings_open:
            self._settings_return_home = False
            self._cancel_settings()
        # Chỉ ghi nhớ khi panel đang hiện thật: lúc khởi động (cửa sổ chưa show) width chỉ là mức tối thiểu
        if self.side_panel.isVisible() and self.side_panel.width() >= self.SIDE_MIN_OPEN_PX:
            self._last_side_width = max(self.SIDE_PANEL_MIN_W, self.side_panel.width())
        if page_index is None:
            self._morph_side_width(0)
        else:
            self.side_stack.setCurrentIndex(page_index)
            self._morph_side_width(self._last_side_width)
        self._active_page = page_index
        for idx in range(len(SidebarNav.PAGES)):
            self.sidebar_nav.set_button_checked(idx, idx == page_index)

        if page_index == 1:
            # Media đang xem đã có phụ đề từ lần trích xuất trước thì mở luôn, thay vì để trình biên tập trống
            selected = self.media_studio.timeline_media_paths()
            if selected and not self.script_editor_panel.vm.blocks and self._load_sidecar_script_if_any(selected):
                self._set_editor_sources(selected)
            self.script_editor_panel.virtual_list.setFocus()
        elif page_index == SidebarNav.HISTORY_PAGE:
            # Nạp lại lịch sử của dự án đang mở mỗi lần vào trang (đối chiếu tệp thật trên đĩa)
            self.export_history_panel.set_project(self.project_path)
        elif page_index == 3:
            # Tự động đồng bộ kịch bản thời gian thực từ Script Editor sang AutoEdit Studio
            self._sync_script_to_autoedit()

        self._sync_splitter_sizes()
        self._sync_primary_action_state()

    def _wrap_page(self, content: QWidget, footer: PanelFooter | None = None, trailing: QWidget | None = None,
                   toolbar: QWidget | None = None) -> QWidget:
        """Ghép đầu panel + nội dung (+ chân panel nếu panel không tự chứa) thành 1 trang của side_stack.

        Trang phải thêm đúng thứ tự SidebarNav.PAGES: tên trên đầu panel lấy theo vị trí trang.
        """
        page = QWidget(self.side_stack)
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        header = PanelHeader(SidebarNav.PAGES[self.side_stack.count()][1], page)
        if trailing is not None:
            header.add_trailing(trailing)
        if toolbar is not None:
            header.set_toolbar(toolbar)
        lay.addWidget(header)
        page.header = header
        content.setParent(page)
        lay.addWidget(content, 1)
        if footer is not None:
            footer.setParent(page)
            lay.addWidget(footer)
        self.side_stack.addWidget(page)
        return page

    def _focus_script_editor(self):
        self._show_page(1)

    def _switch_category(self, cat_index: int):
        self._show_page(cat_index)

    def _get_effective_tab_index(self) -> int:
        page = self._active_page
        if page in (2, 3):
            return page
        if page == 1 and self.script_editor_panel.vm.has_content():
            return 1
        return 0

    def _action_open_config_from_dashboard(self):
        self.show_workspace()
        self._toggle_config_overlay()

    def _on_language_region_requested(self, in_ms: int, out_ms: int, lang):
        """
        Vùng In/Out trên timeline -> vùng theo giờ riêng của từng clip A1 nằm trong đó (trừ vị trí, nhân tốc độ),
        lưu vào media trong Media Pool: clip dời chỗ / đổi tốc độ sau này vùng vẫn đúng đoạn lời.
        """
        from src.services import timeline_mapping
        seq = self.media_studio.timeline_sequence
        tree = self.queue_panel.tree_widget
        touched = 0
        for c in seq.audio_main.clips:
            g1, g2 = max(in_ms, c["start_ms"]), min(out_ms, c["end_ms"])
            if g2 <= g1:
                continue
            # Giờ media phải cộng in_ms (clip đã trim mép đầu): trước đây thiếu, trong khi lúc đọc lại
            # (timeline_mapping.language_region_jobs) có trừ in_ms -> vùng lệch đúng bằng đoạn đã trim
            tree.set_language_region(c["path"], timeline_mapping.timeline_to_media_ms(c, g1),
                                     timeline_mapping.timeline_to_media_ms(c, g2), lang)
            touched += 1
        canvas = self.media_studio.audio_station.timeline_canvas
        canvas.update()
        if not touched:
            event_bus.notify.emit("warning", "Vùng In/Out không chạm clip nào trên A1 (track lời thoại).", 3000)
        elif lang:
            label = "Tự động từng đoạn" if lang == "multi" else lang.upper()
            event_bus.notify.emit("success", f"Đã đánh dấu {label} cho vùng In/Out ({touched} clip). Trích xuất / Tạo lại phụ đề để áp dụng.", 3500)
        else:
            event_bus.notify.emit("info", f"Đã xoá vùng ngôn ngữ ({touched} clip).", 2500)

    def _timeline_has_focus(self) -> bool:
        """Người dùng đang thao tác timeline (bấm vào canvas/đầu track đặt focus ở đó)."""
        w = QApplication.focusWidget()
        station = self.media_studio.audio_station
        return w is not None and (w is station or station.isAncestorOf(w))

    def _is_ai_busy(self) -> bool:
        return self.task_manager.is_running or self.script_editor_panel.vm.is_rechunking

    def _on_rechunk_timeline_unlock(self, *args):
        if not self.task_manager.is_running:
            self.media_studio.set_timeline_edit_locked(False)
            if self._active_plan is not None:
                self._clear_activity()
        QTimer.singleShot(0, self.timeline_history.commit)
        err = args[2] if len(args) >= 3 and isinstance(args[2], str) else ""
        if self._pending_auto_spellcheck_ranges is not None:
            ranges = self._pending_auto_spellcheck_ranges
            self._pending_auto_spellcheck_ranges = None
            if not err:
                QTimer.singleShot(80, lambda r=(ranges or None): self._run_auto_spellcheck(r))

    def _record_history_domain(self, domain: str):
        if getattr(self, "_replaying_history", False) or getattr(self, "_loading_project", False):
            return
        if not self._undo_gesture.should_record(domain, time.monotonic() * 1000.0):
            return      # bản ghi phụ của CÙNG một thao tác (vd script + timeline khi cắt caption)
        self._undo_order.append(domain)
        self._redo_order.clear()

    def _on_timeline_history_committed(self, blocks_changed: bool):
        if getattr(self, "_replaying_history", False) or getattr(self, "_loading_project", False):
            return
        # Thao tác trên timeline có thể đồng thời lưu snapshot bên kịch bản; gom thành 1 bước timeline
        merged = False
        if blocks_changed and self._undo_order and self._undo_order[-1] == "script":
            self._undo_order.pop()
            merged = True          # đã gộp: ghi luôn, không để coalescer nuốt mất bước này
        if not merged and not self._undo_gesture.should_record("timeline", time.monotonic() * 1000.0):
            return
        self._undo_order.append("timeline")
        self._redo_order.clear()

    def _on_timeline_history_restored(self):
        """Đồng bộ lại nguồn kịch bản, danh sách clip timeline và UI sau khi Undo/Redo timeline."""
        self._last_focused_caption_track = self.media_studio.timeline_sequence.active_caption_track
        canvas = self.media_studio.audio_station.timeline_canvas
        if hasattr(canvas, "_other_cap_cache"):
            canvas._other_cap_cache.clear()
        self.script_editor_panel.active_audio_files = list(self.script_editor_panel.vm.active_audio_files)
        self._current_selected_paths = self.media_studio.timeline_media_paths()
        self.script_editor_panel._update_timeline_blocks()
        canvas.update()
        self._sync_primary_action_state()

    def _reset_timeline_history(self):
        """Xóa stack Undo/Redo của timeline khi thay toàn bộ timeline, giữ lại lịch sử Media Pool / Kịch bản."""
        self.timeline_history.reset()
        self._undo_order = deque((d for d in self._undo_order if d != "timeline"), maxlen=100)
        self._redo_order = deque((d for d in self._redo_order if d != "timeline"), maxlen=100)
        self._current_selected_paths = self.media_studio.timeline_media_paths()

    @staticmethod
    def _try_text_widget_undo(redo: bool = False) -> bool:
        fw = QApplication.focusWidget()
        if isinstance(fw, QLineEdit) and not fw.isReadOnly():
            avail = fw.isRedoAvailable() if redo else fw.isUndoAvailable()
            if avail:
                fw.redo() if redo else fw.undo()
                return True
            return False
        if isinstance(fw, (QPlainTextEdit, QTextEdit)) and not fw.isReadOnly():
            doc = fw.document()
            avail = doc.isRedoAvailable() if redo else doc.isUndoAvailable()
            if avail:
                fw.redo() if redo else fw.undo()
                return True
            return False
        return False

    def _domain_can_undo(self, domain: str) -> bool:
        if domain == "timeline":
            return self.timeline_history.can_undo
        if domain == "pool":
            return self.queue_panel.tree_widget.history.can_undo
        if domain == "script":
            if self.script_editor_panel.editor_stack.currentIndex() == 1:
                return self.script_editor_panel.doc_editor.document().isUndoAvailable()
            return self.script_editor_panel.vm.history.can_undo
        return False

    def _domain_can_redo(self, domain: str) -> bool:
        if domain == "timeline":
            return self.timeline_history.can_redo
        if domain == "pool":
            return self.queue_panel.tree_widget.history.can_redo
        if domain == "script":
            if self.script_editor_panel.editor_stack.currentIndex() == 1:
                return self.script_editor_panel.doc_editor.document().isRedoAvailable()
            return self.script_editor_panel.vm.history.can_redo
        return False

    def _can_undo_any(self) -> bool:
        fw = QApplication.focusWidget()
        if isinstance(fw, QLineEdit) and not fw.isReadOnly() and fw.isUndoAvailable():
            return True
        if isinstance(fw, (QPlainTextEdit, QTextEdit)) and not fw.isReadOnly() and fw.document().isUndoAvailable():
            return True
        return any(self._domain_can_undo(d) for d in ("timeline", "pool", "script"))

    def _can_redo_any(self) -> bool:
        fw = QApplication.focusWidget()
        if isinstance(fw, QLineEdit) and not fw.isReadOnly() and fw.isRedoAvailable():
            return True
        if isinstance(fw, (QPlainTextEdit, QTextEdit)) and not fw.isReadOnly() and fw.document().isRedoAvailable():
            return True
        return any(self._domain_can_redo(d) for d in ("timeline", "pool", "script"))

    def _pick_history_domain(self, redo: bool) -> str | None:
        order = self._redo_order if redo else self._undo_order
        check = self._domain_can_redo if redo else self._domain_can_undo
        while order:
            cand = order.pop()
            if check(cand):
                return cand
        # Fallback nếu lịch sử phát sinh trước khi ghi nhận hoặc thứ tự rỗng
        candidates = []
        if self._timeline_has_focus():
            candidates.append("timeline")
        eff_idx = self._get_effective_tab_index()
        if eff_idx == 0:
            candidates.append("pool")
        elif eff_idx == 1:
            candidates.append("script")
        for d in ("timeline", "script", "pool"):
            if d not in candidates:
                candidates.append(d)
        for d in candidates:
            if check(d):
                return d
        return None

    def _handle_context_undo(self):
        if self._is_ai_busy():
            event_bus.notify.emit("warning", "Không thể hoàn tác khi tiến trình AI đang thực thi!", 2500)
            return
        if self._try_text_widget_undo(redo=False):
            return
        self._undo_gesture.reset()      # mốc mới: thao tác kế tiếp luôn được ghi thành bước riêng
        self._replaying_history = True
        try:
            domain = self._pick_history_domain(redo=False)
            if domain == "timeline":
                if self.timeline_history.undo():
                    self._redo_order.append("timeline")
                    event_bus.notify.emit("info", "Đã hoàn tác thao tác timeline.", 1200)
                    return
            elif domain == "pool":
                self.queue_panel.tree_widget.undo()
                self._redo_order.append("pool")
                self._sync_primary_action_state()
                return
            elif domain == "script":
                self.script_editor_panel._undo()
                self._redo_order.append("script")
                self.timeline_history.sync_base()
                self._sync_primary_action_state()
                return
            event_bus.notify.emit("info", "Không còn thao tác để hoàn tác.", 1500)
        finally:
            self._replaying_history = False

    def _handle_context_redo(self):
        if self._is_ai_busy():
            event_bus.notify.emit("warning", "Không thể làm lại khi tiến trình AI đang thực thi!", 2500)
            return
        if self._try_text_widget_undo(redo=True):
            return
        self._undo_gesture.reset()      # mốc mới: thao tác kế tiếp luôn được ghi thành bước riêng
        self._replaying_history = True
        try:
            domain = self._pick_history_domain(redo=True)
            if domain == "timeline":
                if self.timeline_history.redo():
                    self._undo_order.append("timeline")
                    event_bus.notify.emit("info", "Đã làm lại thao tác timeline.", 1200)
                    return
            elif domain == "pool":
                self.queue_panel.tree_widget.redo()
                self._undo_order.append("pool")
                self._sync_primary_action_state()
                return
            elif domain == "script":
                self.script_editor_panel._redo()
                self._undo_order.append("script")
                self.timeline_history.sync_base()
                self._sync_primary_action_state()
                return
            event_bus.notify.emit("info", "Không còn thao tác để làm lại.", 1500)
        finally:
            self._replaying_history = False

    def _on_timeline_blocks_lock_changed(self, indices: list, locked: bool):
        vm = self.script_editor_panel.vm
        clean = vm._clean_indices()
        vm.save_snapshot()
        for i in indices:
            if 0 <= i < len(clean):
                vm.blocks[clean[i]].locked = bool(locked)
        vm._blocks_version += 1
        QTimer.singleShot(0, self.timeline_history.commit)

    def _on_timeline_blocks_disabled_changed(self, indices: list, disabled: bool):
        vm = self.script_editor_panel.vm
        clean = vm._clean_indices()
        vm.save_snapshot()
        for i in indices:
            if 0 <= i < len(clean):
                vm.blocks[clean[i]].disabled = bool(disabled)
        vm._blocks_version += 1
        self.media_studio.set_subtitle_blocks(vm.blocks)
        QTimer.singleShot(0, self.timeline_history.commit)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if getattr(self.toast_manager, "_active_toasts", None):
            self.toast_manager.reposition_toasts()

    def dragEnterEvent(self, event):
        if self.task_manager.is_running:
            event.ignore()
            return
        # Kéo từ trong app (clip Media Pool) chỉ thả vào timeline; thả trượt ra cửa sổ không được nạp lại Media Pool.
        # Trang chủ chỉ để chọn dự án: thả media ở đó không làm gì (media phải vào một dự án)
        if event.mimeData().hasUrls() and event.source() is None and self.stack.currentIndex() != 0:
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dropEvent(self, event):
        if self.task_manager.is_running:
            event.ignore()
            return
        if event.mimeData().hasUrls():
            paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
            self.show_workspace()
            self.queue_panel.import_paths(paths)
            event.acceptProposedAction()
        else:
            super().dropEvent(event)

    def _on_external_files_to_pool(self, paths: list):
        """Tự động đăng ký file kéo từ ngoài vào Timeline vào kho tài nguyên Media Pool (Premiere Pro style)."""
        if not paths or self.task_manager.is_running:
            return
        self.queue_panel.import_paths(paths)

    def _on_preview_files_dropped(self, paths: list):
        """Thả Media hoặc Phụ đề trực tiếp vào Video Preview (Premiere Pro Program Monitor)."""
        if not paths or self.task_manager.is_running:
            return
        from src.core.sequence import media_key
        self.show_workspace()
        media_paths, caption_paths = self.queue_panel.import_paths(paths)
        if media_paths:
            seq = self.media_studio.timeline_sequence
            if not seq.all_clips():
                self._set_timeline_media(media_paths)
            else:
                new_media = [p for p in media_paths if not seq.contains_media(p)]
                if new_media:
                    at_ms = int(getattr(self.media_studio.audio_station.timeline_canvas, "current_pos_ms", 0) or 0)
                    # Nếu tại playhead không đủ chỗ thì nối vào cuối timeline
                    before = len(seq.all_clips())
                    self.media_studio.audio_station._on_media_dropped(new_media, at_ms, None, import_to_pool=False)
                    if len(seq.all_clips()) == before:
                        self.media_studio.audio_station._on_media_dropped(new_media, seq.end_ms(), None, import_to_pool=False)
                first_clip = next(
                    (c for c in seq.all_clips() if media_key(c["path"]) == media_key(media_paths[0])),
                    None,
                )
                if first_clip is not None and self.media_studio.is_loaded:
                    self.media_studio.seek(first_clip["start_ms"])
        if caption_paths:
            self._on_caption_dropped_to_timeline(caption_paths, None)

    def _on_caption_menu_to_timeline(self, srt_path: str, force_new_track: bool, placement: str = ""):
        canvas = self.media_studio.audio_station.timeline_canvas
        target = None if force_new_track else canvas._active_caption_track()
        self._load_caption_into_track(
            srt_path,
            target_track=target,
            force_new_track=force_new_track,
            placement=placement or None,
        )

    def _ask_srt_drop_placement(self, caption_paths: list, is_new_track: bool, target_track) -> str | None:
        """
        Hộp xác nhận kiểu Premiere Pro khi kéo thả SRT vào Timeline:
        - Kéo chung chung vào timeline -> tự xác nhận tạo Track phụ đề mới (C+).
        - Kéo trực tiếp vào track phụ đề hiện có -> nạp vào track đó.
        - Cho phép chọn đặt Từ đầu Timeline (00:00) hoặc Từ vị trí Playhead chỉ với 1 cú nhấp.
        """
        from src.core.system_settings import SystemSettingsManager
        cfg_mode = getattr(SystemSettingsManager().settings, "srt_drop_placement", "ask")
        if cfg_mode in ("from_start", "from_playhead", "in_out"):
            return cfg_mode
        override_mode = getattr(self, "_test_srt_drop_placement", None)
        if override_mode in ("from_start", "from_playhead", "in_out"):
            return override_mode
        if QApplication.platformName() == "offscreen":
            return "from_start"

        from PySide6.QtWidgets import QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QFrame
        from src.ui.theme_manager import theme

        canvas = self.media_studio.audio_station.timeline_canvas
        pos_ms = max(0, int(round(getattr(canvas, "current_pos_ms", 0) or 0)))
        pos_sec = pos_ms / 1000.0
        pos_lbl = f"{int(pos_sec // 60):02d}:{pos_sec % 60:05.2f}"
        has_io = canvas.has_in_out()
        io_in = int(canvas.mark_in) if has_io else 0
        io_out = int(canvas.mark_out) if has_io else 0
        io_lbl = (
            f"{int(io_in // 60000):02d}:{(io_in % 60000) / 1000:04.1f} – "
            f"{int(io_out // 60000):02d}:{(io_out % 60000) / 1000:04.1f}"
        ) if has_io else "chưa đặt I/O"

        names = ", ".join(os.path.basename(p) for p in caption_paths[:2])
        if len(caption_paths) > 2:
            names += f" (+{len(caption_paths) - 2} tệp)"
        track_desc = (
            "Tự động tạo Track phụ đề mới (C+)"
            if is_new_track
            else f"Track hiện có: {getattr(target_track, 'name', 'C1')}"
        )

        dlg = QDialog(self)
        dlg.setWindowTitle("Đưa phụ đề (SRT) vào Timeline")
        dlg.setModal(True)
        dlg.setMinimumWidth(520)
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.setSpacing(12)

        title_lbl = QLabel(f"Nạp phụ đề: {names}", dlg)
        title_lbl.setObjectName("h2")
        title_lbl.setWordWrap(True)
        lay.addWidget(title_lbl)

        badge = QFrame(dlg)
        badge.setObjectName("settingsCard")
        b_lay = QVBoxLayout(badge)
        b_lay.setContentsMargins(12, 8, 12, 8)
        b_lay.setSpacing(3)
        lbl_tr = QLabel(f"Track đích: {track_desc}", badge)
        lbl_tr.setObjectName("body")
        lbl_tr.setStyleSheet("font-weight: 600;")
        lbl_hint = QLabel("Chọn mốc bắt đầu đặt phụ đề trên Timeline (có thể đặt mặc định trong Cài đặt):", badge)
        lbl_hint.setObjectName("muted")
        lbl_hint.setWordWrap(True)
        b_lay.addWidget(lbl_tr)
        b_lay.addWidget(lbl_hint)
        lay.addWidget(badge)

        chosen = {"placement": None}

        btn_row = QHBoxLayout()
        btn_row.setContentsMargins(0, 4, 0, 0)
        btn_row.setSpacing(8)

        btn_cancel = QPushButton("Huỷ", dlg)
        btn_cancel.setCursor(Qt.PointingHandCursor)
        btn_cancel.setFixedHeight(32)
        btn_cancel.clicked.connect(dlg.reject)

        btn_playhead = QPushButton(f"Từ Playhead ({pos_lbl})", dlg)
        btn_playhead.setCursor(Qt.PointingHandCursor)
        btn_playhead.setFixedHeight(32)
        btn_playhead.clicked.connect(lambda: (chosen.__setitem__("placement", "from_playhead"), dlg.accept()))

        btn_in_out = QPushButton(f"Trong vùng In/Out ({io_lbl})", dlg)
        btn_in_out.setCursor(Qt.PointingHandCursor)
        btn_in_out.setFixedHeight(32)
        btn_in_out.setEnabled(has_io)
        btn_in_out.setToolTip(
            "Đặt phụ đề gói gọn trong khoảng In/Out đang đánh dấu (thay thế câu cũ trong vùng nếu thả vào track có sẵn)"
            if has_io else "Đặt điểm In (I) và Out (O) trên timeline để dùng tuỳ chọn này"
        )
        btn_in_out.clicked.connect(lambda: (chosen.__setitem__("placement", "in_out"), dlg.accept()))

        btn_start = QPushButton("Từ đầu (00:00)", dlg)
        btn_start.setObjectName("primaryButton")
        btn_start.setCursor(Qt.PointingHandCursor)
        btn_start.setFixedHeight(32)
        btn_start.setDefault(True)
        btn_start.clicked.connect(lambda: (chosen.__setitem__("placement", "from_start"), dlg.accept()))

        btn_row.addWidget(btn_cancel)
        btn_row.addStretch(1)
        btn_row.addWidget(btn_in_out)
        btn_row.addWidget(btn_playhead)
        btn_row.addWidget(btn_start)
        lay.addLayout(btn_row)

        if dlg.exec() != QDialog.Accepted:
            return None
        return chosen["placement"]

    def _on_caption_dropped_to_timeline(self, caption_paths: list, target_track, placement: str | None = None):
        if not caption_paths:
            return
        # Như Premiere Pro: nếu không thả cụ thể vào một track phụ đề hiện có (thả vào vùng chung, V/A, thước đo...),
        # tự động xác nhận tạo Track phụ đề mới (New Track) và đặt từ đầu (00:00) hoặc từ Playhead.
        is_explicit_cap_track = (target_track is not None and getattr(target_track, "kind", None) == "caption")
        if is_explicit_cap_track:
            if getattr(target_track, "locked", False):
                event_bus.notify.emit("warning", f"Track {target_track.name} đang bị khoá — mở khoá trước khi thả phụ đề.", 2200)
                return
            if getattr(target_track, "hidden", False):
                event_bus.notify.emit("warning", f"Track {target_track.name} đang bị ẩn (Disable) — bật lại trước khi thả phụ đề.", 2200)
                return

        chosen_placement = placement
        if chosen_placement not in ("from_start", "from_playhead", "in_out"):
            chosen_placement = self._ask_srt_drop_placement(
                caption_paths,
                is_new_track=(not is_explicit_cap_track),
                target_track=target_track if is_explicit_cap_track else None,
            )
            if chosen_placement is None:
                return

        for idx, cp in enumerate(caption_paths):
            force_new = (not is_explicit_cap_track) or (idx > 0)
            eff_target = target_track if (is_explicit_cap_track and idx == 0) else None
            self._load_caption_into_track(
                cp,
                target_track=eff_target,
                force_new_track=force_new,
                placement=chosen_placement,
            )

    @staticmethod
    def _parse_caption_file(srt_path: str) -> list:
        """Đọc file phụ đề .srt hoặc .vtt và chuyển sang list[SubtitleBlock] hợp lệ."""
        from src.core.types import SubtitleBlock
        from src.processors.subtitle_formatter import SubtitleFormatter
        try:
            with open(srt_path, "r", encoding="utf-8-sig", errors="replace") as f:
                raw_text = f.read()
        except OSError:
            return []
        parsed_dicts = SubtitleFormatter.parse_srt(raw_text)
        blocks = []
        for item in parsed_dicts:
            if not isinstance(item, dict):
                continue
            s_str = (item.get("start") or "").strip()
            e_str = (item.get("end") or "").strip()
            txt = (item.get("text") or "").strip()
            if s_str and e_str:
                blocks.append(SubtitleBlock(start=s_str, end=e_str, text=txt))
        return blocks

    def _load_caption_into_track(
        self,
        srt_path: str,
        target_track=None,
        force_new_track: bool = False,
        placement: str | None = None,
    ):
        """
        Nạp một file phụ đề (.srt/.vtt) lên track phụ đề trên timeline và focus track đó vào tab Biên tập kịch bản.
        - force_new_track=True hoặc kéo thả ngoài track phụ đề cụ thể: tự động tạo Track phụ đề mới.
        - placement: "from_start" (mốc gốc 00:00) | "from_playhead" (dời mốc bắt đầu theo Playhead hiện tại).
        """
        if not srt_path or not os.path.isfile(srt_path):
            return
        from src.core.sequence import media_key
        from src.core.types import SubtitleBlock, shift_words
        blocks = self._parse_caption_file(srt_path)
        if not blocks:
            event_bus.notify.emit("warning", f"Tệp '{os.path.basename(srt_path)}' không có khối phụ đề hợp lệ.", 2500)
            return

        canvas = self.media_studio.audio_station.timeline_canvas
        seq = self.media_studio.timeline_sequence
        cur_active = canvas._active_caption_track()
        # Lưu lại các khối hiện tại của track đang focus trước khi chuyển/tạo track mới
        cur_active.subtitle_blocks = list(self.script_editor_panel.vm.blocks)

        if target_track is not None and getattr(target_track, "kind", None) == "caption":
            if getattr(target_track, "locked", False):
                event_bus.notify.emit("warning", f"Track {target_track.name} đang bị khoá — mở khoá trước khi nạp phụ đề.", 2200)
                return
            if getattr(target_track, "hidden", False):
                event_bus.notify.emit("warning", f"Track {target_track.name} đang bị ẩn (Disable) — bật lại trước khi nạp phụ đề.", 2200)
                return

        if force_new_track:
            track = canvas.add_track("caption")
        elif target_track is not None and getattr(target_track, "kind", None) == "caption":
            track = target_track
        else:
            # Không chỉ định track phụ đề cụ thể -> tự tạo track phụ đề mới như Premiere Pro
            track = canvas.add_track("caption")

        eff_placement = placement if placement in ("from_start", "from_playhead", "in_out") else "from_start"
        playhead_ms = max(0, int(round(getattr(canvas, "current_pos_ms", 0) or 0)))
        if eff_placement == "in_out" and not canvas.has_in_out():
            event_bus.notify.emit("warning", "Chưa đặt vùng In/Out — chuyển sang nạp từ đầu (00:00).", 2200)
            eff_placement = "from_start"

        io_in = int(canvas.mark_in) if (eff_placement == "in_out" and canvas.has_in_out()) else 0
        io_out = int(canvas.mark_out) if (eff_placement == "in_out" and canvas.has_in_out()) else 0

        if eff_placement == "from_playhead" and playhead_ms > 0:
            shifted = []
            for b in blocks:
                if getattr(b, "is_metadata", False) or getattr(b, "is_header_metadata", False):
                    shifted.append(b)
                    continue
                ns = max(0, int(b.start_ms) + playhead_ms)
                ne = max(ns + 80, int(b.end_ms) + playhead_ms)
                shifted.append(SubtitleBlock(
                    start=SubtitleBlock.ms_to_srt_time(ns),
                    end=SubtitleBlock.ms_to_srt_time(ne),
                    text=b.text,
                    is_metadata=b.is_metadata,
                    words=shift_words(b.words, playhead_ms / 1000.0, 1.0) if getattr(b, "words", None) else None,
                    source=getattr(b, "source", ""),
                    locked=bool(getattr(b, "locked", False)),
                    disabled=bool(getattr(b, "disabled", False)),
                ))
            blocks = shifted
        elif eff_placement == "in_out":
            non_meta = [b for b in blocks if not getattr(b, "is_metadata", False) and not getattr(b, "is_header_metadata", False)]
            already_inside = bool(non_meta) and all(int(b.start_ms) >= io_in and int(b.end_ms) <= io_out for b in non_meta)
            shift_ms = 0 if already_inside else io_in
            clipped = []
            for b in blocks:
                if getattr(b, "is_metadata", False) or getattr(b, "is_header_metadata", False):
                    continue
                ns = max(io_in, int(b.start_ms) + shift_ms)
                ne = min(io_out, int(b.end_ms) + shift_ms)
                if ne - ns < 40:
                    continue
                shifted_w = shift_words(b.words, shift_ms / 1000.0, 1.0) if (shift_ms and getattr(b, "words", None)) else getattr(b, "words", None)
                clipped.append(SubtitleBlock(
                    start=SubtitleBlock.ms_to_srt_time(ns),
                    end=SubtitleBlock.ms_to_srt_time(ne),
                    text=b.text,
                    is_metadata=False,
                    words=shifted_w,
                    source=getattr(b, "source", ""),
                    locked=bool(getattr(b, "locked", False)),
                    disabled=bool(getattr(b, "disabled", False)),
                ))
            if not clipped:
                event_bus.notify.emit("warning", f"Không có khối phụ đề nào nằm vừa trong vùng In/Out ({io_in / 1000.0:.1f}s – {io_out / 1000.0:.1f}s).", 2500)
                return
            if not force_new_track and target_track is not None and getattr(target_track, "subtitle_blocks", None):
                kept_existing = [
                    eb for eb in target_track.subtitle_blocks
                    if getattr(eb, "is_metadata", False) or getattr(eb, "is_header_metadata", False)
                    or int(eb.end_ms) <= io_in or int(eb.start_ms) >= io_out
                ]
                merged = kept_existing + clipped
                meta_head = [eb for eb in merged if getattr(eb, "is_metadata", False) or getattr(eb, "is_header_metadata", False)]
                non_meta_merged = sorted(
                    [eb for eb in merged if not (getattr(eb, "is_metadata", False) or getattr(eb, "is_header_metadata", False))],
                    key=lambda eb: (int(eb.start_ms), int(eb.end_ms)),
                )
                blocks = meta_head + non_meta_merged
            else:
                blocks = clipped

        track.caption_source = srt_path
        track.subtitle_blocks = list(blocks)
        # Bảo đảm timeline đủ thời lượng cho phụ đề (không kéo dài thêm khoảng thừa khi đã có clip media)
        canvas.ensure_caption_duration(blocks, keep_view=False)
        seq.set_active_caption_track(track)
        canvas.refresh_layout()
        self._on_caption_track_focused(track)
        canvas.track_state_changed.emit()
        canvas.update()
        if eff_placement == "in_out":
            place_tag = f"trong vùng In/Out ({io_in / 1000.0:.1f}s – {io_out / 1000.0:.1f}s)"
        elif eff_placement == "from_playhead" and playhead_ms > 0:
            place_tag = f"từ Playhead ({playhead_ms / 1000.0:.1f}s)"
        else:
            place_tag = "từ đầu (00:00)"
        event_bus.notify.emit(
            "success",
            f"Đã nạp '{os.path.basename(srt_path)}' vào track {track.name} ({len(blocks)} câu, {place_tag}).",
            2500,
        )

    def _on_caption_track_focused(self, track):
        """Đồng bộ Tab Biên tập kịch bản theo track phụ đề đang được focus (C1/C2...)."""
        if track is None or getattr(track, "kind", None) != "caption":
            return
        vm = self.script_editor_panel.vm
        prev = getattr(self, "_last_focused_caption_track", None)
        if prev is not None and prev is not track and prev in self.media_studio.timeline_sequence.tracks:
            prev.subtitle_blocks = list(vm.blocks)
        self._last_focused_caption_track = track

        blocks = list(getattr(track, "subtitle_blocks", []) or [])
        cap_src = getattr(track, "caption_source", "") or ""
        if cap_src:
            title = f"{track.name} · {os.path.basename(cap_src)}"
            self.script_editor_panel.load_blocks_direct(blocks, title, save_path=cap_src)
            self._set_editor_sources([])
        else:
            title = f"{track.name} · Phụ đề Timeline"
            self.script_editor_panel.load_blocks_direct(blocks, title, save_path=None)
            seq = self.media_studio.timeline_sequence
            if track is seq.caption_main:
                self._set_editor_sources(seq.dialogue_paths())
            else:
                self._set_editor_sources([])
        self.media_studio.set_subtitle_blocks(vm.blocks)

    def _on_blocks_moved_to_track(self, target_track, items: list, copy_mode: bool):
        """Di chuyển hoặc Alt+sao chép các khối phụ đề sang một track phụ đề khác (C1/C2...)."""
        from src.core.types import SubtitleBlock, shift_words

        seq = self.media_studio.timeline_sequence
        canvas = self.media_studio.audio_station.timeline_canvas
        src_track = canvas._active_caption_track()
        vm = self.script_editor_panel.vm
        if target_track is None or target_track not in seq.tracks or target_track is src_track:
            return
        if not items:
            return

        non_meta_indices = [
            i for i, b in enumerate(vm.blocks)
            if not getattr(b, "is_metadata", False) and not getattr(b, "is_header_metadata", False)
        ]

        added_blocks: list[SubtitleBlock] = []
        moved_vm_indices: list[int] = []
        for tl_idx, new_s, new_e in items:
            if not (0 <= tl_idx < len(non_meta_indices)):
                continue
            vm_idx = non_meta_indices[tl_idx]
            src_blk = vm.blocks[vm_idx]
            old_dur = int(src_blk.end_ms) - int(src_blk.start_ms)
            new_dur = int(new_e) - int(new_s)
            shifted_words = []
            if getattr(src_blk, "words", None) and old_dur == new_dur:
                shift_sec = (int(new_s) - int(src_blk.start_ms)) / 1000.0
                shifted_words = shift_words(src_blk.words, shift_sec) or []
            cloned = SubtitleBlock.from_seconds(
                int(new_s) / 1000.0,
                int(new_e) / 1000.0,
                src_blk.text,
                words=shifted_words or None,
                source=getattr(src_blk, "source", "") or "",
                words_source=getattr(src_blk, "words_source", "") or "",
            )
            cloned.disabled = bool(getattr(src_blk, "disabled", False))
            cloned.locked = False
            added_blocks.append(cloned)
            moved_vm_indices.append(vm_idx)

        if not added_blocks:
            return

        target_existing = list(getattr(target_track, "subtitle_blocks", None) or [])
        meta_head = [b for b in target_existing if getattr(b, "is_metadata", False) or getattr(b, "is_header_metadata", False)]
        non_meta_target = [b for b in target_existing if not (getattr(b, "is_metadata", False) or getattr(b, "is_header_metadata", False))]
        non_meta_target.extend(added_blocks)
        non_meta_target.sort(key=lambda b: (int(b.start_ms), int(b.end_ms)))
        merged_target = meta_head + non_meta_target
        target_track.subtitle_blocks = merged_target

        if not copy_mode:
            rm_set = set(moved_vm_indices)
            remaining = [b for i, b in enumerate(vm.blocks) if i not in rm_set]
            vm._apply_blocks(remaining)
            src_track.subtitle_blocks = list(vm.blocks)
        if hasattr(seq, "refresh_caption_track_language"):
            seq.refresh_caption_track_language(src_track)
            seq.refresh_caption_track_language(target_track)

        if hasattr(canvas, "_other_cap_cache"):
            canvas._other_cap_cache.clear()
        canvas.focus_caption_track(target_track)

        # Chọn lại đúng các khối vừa chuyển/sao chép trên track đích
        added_ids = {id(b) for b in added_blocks}
        new_tl_indices = {
            idx for idx, blk in enumerate(non_meta_target) if id(blk) in added_ids
        }
        canvas._set_selection([], new_tl_indices)
        canvas.update()

        verb = "sao chép" if copy_mode else "di chuyển"
        event_bus.notify.emit("success", f"Đã {verb} {len(added_blocks)} khối phụ đề sang {target_track.name}.", 2200)

    def _preview_all_available_files(self):
        """
        Lần nạp media đầu tiên khi timeline đang trống: đưa toàn bộ clip lên timeline duy nhất.
        Sau đó Media Pool là kho tài nguyên: thêm clip vào timeline bằng kéo thả hoặc chuột phải.
        """
        if self.media_studio.timeline_sequence.all_clips():
            return
        ordered = self.queue_panel.get_ordered_audio_paths()
        clean_paths = [AssetService.clean_unicode_path(it["path"] if isinstance(it, dict) else str(it)) for it in ordered]
        clean_paths = [p for p in clean_paths if os.path.exists(p)]
        if clean_paths:
            self._set_timeline_media(clean_paths)

    def _preview_first_available_file(self):
        self._preview_all_available_files()

    def _on_queue_file_selected(self, file_path: str):
        """Bấm clip trong Media Pool: có trên sequence đang mở thì tua tới đó; không thì không động tới timeline."""
        clean_p = AssetService.clean_unicode_path(file_path)
        from src.core.sequence import media_key
        clip = next((c for c in self.media_studio.timeline_sequence.all_clips()
                     if media_key(c["path"]) == media_key(clean_p)), None)
        if clip is not None and self.media_studio.is_loaded:
            self.media_studio.seek(clip["start_ms"])
            event_bus.notify.emit("info", f"Đã nhảy đến: {os.path.basename(clean_p)}", 1200)

    def _editor_follows_timeline(self) -> bool:
        """Kịch bản đang mở có thuộc các clip trên timeline không (chỉ khi đó mới dời/chèn/lưu phụ đề theo timeline)."""
        from src.core.sequence import media_key
        vm = self.script_editor_panel.vm
        timeline = {media_key(p) for p in self.media_studio.timeline_media_paths()}
        return bool(vm.blocks) and bool(vm.active_audio_files) and all(media_key(p) in timeline for p in vm.active_audio_files)

    def _set_editor_sources(self, paths: list[str]):
        # Lưu kịch bản tách phụ đề về từng file theo danh sách này: thiếu clip nào thì câu thoại của nó bị gán nhầm clip khác
        self.script_editor_panel.active_audio_files = list(paths)
        self.script_editor_panel.vm.active_audio_files = list(paths)

    def _on_timeline_clips_moved(self, moved: list, delta_ms: int, block_indices: list, dialogue_change: str):
        """
        Kéo clip/nhóm trên timeline. Câu của clip ĐÃ LIÊN KẾT dời theo; câu đang chọn trên C1 dời cùng nhóm;
        clip huỷ liên kết thì câu đứng yên (lưu SRT sẽ ghi độ lệch thực tế so với clip).
        """
        from src.core.sequence import media_key
        vm = self.script_editor_panel.vm
        seq = self.media_studio.timeline_sequence
        self._current_selected_paths = self.media_studio.timeline_media_paths()

        if dialogue_change and len(moved) == 1:
            clip, old_start = moved[0]
            key = media_key(clip["path"])
            if dialogue_change == "entered":
                self._on_timeline_clips_added([clip])
                return
            if not (vm.has_content() and any(media_key(p) == key for p in vm.active_audio_files)):
                return
            # Rời A1 (track lời thoại): câu của clip ra khỏi kịch bản, file phụ đề trên đĩa giữ bản đã lưu
            removed = vm.remove_clip_blocks(old_start, old_start + clip["end_ms"] - clip["start_ms"], clip["path"])
            self._set_editor_sources([p for p in vm.active_audio_files if media_key(p) != key])
            event_bus.notify.emit("info", f"'{clip['name']}' rời A1: gỡ {removed} câu thoại khỏi kịch bản (file phụ đề trên đĩa giữ bản đã lưu).", 3500)
            return
        if not moved:
            # Chỉ kéo câu trên C1 (không có clip): dời thẳng câu của kịch bản đang mở, không cần kịch bản thuộc timeline
            n = vm.shift_clip_blocks([], delta_ms, block_indices)
            if n:
                event_bus.notify.emit("info", f"Đã dời {n} câu thoại.", 1500)
            return
        if not self._editor_follows_timeline():
            return
        self._set_editor_sources(self._current_selected_paths)
        owners = [(old_start, old_start + c["end_ms"] - c["start_ms"], c["path"]) for c, old_start in moved
                  if c.get("captions_linked", True) and seq.track_of(c, "audio") is seq.audio_main]
        n = vm.shift_clip_blocks(owners, delta_ms, block_indices)
        if n:
            event_bus.notify.emit("info", f"Đã dời {n} câu thoại theo timeline.", 1500)

    def _on_timeline_caption_action(self, action: str, target_indices, scope_info: str):
        """Điều phối thao tác phụ đề từ menu chuột phải trên timeline tới ScriptEditorPanel."""
        if self._is_ai_busy():
            event_bus.notify.emit("warning", "Đang xử lý AI — vui lòng chờ hoàn tất trước khi chỉnh sửa phụ đề.", 2500)
            return
        panel = self.script_editor_panel
        if action == "cut_playhead":
            panel._action_cut_at_playhead()
        elif action == "merge":
            panel._action_merge_blocks(target_indices)
        elif action == "snap":
            panel._action_snap_captions(target_indices, scope_info)
        elif action.startswith("snap:"):
            panel._action_snap_captions(target_indices, scope_info, mode_override=action.split(":", 1)[1])
        elif action == "rechunk":
            canvas = self.media_studio.audio_station.timeline_canvas
            scopes = canvas.build_caption_scopes(canvas.selected_audio_main_clips())
            scope_map = {}
            if scopes["selected"]:
                scope_map["selected"] = (set(scopes["selected"]), scopes["selected_label"])
            if scopes["in_out"]:
                io_lbl = f"Vùng In/Out ({scopes['in_out_span']}, {len(scopes['in_out'])} câu)"
                scope_map["in_out"] = (set(scopes["in_out"]), io_lbl)
            scope_map["all"] = (None, f"Toàn bộ kịch bản ({scopes['all_count']} câu)")
            default_scope = scope_info if scope_info in scope_map else next(iter(scope_map))
            self._show_page(1)
            panel._open_rechunk_dialog(scope_map=scope_map, default_scope=default_scope, ask=False)
            return
        elif action == "align_mms":
            panel._action_align_mms(target_indices=target_indices, scope_label=scope_info)
            return
        elif action == "translate" or action.startswith("translate:"):
            lang_code = action.split(":", 1)[1] if ":" in action else None
            # Timeline không vẽ khối metadata nên chỉ số của nó phải đổi sang chỉ số trong kịch bản
            self.translate_subtitles(
                None if target_indices is None else {panel._clean_to_full_block_index(int(i)) for i in target_indices},
                language_code=lang_code,
            )
            return
        elif action == "spellcheck":
            self.spellcheck_subtitles(None if target_indices is None else
                                      {panel._clean_to_full_block_index(int(i)) for i in target_indices})
            return
        elif action in ("case_lower", "case_sentence", "case_title", "case_upper"):
            mode_map = {"case_lower": "lower", "case_sentence": "sentence", "case_title": "title", "case_upper": "upper"}
            panel._apply_case_transform(mode_map[action], target_indices=target_indices, scope_label=scope_info)
        elif action == "clean_fillers":
            panel._action_clean_filler_words(target_indices=target_indices, scope_label=scope_info)
        QTimer.singleShot(0, self.timeline_history.commit)

    def _on_timeline_selection_deleted(self, removed: list, block_indices: list):
        """Xoá vùng chọn trên timeline: câu C1 đang chọn + câu của clip A1 đã liên kết bị gỡ (như Premiere)."""
        from src.core.sequence import media_key
        vm = self.script_editor_panel.vm
        clips = [c for c, _ in removed]
        self._current_selected_paths = self.media_studio.timeline_media_paths()
        on_timeline = {media_key(p) for p in self._current_selected_paths}
        # Kịch bản thuộc timeline TRƯỚC khi gỡ: mọi nguồn của nó nằm trên timeline hoặc là clip vừa gỡ. Kịch bản rời
        # (mở từ tệp khác) thì không được xoá câu theo vị trí clip
        follows = vm.has_content() and bool(vm.active_audio_files) and all(
            media_key(p) in on_timeline or any(media_key(p) == media_key(c["path"]) for c in clips)
            for p in vm.active_audio_files)
        # Clip đã gỡ không còn track nào: xét liên kết theo cờ trên clip (A1 là track duy nhất có phụ đề)
        owners = [(c["start_ms"], c["end_ms"], c["path"]) for c, on_a1 in removed
                  if on_a1 and c.get("captions_linked", True)] if follows else []
        n_blocks = vm.delete_timeline_items(owners, block_indices)
        if clips and follows:
            # Lưu kịch bản tách phụ đề theo danh sách nguồn: clip đã gỡ phải ra khỏi danh sách
            self._set_editor_sources([p for p in vm.active_audio_files if media_key(p) in on_timeline])
            if not vm.blocks and not self._current_selected_paths:
                vm._set_dirty(False)
        parts = ([f"{len(clips)} clip"] if clips else []) + ([f"{n_blocks} câu thoại"] if n_blocks else [])
        if parts:
            event_bus.notify.emit("info", f"Đã xoá {', '.join(parts)} khỏi timeline (Ctrl+Z để hoàn tác).", 2000)

    def _on_timeline_link_requested(self, clips: list, block_indices: list, link: bool):
        """
        Liên kết như Premiere: clip liên kết thì dời/đổi tốc độ kéo phụ đề theo. Câu đang chọn được gán làm câu
        của clip (clip có khoảng thời gian chứa câu, không thì clip gần nhất) để lưu về đúng file phụ đề.
        """
        if not clips:
            return
        for c in clips:
            c["captions_linked"] = link
        assigned = 0
        if link and block_indices:
            if not self._editor_follows_timeline():
                event_bus.notify.emit("warning", "Kịch bản đang mở không thuộc timeline này: chỉ liên kết clip, không gán câu.", 3500)
            else:
                self._set_editor_sources(self.media_studio.timeline_media_paths())
                vm = self.script_editor_panel.vm
                clean = [b for b in vm.blocks if not b.is_metadata and not getattr(b, "is_header_metadata", False)]
                groups: dict[int, list] = {}
                for i in block_indices:
                    if not 0 <= i < len(clean):
                        continue
                    mid = (clean[i].start_ms + clean[i].end_ms) // 2

                    def distance(k: int) -> int:
                        c = clips[k]
                        return 0 if c["start_ms"] <= mid < c["end_ms"] else min(abs(mid - c["start_ms"]), abs(mid - c["end_ms"]))
                    groups.setdefault(min(range(len(clips)), key=distance), []).append(i)
                for k, idx in groups.items():
                    assigned += vm.assign_block_sources(idx, clips[k]["path"])
        self.media_studio.audio_station.timeline_canvas.refresh_layout()  # Nhãn [tách PĐ] trên khối clip
        names = ", ".join(c["name"] for c in clips)
        if link:
            event_bus.notify.emit("success", f"Đã liên kết phụ đề với {names}" + (f" ({assigned} câu)" if assigned else "") + ".", 2500)
        else:
            event_bus.notify.emit("info", f"Đã huỷ liên kết phụ đề của {names}: dời/đổi tốc độ clip sẽ không kéo phụ đề theo.", 3000)

    def _handle_ctrl_f(self):
        # Ctrl+F theo ngữ cảnh: đang chọn clip trên timeline thì đổi tốc độ, không thì Tìm và Thay thế
        if self.media_studio.open_clip_speed_dialog():
            return
        self.script_editor_panel._open_find_replace_dialog()

    def _on_timeline_clip_speed_changed(self, clip: dict, old_speed: float, old_end_ms: int):
        seq = self.media_studio.timeline_sequence
        # Huỷ liên kết: phụ đề đứng yên, chấp nhận lệch (lưu SRT ghi theo độ lệch thực tế)
        if (clip.get("captions_linked") is False or seq.track_of(clip, "audio") is not seq.audio_main
                or not self._editor_follows_timeline()):
            return
        from src.core.sequence import clip_speed
        n = self.script_editor_panel.vm.rescale_blocks_in_range(clip["start_ms"], old_end_ms, old_speed / clip_speed(clip),
                                                               source=clip["path"])
        if n:
            event_bus.notify.emit("info", f"Đã co giãn {n} câu thoại theo tốc độ {clip_speed(clip):g}x.", 1500)

    def _on_timeline_clips_added(self, clips: list):
        """Clip thả từ Media Pool: có phụ đề sẵn (và bật auto_import_srt_with_media) thì nạp vào đúng vị trí."""
        from src.core.system_settings import SystemSettingsManager
        self._current_selected_paths = self.media_studio.timeline_media_paths()
        seq = self.media_studio.timeline_sequence
        # Chỉ clip trên A1 (lời thoại) có phụ đề; nhạc nền/B-roll ở A2+ chỉ để trộn tiếng
        clips = [c for c in clips if seq.track_of(c, "audio") is seq.audio_main]
        if not clips:
            return
        auto_srt = getattr(SystemSettingsManager().settings, "auto_import_srt_with_media", True)
        overrides = self.queue_manager.get_overrides()
        with_subs = [c for c in clips if AssetService.has_valid_subtitles(c["path"], overrides)[0]] if auto_srt else []
        need_asr = [c["path"] for c in clips if c not in with_subs]
        if with_subs:
            self._load_timeline_captions(with_subs)
        if need_asr:
            event_bus.notify.emit(
                "info",
                f"Đã thêm {len(need_asr)} clip vào timeline. Bấm 'Bắt đầu trích xuất' hoặc chuột phải > Tạo phụ đề khi cần.",
                3000,
            )
            self._sync_primary_action_state()

    def _load_timeline_captions(self, clips: list, force: bool = False) -> bool:
        overrides = self.queue_manager.get_overrides()
        timeline_paths = self.media_studio.timeline_media_paths()
        vm = self.script_editor_panel.vm
        if self._editor_follows_timeline() and vm.blocks:
            self._set_editor_sources(timeline_paths)
            for clip in clips:
                # clip_windows lấy vị trí clip từ timeline nên khối trả về đã ở giờ timeline
                _p, blocks, _t, _e = AssetService.prepare_captions_for_editing([clip["path"]], overrides)
                if blocks:
                    vm.replace_blocks_in_range(clip["start_ms"], clip["end_ms"], blocks)
            self.script_editor_panel._update_timeline_blocks()
            self.timeline_history.sync_base()
            return True
        if not force and vm.blocks and vm.is_dirty:
            event_bus.notify.emit("warning", "Kịch bản đang mở chưa lưu và không thuộc timeline này: chưa nạp phụ đề clip mới.", 4000)
            return False
        # Nạp lại phụ đề của CẢ timeline: chỉ nạp clip mới thì lúc lưu các clip khác bị ghi đè bằng phụ đề rỗng
        paths_ord, blocks, title, _err = AssetService.prepare_captions_for_editing(timeline_paths, overrides)
        if blocks:
            self.script_editor_panel.load_blocks_direct(blocks, title)
            self._set_editor_sources(paths_ord or timeline_paths)
            self.script_editor_panel._update_timeline_blocks()
            self.timeline_history.sync_base()
            return True
        return False

    def _timeline_has_gaps(self) -> bool:
        cursor = 0
        for _p, start_ms, dur_ms, _speed in sorted(AssetService.clip_windows(self.media_studio.timeline_media_paths()), key=lambda w: w[1]):
            if start_ms != cursor:
                return True
            cursor = start_ms + dur_ms
        return False

    # ---------------- Timeline (1 Project = 1 Timeline) ----------------
    def _confirm_leave_timeline_script(self, exiting: bool = False) -> bool:
        """Kịch bản của timeline đang mở có sửa chưa lưu: hỏi lưu trước khi rời dự án, thoát hoặc mở kịch bản khác."""
        vm = self.script_editor_panel.vm
        if not (vm.blocks and vm.is_dirty and self._editor_follows_timeline()):
            return True
        from src.ui.components.themed_confirm_dialog import ThemedConfirmDialog
        active_cap = self.media_studio.audio_station.timeline_canvas._active_caption_track()
        n_blocks = sum(1 for b in vm.blocks if not getattr(b, "is_metadata", False))
        detail = f"Track {active_cap.name} · {n_blocks} khối phụ đề có thay đổi chưa lưu"
        ans = ThemedConfirmDialog.ask_save(
            self,
            title="Lưu phụ đề trước khi thoát?" if exiting else "Lưu phụ đề trước khi tiếp tục?",
            message="Kịch bản của timeline đang mở có chỉnh sửa chưa lưu vào tệp phụ đề (.srt).",
            detail=detail,
            icon_name="file_text",
            primary_text="Lưu phụ đề",
            discard_text="Không lưu",
            cancel_text="Hủy",
        )
        if ans == ThemedConfirmDialog.CANCEL:
            return False
        if ans == ThemedConfirmDialog.SAVE:
            return self.script_editor_panel.save_timeline_script()
        return True

    def _load_sequence_script(self, replace_editor: bool):
        """Nạp phụ đề các clip A1 của timeline hiện tại vào trình biên tập (nếu bật auto_import_srt_with_media)."""
        from src.core.system_settings import SystemSettingsManager
        vm = self.script_editor_panel.vm
        auto_srt = getattr(SystemSettingsManager().settings, "auto_import_srt_with_media", True)
        paths = self.media_studio.timeline_media_paths()
        blocks, title, paths_ord = None, "", paths
        if paths and auto_srt:
            paths_ord, blocks, title, _err = AssetService.prepare_captions_for_editing(paths, self.queue_manager.get_overrides())
        if blocks and (replace_editor or not vm.blocks):
            self.script_editor_panel.load_blocks_direct(blocks, title)
            self._set_editor_sources(paths_ord or paths)
        elif replace_editor and vm.has_content():
            vm.eject_script()
            self._set_editor_sources([])
        self.script_editor_panel._update_timeline_blocks()
        self.timeline_history.sync_base()

    def _set_timeline_media(self, paths: list[str]):
        if self._is_ai_busy():
            event_bus.notify.emit("warning", "Đang xử lý AI — không thể thay đổi timeline lúc này.", 2500)
            return
        self.show_workspace()
        self.media_studio.set_timeline_clips(paths)
        self._load_sequence_script(replace_editor=True)
        self._reset_timeline_history()
        self._sync_primary_action_state()

    def _add_clips_to_timeline(self, paths: list[str]):
        if self._is_ai_busy():
            event_bus.notify.emit("warning", "Đang xử lý AI — không thể thêm clip lên timeline lúc này.", 2500)
            return
        self.show_workspace()
        self.media_studio.append_to_timeline(paths)
        self._load_sequence_script(replace_editor=not self.script_editor_panel.vm.blocks)
        self._sync_primary_action_state()

    def _insert_clips_at_playhead(self, paths: list[str]):
        if self._is_ai_busy():
            event_bus.notify.emit("warning", "Đang xử lý AI — không thể chèn clip lúc này.", 2500)
            return
        if not paths:
            return
        self.show_workspace()
        seq = self.media_studio.timeline_sequence
        if not seq.all_clips():
            self.media_studio.set_timeline_clips(paths)
        else:
            pos_ms = int(getattr(self.media_studio.audio_station.timeline_canvas, "current_pos_ms", 0) or 0)
            self.media_studio.audio_station._on_media_dropped(paths, pos_ms, None)
            self.media_studio.timeline_changed.emit()
        self._load_sequence_script(replace_editor=not self.script_editor_panel.vm.blocks)
        self._sync_primary_action_state()

    def _create_sequence_from_clips(self, paths: list[str]):
        if self._is_ai_busy():
            event_bus.notify.emit("warning", "Đang xử lý AI — không thể tạo Sequence mới lúc này.", 2500)
            return
        if not paths:
            return
        from src.core.sequence import Sequence
        seq_name = os.path.splitext(os.path.basename(paths[0]))[0] or "Sequence mới"
        seq = Sequence(seq_name)
        self.show_workspace()
        self.media_studio.replace_timeline(seq)
        self.media_studio.set_timeline_clips(paths)
        self._load_sequence_script(replace_editor=True)
        self._reset_timeline_history()
        self._sync_primary_action_state()
        event_bus.notify.emit("success", f"Đã tạo Sequence '{seq_name}' ({len(paths)} clip).", 2500)

    def _show_media_info(self, path: str):
        from src.audio import media_io
        resolved = media_io.resolve_media_path(path)
        if not resolved:
            event_bus.notify.emit("warning", f"Tệp đang Offline: {os.path.basename(path)}", 3000)
            return
        info = media_io.probe_media_streams(resolved)
        size_mb = os.path.getsize(resolved) / (1024 * 1024)
        dur_s = info.get("duration_ms", 0) / 1000.0
        parts = [f"{os.path.basename(resolved)} ({size_mb:.1f} MB, {dur_s:.1f}s)"]
        if info.get("video_codec"):
            parts.append(f"Video: {info['video_codec']}")
        if info.get("audio_codec"):
            parts.append(f"Audio: {info['audio_codec']}")
        event_bus.notify.emit("info", " | ".join(parts), 4500)

    def _open_caption_file(self, srt: str, media: str):
        """Bấm đúp file phụ đề: clip có trên sequence đang mở thì tới đúng chỗ; không thì mở riêng file đó."""
        from src.core.sequence import media_key
        self.show_workspace()
        clip = next((c for c in self.media_studio.timeline_sequence.all_clips()
                     if media_key(c["path"]) == media_key(media)), None)
        if clip is not None and self._editor_follows_timeline():
            self._show_page(1)
            self.media_studio.seek(clip["start_ms"])
            return
        if not self._confirm_leave_timeline_script():
            return
        self.script_editor_panel.load_script(srt)
        self._set_editor_sources([media])
        self._show_page(1)

    def _toggle_system_settings(self):
        if self._fx_wrap():
            return self._fx.run(self._toggle_system_settings, SETTINGS_MS, scope=self._settings_scope())
        if self._settings_open:
            self._cancel_settings()
        else:
            self._open_system_settings_dialog(0)

    def _cancel_settings(self):
        if self._settings_open and self._settings_dialog is not None:
            self._settings_dialog.reject()

    def _apply_settings(self):
        from src.audio import media_io
        from src.core.system_settings import SystemSettingsManager
        from src.ui.theme_manager import theme
        cfg = SystemSettingsManager().settings
        media_io.set_temp_cleanup_enabled(cfg.auto_cleanup_temp_files)
        if hasattr(self, "media_studio"):
            if hasattr(self.media_studio, "audio_station"):
                canvas = getattr(self.media_studio.audio_station, "timeline_canvas", None)
                if canvas:
                    canvas.set_show_clip_names(getattr(cfg, "show_clip_names_on_waveform", True))
            if hasattr(self.media_studio, "video_preview"):
                self.media_studio.video_preview.set_caption_style(SystemSettingsManager().get_preview_caption_style())
        if getattr(self, "_settings_old_shortcuts", None) != dict(cfg.shortcuts or {}):
            self._apply_all_shortcuts()
        if not cfg.show_info_toasts:
            self.toast_manager.clear_levels("info", "success")
        if hasattr(self, "queue_panel") and hasattr(self.queue_panel, "tree_widget"):
            self.queue_panel.tree_widget.refresh_caption_bin()
            self.queue_panel.tree_widget.reset_all_statuses()
        old_values = getattr(self, "_settings_old_values", {})
        if any(getattr(cfg, k) != v for k, v in old_values.items()):
            event_bus.notify.emit("info", "Thay đổi API Server / thư mục Model sẽ có hiệu lực sau khi khởi động lại ứng dụng.", 4500)

    def _finish_settings(self, accepted: bool):
        if not self._settings_open:
            return
        if self._fx_wrap():
            return self._fx.run(lambda: self._finish_settings(accepted), SETTINGS_MS, scope=self._settings_scope())
        self._settings_open = False
        self.content_stack.setUpdatesEnabled(False)
        try:
            self.content_stack.setCurrentIndex(0)
            self.sidebar_nav.set_settings_active(False)
            for idx in range(len(SidebarNav.PAGES)):
                self.sidebar_nav.set_button_checked(idx, idx == self._active_page)
        finally:
            self.content_stack.setUpdatesEnabled(True)
        if accepted:
            self._apply_settings()
        if hasattr(self, "ai_chat_panel"):
            self.ai_chat_panel.reload_api_config()
        return_home = self._settings_return_home
        self._settings_return_home = False
        if return_home:
            self.show_dashboard()

    def _open_system_settings_dialog(self, page: int = 0):
        from src.ui.components.system_settings_dialog import SystemSettingsDialog, SETTINGS_PAGES
        from src.core.system_settings import SystemSettingsManager
        if self._settings_open and self._settings_dialog is not None:
            if 0 <= page < len(SETTINGS_PAGES):
                self._settings_dialog.nav.setCurrentRow(page)
            return
        if self._fx_wrap():
            return self._fx.run(lambda: self._open_system_settings_dialog(page), SETTINGS_MS, scope=self._settings_scope())

        before = SystemSettingsManager().settings
        restart_keys = ("custom_models_dir",)
        self._settings_old_values = {k: getattr(before, k) for k in restart_keys}
        self._settings_old_shortcuts = dict(before.shortcuts or {})

        self._settings_return_home = (self.stack.currentIndex() == 0)
        self.show_workspace()

        if self._settings_dialog is None:
            dlg = SystemSettingsDialog(self.settings_host, ai_panel=self.dynamic_panel, start_page=page)
            dlg.setWindowFlags(Qt.Widget)
            dlg.setMinimumSize(0, 0)
            dlg.setMaximumSize(16777215, 16777215)
            dlg.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
            dlg.accepted.connect(lambda: self._finish_settings(True))
            dlg.rejected.connect(lambda: self._finish_settings(False))
            self._settings_dialog = dlg
            self.settings_host_layout.addWidget(dlg)
            dlg.show()
        else:
            self._settings_dialog.prepare_open(start_page=page)

        self._settings_open = True
        self.content_stack.setUpdatesEnabled(False)
        try:
            self.content_stack.setCurrentIndex(1)
            self.sidebar_nav.set_settings_active(True)
            for idx in range(len(SidebarNav.PAGES)):
                self.sidebar_nav.set_button_checked(idx, False)
        finally:
            self.content_stack.setUpdatesEnabled(True)

    def _open_preview_caption_settings(self):
        vp = getattr(getattr(self, "media_studio", None), "video_preview", None)
        if vp is not None and getattr(vp, "_is_fullscreen", False):
            vp.toggle_fullscreen()
        self._open_system_settings_dialog(0)

    def _on_preview_caption_visibility_toggled(self, enabled: bool):
        from src.core.system_settings import SystemSettingsManager
        mgr = SystemSettingsManager()
        style = mgr.get_preview_caption_style()
        style["enabled"] = bool(enabled)
        mgr.save_preview_caption_style(style)

    def _toggle_config_overlay(self):
        from src.ui.components.system_settings_dialog import AI_PAGE_INDEX
        self._open_system_settings_dialog(AI_PAGE_INDEX)

    def _toggle_ai_panel(self):
        if self.ai_chat_panel.isVisible():
            self.ai_chat_panel.hide()
        else:
            self.ai_chat_panel.show()
            self.side_splitter.setSizes([450, 250])

    def _action_clean_memory(self):
        self.task_manager.clear_memory()
        event_bus.notify.emit("success", "Đã giải phóng thành công VRAM GPU và RAM đệm hệ thống!", 2500)

    def _show_about_dialog(self):
        about_text = (
            f"<b>{APP_TITLE}</b><br>"
            "Phiên bản Studio Enterprise cấp độ Doanh nghiệp.<br><br>"
            "🚀 Kiến trúc: Lõi xử lý giọng nói AI tăng tốc phần cứng<br>"
            "🎨 Giao diện: Apple Human Interface Guidelines & Springs Physics<br>"
            "⚡ Tối ưu: Zero VRAM Leakage & Sub-second Response"
        )
        QMessageBox.about(self, "Về Script Extractor Studio", about_text)

    def _action_add_and_sync_files(self):
        self.queue_panel._action_add_files()
        if not self.queue_manager.is_empty():
            self.show_workspace()
            self._preview_first_available_file()

    def _sync_primary_action_state(self):
        """Nút trích xuất ở chân Media Pool đã gỡ (dùng menu chuột phải); chỉ hiện nút Hủy khi AI đang chạy."""
        is_running = self.task_manager.is_running
        self.media_footer.set_button_visible(is_running)
        if not is_running:
            return
        self.btn_run.setText("Hủy tiến trình")
        self.btn_run.setIcon(get_icon("stop", "on_primary", 15))
        if self.btn_run.property("variant") != "danger":
            self.btn_run.setProperty("variant", "danger")
            self.btn_run.style().unpolish(self.btn_run)
            self.btn_run.style().polish(self.btn_run)
        self.btn_run.setEnabled(True)

    def _load_sidecar_script_if_any(self, media_paths: list[str]) -> bool:
        """
        Media đã có phụ đề trích xuất từ trước (SRT cạnh tệp / theo cấu hình xuất) thì tự mở luôn khi sang tab Biên tập,
        thay vì để trình biên tập trống và các nút bị mờ như thể chưa từng trích xuất.
        """
        paths_ord, blocks, title, _err = AssetService.prepare_captions_for_editing(
            media_paths, self.queue_manager.get_overrides()
        )
        if not blocks:
            return False
        self.script_editor_panel.load_blocks_direct(blocks, title)
        event_bus.notify.emit("info", f"Đã mở phụ đề có sẵn của {len(paths_ord)} clip.", 2500)
        return True

    def _on_main_action_clicked(self):
        self._start_processing()

    def _on_worker_finished(self, result: dict):
        self._set_ui_running_lock(False)
        self._clear_activity()
        
        if getattr(self, "_is_regenerating", False):
            self._is_regenerating = False
            temp_file = getattr(self, "_regen_temp_file", "")
            start_ms = getattr(self, "_regen_start_ms", 0)
            end_ms = getattr(self, "_regen_end_ms", 0)
            
            outputs = result.get("outputs", [])
            is_cancelled = result.get("cancelled", False)
            
            if is_cancelled:
                self._update_progress("Đã dừng Regenerate.", 0)
                event_bus.notify.emit("warning", "Đã dừng Regenerate.", 3000)
            elif outputs:
                out_srt = outputs[0]
                try:
                    with open(out_srt, "r", encoding="utf-8") as f:
                        srt_content = f.read()
                    from src.processors.subtitle_formatter import SubtitleFormatter
                    from src.core.types import SubtitleBlock
                    raw_dicts = SubtitleFormatter.parse_srt(srt_content)
                    new_blocks = [SubtitleBlock.from_dict(d) for d in raw_dicts if not d.get("metadata_block", False)]
                    
                    count = self.script_editor_panel.vm.inject_regenerated_blocks(start_ms, end_ms, new_blocks)
                    self._update_progress("Hoàn tất Regenerate.", 100)
                    event_bus.notify.emit("success", f"Đã tái tạo {count} khối phụ đề thành công!", 3000)
                    
                    if os.path.exists(temp_file): os.remove(temp_file)
                    if os.path.exists(out_srt): os.remove(out_srt)
                    self.show_workspace()
                    self._focus_script_editor()
                    self._sync_splitter_sizes()
                except Exception as e:
                    event_bus.notify.emit("error", f"Lỗi chèn phụ đề: {str(e)}", 3000)
            else:
                self._update_progress("Không có kết quả.", 0)
                event_bus.notify.emit("warning", "AI không trả về kết quả cho đoạn này.", 3000)
                
            if hasattr(self, "queue_panel"):
                self.queue_panel._update_control_states()
            self._sync_primary_action_state()
            return

        region_jobs, self._region_jobs = getattr(self, "_region_jobs", None), None
        if region_jobs:
            self._finish_marked_regions(region_jobs, result.get("outputs", []), result.get("cancelled", False))
            self.queue_panel._update_control_states()
            self._sync_primary_action_state()
            return

        outputs = result.get("outputs", [])
        is_cancelled = result.get("cancelled", False)
        timeline_asr_paths, self._timeline_asr_paths = getattr(self, "_timeline_asr_paths", None), None

        if outputs:
            self.last_output_dir = os.path.dirname(outputs[0])

        # So với _run_paths: cờ có thể còn sót nếu lần khởi chạy cho clip thả bị dừng trước khi chạy (thiếu model...)
        if timeline_asr_paths and not is_cancelled and timeline_asr_paths == getattr(self, "_run_paths", None):
            # Nhận dạng cho clip trên timeline: chèn phụ đề vào đúng chỗ và mở tab Kịch bản
            from src.core.sequence import media_key
            self._update_progress("Hoàn tất.", 100)
            self.queue_panel.tree_widget.refresh_caption_bin()
            run_keys = {media_key(p) for p in timeline_asr_paths}
            matched = [c for c in self.media_studio.timeline_sequence.audio_main.clips if media_key(c["path"]) in run_keys]
            self._load_timeline_captions(matched, force=True)
            self.show_workspace()
            self._focus_script_editor()
            self._sync_splitter_sizes()
            rechunk_started = self._auto_rechunk_after_generate()
            self._schedule_auto_spellcheck_after_generate(rechunk_started=rechunk_started)
            self.queue_panel._update_control_states()
            self._sync_primary_action_state()
            return

        if is_cancelled:
            self._update_progress("Đã dừng tiến trình.", 0)
            event_bus.notify.emit("warning", "Đã dừng tiến trình theo yêu cầu của bạn.", 3000)
        else:
            self.is_script_committed = True
            self._update_progress("Hoàn tất.", 100)
            try:
                clean_audio_paths = [AssetService.clean_unicode_path(p) for p in getattr(self, "_run_paths", [])]
                self.queue_panel.tree_widget.refresh_caption_bin()
                self._place_extracted_captions(clean_audio_paths)
            except Exception as ex:
                logger.error(f"[PostGenerate] Lỗi tự nạp phụ đề vào trình biên tập: {ex}", exc_info=True)
                event_bus.notify.emit("error", f"Đã tạo phụ đề nhưng lỗi khi tự nạp: {ex}", 3500)

            self.show_workspace()
            self._focus_script_editor()
            self._sync_splitter_sizes()
            rechunk_started = self._auto_rechunk_after_generate()
            self._schedule_auto_spellcheck_after_generate(rechunk_started=rechunk_started)

        self.queue_panel._update_control_states()
        self._sync_primary_action_state()

    def translate_subtitles(self, target_indices: set[int] | None = None, language_code: str | None = None) -> None:
        """Dịch phụ đề: các khối chỉ định (menu chuột phải) hoặc toàn bộ (Chỉnh sửa ▸ Kịch bản)."""
        if self._translator is None:
            from src.ui.components.translate_controller import TranslateController
            self._translator = TranslateController(self)
            self._translator.script_changed.connect(lambda: QTimer.singleShot(0, self.timeline_history.commit))
        self._translator.start(target_indices, language_code=language_code)

    def spellcheck_subtitles(self, target_indices: set[int] | None = None, *, silent_unready: bool = False) -> None:
        """Sửa chính tả phụ đề bằng AI: các khối bôi đen (menu chuột phải) hoặc toàn bộ (Chỉnh sửa ▸ Kịch bản)."""
        if self._translator is None:
            from src.ui.components.translate_controller import TranslateController
            self._translator = TranslateController(self)
            self._translator.script_changed.connect(lambda: QTimer.singleShot(0, self.timeline_history.commit))
        self._translator.start(target_indices, mode="spellcheck", silent_unready=silent_unready)

    def _schedule_auto_spellcheck_after_generate(
        self,
        *,
        rechunk_started: bool,
        ranges: list[tuple[int, int]] | None = None,
    ) -> None:
        from src.core.system_settings import SystemSettingsManager
        if not bool(getattr(SystemSettingsManager().settings, "auto_spellcheck_after_generate", False)):
            return
        if rechunk_started:
            self._pending_auto_spellcheck_ranges = [] if ranges is None else list(ranges)
        else:
            QTimer.singleShot(60, lambda r=ranges: self._run_auto_spellcheck(r))

    def _run_auto_spellcheck(self, ranges: list[tuple[int, int]] | None = None) -> None:
        panel = getattr(self, "script_editor_panel", None)
        if panel is None or not getattr(panel.vm, "blocks", None):
            return
        target_indices: set[int] | None = None
        if ranges:
            target_indices = {
                i for i, b in enumerate(panel.vm.blocks)
                if not getattr(b, "is_metadata", False)
                and not getattr(b, "is_header_metadata", False)
                and any(int(b.end_ms) > g1 and int(b.start_ms) < g2 for g1, g2 in ranges)
            }
            if not target_indices:
                return
        self.spellcheck_subtitles(target_indices, silent_unready=True)

    def _open_rechunk_settings(self) -> None:
        from src.ui.components.system_settings_dialog import RECHUNK_PAGE_INDEX
        self._open_system_settings_dialog(RECHUNK_PAGE_INDEX)

    def _auto_rechunk_after_generate(
        self,
        target_indices: set[int] | None = None,
        scope_label: str = "toàn bộ",
    ) -> bool:
        """Tự động chạy cấu hình Rechunk mặc định sau khi trích xuất xong (cấu hình duy nhất tại Cài đặt -> Rechunk)."""
        from src.core.system_settings import SystemSettingsManager
        from src.ui.panels.scripteditor.rechunk_dialog import build_rechunk_runtime_config
        mgr = SystemSettingsManager()
        if not getattr(mgr.settings, "auto_rechunk_after_generate", True):
            return False
        panel = getattr(self, "script_editor_panel", None)
        if panel is None or not panel.vm.blocks or panel.vm.is_rechunking:
            return False
        if target_indices is not None and not target_indices:
            return False
        has_audio = bool(panel._get_active_audio_sources())
        cfg = build_rechunk_runtime_config(
            has_audio=has_audio,
            scope="selected" if target_indices else "all",
            auto_after_generate=True,
        )
        logger.info(f"[AutoRechunk] Tự động tái cấu trúc sau tạo phụ đề (mode={cfg.get('mode')}, {scope_label})")
        if panel.editor_stack.currentIndex() == 0:
            panel.vm.update_blocks_cache(panel.virtual_list.get_blocks())
        plan = ExecutionPlan(
            title=f"Kế hoạch chia lại câu tự động ({scope_label})",
            steps=[
                ("rechunk", "Phân tích nhịp thoại & chia lại khối phụ đề"),
                ("export", "Hoàn tất & cập nhật lên Timeline"),
            ],
            meta=[("Phương pháp", cfg.get("label", "Tự động"))],
        )
        self._set_activity_plan(plan)
        self._show_activity(f"Đang chia lại câu tự động ({scope_label})...", PROGRESS_BUSY)
        panel._apply_rechunk(cfg, target_indices, scope_label)
        return bool(panel.vm.is_rechunking)

    def _place_extracted_captions(self, run_paths: list[str]):
        """
        Tự động nạp phụ đề vừa tạo vào cả timeline (track C1) và tab Biên tập:
        1. Clip đã có trên timeline -> nạp vào đúng khoảng clip đó.
        2. Timeline đang trống -> đưa các clip vừa chạy lên timeline và nạp phụ đề.
        3. Timeline đang chứa clip khác -> nạp trực tiếp phụ đề vừa tạo vào tab Biên tập.
        """
        from src.core.sequence import media_key
        valid_paths = [p for p in run_paths if p and os.path.exists(p)]
        run_keys = {media_key(p) for p in valid_paths}
        seq = self.media_studio.timeline_sequence
        on_seq = [c for c in seq.audio_main.clips if media_key(c["path"]) in run_keys]
        if on_seq:
            if self._load_timeline_captions(on_seq, force=True):
                event_bus.notify.emit("success", f"Đã nạp phụ đề cho {len(on_seq)} clip trên timeline.", 3000)
            else:
                event_bus.notify.emit("info", "Đã tạo xong nhưng không phát hiện lời thoại để nạp lên timeline.", 3000)
        elif not seq.all_clips() and valid_paths:
            self.media_studio.set_timeline_clips(valid_paths)
            if self._load_timeline_captions(self.media_studio.timeline_sequence.audio_main.clips, force=True):
                event_bus.notify.emit("success", f"Đã đưa {len(valid_paths)} clip lên timeline và nạp phụ đề.", 3000)
            else:
                event_bus.notify.emit("info", "Đã tạo xong nhưng không phát hiện lời thoại để nạp lên timeline.", 3000)
            self._reset_timeline_history()
        elif valid_paths:
            paths_ord, blocks, title, _err = AssetService.prepare_captions_for_editing(
                valid_paths, self.queue_manager.get_overrides()
            )
            if blocks:
                self.script_editor_panel.load_blocks_direct(blocks, title)
                self._set_editor_sources(paths_ord or valid_paths)
                self.script_editor_panel._update_timeline_blocks()
                event_bus.notify.emit("success", f"Đã tạo và mở phụ đề cho {len(valid_paths)} clip.", 3000)
            else:
                event_bus.notify.emit("info", "Đã tạo xong nhưng không phát hiện lời thoại.", 3000)

    def _on_script_ejected(self):
        self.is_script_committed = False
        self._sync_primary_action_state()

    def _start_processing(self, paths: list[str] | None = None):
        if self.task_manager.is_running:
            from src.ui.components.themed_confirm_dialog import ThemedConfirmDialog
            if ThemedConfirmDialog.ask_confirm(
                self, title="Xác nhận hủy", message="Hủy tiến trình AI đang chạy?",
                icon_name="stop", tone="warning", primary_text="Hủy tiến trình", cancel_text="Tiếp tục chạy",
            ):
                self.task_manager.request_cancel()
                self.btn_run.setEnabled(False)
            return
        self.btn_run.setText("Đang khởi tạo...")
        self.btn_run.setEnabled(False)
        self._show_activity("Đang khởi tạo mô hình AI...", PROGRESS_BUSY)
        QTimer.singleShot(20, lambda: self._execute_start_processing(paths))

    def _regenerate_clips(self, paths: list[str]):
        """Chuột phải trong Media Pool > Tạo lại phụ đề: chạy trích xuất cho đúng các clip được chọn."""
        if self.task_manager.is_running:
            event_bus.notify.emit("warning", "Hệ thống đang xử lý. Vui lòng thử lại sau.", 2500)
            return
        overrides = self.queue_manager.get_overrides()
        existing = sum(1 for p in paths if AssetService.has_valid_subtitles(p, overrides)[0])
        if existing:
            from src.ui.components.themed_confirm_dialog import ThemedConfirmDialog
            if not ThemedConfirmDialog.ask_confirm(
                self,
                title="Tạo lại phụ đề",
                message=f"{existing}/{len(paths)} clip đã có phụ đề. Tạo lại sẽ ghi đè tệp phụ đề cũ.",
                icon_name="alert_triangle",
                tone="warning",
                primary_text="Ghi đè",
                cancel_text="Hủy",
            ):
                return
        # Kết thúc sẽ nạp kịch bản mới vào trình biên tập, thay cho kịch bản đang mở. Kịch bản của chính timeline
        # thì chỉ thay câu của các clip này (_load_timeline_captions), phần đã sửa của clip khác vẫn giữ: không cần hỏi
        if self.script_editor_panel.vm.blocks and self.script_editor_panel.vm.is_dirty and not self._editor_follows_timeline():
            from src.ui.components.themed_confirm_dialog import ThemedConfirmDialog
            if not ThemedConfirmDialog.ask_confirm(
                self,
                title="Tạo lại phụ đề",
                message="Kịch bản đang mở có chỉnh sửa chưa lưu và sẽ bị thay bằng phụ đề mới.",
                icon_name="save",
                tone="warning",
                primary_text="Tiếp tục",
                cancel_text="Hủy",
            ):
                return
        self._start_processing(paths)

    def _generate_marked_regions(self, paths: list[str], only_lang: str | None = None):
        """
        Timeline > chuột phải > Tạo phụ đề vùng đã đánh dấu: chỉ nhận dạng các vùng ngôn ngữ (mỗi vùng theo
        ngôn ngữ của nó; only_lang: chỉ vùng của ngôn ngữ đó) rồi thay câu thoại trong đúng các vùng đó trên
        timeline; phần còn lại của kịch bản giữ nguyên.
        """
        from src.core.sequence import media_key
        from src.services import timeline_mapping
        options = self._region_generate_options()
        if options is None:
            return

        # Mỗi vùng: đoạn media [s, e) (giờ của media) và chỗ của nó trên timeline [g1, g2) theo vị trí + tốc độ clip
        keys = {media_key(p) for p in paths}
        tree = self.queue_panel.tree_widget
        jobs = []
        for c in self.media_studio.timeline_sequence.audio_main.clips:
            if media_key(c["path"]) in keys:
                jobs += timeline_mapping.language_region_jobs(c, tree.get_language_regions(c["path"]), only_lang)
        if not jobs:
            event_bus.notify.emit("warning", "Không có vùng ngôn ngữ nào nằm trên clip A1 của timeline.", 3000)
            return
        self._run_region_jobs(jobs, options, f"Đang cắt {len(jobs)} vùng đã đánh dấu ngôn ngữ...")

    def _generate_in_out(self, in_ms: int, out_ms: int, prompt_override: str = ""):
        """
        Timeline > chuột phải > Tạo phụ đề > Vùng In/Out: nhận dạng ngay đoạn In/Out theo ngôn ngữ ở Cài đặt,
        không cần gán vùng ngôn ngữ trước; câu cũ trong vùng được thay, phần còn lại của kịch bản giữ nguyên.
        """
        import dataclasses
        from src.services import timeline_mapping
        options = self._region_generate_options()
        if options is None:
            return
        extra_prompt = (prompt_override or "").strip()
        if extra_prompt:
            base_p = (options.custom_initial_prompt or "").strip()
            merged = f"{base_p} {extra_prompt}".strip() if base_p else extra_prompt
            options = dataclasses.replace(options, custom_initial_prompt=merged[:220])
        tree = self.queue_panel.tree_widget
        jobs = timeline_mapping.in_out_region_jobs(
            self.media_studio.timeline_sequence.audio_main.clips,
            in_ms,
            out_ms,
            regions_provider=tree.get_language_regions,
            clip_lang_provider=tree.get_language,
        )
        if not jobs:
            event_bus.notify.emit("warning", "Vùng In/Out không chạm clip nào trên A1 (track lời thoại).", 3000)
            return
        total_dur_ms = sum(max(0, int(j["e"]) - int(j["s"])) for j in jobs)
        dur_txt = (
            f"{int(total_dur_ms // 60_000)}m{int((total_dur_ms % 60_000) // 1000):02d}s"
            if total_dur_ms >= 60_000 else f"{total_dur_ms / 1000:.1f}s"
        )
        logger.info(f"[GenerateInOut] in_ms={in_ms}, out_ms={out_ms}, total_dur={total_dur_ms / 1000:.1f}s ({len(jobs)} clip)")
        from src.engines.base_engine import BaseCTranslate2Engine
        is_gpu = (options.device or "auto").strip().lower() != "cpu" and BaseCTranslate2Engine.is_cuda_available()
        warn_limit_ms = (30 * 60 * 1000) if is_gpu else (5 * 60 * 1000)
        if total_dur_ms > warn_limit_ms:
            hw_note = "đang chạy GPU" if is_gpu else "đang chạy CPU nên có thể mất nhiều phút"
            reply = QMessageBox.question(
                self,
                "Xác nhận tạo phụ đề đoạn dài",
                f"Đoạn sắp nhận dạng dài {dur_txt} ({hw_note}).\n\nBạn có muốn tiếp tục không?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if reply != QMessageBox.Yes:
                return
        self._run_region_jobs(jobs, options, f"Đang cắt vùng nhận dạng ({dur_txt}, {len(jobs)} clip)...")

    def _generate_marker_region(self, in_ms: int, out_ms: int, note: str):
        """Tạo phụ đề vùng Marker và truyền ghi chú làm từ khóa gợi ý (initial_prompt) cho Whisper."""
        self._generate_in_out(in_ms, out_ms, prompt_override=note)

    def _ai_fix_subtitles_by_markers(self, marker_regions: list):
        """Dùng AI (LLM) sửa phụ đề trong các Marker vùng theo ghi chú/comment của người dùng."""
        if self.task_manager.is_running:
            event_bus.notify.emit("warning", "Hệ thống đang bận xử lý. Vui lòng thử lại sau.", 2500)
            return
        if not marker_regions:
            event_bus.notify.emit("warning", "Chưa có marker vùng nào có ghi chú/comment.", 2500)
            return
        if not self._editor_follows_timeline():
            self._load_timeline_captions([], force=True)
        vm = self.script_editor_panel.vm
        blocks = list(vm.blocks)
        if not blocks:
            event_bus.notify.emit("warning", "Kịch bản hiện đang trống — hãy tạo hoặc nạp phụ đề trước.", 2500)
            return

        from src.processors.marker_ai_fixer import fix_subtitles_with_marker_comments
        from src.ui.background import run_in_background

        self.media_studio.set_timeline_edit_locked(True, "AI đang sửa phụ đề theo ghi chú Marker — tạm khoá timeline.")
        self._show_activity(f"AI đang sửa phụ đề theo {len(marker_regions)} marker...", PROGRESS_BUSY)

        def worker():
            return fix_subtitles_with_marker_comments(blocks, marker_regions, base_dir=self.paths.base_dir)

        def on_done(res):
            self._clear_activity()
            self.media_studio.set_timeline_edit_locked(False)
            updated_blocks, stats = res
            mod_n = int(stats.get("blocks_modified", 0))
            del_n = int(stats.get("blocks_deleted", 0))
            reg_n = int(stats.get("regions_processed", 0))
            if reg_n == 0:
                event_bus.notify.emit("info", "Không có câu phụ đề nào nằm trong các marker đã chọn.", 2500)
                return
            if mod_n == 0 and del_n == 0:
                event_bus.notify.emit("info", f"AI đã kiểm tra {reg_n} marker nhưng không cần thay đổi câu nào.", 2500)
                return
            vm.apply_ai_corrected_blocks(updated_blocks)
            self.timeline_history.sync_base()
            event_bus.notify.emit(
                "success",
                f"AI đã sửa {mod_n} câu, xoá {del_n} câu ảo giác theo {reg_n} marker (Ctrl+Z để hoàn tác).",
                4000,
            )

        def on_err(err: Exception):
            self._clear_activity()
            self.media_studio.set_timeline_edit_locked(False)
            event_bus.notify.emit("error", f"AI sửa phụ đề thất bại: {err}", 4000)

        run_in_background(worker, on_done, on_err)

    def _split_media_in_out(self, in_ms: int, out_ms: int):
        """Tương thích ngược cho tín hiệu split_media_in_out_requested cũ."""
        self._export_timeline_media("media_copy", in_ms, out_ms, None)

    # ------------------------------------------------------------------ thư mục xuất & lịch sử xuất
    def _on_theme_changed_shell(self, _mode: str = ""):
        self._sync_primary_action_state()
        panel = getattr(self, "export_history_panel", None)
        if panel is not None:
            panel._refresh_icons()

    @staticmethod
    def _disconnect_theme_slot(slot):
        try:
            theme.theme_changed.disconnect(slot)
        except (RuntimeError, TypeError, SystemError):
            pass

    def _open_export_history(self):
        """Mở trang Lịch sử xuất trong panel bên (cùng chỗ với Media/Kịch bản, không phải hộp thoại rời)."""
        self.show_workspace()
        self._show_page(SidebarNav.HISTORY_PAGE)

    def _project_export_dir(self, kind: str) -> str | None:
        """Thư mục xuất <thư mục dự án>/exports/<loại>; None khi dự án chưa lưu (giữ hành vi cũ)."""
        from src.services import export_service
        return export_service.export_dir(self.project_path, kind)

    def _export_save_target(self, kind: str, fallback_dir: str, stem: str, ext: str) -> str:
        """Gợi ý đường dẫn lưu: ưu tiên thư mục xuất của dự án, không ghi đè bản xuất đã có."""
        from src.services import export_service
        folder = self._project_export_dir(kind) or fallback_dir
        return export_service.unique_target(folder, stem, ext)

    def _record_export(self, path: str, kind: str, mode: str = ""):
        """Ghi một bản xuất vào lịch sử của dự án (bỏ qua khi dự án chưa lưu)."""
        from src.services import export_service
        if path and self.project_path:
            export_service.record_export(self.project_path, path, kind=kind, mode=mode)

    def _export_timeline_media(
        self,
        mode: str,
        in_ms: int | None,
        out_ms: int | None,
        target_clips: list[dict] | None = None,
        with_captions: bool = False,
    ):
        """
        Xuất media thống nhất (Stream Copy hoặc trích xuất Audio/Video riêng):
          - mode: "media_copy" | "audio_copy" | "audio_wav" | "audio_mp3" | "video_only"
          - Tôn trọng in_ms (clip đã trim), speed, bỏ qua clip bị tắt (disabled) và khử trùng clip V1+A1 liên kết.
          - with_captions: "Video + phụ đề khớp nhau" — ghi thêm .srt cùng tên, gốc 0 đặt đúng khung hình đầu của
            đoạn video (keyframe trước điểm In, không phải điểm In) để phụ đề không hiện sớm.
        """
        from PySide6.QtWidgets import QFileDialog
        from src.audio import media_io
        from src.services import timeline_mapping
        from src.ui.background import run_in_background

        if self._media_export_busy:
            event_bus.notify.emit("warning", "Đang có tác vụ xuất media chạy ngầm. Vui lòng đợi hoàn tất.", 2500)
            return

        has_range = in_ms is not None and out_ms is not None
        if has_range and out_ms <= in_ms:
            event_bus.notify.emit("warning", "Khoảng In/Out không hợp lệ (Out phải lớn hơn In).", 2500)
            return

        raw_clips = list(target_clips) if target_clips is not None else self.media_studio.timeline_sequence.all_clips()
        planned_jobs, skipped_disabled, has_speed_change = timeline_mapping.media_export_jobs(
            raw_clips, mode, in_ms, out_ms, media_io.resolve_media_path, media_io.probe_media_streams)
        merge_all = False
        if with_captions:
            # Menu cũng dùng đúng quy tắc "có video" này (timeline_mapping.video_export_spans) nên không lệch bật/tắt.
            video_jobs = [j for j in planned_jobs if (j.get("probe") or {}).get("has_video")]
            if not video_jobs:
                event_bus.notify.emit("warning", "Vùng đã chọn không có clip video để ghép phụ đề.", 3000)
                return
            if len(video_jobs) == 1:
                planned_jobs = video_jobs   # clip audio-only cùng vùng không được làm hỏng việc ghép SRT
            else:
                merge_all = True            # nhiều clip video: dựng gộp 1 tệp, gốc 0 của phụ đề = điểm In
        jobs = [(j["path"], j["s"], j["e"], j["name"], j["probe"]) for j in planned_jobs]
        job_maps = [(j["g1"], j["g2"], j["c_start"], j["clip_in"], j["speed"]) for j in planned_jobs]

        if not jobs:
            if skipped_disabled and not has_range:
                event_bus.notify.emit("warning", "Tất cả clip trong phạm vi chọn đang bị tắt (Enable/Disable).", 3000)
            elif mode == "video_only":
                event_bus.notify.emit("warning", "Không có clip chứa luồng video hợp lệ trong phạm vi đã chọn.", 3000)
            elif mode.startswith("audio_"):
                event_bus.notify.emit("warning", "Không có clip chứa luồng âm thanh hợp lệ trong phạm vi đã chọn.", 3000)
            else:
                event_bus.notify.emit("warning", "Không có clip media nào nằm trong phạm vi đã chọn để xuất.", 3000)
            return

        if with_captions and not merge_all and abs(job_maps[0][4] - 1.0) > 1e-3:
            # Stream Copy không đổi tốc độ; bản gộp thì dựng lại đúng tốc độ nên không bị lệch
            event_bus.notify.emit("warning", "Clip đang đổi tốc độ: video Stream Copy giữ tốc độ gốc nên phụ đề sẽ lệch.", 3500)
            return
        if not with_captions and len(planned_jobs) > 1:
            choice = self._ask_merge_export(len(planned_jobs))
            if choice is None:
                return
            merge_all = choice
        if merge_all:
            self._run_merged_media_export(mode, planned_jobs, in_ms, out_ms, with_captions)
            return

        def _fmt_tag(ms: int) -> str:
            s = max(0.0, ms / 1000.0)
            return f"{int(s // 60):02d}m{s % 60:05.2f}s".replace(".", "_")

        def _target_ext(src_path: str, probe: dict) -> tuple[str, str, str]:
            src_ext = os.path.splitext(src_path)[1] or ".mp4"
            if mode == "audio_wav":
                return ".wav", "_audio", "Audio WAV (*.wav);;Tất cả (*.*)"
            if mode == "audio_mp3":
                return ".mp3", "_audio", "Audio MP3 (*.mp3);;Tất cả (*.*)"
            if mode == "audio_copy":
                a_ext = probe.get("audio_ext") or ".m4a"
                return a_ext, "_audio", f"Audio gốc (*{a_ext});;Tất cả (*.*)"
            if mode == "video_only":
                return src_ext, "_video_nosound", f"Video (*{src_ext});;Tất cả (*.*)"
            return src_ext, "", f"Media (*{src_ext});;Tất cả (*.*)"

        planned: list[tuple[str, int, int, str]] = []
        from src.services import export_service
        export_kind = export_service.KIND_AUDIO if mode.startswith("audio_") else export_service.KIND_VIDEO
        if len(jobs) == 1:
            src, s_ms, e_ms, _name, probe = jobs[0]
            stem = os.path.splitext(os.path.basename(src))[0]
            ext, mode_tag, file_filter = _target_ext(src, probe)
            suggested = self._export_save_target(
                export_kind, os.path.dirname(src), f"{stem}{mode_tag}_{_fmt_tag(s_ms)}-{_fmt_tag(e_ms)}", ext)
            dst, _ = QFileDialog.getSaveFileName(
                self,
                "Lưu tệp media đã xuất",
                suggested,
                file_filter,
            )
            if not dst:
                return
            if not os.path.splitext(dst)[1]:
                dst += ext
            if os.path.normcase(os.path.abspath(dst)) == os.path.normcase(os.path.abspath(src)):
                event_bus.notify.emit("warning", "Không thể ghi đè lên tệp media nguồn. Hãy chọn tên khác.", 3500)
                return
            planned.append((src, s_ms, e_ms, dst))
        else:
            out_dir = QFileDialog.getExistingDirectory(
                self,
                f"Chọn thư mục lưu {len(jobs)} tệp media xuất",
                self._project_export_dir(export_kind) or os.path.dirname(jobs[0][0]),
            )
            if not out_dir:
                return
            for idx, (src, s_ms, e_ms, _name, probe) in enumerate(jobs, 1):
                stem = os.path.splitext(os.path.basename(src))[0]
                ext, mode_tag, _filter = _target_ext(src, probe)
                dst = export_service.unique_target(
                    out_dir, f"{idx:02d}_{stem}{mode_tag}_{_fmt_tag(s_ms)}-{_fmt_tag(e_ms)}", ext)
                if os.path.normcase(os.path.abspath(dst)) == os.path.normcase(os.path.abspath(src)):
                    dst = export_service.unique_target(
                        out_dir, f"{idx:02d}_{stem}{mode_tag}_export_{_fmt_tag(s_ms)}-{_fmt_tag(e_ms)}", ext)
                planned.append((src, s_ms, e_ms, dst))

        cut_info: dict = {}

        def _worker() -> tuple[list[str], list[str]]:
            ok_paths, errs = [], []
            for src, s_ms, e_ms, dst in planned:
                if mode == "media_copy":
                    ok, res = media_io.lossless_cut_media(src, s_ms, e_ms, dst, stream_mode="both", info=cut_info)
                elif mode == "video_only":
                    ok, res = media_io.lossless_cut_media(src, s_ms, e_ms, dst, stream_mode="video_only")
                elif mode == "audio_copy":
                    ok, res = media_io.extract_audio_media(src, s_ms, e_ms, dst, audio_format="copy")
                elif mode == "audio_wav":
                    ok, res = media_io.extract_audio_media(src, s_ms, e_ms, dst, audio_format="wav")
                elif mode == "audio_mp3":
                    ok, res = media_io.extract_audio_media(src, s_ms, e_ms, dst, audio_format="mp3")
                else:
                    ok, res = False, f"Chế độ xuất không hỗ trợ: {mode}"
                if ok:
                    ok_paths.append(res)
                else:
                    errs.append(f"{os.path.basename(src)}: {res}")
            return ok_paths, errs

        def _done(result: tuple[list[str], list[str]]):
            self._media_export_busy = False
            self.media_studio.audio_station.timeline_canvas.set_media_export_busy(False)
            self._clear_activity()
            ok_paths, errs = result
            record_label = {
                "media_copy": "Video + Audio (Stream Copy)",
                "video_only": "Video không tiếng (Stream Copy)",
                "audio_copy": "Audio gốc (Stream Copy)",
                "audio_wav": "Audio WAV 48kHz",
                "audio_mp3": "Audio MP3 192kbps",
            }.get(mode, mode)
            for done_path in ok_paths:
                self._record_export(done_path, export_kind, record_label)
            speed_note = (
                " (Stream Copy giữ tốc độ gốc 1.0x)"
                if has_speed_change and mode in ("media_copy", "audio_copy", "video_only")
                else ""
            )
            if ok_paths and not errs and with_captions:
                g1, g2, c_start, clip_in, _sp = job_maps[0]
                anchor_ms = int(cut_info.get("anchor_ms", jobs[0][1]))
                # Giờ timeline ứng với khung hình đầu của file video (speed = 1 đã kiểm tra ở trên)
                origin_ms = c_start + (anchor_ms - clip_in)
                srt_path = os.path.splitext(ok_paths[0])[0] + ".srt"
                if not self._export_timeline_captions(g1, g2, "srt", origin_ms=origin_ms, path=srt_path):
                    event_bus.notify.emit("warning", f"Đã xuất video {os.path.basename(ok_paths[0])} nhưng vùng này không có phụ đề.", 3500)
                else:
                    event_bus.notify.emit("success", f"Đã xuất {os.path.basename(ok_paths[0])} + phụ đề .srt khớp nhau", 3500)
            elif ok_paths and not errs:
                target = os.path.basename(ok_paths[0]) if len(ok_paths) == 1 else f"{len(ok_paths)} tệp"
                event_bus.notify.emit("success", f"Đã xuất thành công: {target}{speed_note}", 3500)
            elif ok_paths and errs:
                event_bus.notify.emit("warning", f"Xuất được {len(ok_paths)}/{len(planned)} tệp. Lỗi: {errs[0]}", 4500)
            else:
                err_text = errs[0] if errs else "Lỗi không xác định"
                event_bus.notify.emit("error", f"Không xuất được media: {err_text}", 6000)
                # Giữ thông báo lỗi ở chân trang để không bị bỏ lỡ nếu toast góc màn hình biến mất.
                self._show_activity(f"Không xuất được media: {err_text}", None)

        def _failed(err: Exception):
            self._media_export_busy = False
            self.media_studio.audio_station.timeline_canvas.set_media_export_busy(False)
            self._clear_activity()
            event_bus.notify.emit("error", f"Lỗi xuất media: {err}", 4000)

        self._media_export_busy = True
        self.media_studio.audio_station.timeline_canvas.set_media_export_busy(True)
        mode_desc = {
            "media_copy": "Đang tách Video + Audio (Stream Copy - không render lại)...",
            "video_only": "Đang trích xuất Video không tiếng (Stream Copy)...",
            "audio_copy": "Đang trích xuất Audio gốc (Stream Copy)...",
            "audio_wav": "Đang trích xuất Audio WAV 48kHz...",
            "audio_mp3": "Đang trích xuất Audio MP3 192kbps...",
        }.get(mode, "Đang xuất media...")
        self._show_activity(mode_desc, PROGRESS_BUSY)
        run_in_background(_worker, _done, _failed)

    def _ask_merge_export(self, n_clips: int) -> bool | None:
        """Vùng chạm nhiều clip: True = gộp 1 tệp, False = tách từng tệp (Stream Copy), None = hủy."""
        from PySide6.QtWidgets import QMessageBox
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle("Xuất nhiều clip")
        box.setText(f"Vùng đã chọn có {n_clips} clip. Bạn muốn xuất thế nào?")
        box.setInformativeText(
            "Gộp: ghép đúng vị trí trên timeline thành 1 tệp. Clip xếp khít cùng thông số thì nối thẳng trong vài giây, "
            "không giảm chất lượng; ngược lại tự dựng lại cho chính xác (trộn âm thanh, lớp video trên cùng).\n"
            "Tách: mỗi clip 1 tệp, giữ nguyên chất lượng gốc (Stream Copy)."
        )
        merge_btn = box.addButton("Gộp thành 1 tệp", QMessageBox.ButtonRole.AcceptRole)
        split_btn = box.addButton("Tách từng tệp", QMessageBox.ButtonRole.ActionRole)
        box.addButton("Hủy", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(merge_btn)
        box.exec()
        clicked = box.clickedButton()
        return True if clicked is merge_btn else False if clicked is split_btn else None

    def _run_merged_media_export(self, mode: str, jobs: list[dict], in_ms: int | None, out_ms: int | None,
                                 with_captions: bool):
        """Xuất GỘP nhiều clip trong vùng thành 1 tệp (src.services.media_merge), chạy nền."""
        from PySide6.QtWidgets import QFileDialog
        from src.services import media_merge
        from src.ui.background import run_in_background

        seq = self.media_studio.timeline_sequence

        def _layer_of(job: dict):
            clip = job.get("clip")
            vt = [t for t in seq.tracks_of(clip) if t.kind == "video"] if clip is not None else []
            if not vt:
                return 0 if (job.get("probe") or {}).get("has_video") else None
            visible = [t for t in vt if not t.hidden]
            # seq.tracks xếp V2 trên V1: chỉ số nhỏ = lớp cao
            return max(len(seq.tracks) - seq.tracks.index(t) for t in visible) if visible else None

        def _audible(job: dict) -> bool:
            clip = job.get("clip")
            at = [t for t in seq.tracks_of(clip) if t.kind == "audio"] if clip is not None else []
            return (not at) or any(not t.muted for t in at)

        t0, t1 = media_merge.merged_bounds(jobs, in_ms, out_ms)
        ext, file_filter = {
            "audio_wav": (".wav", "Audio WAV (*.wav);;Tất cả (*.*)"),
            "audio_copy": (".wav", "Audio WAV (*.wav);;Tất cả (*.*)"),  # gộp không thể Stream Copy -> WAV
            "audio_mp3": (".mp3", "Audio MP3 (*.mp3);;Tất cả (*.*)"),
        }.get(mode, (".mp4", "Video MP4 (*.mp4);;Video MOV (*.mov);;Tất cả (*.*)"))
        tag = "_audio" if mode.startswith("audio_") else "_video_nosound" if mode == "video_only" else ""
        first = jobs[0]["path"]
        from src.services import export_service
        export_kind = export_service.KIND_AUDIO if mode.startswith("audio_") else export_service.KIND_VIDEO
        dst, _ = QFileDialog.getSaveFileName(
            self, "Lưu tệp media đã gộp",
            self._export_save_target(export_kind, os.path.dirname(first),
                                     f"merged{tag}_{t0 // 1000}s-{t1 // 1000}s", ext),
            file_filter)
        if not dst:
            return
        if not os.path.splitext(dst)[1]:
            dst += ext

        def _worker():
            return media_merge.export_merged(jobs, mode, dst, in_ms, out_ms, audible=_audible, layer_of=_layer_of)

        def _done(result):
            self._media_export_busy = False
            self.media_studio.audio_station.timeline_canvas.set_media_export_busy(False)
            self._clear_activity()
            ok, res, info = result
            if not ok:
                event_bus.notify.emit("error", f"Không xuất được bản gộp: {res}", 4500)
                return
            name = os.path.basename(res)
            self._record_export(res, export_kind, "Bản gộp nhiều clip")
            how = "nối nhanh, giữ nguyên chất lượng" if info.get("method") == "copy" else "đã dựng lại"
            if with_captions:
                srt_path = os.path.splitext(res)[0] + ".srt"
                if self._export_timeline_captions(info["t0"], info["t1"], "srt", origin_ms=info["t0"], path=srt_path):
                    event_bus.notify.emit("success", f"Đã gộp {len(jobs)} clip ({how}) -> {name} + phụ đề .srt khớp nhau", 4000)
                else:
                    event_bus.notify.emit("warning", f"Đã gộp {name} nhưng vùng này không có phụ đề.", 3500)
            else:
                event_bus.notify.emit("success", f"Đã gộp {len(jobs)} clip ({how}) -> {name}", 3500)

        def _failed(err: Exception):
            self._media_export_busy = False
            self.media_studio.audio_station.timeline_canvas.set_media_export_busy(False)
            self._clear_activity()
            event_bus.notify.emit("error", f"Lỗi xuất bản gộp: {err}", 4000)

        self._media_export_busy = True
        self.media_studio.audio_station.timeline_canvas.set_media_export_busy(True)
        self._show_activity(f"Đang gộp {len(jobs)} clip thành 1 tệp...", PROGRESS_BUSY)
        run_in_background(_worker, _done, _failed)

    def _export_selected_captions(self, block_indices: set[int], fmt: str, rebase: bool = False):
        """Xuất đúng tập chỉ số khối phụ đề đang chọn trên timeline."""
        self._export_timeline_captions(None, None, fmt, block_indices=block_indices, rebase=rebase)

    def _export_timeline_captions(self, in_ms, out_ms, fmt: str, block_indices: set[int] | None = None,
                                  rebase: bool = True, origin_ms: int | None = None, path: str | None = None) -> bool:
        """
        Timeline > chuột phải > Xuất > Phụ đề.
        Bỏ qua khối đã tắt (Shift+E). Vùng In/Out: cắt theo mép, bỏ mảnh < 20ms.
        rebase: dời gốc về 0 tại điểm In (hoặc câu đầu tiên của các câu chọn); False = giữ giờ timeline.
        origin_ms: mốc gốc chỉ định sẵn (Video + phụ đề khớp nhau dùng mốc keyframe của đoạn video cắt ra).
        path: ghi thẳng ra đường dẫn này, không hỏi (dùng khi xuất kèm video). Trả về True nếu đã ghi.
        """
        import re
        from PySide6.QtWidgets import QFileDialog
        from src.processors.subtitle_formatter import SubtitleFormatter
        from src.services import export_service
        from src.services import project_service
        from src.services.subtitle_document_service import SubtitleDocumentService
        panel = self.script_editor_panel
        panel.vm.update_blocks_cache(panel.virtual_list.get_blocks())
        blocks = [
            b for b in panel.vm.blocks
            if not b.is_metadata and not getattr(b, "is_header_metadata", False)
        ]
        has_range = in_ms is not None and out_ms is not None
        if origin_ms is None and rebase:
            if has_range:
                origin_ms = int(in_ms)
            elif block_indices is not None:
                starts = [b.start_ms for i, b in enumerate(blocks)
                          if i in block_indices and not getattr(b, "disabled", False)]
                origin_ms = min(starts) if starts else None
        if fmt in ("mms_json", "mms_json_compact"):
            import json
            compact = fmt == "mms_json_compact"
            media = self.media_studio.timeline_media_paths()
            payload = SubtitleDocumentService.export_mms_timings(
                blocks,
                audio_list=media,
                in_ms=in_ms if has_range else None,
                out_ms=out_ms if has_range else None,
                block_indices=block_indices,
                origin_ms=origin_ms,
                compact=compact,
            )
            if not payload["blocks"]:
                event_bus.notify.emit("warning", "Không có câu phụ đề hoạt động nào trong phạm vi này để xuất.", 2500)
                return False
            folder = self._project_export_dir(export_service.KIND_SUBTITLE) or (
                os.path.dirname(media[0]) if media else project_service.projects_root())
            name = re.sub(r'[<>:"/\\|?*]', " ", self.media_studio.timeline_sequence.name).strip() or "phu_de"
            if has_range:
                name += f"_{in_ms / 1000:.1f}s-{out_ms / 1000:.1f}s"
            elif block_indices is not None:
                name += f"_chon_{payload['block_count']}cau"
            if path is None:
                title = "Xuất mốc MMS (gọn, theo câu)" if compact else "Xuất mốc thời gian gốc MMS"
                default_name = f"{name}_mms_gon" if compact else f"{name}_mms"
                path, _ = QFileDialog.getSaveFileName(
                    self, title,
                    export_service.unique_target(folder, default_name, ".json"), "JSON (*.json)"
                )
                if not path:
                    return False
            try:
                with open(path, "w", encoding="utf-8") as f:
                    if compact:
                        json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
                    else:
                        json.dump(payload, f, ensure_ascii=False, indent=2)
            except OSError as ex:
                event_bus.notify.emit("error", f"Không ghi được tệp: {ex}", 3500)
                return False
            if compact:
                notify_text = (
                    f"Đã xuất bản gọn: {payload['block_count']} câu "
                    f"({payload['raw_mms_word_count']} từ MMS gốc trong vùng) ra {os.path.basename(path)}"
                )
                record_label = "Mốc MMS gọn (theo câu)"
            else:
                notify_text = (
                    f"Đã xuất {payload['block_count']} câu "
                    f"({payload['raw_mms_word_count']} từ MMS gốc) ra {os.path.basename(path)}"
                )
                record_label = "Mốc thời gian MMS (JSON)"
            event_bus.notify.emit("success", notify_text, 2800)
            self._record_export(path, export_service.KIND_SUBTITLE, record_label)
            return True

        word_srt = fmt == "srt_words"
        if word_srt:
            chunks, fallback_blocks = SubtitleDocumentService.export_word_chunks(
                blocks, in_ms if has_range else None, out_ms if has_range else None, block_indices, origin_ms)
        else:
            fallback_blocks = 0
            chunks = SubtitleDocumentService.export_chunks(
                blocks, in_ms if has_range else None, out_ms if has_range else None, block_indices, origin_ms)
        if not chunks:
            if word_srt:
                event_bus.notify.emit("warning", "Không có mốc từng từ nào trong phạm vi này để xuất.", 3000)
            else:
                event_bus.notify.emit("warning", "Không có câu phụ đề hoạt động nào trong phạm vi này để xuất.", 2500)
            return False
        media = self.media_studio.timeline_media_paths()
        folder = self._project_export_dir(export_service.KIND_SUBTITLE) or (
            os.path.dirname(media[0]) if media else project_service.projects_root())
        name = re.sub(r'[<>:"/\\|?*]', " ", self.media_studio.timeline_sequence.name).strip() or "phu_de"
        if in_ms is not None and out_ms is not None:
            name += f"_{in_ms / 1000:.1f}s-{out_ms / 1000:.1f}s"
        elif block_indices is not None:
            name += f"_chon_{len(block_indices) if word_srt else len(chunks)}cau"
        if path is None:
            if word_srt:
                dialog_title = "Xuất SRT từng từ (MMS)"
                default_name = f"{name}_mms_words"
                file_ext = ".srt"
                file_filter = "SRT (*.srt)"
            else:
                dialog_title = "Xuất phụ đề"
                default_name = name
                file_ext = f".{fmt}"
                file_filter = f"{fmt.upper()} (*.{fmt})"
            path, _ = QFileDialog.getSaveFileName(
                self, dialog_title, export_service.unique_target(folder, default_name, file_ext), file_filter)
            if not path:
                return False
        try:
            with open(path, "w", encoding="utf-8") as f:
                # Chỉ ghi các câu phụ đề: marker/ghi chú là dữ liệu biên tập của project, không chèn vào tệp phụ đề
                getattr(SubtitleFormatter, "to_srt" if word_srt else f"to_{fmt}")(f, chunks)
        except OSError as ex:
            event_bus.notify.emit("error", f"Không ghi được tệp: {ex}", 3500)
            return False
        if word_srt:
            if fallback_blocks:
                event_bus.notify.emit(
                    "warning",
                    f"Đã xuất {len(chunks)} cue (SRT từng từ) ra {os.path.basename(path)}; "
                    f"{fallback_blocks} câu không có mốc từng từ được giữ nguyên thành 1 cue.",
                    4500,
                )
            else:
                event_bus.notify.emit(
                    "success",
                    f"Đã xuất {len(chunks)} từ (SRT từng từ) ra {os.path.basename(path)}",
                    2500,
                )
            self._record_export(path, export_service.KIND_SUBTITLE, "SRT từng từ (MMS)")
        else:
            event_bus.notify.emit("success", f"Đã xuất {len(chunks)} câu ra {os.path.basename(path)}", 2500)
            self._record_export(path, export_service.KIND_SUBTITLE, f"Phụ đề {fmt.upper()}")
        return True

    def _region_generate_options(self):
        """Kiểm tra chung trước khi tạo phụ đề theo vùng; trả về ProcessingOptions hoặc None nếu không chạy được."""
        if self.task_manager.is_running:
            event_bus.notify.emit("warning", "Hệ thống đang xử lý. Vui lòng thử lại sau.", 2500)
            return None
        if self.script_editor_panel.vm.blocks and not self._editor_follows_timeline() and self.script_editor_panel.vm.is_dirty:
            event_bus.notify.emit("warning", "Kịch bản đang mở chưa lưu và không thuộc timeline này: lưu hoặc đóng trước khi tạo phụ đề vùng.", 4000)
            return None
        dynamic_config = self.dynamic_panel.get_config()
        model_key = dynamic_config.get("model_size") or dynamic_config.get("model_label")
        if not model_key or model_key in ("Chưa tìm thấy Model", "Chưa tìm thấy gói dữ liệu AI"):
            event_bus.notify.emit("error", "Vui lòng chọn Model AI trong Cài đặt!", 3000)
            return None
        dynamic_config["model_size"] = model_key
        dynamic_config["model_label"] = dynamic_config.get("model_label") or model_key
        dynamic_config["connect_outputs"] = False
        return ProcessingOptions.from_dict(dynamic_config)

    def _run_region_jobs(self, jobs: list, options, activity: str):
        """Cắt đoạn âm thanh từng vùng rồi nhận dạng; _finish_marked_regions ghép kết quả vào đúng vùng trên timeline."""
        from src.audio import media_io
        from src.services import timeline_mapping
        from src.ui.background import run_in_background

        def extract() -> list:
            for j in jobs:
                # Cắt kèm ngữ cảnh hai bên từ chính media của clip (xem SubtitleService._transcribe_keep); sát đầu/cuối
                # media thì bù phần bị cụt sang bên kia để tổng ngữ cảnh vẫn ~20s
                dur = media_io.get_accurate_audio_duration_ms(j["path"]) or (j["e"] + timeline_mapping.REGION_CONTEXT_MS)
                ps, pe = timeline_mapping.context_window(j["s"], j["e"], dur)
                j["lead"] = j["s"] - ps
                j["wav"] = media_io.extract_segment_to_wav(j["path"], ps, pe)
            return [j for j in jobs if j["wav"]]

        def on_extracted(ready: list):
            self._clear_activity()
            if not ready:
                event_bus.notify.emit("error", "Không cắt được đoạn âm thanh của các vùng đã đánh dấu.", 3000)
                return
            if self.task_manager.is_running:
                event_bus.notify.emit("warning", "Hệ thống đang xử lý. Vui lòng thử lại sau.", 2500)
                return
            self._region_jobs = ready
            self._set_activity_plan(
                self._build_transcription_plan(
                    f"Kế hoạch nhận dạng vùng ({len(ready)} đoạn)",
                    options,
                    files=[j["path"] for j in ready],
                    include_auto_rechunk=True,
                )
            )
            self._show_activity("Đang khởi chạy nhận dạng vùng đã chọn...", PROGRESS_BUSY)
            self.task_manager.start_processing(
                queue_snapshot=[{"path": j["wav"], "language": j["lang"],
                                 "keep_ms": [j["lead"], j["lead"] + j["e"] - j["s"]]} for j in ready],
                options=options, output_formats=["srt"], output_configs={})
            self._set_ui_running_lock(True)
            self._sync_primary_action_state()

        def on_failed(err: Exception):
            self._clear_activity()
            event_bus.notify.emit("error", f"Lỗi cắt âm thanh: {err}", 3000)

        self._set_activity_plan(
            self._build_transcription_plan(
                f"Kế hoạch nhận dạng vùng ({len(jobs)} đoạn)",
                options,
                files=[j["path"] for j in jobs],
                include_auto_rechunk=True,
            )
        )
        self._show_activity(activity, PROGRESS_BUSY)
        run_in_background(extract, on_extracted, on_failed)

    def _finish_marked_regions(self, jobs: list, outputs: list[str], cancelled: bool):
        """Ghép phụ đề của từng vùng vào timeline (thay câu cũ trong vùng), dọn file tạm."""
        from src.processors.subtitle_formatter import SubtitleFormatter
        from src.core.types import SubtitleBlock, shift_words
        from src.services import timeline_mapping, word_timing_store
        by_root = {os.path.splitext(os.path.basename(o))[0]: o for o in outputs}
        new_blocks, ranges = [], []
        for j in jobs:
            out = by_root.get(os.path.splitext(os.path.basename(j["wav"]))[0])
            if out and not cancelled:
                try:
                    with open(out, "r", encoding="utf-8-sig") as f:
                        raw = SubtitleFormatter.parse_srt(f.read()) or []
                    source = AssetService.clean_unicode_path(j["path"])
                    parsed_wav_blocks = [
                        b for b in (SubtitleBlock.from_dict(d) for d in raw)
                        if not b.is_metadata and not getattr(b, "is_header_metadata", False)
                    ]
                    # Gom mốc từng từ (MMS/Whisper) đã tạo trên WAV tạm trước khi xoá WAV tạm để cập nhật vào cache clip gốc
                    attached_wav = word_timing_store.attach_words(parsed_wav_blocks, j["wav"]) if j.get("wav") else parsed_wav_blocks
                    clip_local_cache_blocks = []
                    lead_ms = float(j.get("lead", 0) or 0)
                    speed = max(0.25, float(j.get("speed", 1.0) or 1.0))
                    clip_shift_sec = (float(j.get("s", 0) or 0) - lead_ms) / 1000.0
                    tl_shift_sec = (float(j.get("g1", 0) or 0) - lead_ms / speed) / 1000.0
                    for b in attached_wav:
                        # Giờ trong đoạn cắt (gồm ngữ cảnh phía trước dài "lead") -> giờ timeline (dời theo vùng, co giãn
                        # theo tốc độ clip); không tràn khỏi vùng
                        s, e = timeline_mapping.region_result_to_timeline(j, b.start_ms, b.end_ms)
                        if e > s:
                            tl_words = shift_words(b.words, tl_shift_sec, speed) if b.words else None
                            w_src = getattr(b, "words_source", "") if tl_words else ""
                            new_blocks.append(
                                SubtitleBlock.from_seconds(
                                    s / 1000.0, e / 1000.0, b.text,
                                    words=tl_words, source=source, words_source=w_src,
                                )
                            )
                            if b.words:
                                loc_words = shift_words(b.words, clip_shift_sec, 1.0)
                                clip_local_cache_blocks.append(
                                    SubtitleBlock.from_seconds(
                                        max(0.0, b.start_ms / 1000.0 + clip_shift_sec),
                                        max(0.05, b.end_ms / 1000.0 + clip_shift_sec),
                                        b.text, words=loc_words, source=source, words_source=w_src,
                                    )
                                )
                    if clip_local_cache_blocks and source and os.path.exists(source):
                        cache_src = "mms" if any(b.words_source == "mms" for b in clip_local_cache_blocks) else "whisper"
                        word_timing_store.update_range(source, clip_local_cache_blocks, source=cache_src)
                    ranges.append((j["g1"], j["g2"]))
                except Exception as ex:
                    event_bus.notify.emit("error", f"Không đọc được phụ đề vùng {j['s'] / 1000:.1f}s: {ex}", 3000)
            if j.get("wav"):
                word_timing_store.remove(j["wav"])
            for p in (j["wav"], out):
                if p and os.path.exists(p):
                    os.remove(p)
        if cancelled:
            event_bus.notify.emit("warning", "Đã dừng tạo phụ đề các vùng.", 3000)
            return
        if not ranges:
            event_bus.notify.emit("warning", "AI không trả về kết quả cho vùng đã chọn.", 3000)
            return
        if not self._editor_follows_timeline():
            self._load_timeline_captions([], force=True)  # Kịch bản đang mở không phải của timeline: nạp kịch bản timeline trước
        if self.script_editor_panel.vm.blocks and not self._editor_follows_timeline():
            event_bus.notify.emit("warning", "Kịch bản đang mở không thuộc timeline này: chưa ghép phụ đề vùng.", 4000)
            return
        if not self.script_editor_panel.vm.blocks:
            self._set_editor_sources(self.media_studio.timeline_media_paths())
        self.script_editor_panel.vm.replace_blocks_in_ranges(ranges, new_blocks)
        self.timeline_history.sync_base()
        self._update_progress("Hoàn tất.", 100)
        event_bus.notify.emit("success", f"Đã tạo {len(new_blocks)} câu thoại cho {len(ranges)} vùng, phần còn lại giữ nguyên.", 3500)
        self.show_workspace()
        self._focus_script_editor()
        self._sync_splitter_sizes()
        vm_blocks = self.script_editor_panel.vm.blocks
        inserted_indices = {
            i for i, b in enumerate(vm_blocks)
            if not getattr(b, "is_metadata", False)
            and not getattr(b, "is_header_metadata", False)
            and any(int(b.end_ms) > g1 and int(b.start_ms) < g2 for g1, g2 in ranges)
        }
        if inserted_indices:
            rechunk_started = self._auto_rechunk_after_generate(
                target_indices=inserted_indices,
                scope_label="vùng vừa tạo",
            )
            self._schedule_auto_spellcheck_after_generate(rechunk_started=rechunk_started, ranges=ranges)

    def _handle_regenerate_request(self, start_ms: int, end_ms: int):
        if self.task_manager.is_running:
            event_bus.notify.emit("warning", "Hệ thống đang xử lý. Vui lòng thử lại sau.", 2500)
            return
            
        active_audios = self.script_editor_panel.active_audio_files
        if not active_audios:
            active_audios = self.script_editor_panel.vm.active_audio_files
        
        if not active_audios:
            event_bus.notify.emit("warning", "Chưa có audio nguồn để trích xuất.", 2500)
            return
            
        sources = [p for p in active_audios if os.path.exists(p)]
        if len(sources) != len(active_audios):
            event_bus.notify.emit("error", "Không tìm thấy file audio gốc.", 2500)
            return

        # Kiểm tra model TRƯỚC khi tốn công cắt âm thanh
        dynamic_config = self.dynamic_panel.get_config()
        model_key = dynamic_config.get("model_size") or dynamic_config.get("model_label")
        if not model_key or model_key in ("Chưa tìm thấy Model", "Chưa tìm thấy gói dữ liệu AI"):
            event_bus.notify.emit("error", "Vui lòng chọn Model AI trong Cài đặt!", 3000)
            return
        dynamic_config["model_size"] = model_key
        dynamic_config["model_label"] = dynamic_config.get("model_label") or model_key
        dynamic_config["connect_outputs"] = False
        options = ProcessingOptions.from_dict(dynamic_config)

        from src.audio import media_io
        from src.ui.background import run_in_background

        windows = AssetService.clip_windows(sources)

        def extract() -> str:
            # Mốc thời gian nằm trên timeline (clip có thể đổi chỗ/có khoảng trống): cắt từ âm thanh dựng theo vị trí clip
            if len(windows) == 1 and AssetService.is_identity_window(windows[0]):
                source = sources[0]
            else:
                # durationSec là độ dài đoạn nguồn: thời lượng trên timeline nhân lại tốc độ
                source = media_io.render_timeline_clips_to_wav([
                    {"mediaPath": p, "startSec": s / 1000.0, "durationSec": d * speed / 1000.0, "inSec": 0.0, "speed": speed}
                    for p, s, d, speed in windows])
            return media_io.extract_segment_to_wav(source, start_ms, end_ms)

        def on_extracted(segment_wav: str):
            self._clear_activity()
            if not segment_wav:
                event_bus.notify.emit("error", "Không cắt được đoạn âm thanh cần nhận dạng lại.", 3000)
                return
            if self.task_manager.is_running:
                event_bus.notify.emit("warning", "Hệ thống đang xử lý. Vui lòng thử lại sau.", 2500)
                return
            self._is_regenerating = True
            self._regen_start_ms = start_ms
            self._regen_end_ms = end_ms
            self._regen_temp_file = segment_wav
            self._set_activity_plan(
                self._build_transcription_plan(
                    f"Kế hoạch nhận dạng lại đoạn ({start_ms / 1000:.1f}s – {end_ms / 1000:.1f}s)",
                    options,
                    files=None,
                    include_auto_rechunk=False,
                )
            )
            self._show_activity("Đang nhận dạng lại đoạn đã chọn...", PROGRESS_BUSY)
            self.task_manager.start_processing(
                queue_snapshot=[segment_wav],
                options=options,
                output_formats=["srt"],
                output_configs={}
            )
            self._set_ui_running_lock(True)
            self._sync_primary_action_state()

        def on_failed(err: Exception):
            self._clear_activity()
            event_bus.notify.emit("error", f"Lỗi cắt âm thanh: {err}", 3000)

        self._set_activity_plan(
            self._build_transcription_plan(
                f"Kế hoạch nhận dạng lại đoạn ({start_ms / 1000:.1f}s – {end_ms / 1000:.1f}s)",
                options,
                files=None,
                include_auto_rechunk=False,
            )
        )
        self._show_activity("Đang cắt đoạn âm thanh cần nhận dạng lại...", PROGRESS_BUSY)
        run_in_background(extract, on_extracted, on_failed)

    def _execute_start_processing(self, paths: list[str] | None = None):
        if self.queue_manager.is_empty():
            self._clear_activity()
            self._sync_primary_action_state()
            event_bus.notify.emit("warning", "Hàng đợi đang trống. Vui lòng thêm tệp âm thanh!", 2500)
            return

        ordered_queue = [{"path": p} for p in paths] if paths else self.queue_panel.get_ordered_audio_paths(only_selected=True)
        if not ordered_queue:
            self._sync_primary_action_state()
            event_bus.notify.emit("warning", "Chọn ít nhất một clip trong Media Pool để trích xuất!", 3000)
            return
        tree = self.queue_panel.tree_widget
        for it in ordered_queue:
            lang = tree.get_language(it["path"])
            if lang:
                it["language"] = lang  # Ngôn ngữ đánh dấu riêng (chuột phải > Ngôn ngữ của clip)
            regions = tree.get_language_regions(it["path"])
            if regions:
                it["language_regions"] = regions  # Vùng In/Out đánh dấu ngôn ngữ (giờ của media)

        dynamic_config = self.dynamic_panel.get_config()
        model_key = dynamic_config.get("model_size") or dynamic_config.get("model_label")
        if not model_key or model_key in ("Chưa tìm thấy Model", "Chưa tìm thấy gói dữ liệu AI"):
            self._sync_primary_action_state()
            event_bus.notify.emit("error", "Vui lòng chọn Model AI trong Cài đặt!", 3000)
            self._toggle_config_overlay()
            return

        dynamic_config["model_size"] = model_key
        dynamic_config["model_label"] = dynamic_config.get("model_label") or model_key
        output_formats = dynamic_config.get("output_formats") or [dynamic_config.get("output_format", "srt")]

        self.queue_panel.reset_all_status()
        options = ProcessingOptions.from_dict(dynamic_config)
        self._run_paths = [it["path"] for it in ordered_queue]

        self._set_activity_plan(
            self._build_transcription_plan(
                f"Kế hoạch trích xuất phụ đề ({len(ordered_queue)} tệp)",
                options,
                files=self._run_paths,
                include_auto_rechunk=True,
            )
        )
        self._show_activity("Đang khởi chạy tiến trình trích xuất phụ đề...", PROGRESS_BUSY)

        self.task_manager.start_processing(
            queue_snapshot=ordered_queue,
            options=options,
            output_formats=output_formats,
            output_configs=self.queue_manager.get_overrides()
        )
        self._set_ui_running_lock(True)
        self._sync_primary_action_state()

    def _build_transcription_plan(
        self,
        title: str,
        options: ProcessingOptions,
        files: list[str] | None = None,
        *,
        include_auto_rechunk: bool = True,
    ) -> ExecutionPlan:
        """Dựng kế hoạch thực thi trừu tượng cấp cao để hiển thị khi hover vào thanh tiến trình."""
        from src.core.system_settings import SystemSettingsManager
        from src.engines.base_engine import BaseCTranslate2Engine

        steps: list[tuple[str, str]] = [("prep", "Chuẩn bị & giải mã âm thanh")]
        if getattr(options, "vad_filter", False) or getattr(options, "auto_vad_language", False):
            steps.append(("vad", "Lọc tạp âm & phân tách đoạn thoại"))
        if getattr(options, "auto_vad_language", False) or getattr(options, "multilingual", False) or not getattr(options, "language_code", None):
            steps.append(("lang", "Nhận diện ngôn ngữ tự động"))
        steps.append(("asr", "Nhận dạng giọng nói sang văn bản"))
        if getattr(options, "forced_alignment", False):
            steps.append(("align", "Căn chỉnh mốc thời gian từng từ"))
        if include_auto_rechunk and getattr(SystemSettingsManager().settings, "auto_rechunk_after_generate", True):
            steps.append(("rechunk", "Chia lại câu & tối ưu hiển thị"))
        steps.append(("export", "Hoàn tất & đồng bộ lên Timeline"))

        req_dev = (getattr(options, "device", "auto") or "auto").strip().lower()
        use_gpu = req_dev != "cpu" and BaseCTranslate2Engine.is_cuda_available()
        dev_txt = "GPU tăng tốc" if use_gpu else "CPU"
        if getattr(options, "auto_vad_language", False):
            lang_txt = "Đa ngôn ngữ (phân vùng)"
        elif getattr(options, "multilingual", False):
            lang_txt = "Đa ngôn ngữ (quét đoạn)"
        elif getattr(options, "language_code", None):
            lang_txt = str(options.language_code).upper()
        else:
            lang_txt = "Tự động nhận diện"

        return ExecutionPlan(
            title=title,
            steps=steps,
            meta=[("Thiết bị", dev_txt), ("Ngôn ngữ", lang_txt)],
            files=files,
        )

    def _set_activity_plan(self, plan: ExecutionPlan | None):
        self._active_plan = plan
        for footer in self._footers:
            footer.set_execution_plan(plan)

    def _on_notify(self, level: str, message: str, duration_ms: int = 3000):
        # duration 0 = trạng thái "đang làm" kéo dài: hiện ở chân trang thay vì toast không tự tắt
        if duration_ms <= 0:
            self._show_activity(message, None)
            return
        from src.core.system_settings import SystemSettingsManager
        if level in ("info", "success") and not SystemSettingsManager().settings.show_info_toasts:
            return
        self.toast_manager.show_toast(level, message, duration_ms)

    def _show_activity(self, message: str, progress: int | None = None):
        if getattr(self, "_active_plan", None) is not None:
            self._active_plan.advance_from_message(message, progress)
        # Hiện ở chân MỌI trang: người dùng chuyển trang khi đang chạy vẫn thấy tiến trình
        for footer in self._footers:
            footer.set_activity(message, progress)

    def _on_activity(self, message: str, progress: int):
        if message:
            self._show_activity(message, progress)
        else:
            self._clear_activity()

    def _clear_activity(self):
        self._active_plan = None
        for footer in self._footers:
            footer.clear_activity()

    def _update_progress(self, msg, val=None):
        self._show_activity(msg, int(val) if val is not None else PROGRESS_BUSY)

    def _on_file_status(self, audio_path: str, status_code: str, detail: str | None):
        self.queue_panel.set_file_status(audio_path, status_code, detail)
        if getattr(self, "_active_plan", None) is not None:
            self._active_plan.update_file_status(audio_path, status_code)
            for footer in self._footers:
                footer.refresh_plan_tooltip()

    def _set_ui_running_lock(self, is_running: bool):
        if hasattr(self.dynamic_panel, "set_running_state"):
            self.dynamic_panel.set_running_state(is_running)
        self.queue_panel.set_running_lock(is_running)
        if hasattr(self, "media_studio") and self.media_studio:
            self.media_studio.set_timeline_edit_locked(
                is_running,
                "Đang tạo phụ đề — tạm khoá chỉnh sửa timeline cho đến khi hoàn tất.",
            )

    def _on_dispatch_to_caption(self, paths: list[str]):
        if not paths:
            return
        self._set_timeline_media(paths)
        self._focus_script_editor()

    def _on_dispatch_to_audio(self, paths: list[str]):
        if not paths:
            return
        self.show_workspace()
        self._show_page(2)
        if os.path.exists(paths[0]):
            self._set_timeline_media([paths[0]])

    def _sync_script_to_autoedit(self):
        """Đồng bộ kịch bản thời gian thực từ ScriptEditorViewModel sang AutoEditPanel."""
        media_paths, raw_srt = self._resolve_active_media_and_script()
        if hasattr(self, "auto_edit_panel"):
            self.auto_edit_panel.set_active_media(media_paths, raw_srt)

    def _on_dispatch_to_autoedit(self, paths: list[str], srt_text: str = ""):
        if not paths:
            return
        self.show_workspace()
        self._show_page(3)
        clean_paths = [AssetService.clean_unicode_path(p) for p in paths if os.path.exists(AssetService.clean_unicode_path(p))]

        final_srt = srt_text
        if not final_srt.strip():
            # Ưu tiên lấy kịch bản đang biên tập trên giao diện trước khi fallback đọc đĩa
            _, final_srt = self._resolve_active_media_and_script()

        if hasattr(self, "auto_edit_panel"):
            self.auto_edit_panel.set_active_media(clean_paths, final_srt)

    def _action_transition_to_autoedit(self):
        media_paths, raw_srt = self._resolve_active_media_and_script()
        if self._timeline_has_gaps():
            # Dựng phim vẫn ghép media nối đuôi: khoảng trống trên timeline làm phụ đề lệch về trước
            event_bus.notify.emit("warning", "Timeline có khoảng trống giữa các clip: tab Dựng phim chưa hỗ trợ, phụ đề sẽ lệch.", 4500)
        self.auto_edit_panel.set_active_media(media_paths, raw_srt)
        self._show_page(3)

    def _resolve_active_media_and_script(self) -> tuple[list[str], str]:
        # Media của sequence đang mở (track A1, theo thời gian); chưa có thì clip đang chọn, rồi toàn bộ Media Pool
        timeline_paths = self.media_studio.timeline_media_paths()
        ordered = ([{"path": p} for p in timeline_paths] or self.queue_panel.get_ordered_audio_paths(only_selected=True)
                   or self.queue_panel.get_ordered_audio_paths())
        media_paths = [AssetService.clean_unicode_path(it["path"] if isinstance(it, dict) else str(it)) for it in ordered]
        media_paths = [p for p in media_paths if os.path.exists(p)]

        # Ép đồng bộ dữ liệu UI mới nhất xuống ViewModel trước khi lấy để đảm bảo Auto Edit dùng đúng bản nháp
        if hasattr(self, "script_editor_panel") and self.script_editor_panel.editor_stack.currentIndex() == 0:
            self.script_editor_panel.vm.update_blocks_cache(self.script_editor_panel.virtual_list.get_blocks())

        # Single Source of Truth: Ưu tiên tuyệt đối kịch bản đang hiển thị/chỉnh sửa trong ScriptEditorViewModel (bỏ qua khối bị tắt)
        blocks = [
            b for b in self.script_editor_panel.vm.blocks
            if not getattr(b, "is_header_metadata", False) and not b.is_metadata and not getattr(b, "disabled", False)
        ]
        raw_srt = ""
        if not blocks and len(media_paths) > 0:
            # Chỉ đọc đĩa khi ScriptEditor hoàn toàn chưa nạp dữ liệu nào
            _, full_merged_blocks, _, _ = AssetService.prepare_captions_for_editing(
                media_paths, self.queue_manager.get_overrides()
            )
            if full_merged_blocks:
                blocks = full_merged_blocks

        if blocks:
            srt_lines = []
            for i, b in enumerate(blocks, 1):
                srt_lines.append(f"{i}\n{b.start} --> {b.end}\n{b.text.strip()}\n")
            raw_srt = "\n".join(srt_lines)
        return media_paths, raw_srt

    def _open_output_dir(self):
        if self.last_output_dir and os.path.exists(self.last_output_dir):
            open_directory(self.last_output_dir)

    def _on_worker_error(self, err_msg: str):
        # Lỗi giữa chừng khi tạo phụ đề vùng: bỏ danh sách vùng để lần trích xuất sau không bị ghép nhầm
        jobs, self._region_jobs = getattr(self, "_region_jobs", None), None
        for j in jobs or []:
            if os.path.exists(j["wav"]):
                os.remove(j["wav"])
        self._set_ui_running_lock(False)
        self._clear_activity()
        self._sync_primary_action_state()
        QMessageBox.critical(self, "Lỗi", err_msg)

    def eventFilter(self, watched, event):
        etype = event.type()
        if watched is getattr(self, "_side_handle", None):
            if etype == QEvent.MouseButtonRelease:
                QTimer.singleShot(0, self._normalize_side_panel)
            return super().eventFilter(watched, event)
        if etype not in (QEvent.ShortcutOverride, QEvent.KeyPress):
            return super().eventFilter(watched, event)

        # Không chặn phím khi menu ngữ cảnh / menu bar hoặc hộp thoại modal đang mở
        if QApplication.activePopupWidget() is not None or QApplication.activeModalWidget() is not None:
            return super().eventFilter(watched, event)

        video_preview = getattr(getattr(self, "media_studio", None), "video_preview", None)
        is_fullscreen = bool(video_preview and getattr(video_preview, "_is_fullscreen", False))
        active_win = QApplication.activeWindow()
        if active_win is not self and not (is_fullscreen and active_win is video_preview):
            return super().eventFilter(watched, event)

        key = event.key()
        mods = clean_modifiers(event.modifiers())
        is_typing = is_typing_in_text_input()

        if key == Qt.Key_Escape and not event.isAutoRepeat():
            if is_fullscreen:
                if etype == QEvent.ShortcutOverride:
                    event.accept()
                    return True
                video_preview.toggle_fullscreen()
                event.accept()
                return True
            if self._settings_open and not is_typing:
                if etype == QEvent.ShortcutOverride:
                    event.accept()
                    return True
                self._cancel_settings()
                event.accept()
                return True
            return super().eventFilter(watched, event)

        if self._settings_open:
            return super().eventFilter(watched, event)

        dispatcher = getattr(self, "_shortcut_dispatcher", None)
        if dispatcher is not None:
            media_loaded = bool(hasattr(self, "media_studio") and self.media_studio and self.media_studio.is_loaded)
            if dispatcher.handle_event(
                event,
                is_typing=is_typing,
                media_loaded=media_loaded,
                is_fullscreen=is_fullscreen,
            ):
                return True

        return super().eventFilter(watched, event)

    def _toggle_system_xray(self):
        """Context-Aware UI Inspector (Kích hoạt toàn cục bằng Ctrl+Alt+D)"""
        if not hasattr(self, '_xray_enabled'):
            self._xray_enabled = False
            self._xray_target_panel = None
            self._xray_original_css = ""
            self._xray_tooltips = {}

        if self._xray_enabled:
            # Tắt X-Ray
            if self._xray_target_panel:
                self._xray_target_panel.setStyleSheet(self._xray_original_css)
                for w in self._xray_target_panel.findChildren(QWidget):
                    w.setToolTip(self._xray_tooltips.get(id(w), ""))
            self._xray_enabled = False
            event_bus.notify.emit("info", "🛠 X-Ray Inspector: ĐÃ TẮT", 1500)
            return

        # Bật X-Ray: Chọn đúng Panel theo ngữ cảnh
        self._xray_enabled = True
        idx = self._get_effective_tab_index()
        if idx == 0:
            self._xray_target_panel = self.queue_panel
            panel_name = "File Queue"
        elif idx == 1:
            self._xray_target_panel = self.script_editor_panel
            panel_name = "Script Editor"
        elif idx == 2:
            self._xray_target_panel = self.audio_panel
            panel_name = "Audio Studio"
        elif idx == 3:
            self._xray_target_panel = self.auto_edit_panel
            panel_name = "Auto Edit"
        else:
            return

        self._xray_original_css = self._xray_target_panel.styleSheet()
        self._xray_tooltips.clear()
        
        self._xray_target_panel.setStyleSheet(self._xray_original_css + """
            QWidget { border: 1px solid rgba(255, 0, 0, 0.4); }
            QPushButton { border: 1px solid rgba(0, 255, 0, 0.8); background-color: rgba(0, 255, 0, 0.1); }
            QComboBox, QSpinBox, QDoubleSpinBox, QLineEdit { border: 1px solid rgba(0, 0, 255, 0.8); background-color: rgba(0, 0, 255, 0.1); }
            QLabel { border: 1px dashed rgba(255, 0, 255, 0.5); background-color: transparent; }
        """)
        
        for w in self._xray_target_panel.findChildren(QWidget):
            self._xray_tooltips[id(w)] = w.toolTip()
            geom = w.geometry()
            cname = w.__class__.__name__
            oname = w.objectName() or 'None'
            pname = w.parentWidget().objectName() if w.parentWidget() else 'Root'
            w.setToolTip(f"[{cname}]\nID: {oname}\nParent: {pname}\nSize: {geom.width()} x {geom.height()}\nPos: ({geom.x()}, {geom.y()})")
            
        event_bus.notify.emit("success", f"🛠 X-Ray BẬT [{panel_name}] (Di chuột xem thông số)", 3000)

    def _jump_timeline_edge(self, to_end: bool):
        """Shift+1 / Shift+3: ưu tiên nhảy tới Mark In / Mark Out nếu đang tồn tại; không thì về đầu / cuối timeline."""
        canvas = self.media_studio.audio_station.timeline_canvas
        if not to_end:
            if canvas.mark_in is not None:
                self._safe_media_seek(int(canvas.mark_in), "Điểm In")
                return
            self._safe_media_seek(0, "Đầu timeline")
            return
        if canvas.mark_out is not None:
            self._safe_media_seek(int(canvas.mark_out), "Điểm Out")
            return
        self._safe_media_seek(-1, "Cuối timeline")

    def _safe_media_seek(self, target_ms: int, msg: str):
        if target_ms == -1:
            target_ms = getattr(self.media_studio.audio_station.audio_engine, "real_duration_ms", 0)
        self.media_studio.seek(target_ms)
        event_bus.notify.emit("info", msg, 1000)

    def _jump_subtitle_boundary(self, direction: str):
        """Ctrl+1 / Ctrl+3: nhảy tới mốc đầu/cuối khối phụ đề trước/sau playhead trên C1."""
        station = self.media_studio.audio_station
        # Đang phát thì dừng trước rồi mới nhảy: seek giữa lúc phát làm kim giật (vị trí engine trễ hơn kim đang
        # chạy) rồi chạy tiếp, người dùng không kịp tinh chỉnh tại mốc
        station.pause()
        target = station.timeline_canvas.adjacent_boundary(direction)
        if target is None:
            event_bus.notify.emit("info", "Đã ở đầu timeline." if direction == "prev" else "Đã ở cuối timeline.", 1000)
            return
        self.media_studio.seek(target)
        label = "trước" if direction == "prev" else "sau"
        event_bus.notify.emit("info", f"Mốc cắt {label}: {target / 1000.0:.2f}s", 1000)

    def _jump_marker(self, direction: str):
        """Shift+M / Ctrl+Shift+M: dừng phát rồi tới đầu marker sau / trước (như Ctrl+1 / Ctrl+3)."""
        station = self.media_studio.audio_station
        station.pause()
        target = station.timeline_canvas.adjacent_marker(direction)
        if target is None:
            event_bus.notify.emit("info", "Không còn marker phía sau." if direction == "next" else "Không còn marker phía trước.", 1200)
            return
        self.media_studio.seek(target)

    def _timeline_trim(self, op):
        """Q/E/W: trim khối phụ đề theo playhead; không làm được gì thì báo lý do ngắn."""
        msg = op(self.media_studio.audio_station.timeline_canvas)
        if msg:
            event_bus.notify.emit("info", msg, 2000)

    def _safe_razor_cut(self):
        if self._is_ai_busy():
            event_bus.notify.emit("warning", "Đang xử lý AI — không thể cắt khối phụ đề lúc này.", 2500)
            return
        if hasattr(self, "script_editor_panel") and self.script_editor_panel.vm.blocks:
            self.script_editor_panel._action_cut_at_playhead()

    def _check_updates_on_startup(self):
        """Kiểm tra bản cập nhật mới từ GitHub Releases ở luồng nền khi mở app (lỗi mạng bỏ qua im lặng)."""
        # Test/headless: không gọi mạng (thread SSL sống dài dễ đụng lúc teardown -> crash heap trên Windows)
        if os.environ.get("STT_NO_UPDATE_CHECK"):
            return
        from src.ui.components.update_controller import UpdateController
        UpdateController().check_updates(self, silent=True)

    def _ensure_default_models_on_startup(self) -> None:
        """Tự động kiểm tra và tải các model mặc định bị thiếu trên luồng nền khi khởi động."""
        if os.environ.get("PYTEST_CURRENT_TEST") or os.environ.get("STT_NO_AUTO_MODEL_SETUP"):
            return
        from src.engines import model_manager as mm

        pending = mm.pending_default_checkpoint_models(models_dir=self.paths.model_dir)
        if not pending:
            return
        event_bus.notify.emit(
            "info",
            f"Đang tự động cài {len(pending)} model mặc định ở luồng nền...",
            4000,
        )
        cancel_ev = self._default_setup_cancel
        models_dir = self.paths.model_dir

        def _worker() -> None:
            summary = mm.ensure_default_checkpoint_models(models_dir=models_dir, cancel_event=cancel_ev)
            if cancel_ev.is_set():
                return
            try:
                self._default_models_setup_done.emit(summary)
            except RuntimeError:
                pass

        threading.Thread(target=_worker, name="default-models-setup", daemon=True).start()

    def _on_default_models_setup_done(self, summary: object) -> None:
        """Làm mới danh sách model và báo kết quả trên luồng giao diện sau khi tải xong model mặc định."""
        if self._default_setup_cancel.is_set() or not isinstance(summary, dict):
            return
        downloaded = list(summary.get("downloaded") or [])
        failed = list(summary.get("failed") or [])
        if downloaded:
            panel = getattr(self, "whisper_panel", None)
            if panel is not None and hasattr(panel, "_on_stt_download_state_changed"):
                panel._on_stt_download_state_changed()
            self.available_models = self.task_manager.get_available_models()
            event_bus.notify.emit("success", f"Đã cài xong {len(downloaded)} model mặc định.", 4000)
        if failed:
            event_bus.notify.emit(
                "warning",
                f"Còn {len(failed)} model mặc định chưa tải được (kiểm tra mạng rồi mở lại Cài đặt).",
                5000,
            )

    def hideEvent(self, event):
        # Ẩn/thu nhỏ cửa sổ giữa lúc panel đang trượt: chốt luôn trạng thái đích, không giữ nhịp 8ms vô ích
        self._snap_side_morph()
        super().hideEvent(event)

    def closeEvent(self, event):
        if self.task_manager.is_running:
            from src.ui.components.themed_confirm_dialog import ThemedConfirmDialog
            ok = ThemedConfirmDialog.ask_confirm(
                self,
                title="Tiến trình AI đang chạy",
                message="Hệ thống đang trích xuất phụ đề. Thoát ứng dụng ngay bây giờ sẽ hủy tiến trình hiện tại.",
                icon_name="stop",
                tone="danger",
                primary_text="Vẫn thoát",
                cancel_text="Tiếp tục chạy",
            )
            if not ok:
                event.ignore()
                return
        if not self._confirm_leave_project(exiting=True):
            event.ignore()
            return
        QApplication.instance().removeEventFilter(self)
        self._default_setup_cancel.set()
        try:
            self._default_models_setup_done.disconnect(self._on_default_models_setup_done)
        except (RuntimeError, TypeError):
            pass
        if self._translator is not None:
            self._translator.cancel()
        local_llm = sys.modules.get("src.services.local_llm")  # chưa từng dùng thì không cần nạp
        if local_llm is not None:
            local_llm.stop()
        self.task_manager.clear_memory()
        self._snap_side_morph()        # Đóng giữa lúc trượt: chốt trạng thái đích trước
        self._dispose_side_morph()    # Rồi dừng + tháo slot animation trước khi hủy widget
        event.accept()
