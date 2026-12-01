# -*- coding: utf-8 -*-
"""Chạy tác vụ nặng (decode, VAD, xuất file) ngoài GUI thread và nhận kết quả lại trên GUI thread."""
from typing import Any, Callable, Optional
from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

from src.core.logger import logger


class _JobBridge(QObject):
    """Tạo trên GUI thread; slot là method của QObject này nên Qt tự xếp hàng callback về GUI thread."""
    _done = Signal(object)
    _failed = Signal(object)

    def __init__(self, on_done: Optional[Callable[[Any], None]], on_error: Optional[Callable[[Exception], None]]):
        super().__init__()
        self._on_done_cb = on_done
        self._on_error_cb = on_error
        self._done.connect(self._handle_done)
        self._failed.connect(self._handle_failed)

    def _handle_done(self, result: Any) -> None:
        _LIVE_BRIDGES.discard(self)
        if self._on_done_cb:
            self._on_done_cb(result)

    def _handle_failed(self, error: Exception) -> None:
        _LIVE_BRIDGES.discard(self)
        # Người dùng chủ động huỷ (exception có cờ is_cancellation) không phải lỗi: không ghi traceback vào log lỗi
        if getattr(error, "is_cancellation", False):
            logger.info(f"[Background] Tác vụ nền đã huỷ: {type(error).__name__}")
        else:
            logger.error(f"[Background] Tác vụ nền lỗi: {error}", exc_info=error)
        if self._on_error_cb:
            self._on_error_cb(error)


class _Job(QRunnable):
    def __init__(self, fn: Callable[[], Any], bridge: _JobBridge):
        super().__init__()
        self._fn = fn
        self._bridge = bridge
        self.setAutoDelete(True)

    def run(self) -> None:
        try:
            result = self._fn()
        except Exception as ex:
            self._bridge._failed.emit(ex)
        else:
            self._bridge._done.emit(result)


# Giữ tham chiếu tới bridge cho tới khi callback chạy xong, nếu không Python GC sẽ hủy nó giữa chừng
_LIVE_BRIDGES: set = set()


def run_in_background(fn: Callable[[], Any], on_done: Optional[Callable[[Any], None]] = None,
                      on_error: Optional[Callable[[Exception], None]] = None) -> None:
    """
    Chạy fn() trên QThreadPool. on_done(result) / on_error(exc) chạy trên GUI thread.
    fn KHÔNG được chạm widget Qt: chỉ tính toán/IO thuần, lấy sẵn dữ liệu từ UI trước khi gọi.
    """
    bridge = _JobBridge(on_done, on_error)
    _LIVE_BRIDGES.add(bridge)
    QThreadPool.globalInstance().start(_Job(fn, bridge))
