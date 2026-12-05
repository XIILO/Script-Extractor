# -*- coding: utf-8 -*-
"""
Điều phối tần số làm tươi cao (>= 120Hz / 120 FPS) đồng bộ với màn hình đang hiển thị.

Trên Windows, QTimer với Qt.PreciseTimer ở ngưỡng >= 8ms vẫn có thể bị gộp nhịp về ~10.5-16ms (~60-95Hz);
giới hạn trên 7ms giữ bộ đếm multimedia kernel ổn định ở mức >= 143Hz để bám mượt mọi màn hình 120Hz-240Hz+.
"""
from __future__ import annotations

from typing import Callable
from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QApplication, QWidget

MIN_TARGET_HZ = 120.0
MAX_TARGET_HZ = 360.0


def detect_display_refresh_hz(widget: QWidget | None = None) -> float:
    """Đọc tần số quét thực của màn hình chứa widget/cửa sổ, luôn bảo đảm sàn tối thiểu 120Hz."""
    hz = 0.0
    try:
        win = widget.window() if widget is not None else None
        handle = win.windowHandle() if win is not None else None
        scr = handle.screen() if handle is not None else None
        if scr is None and widget is not None:
            scr = widget.screen()
        if scr is not None:
            rate = float(scr.refreshRate())
            if 20.0 <= rate <= 500.0:
                hz = rate
        if hz <= 0.0:
            app = QApplication.instance()
            if app is not None:
                best = 0.0
                for s in app.screens():
                    r = float(s.refreshRate())
                    if 20.0 <= r <= 500.0 and r > best:
                        best = r
                hz = best
    except Exception:
        hz = 0.0
    if hz < MIN_TARGET_HZ:
        hz = MIN_TARGET_HZ
    return min(MAX_TARGET_HZ, hz)


def nyquist_interval_ms(widget: QWidget | None = None, *, floor_hz: float = MIN_TARGET_HZ) -> int:
    """Nửa chu kỳ khung hình (ms) để kim/animation không bao giờ lỡ VSync (>=120Hz -> 2-4ms)."""
    hz = max(float(floor_hz), detect_display_refresh_hz(widget))
    return max(2, min(7, int(round(500.0 / hz))))


def frame_interval_ms(widget: QWidget | None = None, *, floor_hz: float = MIN_TARGET_HZ) -> int:
    """Chu kỳ khung an toàn trên Windows (tối đa 6-7ms ~ 143-167Hz, tránh rơi vào lượng tử 15.6ms)."""
    hz = max(float(floor_hz), detect_display_refresh_hz(widget))
    return max(2, min(6, int(round(900.0 / hz))))


def emit_period_sec(widget: QWidget | None = None, *, floor_hz: float = MIN_TARGET_HZ) -> float:
    """Ngưỡng tiết lưu phát tín hiệu vị trí theo nhịp >=120Hz (hơi nhanh hơn 1/Hz để không rớt khung)."""
    hz = max(float(floor_hz), detect_display_refresh_hz(widget))
    return 0.92 / hz


def configure_precise_timer(timer: QTimer, interval_ms: int) -> QTimer:
    timer.setTimerType(Qt.PreciseTimer)
    timer.setInterval(max(1, int(interval_ms)))
    return timer


def bind_screen_refresh_listener(widget: QWidget, callback: Callable[[], None]) -> None:
    """Gắn theo dõi đổi màn hình (ví dụ kéo cửa sổ từ màn 60Hz sang 120Hz/144Hz/240Hz)."""
    try:
        win = widget.window() if widget is not None else None
        handle = win.windowHandle() if win is not None else None
        if handle is None:
            return
        if getattr(handle, "_refresh_listener_bound", None) is callback:
            return
        handle.screenChanged.connect(lambda _scr: callback())
        setattr(handle, "_refresh_listener_bound", callback)
    except Exception:
        pass
