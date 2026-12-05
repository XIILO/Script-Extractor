# -*- coding: utf-8 -*-
"""Kiểm thử hồi quy bảo đảm toàn hệ thống UI & timeline chạy >= 120Hz / 120 FPS."""
from types import SimpleNamespace

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QWidget

from src.ui.refresh_rate import (
    MIN_TARGET_HZ,
    detect_display_refresh_hz,
    nyquist_interval_ms,
    frame_interval_ms,
    emit_period_sec,
)
from src.ui.components.apple_switch import AppleSwitch
from src.ui.components.audio_station_bar import AudioStationBar
from src.ui.components.transition_veil import SnapshotTransition
from src.ui.components.virtual_list import VirtualListManager, TimeScrubLineEdit
from src.ui.components.visual_timeline import VisualTimelineCanvas


def test_refresh_rate_floor_and_timer_intervals():
    assert detect_display_refresh_hz(None) >= MIN_TARGET_HZ
    # Dưới 8ms để QTimer(Qt.PreciseTimer) trên Windows không rơi vào gộp nhịp 10.5-15.6ms
    assert 2 <= nyquist_interval_ms(None) <= 7
    assert 2 <= frame_interval_ms(None) <= 6
    assert emit_period_sec(None) <= (1.0 / 120.0)


_QT_APP = None


def _get_app():
    global _QT_APP
    if _QT_APP is None:
        _QT_APP = QApplication.instance() or QApplication([])
    return _QT_APP


def test_audio_station_bar_high_refresh_timers():
    _app = _get_app()
    bar = AudioStationBar()
    try:
        assert bar.sync_timer.timerType() == Qt.PreciseTimer
        assert bar.sync_timer.interval() <= 7
        assert bar._reverse_shuttle_timer.timerType() == Qt.PreciseTimer
        assert bar._reverse_shuttle_timer.interval() <= 7
        assert bar._emit_min_interval_sec <= (1.0 / 120.0)
    finally:
        bar.sync_timer.stop()
        bar._reverse_shuttle_timer.stop()
        bar.audio_engine.close()
        bar.close()
        _app.processEvents()


def test_timeline_and_virtual_list_high_refresh_pacing():
    _app = _get_app()
    canvas = VisualTimelineCanvas()
    canvas.resize(1200, 260)
    canvas.set_duration(60000)
    canvas.set_subtitle_blocks([
        SimpleNamespace(id=0, start_ms=1000, end_ms=5000, text="Một hai ba bốn năm", locked=False, disabled=False),
    ])
    assert canvas._scrub_autoscroll_timer.timerType() == Qt.PreciseTimer
    assert canvas._scrub_autoscroll_timer.interval() <= 7
    assert canvas._scrub_emit_min_sec <= (1.0 / 120.0)

    dirty = canvas._cut_preview_dirty_rect(("Một hai ", "ba bốn năm", 2600))
    assert not dirty.isEmpty()
    assert dirty.width() < canvas.width()

    vlm = VirtualListManager()
    assert vlm._resize_timer.timerType() == Qt.PreciseTimer
    assert vlm._resize_timer.interval() <= 7

    scrub_edit = TimeScrubLineEdit("00:00:01,000", "start")
    assert scrub_edit is not None

    sw = AppleSwitch()
    assert sw._anim_timer.timerType() == Qt.PreciseTimer
    assert sw._anim_timer.interval() <= 7

    veil = SnapshotTransition(canvas)
    assert veil._tick.timerType() == Qt.PreciseTimer
    assert veil._tick.interval() <= 7

    host = QWidget()
    host.resize(320, 200)
    host.show()
    _app.processEvents()
    veil_live = SnapshotTransition(host)
    ran = []
    veil_live.run(lambda: ran.append(True), duration_ms=120)
    veil_live.flush()
    assert ran == [True]

    veil_live._teardown()
    veil._teardown()
    veil_live.deleteLater()
    veil.deleteLater()
    host.close()
    host.deleteLater()
    canvas.close()
    canvas.deleteLater()
    vlm.close()
    vlm.deleteLater()
    sw.close()
    sw.deleteLater()
    _app.processEvents()
