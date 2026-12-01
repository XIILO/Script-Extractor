# -*- coding: utf-8 -*-
import os
from typing import List, Dict, Any
from PySide6.QtCore import Qt, Signal, QObject
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QComboBox,
    QSpinBox, QDoubleSpinBox, QFrame, QCheckBox, QSlider, QSizePolicy
)
from src.ui.icons import get_icon
from src.ui.components.apple_switch import AppleSwitch, StudioSegmentedControl, make_switch_row, make_dual_spin_row
from src.ui.panels.autoedit.widgets import InteractiveFramingCanvas, AutomationModuleCard
from src.core.utils import open_directory
from src.services.autoedit import config
from src.services.autoedit.media_utils import scan_folder


class ProjectModuleSection(QObject):
    changed = Signal()

    def __init__(self, setup_ctrl_fn, create_form_fn, parent_widget=None):
        super().__init__(parent_widget)
        self._setup_ctrl = setup_ctrl_fn
        self._create_form = create_form_fn
        self.card = AutomationModuleCard("Định dạng Khung hình", icon_name="monitor", is_enabled=True)
        if hasattr(self.card, "chk_enable"):
            self.card.chk_enable.setVisible(False)
        self._build_ui()

    def _build_ui(self):
        lay_form = self._create_form()
        
        self.combo_format = QComboBox()
        self.combo_format.addItems(["Dọc 9:16", "Ngang 16:9", "Vuông 1:1"])
        self.combo_format.setItemData(0, "vertical")
        self.combo_format.setItemData(1, "horizontal")
        self.combo_format.setItemData(2, "square")
        self.combo_format.currentIndexChanged.connect(lambda _: self.changed.emit())
        lay_form.addRow("Khung hình:", self._setup_ctrl(self.combo_format))

        self.combo_fps = QComboBox()
        self.combo_fps.addItems(["Theo video gốc", "24 FPS", "25 FPS", "30 FPS", "60 FPS"])
        self.combo_fps.setItemData(0, 0)
        self.combo_fps.setItemData(1, 24)
        self.combo_fps.setItemData(2, 25)
        self.combo_fps.setItemData(3, 30)
        self.combo_fps.setItemData(4, 60)
        self.combo_fps.currentIndexChanged.connect(lambda _: self.changed.emit())
        lay_form.addRow("Số khung hình:", self._setup_ctrl(self.combo_fps))

        self.card.set_settings_layout(lay_form)

    def reset_defaults(self, prof: dict):
        idx_fmt = self.combo_format.findData(prof.get("project_format", "vertical"))
        if idx_fmt >= 0: self.combo_format.setCurrentIndex(idx_fmt)
        idx_fps = self.combo_fps.findData(0)
        if idx_fps >= 0: self.combo_fps.setCurrentIndex(idx_fps)

    def get_settings(self) -> dict:
        return {
            "project_format": self.combo_format.currentData() or "vertical",
            "project_fps": self.combo_fps.currentData() or 0
        }


class CutModuleSection(QObject):
    changed = Signal()

    def __init__(self, setup_ctrl_fn, create_form_fn, parent_widget=None):
        super().__init__(parent_widget)
        self._setup_ctrl = setup_ctrl_fn
        self._create_form = create_form_fn
        self.card = AutomationModuleCard("Cắt gọt", icon_name="scissors", is_enabled=False)
        self._build_ui()

    def _build_ui(self):
        lay_cut_root = QVBoxLayout()
        lay_cut_root.setContentsMargins(0, 0, 0, 0)
        lay_cut_root.setSpacing(8)

        form_pacing = self._create_form()
        
        self.combo_cut_pacing = QComboBox()
        self.combo_cut_pacing.addItems(["Mỗi câu thoại", "Cố định", "Ngẫu nhiên", "Không cắt"])
        self.combo_cut_pacing.setItemData(0, "always")
        self.combo_cut_pacing.setItemData(1, "fixed")
        self.combo_cut_pacing.setItemData(2, "random")
        self.combo_cut_pacing.setItemData(3, "never")
        form_pacing.addRow("Nhịp cắt:", self._setup_ctrl(self.combo_cut_pacing))

        # Gộp tất cả TextBox khoảng cách vào chung 1 Row duy nhất để tối ưu Layout
        self.widget_pacing_container = QWidget()
        lay_p_cont = QHBoxLayout(self.widget_pacing_container)
        lay_p_cont.setContentsMargins(0, 0, 0, 0)
        lay_p_cont.setSpacing(6)

        self.spin_pacing_exact = QSpinBox()
        self.spin_pacing_exact.setRange(1, 60)
        self.spin_pacing_exact.setSuffix(" câu")
        self.spin_pacing_exact.setValue(3)
        self.spin_pacing_exact.editingFinished.connect(lambda: self.changed.emit())
        lay_p_cont.addWidget(self._setup_ctrl(self.spin_pacing_exact), 1)

        self.spin_pacing_min = QSpinBox()
        self.spin_pacing_min.setRange(1, 60)
        self.spin_pacing_min.setSuffix(" câu")
        self.spin_pacing_min.setValue(3)
        self.spin_pacing_min.editingFinished.connect(self._on_pacing_min_finished)
        lay_p_cont.addWidget(self._setup_ctrl(self.spin_pacing_min), 1)

        self.lbl_dash = QLabel("-")
        self.lbl_dash.setStyleSheet("color: #8e8e93;")
        lay_p_cont.addWidget(self.lbl_dash)

        self.spin_pacing_max = QSpinBox()
        self.spin_pacing_max.setRange(1, 60)
        self.spin_pacing_max.setSuffix(" câu")
        self.spin_pacing_max.setValue(5)
        self.spin_pacing_max.editingFinished.connect(self._on_pacing_max_finished)
        lay_p_cont.addWidget(self._setup_ctrl(self.spin_pacing_max), 1)

        form_pacing.addRow("Khoảng cách:", self.widget_pacing_container)
        lay_cut_root.addLayout(form_pacing)

        self.chk_remove_silence = AppleSwitch()
        self.chk_remove_silence.setChecked(False)
        self.chk_remove_silence.toggled.connect(self._on_remove_silence_toggled)
        self.row_remove_silence = make_switch_row("Xóa khoảng lặng", "Loại bỏ hoàn toàn video trống, chỉ giữ lại đoạn có thoại", self.chk_remove_silence, is_bold=True)
        lay_cut_root.addWidget(self.row_remove_silence)

        self.spin_pad_in = QDoubleSpinBox()
        self.spin_pad_in.setRange(0.0, 1.0)
        self.spin_pad_in.setSingleStep(0.05)
        self.spin_pad_in.setValue(0.0)
        self.spin_pad_in.setSuffix(" s")
        self.spin_pad_in.valueChanged.connect(lambda _: self.changed.emit())
        
        self.spin_pad_out = QDoubleSpinBox()
        self.spin_pad_out.setRange(0.0, 1.0)
        self.spin_pad_out.setSingleStep(0.05)
        self.spin_pad_out.setValue(0.0)
        self.spin_pad_out.setSuffix(" s")
        self.spin_pad_out.valueChanged.connect(lambda _: self.changed.emit())

        self.row_padding = make_dual_spin_row("Đệm cắt In/Out:", self.spin_pad_in, self.spin_pad_out)
        self.row_padding.setVisible(False)
        lay_cut_root.addWidget(self.row_padding)

        def update_pacing_ui():
            mode = self.combo_cut_pacing.currentData()
            
            # Ẩn HOÀN TOÀN cả Label "Khoảng cách" lẫn TextBox nếu không cần thiết
            show_pacing = mode in ("fixed", "random")
            form_pacing.setRowVisible(self.widget_pacing_container, show_pacing)

            # Hiển thị đúng ô nhập liệu dựa trên Mode
            if show_pacing:
                is_fixed = (mode == "fixed")
                self.spin_pacing_exact.setVisible(is_fixed)
                self.spin_pacing_min.setVisible(not is_fixed)
                self.lbl_dash.setVisible(not is_fixed)
                self.spin_pacing_max.setVisible(not is_fixed)
            
            self.changed.emit()

        self.combo_cut_pacing.currentIndexChanged.connect(lambda _: update_pacing_ui())
        update_pacing_ui()
        self.card.set_settings_layout(lay_cut_root)

    def _on_pacing_min_finished(self):
        if self.spin_pacing_min.value() > self.spin_pacing_max.value():
            self.spin_pacing_max.blockSignals(True)
            self.spin_pacing_max.setValue(self.spin_pacing_min.value())
            self.spin_pacing_max.blockSignals(False)
        self.changed.emit()

    def _on_pacing_max_finished(self):
        if self.spin_pacing_max.value() < self.spin_pacing_min.value():
            self.spin_pacing_min.blockSignals(True)
            self.spin_pacing_min.setValue(self.spin_pacing_max.value())
            self.spin_pacing_min.blockSignals(False)
        self.changed.emit()

    def _on_remove_silence_toggled(self, checked: bool):
        self.row_padding.setVisible(checked)
        self.changed.emit()

    def apply_profile(self, prof: dict):
        pass

    def reset_defaults(self, prof: dict):
        self.card.set_checked(False)
        self.combo_cut_pacing.setCurrentIndex(0)
        self.chk_remove_silence.setChecked(False)

    def get_settings(self) -> dict:
        return {
            "enable_cut": self.card.is_checked(),
            "cut_pacing_mode": self.combo_cut_pacing.currentData() or "always",
            "cut_pacing_exact": self.spin_pacing_exact.value(),
            "cut_pacing_min": self.spin_pacing_min.value(),
            "cut_pacing_max": self.spin_pacing_max.value(),
            "remove_silence": self.chk_remove_silence.isChecked(),
            "pad_in_sec": self.spin_pad_in.value(),
            "pad_out_sec": self.spin_pad_out.value()
        }


class ZoomModuleSection(QObject):
    changed = Signal()

    def __init__(self, setup_ctrl_fn, create_form_fn, parent_widget=None):
        super().__init__(parent_widget)
        self._setup_ctrl = setup_ctrl_fn
        self._create_form = create_form_fn
        self.card = AutomationModuleCard("Thu phóng", icon_name="zap", is_enabled=False)
        self._build_ui()

    def _build_ui(self):
        lay_zoom = self._create_form()

        zoom_range_box = QWidget()
        # [CRITICAL FIX]: Khóa SizePolicy trục dọc để tránh QFormLayout gán mặc định 480px khi bị ẩn
        zoom_range_box.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
        zoom_range_lay = QHBoxLayout(zoom_range_box)
        zoom_range_lay.setContentsMargins(0, 0, 0, 0)
        zoom_range_lay.setSpacing(6)
        self.spin_zoom_min = QSpinBox()
        self.spin_zoom_min.setRange(10, 1000)
        self.spin_zoom_min.setSuffix("%")
        self.spin_zoom_min.editingFinished.connect(self._on_zoom_min_finished)
        zoom_range_lay.addWidget(self._setup_ctrl(self.spin_zoom_min), 1)
        lbl_dash1 = QLabel("-")
        lbl_dash1.setStyleSheet("color: #8e8e93;")
        zoom_range_lay.addWidget(lbl_dash1)
        self.spin_zoom_max = QSpinBox()
        self.spin_zoom_max.setRange(10, 1000)
        self.spin_zoom_max.setSuffix("%")
        self.spin_zoom_max.editingFinished.connect(self._on_zoom_max_finished)
        zoom_range_lay.addWidget(self._setup_ctrl(self.spin_zoom_max), 1)
        lay_zoom.addRow("Mức zoom:", zoom_range_box)

        self.combo_zoom_freq = QComboBox()
        self.combo_zoom_freq.addItems(["Mọi câu thoại", "Cố định", "Ngẫu nhiên"])
        self.combo_zoom_freq.setItemData(0, "always")
        self.combo_zoom_freq.setItemData(1, "fixed")
        self.combo_zoom_freq.setItemData(2, "random")
        lay_zoom.addRow("Tần suất:", self._setup_ctrl(self.combo_zoom_freq))

        self.widget_interval_exact = QWidget()
        self.widget_interval_exact.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
        lay_int_exact = QHBoxLayout(self.widget_interval_exact)
        lay_int_exact.setContentsMargins(0, 0, 0, 0)
        lay_int_exact.setSpacing(6)
        self.spin_interval_exact = QSpinBox()
        self.spin_interval_exact.setRange(1, 60)
        self.spin_interval_exact.setSuffix(" câu")
        self.spin_interval_exact.editingFinished.connect(lambda: self.changed.emit())
        lay_int_exact.addWidget(self._setup_ctrl(self.spin_interval_exact))
        lay_zoom.addRow("Khoảng nghỉ:", self.widget_interval_exact)

        self.widget_interval_rand = QWidget()
        self.widget_interval_rand.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
        lay_int_rand = QHBoxLayout(self.widget_interval_rand)
        lay_int_rand.setContentsMargins(0, 0, 0, 0)
        lay_int_rand.setSpacing(6)
        self.spin_interval_min = QSpinBox()
        self.spin_interval_min.setRange(1, 30)
        self.spin_interval_min.setSuffix(" câu")
        self.spin_interval_min.editingFinished.connect(self._on_interval_min_finished)
        self.spin_interval_max = QSpinBox()
        self.spin_interval_max.setRange(1, 60)
        self.spin_interval_max.setSuffix(" câu")
        self.spin_interval_max.editingFinished.connect(self._on_interval_max_finished)
        lay_int_rand.addWidget(self._setup_ctrl(self.spin_interval_min), 1)
        lbl_dash2 = QLabel("-")
        lbl_dash2.setStyleSheet("color: #8e8e93;")
        lay_int_rand.addWidget(lbl_dash2)
        lay_int_rand.addWidget(self._setup_ctrl(self.spin_interval_max), 1)
        lay_zoom.addRow("Khoảng nghỉ:", self.widget_interval_rand)

        self.combo_zoom_dur = QComboBox()
        self.combo_zoom_dur.addItems(["Cố định", "Ngẫu nhiên"])
        self.combo_zoom_dur.setItemData(0, "fixed")
        self.combo_zoom_dur.setItemData(1, "random")
        # [CRITICAL FIX]: Phải lưu lại lớp vỏ (wrapper) do _setup_ctrl sinh ra để QFormLayout quản lý đúng cấp
        self.wrapper_zoom_dur = self._setup_ctrl(self.combo_zoom_dur)
        lay_zoom.addRow("Duy trì:", self.wrapper_zoom_dur)

        self.widget_duration_exact = QWidget()
        self.widget_duration_exact.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
        lay_dur_exact = QHBoxLayout(self.widget_duration_exact)
        lay_dur_exact.setContentsMargins(0, 0, 0, 0)
        lay_dur_exact.setSpacing(6)
        self.spin_duration_exact = QSpinBox()
        self.spin_duration_exact.setRange(1, 30)
        self.spin_duration_exact.setSuffix(" câu")
        self.spin_duration_exact.editingFinished.connect(lambda: self.changed.emit())
        lay_dur_exact.addWidget(self._setup_ctrl(self.spin_duration_exact))
        lay_zoom.addRow("Thời lượng:", self.widget_duration_exact)

        self.widget_duration_rand = QWidget()
        self.widget_duration_rand.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
        lay_dur_rand = QHBoxLayout(self.widget_duration_rand)
        lay_dur_rand.setContentsMargins(0, 0, 0, 0)
        lay_dur_rand.setSpacing(6)
        self.spin_duration_min = QSpinBox()
        self.spin_duration_min.setRange(1, 10)
        self.spin_duration_min.setSuffix(" câu")
        self.spin_duration_min.editingFinished.connect(self._on_duration_min_finished)
        self.spin_duration_max = QSpinBox()
        self.spin_duration_max.setRange(1, 10)
        self.spin_duration_max.setSuffix(" câu")
        self.spin_duration_max.editingFinished.connect(self._on_duration_max_finished)
        lay_dur_rand.addWidget(self._setup_ctrl(self.spin_duration_min), 1)
        lbl_dash3 = QLabel("-")
        lbl_dash3.setStyleSheet("color: #8e8e93;")
        lay_dur_rand.addWidget(lbl_dash3)
        lay_dur_rand.addWidget(self._setup_ctrl(self.spin_duration_max), 1)
        lay_zoom.addRow("Thời lượng:", self.widget_duration_rand)

        def update_zoom_ui():
            f_mode = self.combo_zoom_freq.currentData()
            show_advanced = (f_mode != "always")
            # Truyền đúng lớp vỏ cha (wrapper) vào để tránh làm hỏng Cây cấu trúc Layout của C++
            lay_zoom.setRowVisible(self.wrapper_zoom_dur, show_advanced)
            if not show_advanced:
                lay_zoom.setRowVisible(self.widget_interval_exact, False)
                lay_zoom.setRowVisible(self.widget_interval_rand, False)
                lay_zoom.setRowVisible(self.widget_duration_exact, False)
                lay_zoom.setRowVisible(self.widget_duration_rand, False)
            else:
                is_int_fixed = (f_mode == "fixed")
                lay_zoom.setRowVisible(self.widget_interval_exact, is_int_fixed)
                lay_zoom.setRowVisible(self.widget_interval_rand, not is_int_fixed)
                d_mode = self.combo_zoom_dur.currentData()
                is_dur_fixed = (d_mode == "fixed")
                lay_zoom.setRowVisible(self.widget_duration_exact, is_dur_fixed)
                lay_zoom.setRowVisible(self.widget_duration_rand, not is_dur_fixed)
            self.changed.emit()

        self.combo_zoom_freq.currentIndexChanged.connect(lambda _: update_zoom_ui())
        self.combo_zoom_dur.currentIndexChanged.connect(lambda _: update_zoom_ui())
        update_zoom_ui()
        self.card.set_settings_layout(lay_zoom)

    def _on_zoom_min_finished(self):
        if self.spin_zoom_min.value() > self.spin_zoom_max.value():
            self.spin_zoom_max.blockSignals(True)
            self.spin_zoom_max.setValue(self.spin_zoom_min.value())
            self.spin_zoom_max.blockSignals(False)
        self.changed.emit()

    def _on_zoom_max_finished(self):
        if self.spin_zoom_max.value() < self.spin_zoom_min.value():
            self.spin_zoom_min.blockSignals(True)
            self.spin_zoom_min.setValue(self.spin_zoom_max.value())
            self.spin_zoom_min.blockSignals(False)
        self.changed.emit()

    def _on_interval_min_finished(self):
        if self.spin_interval_min.value() > self.spin_interval_max.value():
            self.spin_interval_max.blockSignals(True)
            self.spin_interval_max.setValue(self.spin_interval_min.value())
            self.spin_interval_max.blockSignals(False)
        self.changed.emit()

    def _on_interval_max_finished(self):
        if self.spin_interval_max.value() < self.spin_interval_min.value():
            self.spin_interval_min.blockSignals(True)
            self.spin_interval_min.setValue(self.spin_interval_max.value())
            self.spin_interval_min.blockSignals(False)
        self.changed.emit()

    def _on_duration_min_finished(self):
        if self.spin_duration_min.value() > self.spin_duration_max.value():
            self.spin_duration_max.blockSignals(True)
            self.spin_duration_max.setValue(self.spin_duration_min.value())
            self.spin_duration_max.blockSignals(False)
        self.changed.emit()

    def _on_duration_max_finished(self):
        if self.spin_duration_max.value() < self.spin_duration_min.value():
            self.spin_duration_min.blockSignals(True)
            self.spin_duration_min.setValue(self.spin_duration_max.value())
            self.spin_duration_min.blockSignals(False)
        self.changed.emit()

    def apply_profile(self, prof: dict):
        self.spin_zoom_min.setValue(prof.get("video_zoom_min", 110))
        self.spin_zoom_max.setValue(prof.get("video_zoom_max", 125))
        freq_idx = self.combo_zoom_freq.findData(prof.get("zoom_freq_mode", "always"))
        if freq_idx >= 0: self.combo_zoom_freq.setCurrentIndex(freq_idx)
        self.spin_interval_exact.setValue(prof.get("zoom_interval_exact", 2))
        self.spin_interval_min.setValue(prof.get("zoom_interval_min", 2))
        self.spin_interval_max.setValue(prof.get("zoom_interval_max", 4))
        dur_idx = self.combo_zoom_dur.findData(prof.get("zoom_dur_mode", "fixed"))
        if dur_idx >= 0: self.combo_zoom_dur.setCurrentIndex(dur_idx)
        self.spin_duration_exact.setValue(prof.get("zoom_duration_exact", 1))
        self.spin_duration_min.setValue(prof.get("zoom_duration_min", 1))
        self.spin_duration_max.setValue(prof.get("zoom_duration_max", 1))

    def reset_defaults(self, prof: dict):
        self.card.set_checked(False)
        self.apply_profile(prof)

    def get_settings(self) -> dict:
        return {
            "enable_zoom": self.card.is_checked(),
            "video_zoom_min": min(self.spin_zoom_min.value(), self.spin_zoom_max.value()),
            "video_zoom_max": max(self.spin_zoom_min.value(), self.spin_zoom_max.value()),
            "zoom_freq_mode": self.combo_zoom_freq.currentData() or "always",
            "zoom_interval_exact": self.spin_interval_exact.value(),
            "zoom_interval_min": min(self.spin_interval_min.value(), self.spin_interval_max.value()),
            "zoom_interval_max": max(self.spin_interval_min.value(), self.spin_interval_max.value()),
            "zoom_dur_mode": self.combo_zoom_dur.currentData() or "fixed",
            "zoom_duration_exact": self.spin_duration_exact.value(),
            "zoom_duration_min": min(self.spin_duration_min.value(), self.spin_duration_max.value()),
            "zoom_duration_max": max(self.spin_duration_min.value(), self.spin_duration_max.value())
        }


class FramingModuleSection(QObject):
    changed = Signal()

    def __init__(self, setup_ctrl_fn, create_form_fn, parent_widget=None):
        super().__init__(parent_widget)
        self._setup_ctrl = setup_ctrl_fn
        self._create_form = create_form_fn
        self.card = AutomationModuleCard("Bố cục khung hình", icon_name="fullscreen", is_enabled=False)
        self.card.state_changed.connect(lambda _: self.changed.emit())
        self._build_ui()

    def _build_ui(self):
        lay_cam = self._create_form()
        self.combo_rotation = QComboBox()
        self.combo_rotation.addItems(["0°", "+90°", "180°", "-90°"])
        self.combo_rotation.setItemData(0, 0)
        self.combo_rotation.setItemData(1, 90)
        self.combo_rotation.setItemData(2, 180)
        self.combo_rotation.setItemData(3, -90)
        self.combo_rotation.currentIndexChanged.connect(lambda _: self.changed.emit())
        lay_cam.addRow("Góc xoay:", self._setup_ctrl(self.combo_rotation))

        cam_container = QWidget()
        cam_lay = QHBoxLayout(cam_container)
        cam_lay.setContentsMargins(0, 0, 0, 0)
        cam_lay.setSpacing(8)

        self.canvas_framing = InteractiveFramingCanvas()
        self.canvas_framing.focus_changed.connect(self._on_canvas_focus_changed)
        cam_lay.addWidget(self.canvas_framing)

        coords_ctrl = QVBoxLayout()
        coords_ctrl.setContentsMargins(0, 0, 0, 0)
        coords_ctrl.setSpacing(4)
        self.lbl_telemetry = QLabel("Quy tắc 1/3")
        self.lbl_telemetry.setObjectName("accentText")
        self.lbl_telemetry.setStyleSheet("font-size: 11px;")
        coords_ctrl.addWidget(self.lbl_telemetry)

        btn_rule_thirds = QPushButton("Quy tắc 1/3")
        btn_rule_thirds.setFixedHeight(22)
        btn_rule_thirds.setStyleSheet("font-size: 11px; padding: 2px 6px;")
        btn_rule_thirds.clicked.connect(lambda: self.apply_framing_preset(0.0, -0.15, "Quy tắc 1/3"))
        coords_ctrl.addWidget(btn_rule_thirds)

        btn_center = QPushButton("Chính tâm")
        btn_center.setFixedHeight(22)
        btn_center.setStyleSheet("font-size: 11px; padding: 2px 6px;")
        btn_center.clicked.connect(lambda: self.apply_framing_preset(0.0, 0.0, "Chính tâm"))
        coords_ctrl.addWidget(btn_center)
        coords_ctrl.addStretch()

        cam_lay.addLayout(coords_ctrl)
        lay_cam.addRow("Điểm neo:", cam_container)
        self.card.set_settings_layout(lay_cam)

    def _on_canvas_focus_changed(self, fx, fy):
        self.lbl_telemetry.setText(f"Tọa độ: X={fx:+.2f} | Y={fy:+.2f}")
        self.changed.emit()

    def apply_framing_preset(self, fx: float, fy: float, label: str):
        self.canvas_framing.set_focus(fx, fy)
        self.lbl_telemetry.setText(label)
        self.changed.emit()

    def set_canvas_format(self, fmt_id: str):
        self.canvas_framing.set_format(fmt_id)

    def reset_defaults(self):
        self.card.set_checked(False)
        self.combo_rotation.setCurrentIndex(0)
        self.apply_framing_preset(0.0, -0.15, "Quy tắc 1/3")

    def get_settings(self) -> dict:
        fx, fy = self.canvas_framing.get_focus()
        rot_val = self.combo_rotation.currentData() if self.combo_rotation.currentData() is not None else 0
        return {
            "enable_framing": self.card.is_checked(),
            "source_video_rotation": rot_val,
            "camera_framing": {"focus_x": fx, "focus_y": fy}
        }


class AIDirectorModuleSection(QObject):
    prompt_requested = Signal()
    edit_events_requested = Signal()
    clear_events_requested = Signal()
    changed = Signal()

    def __init__(self, setup_ctrl_fn, create_form_fn, parent_widget=None):
        super().__init__(parent_widget)
        self._setup_ctrl = setup_ctrl_fn
        self._create_form = create_form_fn
        self.card = AutomationModuleCard("Đạo diễn AI", icon_name="sparkles", is_enabled=False)
        self._build_ui()

    def _build_ui(self):
        ai_lay = QVBoxLayout()
        # Giao phó hoàn toàn margin cho Card Wrapper cha
        ai_lay.setContentsMargins(0, 0, 0, 0)
        ai_lay.setSpacing(12)

        form_ai = self._create_form()
        self.combo_style = QComboBox()
        self.combo_style.addItems(["Viral / Meme", "Podcast / Chia sẻ", "Điện ảnh / Drama", "Tối giản / Clean"])
        form_ai.addRow("Phong cách:", self._setup_ctrl(self.combo_style))

        dens_box = QWidget()
        dens_lay = QHBoxLayout(dens_box)
        dens_lay.setContentsMargins(0, 0, 0, 0)
        dens_lay.setSpacing(6)
        self.slider_density = QSlider(Qt.Horizontal)
        self.slider_density.setRange(20, 100)
        self.slider_density.setValue(70)
        self.slider_density.valueChanged.connect(self._on_density_changed)
        dens_lay.addWidget(self.slider_density, 1)
        self.lbl_density_val = QLabel("70%")
        self.lbl_density_val.setFixedWidth(28)
        self.lbl_density_val.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.lbl_density_val.setStyleSheet("font-size: 11px;")
        dens_lay.addWidget(self.lbl_density_val)
        form_ai.addRow("Mật độ:", dens_box)
        ai_lay.addLayout(form_ai)

        self.btn_ai_prompt = QPushButton(" Tạo sự kiện tự động")
        self.btn_ai_prompt.setIcon(get_icon("sparkles", "#ffffff", 13))
        self.btn_ai_prompt.setObjectName("primaryButton")
        self.btn_ai_prompt.setFixedHeight(26)
        self.btn_ai_prompt.setStyleSheet("font-size: 12px;")
        self.btn_ai_prompt.clicked.connect(self.prompt_requested.emit)
        ai_lay.addWidget(self.btn_ai_prompt)

        events_box = QFrame()
        events_box.setStyleSheet("QFrame { background-color: #f7f5f0; border: 1px solid #d6d0c4; border-radius: 6px; }")
        events_vbox = QVBoxLayout(events_box)
        events_vbox.setContentsMargins(6, 5, 6, 5)
        self.lbl_events_status = QLabel("Chưa có sự kiện")
        self.lbl_events_status.setStyleSheet("font-size: 11px; color: #8e8e93; border: none; background: transparent;")
        events_vbox.addWidget(self.lbl_events_status)

        ec_btn_lay = QHBoxLayout()
        ec_btn_lay.setContentsMargins(0, 0, 0, 0)
        ec_btn_lay.setSpacing(6)
        self.btn_edit_json = QPushButton("Sửa JSON")
        self.btn_edit_json.setFixedHeight(20)
        self.btn_edit_json.setStyleSheet("font-size: 11px;")
        self.btn_edit_json.clicked.connect(self.edit_events_requested.emit)
        ec_btn_lay.addWidget(self.btn_edit_json, 1)
        self.btn_clear_events = QPushButton("Xóa")
        self.btn_clear_events.setFixedHeight(20)
        self.btn_clear_events.setStyleSheet("font-size: 11px;")
        self.btn_clear_events.clicked.connect(self.clear_events_requested.emit)
        ec_btn_lay.addWidget(self.btn_clear_events)
        events_vbox.addLayout(ec_btn_lay)

        ai_lay.addWidget(events_box)
        self.card.set_settings_layout(ai_lay)

    def _on_density_changed(self, value):
        self.lbl_density_val.setText(f"{value}%")

    def set_events_status(self, message: str, is_success: bool):
        self.lbl_events_status.setText(message)
        color = "#34c759" if is_success else "#8e8e93"
        self.lbl_events_status.setStyleSheet(f"font-size: 11px; color: {color}; font-weight: 600; background: transparent;")

    def reset_defaults(self):
        self.card.set_checked(False)
        self.combo_style.setCurrentIndex(0)
        self.slider_density.setValue(70)
        self.lbl_density_val.setText("70%")

    def get_director_config(self, use_stk: bool, stk_positions: list, use_sfx: bool, sfx_flags: dict, sticker_folder: str = "") -> dict:
        return {
            "use_stickers": use_stk,
            "sticker_positions": stk_positions if use_stk else [],
            "sticker_folder": sticker_folder if use_stk else "",
            "use_sfx_in": sfx_flags.get("in", False) if use_sfx else False,
            "use_sfx_center": sfx_flags.get("center", False) if use_sfx else False,
            "use_sfx_out": sfx_flags.get("out", False) if use_sfx else False,
            "density": self.slider_density.value(),
            "style": self.combo_style.currentText()
        }


class StickersModuleSection(QObject):
    changed = Signal()

    def __init__(self, setup_ctrl_fn, create_form_fn, parent_widget=None):
        super().__init__(parent_widget)
        self._setup_ctrl = setup_ctrl_fn
        self._create_form = create_form_fn
        self.card = AutomationModuleCard("Lớp phủ B-roll", icon_name="sparkles", is_enabled=False)
        self.card.state_changed.connect(lambda _: self.changed.emit())
        self._build_ui()

    def _build_ui(self):
        lay_stk = self._create_form()
        
        bg_container = QWidget()
        bg_container.setMinimumHeight(32)
        bg_container.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        bg_row = QHBoxLayout(bg_container)
        bg_row.setContentsMargins(0, 0, 0, 0)
        bg_row.setSpacing(6)

        self.combo_broll = QComboBox()
        self.combo_broll.currentIndexChanged.connect(lambda _: self.changed.emit())
        bg_row.addWidget(self._setup_ctrl(self.combo_broll), 1)

        btn_open_bg = QPushButton(bg_container)
        btn_open_bg.setIcon(get_icon("folder_open", "#48484a", 14))
        btn_open_bg.setFixedSize(28, 28)
        btn_open_bg.setStyleSheet("QPushButton { background: rgba(0,0,0,0.03); border: 1px solid transparent; border-radius: 4px; } QPushButton:hover { background: rgba(0,0,0,0.08); }")
        btn_open_bg.setToolTip("Mở thư mục lớp phủ B-roll (Stickers/Memes/Video)")
        btn_open_bg.setCursor(Qt.PointingHandCursor)
        
        def _open_broll_dir():
            target_dir = os.path.join(config.ASSETS_DIR, "broll")
            os.makedirs(target_dir, exist_ok=True)
            open_directory(target_dir)
            
        btn_open_bg.clicked.connect(_open_broll_dir)
        bg_row.addWidget(btn_open_bg)
        lay_stk.addRow("Thư mục:", bg_container)

        self.spin_scale_stk = QSpinBox()
        self.spin_scale_stk.setRange(20, 100)
        self.spin_scale_stk.setSuffix("%")
        self.spin_scale_stk.valueChanged.connect(lambda _: self.changed.emit())
        lay_stk.addRow("Kích cỡ:", self._setup_ctrl(self.spin_scale_stk))

        pos_container = QWidget()
        pos_vbox = QVBoxLayout(pos_container)
        pos_vbox.setContentsMargins(0, 0, 0, 0)
        pos_vbox.setSpacing(4)

        self.chk_pos_center = QCheckBox("Giữa")
        self.chk_pos_top_left = QCheckBox("T.Trái")
        self.chk_pos_top_right = QCheckBox("T.Phải")
        self.chk_pos_bottom_left = QCheckBox("D.Trái")
        self.chk_pos_bottom_right = QCheckBox("D.Phải")

        self._pos_checkboxes = {
            "center": self.chk_pos_center, "top_left": self.chk_pos_top_left, "top_right": self.chk_pos_top_right,
            "bottom_left": self.chk_pos_bottom_left, "bottom_right": self.chk_pos_bottom_right
        }

        row1 = QHBoxLayout()
        row1.setContentsMargins(0, 0, 0, 0)
        row1.setSpacing(8)
        row1.addWidget(self.chk_pos_center)
        row1.addWidget(self.chk_pos_top_left)
        row1.addWidget(self.chk_pos_top_right)
        row1.addStretch()

        row2 = QHBoxLayout()
        row2.setContentsMargins(0, 0, 0, 0)
        row2.setSpacing(8)
        row2.addWidget(self.chk_pos_bottom_left)
        row2.addWidget(self.chk_pos_bottom_right)
        row2.addStretch()

        pos_vbox.addLayout(row1)
        pos_vbox.addLayout(row2)

        for chk in self._pos_checkboxes.values():
            chk.setChecked(True)
            chk.toggled.connect(lambda _: self.changed.emit())

        lay_stk.addRow("Vị trí:", pos_container)
        self.card.set_settings_layout(lay_stk)

    def get_selected_positions(self) -> List[str]:
        selected = [k for k, chk in self._pos_checkboxes.items() if chk.isChecked()]
        return selected if selected else ["center"]

    def refresh_assets(self):
        broll_dir = os.path.join(config.ASSETS_DIR, "broll")
        os.makedirs(broll_dir, exist_ok=True)
        folders = []
        try:
            folders = [d for d in os.listdir(broll_dir) if os.path.isdir(os.path.join(broll_dir, d))]
            folders.sort()
        except Exception:
            pass
            
        curr = self.combo_broll.currentText()
        self.combo_broll.blockSignals(True)
        self.combo_broll.clear()
        self.combo_broll.addItem("Tất cả")
        self.combo_broll.addItems(folders)
        if curr in folders:
            self.combo_broll.setCurrentText(curr)
        self.combo_broll.blockSignals(False)

    def apply_profile(self, prof: dict):
        self.spin_scale_stk.setValue(prof.get("sticker_default_scale", 50))

    def reset_defaults(self, prof: dict):
        self.card.set_checked(False)
        self.apply_profile(prof)
        for chk in self._pos_checkboxes.values():
            chk.setChecked(True)
        if hasattr(self, "combo_broll") and self.combo_broll.count() > 0:
            self.combo_broll.setCurrentIndex(0)

    def get_settings(self) -> dict:
        return {
            "enable_stickers": self.card.is_checked(),
            "sticker_folder": self.combo_broll.currentText() if hasattr(self, "combo_broll") else "Tất cả",
            "sticker_positions": self.get_selected_positions(),
            "sticker_default_scale": self.spin_scale_stk.value()
        }


class BackgroundModuleSection(QObject):
    changed = Signal()

    def __init__(self, setup_ctrl_fn, create_form_fn, parent_widget=None):
        super().__init__(parent_widget)
        self._setup_ctrl = setup_ctrl_fn
        self._create_form = create_form_fn
        self.card = AutomationModuleCard("Phông nền", icon_name="folder_open", is_enabled=False)
        self._build_ui()

    def _build_ui(self):
        lay_bg = self._create_form()
        bg_container = QWidget()
        # [FIX] Nâng trần cho Div chứa, chống QFormLayout ép lùn gây xén (clip) nút bấm
        bg_container.setMinimumHeight(32)
        bg_container.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        bg_row = QHBoxLayout(bg_container)
        bg_row.setContentsMargins(0, 0, 0, 0)
        bg_row.setSpacing(6)

        self.combo_bg = QComboBox()
        self.combo_bg.currentIndexChanged.connect(lambda _: self.changed.emit())
        bg_row.addWidget(self._setup_ctrl(self.combo_bg), 1)

        btn_open_bg = QPushButton(bg_container)
        btn_open_bg.setIcon(get_icon("folder_open", "#48484a", 14))
        # Tăng kích thước lên 28x28 để cân bằng với ComboBox, triệt tiêu viền 3D Native gây lẹm
        btn_open_bg.setFixedSize(28, 28)
        btn_open_bg.setStyleSheet("QPushButton { background: transparent; border: 1px solid transparent; border-radius: 4px; } QPushButton:hover { background: rgba(0,0,0,0.05); }")
        btn_open_bg.setToolTip("Mở thư mục phông nền trên máy")
        btn_open_bg.setCursor(Qt.PointingHandCursor)
        btn_open_bg.clicked.connect(lambda: open_directory(config.BACKGROUND_DIR))
        bg_row.addWidget(btn_open_bg)

        lay_bg.addRow("Hình/Video:", bg_container)
        self.card.set_settings_layout(lay_bg)

    def refresh_assets(self):
        bgs = scan_folder("background")
        curr_bg = self.combo_bg.currentText()
        self.combo_bg.blockSignals(True)
        self.combo_bg.clear()
        self.combo_bg.addItem("Tự động")
        self.combo_bg.addItems(bgs)
        if curr_bg in bgs: self.combo_bg.setCurrentText(curr_bg)
        self.combo_bg.blockSignals(False)

    def reset_defaults(self):
        self.card.set_checked(False)
        if self.combo_bg.count() > 0:
            self.combo_bg.setCurrentIndex(0)

    def get_settings(self) -> dict:
        return {
            "enable_bg": self.card.is_checked(),
            "selected_bg_file": self.combo_bg.currentText()
        }


class MusicModuleSection(QObject):
    changed = Signal()

    def __init__(self, setup_ctrl_fn, create_form_fn, parent_widget=None):
        super().__init__(parent_widget)
        self._setup_ctrl = setup_ctrl_fn
        self._create_form = create_form_fn
        self.card = AutomationModuleCard("Nhạc nền", icon_name="volume_1", is_enabled=False)
        self._build_ui()

    def _build_ui(self):
        lay_music = self._create_form()
        music_container = QWidget()
        # [FIX] Nâng trần cho Div chứa, chống QFormLayout ép lùn gây xén (clip) nút bấm
        music_container.setMinimumHeight(32)
        music_container.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        music_row = QHBoxLayout(music_container)
        music_row.setContentsMargins(0, 0, 0, 0)
        music_row.setSpacing(6)

        self.combo_music = QComboBox()
        self.combo_music.currentIndexChanged.connect(lambda _: self.changed.emit())
        music_row.addWidget(self._setup_ctrl(self.combo_music), 1)

        btn_open_music = QPushButton(music_container)
        btn_open_music.setIcon(get_icon("folder_open", "#48484a", 14))
        # Tăng kích thước lên 28x28 để cân bằng với ComboBox, triệt tiêu viền 3D Native gây lẹm
        btn_open_music.setFixedSize(28, 28)
        btn_open_music.setStyleSheet("QPushButton { background: transparent; border: 1px solid transparent; border-radius: 4px; } QPushButton:hover { background: rgba(0,0,0,0.05); }")
        btn_open_music.setToolTip("Mở thư mục nhạc trên máy")
        btn_open_music.setCursor(Qt.PointingHandCursor)
        btn_open_music.clicked.connect(lambda: open_directory(os.path.join(config.ASSETS_DIR, "music")))
        music_row.addWidget(btn_open_music)

        lay_music.addRow("Bài nhạc:", music_container)

        self.spin_bgm_vol = QSpinBox()
        self.spin_bgm_vol.setRange(-36, 0)
        self.spin_bgm_vol.setSuffix(" dB")
        self.spin_bgm_vol.valueChanged.connect(lambda _: self.changed.emit())
        lay_music.addRow("Âm lượng:", self._setup_ctrl(self.spin_bgm_vol))

        self.chk_ducking = AppleSwitch()
        self.chk_ducking.setChecked(True)
        self.chk_ducking.toggled.connect(lambda _: self.changed.emit())
        lay_music.addRow(make_switch_row("Hạ âm khi có thoại:", "Tự động hạ âm lượng nhạc nền khi nhân vật phát âm", self.chk_ducking))

        self.card.set_settings_layout(lay_music)

    def refresh_assets(self):
        musics = scan_folder("music")
        curr_m = self.combo_music.currentText()
        self.combo_music.blockSignals(True)
        self.combo_music.clear()
        self.combo_music.addItem("Tự động")
        self.combo_music.addItems(musics)
        if curr_m in musics: self.combo_music.setCurrentText(curr_m)
        self.combo_music.blockSignals(False)

    def apply_profile(self, prof: dict):
        self.spin_bgm_vol.setValue(prof.get("bgm_volume_db", -18))

    def reset_defaults(self, prof: dict):
        self.card.set_checked(False)
        self.apply_profile(prof)
        if self.combo_music.count() > 0:
            self.combo_music.setCurrentIndex(0)
        self.chk_ducking.setChecked(True)

    def get_settings(self) -> dict:
        return {
            "enable_music": self.card.is_checked(),
            "selected_music": self.combo_music.currentText(),
            "bgm_volume_db": self.spin_bgm_vol.value(),
            "bgm_ducking": self.chk_ducking.isChecked()
        }


class SfxModuleSection(QObject):
    changed = Signal()

    def __init__(self, setup_ctrl_fn, create_form_fn, parent_widget=None):
        super().__init__(parent_widget)
        self._setup_ctrl = setup_ctrl_fn
        self._create_form = create_form_fn
        self.card = AutomationModuleCard("Hiệu ứng SFX", icon_name="volume_2", is_enabled=False)
        self._build_ui()

    def _build_ui(self):
        lay_sfx = self._create_form()
        sfx_container = QWidget()
        sfx_box = QHBoxLayout(sfx_container)
        sfx_box.setContentsMargins(0, 0, 0, 0)
        sfx_box.setSpacing(8)

        self.chk_sfx_in = QCheckBox("Đầu")
        self.chk_sfx_center = QCheckBox("Nhấn")
        self.chk_sfx_out = QCheckBox("Cuối")
        for chk in (self.chk_sfx_in, self.chk_sfx_center, self.chk_sfx_out):
            chk.setChecked(True)
            chk.toggled.connect(lambda _: self.changed.emit())
            sfx_box.addWidget(chk)
        sfx_box.addStretch()

        lay_sfx.addRow("Vị trí nổ:", sfx_container)
        self.card.set_settings_layout(lay_sfx)

    def get_flags(self) -> dict:
        return {
            "in": self.chk_sfx_in.isChecked(),
            "center": self.chk_sfx_center.isChecked(),
            "out": self.chk_sfx_out.isChecked()
        }

    def reset_defaults(self):
        self.card.set_checked(False)
        for chk in (self.chk_sfx_in, self.chk_sfx_center, self.chk_sfx_out):
            chk.setChecked(True)

    def get_settings(self) -> dict:
        flags = self.get_flags()
        return {
            "enable_sfx": self.card.is_checked(),
            "enable_sfx_in": flags["in"],
            "enable_sfx_center": flags["center"],
            "enable_sfx_out": flags["out"]
        }
