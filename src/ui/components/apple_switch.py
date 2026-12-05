# -*- coding: utf-8 -*-
import time
from PySide6.QtCore import Qt, Property, QRectF, Signal, QTimer
from PySide6.QtGui import QPainter, QBrush, QColor
from PySide6.QtWidgets import (
    QCheckBox, QWidget, QHBoxLayout, QLabel, QPushButton, QDoubleSpinBox
)
from src.ui.icons import get_icon
from src.ui.theme_manager import theme
from src.ui.refresh_rate import frame_interval_ms, configure_precise_timer


class AppleSwitch(QCheckBox):
    """Công tắc trượt Animated phong cách Apple iOS/macOS chuẩn mực (>=120fps)."""
    _ANIM_DURATION_SEC = 0.110

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(34, 18)
        self.setCursor(Qt.PointingHandCursor)
        self._thumb_pos = 1.0 if self.isChecked() else 0.0
        self._anim_start_pos = self._thumb_pos
        self._anim_target_pos = self._thumb_pos
        self._anim_t0 = 0.0
        self._anim_timer = QTimer(self)
        configure_precise_timer(self._anim_timer, frame_interval_ms(self))
        self._anim_timer.timeout.connect(self._tick_anim)
        self.toggled.connect(self._handle_toggled)

    def _get_thumb_pos(self) -> float:
        return self._thumb_pos

    def _set_thumb_pos(self, val: float):
        self._thumb_pos = val
        self.update()

    thumb_pos = Property(float, _get_thumb_pos, _set_thumb_pos)

    def _tick_anim(self):
        elapsed = time.perf_counter() - self._anim_t0
        p = min(1.0, max(0.0, elapsed / self._ANIM_DURATION_SEC))
        # OutCubic mượt ở tần số quét cao >=120Hz
        eased = 1.0 - (1.0 - p) ** 3
        self._thumb_pos = self._anim_start_pos + (self._anim_target_pos - self._anim_start_pos) * eased
        self.update()
        if p >= 1.0:
            self._thumb_pos = self._anim_target_pos
            self._anim_timer.stop()

    def _handle_toggled(self, checked: bool):
        self._anim_timer.stop()
        configure_precise_timer(self._anim_timer, frame_interval_ms(self))
        self._anim_start_pos = self._thumb_pos
        self._anim_target_pos = 1.0 if checked else 0.0
        self._anim_t0 = time.perf_counter()
        self._anim_timer.start()

    def setChecked(self, checked: bool):
        self._anim_timer.stop()
        super().setChecked(checked)
        self._thumb_pos = 1.0 if checked else 0.0
        self.update()

    def hitButton(self, pos):
        return self.rect().contains(pos)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        r = h / 2.0

        # Nội suy màu nền tắt -> bật. Trạng thái bật dùng màu nhấn (primary) theo design system, không dùng xanh lá
        # để màu xanh chỉ mang nghĩa "thành công"
        c_off = theme.qcolor("surface_highest")
        c_on = theme.qcolor("primary")
        t = self._thumb_pos
        bg_color = QColor(
            int(c_off.red() + (c_on.red() - c_off.red()) * t),
            int(c_off.green() + (c_on.green() - c_off.green()) * t),
            int(c_off.blue() + (c_on.blue() - c_off.blue()) * t)
        )

        painter.setPen(Qt.NoPen)
        painter.setBrush(QBrush(bg_color))
        painter.drawRoundedRect(0, 0, w, h, r, r)

        # Vẽ viên bi tròn (Thumb)
        thumb_d = h - 4
        thumb_x = 2.0 + (w - h) * t
        thumb_y = 2.0
        # Viên bi luôn trắng ở cả 2 theme: nổi trên nền tắt lẫn nền primary
        painter.setBrush(QBrush(QColor("#FFFFFF")))
        painter.drawEllipse(QRectF(thumb_x, thumb_y, thumb_d, thumb_d))


class StudioSegmentedControl(QWidget):
    """Thanh chuyển chế độ Capsule Pill phong cách Apple macOS / DaVinci Resolve."""
    currentIndexChanged = Signal(int)

    def __init__(self, items: list[str], icons: list[str] = None, parent=None):
        super().__init__(parent)
        self.setFixedHeight(24)
        self._current_index = 0
        self._buttons: list[QPushButton] = []

        layout = QHBoxLayout(self)
        layout.setContentsMargins(2, 2, 2, 2)
        layout.setSpacing(2)

        self.setStyleSheet(
            "StudioSegmentedControl {"
            "  background-color: #e5e5ea;"
            "  border-radius: 6px;"
            "  border: 1px solid rgba(0,0,0,0.04);"
            "}"
        )

        for idx, text in enumerate(items):
            btn = QPushButton(text, self)
            if icons and idx < len(icons) and icons[idx]:
                btn.setIcon(get_icon(icons[idx], "#1d1d1f" if idx == 0 else "#636366", 12))
            btn.setCheckable(True)
            btn.setChecked(idx == 0)
            btn.setFixedHeight(20)
            btn.setCursor(Qt.PointingHandCursor)
            self._apply_style(btn, idx == 0)
            btn.clicked.connect(lambda _, i=idx: self.setCurrentIndex(i))
            layout.addWidget(btn, 1)
            self._buttons.append(btn)

    def _apply_style(self, btn: QPushButton, is_active: bool):
        if is_active:
            btn.setStyleSheet(
                "QPushButton {"
                "  background-color: #ffffff;"
                "  color: #1d1d1f;"
                "  font-weight: 600;"
                "  font-size: 11px;"
                "  border: 1px solid rgba(0,0,0,0.08);"
                "  border-radius: 4px;"
                "}"
            )
        else:
            btn.setStyleSheet(
                "QPushButton {"
                "  background-color: transparent;"
                "  color: #636366;"
                "  font-weight: 500;"
                "  font-size: 11px;"
                "  border: none;"
                "  border-radius: 4px;"
                "}"
                "QPushButton:hover { color: #1d1d1f; }"
            )

    def currentIndex(self) -> int:
        return self._current_index

    def setCurrentIndex(self, index: int):
        if index < 0 or index >= len(self._buttons) or index == self._current_index:
            return
        self._current_index = index
        for idx, btn in enumerate(self._buttons):
            is_active = (idx == index)
            btn.setChecked(is_active)
            self._apply_style(btn, is_active)
        self.currentIndexChanged.emit(index)


def make_switch_row(label_text: str, tooltip_text: str, switch_widget: QWidget, is_bold: bool = False) -> QWidget:
    """Helper tạo dòng cài đặt Apple: Cột trái (Nhãn & Tooltip) | Cột phải (Switch trượt)."""
    row_w = QWidget()
    row_lay = QHBoxLayout(row_w)
    row_lay.setContentsMargins(0, 2, 0, 2)
    row_lay.setSpacing(8)

    lbl = QLabel(label_text, row_w)
    font_style = "font-size: 12px; font-weight: 600; color: #1d1d1f;" if is_bold else "font-size: 12px; color: #1d1d1f;"
    lbl.setStyleSheet(font_style)
    if tooltip_text:
        lbl.setToolTip(tooltip_text)
        switch_widget.setToolTip(tooltip_text)

    row_lay.addWidget(lbl, 1)
    row_lay.addWidget(switch_widget, 0, Qt.AlignRight | Qt.AlignVCenter)
    return row_w


def make_dual_spin_row(label_text: str, spin_in: QDoubleSpinBox, spin_out: QDoubleSpinBox) -> QWidget:
    """Gom 2 ô SpinBox In & Out lên 1 dòng duy nhất chuẩn Pro NLE Inspector."""
    row_w = QWidget()
    row_lay = QHBoxLayout(row_w)
    row_lay.setContentsMargins(0, 2, 0, 2)
    row_lay.setSpacing(8)

    lbl = QLabel(label_text, row_w)
    lbl.setStyleSheet("font-size: 12px; color: #1d1d1f;")
    row_lay.addWidget(lbl, 1)

    box_spins = QWidget(row_w)
    box_lay = QHBoxLayout(box_spins)
    box_lay.setContentsMargins(0, 0, 0, 0)
    box_lay.setSpacing(4)

    lbl_in = QLabel("In:", box_spins)
    lbl_in.setStyleSheet("font-size: 11px; color: #8e8e93; font-weight: 500;")
    box_lay.addWidget(lbl_in)
    spin_in.setFixedWidth(62)
    box_lay.addWidget(spin_in)

    lbl_out = QLabel("Out:", box_spins)
    lbl_out.setStyleSheet("font-size: 11px; color: #8e8e93; font-weight: 500;")
    box_lay.addWidget(lbl_out)
    spin_out.setFixedWidth(62)
    box_lay.addWidget(spin_out)

    row_lay.addWidget(box_spins, 0, Qt.AlignRight | Qt.AlignVCenter)
    return row_w
