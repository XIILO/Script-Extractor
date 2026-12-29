# -*- coding: utf-8 -*-
"""Nút tròn tải model tích hợp: tải nền, vòng tiến độ vẽ ngay trên nút, không mở thêm hộp thoại."""
from __future__ import annotations

import threading

from typing import Any, Callable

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
    state_changed = Signal()  # phát khi trạng thái tải/có sẵn thay đổi

    def __init__(
        self,
        model_id: str | None = None,
        parent=None,
        *,
        get_spec: Callable[[str | None], dict] | None = None,
        missing_bytes: Callable[[str | None], int] | None = None,
        download_fn: Callable[..., Any] | None = None,
        resolve_id: Callable[[str | None], str] | None = None,
        disabled_tip: str = "Đang chọn nhà cung cấp LLM bên trên (không cần tải model về máy)",
    ):
        super().__init__(parent)
        self._cancel: threading.Event | None = None
        self._percent = 0
        self._get_spec = get_spec or (lambda mid=None: local_llm.get_model_spec(mid))
        self._get_missing_bytes = missing_bytes or (
            lambda mid=None: local_llm.missing_bytes() if mid is None else local_llm.missing_bytes(mid)
        )
        self._download_fn = download_fn or local_llm.download
        self._resolve_id = resolve_id or local_llm.resolve_model_id
        self._disabled_tip = disabled_tip
        self._model_id: str | None = self._resolve_id(model_id) if model_id else None
        self._provider_mode = False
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
        app = QCoreApplication.instance()
        self._quit_app = app
        if app is not None:
            app.aboutToQuit.connect(self.cancel)
        self.destroyed.connect(self._disconnect_quit)
        self.refresh()

    def _disconnect_quit(self) -> None:
        if self._quit_app is not None:
            try:
                self._quit_app.aboutToQuit.disconnect(self.cancel)
            except (RuntimeError, TypeError):
                pass
            self._quit_app = None

    @property
    def is_downloading(self) -> bool:
        return self._cancel is not None

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()  # model có thể vừa được tải từ lệnh Dịch

    def set_model_id(self, model_id: str | None, *, enabled: bool = True) -> None:
        self._provider_mode = not enabled
        self._model_id = self._resolve_id(model_id) if model_id else None
        self.refresh()

    def _active_spec(self) -> dict:
        if self._model_id is None:
            return self._get_spec()
        return self._get_spec(self._model_id)

    def _missing_bytes(self) -> int:
        if self._model_id is None:
            return self._get_missing_bytes()
        return self._get_missing_bytes(self._model_id)

    @staticmethod
    def _format_size(num_bytes: int) -> str:
        if num_bytes >= 1_000_000_000:
            return f"{num_bytes / 1e9:.1f} GB"
        return f"{max(0.1, num_bytes / 1e6):.1f} MB"

    def refresh(self) -> None:
        if self._provider_mode and not self.is_downloading:
            self.setEnabled(False)
            self.setCursor(Qt.ArrowCursor)
            self.setText("")
            self.setIcon(get_icon("import", "text_muted", 14))
            tip = self._disabled_tip
            self.setToolTip(tip)
            self.setAccessibleName(tip)
            self.update()
            return
        spec = self._active_spec()
        missing = self._missing_bytes()
        busy = self.is_downloading
        self.setEnabled(busy or bool(missing))
        self.setCursor(Qt.PointingHandCursor if self.isEnabled() else Qt.ArrowCursor)
        self.setText(str(self._percent) if busy else "")
        if busy:
            self.setIcon(QIcon())
            tip = f"Đang tải {spec['label']}: {self._percent}%. Bấm để dừng."
        elif missing:
            self.setIcon(get_icon("import", "primary", 14))
            tip = f"Tải {spec['label']} ({self._format_size(missing)}) về máy"
        else:
            self.setIcon(get_icon("check", "text_secondary", 14))
            tip = f"Đã có {spec['label']} trên máy"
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
        target_id = self._model_id
        spec = self._active_spec()
        self.refresh()

        def _worker() -> None:
            last = -1

            def _report(ratio: float) -> None:
                nonlocal last
                percent = int(ratio * 100)
                if percent != last:
                    last = percent
                    self._progress.emit(percent)

            if target_id is None:
                self._download_fn(_report, cancel)
            else:
                self._download_fn(_report, cancel, model_id=target_id)

        run_in_background(_worker, lambda _result: self._finish(None, spec["label"]),
                          lambda err: self._finish(err, spec["label"]))

    def _on_progress(self, percent: int) -> None:
        self._percent = percent
        self.refresh()

    def _finish(self, error: Exception | None = None, model_label: str | None = None) -> None:
        self._cancel = None
        self.refresh()
        self.state_changed.emit()
        label = model_label or self._active_spec()["label"]
        if error is None:
            event_bus.notify.emit("success", f"Đã tải xong {label}.", 4000)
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
