# -*- coding: utf-8 -*-
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QWidget,
    QSpinBox, QLineEdit, QFileDialog, QMessageBox, QFrame, QComboBox,
    QKeySequenceEdit, QListWidget, QListWidgetItem, QStackedWidget, QScrollArea,
)
from PySide6.QtCore import Qt, QSize
from PySide6.QtGui import QKeySequence
from src.ui import design_tokens as T
from src.ui.icons import get_icon
from src.ui.shortcut_engine import PowerToysKeySequenceEdit
from src.ui.theme_manager import theme
from src.ui.components.apple_switch import AppleSwitch
from src.ui.components.segmented_control import SegmentedControl
from src.ui.components.update_controller import UpdateController
from src.core.event_bus import event_bus
from src.core.system_settings import SystemSettingsManager, DEFAULT_SHORTCUTS
from src.core.version import APP_VERSION
from src.services.premiere_installer import PremiereExtensionInstaller

# Thứ tự khớp với THEME_OPTIONS (id nút trong theme_group)
THEME_MODES = ("light", "dark", "system")
THEME_OPTIONS = (("Sáng", "sun"), ("Tối", "moon"), ("Theo hệ thống", "monitor"))

# Kích thước chuẩn chung cho các ô nhập / combobox / nút ở cột phải để thẳng trục dọc
CONTROL_W = 200
CONTROL_H = 32

# (icon, tên trang) - thứ tự = chỉ số trang trong pages
SETTINGS_PAGES = (
    ("sun", "Giao diện"),
    ("sparkles", "Cấu hình AI"),
    ("link", "Premiere"),
    ("settings", "Hệ thống"),
    ("zap", "Phím tắt"),
)
AI_PAGE_INDEX = 1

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


class SystemSettingsDialog(QDialog):
    """
    Cài đặt hệ thống theo mẫu Settings của pyqt6-ui-designer: điều hướng dọc bên trái, mỗi trang là các khối
    nhóm, mỗi dòng "tên + mô tả | điều khiển". Thay cho 3 tab cũ nhồi nhãn dài kiểu form (nhãn và ô lệch cột).
    """
    def __init__(self, parent=None, ai_panel: QWidget | None = None, start_page: int = 0):
        super().__init__(parent)
        # Panel Cấu hình AI thuộc cửa sổ chính (trích xuất đọc cấu hình từ đó): chỉ mượn để hiển thị.
        # Chụp cấu hình lúc mở để Hủy trả lại đúng như cũ, giống các mục khác của hộp thoại
        self._ai_panel = ai_panel
        self._ai_snapshot = ai_panel.get_config() if ai_panel is not None else None
        self._start_page = start_page
        self.setObjectName("settingsDialog")
        self.setWindowTitle("Cài đặt")
        self.resize(760, 560)
        self.setMinimumSize(680, 480)
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowContextHelpButtonHint)
        self.manager = SystemSettingsManager()
        self._shortcut_edits: dict[str, QKeySequenceEdit] = {}
        self._shortcut_group_widgets: list[tuple[QLabel | None, QFrame, list[tuple[QWidget, str, str, QKeySequenceEdit]]]] = []
        self._page_builders = (
            self._page_appearance,
            self._page_ai,
            self._page_premiere,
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
        widget = self._page_builders[idx]()
        old = self.pages.widget(idx)
        self.pages.insertWidget(idx, widget)
        if old is not None:
            self.pages.removeWidget(old)
            old.deleteLater()
        self._page_built[idx] = True
        self._load_page_values(idx)

    def _on_nav_changed(self, idx: int) -> None:
        if not (0 <= idx < len(SETTINGS_PAGES)):
            return
        self._ensure_page_built(idx)
        self.pages.setCurrentIndex(idx)

    def prepare_open(self, start_page: int = 0):
        """Chuẩn bị mở lại dialog đã tạo sẵn (tránh dựng lại toàn bộ trang không dùng)."""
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
        """Khối nhóm: tên nhóm nhỏ phía trên, các dòng nằm trong 1 khối nền bo góc kèm vạch phân tách mảnh."""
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
        # Nút phân đoạn thay combobox: thấy ngay cả 3 lựa chọn, bấm là đổi giao diện tức thì để xem trước
        theme_row = SegmentedControl([label for label, _icon in THEME_OPTIONS])
        self.theme_group = theme_row.group
        self._refresh_theme_icons()
        self.theme_group.idClicked.connect(self._preview_theme)
        self.chk_show_clip_names = AppleSwitch()
        self.chk_show_info_toasts = AppleSwitch()
        self._add_group(lay, "", [
            self._row("Chủ đề màu", "Xem trước tức thì; Hủy để giữ chủ đề cũ.", theme_row),
            self._row("Tên clip trên sóng âm", "Hiển thị nhãn tên clip trực tiếp trên timeline.", self.chk_show_clip_names),
            self._row(
                "Thông báo góc màn hình",
                "Hiện thêm thông báo thành công/thông tin (cảnh báo và lỗi luôn bật).",
                self.chk_show_info_toasts,
            ),
        ])

        lay.addStretch(1)
        return page

    def _page_ai(self) -> QWidget:
        """Trang Cấu hình AI: thư mục model + panel cấu hình model (preset, ngôn ngữ, phần cứng, VAD, giải mã)."""
        page = QWidget()
        page.setObjectName("settingsPageBody")
        page.setAttribute(Qt.WA_StyledBackground, True)
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        top = QWidget(page)
        top_lay = QVBoxLayout(top)
        top_lay.setContentsMargins(28, 22, 28, 0)
        top_lay.setSpacing(T.SPACING_SM)
        lbl_title = QLabel("Cấu hình AI", top)
        lbl_title.setObjectName("settingsPageTitle")
        top_lay.addWidget(lbl_title)
        lbl_sub = QLabel("Mô hình Whisper, ngôn ngữ, phần cứng và bộ lọc giọng nói.", top)
        lbl_sub.setObjectName("settingsHint")
        lbl_sub.setWordWrap(True)
        top_lay.addWidget(lbl_sub)
        top_lay.addSpacing(T.SPACING_SM)

        model_box = QWidget()
        model_box.setFixedSize(260, 32)
        model_lay = QHBoxLayout(model_box)
        model_lay.setContentsMargins(0, 0, 0, 0)
        model_lay.setSpacing(6)
        self.txt_model_dir = QLineEdit(model_box)
        self.txt_model_dir.setPlaceholderText("models/ trong thư mục ứng dụng")
        self.txt_model_dir.setFixedSize(192, 32)
        btn_browse = QPushButton("Chọn...", model_box)
        btn_browse.setFixedSize(62, 32)
        btn_browse.setCursor(Qt.PointingHandCursor)
        btn_browse.clicked.connect(self._action_browse_model_dir)
        model_lay.addWidget(self.txt_model_dir)
        model_lay.addWidget(btn_browse)
        self._add_group(top_lay, "", [self._row("Thư mục model", RESTART_HINT, model_box)])
        outer.addWidget(top)

        if self._ai_panel is not None:
            # Section của panel đã có lề ngang 10px (QSS #datagridSection): bù để thẳng mép 28px với khối phía trên
            holder = QWidget(page)
            holder_lay = QVBoxLayout(holder)
            holder_lay.setContentsMargins(18, 0, 18, 0)
            holder_lay.setSpacing(0)
            self._ai_panel.setParent(holder)
            holder_lay.addWidget(self._ai_panel)
            self._ai_panel.show()
            outer.addWidget(holder, 1)
        else:
            outer.addStretch(1)
        return page

    def _page_premiere(self) -> QWidget:
        page, lay = self._make_page("Premiere", "Kết nối với extension trong Adobe Premiere Pro qua máy chủ nội bộ.")
        self.chk_api_server = AppleSwitch()
        self.spin_api_port = QSpinBox()
        self.spin_api_port.setRange(1024, 65535)
        self.spin_api_port.setFixedSize(CONTROL_W, CONTROL_H)
        btn_sync_cep = QPushButton("Cài đặt / Đồng bộ...")
        btn_sync_cep.setFixedSize(CONTROL_W, CONTROL_H)
        btn_sync_cep.clicked.connect(self._action_install_extension)
        self._add_group(lay, "", [
            self._row("Cầu nối Premiere", f"Bật máy chủ HTTP nội bộ cho extension. {RESTART_HINT}", self.chk_api_server),
            self._row("Cổng kết nối", RESTART_HINT, self.spin_api_port),
            self._row("Extension CEP", "Cài hoặc đồng bộ extension vào Premiere Pro.", btn_sync_cep),
        ])
        lay.addStretch(1)
        return page

    def _page_system(self) -> QWidget:
        page, lay = self._make_page("Hệ thống")
        self.chk_auto_import_srt = AppleSwitch()
        self.chk_auto_rechunk = AppleSwitch()
        self.cmb_snap_mode = QComboBox()
        self.cmb_snap_mode.setFixedSize(CONTROL_W, CONTROL_H)
        self.cmb_snap_mode.addItem("Kéo đuôi khối trước", "out")
        self.cmb_snap_mode.addItem("Kéo đầu khối sau", "in")
        self.cmb_snap_mode.addItem("Chia đôi khoảng hở", "center")
        self.spin_snap_gap = QSpinBox()
        self.spin_snap_gap.setRange(50, 5000)
        self.spin_snap_gap.setSingleStep(50)
        self.spin_snap_gap.setSuffix(" ms")
        self.spin_snap_gap.setFixedSize(CONTROL_W, CONTROL_H)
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
                "Tự tách nhịp sau trích xuất",
                "Áp dụng preset Nhịp thở sau khi tạo phụ đề.",
                self.chk_auto_rechunk,
            ),
            self._row(
                "Vị trí thả SRT lên Timeline",
                "Mốc đặt khi kéo thả phụ đề vào Timeline.",
                self.cmb_srt_drop_placement,
            ),
            self._row(
                "Kiểu nối khối (Snap)",
                "Mép được kéo khi nối hai khối liền kề.",
                self.cmb_snap_mode,
            ),
            self._row(
                "Ngưỡng nối khối",
                "Bỏ qua khoảng lặng dài hơn ngưỡng này.",
                self.spin_snap_gap,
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
        self._add_group(lay, "Ứng dụng", [
            self._row("Tự dọn tệp tạm", "Xóa tệp WAV tạm khi đóng ứng dụng.", self.chk_auto_cleanup),
            self._row("Lịch sử hoàn tác", "Số bước Ctrl+Z tối đa.", self.spin_max_history),
            self._row(
                "Tự động cập nhật",
                "Tự kiểm tra và thông báo bản mới khi mở ứng dụng.",
                self.chk_auto_update,
            ),
            self._row(
                "Cập nhật phần mềm",
                f"Phiên bản hiện tại: v{APP_VERSION}",
                self.btn_check_update,
            ),
        ])
        lay.addStretch(1)
        return page

    def _page_shortcuts(self) -> QWidget:
        page, lay = self._make_page("Phím tắt", "Bấm vào ô rồi nhấn tổ hợp phím mới. Để trống thì dùng phím mặc định.")
        self.txt_shortcut_filter = QLineEdit()
        self.txt_shortcut_filter.setPlaceholderText("Tìm phím tắt theo tên hoặc tổ hợp phím...")
        self.txt_shortcut_filter.setClearButtonEnabled(True)
        self.txt_shortcut_filter.textChanged.connect(self._filter_shortcuts)
        lay.addWidget(self.txt_shortcut_filter)
        lay.addSpacing(T.SPACING_XS)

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

    def _filter_shortcuts(self, query: str):
        q = query.strip().lower()
        for lbl, card, entries in self._shortcut_group_widgets:
            any_visible = False
            for row, _key_name, display_text, kse in entries:
                seq_str = kse.keySequence().toString().lower()
                matched = (not q) or (q in display_text.lower()) or (q in seq_str)
                row.setVisible(matched)
                if matched:
                    any_visible = True
            if lbl is not None:
                lbl.setVisible(any_visible)
            card.setVisible(any_visible)

    # ------------------------------------------------------------------ Dữ liệu
    def _load_page_values(self, idx: int):
        if not self._page_built[idx]:
            return
        cfg = self.manager.settings
        if idx == 0:
            self.theme_group.button(THEME_MODES.index(cfg.theme_mode) if cfg.theme_mode in THEME_MODES else 0).setChecked(True)
            self.chk_show_clip_names.setChecked(getattr(cfg, "show_clip_names_on_waveform", True))
            self.chk_show_info_toasts.setChecked(getattr(cfg, "show_info_toasts", False))
        elif idx == 1:
            self.txt_model_dir.setText(cfg.custom_models_dir)
        elif idx == 2:
            self.chk_api_server.setChecked(cfg.enable_api_server)
            self.spin_api_port.setValue(cfg.api_server_port)
        elif idx == 3:
            self.chk_auto_cleanup.setChecked(cfg.auto_cleanup_temp_files)
            self.chk_auto_update.setChecked(getattr(cfg, "auto_check_updates", True))
            self.spin_max_history.setValue(cfg.max_history_steps)
            self.chk_auto_import_srt.setChecked(getattr(cfg, "auto_import_srt_with_media", True))
            self.chk_auto_rechunk.setChecked(getattr(cfg, "auto_rechunk_after_generate", True))
            self.spin_snap_gap.setValue(int(getattr(cfg, "snap_gap_ms", 800)))
            snap_mode = getattr(cfg, "snap_mode", "out")
            idx_snap = self.cmb_snap_mode.findData(snap_mode)
            self.cmb_snap_mode.setCurrentIndex(idx_snap if idx_snap >= 0 else 0)
            placement = getattr(cfg, "srt_drop_placement", "ask")
            idx_p = self.cmb_srt_drop_placement.findData(placement)
            self.cmb_srt_drop_placement.setCurrentIndex(idx_p if idx_p >= 0 else 0)
        elif idx == 4:
            sc_data = cfg.shortcuts or DEFAULT_SHORTCUTS
            for key_name, edit in self._shortcut_edits.items():
                raw_seq = sc_data.get(key_name, DEFAULT_SHORTCUTS.get(key_name, ""))
                edit.setKeySequence(QKeySequence(raw_seq))
            if hasattr(self, "txt_shortcut_filter"):
                self._filter_shortcuts(self.txt_shortcut_filter.text())

    def _load_values_to_ui(self):
        for idx in range(len(SETTINGS_PAGES)):
            if self._page_built[idx]:
                self._load_page_values(idx)

    def _refresh_nav_icons(self):
        for idx, (icon_name, _label) in enumerate(SETTINGS_PAGES):
            item = self.nav.item(idx)
            if item is not None:
                item.setIcon(get_icon(icon_name, "text_secondary", 16))

    def _refresh_theme_icons(self):
        # Icon SVG được tô màu lúc tạo: đổi theme phải tô lại theo palette mới
        if not self._page_built[0]:
            return
        for idx, (_label, icon_name) in enumerate(THEME_OPTIONS):
            self.theme_group.button(idx).setIcon(get_icon(icon_name, "text_secondary", 14))

    def _on_theme_changed(self, _mode: str):
        self._refresh_theme_icons()
        self._refresh_nav_icons()

    def _disconnect_theme_signal(self):
        try:
            theme.theme_changed.disconnect(self._on_theme_changed)
        except (RuntimeError, TypeError):
            pass

    def _preview_theme(self, idx: int):
        theme.set_mode(THEME_MODES[idx])
        self._refresh_theme_icons()
        self._refresh_nav_icons()

    def reject(self):
        # Hủy (kể cả nút X) thì trả lại theme đã lưu và cấu hình AI lúc mở hộp thoại, bỏ bản xem trước
        theme.set_mode(self.manager.settings.theme_mode)
        if self._ai_panel is not None and self._ai_snapshot is not None:
            if self._ai_panel.get_config() != self._ai_snapshot:
                self._ai_panel._apply_config_to_ui(self._ai_snapshot)
        super().reject()

    def _action_browse_model_dir(self):
        folder = QFileDialog.getExistingDirectory(self, "Chọn thư mục chứa Model AI", self.txt_model_dir.text())
        if folder:
            self.txt_model_dir.setText(folder)

    def _action_install_extension(self):
        ok, msg, path = PremiereExtensionInstaller.install(mode="symlink")
        if ok:
            QMessageBox.information(self, "Thành công", f"Đã đồng bộ Extension tới Premiere Pro:\n{path}")
        else:
            QMessageBox.warning(self, "Thất bại", f"Không thể cài đặt Extension:\n{msg}")

    def _action_check_update(self):
        UpdateController().check_updates(
            self,
            silent=False,
            trigger_button=self.btn_check_update,
        )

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
        if self._page_built[4]:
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
            cfg.theme_mode = THEME_MODES[self.theme_group.checkedId()]
            cfg.show_clip_names_on_waveform = self.chk_show_clip_names.isChecked()
            cfg.show_info_toasts = self.chk_show_info_toasts.isChecked()
        if self._page_built[1]:
            cfg.custom_models_dir = self.txt_model_dir.text().strip()
        if self._page_built[2]:
            cfg.enable_api_server = self.chk_api_server.isChecked()
            cfg.api_server_port = self.spin_api_port.value()
        if self._page_built[3]:
            cfg.auto_cleanup_temp_files = self.chk_auto_cleanup.isChecked()
            cfg.auto_check_updates = self.chk_auto_update.isChecked()
            cfg.max_history_steps = self.spin_max_history.value()
            cfg.auto_import_srt_with_media = self.chk_auto_import_srt.isChecked()
            cfg.auto_rechunk_after_generate = self.chk_auto_rechunk.isChecked()
            cfg.snap_gap_ms = int(self.spin_snap_gap.value())
            cfg.snap_mode = str(self.cmb_snap_mode.currentData() or "out")
            cfg.srt_drop_placement = str(self.cmb_srt_drop_placement.currentData() or "ask")

        if self.manager.save():
            # Toast thay hộp thoại "Đã lưu" phải bấm OK: lưu là thao tác thường, không cần chặn người dùng
            event_bus.notify.emit("success", "Đã lưu cài đặt.", 2500)
            self.accept()
        else:
            from src.ui.components.themed_confirm_dialog import ThemedConfirmDialog
            ThemedConfirmDialog.ask_error(self, title="Lỗi lưu cấu hình", message="Không thể lưu file cấu hình hệ thống!")
