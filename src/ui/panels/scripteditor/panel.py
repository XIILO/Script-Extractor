# -*- coding: utf-8 -*-
import os
import re
import time
from typing import List, Optional
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QPlainTextEdit, QMessageBox, QFileDialog,
    QStackedWidget, QApplication, QFrame
)
from PySide6.QtCore import QEvent, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QFont, QFontMetrics, QPainter

from src.core.types import SubtitleBlock
from src.core.event_bus import event_bus
from src.ui.input_focus import is_typing_in_text_input
from src.ui.viewmodels.script_editor_vm import ScriptEditorViewModel
from src.services import script_source_registry
from src.ui.components.find_replace_dialog import FindReplaceDialog
from src.ui.components.virtual_list import VirtualListManager
from src.ui.components.empty_state import EmptyState
from src.ui.components.panel_footer import PanelFooter
from src.ui.panels.scripteditor.toolbar import ScriptEditorToolbar
from src.ui.panels.scripteditor.rechunk_dialog import (
    RechunkEngineDialog, build_rechunk_runtime_config, rechunk_needs_media,
)
from src.ui.theme_manager import theme


class _InlineCaptionEditor(QPlainTextEdit):
    """Ô sửa chữ ngay trên caption block/preview (không mở hộp thoại).

    Trên timeline (attach_to_block), ô mượn đúng khung, màu, font và vị trí chữ của khối: người dùng thấy như
    đang gõ thẳng vào khối. Ô chỉ nới ra khi khối quá hẹp hoặc nhiều dòng, và bám theo khối khi zoom/cuộn.
    Trên preview (attach_to_subtitle), ô thế chỗ phụ đề nổi: cùng cỡ chữ, nền mờ, căn giữa, co giãn theo chữ.

    Enter hoặc rời focus: lưu; Esc: huỷ; Shift+Enter: xuống dòng.
    """

    edit_finished = Signal(object)  # str = lưu, None = huỷ

    _subtitle_look = None     # event() có thể chạy ngay trong super().__init__()
    BLOCK_BORDER = 2
    BLOCK_TEXT_X = 5          # Chữ trong khối vẽ tại x + 5 (visual_timeline.paintEvent)
    BLOCK_COMFORT_W = 120     # Khối hẹp hơn mức này thì ô nới theo chữ...
    BLOCK_MAX_GROW_W = 220    # ...nhưng không quá mức này; dài hơn thì cuộn ngang trong ô

    def __init__(self, text: str, parent=None):
        super().__init__(parent)
        self._done = False
        self._canvas = None
        self._preview = None
        self._block_idx = -1
        self._block_rect = QRect()
        self.setObjectName("captionInlineEditor")
        self.setPlainText(text or "")
        self.setTabChangesFocus(True)
        self.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setFrameShape(QFrame.NoFrame)
        self.document().setDocumentMargin(0)
        self._focus_timer = QTimer(self)
        self._focus_timer.setSingleShot(True)
        self._focus_timer.setInterval(0)
        self._focus_timer.timeout.connect(self._activate)
        self._focus_timer.start()

    def attach_to_subtitle(self, preview):
        """Thế chỗ phụ đề đang hiện trên preview. QVideoWidget là bề mặt GPU nên ô phải là cửa sổ nổi trong suốt."""
        self._preview = preview
        self.setWindowFlags(Qt.Tool | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.viewport().setAutoFillBackground(False)
        self.setLineWrapMode(QPlainTextEdit.WidgetWidth)
        option = self.document().defaultTextOption()
        option.setAlignment(Qt.AlignHCenter)
        self.document().setDefaultTextOption(option)
        _rect, font, bg, radius, pad_x, pad_y = preview.subtitle_edit_box(self.toPlainText())
        self.setFont(font)
        self._subtitle_look = (bg, radius)
        self.setViewportMargins(pad_x, pad_y, pad_x, 0)
        # Chữ trắng trên nền mờ như phụ đề thật, không theo màu ô nhập của app
        self.setStyleSheet(
            "QPlainTextEdit#captionInlineEditor { "
            "background: transparent; border: none; min-height: 0px; padding: 0px; color: #ffffff; "
            f"font-size: {font.pixelSize()}px; font-weight: {int(font.weight())}; "
            "selection-background-color: rgba(255, 255, 255, 80); selection-color: #ffffff; }"
        )
        # Con trỏ gốc của Qt vẽ bằng phép đảo màu, gần như vô hình trên cửa sổ trong suốt: tắt đi và tự vẽ màu trắng
        self.setCursorWidth(0)
        self._caret_on = True
        self._caret_timer = QTimer(self)
        self._caret_timer.timeout.connect(self._blink_caret)
        flash_ms = QApplication.cursorFlashTime()
        if flash_ms > 0:
            self._caret_timer.start(flash_ms // 2)
        self.cursorPositionChanged.connect(self._show_caret)
        self.textChanged.connect(self._fit_to_subtitle)
        self._fit_to_subtitle()

    def event(self, event):
        # Cửa sổ trong suốt không được QSS vẽ nền: tự vẽ nền mờ bo góc như phụ đề, thêm viền mảnh báo đang sửa
        if event.type() == QEvent.Paint and self._subtitle_look is not None:
            bg, radius = self._subtitle_look
            painter = QPainter(self)
            painter.setRenderHint(QPainter.Antialiasing, True)
            painter.setPen(theme.qcolor("primary"))
            painter.setBrush(bg)
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)
            painter.end()
            return True
        return super().event(event)

    def _blink_caret(self):
        self._caret_on = not self._caret_on
        self.viewport().update()

    def _show_caret(self):
        self._caret_on = True
        if self._caret_timer.isActive():
            self._caret_timer.start()  # vừa gõ/di chuyển thì con trỏ luôn hiện, đếm lại nhịp nháy
        self.viewport().update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if self._preview is not None and self._caret_on and self.hasFocus():
            caret = self.cursorRect()
            painter = QPainter(self.viewport())
            painter.fillRect(caret.x(), caret.y() + 1, 2, caret.height() - 2, Qt.white)
            painter.end()

    def _fit_to_subtitle(self):
        if not self._done and self._preview is not None:
            self.setGeometry(self._preview.subtitle_edit_box(self.toPlainText())[0])

    def attach_to_block(self, canvas, block_idx: int):
        """Khoác hình dạng của khối phụ đề `block_idx` trên timeline và bám theo khối đó cho tới khi sửa xong."""
        font, fill, selection, text, border = canvas.caption_edit_style()
        self._canvas, self._block_idx = canvas, block_idx
        self.setFont(font)
        # Kiểu QPlainTextEdit chung của app có bo góc, đệm, min-height và cỡ chữ riêng: phải ghi đè hết
        self.setStyleSheet(
            "QPlainTextEdit#captionInlineEditor { "
            f"background-color: {fill.name()}; color: {text.name()}; "
            f"border: {self.BLOCK_BORDER}px solid {border.name()}; border-radius: 0px; padding: 0px; min-height: 0px; "
            f"font-size: {font.pixelSize()}px; "
            f"selection-background-color: {selection.name()}; "
            f"selection-color: {text.name()}; }}"
        )
        self._follow_timer = QTimer(self)
        self._follow_timer.setSingleShot(True)
        self._follow_timer.setInterval(0)
        self._follow_timer.timeout.connect(self._fit_to_block)
        self.textChanged.connect(self._fit_to_block)
        canvas.installEventFilter(self)
        self._fit_to_block()

    def eventFilter(self, watched, event):
        # Mọi lần zoom/cuộn/đổi cỡ đều làm canvas vẽ lại; dời ô ở nhịp kế tiếp, không đổi hình học giữa lúc đang vẽ
        if (watched is self._canvas and event.type() == QEvent.Paint and not self._done
                and self._canvas.caption_block_rect(self._block_idx) != self._block_rect):
            self._follow_timer.start()
        return super().eventFilter(watched, event)

    def _fit_to_block(self):
        if self._done or self._canvas is None:
            return
        rect = self._canvas.caption_block_rect(self._block_idx)
        if rect.isEmpty():
            return
        self._block_rect = rect
        canvas_w = self._canvas.width()
        shown = rect.intersected(QRect(0, rect.top(), canvas_w, rect.height()))
        if shown.isEmpty():
            shown = rect
        metrics = QFontMetrics(self.font())
        lines = self.toPlainText().split("\n")
        width = shown.width()
        if width < self.BLOCK_COMFORT_W:
            text_w = max(metrics.horizontalAdvance(line) for line in lines) + 2 * self.BLOCK_TEXT_X + 2
            width = max(width, min(text_w, self.BLOCK_MAX_GROW_W))
        text_h = metrics.height() * len(lines)
        height = max(rect.height(), text_h + 2 * self.BLOCK_BORDER)
        x = max(0, min(shown.x(), canvas_w - width)) if width > shown.width() else shown.x()
        side = self.BLOCK_TEXT_X - self.BLOCK_BORDER
        self.setViewportMargins(side, max(0, (height - 1 - text_h) // 2 - self.BLOCK_BORDER), side, 0)
        self.setGeometry(x, rect.y(), width, height)

    def _detach(self):
        if self._canvas is not None:
            self._follow_timer.stop()
            self._canvas.removeEventFilter(self)
            self._canvas = None
        if self._preview is not None:
            self._caret_timer.stop()
            self._preview.set_subtitle_editing(False)
            self._preview = None

    def _activate(self):
        if self._done:
            return
        self.setFocus(Qt.OtherFocusReason)
        self.selectAll()
        self.ensureCursorVisible()

    def _finish(self, text):
        if self._done:
            return
        self._done = True
        self._focus_timer.stop()
        self.hide()
        try:
            self.edit_finished.emit(text)
        finally:
            self._detach()  # Sau khi lưu: phụ đề preview hiện lại thẳng với chữ mới, không nháy chữ cũ

    def commit(self):
        if not self._done:
            self._finish(self.toPlainText())

    def cancel(self):
        self._finish(None)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.cancel()
            event.accept()
            return
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and not (event.modifiers() & Qt.ShiftModifier):
            self.commit()
            event.accept()
            return
        super().keyPressEvent(event)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        if not self._done:
            self.commit()


class ScriptEditorPanel(QWidget):
    """Component Biên tập Kịch bản - Chuẩn Passive View (Apple NLE Pro Workflow)."""
    config_toggle_requested = Signal()
    ai_panel_toggle_requested = Signal()
    autoedit_transition_requested = Signal()
    rechunk_settings_requested = Signal()
    translate_requested = Signal(object)  # tập chỉ số khối, None = toàn bộ
    translate_language_requested = Signal(object, str)  # (tập chỉ số khối, mã ngôn ngữ đích)
    spellcheck_requested = Signal(object)  # tập chỉ số khối, None = toàn bộ
    regenerate_requested = Signal(int, int)

    def __init__(self, media_studio=None, parent=None):
        super().__init__(parent)
        self.media_studio = media_studio
        self.find_dialog = None
        self.active_audio_files: list[str] = []

        self.vm = ScriptEditorViewModel(parent=self)
        self._rechunk_label = ""
        self._sync_timeline_enabled = True
        self._suppress_auto_scroll = False
        self._syncing_doc_text = False
        self._doc_sync_timer = QTimer(self)
        self._doc_sync_timer.setSingleShot(True)
        self._doc_sync_timer.setInterval(250)
        self._doc_sync_timer.timeout.connect(self._sync_blocks_from_doc_editor)
        self._inline_caption_editor = None
        self._inline_edit_idx = -1

        self._build_ui()
        self._bind_view_model()

        if self.media_studio:
            self._connect_media_studio(self.media_studio)

    def set_media_studio(self, media_studio):
        self.media_studio = media_studio
        self._connect_media_studio(media_studio)

    def _connect_media_studio(self, studio):
        studio.playback_position_changed.connect(self.vm.sync_audio_playback_position)
        if hasattr(studio, "playback_state_changed"):
            studio.playback_state_changed.connect(self.vm.set_media_playing)
        studio.seek_requested.connect(self.vm.sync_audio_playback_position)
        studio.block_hovered.connect(self._on_timeline_block_hovered)
        studio.block_unhovered.connect(self._on_timeline_block_unhovered)
        studio.audio_loaded.connect(self._on_audio_loaded)
        studio.subtitle_range_changed.connect(self._on_timeline_subtitle_range_changed)
        if hasattr(studio, "subtitles_batch_changed"):
            studio.subtitles_batch_changed.connect(self._on_timeline_subtitles_batch_changed)
        if hasattr(studio, "blocks_duplicated"):
            studio.blocks_duplicated.connect(self._on_timeline_blocks_duplicated)
        if hasattr(studio, "blocks_pasted"):
            studio.blocks_pasted.connect(self._on_timeline_blocks_pasted)
        if hasattr(studio, "caption_block_created"):
            studio.caption_block_created.connect(self._on_timeline_caption_block_created)
        if hasattr(studio, "block_selected"):
            studio.block_selected.connect(self._on_timeline_block_selected)
        canvas = getattr(getattr(studio, "audio_station", None), "timeline_canvas", None)
        if canvas is not None and hasattr(canvas, "caption_text_edit_requested"):
            canvas.caption_text_edit_requested.connect(self._on_timeline_caption_edit_requested)
        preview = getattr(studio, "video_preview", None)
        if preview is not None and hasattr(preview, "subtitle_double_clicked"):
            preview.subtitle_double_clicked.connect(self._on_preview_subtitle_double_clicked)

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # 1. TOOLBAR
        self.toolbar = ScriptEditorToolbar(self)
        self.toolbar.export_requested.connect(self._open_export_dialog)
        self.toolbar.open_file_requested.connect(self._open_file_dialog)
        self.toolbar.link_source_requested.connect(self.link_sources_interactively)
        self.toolbar.snap_requested.connect(self._action_snap_captions)
        self.toolbar.rechunk_requested.connect(self._open_rechunk_dialog)
        self.toolbar.case_transform_requested.connect(self._apply_case_transform)
        self.toolbar.clean_fillers_requested.connect(self._action_clean_filler_words)
        self.toolbar.toggle_metadata_requested.connect(self._on_toggle_metadata_clicked)
        self.toolbar.restore_original_requested.connect(self._restore_original)
        self.toolbar.send_autoedit_requested.connect(self.autoedit_transition_requested.emit)
        self.toolbar.find_replace_requested.connect(self._open_find_replace_dialog)
        self.toolbar.toggle_view_requested.connect(self._toggle_editor_view)
        self.toolbar.sync_timeline_toggled.connect(self._on_sync_timeline_toggled)
        self.toolbar.eject_requested.connect(self._eject_script)
        self.toolbar.scope_info_provider = self._get_toolbar_scope_info
        layout.addWidget(self.toolbar)
        # Tìm & Thay thế, Tái cấu trúc, Xuất kịch bản mở thành thẻ ngay dưới thanh công cụ (không popup)
        from src.ui.components.inline_card import InlineCard
        self.inline_card = InlineCard(self)
        layout.addWidget(self.inline_card)

        # Backward compatibility references for external callers
        self.toolbar_frame = self.toolbar
        self.btn_file_menu = self.toolbar.btn_file_menu
        self.btn_format_menu = self.toolbar.btn_format_menu
        self.btn_send_autoedit = self.toolbar.btn_send_autoedit
        self.btn_find_rep = self.toolbar.btn_find_rep
        self.btn_toggle_view = self.toolbar.btn_toggle_view
        self.btn_eject = self.toolbar.btn_eject

        # 2. TOOLBAR DIVIDER
        self.toolbar_divider = QFrame(self)
        self.toolbar_divider.setFixedHeight(1)
        self.toolbar_divider.setStyleSheet("background-color: rgba(0, 0, 0, 0.08); border: none; margin: 0px;")
        self.toolbar_divider.hide()  # toolbar đã có viền đáy trong QSS; thêm vạch này thành 2 đường kẻ

        # 3. DUAL-VIEW STACK
        self.editor_stack = QStackedWidget(self)

        self.virtual_list = VirtualListManager(self.editor_stack)
        self.virtual_list.item_clicked.connect(self._on_item_clicked)
        self.virtual_list.item_hovered.connect(self._on_list_block_hovered)
        self.virtual_list.item_unhovered.connect(self._on_list_block_unhovered)
        self.virtual_list.time_scrub_started.connect(self._on_block_scrub_started)
        self.virtual_list.time_scrub_moved.connect(self._on_block_scrub_moved)
        self.virtual_list.time_scrub_finished.connect(self._on_block_scrub_finished)
        self.editor_stack.addWidget(self.virtual_list)
        self.empty_state = EmptyState(
            self.virtual_list, "file_text", "Chưa có kịch bản",
            "Trích xuất phụ đề từ Media Pool, hoặc mở tệp SRT / VTT / TXT có sẵn để hiệu đính.",
            "Mở tệp phụ đề...", self._open_file_dialog)

        self.doc_editor = QPlainTextEdit(self.editor_stack)
        font = QFont("Consolas, Courier New, Monospace", 11)
        font.setStyleHint(QFont.Monospace)
        self.doc_editor.setFont(font)
        self.doc_editor.setPlaceholderText("Nhập nội dung kịch bản văn bản tại đây (tự do như TextEdit)...")
        # Lề 12px + lề tài liệu 4px = chữ cách mép 16px, thẳng hàng với tiêu đề/toolbar ở header.
        # Lề cũ 24/32px trong panel hẹp ~360px làm văn bản thụt sâu, lệch hẳn so với phần còn lại.
        self.doc_editor.setStyleSheet("""
            QPlainTextEdit {
                background-color: @{surface};
                color: @{text};
                border: none;
                padding: 8px 12px;
            }
        """)
        self.doc_editor.textChanged.connect(self._on_doc_editor_text_changed)
        self.editor_stack.addWidget(self.doc_editor)
        layout.addWidget(self.editor_stack, 1)

        self.footer = PanelFooter("", "", self._open_export_dialog, self)
        self.footer.set_button_visible(False)
        layout.addWidget(self.footer)

        # Context menu Virtual List dựng động theo lựa chọn / vùng In-Out trên timeline (giống Caption Track)
        self.virtual_list.context_menu.aboutToShow.connect(self._rebuild_context_menu)
        self._update_editor_control_states()

    def _timeline_selected_full_indices(self) -> set[int]:
        canvas = getattr(getattr(self.media_studio, "audio_station", None), "timeline_canvas", None)
        if canvas is None or not getattr(canvas, "selected_blocks", None):
            return set()
        out: set[int] = set()
        for clean_idx in canvas.selected_blocks:
            full_idx = self._clean_to_full_block_index(int(clean_idx))
            if 0 <= full_idx < len(self.vm.blocks):
                out.add(full_idx)
        return out

    def _build_script_scopes(self) -> dict:
        n_blocks = len(self.vm.blocks)
        selected = {i for i in self.virtual_list.selected_indices if 0 <= i < n_blocks}
        if not selected:
            selected = self._timeline_selected_full_indices()
        selected_label = f"{len(selected)} câu đang chọn" if selected else ""

        canvas = getattr(getattr(self.media_studio, "audio_station", None), "timeline_canvas", None)
        has_io = bool(canvas is not None and canvas.has_in_out())
        in_out: set[int] = set()
        in_out_span = ""
        if has_io:
            mi, mo = canvas.mark_in, canvas.mark_out
            in_out_span = f"{mi / 1000:.1f}s – {mo / 1000:.1f}s"
            in_out = {
                i for i, b in enumerate(self.vm.blocks)
                if not b.is_metadata and not getattr(b, "is_header_metadata", False)
                and b.end_ms > mi and b.start_ms < mo
            }
        return {
            "selected": selected,
            "selected_label": selected_label,
            "has_in_out": has_io,
            "in_out": in_out,
            "in_out_span": in_out_span,
            "all_count": n_blocks,
        }

    def _handle_context_caption_action(self, action: str, target_indices, scope_info: str):
        if action == "cut_playhead":
            self._action_cut_at_playhead()
        elif action == "merge":
            self._action_merge_blocks(target_indices)
        elif action == "snap":
            self._action_snap_captions(target_indices, scope_info)
        elif action.startswith("snap:"):
            self._action_snap_captions(target_indices, scope_info, mode_override=action.split(":", 1)[1])
        elif action == "rechunk":
            scopes = self._build_script_scopes()
            scope_map = {}
            if scopes["selected"]:
                scope_map["selected"] = (set(scopes["selected"]), scopes["selected_label"])
            if scopes["in_out"]:
                io_lbl = f"Vùng In/Out ({scopes['in_out_span']}, {len(scopes['in_out'])} câu)"
                scope_map["in_out"] = (set(scopes["in_out"]), io_lbl)
            scope_map["all"] = (None, f"Toàn bộ kịch bản ({scopes['all_count']} câu)")
            default_scope = scope_info if scope_info in scope_map else next(iter(scope_map))
            self._open_rechunk_dialog(scope_map=scope_map, default_scope=default_scope, ask=False)
        elif action == "align_mms":
            self._action_align_mms(target_indices=target_indices, scope_label=scope_info)
        elif action == "translate":
            self.translate_requested.emit(target_indices)
        elif action.startswith("translate:"):
            self.translate_language_requested.emit(target_indices, action.split(":", 1)[1])
        elif action == "spellcheck":
            self.spellcheck_requested.emit(target_indices)
        elif action in ("case_lower", "case_sentence", "case_title", "case_upper"):
            mode_map = {"case_lower": "lower", "case_sentence": "sentence", "case_title": "title", "case_upper": "upper"}
            self._apply_case_transform(mode_map[action], target_indices=target_indices, scope_label=scope_info)
        elif action == "clean_fillers":
            self._action_clean_filler_words(target_indices=target_indices, scope_label=scope_info)

    def _rebuild_context_menu(self):
        from src.ui.icons import get_icon
        from src.ui.components.caption_menu import populate_caption_edit_menu
        from src.core.system_settings import SystemSettingsManager, DEFAULT_SHORTCUTS

        menu = self.virtual_list.context_menu
        menu.clear()

        canvas = getattr(getattr(self.media_studio, "audio_station", None), "timeline_canvas", None)
        if self.vm.is_rechunking or bool(canvas is not None and getattr(canvas, "_edit_locked", False)):
            act_locked = menu.addAction("Đang xử lý AI — tạm khoá chỉnh sửa")
            act_locked.setEnabled(False)
            return

        sc = SystemSettingsManager().settings.shortcuts
        key_of = lambda k: sc.get(k) or DEFAULT_SHORTCUTS[k]

        scopes = self._build_script_scopes()
        sel = scopes["selected"]

        act_split = menu.addAction(
            get_icon("scissors", "text_secondary"),
            f"Tách khối tại con trỏ\t{key_of('split_block')}",
            self._action_split_block,
        )
        act_split.setEnabled(len(sel) == 1)

        can_cut = False
        if canvas is not None and self.media_studio and self.media_studio.is_loaded:
            pos_ms = self.media_studio.audio_station.audio_engine.get_position_ms()
            can_cut = any(b.start_ms < pos_ms < b.end_ms for b in self.vm.blocks)

        populate_caption_edit_menu(
            menu,
            scopes,
            self._handle_context_caption_action,
            can_cut_at_playhead=can_cut,
            cut_shortcut=key_of("razor_cut"),
            merge_shortcut=key_of("join_blocks"),
            snap_gap_ms=int(getattr(SystemSettingsManager().settings, "snap_gap_ms", 800)),
            translate_language=SystemSettingsManager().settings.translate_language,
            show_spellcheck=bool(getattr(SystemSettingsManager().settings, "enable_spellcheck", True)),
        )

        menu.addSeparator()
        act_regen = menu.addAction(
            get_icon("refresh", "text_secondary"),
            f"Regenerate đoạn đang chọn\t{key_of('recompute_or_regen')}",
            self._action_regenerate_range,
        )
        act_regen.setEnabled(bool(sel))

        act_del = menu.addAction(
            get_icon("trash", "text_secondary"),
            "Xóa các khối đang chọn\tDel",
            self._action_delete_blocks,
        )
        act_del.setEnabled(bool(sel))

        menu.addSeparator()
        menu.addAction(
            get_icon("corner_up_left", "text_secondary"),
            f"Hoàn tác\t{key_of('undo')}",
            self._undo,
        )
        menu.addAction(
            get_icon("corner_up_right", "text_secondary"),
            f"Làm lại\t{key_of('redo')}",
            self._redo,
        )

    def _action_cut_at_playhead(self):
        if is_typing_in_text_input(): return
        canvas = getattr(getattr(self.media_studio, "audio_station", None), "timeline_canvas", None) if self.media_studio else None
        if not self.media_studio or (not self.media_studio.is_loaded and (canvas is None or getattr(canvas, "duration_ms", 0) <= 0)):
            return
        if canvas is not None:
            active_cap = canvas._active_caption_track()
            if getattr(active_cap, "hidden", False):
                event_bus.notify.emit("warning", f"Track {active_cap.name} đang bị ẩn (Disable) — bật lại trước khi cắt.", 2000)
                return
            if getattr(active_cap, "locked", False):
                event_bus.notify.emit("warning", f"Track {active_cap.name} đang bị khoá — mở khoá trước khi cắt.", 2000)
                return
        pos = (
            int(round(canvas.current_pos_ms))
            if canvas is not None
            else self.media_studio.audio_station.audio_engine.get_position_ms()
        )
        if self.editor_stack.currentIndex() == 0:
            self.vm.update_blocks_cache(self.virtual_list.get_blocks())
        new_idx = self.vm.split_block_at_time(pos)
        if new_idx != -1:
            if self.editor_stack.currentIndex() == 1:
                self._set_doc_editor_text(self.vm._build_document_text())
            self.virtual_list.selected_indices = {new_idx}
            self.virtual_list._render_viewport()
            actual_s = self.vm.blocks[new_idx].start_ms / 1000.0 if 0 <= new_idx < len(self.vm.blocks) else (pos / 1000.0)
            event_bus.notify.emit("success", f"Đã cắt khối · khối mới bắt đầu tại {actual_s:.2f}s (Phím C)", 1500)
        else:
            event_bus.notify.emit("info", "Không có khối phụ đề hoạt động nào tại Playhead để cắt", 1200)

    def _set_doc_editor_text(self, text: str):
        self._doc_sync_timer.stop()
        self._syncing_doc_text = True
        try:
            self.doc_editor.setPlainText(text)
        finally:
            self._syncing_doc_text = False

    def _on_doc_editor_text_changed(self):
        event_bus.script_modified.emit()
        if not self._syncing_doc_text and self.editor_stack.currentIndex() == 1:
            self._doc_sync_timer.start()

    def _sync_blocks_from_doc_editor(self):
        if not self._syncing_doc_text and self.editor_stack.currentIndex() == 1:
            self.vm.sync_blocks_from_document_text(self.doc_editor.toPlainText())

    def _bind_view_model(self):
        self.vm.blocks_rendered.connect(lambda blocks: (self.virtual_list.load_blocks(blocks),
                                                        self.empty_state.set_visible_for(bool(blocks)),
                                                        self._update_editor_control_states()))
        self.vm.text_content_updated.connect(lambda text: (self._set_doc_editor_text(text), self._update_editor_control_states()))
        self.vm.view_mode_switched.connect(self._on_view_mode_switched)
        self.vm.info_updated.connect(self._update_title_label)
        self.vm.timeline_updated.connect(self._sync_timeline_markers)
        self.vm.playback_highlight_changed.connect(self._on_playback_highlight_changed)
        self.vm.block_highlight_requested.connect(self._flash_block_highlight)
        self.vm.current_subtitle_text_changed.connect(self._on_current_subtitle_text_changed)
        self.vm.cut_preview_changed.connect(self._on_cut_preview_changed)
        self.vm.single_block_timing_updated.connect(self.virtual_list.update_single_block_timing)
        self.virtual_list.block_updated.connect(self.vm.update_block_content_from_ui)
        self.vm.rechunk_finished.connect(self._on_rechunk_finished)
        self.vm.mms_align_finished.connect(self._on_mms_align_finished)

    def _get_active_audio_sources(self) -> list[str]:
        active_audios = [p for p in (self.active_audio_files or self.vm.active_audio_files) if os.path.exists(p)]
        if not active_audios and self.media_studio is not None:
            seq = getattr(self.media_studio, "timeline_sequence", None)
            if seq is not None:
                active_audios = [p for p in seq.dialogue_paths() if os.path.exists(p)]
        if not active_audios and self.vm.current_file_path and os.path.exists(self.vm.current_file_path):
            ext = os.path.splitext(self.vm.current_file_path)[1].lower()
            if ext not in (".srt", ".vtt", ".txt", ".json"):
                active_audios = [self.vm.current_file_path]
        return active_audios

    def _rechunk_scope_map(self, in_block_view: bool, default_scope: str | None = None
                           ) -> tuple[dict[str, tuple[set[int] | None, str]], str]:
        """Phạm vi tái cấu trúc: khối đang chọn → vùng In/Out → toàn bộ.

        Dùng chung cho hộp thoại và menu 'Tái cấu trúc nhanh' để hai nơi chọn cùng một phạm vi.
        """
        scope_map: dict[str, tuple[set[int] | None, str]] = {}
        sel = set(self.virtual_list.selected_indices) if in_block_view else set()
        if not sel:
            sel = self._timeline_selected_full_indices()
        if sel:
            scope_map["selected"] = (sel, f"{len(sel)} khối đang chọn")
        canvas = getattr(getattr(self.media_studio, "audio_station", None), "timeline_canvas", None)
        if canvas is not None and canvas.has_in_out():
            io_blocks = canvas._blocks_in_range(canvas.mark_in, canvas.mark_out)
            if io_blocks:
                span = f"{canvas.mark_in / 1000:.1f}s – {canvas.mark_out / 1000:.1f}s"
                scope_map["in_out"] = (io_blocks, f"Vùng In/Out ({span}, {len(io_blocks)} câu)")
        scope_map["all"] = (None, f"Toàn bộ kịch bản ({len(self.vm.blocks)} câu)")
        if default_scope is None or default_scope not in scope_map:
            default_scope = "selected" if sel else ("in_out" if "in_out" in scope_map else "all")
        return scope_map, default_scope

    def _open_rechunk_dialog(self, scope_map: dict[str, tuple[set[int] | None, str]] | None = None,
                             default_scope: str | None = None, ask: bool = True):
        """ask=False: phạm vi đã chọn ngay trên menu nên chạy thẳng; thẻ chỉ hiện khi còn thiếu media nguồn."""
        if not self.vm.blocks: return
        if self.vm.is_rechunking:
            event_bus.notify.emit("info", "Đang tái cấu trúc, vui lòng chờ xong lượt trước.", 2000)
            return
        in_block_view = self.editor_stack.currentIndex() == 0
        if in_block_view:
            self.vm.update_blocks_cache(self.virtual_list.get_blocks())

        if scope_map is None:
            scope_map, default_scope = self._rechunk_scope_map(in_block_view, default_scope)
        elif default_scope is None or default_scope not in scope_map:
            default_scope = next(iter(scope_map))

        has_audio = bool(self._get_active_audio_sources())
        if not ask and not rechunk_needs_media(has_audio):
            targets, label = scope_map[default_scope]
            self._apply_rechunk(build_rechunk_runtime_config(has_audio=has_audio, scope=default_scope), targets, label)
            return

        scope_options = [(k, lbl) for k, (_idx, lbl) in scope_map.items()]
        default_label = scope_map[default_scope][1]
        dialog = RechunkEngineDialog(has_audio=has_audio,
                                     link_source=self.link_sources_interactively,
                                     scope_text=default_label,
                                     scope_options=scope_options,
                                     default_scope=default_scope,
                                     parent=self)
        dialog.open_settings_requested.connect(self.rechunk_settings_requested.emit)

        def _on_accept(d: RechunkEngineDialog):
            cfg = d.get_configuration()
            chosen = cfg.get("scope", default_scope)
            targets, label = scope_map.get(chosen, scope_map[default_scope])
            self._apply_rechunk(cfg, targets, label)

        self.inline_card.present(dialog, on_accept=_on_accept)

    def _apply_rechunk(self, cfg: dict, targets, scope_text: str):
        # Lấy lại sau khi đóng hộp thoại: người dùng có thể vừa liên kết media ngay trong đó
        active_audios = self._get_active_audio_sources()
        scene_cut = bool(cfg.get("scene_cut_aware", False))
        if cfg["mode"] == "smart":
            params = dict(
                method="smart",
                smart_pacing_mode=True,
                pause_ms=cfg["dwell_ms"],
                energy_drop_ratio=cfg["drop_ratio"],
                protect_connectors=cfg["protect_connectors"],
                merge_runs=cfg["merge_runs"],
                use_vad_pacing=bool(cfg.get("use_vad_pacing", False)),
                use_mms_align=bool(cfg.get("use_mms_align", False)),
                mms_only_missing_words=bool(cfg.get("mms_only_missing_words", False)),
                short_merge_gap_ms=int(cfg.get("short_merge_gap_ms", 220)),
                hard_gap_ms=int(cfg.get("hard_gap_ms", 350)),
                mms_tail_follow=bool(cfg.get("mms_tail_follow", True)),
                hybrid_max_words=int(cfg.get("hybrid_max_words", 0)),
                hybrid_use_llm=bool(cfg.get("hybrid_use_llm", False)),
                scene_cut_aware=scene_cut,
            )
        elif cfg["mode"] == "llm":
            params = dict(
                method="llm",
                smart_pacing_mode=False,
                max_words=cfg["max_words"],
                max_lines=cfg["max_lines"],
                max_chars_per_line=cfg.get("max_chars_per_line", 42),
                scene_cut_aware=scene_cut,
            )
        else:
            params = dict(
                method="text",
                smart_pacing_mode=False,
                max_words=cfg["max_words"],
                max_lines=cfg["max_lines"],
                use_punctuation=cfg["use_punctuation"],
                max_chars_per_line=cfg.get("max_chars_per_line"),
                max_cps=float(cfg.get("max_cps", 21.0)),
                min_duration_sec=float(cfg.get("min_duration_sec", 0.120)),
                max_duration_sec=cfg.get("max_duration_sec"),
                min_gap_sec=float(cfg.get("min_gap_sec", 0.005)),
                scene_cut_aware=scene_cut,
            )
        from src.core.system_settings import SystemSettingsManager
        sys_cfg = SystemSettingsManager().settings
        params.update(
            offset_start_ms=int(cfg.get("offset_start_ms", 0)),
            offset_end_ms=int(cfg.get("offset_end_ms", 0)),
            auto_snap=bool(cfg.get("auto_snap", True)),
            snap_gap_ms=int(cfg.get("snap_gap_ms") or getattr(sys_cfg, "snap_gap_ms", 800)),
            snap_mode=str(cfg.get("snap_mode") or getattr(sys_cfg, "snap_mode", "out") or "out"),
        )
        self._rechunk_label = f"{cfg['label']} ({scope_text.lower()})"
        if self.vm.start_rechunk(audio_source=active_audios, target_indices=targets, **params):
            if self.media_studio:
                self.media_studio.set_timeline_edit_locked(True, "Đang tái cấu trúc phụ đề — tạm khoá chỉnh sửa timeline.")
            from src.ui.components.panel_footer import ExecutionPlan, PROGRESS_BUSY
            rc_steps = [("prep", "Chuẩn bị dữ liệu khối & âm thanh")]
            if params.get("use_mms_align"):
                rc_steps.append(("align", "Căn chỉnh mốc thời gian từng từ"))
            rc_steps.append(("rechunk", f"Chia lại câu ({cfg['label']})"))
            if params.get("auto_snap"):
                rc_steps.append(("export", "Nối khít khối (Snap) & cập nhật Timeline"))
            else:
                rc_steps.append(("export", "Cập nhật kịch bản & Timeline"))
            plan = ExecutionPlan(
                title=f"Kế hoạch chia lại câu ({scope_text.lower()})",
                steps=rc_steps,
                meta=[("Phương pháp", cfg.get("label", "Tự động"))],
            )
            plan.set_step("rechunk" if not params.get("use_mms_align") else "align")
            self.footer.set_execution_plan(plan)
            self.footer.set_activity(f"Đang tái cấu trúc: {scope_text.lower()}...", PROGRESS_BUSY)
            event_bus.notify.emit("info", f"Đang tái cấu trúc: {scope_text.lower()}...", 1500)

    def _on_rechunk_finished(self, old_count: int, new_count: int, error: str):
        self.footer.clear_activity()
        if error:
            event_bus.notify.emit("warning", error, 3500)
            return
        if new_count == 0:
            event_bus.notify.emit("info", "Không có khối nào cần thay đổi.", 2500)
            return
        if self.editor_stack.currentIndex() == 1:
            self._set_doc_editor_text(self.vm._build_document_text())
        event_bus.notify.emit("success", f"{self._rechunk_label}: {old_count} khối → {new_count} khối", 3000)

    def _action_align_mms(self, target_indices: set[int] | None = None, scope_label: str = ""):
        if not self.vm.blocks:
            return
        if self.vm.is_rechunking:
            event_bus.notify.emit("info", "Đang xử lý AI, vui lòng chờ xong lượt trước.", 2000)
            return
        if self.editor_stack.currentIndex() == 0:
            self.vm.update_blocks_cache(self.virtual_list.get_blocks())
        elif self.editor_stack.currentIndex() == 1:
            self._doc_sync_timer.stop()
            self.vm.sync_blocks_from_document_text(self.doc_editor.toPlainText())
        active_audios = self._get_active_audio_sources()
        if not active_audios:
            event_bus.notify.emit(
                "warning",
                "Chưa có file âm thanh/video liên kết để căn mốc từng từ. Hãy liên kết nguồn media trước.",
                3500,
            )
            return
        valid = {i for i in target_indices if 0 <= i < len(self.vm.blocks)} if target_indices is not None else None
        if target_indices is not None and not valid:
            return
        label = scope_label or (f"{len(valid)} khối" if valid is not None else f"toàn bộ ({len(self.vm.blocks)} câu)")
        self._mms_align_label = label
        if self.vm.start_mms_align(audio_source=active_audios, target_indices=valid):
            if self.media_studio:
                self.media_studio.set_timeline_edit_locked(True, "Đang căn lại mốc từng từ — tạm khoá chỉnh sửa timeline.")
            from src.ui.components.panel_footer import ExecutionPlan, PROGRESS_BUSY
            plan = ExecutionPlan(
                title=f"Kế hoạch căn lại mốc từng từ ({label})",
                steps=[
                    ("prep", "Giải mã vùng âm thanh mục tiêu"),
                    ("align", "Căn chỉnh mốc thời gian từng từ"),
                    ("export", "Kẹp chống đè & đồng bộ lên Timeline"),
                ],
                meta=[("Phạm vi", label)],
            )
            plan.set_step("align")
            self.footer.set_execution_plan(plan)
            self.footer.set_activity(f"Đang căn lại mốc từng từ ({label})...", PROGRESS_BUSY)
            event_bus.notify.emit("info", f"Đang căn lại mốc từng từ ({label})...", 1800)

    def _on_mms_align_finished(self, aligned_count: int, error: str):
        self.footer.clear_activity()
        if error:
            event_bus.notify.emit("warning", error, 3500)
            return
        if aligned_count <= 0:
            event_bus.notify.emit("info", "Không có khối nào được căn lại mốc từng từ.", 2500)
            return
        if self.editor_stack.currentIndex() == 1:
            self._set_doc_editor_text(self.vm._build_document_text())
        lbl = getattr(self, "_mms_align_label", "")
        suffix = f" ({lbl})" if lbl else ""
        event_bus.notify.emit(
            "success",
            f"Đã căn lại mốc từng từ cho {aligned_count} khối{suffix} (Ctrl+Z để hoàn tác).",
            3000,
        )

    def _get_toolbar_scope_info(self) -> tuple[str, bool]:
        sel = self.virtual_list.selected_indices if hasattr(self, "virtual_list") else set()
        canvas = getattr(getattr(self.media_studio, "audio_station", None), "timeline_canvas", None)
        track_locked = bool(canvas is not None and getattr(getattr(canvas.sequence, "caption_main", None), "locked", False))
        if sel:
            valid_sel = [self.vm.blocks[i] for i in sel if 0 <= i < len(self.vm.blocks)]
            all_locked = track_locked or (bool(valid_sel) and all(getattr(b, "locked", False) for b in valid_sel))
            return f"{len(sel)} câu đang chọn", all_locked
        return "Toàn bộ", track_locked

    def commit_pending_edits(self) -> None:
        """Đưa chữ đang gõ dở trên danh sách khối vào kịch bản trước khi một lệnh đọc nội dung các khối."""
        if self.editor_stack.currentIndex() == 0:
            self.vm.update_blocks_cache(self.virtual_list.get_blocks())

    def apply_block_texts(self, changes: dict[int, str]) -> int:
        """Thay chữ các khối (một bước Ctrl+Z), cập nhật cả chế độ soạn thảo văn bản nếu đang mở."""
        count = self.vm.replace_block_texts(changes)
        if self.editor_stack.currentIndex() == 1:
            self._set_doc_editor_text(self.vm._build_document_text())
        return count

    def _apply_case_transform(self, mode: str, target_indices: set[int] | None = None, scope_label: str | None = None):
        if not self.vm.blocks:
            return
        if target_indices is not None or scope_label is not None:
            if self.editor_stack.currentIndex() == 0:
                self.vm.update_blocks_cache(self.virtual_list.get_blocks())
            valid = {i for i in target_indices if 0 <= i < len(self.vm.blocks)} if target_indices is not None else None
            if target_indices is not None and not valid:
                return
            label = scope_label or (f"{len(valid)} khối" if valid is not None else "toàn bộ kịch bản")
            count = self.vm.transform_text_case(mode, valid)
            if self.editor_stack.currentIndex() == 1:
                self._set_doc_editor_text(self.vm._build_document_text())
            if count:
                event_bus.notify.emit("success", f"Đã biến đổi kiểu chữ cho {count} khối ({label}).", 2000)
            else:
                event_bus.notify.emit("info", f"Kiểu chữ của {label} đã đúng dạng này.", 2000)
            return

        if self.editor_stack.currentIndex() == 1:
            cursor = self.doc_editor.textCursor()
            if cursor.hasSelection():
                sel_text = cursor.selectedText().replace('\u2029', '\n')
                transformed = ScriptEditorViewModel.transform_string_case(sel_text, mode)
                cursor.insertText(transformed)
                event_bus.notify.emit("success", "Đã biến đổi vùng văn bản đang chọn!", 2000)
            else:
                full_text = self.doc_editor.toPlainText()
                transformed = ScriptEditorViewModel.transform_string_case(full_text, mode)
                self._set_doc_editor_text(transformed)
                event_bus.notify.emit("success", "Đã biến đổi toàn bộ văn bản kịch bản!", 2000)
            self._doc_sync_timer.stop()
            self.vm.switch_to_blocks_mode(self.doc_editor.toPlainText())
            return

        sel = self.virtual_list.selected_indices
        sel_targets = set(sel) if sel else None
        label = f"{len(sel)} khối đang chọn" if sel else "toàn bộ kịch bản"

        # Lấy bản nháp đang gõ trên danh sách khối trước khi đổi, không thì đổi trên dữ liệu cũ rồi ghi đè chữ vừa sửa
        self.vm.update_blocks_cache(self.virtual_list.get_blocks())
        count = self.vm.transform_text_case(mode, sel_targets)
        if self.editor_stack.currentIndex() == 1:
            self._set_doc_editor_text(self.vm._build_document_text())
        if count:
            event_bus.notify.emit("success", f"Đã biến đổi kiểu chữ cho {count} khối ({label}).", 2000)
        else:
            event_bus.notify.emit("info", f"Kiểu chữ của {label} đã đúng dạng này.", 2000)

    def _action_clean_filler_words(self, target_indices: set[int] | None = None, scope_label: str = ""):
        if not self.vm.blocks: return
        from src.services.subtitle_document_service import SubtitleDocumentService
        if self.editor_stack.currentIndex() == 0:
            self.vm.update_blocks_cache(self.virtual_list.get_blocks())
        valid = {i for i in target_indices if 0 <= i < len(self.vm.blocks)} if target_indices is not None else None
        # Logic chung với CLI `subtitle clean`: dọn cả dấu câu mồ côi và đồng bộ mốc từng từ
        new_blocks, cleaned_words_count, dropped = SubtitleDocumentService.remove_fillers(list(self.vm.blocks), valid)
        deleted_blocks_count = len(dropped)

        scope_suffix = f" ({scope_label})" if scope_label else ""
        if cleaned_words_count > 0 or deleted_blocks_count > 0:
            self.vm.save_snapshot()
            self.vm._apply_blocks(new_blocks)
            if self.editor_stack.currentIndex() == 1:
                self._set_doc_editor_text(self.vm._build_document_text())
            event_bus.notify.emit("success", f"Đã xóa {cleaned_words_count} từ đệm và loại bỏ {deleted_blocks_count} câu rác{scope_suffix}!", 3000)
        else:
            event_bus.notify.emit("info", f"Không phát hiện từ đệm rác nào{scope_suffix}.", 2000)

    def _action_snap_captions(self, target_indices: set[int] | None = None, scope_label: str = "",
                              mode_override: str | None = None):
        if not self.vm.blocks: return
        if self.editor_stack.currentIndex() == 0:
            self.vm.update_blocks_cache(self.virtual_list.get_blocks())
        valid = {i for i in target_indices if 0 <= i < len(self.vm.blocks)} if target_indices is not None else None
        from src.core.system_settings import SystemSettingsManager
        cfg = SystemSettingsManager().settings
        gap_ms = int(getattr(cfg, "snap_gap_ms", 800))
        mode = mode_override or str(getattr(cfg, "snap_mode", "out") or "out")
        snapped = self.vm.snap_adjacent_blocks(max_gap_ms=gap_ms, mode=mode, target_indices=valid)
        mode_lbl = {"out": "Snap Out", "in": "Snap In", "center": "Snap Center"}.get(mode, "Snap")
        scope_suffix = f" ({scope_label})" if scope_label else ""
        gap_txt = f"{gap_ms / 1000:.1f}s"
        if snapped > 0:
            if self.editor_stack.currentIndex() == 1:
                self._set_doc_editor_text(self.vm._build_document_text())
            event_bus.notify.emit("success", f"Đã {mode_lbl} khít {snapped} khối phụ đề{scope_suffix} (lấp khoảng hở < {gap_txt})!", 2500)
        else:
            event_bus.notify.emit("info", f"Các khối phụ đề{scope_suffix} đã khít nhau hoặc khoảng cách quá xa (> {gap_txt}).", 2000)

    def _update_editor_control_states(self):
        has_content = self.vm.has_content()
        self.toolbar.update_states(has_content, self.vm.show_metadata)

    def _on_current_subtitle_text_changed(self, text: str):
        if self.media_studio:
            canvas = getattr(getattr(self.media_studio, "audio_station", None), "timeline_canvas", None)
            if canvas is not None and getattr(canvas._active_caption_track(), "hidden", False):
                self.media_studio.set_preview_subtitle_text("")
                return
            self.media_studio.set_preview_subtitle_text(text)

    def _on_cut_preview_changed(self, block_idx: int, char_pos: int, part1: str, part2: str, cut_ms: int):
        canvas = getattr(getattr(self.media_studio, "audio_station", None), "timeline_canvas", None) if self.media_studio else None
        active_cap = canvas._active_caption_track() if canvas is not None else None
        track_blocked = bool(active_cap is not None and (getattr(active_cap, "hidden", False) or getattr(active_cap, "locked", False)))
        if block_idx < 0 or track_blocked:
            self.virtual_list.set_cut_preview(-1, -1, "", "", -1)
            if self.media_studio:
                self.media_studio.set_cut_preview(None)
            return
        self.virtual_list.set_cut_preview(block_idx, char_pos, part1, part2, cut_ms)
        if self.media_studio:
            self.media_studio.set_cut_preview((part1, part2, cut_ms))

    def _on_timeline_subtitle_range_changed(self, idx: int, new_start_ms: int, new_end_ms: int):
        if self.vm.update_block_timing(idx, new_start_ms, new_end_ms):
            event_bus.notify.emit("info", f"Đã điều chỉnh mốc khối #{idx + 1}", 1500)

    def _on_timeline_subtitles_batch_changed(self, new_timings: list):
        if self.vm.batch_update_blocks_timing(new_timings):
            event_bus.notify.emit("info", "Đã cập nhật mốc thời gian kịch bản", 1200)

    def _on_timeline_blocks_duplicated(self, copies: list):
        n = self.vm.duplicate_blocks(copies)
        if n:
            event_bus.notify.emit("success", f"Đã nhân bản {n} khối phụ đề (Ctrl+Z để hoàn tác)", 1500)

    def _on_timeline_blocks_pasted(self, items: list):
        n = self.vm.paste_blocks(items)
        if n:
            event_bus.notify.emit("success", f"Đã dán {n} khối phụ đề tại playhead (Ctrl+Z để hoàn tác)", 1500)

    def _on_timeline_caption_block_created(self, start_ms: int, end_ms: int):
        clean_idx = self.vm.add_caption_block(start_ms, end_ms, "")
        if clean_idx < 0:
            return
        if self.media_studio is not None:
            canvas = self.media_studio.audio_station.timeline_canvas
            canvas.selected_clips = []
            canvas.selected_markers = []
            canvas.selected_marker = None
            canvas.selected_blocks = {clean_idx}
            canvas.update()
        full_idx = self._clean_to_full_block_index(clean_idx)
        if full_idx != -1:
            self.virtual_list.select_and_center(full_idx, ensure_center=False)
        s_txt = SubtitleBlock.ms_to_srt_time(start_ms)[:8]
        e_txt = SubtitleBlock.ms_to_srt_time(end_ms)[:8]
        event_bus.notify.emit("success", f"Đã tạo khối phụ đề #{clean_idx + 1} ({s_txt} – {e_txt})", 1800)

    def _on_block_scrub_started(self, index: int, edge: str):
        self.vm.start_scrub_session(index)

    def _on_block_scrub_moved(self, index: int, edge: str, delta_ms: int):
        final_s, final_e = self.vm.scrub_block_time(index, edge, delta_ms)
        if self.media_studio and self.media_studio.is_loaded:
            seek_target = final_s if edge == "start" else final_e
            now = time.time()
            if not hasattr(self, "_last_scrub_seek_time") or (now - self._last_scrub_seek_time >= 0.04):
                self._last_scrub_seek_time = now
                self.media_studio.seek(seek_target)

    def _on_block_scrub_finished(self, index: int):
        self.vm.end_scrub_session(index)
        if self.media_studio and self.media_studio.is_loaded and 0 <= index < len(self.vm.blocks):
            self.media_studio.seek(self.vm.blocks[index].start_ms)

    def _on_view_mode_switched(self, index: int, tooltip: str):
        self.editor_stack.setCurrentIndex(index)
        self.toolbar.btn_toggle_view.setToolTip(tooltip)

    def _update_title_label(self, title: str, role: str):
        pass

    def _sync_timeline_markers(self, markers: list):
        if self.media_studio:
            blocks_to_sync = self.vm.blocks if self.vm.blocks else markers
            self.media_studio.set_subtitle_blocks(blocks_to_sync)

    def _clean_to_full_block_index(self, clean_index: int) -> int:
        seen = 0
        for idx, b in enumerate(self.vm.blocks):
            if getattr(b, "is_header_metadata", False) or b.is_metadata:
                continue
            if seen == clean_index:
                return idx
            seen += 1
        return -1

    def _on_playback_highlight_changed(self, index: int):
        self.virtual_list.set_active_playback_index(
            index,
            auto_scroll=(self._sync_timeline_enabled and not self._suppress_auto_scroll),
        )

    def _on_timeline_block_selected(self, clean_index: int):
        if not self._sync_timeline_enabled or self.virtual_list.is_user_interacting():
            return
        full_idx = self._clean_to_full_block_index(clean_index)
        if full_idx != -1:
            self.virtual_list.select_and_center(full_idx, ensure_center=False)

    def _caption_edit_target(self, clean_index: int) -> int:
        canvas = getattr(getattr(self.media_studio, "audio_station", None), "timeline_canvas", None)
        if canvas is None:
            return -1
        active_cap = canvas._active_caption_track()
        if getattr(active_cap, "locked", False) or getattr(active_cap, "hidden", False):
            return -1
        full_idx = self._clean_to_full_block_index(clean_index)
        if not (0 <= full_idx < len(self.vm.blocks)):
            return -1
        blk = self.vm.blocks[full_idx]
        if (getattr(blk, "locked", False) or getattr(blk, "disabled", False)
                or getattr(blk, "is_metadata", False) or getattr(blk, "is_header_metadata", False)):
            return -1
        return full_idx

    def _start_inline_caption_edit(self, full_idx: int, *, preview: bool, clean_idx: int = -1):
        if not (0 <= full_idx < len(self.vm.blocks)):
            return
        if self._inline_caption_editor is not None:
            self._inline_caption_editor.commit()
        blk = self.vm.blocks[full_idx]
        if preview:
            preview_widget = self.media_studio.video_preview
            editor = _InlineCaptionEditor(blk.text, self.window() or self)
            editor.attach_to_subtitle(preview_widget)
            editor.edit_finished.connect(self._on_inline_caption_finished)
            self._inline_caption_editor = editor
            self._inline_edit_idx = full_idx
            editor.show()
            preview_widget.set_subtitle_editing(True)
            editor.raise_()
            editor.activateWindow()
        else:
            canvas = self.media_studio.audio_station.timeline_canvas
            editor = _InlineCaptionEditor(blk.text, canvas)
            editor.attach_to_block(canvas, clean_idx)
            editor.edit_finished.connect(self._on_inline_caption_finished)
            self._inline_caption_editor = editor
            self._inline_edit_idx = full_idx
            editor.show()
            editor.raise_()

    def _on_inline_caption_finished(self, text):
        editor = self._inline_caption_editor
        idx = self._inline_edit_idx
        self._inline_caption_editor = None
        self._inline_edit_idx = -1
        if editor is not None:
            try:
                editor.edit_finished.disconnect(self._on_inline_caption_finished)
            except (RuntimeError, TypeError):
                pass
            editor.deleteLater()
        if text is not None and idx != -1:
            self._commit_caption_text_edit(idx, text)

    def _on_preview_subtitle_double_clicked(self, anchor=None):
        canvas = getattr(getattr(self.media_studio, "audio_station", None), "timeline_canvas", None)
        if canvas is None:
            return
        active_cap = canvas._active_caption_track()
        if getattr(active_cap, "locked", False) or getattr(active_cap, "hidden", False):
            event_bus.notify.emit("warning", "Track phụ đề đang khoá hoặc ẩn — không thể sửa chữ.", 2200)
            return
        idx = canvas._block_at_playhead()
        if idx != -1 and canvas._is_block_locked(idx):
            event_bus.notify.emit("warning", "Câu phụ đề đang khoá — không thể sửa chữ.", 2200)
            return
        full_idx = self._caption_edit_target(idx)
        if full_idx != -1:
            self._start_inline_caption_edit(full_idx, preview=True)

    def _on_timeline_caption_edit_requested(self, clean_index: int, anchor=None):
        if clean_index < 0:
            return
        full_idx = self._caption_edit_target(clean_index)
        if full_idx == -1:
            return
        self._start_inline_caption_edit(full_idx, preview=False, clean_idx=clean_index)

    def _cancel_inline_caption_edit(self):
        if self._inline_caption_editor is not None:
            self._inline_caption_editor.cancel()

    def hideEvent(self, event):
        self._cancel_inline_caption_edit()
        super().hideEvent(event)

    def closeEvent(self, event):
        self._cancel_inline_caption_edit()
        super().closeEvent(event)

    def _commit_caption_text_edit(self, full_idx: int, new_text: str) -> bool:
        """Ghi chữ sửa từ ô inline vào ViewModel rồi đồng bộ kịch bản/timeline/preview."""
        if not (0 <= full_idx < len(self.vm.blocks)):
            return False
        blk = self.vm.blocks[full_idx]
        new_text = new_text or ""
        if new_text == blk.text:
            return False
        self.vm.update_block_content_from_ui(full_idx, blk.start, blk.end, new_text)
        self.vm.blocks_rendered.emit(self.vm.blocks)
        self.virtual_list.select_and_center(full_idx, ensure_center=False)
        if self.editor_stack.currentIndex() == 1:
            self._set_doc_editor_text(self.vm._build_document_text())
        event_bus.script_modified.emit()
        event_bus.notify.emit("success", "Đã cập nhật chữ phụ đề.", 1500)
        return True

    def _on_sync_timeline_toggled(self, enabled: bool):
        self._sync_timeline_enabled = bool(enabled)
        if self._sync_timeline_enabled:
            self.virtual_list._user_scroll_until = 0.0
            pb_idx = self.virtual_list.playback_idx
            if 0 <= pb_idx < len(self.vm.blocks):
                self.virtual_list.scroll_to_index(pb_idx, ensure_center=True)
                self.virtual_list._render_viewport()
            elif self.media_studio and hasattr(self.media_studio, "audio_station"):
                canvas = getattr(self.media_studio.audio_station, "timeline_canvas", None)
                sel = getattr(canvas, "selected_blocks", None) if canvas else None
                if sel:
                    full_idx = self._clean_to_full_block_index(min(sel))
                    if full_idx != -1:
                        self.virtual_list.select_and_center(full_idx)
        event_bus.notify.emit(
            "info",
            "Đã bật đồng bộ Timeline ↔ Kịch bản." if self._sync_timeline_enabled else "Đã tắt đồng bộ Timeline ↔ Kịch bản.",
            1500,
        )

    def _flash_block_highlight(self, index: int, state: bool):
        self.virtual_list.set_highlight(index, state)
        if state:
            QTimer.singleShot(2000, lambda: self.virtual_list.set_highlight(index, False))

    def _on_toggle_metadata_clicked(self):
        is_active = not self.vm.show_metadata
        if self.editor_stack.currentIndex() == 0:
            self.vm.update_blocks_cache(self.virtual_list.get_blocks())
        new_view_idx = self.vm.toggle_metadata_display(is_active, self.editor_stack.currentIndex())
        if new_view_idx != self.editor_stack.currentIndex():
            self.editor_stack.setCurrentIndex(new_view_idx)
        if is_active:
            event_bus.notify.emit("info", "Đã bật Metadata trong Soạn thảo Văn bản (Block View luôn giữ phụ đề sạch).", 2500)
        else:
            event_bus.notify.emit("info", "Đã ẩn Metadata Header.", 1500)

    def _handle_space_shortcut(self):
        focused = QApplication.focusWidget()
        if isinstance(focused, (QPlainTextEdit,)):
            return
        if self.media_studio:
            self.media_studio.toggle_play()

    def _toggle_editor_view(self):
        if self.editor_stack.currentIndex() == 0:
            self.vm.update_blocks_cache(self.virtual_list.get_blocks())
            self.vm.switch_to_document_mode()
        else:
            self._doc_sync_timer.stop()
            self.vm.switch_to_blocks_mode(self.doc_editor.toPlainText())

    def _action_split_block(self):
        sel = [i for i in self.virtual_list.selected_indices if 0 <= i < len(self.vm.blocks)]
        if len(sel) != 1:
            focused_idx = self.virtual_list.focused_block_index()
            if 0 <= focused_idx < len(self.vm.blocks):
                sel = [focused_idx]
                self.virtual_list.selected_indices = {focused_idx}
            elif not sel:
                tl_sel = sorted(self._timeline_selected_full_indices())
                if len(tl_sel) == 1:
                    sel = tl_sel
        if len(sel) == 1:
            self.vm.update_blocks_cache(self.virtual_list.get_blocks())
            ctx_pos = getattr(self.virtual_list, "last_context_cursor_pos", -1)
            self.virtual_list.last_context_cursor_pos = -1
            cursor_pos = ctx_pos if ctx_pos >= 0 else self.virtual_list.focused_text_cursor_pos(sel[0])
            self.vm.split_block(target_index=sel[0], cursor_position=cursor_pos)

    def _action_merge_blocks(self, target_indices: set[int] | None = None):
        if target_indices is not None:
            raw = target_indices
        else:
            raw = {i for i in self.virtual_list.selected_indices if 0 <= i < len(self.vm.blocks)}
            if len(raw) < 2:
                tl_sel = self._timeline_selected_full_indices()
                if len(tl_sel) >= 2:
                    raw = tl_sel
        sel = {i for i in raw if 0 <= i < len(self.vm.blocks)}
        if len(sel) >= 2:
            if self.editor_stack.currentIndex() == 0:
                self.vm.update_blocks_cache(self.virtual_list.get_blocks())
            new_focus = self.vm.merge_blocks(sel)
            if new_focus != -1:
                self.virtual_list.selected_indices = {new_focus}
                self.virtual_list._render_viewport()
                event_bus.notify.emit("success", f"Đã gộp {len(sel)} khối phụ đề thành 1 khối.", 2000)

    def _action_delete_blocks(self):
        sel = self.virtual_list.selected_indices
        if sel:
            self.vm.update_blocks_cache(self.virtual_list.get_blocks())
            self.vm.delete_blocks(sel)

    def _action_regenerate_range(self):
        sel = sorted(self.virtual_list.selected_indices)
        if not sel:
            event_bus.notify.emit("warning", "Vui lòng chọn các khối lỗi để Regenerate!", 3000)
            return
        self.vm.update_blocks_cache(self.virtual_list.get_blocks())
        start_ms = self.vm.blocks[sel[0]].start_ms
        end_ms = self.vm.blocks[sel[-1]].end_ms
        if end_ms > start_ms:
            self.regenerate_requested.emit(start_ms, end_ms)

    def _undo(self):
        target, ok = self.vm.undo(self.editor_stack.currentIndex())
        if target == "doc":
            if self.doc_editor.document().isUndoAvailable():
                self.doc_editor.undo()
            else:
                event_bus.notify.emit("info", "Không còn thao tác văn bản để hoàn tác.", 1500)
        else:
            if ok:
                event_bus.notify.emit("info", "Đã hoàn tác kịch bản.", 1500)
            else:
                event_bus.notify.emit("info", "Không còn thao tác kịch bản để hoàn tác.", 1500)

    def _redo(self):
        target, ok = self.vm.redo(self.editor_stack.currentIndex())
        if target == "doc":
            if self.doc_editor.document().isRedoAvailable():
                self.doc_editor.redo()
            else:
                event_bus.notify.emit("info", "Không còn thao tác văn bản để làm lại.", 1500)
        else:
            if ok:
                event_bus.notify.emit("info", "Đã làm lại kịch bản.", 1500)
            else:
                event_bus.notify.emit("info", "Không còn thao tác kịch bản để làm lại.", 1500)

    def _restore_original(self):
        from src.ui.components.themed_confirm_dialog import ThemedConfirmDialog
        if ThemedConfirmDialog.ask_confirm(
            self, title="Khôi phục kịch bản", message="Khôi phục nội dung về bản gốc ban đầu?",
            icon_name="rotate_ccw", tone="warning", primary_text="Khôi phục", cancel_text="Hủy",
        ):
            if self.vm.restore_original():
                event_bus.notify.emit("info", "Đã khôi phục về bản gốc ban đầu.", 2000)

    def _open_file_dialog(self):
        file_path, _ = QFileDialog.getOpenFileName(
            self, "Mở tệp kịch bản", "", "Kịch bản & Văn bản (*.srt *.vtt *.txt *.json);;Tất cả tệp (*.*)"
        )
        if file_path:
            self.open_script_file(file_path)

    def open_script_file(self, file_path: str):
        """Người dùng tự mở kịch bản: tìm lại media nguồn (sổ liên kết -> metadata -> cùng tên) thay vì giữ audio cũ."""
        if not self.vm.load_script(file_path):
            event_bus.notify.emit("error", f"Không mở được tệp: {os.path.basename(file_path)}", 3000)
            return
        self._update_editor_control_states()

        match = script_source_registry.resolve(file_path, self.vm.last_cue_end_ms())
        if match.paths:
            self.set_active_audio_files(match.paths)
            if match.via in ("metadata", "sibling"):
                # Liên kết do suy luận: báo để người dùng biết và đổi được nếu app đoán sai
                event_bus.notify.emit("info", f"Đã tự liên kết media nguồn: {self._sources_label(match.paths)}", 3000)
            return

        # Không giữ audio cũ: sóng âm của clip khác làm rechunk / chẻ nhịp thở sai mà không báo lỗi gì
        self._clear_sources()
        hint = "Khi cần phân tích sóng âm, chọn Tệp kịch bản ▸ Liên kết media nguồn..."
        if match.note:
            event_bus.notify.emit("warning", f"{match.note} {hint}", 5000)
        else:
            event_bus.notify.emit("info", f"Chưa tìm thấy media nguồn của kịch bản này. {hint}", 4500)

    def link_sources_interactively(self) -> bool:
        """Cho người dùng tự chọn media nguồn; ghi vào sổ liên kết để lần sau mở kịch bản là tự nhận."""
        if not self.vm.has_content():
            return False
        start_dir = os.path.dirname(self.vm.current_file_path or "")
        if not start_dir and self.active_audio_files:
            start_dir = os.path.dirname(self.active_audio_files[0])
        patterns = " ".join(f"*{ext}" for ext in script_source_registry.MEDIA_EXTENSIONS)
        files, _ = QFileDialog.getOpenFileNames(
            self, "Chọn media nguồn của kịch bản (nhiều clip: chọn tất cả, xếp theo tên)", start_dir,
            f"Media ({patterns});;Tất cả tệp (*.*)"
        )
        if not files:
            return False
        # Kịch bản gộp dựng timeline cộng dồn theo thứ tự clip: hộp chọn tệp trả thứ tự tùy hệ điều hành nên xếp lại
        # theo tên tự nhiên (clip2 trước clip10)
        files.sort(key=lambda p: [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", os.path.basename(p))])

        mismatch = script_source_registry.check_duration(files, self.vm.last_cue_end_ms())
        if mismatch and QMessageBox.question(
            self, "Thời lượng không khớp", f"{mismatch}\n\nVẫn liên kết media này?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No
        ) != QMessageBox.Yes:
            return False

        self.set_active_audio_files(files)
        if self.vm.current_file_path:
            script_source_registry.remember(self.vm.current_file_path, files)
        event_bus.notify.emit("success", f"Đã liên kết media nguồn: {self._sources_label(files)}", 3000)
        return True

    @staticmethod
    def _sources_label(paths: List[str]) -> str:
        return os.path.basename(paths[0]) if len(paths) == 1 else f"{len(paths)} clip ({os.path.basename(paths[0])}...)"

    def _clear_sources(self):
        self.active_audio_files.clear()
        self.vm.active_audio_files = []

    def _save_file(self):
        self._open_export_dialog(as_new=False)

    def _save_as_file(self):
        self._open_export_dialog(as_new=True)

    def _project_path(self) -> str | None:
        """Đường dẫn .sesproj của cửa sổ chính (None khi dự án chưa lưu)."""
        return getattr(self.window(), "project_path", None)

    def _record_script_export(self, path: str):
        """Ghi bản xuất kịch bản vào lịch sử xuất khi tệp nằm trong thư mục exports của dự án."""
        from src.services import export_service
        project_path = self._project_path()
        if not (path and project_path):
            return
        root = export_service.project_exports_root(project_path)
        if not root:
            return
        try:
            inside = os.path.commonpath([os.path.abspath(root), os.path.abspath(path)]) == os.path.abspath(root)
        except ValueError:
            inside = False
        if inside:
            export_service.record_export(project_path, path, kind=export_service.KIND_SUBTITLE,
                                         mode="Kịch bản phụ đề")

    def _open_export_dialog(self, as_new: bool = False):
        if not self.vm.blocks and not self.doc_editor.toPlainText().strip():
            event_bus.notify.emit("warning", "Chưa có nội dung kịch bản để lưu hoặc xuất!", 2500)
            return

        self.vm.update_blocks_cache(self.virtual_list.get_blocks())
        is_multi = bool(self.vm.active_audio_files and len(self.vm.active_audio_files) > 1)
        clip_cnt = len(self.vm.active_audio_files) if is_multi else 1
        default_target = self.vm.current_file_path or ""

        if not default_target and self.vm.active_audio_files:
            first_audio = self.vm.active_audio_files[0]
            base_dir = os.path.dirname(first_audio)
            base_name = "merged_script.srt" if is_multi else os.path.splitext(os.path.basename(first_audio))[0] + ".srt"
            default_target = os.path.join(base_dir, base_name)

        # "Lưu thành tệp mới" = một bản xuất -> vào exports/subtitles của dự án (không ghi đè bản cũ)
        if as_new:
            project_path = self._project_path()
            if project_path:
                from src.services import export_service
                folder = export_service.export_dir(project_path, export_service.KIND_SUBTITLE)
                if folder:
                    stem = os.path.splitext(os.path.basename(default_target))[0] or "kich_ban"
                    ext = os.path.splitext(default_target)[1] or ".srt"
                    default_target = export_service.unique_target(folder, stem, ext)

        from src.ui.components.script_export_dialog import ScriptExportDialog
        diag = ScriptExportDialog(default_path=default_target, is_multi_clip=is_multi, clip_count=clip_cnt, parent=self)
        self.inline_card.present(diag, on_accept=lambda d: self._apply_export(*d.get_export_action()), icon="save")

    def _apply_export(self, action_type: str, fmt: str, target_path: str, include_metadata: bool = False):
        if action_type == "sync_sidecars":
            success, info = self.vm.save_multi_clip_session(self.editor_stack.currentIndex(), self.doc_editor.toPlainText())
            if success:
                event_bus.notify.emit("success", f"Đã đồng bộ {info} kịch bản cục bộ thành công!", 3000)
            else:
                event_bus.notify.emit("error", f"Lỗi đồng bộ: {info}", 3500)
        else:
            if not target_path: return
            # TXT: luôn dựng từ khối để tôn trọng tuỳ chọn metadata, không phụ thuộc chế độ xem đang mở
            if fmt == "txt":
                text = self.vm.build_txt_for_export(bool(include_metadata))
                view_index = 1
            else:
                text = self.doc_editor.toPlainText()
                view_index = self.editor_stack.currentIndex()
            success, info = self.vm.save_to_disk(target_path, view_index, text)
            if success:
                self._update_title_label(os.path.basename(target_path), "accent")
                self._record_script_export(target_path)
                event_bus.notify.emit("success", f"Đã xuất thành công ({info}): {os.path.basename(target_path)}", 3000)
            else:
                event_bus.notify.emit("error", f"Lỗi xuất tệp: {info}", 3500)

    def _eject_script(self):
        from src.ui.components.themed_confirm_dialog import ThemedConfirmDialog
        if self.vm.has_content() and ThemedConfirmDialog.ask_confirm(
            self, title="Đóng kịch bản", message="Đóng kịch bản hiện tại?",
            icon_name="file_text", tone="warning", primary_text="Đóng", cancel_text="Hủy",
        ):
            self.vm.eject_script()
            self.active_audio_files.clear()
            if self.media_studio:
                self.media_studio.set_subtitle_blocks([])
            self._update_editor_control_states()
            event_bus.notify.emit("info", "Đã đóng kịch bản.", 2000)

    def load_script(self, file_path: str):
        self.vm.load_script(file_path)
        self._update_editor_control_states()

    def load_blocks_direct(self, blocks: List[SubtitleBlock], display_title: str, save_path: Optional[str] = None):
        self.vm.load_blocks_direct(blocks, display_title, save_path)
        self._update_editor_control_states()

    def set_active_audio_files(self, paths: list[str]):
        """Gán media nguồn của kịch bản (lưu tách phụ đề về từng file). Timeline do sequence quyết định, không nạp ở đây."""
        self.active_audio_files = list(paths)
        self.vm.active_audio_files = list(paths)
        if self.media_studio:
            self._update_timeline_blocks()

    def save_timeline_script(self) -> bool:
        """Lưu kịch bản nhiều clip về từng file phụ đề (dùng khi đổi sequence mà còn chỉnh sửa chưa lưu)."""
        ok, info = self.vm.save_multi_clip_session(self.editor_stack.currentIndex(), self.doc_editor.toPlainText())
        event_bus.notify.emit("success" if ok else "error", info if ok else f"Lỗi lưu kịch bản: {info}", 3000)
        return ok

    def _update_timeline_blocks(self):
        blocks_to_sync = self.vm.blocks if self.vm.blocks else self.vm.get_timeline_markers()
        self._sync_timeline_markers(blocks_to_sync)

    def _on_audio_loaded(self, audio_path: str, duration_ms: int):
        title = f"{os.path.basename(self.vm.current_file_path or '')} | {os.path.basename(audio_path)}"
        self._update_title_label(title, "accent")
        self._update_timeline_blocks()

    def _on_item_clicked(self, index: int, mode: str = "normal"):
        blocks = self.vm.blocks
        if not (0 <= index < len(blocks)) or not self.media_studio:
            return
        target_block = blocks[index]
        # Khi người dùng đang multi-select (Ctrl/Shift) hoặc chuột phải: KHÔNG giật playhead / cuộn danh sách
        if mode in ("ctrl", "shift", "right_click") or len(self.virtual_list.selected_indices) > 1:
            if len(self.virtual_list.selected_indices) == 1:
                self.media_studio.set_highlight_range(target_block.start_ms, target_block.end_ms, auto_pan=False)
            return

        self._suppress_auto_scroll = True
        try:
            if self.media_studio.is_loaded:
                self.media_studio.seek(target_block.start_ms)
            self.media_studio.set_preview_subtitle_text(target_block.text)
            self.media_studio.set_highlight_range(target_block.start_ms, target_block.end_ms, auto_pan=False)
        finally:
            self._suppress_auto_scroll = False

    def _on_list_block_hovered(self, index: int):
        blocks = self.vm.blocks
        if 0 <= index < len(blocks) and self.media_studio:
            target = blocks[index]
            self.media_studio.set_highlight_range(target.start_ms, target.end_ms, auto_pan=False)

    def _on_list_block_unhovered(self):
        if self.media_studio:
            self.media_studio.clear_highlight_range()

    def _on_timeline_block_hovered(self, index: int):
        blocks = self.vm.blocks
        if 0 <= index < len(blocks) and self.media_studio:
            self.virtual_list.set_hover_index(index)

    def _on_timeline_block_unhovered(self):
        self.virtual_list.clear_hover_index()

    def _open_find_replace_dialog(self):
        if self.editor_stack.currentIndex() == 1 or not self.vm.blocks: return
        card = self.inline_card
        if card.is_open and isinstance(card.current, FindReplaceDialog):
            card.current.focusNextChild()
            return
        card.present(FindReplaceDialog(self, self._find_next_text, self._replace_current_text, self._replace_all_text))

    def _find_next_text(self, fstr: str, case: bool, reg: bool):
        found_idx = self.vm.find_next(fstr, case, reg, self.virtual_list.selected_indices)
        if found_idx != -1:
            self.virtual_list.selected_indices = {found_idx}
            self.virtual_list.verticalScrollBar().setValue(found_idx * self.virtual_list.ITEM_HEIGHT)
            self.virtual_list._render_viewport()
            return True
        event_bus.notify.emit("info", "Không tìm thấy thêm kết quả nào.", 2000)
        return False

    def _replace_current_text(self, fstr: str, rstr: str, case: bool, reg: bool):
        sel = list(self.virtual_list.selected_indices)
        if sel:
            self.vm.update_blocks_cache(self.virtual_list.get_blocks())
            self.vm.replace_current(fstr, rstr, case, reg, sel[0])
        self._find_next_text(fstr, case, reg)

    def _replace_all_text(self, fstr: str, rstr: str, case: bool, reg: bool):
        self.vm.update_blocks_cache(self.virtual_list.get_blocks())
        count, modified = self.vm.replace_all(fstr, rstr, case, reg)
        if count > 0:
            for idx in modified:
                self._flash_block_highlight(idx, True)
            event_bus.notify.emit("success", f"Đã thay thế {count} vị trí!", 2500)
        else:
            event_bus.notify.emit("info", "Không tìm thấy vị trí nào để thay thế.", 2000)
