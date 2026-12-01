# -*- coding: utf-8 -*-
import json
from typing import Any
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QLabel,
    QFrame, QMessageBox, QApplication, QScrollArea, QSizePolicy
)
from src.ui.icons import get_icon
from src.ui.components.panel_footer import PanelFooter
from src.ui.panels.base_panel import BaseConfigPanel
from src.core.event_bus import event_bus
from src.services.autoedit import config
from src.services.autoedit.service import AutoEditService
from src.ui.panels.autoedit.widgets import EventsInputDialog
from src.ui.panels.autoedit.sections import (
    ProjectModuleSection, CutModuleSection, ZoomModuleSection, FramingModuleSection,
    AIDirectorModuleSection, StickersModuleSection,
    BackgroundModuleSection, MusicModuleSection, SfxModuleSection
)


class AutoEditStudioPanel(BaseConfigPanel):
    def _setup_control(self, widget):
        return self.setup_control(widget)

    def _create_form_layout(self):
        lay = self.create_form_layout()
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setVerticalSpacing(12)
        lay.setHorizontalSpacing(12)
        return lay

    def __init__(self, base_dir=None, ai_chat_panel=None, parent=None):
        super().__init__(parent)
        self.base_dir = base_dir
        self.ai_chat_panel = ai_chat_panel

        from src.ui.viewmodels.auto_edit_vm import AutoEditViewModel
        self.vm = AutoEditViewModel(self)
        self.vm.media_status_updated.connect(self._on_media_status_updated)
        self.vm.events_updated.connect(self._on_events_updated)

        self._recompute_timer = QTimer(self)
        self._recompute_timer.setSingleShot(True)
        self._recompute_timer.setInterval(250)
        self._recompute_timer.timeout.connect(self._do_recompute)

        self._build_ui()
        self.refresh_asset_lists()

    def get_config(self) -> dict:
        return self.get_runtime_settings()

    def _build_ui(self):
        # Nút icon dùng style chung QPushButton#actionBtn trong theme.py

        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        self.scroll_area = QScrollArea(self)
        self.scroll_area.setObjectName("autoEditScrollArea")
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.NoFrame)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll_area.setStyleSheet("QWidget#qt_scrollarea_viewport { border-bottom-left-radius: 8px; border-bottom-right-radius: 8px; }")

        self.content_widget = QWidget()
        self.content_widget.setObjectName("scrollContent")
        self.content_widget.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Maximum)
        self.layout_content = QVBoxLayout(self.content_widget)
        self.layout_content.setContentsMargins(0, 0, 0, 16)
        self.layout_content.setSpacing(0)

        self.sec_project = ProjectModuleSection(self._setup_control, self._create_form_layout, self)
        self.sec_project.changed.connect(lambda: self.trigger_recompute(immediate=False))
        self.layout_content.addWidget(self.sec_project.card)

        self.sec_cut = CutModuleSection(self._setup_control, self._create_form_layout, self)
        self.sec_cut.changed.connect(lambda: self.trigger_recompute(immediate=False))
        self.layout_content.addWidget(self.sec_cut.card)

        self.sec_zoom = ZoomModuleSection(self._setup_control, self._create_form_layout, self)
        self.sec_zoom.changed.connect(lambda: self.trigger_recompute(immediate=False))
        self.layout_content.addWidget(self.sec_zoom.card)

        self.sec_framing = FramingModuleSection(self._setup_control, self._create_form_layout, self)
        self.sec_framing.changed.connect(lambda: self.trigger_recompute(immediate=False))
        self.layout_content.addWidget(self.sec_framing.card)

        self.sec_ai = AIDirectorModuleSection(self._setup_control, self._create_form_layout, self)
        self.sec_ai.prompt_requested.connect(self._action_request_ai_prompt)
        self.sec_ai.edit_events_requested.connect(self._open_events_dialog)
        self.sec_ai.clear_events_requested.connect(self._clear_events)
        self.layout_content.addWidget(self.sec_ai.card)

        self.sec_stickers = StickersModuleSection(self._setup_control, self._create_form_layout, self)
        self.sec_stickers.changed.connect(lambda: self.trigger_recompute(immediate=False))
        self.layout_content.addWidget(self.sec_stickers.card)

        self.sec_bg = BackgroundModuleSection(self._setup_control, self._create_form_layout, self)
        self.sec_bg.changed.connect(lambda: self.trigger_recompute(immediate=False))
        self.layout_content.addWidget(self.sec_bg.card)

        self.sec_music = MusicModuleSection(self._setup_control, self._create_form_layout, self)
        self.sec_music.changed.connect(lambda: self.trigger_recompute(immediate=False))
        self.layout_content.addWidget(self.sec_music.card)

        self.sec_sfx = SfxModuleSection(self._setup_control, self._create_form_layout, self)
        self.sec_sfx.changed.connect(lambda: self.trigger_recompute(immediate=False))
        self.layout_content.addWidget(self.sec_sfx.card)

        self.layout_content.addSpacing(16)

        btn_reset_box = QHBoxLayout()
        self.btn_reset_all = QPushButton("Khôi phục cài đặt gốc")
        self.btn_reset_all.setIcon(get_icon("refresh_cw", "text_secondary", 14))
        self.btn_reset_all.setStyleSheet("QPushButton { color: #8e8e93; font-size: 12px; border: none; background: transparent; padding: 6px 12px; border-radius: 4px; } QPushButton:hover { color: #ff3b30; background: rgba(255, 59, 48, 0.1); }")
        self.btn_reset_all.setCursor(Qt.PointingHandCursor)
        self.btn_reset_all.setToolTip("Khôi phục toàn bộ thiết lập về mặc định")
        self.btn_reset_all.clicked.connect(self._action_clear_all)
        
        btn_reset_box.addStretch(1)
        btn_reset_box.addWidget(self.btn_reset_all)
        btn_reset_box.addStretch(1)
        
        self.layout_content.addLayout(btn_reset_box)
        self.layout_content.addStretch(1)
        self.scroll_area.setWidget(self.content_widget)
        from src.ui.components.inline_card import InlineCard
        self.inline_card = InlineCard(self)  # Nhập sự kiện mở thành thẻ ngay đầu panel (không popup)
        main_layout.addWidget(self.inline_card)
        main_layout.addWidget(self.scroll_area, 1)

        self.footer = PanelFooter("Xuất XML cho Premiere", "Tính lại timeline và xuất tệp XML (Ctrl+E)", self.export_xml, self)
        main_layout.addWidget(self.footer)

        self.normalize_form_label_widths(self.content_widget)

        prof = config.load_profile()
        self.sec_cut.apply_profile(prof)
        self.sec_zoom.apply_profile(prof)
        self.sec_stickers.apply_profile(prof)
        self.sec_music.apply_profile(prof)

    @property
    def card_cut(self):
        return self.sec_cut.card
    @property
    def card_zoom(self):
        return self.sec_zoom.card
    @property
    def card_framing(self):
        return self.sec_framing.card
    @property
    def card_ai(self):
        return self.sec_ai.card
    @property
    def card_stickers(self):
        return self.sec_stickers.card
    @property
    def card_bg(self):
        return self.sec_bg.card
    @property
    def card_music(self):
        return self.sec_music.card
    @property
    def card_sfx(self):
        return self.sec_sfx.card
    @property
    def canvas_framing(self):
        return self.sec_framing.canvas_framing
    @property
    def combo_bg(self):
        return self.sec_bg.combo_bg
    @property
    def combo_music(self):
        return self.sec_music.combo_music
    @property
    def combo_broll(self):
        return self.sec_stickers.combo_broll

    def refresh_asset_lists(self):
        self.sec_bg.refresh_assets()
        self.sec_music.refresh_assets()
        self.sec_stickers.refresh_assets()

    def _on_media_status_updated(self, src_label, src_tooltip, srt_label, srt_color):
        self.trigger_recompute(immediate=True)

    def _on_events_updated(self, message, is_success):
        self.sec_ai.set_events_status(message, is_success)
        self.trigger_recompute(immediate=True)

    def _action_clear_all(self):
        self.vm.clear_all()
        prof = config.load_profile()
        self.sec_cut.reset_defaults(prof)
        self.sec_zoom.reset_defaults(prof)
        self.sec_framing.reset_defaults()
        self.sec_ai.reset_defaults()
        self.sec_stickers.reset_defaults(prof)
        self.sec_bg.reset_defaults()
        self.sec_music.reset_defaults(prof)
        self.sec_sfx.reset_defaults()
        self.sec_project.reset_defaults(prof)

        self.trigger_recompute(immediate=True)
        event_bus.notify.emit("info", "Đã làm mới và giải phóng toàn bộ không gian Auto Edit!", 2500)

    def set_active_media(self, media_input: Any, srt_text: str = None):
        self.vm.set_active_media(media_input, srt_text)
        self.trigger_recompute(immediate=True)

    def get_runtime_settings(self) -> dict:
        settings = {
            "video_default_scale": 100.0,
        }
        settings.update(self.sec_project.get_settings())
        settings.update(self.sec_cut.get_settings())
        settings.update(self.sec_zoom.get_settings())
        settings.update(self.sec_framing.get_settings())
        settings.update(self.sec_stickers.get_settings())
        settings.update(self.sec_bg.get_settings())
        settings.update(self.sec_music.get_settings())
        settings.update(self.sec_sfx.get_settings())
        return settings

    def _open_events_dialog(self):
        dlg = EventsInputDialog(self.vm.events_json_content, self)
        self.inline_card.present(dlg, on_accept=lambda d: self.vm.save_events(d.get_json_text()))

    def _clear_events(self):
        self.vm.clear_events()

    def _on_ai_director_completed(self, reply_text: str):
        self.vm.apply_ai_director_reply(reply_text)

    def _action_request_ai_prompt(self):
        if not self.sec_stickers.card.is_checked() and not self.sec_sfx.card.is_checked():
            self.sec_stickers.card.set_checked(True)
            self.sec_sfx.card.set_checked(True)
            event_bus.notify.emit("info", "Đã kích hoạt Nhãn dán và Hiệu ứng", 2000)

        use_stk = self.sec_stickers.card.is_checked()
        use_sfx = self.sec_sfx.card.is_checked()
        chosen_broll_folder = self.sec_stickers.combo_broll.currentText() if hasattr(self.sec_stickers, "combo_broll") else ""
        cfg = self.sec_ai.get_director_config(
            use_stk,
            self.sec_stickers.get_selected_positions(),
            use_sfx,
            self.sec_sfx.get_flags(),
            sticker_folder=chosen_broll_folder
        )

        prompt = AutoEditService.build_prompt(cfg, srt_text=self.vm.active_srt_text)
        if not prompt.strip():
            event_bus.notify.emit("warning", "Chưa có kịch bản SRT để sinh Prompt Đạo diễn!", 3000)
            return

        api_ready = False
        if self.ai_chat_panel:
            api_cfg = getattr(self.ai_chat_panel, "get_api_config", lambda: {})()
            api_ready = bool(api_cfg.get("api_key", "").strip())

        if api_ready:
            self.ai_chat_panel.show()
            self.ai_chat_panel.inject_prompt_and_focus(
                prompt,
                auto_send=True,
                on_complete_callback=self._on_ai_director_completed
            )
            event_bus.notify.emit("info", "Đang gửi kịch bản cho Trợ lý AI phân tích nhịp điệu...", 3000)
        else:
            QApplication.clipboard().setText(prompt)
            event_bus.notify.emit("info", "Đã sao chép Prompt vào Clipboard (Chế độ Bán tự động)!", 3500)
            self._open_events_dialog()

    def trigger_recompute(self, immediate: bool = False):
        if immediate:
            self._recompute_timer.stop()
            self._do_recompute()
        else:
            self._recompute_timer.start()

    def _do_recompute(self):
        self.vm.recompute_timeline(self.sec_bg.combo_bg.currentText(), self.get_runtime_settings())

    def export_xml(self):
        self.trigger_recompute(immediate=True)
        ok, msg_or_path = self.vm.export_xml()
        if not ok:
            QMessageBox.warning(self, "Lỗi Xuất Timeline", msg_or_path)
            return
        # Thư mục rỗng hoặc AI chỉ định tên tệp không tồn tại thì engine bỏ qua lớp phủ mà không báo gì.
        if self.sec_stickers.card.is_checked() and not self._has_overlay_clips():
            QMessageBox.warning(
                self, "Lớp phủ B-roll trống",
                "Đã bật Lớp phủ B-roll nhưng timeline vừa xuất không có lớp phủ nào.\n\n"
                f"Hãy kiểm tra thư mục \"{self.sec_stickers.combo_broll.currentText()}\" trong assets/broll có tệp ảnh/GIF/video, "
                "hoặc tên tệp trong sự kiện AI có đúng với tệp trong thư mục."
            )

    def _has_overlay_clips(self) -> bool:
        try:
            state = json.loads(self.vm.latest_state_json or "{}")
        except ValueError:
            return False
        return any(clip.get("is_overlay") for tr in state.get("tracks", []) for clip in tr.get("clips", []))
