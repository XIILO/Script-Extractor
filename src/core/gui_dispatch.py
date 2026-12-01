# -*- coding: utf-8 -*-
"""Chạy 1 hàm trên GUI thread từ thread khác và chờ kết quả (widget Qt chỉ an toàn khi đọc từ GUI thread)."""
import threading
from typing import Any, Callable
from PySide6.QtCore import QObject, Signal, Qt, QThread


class GuiThreadCaller(QObject):
    """Phải được tạo trên GUI thread."""
    _invoke = Signal(object)

    def __init__(self):
        super().__init__()
        self._invoke.connect(self._run, Qt.QueuedConnection)

    def _run(self, job: dict) -> None:
        # Method gắn với self (không phải staticmethod) để Qt chạy slot trên thread của đối tượng này
        try:
            job["result"] = job["fn"]()
        except Exception as ex:
            job["error"] = ex
        finally:
            job["done"].set()

    def call(self, fn: Callable[[], Any], timeout: float = 5.0) -> Any:
        """
        Gọi fn() trên GUI thread. Dùng Event có timeout thay vì BlockingQueuedConnection:
        nếu GUI thread đang chờ thread này (VD lúc tắt server) thì timeout chứ không treo app.
        """
        if QThread.currentThread() is self.thread():
            return fn()
        job = {"fn": fn, "done": threading.Event()}
        self._invoke.emit(job)
        if not job["done"].wait(timeout):
            raise TimeoutError("GUI thread không phản hồi")
        if "error" in job:
            raise job["error"]
        return job.get("result")
