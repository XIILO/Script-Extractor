# -*- coding: utf-8 -*-
from src.ui.icons import get_icon
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QFormLayout, QFrame,
    QLabel, QComboBox, QSpinBox, QDoubleSpinBox, QLineEdit,
    QCheckBox, QPushButton, QScrollArea, QMessageBox,
    QSizePolicy
)
from PySide6.QtCore import Qt, QSize, Signal
from src.core.utils import AppEnvironment
from src.engines import model_manager as mm
from src.engines import remote_speech_engine as stt_api
from src.ui.background import run_in_background
from src.ui.components.segmented_control import SegmentedControl
from src.ui.components.model_download_button import ModelDownloadButton
from src.ui.components.themed_confirm_dialog import ThemedConfirmDialog

from .base_panel import BaseConfigPanel
from src.core.types import WHISPER_LANGUAGE_OPTIONS, BREAK_MODES, VAD_MODELS
from src.core.config_rules import PARAM_BOUNDARIES
from src.ui import design_tokens as T
from src.ui.components.apple_switch import AppleSwitch
from src.ui.viewmodels.whisper_config_vm import (
    WhisperConfigViewModel, DEVICE_OPTIONS
)
from src.ui.components.scrub_spinbox import ScrubSpinBox

# Kích thước chuẩn chung cho toàn bộ control cột phải trong tab Cấu hình AI (thẳng hàng với Thư mục model)
AI_CONTROL_W = T.SETTINGS_CONTROL_W
AI_CONTROL_H = T.SETTINGS_CONTROL_H


class EditableModelCombo(QComboBox):
    """ComboBox vừa bấm chọn nhanh danh sách model chuẩn vừa cho gõ tự do, giữ API .text()/.setText()."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setEditable(True)
        self.setInsertPolicy(QComboBox.NoInsert)
        self.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(10)
        self.view().setMinimumWidth(340)

    def text(self) -> str:
        return str(self.currentText() or "")

    def setText(self, val: str | None) -> None:
        target = str(val or "").strip()
        idx = self.findText(target)
        if idx >= 0:
            self.setCurrentIndex(idx)
        else:
            self.setEditText(target)

    def setPlaceholderText(self, text: str) -> None:
        if self.lineEdit() is not None:
            self.lineEdit().setPlaceholderText(text)

    def set_choices(self, models, preferred: str | None = None) -> None:
        cur = str(preferred if preferred is not None else self.currentText() or "").strip()
        items: list[str] = []
        for m in models or ():
            s = str(m or "").strip()
            if s and s not in items:
                items.append(s)
        if cur and cur not in items:
            items.insert(0, cur)
        self.blockSignals(True)
        self.clear()
        for item in items:
            self.addItem(item, item)
        if cur:
            self.setText(cur)
        elif items:
            self.setCurrentIndex(0)
        self.blockSignals(False)

    def merge_discovered_models(self, discovered) -> None:
        cur = self.text().strip()
        existing = {self.itemText(i) for i in range(self.count())}
        self.blockSignals(True)
        for m in discovered or ():
            s = str(m or "").strip()
            if s and s not in existing:
                self.addItem(s, s)
                existing.add(s)
        if cur:
            self.setText(cur)
        self.blockSignals(False)


class _SettingsCardSection(QWidget):
    """Khối thẻ cài đặt cố định thống nhất toàn bộ Settings: #settingsGroupTitle + #settingsCard (không collapse)."""

    toggled = Signal(bool)

    def __init__(self, title: str, *, has_switch: bool = False, is_enabled: bool = True, parent=None):
        super().__init__(parent)
        self._chk_switch: AppleSwitch | None = None
        self._guarded_rows: list[QWidget] = []

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(T.SPACING_XS)

        self.lbl_title = QLabel(title, self)
        self.lbl_title.setObjectName("settingsGroupTitle")
        outer.addWidget(self.lbl_title)

        self.card = QFrame(self)
        self.card.setObjectName("settingsCard")
        self.card.setAttribute(Qt.WA_StyledBackground, True)
        self._card_lay = QVBoxLayout(self.card)
        self._card_lay.setContentsMargins(T.SPACING_MD, T.SPACING_XS, T.SPACING_MD, T.SPACING_XS)
        self._card_lay.setSpacing(0)
        outer.addWidget(self.card)

        if has_switch:
            self._chk_switch = AppleSwitch(self.card)
            self._chk_switch.setChecked(is_enabled)
            self._chk_switch.toggled.connect(self._on_switch_toggled)

    @property
    def switch(self) -> AppleSwitch | None:
        return self._chk_switch

    def set_content_layout(self, src_layout: QVBoxLayout, *, guarded_rows: list[QWidget] | None = None) -> None:
        while src_layout.count():
            item = src_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                self._card_lay.addWidget(widget)
        if guarded_rows is not None:
            self._guarded_rows = list(guarded_rows)
            self._apply_switch_state(self.is_checked())

    def _on_switch_toggled(self, checked: bool) -> None:
        self._apply_switch_state(checked)
        self.toggled.emit(checked)

    def _apply_switch_state(self, checked: bool) -> None:
        for row in self._guarded_rows:
            row.setEnabled(checked)

    def is_checked(self) -> bool:
        return True if self._chk_switch is None else self._chk_switch.isChecked()

    def set_checked(self, checked: bool) -> None:
        if self._chk_switch is not None:
            self._chk_switch.setChecked(bool(checked))
            self._apply_switch_state(bool(checked))


class WhisperPanel(BaseConfigPanel):
    """
    Component Bảng Cấu hình STT (Trên máy / Dùng API) - Passive View & DRY:
    - Thống nhất dùng #settingsCard cố định theo chuẩn Settings UI.
    - Tự động ẩn/hiện trường theo nguồn STT (Local / API) và năng lực từng model.
    """
    def __init__(self, parent=None, base_dir: str | None = None, available_models: dict = None):
        super().__init__(parent)
        self.base_dir = base_dir
        self.available_models = available_models if available_models is not None else {}
        self._is_syncing_constraints = False

        self.vm = WhisperConfigViewModel(
            base_dir=self.base_dir, available_models=self.available_models, parent=self
        )

        self._build_ui()
        self._bind_view_model()
        self.vm.refresh_presets()
        self._apply_saved_stt_source()

    def create_form_layout(self):
        lay = super().create_form_layout()
        # Triệt tiêu margin của Form để giao toàn quyền cho Card cha
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setVerticalSpacing(12)
        lay.setHorizontalSpacing(12)
        return lay

    def _build_ui(self):
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        self.scroll_area = QScrollArea(self)
        self.scroll_area.setObjectName("settingsScroll")
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QScrollArea.NoFrame)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)

        self.content_widget = QWidget()
        self.content_widget.setObjectName("settingsPageBody")
        self.content_widget.setAttribute(Qt.WA_StyledBackground, True)
        # Dọc Minimum: trang dài hơn khung nhìn thì cuộn, không nén nội dung làm nhãn tự xuống dòng bị cắt chữ
        self.content_widget.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Minimum)

        self.layout_content = QVBoxLayout(self.content_widget)
        self.layout_content.setSpacing(T.SPACING_SM)
        self.layout_content.setContentsMargins(28, 0, 28, 12)

        self._build_unified_config_card(self.content_widget)

        self.layout_content.addStretch(1)
        self.scroll_area.setWidget(self.content_widget)
        from src.ui.components.inline_card import InlineCard
        self.inline_card = InlineCard(self)  # Đặt tên mẫu cấu hình bằng thẻ ngay đầu panel (không popup)
        main_layout.addWidget(self.inline_card)
        main_layout.addWidget(self.scroll_area)

        default_dev = "NVIDIA GPU" if self.vm.is_cuda_available else "CPU"
        self.combo_device.setCurrentText(default_dev)

        self.chk_temp_fallback.toggled.connect(self._sync_all_constraints)
        self.combo_device.currentIndexChanged.connect(self._sync_all_constraints)
        self._stt_api_destroyed = False
        self._stt_api_probe_seq = 0
        self.destroyed.connect(self._on_panel_destroyed)
        self._load_stt_api_values()
        self._sync_all_constraints()

    def _bind_view_model(self):
        self.vm.preset_list_updated.connect(self._on_preset_list_updated)

    @staticmethod
    def _build_setting_row(title: str, desc: str, control: QWidget) -> QWidget:
        """Dòng cài đặt chuẩn 2 cột: nhãn + mô tả ngắn bên trái, control canh phải."""
        row = QWidget()
        lay = QHBoxLayout(row)
        lay.setContentsMargins(0, T.SPACING_SM, 0, T.SPACING_SM)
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

    def _build_section_rows(self, items: list[tuple[str, str, QWidget]]) -> tuple[QVBoxLayout, list[tuple[QWidget, QFrame | None]]]:
        """Dựng layout danh sách dòng có vạch ngăn mảnh đồng bộ với SystemSettingsDialog."""
        lay = QVBoxLayout()
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        built: list[tuple[QWidget, QFrame | None]] = []
        for idx, (title, desc, ctrl) in enumerate(items):
            div = None
            if idx > 0:
                div = QFrame()
                div.setObjectName("settingsRowDivider")
                div.setFixedHeight(1)
                lay.addWidget(div)
            row = self._build_setting_row(title, desc, ctrl)
            lay.addWidget(row)
            built.append((row, div))
        return lay, built

    def _size_control(self, widget: QWidget) -> QWidget:
        self.setup_control(widget)
        widget.setFixedSize(AI_CONTROL_W, AI_CONTROL_H)
        return widget

    def _build_unified_config_card(self, parent: QWidget):
        # --- 1. CẤU HÌNH CƠ BẢN ---
        sec_core = _SettingsCardSection("Cấu hình cơ bản")

        preset_row = QWidget()
        preset_row.setFixedSize(AI_CONTROL_W, AI_CONTROL_H)
        preset_lay = QHBoxLayout(preset_row)
        preset_lay.setContentsMargins(0, 0, 0, 0)
        preset_lay.setSpacing(4)

        self.combo_presets = QComboBox()
        self.combo_presets.currentIndexChanged.connect(self._on_preset_selected)
        self.setup_control(self.combo_presets)
        self.combo_presets.setFixedHeight(AI_CONTROL_H)
        preset_lay.addWidget(self.combo_presets, 1)

        for icon_name, tip, handler in (
            ("plus", "Lưu thành mẫu mới", self._save_new_preset),
            ("save", "Ghi đè mẫu hiện tại", self._update_selected_preset),
            ("trash-2", "Xóa mẫu cấu hình", self._delete_selected_preset),
        ):
            btn = QPushButton()
            btn.setObjectName("actionBtn")
            btn.setIcon(get_icon(icon_name, "text_secondary", 14))
            btn.setToolTip(tip)
            btn.setFixedSize(28, AI_CONTROL_H)
            btn.clicked.connect(handler)
            preset_lay.addWidget(btn)

        self.combo_stt_family = QComboBox()
        self._size_control(self.combo_stt_family)
        self.combo_stt_family.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.combo_stt_family.setMinimumContentsLength(8)
        self.combo_stt_family.view().setMinimumWidth(360)
        self.combo_stt_family.currentIndexChanged.connect(self._on_stt_family_changed)

        self.combo_models = QComboBox()
        self.setup_control(self.combo_models)
        self.combo_models.setFixedHeight(AI_CONTROL_H)
        self.combo_models.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.combo_models.setMinimumContentsLength(8)
        self.combo_models.view().setMinimumWidth(400)
        self.btn_model_download = ModelDownloadButton(
            get_spec=self._stt_catalog_spec,
            missing_bytes=self._stt_missing_bytes,
            download_fn=self._stt_download,
            resolve_id=self._stt_resolve_id,
            disabled_tip="Model này đã được nạp từ thư mục bên ngoài.",
        )
        self.btn_model_delete = QPushButton()
        self.btn_model_delete.setObjectName("modelDeleteButton")
        self.btn_model_delete.setIcon(get_icon("trash", "danger", 14))
        self.btn_model_delete.setIconSize(QSize(14, 14))
        self.btn_model_delete.setFixedSize(AI_CONTROL_H, AI_CONTROL_H)
        self.btn_model_delete.setStyleSheet(
            "QPushButton#modelDeleteButton { background-color: @{surface}; border: 1px solid @{outline_variant}; "
            "padding: 0px; min-width: 26px; max-width: 26px; min-height: 26px; max-height: 26px; border-radius: 6px; }"
            "QPushButton#modelDeleteButton:hover:enabled { background-color: @{danger_container}; "
            "border-color: @{danger}; }"
        )
        self.btn_model_delete.setCursor(Qt.PointingHandCursor)
        self.btn_model_delete.setToolTip("Xóa model STT đã tải trong thư mục ứng dụng")
        self.btn_model_delete.clicked.connect(self._on_delete_stt_model)
        self.btn_model_download.state_changed.connect(self._on_stt_download_state_changed)
        self.combo_models.currentIndexChanged.connect(self._on_stt_model_changed)

        model_row = QWidget()
        model_row.setFixedSize(AI_CONTROL_W, AI_CONTROL_H)
        model_row_lay = QHBoxLayout(model_row)
        model_row_lay.setContentsMargins(0, 0, 0, 0)
        model_row_lay.setSpacing(6)
        model_row_lay.addWidget(self.combo_models, 1)
        model_row_lay.addWidget(self.btn_model_download)
        model_row_lay.addWidget(self.btn_model_delete)
        self._populate_stt_families()
        self._populate_stt_models()

        self.combo_lang = QComboBox()
        self.combo_lang.addItems(list(WHISPER_LANGUAGE_OPTIONS.keys()))
        self.combo_lang.setToolTip(
            "• Tự động nhận diện: dò ngôn ngữ 1 lần ở ~30 giây đầu.\n"
            "• Tự động đa ngôn ngữ (Phân vùng thoại): tách đoạn thoại rồi gom vùng.\n"
            "• Tự động đa ngôn ngữ (Quét từng đoạn 30s): dò lại theo từng cửa sổ 30 giây."
        )
        self._size_control(self.combo_lang)

        self.lbl_stt_model_info = QLabel("", self)
        self.lbl_stt_model_info.setObjectName("settingsHint")
        self.lbl_stt_model_info.setWordWrap(True)
        self.lbl_stt_model_info.setContentsMargins(0, 0, 0, T.SPACING_SM)

        self.seg_stt_source = SegmentedControl(
            ["Trên máy", "Dùng API"],
            button_height=max(24, AI_CONTROL_H - 6),
            expand=True,
        )
        self.seg_stt_source.setFixedWidth(AI_CONTROL_W)
        self.seg_stt_source.group.button(0).setChecked(True)
        self.seg_stt_source.group.idClicked.connect(self._on_stt_source_changed)

        self.combo_stt_api_provider = QComboBox()
        self._size_control(self.combo_stt_api_provider)
        for preset in stt_api.STT_API_PROVIDERS:
            self.combo_stt_api_provider.addItem(preset["label"], preset["id"])
        self.combo_stt_api_provider.currentIndexChanged.connect(self._on_stt_api_provider_changed)

        self.txt_stt_api_url = QLineEdit()
        self._size_control(self.txt_stt_api_url)
        self.txt_stt_api_url.setPlaceholderText("https://api.groq.com/openai/v1")

        self.txt_stt_api_model = EditableModelCombo()
        self._size_control(self.txt_stt_api_model)
        self.txt_stt_api_model.setPlaceholderText("Chọn hoặc nhập tên model...")

        stt_api_key_box = QWidget()
        stt_api_key_box.setFixedSize(AI_CONTROL_W, AI_CONTROL_H)
        stt_key_lay = QHBoxLayout(stt_api_key_box)
        stt_key_lay.setContentsMargins(0, 0, 0, 0)
        stt_key_lay.setSpacing(6)
        self.txt_stt_api_key = QLineEdit()
        self.txt_stt_api_key.setFixedHeight(AI_CONTROL_H)
        self.txt_stt_api_key.setEchoMode(QLineEdit.Password)
        self.txt_stt_api_key.setPlaceholderText("Nhập API key...")
        self.btn_stt_api_key_toggle = QPushButton("Hiện")
        self.btn_stt_api_key_toggle.setCursor(Qt.PointingHandCursor)
        self.btn_stt_api_key_toggle.setFixedSize(54, AI_CONTROL_H)
        self.btn_stt_api_key_toggle.clicked.connect(self._toggle_stt_api_key_visibility)
        stt_key_lay.addWidget(self.txt_stt_api_key, 1)
        stt_key_lay.addWidget(self.btn_stt_api_key_toggle)

        self.btn_stt_api_test = QPushButton("Kiểm tra kết nối")
        self._size_control(self.btn_stt_api_test)
        self.btn_stt_api_test.setCursor(Qt.PointingHandCursor)
        self.btn_stt_api_test.clicked.connect(self._on_stt_api_test_clicked)

        self.lbl_stt_api_hint = QLabel("")
        self.lbl_stt_api_hint.setObjectName("settingsHint")
        self.lbl_stt_api_hint.setWordWrap(True)
        self.lbl_stt_api_hint.setStyleSheet("color: @{text_muted}; font-size: 11px; padding: 4px 0px 6px 0px;")

        self.lbl_stt_api_status = QLabel("")
        self.lbl_stt_api_status.setObjectName("settingsHint")
        self.lbl_stt_api_status.setWordWrap(True)
        self.lbl_stt_api_status.setStyleSheet("color: @{warning}; font-size: 11px; font-weight: 500; padding: 0px 0px 8px 0px;")
        self.lbl_stt_api_status.hide()

        lay_core, core_built = self._build_section_rows([
            ("Nguồn nhận dạng", "Chạy trực tiếp trên máy (nhanh, riêng tư, không tốn phí) hoặc gửi qua API ngoài.", self.seg_stt_source),
            ("Loại mô hình STT", "Chọn họ mô hình trước (Whisper, EraX, TinyASR CPU, Moonshine CPU, SenseVoice), rồi chọn phiên bản bên dưới.", self.combo_stt_family),
            ("Phiên bản & Tải model", "Chọn model có sẵn hoặc bấm nút tròn để tải thêm.", model_row),
            ("Nhà cung cấp API", "Chọn dịch vụ STT bên ngoài (Groq siêu nhanh, OpenAI, Deepgram hoặc server nội bộ).", self.combo_stt_api_provider),
            ("Endpoint URL", "Địa chỉ gốc API OpenAI-compatible hoặc Deepgram.", self.txt_stt_api_url),
            ("Tên model API", "Ví dụ: whisper-large-v3-turbo, gpt-4o-mini-transcribe, nova-3.", self.txt_stt_api_model),
            ("API Key", "Lưu riêng tại config/stt_api_config.json (không ghi vào mẫu cấu hình).", stt_api_key_box),
            ("Kiểm tra kết nối", "Kiểm tra nhanh endpoint và API key mà không tốn phút âm thanh.", self.btn_stt_api_test),
            ("Mẫu cấu hình", "Lưu và chuyển nhanh các bộ thông số.", preset_row),
            ("Ngôn ngữ gốc", "Chọn cố định hoặc tự nhận diện đa ngôn ngữ.", self.combo_lang),
        ])
        self._stt_local_rows = [core_built[1], core_built[2]]
        self._stt_api_provider_row = core_built[3]
        self._stt_api_url_row = core_built[4]
        self._stt_api_model_row = core_built[5]
        self._stt_api_key_row = core_built[6]
        self._stt_api_test_row = core_built[7]
        self._stt_api_rows = [
            self._stt_api_provider_row,
            self._stt_api_url_row,
            self._stt_api_model_row,
            self._stt_api_key_row,
            self._stt_api_test_row,
        ]
        row_model_idx = lay_core.indexOf(core_built[2][0])
        lay_core.insertWidget(row_model_idx + 1, self.lbl_stt_model_info)
        row_test_idx = lay_core.indexOf(core_built[7][0])
        lay_core.insertWidget(row_test_idx + 1, self.lbl_stt_api_hint)
        lay_core.insertWidget(row_test_idx + 2, self.lbl_stt_api_status)
        sec_core.set_content_layout(lay_core)
        self.layout_content.addWidget(sec_core)

        # --- 2. PHẦN CỨNG VÀ LUỒNG TÍNH TOÁN ---
        self.sec_hw = _SettingsCardSection("Phần cứng và Hệ thống")

        self.combo_device = QComboBox()
        self.combo_device.addItems(list(DEVICE_OPTIONS.keys()))
        self._size_control(self.combo_device)

        self.combo_compute = QComboBox()
        self._size_control(self.combo_compute)

        b_threads = PARAM_BOUNDARIES["cpu_threads"]
        self.spin_threads = QSpinBox()
        self.spin_threads.setRange(int(b_threads.min_val), self.vm.cpu_logical_cores)
        self.spin_threads.setValue(self.vm.cpu_physical_cores)
        self.spin_threads.setSuffix(" luồng")
        self._size_control(self.spin_threads)

        hw_lay, hw_built = self._build_section_rows([
            ("Thiết bị xử lý", "Ưu tiên GPU NVIDIA khi có card rời.", self.combo_device),
            ("Kiểu số học", "int8 nhẹ nhanh; float16 chính xác cao.", self.combo_compute),
            ("Luồng CPU", "Số luồng xử lý khi chạy ở chế độ CPU.", self.spin_threads),
        ])
        self._row_device, self._div_device = hw_built[0]
        self._row_compute, self._div_compute = hw_built[1]
        self._row_cpu_threads, self._div_cpu_threads = hw_built[2]
        self.sec_hw.set_content_layout(hw_lay)
        self.layout_content.addWidget(self.sec_hw)

        # --- 3. LỌC GIỌNG NÓI (VAD) ---
        self.sec_vad = _SettingsCardSection("Lọc giọng nói (VAD)", has_switch=True, is_enabled=False)

        self.combo_vad_model = QComboBox()
        self.setup_control(self.combo_vad_model)
        self.combo_vad_model.setFixedHeight(AI_CONTROL_H)
        self.combo_vad_model.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.combo_vad_model.setMinimumContentsLength(8)
        self.combo_vad_model.view().setMinimumWidth(360)
        for label in VAD_MODELS.keys():
            self.combo_vad_model.addItem(label, VAD_MODELS[label])
        self.combo_vad_model.setToolTip("Bộ lọc giọng nói AI: chọn FireRedVAD hoặc Silero VAD v5 rồi bấm tải nếu chưa có.")
        self.btn_vad_download = ModelDownloadButton(
            get_spec=self._vad_catalog_spec,
            missing_bytes=self._vad_missing_bytes,
            download_fn=self._vad_download,
            resolve_id=self._vad_resolve_id,
        )
        self.combo_vad_model.currentIndexChanged.connect(self._on_vad_model_changed)
        vad_row = QWidget()
        vad_row.setFixedSize(AI_CONTROL_W, AI_CONTROL_H)
        vad_row_lay = QHBoxLayout(vad_row)
        vad_row_lay.setContentsMargins(0, 0, 0, 0)
        vad_row_lay.setSpacing(6)
        vad_row_lay.addWidget(self.combo_vad_model, 1)
        vad_row_lay.addWidget(self.btn_vad_download)
        self._on_vad_model_changed()

        self.spin_vad_threshold = QDoubleSpinBox()
        self.spin_vad_threshold.setRange(0.10, 0.95)
        self.spin_vad_threshold.setSingleStep(0.05)
        self.spin_vad_threshold.setDecimals(2)
        self.spin_vad_threshold.setValue(0.50)
        self.spin_vad_threshold.setToolTip("Càng cao càng khắt khe khi lọc khoảng không có tiếng người.")
        self._size_control(self.spin_vad_threshold)

        self.spin_vad_silence = QSpinBox()
        self.spin_vad_silence.setRange(100, 3000)
        self.spin_vad_silence.setSingleStep(50)
        self.spin_vad_silence.setSuffix(" ms")
        self.spin_vad_silence.setValue(120)
        self._size_control(self.spin_vad_silence)

        self.spin_vad_pad = QSpinBox()
        self.spin_vad_pad.setRange(0, 1000)
        self.spin_vad_pad.setSingleStep(50)
        self.spin_vad_pad.setSuffix(" ms")
        self.spin_vad_pad.setValue(300)
        self._size_control(self.spin_vad_pad)

        vad_lay, vad_built = self._build_section_rows([
            ("Bật lọc giọng nói (VAD)", "Loại bỏ khoảng lặng trước khi nhận dạng để giảm ảo giác lặp chữ.", self.sec_vad.switch),
            ("Mô hình VAD", "Chọn bộ lọc tách tiếng người; bấm nút tròn để tải nhanh nếu chưa có.", vad_row),
            ("Độ nhạy lọc", "Ngưỡng xác suất nhận diện giọng nói.", self.spin_vad_threshold),
            ("Khoảng lặng tối thiểu", "Im lặng dài hơn mức này mới tách đoạn.", self.spin_vad_silence),
            ("Đệm đầu / cuối", "Giữ thêm mép câu để tránh mất chữ.", self.spin_vad_pad),
        ])
        self.sec_vad.set_content_layout(vad_lay, guarded_rows=[r for r, _div in vad_built[1:]])
        self.layout_content.addWidget(self.sec_vad)

        # --- 4. THUẬT TOÁN GIẢI MÃ ---
        self.sec_dec = _SettingsCardSection("Thuật toán giải mã")

        b_beam = PARAM_BOUNDARIES["beam_size"]
        self.spin_beam = QSpinBox()
        self.spin_beam.setRange(int(b_beam.min_val), int(b_beam.max_val))
        self.spin_beam.setSingleStep(int(b_beam.step))
        self.spin_beam.setValue(int(b_beam.default_val))
        self._size_control(self.spin_beam)

        b_temp = PARAM_BOUNDARIES["temperature"]
        self.spin_temp = QDoubleSpinBox()
        self.spin_temp.setRange(float(b_temp.min_val), float(b_temp.max_val))
        self.spin_temp.setSingleStep(float(b_temp.step))
        self.spin_temp.setValue(float(b_temp.default_val))
        self._size_control(self.spin_temp)

        self.chk_temp_fallback = AppleSwitch()
        self.chk_temp_fallback.setChecked(True)

        b_halluc = PARAM_BOUNDARIES["hallucination"]
        self.spin_hallucination = QDoubleSpinBox()
        self.spin_hallucination.setRange(float(b_halluc.min_val), float(b_halluc.max_val))
        self.spin_hallucination.setSingleStep(float(b_halluc.step))
        self.spin_hallucination.setValue(float(b_halluc.default_val))
        self.spin_hallucination.setSpecialValueText("Tắt")
        self._size_control(self.spin_hallucination)

        b_pen = PARAM_BOUNDARIES["repetition_penalty"]
        self.spin_penalty = QDoubleSpinBox()
        self.spin_penalty.setRange(float(b_pen.min_val), float(b_pen.max_val))
        self.spin_penalty.setSingleStep(float(b_pen.step))
        self.spin_penalty.setValue(float(b_pen.default_val))
        self._size_control(self.spin_penalty)

        b_ngram = PARAM_BOUNDARIES["ngram"]
        self.spin_ngram = QSpinBox()
        self.spin_ngram.setRange(int(b_ngram.min_val), int(b_ngram.max_val))
        self.spin_ngram.setSingleStep(int(b_ngram.step))
        self.spin_ngram.setValue(int(b_ngram.default_val))
        self._size_control(self.spin_ngram)

        self.chk_condition_prev = AppleSwitch()
        self.chk_condition_prev.setChecked(False)

        d_lay, _ = self._build_section_rows([
            ("Độ rẽ nhánh (Beam)", "Số nhánh tìm kiếm câu tối ưu.", self.spin_beam),
            ("Nhiệt độ giải mã", "0.0 cho kết quả ổn định nhất.", self.spin_temp),
            ("Dự phòng nhiệt độ", "Tự tăng nhiệt độ khi gặp đoạn khó.", self.chk_temp_fallback),
            ("Ngưỡng ảo giác", "Bỏ qua câu bịa ở đoạn im lặng.", self.spin_hallucination),
            ("Phạt lặp từ", "Giảm lặp lại cụm từ liên tiếp.", self.spin_penalty),
            ("Cấm lặp N-gram", "Chặn lặp cụm N từ giống nhau.", self.spin_ngram),
            ("Nhớ ngữ cảnh câu trước", "Dùng câu trước hỗ trợ câu tiếp theo.", self.chk_condition_prev),
        ])
        self.sec_dec.set_content_layout(d_lay)
        self.layout_content.addWidget(self.sec_dec)

        # --- 5. GỢI Ý TỪ KHÓA ---
        self.sec_prompt = _SettingsCardSection("Gợi ý & Tùy chỉnh Context")

        self.entry_prompt = QLineEdit()
        self.entry_prompt.setPlaceholderText("Từ viết tắt, tên riêng, thuật ngữ...")
        self._size_control(self.entry_prompt)

        p_lay, _ = self._build_section_rows([
            ("Gợi ý từ khóa", "Tên riêng hoặc thuật ngữ giúp AI đọc chuẩn hơn.", self.entry_prompt),
        ])
        self.sec_prompt.set_content_layout(p_lay)
        self.layout_content.addWidget(self.sec_prompt)

    def _on_panel_destroyed(self, *_args) -> None:
        self._stt_api_destroyed = True
        self._stt_api_probe_seq += 1

    def _stt_source_mode(self) -> str:
        if not hasattr(self, "seg_stt_source"):
            return "local"
        return "api" if self.seg_stt_source.group.checkedId() == 1 else "local"

    def _selected_stt_api_provider(self) -> str:
        if not hasattr(self, "combo_stt_api_provider"):
            return "groq"
        return str(self.combo_stt_api_provider.currentData() or "groq").strip().lower() or "groq"

    @staticmethod
    def _stt_config_base_dir() -> str:
        return AppEnvironment.get_base_dir()

    def _load_stt_api_values(self) -> None:
        if not hasattr(self, "combo_stt_api_provider"):
            return
        cfg = stt_api.load_stt_api_config(self._stt_config_base_dir())
        pid = cfg.get("provider", "groq")
        self.combo_stt_api_provider.blockSignals(True)
        idx = self.combo_stt_api_provider.findData(pid)
        self.combo_stt_api_provider.setCurrentIndex(idx if idx >= 0 else 0)
        self.combo_stt_api_provider.blockSignals(False)
        self.txt_stt_api_url.setText(cfg.get("base_url", ""))
        preset = stt_api.get_stt_api_provider(pid)
        self.txt_stt_api_model.set_choices(preset.get("models") or (), preferred=cfg.get("model_name", ""))
        self.txt_stt_api_key.setText(cfg.get("api_key", ""))
        self._saved_stt_source = cfg.get("stt_source", "local")
        self._update_stt_api_hint(pid)
        self._stt_api_loaded_config = {
            "provider": self._selected_stt_api_provider(),
            "base_url": self.txt_stt_api_url.text().strip(),
            "model_name": self.txt_stt_api_model.text().strip(),
            "api_key": self.txt_stt_api_key.text().strip(),
            "stt_source": self._saved_stt_source,
        }

    def _apply_saved_stt_source(self) -> None:
        """Khôi phục nguồn Trên máy / Dùng API đã lưu trong stt_api_config.json sau khi nạp preset mặc định."""
        src = getattr(self, "_saved_stt_source", "local")
        if hasattr(self, "seg_stt_source") and src == "api":
            self.seg_stt_source.group.blockSignals(True)
            self.seg_stt_source.group.button(1).setChecked(True)
            self.seg_stt_source.group.blockSignals(False)
            self._sync_all_constraints()

    def _update_stt_api_hint(self, provider_id: str) -> None:
        preset = stt_api.get_stt_api_provider(provider_id)
        if hasattr(self, "lbl_stt_api_hint"):
            self.lbl_stt_api_hint.setText(str(preset.get("hint") or ""))
        if hasattr(self, "txt_stt_api_key"):
            self.txt_stt_api_key.setPlaceholderText(
                "Nhập API key..." if preset.get("requires_key") else "Không bắt buộc với server nội bộ"
            )

    def _on_stt_source_changed(self, _idx: int = -1) -> None:
        self._sync_all_constraints()

    def _on_stt_api_provider_changed(self, _idx: int = -1) -> None:
        pid = self._selected_stt_api_provider()
        preset = stt_api.get_stt_api_provider(pid)
        self.txt_stt_api_url.setText(str(preset.get("base_url") or ""))
        self.txt_stt_api_model.set_choices(
            preset.get("models") or (),
            preferred=str(preset.get("default_model") or ""),
        )
        self._update_stt_api_hint(pid)
        if hasattr(self, "lbl_stt_api_status"):
            self.lbl_stt_api_status.clear()
            self.lbl_stt_api_status.hide()
        self._sync_all_constraints()

    def _toggle_stt_api_key_visibility(self) -> None:
        is_hidden = self.txt_stt_api_key.echoMode() == QLineEdit.Password
        self.txt_stt_api_key.setEchoMode(QLineEdit.Normal if is_hidden else QLineEdit.Password)
        self.btn_stt_api_key_toggle.setText("Ẩn" if is_hidden else "Hiện")

    def _set_stt_api_status(self, message: str, *, tone: str = "warning") -> None:
        if not hasattr(self, "lbl_stt_api_status"):
            return
        roles = {"success": "success", "info": "text_muted", "warning": "warning", "error": "danger"}
        role = roles.get(tone, "warning")
        self.lbl_stt_api_status.setStyleSheet(
            f"color: @{{{role}}}; font-size: 11px; font-weight: 500; padding: 0px 0px 8px 0px;"
        )
        self.lbl_stt_api_status.setText(message)
        self.lbl_stt_api_status.setVisible(self._stt_source_mode() == "api" and bool(message.strip()))

    def _on_stt_api_test_clicked(self) -> None:
        if not hasattr(self, "btn_stt_api_test"):
            return
        pid = self._selected_stt_api_provider()
        base_url = self.txt_stt_api_url.text().strip()
        model_name = self.txt_stt_api_model.text().strip()
        api_key = self.txt_stt_api_key.text().strip()
        self._stt_api_probe_seq = getattr(self, "_stt_api_probe_seq", 0) + 1
        seq = self._stt_api_probe_seq
        self.btn_stt_api_test.setEnabled(False)
        self.btn_stt_api_test.setText("Đang kiểm tra...")
        self._set_stt_api_status("Đang kết nối tới endpoint...", tone="info")
        run_in_background(
            lambda: stt_api.probe_stt_api_connection(
                provider_id=pid,
                base_url=base_url,
                model_name=model_name,
                api_key=api_key,
            ),
            on_done=lambda res, s=seq: self._on_stt_api_test_done(res, s),
            on_error=lambda ex, s=seq: self._on_stt_api_test_error(ex, s),
        )

    def _on_stt_api_test_done(self, result, seq: int | None = None) -> None:
        if getattr(self, "_stt_api_destroyed", False):
            return
        if seq is not None and seq != getattr(self, "_stt_api_probe_seq", 0):
            return
        try:
            self.btn_stt_api_test.setEnabled(True)
            self.btn_stt_api_test.setText("Kiểm tra kết nối")
            if isinstance(result, tuple) and len(result) == 3:
                ok, msg, discovered = result
            elif isinstance(result, tuple) and len(result) == 2:
                ok, msg, discovered = result[0], result[1], []
            else:
                ok, msg, discovered = False, str(result), []
            if ok and discovered and hasattr(self.txt_stt_api_model, "merge_discovered_models"):
                self.txt_stt_api_model.merge_discovered_models(discovered)
                msg = f"{msg} (Đã nạp {len(discovered)} model)."
            self._set_stt_api_status(msg, tone="success" if ok else "error")
        except RuntimeError:
            pass

    def _on_stt_api_test_error(self, exc: Exception, seq: int | None = None) -> None:
        if getattr(self, "_stt_api_destroyed", False):
            return
        if seq is not None and seq != getattr(self, "_stt_api_probe_seq", 0):
            return
        try:
            self.btn_stt_api_test.setEnabled(True)
            self.btn_stt_api_test.setText("Kiểm tra kết nối")
            self._set_stt_api_status(f"Lỗi kiểm tra kết nối: {exc}", tone="error")
        except RuntimeError:
            pass

    def save_stt_api_config(self) -> bool:
        """Lưu cấu hình STT API ra `config/stt_api_config.json`; trả False nếu đang ở chế độ API nhưng thiếu thông tin."""
        if not hasattr(self, "combo_stt_api_provider"):
            return True
        is_api = self._stt_source_mode() == "api"
        current = {
            "provider": self._selected_stt_api_provider(),
            "base_url": self.txt_stt_api_url.text().strip(),
            "model_name": self.txt_stt_api_model.text().strip(),
            "api_key": self.txt_stt_api_key.text().strip(),
            "stt_source": "api" if is_api else "local",
        }
        if getattr(self, "_stt_api_loaded_config", None) == current:
            if not is_api:
                return True
            preset = stt_api.get_stt_api_provider(current["provider"])
            if not (preset.get("requires_key") and not current["api_key"]):
                return True
        if not is_api and not current["api_key"] and stt_api.get_stt_api_provider(current["provider"]).get("requires_key"):
            # Nếu từng bật API trước đó và nay chuyển về Local, vẫn lưu stt_source="local" nếu key đã trống hay giữ nguyên
            if (getattr(self, "_stt_api_loaded_config", None) or {}).get("stt_source", "local") == "local":
                return True
        try:
            saved = stt_api.save_stt_api_config(
                self._stt_config_base_dir(),
                provider_id=current["provider"],
                base_url=current["base_url"],
                model_name=current["model_name"],
                api_key=current["api_key"],
                stt_source=current["stt_source"],
            )
        except Exception as ex:
            self._set_stt_api_status(f"⚠ {ex}", tone="error")
            return False
        self._saved_stt_source = str(saved.get("stt_source", current["stt_source"]))
        self._stt_api_loaded_config = {
            "provider": str(saved.get("provider", current["provider"])),
            "base_url": str(saved.get("base_url", current["base_url"])),
            "model_name": str(saved.get("model_name", current["model_name"])),
            "api_key": str(saved.get("api_key", current["api_key"])),
            "stt_source": self._saved_stt_source,
        }
        return True

    def _sync_stt_source_rows(self) -> None:
        is_api = self._stt_source_mode() == "api"
        for row, div in getattr(self, "_stt_local_rows", []):
            self._set_row_visible(row, div, not is_api)
        if getattr(self, "lbl_stt_model_info", None) is not None:
            self.lbl_stt_model_info.setVisible(not is_api)
        if not is_api:
            for row, div in getattr(self, "_stt_api_rows", []):
                self._set_row_visible(row, div, False)
        else:
            preset = stt_api.get_stt_api_provider(self._selected_stt_api_provider())
            show_url = bool(preset.get("show_url", False))
            show_key = bool(preset.get("requires_key", True)) or preset.get("id") == "custom"
            self._set_row_visible(*self._stt_api_provider_row, True)
            self._set_row_visible(*self._stt_api_url_row, show_url)
            self._set_row_visible(*self._stt_api_model_row, True)
            self._set_row_visible(*self._stt_api_key_row, show_key)
            self._set_row_visible(*self._stt_api_test_row, True)
        if getattr(self, "lbl_stt_api_hint", None) is not None:
            self.lbl_stt_api_hint.setVisible(is_api)
        if getattr(self, "lbl_stt_api_status", None) is not None:
            self.lbl_stt_api_status.setVisible(is_api and bool(self.lbl_stt_api_status.text().strip()))

    def _active_capabilities(self):
        if self._stt_source_mode() == "api":
            return mm.capabilities_for_selection(f"api:{self._selected_stt_api_provider()}", self.available_models)
        data = str(self.combo_models.currentData() or "")
        return mm.capabilities_for_selection(data, self.available_models)

    @staticmethod
    def _set_row_visible(row: QWidget | None, div: QFrame | None, visible: bool) -> None:
        if row is not None:
            row.setVisible(visible)
        if div is not None:
            div.setVisible(visible)

    def _sync_all_constraints(self):
        if self._is_syncing_constraints or not hasattr(self, "combo_device"):
            return
        self._is_syncing_constraints = True
        try:
            self._sync_stt_source_rows()
            caps = self._active_capabilities()
            bundle = self.vm.evaluate_constraints(
                device_label=self.combo_device.currentText(),
                break_mode_label="Ngắt tự nhiên",
                checked_formats=["srt"],
                is_vad_active=self.sec_vad.is_checked(),
                is_temp_fallback_active=self.chk_temp_fallback.isChecked(),
                is_without_ts_checked=False,
                current_compute=self.combo_compute.currentText()
            )

            curr_c = self.combo_compute.currentText()
            self.combo_compute.blockSignals(True)
            self.combo_compute.clear()
            self.combo_compute.addItems(bundle.compute_options)
            if curr_c in bundle.compute_options:
                self.combo_compute.setCurrentText(curr_c)
            else:
                self.combo_compute.setCurrentText(bundle.default_compute)
            self.combo_compute.blockSignals(False)

            show_threads = caps.always_uses_cpu_threads or (caps.supports_gpu_acceleration and bundle.show_cpu_threads)
            show_dev = caps.supports_gpu_acceleration
            show_cmp = caps.supports_compute_type
            self._set_row_visible(getattr(self, "_row_device", None), getattr(self, "_div_device", None), show_dev)
            self._set_row_visible(
                getattr(self, "_row_compute", None),
                getattr(self, "_div_compute", None),
                show_cmp and show_dev,
            )
            if getattr(self, "_row_compute", None) is not None and not show_dev:
                self._row_compute.setVisible(show_cmp)
            self._set_row_visible(
                getattr(self, "_row_cpu_threads", None),
                getattr(self, "_div_cpu_threads", None),
                show_threads,
            )
            if getattr(self, "_div_cpu_threads", None) is not None:
                self._div_cpu_threads.setVisible(show_threads and (show_dev or show_cmp))
            if getattr(self, "sec_hw", None) is not None:
                self.sec_hw.setVisible(caps.supports_gpu_acceleration or caps.supports_compute_type or show_threads)

            self.spin_threads.setEnabled(caps.always_uses_cpu_threads or bundle.cpu_threads_enabled)
            self.spin_threads.setToolTip(
                "Số nhân CPU chạy ONNX Runtime (tối ưu theo nhân vật lý)."
                if caps.always_uses_cpu_threads
                else bundle.cpu_threads_tooltip
            )

            if getattr(self, "sec_dec", None) is not None:
                self.sec_dec.setVisible(caps.supports_beam_decoding)
            if getattr(self, "sec_prompt", None) is not None:
                self.sec_prompt.setVisible(caps.supports_initial_prompt)

            self.spin_hallucination.blockSignals(True)
            if bundle.hallucination_forced_val is not None:
                self.spin_hallucination.setValue(bundle.hallucination_forced_val)
            self.spin_hallucination.setEnabled(bundle.hallucination_enabled)
            self.spin_hallucination.setToolTip(bundle.hallucination_tooltip)
            self.spin_hallucination.blockSignals(False)

            self.spin_temp.setEnabled(bundle.temperature_enabled)
            self.spin_temp.setToolTip(bundle.temperature_tooltip)

            if not bundle.condition_prev_enabled and self.chk_condition_prev.isChecked():
                self.chk_condition_prev.setChecked(False)
            self.chk_condition_prev.setEnabled(bundle.condition_prev_enabled)
            self.chk_condition_prev.setToolTip(bundle.condition_prev_tooltip)

        finally:
            self._is_syncing_constraints = False
        self._update_stt_model_info()

    def _update_stt_model_info(self) -> None:
        if not hasattr(self, "lbl_stt_model_info"):
            return
        data = str(self.combo_models.currentData() or "")
        info = mm.describe_stt_selection(data, self.available_models, models_dir=self._resolve_models_dir())
        caps = info["capabilities"]
        mode_note = (
            "Tự động dùng VAD chia đoạn thoại · Hậu căn chỉnh MMS"
            if caps.needs_vad_chunking
            else "Hỗ trợ Beam Search, dò ngôn ngữ tự động & gợi ý từ khóa"
        )
        lines = [
            f"{info['summary']}" if info.get("summary") else "",
            f"• Chuẩn chạy: {info['runtime']}  |  Ngôn ngữ: {info['languages']}",
            f"• Dung lượng: {info['size']}  |  Trạng thái: {info['status']}  |  {mode_note}",
        ]
        full_text = "\n".join(line for line in lines if line)
        self.lbl_stt_model_info.setText(full_text)
        self.combo_models.setToolTip(f"{info['title']}\n{full_text}")

    def set_running_state(self, is_running: bool):
        self.content_widget.setEnabled(not is_running)

    def _on_preset_list_updated(self, names: list, active_name: str):
        self.combo_presets.blockSignals(True)
        self.combo_presets.clear()
        self.combo_presets.addItems(names)
        if active_name and active_name in names:
            self.combo_presets.setCurrentText(active_name)
        self.combo_presets.blockSignals(False)
        self._on_preset_selected()

    def _on_preset_selected(self):
        name = self.combo_presets.currentText().strip()
        parsed = self.vm.select_preset(name)
        if parsed:
            self._apply_parsed_config_to_ui(parsed)

    def _save_new_preset(self):
        from src.ui.components.inline_card import NameForm
        form = NameForm("Lưu mẫu cấu hình", "Tên mẫu cấu hình mới:", ok_text="Lưu")
        self.inline_card.present(form, on_accept=lambda f: self.vm.save_new_preset(f.value(), self.get_config()))

    def _update_selected_preset(self):
        name = self.combo_presets.currentText().strip()
        if not name:
            return
        if QMessageBox.question(
            self, "Xác nhận ghi đè", f"Bạn có chắc chắn muốn ghi đè các thông số hiện tại vào mẫu '{name}'?"
        ) == QMessageBox.Yes:
            self.vm.update_selected_preset(name, self.get_config())

    def _delete_selected_preset(self):
        name = self.combo_presets.currentText().strip()
        if not name:
            return
        if QMessageBox.question(
            self, "Xác nhận xóa", f"Bạn có chắc chắn muốn xóa mẫu cấu hình '{name}'?"
        ) == QMessageBox.Yes:
            if self.vm.delete_selected_preset(name):
                if self.combo_presets.count() > 0:
                    self._on_preset_selected()

    def closeEvent(self, event):
        self._cleanup_signals()
        super().closeEvent(event)

    def _cleanup_signals(self) -> None:
        for btn in (getattr(self, "btn_model_download", None), getattr(self, "btn_vad_download", None)):
            if btn is not None:
                btn.cancel()

    def _stt_catalog_spec(self, mid: str | None = None) -> dict:
        return mm.get_stt_model_spec(mid)

    def _stt_missing_bytes(self, mid: str | None = None) -> int:
        return mm.stt_model_missing_bytes(mid, models_dir=self._resolve_models_dir())

    def _stt_download(self, cb, ev, model_id: str | None = None) -> str:
        return mm.download_stt_model(cb, ev, model_id=model_id, models_dir=self._resolve_models_dir())

    @staticmethod
    def _stt_resolve_id(mid: str | None = None) -> str:
        return mm.get_stt_model_spec(mid)["id"]

    def _vad_catalog_spec(self, vid: str | None = None) -> dict:
        return mm.get_vad_model_spec(vid)

    def _vad_missing_bytes(self, vid: str | None = None) -> int:
        return mm.vad_model_missing_bytes(vid, models_dir=self._resolve_models_dir())

    def _vad_download(self, cb, ev, model_id: str | None = None) -> str:
        return mm.download_vad_model(cb, ev, model_id=model_id, models_dir=self._resolve_models_dir())

    @staticmethod
    def _vad_resolve_id(vid: str | None = None) -> str:
        return mm.get_vad_model_spec(vid)["id"]

    @staticmethod
    def _resolve_models_dir() -> str:
        from src.core.system_settings import SystemSettingsManager
        from src.core.types import RuntimePaths
        return getattr(SystemSettingsManager().settings, "models_dir", "") or RuntimePaths.detect().model_dir

    @staticmethod
    def _catalog_spec_for_raw_key(raw_key: str) -> dict | None:
        low = (raw_key or "").strip().lower()
        for spec in mm.list_builtin_stt_models():
            if spec["raw_key"].lower() == low:
                return spec
        return None

    def _family_for_item_data(self, data: str | None) -> str | None:
        if not data:
            return None
        if data.startswith("catalog:"):
            return mm.get_stt_model_spec(data.split(":", 1)[1]).get("family", "whisper")
        spec = self._catalog_spec_for_raw_key(data)
        if spec is not None:
            return spec.get("family", "whisper")
        return mm.classify_stt_family(data)

    def _populate_stt_families(self, select_family: str | None = None) -> None:
        prev = select_family if select_family is not None else self.combo_stt_family.currentData()
        installed_raw = list(self.available_models.keys()) if self.available_models else []
        has_custom = any(mm.classify_stt_family(k) == "custom" for k in installed_raw)

        self.combo_stt_family.blockSignals(True)
        self.combo_stt_family.clear()
        for fam_id, fam_label in mm.STT_FAMILIES:
            self.combo_stt_family.addItem(fam_label, fam_id)
        if has_custom:
            self.combo_stt_family.addItem("Mô hình tùy chỉnh (Trên máy)", "custom")

        target_fam = prev
        if not target_fam or self.combo_stt_family.findData(target_fam) < 0:
            target_fam = mm.classify_stt_family(installed_raw[0]) if installed_raw else "whisper"
        idx = self.combo_stt_family.findData(target_fam)
        if idx >= 0:
            self.combo_stt_family.setCurrentIndex(idx)
        self.combo_stt_family.blockSignals(False)

    def _on_stt_family_changed(self) -> None:
        self._populate_stt_models()

    def _populate_stt_models(self, select_data: str | None = None) -> None:
        if select_data is not None:
            fam = self._family_for_item_data(select_data)
            if fam and self.combo_stt_family.findData(fam) >= 0 and self.combo_stt_family.currentData() != fam:
                self.combo_stt_family.blockSignals(True)
                self.combo_stt_family.setCurrentIndex(self.combo_stt_family.findData(fam))
                self.combo_stt_family.blockSignals(False)

        active_family = str(self.combo_stt_family.currentData() or "whisper")
        prev = select_data if select_data is not None else self.combo_models.currentData()
        self.combo_models.blockSignals(True)
        self.combo_models.clear()
        installed_raw = [
            k for k in (self.available_models.keys() if self.available_models else [])
            if (self._catalog_spec_for_raw_key(k) or {}).get("family", mm.classify_stt_family(k)) == active_family
        ]
        display_map = mm.ModelManager.build_display_names(installed_raw) if installed_raw else {}
        for raw_key in installed_raw:
            spec = self._catalog_spec_for_raw_key(raw_key)
            label = f"{display_map[raw_key]} · {spec['label'].split('(')[0].strip()}" if spec else display_map[raw_key]
            self.combo_models.addItem(label, raw_key)
        installed_lower = {k.lower() for k in installed_raw}
        for spec in mm.list_builtin_stt_models():
            if spec.get("family") == active_family and spec["raw_key"].lower() not in installed_lower:
                self.combo_models.addItem(f"⬇ {spec['label']}", f"catalog:{spec['id']}")
        if prev:
            idx = self.combo_models.findData(prev)
            if idx >= 0:
                self.combo_models.setCurrentIndex(idx)
        self.combo_models.blockSignals(False)
        self._on_stt_model_changed()

    def _on_stt_model_changed(self) -> None:
        data = str(self.combo_models.currentData() or "")
        if data.startswith("catalog:"):
            cid = data.split(":", 1)[1]
            self.btn_model_download.set_model_id(cid, enabled=True)
            self.btn_model_delete.setEnabled(False)
        else:
            spec = self._catalog_spec_for_raw_key(data)
            if spec is not None:
                self.btn_model_download.set_model_id(spec["id"], enabled=True)
                missing = mm.stt_model_missing_bytes(spec["id"], models_dir=self._resolve_models_dir())
                self.btn_model_delete.setEnabled(missing == 0)
            else:
                self.btn_model_download.set_model_id(None, enabled=False)
                self.btn_model_delete.setEnabled(False)
        self._sync_all_constraints()

    def _on_stt_download_state_changed(self) -> None:
        cur = str(self.combo_models.currentData() or "")
        prefer_raw = None
        if cur.startswith("catalog:"):
            spec = mm.get_stt_model_spec(cur.split(":", 1)[1])
            if mm.stt_model_missing_bytes(spec["id"], models_dir=self._resolve_models_dir()) == 0:
                prefer_raw = spec["raw_key"]
        scanned = mm.ModelManager(self._resolve_models_dir()).scan_available_models()
        self.available_models.clear()
        self.available_models.update(scanned)
        self.vm.available_models = self.available_models
        self._populate_stt_families(select_family=self._family_for_item_data(prefer_raw))
        self._populate_stt_models(select_data=prefer_raw)

    def _on_delete_stt_model(self) -> None:
        data = str(self.combo_models.currentData() or "")
        spec = self._catalog_spec_for_raw_key(data)
        if spec is None:
            return
        if not ThemedConfirmDialog.ask_confirm(
            self.window(),
            title="Xóa model STT cục bộ",
            message=f"Xóa '{spec['label']}' khỏi ổ đĩa? Có thể bấm tải lại bất kỳ lúc nào.",
            icon_name="trash",
            tone="warning",
            primary_text="Xóa",
            cancel_text="Giữ lại",
        ):
            return
        if mm.delete_stt_model(spec["id"], models_dir=self._resolve_models_dir()):
            self._on_stt_download_state_changed()

    def _on_vad_model_changed(self) -> None:
        vad_id = str(self.combo_vad_model.currentData() or mm.DEFAULT_VAD_ID)
        self.btn_vad_download.set_model_id(vad_id, enabled=True)

    def _collect_raw_ui_values(self) -> dict:
        selected_model_key = self.combo_models.currentData()
        if isinstance(selected_model_key, str) and selected_model_key.startswith("catalog:"):
            selected_model_key = ""
        if selected_model_key is None:
            selected_model_key = self.combo_models.currentText()
        return {
            "stt_source": self._stt_source_mode(),
            "stt_api_provider": self._selected_stt_api_provider(),
            "stt_api_base_url": self.txt_stt_api_url.text().strip() if hasattr(self, "txt_stt_api_url") else "",
            "stt_api_model": self.txt_stt_api_model.text().strip() if hasattr(self, "txt_stt_api_model") else "",
            "model_label": selected_model_key,
            "language": self.combo_lang.currentText(),
            "checked_formats": ["srt"],
            "break_mode": "Ngắt tự nhiên",
            "punct_split": "Bật",
            "device": self.combo_device.currentText(),
            "compute_type": self.combo_compute.currentText(),
            "cpu_threads": self.spin_threads.value(),
            "cap_mode": "Mặc định",
            "max_words": 15,
            "max_lines": 2,
            "pause_ms": 50,
            "off_start": 0,
            "off_end": 0,
            "without_ts": False,
            "add_metadata": False,
            "beam_size": self.spin_beam.value(),
            "temperature": self.spin_temp.value(),
            "temp_fallback": self.chk_temp_fallback.isChecked(),
            "hallucination_threshold": self.spin_hallucination.value(),
            "repetition_penalty": self.spin_penalty.value(),
            "no_repeat_ngram_size": self.spin_ngram.value(),
            "condition_on_previous_text": self.chk_condition_prev.isChecked(),
            "audio_normalization": True,
            "vad_enabled": self.sec_vad.is_checked(),
            "vad_model_label": self.combo_vad_model.currentText(),
            "vad_threshold": self.spin_vad_threshold.value(),
            "vad_silence_ms": self.spin_vad_silence.value(),
            "speech_pad_ms": self.spin_vad_pad.value(),
            "forced_alignment": bool(
                getattr(self, "_mms_default_enabled", None)
                if getattr(self, "_mms_default_enabled", None) is not None
                else self._read_mms_setting()
            ),
            "initial_prompt": self.entry_prompt.text()
        }

    @staticmethod
    def _read_mms_setting() -> bool:
        from src.core.system_settings import SystemSettingsManager
        rc = getattr(SystemSettingsManager().settings, "rechunk_config", None) or {}
        return bool(rc.get("use_mms_align", True))

    def get_config(self) -> dict:
        return self.vm.build_processing_config(self._collect_raw_ui_values())

    def _apply_parsed_config_to_ui(self, p: dict):
        self._is_syncing_constraints = True
        try:
            stt_source = str(p.get("stt_source") or "local").strip().lower()
            if hasattr(self, "seg_stt_source"):
                self.seg_stt_source.group.blockSignals(True)
                self.seg_stt_source.group.button(1 if stt_source == "api" else 0).setChecked(True)
                self.seg_stt_source.group.blockSignals(False)
            if p.get("stt_api_provider") and hasattr(self, "combo_stt_api_provider"):
                pid_idx = self.combo_stt_api_provider.findData(str(p["stt_api_provider"]).strip().lower())
                if pid_idx >= 0:
                    self.combo_stt_api_provider.blockSignals(True)
                    self.combo_stt_api_provider.setCurrentIndex(pid_idx)
                    self.combo_stt_api_provider.blockSignals(False)
                    self._update_stt_api_hint(str(p["stt_api_provider"]).strip().lower())
            if p.get("stt_api_base_url") and hasattr(self, "txt_stt_api_url"):
                self.txt_stt_api_url.setText(str(p["stt_api_base_url"]))
            if p.get("stt_api_model") and hasattr(self, "txt_stt_api_model"):
                self.txt_stt_api_model.setText(str(p["stt_api_model"]))
            target_model = p.get("model_label")
            if target_model:
                fam = self._family_for_item_data(target_model)
                if fam and self.combo_stt_family.findData(fam) >= 0:
                    self._populate_stt_families(select_family=fam)
                    self._populate_stt_models(select_data=target_model)
                idx_m = self.combo_models.findData(target_model)
                if idx_m >= 0:
                    self.combo_models.setCurrentIndex(idx_m)
                elif target_model in [self.combo_models.itemText(i) for i in range(self.combo_models.count())]:
                    self.combo_models.setCurrentText(target_model)
            if p.get("device_label"):
                self.combo_device.setCurrentText(p["device_label"])
            if p.get("compute_type"):
                self.combo_compute.setCurrentText(p["compute_type"])
            if p.get("cpu_threads") is not None:
                self.spin_threads.setValue(int(p["cpu_threads"]))
            if p.get("language_label"):
                self.combo_lang.setCurrentText(p["language_label"])

            self.spin_beam.setValue(int(p["beam_size"]))
            self.spin_temp.setValue(float(p["temperature"]))
            self.chk_temp_fallback.setChecked(bool(p["temp_fallback"]))
            self.spin_hallucination.setValue(float(p["hallucination"]))
            self.spin_penalty.setValue(float(p["repetition_penalty"]))
            self.spin_ngram.setValue(int(p["ngram"]))
            self.chk_condition_prev.setChecked(bool(p["condition_prev"]))
            self.entry_prompt.setText(str(p["prompt"]))
            self.sec_vad.set_checked(bool(p["vad_enabled"]))
            if p.get("vad_model_label") and p["vad_model_label"] in [self.combo_vad_model.itemText(i) for i in range(self.combo_vad_model.count())]:
                self.combo_vad_model.setCurrentText(p["vad_model_label"])
            self.spin_vad_threshold.setValue(float(p["vad_threshold"]))
            self.spin_vad_silence.setValue(int(p["vad_silence_ms"]))
            self.spin_vad_pad.setValue(int(p["speech_pad_ms"]))
        finally:
            self._is_syncing_constraints = False
            self._sync_all_constraints()

    def _apply_config_to_ui(self, config: dict):
        parsed = self.vm.parse_config_for_ui(config)
        self._apply_parsed_config_to_ui(parsed)

    def cancel_background_tasks(self) -> None:
        self._stt_api_probe_seq = getattr(self, "_stt_api_probe_seq", 0) + 1
        if hasattr(self, "btn_stt_api_test"):
            self.btn_stt_api_test.setEnabled(True)
            self.btn_stt_api_test.setText("Kiểm tra kết nối")
        for btn_name in ("btn_model_download", "btn_vad_download"):
            btn = getattr(self, btn_name, None)
            if btn is not None and hasattr(btn, "cancel"):
                btn.cancel()

    def closeEvent(self, event):
        self.cancel_background_tasks()
        super().closeEvent(event)
