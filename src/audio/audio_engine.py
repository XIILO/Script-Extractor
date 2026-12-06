# -*- coding: utf-8 -*-
"""Bộ phát audio/video cho UI (Qt Multimedia). Xử lý media thuần nằm ở src.audio.media_io."""
import os
import sys
import time
from PySide6.QtMultimedia import QMediaPlayer, QAudioOutput, QMediaDevices, QAudioFormat, QAudioSink, QAudio
from PySide6.QtCore import Qt, QUrl, QIODevice, QBuffer, QByteArray, QObject, QRunnable, QThreadPool, QTimer, Signal, Slot

from src.core.logger import logger
from src.audio.media_io import VIDEO_EXTENSIONS, probe_media_file, probe_media_streams, get_accurate_audio_duration_ms
from src.audio.streaming_audio import StreamingWasapiPlayer

# Ngưỡng lệch video so với playhead audio trước khi seek lại (seek liên tục làm giật hình)
VIDEO_DRIFT_PLAYING_MS = 280
VIDEO_DRIFT_PAUSED_MS = 60
VIDEO_DRIFT_RESYNC_INTERVAL_SEC = 1.5
PCM_SAMPLE_RATE = 44100
PCM_SINK_BUFFER_SEC = 0.25
# Chỉ pre-decode PCM toàn file vào RAM cho clip ngắn/vừa (<=10 phút, ~52MB) để Play/Pause đạt ~20ms.
# Video dài (>10 phút, VD 34 phút - 2 giờ) phát streaming trực tiếp qua QMediaPlayer: 0s chờ, 0MB RAM thừa!
PCM_MAX_DURATION_MS = 600_000
PCM_WAV_MAX_DURATION_MS = 1_800_000
# Scrub preview: chỉ gửi lệnh seek kế tiếp khi frame của lệnh trước đã lên hình (latest-wins, không dồn hàng đợi
# giải mã). Quá hạn này mà chưa có frame (GOP dài / HEVC) thì vẫn gửi để hình không đứng im.
SCRUB_SEEK_TIMEOUT_SEC = 0.25

_PLAYING = QMediaPlayer.PlaybackState.PlayingState


class _LowLatencyPcmPlayer:
    """
    Bộ phát PCM thuần C++ (QBuffer + QByteArray + QAudioSink WASAPI):
    - QAudioSink đọc thẳng từ QBuffer bằng C++, nhưng việc nạp chạy trên event loop của thread UI:
      buffer phải đủ lớn (PCM_SINK_BUFFER_SEC) để UI khựng không làm cạn tiếng.
    - Seek khi đang dừng chỉ đánh dấu _seek_dirty (0ms, không reset WASAPI liên tục khi scrub).
    """

    def __init__(self):
        self._ba: QByteArray | None = None
        self._buffer: QBuffer | None = None
        self.sink: QAudioSink | None = None
        self.duration_ms: int = 0
        self._volume: float = 1.0
        self._muted: bool = False
        self._is_playing: bool = False
        self._seek_dirty: bool = False
        self._anchor_ms: int = 0
        self._anchor_perf: float = 0.0
        self._sink_base_usec: int = 0
        self._sample_rate: int = PCM_SAMPLE_RATE

    def _build_format(self) -> QAudioFormat:
        fmt = QAudioFormat()
        fmt.setSampleRate(self._sample_rate)
        fmt.setChannelCount(1)
        fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        return fmt

    def _byte_pos_for_ms(self, ms: int) -> int:
        if self._ba is None:
            return 0
        byte_idx = int(max(0, ms) * self._sample_rate / 1000.0) * 2
        byte_idx &= ~1
        return min(len(self._ba), byte_idx)

    def _create_sink(self, audio_dev=None) -> bool:
        dev = audio_dev if (audio_dev is not None and not audio_dev.isNull()) else QMediaDevices.defaultAudioOutput()
        if dev.isNull():
            return False
        self._dev = dev
        fmt = self._build_format()
        if not dev.isFormatSupported(fmt):
            return False
        self.sink = QAudioSink(dev, fmt)
        # QAudioSink pull-mode được nạp dữ liệu trên thread UI: buffer 40ms cũ bị cạn mỗi khi UI khựng >40ms
        # (vẽ timeline/sóng âm) -> tiếng giật. 250ms chịu được khựng ~200ms; processedUSecs vẫn tính theo
        # mẫu đã phát nên kim không lệch thêm theo buffer.
        buf_bytes = max(1280, int(self._sample_rate * 2 * PCM_SINK_BUFFER_SEC)) & ~1
        self.sink.setBufferSize(buf_bytes)
        self.sink.setVolume(0.0 if self._muted else self._volume)
        return True

    def _restart_at(self, ms: int) -> None:
        """Phát lại từ ms bằng một QAudioSink MỚI.

        Đo trên Windows (WASAPI, Qt 6.11): reset()+start() trên sink cũ mất 430-600ms mới ra tiếng (kim và hình phải
        đứng chờ), còn tạo sink mới rồi start() chỉ ~20ms. Thiết bị đã mở sẵn từ lúc nạp nên không tốn lần mở đầu (~1s).
        """
        old = self.sink
        self.sink = None
        if old is not None:
            old.stop()
            old.deleteLater()
        if not self._create_sink(getattr(self, "_dev", None)) and not self._create_sink():
            return
        self._buffer.seek(self._byte_pos_for_ms(ms))
        self.sink.start(self._buffer)
        self._sink_base_usec = max(0, int(self.sink.processedUSecs()))
        self._last_proc_usec = self._sink_base_usec
        self._seek_dirty = False

    def load_pcm(self, pcm_bytes: bytes, sample_rate: int = PCM_SAMPLE_RATE, start_ms: int = 0, auto_play: bool = False) -> bool:
        self.close()
        if not pcm_bytes:
            return False
        self._sample_rate = sample_rate
        if not self._create_sink():
            if sample_rate != PCM_SAMPLE_RATE:
                try:
                    import numpy as np
                    src = np.frombuffer(pcm_bytes, dtype=np.int16)
                    if len(src) > 1:
                        new_len = max(1, int(round(len(src) * (PCM_SAMPLE_RATE / float(sample_rate)))))
                        idx = np.linspace(0, len(src) - 1, new_len, dtype=np.float32)
                        pcm_bytes = np.interp(idx, np.arange(len(src), dtype=np.float32), src).astype(np.int16).tobytes()
                        sample_rate = PCM_SAMPLE_RATE
                        self._sample_rate = PCM_SAMPLE_RATE
                except Exception:
                    return False
                if not self._create_sink():
                    return False
            else:
                return False
        self.duration_ms = max(1, int(len(pcm_bytes) / (2.0 * sample_rate) * 1000.0))
        self._ba = QByteArray(pcm_bytes)
        self._buffer = QBuffer(self._ba)
        self._buffer.open(QIODevice.OpenModeFlag.ReadOnly)
        clamped = max(0, min(int(start_ms), self.duration_ms))
        self._anchor_ms = clamped
        self._anchor_perf = time.perf_counter()
        self._smooth_ms = float(clamped)
        self._smooth_perf = self._anchor_perf
        self._last_proc_usec = 0
        self._last_proc_perf = self._anchor_perf
        self._seek_dirty = False
        self._buffer.seek(self._byte_pos_for_ms(clamped))
        self.sink.start(self._buffer)
        self._sink_base_usec = max(0, int(self.sink.processedUSecs()))
        self._last_proc_usec = self._sink_base_usec
        if auto_play:
            self._is_playing = True
        else:
            self.sink.suspend()
            self._is_playing = False
        return True

    def play(self, start_ms: int | None = None):
        if self.sink is None or self._buffer is None:
            return
        if start_ms is not None:
            target = max(0, min(int(start_ms), self.duration_ms))
            if abs(self._anchor_ms - target) > 5 or abs(self.position_ms() - target) > 15:
                self._anchor_ms = target
                self._seek_dirty = True
        if self._anchor_ms >= self.duration_ms:
            self._anchor_ms = 0
            self._seek_dirty = True

        state = self.sink.state()
        now = time.perf_counter()
        self._anchor_perf = now
        self._last_proc_perf = now
        self._smooth_ms = float(self._anchor_ms)
        self._smooth_perf = now
        self._is_playing = True
        if not self._seek_dirty and state.value == QAudio.State.SuspendedState.value:
            self._sink_base_usec = max(0, int(self.sink.processedUSecs()))
            self._last_proc_usec = self._sink_base_usec
            self.sink.resume()
            return

        self._restart_at(self._anchor_ms)

    def pause(self):
        if self.sink is None:
            return
        self._anchor_ms = self.position_ms()
        self._smooth_ms = float(self._anchor_ms)
        self._smooth_perf = time.perf_counter()
        self._is_playing = False
        if self.sink.state().value == QAudio.State.ActiveState.value:
            self.sink.suspend()

    def seek(self, ms: int):
        if self.sink is None or self._buffer is None:
            return
        target = max(0, min(int(ms), self.duration_ms))
        now = time.perf_counter()
        self._anchor_ms = target
        self._anchor_perf = now
        self._last_proc_perf = now
        self._smooth_ms = float(target)
        self._smooth_perf = now
        if not self._is_playing:
            # Đang dừng / đang scrub: chỉ đánh dấu vị trí, tuyệt đối không reset WASAPI liên tục
            self._seek_dirty = True
            return
        self._restart_at(target)

    def position_ms_f(self) -> float:
        if self.sink is None:
            return 0.0
        if not self._is_playing:
            return float(self._anchor_ms)
        now = time.perf_counter()
        proc_usec = max(0, int(self.sink.processedUSecs()))
        last_proc = int(getattr(self, "_last_proc_usec", self._sink_base_usec))
        if proc_usec < last_proc:
            # WASAPI reset bộ đếm sau reset()/start() (bất đồng bộ): nối tiếp mốc, không để kim giật về 0
            self._sink_base_usec = proc_usec - max(0, last_proc - self._sink_base_usec)
        self._last_proc_usec = proc_usec
        hw_ms = float(self._anchor_ms) + max(0.0, (proc_usec - self._sink_base_usec) / 1000.0)
        smooth_ms = float(getattr(self, "_smooth_ms", self._anchor_ms))
        smooth_perf = float(getattr(self, "_smooth_perf", now))
        # Đồng hồ tường thật (không kẹp 50ms như trước): UI khựng 100-300ms thì kim vẫn theo kịp tiếng,
        # không tụt lại rồi kéo video lùi theo. Chỉ chặn trên 1s cho trường hợp máy ngủ/treo dài.
        dt_ms = min(1000.0, max(0.0, (now - smooth_perf) * 1000.0))
        self._smooth_perf = now

        pred = smooth_ms + dt_ms
        if proc_usec <= self._sink_base_usec:
            # Sink chưa đẩy mẫu nào ra loa (vừa start/resume): giữ kim tại mốc để hình không chạy trước tiếng
            smooth_ms = min(pred, float(self._anchor_ms) + 120.0)
        else:
            err = hw_ms - pred
            if abs(err) > 250.0:
                # Lệch lớn thật sự: đồng hồ phần cứng là chuẩn (tiếng đang phát ở đó)
                smooth_ms = hw_ms
            else:
                # processedUSecs nhảy theo khối buffer ~40ms: hội tụ dần, đơn điệu tăng để kim không giật lùi
                smooth_ms = max(smooth_ms, pred + err * 0.15)

        pos_f = max(0.0, min(float(self.duration_ms), smooth_ms))
        self._smooth_ms = pos_f
        pos = int(round(pos_f))
        if self._buffer is not None and self.sink.state().value == QAudio.State.IdleState.value and pos < self.duration_ms - 100:
            # Tự phục hồi nếu WASAPI rơi vào IdleState do underrun thoáng qua
            self._anchor_ms = pos
            self._anchor_perf = now
            self._last_proc_perf = now
            self._smooth_ms = float(pos)
            self._smooth_perf = now
            self._restart_at(pos)
        return pos_f

    def position_ms(self) -> int:
        return int(round(self.position_ms_f()))

    def set_volume(self, volume: float):
        self._volume = max(0.0, min(1.0, float(volume)))
        if self.sink is not None and not self._muted:
            self.sink.setVolume(self._volume)

    def set_muted(self, muted: bool):
        self._muted = bool(muted)
        if self.sink is not None:
            self.sink.setVolume(0.0 if self._muted else self._volume)

    def rebuild_for_device(self, audio_dev):
        if self.sink is None or self._buffer is None or self._ba is None:
            return
        pos = self.position_ms()
        was_playing = self._is_playing
        self.sink.stop()
        self.sink.deleteLater()
        self.sink = None
        if not self._create_sink(audio_dev):
            return
        self._anchor_ms = pos
        self._anchor_perf = time.perf_counter()
        self._seek_dirty = False
        self._buffer.seek(self._byte_pos_for_ms(pos))
        self.sink.start(self._buffer)
        self._sink_base_usec = 0
        if not was_playing:
            self.sink.suspend()

    def close(self):
        self._is_playing = False
        self._seek_dirty = False
        self._anchor_ms = 0
        self._sink_base_usec = 0
        if self.sink is not None:
            self.sink.stop()
            self.sink.deleteLater()
            self.sink = None
        if self._buffer is not None:
            if self._buffer.isOpen():
                self._buffer.close()
            self._buffer.deleteLater()
            self._buffer = None
        self._ba = None
        self.duration_ms = 0


class _PcmSignals(QObject):
    pcm_ready = Signal(int, bytes, int, int)
    peaks_ready = Signal(int, str, object)


class _FrameRelay(QObject):
    """Nhận videoFrameChanged (có thể từ thread render) và gọi callback trên thread UI."""

    def __init__(self, callback):
        super().__init__()
        self._callback = callback

    @Slot()
    def on_frame(self, *_):
        self._callback()


class _PcmDecodeWorker(QRunnable):
    """Giải mã nền audio sang PCM Int16 mono (nhánh siêu tốc <2ms cho WAV mixdown) và tính luôn peak sóng âm trong 1 lượt đọc."""

    def __init__(
        self,
        gen: int,
        file_path: str,
        signals: _PcmSignals,
        is_stale=None,
        peak_target: tuple[str, int] | None = None,
    ):
        super().__init__()
        self.gen = gen
        self.file_path = file_path
        self.signals = signals
        self._is_stale = is_stale
        self._peak_target = peak_target

    def _stale(self) -> bool:
        try:
            return bool(self._is_stale and self._is_stale())
        except Exception:
            return False

    def _emit_peaks_from_pcm(self, pcm_bytes: bytes) -> None:
        if not self._peak_target or not pcm_bytes or self._stale():
            return
        try:
            import numpy as np
            from src.audio import media_io
            target_path, num_peaks = self._peak_target
            arr = media_io.cache_waveform_peaks_from_pcm(
                target_path,
                np.frombuffer(pcm_bytes, dtype=np.int16),
                num_peaks,
            )
            if len(arr) > 0 and not self._stale():
                self.signals.peaks_ready.emit(self.gen, target_path, arr)
        except Exception:
            pass

    def run(self):
        emitted = False
        try:
            if self._stale():
                emitted = True
                return
            if self.file_path.lower().endswith(".wav"):
                try:
                    import wave
                    import numpy as np
                    with wave.open(self.file_path, "rb") as w:
                        rate = w.getframerate()
                        n_ch = w.getnchannels()
                        if w.getsampwidth() == 2 and rate > 0 and n_ch >= 1:
                            raw = w.readframes(w.getnframes())
                            if self._stale():
                                emitted = True
                                return
                            if n_ch > 1:
                                arr = np.frombuffer(raw, dtype=np.int16)
                                raw = arr.reshape(-1, n_ch).mean(axis=1).astype(np.int16).tobytes()
                            if raw:
                                dur_ms = int(len(raw) / (2.0 * rate) * 1000.0)
                                emitted = True
                                self._emit_peaks_from_pcm(raw)
                                self.signals.pcm_ready.emit(self.gen, raw, dur_ms, rate)
                                return
                except Exception:
                    pass

            import av
            buf = bytearray()
            with av.open(self.file_path) as container:
                if not container.streams.audio:
                    return
                stream = container.streams.audio[0]
                stream.thread_type = "AUTO"
                resampler = av.AudioResampler(format="s16", layout="mono", rate=PCM_SAMPLE_RATE)
                for frame_idx, frame in enumerate(container.decode(stream)):
                    if (frame_idx & 63) == 0 and self._stale():
                        emitted = True
                        return
                    for resampled in resampler.resample(frame):
                        buf.extend(resampled.to_ndarray().tobytes())
                if self._stale():
                    emitted = True
                    return
                for resampled in resampler.resample(None):
                    buf.extend(resampled.to_ndarray().tobytes())
            if buf:
                pcm_bytes = bytes(buf)
                dur_ms = int(len(pcm_bytes) / (2.0 * PCM_SAMPLE_RATE) * 1000.0)
                emitted = True
                self._emit_peaks_from_pcm(pcm_bytes)
                self.signals.pcm_ready.emit(self.gen, pcm_bytes, dur_ms, PCM_SAMPLE_RATE)
        except RuntimeError:
            pass
        except Exception as ex:
            logger.debug(f"[AudioEngine] Bỏ qua PCM pre-decode '{self.file_path}': {ex}")
        finally:
            if not emitted and not self._stale():
                try:
                    self.signals.pcm_ready.emit(self.gen, b"", 0, PCM_SAMPLE_RATE)
                except RuntimeError:
                    pass


class AudioEngine:
    """
    `player` phát audio (và video nếu chỉ có 1 clip). Với nhiều clip, audio là bản ghép,
    còn `video_player` hoán đổi nguồn theo phân đoạn để hình khớp playhead.
    """

    def __init__(self):
        self.player = QMediaPlayer()
        self.audio_output = QAudioOutput()
        self.player.setAudioOutput(self.audio_output)
        # QAudioOutput chốt thiết bị mặc định lúc tạo và không tự đổi theo hệ điều hành: cắm tai nghe /
        # bật Bluetooth sau khi mở app thì tiếng vẫn ra loa cũ hoặc mất hẳn (người dùng phản ánh). Theo dõi để bám theo.
        self._media_devices = QMediaDevices()
        self._media_devices.audioOutputsChanged.connect(self._follow_default_audio_output)

        self.video_player = QMediaPlayer()
        self.video_player.mediaStatusChanged.connect(self._on_video_media_status_changed)
        self.player.playbackStateChanged.connect(
            lambda st: self._enforce_stopped_guard(self.player, st)
        )
        self.video_player.playbackStateChanged.connect(
            lambda st: self._enforce_stopped_guard(self.video_player, st)
        )
        self.video_surface = None
        self._video_blank_cb = None
        self._is_video_blank = False
        self.video_segments: list[dict] = []
        self._current_video_path: str | None = None
        self._pending_video_seek_ms: int | None = None
        self._pending_audio_seek_ms: int | None = None
        self._last_drift_sync_time = 0.0
        self.player.mediaStatusChanged.connect(self._on_audio_media_status_changed)

        self.is_loaded = False
        self.has_video = False
        self.real_duration_ms = 0
        self._want_playing = False
        self._reached_end = False

        self._user_volume: float = 1.0
        self._user_muted: bool = False
        self._load_gen: int = 0
        self._use_pcm: bool = False
        self._pcm_loaded: bool = False
        self._playback_rate: float = 1.0
        self._last_seek_ms: int = 0
        self._seek_guard_target_ms: int | None = None
        self._seek_guard_until: float = 0.0
        self._pcm_player = StreamingWasapiPlayer()
        self._pcm_signals = _PcmSignals()
        self._pcm_signals.pcm_ready.connect(self._on_pcm_ready)
        self._pcm_signals.peaks_ready.connect(self._on_pcm_peaks_ready)
        self._peaks_cb = None
        self._direct_start_ms: int = 0
        self._direct_in_ms: int = 0
        self._gap_playing: bool = False
        self._gap_anchor_ms: float = 0.0
        self._gap_anchor_perf: float = 0.0
        self._scrub_target_ms: int | None = None
        self._scrub_issued_ms: int | None = None
        self._scrub_shown_ms: int | None = None
        self._scrub_issued_at: float = 0.0
        self._frame_relay = _FrameRelay(self._on_video_frame_shown)
        # Mở ấm WASAPI một lần duy nhất sau khởi động (tránh độ trễ ~550ms ở lần bấm Play đầu tiên)
        QTimer.singleShot(150, self._pcm_player.warm_up)

    @property
    def using_pcm(self) -> bool:
        return self._use_pcm

    def set_peaks_callback(self, cb):
        """Callback(path: str, peaks: np.ndarray) nhận peak sóng âm tính gộp trong _PcmDecodeWorker (1 lượt đọc)."""
        self._peaks_cb = cb

    def _on_pcm_peaks_ready(self, gen: int, path: str, peaks) -> None:
        if gen != self._load_gen or not self.is_loaded or self._peaks_cb is None:
            return
        try:
            self._peaks_cb(path, peaks)
        except Exception:
            pass

    def _tl_to_media_ms(self, tl_ms: int) -> int:
        return max(0, self._direct_in_ms + max(0, int(tl_ms) - self._direct_start_ms))

    def _media_to_tl_ms(self, media_ms: int) -> int:
        if self._direct_start_ms == 0 and self._direct_in_ms == 0:
            return max(0, int(media_ms))
        return max(0, min(self.real_duration_ms, self._direct_start_ms + (int(media_ms) - self._direct_in_ms)))

    def _on_pcm_ready(self, gen: int, pcm_bytes: bytes, dur_ms: int, sample_rate: int = PCM_SAMPLE_RATE):
        if gen != self._load_gen or not self.is_loaded:
            return
        if not pcm_bytes:
            # Không có audio stream hoặc giải mã PCM thất bại: gắn lại QAudioOutput cho self.player để dự phòng
            if not self._pcm_loaded:
                self._attach_player_audio(True)
                self.audio_output.setMuted(self._user_muted)
                self.audio_output.setVolume(self._user_volume)
            return
        was_playing = (self.player.playbackState() == _PLAYING) or self._want_playing
        cur_ms = self.get_position_ms()
        if not was_playing:
            cur_ms = self._last_seek_ms
        elif cur_ms < 50 and self._last_seek_ms > 200:
            cur_ms = self._last_seek_ms
        # Nếu người dùng đã bấm Play trước khi PCM xong và QMediaPlayer đang phát tiếng bình thường:
        # nạp sẵn PCM ở trạng thái tạm dừng, KHÔNG gọi setAudioOutput(None) giữa lúc đang phát để tránh khựng/deadlock.
        # Lần Pause hoặc Seek kế tiếp sẽ tự chuyển sang PCM trễ thấp.
        playing_via_qt = bool(was_playing and self.player.audioOutput() is not None)
        auto_play_pcm = bool(was_playing and not playing_via_qt and abs(self._playback_rate - 1.0) < 1e-3)
        if not self._pcm_player.load_pcm(pcm_bytes, sample_rate, start_ms=cur_ms, auto_play=auto_play_pcm):
            # Fallback bắt buộc: nếu WASAPI/QAudioSink không nạp được PCM thì phải trả QAudioOutput lại cho self.player
            self._attach_player_audio(True)
            self.audio_output.setMuted(self._user_muted)
            self.audio_output.setVolume(self._user_volume)
            return
        self._pcm_loaded = True
        self._pcm_player.set_volume(self._user_volume)
        self._pcm_player.set_muted(self._user_muted)
        if playing_via_qt:
            self._use_pcm = False
            return
        if abs(self._playback_rate - 1.0) >= 1e-3:
            self._use_pcm = False
            self._attach_player_audio(True)
            self.audio_output.setMuted(self._user_muted)
            return
        # Tắt tiếng QMediaPlayer để chỉ phát qua QAudioSink PCM (tránh phát đúp), tháo hẳn audio output của nó
        self.audio_output.setMuted(True)
        self._attach_player_audio(False)
        if not (self.has_video and not self._multi_clip_video):
            self.player.pause()
        self._use_pcm = True

    def _promote_to_pcm_if_ready(self, pos_ms: int | None = None) -> None:
        """Chuyển an toàn sang PCM trễ thấp khi đang dừng ở tốc độ 1x (tránh chuyển giữa lúc đang phát)."""
        if not (self.is_loaded and self._pcm_loaded and not self._use_pcm and not self._want_playing):
            return
        if abs(self._playback_rate - 1.0) >= 1e-3:
            return
        target = self._last_seek_ms if pos_ms is None else max(0, min(int(pos_ms), self.real_duration_ms))
        self.audio_output.setMuted(True)
        self._attach_player_audio(False)
        self._pcm_player.seek(target)
        self._use_pcm = True

    def _attach_player_audio(self, on: bool) -> None:
        """Gắn/tháo QAudioOutput khỏi self.player (dừng session trước nếu đang có nguồn để tránh deadlock Qt 6.11 FFmpeg)."""
        has = self.player.audioOutput() is not None
        if on == has:
            return
        target = self.audio_output if on else None
        src = self.player.source()
        if src.isEmpty():
            self.player.setAudioOutput(target)
            return
        was_playing = (self.player.playbackState() == _PLAYING)
        cur_pos = self.player.position()
        self.player.stop()
        self.player.setAudioOutput(target)
        if cur_pos > 0:
            self._pending_audio_seek_ms = cur_pos
        if was_playing:
            self.player.play()
        elif self.has_video:
            self.player.pause()

    def _follow_default_audio_output(self):
        default_dev = QMediaDevices.defaultAudioOutput()
        if default_dev.isNull() or default_dev == self.audio_output.device():
            return
        logger.info(f"[AudioEngine] Đổi thiết bị phát âm thanh sang: '{default_dev.description()}'")
        self.audio_output.setDevice(default_dev)
        if self._use_pcm:
            self._pcm_player.rebuild_for_device(default_dev)

    # --- Âm lượng ---
    def set_video_output(self, video_widget):
        self.video_surface = video_widget
        self.player.setVideoOutput(video_widget)
        sink = video_widget.videoSink() if hasattr(video_widget, "videoSink") else None
        if sink is not None:
            # Frame có thể được phát từ thread render: chuyển về thread UI rồi mới seek tiếp
            sink.videoFrameChanged.connect(self._frame_relay.on_frame, Qt.ConnectionType.QueuedConnection)

    # --- Scrub preview (kéo playhead thấy từng frame như Premiere) ---
    def scrub_video(self, pos_ms: int) -> None:
        """Xem trước frame tại pos_ms khi đang kéo playhead. Lệnh mới nhất thắng, không dồn hàng đợi seek."""
        if not self.is_loaded or not self.has_video or not self.video_surface:
            return
        self._scrub_target_ms = max(0, min(int(pos_ms), self.real_duration_ms))
        inflight = (
            self._scrub_issued_ms is not None
            and time.perf_counter() - self._scrub_issued_at < SCRUB_SEEK_TIMEOUT_SEC
        )
        if not inflight:
            self._issue_scrub_seek()

    def _issue_scrub_seek(self) -> None:
        target = self._scrub_target_ms
        if target is None or target == self._scrub_shown_ms:
            self._scrub_issued_ms = None
            return
        self._scrub_issued_ms = target
        self._scrub_issued_at = time.perf_counter()
        if self.video_segments:
            self.sync_video_frame(target, False)
        elif self._direct_start_ms > 0 and target < self._direct_start_ms:
            self._set_video_blank(True)
            self._scrub_shown_ms = target
            self._scrub_issued_ms = None
        else:
            self._set_video_blank(False)
            # 1 clip chạy thẳng: self.player giữ cả hình lẫn tiếng, seek khi đang dừng sẽ vẽ frame tại đó
            self.player.setPosition(self._tl_to_media_ms(target))

    def _on_video_frame_shown(self) -> None:
        if self._scrub_issued_ms is None:
            return
        self._scrub_shown_ms = self._scrub_issued_ms
        self._scrub_issued_ms = None
        if self._scrub_target_ms is not None:
            self._issue_scrub_seek()

    def end_scrub(self) -> None:
        self._scrub_target_ms = None
        self._scrub_issued_ms = None
        self._scrub_shown_ms = None

    def set_video_blank_callback(self, cb):
        self._video_blank_cb = cb

    def _set_video_blank(self, blank: bool):
        b = bool(blank)
        if self._is_video_blank == b:
            return
        self._is_video_blank = b
        if self._video_blank_cb is not None:
            try:
                self._video_blank_cb(b)
            except Exception:
                pass

    def _enforce_stopped_guard(self, player: QMediaPlayer, state: QMediaPlayer.PlaybackState):
        if state == _PLAYING and not self._want_playing:
            player.pause()

    def set_volume(self, volume: float):
        self._user_volume = max(0.0, min(1.0, float(volume)))
        self.audio_output.setVolume(self._user_volume)
        self._pcm_player.set_volume(self._user_volume)

    def get_volume(self) -> float:
        return self._user_volume

    def set_muted(self, muted: bool):
        self._user_muted = bool(muted)
        self._pcm_player.set_muted(self._user_muted)
        if not self._use_pcm:
            self.audio_output.setMuted(self._user_muted)

    def is_muted(self) -> bool:
        return self._user_muted

    @property
    def duration_ms(self) -> int:
        return self.real_duration_ms

    # --- Nạp media ---
    def load(
        self,
        file_path: str,
        source_clips: list | None = None,
        keep_video: bool = False,
        *,
        peak_target: tuple[str, int] | None = None,
    ) -> bool:
        """
        keep_video: dựng lại timeline (kéo/thả/đổi tốc độ clip) chỉ thay tiếng + bảng segment, giữ nguồn video
        đang hiện. close() xoá nguồn video làm khung hình chớp đen rồi nạp lại mỗi lần nhả chuột.
        """
        if not file_path or not os.path.exists(file_path):
            return False

        is_valid, err_msg = probe_media_file(file_path)
        keep_path = self._current_video_path if keep_video and self.is_loaded and self.video_segments else None
        if keep_path:
            self._reset_audio_only()
        else:
            self.close()
        if not is_valid:
            logger.warning(f"[AudioEngine] Bỏ qua nạp tệp media hỏng: '{file_path}' ({err_msg})")
            return False

        clip_end_ms = max(
            (int(c.get("end_ms", 0)) for c in (source_clips or []) if isinstance(c, dict)),
            default=0,
        )
        media_dur_ms = get_accurate_audio_duration_ms(file_path)
        self.real_duration_ms = clip_end_ms if clip_end_ms > 0 else media_dur_ms
        # 1 clip ở tốc độ 1x nạp thẳng file gốc (kể cả đã trim in_ms/out hay đặt lệch start_ms > 0):
        # KHÔNG cần mixdown WAV 30-60 phút; self.player giữ đồng bộ A/V phần cứng tự nhiên của Qt.
        is_single_direct = (
            source_clips
            and len(source_clips) == 1
            and isinstance(source_clips[0], dict)
            and abs(float(source_clips[0].get("speed", 1.0) or 1.0) - 1.0) < 1e-3
            and os.path.normcase(os.path.abspath(file_path))
            == os.path.normcase(os.path.abspath(source_clips[0].get("path", "")))
        )
        if is_single_direct:
            c0 = source_clips[0]
            self._direct_start_ms = max(0, int(c0.get("start_ms", 0) or 0))
            self._direct_in_ms = max(0, int(c0.get("in_ms", 0) or 0))
            c0_src_dur = int(c0.get("src_dur_ms", c0["end_ms"] - c0["start_ms"]))
            c0_media_dur = int(c0.get("media_dur_ms", media_dur_ms or c0_src_dur))
            direct_trimmed_or_offset = (
                self._direct_start_ms > 0
                or self._direct_in_ms > 0
                or (c0_media_dur > 0 and c0_src_dur < max(0, c0_media_dur - 50))
            )
        else:
            self._direct_start_ms = 0
            self._direct_in_ms = 0
            direct_trimmed_or_offset = False

        if source_clips and not is_single_direct and (len(source_clips) > 1 or isinstance(source_clips[0], dict)):
            self._load_multi_clip_video(source_clips, keep_path)
        else:
            self.video_segments.clear()
            self._current_video_path = None
            allow_vid = (
                bool(source_clips[0].get("has_video", True))
                if (source_clips and isinstance(source_clips[0], dict))
                else True
            )
            self.has_video = allow_vid and (os.path.splitext(file_path)[1].lower() in VIDEO_EXTENSIONS)
            if self.video_surface:
                self.video_player.setVideoOutput(None)
                self.player.setVideoOutput(self.video_surface if self.has_video else None)

        self._load_gen += 1
        self._use_pcm = False
        self._pcm_loaded = False
        self._playback_rate = 1.0
        self._want_playing = False
        self._reached_end = False
        self._gap_playing = False
        self._pcm_player.close()
        self.player.setPlaybackRate(1.0)

        # Kiểm tra tệp có luồng âm thanh không (WAV luôn có; video thì tra bảng probe đã cache O(1))
        is_wav = file_path.lower().endswith(".wav")
        if is_wav:
            has_audio_stream = True
        else:
            st_info = probe_media_streams(file_path) or {}
            has_audio_stream = bool(st_info.get("has_audio", True))

        # Chiến lược chuẩn NLE (Premiere / DaVinci):
        # Mọi tệp có âm thanh (từ clip 5s tới video 4 giờ, kể cả đã trim in/out hoặc đặt lệch start_ms > 0)
        # đều phát qua StreamingWasapiPlayer (WASAPI mở sẵn + ring-buffer PyAV ~2.5s = ~240KB RAM):
        # -> Bấm Play có tiếng sau ~15-30ms (bỏ hẳn độ trễ 1-2s của QMediaPlayer và không phải decode cả file vào RAM!).
        # -> self.player chỉ giải mã phần cứng video (audioOutput=None), tránh deadlock Qt 6.11 FFmpeg.
        stream_ok = False
        if has_audio_stream:
            stream_ok = self._pcm_player.load_media(
                file_path,
                self.real_duration_ms,
                start_ms=self._direct_start_ms,
                in_ms=self._direct_in_ms,
                end_ms=clip_end_ms if clip_end_ms > 0 else self.real_duration_ms,
            )

        if stream_ok:
            self._use_pcm = True
            self._pcm_loaded = True
            self._pcm_player.set_volume(self._user_volume)
            self._pcm_player.set_muted(self._user_muted)
            self._attach_player_audio(False)
            self.audio_output.setMuted(True)
        elif not has_audio_stream:
            # Video không có luồng âm thanh: giữ audioOutput=None để Qt FFmpeg không khởi tạo audio sink thừa
            self._attach_player_audio(False)
            self.audio_output.setMuted(True)
        else:
            # Dự phòng khi máy không có thiết bị âm thanh WASAPI khả dụng
            self._attach_player_audio(True)
            self.audio_output.setMuted(self._user_muted)
            self.audio_output.setVolume(self._user_volume)

        # Chỉ nạp nguồn video vào QMediaPlayer khi thật sự cần hiển thị hình (hoặc đang ở chế độ dự phòng không dùng WASAPI)
        if self.has_video or not stream_ok:
            self.player.setSource(QUrl.fromLocalFile(file_path))
            if self._direct_in_ms > 0:
                self._pending_audio_seek_ms = self._direct_in_ms
            self.player.pause()  # Pre-roll demuxer & decoder hình ngay khi nạp để bấm Play mượt tức thì
        if self.real_duration_ms <= 0:
            self.real_duration_ms = max(1000, self.player.duration())
        self.is_loaded = True
        self._set_video_blank(self._direct_start_ms > 0)
        return True

    def _reset_audio_only(self):
        self._load_gen += 1
        self._use_pcm = False
        self._pcm_loaded = False
        self._playback_rate = 1.0
        self._want_playing = False
        self._reached_end = False
        self._gap_playing = False
        self._direct_start_ms = 0
        self._direct_in_ms = 0
        self._pcm_player.close()
        self.player.stop()
        self.player.setPlaybackRate(1.0)
        self.player.setSource(QUrl())
        self.video_segments.clear()
        self._pending_video_seek_ms = None
        self._pending_audio_seek_ms = None
        self.is_loaded = False
        self._set_playing(self.video_player, False)

    def _on_audio_media_status_changed(self, status: QMediaPlayer.MediaStatus):
        if status == QMediaPlayer.MediaStatus.EndOfMedia:
            # QMediaPlayer tự dừng ở cuối file (có thể sớm hơn độ dài timeline): báo cho thanh phát biết để dừng gọn
            self._reached_end = True
            return
        if status not in (QMediaPlayer.MediaStatus.LoadedMedia, QMediaPlayer.MediaStatus.BufferedMedia):
            return
        if self._pending_audio_seek_ms is not None:
            pos = self._pending_audio_seek_ms
            self._pending_audio_seek_ms = None
            self.player.setPosition(pos)
            if self.has_video and not self._multi_clip_video:
                pass
            elif self.has_video:
                self.sync_video_frame(pos, self.player.playbackState() == _PLAYING)

    def _load_multi_clip_video(self, source_clips: list, keep_path: str | None = None) -> None:
        cur_ms = 0
        for p in source_clips:
            clip_path = p["path"] if isinstance(p, dict) else str(p)
            if not os.path.exists(clip_path):
                continue
            if isinstance(p, dict) and "start_ms" in p:
                seg_start, seg_end = int(p["start_ms"]), int(p["end_ms"])
            else:
                seg_start = cur_ms
                seg_end = cur_ms + get_accurate_audio_duration_ms(clip_path)
            self.video_segments.append({
                "path": clip_path,
                "start_ms": seg_start,
                "end_ms": seg_end,
                "in_ms": int(p.get("in_ms", 0) or 0) if isinstance(p, dict) else 0,
                # Dict có thể ghi rõ has_video=False (clip trên track video đang ẩn, hoặc chỉ là tiếng)
                "has_video": (p.get("has_video", True) if isinstance(p, dict) else True)
                             and os.path.splitext(clip_path)[1].lower() in VIDEO_EXTENSIONS,
                "speed": float(p.get("speed", 1.0) or 1.0) if isinstance(p, dict) else 1.0,
            })
            cur_ms = max(cur_ms, seg_end)
        # Giữ nguyên thứ tự truyền vào: đó là thứ tự ưu tiên lấy hình khi clip chồng nhau (track video trên cùng trước)

        # Tổng thời lượng các clip chính xác hơn header của file audio đã ghép
        if cur_ms > 0:
            self.real_duration_ms = cur_ms
        self.has_video = any(s["has_video"] for s in self.video_segments)
        if self.has_video and self.video_surface:
            self.player.setVideoOutput(None)
            self.video_player.setVideoOutput(self.video_surface)
            if keep_path and any(s["path"] == keep_path and s["has_video"] for s in self.video_segments):
                # Nguồn video vẫn còn trên timeline: giữ nguyên, sync_video_frame chỉ đổi nguồn khi playhead sang clip khác
                self._current_video_path = keep_path
                return
            first_vid = next(s for s in self.video_segments if s["has_video"])
            self._current_video_path = first_vid["path"]
            self.video_player.setSource(QUrl.fromLocalFile(first_vid["path"]))
            self.video_player.pause()

    # --- Đồng bộ video đa clip ---
    def _on_video_media_status_changed(self, status: QMediaPlayer.MediaStatus):
        if status not in (QMediaPlayer.MediaStatus.LoadedMedia, QMediaPlayer.MediaStatus.BufferedMedia):
            return
        # setPosition trước khi media nạp xong bị Qt bỏ qua, nên seek được hoãn tới đây
        if self._pending_video_seek_ms is not None:
            self.video_player.setPosition(self._pending_video_seek_ms)
            self._pending_video_seek_ms = None
        if self._want_playing:
            if self.video_player.playbackState() != _PLAYING:
                self.video_player.play()
        elif self.video_player.playbackState() == _PLAYING:
            self.video_player.pause()
        if self.video_surface and hasattr(self.video_surface, "update"):
            self.video_surface.update()

    def _segment_at(self, pos_ms: int) -> dict | None:
        for seg in self.video_segments:
            if seg["start_ms"] <= pos_ms < seg["end_ms"]:
                return seg
        return None

    @staticmethod
    def _set_playing(player: QMediaPlayer, playing: bool) -> None:
        if playing and player.playbackState() != _PLAYING:
            player.play()
        elif not playing:
            player.pause()

    def sync_video_frame(self, pos_ms: int, is_playing: bool):
        """Chọn clip video theo playhead, hoán nguồn khi sang clip khác và kéo lại khi lệch."""
        if not self.video_segments and self._direct_start_ms > 0:
            self._set_video_blank(pos_ms < self._direct_start_ms)
        if not self.has_video or not self.video_surface:
            return
        effective_playing = bool(is_playing and self._want_playing)

        if not self.video_segments:
            if self._direct_start_ms > 0 and pos_ms < self._direct_start_ms:
                self._set_video_blank(True)
                self._set_playing(self.player, False)
                if abs(self.player.position() - self._direct_in_ms) > VIDEO_DRIFT_PAUSED_MS:
                    self.player.setPosition(self._direct_in_ms)
                return
            self._set_video_blank(False)
            if self._use_pcm:
                # 1 clip video chạy trên self.player (đã tắt tiếng): đồng bộ hình theo đồng hồ WASAPI streaming
                media_pos = self._tl_to_media_ms(pos_ms)
                self._set_playing(self.player, effective_playing)
                drift = abs(self.player.position() - media_pos)
                if effective_playing:
                    now = time.time()
                    if drift > VIDEO_DRIFT_PLAYING_MS and (drift > 1000 or now - self._last_drift_sync_time > VIDEO_DRIFT_RESYNC_INTERVAL_SEC):
                        self._last_drift_sync_time = now
                        self.player.setPosition(media_pos)
                elif drift > VIDEO_DRIFT_PAUSED_MS:
                    self.player.setPosition(media_pos)
            elif not self.player.source().isEmpty() and not effective_playing:
                self._set_playing(self.player, False)
            return

        seg = self._segment_at(pos_ms)
        if not seg or not seg["has_video"]:
            self.video_player.pause()
            self._set_video_blank(True)
            return
        self._set_video_blank(False)

        # Clip đổi tốc độ / đã trim in_ms: tiếng đã cắt/kéo giãn sẵn trong mixdown, hình thì bù in_ms
        in_clip_pos_ms = int(seg.get("in_ms", 0) + max(0, pos_ms - seg["start_ms"]) * seg["speed"])
        target_rate = float(seg["speed"]) * self._playback_rate
        if abs(self.video_player.playbackRate() - target_rate) > 1e-3:
            self.video_player.setPlaybackRate(target_rate)
        if self._current_video_path != seg["path"]:
            self._current_video_path = seg["path"]
            self._pending_video_seek_ms = in_clip_pos_ms
            self.video_player.setSource(QUrl.fromLocalFile(seg["path"]))
            if effective_playing:
                self.video_player.play()
            else:
                self.video_player.pause()
            return

        self._set_playing(self.video_player, effective_playing)
        drift = abs(self.video_player.position() - in_clip_pos_ms)
        if effective_playing:
            now = time.time()
            # Lệch lớn (vừa seek / phát lại từ đầu) thì kéo ngay; lệch nhỏ mới giãn nhịp để không khựng giải mã
            if drift > VIDEO_DRIFT_PLAYING_MS and (drift > 1000 or now - self._last_drift_sync_time > VIDEO_DRIFT_RESYNC_INTERVAL_SEC):
                self._last_drift_sync_time = now
                self.video_player.setPosition(in_clip_pos_ms)
        elif drift > VIDEO_DRIFT_PAUSED_MS:
            self.video_player.setPosition(in_clip_pos_ms)

    # --- Điều khiển phát ---
    @property
    def _multi_clip_video(self) -> bool:
        return bool(self.video_segments) and self.has_video

    @property
    def reached_end(self) -> bool:
        """Đã phát tới cuối timeline."""
        if self._use_pcm:
            return bool(self._pcm_player.reached_end)
        return bool(self._reached_end)

    @staticmethod
    def _is_windows_media_backend() -> bool:
        backend = os.environ.get("QT_MEDIA_BACKEND", "").strip().lower()
        if backend == "windows":
            return True
        if backend == "ffmpeg":
            return False
        if getattr(sys, "frozen", False):
            import PySide6
            pyside_dir = os.path.dirname(PySide6.__file__)
            return not any(
                fn.lower().startswith("avcodec-") and fn.lower().endswith(".dll")
                for fn in os.listdir(pyside_dir)
            )
        return False

    def set_playback_rate(self, rate: float):
        """Đổi tốc độ phát (Shuttle 1x / 2x / 4x chuẩn Premiere) tức thì ngay trên StreamingWasapiPlayer."""
        rate = max(0.25, min(4.0, float(rate or 1.0)))
        if abs(self._playback_rate - rate) < 1e-3 and abs(self.player.playbackRate() - rate) < 1e-3:
            return
        cur_pos = self.get_position_ms() if self.is_loaded else 0
        self._playback_rate = rate
        self.player.setPlaybackRate(rate)
        if not self.is_loaded:
            return
        if self._use_pcm:
            self._pcm_player.set_playback_rate(rate)
        if self.has_video and self._multi_clip_video:
            seg = self._segment_at(cur_pos)
            if seg and seg["has_video"]:
                self.video_player.setPlaybackRate(float(seg["speed"]) * rate)

    def play(self, start_real_ms: int | None = None):
        if not self.is_loaded:
            return
        at_end = self._reached_end or self.player.mediaStatus() == QMediaPlayer.MediaStatus.EndOfMedia
        self._reached_end = False
        self._want_playing = True
        self.end_scrub()
        if start_real_ms is not None:
            self._last_seek_ms = max(0, min(int(start_real_ms), self.real_duration_ms))
            self._last_drift_sync_time = 0.0
        if self._use_pcm:
            self._pcm_player.play(start_real_ms)
            if self.has_video:
                self.sync_video_frame(self._pcm_player.position_ms(), True)
            return
        # Người dùng bấm Play trước khi PCM nền giải mã xong (đặc biệt trên file dài 15–60 phút):
        # gắn lại QAudioOutput cho self.player ngay lập tức để nghe được tiếng cùng lúc với hình!
        reattached_audio = False
        if self.player.audioOutput() is None:
            self.player.stop()
            self.player.setAudioOutput(self.audio_output)
            self.audio_output.setMuted(self._user_muted)
            self.audio_output.setVolume(self._user_volume)
            reattached_audio = True
        if abs(self.player.playbackRate() - self._playback_rate) > 1e-3:
            self.player.setPlaybackRate(self._playback_rate)

        target_tl = max(
            0,
            min(
                int(start_real_ms if start_real_ms is not None else self._last_seek_ms),
                self.real_duration_ms,
            ),
        )
        # Clip đơn đặt lệch khỏi 00:00 (start_ms > 0): khoảng trống đầu chạy đồng hồ im lặng, tới start_ms tự bật phát
        if not self.video_segments and self._direct_start_ms > 0 and target_tl < self._direct_start_ms:
            self._gap_playing = True
            self._gap_anchor_ms = float(target_tl)
            self._gap_anchor_perf = time.perf_counter()
            self.player.pause()
            self.player.setPosition(self._direct_in_ms)
            self._set_video_blank(True)
            return

        self._gap_playing = False
        if not self.video_segments:
            self._set_video_blank(False)
        target_media = self._tl_to_media_ms(target_tl)
        if start_real_ms is not None or at_end or reattached_audio or self._direct_in_ms > 0 or self._direct_start_ms > 0:
            self._seek_guard_target_ms = target_tl
            self._seek_guard_until = time.perf_counter() + 1.2
            if at_end and not reattached_audio and self._is_windows_media_backend():
                # Windows Media Foundation plugin hay treo ở EndOfMedia: stop() trước để reset topology
                self.player.stop()
            if (reattached_audio or self._direct_in_ms > 0) and target_media > 0:
                status = self.player.mediaStatus()
                if status not in (QMediaPlayer.MediaStatus.LoadedMedia, QMediaPlayer.MediaStatus.BufferedMedia):
                    self._pending_audio_seek_ms = target_media
            if at_end or reattached_audio or abs(self.player.position() - target_media) > 20:
                self.player.setPosition(target_media)
        self.player.play()
        if self._multi_clip_video:
            self.sync_video_frame(self.player.position(), True)

    def pause(self):
        if not self.is_loaded:
            return
        cur_pos = self.get_position_ms()
        self._want_playing = False
        self._gap_playing = False
        self._pcm_player.pause()
        self.player.pause()
        self.video_player.pause()
        self._last_seek_ms = cur_pos
        self._promote_to_pcm_if_ready(cur_pos)

    def stop(self):
        if not self.is_loaded:
            return
        self._want_playing = False
        self._gap_playing = False
        if self._use_pcm:
            self._pcm_player.pause()
            self._pcm_player.seek(0)
        self.player.stop()
        self.player.setPosition(self._direct_in_ms)
        self.video_player.stop()
        self.video_player.setPosition(0)

    def seek(self, position_real_ms: int, sync_video: bool = True):
        if not self.is_loaded:
            return
        safe_pos = max(0, min(position_real_ms, self.real_duration_ms))
        self._last_seek_ms = safe_pos
        self._reached_end = False
        if not self._want_playing:
            self._promote_to_pcm_if_ready(safe_pos)
        if self._use_pcm:
            self._pcm_player.seek(safe_pos)
            if sync_video and self.has_video:
                self.sync_video_frame(safe_pos, self._pcm_player.is_playing)
            elif not self.video_segments:
                self._set_video_blank(self._direct_start_ms > 0 and safe_pos < self._direct_start_ms)
            return
        # Clip đơn đặt lệch khỏi 00:00: nếu tua vào khoảng trống trước clip thì ẩn hình và chờ tới start_ms
        if not self.video_segments and self._direct_start_ms > 0 and safe_pos < self._direct_start_ms:
            self._set_video_blank(True)
            self._seek_guard_target_ms = None
            self.player.pause()
            self.player.setPosition(self._direct_in_ms)
            if self._want_playing:
                self._gap_playing = True
                self._gap_anchor_ms = float(safe_pos)
                self._gap_anchor_perf = time.perf_counter()
            else:
                self._gap_playing = False
            return

        was_in_gap = self._gap_playing
        self._gap_playing = False
        if not self.video_segments:
            self._set_video_blank(False)
        media_pos = self._tl_to_media_ms(safe_pos)
        self._seek_guard_target_ms = safe_pos
        self._seek_guard_until = time.perf_counter() + 1.2
        status = self.player.mediaStatus()
        if status not in (QMediaPlayer.MediaStatus.LoadedMedia, QMediaPlayer.MediaStatus.BufferedMedia):
            self._pending_audio_seek_ms = media_pos
        else:
            self._pending_audio_seek_ms = None
        if sync_video or not self.has_video:
            self.player.setPosition(media_pos)
        if self._want_playing and was_in_gap:
            self.player.play()
        if sync_video and self.has_video:
            self.sync_video_frame(safe_pos, self.player.playbackState() == _PLAYING)

    def _advance_gap_clock(self) -> float | None:
        if not self._gap_playing:
            return None
        elapsed = max(0.0, (time.perf_counter() - self._gap_anchor_perf) * 1000.0 * self._playback_rate)
        pos_f = self._gap_anchor_ms + elapsed
        if pos_f >= float(self._direct_start_ms):
            self._gap_playing = False
            self._set_video_blank(False)
            self._last_seek_ms = self._direct_start_ms
            self._seek_guard_target_ms = self._direct_start_ms
            self._seek_guard_until = time.perf_counter() + 1.2
            self.player.setPosition(self._direct_in_ms)
            if self._want_playing:
                self.player.play()
            return float(self._direct_start_ms)
        return pos_f

    def get_position_ms_f(self) -> float:
        if not self.is_loaded:
            return 0.0
        if self._use_pcm:
            return self._pcm_player.position_ms_f()
        gap_pos = self._advance_gap_clock()
        if gap_pos is not None:
            return gap_pos
        return float(self.get_position_ms())

    def get_position_ms(self) -> int:
        if not self.is_loaded:
            return 0
        if self._use_pcm:
            return self._pcm_player.position_ms()
        gap_pos = self._advance_gap_clock()
        if gap_pos is not None:
            return int(round(gap_pos))
        if not self.video_segments and self._direct_start_ms > 0 and self._last_seek_ms < self._direct_start_ms and not self._want_playing:
            return self._last_seek_ms
        if self._pending_audio_seek_ms is not None and self.player.playbackState() != _PLAYING:
            return self._media_to_tl_ms(self._pending_audio_seek_ms)
        raw = self._media_to_tl_ms(self.player.position())
        if (
            self._seek_guard_target_ms is not None
            and time.perf_counter() < self._seek_guard_until
            and abs(raw - self._seek_guard_target_ms) > 300
        ):
            return self._seek_guard_target_ms
        self._seek_guard_target_ms = None
        return raw

    def close(self):
        self._load_gen += 1
        self._use_pcm = False
        self._pcm_loaded = False
        self._playback_rate = 1.0
        self._want_playing = False
        self._reached_end = False
        self._gap_playing = False
        self._direct_start_ms = 0
        self._direct_in_ms = 0
        self._last_seek_ms = 0
        self._seek_guard_target_ms = None
        self._seek_guard_until = 0.0
        self._pcm_player.close()
        self.player.stop()
        self.player.setPlaybackRate(1.0)
        self.player.setSource(QUrl())
        self.video_player.stop()
        self.video_player.setPlaybackRate(1.0)
        self.video_player.setSource(QUrl())
        self.video_segments.clear()
        self._current_video_path = None
        self._pending_video_seek_ms = None
        self._pending_audio_seek_ms = None
        self._last_drift_sync_time = 0.0
        self.end_scrub()
        self.is_loaded = False
        self.has_video = False
