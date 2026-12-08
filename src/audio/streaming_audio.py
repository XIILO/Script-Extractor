# -*- coding: utf-8 -*-
"""
Bộ phát âm thanh streaming chuẩn NLE (Premiere / DaVinci):
- Một QAudioSink WASAPI mở SẴN duy nhất (warm-up lúc khởi động, không bao giờ đóng/mở lại khi Play/Pause/Seek -> bỏ
  hoàn toàn độ trễ 550-1800ms của WASAPI/QMediaPlayer trên Windows!).
- Bộ giải mã nền PyAV/WAV chỉ giữ ring-buffer ~2.5 giây phía trước Playhead (~240 KB RAM kể cả với video 4 giờ!).
- Seek bất kỳ vị trí nào trong file dài mất ~0.3-4ms; bấm Space có tiếng trong ~15-30ms kèm fade 5ms chống lách tách.
- Hỗ trợ trực tiếp start_ms (khoảng trống đầu), in_ms (trim đầu), end_ms (trim đuôi), và tốc độ phát 0.25x..4.0x
  mà không cần mixdown ra tệp WAV tạm.
"""
from __future__ import annotations

import collections
import os
import threading
import time
import wave
from typing import Optional

import numpy as np
from PySide6.QtCore import QObject, QTimer, Qt
from PySide6.QtMultimedia import QAudio, QAudioFormat, QAudioSink, QMediaDevices

from src.core.logger import logger

STREAM_PREFERRED_RATE = 48000
STREAM_FALLBACK_RATE = 44100
SINK_BUFFER_MS = 160         # Sức chứa WASAPI (chịu được khựng UI ~100ms không bị rẹt tiếng)
PLAY_TARGET_FILL_MS = 110    # Mức đệm mục tiêu khi đang phát (~110ms)
IDLE_SILENCE_MS = 22         # Mức im lặng tối thiểu khi đang Pause -> bấm Play ra tiếng sau ~15-25ms!
IDLE_SUSPEND_SEC = 10.0      # Sau 10s đứng yên (đệm đã sạch 100% im lặng) mới suspend WASAPI để CPU = 0%
DECODER_TARGET_BUF_SEC = 2.5 # Chỉ giải mã trước 2.5s (~240 KB RAM kể cả video 4 giờ)
DECODER_CHUNK_MS = 20        # Cắt thành lát 20ms -> lát đầu tiên sẵn sàng sau <4ms khi seek
FADE_MS = 5                  # Fade 5ms khi Play / Pause / Seek để tuyệt đối không kêu "tách"
PUMP_INTERVAL_MS = 10


def _state_val(sink: QAudioSink | None) -> int:
    if sink is None:
        return -1
    st = sink.state()
    return int(st.value) if hasattr(st, "value") else int(st)


_ST_ACTIVE = int(QAudio.State.ActiveState.value)
_ST_SUSPENDED = int(QAudio.State.SuspendedState.value)
_ST_STOPPED = int(QAudio.State.StoppedState.value)
_ST_IDLE = int(QAudio.State.IdleState.value)


def _apply_fade(pcm_i16: np.ndarray, fade_in: bool, sample_rate: int) -> np.ndarray:
    n_fade = min(len(pcm_i16), max(1, int(sample_rate * FADE_MS / 1000.0)))
    if n_fade <= 1:
        return pcm_i16
    out = pcm_i16.astype(np.float32, copy=True)
    ramp = np.linspace(0.0, 1.0, n_fade, dtype=np.float32) if fade_in else np.linspace(1.0, 0.0, n_fade, dtype=np.float32)
    if fade_in:
        out[:n_fade] *= ramp
    else:
        out[-n_fade:] *= ramp
    return np.clip(out, -32768.0, 32767.0).astype(np.int16)


class _BackgroundAudioDecoder:
    """Luồng nền giải mã audio theo yêu cầu (on-demand) với ring buffer ~2.5s quanh Playhead."""

    def __init__(self, sample_rate: int = STREAM_PREFERRED_RATE):
        self._sample_rate = int(sample_rate)
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._chunk_ready = threading.Event()
        self._stop_flag = False

        self._file_path: str = ""
        self._media_end_ms: int = 0
        self._has_audio: bool = False
        self._cmd_ver: int = 0
        self._pending_load: bool = False
        self._pending_seek_ms: Optional[int] = None

        self._queue: collections.deque[np.ndarray] = collections.deque()
        self._queue_samples: int = 0
        self._eof: bool = False
        self._target_samples: int = int(DECODER_TARGET_BUF_SEC * self._sample_rate)
        self._chunk_samples: int = max(256, int(self._sample_rate * DECODER_CHUNK_MS / 1000.0))

        self._thread = threading.Thread(target=self._run, name="StreamingAudioDecoder", daemon=True)
        self._thread.start()

    @property
    def sample_rate(self) -> int:
        return self._sample_rate

    def set_sample_rate(self, rate: int) -> None:
        with self._lock:
            self._sample_rate = int(rate)
            self._target_samples = int(DECODER_TARGET_BUF_SEC * self._sample_rate)
            self._chunk_samples = max(256, int(self._sample_rate * DECODER_CHUNK_MS / 1000.0))
            if self._file_path:
                self._pending_load = True
                self._cmd_ver += 1
                self._queue.clear()
                self._queue_samples = 0
                self._eof = False
                self._chunk_ready.clear()
                self._wake.set()

    def open_media(self, file_path: str, start_media_ms: int = 0, media_end_ms: int = 0) -> None:
        with self._lock:
            self._file_path = file_path or ""
            self._media_end_ms = max(0, int(media_end_ms or 0))
            self._has_audio = bool(self._file_path)
            self._pending_load = True
            self._pending_seek_ms = max(0, int(start_media_ms or 0))
            self._cmd_ver += 1
            self._queue.clear()
            self._queue_samples = 0
            self._eof = False
            self._chunk_ready.clear()
            self._wake.set()

    def seek(self, media_ms: int) -> None:
        with self._lock:
            if not self._file_path:
                return
            self._pending_seek_ms = max(0, int(media_ms))
            self._cmd_ver += 1
            self._queue.clear()
            self._queue_samples = 0
            self._eof = False
            self._chunk_ready.clear()
            self._wake.set()

    def unload(self) -> None:
        with self._lock:
            self._file_path = ""
            self._has_audio = False
            self._pending_load = True
            self._pending_seek_ms = None
            self._cmd_ver += 1
            self._queue.clear()
            self._queue_samples = 0
            self._eof = True
            self._chunk_ready.set()
            self._wake.set()

    def wait_ready(self, timeout_sec: float = 0.08) -> bool:
        """Chờ tối đa vài chục ms cho lát PCM đầu tiên sau seek (thường chỉ mất 0.3–4ms)."""
        if self._chunk_ready.is_set():
            return True
        return self._chunk_ready.wait(timeout=max(0.0, float(timeout_sec)))

    def pull_samples(self, count: int) -> tuple[np.ndarray, bool]:
        """Lấy tối đa `count` mẫu int16 từ hàng đợi. Trả về (mảng_mẫu, đã_hết_EOF)."""
        if count <= 0:
            return np.empty(0, dtype=np.int16), False
        parts: list[np.ndarray] = []
        remaining = int(count)
        with self._lock:
            while remaining > 0 and self._queue:
                head = self._queue[0]
                if len(head) <= remaining:
                    parts.append(self._queue.popleft())
                    remaining -= len(head)
                    self._queue_samples -= len(head)
                else:
                    parts.append(head[:remaining])
                    self._queue[0] = head[remaining:]
                    self._queue_samples -= remaining
                    remaining = 0
            eof = bool(self._eof and not self._queue)
            if self._queue_samples < int(self._target_samples * 0.65) and not self._eof:
                self._wake.set()
        if not parts:
            return np.empty(0, dtype=np.int16), eof
        if len(parts) == 1:
            return parts[0], eof
        return np.concatenate(parts), eof

    def shutdown(self) -> None:
        with self._lock:
            self._stop_flag = True
            self._cmd_ver += 1
            self._wake.set()
        if self._thread.is_alive():
            self._thread.join(timeout=0.5)

    # ---------------- Luồng nền ----------------
    def _push_samples(self, ver: int, arr: np.ndarray) -> bool:
        if len(arr) == 0:
            return True
        pos = 0
        n = len(arr)
        while pos < n:
            end = min(n, pos + self._chunk_samples)
            piece = np.ascontiguousarray(arr[pos:end], dtype=np.int16)
            with self._lock:
                if self._stop_flag or self._cmd_ver != ver:
                    return False
                self._queue.append(piece)
                self._queue_samples += len(piece)
                self._chunk_ready.set()
            pos = end
        return True

    def _wait_for_space(self, ver: int) -> bool:
        while True:
            with self._lock:
                if self._stop_flag or self._cmd_ver != ver:
                    return False
                if self._queue_samples < self._target_samples:
                    return True
                self._wake.clear()
            self._wake.wait(timeout=0.04)

    def _run(self) -> None:
        container = None
        audio_stream = None
        wav_file = None
        wav_meta: tuple[int, int, int] | None = None  # (rate, channels, total_frames)
        cur_path = ""

        def _close_handles():
            nonlocal container, audio_stream, wav_file, wav_meta
            if container is not None:
                try:
                    container.close()
                except Exception:
                    pass
                container = None
                audio_stream = None
            if wav_file is not None:
                try:
                    wav_file.close()
                except Exception:
                    pass
                wav_file = None
                wav_meta = None

        try:
            while True:
                with self._lock:
                    if self._stop_flag:
                        break
                    need_load = self._pending_load
                    seek_ms = self._pending_seek_ms
                    path = self._file_path
                    end_ms = self._media_end_ms
                    ver = self._cmd_ver
                    out_rate = self._sample_rate
                    if need_load:
                        self._pending_load = False
                    if seek_ms is not None:
                        self._pending_seek_ms = None
                    self._wake.clear()

                if need_load:
                    _close_handles()
                    cur_path = path
                    if cur_path and os.path.isfile(cur_path):
                        if cur_path.lower().endswith(".wav"):
                            try:
                                wf = wave.open(cur_path, "rb")
                                if wf.getsampwidth() == 2 and wf.getframerate() > 0 and wf.getnchannels() >= 1:
                                    wav_file = wf
                                    wav_meta = (wf.getframerate(), wf.getnchannels(), wf.getnframes())
                                else:
                                    wf.close()
                            except Exception:
                                wav_file = None
                                wav_meta = None
                        if wav_file is None:
                            try:
                                import av
                                ct = av.open(cur_path)
                                st = next((s for s in ct.streams if s.type == "audio"), None)
                                if st is not None:
                                    for s in ct.streams:
                                        if s is not st:
                                            try:
                                                s.discard = "all"
                                            except Exception:
                                                pass
                                    st.thread_type = "AUTO"
                                    container = ct
                                    audio_stream = st
                                else:
                                    ct.close()
                            except Exception as ex:
                                logger.debug(f"[StreamingAudio] Không mở được '{cur_path}': {ex}")
                    if container is None and wav_file is None:
                        with self._lock:
                            if self._cmd_ver == ver:
                                self._has_audio = False
                                self._eof = True
                                self._chunk_ready.set()
                        self._wake.wait(timeout=0.1)
                        continue
                    if seek_ms is None:
                        seek_ms = 0

                if seek_ms is not None and (container is not None or wav_file is not None):
                    if wav_file is not None and wav_meta is not None:
                        self._decode_wav_loop(wav_file, wav_meta, seek_ms, end_ms, out_rate, ver)
                    elif container is not None and audio_stream is not None:
                        self._decode_av_loop(container, audio_stream, seek_ms, end_ms, out_rate, ver)
                    continue

                self._wake.wait(timeout=0.05)
        finally:
            _close_handles()

    def _decode_wav_loop(
        self,
        wf: wave.Wave_read,
        meta: tuple[int, int, int],
        start_ms: int,
        end_ms: int,
        out_rate: int,
        ver: int,
    ) -> None:
        in_rate, n_ch, total_frames = meta
        start_frame = max(0, min(total_frames, int(round(start_ms * in_rate / 1000.0))))
        end_frame = total_frames if end_ms <= 0 else min(total_frames, int(round(end_ms * in_rate / 1000.0)))
        try:
            wf.setpos(start_frame)
        except Exception:
            with self._lock:
                if self._cmd_ver == ver:
                    self._eof = True
                    self._chunk_ready.set()
            return

        cur_frame = start_frame
        block_frames = max(512, int(in_rate * 0.04))  # 40ms mỗi bước đọc
        while cur_frame < end_frame:
            if not self._wait_for_space(ver):
                return
            to_read = min(block_frames, end_frame - cur_frame)
            raw = wf.readframes(to_read)
            if not raw:
                break
            arr = np.frombuffer(raw, dtype=np.int16)
            if n_ch > 1:
                arr = arr.reshape(-1, n_ch).mean(axis=1).astype(np.int16)
            cur_frame += len(arr)
            if in_rate != out_rate and len(arr) > 1:
                new_len = max(1, int(round(len(arr) * (out_rate / float(in_rate)))))
                idx = np.linspace(0, len(arr) - 1, new_len, dtype=np.float32)
                arr = np.interp(idx, np.arange(len(arr), dtype=np.float32), arr).astype(np.int16)
            if not self._push_samples(ver, arr):
                return

        with self._lock:
            if self._cmd_ver == ver:
                self._eof = True
                self._chunk_ready.set()

    def _decode_av_loop(
        self,
        container,
        stream,
        start_ms: int,
        end_ms: int,
        out_rate: int,
        ver: int,
    ) -> None:
        import av

        target_sec = max(0.0, start_ms / 1000.0)
        end_sec = (end_ms / 1000.0) if end_ms > 0 else None
        try:
            seek_ts = int(target_sec * 1_000_000)
            container.seek(seek_ts, backward=True)
        except Exception:
            try:
                container.seek(0)
            except Exception:
                pass

        resampler = av.AudioResampler(format="s16", layout="mono", rate=out_rate)
        in_rate = int(stream.rate or out_rate)
        emitted_sec = target_sec
        passed_start = target_sec <= 0.01

        try:
            for frame in container.decode(stream):
                if not self._wait_for_space(ver):
                    return
                f_dur = frame.samples / float(frame.sample_rate or in_rate)
                if frame.pts is not None and frame.time_base:
                    f_start = float(frame.pts * frame.time_base)
                else:
                    f_start = emitted_sec

                if not passed_start:
                    if f_start + f_dur <= target_sec:
                        continue
                    passed_start = True

                for rf in resampler.resample(frame):
                    samples = rf.to_ndarray().ravel().astype(np.int16, copy=False)
                    if len(samples) == 0:
                        continue
                    # Cắt bỏ đúng phần mẫu dư trước target_sec trên frame đầu tiên sau seek
                    if f_start < target_sec:
                        skip = int(round((target_sec - f_start) * out_rate))
                        if 0 < skip < len(samples):
                            samples = samples[skip:]
                        elif skip >= len(samples):
                            f_start += len(samples) / float(out_rate)
                            continue
                        f_start = target_sec
                    if end_sec is not None:
                        rem_sec = end_sec - max(f_start, emitted_sec)
                        if rem_sec <= 0.0:
                            with self._lock:
                                if self._cmd_ver == ver:
                                    self._eof = True
                                    self._chunk_ready.set()
                            return
                        max_n = int(round(rem_sec * out_rate))
                        if len(samples) > max_n:
                            samples = samples[:max_n]
                            if not self._push_samples(ver, samples):
                                return
                            with self._lock:
                                if self._cmd_ver == ver:
                                    self._eof = True
                                    self._chunk_ready.set()
                            return
                    if not self._push_samples(ver, samples):
                        return
                    emitted_sec = max(f_start, emitted_sec) + len(samples) / float(out_rate)

            # Flush resampler
            for rf in resampler.resample(None):
                samples = rf.to_ndarray().ravel().astype(np.int16, copy=False)
                if len(samples) > 0:
                    if not self._push_samples(ver, samples):
                        return
        except Exception as ex:
            logger.debug(f"[StreamingAudio] Kết thúc vòng giải mã: {ex}")

        with self._lock:
            if self._cmd_ver == ver:
                self._eof = True
                self._chunk_ready.set()


class StreamingWasapiPlayer(QObject):
    """
    Trình phát âm thanh WASAPI mở sẵn duy nhất + ring-buffer PyAV.
    Độ trễ Play/Pause/Seek thực tế: ~15-30ms trên cả clip 5 giây lẫn video 4 giờ.
    """

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._sample_rate: int = STREAM_PREFERRED_RATE
        self._dev = None
        self._sink: QAudioSink | None = None
        self._io = None
        self._sink_buf_bytes: int = 0
        self._decoder = _BackgroundAudioDecoder(self._sample_rate)

        self._volume: float = 1.0
        self._muted: bool = False
        self._playback_rate: float = 1.0

        self._loaded: bool = False
        self._file_path: str = ""
        self._duration_ms: int = 0
        self._clip_start_ms: int = 0
        self._clip_in_ms: int = 0
        self._clip_end_ms: int = 0

        self._is_playing: bool = False
        self._reached_end: bool = False
        self._need_fade_in: bool = False
        self._need_fade_out: bool = False
        self._last_tail_sample: int = 0

        self._anchor_tl_ms: float = 0.0
        self._written_tl_ms: float = 0.0
        self._smooth_tl_ms: float = 0.0
        self._smooth_perf: float = 0.0
        self._idle_since_perf: float = 0.0

        self._pump_timer = QTimer(self)
        self._pump_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._pump_timer.setInterval(PUMP_INTERVAL_MS)
        self._pump_timer.timeout.connect(self._pump_tick)

    @property
    def is_ready(self) -> bool:
        return bool(self._loaded and self._sink is not None and self._io is not None)

    @property
    def is_playing(self) -> bool:
        return self._is_playing

    @property
    def reached_end(self) -> bool:
        return self._reached_end

    @property
    def duration_ms(self) -> int:
        return self._duration_ms

    # ---------------- Quản lý thiết bị WASAPI mở sẵn ----------------
    def _build_format(self, rate: int) -> QAudioFormat:
        fmt = QAudioFormat()
        fmt.setSampleRate(rate)
        fmt.setChannelCount(1)
        fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        return fmt

    def warm_up(self, audio_dev=None) -> bool:
        """Mở sẵn WASAPI một lần duy nhất (chạy nền sau khởi động để lần bấm Play đầu tiên cũng 0ms trễ)."""
        if getattr(self, "_shut_down", False):
            return False
        if self._sink is not None and self._io is not None and audio_dev is None:
            return True
        return self._open_sink(audio_dev)

    def _open_sink(self, audio_dev=None) -> bool:
        self._close_sink()
        dev = audio_dev if (audio_dev is not None and not audio_dev.isNull()) else QMediaDevices.defaultAudioOutput()
        if dev.isNull():
            return False
        chosen_rate = None
        for cand in (STREAM_PREFERRED_RATE, STREAM_FALLBACK_RATE):
            if dev.isFormatSupported(self._build_format(cand)):
                chosen_rate = cand
                break
        if chosen_rate is None:
            return False

        self._dev = dev
        if chosen_rate != self._sample_rate:
            self._sample_rate = chosen_rate
            self._decoder.set_sample_rate(chosen_rate)

        fmt = self._build_format(self._sample_rate)
        sink = QAudioSink(dev, fmt)
        buf_bytes = max(3840, int(self._sample_rate * 2 * SINK_BUFFER_MS / 1000.0)) & ~1
        sink.setBufferSize(buf_bytes)
        sink.setVolume(0.0 if self._muted else self._volume)
        io = sink.start()
        if io is None:
            sink.stop()
            sink.deleteLater()
            return False

        self._sink = sink
        self._io = io
        self._sink_buf_bytes = max(buf_bytes, int(sink.bufferSize() or buf_bytes))
        # Mồi 22ms im lặng rồi suspend nếu chưa có media nào đang nạp
        idle_b = (int(self._sample_rate * 2 * IDLE_SILENCE_MS / 1000.0)) & ~1
        if idle_b > 0:
            self._io.write(bytes(idle_b))
        self._idle_since_perf = time.perf_counter()
        if not self._loaded:
            self._sink.suspend()
        else:
            self._pump_timer.start()
        return True

    def _close_sink(self) -> None:
        self._pump_timer.stop()
        if self._sink is not None:
            try:
                self._sink.stop()
                self._sink.deleteLater()
            except Exception:
                pass
            self._sink = None
            self._io = None
            self._sink_buf_bytes = 0

    def rebuild_for_device(self, audio_dev) -> None:
        was_playing = self._is_playing
        pos = self.position_ms()
        if not self._open_sink(audio_dev):
            return
        if self._loaded:
            self.seek(pos)
            if was_playing:
                self.play(pos)

    # ---------------- Nạp media & điều khiển ----------------
    def load_media(
        self,
        file_path: str,
        duration_ms: int,
        *,
        start_ms: int = 0,
        in_ms: int = 0,
        end_ms: int = 0,
    ) -> bool:
        if not file_path or not os.path.isfile(file_path):
            return False
        if not self.warm_up():
            return False

        self._is_playing = False
        self._reached_end = False
        self._file_path = file_path
        self._clip_start_ms = max(0, int(start_ms or 0))
        self._clip_in_ms = max(0, int(in_ms or 0))
        self._duration_ms = max(1, int(duration_ms or 1))
        self._clip_end_ms = max(self._clip_start_ms + 1, int(end_ms or self._duration_ms))
        self._duration_ms = max(self._duration_ms, self._clip_end_ms)

        clip_span_ms = max(0, self._clip_end_ms - self._clip_start_ms)
        media_end_ms = (self._clip_in_ms + clip_span_ms) if clip_span_ms > 0 else 0

        self._anchor_tl_ms = 0.0
        self._written_tl_ms = 0.0
        self._smooth_tl_ms = 0.0
        self._smooth_perf = time.perf_counter()
        self._idle_since_perf = self._smooth_perf
        self._loaded = True
        self._playback_rate = 1.0

        self._decoder.open_media(file_path, start_media_ms=self._clip_in_ms, media_end_ms=media_end_ms)
        if _state_val(self._sink) == _ST_SUSPENDED:
            self._sink.resume()
        if not self._pump_timer.isActive():
            self._pump_timer.start()
        return True

    def _tl_to_media_ms(self, tl_ms: float) -> int:
        return max(0, int(round(self._clip_in_ms + max(0.0, float(tl_ms) - self._clip_start_ms))))

    def play(self, start_ms: int | None = None) -> None:
        if not self.is_ready:
            return
        target = self._anchor_tl_ms if start_ms is None else float(max(0, min(int(start_ms), self._duration_ms)))
        if target >= self._duration_ms - 5:
            target = 0.0
        need_seek = (start_ms is not None and abs(target - self._anchor_tl_ms) > 8.0) or self._reached_end
        if need_seek:
            self._decoder.seek(self._tl_to_media_ms(target))
        self._anchor_tl_ms = target
        self._written_tl_ms = target
        self._smooth_tl_ms = target
        self._smooth_perf = time.perf_counter()
        self._reached_end = False
        self._need_fade_in = True
        self._need_fade_out = False
        self._is_playing = True

        # Đánh thức WASAPI ngay lập tức (0.5ms nếu đang suspend) và bơm ngay lát đầu tiên!
        if self._sink is not None:
            st = _state_val(self._sink)
            if st == _ST_SUSPENDED:
                self._sink.resume()
            elif st == _ST_STOPPED:
                self._open_sink(self._dev)
        if target >= self._clip_start_ms:
            self._decoder.wait_ready(timeout_sec=0.06)
        if not self._pump_timer.isActive():
            self._pump_timer.start()
        self._pump_tick()

    def pause(self) -> None:
        if not self._loaded:
            return
        pos = self.position_ms_f()
        was_playing = self._is_playing
        self._is_playing = False
        self._anchor_tl_ms = pos
        self._written_tl_ms = pos
        self._smooth_tl_ms = pos
        self._smooth_perf = time.perf_counter()
        self._idle_since_perf = self._smooth_perf
        if was_playing:
            self._need_fade_out = True
            # Đặt sẵn bộ giải mã ngay tại vị trí vừa dừng để lần bấm Play tiếp theo ra tiếng tức thì!
            self._decoder.seek(self._tl_to_media_ms(pos))

    def seek(self, ms: int) -> None:
        if not self._loaded:
            return
        target = float(max(0, min(int(ms), self._duration_ms)))
        self._anchor_tl_ms = target
        self._written_tl_ms = target
        self._smooth_tl_ms = target
        self._smooth_perf = time.perf_counter()
        self._reached_end = False
        self._decoder.seek(self._tl_to_media_ms(target))
        if self._is_playing:
            self._need_fade_in = True
            if target >= self._clip_start_ms:
                self._decoder.wait_ready(timeout_sec=0.05)
            self._pump_tick()
        else:
            self._idle_since_perf = self._smooth_perf
            if _state_val(self._sink) == _ST_SUSPENDED:
                self._sink.resume()
            if not self._pump_timer.isActive():
                self._pump_timer.start()

    def set_volume(self, volume: float) -> None:
        self._volume = max(0.0, min(1.0, float(volume)))
        if self._sink is not None and not self._muted:
            self._sink.setVolume(self._volume)

    def set_muted(self, muted: bool) -> None:
        self._muted = bool(muted)
        if self._sink is not None:
            self._sink.setVolume(0.0 if self._muted else self._volume)

    def set_playback_rate(self, rate: float) -> None:
        rate = max(0.25, min(4.0, float(rate or 1.0)))
        if abs(rate - self._playback_rate) < 1e-3:
            return
        if self._is_playing:
            pos = self.position_ms_f()
            self._anchor_tl_ms = pos
            self._smooth_tl_ms = pos
            self._smooth_perf = time.perf_counter()
        self._playback_rate = rate

    # ---------------- Đồng hồ mẫu chính xác ----------------
    def _buffered_bytes(self) -> int:
        if self._sink is None:
            return 0
        free_b = int(self._sink.bytesFree())
        return max(0, self._sink_buf_bytes - free_b)

    def position_ms_f(self) -> float:
        if not self._loaded:
            return 0.0
        if not self._is_playing:
            return float(self._anchor_tl_ms)
        now = time.perf_counter()
        buf_ms = (self._buffered_bytes() / (2.0 * self._sample_rate)) * 1000.0 * self._playback_rate
        hw_tl_ms = max(self._anchor_tl_ms, self._written_tl_ms - buf_ms)
        dt_ms = min(250.0, max(0.0, (now - self._smooth_perf) * 1000.0)) * self._playback_rate
        self._smooth_perf = now
        pred = self._smooth_tl_ms + dt_ms
        err = hw_tl_ms - pred
        if abs(err) > 120.0:
            smooth = hw_tl_ms
        else:
            smooth = max(self._smooth_tl_ms, pred + err * 0.25)
        smooth = max(0.0, min(float(self._duration_ms), smooth))
        self._smooth_tl_ms = smooth
        return smooth

    def position_ms(self) -> int:
        return int(round(self.position_ms_f()))

    # ---------------- Bơm âm thanh 10ms ----------------
    def _pump_tick(self) -> None:
        if self._sink is None or self._io is None:
            return
        st = _state_val(self._sink)
        if st == _ST_STOPPED:
            if not self._open_sink(self._dev):
                return
            st = _state_val(self._sink)

        if not self._is_playing:
            # Nếu dừng quá IDLE_SUSPEND_SEC và bộ đệm đã sạch hoàn toàn -> suspend để CPU = 0%
            if not self._need_fade_out and (time.perf_counter() - self._idle_since_perf) > IDLE_SUSPEND_SEC:
                if st == _ST_ACTIVE:
                    self._sink.suspend()
                self._pump_timer.stop()
                return
            if st == _ST_SUSPENDED:
                return
            cur_b = self._buffered_bytes()
            target_b = (int(self._sample_rate * 2 * IDLE_SILENCE_MS / 1000.0)) & ~1
            if self._need_fade_out:
                n_fade = max(1, int(self._sample_rate * FADE_MS / 1000.0))
                ramp = np.linspace(float(self._last_tail_sample), 0.0, n_fade, dtype=np.float32).astype(np.int16)
                self._io.write(ramp.tobytes())
                self._need_fade_out = False
                self._last_tail_sample = 0
                return
            need = max(0, target_b - cur_b) & ~1
            if need > 0:
                self._io.write(bytes(need))
            return

        if st == _ST_SUSPENDED:
            self._sink.resume()

        cur_b = self._buffered_bytes()
        target_b = (int(self._sample_rate * 2 * PLAY_TARGET_FILL_MS / 1000.0)) & ~1
        free_b = int(self._sink.bytesFree()) & ~1
        need_b = min(free_b, max(0, target_b - cur_b)) & ~1
        if need_b <= 0:
            return

        out_samples = need_b // 2
        rate = self._playback_rate
        chunks: list[np.ndarray] = []
        rem_out = out_samples

        while rem_out > 0:
            if self._written_tl_ms >= self._duration_ms:
                # Hết độ dài timeline -> ngừng bơm thêm để phần đuôi còn trong WASAPI tự phát hết rồi báo EOF
                if self._buffered_bytes() <= int(self._sample_rate * 2 * 0.015) or st == _ST_IDLE:
                    self._reached_end = True
                    self._is_playing = False
                    self._anchor_tl_ms = float(self._duration_ms)
                    self._smooth_tl_ms = float(self._duration_ms)
                    self._idle_since_perf = time.perf_counter()
                rem_out = 0
                break

            # Khoảng trống trước start_ms của clip (im lặng)
            if self._written_tl_ms < self._clip_start_ms:
                gap_tl_ms = self._clip_start_ms - self._written_tl_ms
                gap_out_n = min(rem_out, max(1, int(round((gap_tl_ms / 1000.0) * self._sample_rate / rate))))
                chunks.append(np.zeros(gap_out_n, dtype=np.int16))
                self._written_tl_ms = min(
                    float(self._clip_start_ms),
                    self._written_tl_ms + (gap_out_n / float(self._sample_rate)) * 1000.0 * rate,
                )
                rem_out -= gap_out_n
                continue

            # Phần nằm trong clip thật
            clip_rem_tl_ms = max(0.0, float(self._clip_end_ms) - self._written_tl_ms)
            if clip_rem_tl_ms <= 0.5:
                self._written_tl_ms = float(self._duration_ms)
                continue

            max_out_in_clip = min(rem_out, max(1, int(round((clip_rem_tl_ms / 1000.0) * self._sample_rate / rate))))
            src_needed = max(1, int(round(max_out_in_clip * rate)))
            src_arr, eof = self._decoder.pull_samples(src_needed)
            if len(src_arr) == 0:
                if eof:
                    self._written_tl_ms = float(self._duration_ms)
                else:
                    # Bộ giải mã đang đọc sát sau seek: chèn lát im lặng ngắn để WASAPI không bị underrun
                    chunks.append(np.zeros(rem_out, dtype=np.int16))
                    rem_out = 0
                break

            if abs(rate - 1.0) < 1e-3:
                out_arr = src_arr
            else:
                out_len = max(1, int(round(len(src_arr) / rate)))
                idx = np.linspace(0, len(src_arr) - 1, out_len, dtype=np.float32)
                out_arr = np.interp(idx, np.arange(len(src_arr), dtype=np.float32), src_arr).astype(np.int16)

            if len(out_arr) > rem_out:
                out_arr = out_arr[:rem_out]
            chunks.append(out_arr)
            self._written_tl_ms = min(
                float(self._duration_ms),
                self._written_tl_ms + (len(src_arr) / float(self._sample_rate)) * 1000.0,
            )
            rem_out -= len(out_arr)

        if not chunks:
            return
        buf_arr = chunks[0] if len(chunks) == 1 else np.concatenate(chunks)
        if self._need_fade_in and len(buf_arr) > 0:
            buf_arr = _apply_fade(buf_arr, fade_in=True, sample_rate=self._sample_rate)
            self._need_fade_in = False
        if len(buf_arr) > 0:
            self._last_tail_sample = int(buf_arr[-1])
            self._io.write(buf_arr.tobytes())

    def close(self) -> None:
        """Gỡ media hiện tại nhưng GIỮ NGUYÊN QAudioSink WASAPI ở trạng thái suspend để lần nạp sau mở tức thì."""
        self._is_playing = False
        self._loaded = False
        self._reached_end = False
        self._file_path = ""
        self._duration_ms = 0
        self._clip_start_ms = 0
        self._clip_in_ms = 0
        self._clip_end_ms = 0
        self._anchor_tl_ms = 0.0
        self._written_tl_ms = 0.0
        self._smooth_tl_ms = 0.0
        self._need_fade_in = False
        self._need_fade_out = False
        self._last_tail_sample = 0
        self._decoder.unload()
        self._pump_timer.stop()
        if _state_val(self._sink) == _ST_ACTIVE:
            self._sink.suspend()

    def shutdown(self) -> None:
        """Đóng hẳn luồng nền & WASAPI khi thoát ứng dụng."""
        self._shut_down = True
        self.close()
        self._close_sink()
        self._decoder.shutdown()
