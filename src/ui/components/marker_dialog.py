# -*- coding: utf-8 -*-
from PySide6.QtWidgets import QDialog, QFormLayout, QLineEdit, QComboBox, QPlainTextEdit, QDialogButtonBox, QLabel, QCheckBox
from PySide6.QtGui import QPixmap, QColor, QIcon

# Bảng màu marker như Premiere (tên hiển thị, mã màu lưu trong dự án)
MARKER_COLORS = [
    ("Xanh lá", "#43a047"), ("Đỏ", "#e53935"), ("Tím", "#8e24aa"), ("Cam", "#fb8c00"),
    ("Vàng", "#fdd835"), ("Trắng", "#e0e0e0"), ("Xanh dương", "#1e88e5"), ("Lục lam", "#00acc1"),
]


def _fmt(ms: float) -> str:
    s = max(0.0, ms / 1000.0)
    return f"{int(s // 60)}:{s % 60:06.3f}"


class MarkerDialog(QDialog):
    """Sửa tên / màu / ghi chú của một marker (bấm đúp vào marker trên timeline)."""

    def __init__(self, marker: dict, span_ms: tuple[float, float], on_clip: str = "", parent=None, read_only: bool = False):
        super().__init__(parent)
        self.setWindowTitle("Marker (Chỉ xem)" if read_only else "Marker")
        self.setMinimumWidth(360)
        lay = QFormLayout(self)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.setSpacing(8)

        start, end = span_ms
        where = f"{_fmt(start)}" if end <= start else f"{_fmt(start)} – {_fmt(end)} ({(end - start) / 1000:.2f}s)"
        lay.addRow("Vị trí:", QLabel(where + (f"  ·  clip {on_clip}" if on_clip else "")))

        self.txt_name = QLineEdit(marker.get("name", ""))
        lay.addRow("Tên:", self.txt_name)

        self.cmb_color = QComboBox()
        for label, code in MARKER_COLORS:
            pix = QPixmap(12, 12)
            pix.fill(QColor(code))
            self.cmb_color.addItem(QIcon(pix), label, code)
        idx = self.cmb_color.findData(marker.get("color", MARKER_COLORS[0][1]))
        self.cmb_color.setCurrentIndex(max(0, idx))
        lay.addRow("Màu:", self.cmb_color)

        self.txt_note = QPlainTextEdit(marker.get("note", ""))
        self.txt_note.setPlaceholderText("Ghi chú / Comment cho AI (LLM) sửa phụ đề trong vùng này, hoặc từ khóa gợi ý cho Whisper...")
        self.txt_note.setFixedHeight(80)
        lay.addRow("Ghi chú:", self.txt_note)

        self.chk_locked = QCheckBox("Khoá marker (chặn kéo và xoá)")
        self.chk_locked.setChecked(bool(marker.get("locked", False)))
        lay.addRow("", self.chk_locked)

        if read_only:
            for w in (self.txt_name, self.cmb_color, self.txt_note, self.chk_locked):
                w.setEnabled(False)
            buttons = QDialogButtonBox(QDialogButtonBox.Close)
            buttons.button(QDialogButtonBox.Close).setText("Đóng")
            buttons.rejected.connect(self.reject)
            buttons.accepted.connect(self.reject)
        else:
            buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
            btn_ok = buttons.button(QDialogButtonBox.Ok)
            btn_ok.setText("Lưu")
            btn_ok.setObjectName("primaryButton")
            buttons.button(QDialogButtonBox.Cancel).setText("Huỷ")
            buttons.accepted.connect(self.accept)
            buttons.rejected.connect(self.reject)
        lay.addRow(buttons)

    def values(self) -> dict:
        return {"name": self.txt_name.text().strip(), "color": self.cmb_color.currentData(),
                "note": self.txt_note.toPlainText().strip(), "locked": self.chk_locked.isChecked()}
