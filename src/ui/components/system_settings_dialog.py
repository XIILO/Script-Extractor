# -*- coding: utf-8 -*-
from PySide6.QtWidgets import (
    QApplication, QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QWidget,
    QSpinBox, QLineEdit, QFileDialog, QMessageBox, QFrame, QComboBox,
    QKeySequenceEdit, QListWidget, QListWidgetItem, QStackedWidget, QScrollArea,
    QProgressDialog,
)
from PySide6.QtCore import Qt, QSize, QThread, Signal
from PySide6.QtGui import QKeySequence
from src.ui import design_tokens as T
from src.ui.icons import get_icon
from src.ui.shortcut_engine import PowerToysKeySequenceEdit
from src.ui.theme_manager import theme
from src.ui.components.apple_switch import AppleSwitch
from src.ui.components.segmented_control import SegmentedControl
from src.core.event_bus import event_bus
from src.core.system_settings import SystemSettingsManager, DEFAULT_SHORTCUTS
from src.core.utils import AppEnvironment
from src.core.version import APP_VERSION, RUNTIME_ABI
from src.services.premiere_installer import PremiereExtensionInstaller
from src.services.updater_service import (
    UpdateInfo,
    check_for_update,
    has_rollback_backup,
    is_portable_frozen,
    launch_swap_and_restart,
    rollback_update,
    stage_patch_from_url,
    stage_patch_from_zip,
)


class _UpdateCheckWorker(QThread):
    finished_ok = Signal(object)
    finished_err = Signal(str)

    def __init__(self, manifest_source: str, parent=None):
        super().__init__(parent)
        self._manifest_source = manifest_source

    def run(self):
        try:
            info = check_for_update(self._manifest_source)
            self.finished_ok.emit(info)
        except Exception as ex:
            self.finished_err.emit(str(ex))


class _UpdateDownloadWorker(QThread):
    progress_changed = Signal(int, int)
    finished_ok = Signal(str, str)
    finished_err = Signal(str)

    def __init__(self, info: UpdateInfo, base_dir: str, parent=None):
        super().__init__(parent)
        self._info = info
        self._base_dir = base_dir

    def run(self):
        try:
            app_new_dir, staged_ver = stage_patch_from_url(
                self._info,
                self._base_dir,
                progress_cb=lambda done, total: self.progress_changed.emit(int(done), int(total)),
            )
            self.finished_ok.emit(app_new_dir, staged_ver)
        except Exception as ex:
            self.finished_err.emit(str(ex))

# Thứ tự khớp với THEME_OPTIONS (id nút trong theme_group)
THEME_MODES = ("light", "dark", "system")
THEME_OPTIONS = (("Sáng", "sun"), ("Tối", "moon"), ("Theo hệ thống", "monitor"))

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
        ("play_pause_k", "Phát / Tạm dừng (phím phụ K)"),
        ("step_backward", "Lùi lại 1 giây"),
        ("step_forward", "Tua tới 1 giây"),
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
        self._build_ui()
        self._load_values_to_ui()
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
        for builder in (self._page_appearance, self._page_ai, self._page_premiere,
                        self._page_system, self._page_shortcuts):
            self.pages.addWidget(builder())
        self.nav.currentRowChanged.connect(self.pages.setCurrentIndex)
        self.nav.setCurrentRow(self._start_page if 0 <= self._start_page < len(SETTINGS_PAGES) else 0)

        footer_frame = QFrame(right)
        footer_frame.setObjectName("settingsFooter")
        footer_frame.setAttribute(Qt.WA_StyledBackground, True)
        footer = QHBoxLayout(footer_frame)
        footer.setContentsMargins(T.SPACING_LG, T.SPACING_SM + 4, T.SPACING_LG, T.SPACING_MD)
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

    def prepare_open(self, start_page: int = 0):
        """Chuẩn bị mở lại dialog đã tạo sẵn (tránh dựng lại hàng trăm widget và reparent panel)."""
        self._ai_snapshot = self._ai_panel.get_config() if self._ai_panel is not None else None
        self._load_values_to_ui()
        if 0 <= start_page < len(SETTINGS_PAGES):
            self.nav.setCurrentRow(start_page)
        self.show()

    def _make_page(self, title: str, subtitle: str = "") -> tuple[QWidget, QVBoxLayout]:
        """Trang cuộn được: tiêu đề + mô tả, rồi các khối nhóm xếp dọc."""
        scroll = QScrollArea()
        scroll.setObjectName("settingsScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        body = QWidget()
        body.setObjectName("settingsPageBody")
        body.setAttribute(Qt.WA_StyledBackground, True)
        body_lay = QVBoxLayout(body)
        body_lay.setContentsMargins(T.SPACING_LG, T.SPACING_LG, T.SPACING_LG, T.SPACING_SM)
        body_lay.setSpacing(0)

        inner = QWidget(body)
        inner.setMaximumWidth(780)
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
        """Dòng cài đặt: tên (+ mô tả mờ) bên trái, điều khiển canh phải."""
        row = QWidget()
        lay = QHBoxLayout(row)
        lay.setContentsMargins(0, T.SPACING_SM, 0, T.SPACING_SM)
        lay.setSpacing(T.SPACING_MD)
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
            self._row("Chủ đề màu", "Xem trước ngay khi bấm; Hủy để quay lại chủ đề cũ.", theme_row),
            self._row("Tên clip trên sóng âm", "Hiện nhãn tên từng clip trên timeline.", self.chk_show_clip_names),
            self._row(
                "Thông báo góc màn hình",
                "Mặc định tắt: chỉ hiện cảnh báo và lỗi. Bật để hiện thêm thông báo thông tin và thành công ở góc màn hình.",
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
        top.setMaximumWidth(780)
        top_lay = QVBoxLayout(top)
        top_lay.setContentsMargins(T.SPACING_LG, T.SPACING_LG, T.SPACING_LG, 0)
        top_lay.setSpacing(T.SPACING_SM)
        lbl_title = QLabel("Cấu hình AI", top)
        lbl_title.setObjectName("settingsPageTitle")
        top_lay.addWidget(lbl_title)
        lbl_sub = QLabel("Cấu hình mô hình Whisper, ngôn ngữ, thiết bị và bộ lọc giọng nói cho các lần trích xuất.", top)
        lbl_sub.setObjectName("settingsHint")
        lbl_sub.setWordWrap(True)
        top_lay.addWidget(lbl_sub)
        top_lay.addSpacing(T.SPACING_SM)

        model_box = QWidget()
        model_lay = QHBoxLayout(model_box)
        model_lay.setContentsMargins(0, 0, 0, 0)
        model_lay.setSpacing(T.SPACING_SM)
        self.txt_model_dir = QLineEdit(model_box)
        self.txt_model_dir.setPlaceholderText("models/ trong thư mục ứng dụng")
        self.txt_model_dir.setFixedSize(220, 32)
        btn_browse = QPushButton("Chọn...", model_box)
        btn_browse.setFixedHeight(32)
        btn_browse.setCursor(Qt.PointingHandCursor)
        btn_browse.clicked.connect(self._action_browse_model_dir)
        model_lay.addWidget(self.txt_model_dir)
        model_lay.addWidget(btn_browse)
        self._add_group(top_lay, "", [self._row("Thư mục model", RESTART_HINT, model_box)])
        outer.addWidget(top)

        if self._ai_panel is not None:
            # Section của panel đã có lề ngang 10px (QSS #datagridSection): bù để thẳng mép với khối phía trên
            holder = QWidget(page)
            holder.setMaximumWidth(780)
            holder_lay = QVBoxLayout(holder)
            holder_lay.setContentsMargins(T.SPACING_LG - 10, 0, T.SPACING_LG - 10, 0)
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
        self.spin_api_port.setFixedWidth(120)
        btn_sync_cep = QPushButton("Cài đặt / Đồng bộ...")
        btn_sync_cep.clicked.connect(self._action_install_extension)
        self._add_group(lay, "", [
            self._row("Cầu nối Premiere", f"Bật máy chủ HTTP nội bộ cho extension. {RESTART_HINT}", self.chk_api_server),
            self._row("Cổng", RESTART_HINT, self.spin_api_port),
            self._row("Extension", "Cài hoặc cập nhật extension vào thư mục CEP của Premiere.", btn_sync_cep),
        ])
        lay.addStretch(1)
        return page

    def _page_system(self) -> QWidget:
        page, lay = self._make_page("Hệ thống")
        self.chk_auto_import_srt = AppleSwitch()
        self.chk_auto_rechunk = AppleSwitch()
        self.cmb_snap_mode = QComboBox()
        self.cmb_snap_mode.addItem("Kéo đuôi khối trước (Out point)", "out")
        self.cmb_snap_mode.addItem("Kéo đầu khối sau (In point)", "in")
        self.cmb_snap_mode.addItem("Chia đôi khoảng hở (Center)", "center")
        self.spin_snap_gap = QSpinBox()
        self.spin_snap_gap.setRange(50, 5000)
        self.spin_snap_gap.setSingleStep(50)
        self.spin_snap_gap.setSuffix(" ms")
        self.spin_snap_gap.setMinimumWidth(110)
        self.cmb_srt_drop_placement = QComboBox()
        self.cmb_srt_drop_placement.setMinimumWidth(250)
        self.cmb_srt_drop_placement.addItem("Hỏi khi kéo thả (Từ đầu / Từ Playhead)", "ask")
        self.cmb_srt_drop_placement.addItem("Luôn đặt từ đầu Timeline (00:00)", "from_start")
        self.cmb_srt_drop_placement.addItem("Luôn đặt từ vị trí Playhead", "from_playhead")
        self._add_group(lay, "Timeline & Phụ đề (SRT)", [
            self._row(
                "Tự động nạp kèm phụ đề (SRT/VTT) khi thêm media",
                "Tự nhận diện và gắn tệp phụ đề cùng tên khi đưa video/âm thanh vào Media Pool hoặc Timeline.",
                self.chk_auto_import_srt,
            ),
            self._row(
                "Tự động tái cấu trúc sau khi tạo phụ đề",
                "Chạy preset Nhịp thở ngay khi trích xuất xong (chỉ chẻ thêm, không phá ranh giới đã sửa tay).",
                self.chk_auto_rechunk,
            ),
            self._row(
                "Vị trí đặt phụ đề khi kéo thả SRT vào Timeline",
                "Chọn cách xác định mốc bắt đầu khi kéo tệp SRT từ Media Pool xuống Timeline (chuẩn Premiere Pro).",
                self.cmb_srt_drop_placement,
            ),
            self._row(
                "Kiểu snap phụ đề",
                "Khi nối hai khối liền nhau: kéo đuôi khối trước, kéo đầu khối sau, hay chia đôi khoảng hở để hai mép gặp nhau ở giữa.",
                self.cmb_snap_mode,
            ),
            self._row(
                "Ngưỡng snap phụ đề",
                "Chỉ nối khi khoảng hở nhỏ hơn giá trị này. Khoảng lặng dài hơn được giữ nguyên (ngắt cảnh tự nhiên).",
                self.spin_snap_gap,
            ),
        ])

        self.chk_auto_cleanup = AppleSwitch()
        self.spin_max_history = QSpinBox()
        self.spin_max_history.setRange(5, 100)
        self.spin_max_history.setFixedWidth(100)
        self._add_group(lay, "Hệ thống", [
            self._row("Tự dọn tệp tạm", "Xóa các tệp WAV giải mã tạm khi đóng ứng dụng.", self.chk_auto_cleanup),
            self._row("Số bước hoàn tác", "Số thao tác tối đa có thể Ctrl+Z.", self.spin_max_history),
        ])

        mode_label = "Bản Portable" if is_portable_frozen() else "Chế độ Source"
        self.lbl_app_version = QLabel(f"v{APP_VERSION}  (Runtime ABI {RUNTIME_ABI} • {mode_label})")
        self.lbl_app_version.setObjectName("field_hint")

        self.txt_update_manifest_url = QLineEdit()
        self.txt_update_manifest_url.setPlaceholderText("URL tới latest.json hoặc thư mục LAN/NAS (tùy chọn)")
        self.txt_update_manifest_url.setMinimumWidth(260)
        btn_browse_update_dir = QPushButton("...")
        btn_browse_update_dir.setFixedWidth(34)
        btn_browse_update_dir.setToolTip("Chọn thư mục cục bộ hoặc mạng LAN chứa latest.json")
        btn_browse_update_dir.clicked.connect(self._action_browse_update_source)
        update_src_widget = QWidget()
        update_src_lay = QHBoxLayout(update_src_widget)
        update_src_lay.setContentsMargins(0, 0, 0, 0)
        update_src_lay.setSpacing(6)
        update_src_lay.addWidget(self.txt_update_manifest_url, 1)
        update_src_lay.addWidget(btn_browse_update_dir)

        self.btn_check_update = QPushButton("Kiểm tra cập nhật")
        self.btn_check_update.clicked.connect(self._action_check_update)
        self.btn_install_patch_zip = QPushButton("Cài từ file patch (.zip)...")
        self.btn_install_patch_zip.clicked.connect(self._action_install_patch_zip)
        self.btn_rollback_update = QPushButton("Khôi phục bản trước")
        self.btn_rollback_update.clicked.connect(self._action_rollback_update)
        self.btn_rollback_update.setEnabled(has_rollback_backup(AppEnvironment.get_base_dir()))

        update_actions_widget = QWidget()
        update_actions_lay = QHBoxLayout(update_actions_widget)
        update_actions_lay.setContentsMargins(0, 0, 0, 0)
        update_actions_lay.setSpacing(8)
        update_actions_lay.addWidget(self.btn_check_update)
        update_actions_lay.addWidget(self.btn_install_patch_zip)
        update_actions_lay.addWidget(self.btn_rollback_update)

        self._add_group(lay, "Cập nhật phần mềm (Portable Hot-Update)", [
            self._row(
                "Phiên bản hiện tại",
                "Chỉ cập nhật phần mã nguồn nhẹ (~1–2 MB), giữ nguyên toàn bộ model AI và cấu hình.",
                self.lbl_app_version,
            ),
            self._row(
                "Nguồn cập nhật (Manifest)",
                "Nhập URL tới tệp latest.json hoặc chọn thư mục LAN/NAS dùng chung.",
                update_src_widget,
            ),
            self._row(
                "Thao tác cập nhật",
                "Hỗ trợ kiểm tra trực tuyến, cài offline từ tệp .zip và tự động khôi phục khi lỗi.",
                update_actions_widget,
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
                kse.setFixedWidth(172)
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
    def _load_values_to_ui(self):
        cfg = self.manager.settings
        self.theme_group.button(THEME_MODES.index(cfg.theme_mode) if cfg.theme_mode in THEME_MODES else 0).setChecked(True)
        self.chk_api_server.setChecked(cfg.enable_api_server)
        self.spin_api_port.setValue(cfg.api_server_port)

        self.txt_model_dir.setText(cfg.custom_models_dir)
        self.chk_auto_cleanup.setChecked(cfg.auto_cleanup_temp_files)
        self.spin_max_history.setValue(cfg.max_history_steps)
        self.chk_show_clip_names.setChecked(getattr(cfg, "show_clip_names_on_waveform", True))
        self.chk_show_info_toasts.setChecked(getattr(cfg, "show_info_toasts", False))
        self.chk_auto_import_srt.setChecked(getattr(cfg, "auto_import_srt_with_media", True))
        self.chk_auto_rechunk.setChecked(getattr(cfg, "auto_rechunk_after_generate", True))
        self.spin_snap_gap.setValue(int(getattr(cfg, "snap_gap_ms", 800)))
        snap_mode = getattr(cfg, "snap_mode", "out")
        idx_snap = self.cmb_snap_mode.findData(snap_mode)
        self.cmb_snap_mode.setCurrentIndex(idx_snap if idx_snap >= 0 else 0)
        placement = getattr(cfg, "srt_drop_placement", "ask")
        idx_p = self.cmb_srt_drop_placement.findData(placement)
        self.cmb_srt_drop_placement.setCurrentIndex(idx_p if idx_p >= 0 else 0)
        if hasattr(self, "txt_update_manifest_url"):
            self.txt_update_manifest_url.setText(getattr(cfg, "update_manifest_url", "") or "")
        if hasattr(self, "btn_rollback_update"):
            self.btn_rollback_update.setEnabled(has_rollback_backup(AppEnvironment.get_base_dir()))

        sc_data = cfg.shortcuts or DEFAULT_SHORTCUTS
        for key_name, edit in self._shortcut_edits.items():
            raw_seq = sc_data.get(key_name, DEFAULT_SHORTCUTS.get(key_name, ""))
            edit.setKeySequence(QKeySequence(raw_seq))
        if hasattr(self, "txt_shortcut_filter"):
            self._filter_shortcuts(self.txt_shortcut_filter.text())

    def _refresh_nav_icons(self):
        for idx, (icon_name, _label) in enumerate(SETTINGS_PAGES):
            item = self.nav.item(idx)
            if item is not None:
                item.setIcon(get_icon(icon_name, "text_secondary", 16))

    def _refresh_theme_icons(self):
        # Icon SVG được tô màu lúc tạo: đổi theme phải tô lại theo palette mới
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

    def _action_browse_update_source(self):
        folder = QFileDialog.getExistingDirectory(
            self,
            "Chọn thư mục chứa tệp latest.json",
            self.txt_update_manifest_url.text().strip(),
        )
        if folder:
            self.txt_update_manifest_url.setText(folder)

    def _action_check_update(self):
        manifest_src = self.txt_update_manifest_url.text().strip()
        if not manifest_src:
            QMessageBox.information(
                self,
                "Chưa có nguồn cập nhật",
                "Vui lòng nhập URL tới tệp latest.json hoặc chọn thư mục LAN/NAS.\n"
                "Nếu bạn đã có sẵn gói cập nhật, hãy dùng nút 'Cài từ file patch (.zip)...'.",
            )
            return

        self.btn_check_update.setEnabled(False)
        self.btn_check_update.setText("Đang kiểm tra...")
        self._update_check_worker = _UpdateCheckWorker(manifest_src, self)
        self._update_check_worker.finished_ok.connect(self._on_check_update_ok)
        self._update_check_update_err_conn = self._update_check_worker.finished_err.connect(
            self._on_check_update_err
        )
        self._update_check_worker.start()

    def _on_check_update_err(self, err_msg: str):
        self.btn_check_update.setEnabled(True)
        self.btn_check_update.setText("Kiểm tra cập nhật")
        QMessageBox.warning(self, "Không thể kiểm tra cập nhật", f"Chi tiết lỗi:\n{err_msg}")

    def _on_check_update_ok(self, info: UpdateInfo):
        self.btn_check_update.setEnabled(True)
        self.btn_check_update.setText("Kiểm tra cập nhật")

        if not info.is_newer:
            QMessageBox.information(
                self,
                "Đã là bản mới nhất",
                f"Bạn đang sử dụng phiên bản mới nhất (v{APP_VERSION}).",
            )
            return

        if info.requires_full_reinstall:
            QMessageBox.warning(
                self,
                "Cần bản Portable đầy đủ",
                f"Phiên bản mới v{info.version} yêu cầu Runtime ABI {info.min_runtime_abi} "
                f"(hiện tại: {RUNTIME_ABI}).\n\nVui lòng tải gói Portable đầy đủ mới.",
            )
            return

        size_mb = (
            f"{info.patch_size_bytes / (1024 * 1024):.2f} MB"
            if info.patch_size_bytes > 0
            else "nhẹ (~1–2 MB)"
        )
        notes = info.changelog or "(Không có ghi chú phát hành)"
        reply = QMessageBox.question(
            self,
            f"Có bản cập nhật mới v{info.version}",
            f"Phiên bản hiện tại: v{APP_VERSION}\n"
            f"Phiên bản mới: v{info.version} ({size_mb})\n\n"
            f"Nội dung thay đổi:\n{notes}\n\n"
            "Bạn có muốn tải về và cập nhật ngay không?",
        )
        if reply != QMessageBox.Yes:
            return

        base_dir = AppEnvironment.get_base_dir()
        self._dl_progress = QProgressDialog("Đang tải gói cập nhật...", "Hủy", 0, 100, self)
        self._dl_progress.setWindowTitle("Cập nhật phần mềm")
        self._dl_progress.setWindowModality(Qt.WindowModal)
        self._dl_progress.setMinimumDuration(0)
        self._dl_progress.setValue(0)

        self._update_dl_worker = _UpdateDownloadWorker(info, base_dir, self)
        self._update_dl_worker.progress_changed.connect(self._on_download_progress)
        self._update_dl_worker.finished_ok.connect(self._on_download_ok)
        self._update_dl_worker.finished_err.connect(self._on_download_err)
        self._update_dl_worker.start()

    def _on_download_progress(self, done: int, total: int):
        if getattr(self, "_dl_progress", None) is None:
            return
        if total > 0:
            pct = max(0, min(100, int(done * 100 / total)))
            self._dl_progress.setValue(pct)
        else:
            self._dl_progress.setRange(0, 0)

    def _on_download_err(self, err_msg: str):
        if getattr(self, "_dl_progress", None) is not None:
            self._dl_progress.close()
            self._dl_progress = None
        QMessageBox.warning(self, "Tải cập nhật thất bại", f"Chi tiết lỗi:\n{err_msg}")

    def _on_download_ok(self, _app_new_dir: str, staged_version: str):
        if getattr(self, "_dl_progress", None) is not None:
            self._dl_progress.setValue(100)
            self._dl_progress.close()
            self._dl_progress = None
        self._confirm_apply_and_restart(staged_version)

    def _action_install_patch_zip(self):
        zip_path, _ = QFileDialog.getOpenFileName(
            self,
            "Chọn tệp cập nhật (.zip)",
            "",
            "Gói cập nhật (*.zip)",
        )
        if not zip_path:
            return
        base_dir = AppEnvironment.get_base_dir()
        try:
            _app_new_dir, staged_version = stage_patch_from_zip(zip_path, base_dir)
        except Exception as ex:
            QMessageBox.warning(self, "Gói cập nhật không hợp lệ", f"Không thể nạp patch:\n{ex}")
            return
        self._confirm_apply_and_restart(staged_version)

    def _confirm_apply_and_restart(self, staged_version: str):
        base_dir = AppEnvironment.get_base_dir()
        if not is_portable_frozen():
            QMessageBox.information(
                self,
                "Đã kiểm chứng gói cập nhật",
                f"Gói cập nhật v{staged_version} hợp lệ và đã được giải nén vào '_update_staging/app_new'.\n\n"
                "Lưu ý: Cơ chế tự hoán đổi và khởi động lại chỉ áp dụng khi chạy bản Portable (.exe), "
                "nên mã nguồn dev hiện tại được giữ nguyên.",
            )
            return

        reply = QMessageBox.question(
            self,
            "Sẵn sàng cập nhật",
            f"Bản cập nhật v{staged_version} đã sẵn sàng.\n"
            "Ứng dụng sẽ đóng trong giây lát để hoán đổi tệp và tự khởi động lại.\n\n"
            "Tiếp tục ngay?",
        )
        if reply != QMessageBox.Yes:
            return

        self.manager.settings.update_manifest_url = self.txt_update_manifest_url.text().strip()
        self.manager.save()
        try:
            launch_swap_and_restart(base_dir)
        except Exception as ex:
            QMessageBox.critical(self, "Lỗi áp dụng cập nhật", f"Không thể khởi chạy trình hoán đổi:\n{ex}")
            return
        QApplication.quit()

    def _action_rollback_update(self):
        base_dir = AppEnvironment.get_base_dir()
        if not has_rollback_backup(base_dir):
            self.btn_rollback_update.setEnabled(False)
            QMessageBox.information(self, "Không có bản sao lưu", "Hiện không có bản sao lưu 'app_bak' để khôi phục.")
            return
        reply = QMessageBox.question(
            self,
            "Khôi phục phiên bản trước",
            "Bạn có chắc muốn hoàn tác lớp ứng dụng về bản sao lưu trước đó ('app_bak')?",
        )
        if reply != QMessageBox.Yes:
            return
        try:
            ok = rollback_update(base_dir)
        except Exception as ex:
            QMessageBox.warning(self, "Khôi phục thất bại", f"Lỗi:\n{ex}")
            return
        self.btn_rollback_update.setEnabled(has_rollback_backup(base_dir))
        if ok:
            QMessageBox.information(
                self,
                "Đã khôi phục",
                "Đã khôi phục về phiên bản trước đó. Vui lòng khởi động lại ứng dụng để sử dụng.",
            )
        else:
            QMessageBox.warning(self, "Khôi phục thất bại", "Không tìm thấy bản sao lưu hợp lệ.")

    def _action_reset_defaults(self):
        if QMessageBox.question(self, "Xác nhận", "Khôi phục toàn bộ thông số và phím tắt về mặc định ban đầu?") == QMessageBox.Yes:
            self.manager.reset_to_defaults()
            self._load_values_to_ui()

    def _action_save(self):
        updated_sc = {}
        seen: dict[str, str] = {}
        for key_name, edit in self._shortcut_edits.items():
            raw = edit.keySequence().toString().strip()
            seq_str = QKeySequence(raw).toString() if raw else QKeySequence(DEFAULT_SHORTCUTS.get(key_name, "")).toString()
            if not seq_str:
                seq_str = DEFAULT_SHORTCUTS.get(key_name, "")
            label = SHORTCUT_LABELS.get(key_name, key_name)
            if seq_str and seq_str in seen:
                prev_label = seen[seq_str]
                QMessageBox.warning(
                    self,
                    "Trùng phím tắt",
                    f"Tổ hợp phím '{seq_str}' đang bị gán trùng cho:\n• {prev_label}\n• {label}\n\n"
                    "Vui lòng đổi một trong hai trước khi lưu.",
                )
                return
            if seq_str:
                seen[seq_str] = label
            updated_sc[key_name] = seq_str

        cfg = self.manager.settings
        cfg.theme_mode = THEME_MODES[self.theme_group.checkedId()]
        cfg.enable_api_server = self.chk_api_server.isChecked()
        cfg.api_server_port = self.spin_api_port.value()

        cfg.custom_models_dir = self.txt_model_dir.text().strip()
        cfg.auto_cleanup_temp_files = self.chk_auto_cleanup.isChecked()
        cfg.max_history_steps = self.spin_max_history.value()
        cfg.show_clip_names_on_waveform = self.chk_show_clip_names.isChecked()
        cfg.show_info_toasts = self.chk_show_info_toasts.isChecked()
        cfg.auto_import_srt_with_media = self.chk_auto_import_srt.isChecked()
        cfg.auto_rechunk_after_generate = self.chk_auto_rechunk.isChecked()
        cfg.snap_gap_ms = int(self.spin_snap_gap.value())
        cfg.snap_mode = str(self.cmb_snap_mode.currentData() or "out")
        cfg.srt_drop_placement = str(self.cmb_srt_drop_placement.currentData() or "ask")
        cfg.update_manifest_url = self.txt_update_manifest_url.text().strip()
        cfg.shortcuts = updated_sc

        if self.manager.save():
            # Toast thay hộp thoại "Đã lưu" phải bấm OK: lưu là thao tác thường, không cần chặn người dùng
            event_bus.notify.emit("success", "Đã lưu cài đặt.", 2500)
            self.accept()
        else:
            QMessageBox.critical(self, "Lỗi", "Không thể lưu file cấu hình hệ thống!")
