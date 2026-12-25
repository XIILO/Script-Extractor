# -*- coding: utf-8 -*-
"""Nút tròn tải model tích hợp: tải nền, vòng tiến độ vẽ ngay trên nút, không mở thêm hộp thoại."""
from __future__ import annotations

import threading

from PySide6.QtCore import QCoreApplication, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QIcon, QPainter, QPen
from PySide6.QtWidgets import QPushButton

from src.core.event_bus import event_bus
from src.services import local_llm
from src.ui.background import run_in_background
from src.ui.components.themed_confirm_dialog import ThemedConfirmDialog
from src.ui.icons import get_icon
from src.ui.theme_manager import theme

RING_W = 2
DIAMETER = 28  # bằng chiều cao thực của ô chọn bên cạnh


class ModelDownloadButton(QPushButton):
    _progress = Signal(int)  # phần trăm, phát từ luồng nền

    def __init__(self, parent=None):
        super().__init__(parent)
        self._cancel: threading.Event | None = None
        self._percent = 0
        inner = DIAMETER - 2  # QSS tính min/max không gồm viền 1px và đè lên setFixedSize, nên phải khai ở đây mới tròn
        self.setObjectName("modelDownloadButton")
        self.setFixedSize(DIAMETER, DIAMETER)
        self.setIconSize(QSize(14, 14))
        self.setStyleSheet(
            "QPushButton#modelDownloadButton { background-color: @{surface}; color: @{text}; "
            f"border: 1px solid @{{outline_variant}}; border-radius: {DIAMETER // 2}px; "
            f"min-width: {inner}px; max-width: {inner}px; min-height: {inner}px; max-height: {inner}px; "
            "padding: 0px; font-size: 9px; font-weight: 600; }"
            "QPushButton#modelDownloadButton:hover:enabled { background-color: @{primary_container}; }"
        )
        self.clicked.connect(self._on_clicked)
        self._progress.connect(self._on_progress)
        # Thoát app giữa chừng: báo luồng tải dừng, nếu không tiến trình treo chờ tải xong
        QCoreApplication.instance().aboutToQuit.connect(self.cancel)
        self.refresh()

    @property
    def is_downloading(self) -> bool:
        return self._cancel is not None

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()  # model có thể vừa được tải từ lệnh Dịch

    def refresh(self) -> None:
        missing = local_llm.missing_bytes()
        busy = self.is_downloading
        self.setEnabled(busy or bool(missing))
        self.setCursor(Qt.PointingHandCursor if self.isEnabled() else Qt.ArrowCursor)
        self.setText(str(self._percent) if busy else "")
        if busy:
            self.setIcon(QIcon())
            tip = f"Đang tải {local_llm.MODEL_LABEL}: {self._percent}%. Bấm để dừng."
        elif missing:
            self.setIcon(get_icon("import", "primary", 14))
            tip = f"Tải {local_llm.MODEL_LABEL} ({missing / 1e9:.1f} GB) về máy"
        else:
            self.setIcon(get_icon("check", "text_secondary", 14))
            tip = f"Đã có {local_llm.MODEL_LABEL} trên máy"
        self.setToolTip(tip)
        self.setAccessibleName(tip)
        self.update()

    def cancel(self) -> None:
        if self._cancel is not None:
            self._cancel.set()

    def _on_clicked(self) -> None:
        if not self.is_downloading:
            self._start()
        elif ThemedConfirmDialog.ask_confirm(
                self.window(), title="Dừng tải model", message="Phần đã tải sẽ bị bỏ, lần sau phải tải lại từ đầu.",
                icon_name="refresh", tone="warning", primary_text="Dừng tải", cancel_text="Tải tiếp"):
            self.cancel()

    def _start(self) -> None:
        cancel = self._cancel = threading.Event()
        self._percent = 0
        self.refresh()

        def _worker() -> None:
            last = -1

            def _report(ratio: float) -> None:
                nonlocal last
                percent = int(ratio * 100)
                if percent != last:
                    last = percent
                    self._progress.emit(percent)

            local_llm.download(_report, cancel)

        run_in_background(_worker, lambda _result: self._finish(), self._finish)

    def _on_progress(self, percent: int) -> None:
        self._percent = percent
        self.refresh()

    def _finish(self, error: Exception | None = None) -> None:
        self._cancel = None
        self.refresh()
        if error is None:
            event_bus.notify.emit("success", f"Đã tải xong {local_llm.MODEL_LABEL}.", 4000)
        elif getattr(error, "is_cancellation", False):
            event_bus.notify.emit("info", "Đã dừng tải model.", 2500)
        else:
            event_bus.notify.emit("error", f"Không tải được model: {error}", 6000)

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.is_downloading:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(theme.qcolor("primary"), RING_W, Qt.SolidLine, Qt.RoundCap))
        edge = RING_W / 2
        rect = QRectF(self.rect()).adjusted(edge, edge, -edge, -edge)
        painter.drawArc(rect, 90 * 16, -int(360 * 16 * self._percent / 100))
        painter.end()
