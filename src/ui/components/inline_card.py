# -*- coding: utf-8 -*-
import weakref
from PySide6.QtWidgets import (
    QFrame, QDialog, QPushButton, QToolButton, QSizePolicy, QVBoxLayout, QHBoxLayout,
    QLabel, QLineEdit, QDoubleSpinBox, QWidget, QScrollArea
)
from PySide6.QtCore import Qt, QTimer, QSize
from src.ui import design_tokens as T
from src.ui.icons import get_icon
from src.ui.theme_manager import theme

_QWIDGETSIZE_MAX = 16777215


class _AdaptiveScrollArea(QScrollArea):
    """Vùng cuộn tự co vừa nội dung với form nhỏ và giới hạn tối đa với form lớn."""
    MAX_HEIGHT = 640

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("inlineCardScroll")
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)

    def sizeHint(self) -> QSize:
        w = self.widget()
        if w is not None:
            h = w.sizeHint().height()
            if h <= 0:
                h = w.minimumSizeHint().height()
            return QSize(super().sizeHint().width(), min(max(h + 2, 48), self.MAX_HEIGHT))
        return super().sizeHint()

    def minimumSizeHint(self) -> QSize:
        return QSize(0, min(self.sizeHint().height(), 160))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        w = self.widget()
        if w is not None:
            w.setMaximumWidth(max(0, self.viewport().width()))


class InlineCard(QFrame):
    """
    Thẻ mở rộng nhúng trực tiếp vào panel thay cho popup:
    - Header gọn với icon theo theme, tiêu đề, gợi ý phím Esc và nút đóng.
    - Nội dung đặt trong vùng cuộn thích ứng, không làm bẹp danh sách bên dưới khi form cao.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("inlineCard")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
        self._dialog: QDialog | None = None
        self._on_accept = None
        self._icon_name = "sliders"

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 4, 10, 6)
        root.setSpacing(0)

        self._surface = QFrame(self)
        self._surface.setObjectName("inlineCardSurface")
        self._surface.setAttribute(Qt.WA_StyledBackground, True)
        surface_lay = QVBoxLayout(self._surface)
        surface_lay.setContentsMargins(0, 0, 0, 0)
        surface_lay.setSpacing(0)

        header = QFrame(self._surface)
        header.setObjectName("inlineCardHeader")
        header.setAttribute(Qt.WA_StyledBackground, True)
        header.setFixedHeight(36)
        h_lay = QHBoxLayout(header)
        h_lay.setContentsMargins(12, 2, 8, 0)
        h_lay.setSpacing(8)

        self._icon_label = QLabel(header)
        self._icon_label.setFixedSize(16, 16)
        self._icon_label.setAlignment(Qt.AlignCenter)
        h_lay.addWidget(self._icon_label)

        self.lbl_title = QLabel("", header)
        self.lbl_title.setObjectName("inlineCardTitle")
        h_lay.addWidget(self.lbl_title, 1)

        self._btn_close = QToolButton(header)
        self._btn_close.setObjectName("inlineCardCloseBtn")
        self._btn_close.setFixedSize(24, 24)
        self._btn_close.setCursor(Qt.PointingHandCursor)
        self._btn_close.setToolTip("Đóng (Esc)")
        self._btn_close.clicked.connect(self.cancel)
        h_lay.addWidget(self._btn_close)

        surface_lay.addWidget(header)

        self._scroll = _AdaptiveScrollArea(self._surface)
        self.inner_widget = QWidget(self._scroll)
        self.inner_widget.setObjectName("inlineCardBody")
        self.inner_widget.setAttribute(Qt.WA_StyledBackground, True)
        self.inner_widget.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.content_layout = QVBoxLayout(self.inner_widget)
        self.content_layout.setContentsMargins(12, 2, 12, 12)
        self.content_layout.setSpacing(8)
        self._scroll.setWidget(self.inner_widget)
        surface_lay.addWidget(self._scroll)
        root.addWidget(self._surface)

        self._refresh_icons()
        self_ref = weakref.ref(self)

        def _on_theme(mode: str = ""):
            obj = self_ref()
            if obj is not None:
                try:
                    obj._on_theme_changed(mode)
                except RuntimeError:
                    pass

        self._theme_slot = _on_theme
        theme.theme_changed.connect(self._theme_slot)
        self.destroyed.connect(lambda *_: self._disconnect_theme_slot(self._theme_slot))
        self.hide()

    @staticmethod
    def _disconnect_theme_slot(slot):
        try:
            theme.theme_changed.disconnect(slot)
        except (RuntimeError, TypeError):
            pass

    def _refresh_icons(self):
        self._icon_label.setPixmap(get_icon(self._icon_name, "primary", 15).pixmap(15, 15))
        self._btn_close.setIcon(get_icon("close", "text_muted", 12))

    def _on_theme_changed(self, _mode: str):
        self._refresh_icons()

    def _disconnect_theme_signal(self):
        try:
            theme.theme_changed.disconnect(self._on_theme_changed)
        except (RuntimeError, TypeError):
            pass

    @property
    def is_open(self) -> bool:
        return self._dialog is not None

    @property
    def current(self) -> QDialog | None:
        return self._dialog

    def present(self, dialog: QDialog, on_accept=None, title: str | None = None, icon: str = "sliders"):
        """Hiện dialog trong thẻ. on_accept(dialog) chạy khi người dùng bấm nút đồng ý của dialog."""
        self.cancel()
        self._icon_name = icon or "sliders"
        self._refresh_icons()

        dialog.setParent(self.inner_widget)
        dialog.setWindowFlags(Qt.Widget)
        # Hộp thoại cũ đặt kích thước cố định cho cửa sổ nổi: trong thẻ phải co giãn theo bề rộng panel
        dialog.setMinimumSize(0, 0)
        dialog.setMaximumSize(_QWIDGETSIZE_MAX, _QWIDGETSIZE_MAX)
        dialog.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.lbl_title.setText(title or dialog.windowTitle())
        self.content_layout.addWidget(dialog)
        dialog.accepted.connect(lambda: self._finish(True))
        dialog.rejected.connect(lambda: self._finish(False))
        self._dialog, self._on_accept = dialog, on_accept
        self.show()
        dialog.show()
        self._scroll.updateGeometry()
        self.updateGeometry()
        # Đặt focus vào ô nhập đầu tiên để gõ ngay (như popup cũ)
        QTimer.singleShot(0, lambda: dialog.focusNextChild() if self._dialog is dialog else None)

    def cancel(self):
        if self._dialog is not None:
            self._dialog.reject()

    def _finish(self, accepted: bool):
        dialog, callback = self._dialog, self._on_accept
        if dialog is None:
            return
        self._dialog = self._on_accept = None
        self.content_layout.removeWidget(dialog)
        self.hide()
        if accepted and callback:
            callback(dialog)
        dialog.deleteLater()


class _FormDialog(QDialog):
    """Form nhỏ nhúng vào InlineCard: nội dung + hàng nút Huỷ / Đồng ý (Enter = đồng ý, Esc = huỷ)."""

    def __init__(self, title: str, ok_text: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self._lay = QVBoxLayout(self)
        self._lay.setContentsMargins(0, 0, 0, 0)
        self._lay.setSpacing(10)
        self._buttons = QHBoxLayout()
        self._buttons.setSpacing(8)
        self._buttons.addStretch(1)
        btn_cancel = QPushButton("Huỷ", self)
        btn_cancel.setFixedHeight(T.CONTROL_HEIGHT + 4)
        btn_cancel.clicked.connect(self.reject)
        self.btn_ok = QPushButton(ok_text, self)
        self.btn_ok.setObjectName("primaryButton")
        self.btn_ok.setDefault(True)
        self.btn_ok.setFixedHeight(T.CONTROL_HEIGHT + 4)
        self.btn_ok.clicked.connect(self.accept)
        self._buttons.addWidget(btn_cancel)
        self._buttons.addWidget(self.btn_ok)

    def _finish_layout(self):
        self._lay.addLayout(self._buttons)


class NameForm(_FormDialog):
    """Nhập một tên (dự án, mẫu cấu hình...) thay cho QInputDialog.getText."""

    def __init__(self, title: str, label: str, text: str = "", ok_text: str = "Đồng ý", parent=None):
        super().__init__(title, ok_text, parent)
        hint = QLabel(label, self)
        hint.setObjectName("settingsHint")
        hint.setWordWrap(True)
        self._lay.addWidget(hint)
        self.edit = QLineEdit(text, self)
        self.edit.setFixedHeight(T.CONTROL_HEIGHT + 4)
        self.edit.selectAll()
        self.edit.returnPressed.connect(self.accept)
        self.edit.textChanged.connect(lambda t: self.btn_ok.setEnabled(bool(t.strip())))
        self._lay.addWidget(self.edit)
        self._finish_layout()

    def value(self) -> str:
        return self.edit.text().strip()


class SpeedForm(_FormDialog):
    """Tốc độ clip (Ctrl+F) thay cho QInputDialog.getDouble: nút nhanh + ô số."""
    PRESETS = (0.5, 0.75, 1.0, 1.25, 1.5, 2.0)

    def __init__(self, clip_count: int, current: float, parent=None):
        super().__init__(f"Tốc độ clip — {clip_count} clip đang chọn", "Áp dụng", parent)
        row = QHBoxLayout()
        row.setSpacing(6)
        self.spin = QDoubleSpinBox(self)
        self.spin.setRange(0.25, 4.0)
        self.spin.setDecimals(2)
        self.spin.setSingleStep(0.05)
        self.spin.setSuffix("x")
        self.spin.setFixedHeight(T.CONTROL_HEIGHT + 4)
        self.spin.setValue(current)
        for sp in self.PRESETS:
            b = QPushButton(f"{sp:g}x", self)
            b.setObjectName("speedPresetBtn")
            b.setCheckable(True)
            b.setChecked(abs(sp - current) < 1e-6)
            b.setFixedSize(46, T.CONTROL_HEIGHT + 2)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, v=sp: self.spin.setValue(v))
            row.addWidget(b)
        row.addStretch(1)
        row.addWidget(QLabel("Tuỳ chỉnh:", self))
        row.addWidget(self.spin)
        holder = QWidget(self)
        holder.setLayout(row)
        self._lay.addWidget(holder)
        self._finish_layout()

    def value(self) -> float:
        return float(self.spin.value())
