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


def test_timeline_paint_does_not_scan_all_clips_per_clip(monkeypatch):
    """Không có track nào tắt thì vẽ/hít mốc không được gọi tracks_of() cho từng clip (O(n²) mỗi khung hình)."""
    from src.core.sequence import Sequence
    _get_app()
    canvas = VisualTimelineCanvas()
    try:
        canvas.resize(800, 300)
        clips = [{"path": f"D:/Bản dựng/clip {i}.mp4", "name": f"clip {i}", "start_ms": i * 1000,
                  "end_ms": (i + 1) * 1000, "duration_ms": 1000, "has_video": True,
                  "markers": [{"name": "m", "color": "#ff0000", "note": "", "start": 100, "end": 100}]}
                 for i in range(40)]
        canvas.set_duration(40_000)
        canvas.set_clip_segments(clips)
        canvas.set_duration(40_000)
        calls = []
        real = Sequence.tracks_of
        monkeypatch.setattr(Sequence, "tracks_of", lambda self, clip: calls.append(1) or real(self, clip))
        canvas.grab()
        assert len(canvas._marker_entries()) == 40
        assert calls == []
    finally:
        canvas.close()
        canvas.deleteLater()


def test_clip_disabled_and_locked_rules_unchanged_by_fast_path():
    """Clip tắt khi tự nó bị tắt hoặc MỌI track chứa nó đều tắt; marker của clip tắt không hiện."""
    _get_app()
    canvas = VisualTimelineCanvas()
    try:
        marker = {"name": "m", "color": "#ff0000", "note": "", "start": 0, "end": 0}
        clip = {"path": "a.mp4", "start_ms": 0, "end_ms": 1000, "has_video": True, "markers": [marker]}
        canvas.set_clip_segments([clip])
        seq = canvas.sequence
        for hidden, muted, own, expected in [
            (False, False, False, False), (True, False, False, False), (False, True, False, False),
            (True, True, False, True), (False, False, True, True),
        ]:
            seq.video_main.hidden, seq.audio_main.muted, clip["disabled"] = hidden, muted, own
            assert canvas._is_clip_disabled(clip) is expected
            assert len(canvas._marker_entries()) == (0 if expected else 1)
        clip["disabled"] = False
        seq.video_main.hidden = seq.audio_main.muted = True
        assert canvas._is_clip_disabled(dict(clip)) is False   # clip không nằm trên track nào
        for v_lock, a_lock, own in [(0, 0, 0), (1, 0, 0), (0, 1, 0), (1, 1, 0), (0, 0, 1)]:
            seq.video_main.locked, seq.audio_main.locked, clip["locked"] = bool(v_lock), bool(a_lock), bool(own)
            assert canvas._is_clip_locked(clip) is bool(v_lock or a_lock or own)
        clip["locked"], seq.video_main.locked = False, True
        assert canvas._is_clip_locked(dict(clip)) is False
    finally:
        canvas.close()
        canvas.deleteLater()
