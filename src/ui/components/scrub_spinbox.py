# -*- coding: utf-8 -*-
"""Ô số kéo-để-chỉnh kiểu DaVinci: bấm giữ rồi kéo ngang để tăng/giảm, bấm nhanh để gõ số.

Tách khỏi vad_panel.py cũ (đã bỏ cùng chức năng VAD ở trang Âm thanh) vì hộp thoại Tái cấu trúc vẫn dùng.
"""
from PySide6.QtCore import Qt, Signal, QEvent
from PySide6.QtWidgets import QSpinBox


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

