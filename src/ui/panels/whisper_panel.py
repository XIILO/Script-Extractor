# -*- coding: utf-8 -*-
from src.ui.icons import get_icon
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QFormLayout, QFrame,
    QLabel, QComboBox, QSpinBox, QDoubleSpinBox, QLineEdit,
    QCheckBox, QPushButton, QScrollArea, QMessageBox,
    QSizePolicy
)
from PySide6.QtCore import Qt

from .base_panel import BaseConfigPanel
from src.core.types import WHISPER_LANGUAGE_OPTIONS, BREAK_MODES, VAD_MODELS
from src.core.config_rules import PARAM_BOUNDARIES
from src.ui import design_tokens as T
from src.ui.components.apple_switch import AppleSwitch
from src.ui.viewmodels.whisper_config_vm import (
    WhisperConfigViewModel, DEVICE_OPTIONS
)
from src.ui.components.collapsible_section import CollapsibleSection
from src.ui.components.scrub_spinbox import ScrubSpinBox

# Kích thước chuẩn chung cho toàn bộ control cột phải trong tab Cấu hình AI (thẳng hàng với Thư mục model)
AI_CONTROL_W = 260
AI_CONTROL_H = 32


class WhisperPanel(BaseConfigPanel):
    """
    Component Bảng Cấu hình Whisper - Chuẩn Passive View & DRY:
    - Nền trắng tinh khiết (#FFFFFF) đồng bộ 100% với Datagrid View.
    - Scoped Object Names ngăn ngừa ô nhiễm CSS cascade lên các ô toolbox nhập liệu.
    - Áp dụng cấu trúc card phẳng Datagrid-Style: Border top trục hoành kéo dài match độ rộng div cha.
    """
    def __init__(self, parent=None, base_dir: str | None = None, available_models: dict = None):
        super().__init__(parent)
        self.base_dir = base_dir
        self.available_models = available_models or {}
        self._is_syncing_constraints = False

        self.vm = WhisperConfigViewModel(
            base_dir=self.base_dir, available_models=self.available_models, parent=self
        )

        self._build_ui()
        self._bind_view_model()
        self.vm.refresh_presets()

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
        self.scroll_area.setObjectName("whisperScrollArea")
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QScrollArea.NoFrame)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll_area.setStyleSheet("QWidget#qt_scrollarea_viewport { border-bottom-left-radius: 8px; border-bottom-right-radius: 8px; }")

        self.content_widget = QWidget()
        self.content_widget.setObjectName("scrollContent")
        # Dọc Minimum: trang dài hơn khung nhìn thì cuộn, không nén nội dung làm nhãn tự xuống dòng bị cắt chữ
        self.content_widget.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Minimum)

        self.layout_content = QVBoxLayout(self.content_widget)
        # Triệt tiêu khoảng cách ngoài để border top trục hoành trải dài khớp hoàn toàn mép ngang của container cha
        self.layout_content.setSpacing(0)
        self.layout_content.setContentsMargins(0, 0, 0, 16)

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
        sec_core = CollapsibleSection("Cấu hình cơ bản", "sliders", True, card_style="datagrid")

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

        self.combo_models = QComboBox()
        model_labels = list(self.available_models.keys()) if self.available_models else ["Chưa tìm thấy Model"]
        self.combo_models.addItems(model_labels)
        self._size_control(self.combo_models)

        self.combo_lang = QComboBox()
        self.combo_lang.addItems(list(WHISPER_LANGUAGE_OPTIONS.keys()))
        self.combo_lang.setToolTip(
            "• Tự động nhận diện: dò ngôn ngữ 1 lần ở ~30 giây đầu.\n"
            "• Tự động đa ngôn ngữ (VAD phân vùng): tách đoạn thoại rồi gom vùng.\n"
            "• Tự động đa ngôn ngữ (Whisper 30s): dò lại theo từng cửa sổ 30 giây."
        )
        self._size_control(self.combo_lang)

        from src.core.types import RuntimePaths
        from src.engines.ctc_aligner import CTCForcedAligner
        fa_available = CTCForcedAligner.is_available(RuntimePaths.detect().model_dir)
        self.chk_forced_alignment = AppleSwitch()
        self.chk_forced_alignment.setChecked(False)
        if fa_available:
            fa_desc = "Căn chỉnh mốc từng từ (~15–25ms) bằng MMS-300M ONNX."
        else:
            self.chk_forced_alignment.setEnabled(False)
            fa_desc = "Chưa có model MMS-300M tại models/aligner/mms_fa."

        _off_start = PARAM_BOUNDARIES["off_start"]
        _off_end = PARAM_BOUNDARIES["off_end"]
        self.spin_off_start = ScrubSpinBox()
        self.spin_off_start.setRange(int(_off_start.min_val * 1000), int(_off_start.max_val * 1000))
        self.spin_off_start.setSingleStep(10)
        self.spin_off_start.setSuffix(" ms")
        self.spin_off_start.setSpecialValueText("0 ms")
        self.spin_off_start.setValue(int(round(_off_start.default_val * 1000)))
        self.spin_off_start.setToolTip("Cộng vào mốc bắt đầu (âm = sớm hơn, dương = muộn hơn).")
        self._size_control(self.spin_off_start)

        self.spin_off_end = ScrubSpinBox()
        self.spin_off_end.setRange(int(_off_end.min_val * 1000), int(_off_end.max_val * 1000))
        self.spin_off_end.setSingleStep(10)
        self.spin_off_end.setSuffix(" ms")
        self.spin_off_end.setSpecialValueText("0 ms")
        self.spin_off_end.setValue(int(round(_off_end.default_val * 1000)))
        self.spin_off_end.setToolTip("Cộng vào mốc kết thúc (dương = giữ lâu hơn, âm = tắt sớm hơn).")
        self._size_control(self.spin_off_end)

        lay_core, _ = self._build_section_rows([
            ("Mẫu cấu hình", "Lưu và chuyển nhanh các bộ thông số.", preset_row),
            ("Mô hình AI", "Model lớn cho độ chính xác cao hơn.", self.combo_models),
            ("Ngôn ngữ gốc", "Chọn cố định hoặc tự nhận diện đa ngôn ngữ.", self.combo_lang),
            ("Forced Alignment (MMS)", fa_desc, self.chk_forced_alignment),
            ("Dời điểm bắt đầu", "Dịch mốc đầu mọi khối phụ đề (ms).", self.spin_off_start),
            ("Dời điểm kết thúc", "Dịch mốc cuối mọi khối phụ đề (ms).", self.spin_off_end),
        ])
        sec_core.set_content_layout(lay_core)
        self.layout_content.addWidget(sec_core)

        # --- 2. PHẦN CỨNG VÀ LUỒNG TÍNH TOÁN ---
        sec_hw = CollapsibleSection("Phần cứng và Hệ thống", "cpu", True, card_style="datagrid")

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
        self._row_cpu_threads, self._div_cpu_threads = hw_built[2]
        sec_hw.set_content_layout(hw_lay)
        self.layout_content.addWidget(sec_hw)

        # --- 3. LỌC GIỌNG NÓI (VAD) ---
        self.sec_vad = CollapsibleSection("Lọc giọng nói (VAD)", "volume_2", False, card_style="datagrid", has_switch=True, is_enabled=False)

        self.combo_vad_model = QComboBox()
        for label in VAD_MODELS.keys():
            self.combo_vad_model.addItem(label)
        self.combo_vad_model.setToolTip("FireRedVAD (ONNX ~2.4 MB): tách thoại chính xác cao kể cả khi có nhạc nền.")
        self._size_control(self.combo_vad_model)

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

        vad_lay, _ = self._build_section_rows([
            ("Mô hình VAD", "Bộ lọc tách đoạn có tiếng người.", self.combo_vad_model),
            ("Độ nhạy lọc", "Ngưỡng xác suất nhận diện giọng nói.", self.spin_vad_threshold),
            ("Khoảng lặng tối thiểu", "Im lặng dài hơn mức này mới tách đoạn.", self.spin_vad_silence),
            ("Đệm đầu / cuối", "Giữ thêm mép câu để tránh mất chữ.", self.spin_vad_pad),
        ])
        self.sec_vad.set_content_layout(vad_lay)
        self.layout_content.addWidget(self.sec_vad)

        # --- 4. THUẬT TOÁN GIẢI MÃ ---
        sec_dec = CollapsibleSection("Thuật toán giải mã", "cpu", False, card_style="datagrid")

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
        sec_dec.set_content_layout(d_lay)
        self.layout_content.addWidget(sec_dec)

        # --- 5. GỢI Ý TỪ KHÓA ---
        sec_prompt = CollapsibleSection("Gợi ý & Tùy chỉnh Context", "feather", False, card_style="datagrid")

        self.entry_prompt = QLineEdit()
        self.entry_prompt.setPlaceholderText("Từ viết tắt, tên riêng, thuật ngữ...")
        self._size_control(self.entry_prompt)

        p_lay, _ = self._build_section_rows([
            ("Gợi ý từ khóa", "Tên riêng hoặc thuật ngữ giúp AI đọc chuẩn hơn.", self.entry_prompt),
        ])
        sec_prompt.set_content_layout(p_lay)
        self.layout_content.addWidget(sec_prompt)

    def _sync_all_constraints(self):
        if self._is_syncing_constraints:
            return
        self._is_syncing_constraints = True
        try:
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

            if getattr(self, "_row_cpu_threads", None) is not None:
                self._row_cpu_threads.setVisible(bundle.show_cpu_threads)
            if getattr(self, "_div_cpu_threads", None) is not None:
                self._div_cpu_threads.setVisible(bundle.show_cpu_threads)
            self.spin_threads.setEnabled(bundle.cpu_threads_enabled)
            self.spin_threads.setToolTip(bundle.cpu_threads_tooltip)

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

    def _collect_raw_ui_values(self) -> dict:
        return {
            "model_label": self.combo_models.currentText(),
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
            "off_start": self.spin_off_start.value(),
            "off_end": self.spin_off_end.value(),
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
            "forced_alignment": self.chk_forced_alignment.isChecked(),
            "initial_prompt": self.entry_prompt.text()
        }

    def get_config(self) -> dict:
        return self.vm.build_processing_config(self._collect_raw_ui_values())

    def _apply_parsed_config_to_ui(self, p: dict):
        self._is_syncing_constraints = True
        try:
            if p.get("model_label") and p["model_label"] in [self.combo_models.itemText(i) for i in range(self.combo_models.count())]:
                self.combo_models.setCurrentText(p["model_label"])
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
            self.chk_forced_alignment.setChecked(bool(p.get("forced_alignment", False)))
            self.spin_off_start.setValue(int(p.get("off_start", 0)))
            self.spin_off_end.setValue(int(p.get("off_end", 0)))
        finally:
            self._is_syncing_constraints = False
            self._sync_all_constraints()

    def _apply_config_to_ui(self, config: dict):
        parsed = self.vm.parse_config_for_ui(config)
        self._apply_parsed_config_to_ui(parsed)
