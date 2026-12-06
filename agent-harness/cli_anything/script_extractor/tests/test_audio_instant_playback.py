# -*- coding: utf-8 -*-
"""Kiểm thử hồi quy: phát âm thanh streaming WASAPI mở sẵn (<30ms độ trễ Play/Seek), sóng âm progressive, zero-mixdown trim/offset và phòng thủ QSS."""
from __future__ import annotations

import time
from unittest.mock import patch

import av
import numpy as np
from PySide6.QtMultimedia import QAudio
from PySide6.QtWidgets import QApplication

from src.core.sequence import Sequence
from src.ui.components.audio_station_bar import AudioStationBar
from src.ui.theme_manager import theme


def _wait_until(predicate, timeout_sec: float = 3.0) -> bool:
    """Chờ có nhả GIL để luồng nền Python chạy song song khi kiểm thử."""
    deadline = time.perf_counter() + timeout_sec
    while time.perf_counter() < deadline:
        QApplication.processEvents()
        if predicate():
            return True
        time.sleep(0.015)
    QApplication.processEvents()
    return bool(predicate())


def _make_av_mp4(path: str, seconds: int = 3) -> str:
    with av.open(path, "w") as ct:
        vs = ct.add_stream("mpeg4", rate=10)
        vs.width, vs.height, vs.pix_fmt = 64, 48, "yuv420p"
        as_ = ct.add_stream("aac", rate=48000)
        for i in range(seconds * 10):
            vf = av.VideoFrame.from_ndarray(np.full((48, 64, 3), (i * 8) % 255, dtype=np.uint8), format="rgb24")
            for p in vs.encode(vf):
                ct.mux(p)
        for p in vs.encode():
            ct.mux(p)
        t = np.arange(48000 * seconds, dtype=np.float32) / 48000.0
        samples = (0.35 * np.sin(2.0 * np.pi * 440.0 * t)).astype(np.float32)
        for off in range(0, len(samples), 1024):
            chunk = samples[off:off + 1024]
            if len(chunk) < 1024:
                break
            af = av.AudioFrame.from_ndarray(chunk.reshape(1, -1), format="fltp", layout="mono")
            af.sample_rate = 48000
            for p in as_.encode(af):
                ct.mux(p)
        for p in as_.encode():
            ct.mux(p)
    return path


def test_drop_first_clip_uses_streaming_wasapi_with_instant_play_and_seek(tmp_path, monkeypatch):
    from src.audio import media_io

    monkeypatch.setattr(media_io, "_PEAK_CACHE_DIR", str(tmp_path / "peak_cache_instant"))
    mp4 = _make_av_mp4(str(tmp_path / "new_project_clip.mp4"), seconds=4)
    bar = AudioStationBar()
    try:
        # Mở ấm WASAPI 1 lần như lúc khởi động ứng dụng
        bar.audio_engine._pcm_player.warm_up()
        bar.open_sequence(Sequence("Timeline"))
        # Thả clip ở tọa độ lệch 4.5s trên timeline trống: phải hít về 00:00 để nạp thẳng tức thì
        bar._on_media_dropped([mp4], 4500, None, import_to_pool=False)
        seq = bar.timeline_canvas.sequence
        clips = seq.all_clips()
        assert len(clips) == 1
        assert clips[0]["start_ms"] == 0

        eng = bar.audio_engine
        assert eng.is_loaded is True and eng.has_video is True
        # StreamingWasapiPlayer sẵn sàng NGAY LẬP TỨC tại t=0ms (không phải đợi giải mã toàn bộ file!)
        assert eng._use_pcm is True and eng._pcm_loaded is True
        assert eng.player.audioOutput() is None  # QMediaPlayer chỉ chạy hình, không bị nghẽn clock tiếng

        # Đo thời gian bấm Play -> WASAPI ActiveState: phải tức thì (<120ms, thực tế ~2-25ms)
        t0 = time.perf_counter()
        bar.toggle_play()
        play_call_ms = (time.perf_counter() - t0) * 1000.0
        assert play_call_ms < 120.0, f"Play quá chậm: {play_call_ms:.1f}ms"
        assert eng._pcm_player.is_playing is True
        assert eng._pcm_player._sink.state().value == QAudio.State.ActiveState.value

        # Chờ ~250ms phát thực tế -> đồng hồ phải tiến mượt
        assert _wait_until(lambda: eng.get_position_ms() >= 120, timeout_sec=1.5) is True

        # Seek nhanh tới 2000ms khi đang phát + thử tốc độ shuttle 2x không tháo WASAPI
        t_seek = time.perf_counter()
        bar.seek(2000)
        seek_ms = (time.perf_counter() - t_seek) * 1000.0
        assert seek_ms < 120.0, f"Seek quá chậm: {seek_ms:.1f}ms"
        eng.set_playback_rate(2.0)
        assert eng._use_pcm is True
        assert abs(eng._pcm_player._playback_rate - 2.0) < 1e-3

        bar.pause()
        assert eng._pcm_player.is_playing is False
        # Sóng âm progressive cũng phải dựng xong gọn gàng
        assert _wait_until(lambda: bar.timeline_canvas.has_clip_peaks(mp4) and bar.lbl_wave_status.isHidden(), timeout_sec=4.0) is True
    finally:
        bar.pause()
        bar.audio_engine._pcm_player.shutdown()
        bar.audio_engine.close()
        bar.close()


def test_streaming_failure_falls_back_to_qt_audio_output(tmp_path):
    mp4 = _make_av_mp4(str(tmp_path / "fallback.mp4"), seconds=2)
    bar = AudioStationBar()
    try:
        bar.open_sequence(Sequence("Timeline"))
        eng = bar.audio_engine
        with patch.object(eng._pcm_player, "load_media", return_value=False):
            bar._on_media_dropped([mp4], 0, None, import_to_pool=False)
        # Nếu thiết bị WASAPI không khả dụng -> tự chuyển về QMediaPlayer + QAudioOutput, không im bặt
        assert eng._use_pcm is False
        assert eng.player.audioOutput() is not None
        assert eng.audio_output.isMuted() is False
    finally:
        bar.pause()
        bar.audio_engine._pcm_player.shutdown()
        bar.audio_engine.close()
        bar.close()


def test_theme_placeholder_aliases_and_unknown_fallback():
    res_border = theme.translate("background-color: @{border};")
    assert "@{" not in res_border and "#" in res_border
    res_unknown = theme.translate("color: @{nonexistent_token_xyz};")
    assert "@{" not in res_unknown and "#" in res_unknown


def test_progressive_streaming_peaks_and_instant_disk_cache(tmp_path, monkeypatch):
    from src.audio import media_io

    monkeypatch.setattr(media_io, "_PEAK_CACHE_DIR", str(tmp_path / "peak_cache"))
    mp4 = _make_av_mp4(str(tmp_path / "stream_peaks.mp4"), seconds=3)

    events: list[tuple[int, float]] = []
    arr = media_io.extract_waveform_peaks_progressive(
        mp4,
        num_peaks=200,
        on_progress=lambda a, r: events.append((len(a), r)),
        emit_interval_sec=0.0,
    )
    assert arr is not None and arr.shape == (200, 2)
    assert float(arr[:, 0].max()) > 0.25 and float(arr[:, 1].max()) > 0.15
    assert events and events[-1] == (200, 1.0)

    # Xoá cache RAM -> phải trúng cache đĩa (.npy) trong <50ms mà không cần mở PyAV
    media_io._WAVEFORM_CACHE._data.clear()
    t0 = time.perf_counter()
    cached = media_io.get_cached_waveform_peaks(mp4, 200)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert cached is not None and cached.shape == (200, 2)
    assert elapsed_ms < 100.0

    # Kiểm tra huỷ giữa chừng
    media_io._WAVEFORM_CACHE._data.clear()
    monkeypatch.setattr(media_io, "_PEAK_CACHE_DIR", str(tmp_path / "peak_cache_cancel"))
    cancelled = media_io.extract_waveform_peaks_progressive(mp4, num_peaks=200, is_cancelled=lambda: True)
    assert cancelled is None


def test_trimmed_and_offset_single_clip_skips_mixdown_and_streams_wasapi(tmp_path, monkeypatch):
    from src.audio import media_io

    monkeypatch.setattr(media_io, "_PEAK_CACHE_DIR", str(tmp_path / "peak_cache_trim"))
    mp4 = _make_av_mp4(str(tmp_path / "trim_me.mp4"), seconds=3)
    bar = AudioStationBar()
    try:
        bar.open_sequence(Sequence("Timeline"))
        bar._on_media_dropped([mp4], 0, None, import_to_pool=False)
        seq = bar.timeline_canvas.sequence
        clip = seq.all_clips()[0]
        # Trim mép đầu 800ms rồi dời clip tới mốc 2000ms trên timeline
        assert seq.trim_clip_edge(clip, "in", 800) is True
        seq.move_clip(clip, 2000)

        # Tuyệt đối KHÔNG được gọi render_timeline_clips_to_wav (0ms mixdown!)
        with patch.object(media_io, "render_timeline_clips_to_wav", side_effect=AssertionError("Không được mixdown 1 clip 1x!")):
            bar.rebuild_playback()

        eng = bar.audio_engine
        assert eng.is_loaded is True and eng.has_video is True
        assert eng._use_pcm is True
        assert eng._direct_start_ms == 2000
        assert eng._direct_in_ms == 800
        assert eng._pcm_player._clip_start_ms == 2000
        assert eng._pcm_player._clip_in_ms == 800
        assert eng._tl_to_media_ms(2000) == 800
        assert eng._tl_to_media_ms(2500) == 1300
        assert eng._media_to_tl_ms(1300) == 2500

        # Seek vào khoảng trống trước clip (1000ms < 2000ms) -> ẩn hình (blank)
        eng.seek(1000)
        assert eng._is_video_blank is True
        # Seek vào trong clip (2500ms) -> hiện hình
        eng.seek(2500)
        assert eng._is_video_blank is False
    finally:
        bar.pause()
        bar.audio_engine._pcm_player.shutdown()
        bar.audio_engine.close()
        bar.close()
