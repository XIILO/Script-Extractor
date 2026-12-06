# -*- coding: utf-8 -*-
"""Kiểm thử hồi quy: phát âm thanh tức thì khi kéo media vào dự án mới (không phải chờ PCM/mixdown ~1 phút) và phòng thủ QSS."""
from __future__ import annotations

import os
import time
from unittest.mock import patch

import av
import numpy as np
from PySide6.QtWidgets import QApplication

from src.core.sequence import Sequence
from src.ui.components.audio_station_bar import AudioStationBar
from src.ui.theme_manager import theme


def _wait_until(predicate, timeout_sec: float = 3.0) -> bool:
    """Chờ có nhả GIL để QThreadPool Python (như _PcmDecodeWorker) chạy song song khi kiểm thử."""
    deadline = time.perf_counter() + timeout_sec
    while time.perf_counter() < deadline:
        QApplication.processEvents()
        if predicate():
            return True
        time.sleep(0.02)
    QApplication.processEvents()
    return bool(predicate())


def _make_av_mp4(path: str, seconds: int = 3) -> str:
    with av.open(path, "w") as ct:
        vs = ct.add_stream("mpeg4", rate=10)
        vs.width, vs.height, vs.pix_fmt = 64, 48, "yuv420p"
        as_ = ct.add_stream("aac", rate=44100)
        for i in range(seconds * 10):
            vf = av.VideoFrame.from_ndarray(np.full((48, 64, 3), (i * 8) % 255, dtype=np.uint8), format="rgb24")
            for p in vs.encode(vf):
                ct.mux(p)
        for p in vs.encode():
            ct.mux(p)
        t = np.arange(44100 * seconds, dtype=np.float32) / 44100.0
        samples = (0.35 * np.sin(2.0 * np.pi * 440.0 * t)).astype(np.float32)
        for off in range(0, len(samples), 1024):
            chunk = samples[off:off + 1024]
            if len(chunk) < 1024:
                break
            af = av.AudioFrame.from_ndarray(chunk.reshape(1, -1), format="fltp", layout="mono")
            af.sample_rate = 44100
            for p in as_.encode(af):
                ct.mux(p)
        for p in as_.encode():
            ct.mux(p)
    return path


def test_drop_first_clip_on_empty_timeline_snaps_to_zero_and_plays_audio_immediately(tmp_path):
    mp4 = _make_av_mp4(str(tmp_path / "new_project_clip.mp4"), seconds=3)
    bar = AudioStationBar()
    try:
        bar.open_sequence(Sequence("Timeline"))
        # Thả clip ở tọa độ lệch 4.5s trên timeline trống: phải hít về 00:00 để nạp thẳng tức thì
        bar._on_media_dropped([mp4], 4500, None, import_to_pool=False)
        seq = bar.timeline_canvas.sequence
        clips = seq.all_clips()
        assert len(clips) == 1
        assert clips[0]["start_ms"] == 0
        eng = bar.audio_engine
        assert eng.is_loaded is True
        assert eng.has_video is True

        # Bấm Play NGAY LẬP TỨC trước khi PCM nền giải mã xong -> QAudioOutput phải được gắn ngay (có tiếng tức thì)
        bar.toggle_play()
        assert eng.player.audioOutput() is not None
        assert eng.audio_output.isMuted() is False

        # Chờ PCM nền giải mã xong trong lúc đang phát -> không ngắt phát hiện tại
        assert _wait_until(lambda: eng._pcm_loaded, timeout_sec=3.0) is True
        assert eng._use_pcm is False
        assert eng.player.audioOutput() is not None

        # Khi Pause -> tự nâng cấp an toàn sang PCM trễ thấp
        bar.pause()
        assert eng._use_pcm is True
        assert eng.player.audioOutput() is None
    finally:
        bar.pause()
        bar.audio_engine.close()
        bar.close()


def test_pcm_load_failure_falls_back_to_qt_audio_output(tmp_path):
    mp4 = _make_av_mp4(str(tmp_path / "fallback.mp4"), seconds=2)
    bar = AudioStationBar()
    try:
        bar.open_sequence(Sequence("Timeline"))
        eng = bar.audio_engine
        with patch.object(eng._pcm_player, "load_pcm", return_value=False):
            bar._on_media_dropped([mp4], 0, None, import_to_pool=False)
            assert _wait_until(lambda: eng.player.audioOutput() is not None, timeout_sec=3.0) is True
        # Nếu WASAPI/PCM nạp thất bại, QAudioOutput phải được gắn lại thay vì im bặt vĩnh viễn
        assert eng._use_pcm is False
        assert eng.player.audioOutput() is not None
        assert eng.audio_output.isMuted() is False
    finally:
        bar.pause()
        bar.audio_engine.close()
        bar.close()


def test_theme_placeholder_aliases_and_unknown_fallback():
    res_border = theme.translate("background-color: @{border};")
    assert "@{" not in res_border and "#" in res_border
    res_unknown = theme.translate("color: @{nonexistent_token_xyz};")
    assert "@{" not in res_unknown and "#" in res_unknown
