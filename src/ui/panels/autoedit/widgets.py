# -*- coding: utf-8 -*-
from typing import Tuple
from PySide6.QtCore import Qt, Signal, QRectF, QPointF
from PySide6.QtGui import QPainter, QPen, QBrush, QColor
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QPlainTextEdit, QDialog, QApplication
)
from src.ui.components.collapsible_section import CollapsibleSection
from src.ui.theme_manager import theme


class InteractiveFramingCanvas(QWidget):
    focus_changed = Signal(float, float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(76, 88)
        self.format_mode = "vertical"
        self.focus_x = 0.0
        self.focus_y = -0.15
        self.is_dragging = False
        self.setCursor(Qt.CrossCursor)
        self.setToolTip("Kéo thả điểm neo: Định vị khuôn mặt theo Quy tắc 1/3 (Rule of Thirds)")

    def set_format(self, fmt: str):
        self.format_mode = fmt.lower()
        self.update()

    def set_focus(self, x: float, y: float):
        self.focus_x = max(-0.45, min(0.45, float(x)))
        self.focus_y = max(-0.45, min(0.45, float(y)))
        self.update()

    def get_focus(self) -> Tuple[float, float]:
        return self.focus_x, self.focus_y

    def _get_canvas_rect(self) -> QRectF:
        w, h = self.width(), self.height()
        target_ratio = 9.0 / 16.0 if self.format_mode == "vertical" else (16.0 / 9.0 if self.format_mode == "horizontal" else 1.0)
        avail_w, avail_h = max(w - 6, 14), max(h - 6, 14)
        if avail_w / max(avail_h, 1) > target_ratio:
            box_h = avail_h
            box_w = box_h * target_ratio
        else:
            box_w = avail_w
            box_h = box_w / target_ratio
        return QRectF((w - box_w) / 2.0, (h - box_h) / 2.0, box_w, box_h)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = self._get_canvas_rect()

        painter.setBrush(QBrush(theme.qcolor("#1c1c1e")))
        painter.setPen(QPen(theme.qcolor("#3a3a3c"), 1.0))
        painter.drawRoundedRect(rect, 3, 3)

        pen_grid = QPen(QColor(255, 255, 255, 30), 1, Qt.DashLine)
        painter.setPen(pen_grid)
        x1 = rect.left() + rect.width() / 3.0
        x2 = rect.left() + rect.width() * 2.0 / 3.0
        y1 = rect.top() + rect.height() / 3.0
        y2 = rect.top() + rect.height() * 2.0 / 3.0
        painter.drawLine(QPointF(x1, rect.top()), QPointF(x1, rect.bottom()))
        painter.drawLine(QPointF(x2, rect.top()), QPointF(x2, rect.bottom()))
        painter.drawLine(QPointF(rect.left(), y1), QPointF(rect.right(), y1))
        painter.drawLine(QPointF(rect.left(), y2), QPointF(rect.right(), y2))

        cx = rect.center().x() + self.focus_x * rect.width()
        cy = rect.center().y() + self.focus_y * rect.height()

        painter.setBrush(QBrush(QColor(0, 122, 255, 60)))
        painter.setPen(QPen(theme.qcolor("#007aff"), 1.4))
        painter.drawEllipse(QPointF(cx, cy), 6, 6)
        painter.setBrush(QBrush(theme.qcolor("#ffffff")))
        painter.drawEllipse(QPointF(cx, cy), 2.0, 2.0)

    def _update_from_mouse(self, pos):
        rect = self._get_canvas_rect()
        if rect.width() <= 0 or rect.height() <= 0: return
        self.focus_x = max(-0.45, min(0.45, (pos.x() - rect.center().x()) / rect.width()))
        self.focus_y = max(-0.45, min(0.45, (pos.y() - rect.center().y()) / rect.height()))
        self.update()
        self.focus_changed.emit(self.focus_x, self.focus_y)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.is_dragging = True
            self._update_from_mouse(event.position())

    def mouseMoveEvent(self, event):
        if self.is_dragging:
            self._update_from_mouse(event.position())

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.is_dragging = False


class EventsInputDialog(QDialog):
    def __init__(self, current_json="", parent=None):
        super().__init__(parent)
        self.setWindowTitle("Sự kiện")
        self.resize(400, 260)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(2, 2, 2, 2)
        layout.setSpacing(6)

        lbl = QLabel("Danh sách sự kiện JSON:")
        lbl.setStyleSheet("font-weight: 600; font-size: 12px; background: transparent;")
        layout.addWidget(lbl)

        self.txt_json = QPlainTextEdit(self)
        self.txt_json.setPlaceholderText('[{"srt_id": 1, "sticker": "icon.png", "sfx_in": "Pop.mp3"}]')
        self.txt_json.setPlainText(current_json)
        layout.addWidget(self.txt_json)

        btn_box = QHBoxLayout()
        self.btn_paste_clip = QPushButton("Dán", self)
        self.btn_paste_clip.setFixedHeight(24)
        self.btn_paste_clip.clicked.connect(self._paste_from_clipboard)
        btn_box.addWidget(self.btn_paste_clip)
        btn_box.addStretch()

        btn_cancel = QPushButton("Hủy", self)
        btn_cancel.setFixedHeight(24)
        btn_cancel.clicked.connect(self.reject)
        btn_box.addWidget(btn_cancel)

        btn_ok = QPushButton("Lưu", self)
        btn_ok.setObjectName("primaryButton")
        btn_ok.setFixedHeight(24)
        btn_ok.clicked.connect(self.accept)
        btn_box.addWidget(btn_ok)
        layout.addLayout(btn_box)

    def _paste_from_clipboard(self):
        clip_text = QApplication.clipboard().text().strip()
        if clip_text:
            self.txt_json.setPlainText(clip_text)

    def get_json_text(self) -> str:
        return self.txt_json.toPlainText().strip()


class AutomationModuleCard(CollapsibleSection):
    """Wrapper tương thích ngược: Trạm trung chuyển kế thừa kiến trúc mới của CollapsibleSection."""
    state_changed = Signal(bool)

    def __init__(self, title: str, icon_name: str = "sliders", is_enabled: bool = False, parent=None):
        # Kích hoạt toàn bộ sức mạnh của CollapsibleSection mới (Switch, Datagrid style)
        super().__init__(
            title=title, 
            icon_name=icon_name, 
            is_expanded=is_enabled, 
            card_style="datagrid", 
            has_switch=True, 
            is_enabled=is_enabled, 
            parent=parent
        )

    # Các hàm giao tiếp cũ (is_checked, set_checked, toggle, set_settings_layout)
    # đều đã được hỗ trợ trực tiếp và an toàn từ lớp cha CollapsibleSection.
