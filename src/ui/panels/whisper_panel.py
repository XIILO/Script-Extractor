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
from src.ui.components.apple_switch import AppleSwitch, make_switch_row
from src.ui.viewmodels.whisper_config_vm import (
    WhisperConfigViewModel, DEVICE_OPTIONS
)
from src.ui.components.collapsible_section import CollapsibleSection
from src.ui.components.scrub_spinbox import ScrubSpinBox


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

        self.normalize_form_label_widths(self.content_widget)

        default_dev = "NVIDIA GPU" if self.vm.is_cuda_available else "CPU"
        self.combo_device.setCurrentText(default_dev)

        self.chk_temp_fallback.toggled.connect(self._sync_all_constraints)
        self.combo_device.currentIndexChanged.connect(self._sync_all_constraints)
        self._sync_all_constraints()

    def _bind_view_model(self):
        self.vm.preset_list_updated.connect(self._on_preset_list_updated)

    def _build_unified_config_card(self, parent: QWidget):
        # --- 1. CẤU HÌNH CƠ BẢN ---
        sec_core = CollapsibleSection("Cấu hình cơ bản", "sliders", True, card_style="datagrid")
        lay_core = self.create_form_layout()

        preset_row = QWidget()
        # Nâng trần cho Div chứa, chống QFormLayout ép lùn gây xén (clip) nút bấm
        preset_row.setMinimumHeight(32)
        preset_row.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        preset_lay = QHBoxLayout(preset_row)
        preset_lay.setContentsMargins(0, 0, 0, 0)
        preset_lay.setSpacing(6)

        self.combo_presets = QComboBox()
        self.combo_presets.currentIndexChanged.connect(self._on_preset_selected)
        preset_lay.addWidget(self.setup_control(self.combo_presets), 1)

        btn_save = QPushButton()
        btn_save.setObjectName("actionBtn")
        btn_save.setIcon(get_icon("plus", "text_secondary", 14))
        btn_save.setToolTip("Lưu thành mẫu mới")
        btn_save.setFixedSize(28, 28)
        btn_save.clicked.connect(self._save_new_preset)
        preset_lay.addWidget(btn_save)

        btn_update = QPushButton()
        btn_update.setObjectName("actionBtn")
        btn_update.setIcon(get_icon("save", "text_secondary", 14))
        btn_update.setToolTip("Ghi đè mẫu hiện tại")
        btn_update.setFixedSize(28, 28)
        btn_update.clicked.connect(self._update_selected_preset)
        preset_lay.addWidget(btn_update)

        btn_del = QPushButton()
        btn_del.setObjectName("actionBtn")
        btn_del.setIcon(get_icon("trash-2", "text_secondary", 14))
        btn_del.setToolTip("Xóa mẫu cấu hình")
        btn_del.setFixedSize(28, 28)
        btn_del.clicked.connect(self._delete_selected_preset)
        preset_lay.addWidget(btn_del)

        lay_core.addRow("Mẫu cấu hình:", preset_row)

        self.combo_models = QComboBox()
        model_labels = list(self.available_models.keys()) if self.available_models else ["Chưa tìm thấy Model"]
        self.combo_models.addItems(model_labels)
        lay_core.addRow("Mô hình AI:", self.setup_control(self.combo_models))

        self.combo_lang = QComboBox()
        self.combo_lang.addItems(list(WHISPER_LANGUAGE_OPTIONS.keys()))
        self.combo_lang.setToolTip(
            "• Tự động nhận diện: dò ngôn ngữ 1 lần ở ~30 giây đầu.\n"
            "• Tự động đa ngôn ngữ (VAD phân vùng): dùng VAD tách đoạn thoại, Whisper nhận diện từng đoạn rồi gom vùng (tốt cho nói xen kẽ ngắn).\n"
            "• Tự động đa ngôn ngữ (Whisper 30s): dò lại ngôn ngữ theo từng cửa sổ 30 giây (chế độ gốc của Whisper)."
        )
        lay_core.addRow("Ngôn ngữ gốc:", self.setup_control(self.combo_lang))

        from src.core.types import RuntimePaths
        from src.engines.ctc_aligner import CTCForcedAligner
        fa_available = CTCForcedAligner.is_available(RuntimePaths.detect().model_dir)
        self.chk_forced_alignment = AppleSwitch()
        self.chk_forced_alignment.setChecked(False)
        if fa_available:
            fa_desc = "Căn chỉnh mốc từng từ chính xác (~15–25ms) bằng MMS-300M ONNX (Đã sẵn sàng, +~15–20s/phút CPU)."
        else:
            self.chk_forced_alignment.setEnabled(False)
            fa_desc = "Căn chỉnh mốc từng từ bằng MMS-300M ONNX (Chưa tìm thấy model tại models/aligner/mms_fa)."
        lay_core.addRow(make_switch_row("Forced Alignment (MMS):", fa_desc, self.chk_forced_alignment))

        # Dời mốc thời gian đầu/cuối của mỗi khối phụ đề (ms). Âm = sớm hơn, dương = muộn hơn.
        _off_start = PARAM_BOUNDARIES["off_start"]
        _off_end = PARAM_BOUNDARIES["off_end"]
        self.spin_off_start = ScrubSpinBox()
        self.spin_off_start.setRange(int(_off_start.min_val * 1000), int(_off_start.max_val * 1000))
        self.spin_off_start.setSingleStep(10)
        self.spin_off_start.setSuffix(" ms")
        self.spin_off_start.setSpecialValueText("0 ms")
        self.spin_off_start.setValue(int(round(_off_start.default_val * 1000)))
        self.spin_off_start.setFixedWidth(96)
        self.spin_off_start.setToolTip(
            "Cộng vào mốc bắt đầu của mọi khối phụ đề sau khi tạo.\n"
            "Âm = hiện sớm hơn, dương = hiện muộn hơn (ví dụ −40 ms khi phụ đề hiện chậm hơn tiếng)."
        )
        lay_core.addRow("Dời điểm bắt đầu:", self.setup_control(self.spin_off_start))

        self.spin_off_end = ScrubSpinBox()
        self.spin_off_end.setRange(int(_off_end.min_val * 1000), int(_off_end.max_val * 1000))
        self.spin_off_end.setSingleStep(10)
        self.spin_off_end.setSuffix(" ms")
        self.spin_off_end.setSpecialValueText("0 ms")
        self.spin_off_end.setValue(int(round(_off_end.default_val * 1000)))
        self.spin_off_end.setFixedWidth(96)
        self.spin_off_end.setToolTip(
            "Cộng vào mốc kết thúc của mọi khối phụ đề sau khi tạo.\n"
            "Dương = giữ lâu hơn, âm = tắt sớm hơn (ví dụ +120 ms khi phụ đề tắt trước khi hết câu)."
        )
        lay_core.addRow("Dời điểm kết thúc:", self.setup_control(self.spin_off_end))

        sec_core.set_content_layout(lay_core)
        self.layout_content.addWidget(sec_core)

        # --- 2. PHẦN CỨNG VÀ LUỒNG TÍNH TOÁN ---
        sec_hw = CollapsibleSection("Phần cứng và Hệ thống", "cpu", True, card_style="datagrid")
        hw_lay = self.create_form_layout()

        self.combo_device = QComboBox()
        self.combo_device.addItems(list(DEVICE_OPTIONS.keys()))
        hw_lay.addRow("Thiết bị:", self.setup_control(self.combo_device))

        self.combo_compute = QComboBox()
        hw_lay.addRow("Kiểu số học:", self.setup_control(self.combo_compute))

        b_threads = PARAM_BOUNDARIES["cpu_threads"]
        self.spin_threads = QSpinBox()
        self.spin_threads.setRange(int(b_threads.min_val), self.vm.cpu_logical_cores)
        self.spin_threads.setValue(self.vm.cpu_physical_cores)
        hw_lay.addRow("Luồng CPU:", self.setup_control(self.spin_threads))

        sec_hw.set_content_layout(hw_lay)
        self.layout_content.addWidget(sec_hw)

        # --- 3. LỌC GIỌNG NÓI (VAD) ---
        # VAD bên trong Whisper: bỏ đoạn không có tiếng người trước khi nhận dạng (nhanh hơn, ít "ảo giác").
        # Chỉ có ở đây: trước kia tham số bị chép ngầm từ trang Âm thanh nên người dùng không biết mình đổi model.
        # Công tắc ở đầu khối (không đặt ở Cài đặt hệ thống để khỏi lặp như trước). Tắt khi VAD nuốt giọng nhỏ,
        # chữ đầu câu, hay lời hát lẫn nhạc; khi tắt, "Ngưỡng ảo giác" ở khối Thuật toán giải mã là lớp chặn câu bịa chính
        self.sec_vad = CollapsibleSection("Lọc giọng nói (VAD)", "volume_2", False, card_style="datagrid", has_switch=True, is_enabled=False)
        vad_lay = self.create_form_layout()

        self.combo_vad_model = QComboBox()
        for label in VAD_MODELS.keys():
            self.combo_vad_model.addItem(label)
        self.combo_vad_model.setToolTip(
            "FireRedVAD (ONNX ~2.4 MB): tách thoại chính xác cao kể cả khi có nhạc nền / tạp âm, tự tải ở lần đầu sử dụng."
        )
        vad_lay.addRow("Mô hình VAD:", self.setup_control(self.combo_vad_model))

        self.spin_vad_threshold = QDoubleSpinBox()
        self.spin_vad_threshold.setRange(0.10, 0.95)
        self.spin_vad_threshold.setSingleStep(0.05)
        self.spin_vad_threshold.setDecimals(2)
        self.spin_vad_threshold.setValue(0.50)
        self.spin_vad_threshold.setToolTip("Càng cao càng khắt khe khi hậu kiểm: chữ ngoài vùng tiếng người chỉ bị xóa khi Whisper cũng không chắc hoặc đó là im lặng thật")
        vad_lay.addRow("Độ nhạy:", self.setup_control(self.spin_vad_threshold))

        self.spin_vad_silence = QSpinBox()
        self.spin_vad_silence.setRange(100, 3000)
        self.spin_vad_silence.setSingleStep(50)
        self.spin_vad_silence.setSuffix(" ms")
        self.spin_vad_silence.setValue(120)
        self.spin_vad_silence.setToolTip("Im lặng dài hơn mức này mới tách thành đoạn riêng")
        vad_lay.addRow("Khoảng lặng:", self.setup_control(self.spin_vad_silence))

        self.spin_vad_pad = QSpinBox()
        self.spin_vad_pad.setRange(0, 1000)
        self.spin_vad_pad.setSingleStep(50)
        self.spin_vad_pad.setSuffix(" ms")
        self.spin_vad_pad.setValue(300)
        self.spin_vad_pad.setToolTip("Giữ thêm trước/sau mỗi đoạn để không mất chữ đầu/cuối câu")
        vad_lay.addRow("Đệm giọng:", self.setup_control(self.spin_vad_pad))

        self.sec_vad.set_content_layout(vad_lay)
        self.layout_content.addWidget(self.sec_vad)

        # --- 4. THUẬT TOÁN GIẢI MÃ ---
        sec_dec = CollapsibleSection("Thuật toán giải mã", "cpu", False, card_style="datagrid")
        d_lay = self.create_form_layout()

        b_beam = PARAM_BOUNDARIES["beam_size"]
        self.spin_beam = QSpinBox()
        self.spin_beam.setRange(int(b_beam.min_val), int(b_beam.max_val))
        self.spin_beam.setSingleStep(int(b_beam.step))
        self.spin_beam.setValue(int(b_beam.default_val))
        d_lay.addRow("Độ rẽ nhánh:", self.setup_control(self.spin_beam))

        b_temp = PARAM_BOUNDARIES["temperature"]
        self.spin_temp = QDoubleSpinBox()
        self.spin_temp.setRange(float(b_temp.min_val), float(b_temp.max_val))
        self.spin_temp.setSingleStep(float(b_temp.step))
        self.spin_temp.setValue(float(b_temp.default_val))
        d_lay.addRow("Nhiệt độ:", self.setup_control(self.spin_temp))

        self.chk_temp_fallback = AppleSwitch()
        self.chk_temp_fallback.setChecked(True)
        d_lay.addRow(make_switch_row("Dự phòng nhiệt độ:", "Tự động thử các mức nhiệt độ cao hơn khi gặp đoạn khó giải mã", self.chk_temp_fallback))

        b_halluc = PARAM_BOUNDARIES["hallucination"]
        self.spin_hallucination = QDoubleSpinBox()
        self.spin_hallucination.setRange(float(b_halluc.min_val), float(b_halluc.max_val))
        self.spin_hallucination.setSingleStep(float(b_halluc.step))
        self.spin_hallucination.setValue(float(b_halluc.default_val))
        self.spin_hallucination.setSpecialValueText("Tắt")
        d_lay.addRow("Ngưỡng ảo giác:", self.setup_control(self.spin_hallucination))

        b_pen = PARAM_BOUNDARIES["repetition_penalty"]
        self.spin_penalty = QDoubleSpinBox()
        self.spin_penalty.setRange(float(b_pen.min_val), float(b_pen.max_val))
        self.spin_penalty.setSingleStep(float(b_pen.step))
        self.spin_penalty.setValue(float(b_pen.default_val))
        d_lay.addRow("Phạt lặp từ:", self.setup_control(self.spin_penalty))

        b_ngram = PARAM_BOUNDARIES["ngram"]
        self.spin_ngram = QSpinBox()
        self.spin_ngram.setRange(int(b_ngram.min_val), int(b_ngram.max_val))
        self.spin_ngram.setSingleStep(int(b_ngram.step))
        self.spin_ngram.setValue(int(b_ngram.default_val))
        d_lay.addRow("Cấm từ lặp:", self.setup_control(self.spin_ngram))

        self.chk_condition_prev = AppleSwitch()
        self.chk_condition_prev.setChecked(False)
        d_lay.addRow(make_switch_row("Nhớ ngữ cảnh câu trước:", "Sử dụng kết quả câu trước làm ngữ cảnh hỗ trợ câu tiếp theo", self.chk_condition_prev))

        sec_dec.set_content_layout(d_lay)
        self.layout_content.addWidget(sec_dec)

        # --- 5. GỢI Ý TỪ KHÓA ---
        sec_prompt = CollapsibleSection("Gợi ý & Tùy chỉnh Context", "feather", False, card_style="datagrid")
        p_lay = self.create_form_layout()

        self.entry_prompt = QLineEdit()
        self.entry_prompt.setPlaceholderText("Từ viết tắt, tên riêng, thuật ngữ...")
        p_lay.addRow("Gợi ý từ khóa:", self.setup_control(self.entry_prompt))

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

            hw_lay = self.spin_threads.parentWidget().layout()
            if hw_lay:
                hw_lay.setRowVisible(self.spin_threads, bundle.show_cpu_threads)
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
