# -*- coding: utf-8 -*-
import os
from PySide6.QtCore import Qt, QTimer, Signal, QEvent
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QGroupBox, QFormLayout, QSpinBox, QDoubleSpinBox, QComboBox, QFrame,
    QSizePolicy
)
from src.ui.icons import get_icon
from src.core.logger import logger
from src.core.event_bus import event_bus
from src.audio.audio_engine import AudioEngine, get_accurate_audio_duration_ms

VAD_PRESETS = {
    "Mặc định (Khuyên dùng)": {
        "vad_threshold": 0.50,
        "min_silence_ms": 400,
        "speech_pad_ms": 150,
        "offset_start_ms": 50,
        "offset_end_ms": 100,
    },
    "Nói nhanh / Shorts / Reels": {
        "vad_threshold": 0.45,
        "min_silence_ms": 250,
        "speech_pad_ms": 100,
        "offset_start_ms": 40,
        "offset_end_ms": 80,
    },
    "Tự nhiên / YouTube / Phỏng vấn": {
        "vad_threshold": 0.50,
        "min_silence_ms": 600,
        "speech_pad_ms": 200,
        "offset_start_ms": 60,
        "offset_end_ms": 120,
    },
    "Lọc gắt (Triệt tiêu thở rác & ngập ngừng)": {
        "vad_threshold": 0.65,
        "min_silence_ms": 200,
        "speech_pad_ms": 100,
        "offset_start_ms": 20,
        "offset_end_ms": 50,
    }
}


class ScrubSpinBox(QSpinBox):
    """
    QSpinBox nâng cấp chuẩn DaVinci Resolve Studio (Kế thừa theme toàn cục không viền xanh):
    - Bấm giữ và kéo sang trái/phải để tăng/giảm giá trị mượt mà.
    - Click để gõ số trực tiếp.
    """
    scrub_finished = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._is_scrubbing = False
        self._drag_start_x = 0
        self._start_value = 0
        self._has_dragged = False

        line_edit = self.lineEdit()
        if line_edit:
            line_edit.installEventFilter(self)
            line_edit.setMouseTracking(True)
            line_edit.setCursor(Qt.SizeHorCursor)
        self.setCursor(Qt.SizeHorCursor)

    def eventFilter(self, watched, event):
        if watched == self.lineEdit():
            if event.type() == QEvent.Enter:
                self.lineEdit().setCursor(Qt.SizeHorCursor)
            elif event.type() == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
                self._is_scrubbing = True
                self._has_dragged = False
                self._drag_start_x = event.globalPosition().x() if hasattr(event, "globalPosition") else event.globalPos().x()
                self._start_value = self.value()
                self.lineEdit().setCursor(Qt.SizeHorCursor)
                return True
            elif event.type() == QEvent.MouseMove and self._is_scrubbing:
                cur_x = event.globalPosition().x() if hasattr(event, "globalPosition") else event.globalPos().x()
                delta_px = cur_x - self._drag_start_x
                if abs(delta_px) > 2:
                    self._has_dragged = True
                    step = self.singleStep() or 1
                    delta_val = int(delta_px / 4.0) * step
                    new_val = max(self.minimum(), min(self.maximum(), self._start_value + delta_val))
                    if new_val != self.value():
                        self.setValue(new_val)
                return True
            elif event.type() == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton:
                if self._is_scrubbing:
                    self._is_scrubbing = False
                    self.lineEdit().setCursor(Qt.SizeHorCursor)
                    if self._has_dragged:
                        self.scrub_finished.emit()
                        return True
                    else:
                        self.lineEdit().setFocus()
                        self.lineEdit().selectAll()
                        return False
        return super().eventFilter(watched, event)


class ScrubDoubleSpinBox(QDoubleSpinBox):
    """
    QDoubleSpinBox nâng cấp chuẩn DaVinci Resolve Studio hỗ trợ kéo chuột số thập phân.
    """
    scrub_finished = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._is_scrubbing = False
        self._drag_start_x = 0
        self._start_value = 0.0
        self._has_dragged = False

        line_edit = self.lineEdit()
        if line_edit:
            line_edit.installEventFilter(self)
            line_edit.setMouseTracking(True)
            line_edit.setCursor(Qt.SizeHorCursor)
        self.setCursor(Qt.SizeHorCursor)

    def eventFilter(self, watched, event):
        if watched == self.lineEdit():
            if event.type() == QEvent.Enter:
                self.lineEdit().setCursor(Qt.SizeHorCursor)
            elif event.type() == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
                self._is_scrubbing = True
                self._has_dragged = False
                self._drag_start_x = event.globalPosition().x() if hasattr(event, "globalPosition") else event.globalPos().x()
                self._start_value = self.value()
                self.lineEdit().setCursor(Qt.SizeHorCursor)
                return True
            elif event.type() == QEvent.MouseMove and self._is_scrubbing:
                cur_x = event.globalPosition().x() if hasattr(event, "globalPosition") else event.globalPos().x()
                delta_px = cur_x - self._drag_start_x
                if abs(delta_px) > 2:
                    self._has_dragged = True
                    step = self.singleStep() or 0.05
                    delta_val = (delta_px / 6.0) * step
                    new_val = max(self.minimum(), min(self.maximum(), self._start_value + delta_val))
                    if abs(new_val - self.value()) >= 0.001:
                        self.setValue(new_val)
                return True
            elif event.type() == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton:
                if self._is_scrubbing:
                    self._is_scrubbing = False
                    self.lineEdit().setCursor(Qt.SizeHorCursor)
                    if self._has_dragged:
                        self.scrub_finished.emit()
                        return True
                    else:
                        self.lineEdit().setFocus()
                        self.lineEdit().selectAll()
                        return False
        return super().eventFilter(watched, event)


class AutoVADPanel(QWidget):
    """
    Phân hệ Tiền xử lý Auto VAD trực tiếp tại Media Pool:
    - Căn chỉnh thông số mượt mà, kế thừa toàn diện theme hệ thống.
    """
    def __init__(self, queue_panel=None, media_studio=None, parent=None):
        super().__init__(parent)
        self.queue_panel = queue_panel
        self.media_studio = media_studio
        self._is_updating_preset = False

        self._auto_apply_timer = QTimer(self)
        self._auto_apply_timer.setSingleShot(True)
        self._auto_apply_timer.setInterval(280)
        self._auto_apply_timer.timeout.connect(self._auto_apply_vad)

        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self._build_ui()

    def _build_ui(self):
        vad_lay = QVBoxLayout(self)
        vad_lay.setContentsMargins(10, 10, 10, 10)
        vad_lay.setSpacing(10)

        grp_settings = QGroupBox("Cấu hình bộ lọc giọng nói AI (Kéo chuột trái ↔ trên ô số để chỉnh nhanh)")
        form_lay = QFormLayout(grp_settings)
        form_lay.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        form_lay.setHorizontalSpacing(12)
        form_lay.setVerticalSpacing(8)
        form_lay.setContentsMargins(10, 12, 10, 10)

        self.combo_vad_preset = QComboBox()
        self.combo_vad_preset.setFixedHeight(28)
        for p_name in VAD_PRESETS.keys():
            self.combo_vad_preset.addItem(p_name)
        self.combo_vad_preset.addItem("Tùy chỉnh cá nhân")
        self.combo_vad_preset.currentIndexChanged.connect(self._on_vad_preset_changed)
        form_lay.addRow("Mẫu thiết lập:", self.combo_vad_preset)

        self.spin_min_silence = ScrubSpinBox()
        self.spin_min_silence.setFixedHeight(28)
        self.spin_min_silence.setRange(50, 3000)
        self.spin_min_silence.setSingleStep(50)
        self.spin_min_silence.setValue(400)
        self.spin_min_silence.setSuffix(" ms")
        self.spin_min_silence.setToolTip("Khoảng im lặng tối thiểu để ngắt câu. Bấm giữ và kéo chuột trái ↔ để thay đổi.")
        self.spin_min_silence.valueChanged.connect(self._on_param_changed)
        self.spin_min_silence.scrub_finished.connect(self._trigger_immediate_apply)
        form_lay.addRow("Khoảng lặng:", self.spin_min_silence)

        self.spin_offset_start = ScrubSpinBox()
        self.spin_offset_start.setFixedHeight(28)
        self.spin_offset_start.setRange(0, 500)
        self.spin_offset_start.setSingleStep(10)
        self.spin_offset_start.setValue(50)
        self.spin_offset_start.setSuffix(" ms")
        self.spin_offset_start.setToolTip("Mở rộng sớm về phía trước để đón đầu âm thanh. Kéo chuột trái ↔ để chỉnh.")
        self.spin_offset_start.valueChanged.connect(self._on_param_changed)
        self.spin_offset_start.scrub_finished.connect(self._trigger_immediate_apply)
        form_lay.addRow("Offset đầu (Đón âm):", self.spin_offset_start)

        self.spin_offset_end = ScrubSpinBox()
        self.spin_offset_end.setFixedHeight(28)
        self.spin_offset_end.setRange(0, 500)
        self.spin_offset_end.setSingleStep(10)
        self.spin_offset_end.setValue(100)
        self.spin_offset_end.setSuffix(" ms")
        self.spin_offset_end.setToolTip("Kéo dài thêm ở đuôi câu để giữ trọn vẹn âm nhả. Kéo chuột trái ↔ để chỉnh.")
        self.spin_offset_end.valueChanged.connect(self._on_param_changed)
        self.spin_offset_end.scrub_finished.connect(self._trigger_immediate_apply)
        form_lay.addRow("Offset cuối (Giữ đuôi):", self.spin_offset_end)

        self.spin_vad_threshold = ScrubDoubleSpinBox()
        self.spin_vad_threshold.setFixedHeight(28)
        self.spin_vad_threshold.setRange(0.10, 0.95)
        self.spin_vad_threshold.setSingleStep(0.05)
        self.spin_vad_threshold.setValue(0.50)
        self.spin_vad_threshold.setDecimals(2)
        self.spin_vad_threshold.setToolTip("Ngưỡng nhạy AI phân biệt giọng nói (0.10 - 0.95, chuẩn 0.50).")
        self.spin_vad_threshold.valueChanged.connect(self._on_param_changed)
        self.spin_vad_threshold.scrub_finished.connect(self._trigger_immediate_apply)
        form_lay.addRow("Độ nhạy AI:", self.spin_vad_threshold)

        self.spin_speech_pad = ScrubSpinBox()
        self.spin_speech_pad.setFixedHeight(28)
        self.spin_speech_pad.setRange(50, 600)
        self.spin_speech_pad.setSingleStep(25)
        self.spin_speech_pad.setValue(150)
        self.spin_speech_pad.setSuffix(" ms")
        self.spin_speech_pad.setToolTip("Đệm an toàn đối xứng mặc định của bộ lọc giọng nói AI.")
        self.spin_speech_pad.valueChanged.connect(self._on_param_changed)
        self.spin_speech_pad.scrub_finished.connect(self._trigger_immediate_apply)
        form_lay.addRow("Đệm bảo vệ âm thoại:", self.spin_speech_pad)

        vad_lay.addWidget(grp_settings)

        # Thanh trạng thái tinh gọn & Nút Khôi phục duy nhất
        status_bar = QHBoxLayout()
        self.lbl_auto_status = QLabel("✓ Tự động đồng bộ và áp dụng cho các clip Media Pool & Timeline")
        self.lbl_auto_status.setStyleSheet("color: #34c759; font-size: 11px; font-weight: 500;")
        status_bar.addWidget(self.lbl_auto_status)
        status_bar.addStretch(1)

        self.btn_vad_clear = QPushButton("Xóa vết cắt")
        self.btn_vad_clear.setIcon(get_icon("trash", "#ff3b30", 13))
        self.btn_vad_clear.setFixedHeight(26)
        self.btn_vad_clear.setStyleSheet("color: #ff3b30; font-size: 11px; padding: 0 8px;")
        self.btn_vad_clear.setToolTip("Khôi phục nguyên bản không cắt cho clip đang xem trước")
        self.btn_vad_clear.clicked.connect(self._action_vad_clear_cuts)
        status_bar.addWidget(self.btn_vad_clear)
        vad_lay.addLayout(status_bar)

        self.card_result = QFrame()
        self.card_result.setStyleSheet("""
            QFrame {
                background-color: #f2f2f6;
                border: none;
                border-radius: 6px;
                padding: 8px 10px;
            }
        """)
        card_lay = QVBoxLayout(self.card_result)
        card_lay.setSpacing(3)
        self.lbl_result_title = QLabel("Trạng thái VAD hiện hành:")
        self.lbl_result_title.setStyleSheet("font-weight: 600; font-size: 11.5px; color: #1d1d1f;")
        card_lay.addWidget(self.lbl_result_title)

        self.lbl_vad_result = QLabel("Sẵn sàng. Mọi thay đổi thông số sẽ tự động tính toán lại vết cắt âm thanh.")
        self.lbl_vad_result.setStyleSheet("color: #48484a; font-size: 11px;")
        self.lbl_vad_result.setWordWrap(True)
        card_lay.addWidget(self.lbl_vad_result)

        vad_lay.addWidget(self.card_result)
        vad_lay.addStretch(1)

    def get_vad_params(self) -> dict:
        return {
            "vad_threshold": float(self.spin_vad_threshold.value()),
            "min_silence_ms": int(self.spin_min_silence.value()),
            "speech_pad_ms": int(self.spin_speech_pad.value()),
            "offset_start_ms": int(self.spin_offset_start.value()),
            "offset_end_ms": int(self.spin_offset_end.value())
        }

    def _emit_auto_sync_to_ai(self):
        params = self.get_vad_params()
        event_bus.vad_params_synced.emit(params)

    def _on_param_changed(self):
        if self._is_updating_preset:
            return
        custom_idx = self.combo_vad_preset.findText("Tùy chỉnh cá nhân")
        if custom_idx != -1 and self.combo_vad_preset.currentIndex() != custom_idx:
            self.combo_vad_preset.blockSignals(True)
            self.combo_vad_preset.setCurrentIndex(custom_idx)
            self.combo_vad_preset.blockSignals(False)
        self._emit_auto_sync_to_ai()
        self._auto_apply_timer.start()

    def _trigger_immediate_apply(self):
        self._auto_apply_timer.stop()
        self._auto_apply_vad()

    def _on_vad_preset_changed(self):
        name = self.combo_vad_preset.currentText()
        if name in VAD_PRESETS:
            cfg = VAD_PRESETS[name]
            self._is_updating_preset = True
            self.spin_vad_threshold.setValue(cfg["vad_threshold"])
            self.spin_min_silence.setValue(cfg["min_silence_ms"])
            self.spin_speech_pad.setValue(cfg["speech_pad_ms"])
            self.spin_offset_start.setValue(cfg.get("offset_start_ms", 50))
            self.spin_offset_end.setValue(cfg.get("offset_end_ms", 100))
            self._is_updating_preset = False
            self._emit_auto_sync_to_ai()
            self._auto_apply_timer.start()

    def _get_target_media_studio(self):
        if self.media_studio:
            return self.media_studio
        if self.window() and hasattr(self.window(), "media_studio"):
            return self.window().media_studio
        return None

    def _get_target_queue_panel(self):
        if self.queue_panel:
            return self.queue_panel
        if self.window() and hasattr(self.window(), "queue_panel"):
            return self.window().queue_panel
        return None

    def _auto_apply_vad(self):
        params = self.get_vad_params()
        studio = self._get_target_media_studio()
        qp = self._get_target_queue_panel()

        target_paths = []
        if qp:
            checked_items = qp.tree_widget.get_checked_items()
            target_paths = [it.data(0, Qt.UserRole) for it in checked_items if it.data(0, Qt.UserRole)]

        if not target_paths and studio and hasattr(studio, "audio_station"):
            cur_p = getattr(studio.audio_station, "current_media_path", "")
            if cur_p and os.path.exists(cur_p):
                target_paths = [cur_p]

        if not target_paths:
            return

        total_cuts = 0
        total_cut_ms = 0
        for p in target_paths:
            cuts = AudioEngine.detect_silence_ranges(p, **params)
            total_cuts += len(cuts)
            total_cut_ms += sum(e - s for s, e in cuts)
            if studio and hasattr(studio, "audio_station"):
                cur_m = getattr(studio.audio_station, "current_media_path", "")
                if cur_m and os.path.abspath(cur_m) == os.path.abspath(p):
                    studio.set_cut_ranges(cuts)
                    studio.audio_station.cut_ranges_updated.emit(p, cuts)
            if qp:
                qp.tree_widget.set_file_cut_ranges(p, cuts)

        first_name = os.path.basename(target_paths[0])
        summary = f"{first_name} (+{len(target_paths)-1} clip khác)" if len(target_paths) > 1 else first_name
        self.lbl_vad_result.setText(
            f"Đã tự động áp dụng cho: {summary}\n"
            f"Phát hiện {total_cuts} đoạn khoảng lặng (-{total_cut_ms/1000.0:.2f}s).\n"
            f"Tham số: Khoảng lặng={params['min_silence_ms']}ms | Offset đầu={params['offset_start_ms']}ms | Offset cuối={params['offset_end_ms']}ms | Độ nhạy={params['vad_threshold']:.2f}"
        )

    def _action_vad_clear_cuts(self):
        studio = self._get_target_media_studio()
        qp = self._get_target_queue_panel()
        target_path = getattr(studio.audio_station, "current_media_path", "") if studio and hasattr(studio, "audio_station") else ""
        if studio:
            studio.set_cut_ranges([])
            if target_path:
                studio.audio_station.cut_ranges_updated.emit(target_path, [])
        if target_path and qp:
            qp.tree_widget.set_file_cut_ranges(target_path, [])
        self.lbl_vad_result.setText("Đã xóa toàn bộ vết cắt VAD trên clip hiện tại.")
        event_bus.notify.emit("info", "Đã khôi phục clip nguyên bản.", 2000)
