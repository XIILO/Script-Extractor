# -*- coding: utf-8 -*-
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QWidget,
    QSpinBox, QDoubleSpinBox, QLineEdit, QFileDialog, QMessageBox, QFrame, QComboBox,
    QKeySequenceEdit, QListWidget, QListWidgetItem, QStackedWidget, QScrollArea,
    QSizePolicy, QColorDialog,
)
from PySide6.QtCore import Qt, QRectF, QSize, QVariantAnimation, QEasingCurve
from PySide6.QtGui import QColor, QFontDatabase, QFontMetricsF, QKeySequence, QLinearGradient, QPainter, QPixmap
from src.ui import design_tokens as T
from src.ui.icons import get_icon
from src.ui.shortcut_engine import PowerToysKeySequenceEdit, ShortcutSearchEdit, normalize_sequence_code
from src.ui.theme_manager import theme
from src.ui.components.apple_switch import AppleSwitch
from src.ui.components.model_download_button import ModelDownloadButton
from src.ui.components.scrub_spinbox import ScrubSpinBox
from src.ui.components.segmented_control import SegmentedControl
from src.ui.components.update_controller import UpdateController
from src.ui.components.video_preview import (
    _SubtitleOverlay,
    apply_caption_font_style,
    normalize_preview_caption_style,
    paint_styled_caption,
)
from src.ui.background import run_in_background
from src.ui.panels.whisper_panel import EditableModelCombo
from src.core.event_bus import event_bus
from src.core.system_settings import (
    DEFAULT_LOCAL_LLM_CONFIG,
    DEFAULT_PREVIEW_CAPTION_STYLE,
    DEFAULT_SHORTCUTS,
    DEFAULT_TTS_CONFIG,
    SystemSettingsManager,
)
from src.core.version import APP_VERSION
from src.processors.subtitle_translator import (
    BUILTIN_TRANSLATION_STYLES,
    TARGET_LANGUAGES,
    resolve_translation_style,
)
from src.services.llm_api_service import (
    BUILTIN_PROVIDER_ID,
    DEFAULT_LLM_CONFIG,
    LLMAPIService,
    LLM_PROVIDERS,
)
from src.services import local_llm
from src.services.local_llm import list_builtin_models, resolve_model_id

# Kích thước chuẩn chung cho các ô nhập / combobox / nút ở cột phải để thẳng trục dọc
CONTROL_W = T.SETTINGS_CONTROL_W
CONTROL_H = T.SETTINGS_CONTROL_H

# (icon, tên trang) - thứ tự = chỉ số trang trong pages
SETTINGS_PAGES = (
    ("sun", "Giao diện"),
    ("sparkles", "Cấu hình AI"),
    ("layers", "Rechunk"),
    ("scissors", "Cắt & Gộp"),
    ("settings", "Hệ thống"),
    ("zap", "Phím tắt"),
)
AI_PAGE_INDEX = 1
RECHUNK_PAGE_INDEX = 2
BLOCK_EDIT_PAGE_INDEX = 3
SYSTEM_PAGE_INDEX = 4
SHORTCUTS_PAGE_INDEX = 5

# Phím tắt nhóm theo đối tượng chịu tác động, để người dùng tìm theo "đang làm việc với cái gì"
SHORTCUT_GROUPS = (
    ("Dự án & Tệp tin", (
        ("new_project", "Dự án mới"),
        ("open_project", "Mở dự án"),
        ("save_project", "Lưu dự án & phụ đề"),
        ("add_media", "Thêm tệp Media vào Pool"),
        ("open_script", "Mở tệp kịch bản"),
        ("save_as_script", "Lưu kịch bản thành tệp mới"),
        ("export_xml", "Xuất Timeline XML"),
        ("close_script", "Đóng kịch bản hiện tại"),
        ("exit_app", "Thoát ứng dụng"),
    )),
    ("Chỉnh sửa & Media Pool", (
        ("undo", "Hoàn tác"),
        ("redo", "Làm lại"),
        ("select_all", "Chọn tất cả (Timeline / Media Pool / Kịch bản)"),
        ("delete_selection", "Xoá mục đang chọn (Timeline / Media Pool / Kịch bản)"),
        ("timeline_copy", "Sao chép khối phụ đề / marker trên Timeline"),
        ("timeline_cut", "Cắt khối phụ đề / marker trên Timeline"),
        ("timeline_paste", "Dán khối phụ đề / marker tại Playhead"),
        ("group_clips", "Gom tài nguyên thành Bin / Nhóm"),
        ("ungroup_clips", "Rã nhóm Bin"),
        ("find_or_speed", "Tìm & Thay thế / Đổi tốc độ clip (đang chọn clip)"),
    )),
    ("Phát lại & Màn hình xem", (
        ("play_pause", "Phát / Tạm dừng (Space)"),
        ("play_pause_k", "Dừng phát (Shuttle Stop — K)"),
        ("step_backward", "Tua ngược (Shuttle Left — J)"),
        ("step_forward", "Phát / Tăng tốc tiến (Shuttle Right — L)"),
        ("play_around", "Phát thử quanh Playhead rồi quay về (Play Around)"),
        ("play_in_out", "Phát vùng In/Out"),
        ("step_backward_fast", "Lùi nhanh 5 giây"),
        ("step_forward_fast", "Tua nhanh 5 giây"),
        ("toggle_mute", "Bật / Tắt tiếng"),
        ("jump_start", "Về đầu Timeline (hoặc điểm In nếu đang có In/Out)"),
        ("jump_end", "Đến cuối Timeline (hoặc điểm Out nếu đang có In/Out)"),
        ("toggle_fullscreen", "Toàn màn hình khung xem video"),
    )),
    ("Khối phụ đề", (
        ("caption_mark_in", "Đặt điểm đầu khối phụ đề mới tại playhead"),
        ("caption_mark_out", "Chốt điểm cuối & tạo khối phụ đề mới tại playhead"),
        ("razor_cut", "Cắt khối tại playhead"),
        ("split_block", "Tách khối tại con trỏ"),
        ("join_blocks", "Gộp các khối đang chọn"),
        ("jump_prev", "Nhảy về biên trước (Track C / V / A / Marker bật Target)"),
        ("jump_next", "Nhảy tới biên sau (Track C / V / A / Marker bật Target)"),
        ("toggle_editor_mode", "Chuyển chế độ Khối / Soạn thảo Văn bản"),
        ("toggle_metadata", "Bật / Tắt Metadata Header"),
    )),
    ("Công cụ timeline & Marker", (
        ("tool_select", "Công cụ chọn (Selection Tool)"),
        ("tool_track_forward", "Chọn theo track về sau (Track Select Forward)"),
        ("tool_track_backward", "Chọn theo track về trước (Track Select Backward)"),
        ("toggle_snap", "Bật / Tắt hít nam châm (Snap)"),
        ("toggle_enable", "Bật / Tắt (Enable / Disable) clip hoặc khối phụ đề"),
        ("zoom_in", "Phóng to dòng thời gian"),
        ("zoom_out", "Thu nhỏ dòng thời gian"),
        ("zoom_reset", "Đặt lại thu phóng dòng thời gian"),
        ("zoom_fit_toggle", "Vừa khung timeline / phóng 200%"),
        ("mark_in", "Đặt điểm In tại playhead"),
        ("mark_out", "Đặt điểm Out tại playhead"),
        ("clear_in_out", "Xoá điểm In/Out"),
        ("trim_start_to_playhead", "Cắt đầu khối phụ đề tới playhead"),
        ("trim_end_to_playhead", "Cắt cuối khối phụ đề tới playhead"),
        ("edge_to_playhead", "Extend to Playhead — dời mép phụ đề / marker tới playhead"),
        ("add_marker", "Thêm marker tại playhead (đang chọn clip: marker của clip)"),
        ("marker_in", "Đặt điểm đầu Marker vùng tại playhead (Marker In)"),
        ("marker_out", "Đặt điểm cuối Marker vùng tại playhead (Marker Out) và tạo vùng"),
        ("toggle_in_out", "Gộp 1 phím: bấm lần 1 đặt điểm In, lần 2 đặt điểm Out"),
        ("toggle_marker_region", "Gộp 1 phím: bấm lần 1 Marker In, lần 2 Marker Out và tạo vùng"),
        ("next_marker", "Nhảy tới marker sau"),
        ("prev_marker", "Nhảy về marker trước"),
    )),
    ("Tác vụ & Điều hướng", (
        ("run_ai", "Trích xuất phụ đề"),
        ("recompute_or_regen", "Regenerate đoạn chọn / Tính toán lại Timeline"),
        ("open_settings", "Mở Cài đặt"),
        ("go_home", "Về trang chủ"),
        ("toggle_ai_panel", "Bật / Tắt Khung Trợ lý AI"),
        ("page_media", "Mở Media Pool"),
        ("page_script", "Mở Biên tập kịch bản"),
        ("page_audio", "Mở Điều chỉnh âm thanh"),
        ("page_autoedit", "Mở Dựng phim tự động"),
    )),
)
SHORTCUT_LABELS = {key: label for _group, items in SHORTCUT_GROUPS for key, label in items}

RESTART_HINT = "Cần khởi động lại ứng dụng để áp dụng."


class _ModeFadeOverlay(QWidget):
    """Lớp ảnh chụp cũ mờ dần khi đổi nhóm phương pháp, tránh nháy trắng hay giật vị trí."""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self._pixmap: QPixmap | None = None
        self._opacity: float = 0.0
        self.hide()

    def set_snapshot(self, pixmap: QPixmap, opacity: float = 1.0) -> None:
        self._pixmap = pixmap
        self._opacity = max(0.0, min(1.0, float(opacity)))
        self.update()

    def set_opacity(self, opacity: float) -> None:
        self._opacity = max(0.0, min(1.0, float(opacity)))
        self.update()

    def paintEvent(self, _event) -> None:
        if self._pixmap is None or self._pixmap.isNull() or self._opacity <= 0.005:
            return
        p = QPainter(self)
        try:
            p.setOpacity(self._opacity)
            p.drawPixmap(0, 0, self._pixmap)
        finally:
            p.end()


class _SmoothModeStack(QWidget):
    """
    Khung chuyển đổi nhóm thông số theo phương pháp chia câu (không gắn QLayout trực tiếp để Qt đọc đúng
    heightForWidth / sizeHint theo trang đang mở, tránh QStackedLayout cộng chiều cao trang ẩn).
    Khoá vẽ khi hoán đổi + nội suy chiều cao (OutCubic) và mờ dần ảnh cũ -> mượt, không nháy, không lệch trục.
    """

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._pages: list[QWidget] = []
        self._current_idx: int = -1

        self._overlay = _ModeFadeOverlay(self)
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(165)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._on_anim_step)
        self._anim.finished.connect(self._on_anim_finished)
        self._start_h = 0
        self._end_h = 0

    def add_page(self, widget: QWidget) -> int:
        widget.setParent(self)
        widget.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        idx = len(self._pages)
        self._pages.append(widget)
        if self._current_idx < 0:
            self._current_idx = 0
            widget.show()
        else:
            widget.hide()
        return idx

    def current_index(self) -> int:
        return self._current_idx

    def count(self) -> int:
        return len(self._pages)

    def _current_page(self) -> QWidget | None:
        if 0 <= self._current_idx < len(self._pages):
            return self._pages[self._current_idx]
        return None

    def _measure_page_height(self, widget: QWidget | None, width: int | None = None) -> int:
        if widget is None:
            return 0
        w = self.width() if width is None else width
        lay = widget.layout()
        if w > 20 and lay is not None:
            if lay.hasHeightForWidth():
                h = lay.heightForWidth(w)
                if h > 0:
                    return h
            lay.activate()
        return max(0, widget.sizeHint().height())

    def _layout_active_page(self) -> None:
        cur = self._current_page()
        if cur is None:
            return
        w = max(1, self.width())
        h = max(1, self._measure_page_height(cur, width=w))
        cur.setGeometry(0, 0, w, h)
        if cur.layout() is not None:
            cur.layout().activate()

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        if self._anim.state() == QVariantAnimation.Running and self.maximumHeight() < 16777215:
            return max(1, self.maximumHeight())
        return self._measure_page_height(self._current_page(), width=width)

    def sizeHint(self) -> QSize:
        if self._anim.state() == QVariantAnimation.Running and self.maximumHeight() < 16777215:
            return QSize(max(1, self.width()), max(1, self.maximumHeight()))
        cur = self._current_page()
        if cur is None:
            return super().sizeHint()
        return QSize(max(1, cur.sizeHint().width()), self._measure_page_height(cur))

    def minimumSizeHint(self) -> QSize:
        if self._anim.state() == QVariantAnimation.Running and self.maximumHeight() < 16777215:
            return QSize(0, max(1, self.maximumHeight()))
        cur = self._current_page()
        if cur is None:
            return super().minimumSizeHint()
        return QSize(0, self._measure_page_height(cur))

    def _find_scroll_viewport(self) -> QWidget | None:
        p = self.parentWidget()
        while p is not None:
            if isinstance(p, QScrollArea):
                return p.viewport()
            p = p.parentWidget()
        return self.parentWidget()

    def set_current_index(self, idx: int, *, animate: bool = True) -> None:
        if not (0 <= idx < len(self._pages)):
            return
        if idx == self._current_idx and self._anim.state() != QVariantAnimation.Running:
            return

        if self._anim.state() == QVariantAnimation.Running:
            self._anim.stop()
            self._overlay.hide()

        vp = self._find_scroll_viewport()
        can_animate = bool(animate and self.isVisible() and self.width() > 20 and self.height() > 0)

        if not can_animate:
            if vp is not None:
                vp.setUpdatesEnabled(False)
            try:
                self._overlay.hide()
                self.setMinimumHeight(0)
                self.setMaximumHeight(16777215)
                self._current_idx = idx
                for i, page in enumerate(self._pages):
                    page.setVisible(i == idx)
                self._layout_active_page()
                self.updateGeometry()
            finally:
                if vp is not None:
                    vp.setUpdatesEnabled(True)
            return

        old_pix = self.grab()
        start_h = max(1, self.height())
        if vp is not None:
            vp.setUpdatesEnabled(False)
        try:
            self._current_idx = idx
            target = self._pages[idx]
            end_h = max(1, self._measure_page_height(target, width=self.width()))
            target.setGeometry(0, 0, self.width(), end_h)
            if target.layout() is not None:
                target.layout().activate()
            for i, page in enumerate(self._pages):
                page.setVisible(i == idx)
            self._start_h = start_h
            self._end_h = end_h
            self.setFixedHeight(start_h)
            self._overlay.setGeometry(0, 0, self.width(), start_h)
            self._overlay.set_snapshot(old_pix, 1.0)
            self._overlay.raise_()
            self._overlay.show()
        finally:
            if vp is not None:
                vp.setUpdatesEnabled(True)

        self._anim.setDuration(135 if start_h == end_h else 165)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.start()

    def _on_anim_step(self, progress) -> None:
        t = float(progress)
        cur_h = max(1, int(round(self._start_h + (self._end_h - self._start_h) * t)))
        if self.height() != cur_h:
            self.setFixedHeight(cur_h)
        fade = max(0.0, 1.0 - t * 1.65)
        if fade > 0.01:
            self._overlay.setGeometry(0, 0, self.width(), cur_h)
            self._overlay.set_opacity(fade)
        elif self._overlay.isVisible():
            self._overlay.hide()

    def _on_anim_finished(self) -> None:
        self._overlay.hide()
        self.setMinimumHeight(0)
        self.setMaximumHeight(16777215)
        self._layout_active_page()
        self.updateGeometry()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._layout_active_page()
        if self._overlay.isVisible():
            self._overlay.setGeometry(self.rect())


class _CaptionStylePreview(QFrame):
    """Khung xem trước trực tiếp kiểu phụ đề trên màn hình Video / Toàn màn hình."""

    SAMPLE_TEXT = "Xin chào! Đây là phụ đề mẫu\nkhi xem video & Toàn màn hình (F)"

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("captionStylePreview")
        self.setFixedHeight(124)
        self._style = dict(DEFAULT_PREVIEW_CAPTION_STYLE)
        self.setStyleSheet(
            "QFrame#captionStylePreview { border: 1px solid @{outline_variant}; border-radius: 10px; background: #14161D; }"
        )

    def set_style(self, style: dict) -> None:
        self._style = normalize_preview_caption_style(style)
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        inner = QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)
        grad = QLinearGradient(inner.topLeft(), inner.bottomRight())
        grad.setColorAt(0.0, QColor("#171A24"))
        grad.setColorAt(0.55, QColor("#1F2433"))
        grad.setColorAt(1.0, QColor("#12141B"))
        p.setPen(Qt.NoPen)
        p.setBrush(grad)
        p.drawRoundedRect(inner, 9.0, 9.0)

        if not self._style.get("enabled", True):
            p.setPen(QColor(180, 185, 198, 170))
            p.drawText(inner, Qt.AlignCenter, "Đã tắt hiển thị phụ đề trên khung xem")
            p.end()
            return

        sim_h = max(240, int(inner.height() * 2.2))
        font, pad_x, pad_y = apply_caption_font_style(self.font(), self._style, sim_h, is_fullscreen=False)
        fm = QFontMetricsF(font)
        max_w_ratio = max(0.40, min(0.95, int(self._style.get("max_width_pct", 78)) / 100.0))
        max_text_w = max(60.0, inner.width() * max_w_ratio - 2.0 * pad_x)
        lines = _SubtitleOverlay._wrap(self.SAMPLE_TEXT, fm, max_text_w)
        line_h = fm.height()
        outline_extra = (
            float(max(1, min(6, int(self._style.get("outline_width", 2) or 2)))) * 2.0
            if self._style.get("outline_enabled", False)
            else 0.0
        )
        text_w = max(fm.horizontalAdvance(ln) for ln in lines) + outline_extra
        box_w = min(inner.width() - 16.0, text_w + 2.0 * pad_x + 2.0)
        box_h = min(inner.height() - 12.0, line_h * len(lines) + 2.0 * pad_y + outline_extra * 0.5 + 1.0)
        bx = inner.center().x() - box_w / 2.0
        margin_px = max(6.0, inner.height() * (max(2, min(30, int(self._style.get("margin_v_pct", 6)))) / 100.0))
        pos = str(self._style.get("position", "bottom") or "bottom")
        if pos == "top":
            by = inner.top() + margin_px
        elif pos == "middle":
            by = inner.center().y() - box_h / 2.0
        else:
            by = inner.bottom() - margin_px - box_h
        paint_styled_caption(p, QRectF(bx, by, box_w, box_h), lines, font, pad_y, self._style)
        p.end()


class SystemSettingsDialog(QDialog):
    """
    Cài đặt hệ thống theo mẫu Settings của pyqt6-ui-designer: điều hướng dọc bên trái, mỗi trang là các khối
    nhóm, mỗi dòng "tên + mô tả | điều khiển". Thay cho 3 tab cũ nhồi nhãn dài kiểu form (nhãn và ô lệch cột).
    """
    def __init__(self, parent=None, ai_panel: QWidget | None = None, start_page: int = 0, llm_base_dir: str | None = None):
        super().__init__(parent)
        # Panel Cấu hình AI thuộc cửa sổ chính (trích xuất đọc cấu hình từ đó): chỉ mượn để hiển thị.
        # Chụp cấu hình lúc mở để Hủy trả lại đúng như cũ, giống các mục khác của hộp thoại
        self._ai_panel = ai_panel
        self._ai_snapshot = ai_panel.get_config() if ai_panel is not None else None
        self._llm_base_dir = llm_base_dir
        self._start_page = start_page
        self.setObjectName("settingsDialog")
        self.setWindowTitle("Cài đặt")
        # Đủ rộng để phần tên + mô tả bên trái không bị cột điều khiển ép thành nhiều dòng hẹp
        self.resize(840, 560)
        self.setMinimumSize(760, 480)
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowContextHelpButtonHint)
        self.manager = SystemSettingsManager()
        self._shortcut_edits: dict[str, QKeySequenceEdit] = {}
        self._shortcut_group_widgets: list[tuple[QLabel | None, QFrame, list[tuple[QWidget, str, str, QKeySequenceEdit]]]] = []
        self._page_builders = (
            self._page_appearance,
            self._page_ai,
            self._page_rechunk,
            self._page_block_edit,
            self._page_system,
            self._page_shortcuts,
        )
        self._page_built = [False] * len(SETTINGS_PAGES)
        self._build_ui()
        theme.theme_changed.connect(self._on_theme_changed)
        self.destroyed.connect(self._disconnect_theme_signal)

    # ------------------------------------------------------------------ Khung
    def _build_ui(self):
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        nav_pane = QFrame(self)
        nav_pane.setObjectName("settingsNavPane")
        nav_pane.setAttribute(Qt.WA_StyledBackground, True)
        nav_pane.setFixedWidth(200)
        nav_lay = QVBoxLayout(nav_pane)
        nav_lay.setContentsMargins(0, 0, 0, 0)
        nav_lay.setSpacing(0)

        lbl_nav = QLabel("Cài đặt", nav_pane)
        lbl_nav.setObjectName("settingsNavHeader")
        nav_lay.addWidget(lbl_nav)

        self.nav = QListWidget(nav_pane)
        self.nav.setObjectName("settingsNav")
        self.nav.setIconSize(QSize(16, 16))
        self.nav.setFocusPolicy(Qt.NoFocus)
        for icon_name, label in SETTINGS_PAGES:
            item = QListWidgetItem(get_icon(icon_name, "text_secondary", 16), label)
            item.setSizeHint(QSize(0, 36))
            self.nav.addItem(item)
        nav_lay.addWidget(self.nav, 1)
        root.addWidget(nav_pane)

        right = QWidget(self)
        right.setObjectName("settingsContent")
        right.setAttribute(Qt.WA_StyledBackground, True)
        right_lay = QVBoxLayout(right)
        right_lay.setContentsMargins(0, 0, 0, 0)
        right_lay.setSpacing(0)
        root.addWidget(right, 1)

        self.pages = QStackedWidget(right)
        right_lay.addWidget(self.pages, 1)
        for _ in SETTINGS_PAGES:
            ph = QWidget(self.pages)
            ph.setObjectName("settingsPageBody")
            self.pages.addWidget(ph)

        init_idx = self._start_page if 0 <= self._start_page < len(SETTINGS_PAGES) else 0
        self._ensure_page_built(init_idx)
        self.pages.setCurrentIndex(init_idx)
        self.nav.currentRowChanged.connect(self._on_nav_changed)
        self.nav.blockSignals(True)
        self.nav.setCurrentRow(init_idx)
        self.nav.blockSignals(False)

        footer_frame = QFrame(right)
        footer_frame.setObjectName("settingsFooter")
        footer_frame.setAttribute(Qt.WA_StyledBackground, True)
        footer = QHBoxLayout(footer_frame)
        footer.setContentsMargins(28, T.SPACING_SM + 4, 28, T.SPACING_MD)
        footer.setSpacing(T.SPACING_SM)
        btn_reset = QPushButton("Khôi phục mặc định", footer_frame)
        btn_reset.setObjectName("settingsGhostButton")
        btn_reset.setCursor(Qt.PointingHandCursor)
        btn_reset.clicked.connect(self._action_reset_defaults)
        footer.addWidget(btn_reset)
        footer.addStretch(1)
        btn_cancel = QPushButton("Hủy", footer_frame)
        btn_cancel.setCursor(Qt.PointingHandCursor)
        btn_cancel.clicked.connect(self.reject)
        footer.addWidget(btn_cancel)
        btn_save = QPushButton("Lưu thay đổi", footer_frame)
        btn_save.setObjectName("primaryButton")
        btn_save.setCursor(Qt.PointingHandCursor)
        btn_save.setDefault(True)
        btn_save.clicked.connect(self._action_save)
        footer.addWidget(btn_save)
        for b in (btn_reset, btn_cancel, btn_save):
            b.setFixedHeight(T.CONTROL_HEIGHT + 4)
        btn_save.setMinimumWidth(112)
        right_lay.addWidget(footer_frame)

    def _ensure_page_built(self, idx: int) -> None:
        if not (0 <= idx < len(SETTINGS_PAGES)) or self._page_built[idx]:
            return
        self.pages.setUpdatesEnabled(False)
        try:
            widget = self._page_builders[idx]()
            old = self.pages.widget(idx)
            self.pages.insertWidget(idx, widget)
            if old is not None:
                self.pages.removeWidget(old)
                old.deleteLater()
            self._page_built[idx] = True
            self._load_page_values(idx)
        finally:
            self.pages.setUpdatesEnabled(True)

    def _on_nav_changed(self, idx: int) -> None:
        if not (0 <= idx < len(SETTINGS_PAGES)):
            return
        self._ensure_page_built(idx)
        self.pages.setCurrentIndex(idx)

    def prepare_open(self, start_page: int = 0):
        """Chuẩn bị mở lại dialog đã tạo sẵn (tránh dựng lại toàn bộ trang không dùng)."""
        self._llm_probe_seq = getattr(self, "_llm_probe_seq", 0) + 1
        if hasattr(self, "btn_llm_api_test"):
            self.btn_llm_api_test.setEnabled(True)
            self.btn_llm_api_test.setText("Kiểm tra kết nối")
        self._ai_snapshot = self._ai_panel.get_config() if self._ai_panel is not None else None
        idx = start_page if 0 <= start_page < len(SETTINGS_PAGES) else 0
        self._ensure_page_built(idx)
        self._load_values_to_ui()
        self.nav.setCurrentRow(idx)
        self.show()

    def _make_page(self, title: str, subtitle: str = "") -> tuple[QWidget, QVBoxLayout]:
        """Trang cuộn được: tiêu đề + mô tả, mở rộng đều toàn khung thay vì bó hẹp 780px lệch trái."""
        scroll = QScrollArea()
        scroll.setObjectName("settingsScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        body = QWidget()
        body.setObjectName("settingsPageBody")
        body.setAttribute(Qt.WA_StyledBackground, True)
        body_lay = QVBoxLayout(body)
        body_lay.setContentsMargins(28, 22, 28, 12)
        body_lay.setSpacing(0)

        inner = QWidget(body)
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(T.SPACING_SM)
        lbl_title = QLabel(title, inner)
        lbl_title.setObjectName("settingsPageTitle")
        lay.addWidget(lbl_title)
        if subtitle:
            lbl_sub = QLabel(subtitle, inner)
            lbl_sub.setObjectName("settingsHint")
            lbl_sub.setWordWrap(True)
            lay.addWidget(lbl_sub)
        lay.addSpacing(T.SPACING_SM)
        body_lay.addWidget(inner, 1)
        scroll.setWidget(body)
        return scroll, lay

    def _add_group(self, page_lay: QVBoxLayout, title: str, rows: list[QWidget]) -> tuple[QLabel | None, QFrame]:
        """Khối nhóm: tên nhóm nhỏ phía trên, các dòng nằm trong 1 khối nền bo góc kèm vạch phân tách mảnh.

        Các dòng được sắp theo *loại điều khiển* (giá trị → công tắc → nút hành động) để công tắc
        luôn nằm liền nhau, không bị tách rời bởi ô số hay nút bấm.
        """
        rows = self._sort_rows_by_control(rows)
        self._unify_control_widths(rows)
        lbl = None
        if title:
            lbl = QLabel(title)
            lbl.setObjectName("settingsGroupTitle")
            page_lay.addWidget(lbl)
        card = QFrame()
        card.setObjectName("settingsCard")
        card.setAttribute(Qt.WA_StyledBackground, True)
        card_lay = QVBoxLayout(card)
        card_lay.setContentsMargins(T.SPACING_MD, T.SPACING_XS, T.SPACING_MD, T.SPACING_XS)
        card_lay.setSpacing(0)
        for idx, row in enumerate(rows):
            if idx > 0:
                div = QFrame(card)
                div.setObjectName("settingsRowDivider")
                div.setFixedHeight(1)
                card_lay.addWidget(div)
            card_lay.addWidget(row)
        page_lay.addWidget(card)
        page_lay.addSpacing(T.SPACING_SM)
        return lbl, card

    @staticmethod
    def _row_control(row: QWidget) -> QWidget | None:
        """Điều khiển nằm bên phải của một dòng cài đặt (widget cuối trong layout của dòng)."""
        lay = row.layout()
        if lay is None:
            return None
        for index in range(lay.count() - 1, -1, -1):
            widget = lay.itemAt(index).widget()
            if widget is not None:
                return widget
        return None

    @classmethod
    def _row_rank(cls, row: QWidget) -> int:
        """Thứ hạng loại điều khiển: 0 = giá trị, 1 = công tắc, 2 = nút hành động.

        Dòng không nhận diện được xếp vào nhóm "giá trị" để giữ nguyên vị trí tương đối.
        """
        control = cls._row_control(row)
        if isinstance(control, AppleSwitch):
            return 1
        if isinstance(control, (SegmentedControl, QSpinBox, QComboBox, QLineEdit, QKeySequenceEdit)):
            return 0
        if isinstance(control, QPushButton):
            return 2
        return 0

    @classmethod
    def _sort_rows_by_control(cls, rows: list[QWidget]) -> list[QWidget]:
        """Sắp xếp ổn định các dòng theo loại điều khiển (cùng loại giữ nguyên thứ tự khai báo)."""
        return sorted(rows, key=cls._row_rank)

    #: Các điều khiển được chuẩn hoá cùng bề rộng trong một khối (công tắc giữ nguyên cỡ nhỏ).
    WIDENABLE_CONTROLS = (SegmentedControl, QSpinBox, QComboBox, QLineEdit, QKeySequenceEdit, QPushButton)

    @classmethod
    def _unify_control_widths(cls, rows: list[QWidget]) -> None:
        """Chuẩn hoá điều khiển trong cùng khối: lấy control RỘNG NHẤT làm mốc.

        Trước đây mỗi loại một cỡ (segmented ~230px, ô số 200px) nên cột điều khiển so le,
        không thẳng hàng. Nay mọi control tối thiểu rộng CONTROL_W như tab Cấu hình AI.
        """
        controls = [c for c in (cls._row_control(row) for row in rows)
                    if isinstance(c, cls.WIDENABLE_CONTROLS)]
        if not controls:
            return
        target = max(CONTROL_W, min(max(c.sizeHint().width() for c in controls), 360))
        for control in controls:
            control.setFixedWidth(target)
            # Nút phân đoạn có khung đệm quanh nút: ép về CONTROL_H là cắt mất mép dưới
            if not isinstance(control, SegmentedControl):
                control.setFixedHeight(CONTROL_H)

    @staticmethod
    def _row(title: str, desc: str, control: QWidget) -> QWidget:
        """Dòng cài đặt: tên (+ mô tả ngắn) bên trái, điều khiển canh phải thẳng trục."""
        row = QWidget()
        lay = QHBoxLayout(row)
        lay.setContentsMargins(0, T.SPACING_SM + 2, 0, T.SPACING_SM + 2)
        lay.setSpacing(T.SPACING_LG)
        text_box = QVBoxLayout()
        text_box.setSpacing(2)
        lbl = QLabel(title, row)
        lbl.setObjectName("settingsRowTitle")
        lbl.setWordWrap(True)  # tên dài (tab Phím tắt) không được đẩy điều khiển tràn khỏi khung
        text_box.addWidget(lbl)
        if desc:
            lbl_desc = QLabel(desc, row)
            lbl_desc.setObjectName("settingsHint")
            lbl_desc.setWordWrap(True)
            text_box.addWidget(lbl_desc)
        lay.addLayout(text_box, 1)
        lay.addWidget(control, 0, Qt.AlignRight | Qt.AlignVCenter)
        return row

    # ------------------------------------------------------------------ Trang
    def _page_appearance(self) -> QWidget:
        page, lay = self._make_page("Giao diện")
        self.chk_show_clip_names = AppleSwitch()
        self.chk_show_info_toasts = AppleSwitch()
        self._add_group(lay, "", [
            self._row("Tên clip trên sóng âm", "Hiển thị nhãn tên clip trực tiếp trên timeline.", self.chk_show_clip_names),
            self._row(
                "Thông báo góc màn hình",
                "Hiện thêm thông báo thành công/thông tin (cảnh báo và lỗi luôn bật).",
                self.chk_show_info_toasts,
            ),
        ])

        lbl_cap_sec = QLabel("Phụ đề trên khung xem & Toàn màn hình (F)")
        lbl_cap_sec.setObjectName("settingsGroupTitle")
        lay.addWidget(lbl_cap_sec)
        self._pv_caption_preview = _CaptionStylePreview(page)
        lay.addWidget(self._pv_caption_preview)
        lay.addSpacing(T.SPACING_XS)

        self.chk_pv_cap_enabled = AppleSwitch()
        self.cmb_pv_cap_font = QComboBox()
        self.cmb_pv_cap_font.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.cmb_pv_cap_font.setMinimumContentsLength(10)
        self.cmb_pv_cap_font.addItem("Mặc định hệ thống", "")
        for fam in QFontDatabase.families():
            self.cmb_pv_cap_font.addItem(fam, fam)

        self.spin_pv_cap_size = ScrubSpinBox()
        self.spin_pv_cap_size.setRange(60, 220)
        self.spin_pv_cap_size.setSingleStep(5)
        self.spin_pv_cap_size.setSuffix(" %")

        self.cmb_pv_cap_weight = QComboBox()
        self.cmb_pv_cap_weight.addItem("Thường (Regular)", "normal")
        self.cmb_pv_cap_weight.addItem("Vừa (Medium)", "medium")
        self.cmb_pv_cap_weight.addItem("Bán đậm (Mặc định)", "semibold")
        self.cmb_pv_cap_weight.addItem("Đậm (Bold)", "bold")

        self.chk_pv_cap_italic = AppleSwitch()

        self.btn_pv_cap_text_color = QPushButton("#FFFFFF")
        self._pv_cap_text_color = "#FFFFFF"
        self.btn_pv_cap_text_color.clicked.connect(lambda: self._pick_pv_caption_color("text"))

        self.spin_pv_cap_text_opacity = ScrubSpinBox()
        self.spin_pv_cap_text_opacity.setRange(20, 100)
        self.spin_pv_cap_text_opacity.setSingleStep(5)
        self.spin_pv_cap_text_opacity.setSuffix(" %")

        self.chk_pv_cap_bg = AppleSwitch()
        self.btn_pv_cap_bg_color = QPushButton("#0C0C10")
        self._pv_cap_bg_color = "#0C0C10"
        self.btn_pv_cap_bg_color.clicked.connect(lambda: self._pick_pv_caption_color("bg"))

        self.spin_pv_cap_bg_opacity = ScrubSpinBox()
        self.spin_pv_cap_bg_opacity.setRange(0, 100)
        self.spin_pv_cap_bg_opacity.setSingleStep(5)
        self.spin_pv_cap_bg_opacity.setSuffix(" %")

        self.spin_pv_cap_bg_radius = ScrubSpinBox()
        self.spin_pv_cap_bg_radius.setRange(0, 24)
        self.spin_pv_cap_bg_radius.setSuffix(" px")

        self.chk_pv_cap_outline = AppleSwitch()
        self.btn_pv_cap_outline_color = QPushButton("#000000")
        self._pv_cap_outline_color = "#000000"
        self.btn_pv_cap_outline_color.clicked.connect(lambda: self._pick_pv_caption_color("outline"))

        self.spin_pv_cap_outline_width = ScrubSpinBox()
        self.spin_pv_cap_outline_width.setRange(1, 6)
        self.spin_pv_cap_outline_width.setSuffix(" px")

        self.chk_pv_cap_shadow = AppleSwitch()

        self.cmb_pv_cap_pos = QComboBox()
        self.cmb_pv_cap_pos.addItem("Dưới cùng", "bottom")
        self.cmb_pv_cap_pos.addItem("Giữa màn hình", "middle")
        self.cmb_pv_cap_pos.addItem("Trên cùng", "top")

        self.spin_pv_cap_margin = ScrubSpinBox()
        self.spin_pv_cap_margin.setRange(2, 30)
        self.spin_pv_cap_margin.setSuffix(" %")

        self.spin_pv_cap_width = ScrubSpinBox()
        self.spin_pv_cap_width.setRange(40, 95)
        self.spin_pv_cap_width.setSingleStep(2)
        self.spin_pv_cap_width.setSuffix(" %")

        self.btn_pv_cap_reset = QPushButton("Đặt lại kiểu mặc định")
        self.btn_pv_cap_reset.clicked.connect(self._reset_pv_caption_style)

        self._add_group(lay, "", [
            self._row("Phông chữ", "Chọn phông chữ hiển thị trên khung xem và toàn màn hình.", self.cmb_pv_cap_font),
            self._row("Cỡ chữ (%)", "Tỉ lệ phóng to / thu nhỏ chữ theo kích thước video.", self.spin_pv_cap_size),
            self._row("Độ đậm chữ", "Độ dày nét chữ phụ đề.", self.cmb_pv_cap_weight),
            self._row("Màu chữ", "Bấm để chọn màu chữ phụ đề.", self.btn_pv_cap_text_color),
            self._row("Độ mờ chữ (%)", "Độ đậm/trong suốt của chữ (20–100%).", self.spin_pv_cap_text_opacity),
            self._row("Màu nền hộp", "Bấm để chọn màu khung nền phía sau phụ đề.", self.btn_pv_cap_bg_color),
            self._row("Độ mờ nền (%)", "Độ mờ của khung nền (0% = trong suốt hoàn toàn).", self.spin_pv_cap_bg_opacity),
            self._row("Bo góc nền", "Độ bo tròn bốn góc của khung nền phụ đề.", self.spin_pv_cap_bg_radius),
            self._row("Màu viền chữ", "Màu đường viền bao quanh nét chữ.", self.btn_pv_cap_outline_color),
            self._row("Độ dày viền chữ", "Độ dày đường viền (1–6 px) khi bật Viền chữ.", self.spin_pv_cap_outline_width),
            self._row("Vị trí hiển thị", "Đặt phụ đề ở dưới cùng, giữa, hoặc trên cùng video.", self.cmb_pv_cap_pos),
            self._row("Khoảng cách mép (%)", "Khoảng lề so với cạnh trên/dưới vùng video.", self.spin_pv_cap_margin),
            self._row("Chiều rộng tối đa (%)", "Giới hạn bề ngang hộp phụ đề trước khi tự xuống dòng.", self.spin_pv_cap_width),
            self._row("Hiện phụ đề trên khung xem", "Bật hoặc tắt lớp phụ đề nổi khi xem thường và toàn màn hình.", self.chk_pv_cap_enabled),
            self._row("Chữ nghiêng", "Bật kiểu chữ in nghiêng cho phụ đề.", self.chk_pv_cap_italic),
            self._row("Nền hộp phụ đề", "Bật/tắt khung nền bo góc phía sau chữ.", self.chk_pv_cap_bg),
            self._row("Viền chữ (Outline)", "Thêm đường viền quanh chữ để dễ đọc khi tắt nền.", self.chk_pv_cap_outline),
            self._row("Đổ bóng chữ", "Thêm bóng đổ nhẹ tăng độ tương phản trên nền sáng.", self.chk_pv_cap_shadow),
            self._row("Kiểu phụ đề mặc định", "Khôi phục toàn bộ thông số hiển thị phụ đề về ban đầu.", self.btn_pv_cap_reset),
        ])

        for sig in (
            self.chk_pv_cap_enabled.toggled,
            self.cmb_pv_cap_font.currentIndexChanged,
            self.spin_pv_cap_size.valueChanged,
            self.cmb_pv_cap_weight.currentIndexChanged,
            self.chk_pv_cap_italic.toggled,
            self.spin_pv_cap_text_opacity.valueChanged,
            self.chk_pv_cap_bg.toggled,
            self.spin_pv_cap_bg_opacity.valueChanged,
            self.spin_pv_cap_bg_radius.valueChanged,
            self.chk_pv_cap_outline.toggled,
            self.spin_pv_cap_outline_width.valueChanged,
            self.chk_pv_cap_shadow.toggled,
            self.cmb_pv_cap_pos.currentIndexChanged,
            self.spin_pv_cap_margin.valueChanged,
            self.spin_pv_cap_width.valueChanged,
        ):
            sig.connect(self._update_pv_caption_preview)

        lay.addStretch(1)
        return page

    @staticmethod
    def _set_color_button(btn: QPushButton, hex_color: str) -> None:
        pix = QPixmap(14, 14)
        pix.fill(QColor(hex_color))
        btn.setIcon(pix)
        btn.setIconSize(QSize(14, 14))
        btn.setText(hex_color.upper())

    def _pick_pv_caption_color(self, target: str) -> None:
        cur = {
            "text": self._pv_cap_text_color,
            "bg": self._pv_cap_bg_color,
            "outline": self._pv_cap_outline_color,
        }[target]
        chosen = QColorDialog.getColor(QColor(cur), self, "Chọn màu phụ đề")
        if not chosen.isValid():
            return
        hex_val = chosen.name().upper()
        if target == "text":
            self._pv_cap_text_color = hex_val
            self._set_color_button(self.btn_pv_cap_text_color, hex_val)
        elif target == "bg":
            self._pv_cap_bg_color = hex_val
            self._set_color_button(self.btn_pv_cap_bg_color, hex_val)
        else:
            self._pv_cap_outline_color = hex_val
            self._set_color_button(self.btn_pv_cap_outline_color, hex_val)
        self._update_pv_caption_preview()

    def _collect_pv_caption_style(self) -> dict:
        return self.manager._coerce("preview_caption_style", {
            "enabled": self.chk_pv_cap_enabled.isChecked(),
            "font_family": str(self.cmb_pv_cap_font.currentData() or ""),
            "font_size_pct": int(self.spin_pv_cap_size.value()),
            "font_weight": str(self.cmb_pv_cap_weight.currentData() or "semibold"),
            "italic": self.chk_pv_cap_italic.isChecked(),
            "text_color": self._pv_cap_text_color,
            "text_opacity": int(self.spin_pv_cap_text_opacity.value()),
            "bg_enabled": self.chk_pv_cap_bg.isChecked(),
            "bg_color": self._pv_cap_bg_color,
            "bg_opacity": int(self.spin_pv_cap_bg_opacity.value()),
            "bg_radius": int(self.spin_pv_cap_bg_radius.value()),
            "outline_enabled": self.chk_pv_cap_outline.isChecked(),
            "outline_color": self._pv_cap_outline_color,
            "outline_width": int(self.spin_pv_cap_outline_width.value()),
            "shadow_enabled": self.chk_pv_cap_shadow.isChecked(),
            "position": str(self.cmb_pv_cap_pos.currentData() or "bottom"),
            "margin_v_pct": int(self.spin_pv_cap_margin.value()),
            "max_width_pct": int(self.spin_pv_cap_width.value()),
        })

    def _apply_pv_caption_values(self, st: dict) -> None:
        st = self.manager._coerce("preview_caption_style", st)
        widgets = (
            self.chk_pv_cap_enabled, self.cmb_pv_cap_font, self.spin_pv_cap_size,
            self.cmb_pv_cap_weight, self.chk_pv_cap_italic, self.spin_pv_cap_text_opacity,
            self.chk_pv_cap_bg, self.spin_pv_cap_bg_opacity, self.spin_pv_cap_bg_radius,
            self.chk_pv_cap_outline, self.spin_pv_cap_outline_width, self.chk_pv_cap_shadow,
            self.cmb_pv_cap_pos, self.spin_pv_cap_margin, self.spin_pv_cap_width,
        )
        for w in widgets:
            w.blockSignals(True)
        try:
            self.chk_pv_cap_enabled.setChecked(bool(st["enabled"]))
            f_idx = self.cmb_pv_cap_font.findData(st["font_family"])
            self.cmb_pv_cap_font.setCurrentIndex(max(0, f_idx))
            self.spin_pv_cap_size.setValue(int(st["font_size_pct"]))
            self.cmb_pv_cap_weight.setCurrentIndex(max(0, self.cmb_pv_cap_weight.findData(st["font_weight"])))
            self.chk_pv_cap_italic.setChecked(bool(st["italic"]))
            self._pv_cap_text_color = str(st["text_color"])
            self._set_color_button(self.btn_pv_cap_text_color, self._pv_cap_text_color)
            self.spin_pv_cap_text_opacity.setValue(int(st["text_opacity"]))
            self.chk_pv_cap_bg.setChecked(bool(st["bg_enabled"]))
            self._pv_cap_bg_color = str(st["bg_color"])
            self._set_color_button(self.btn_pv_cap_bg_color, self._pv_cap_bg_color)
            self.spin_pv_cap_bg_opacity.setValue(int(st["bg_opacity"]))
            self.spin_pv_cap_bg_radius.setValue(int(st["bg_radius"]))
            self.chk_pv_cap_outline.setChecked(bool(st["outline_enabled"]))
            self._pv_cap_outline_color = str(st["outline_color"])
            self._set_color_button(self.btn_pv_cap_outline_color, self._pv_cap_outline_color)
            self.spin_pv_cap_outline_width.setValue(int(st["outline_width"]))
            self.chk_pv_cap_shadow.setChecked(bool(st["shadow_enabled"]))
            self.cmb_pv_cap_pos.setCurrentIndex(max(0, self.cmb_pv_cap_pos.findData(st["position"])))
            self.spin_pv_cap_margin.setValue(int(st["margin_v_pct"]))
            self.spin_pv_cap_width.setValue(int(st["max_width_pct"]))
        finally:
            for w in widgets:
                w.blockSignals(False)
        self._update_pv_caption_preview()

    def _update_pv_caption_preview(self) -> None:
        if not hasattr(self, "_pv_caption_preview"):
            return
        bg_on = self.chk_pv_cap_bg.isChecked()
        self.btn_pv_cap_bg_color.setEnabled(bg_on)
        self.spin_pv_cap_bg_opacity.setEnabled(bg_on)
        self.spin_pv_cap_bg_radius.setEnabled(bg_on)
        out_on = self.chk_pv_cap_outline.isChecked()
        self.btn_pv_cap_outline_color.setEnabled(out_on)
        self.spin_pv_cap_outline_width.setEnabled(out_on)
        self.spin_pv_cap_margin.setEnabled(str(self.cmb_pv_cap_pos.currentData() or "bottom") != "middle")
        self._pv_caption_preview.set_style(self._collect_pv_caption_style())

    def _reset_pv_caption_style(self) -> None:
        self._apply_pv_caption_values(dict(DEFAULT_PREVIEW_CAPTION_STYLE))

    def _page_ai(self) -> QWidget:
        """Trang Cấu hình AI: tách riêng từng loại model (STT, VAD, Aligner/MMS, LLM)."""
        page = QWidget()
        page.setObjectName("settingsPageBody")
        page.setAttribute(Qt.WA_StyledBackground, True)
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        top = QWidget(page)
        top_lay = QVBoxLayout(top)
        top_lay.setContentsMargins(28, 22, 28, T.SPACING_SM)
        top_lay.setSpacing(T.SPACING_SM)
        lbl_title = QLabel("Cấu hình các mô hình AI", top)
        lbl_title.setObjectName("settingsPageTitle")
        top_lay.addWidget(lbl_title)
        lbl_sub = QLabel(
            "Quản lý, lựa chọn, liên kết và tải từng nhóm mô hình AI riêng biệt: Nhận dạng giọng nói (STT), "
            "Lọc thoại (VAD), Căn mốc từng từ (MMS), Trợ lý / Dịch (LLM) và Giọng đọc (TTS).",
            top,
        )
        lbl_sub.setObjectName("settingsHint")
        lbl_sub.setWordWrap(True)
        top_lay.addWidget(lbl_sub)
        top_lay.addSpacing(T.SPACING_SM)

        self.seg_ai_type = SegmentedControl(
            ["Nhận dạng (STT)", "Lọc thoại (VAD)", "Căn chỉnh (MMS)", "LLM / Trợ lý", "Giọng đọc (TTS)"],
            button_height=CONTROL_H,
        )
        self.seg_ai_type.group.button(0).setChecked(True)
        top_lay.addWidget(self.seg_ai_type, 0, Qt.AlignLeft)
        outer.addWidget(top)

        self.ai_type_stack = QStackedWidget(page)

        # Tab 0: Nhận dạng giọng nói (STT)
        whisper_page = QWidget(self.ai_type_stack)
        whisper_lay = QVBoxLayout(whisper_page)
        whisper_lay.setContentsMargins(0, 0, 0, 0)
        whisper_lay.setSpacing(0)
        if self._ai_panel is not None:
            # Lề ngang 28px nằm bên trong viewport của WhisperPanel giống _wrap_ai_tab_scroll để thanh cuộn nằm sát mép ngoài
            holder = QWidget(whisper_page)
            holder_lay = QVBoxLayout(holder)
            holder_lay.setContentsMargins(0, 0, 0, 0)
            holder_lay.setSpacing(0)
            self._ai_panel.setParent(holder)
            holder_lay.addWidget(self._ai_panel)
            self._ai_panel.show()
            whisper_lay.addWidget(holder, 1)
        else:
            whisper_lay.addStretch(1)
        self.ai_type_stack.addWidget(whisper_page)

        # Tab 1: Lọc thoại (VAD)
        vad_scroll = self._wrap_ai_tab_scroll(self._build_vad_config_section)
        self.ai_type_stack.addWidget(vad_scroll)

        # Tab 2: Căn chỉnh mốc từ (MMS)
        mms_scroll = self._wrap_ai_tab_scroll(self._build_aligner_config_section)
        self.ai_type_stack.addWidget(mms_scroll)

        # Tab 3: LLM / Trợ lý
        llm_scroll = self._wrap_ai_tab_scroll(self._build_llm_config_section)
        self.ai_type_stack.addWidget(llm_scroll)

        # Tab 4: Giọng đọc (TTS)
        tts_scroll = self._wrap_ai_tab_scroll(self._build_tts_config_section)
        self.ai_type_stack.addWidget(tts_scroll)
        outer.addWidget(self.ai_type_stack, 1)

        self.seg_ai_type.group.idClicked.connect(self._switch_ai_type)
        self._switch_ai_type(0)
        return page

    def _wrap_ai_tab_scroll(self, builder) -> QScrollArea:
        scroll = QScrollArea(self.ai_type_stack)
        scroll.setObjectName("settingsScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        body = QWidget()
        body.setObjectName("settingsPageBody")
        body.setAttribute(Qt.WA_StyledBackground, True)
        lay = QVBoxLayout(body)
        lay.setContentsMargins(28, 0, 28, 12)
        lay.setSpacing(T.SPACING_SM)
        builder(lay)
        lay.addStretch(1)
        scroll.setWidget(body)
        return scroll

    @staticmethod
    def _make_model_delete_button(tip: str, handler) -> QPushButton:
        btn = QPushButton()
        btn.setObjectName("modelDeleteButton")
        btn.setIcon(get_icon("trash", "danger", 14))
        btn.setIconSize(QSize(14, 14))
        btn.setFixedSize(CONTROL_H, CONTROL_H)
        btn.setStyleSheet(
            "QPushButton#modelDeleteButton { background-color: @{surface}; border: 1px solid @{outline_variant}; "
            "padding: 0px; min-width: 26px; max-width: 26px; min-height: 26px; max-height: 26px; border-radius: 6px; }"
            "QPushButton#modelDeleteButton:hover:enabled { background-color: @{danger_container}; "
            "border-color: @{danger}; }"
        )
        btn.setCursor(Qt.PointingHandCursor)
        btn.setToolTip(tip)
        btn.clicked.connect(handler)
        return btn

    def _build_vad_config_section(self, lay: QVBoxLayout) -> None:
        from src.engines import model_manager as mm

        self.chk_ai_vad_enabled = AppleSwitch()
        self.chk_ai_vad_enabled.setChecked(False)
        self.chk_ai_vad_enabled.toggled.connect(self._on_ai_vad_changed)

        self.cmb_ai_vad_model = QComboBox()
        self.cmb_ai_vad_model.view().setMinimumWidth(360)
        for spec in mm.list_builtin_vad_models():
            self.cmb_ai_vad_model.addItem(spec["label"], spec["id"])
        self.btn_ai_vad_download = ModelDownloadButton(
            get_spec=self._ai_vad_spec,
            missing_bytes=self._ai_vad_missing_bytes,
            download_fn=self._ai_vad_download,
            resolve_id=self._ai_vad_resolve_id,
        )
        self.btn_ai_vad_delete = self._make_model_delete_button(
            "Xóa gói model VAD đang chọn khỏi máy",
            self._on_delete_ai_vad_model,
        )
        self.btn_ai_vad_download.state_changed.connect(self._refresh_ai_vad_controls)
        self.cmb_ai_vad_model.currentIndexChanged.connect(self._on_ai_vad_changed)

        vad_box = QWidget()
        vad_box.setFixedWidth(CONTROL_W)
        vad_lay = QHBoxLayout(vad_box)
        vad_lay.setContentsMargins(0, 0, 0, 0)
        vad_lay.setSpacing(6)
        vad_lay.addWidget(self.cmb_ai_vad_model, 1)
        vad_lay.addWidget(self.btn_ai_vad_download)
        vad_lay.addWidget(self.btn_ai_vad_delete)

        self._lbl_ai_vad_hint = QLabel("", self)
        self._lbl_ai_vad_hint.setObjectName("settingsHint")
        self._lbl_ai_vad_hint.setWordWrap(True)
        self._add_group(lay, "Mô hình lọc giọng nói (VAD)", [
            self._row(
                "Bật lọc giọng nói (VAD)",
                "Loại bỏ khoảng lặng trước khi nhận dạng STT để giảm ảo giác lặp chữ.",
                self.chk_ai_vad_enabled,
            ),
            self._row(
                "Chọn & tải mô hình VAD",
                "FireRedVAD lọc nhạc nền tốt; Silero VAD v5 cực nhẹ và nhanh cho CPU.",
                vad_box,
            ),
        ])
        lay.addWidget(self._lbl_ai_vad_hint)

        self.spin_ai_vad_threshold = QDoubleSpinBox()
        self.spin_ai_vad_threshold.setRange(0.10, 0.95)
        self.spin_ai_vad_threshold.setSingleStep(0.05)
        self.spin_ai_vad_threshold.setDecimals(2)
        self.spin_ai_vad_threshold.setValue(0.50)
        self.spin_ai_vad_threshold.setFixedSize(CONTROL_W, CONTROL_H)
        self.spin_ai_vad_threshold.setToolTip("Càng cao càng khắt khe khi lọc khoảng không có tiếng người.")
        self.spin_ai_vad_threshold.valueChanged.connect(self._on_ai_vad_changed)

        self.spin_ai_vad_silence = QSpinBox()
        self.spin_ai_vad_silence.setRange(100, 3000)
        self.spin_ai_vad_silence.setSingleStep(50)
        self.spin_ai_vad_silence.setSuffix(" ms")
        self.spin_ai_vad_silence.setValue(120)
        self.spin_ai_vad_silence.setFixedSize(CONTROL_W, CONTROL_H)
        self.spin_ai_vad_silence.valueChanged.connect(self._on_ai_vad_changed)

        self.spin_ai_vad_pad = QSpinBox()
        self.spin_ai_vad_pad.setRange(0, 1000)
        self.spin_ai_vad_pad.setSingleStep(50)
        self.spin_ai_vad_pad.setSuffix(" ms")
        self.spin_ai_vad_pad.setValue(300)
        self.spin_ai_vad_pad.setFixedSize(CONTROL_W, CONTROL_H)
        self.spin_ai_vad_pad.valueChanged.connect(self._on_ai_vad_changed)

        self._add_group(lay, "Thông số lọc thoại", [
            self._row("Độ nhạy lọc", "Ngưỡng xác suất nhận diện giọng nói (0.10 – 0.95).", self.spin_ai_vad_threshold),
            self._row("Khoảng lặng tối thiểu", "Im lặng dài hơn mức này mới tách đoạn.", self.spin_ai_vad_silence),
            self._row("Đệm đầu / cuối", "Giữ thêm mép câu để tránh mất chữ.", self.spin_ai_vad_pad),
        ])
        self._refresh_ai_vad_controls()

    def _build_aligner_config_section(self, lay: QVBoxLayout) -> None:
        from src.engines import model_manager as mm

        self.cmb_ai_aligner_model = QComboBox()
        self.cmb_ai_aligner_model.view().setMinimumWidth(360)
        for spec in mm.list_builtin_aligner_models():
            self.cmb_ai_aligner_model.addItem(spec["label"], spec["id"])
        self.btn_ai_aligner_download = ModelDownloadButton(
            get_spec=self._ai_aligner_spec,
            missing_bytes=self._ai_aligner_missing_bytes,
            download_fn=self._ai_aligner_download,
            resolve_id=self._ai_aligner_resolve_id,
        )
        self.btn_ai_aligner_delete = self._make_model_delete_button(
            "Xóa gói model căn chỉnh MMS đang chọn khỏi máy",
            self._on_delete_ai_aligner_model,
        )
        self.btn_ai_aligner_download.state_changed.connect(self._refresh_ai_aligner_controls)
        self.cmb_ai_aligner_model.currentIndexChanged.connect(self._on_ai_aligner_changed)

        aligner_box = QWidget()
        aligner_box.setFixedWidth(CONTROL_W)
        aligner_lay = QHBoxLayout(aligner_box)
        aligner_lay.setContentsMargins(0, 0, 0, 0)
        aligner_lay.setSpacing(6)
        aligner_lay.addWidget(self.cmb_ai_aligner_model, 1)
        aligner_lay.addWidget(self.btn_ai_aligner_download)
        aligner_lay.addWidget(self.btn_ai_aligner_delete)

        self.chk_ai_mms_enabled = AppleSwitch()
        self._lbl_ai_aligner_hint = QLabel(
            "MMS-300M (ONNX CPU) căn chỉnh mốc thời gian chính xác từng từ (~15–25 ms) cho ngôn ngữ Latin/chuyển tự.",
            self,
        )
        self._lbl_ai_aligner_hint.setObjectName("settingsHint")
        self._lbl_ai_aligner_hint.setWordWrap(True)

        self._add_group(lay, "Mô hình căn chỉnh mốc từ (Forced Alignment)", [
            self._row(
                "Gói dữ liệu MMS",
                "Bấm nút tròn để tải sẵn model (~303 MB) hoặc nút thùng rác để xóa.",
                aligner_box,
            ),
            self._row(
                "Dùng MMS căn chỉnh khi tạo phụ đề",
                "Đồng bộ với tùy chọn Căn mốc từng từ chính xác ở trang Rechunk.",
                self.chk_ai_mms_enabled,
            ),
        ])
        lay.addWidget(self._lbl_ai_aligner_hint)
        self._refresh_ai_aligner_controls()

    def _switch_ai_type(self, index: int) -> None:
        if not hasattr(self, "ai_type_stack"):
            return
        index = max(0, min(index, self.ai_type_stack.count() - 1))
        self.ai_type_stack.setCurrentIndex(index)
        btn = self.seg_ai_type.group.button(index)
        if btn is not None and not btn.isChecked():
            btn.setChecked(True)

    @staticmethod
    def _ai_vad_spec(vid: str | None = None) -> dict:
        from src.engines import model_manager as mm
        return mm.get_vad_model_spec(vid)

    @staticmethod
    def _ai_vad_missing_bytes(vid: str | None = None) -> int:
        from src.engines import model_manager as mm
        return mm.vad_model_missing_bytes(vid)

    @staticmethod
    def _ai_vad_download(cb, ev, model_id: str | None = None) -> str:
        from src.engines import model_manager as mm
        return mm.download_vad_model(cb, ev, model_id=model_id)

    @staticmethod
    def _ai_vad_resolve_id(vid: str | None = None) -> str:
        from src.engines import model_manager as mm
        return mm.get_vad_model_spec(vid)["id"]

    def _collect_ai_vad_payload(self) -> dict:
        from src.engines import model_manager as mm
        return {
            "enabled": bool(self.chk_ai_vad_enabled.isChecked()) if hasattr(self, "chk_ai_vad_enabled") else False,
            "model": str(self.cmb_ai_vad_model.currentData() or mm.DEFAULT_VAD_ID) if hasattr(self, "cmb_ai_vad_model") else mm.DEFAULT_VAD_ID,
            "threshold": float(self.spin_ai_vad_threshold.value()) if hasattr(self, "spin_ai_vad_threshold") else 0.50,
            "min_silence_ms": int(self.spin_ai_vad_silence.value()) if hasattr(self, "spin_ai_vad_silence") else 120,
            "speech_pad_ms": int(self.spin_ai_vad_pad.value()) if hasattr(self, "spin_ai_vad_pad") else 300,
        }

    def _load_ai_vad_values(self) -> None:
        if not hasattr(self, "cmb_ai_vad_model"):
            return
        if self._ai_panel is not None and hasattr(self._ai_panel, "get_vad_state"):
            raw = self._ai_panel.get_vad_state()
        else:
            raw = getattr(self.manager.settings, "stt_vad_config", None) or {}
        vcfg = self.manager._coerce("stt_vad_config", raw)
        for w in (
            getattr(self, "chk_ai_vad_enabled", None),
            self.cmb_ai_vad_model,
            getattr(self, "spin_ai_vad_threshold", None),
            getattr(self, "spin_ai_vad_silence", None),
            getattr(self, "spin_ai_vad_pad", None),
        ):
            if w is not None:
                w.blockSignals(True)
        try:
            if hasattr(self, "chk_ai_vad_enabled"):
                self.chk_ai_vad_enabled.setChecked(bool(vcfg.get("enabled", False)))
            idx = self.cmb_ai_vad_model.findData(str(vcfg.get("model", "firered")))
            self.cmb_ai_vad_model.setCurrentIndex(max(0, idx))
            if hasattr(self, "spin_ai_vad_threshold"):
                self.spin_ai_vad_threshold.setValue(float(vcfg.get("threshold", 0.50)))
            if hasattr(self, "spin_ai_vad_silence"):
                self.spin_ai_vad_silence.setValue(int(vcfg.get("min_silence_ms", 120)))
            if hasattr(self, "spin_ai_vad_pad"):
                self.spin_ai_vad_pad.setValue(int(vcfg.get("speech_pad_ms", 300)))
        finally:
            for w in (
                getattr(self, "chk_ai_vad_enabled", None),
                self.cmb_ai_vad_model,
                getattr(self, "spin_ai_vad_threshold", None),
                getattr(self, "spin_ai_vad_silence", None),
                getattr(self, "spin_ai_vad_pad", None),
            ):
                if w is not None:
                    w.blockSignals(False)
        self._refresh_ai_vad_controls()

    def _on_ai_vad_changed(self) -> None:
        self._refresh_ai_vad_controls()
        if self._ai_panel is not None and hasattr(self._ai_panel, "set_vad_state"):
            self._ai_panel.set_vad_state(self._collect_ai_vad_payload())

    def _refresh_ai_vad_controls(self) -> None:
        if not hasattr(self, "cmb_ai_vad_model"):
            return
        from src.engines import model_manager as mm
        vid = str(self.cmb_ai_vad_model.currentData() or mm.DEFAULT_VAD_ID)
        self.btn_ai_vad_download.set_model_id(vid, enabled=True)
        missing = mm.vad_model_missing_bytes(vid)
        self.btn_ai_vad_delete.setEnabled(missing == 0 and not self.btn_ai_vad_download.is_downloading)
        spec = mm.get_vad_model_spec(vid)
        self._lbl_ai_vad_hint.setText(
            f"{spec.get('summary', '')}\n"
            f"• Trạng thái: {'Đã sẵn sàng trên máy.' if missing == 0 else 'Chưa tải — bấm nút tròn để tải về.'}"
        )
        vad_on = bool(self.chk_ai_vad_enabled.isChecked()) if hasattr(self, "chk_ai_vad_enabled") else True
        for w in (
            getattr(self, "spin_ai_vad_threshold", None),
            getattr(self, "spin_ai_vad_silence", None),
            getattr(self, "spin_ai_vad_pad", None),
        ):
            if w is not None:
                w.setEnabled(vad_on)
        if hasattr(self, "chk_rc_vad"):
            from src.engines.firered_vad import FireRedVadEngine, SileroVadEngine
            self.chk_rc_vad.setEnabled(FireRedVadEngine.is_downloaded() or SileroVadEngine.is_downloaded())

    def _on_delete_ai_vad_model(self) -> None:
        from src.engines import model_manager as mm
        vid = str(self.cmb_ai_vad_model.currentData() or mm.DEFAULT_VAD_ID)
        spec = mm.get_vad_model_spec(vid)
        if ThemedConfirmDialog.ask_confirm(
            self,
            title="Xóa cứng model VAD",
            message=f"Xóa cứng hoàn toàn '{spec['label']}' khỏi ổ đĩa? Dữ liệu sẽ mất vĩnh viễn và có thể tải lại bất kỳ lúc nào.",
            icon_name="trash",
            tone="warning",
            primary_text="Xóa cứng",
            cancel_text="Giữ lại",
        ):
            if mm.delete_vad_model(vid):
                self._refresh_ai_vad_controls()
                event_bus.notify.emit("info", f"Đã xóa cứng hoàn toàn {spec['label']}.", 2500)

    @staticmethod
    def _ai_aligner_spec(aid: str | None = None) -> dict:
        from src.engines import model_manager as mm
        return mm.get_aligner_model_spec(aid)

    @staticmethod
    def _ai_aligner_missing_bytes(aid: str | None = None) -> int:
        from src.engines import model_manager as mm
        return mm.aligner_model_missing_bytes(aid)

    @staticmethod
    def _ai_aligner_download(cb, ev, model_id: str | None = None) -> str:
        from src.engines import model_manager as mm
        return mm.download_aligner_model(cb, ev, model_id=model_id)

    @staticmethod
    def _ai_aligner_resolve_id(aid: str | None = None) -> str:
        from src.engines import model_manager as mm
        return mm.get_aligner_model_spec(aid)["id"]

    def _on_ai_aligner_changed(self) -> None:
        self._refresh_ai_aligner_controls()
        if hasattr(self, "chk_ai_mms_enabled"):
            aid = str(self.cmb_ai_aligner_model.currentData() or "mms_fa")
            self.chk_ai_mms_enabled.setChecked(aid != "stt_native")

    def _refresh_ai_aligner_controls(self) -> None:
        if not hasattr(self, "cmb_ai_aligner_model"):
            return
        from src.engines import model_manager as mm
        aid = str(self.cmb_ai_aligner_model.currentData() or mm.DEFAULT_ALIGNER_ID)
        is_native = (aid == "stt_native")
        self.btn_ai_aligner_download.set_model_id(aid, enabled=not is_native)
        missing = mm.aligner_model_missing_bytes(aid)
        self.btn_ai_aligner_delete.setEnabled(not is_native and missing == 0 and not self.btn_ai_aligner_download.is_downloading)
        if hasattr(self, "btn_dl_mms"):
            self.btn_dl_mms.setVisible(mm.aligner_model_missing_bytes(mm.DEFAULT_ALIGNER_ID) > 0)
        if getattr(self, "_lbl_ai_aligner_hint", None) is not None:
            spec = mm.get_aligner_model_spec(aid)
            status = "Sẵn sàng (không cần tải)" if is_native else ("Đã tải sẵn trên máy" if missing == 0 else "Chưa tải — bấm nút tròn để tải về")
            self._lbl_ai_aligner_hint.setText(f"{spec.get('summary', '')}\n• Trạng thái: {status}")

    def _on_delete_ai_aligner_model(self) -> None:
        from src.engines import model_manager as mm
        aid = str(self.cmb_ai_aligner_model.currentData() or mm.DEFAULT_ALIGNER_ID)
        spec = mm.get_aligner_model_spec(aid)
        if ThemedConfirmDialog.ask_confirm(
            self,
            title="Xóa cứng model MMS",
            message=f"Xóa cứng hoàn toàn '{spec['label']}' khỏi ổ đĩa? Dữ liệu sẽ mất vĩnh viễn và có thể tải lại bất kỳ lúc nào.",
            icon_name="trash",
            tone="warning",
            primary_text="Xóa cứng",
            cancel_text="Giữ lại",
        ):
            if mm.delete_aligner_model(aid):
                self._refresh_ai_aligner_controls()
                event_bus.notify.emit("info", f"Đã xóa cứng hoàn toàn {spec['label']}.", 2500)

    def _build_tts_config_section(self, lay: QVBoxLayout) -> None:
        self._tts_linked_dirs: list[str] = []

        self.cmb_tts_engine = QComboBox()
        self.cmb_tts_engine.setFixedWidth(CONTROL_W)
        self.cmb_tts_engine.addItem("Piper TTS (Offline CPU - ONNX)", "piper")

        self.cmb_tts_voice = QComboBox()
        self.cmb_tts_voice.view().setMinimumWidth(380)
        self.btn_tts_download = ModelDownloadButton(
            get_spec=self._tts_voice_spec,
            missing_bytes=self._tts_voice_missing_bytes,
            download_fn=self._tts_voice_download,
            resolve_id=self._tts_voice_resolve_id,
        )
        self.btn_tts_delete = self._make_model_delete_button(
            "Xóa cứng hoàn toàn gói giọng nói TTS đang chọn khỏi ổ đĩa",
            self._on_delete_tts_voice,
        )
        self.btn_tts_download.state_changed.connect(self._refresh_tts_controls)
        self.cmb_tts_voice.currentIndexChanged.connect(self._on_tts_voice_changed)

        voice_box = QWidget()
        voice_box.setFixedWidth(CONTROL_W)
        voice_lay = QHBoxLayout(voice_box)
        voice_lay.setContentsMargins(0, 0, 0, 0)
        voice_lay.setSpacing(6)
        voice_lay.addWidget(self.cmb_tts_voice, 1)
        voice_lay.addWidget(self.btn_tts_download)
        voice_lay.addWidget(self.btn_tts_delete)

        self.btn_tts_link_dir = QPushButton("Liên kết thư mục...", self)
        self.btn_tts_link_dir.setFixedHeight(CONTROL_H)
        self.btn_tts_link_dir.clicked.connect(self._on_link_tts_dir)

        self.btn_tts_unlink_dir = QPushButton("Gỡ liên kết", self)
        self.btn_tts_unlink_dir.setFixedHeight(CONTROL_H)
        self.btn_tts_unlink_dir.clicked.connect(self._on_unlink_tts_dirs)

        link_box = QWidget()
        link_box.setFixedWidth(CONTROL_W)
        link_lay = QHBoxLayout(link_box)
        link_lay.setContentsMargins(0, 0, 0, 0)
        link_lay.setSpacing(6)
        link_lay.addWidget(self.btn_tts_link_dir, 1)
        link_lay.addWidget(self.btn_tts_unlink_dir)

        self._lbl_tts_hint = QLabel("", self)
        self._lbl_tts_hint.setObjectName("settingsHint")
        self._lbl_tts_hint.setWordWrap(True)

        self._add_group(lay, "Khung mô hình Giọng đọc (Piper TTS - Tách rời model)", [
            self._row(
                "Bộ máy tổng hợp (Engine)",
                "Model và runtime nằm riêng tại thư mục models/tts/piper hoặc thư mục liên kết ngoài.",
                self.cmb_tts_engine,
            ),
            self._row(
                "Giọng nói (Voice)",
                "Chọn giọng sẵn có, bấm nút tròn để tải hoặc thùng rác để xóa cứng.",
                voice_box,
            ),
            self._row(
                "Liên kết thư mục model ngoài",
                "Gắn thêm thư mục chứa cặp .onnx + .onnx.json từ ổ đĩa khác mà không cần sao chép.",
                link_box,
            ),
        ])
        lay.addWidget(self._lbl_tts_hint)

    def _tts_voice_spec(self, vid: str | None = None) -> dict:
        from src.services import tts_model_store as tts
        return tts.get_voice_spec(vid, linked_dirs=getattr(self, "_tts_linked_dirs", ()))

    def _tts_voice_missing_bytes(self, vid: str | None = None) -> int:
        from src.services import tts_model_store as tts
        return tts.voice_missing_bytes(vid, linked_dirs=getattr(self, "_tts_linked_dirs", ()))

    @staticmethod
    def _tts_voice_download(cb, ev, model_id: str | None = None) -> str:
        from src.services import tts_model_store as tts
        return tts.download_voice(cb, ev, model_id=model_id)

    @staticmethod
    def _tts_voice_resolve_id(vid: str | None = None) -> str:
        from src.services import tts_model_store as tts
        return tts.get_voice_spec(vid)["id"]

    def _repopulate_tts_voices(self, prefer_id: str | None = None) -> None:
        if not hasattr(self, "cmb_tts_voice"):
            return
        from src.services import tts_model_store as tts
        target_id = prefer_id if prefer_id is not None else str(self.cmb_tts_voice.currentData() or "")
        voices = tts.list_voices(linked_dirs=self._tts_linked_dirs)
        self.cmb_tts_voice.blockSignals(True)
        try:
            self.cmb_tts_voice.clear()
            for v in voices:
                tag = "Đã cài" if v["status"] == "local" else ("Liên kết" if v["status"] == "linked" else "Chưa tải")
                self.cmb_tts_voice.addItem(f"[{tag}] {v['label']}", v["id"])
            idx = self.cmb_tts_voice.findData(target_id) if target_id else 0
            self.cmb_tts_voice.setCurrentIndex(max(0, idx))
        finally:
            self.cmb_tts_voice.blockSignals(False)
        self._refresh_tts_controls()

    def _on_tts_voice_changed(self) -> None:
        self._refresh_tts_controls()

    def _refresh_tts_controls(self) -> None:
        if not hasattr(self, "cmb_tts_voice"):
            return
        from src.services import tts_model_store as tts
        vid = str(self.cmb_tts_voice.currentData() or DEFAULT_TTS_CONFIG["voice_id"])
        spec = tts.get_voice_spec(vid, linked_dirs=self._tts_linked_dirs)
        status = spec.get("status", "missing")
        can_dl = (status == "missing") and bool(spec.get("repo_prefix"))
        self.btn_tts_download.set_model_id(vid, enabled=can_dl)
        self.btn_tts_delete.setEnabled(status == "local" and not self.btn_tts_download.is_downloading)
        self.btn_tts_unlink_dir.setEnabled(bool(self._tts_linked_dirs))
        if getattr(self, "_lbl_tts_hint", None) is not None:
            rt_txt = "Sẵn sàng" if tts.is_runtime_available() else "Chưa tải (tự tải kèm khi tải giọng)"
            state_txt = "Đã cài cục bộ" if status == "local" else ("Đang liên kết từ ngoài" if status == "linked" else "Chưa tải")
            linked_txt = ", ".join(self._tts_linked_dirs) if self._tts_linked_dirs else "Không có"
            self._lbl_tts_hint.setText(
                f"• Trạng thái giọng: {state_txt} ({spec.get('quality', '-')}) | Runtime Piper: {rt_txt}\n"
                f"• Thư mục gốc: {tts.piper_root_dir()} | Liên kết ngoài: {linked_txt}"
            )

    def _on_link_tts_dir(self) -> None:
        from src.services import tts_model_store as tts
        chosen = QFileDialog.getExistingDirectory(self, "Chọn thư mục chứa model Piper (.onnx + .onnx.json)")
        if not chosen:
            return
        ok, count = tts.validate_linked_voice_dir(chosen)
        self._tts_linked_dirs = tts.link_voice_dir(chosen, self._tts_linked_dirs)
        self._repopulate_tts_voices()
        if ok:
            event_bus.notify.emit("info", f"Đã liên kết thư mục model TTS ({count} giọng hợp lệ).", 3000)
        else:
            event_bus.notify.emit("warning", "Đã liên kết thư mục nhưng chưa thấy cặp .onnx + .onnx.json hợp lệ bên trong.", 3500)

    def _on_unlink_tts_dirs(self) -> None:
        if not self._tts_linked_dirs:
            return
        self._tts_linked_dirs = []
        self._repopulate_tts_voices()
        event_bus.notify.emit("info", "Đã gỡ liên kết các thư mục model TTS ngoài (tệp gốc trên ổ đĩa được giữ nguyên).", 3000)

    def _on_delete_tts_voice(self) -> None:
        from src.services import tts_model_store as tts
        from src.ui.components.themed_confirm_dialog import ThemedConfirmDialog
        vid = str(self.cmb_tts_voice.currentData() or "")
        spec = tts.get_voice_spec(vid, linked_dirs=self._tts_linked_dirs)
        if spec.get("status") != "local":
            return
        if ThemedConfirmDialog.ask_confirm(
            self,
            title="Xóa cứng giọng đọc TTS",
            message=f"Xóa cứng hoàn toàn '{spec['label']}' khỏi ổ đĩa? Nếu không còn giọng cục bộ nào khác, thư mục runtime/g2pW đi kèm cũng sẽ được dọn sạch.",
            icon_name="trash",
            tone="warning",
            primary_text="Xóa cứng",
            cancel_text="Giữ lại",
        ):
            self.btn_tts_delete.setEnabled(False)
            run_in_background(
                tts.delete_voice,
                vid,
                on_done=lambda removed: (
                    self._repopulate_tts_voices(prefer_id=vid),
                    event_bus.notify.emit("info", f"Đã xóa cứng hoàn toàn {spec['label']}.", 2500) if removed else None,
                ),
                on_error=lambda err: (
                    self._refresh_tts_controls(),
                    event_bus.notify.emit("warning", f"Không xóa được {spec['label']}: {err}", 3500),
                ),
            )

    def _load_tts_values(self) -> None:
        if not hasattr(self, "cmb_tts_voice"):
            return
        tcfg = self.manager._coerce("tts_config", getattr(self.manager.settings, "tts_config", DEFAULT_TTS_CONFIG))
        self._tts_linked_dirs = list(tcfg.get("linked_dirs", []))
        self.cmb_tts_engine.setCurrentIndex(max(0, self.cmb_tts_engine.findData(tcfg.get("engine", "piper"))))
        self._repopulate_tts_voices(prefer_id=str(tcfg.get("voice_id", DEFAULT_TTS_CONFIG["voice_id"])))

    def _build_llm_config_section(self, lay: QVBoxLayout) -> None:
        self.seg_llm_source = SegmentedControl(
            ["Trên máy", "Dùng API"],
            button_height=max(24, CONTROL_H - 6),
            expand=True,
        )
        self.seg_llm_source.group.button(0).setChecked(True)
        self.seg_llm_source.group.idClicked.connect(self._on_llm_source_changed)
        self._last_local_llm_engine = "builtin"

        self.cmb_tr_engine = QComboBox()
        self.cmb_tr_engine.view().setMinimumWidth(380)
        for spec in list_builtin_models():
            item_data = "builtin" if spec["id"] == "gemma-4-e2b" else f"builtin:{spec['id']}"
            self.cmb_tr_engine.addItem(f"Trên máy này ({spec['label']})", item_data)
        self.cmb_tr_engine.addItem("Nhà cung cấp LLM bên dưới", "provider")
        # Ẩn mục "provider" khỏi danh sách thả xuống vì đã tách hẳn bằng Mode Switch Trên máy / Dùng API
        provider_row_idx = self.cmb_tr_engine.count() - 1
        self.cmb_tr_engine.view().setRowHidden(provider_row_idx, True)
        self.btn_tr_download = ModelDownloadButton()
        self.btn_tr_delete = self._make_model_delete_button(
            "Xoá tệp model cục bộ đang chọn khỏi máy",
            self._on_delete_tr_model,
        )
        self.btn_tr_download.state_changed.connect(self._refresh_tr_delete_btn)
        self.cmb_tr_engine.currentIndexChanged.connect(self._on_translate_engine_changed)
        engine_box = QWidget()
        engine_box.setFixedWidth(CONTROL_W)
        engine_lay = QHBoxLayout(engine_box)
        engine_lay.setContentsMargins(0, 0, 0, 0)
        engine_lay.setSpacing(6)
        engine_lay.addWidget(self.cmb_tr_engine, 1)
        engine_lay.addWidget(self.btn_tr_download)
        engine_lay.addWidget(self.btn_tr_delete)

        self.cmb_llm_provider = QComboBox()
        self.cmb_llm_provider.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.cmb_llm_provider.setMinimumContentsLength(10)
        self.cmb_llm_provider.view().setMinimumWidth(360)
        for preset in LLM_PROVIDERS:
            if preset["id"] == BUILTIN_PROVIDER_ID:
                continue
            self.cmb_llm_provider.addItem(preset["label"], preset["id"])
        self.cmb_llm_provider.currentIndexChanged.connect(self._on_llm_provider_changed)

        self._llm_destroyed = False
        self._llm_probe_seq = 0
        self.destroyed.connect(self._on_dialog_destroyed)
        self.txt_llm_base_url = QLineEdit()
        self.txt_llm_model = EditableModelCombo()
        self.txt_llm_api_key = QLineEdit()
        self.txt_llm_api_key.setEchoMode(QLineEdit.Password)
        self._llm_key_visible = False
        self.btn_llm_key_toggle = QPushButton("Hiện")
        self.btn_llm_key_toggle.setFixedWidth(48)
        self.btn_llm_key_toggle.setCursor(Qt.PointingHandCursor)
        self.btn_llm_key_toggle.clicked.connect(self._toggle_llm_api_key)
        key_box = QWidget()
        key_lay = QHBoxLayout(key_box)
        key_lay.setContentsMargins(0, 0, 0, 0)
        key_lay.setSpacing(6)
        key_lay.addWidget(self.txt_llm_api_key, 1)
        key_lay.addWidget(self.btn_llm_key_toggle)
        key_box.setFixedWidth(CONTROL_W)

        self.btn_llm_api_test = QPushButton("Kiểm tra kết nối")
        self.btn_llm_api_test.setCursor(Qt.PointingHandCursor)
        self.btn_llm_api_test.clicked.connect(self._on_llm_api_test_clicked)

        self._llm_source_row = self._row(
            "Nguồn xử lý LLM",
            "Chạy trực tiếp trên máy (riêng tư, không cần mạng) hoặc kết nối tới API ngoài.",
            self.seg_llm_source,
        )
        self._llm_local_row = self._row(
            "Mô hình LLM / Dịch",
            "Trên máy này: chạy không cần mạng, bấm nút tròn để tải model trước.",
            engine_box,
        )
        self._llm_provider_row = self._row(
            "Nhà cung cấp API",
            "Chọn dịch vụ Cloud hoặc máy chủ chạy LLM nội bộ (Ollama / LM Studio).",
            self.cmb_llm_provider,
        )
        self._llm_url_row = self._row("Địa chỉ Server (Base URL)", "App tự nối thêm /chat/completions.", self.txt_llm_base_url)
        self._llm_model_row = self._row("Model API", "Chọn nhanh từ danh sách hoặc tự nhập tên model.", self.txt_llm_model)
        self._llm_key_row = self._row("API key", "Lưu cục bộ trên máy này.", key_box)
        self._llm_test_row = self._row(
            "Kiểm tra kết nối",
            "Thử kết nối & tự nạp danh sách model từ máy chủ (nếu hỗ trợ /models).",
            self.btn_llm_api_test,
        )
        self._llm_api_rows = [
            self._llm_provider_row,
            self._llm_url_row,
            self._llm_model_row,
            self._llm_key_row,
            self._llm_test_row,
        ]
        rows = [self._llm_source_row, self._llm_local_row, *self._llm_api_rows]
        self._llm_group_lbl, self._llm_group_card = self._add_group(lay, "Mô hình LLM & Nhà cung cấp", rows)
        self.lbl_llm_hint = QLabel("", self)
        self.lbl_llm_hint.setObjectName("settingsHint")
        self.lbl_llm_hint.setWordWrap(True)
        lay.addWidget(self.lbl_llm_hint)
        self.lbl_llm_status = QLabel("", self)
        self.lbl_llm_status.setObjectName("settingsHint")
        self.lbl_llm_status.setWordWrap(True)
        self.lbl_llm_status.hide()
        lay.addWidget(self.lbl_llm_status)

        self.cmb_tr_language = QComboBox()
        for code, label in TARGET_LANGUAGES:
            self.cmb_tr_language.addItem(label, code)
        self._custom_translation_styles: list[dict[str, str]] = []
        self.cmb_tr_style = QComboBox()
        self.btn_add_tr_style = QPushButton("+")
        self.btn_add_tr_style.setFixedSize(28, CONTROL_H)
        self.btn_add_tr_style.setCursor(Qt.PointingHandCursor)
        self.btn_add_tr_style.setToolTip("Thêm phong cách dịch mới")
        self.btn_add_tr_style.clicked.connect(self._on_add_tr_style)
        self.btn_del_tr_style = QPushButton("Xoá")
        self.btn_del_tr_style.setFixedSize(44, CONTROL_H)
        self.btn_del_tr_style.setCursor(Qt.PointingHandCursor)
        self.btn_del_tr_style.setToolTip("Xoá phong cách dịch tự thêm đang chọn")
        self.btn_del_tr_style.clicked.connect(self._on_del_tr_style)
        self.cmb_tr_style.currentIndexChanged.connect(self._on_tr_style_changed)
        style_box = QWidget()
        style_box.setFixedWidth(CONTROL_W)
        style_lay = QHBoxLayout(style_box)
        style_lay.setContentsMargins(0, 0, 0, 0)
        style_lay.setSpacing(6)
        style_lay.addWidget(self.cmb_tr_style, 1)
        style_lay.addWidget(self.btn_add_tr_style)
        style_lay.addWidget(self.btn_del_tr_style)
        self._reload_tr_styles("natural")

        self.cmb_tr_output = QComboBox()
        self.cmb_tr_output.addItem("Thay ngay trong kịch bản", "replace")
        self.cmb_tr_output.addItem("Tạo track phụ đề mới (C2, C3...)", "new_track")
        self.cmb_tr_output.addItem("Lưu thành tệp SRT mới", "srt")
        self.cmb_tr_mode = QComboBox()
        self.cmb_tr_mode.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.cmb_tr_mode.setMinimumContentsLength(10)
        self.cmb_tr_mode.addItem("Điểm ngọt (Theo cấu hình gốc)", "smart_balanced")
        self.cmb_tr_mode.addItem("Theo câu trọn vẹn (Gộp mạnh)", "smart_sentence")
        self.cmb_tr_mode.addItem("Giữ đúng từng dòng (1-1)", "line_by_line")
        for cmb in (self.cmb_tr_language, self.cmb_tr_output):
            cmb.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            cmb.setMinimumContentsLength(10)
            cmb.view().setMinimumWidth(340)
        self.chk_spellcheck = AppleSwitch()
        self.chk_auto_spellcheck = AppleSwitch()
        self._add_group(lay, "Dịch & Chính tả", [
            self._row("Dịch sang", "Lệnh dịch trong menu chạy thẳng theo các lựa chọn này.", self.cmb_tr_language),
            self._row("Phong cách dịch", "Chọn giọng văn dịch hoặc bấm + để tự thêm phong cách riêng.", style_box),
            self._row("Kết quả", "Thay trong kịch bản thì hoàn tác được bằng Ctrl+Z; Track mới giữ nguyên bản gốc.", self.cmb_tr_output),
            self._row("Nhịp dịch", "Điểm ngọt giữ nhịp đã chia của bản gốc; Gộp mạnh gom cả câu trước khi dịch.", self.cmb_tr_mode),
            self._row("Sửa chính tả (AI)", "Bật/tắt lệnh Sửa chính tả khi bôi đen hoặc toàn bộ kịch bản.", self.chk_spellcheck),
            self._row(
                "Tự kiểm tra chính tả khi tạo phụ đề",
                "Mỗi lần trích xuất xong phụ đề mới, tự động chạy Sửa chính tả (AI) (bỏ qua nếu chưa tải model).",
                self.chk_auto_spellcheck,
            ),
        ])

        self.cmb_llm_gpu_mode = QComboBox()
        self.cmb_llm_gpu_mode.addItem("Tự động (GPU rời nếu có)", "auto")
        self.cmb_llm_gpu_mode.addItem("Ưu tiên GPU (-ngl 99)", "gpu")
        self.cmb_llm_gpu_mode.addItem("Chỉ CPU (-ngl 0)", "cpu")

        self.cmb_llm_ctx = QComboBox()
        for ctx_v, ctx_lbl in ((2048, "2048 (Nhẹ RAM)"), (4096, "4096"), (8192, "8192 (Mặc định)"),
                               (16384, "16384 (Kịch bản dài)"), (32768, "32768 (Rất dài)")):
            self.cmb_llm_ctx.addItem(ctx_lbl, ctx_v)

        self.cmb_llm_max_reply = QComboBox()
        for rep_v, rep_lbl in ((512, "512"), (1024, "1024"), (2048, "2048 (Mặc định)"),
                               (4096, "4096"), (8192, "8192")):
            self.cmb_llm_max_reply.addItem(rep_lbl, rep_v)

        self.cmb_llm_ctk = QComboBox()
        for kv_v, kv_lbl in (("q8_0", "q8_0 (Tối ưu RAM & tốc độ)"), ("q4_0", "q4_0 (Siêu nhẹ RAM)"),
                             ("f16", "f16 (Không nén)")):
            self.cmb_llm_ctk.addItem(kv_lbl, kv_v)

        self.cmb_llm_ctv = QComboBox()
        for kv_v, kv_lbl in (("q8_0", "q8_0 (Tối ưu RAM & tốc độ)"), ("q4_0", "q4_0 (Siêu nhẹ RAM)"),
                             ("f16", "f16 (Không nén)")):
            self.cmb_llm_ctv.addItem(kv_lbl, kv_v)

        self.cmb_llm_fa = QComboBox()
        self.cmb_llm_fa.addItem("Bật (on - Khuyên dùng)", "on")
        self.cmb_llm_fa.addItem("Tự động (auto)", "auto")
        self.cmb_llm_fa.addItem("Tắt (off)", "off")

        self.spin_llm_threads = QSpinBox()
        self.spin_llm_threads.setRange(0, 64)
        self.spin_llm_threads.setSpecialValueText("Tự động")
        self.spin_llm_threads.setSuffix(" luồng")

        self.spin_llm_threads_batch = QSpinBox()
        self.spin_llm_threads_batch.setRange(0, 64)
        self.spin_llm_threads_batch.setSpecialValueText("Tự động")
        self.spin_llm_threads_batch.setSuffix(" luồng")

        self.cmb_llm_batch = QComboBox()
        for b_v, b_lbl in ((512, "512"), (1024, "1024"), (2048, "2048 (Mặc định)"), (4096, "4096")):
            self.cmb_llm_batch.addItem(b_lbl, b_v)

        self.cmb_llm_ubatch = QComboBox()
        for ub_v, ub_lbl in ((256, "256"), (512, "512 (Mặc định)"), (1024, "1024")):
            self.cmb_llm_ubatch.addItem(ub_lbl, ub_v)

        self.chk_llm_prewarm = AppleSwitch()
        for cmb in (
            self.cmb_llm_gpu_mode,
            self.cmb_llm_ctx,
            self.cmb_llm_max_reply,
            self.cmb_llm_ctk,
            self.cmb_llm_ctv,
            self.cmb_llm_fa,
            self.cmb_llm_batch,
            self.cmb_llm_ubatch,
        ):
            cmb.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            cmb.setMinimumContentsLength(10)
            cmb.view().setMinimumWidth(340)

        self._llm_local_perf_lbl, self._llm_local_perf_card = self._add_group(lay, "Hiệu năng LLM cục bộ (llama.cpp)", [
            self._row(
                "Kích hoạt sẵn trong RAM",
                "Tự nạp sẵn model trên máy khi mở app và giữ sống suốt phiên để dịch/sửa chính tả phản hồi ngay.",
                self.chk_llm_prewarm,
            ),
            self._row("Thiết bị chạy", "Chọn tự động dùng GPU rời, ép GPU hoặc chỉ chạy CPU.", self.cmb_llm_gpu_mode),
            self._row("Cửa sổ ngữ cảnh (-c)", "Độ dài ngữ cảnh tối đa; lớn hơn tốn thêm RAM/VRAM.", self.cmb_llm_ctx),
            self._row("Giới hạn trả lời (-n)", "Số token tối đa cho mỗi lượt model phản hồi.", self.cmb_llm_max_reply),
            self._row("K Cache (-ctk)", "Nén bộ nhớ đệm Key: q8_0 giảm ~50% RAM/VRAM mà giữ chất lượng.", self.cmb_llm_ctk),
            self._row("V Cache (-ctv)", "Nén bộ nhớ đệm Value (cần bật Flash Attention khi dùng q8_0/q4_0).", self.cmb_llm_ctv),
            self._row("Flash Attention (-fa)", "Tăng tốc lớp chú ý và cho phép nén V Cache.", self.cmb_llm_fa),
            self._row("Luồng sinh chữ (-t)", "0 = Tự động (chừa 2 luồng cho giao diện).", self.spin_llm_threads),
            self._row("Luồng đọc prompt (-tb)", "0 = Tự động (tận dụng tối đa nhân logic khi nạp ngữ cảnh).", self.spin_llm_threads_batch),
            self._row("Batch size (-b)", "Kích thước lô logic khi xử lý prompt đầu vào.", self.cmb_llm_batch),
            self._row("Micro-batch (-ub)", "Kích thước lô vật lý mỗi bước tính toán (<= Batch size).", self.cmb_llm_ubatch),
        ])

    def _reload_tr_styles(self, selected_id: str | None = None) -> None:
        if not hasattr(self, "cmb_tr_style"):
            return
        cur = selected_id if selected_id is not None else str(self.cmb_tr_style.currentData() or "natural")
        self.cmb_tr_style.blockSignals(True)
        self.cmb_tr_style.clear()
        for sid, label, instr in BUILTIN_TRANSLATION_STYLES:
            self.cmb_tr_style.addItem(label, sid)
            self.cmb_tr_style.setItemData(self.cmb_tr_style.count() - 1, instr, Qt.ToolTipRole)
        for item in self._custom_translation_styles:
            self.cmb_tr_style.addItem(f"{item['name']} (Tuỳ chỉnh)", item["id"])
            self.cmb_tr_style.setItemData(self.cmb_tr_style.count() - 1, item["instruction"], Qt.ToolTipRole)
        idx = self.cmb_tr_style.findData(cur)
        self.cmb_tr_style.setCurrentIndex(idx if idx >= 0 else 0)
        self.cmb_tr_style.blockSignals(False)
        self._on_tr_style_changed()

    def _on_tr_style_changed(self) -> None:
        if not hasattr(self, "btn_del_tr_style") or not hasattr(self, "cmb_tr_style"):
            return
        sid = str(self.cmb_tr_style.currentData() or "natural")
        is_custom = any(item.get("id") == sid for item in self._custom_translation_styles)
        self.btn_del_tr_style.setEnabled(is_custom)
        tip = self.cmb_tr_style.currentData(Qt.ToolTipRole) or ""
        self.cmb_tr_style.setToolTip(str(tip))

    def _on_add_tr_style(self) -> None:
        from PySide6.QtWidgets import QDialogButtonBox
        import re as _re

        dlg = QDialog(self)
        dlg.setWindowTitle("Thêm phong cách dịch")
        dlg.setMinimumWidth(380)
        form = QVBoxLayout(dlg)
        form.setSpacing(10)
        lbl_name = QLabel("Tên phong cách:", dlg)
        txt_name = QLineEdit(dlg)
        txt_name.setPlaceholderText("VD: Review công nghệ, Kể chuyện đêm khuya...")
        lbl_instr = QLabel("Mô tả / Chỉ dẫn cho AI:", dlg)
        txt_instr = QLineEdit(dlg)
        txt_instr.setPlaceholderText("VD: Dùng văn phong sắc sảo, giữ nguyên thuật ngữ tiếng Anh.")
        form.addWidget(lbl_name)
        form.addWidget(txt_name)
        form.addWidget(lbl_instr)
        form.addWidget(txt_instr)
        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, dlg)
        btns.button(QDialogButtonBox.Ok).setText("Thêm")
        btns.button(QDialogButtonBox.Cancel).setText("Huỷ")
        btns.accepted.connect(dlg.accept)
        btns.rejected.connect(dlg.reject)
        form.addWidget(btns)
        if dlg.exec() != QDialog.Accepted:
            return
        name = txt_name.text().strip()
        instr = txt_instr.text().strip()
        if not name or not instr:
            QMessageBox.warning(self, "Thiếu thông tin", "Vui lòng nhập cả Tên phong cách và Chỉ dẫn cho AI.")
            return
        slug = _re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or "style"
        existing = {s["id"] for s in self._custom_translation_styles} | {s[0] for s in BUILTIN_TRANSLATION_STYLES}
        sid = f"custom_{slug}"
        n = 2
        while sid in existing:
            sid = f"custom_{slug}_{n}"
            n += 1
        self._custom_translation_styles.append({"id": sid, "name": name, "instruction": instr})
        self._reload_tr_styles(sid)

    def _on_del_tr_style(self) -> None:
        sid = str(self.cmb_tr_style.currentData() or "")
        self._custom_translation_styles = [s for s in self._custom_translation_styles if s.get("id") != sid]
        self._reload_tr_styles("natural")

    def _selected_builtin_model_id(self) -> str | None:
        if not hasattr(self, "cmb_tr_engine"):
            return None
        val = str(self.cmb_tr_engine.currentData() or "builtin")
        if val == "builtin":
            return "gemma-4-e2b"
        if val.startswith("builtin:"):
            return val.split(":", 1)[1]
        return None

    def _refresh_tr_delete_btn(self) -> None:
        if not hasattr(self, "btn_tr_delete"):
            return
        mid = self._selected_builtin_model_id()
        can_del = bool(mid and not self.btn_tr_download.is_downloading and local_llm.has_model_file(mid))
        self.btn_tr_delete.setEnabled(can_del)

    def _on_delete_tr_model(self) -> None:
        mid = self._selected_builtin_model_id()
        if not mid:
            return
        spec = local_llm.get_model_spec(mid)
        from src.ui.components.themed_confirm_dialog import ThemedConfirmDialog
        if not ThemedConfirmDialog.ask_confirm(
            self,
            title="Xoá cứng model cục bộ",
            message=f"Xoá cứng hoàn toàn tệp {spec['label']} ({spec['size_bytes'] / 1e9:.1f} GB) khỏi ổ đĩa (và dọn runtime nếu không còn model nào)? Dữ liệu sẽ mất vĩnh viễn.",
            icon_name="trash",
            tone="warning",
            primary_text="Xoá cứng",
            cancel_text="Huỷ",
        ):
            return
        try:
            removed = local_llm.delete_model(mid)
        except Exception as ex:
            QMessageBox.warning(self, "Không xoá được model", str(ex))
            return
        self._on_translate_engine_changed()
        if removed:
            event_bus.notify.emit("info", f"Đã xoá cứng hoàn toàn {spec['label']} khỏi máy.", 3000)

    @staticmethod
    def _sync_card_dividers(card: QFrame) -> None:
        card_lay = card.layout()
        if card_lay is None:
            return
        widgets = [card_lay.itemAt(i).widget() for i in range(card_lay.count())]
        widgets = [w for w in widgets if w is not None]
        has_visible_before = False
        for idx, w in enumerate(widgets):
            if w.objectName() == "settingsRowDivider":
                has_visible_after = any(
                    later.objectName() != "settingsRowDivider" and not later.isHidden()
                    for later in widgets[idx + 1:]
                )
                w.setVisible(has_visible_before and has_visible_after)
            elif not w.isHidden():
                has_visible_before = True

    def _sync_llm_source_visibility(self, is_api: bool) -> None:
        if hasattr(self, "_llm_local_row"):
            self._llm_local_row.setVisible(not is_api)
        if not is_api:
            for row in getattr(self, "_llm_api_rows", ()):
                row.setVisible(False)
        else:
            preset = LLMAPIService.get_llm_provider(
                self.cmb_llm_provider.currentData() if hasattr(self, "cmb_llm_provider") else None
            )
            show_url = bool(preset.get("show_url", False))
            show_key = bool(preset.get("requires_key")) or not bool(preset.get("is_local"))
            self._llm_provider_row.setVisible(True)
            self._llm_url_row.setVisible(show_url)
            self._llm_model_row.setVisible(True)
            self._llm_key_row.setVisible(show_key)
            self._llm_test_row.setVisible(True)
        if hasattr(self, "lbl_llm_hint"):
            self.lbl_llm_hint.setVisible(is_api)
        if getattr(self, "_llm_local_perf_lbl", None) is not None:
            self._llm_local_perf_lbl.setVisible(not is_api)
        if getattr(self, "_llm_local_perf_card", None) is not None:
            self._llm_local_perf_card.setVisible(not is_api)
        if getattr(self, "_llm_group_card", None) is not None:
            self._sync_card_dividers(self._llm_group_card)

    def _on_llm_source_changed(self, source_id: int) -> None:
        if not hasattr(self, "cmb_tr_engine"):
            return
        is_api = source_id == 1
        cur = str(self.cmb_tr_engine.currentData() or "builtin")
        if is_api:
            if cur != "provider":
                self._last_local_llm_engine = cur
            target_idx = self.cmb_tr_engine.findData("provider")
        else:
            target = getattr(self, "_last_local_llm_engine", "builtin") or "builtin"
            if target == "provider":
                target = "builtin"
            target_idx = self.cmb_tr_engine.findData(target)
            if target_idx < 0:
                target_idx = 0
        if target_idx >= 0 and self.cmb_tr_engine.currentIndex() != target_idx:
            self.cmb_tr_engine.blockSignals(True)
            self.cmb_tr_engine.setCurrentIndex(target_idx)
            self.cmb_tr_engine.blockSignals(False)
        self._on_translate_engine_changed()

    def _on_translate_engine_changed(self) -> None:
        if not hasattr(self, "btn_tr_download") or not hasattr(self, "cmb_tr_engine"):
            return
        eng = str(self.cmb_tr_engine.currentData() or "builtin")
        is_provider = eng == "provider"
        mid = self._selected_builtin_model_id()
        if mid is not None:
            self.btn_tr_download.set_model_id(mid, enabled=True)
        else:
            self.btn_tr_download.set_model_id(None, enabled=False)
        self._refresh_tr_delete_btn()
        if not is_provider:
            self._last_local_llm_engine = eng
        if hasattr(self, "seg_llm_source"):
            self.seg_llm_source.group.blockSignals(True)
            btn = self.seg_llm_source.group.button(1 if is_provider else 0)
            if btn is not None:
                btn.setChecked(True)
            self.seg_llm_source.group.blockSignals(False)
        if hasattr(self, "lbl_llm_status") and not is_provider:
            self.lbl_llm_status.hide()
        self._sync_llm_source_visibility(is_provider)

    def _llm_config_base_dir(self) -> str:
        return self._llm_base_dir or self.manager.base_dir

    def _load_llm_config(self) -> None:
        # File cấu hình nhỏ (<1KB), đọc khi mở trang Cài đặt; không gọi mạng/giải mã media.
        if not hasattr(self, "cmb_llm_provider"):
            return
        cfg = LLMAPIService.load_llm_config(self._llm_config_base_dir())
        if cfg["provider"] == BUILTIN_PROVIDER_ID:
            # Chế độ API tách biệt khỏi model tích hợp sẵn; nếu file cũ lưu 'builtin' thì nạp mặc định cho tab API
            cfg = dict(DEFAULT_LLM_CONFIG)
        idx = self.cmb_llm_provider.findData(cfg["provider"])
        self.cmb_llm_provider.blockSignals(True)
        self.cmb_llm_provider.setCurrentIndex(idx if idx >= 0 else 0)
        self.cmb_llm_provider.blockSignals(False)
        self.txt_llm_base_url.setText(cfg["base_url"])
        preset = LLMAPIService.get_llm_provider(self.cmb_llm_provider.currentData())
        self.txt_llm_model.set_choices(preset.get("models") or (), preferred=cfg["model_name"])
        self.txt_llm_api_key.setText(cfg["api_key"])
        self._llm_key_visible = False
        self.txt_llm_api_key.setEchoMode(QLineEdit.Password)
        self.btn_llm_key_toggle.setText("Hiện")
        self._llm_loaded_config = {
            "provider": str(self.cmb_llm_provider.currentData() or cfg["provider"]),
            "base_url": self.txt_llm_base_url.text().strip(),
            "model_name": self.txt_llm_model.text().strip(),
            "api_key": self.txt_llm_api_key.text().strip(),
        }
        self.lbl_llm_status.hide()
        self._update_llm_hint()

    def _update_llm_hint(self) -> None:
        preset = LLMAPIService.get_llm_provider(self.cmb_llm_provider.currentData())
        self.lbl_llm_hint.setText(preset.get("hint", ""))
        self.txt_llm_base_url.setPlaceholderText(preset.get("base_url") or "https://.../v1")
        self.txt_llm_model.setPlaceholderText(preset.get("default_model") or "Tên model")
        self.txt_llm_api_key.setPlaceholderText(
            "Bắt buộc" if preset.get("requires_key") else "Không bắt buộc (để trống nếu self-host)"
        )

    def _on_llm_provider_changed(self, _index: int = -1) -> None:
        if not hasattr(self, "cmb_llm_provider"):
            return
        preset = LLMAPIService.get_llm_provider(self.cmb_llm_provider.currentData())
        if preset.get("base_url"):
            self.txt_llm_base_url.setText(preset["base_url"])
        self.txt_llm_model.set_choices(preset.get("models") or (), preferred=str(preset.get("default_model") or ""))
        # Không tự mang API key của nhà cung cấp cũ sang nhà cung cấp mới.
        had_key = bool(self.txt_llm_api_key.text().strip())
        self.txt_llm_api_key.clear()
        self._llm_key_visible = False
        self.txt_llm_api_key.setEchoMode(QLineEdit.Password)
        self.btn_llm_key_toggle.setText("Hiện")
        if had_key and (preset.get("requires_key") or not preset.get("is_local")):
            self._set_llm_status(
                "Đã đổi nhà cung cấp — vui lòng nhập lại API key nếu nhà cung cấp mới yêu cầu.",
                tone="warning",
            )
        else:
            self.lbl_llm_status.hide()
        self._update_llm_hint()
        is_provider = hasattr(self, "cmb_tr_engine") and str(self.cmb_tr_engine.currentData() or "") == "provider"
        self._sync_llm_source_visibility(is_provider)

    def _toggle_llm_api_key(self) -> None:
        self._llm_key_visible = not self._llm_key_visible
        self.txt_llm_api_key.setEchoMode(
            QLineEdit.Normal if self._llm_key_visible else QLineEdit.Password
        )
        self.btn_llm_key_toggle.setText("Ẩn" if self._llm_key_visible else "Hiện")

    def _set_llm_status(self, message: str, *, tone: str = "warning") -> None:
        if not hasattr(self, "lbl_llm_status"):
            return
        roles = {"success": "success", "info": "text_muted", "warning": "warning", "error": "danger"}
        role = roles.get(tone, "warning")
        self.lbl_llm_status.setStyleSheet(f"color: @{{{role}}}; font-weight: 500;")
        self.lbl_llm_status.setText(message)
        self.lbl_llm_status.setVisible(bool(message.strip()))

    def _show_llm_error(self, message: str) -> None:
        self._set_llm_status(f"⚠ {message}", tone="error")
        event_bus.notify.emit("warning", message, 4000)

    def _on_dialog_destroyed(self, *_args) -> None:
        self._llm_destroyed = True
        self._llm_probe_seq = getattr(self, "_llm_probe_seq", 0) + 1

    def _on_llm_api_test_clicked(self) -> None:
        if not hasattr(self, "btn_llm_api_test"):
            return
        pid = str(self.cmb_llm_provider.currentData() or "custom")
        base_url = self.txt_llm_base_url.text().strip()
        model_name = self.txt_llm_model.text().strip()
        api_key = self.txt_llm_api_key.text().strip()
        self._llm_probe_seq = getattr(self, "_llm_probe_seq", 0) + 1
        seq = self._llm_probe_seq
        self.btn_llm_api_test.setEnabled(False)
        self.btn_llm_api_test.setText("Đang kiểm tra...")
        self._set_llm_status("Đang kết nối tới máy chủ LLM...", tone="info")
        run_in_background(
            lambda: LLMAPIService.probe_llm_api_connection(
                provider_id=pid,
                base_url=base_url,
                model_name=model_name,
                api_key=api_key,
            ),
            on_done=lambda res, s=seq: self._on_llm_api_test_done(res, s),
            on_error=lambda ex, s=seq: self._on_llm_api_test_error(ex, s),
        )

    def _on_llm_api_test_done(self, result, seq: int | None = None) -> None:
        if getattr(self, "_llm_destroyed", False):
            return
        if seq is not None and seq != getattr(self, "_llm_probe_seq", 0):
            return
        try:
            self.btn_llm_api_test.setEnabled(True)
            self.btn_llm_api_test.setText("Kiểm tra kết nối")
            ok, msg, discovered = result if isinstance(result, tuple) and len(result) == 3 else (False, str(result), [])
            if ok and discovered and hasattr(self.txt_llm_model, "merge_discovered_models"):
                self.txt_llm_model.merge_discovered_models(discovered)
                msg = f"{msg} (Đã nạp {len(discovered)} model)."
            self._set_llm_status(msg, tone="success" if ok else "error")
        except RuntimeError:
            pass

    def _on_llm_api_test_error(self, exc: Exception, seq: int | None = None) -> None:
        if getattr(self, "_llm_destroyed", False):
            return
        if seq is not None and seq != getattr(self, "_llm_probe_seq", 0):
            return
        try:
            self.btn_llm_api_test.setEnabled(True)
            self.btn_llm_api_test.setText("Kiểm tra kết nối")
            self._set_llm_status(f"Lỗi kiểm tra kết nối: {exc}", tone="error")
        except RuntimeError:
            pass

    def _save_llm_config(self) -> bool:
        # Ghi file cấu hình nhỏ (<1KB, atomic) khi bấm Lưu; không gọi mạng/giải mã media.
        if not hasattr(self, "cmb_llm_provider"):
            return True
        self.lbl_llm_status.hide()
        current = {
            "provider": str(self.cmb_llm_provider.currentData() or ""),
            "base_url": self.txt_llm_base_url.text().strip(),
            "model_name": self.txt_llm_model.text().strip(),
            "api_key": self.txt_llm_api_key.text().strip(),
        }
        # Không ghi lại file khi người dùng chỉ đổi cài đặt khác; cũng tránh bị chặn bởi
        # cấu hình LLM cũ đang thiếu API key mà họ không định sửa.
        if getattr(self, "_llm_loaded_config", None) == current:
            return True
        try:
            saved = LLMAPIService.save_llm_config(
                self._llm_config_base_dir(),
                provider_id=current["provider"],
                base_url=current["base_url"],
                model_name=current["model_name"],
                api_key=current["api_key"],
            )
        except Exception as ex:
            self._show_llm_error(str(ex))
            return False
        self._llm_loaded_config = {
            "provider": str(saved.get("provider", current["provider"])),
            "base_url": str(saved.get("base_url", current["base_url"])),
            "model_name": str(saved.get("model_name", current["model_name"])),
            "api_key": str(saved.get("api_key", current["api_key"])),
        }
        return True

    @staticmethod
    def _rechunk_spin(min_v: int, max_v: int, step: int, suffix: str = "", special: str = "") -> ScrubSpinBox:
        sp = ScrubSpinBox()
        sp.setRange(min_v, max_v)
        sp.setSingleStep(step)
        if suffix:
            sp.setSuffix(suffix)
        if special:
            sp.setSpecialValueText(special)
        sp.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        sp.setFixedSize(CONTROL_W, CONTROL_H)
        return sp

    def _page_rechunk(self) -> QWidget:
        page, lay = self._make_page(
            "Rechunk",
            "Nơi cấu hình duy nhất cho chia lại câu, căn mốc từng từ, dời mốc và nối khối (Snap).",
        )
        # Giữ rãnh thanh cuộn 5px ổn định để bề ngang các card không giật trái/phải khi đổi nhóm cao/thấp
        page.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)

        self.chk_rc_auto_after_gen = AppleSwitch()
        self.seg_rc_mode = SegmentedControl(["Nhịp thở", "Hiển thị", "Ngữ nghĩa"])
        self.rc_mode_group = self.seg_rc_mode.group
        self.rc_mode_group.idToggled.connect(lambda idx, chk: self._sync_rechunk_mode_cards(idx, animate=True) if chk else None)

        try:
            from src.core.types import RuntimePaths
            from src.engines.ctc_aligner import CTCForcedAligner
            mms_ok = CTCForcedAligner.is_available(RuntimePaths.detect().model_dir)
        except Exception:
            mms_ok = False
        self.chk_rc_mms = AppleSwitch()
        self.btn_dl_mms = QPushButton("Tải ngay (~303 MB)")
        self.btn_dl_mms.setCursor(Qt.PointingHandCursor)
        self.btn_dl_mms.setFixedHeight(26)
        self.btn_dl_mms.setVisible(not mms_ok)
        self.btn_dl_mms.clicked.connect(self._action_download_mms_model)
        mms_ctrl_box = QWidget()
        mms_ctrl_lay = QHBoxLayout(mms_ctrl_box)
        mms_ctrl_lay.setContentsMargins(0, 0, 0, 0)
        mms_ctrl_lay.setSpacing(8)
        mms_ctrl_lay.addWidget(self.btn_dl_mms)
        mms_ctrl_lay.addWidget(self.chk_rc_mms)

        mms_desc = (
            "Tách biệt nhận dạng chữ và căn mốc âm học từng từ (~15–25ms) 1 lần, tự lưu đệm cho mọi thao tác."
            if mms_ok
            else "Chưa tải trên máy — tự tải gói dữ liệu căn mốc (~303 MB) ở lần chạy đầu tiên (hoặc bấm Tải ngay)."
        )
        mms_row = self._row(
            "Căn mốc từng từ chính xác",
            mms_desc,
            mms_ctrl_box,
        )
        self._lbl_rc_mms_desc = mms_row.findChild(QLabel, "settingsHint")

        self._add_group(lay, "Tự động & Phương pháp", [
            self._row(
                "Tự chạy sau khi tạo phụ đề",
                "Tự động chia lại câu bằng cấu hình dưới đây ngay khi trích xuất AI xong.",
                self.chk_rc_auto_after_gen,
            ),
            mms_row,
            self._row(
                "Phương pháp chia câu",
                "Chọn cách ngắt khối mặc định cho cả tự động lẫn thủ công.",
                self.seg_rc_mode,
            ),
        ])

        self._rc_mode_stack = _SmoothModeStack(page)
        lay.addWidget(self._rc_mode_stack)

        def _make_mode_subpage(title: str, rows: list[QWidget]) -> tuple[QLabel | None, QFrame]:
            sub = QWidget(self._rc_mode_stack)
            sub_lay = QVBoxLayout(sub)
            sub_lay.setContentsMargins(0, 0, 0, 0)
            sub_lay.setSpacing(T.SPACING_SM)
            grp = self._add_group(sub_lay, title, rows)
            self._rc_mode_stack.add_page(sub)
            return grp

        # --- Nhóm thông số Nhịp thở ---
        self.seg_rc_way = SegmentedControl(["Chỉ chẻ thêm", "Gộp rồi ngắt"])
        self.rc_way_group = self.seg_rc_way.group
        self.spin_rc_dwell = self._rechunk_spin(40, 500, 10, " ms")
        self.spin_rc_drop = self._rechunk_spin(20, 90, 5, " %")
        self.spin_rc_short_merge = self._rechunk_spin(0, 800, 10, " ms", special="Tắt (0 ms)")
        self.spin_rc_hard_gap = self._rechunk_spin(150, 1500, 10, " ms")
        self.chk_rc_mms_tail = AppleSwitch()
        self.spin_rc_cap = self._rechunk_spin(0, 30, 1, " từ", special="Không giới hạn")
        self.chk_rc_hybrid_llm = AppleSwitch()
        self.spin_rc_cap.valueChanged.connect(lambda v: self.chk_rc_hybrid_llm.setEnabled(v > 0))

        try:
            from src.engines.firered_vad import FireRedVadEngine, SileroVadEngine
            vad_ok = FireRedVadEngine.is_downloaded() or SileroVadEngine.is_downloaded()
        except Exception:
            vad_ok = False
        self.chk_rc_vad = AppleSwitch()
        self.chk_rc_vad.setEnabled(vad_ok)

        self.chk_rc_protect = AppleSwitch()

        self._rc_smart_group = _make_mode_subpage("Thông số nhịp thở", [
            self._row("Cách ngắt khối", "Chỉ chẻ thêm giữ biên cũ; Gộp rồi ngắt gom cụm liền nhau rồi chia lại.", self.seg_rc_way),
            self._row("Khoảng nghỉ tối thiểu", "Độ dài tối thiểu của đáy lặng để tách cụm từ.", self.spin_rc_dwell),
            self._row("Độ sụt năng lượng", "Độ sâu sụt giảm so với đỉnh phát âm liền trước.", self.spin_rc_drop),
            self._row(
                "Gộp cụm ngắn / cảm thán",
                "Gộp mảnh 1–2 từ (\"đó\", \"thấy chưa\", \"Ồ\"...) về phía gần hơn nếu khoảng lặng dưới ngưỡng này (0 = tắt).",
                self.spin_rc_short_merge,
            ),
            self._row(
                "Tách cứng khoảng lặng",
                "Khoảng lặng đạt ngưỡng này luôn tách thành cụm mới (kể cả sau từ nối hay cụm 1 từ).",
                self.spin_rc_hard_gap,
            ),
            self._row(
                "Ôm đuôi âm tiết đi xuống",
                "Trượt mốc kết thúc MMS dọc theo sườn năng lượng đi xuống tới đáy lặng (vẫn cộng Offset & Snap bên dưới).",
                self.chk_rc_mms_tail,
            ),
            self._row("Trần độ dài (Hybrid)", "Câu vượt quá số từ này sẽ tự động chẻ mềm.", self.spin_rc_cap),
            self._row("Dùng AI ngữ nghĩa cho câu dài", "Khi câu nói liền không nghỉ vượt trần, gọi AI cắt đúng nghĩa (lỗi mạng tự về DP).", self.chk_rc_hybrid_llm),
            self._row("Lọc nhạc nền thông minh", "Bắt khoảng nghỉ giọng nói kể cả khi có nhạc nền.", self.chk_rc_vad),
            self._row("Bảo vệ từ nối (Việt / Anh)", "Tùy chọn phụ trợ: tránh ngắt sau từ nối Việt/Anh khi khe nghỉ còn ngắn.", self.chk_rc_protect),
        ])

        # --- Nhóm thông số Hiển thị ---
        self.spin_rc_text_words = self._rechunk_spin(1, 30, 1, " từ")
        self.spin_rc_text_cpl = self._rechunk_spin(0, 80, 2, " ký tự", special="Tự do")
        self.spin_rc_text_lines = self._rechunk_spin(1, 5, 1, " dòng")
        self.chk_rc_text_punct = AppleSwitch()
        self._rc_text_group = _make_mode_subpage("Thông số hiển thị", [
            self._row("Số từ tối đa / khối", "Giới hạn số từ mỗi khối (chọn 1 từ để tách từng từ riêng theo mốc MMS).", self.spin_rc_text_words),
            self._row("Ký tự tối đa / dòng (CPL)", "Giới hạn độ dài mỗi dòng (0 = tự do).", self.spin_rc_text_cpl),
            self._row("Số dòng tối đa", "Số dòng hiển thị tối đa trên một khối (1–5 dòng).", self.spin_rc_text_lines),
            self._row("Ngắt theo dấu câu (. , ? !)", "Ưu tiên ngắt tại dấu chấm, phẩy, hỏi, chấm than.", self.chk_rc_text_punct),
        ])

        # --- Nhóm thông số Ngữ nghĩa AI ---
        self.spin_rc_llm_words = self._rechunk_spin(4, 25, 1, " từ")
        self.spin_rc_llm_cpl = self._rechunk_spin(16, 60, 2, " ký tự")
        self.spin_rc_llm_lines = self._rechunk_spin(1, 2, 1, " dòng")
        self._rc_llm_group = _make_mode_subpage("Thông số ngữ nghĩa AI", [
            self._row("Số từ tối đa / khối", "Dùng cấu hình API của AI Chat, giữ nguyên chữ và mốc gốc.", self.spin_rc_llm_words),
            self._row("Ký tự tối đa / dòng (CPL)", "Độ dài mỗi dòng mục tiêu cho LLM chia câu.", self.spin_rc_llm_cpl),
            self._row("Số dòng tối đa", "Số dòng tối đa trên một khối phụ đề.", self.spin_rc_llm_lines),
        ])

        # --- Nhóm Căn mốc & Nối khối (Snap) ---
        self.spin_rc_off_start = self._rechunk_spin(-2000, 2000, 10, " ms", special="0 ms")
        self.spin_rc_off_end = self._rechunk_spin(-2000, 5000, 10, " ms", special="0 ms")
        self.chk_rc_scene_cut = AppleSwitch()
        self.chk_rc_auto_snap = AppleSwitch()
        self.cmb_rc_snap_mode = QComboBox()
        self.cmb_rc_snap_mode.setFixedSize(CONTROL_W, CONTROL_H)
        self.cmb_rc_snap_mode.addItem("Kéo đuôi khối trước", "out")
        self.cmb_rc_snap_mode.addItem("Kéo đầu khối sau", "in")
        self.cmb_rc_snap_mode.addItem("Chia đôi khoảng hở", "center")
        self.spin_rc_snap_gap = self._rechunk_spin(50, 5000, 50, " ms")
        self.chk_rc_auto_snap.toggled.connect(self._sync_rechunk_snap_controls)

        self._add_group(lay, "Căn mốc & Nối khối (Snap)", [
            self._row("Dời điểm bắt đầu", "Cộng vào mốc bắt đầu mọi khối (âm = sớm hơn, dương = muộn hơn).", self.spin_rc_off_start),
            self._row("Dời điểm kết thúc", "Cộng vào mốc kết thúc mọi khối (tự kẹp không đè khối sau).", self.spin_rc_off_end),
            self._row("Khớp chuyển cảnh video", "Dò cú cắt cảnh để tránh phụ đề vắt ngang lúc đổi cảnh.", self.chk_rc_scene_cut),
            self._row("Tự động nối khối (Snap)", "Tự nối hai khối liền kề nếu khoảng hở nằm trong ngưỡng.", self.chk_rc_auto_snap),
            self._row("Kiểu nối khối (Snap)", "Mép được kéo khi nối hai khối liền kề.", self.cmb_rc_snap_mode),
            self._row("Ngưỡng nối khối (Snap)", "Bỏ qua khoảng lặng dài hơn ngưỡng này (dùng chung với Timeline).", self.spin_rc_snap_gap),
        ])

        lay.addStretch(1)
        return page

    def _sync_rechunk_mode_cards(self, mode_idx: int, *, animate: bool = False) -> None:
        self._rc_mode_stack.set_current_index(mode_idx, animate=animate)

    def _sync_rechunk_snap_controls(self, enabled: bool) -> None:
        self.cmb_rc_snap_mode.setEnabled(bool(enabled))
        self.spin_rc_snap_gap.setEnabled(bool(enabled))

    def _page_block_edit(self) -> QWidget:
        page, lay = self._make_page(
            "Cắt & Gộp",
            "Tùy chỉnh cách căn mốc từng từ, dời offset đầu/đuôi và giữ định dạng khi cắt (C / Ctrl+B), gộp (Ctrl+J) hoặc sửa chữ.",
        )

        # --- Nhóm 1: Cắt / Tách khối ---
        self.cmb_be_split_align = QComboBox()
        self.cmb_be_split_align.setFixedSize(CONTROL_W, CONTROL_H)
        self.cmb_be_split_align.addItem("Cả hai nửa (mốc từ)", "both")
        self.cmb_be_split_align.addItem("Chỉ nửa phải (đầu khối mới)", "right")
        self.cmb_be_split_align.addItem("Chỉ nửa trái (đuôi khối cũ)", "left")
        self.cmb_be_split_align.addItem("Giữ nguyên tại Playhead", "none")

        self.spin_be_split_off_start = self._rechunk_spin(-1000, 1000, 10, " ms", special="0 ms")
        self.spin_be_split_off_end = self._rechunk_spin(-1000, 2000, 10, " ms", special="0 ms")
        self.chk_be_split_snap = AppleSwitch()
        self.chk_be_split_cap = AppleSwitch()

        self._add_group(lay, "Cắt / Tách khối (Phím C & Ctrl+B)", [
            self._row(
                "Căn mốc sau khi cắt",
                "Chọn nửa nào tự dịch về đúng mốc từ sau khi cắt khối.",
                self.cmb_be_split_align,
            ),
            self._row(
                "Dời đầu nửa phải (Offset Start)",
                "Cộng vào mốc bắt đầu của khối tách ra (0 ms = giữ đúng mốc từ).",
                self.spin_be_split_off_start,
            ),
            self._row(
                "Dời đuôi nửa trái (Offset End)",
                "Cộng vào mốc kết thúc của nửa bên trái (tự kẹp không đè nửa phải).",
                self.spin_be_split_off_end,
            ),
            self._row(
                "Khít mép hai nửa sau khi cắt",
                "Tự nối khít hai nửa theo kiểu Snap đang dùng, tránh khe hở nhấp nháy.",
                self.chk_be_split_snap,
            ),
            self._row(
                "Viết hoa đầu nửa phải",
                "Tự viết hoa chữ cái đầu của khối tách ra phía sau.",
                self.chk_be_split_cap,
            ),
        ])

        # --- Nhóm 2: Gộp khối ---
        self.cmb_be_merge_timing = QComboBox()
        self.cmb_be_merge_timing.setFixedSize(CONTROL_W, CONTROL_H)
        self.cmb_be_merge_timing.addItem("Giữ biên ngoài hai khối", "keep_outer")
        self.cmb_be_merge_timing.addItem("Co sát mốc từ", "tight_mms")

        self.spin_be_merge_off_start = self._rechunk_spin(-1000, 1000, 10, " ms", special="0 ms")
        self.spin_be_merge_off_end = self._rechunk_spin(-1000, 2000, 10, " ms", special="0 ms")
        self.chk_be_merge_lower = AppleSwitch()

        self._add_group(lay, "Gộp khối (Ctrl+J)", [
            self._row(
                "Mốc thời gian sau khi gộp",
                "Giữ nguyên mép ngoài cũ hoặc co sát theo mốc từ đầu và cuối.",
                self.cmb_be_merge_timing,
            ),
            self._row(
                "Dời đầu sau khi gộp",
                "Cộng vào mốc bắt đầu khối vừa gộp (tự kẹp không đè khối trước).",
                self.spin_be_merge_off_start,
            ),
            self._row(
                "Dời đuôi sau khi gộp",
                "Cộng vào mốc kết thúc khối vừa gộp (tự kẹp không đè khối sau).",
                self.spin_be_merge_off_end,
            ),
            self._row(
                "Hạ chữ thường khối nối sau",
                "Đổi chữ cái đầu các khối ghép phía sau sang chữ thường.",
                self.chk_be_merge_lower,
            ),
        ])

        # --- Nhóm 3: Sửa chữ trực tiếp ---
        self.chk_be_edit_trim = AppleSwitch()
        self._add_group(lay, "Sửa chữ trực tiếp trên khối", [
            self._row(
                "Tự co mốc khi xoá chữ đầu / cuối",
                "Xoá từ ở đầu hoặc cuối khối sẽ tự dời start/end tới đúng mốc từ còn lại.",
                self.chk_be_edit_trim,
            ),
        ])

        lay.addStretch(1)
        return page

    def _page_system(self) -> QWidget:
        page, lay = self._make_page("Hệ thống")
        self.chk_auto_import_srt = AppleSwitch()
        self.cmb_srt_drop_placement = QComboBox()
        self.cmb_srt_drop_placement.setFixedSize(CONTROL_W, CONTROL_H)
        self.cmb_srt_drop_placement.addItem("Luôn hỏi", "ask")
        self.cmb_srt_drop_placement.addItem("Đầu Timeline (00:00)", "from_start")
        self.cmb_srt_drop_placement.addItem("Tại Playhead", "from_playhead")
        self._add_group(lay, "Timeline & Phụ đề", [
            self._row(
                "Tự nạp phụ đề đi kèm",
                "Gắn tệp .srt/.vtt cùng tên khi thêm media.",
                self.chk_auto_import_srt,
            ),
            self._row(
                "Vị trí thả SRT lên Timeline",
                "Mốc đặt khi kéo thả phụ đề vào Timeline.",
                self.cmb_srt_drop_placement,
            ),
        ])

        self.chk_auto_cleanup = AppleSwitch()
        self.chk_auto_update = AppleSwitch()
        self.spin_max_history = QSpinBox()
        self.spin_max_history.setRange(5, 100)
        self.spin_max_history.setSuffix(" bước")
        self.spin_max_history.setFixedSize(CONTROL_W, CONTROL_H)
        self.btn_check_update = QPushButton("Cập nhật")
        self.btn_check_update.setFixedSize(CONTROL_W, CONTROL_H)
        self.btn_check_update.clicked.connect(self._action_check_update)
        self.btn_rollback_update = QPushButton("Chưa có bản sao lưu")
        self.btn_rollback_update.setFixedSize(CONTROL_W, CONTROL_H)
        self.btn_rollback_update.setEnabled(False)
        self.btn_rollback_update.clicked.connect(self._action_rollback_update)
        self._add_group(lay, "Ứng dụng", [
            self._row("Tự dọn tệp tạm", "Xóa tệp WAV tạm khi đóng ứng dụng.", self.chk_auto_cleanup),
            self._row("Lịch sử hoàn tác", "Số bước Ctrl+Z tối đa.", self.spin_max_history),
        ])

        # Cập nhật tách thành nhãn riêng: không trộn chung với các thiết lập của ứng dụng
        self._add_group(lay, "Cập nhật", [
            self._row(
                "Tự động cập nhật",
                "Tự kiểm tra và thông báo bản mới khi mở ứng dụng.",
                self.chk_auto_update,
            ),
            self._row(
                "Cập nhật trực tuyến",
                f"Phiên bản hiện tại: v{APP_VERSION} (hỗ trợ tải tiếp tục & kiểm chứng SHA-256).",
                self.btn_check_update,
            ),
            self._row(
                "Khôi phục bản trước",
                "Quay lại phiên bản ổn định liền trước nếu bản mới không tương thích.",
                self.btn_rollback_update,
            ),
        ])
        lay.addStretch(1)
        return page

    def _page_shortcuts(self) -> QWidget:
        page, lay = self._make_page(
            "Phím tắt",
            "Bấm vào thanh tìm kiếm rồi gõ tên hoặc nhấn trực tiếp tổ hợp phím hiện tại (VD: Ctrl+J, F5, Space). Bật 'Bắt phím' để tìm cả phím đơn (C, I, O, M...).",
        )
        search_bar = QHBoxLayout()
        search_bar.setContentsMargins(0, 0, 0, 0)
        search_bar.setSpacing(8)

        self.txt_shortcut_filter = ShortcutSearchEdit()
        self.txt_shortcut_filter.setFixedHeight(CONTROL_H)
        self.txt_shortcut_filter.shortcut_query_changed.connect(self._filter_shortcuts)
        search_bar.addWidget(self.txt_shortcut_filter, 1)

        self.btn_shortcut_capture = QPushButton("Bắt phím")
        self.btn_shortcut_capture.setIcon(get_icon("zap", "text_secondary", 14))
        self.btn_shortcut_capture.setCheckable(True)
        self.btn_shortcut_capture.setCursor(Qt.PointingHandCursor)
        self.btn_shortcut_capture.setFixedHeight(CONTROL_H)
        self.btn_shortcut_capture.setToolTip(
            "Bật để bấm trực tiếp bất kỳ phím đơn (C, I, O, M, Space, [...) hoặc tổ hợp phím cần tìm"
        )
        self.btn_shortcut_capture.toggled.connect(self.txt_shortcut_filter.set_capture_mode)
        self.txt_shortcut_filter.capture_mode_changed.connect(self._on_shortcut_capture_toggled)
        search_bar.addWidget(self.btn_shortcut_capture, 0)
        lay.addLayout(search_bar)
        lay.addSpacing(T.SPACING_XS)

        self._lbl_shortcut_empty = QLabel("Không có chức năng nào khớp phím tắt này.")
        self._lbl_shortcut_empty.setObjectName("settingsHint")
        self._lbl_shortcut_empty.setVisible(False)
        lay.addWidget(self._lbl_shortcut_empty)

        self._shortcut_group_widgets.clear()
        for group_title, items in SHORTCUT_GROUPS:
            rows = []
            entries = []
            for key_name, display_text in items:
                kse = PowerToysKeySequenceEdit()
                kse.setMaximumSequenceLength(1)
                kse.setClearButtonEnabled(True)
                kse.setFixedSize(CONTROL_W, CONTROL_H)
                self._shortcut_edits[key_name] = kse
                row = self._row(display_text, "", kse)
                rows.append(row)
                entries.append((row, key_name, display_text, kse))
            lbl, card = self._add_group(lay, group_title, rows)
            self._shortcut_group_widgets.append((lbl, card, entries))
        lay.addStretch(1)
        return page

    def _on_shortcut_capture_toggled(self, active: bool):
        if hasattr(self, "btn_shortcut_capture"):
            self.btn_shortcut_capture.blockSignals(True)
            self.btn_shortcut_capture.setChecked(active)
            self.btn_shortcut_capture.setText("Đang bắt..." if active else "Bắt phím")
            self.btn_shortcut_capture.setIcon(get_icon("zap", "primary" if active else "text_secondary", 14))
            self.btn_shortcut_capture.blockSignals(False)

    def _filter_shortcuts(self, query: str, captured_codes: list[int] | None = None):
        q = (query or "").strip().lower()
        q_compact = q.replace(" ", "")
        code_set = set(captured_codes) if captured_codes else None
        # Nếu người dùng gõ tay đúng dạng tổ hợp phím (VD "ctrl+j", "f5", "space", "del"), chuẩn hoá luôn để đối chiếu chính xác
        typed_code = None if code_set else (normalize_sequence_code(query.strip()) if q_compact else None)
        total_visible = 0
        for lbl, card, entries in self._shortcut_group_widgets:
            any_visible = False
            for row, _key_name, display_text, kse in entries:
                seq_raw = kse.keySequence().toString(QKeySequence.PortableText)
                seq_str = seq_raw.lower()
                seq_code = normalize_sequence_code(seq_raw)
                if code_set is not None:
                    matched = (seq_code in code_set) or (bool(q) and seq_str == q)
                else:
                    matched = (
                        (not q)
                        or (q in display_text.lower())
                        or (q_compact in seq_str.replace(" ", ""))
                        or (typed_code is not None and seq_code == typed_code)
                    )
                row.setVisible(matched)
                if matched:
                    any_visible = True
                    total_visible += 1
            if lbl is not None:
                lbl.setVisible(any_visible)
            card.setVisible(any_visible)
        if hasattr(self, "_lbl_shortcut_empty"):
            self._lbl_shortcut_empty.setVisible(bool(q) and total_visible == 0)

    # ------------------------------------------------------------------ Dữ liệu
    def _load_page_values(self, idx: int):
        if not self._page_built[idx]:
            return
        cfg = self.manager.settings
        if idx == 0:
            self.chk_show_clip_names.setChecked(getattr(cfg, "show_clip_names_on_waveform", True))
            self.chk_show_info_toasts.setChecked(getattr(cfg, "show_info_toasts", False))
            self._apply_pv_caption_values(self.manager.get_preview_caption_style())
        elif idx == AI_PAGE_INDEX:
            if hasattr(self, "chk_ai_mms_enabled"):
                rc = self.manager.get_rechunk_config(has_audio=True, vad_available=True, mms_available=True)
                self.chk_ai_mms_enabled.setChecked(bool(rc.get("use_mms_align", True)))
            self._load_ai_vad_values()
            self._refresh_ai_aligner_controls()
            self._load_llm_config()
            self._load_tts_values()
            b_mid = resolve_model_id(getattr(cfg, "translate_builtin_model", None))
            engine_val = (
                "provider"
                if cfg.translate_engine == "provider"
                else ("builtin" if b_mid == "gemma-4-e2b" else f"builtin:{b_mid}")
            )
            for combo, value in ((self.cmb_tr_language, cfg.translate_language),
                                 (self.cmb_tr_engine, engine_val),
                                 (self.cmb_tr_output, cfg.translate_output),
                                 (self.cmb_tr_mode, getattr(cfg, "translate_mode", "smart_balanced"))):
                combo.setCurrentIndex(max(0, combo.findData(value)))
            self.chk_spellcheck.setChecked(bool(getattr(cfg, "enable_spellcheck", True)))
            self.chk_auto_spellcheck.setChecked(bool(getattr(cfg, "auto_spellcheck_after_generate", False)))
            self.chk_llm_prewarm.setChecked(bool(getattr(cfg, "keep_local_llm_warm", True)))
            self._custom_translation_styles = list(
                self.manager._coerce("custom_translation_styles", getattr(cfg, "custom_translation_styles", []))
            )
            resolved_style_id, _, _ = resolve_translation_style(
                getattr(cfg, "translate_style", "natural"),
                self._custom_translation_styles,
            )
            self._reload_tr_styles(resolved_style_id)
            lcfg = self.manager._coerce("local_llm_config", getattr(cfg, "local_llm_config", DEFAULT_LOCAL_LLM_CONFIG))
            for combo, val in (
                (self.cmb_llm_gpu_mode, lcfg.get("gpu_mode", "auto")),
                (self.cmb_llm_ctx, int(lcfg.get("context_tokens", 8192))),
                (self.cmb_llm_max_reply, int(lcfg.get("max_reply_tokens", 2048))),
                (self.cmb_llm_ctk, lcfg.get("cache_type_k", "q8_0")),
                (self.cmb_llm_ctv, lcfg.get("cache_type_v", "q8_0")),
                (self.cmb_llm_fa, lcfg.get("flash_attn", "on")),
                (self.cmb_llm_batch, int(lcfg.get("batch_size", 2048))),
                (self.cmb_llm_ubatch, int(lcfg.get("ubatch_size", 512))),
            ):
                combo.setCurrentIndex(max(0, combo.findData(val)))
            self.spin_llm_threads.setValue(int(lcfg.get("threads", 0)))
            self.spin_llm_threads_batch.setValue(int(lcfg.get("threads_batch", 0)))
            self._on_translate_engine_changed()
        elif idx == RECHUNK_PAGE_INDEX:
            rc = self.manager.get_rechunk_config(
                has_audio=True,
                vad_available=self.chk_rc_vad.isEnabled(),
                mms_available=self.chk_rc_mms.isEnabled(),
            )
            self.chk_rc_auto_after_gen.setChecked(bool(rc.get("auto_rechunk_after_generate", True)))
            mode_idx = {"smart": 0, "text": 1, "llm": 2}.get(str(rc.get("mode", "smart")), 0)
            self.rc_mode_group.blockSignals(True)
            self.rc_mode_group.button(mode_idx).setChecked(True)
            self.rc_mode_group.blockSignals(False)
            self._sync_rechunk_mode_cards(mode_idx, animate=False)

            self.rc_way_group.button(1 if rc.get("merge_runs", True) else 0).setChecked(True)
            self.spin_rc_dwell.setValue(int(rc.get("dwell_ms", 50)))
            self.spin_rc_drop.setValue(int(round(float(rc.get("drop_ratio", 0.80)) * 100)))
            self.spin_rc_short_merge.setValue(int(rc.get("short_merge_gap_ms", 220)))
            self.spin_rc_hard_gap.setValue(int(rc.get("hard_gap_ms", 350)))
            self.chk_rc_mms_tail.setChecked(bool(rc.get("mms_tail_follow", True)))
            self.spin_rc_cap.setValue(int(rc.get("hybrid_max_words", 8)))
            self.chk_rc_hybrid_llm.setChecked(bool(rc.get("hybrid_use_llm", False)))
            self.chk_rc_hybrid_llm.setEnabled(self.spin_rc_cap.value() > 0)
            self.chk_rc_vad.setChecked(bool(rc.get("use_vad_pacing", True)) and self.chk_rc_vad.isEnabled())
            self.chk_rc_mms.setChecked(bool(rc.get("use_mms_align", True)))
            if hasattr(self, "btn_dl_mms") and getattr(self, "_mms_dl_signals", None) is None:
                try:
                    from src.core.types import RuntimePaths
                    from src.engines.ctc_aligner import CTCForcedAligner
                    mms_ready = CTCForcedAligner.is_available(RuntimePaths.detect().model_dir)
                except Exception:
                    mms_ready = False
                self.btn_dl_mms.setVisible(not mms_ready)
                if getattr(self, "_lbl_rc_mms_desc", None) is not None:
                    self._lbl_rc_mms_desc.setText(
                        "Tách biệt nhận dạng chữ và căn mốc âm học từng từ (~15–25ms) 1 lần, tự lưu đệm cho mọi thao tác."
                        if mms_ready
                        else "Chưa tải trên máy — tự tải gói dữ liệu căn mốc (~303 MB) ở lần chạy đầu tiên (hoặc bấm Tải ngay)."
                    )
            self.chk_rc_protect.setChecked(bool(rc.get("protect_connectors", True)))

            self.spin_rc_text_words.setValue(int(rc.get("max_words", 14)))
            self.spin_rc_text_cpl.setValue(int(rc.get("max_chars_per_line", 42) or 0))
            self.spin_rc_text_lines.setValue(int(rc.get("max_lines", 2)))
            self.chk_rc_text_punct.setChecked(bool(rc.get("use_punctuation", True)))

            self.spin_rc_llm_words.setValue(int(rc.get("llm_max_words", 12)))
            self.spin_rc_llm_cpl.setValue(int(rc.get("llm_max_chars_per_line", 42)))
            self.spin_rc_llm_lines.setValue(int(rc.get("llm_max_lines", 2)))

            self.spin_rc_off_start.setValue(int(rc.get("offset_start_ms", 0)))
            self.spin_rc_off_end.setValue(int(rc.get("offset_end_ms", 0)))
            self.chk_rc_scene_cut.setChecked(bool(rc.get("scene_cut_aware", True)))
            self.chk_rc_auto_snap.setChecked(bool(rc.get("auto_snap", True)))
            snap_idx = self.cmb_rc_snap_mode.findData(str(rc.get("snap_mode", "out")))
            self.cmb_rc_snap_mode.setCurrentIndex(snap_idx if snap_idx >= 0 else 0)
            self.spin_rc_snap_gap.setValue(int(rc.get("snap_gap_ms", 800)))
            self._sync_rechunk_snap_controls(self.chk_rc_auto_snap.isChecked())
        elif idx == BLOCK_EDIT_PAGE_INDEX:
            be = self.manager.get_block_edit_config()
            sa_idx = self.cmb_be_split_align.findData(str(be.get("split_align_target", "both")))
            self.cmb_be_split_align.setCurrentIndex(sa_idx if sa_idx >= 0 else 0)
            self.spin_be_split_off_start.setValue(int(be.get("split_offset_start_ms", 0)))
            self.spin_be_split_off_end.setValue(int(be.get("split_offset_end_ms", 0)))
            self.chk_be_split_snap.setChecked(bool(be.get("split_keep_gap_snap", False)))
            self.chk_be_split_cap.setChecked(bool(be.get("split_capitalize_second", True)))

            mt_idx = self.cmb_be_merge_timing.findData(str(be.get("merge_timing_mode", "keep_outer")))
            self.cmb_be_merge_timing.setCurrentIndex(mt_idx if mt_idx >= 0 else 0)
            self.spin_be_merge_off_start.setValue(int(be.get("merge_offset_start_ms", 0)))
            self.spin_be_merge_off_end.setValue(int(be.get("merge_offset_end_ms", 0)))
            self.chk_be_merge_lower.setChecked(bool(be.get("merge_lowercase_joined", True)))

            self.chk_be_edit_trim.setChecked(bool(be.get("edit_auto_trim_edges", True)))
        elif idx == SYSTEM_PAGE_INDEX:
            self.chk_auto_cleanup.setChecked(cfg.auto_cleanup_temp_files)
            self.chk_auto_update.setChecked(getattr(cfg, "auto_check_updates", True))
            self.spin_max_history.setValue(cfg.max_history_steps)
            self.chk_auto_import_srt.setChecked(getattr(cfg, "auto_import_srt_with_media", True))
            placement = getattr(cfg, "srt_drop_placement", "ask")
            idx_p = self.cmb_srt_drop_placement.findData(placement)
            self.cmb_srt_drop_placement.setCurrentIndex(idx_p if idx_p >= 0 else 0)
            self._refresh_rollback_button()
        elif idx == SHORTCUTS_PAGE_INDEX:
            sc_data = cfg.shortcuts or DEFAULT_SHORTCUTS
            for key_name, edit in self._shortcut_edits.items():
                raw_seq = sc_data.get(key_name, DEFAULT_SHORTCUTS.get(key_name, ""))
                edit.setKeySequence(QKeySequence(raw_seq))
            if hasattr(self, "txt_shortcut_filter"):
                self._filter_shortcuts(self.txt_shortcut_filter.text(), self.txt_shortcut_filter.captured_codes)

    def _load_values_to_ui(self):
        for idx in range(len(SETTINGS_PAGES)):
            if self._page_built[idx]:
                self._load_page_values(idx)

    def _refresh_nav_icons(self):
        for idx, (icon_name, _label) in enumerate(SETTINGS_PAGES):
            item = self.nav.item(idx)
            if item is not None:
                item.setIcon(get_icon(icon_name, "text_secondary", 16))

    def _on_theme_changed(self, _mode: str):
        self._refresh_nav_icons()

    def _disconnect_theme_signal(self):
        try:
            theme.theme_changed.disconnect(self._on_theme_changed)
        except (RuntimeError, TypeError):
            pass

    def _cancel_llm_probe(self) -> None:
        self._llm_probe_seq = getattr(self, "_llm_probe_seq", 0) + 1
        if hasattr(self, "btn_llm_api_test"):
            self.btn_llm_api_test.setEnabled(True)
            self.btn_llm_api_test.setText("Kiểm tra kết nối")

    def closeEvent(self, event):
        self._cancel_llm_probe()
        for btn_name in ("btn_ai_vad_download", "btn_ai_aligner_download", "btn_tr_download"):
            btn = getattr(self, btn_name, None)
            if btn is not None:
                btn.cancel()
        if getattr(self, "_ai_panel", None) is not None and hasattr(self._ai_panel, "cancel_background_tasks"):
            self._ai_panel.cancel_background_tasks()
        super().closeEvent(event)

    def reject(self):
        self._cancel_llm_probe()
        for btn_name in ("btn_ai_vad_download", "btn_ai_aligner_download", "btn_tr_download"):
            btn = getattr(self, btn_name, None)
            if btn is not None:
                btn.cancel()
        if getattr(self, "_ai_panel", None) is not None:
            if hasattr(self._ai_panel, "cancel_background_tasks"):
                self._ai_panel.cancel_background_tasks()
            # Hủy (kể cả nút X) thì khôi phục lại cả API form đã lưu trên đĩa lẫn cấu hình lúc mở
            if hasattr(self._ai_panel, "_load_stt_api_values"):
                self._ai_panel._load_stt_api_values()
            if self._ai_snapshot is not None and self._ai_panel.get_config() != self._ai_snapshot:
                self._ai_panel._apply_config_to_ui(self._ai_snapshot)
            if self._page_built[AI_PAGE_INDEX]:
                self._load_ai_vad_values()
        super().reject()

    def _action_download_mms_model(self):
        from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal
        from src.core.types import RuntimePaths
        from src.engines.ctc_aligner import CTCForcedAligner

        if not hasattr(self, "btn_dl_mms") or not self.btn_dl_mms.isEnabled():
            return
        self.btn_dl_mms.setEnabled(False)
        self.btn_dl_mms.setText("Đang kết nối...")

        class _DlSignals(QObject):
            progress = Signal(str)
            done = Signal(bool, str)

        class _DlTask(QRunnable):
            def __init__(self, sigs):
                super().__init__()
                self.sigs = sigs

            def run(self):
                try:
                    CTCForcedAligner.ensure_downloaded(
                        RuntimePaths.detect().model_dir,
                        on_progress=lambda msg: self.sigs.progress.emit(msg),
                    )
                    self.sigs.done.emit(True, "")
                except Exception as ex:
                    self.sigs.done.emit(False, str(ex))

        sigs = _DlSignals(self)
        self._mms_dl_signals = sigs

        def _on_prog(msg: str):
            if hasattr(self, "btn_dl_mms"):
                short = msg.replace("Đang tải gói dữ liệu căn mốc từ ", "").strip("().")
                self.btn_dl_mms.setText(short[:24] or "Đang tải...")

        def _on_done(ok: bool, err: str):
            self._mms_dl_signals = None
            if ok:
                if hasattr(self, "btn_dl_mms"):
                    self.btn_dl_mms.setVisible(False)
                if getattr(self, "_lbl_rc_mms_desc", None) is not None:
                    self._lbl_rc_mms_desc.setText(
                        "Tách biệt nhận dạng chữ và căn mốc âm học từng từ (~15–25ms) 1 lần, tự lưu đệm cho mọi thao tác."
                    )
                event_bus.notify.emit("success", "Đã tải xong gói dữ liệu căn mốc từng từ.", 3000)
            else:
                if hasattr(self, "btn_dl_mms"):
                    self.btn_dl_mms.setEnabled(True)
                    self.btn_dl_mms.setText("Thử tải lại")
                event_bus.notify.emit("warning", f"Tải gói dữ liệu căn mốc thất bại: {err}", 4000)

        sigs.progress.connect(_on_prog)
        sigs.done.connect(_on_done)
        QThreadPool.globalInstance().start(_DlTask(sigs))

    def _refresh_rollback_button(self):
        if not hasattr(self, "btn_rollback_update"):
            return
        from src.core.utils import AppEnvironment
        from src.services.updater_service import get_rollback_backup_version
        bak_ver = get_rollback_backup_version(AppEnvironment.get_base_dir())
        if bak_ver:
            self.btn_rollback_update.setEnabled(True)
            self.btn_rollback_update.setText(f"Khôi phục v{bak_ver}")
        else:
            self.btn_rollback_update.setEnabled(False)
            self.btn_rollback_update.setText("Chưa có bản sao lưu")

    def _action_check_update(self):
        UpdateController().check_updates(
            self,
            silent=False,
            trigger_button=self.btn_check_update,
        )

    def _action_rollback_update(self):
        UpdateController().trigger_rollback(self)

    def _action_reset_defaults(self):
        from src.ui.components.themed_confirm_dialog import ThemedConfirmDialog
        if ThemedConfirmDialog.ask_confirm(
            self, title="Khôi phục mặc định", message="Khôi phục toàn bộ thông số và phím tắt về mặc định ban đầu?",
            icon_name="rotate_ccw", tone="warning", primary_text="Khôi phục", cancel_text="Hủy",
        ):
            self.manager.reset_to_defaults()
            self._load_values_to_ui()

    def _action_save(self):
        cfg = self.manager.settings
        if self._page_built[SHORTCUTS_PAGE_INDEX]:
            updated_sc = {}
            seen: dict[str, str] = {}
            for key_name, edit in self._shortcut_edits.items():
                raw = edit.keySequence().toString().strip()
                seq_str = QKeySequence(raw).toString() if raw else QKeySequence(DEFAULT_SHORTCUTS.get(key_name, "")).toString()
                if not seq_str:
                    seq_str = DEFAULT_SHORTCUTS.get(key_name, "")
                label = SHORTCUT_LABELS.get(key_name, key_name)
                if seq_str and seq_str in seen:
                    from src.ui.components.themed_confirm_dialog import ThemedConfirmDialog
                    prev_label = seen[seq_str]
                    ThemedConfirmDialog.ask_warning(
                        self,
                        title="Trùng phím tắt",
                        message=f"Tổ hợp phím '{seq_str}' đang bị gán trùng. Vui lòng đổi một trong hai trước khi lưu.",
                        detail=f"• {prev_label}\n• {label}",
                    )
                    return
                if seq_str:
                    seen[seq_str] = label
                updated_sc[key_name] = seq_str
            cfg.shortcuts = updated_sc

        if self._page_built[0]:
            cfg.show_clip_names_on_waveform = self.chk_show_clip_names.isChecked()
            cfg.show_info_toasts = self.chk_show_info_toasts.isChecked()
            cfg.preview_caption_style = self._collect_pv_caption_style()
        if self._page_built[AI_PAGE_INDEX]:
            vad_payload = self.manager._coerce("stt_vad_config", self._collect_ai_vad_payload())
            cfg.stt_vad_config = vad_payload
            if getattr(self, "_ai_panel", None) is not None and hasattr(self._ai_panel, "set_vad_state"):
                self._ai_panel.set_vad_state(vad_payload)
            if hasattr(self, "chk_ai_mms_enabled"):
                use_mms = self.chk_ai_mms_enabled.isChecked()
                prev_rc = dict(getattr(cfg, "rechunk_config", None) or {})
                prev_rc["use_mms_align"] = use_mms
                cfg.rechunk_config = prev_rc
                if hasattr(self, "chk_rc_mms"):
                    self.chk_rc_mms.setChecked(use_mms)
            cfg.translate_language = self.cmb_tr_language.currentData()
            eng_data = str(self.cmb_tr_engine.currentData() or "builtin")
            if eng_data == "builtin":
                cfg.translate_engine = "builtin"
                cfg.translate_builtin_model = "gemma-4-e2b"
            elif eng_data.startswith("builtin:"):
                cfg.translate_engine = "builtin"
                cfg.translate_builtin_model = resolve_model_id(eng_data.split(":", 1)[1])
            else:
                cfg.translate_engine = "provider"
            cfg.translate_output = self.cmb_tr_output.currentData()
            cfg.translate_mode = str(self.cmb_tr_mode.currentData() or "smart_balanced")
            cfg.custom_translation_styles = self.manager._coerce(
                "custom_translation_styles", self._custom_translation_styles
            )
            cfg.translate_style = str(self.cmb_tr_style.currentData() or "natural")
            cfg.enable_spellcheck = self.chk_spellcheck.isChecked()
            cfg.auto_spellcheck_after_generate = self.chk_auto_spellcheck.isChecked()
            cfg.keep_local_llm_warm = self.chk_llm_prewarm.isChecked()
            prev_lcfg = dict(getattr(cfg, "local_llm_config", {}) or {})
            new_lcfg = self.manager._coerce("local_llm_config", {
                "gpu_mode": self.cmb_llm_gpu_mode.currentData(),
                "context_tokens": self.cmb_llm_ctx.currentData(),
                "max_reply_tokens": self.cmb_llm_max_reply.currentData(),
                "cache_type_k": self.cmb_llm_ctk.currentData(),
                "cache_type_v": self.cmb_llm_ctv.currentData(),
                "flash_attn": self.cmb_llm_fa.currentData(),
                "threads": self.spin_llm_threads.value(),
                "threads_batch": self.spin_llm_threads_batch.value(),
                "batch_size": self.cmb_llm_batch.currentData(),
                "ubatch_size": self.cmb_llm_ubatch.currentData(),
            })
            cfg.local_llm_config = new_lcfg
            if new_lcfg != prev_lcfg:
                local_llm.stop()
            local_llm.set_idle_keep_alive(cfg.keep_local_llm_warm)
            if cfg.keep_local_llm_warm and cfg.translate_engine != "provider":
                local_llm.prewarm_async(cfg.translate_builtin_model)
            if hasattr(self, "cmb_tts_voice"):
                cfg.tts_config = self.manager._coerce("tts_config", {
                    "engine": str(self.cmb_tts_engine.currentData() or "piper"),
                    "voice_id": str(self.cmb_tts_voice.currentData() or DEFAULT_TTS_CONFIG["voice_id"]),
                    "linked_dirs": list(getattr(self, "_tts_linked_dirs", [])),
                })
        if self._page_built[RECHUNK_PAGE_INDEX]:
            mode_map = {0: "smart", 1: "text", 2: "llm"}
            rc_mode = mode_map.get(self.rc_mode_group.checkedId(), "smart")
            prev_rc = cfg.rechunk_config if isinstance(cfg.rechunk_config, dict) else {}
            rc_payload = {
                "mode": rc_mode,
                "merge_runs": self.rc_way_group.checkedId() == 1,
                "dwell_ms": int(self.spin_rc_dwell.value()),
                "drop_ratio": self.spin_rc_drop.value() / 100.0,
                "short_merge_gap_ms": int(self.spin_rc_short_merge.value()),
                "hard_gap_ms": int(self.spin_rc_hard_gap.value()),
                "mms_tail_follow": self.chk_rc_mms_tail.isChecked(),
                "hybrid_max_words": int(self.spin_rc_cap.value()),
                "hybrid_use_llm": self.chk_rc_hybrid_llm.isChecked(),
                # Nếu thiếu file model nên công tắc bị khóa, giữ nguyên tùy chọn đã lưu thay vì ghi đè False
                "use_vad_pacing": (
                    self.chk_rc_vad.isChecked()
                    if self.chk_rc_vad.isEnabled()
                    else bool(prev_rc.get("use_vad_pacing", True))
                ),
                "use_mms_align": (
                    self.chk_rc_mms.isChecked()
                    if self.chk_rc_mms.isEnabled()
                    else bool(prev_rc.get("use_mms_align", True))
                ),
                "protect_connectors": self.chk_rc_protect.isChecked(),
                "max_words": int(self.spin_rc_text_words.value()),
                "max_chars_per_line": int(self.spin_rc_text_cpl.value()),
                "max_lines": int(self.spin_rc_text_lines.value()),
                "use_punctuation": self.chk_rc_text_punct.isChecked(),
                "llm_max_words": int(self.spin_rc_llm_words.value()),
                "llm_max_chars_per_line": int(self.spin_rc_llm_cpl.value()),
                "llm_max_lines": int(self.spin_rc_llm_lines.value()),
                "offset_start_ms": int(self.spin_rc_off_start.value()),
                "offset_end_ms": int(self.spin_rc_off_end.value()),
                "scene_cut_aware": self.chk_rc_scene_cut.isChecked(),
                "auto_snap": self.chk_rc_auto_snap.isChecked(),
            }
            cfg.rechunk_config = self.manager._coerce("rechunk_config", rc_payload)
            cfg.auto_rechunk_after_generate = self.chk_rc_auto_after_gen.isChecked()
            cfg.snap_mode = str(self.cmb_rc_snap_mode.currentData() or "out")
            cfg.snap_gap_ms = int(self.spin_rc_snap_gap.value())
        if self._page_built[BLOCK_EDIT_PAGE_INDEX]:
            be_payload = {
                "split_align_target": str(self.cmb_be_split_align.currentData() or "both"),
                "split_offset_start_ms": int(self.spin_be_split_off_start.value()),
                "split_offset_end_ms": int(self.spin_be_split_off_end.value()),
                "split_keep_gap_snap": self.chk_be_split_snap.isChecked(),
                "split_capitalize_second": self.chk_be_split_cap.isChecked(),
                "merge_timing_mode": str(self.cmb_be_merge_timing.currentData() or "keep_outer"),
                "merge_offset_start_ms": int(self.spin_be_merge_off_start.value()),
                "merge_offset_end_ms": int(self.spin_be_merge_off_end.value()),
                "merge_lowercase_joined": self.chk_be_merge_lower.isChecked(),
                "edit_auto_trim_edges": self.chk_be_edit_trim.isChecked(),
            }
            cfg.block_edit_config = self.manager._coerce("block_edit_config", be_payload)
        if self._page_built[SYSTEM_PAGE_INDEX]:
            cfg.auto_cleanup_temp_files = self.chk_auto_cleanup.isChecked()
            cfg.auto_check_updates = self.chk_auto_update.isChecked()
            cfg.max_history_steps = self.spin_max_history.value()
            cfg.auto_import_srt_with_media = self.chk_auto_import_srt.isChecked()
            cfg.srt_drop_placement = str(self.cmb_srt_drop_placement.currentData() or "ask")

        if self._page_built[AI_PAGE_INDEX]:
            if getattr(self, "_ai_panel", None) is not None and not self._ai_panel.save_stt_api_config():
                event_bus.notify.emit(
                    "warning",
                    "Vui lòng nhập đầy đủ Endpoint URL, Model và API key STT trước khi lưu.",
                    4000,
                )
                self._switch_ai_type(0)
                return
            if not self._save_llm_config():
                self._switch_ai_type(3)
                return

        if self.manager.save():
            # Toast thay hộp thoại "Đã lưu" phải bấm OK: lưu là thao tác thường, không cần chặn người dùng
            event_bus.notify.emit("success", "Đã lưu cài đặt.", 2500)
            self.accept()
        else:
            from src.ui.components.themed_confirm_dialog import ThemedConfirmDialog
            ThemedConfirmDialog.ask_error(self, title="Lỗi lưu cấu hình", message="Không thể lưu file cấu hình hệ thống!")
