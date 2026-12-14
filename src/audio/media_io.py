# -*- coding: utf-8 -*-
"""
Xử lý media thuần (không phụ thuộc Qt): giải mã PCM, thời lượng, waveform, mixdown timeline,
ghép file, dò khoảng lặng và xuất media đã cắt. Dùng được từ worker thread, Local API và tool CLI.

Mọi PCM nội bộ là int16 mono 16kHz: đúng định dạng Whisper/Silero cần, nhẹ hơn float32 một nửa.
"""
import os
import time
import wave
import atexit
import hashlib
import tempfile
import threading
from collections import OrderedDict
from typing import Any, Callable, Hashable

import numpy as np

from src.core.logger import logger
from src.core.utils import clean_unicode_path

try:
    import av  # pyright: ignore[reportMissingImports]
    # Chặn FFmpeg dump thông tin container ra console (gây nghẽn I/O terminal)
    try:
        av.logging.set_level(av.logging.ERROR)
    except Exception:
        pass
except Exception:
    av = None

SAMPLE_RATE = 16000
PCM_SCALE = 32768.0
WAV_WRITE_CHUNK_SAMPLES = 1 << 20
TIMELINE_TAIL_PAD_SAMPLES = SAMPLE_RATE // 10
VIDEO_EXTENSIONS = {
    ".mp4", ".mkv", ".mov", ".avi", ".webm", ".flv", ".m4v", ".wmv",
    ".ts", ".mts", ".m2ts", ".mpg", ".mpeg", ".3gp", ".ogv", ".vob",
}


# ======================================================================
# Bộ đệm LRU an toàn đa luồng
# ======================================================================
class _BoundedLruCache:
    """
    LRU giới hạn theo số phần tử và/hoặc tổng byte. Có khóa vì UI thread, QThreadPool,
    worker transcribe và thread HTTP của Local API cùng đọc/ghi.
    """

    def __init__(self, max_entries: int | None = None, max_bytes: int | None = None,
                 size_of: Callable[[Any], int] = lambda _: 0):
        self._data: OrderedDict[Hashable, Any] = OrderedDict()
        self._max_entries = max_entries
        self._max_bytes = max_bytes
        self._size_of = size_of
        self._bytes = 0
        self._lock = threading.Lock()

    def get(self, key: Hashable) -> Any:
        with self._lock:
            if key not in self._data:
                return None
            self._data.move_to_end(key)
            return self._data[key]

    def put(self, key: Hashable, value: Any) -> None:
        size = self._size_of(value)
        if self._max_bytes is not None and size > self._max_bytes:
            return  # Một phần tử to hơn cả ngân sách: không cache, tránh xả sạch các phần tử khác
        with self._lock:
            if key in self._data:
                self._bytes -= self._size_of(self._data.pop(key))
            while self._data and (
                (self._max_entries is not None and len(self._data) >= self._max_entries)
                or (self._max_bytes is not None and self._bytes + size > self._max_bytes)
            ):
                _, evicted = self._data.popitem(last=False)
                self._bytes -= self._size_of(evicted)
            self._data[key] = value
            self._bytes += size


_PCM_CACHE = _BoundedLruCache(max_bytes=256 * 1024 * 1024, size_of=lambda arr: arr.nbytes)
_DURATION_CACHE = _BoundedLruCache(max_entries=1024)
_PROBE_CACHE = _BoundedLruCache(max_entries=1024)
_WAVEFORM_CACHE = _BoundedLruCache(
    max_entries=500,
    max_bytes=32 * 1024 * 1024,
    size_of=lambda arr: int(getattr(arr, "nbytes", len(arr) * 16)),
)
# Bản kéo giãn tốc độ theo (file, đoạn, tốc độ): kéo/thả clip dựng lại mixdown liên tục, không WSOLA lại mỗi lần
_STRETCH_CACHE = _BoundedLruCache(max_bytes=128 * 1024 * 1024, size_of=lambda arr: arr.nbytes)
# Đường bao năng lượng RMS (dùng chung cho Transcribe, Smart Rechunk, Text Rechunk, Acoustic Inspector)
_ENVELOPE_CACHE = _BoundedLruCache(
    max_entries=16,
    max_bytes=48 * 1024 * 1024,
    size_of=lambda env: (
        (int(env.rms.nbytes) if getattr(env, "rms", None) is not None else 0)
        + (int(env.voice_rms.nbytes) if getattr(env, "voice_rms", None) is not None else 0)
        + (int(env.high_rms.nbytes) if getattr(env, "high_rms", None) is not None else 0)
    ),
)
# Đường xác suất giọng nói FireRedVAD toàn file (10ms/frame ~ 1.4MB/giờ) dùng chung giữa các lần Rechunk
_VAD_PROBS_CACHE = _BoundedLruCache(
    max_entries=16,
    max_bytes=32 * 1024 * 1024,
    size_of=lambda arr: int(arr.nbytes) if arr is not None else 0,
)
_PEAK_CACHE_DIR = os.path.join(
    os.environ.get("LOCALAPPDATA") or tempfile.gettempdir(),
    "ScriptExtractorStudio",
    "peak_cache",
)


# ======================================================================
# File tạm
# ======================================================================
_TRACKED_TEMP_FILES: set[str] = set()


def _make_temp_wav_path(prefix: str) -> str:
    path = os.path.join(tempfile.gettempdir(), f"{prefix}_{time.time_ns()}.wav")
    _TRACKED_TEMP_FILES.add(path)
    return path


def safe_remove(path: str) -> None:
    try:
        if path:
            _TRACKED_TEMP_FILES.discard(path)
            if os.path.exists(path):
                os.remove(path)
    except OSError:
        pass


def seed_media_cache(file_path: Any, duration_ms: int | None = None) -> None:
    """Mồi trước cache probe & thời lượng từ metadata dự án (.sesproj) để mở dự án không phải mở PyAV trên luồng UI."""
    resolved = resolve_media_path(file_path)
    if resolved is None:
        return
    key = _cache_key(resolved)
    if key is None or key[2] <= 0:
        return
    _PROBE_CACHE.put(key, (True, ""))
    if duration_ms is not None and int(duration_ms) > 0:
        _DURATION_CACHE.put(key, int(duration_ms))


def prune_caches(keep_paths: set[str] | None = None) -> None:
    """Giải phóng RAM cache của các tệp ngoài dự án đang mở để tối ưu không gian bộ nhớ."""
    if keep_paths is None:
        for cache in (_PCM_CACHE, _STRETCH_CACHE, _ENVELOPE_CACHE, _VAD_PROBS_CACHE):
            with cache._lock:
                cache._data.clear()
                cache._bytes = 0
        return

    norm_keep = {
        os.path.normcase(os.path.abspath(p))
        for p in keep_paths
        if p
    }
    for cache in (_PCM_CACHE, _VAD_PROBS_CACHE):
        with cache._lock:
            stale_keys = [k for k in cache._data if isinstance(k, tuple) and k and k[0] not in norm_keep]
            for k in stale_keys:
                evicted = cache._data.pop(k, None)
                if evicted is not None:
                    cache._bytes = max(0, cache._bytes - cache._size_of(evicted))
    for cache in (_STRETCH_CACHE, _ENVELOPE_CACHE):
        with cache._lock:
            stale_s = [
                k for k in cache._data
                if isinstance(k, tuple) and k and isinstance(k[0], tuple) and k[0] and k[0][0] not in norm_keep
            ]
            for k in stale_s:
                evicted = cache._data.pop(k, None)
                if evicted is not None:
                    cache._bytes = max(0, cache._bytes - cache._size_of(evicted))


_TEMP_CLEANUP_ENABLED = True


def set_temp_cleanup_enabled(enabled: bool) -> None:
    """System Settings "Tự động dọn file tạm": tắt thì giữ lại WAV mixdown/segment trong %TEMP% để debug."""
    global _TEMP_CLEANUP_ENABLED
    _TEMP_CLEANUP_ENABLED = bool(enabled)


@atexit.register
def _cleanup_tracked_temp_files() -> None:
    """Dọn file tạm còn sót khi thoát chương trình, chống rò rỉ ổ cứng."""
    if not _TEMP_CLEANUP_ENABLED:
        return
    for path in list(_TRACKED_TEMP_FILES):
        safe_remove(path)
    _TRACKED_TEMP_FILES.clear()


# ======================================================================
# Đường dẫn & khóa cache
# ======================================================================
def resolve_media_path(file_path: Any) -> str | None:
    """Trả về đường dẫn tồn tại trên đĩa (đã làm sạch ký tự vô hình), hoặc None."""
    if not file_path:
        return None
    raw = file_path["path"] if isinstance(file_path, dict) else str(file_path)
    resolved = raw if os.path.exists(raw) else clean_unicode_path(raw)
    return resolved if os.path.exists(resolved) else None


def _cache_key(file_path: str) -> tuple[str, int, int] | None:
    """Khóa gồm mtime + size để file bị ghi đè không trả về dữ liệu cũ."""
    try:
        stat = os.stat(file_path)
        return os.path.normcase(os.path.abspath(file_path)), int(stat.st_mtime), int(stat.st_size)
    except OSError:
        return None


# ======================================================================
# Giải mã PCM
# ======================================================================
def _read_wav_fast(file_path: str) -> np.ndarray | None:
    """
    Đọc thẳng WAV 16-bit 16kHz không qua FFmpeg. Tần số/bit depth khác trả None để PyAV xử lý:
    resampler của FFmpeg có lọc chống aliasing, nội suy tuyến tính bằng tay thì không.
    """
    try:
        with wave.open(file_path, "rb") as w:
            if w.getsampwidth() != 2 or w.getframerate() != SAMPLE_RATE:
                return None
            n_ch = w.getnchannels()
            raw = w.readframes(w.getnframes())
    except (wave.Error, EOFError, OSError) as err:
        logger.debug(f"[PCM Decoder] Không đọc nhanh được WAV '{file_path}': {err}")
        return None

    arr = np.frombuffer(raw, dtype=np.int16)
    if n_ch > 1:
        arr = arr.reshape(-1, n_ch).mean(axis=1).astype(np.int16)
    return arr


def _discard_non_audio_streams(container, keep_stream) -> None:
    """Bỏ qua gói video/data/subtitle khi chỉ giải mã audio để tránh đọc thừa hàng GB video trên file bitrate cao."""
    for s in container.streams:
        if s is not keep_stream:
            try:
                s.discard = "all"
            except Exception:
                pass


def _decode_with_pyav(file_path: str) -> np.ndarray | None:
    if av is None:
        logger.error("[PCM Decoder] Thư viện PyAV chưa sẵn sàng!")
        return None
    try:
        # Gom vào 1 bytearray phẳng thay vì hàng nghìn mảng NumPy nhỏ rồi concatenate
        buffer = bytearray()
        with av.open(file_path) as container:
            audio_stream = next((s for s in container.streams if s.type == "audio"), None)
            if audio_stream is None:
                logger.warning(f"[PCM Decoder] Tệp không có audio stream: '{os.path.basename(file_path)}'")
                return None
            _discard_non_audio_streams(container, audio_stream)
            audio_stream.thread_type = "AUTO"
            resampler = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
            for frame in container.decode(audio_stream):
                for rf in resampler.resample(frame):
                    buffer.extend(rf.to_ndarray().tobytes())
            for rf in resampler.resample(None) or []:
                buffer.extend(rf.to_ndarray().tobytes())
    except Exception as err:
        logger.error(f"[PCM Decoder] Lỗi giải mã tệp '{file_path}': {err}")
        return None

    if not buffer:
        logger.warning(f"[PCM Decoder] Giải mã ra 0 mẫu: '{os.path.basename(file_path)}'")
        return None
    return np.frombuffer(buffer, dtype=np.int16)


def decode_pcm16(file_path: Any) -> np.ndarray | None:
    """PCM int16 mono 16kHz của file, có cache. Mảng trả về là dùng chung: KHÔNG được sửa tại chỗ."""
    resolved = resolve_media_path(file_path)
    if resolved is None:
        logger.warning(f"[PCM Decoder] Tệp không tồn tại: '{file_path}'")
        return None

    key = _cache_key(resolved)
    cached = _PCM_CACHE.get(key) if key else None
    if cached is not None:
        return cached

    pcm = _read_wav_fast(resolved) if resolved.lower().endswith(".wav") else None
    if pcm is None:
        pcm = _decode_with_pyav(resolved)
    if pcm is None:
        return None

    pcm.flags.writeable = False  # Bảo vệ cache khỏi bị caller sửa nhầm
    if key:
        _PCM_CACHE.put(key, pcm)
    logger.info(f"[PCM Decoder] Đã giải mã '{os.path.basename(resolved)}' ({len(pcm) / SAMPLE_RATE:.2f}s)")
    return pcm


def get_audio_samples_float32(file_path: Any) -> np.ndarray | None:
    """Mảng float32 [-1, 1] 16kHz cho Whisper/VAD (bản sao mới, caller được sửa thoải mái)."""
    pcm = decode_pcm16(file_path)
    if pcm is None or len(pcm) == 0:
        return None
    return pcm.astype(np.float32) / PCM_SCALE


def get_envelope(file_path: Any, frame_size: int = 320, hop_size: int = 160):
    """
    Trả về AcousticEnvelope của file media (dùng chung LRU cache, tính trực tiếp từ PCM int16 không copy float32).
    Trả về bản sao nhẹ (.clone()) chia sẻ mảng rms chỉ đọc để caller gắn vad_probs không làm bẩn cache.
    """
    from src.audio.envelope import create_envelope

    resolved = resolve_media_path(file_path)
    if resolved is None:
        return None
    key = _cache_key(resolved)
    cache_key = (key, int(frame_size), int(hop_size)) if key else None
    if cache_key is not None:
        cached = _ENVELOPE_CACHE.get(cache_key)
        if cached is not None:
            return cached.clone()

    pcm = decode_pcm16(resolved)
    if pcm is None or len(pcm) == 0:
        return None
    env = create_envelope(pcm, frame_size=frame_size, hop_size=hop_size)
    if env is None:
        return None
    env.rms.flags.writeable = False
    if env.voice_rms is not None:
        env.voice_rms.flags.writeable = False
    if env.high_rms is not None:
        env.high_rms.flags.writeable = False
    if cache_key is not None:
        _ENVELOPE_CACHE.put(cache_key, env)
    return env.clone()


def get_cached_vad_probs(file_path: Any) -> np.ndarray | None:
    """Tra cứu đường xác suất FireRedVAD toàn file đã tính trước đó trong phiên."""
    resolved = resolve_media_path(file_path)
    if resolved is None:
        return None
    key = _cache_key(resolved)
    return _VAD_PROBS_CACHE.get(key) if key else None


def put_cached_vad_probs(file_path: Any, probs: np.ndarray | None) -> None:
    """Lưu đường xác suất FireRedVAD toàn file vào LRU cache dùng chung."""
    if probs is None or len(probs) == 0:
        return
    resolved = resolve_media_path(file_path)
    if resolved is None:
        return
    key = _cache_key(resolved)
    if key:
        arr = np.asarray(probs, dtype=np.float32).copy()
        arr.flags.writeable = False
        _VAD_PROBS_CACHE.put(key, arr)


def decode_pcm16_range(file_path: Any, start_sec: float, end_sec: float) -> np.ndarray | None:
    """
    Giải mã chỉ lát [start_sec, end_sec) thành PCM int16 mono 16kHz (dùng cho Smart Rechunk vùng In/Out/chọn
    trên file dài mà không phải giải mã toàn bộ file). Fallback sang decode_pcm16 + slice nếu seek lỗi.
    """
    resolved = resolve_media_path(file_path)
    if resolved is None:
        return None
    start_sec = max(0.0, float(start_sec))
    end_sec = max(start_sec, float(end_sec))
    s_idx = int(round(start_sec * SAMPLE_RATE))
    e_idx = int(round(end_sec * SAMPLE_RATE))
    if e_idx <= s_idx:
        return np.zeros(0, dtype=np.int16)

    key = _cache_key(resolved)
    cached = _PCM_CACHE.get(key) if key else None
    if cached is not None:
        return cached[s_idx:e_idx]

    if resolved.lower().endswith(".wav"):
        try:
            with wave.open(resolved, "rb") as w:
                if w.getsampwidth() == 2 and w.getframerate() == SAMPLE_RATE:
                    n_ch = w.getnchannels()
                    total = w.getnframes()
                    s_pos = min(total, s_idx)
                    count = max(0, min(total, e_idx) - s_pos)
                    if count == 0:
                        return np.zeros(0, dtype=np.int16)
                    w.setpos(s_pos)
                    raw = w.readframes(count)
                    arr = np.frombuffer(raw, dtype=np.int16)
                    if n_ch > 1:
                        arr = arr.reshape(-1, n_ch).mean(axis=1).astype(np.int16)
                    return arr
        except Exception:
            pass

    if av is not None:
        try:
            seek_sec = max(0.0, start_sec - 0.5)
            buf = bytearray()
            actual_start_sec: float | None = None
            with av.open(resolved) as container:
                audio_stream = next((s for s in container.streams if s.type == "audio"), None)
                if audio_stream is None:
                    return None
                _discard_non_audio_streams(container, audio_stream)
                tb = float(audio_stream.time_base) if audio_stream.time_base else (1.0 / SAMPLE_RATE)
                if seek_sec > 0.0:
                    try:
                        container.seek(int(seek_sec / tb), stream=audio_stream, any_frame=False, backward=True)
                    except Exception:
                        container.seek(int(seek_sec * av.time_base))
                resampler = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
                stop_sec = end_sec + 0.5
                max_buf_bytes = int((end_sec - seek_sec + 4.0) * SAMPLE_RATE) * 2
                for frame in container.decode(audio_stream):
                    t_sec = float(frame.pts) * tb if frame.pts is not None else None
                    if t_sec is not None and t_sec > stop_sec:
                        break
                    for rf in resampler.resample(frame):
                        if actual_start_sec is None:
                            if rf.pts is not None and rf.time_base:
                                actual_start_sec = float(rf.pts) * float(rf.time_base)
                            elif t_sec is not None:
                                actual_start_sec = t_sec
                            else:
                                actual_start_sec = 0.0
                        buf.extend(rf.to_ndarray().tobytes())
                    if len(buf) >= max_buf_bytes:
                        break
                for rf in resampler.resample(None) or []:
                    buf.extend(rf.to_ndarray().tobytes())
            if buf:
                arr = np.frombuffer(buf, dtype=np.int16)
                base_sec = actual_start_sec if actual_start_sec is not None else 0.0
                rel_s = max(0, int(round((start_sec - base_sec) * SAMPLE_RATE)))
                rel_e = max(rel_s, int(round((end_sec - base_sec) * SAMPLE_RATE)))
                return arr[rel_s:rel_e]
        except Exception as err:
            logger.debug(f"[PCM Range] Fallback decode_pcm16 '{os.path.basename(resolved)}': {err}")

    full = decode_pcm16(resolved)
    return full[s_idx:e_idx] if full is not None else None


# ======================================================================
# Kiểm tra & thời lượng
# ======================================================================
def probe_media_file(file_path: Any) -> tuple[bool, str]:
    """Kiểm tra file media mở được và có audio/video stream (có cache O(1) & nhánh nhanh WAV). Trả về (hợp lệ, thông báo lỗi)."""
    if not file_path:
        return False, "Đường dẫn tệp rỗng."
    resolved = resolve_media_path(file_path)
    if resolved is None:
        logger.warning(f"[PROBE SENSOR] Tệp không tồn tại trên đĩa: '{file_path}'")
        return False, f"Tệp không tồn tại: {file_path}"

    key = _cache_key(resolved)
    if key is None:
        return False, f"Không thể đọc thông tin tệp: {resolved}"
    file_size = key[2]
    if file_size == 0:
        logger.warning(f"[PROBE SENSOR] Tệp 0 byte: '{resolved}'")
        return False, "Tệp có kích thước 0 byte (tệp rỗng hoặc chưa bắt đầu tải)."

    cached = _PROBE_CACHE.get(key)
    if cached is not None:
        return cached

    # Nhánh siêu tốc cho WAV (đặc biệt là mixdown WAV): đọc header riff chuẩn trong ~0.05ms, không mở PyAV
    if resolved.lower().endswith(".wav"):
        try:
            with wave.open(resolved, "rb") as w:
                if w.getnchannels() >= 1 and w.getframerate() > 0:
                    res = (True, "")
                    _PROBE_CACHE.put(key, res)
                    dur_ms = int(w.getnframes() / float(w.getframerate()) * 1000)
                    if dur_ms > 0:
                        _DURATION_CACHE.put(key, dur_ms)
                    return res
        except Exception:
            pass

    if av is None:
        return True, ""
    try:
        with av.open(resolved) as container:
            stream_types = [s.type for s in container.streams]
            logger.info(f"[PROBE SENSOR] '{os.path.basename(resolved)}' ({file_size} bytes) -> Streams: {stream_types}")
            if not any(t in ("audio", "video") for t in stream_types):
                return False, "Tệp không chứa luồng âm thanh hoặc hình ảnh hợp lệ."
            if container.duration and container.duration > 0:
                _DURATION_CACHE.put(key, int(container.duration / 1000))
    except Exception as err:
        err_msg = str(err)
        logger.error(f"[PROBE SENSOR FAILED] PyAV mở container thất bại '{resolved}': [{type(err).__name__}] {err_msg}")
        lower = err_msg.lower()
        if "moov atom not found" in lower or "1094995529" in err_msg or "invalid data found" in lower:
            return False, "Tệp media bị hỏng cấu trúc header (thiếu moov atom / tải chưa hoàn tất)."
        return False, f"Không thể đọc dữ liệu tệp media ({type(err).__name__}): {err_msg}"
    res = (True, "")
    _PROBE_CACHE.put(key, res)
    return res


def _wav_duration_ms(file_path: str) -> int:
    try:
        with wave.open(file_path, "rb") as w:
            rate = w.getframerate()
            return int(w.getnframes() / float(rate) * 1000) if rate > 0 else 0
    except (wave.Error, EOFError, OSError):
        return 0


def _container_duration_ms(file_path: str) -> int:
    if av is None:
        return 0
    try:
        with av.open(file_path) as container:
            if container.duration and container.duration > 0:
                return int(container.duration / 1000)  # av.time_base = 1e6
            audio_stream = next((s for s in container.streams if s.type == "audio"), None)
            if audio_stream and audio_stream.duration and audio_stream.time_base:
                return int(float(audio_stream.duration * audio_stream.time_base) * 1000)
    except Exception:
        pass
    return 0


def get_accurate_audio_duration_ms(file_path: Any) -> int:
    """Thời lượng (ms) từ header WAV hoặc container, có cache. 0 nếu không đọc được."""
    resolved = resolve_media_path(file_path)
    if resolved is None:
        return 0
    key = _cache_key(resolved)
    if key is None or key[2] == 0:
        return 0
    cached = _DURATION_CACHE.get(key)
    if cached is not None:
        return cached

    dur_ms = _wav_duration_ms(resolved) if resolved.lower().endswith(".wav") else 0
    if dur_ms <= 0:
        dur_ms = _container_duration_ms(resolved)
    if dur_ms > 0:
        _DURATION_CACHE.put(key, dur_ms)
    return dur_ms


# ======================================================================
# Waveform
# ======================================================================
def compute_peaks_array(pcm: np.ndarray, num_peaks: int) -> np.ndarray:
    """
    Mảng NumPy float32 (N, 2) gồm [peak, rms] chuẩn hóa [0, 1], chỉ tốn 8 byte/mẫu (nhẹ hơn 14 lần so với list tuple).
    """
    total = len(pcm)
    if total == 0 or num_peaks <= 0:
        return np.empty((0, 2), dtype=np.float32)
    chunk = max(1, total // num_peaks)
    usable = total - total % chunk
    windows = [pcm[:usable].reshape(-1, chunk)]
    if usable < total:
        windows.append(pcm[usable:].reshape(1, -1))

    parts: list[np.ndarray] = []
    for win in windows:
        peaks = np.maximum(win.max(axis=1).astype(np.int32), -win.min(axis=1).astype(np.int32)) / PCM_SCALE
        rms = np.sqrt(np.einsum("ij,ij->i", win, win, dtype=np.float64) / win.shape[1]) / PCM_SCALE
        parts.append(np.column_stack((peaks, rms)).astype(np.float32))
    out = parts[0] if len(parts) == 1 else np.vstack(parts)
    out.flags.writeable = False
    return out


def compute_peaks(pcm: np.ndarray, num_peaks: int) -> list[tuple[float, float]]:
    """(peak, rms) chuẩn hóa [0, 1] dạng list tuple (tương thích API JSON)."""
    arr = compute_peaks_array(pcm, num_peaks)
    if len(arr) == 0:
        return []
    return list(zip(arr[:, 0].tolist(), arr[:, 1].tolist()))


def _disk_peak_path(cache_key: tuple) -> str:
    (norm_p, mtime, size), num_peaks = cache_key
    digest = hashlib.sha1(f"v2|{norm_p}|{mtime}|{size}|{num_peaks}".encode("utf-8", "replace")).hexdigest()
    return os.path.join(_PEAK_CACHE_DIR, f"{digest}.npy")


def _load_disk_peaks(cache_key: tuple) -> np.ndarray | None:
    path = _disk_peak_path(cache_key)
    if not os.path.isfile(path):
        return None
    try:
        arr = np.load(path, allow_pickle=False)
        if arr.ndim != 2 or arr.shape[1] != 2 or arr.dtype != np.uint8:
            return None
        scaled = (arr.astype(np.float32) / 255.0)
        scaled.flags.writeable = False
        return scaled
    except Exception:
        return None


def _save_disk_peaks(cache_key: tuple, peaks_arr: np.ndarray) -> None:
    if peaks_arr is None or len(peaks_arr) == 0:
        return
    try:
        os.makedirs(_PEAK_CACHE_DIR, exist_ok=True)
        dst = _disk_peak_path(cache_key)
        tmp = f"{dst}.{os.getpid()}.{threading.get_ident()}.tmp.npy"
        arr = np.clip(np.asarray(peaks_arr, dtype=np.float32) * 255.0, 0.0, 255.0).astype(np.uint8)
        with open(tmp, "wb") as f:
            np.save(f, arr, allow_pickle=False)
        os.replace(tmp, dst)
    except Exception:
        pass


def _frame_to_mono_float32(frame) -> np.ndarray:
    """Chuyển trực tiếp av.AudioFrame sang mảng 1D float32 [-1, 1] không cần AudioResampler (nhanh gấp 3-5x cho peak)."""
    arr = frame.to_ndarray()
    # Phải giữ dtype gốc trước khi .mean(..., dtype=float32), vì stereo int16/s16be sau mean() thành float32 chưa chia 32768
    src_dt = arr.dtype
    n_ch = int(getattr(frame.layout, "nb_channels", 1) or 1)
    if arr.ndim == 2:
        if frame.format.is_planar:
            mono = arr[0] if arr.shape[0] == 1 else arr.mean(axis=0, dtype=np.float32)
        else:
            flat = arr.ravel()
            mono = flat.reshape(-1, n_ch).mean(axis=1, dtype=np.float32) if n_ch > 1 else flat
    else:
        mono = arr.reshape(-1, n_ch).mean(axis=1, dtype=np.float32) if (n_ch > 1 and not frame.format.is_planar) else arr

    if np.issubdtype(src_dt, np.floating):
        return mono.astype(np.float32, copy=False)
    if src_dt.kind == "i":
        if src_dt.itemsize == 2:
            return mono.astype(np.float32, copy=False) * (1.0 / 32768.0)
        if src_dt.itemsize == 4:
            return mono.astype(np.float32, copy=False) * (1.0 / 2147483648.0)
        if src_dt.itemsize == 1:
            return mono.astype(np.float32, copy=False) * (1.0 / 128.0)
    elif src_dt.kind == "u" and src_dt.itemsize == 1:
        return (mono.astype(np.float32, copy=False) - 128.0) * (1.0 / 128.0)
    return mono.astype(np.float32, copy=False)


def _finalize_peak_bins(bin_peak: np.ndarray, bin_sq: np.ndarray, bin_cnt: np.ndarray) -> np.ndarray:
    rms = np.zeros_like(bin_peak, dtype=np.float32)
    valid = bin_cnt > 0
    if np.any(valid):
        rms[valid] = np.sqrt(np.maximum(0.0, bin_sq[valid] / bin_cnt[valid])).astype(np.float32)
    out = np.column_stack((np.clip(bin_peak, 0.0, 1.0), np.clip(rms, 0.0, 1.0))).astype(np.float32)
    out.flags.writeable = False
    return out


def get_cached_waveform_peaks(file_path: Any, num_peaks: int) -> np.ndarray | None:
    """Tra cứu nhanh mảng sóng âm đã có trong RAM hoặc disk cache (.npy) trong <2ms, không mở PyAV."""
    resolved = resolve_media_path(file_path)
    if resolved is None or num_peaks <= 0:
        return None
    key = _cache_key(resolved)
    if key is None:
        return None
    cache_key = (key, num_peaks)
    cached = _WAVEFORM_CACHE.get(cache_key)
    if cached is not None:
        return cached
    disk_cached = _load_disk_peaks(cache_key)
    if disk_cached is not None:
        _WAVEFORM_CACHE.put(cache_key, disk_cached)
        return disk_cached
    return None


def extract_waveform_peaks_progressive(
    file_path: Any,
    num_peaks: int = 1200,
    *,
    on_progress: Callable[[np.ndarray, float], None] | None = None,
    is_cancelled: Callable[[], bool] | None = None,
    is_paused: Callable[[], bool] | None = None,
    emit_interval_sec: float = 0.22,
) -> np.ndarray | None:
    """
    Trích xuất mảng sóng âm (num_peaks, 2) theo cơ chế streaming chuẩn NLE (Premiere .pek):
    - Trúng cache RAM / đĩa (.npy) -> trả về trong <2ms.
    - Trúng _PCM_CACHE -> tính trực tiếp trong ~5ms.
    - Chưa có cache: giải mã streaming ở tần số gốc (KHÔNG resample, KHÔNG giữ buffer PCM khổng lồ trong RAM),
      gọi `on_progress(partial_peaks, ratio)` định kỳ để timeline vẽ sóng âm tăng dần từ trái sang phải.
    Trả về None nếu bị huỷ giữa chừng qua `is_cancelled`.
    """
    resolved = resolve_media_path(file_path)
    if resolved is None or num_peaks <= 0:
        return np.empty((0, 2), dtype=np.float32)
    key = _cache_key(resolved)
    cache_key = (key, num_peaks) if key else None

    # 1. Trúng cache RAM / đĩa
    cached = _WAVEFORM_CACHE.get(cache_key) if cache_key else None
    if cached is None and cache_key is not None:
        disk_cached = _load_disk_peaks(cache_key)
        if disk_cached is not None:
            _WAVEFORM_CACHE.put(cache_key, disk_cached)
            cached = disk_cached
    if cached is not None:
        if on_progress is not None:
            on_progress(cached, 1.0)
        return cached

    # 2. Đã có PCM16 trong RAM -> tính tức thì
    pcm_cached = _PCM_CACHE.get(key) if key else None
    if pcm_cached is not None:
        arr = compute_peaks_array(pcm_cached, num_peaks)
        if cache_key and len(arr) > 0:
            _WAVEFORM_CACHE.put(cache_key, arr)
            _save_disk_peaks(cache_key, arr)
        if on_progress is not None:
            on_progress(arr, 1.0)
        return arr

    # 3. Nhánh siêu tốc cho WAV
    if resolved.lower().endswith(".wav"):
        wav_pcm = _read_wav_fast(resolved)
        if wav_pcm is not None:
            arr = compute_peaks_array(wav_pcm, num_peaks)
            if cache_key and len(arr) > 0:
                _WAVEFORM_CACHE.put(cache_key, arr)
                _save_disk_peaks(cache_key, arr)
            if on_progress is not None:
                on_progress(arr, 1.0)
            return arr

    # 4. Streaming PyAV ở sample rate gốc (nhanh gấp 3-5x so với decode_pcm16, 0 RAM buffer)
    if av is None:
        return np.empty((0, 2), dtype=np.float32)
    try:
        with av.open(resolved) as container:
            audio_stream = next((s for s in container.streams if s.type == "audio"), None)
            if audio_stream is None:
                return np.empty((0, 2), dtype=np.float32)
            _discard_non_audio_streams(container, audio_stream)
            audio_stream.thread_type = "AUTO"
            native_rate = int(audio_stream.rate or 48000)
            dur_sec = 0.0
            if container.duration and container.duration > 0:
                dur_sec = container.duration / 1_000_000.0
            elif audio_stream.duration and audio_stream.time_base:
                dur_sec = float(audio_stream.duration * audio_stream.time_base)
            if dur_sec <= 0.0:
                dur_ms = get_accurate_audio_duration_ms(resolved)
                dur_sec = dur_ms / 1000.0 if dur_ms > 0 else 0.0
            if dur_sec <= 0.0:
                # Header không có thời lượng: quay về giải mã trọn tệp
                pcm = decode_pcm16(resolved)
                arr = compute_peaks_array(pcm, num_peaks) if pcm is not None else np.empty((0, 2), dtype=np.float32)
                if cache_key and len(arr) > 0:
                    _WAVEFORM_CACHE.put(cache_key, arr)
                    _save_disk_peaks(cache_key, arr)
                if on_progress is not None:
                    on_progress(arr, 1.0)
                return arr

            bin_peak = np.zeros(num_peaks, dtype=np.float32)
            bin_sq = np.zeros(num_peaks, dtype=np.float64)
            bin_cnt = np.zeros(num_peaks, dtype=np.int64)
            samples_per_bin = max(1.0, (dur_sec * native_rate) / float(num_peaks))
            sample_cursor = 0.0
            last_emit = time.perf_counter()
            last_bin_emitted = -1

            for frame_idx, frame in enumerate(container.decode(audio_stream)):
                if (frame_idx & 15) == 0:
                    if is_cancelled is not None and is_cancelled():
                        return None
                    if is_paused is not None:
                        while is_paused():
                            if is_cancelled is not None and is_cancelled():
                                return None
                            time.sleep(0.025)
                mono = _frame_to_mono_float32(frame)
                n = len(mono)
                if n == 0:
                    continue
                if frame.pts is not None and frame.time_base:
                    pts_sample = float(frame.pts * frame.time_base) * native_rate
                    if pts_sample >= 0.0 and abs(pts_sample - sample_cursor) > native_rate * 0.25:
                        sample_cursor = pts_sample
                b0 = int(sample_cursor / samples_per_bin)
                b1 = int((sample_cursor + n - 1) / samples_per_bin)
                if b0 >= num_peaks:
                    b0 = num_peaks - 1
                if b1 >= num_peaks:
                    b1 = num_peaks - 1
                if b0 < 0:
                    b0 = 0
                if b1 < b0:
                    b1 = b0

                if b0 == b1:
                    f_peak = float(np.max(np.abs(mono)))
                    if f_peak > bin_peak[b0]:
                        bin_peak[b0] = f_peak
                    bin_sq[b0] += float(np.dot(mono, mono))
                    bin_cnt[b0] += n
                else:
                    bins = ((np.arange(n, dtype=np.float64) + sample_cursor) / samples_per_bin).astype(np.int64)
                    np.clip(bins, 0, num_peaks - 1, out=bins)
                    np.maximum.at(bin_peak, bins, np.abs(mono))
                    np.add.at(bin_sq, bins, mono.astype(np.float64) ** 2)
                    np.add.at(bin_cnt, bins, 1)

                sample_cursor += n
                if on_progress is not None and b1 > last_bin_emitted:
                    now = time.perf_counter()
                    if (now - last_emit) >= emit_interval_sec:
                        last_emit = now
                        last_bin_emitted = b1
                        ratio = min(0.99, (b1 + 1) / float(num_peaks))
                        on_progress(_finalize_peak_bins(bin_peak, bin_sq, bin_cnt), ratio)

            if is_cancelled is not None and is_cancelled():
                return None
            out = _finalize_peak_bins(bin_peak, bin_sq, bin_cnt)
            if cache_key and len(out) > 0:
                _WAVEFORM_CACHE.put(cache_key, out)
                _save_disk_peaks(cache_key, out)
            if on_progress is not None:
                on_progress(out, 1.0)
            return out
    except Exception as err:
        logger.warning(f"[Waveform] Fallback giải mã đầy đủ cho '{os.path.basename(resolved)}': {err}")
        pcm = decode_pcm16(resolved)
        if pcm is None:
            return np.empty((0, 2), dtype=np.float32)
        arr = compute_peaks_array(pcm, num_peaks)
        if cache_key and len(arr) > 0:
            _WAVEFORM_CACHE.put(cache_key, arr)
            _save_disk_peaks(cache_key, arr)
        if on_progress is not None:
            on_progress(arr, 1.0)
        return arr


def extract_waveform_peaks(file_path: Any, num_peaks: int = 1200, *, as_numpy: bool = False):
    arr = extract_waveform_peaks_progressive(file_path, num_peaks=num_peaks)
    if arr is None:
        arr = np.empty((0, 2), dtype=np.float32)
    if as_numpy:
        return arr
    return list(zip(arr[:, 0].tolist(), arr[:, 1].tolist())) if len(arr) > 0 else []


# ======================================================================
# Timeline (clip Premiere) -> PCM
# ======================================================================
def _normalize_clips(clips: list[dict]) -> list[dict]:
    """Chuẩn hóa clip từ extension Premiere ({mediaPath, startSec, durationSec, inSec}) và bỏ clip mất file."""
    normalized = []
    for c in clips or []:
        path = resolve_media_path(c.get("mediaPath") or c.get("path") or "")
        if path is None:
            continue
        normalized.append({
            "path": path,
            "startSec": max(0.0, float(c.get("startSec", 0.0))),
            "durationSec": max(0.01, float(c.get("durationSec", 0.0))),
            "inSec": max(0.0, float(c.get("inSec", c.get("inPointSec", 0.0)))),
            # durationSec là độ dài đoạn nguồn; trên timeline clip dài durationSec / speed
            "speed": min(4.0, max(0.25, float(c.get("speed", 1.0) or 1.0))),
            "gain": max(0.0, float(c.get("gain", 1.0))),  # 0 = track tắt tiếng (vẫn giữ độ dài timeline)
        })
    normalized.sort(key=lambda c: c["startSec"])
    return normalized


def _assemble_timeline_pcm(clips: list[dict]) -> tuple[np.ndarray, float]:
    """
    Đặt đoạn [in, in+dur] của từng clip vào đúng vị trí trên timeline; chỗ trống là im lặng.
    Clip chồng nhau (nhiều track) được CỘNG vào nhau trên bộ đệm int32 rồi chặn tràn về int16.
    """
    total_dur_sec = max(c["startSec"] + c["durationSec"] / c["speed"] for c in clips)
    timeline = np.zeros(int(total_dur_sec * SAMPLE_RATE) + TIMELINE_TAIL_PAD_SAMPLES, dtype=np.int32)

    for idx, c in enumerate(clips, 1):
        src = decode_pcm16(c["path"])
        if src is None or len(src) == 0:
            logger.warning(f"[AudioMixdown] Clip #{idx} '{os.path.basename(c['path'])}' không có PCM, giữ im lặng để bảo toàn timeline.")
            continue
        in_samp = int(c["inSec"] * SAMPLE_RATE)
        dur_samp = int(c["durationSec"] * SAMPLE_RATE)
        tl_start = int(c["startSec"] * SAMPLE_RATE)
        if c["gain"] <= 0.0:
            continue
        piece = _stretched_piece(c["path"], src, in_samp, dur_samp, c["speed"])[:max(0, len(timeline) - tl_start)]
        target = timeline[tl_start:tl_start + len(piece)]
        target += piece if c["gain"] == 1.0 else (piece * c["gain"]).astype(np.int32)
    return np.clip(timeline, -32768, 32767).astype(np.int16), total_dur_sec


def _stretched_piece(path: str, src: np.ndarray, in_samp: int, dur_samp: int, speed: float) -> np.ndarray:
    piece = src[in_samp:in_samp + dur_samp]
    if abs(speed - 1.0) < 1e-3:
        return piece
    from src.audio.time_stretch import wsola_stretch
    key = (_cache_key(path), in_samp, dur_samp, round(speed, 4))
    cached = _STRETCH_CACHE.get(key)
    if cached is None:
        cached = wsola_stretch(piece, speed, SAMPLE_RATE)
        cached.flags.writeable = False
        _STRETCH_CACHE.put(key, cached)
    return cached


def render_timeline_waveform(clips: list[dict], num_peaks: int = 1200) -> tuple[list[tuple[float, float]], int]:
    """Waveform của timeline dựng hoàn toàn trong RAM, không ghi file trung gian."""
    normalized = _normalize_clips(clips)
    if not normalized:
        return [], 0
    timeline, total_dur_sec = _assemble_timeline_pcm(normalized)
    return compute_peaks(timeline, num_peaks), int(total_dur_sec * 1000)


def _write_wav_pcm16(output_path: str, pcm: np.ndarray) -> None:
    """Ghi WAV mono 16kHz theo từng khúc slice (mỗi khúc chỉ copy đúng phần của nó)."""
    with wave.open(output_path, "wb") as wav_out:
        wav_out.setnchannels(1)
        wav_out.setsampwidth(2)
        wav_out.setframerate(SAMPLE_RATE)
        for offset in range(0, len(pcm), WAV_WRITE_CHUNK_SAMPLES):
            wav_out.writeframes(pcm[offset:offset + WAV_WRITE_CHUNK_SAMPLES].tobytes())


def extract_segment_to_wav(file_path: Any, start_ms: int, end_ms: int, output_path: str | None = None) -> str:
    """Cắt đoạn [start_ms, end_ms) của file ra WAV 16kHz mono (dùng PCM cache, không cần ffmpeg). "" nếu thất bại."""
    pcm = decode_pcm16(file_path)
    if pcm is None or end_ms <= start_ms:
        return ""
    s = max(0, int(start_ms * SAMPLE_RATE / 1000))
    piece = pcm[s:max(s, int(end_ms * SAMPLE_RATE / 1000))]
    if len(piece) == 0:
        return ""
    output_path = output_path or _make_temp_wav_path("segment")
    try:
        _write_wav_pcm16(output_path, piece)
    except Exception as ex:
        logger.error(f"[Segment] Không ghi được '{output_path}': {ex}")
        safe_remove(output_path)
        return ""
    return output_path


def render_timeline_clips_to_wav(clips: list[dict], output_path: str | None = None) -> str:
    """Mixdown timeline ra WAV 16kHz mono. Trả về đường dẫn file, hoặc "" nếu thất bại."""
    normalized = _normalize_clips(clips)
    if not normalized:
        return ""
    output_path = output_path or _make_temp_wav_path("timeline_mixdown")
    try:
        timeline, total_dur_sec = _assemble_timeline_pcm(normalized)
        _write_wav_pcm16(output_path, timeline)
    except Exception as ex:
        logger.error(f"[AudioMixdown] Lỗi render audio mixdown: {ex}", exc_info=True)
        safe_remove(output_path)
        return ""
    logger.info(f"[AudioMixdown] Đã mixdown {len(normalized)} clips ({total_dur_sec:.2f}s) -> '{output_path}'")
    return output_path


def concatenate_audio_files(file_paths: list[Any]) -> str:
    """
    Nối nhiều file thành 1 WAV 16kHz mono. Mỗi clip được đệm/cắt về đúng thời lượng container
    để mốc thời gian của clip sau khớp với video gốc. Lỗi thì trả về file đầu tiên.
    """
    if not file_paths:
        return ""
    first = resolve_media_path(file_paths[0]) or str(file_paths[0])
    if len(file_paths) == 1:
        return first

    out_path = _make_temp_wav_path("merged_audio")
    try:
        with wave.open(out_path, "wb") as wav_out:
            wav_out.setnchannels(1)
            wav_out.setsampwidth(2)
            wav_out.setframerate(SAMPLE_RATE)
            for item in file_paths:
                path = resolve_media_path(item)
                if path is None:
                    continue
                target_samples = int(get_accurate_audio_duration_ms(path) / 1000.0 * SAMPLE_RATE)
                pcm = decode_pcm16(path)
                if pcm is None:
                    logger.warning(f"Bỏ qua tệp lỗi khi gộp '{path}', chèn im lặng thay thế.")
                    pcm = np.zeros(0, dtype=np.int16)
                if target_samples > 0:
                    pcm = pcm[:target_samples]
                    if len(pcm) < target_samples:
                        pcm = np.concatenate([pcm, np.zeros(target_samples - len(pcm), dtype=np.int16)])
                for offset in range(0, len(pcm), WAV_WRITE_CHUNK_SAMPLES):
                    wav_out.writeframes(pcm[offset:offset + WAV_WRITE_CHUNK_SAMPLES].tobytes())
        return out_path
    except Exception as ex:
        logger.error(f"Lỗi nối tệp âm thanh: {ex}", exc_info=True)
        safe_remove(out_path)
        return first


_AUDIO_CODEC_EXT_MAP = {
    "aac": ".m4a",
    "alac": ".m4a",
    "mp3": ".mp3",
    "mp3float": ".mp3",
    "mp3adu": ".mp3",
    "mp3on4": ".mp3",
    "opus": ".opus",
    "vorbis": ".ogg",
    "flac": ".flac",
    "ac3": ".ac3",
    "eac3": ".eac3",
    "wmav2": ".wma",
}

# PCM big-endian (máy quay ghi MP4/MOV: pcm_s16be, pcm_s24be...) KHÔNG ghi được vào WAV vì WAV chỉ nhận PCM
# little-endian/alaw/mulaw; container QuickTime/MOV nhận đúng nên Stream Copy mới chạy được.
_PCM_NEEDS_MATROSKA = {"pcm_dvd", "pcm_bluray"}


def _audio_copy_container(audio_codec: str) -> str:
    """Đuôi container giữ nguyên (Stream Copy) được luồng audio gốc của codec này.

    Chọn sai container thì remux báo "không có luồng tương thích" (vd PCM big-endian -> .wav) dù tệp nguồn hoàn
    toàn bình thường, nên phải chọn theo endianness chứ không chỉ theo họ 'pcm_'. Hàm thuần (không I/O, không đụng
    đường dẫn): codec lạ/None đều rơi về ".mka" — container Matroska nhận gần như mọi codec audio.
    """
    ac = (audio_codec or "").lower()
    if ac.startswith("pcm_"):
        if ac.endswith("be"):
            return ".mov"
        if ac in _PCM_NEEDS_MATROSKA:
            return ".mka"
        return ".wav"
    return _AUDIO_CODEC_EXT_MAP.get(ac, ".mka")


def probe_media_streams(src_path: str) -> dict[str, Any]:
    """Dò nhanh luồng video/audio và định dạng container phù hợp nhất cho Stream Copy."""
    info: dict[str, Any] = {
        "has_video": False,
        "has_audio": False,
        "video_codec": None,
        "audio_codec": None,
        "audio_ext": ".m4a",
        "duration_ms": 0,
    }
    resolved = resolve_media_path(src_path)
    if resolved is None:
        return info
    try:
        with av.open(resolved) as ct:
            if ct.duration is not None and ct.duration > 0:
                info["duration_ms"] = int(round(ct.duration / av.time_base * 1000.0))
            for s in ct.streams:
                if s.type == "video":
                    if getattr(s, "disposition", None) and (int(s.disposition) & 0x0400):
                        continue
                    if not info["has_video"]:
                        info["has_video"] = True
                        info["video_codec"] = getattr(s.codec_context, "name", None)
                elif s.type == "audio" and not info["has_audio"]:
                    info["has_audio"] = True
                    ac = (getattr(s.codec_context, "name", None) or "").lower()
                    info["audio_codec"] = ac or None
                    info["audio_ext"] = _audio_copy_container(ac)
    except Exception as ex:
        logger.debug(f"[ProbeStreams] Không đọc được stream của '{src_path}': {ex}")
    return info


def _is_same_file_path(path_a: str, path_b: str) -> bool:
    try:
        return os.path.normcase(os.path.abspath(path_a)) == os.path.normcase(os.path.abspath(path_b))
    except Exception:
        return False


def lossless_cut_media(
    src_path: str,
    start_ms: int,
    end_ms: int,
    dst_path: str,
    stream_mode: str = "both",
    info: dict | None = None,
) -> tuple[bool, str]:
    """
    Tách đoạn [start_ms, end_ms) từ file media gốc bằng phương pháp Stream Copy (remux packet, KHÔNG render lại).
    info (tuỳ chọn): nhận "anchor_ms" = giờ trong file gốc ứng với 0 của file xuất. Có video thì đó là keyframe trước
    start_ms (sớm hơn tới ~1 GOP), nên phụ đề đi kèm phải dời gốc theo mốc này chứ không theo start_ms.
    stream_mode:
      - "both": giữ cả video và audio
      - "video_only": chỉ giữ video (tắt tiếng hoàn toàn)
      - "audio_only": chỉ trích xuất audio gốc (không render lại)
    Video tự neo từ keyframe gần nhất trước start_ms để không vỡ hình.
    """
    resolved = resolve_media_path(src_path)
    if resolved is None:
        return False, f"Không tìm thấy tệp nguồn: '{src_path}'"
    if _is_same_file_path(resolved, dst_path):
        return False, "Không thể ghi đè trực tiếp lên tệp media nguồn. Hãy chọn tên hoặc thư mục khác."
    if end_ms <= start_ms:
        return False, "Khoảng In/Out không hợp lệ (Out phải lớn hơn In)."
    if stream_mode not in ("both", "video_only", "audio_only"):
        return False, f"Chế độ trích xuất không hợp lệ: {stream_mode}"

    start_sec = max(0.0, start_ms / 1000.0)
    end_sec = end_ms / 1000.0
    dst_dir = os.path.dirname(os.path.abspath(dst_path))
    if dst_dir:
        os.makedirs(dst_dir, exist_ok=True)

    ext = os.path.splitext(dst_path)[1].lower()
    mux_opts = {"movflags": "+faststart"} if ext in (".mp4", ".mov", ".m4a") else {}
    allowed_types = (
        ("video", "audio") if stream_mode == "both"
        else ("video",) if stream_mode == "video_only"
        else ("audio",)
    )

    try:
        anchor_box: list = [None]

        def _select_primary_streams(ct) -> list:
            selected = []
            picked_types: set[str] = set()
            for s in ct.streams:
                if s.type not in allowed_types or s.type in picked_types:
                    continue
                if s.type == "video" and getattr(s, "disposition", None) and (int(s.disposition) & 0x0400):
                    # Bỏ qua ảnh bìa (attached_pic) trong MP3/M4A
                    continue
                selected.append(s)
                picked_types.add(s.type)
            return selected

        def _copy_codec_params(src_s, dst_s) -> None:
            src, dst = src_s.codec_context, dst_s.codec_context
            if src_s.type == "video":
                attrs = ("width", "height", "pix_fmt", "sample_aspect_ratio", "profile", "bit_rate",
                         "color_range", "color_space", "color_primaries", "color_trc",
                         "chroma_location", "field_order")
            elif src_s.type == "audio":
                attrs = ("sample_rate", "layout", "format", "frame_size", "bit_rate", "profile")
            else:
                attrs = ()
            for attr in attrs:
                val = getattr(src, attr, None)
                if val is None:
                    continue
                try:
                    setattr(dst, attr, val)
                except Exception:
                    pass
            try:
                extra = getattr(src, "extradata", None)
                if extra:
                    dst.extradata = extra
            except Exception:
                pass

        def _add_copy_stream(out_ct, in_s):
            """Tạo luồng đích để stream-copy; fallback khi codec mang tên decoder (vd libdav1d)."""
            try:
                return out_ct.add_stream_from_template(in_s), False
            except Exception:
                canonical = getattr(in_s.codec_context.codec, "canonical_name", None) or in_s.codec_context.name
                rate = in_s.average_rate if in_s.type == "video" else None
                out_s = out_ct.add_stream(canonical, rate=rate) if rate is not None else out_ct.add_stream(canonical)
                _copy_codec_params(in_s, out_s)
                return out_s, True

        def _run_remux(seek_from_zero: bool) -> bool:
            with av.open(resolved) as in_ct:
                in_streams = _select_primary_streams(in_ct)
                if not in_streams:
                    if stream_mode == "video_only":
                        raise ValueError("Tệp nguồn không có luồng video (đây là tệp âm thanh thuần).")
                    if stream_mode == "audio_only":
                        raise ValueError("Tệp nguồn không có luồng âm thanh.")
                    raise ValueError("Tệp nguồn không có luồng video/audio hợp lệ.")

                with av.open(dst_path, mode="w", options=mux_opts) as out_ct:
                    stream_map = {}
                    active_in_streams = []
                    for s in in_streams:
                        try:
                            out_s, is_fallback = _add_copy_stream(out_ct, s)
                            if not is_fallback:
                                try:
                                    out_s.codec_tag = 0
                                except Exception:
                                    pass
                            stream_map[s.index] = out_s
                            active_in_streams.append(s)
                        except Exception as ex:
                            logger.debug(f"[LosslessCut] Bỏ qua luồng {s.type}#{s.index} không tương thích container: {ex}")
                    if not active_in_streams:
                        raise RuntimeError("Không có luồng tương thích để ghi vào định dạng đích.")
                    expected_types = {s.type for s in in_streams}
                    active_types = {s.type for s in active_in_streams}
                    missing = expected_types - active_types
                    if missing:
                        raise RuntimeError(
                            "Không thể stream-copy luồng " + ", ".join(sorted(missing)) + " vào định dạng đích."
                        )
                    has_video = "video" in active_types

                    last_dts: dict[int, int] = {}
                    dts_shift: dict[int, int] = {}
                    done_streams: set[int] = set()
                    anchor_sec: float | None = None if has_video else start_sec
                    anchor_box[0] = anchor_sec

                    if not seek_from_zero:
                        try:
                            seek_pts = max(0, int(start_sec * av.time_base))
                            in_ct.seek(seek_pts, backward=True, any_frame=False)
                        except Exception:
                            pass

                    for pkt in in_ct.demux(active_in_streams):
                        if pkt.dts is None and pkt.pts is None:
                            continue
                        in_s = pkt.stream
                        tb = float(in_s.time_base)
                        t_sec = float(pkt.pts if pkt.pts is not None else pkt.dts) * tb

                        if t_sec > end_sec + 0.05:
                            done_streams.add(in_s.index)
                            if len(done_streams) >= len(active_in_streams):
                                break
                            continue

                        if anchor_sec is None:
                            if in_s.type == "video" and (pkt.is_keyframe or (seek_from_zero and t_sec >= start_sec - 0.05)):
                                anchor_sec = t_sec
                                anchor_box[0] = t_sec
                            else:
                                continue
                        elif t_sec < anchor_sec - 0.02:
                            continue

                        out_s = stream_map[in_s.index]
                        offset_ticks = int(round(anchor_sec / tb))
                        raw_dts = int(pkt.dts if pkt.dts is not None else pkt.pts)
                        raw_pts = int(pkt.pts if pkt.pts is not None else raw_dts)
                        cts = raw_pts - raw_dts

                        if in_s.index not in dts_shift:
                            cand_dts = raw_dts - offset_ticks
                            dts_shift[in_s.index] = -cand_dts if cand_dts < 0 else 0
                        new_dts = raw_dts - offset_ticks + dts_shift[in_s.index]

                        prev_dts = last_dts.get(in_s.index)
                        if prev_dts is not None and new_dts <= prev_dts:
                            new_dts = prev_dts + 1
                        new_pts = new_dts + cts
                        if new_pts < new_dts:
                            new_pts = new_dts
                        last_dts[in_s.index] = new_dts

                        pkt.pts = new_pts
                        pkt.dts = new_dts
                        try:
                            pkt.time_base = in_s.time_base
                        except Exception:
                            pass
                        pkt.stream = out_s
                        out_ct.mux(pkt)
                    return bool(last_dts)

        wrote_any = _run_remux(seek_from_zero=(start_ms == 0))
        if not wrote_any and start_ms > 0:
            safe_remove(dst_path)
            wrote_any = _run_remux(seek_from_zero=True)
        if not wrote_any:
            raise RuntimeError("Không trích xuất được gói dữ liệu nào trong khoảng thời gian đã chọn.")
        if info is not None:
            anchor = anchor_box[0] if anchor_box[0] is not None else start_sec
            info["anchor_ms"] = int(round(max(0.0, anchor) * 1000))

        logger.info(
            f"[LosslessCut:{stream_mode}] Đã tách [{start_ms}-{end_ms}ms] "
            f"'{os.path.basename(resolved)}' -> '{dst_path}'"
        )
        return True, dst_path
    except ValueError as ve:
        safe_remove(dst_path)
        return False, str(ve)
    except Exception as ex:
        logger.error(f"[LosslessCut:{stream_mode}] Lỗi tách '{resolved}': {ex}", exc_info=True)
        safe_remove(dst_path)
        return False, str(ex)


def _slice_audio_frame(frame, i0: int, i1: int):
    """Cắt [i0, i1) mẫu ra khỏi 1 AudioFrame, giữ nguyên format/layout (dùng cho biên In/Out).

    PyAV trả mảng khác hình dạng tùy bộ đệm: planar là (kênh, mẫu), packed là (1, mẫu * kênh). Cắt nhầm trục
    (packed mà cắt arr[i0:i1]) sẽ ra mảng rỗng -> mất tiếng hoặc AudioFrame.from_ndarray ném lỗi.
    Chỉ số được kẹp vào [0, samples] nên không bao giờ tạo mảng rỗng; frame gốc không bị sửa.
    """
    n_samp = frame.samples
    i0 = max(0, min(int(i0), n_samp))
    i1 = max(0, min(int(i1), n_samp))
    if n_samp <= 0 or i1 <= i0:
        return frame
    arr = frame.to_ndarray()
    if arr.ndim == 1:                                            # mono
        sliced = np.ascontiguousarray(arr[i0:i1])
    elif arr.shape[-1] == n_samp:                                # planar: (kênh, mẫu)
        sliced = np.ascontiguousarray(arr[:, i0:i1])
    elif arr.shape[0] == 1 and n_samp > 0 and arr.shape[-1] % n_samp == 0:
        ch = arr.shape[-1] // n_samp                             # packed: (1, mẫu * kênh)
        sliced = np.ascontiguousarray(arr.reshape(-1)[i0 * ch:i1 * ch].reshape(1, -1))
    else:
        sliced = np.ascontiguousarray(arr[i0:i1, :])
    sub_frame = av.AudioFrame.from_ndarray(
        sliced,
        format=frame.format.name,
        layout=frame.layout.name,
    )
    sub_frame.sample_rate = frame.sample_rate
    return sub_frame


def extract_audio_media(
    src_path: str,
    start_ms: int,
    end_ms: int,
    dst_path: str,
    audio_format: str = "copy",
) -> tuple[bool, str]:
    """
    Trích xuất riêng luồng âm thanh trong khoảng [start_ms, end_ms):
      - "copy": Stream Copy giữ nguyên codec/chất lượng gốc (siêu nhanh, không render lại). Nếu đích là .wav mà
        codec gốc không ghi được vào WAV (PCM big-endian...) thì ghi WAV PCM giải mã thay vì báo lỗi.
      - "wav":  PCM 16-bit 48kHz chuẩn hậu kỳ / DAW
      - "mp3":  MP3 192 kbps (nhẹ, chia sẻ nhanh)

    Hàm ĐỒNG BỘ và nặng (remux / giải mã): bên gọi luôn chạy nó trong worker nền, không bao giờ trên luồng giao diện
    (xem main_window._export_timeline_media -> run_in_background). Không bao giờ ghi đè tệp nguồn: đường dẫn đích
    trùng tệp nguồn bị chặn ngay bên dưới và trong lossless_cut_media.
    """
    fmt = (audio_format or "copy").lower()
    if fmt == "copy":
        # Chốt an toàn dùng chung cho mọi nhánh (kể cả nhánh rơi về WAV): tuyệt đối không ghi đè tệp nguồn, kể cả
        # khi đường dẫn có dấu tiếng Việt / khoảng trắng / khác kiểu hoa-thường hoặc khác ổ đĩa.
        if end_ms <= start_ms:
            return False, "Khoảng In/Out không hợp lệ (Out phải lớn hơn In)."
        src_resolved = resolve_media_path(src_path)
        if src_resolved is None:
            return False, f"Không tìm thấy tệp nguồn: '{src_path}'"
        if _is_same_file_path(src_resolved, dst_path):
            return False, "Không thể ghi đè trực tiếp lên tệp media nguồn. Hãy chọn tên hoặc thư mục khác."
        ok, res = lossless_cut_media(src_resolved, start_ms, end_ms, dst_path, stream_mode="audio_only")
        if ok:
            return True, res
        # Container đích không chứa được codec gốc (vd PCM big-endian của máy quay khi đích là .wav):
        # đích .wav thì ghi PCM giải mã để vẫn ra bản nghe được; đuôi khác thì báo lỗi thật, không tạo tệp hỏng.
        # Tệp dở của lần copy đã được lossless_cut_media dọn (safe_remove) nên không còn tệp rác.
        if os.path.splitext(dst_path)[1].lower() != ".wav":
            return False, res
        logger.warning(f"[ExtractAudio:copy] Không Stream Copy được ({res}), ghi WAV giải mã thay thế.")
        fmt = "wav"

    resolved = resolve_media_path(src_path)
    if resolved is None:
        return False, f"Không tìm thấy tệp nguồn: '{src_path}'"
    if _is_same_file_path(resolved, dst_path):
        return False, "Không thể ghi đè trực tiếp lên tệp media nguồn. Hãy chọn tên hoặc thư mục khác."
    if end_ms <= start_ms:
        return False, "Khoảng In/Out không hợp lệ (Out phải lớn hơn In)."
    if fmt not in ("wav", "mp3"):
        return False, f"Định dạng audio không hỗ trợ: {audio_format}"

    start_sec = max(0.0, start_ms / 1000.0)
    end_sec = end_ms / 1000.0
    dst_dir = os.path.dirname(os.path.abspath(dst_path))
    if dst_dir:
        os.makedirs(dst_dir, exist_ok=True)

    try:
        with av.open(resolved) as in_ct:
            a_stream = next((s for s in in_ct.streams if s.type == "audio"), None)
            if a_stream is None:
                return False, "Tệp nguồn không có luồng âm thanh."

            src_channels = getattr(a_stream.codec_context, "channels", 2) or 2
            layout = "mono" if src_channels == 1 else "stereo"
            target_rate = 48000 if fmt == "wav" else 44100
            target_codec = "pcm_s16le" if fmt == "wav" else "mp3"
            target_sample_fmt = "s16" if fmt == "wav" else "fltp"

            resampler = av.AudioResampler(format=target_sample_fmt, layout=layout, rate=target_rate)

            with av.open(dst_path, mode="w") as out_ct:
                out_stream = out_ct.add_stream(target_codec, rate=target_rate)
                if hasattr(out_stream, "layout"):
                    try:
                        out_stream.layout = layout
                    except Exception:
                        pass
                if fmt == "mp3":
                    out_stream.bit_rate = 192000

                seek_sec = max(0.0, start_sec - 0.5)
                in_ct.seek(int(seek_sec * av.time_base), backward=True, any_frame=False)
                tb = float(a_stream.time_base)
                wrote_samples = 0

                for frame in in_ct.decode(a_stream):
                    f_start = float(frame.pts) * tb if frame.pts is not None else 0.0
                    f_dur = (frame.samples / float(frame.sample_rate)) if frame.sample_rate else 0.0
                    f_end = f_start + f_dur
                    if f_end <= start_sec:
                        continue
                    if f_start >= end_sec:
                        break

                    if f_start < start_sec or f_end > end_sec:
                        sr = frame.sample_rate or target_rate
                        n_samp = frame.samples
                        i0 = max(0, int(round((start_sec - f_start) * sr))) if f_start < start_sec else 0
                        i1 = min(n_samp, int(round((end_sec - f_start) * sr))) if f_end > end_sec else n_samp
                        if i1 <= i0:
                            continue
                        frame = _slice_audio_frame(frame, i0, i1)
                        frame.sample_rate = sr

                    frame.pts = None
                    resampled = resampler.resample(frame)
                    if resampled is None:
                        continue
                    frames_out = resampled if isinstance(resampled, list) else [resampled]
                    for rf in frames_out:
                        if rf.samples <= 0:
                            continue
                        rf.pts = wrote_samples
                        wrote_samples += rf.samples
                        for pkt in out_stream.encode(rf):
                            out_ct.mux(pkt)

                for rf in (resampler.resample(None) or []):
                    if rf.samples > 0:
                        rf.pts = wrote_samples
                        wrote_samples += rf.samples
                        for pkt in out_stream.encode(rf):
                            out_ct.mux(pkt)
                for pkt in out_stream.encode(None):
                    out_ct.mux(pkt)

                if wrote_samples == 0:
                    raise RuntimeError("Không trích xuất được mẫu âm thanh nào trong khoảng thời gian đã chọn.")

        logger.info(
            f"[ExtractAudio:{fmt}] Đã trích xuất [{start_ms}-{end_ms}ms] "
            f"'{os.path.basename(resolved)}' -> '{dst_path}'"
        )
        return True, dst_path
    except Exception as ex:
        logger.error(f"[ExtractAudio:{fmt}] Lỗi trích xuất '{resolved}': {ex}", exc_info=True)
        safe_remove(dst_path)
        return False, str(ex)


def cleanup_stale_temp_wavs(max_age_sec: float = 3600.0) -> int:
    """Dọn các file tạm segment_* / timeline_mixdown_* cũ còn sót lại trong %TEMP% (khi app bị tắt ngang)."""
    tmp_dir = tempfile.gettempdir()
    cutoff = time.time() - max(0.0, float(max_age_sec))
    prefixes = ("segment_", "timeline_mixdown_")
    exts = (".wav", ".srt", ".vtt", ".txt", ".json")
    removed = 0
    try:
        entries = os.scandir(tmp_dir)
    except OSError:
        return 0
    with entries:
        for entry in entries:
            try:
                if not entry.is_file():
                    continue
                name = entry.name
                if not name.startswith(prefixes) or not name.lower().endswith(exts):
                    continue
                if entry.stat().st_mtime <= cutoff:
                    os.remove(entry.path)
                    removed += 1
            except OSError:
                continue
    if removed > 0:
        logger.info(f"[TempCleanup] Đã dọn {removed} tệp tạm cũ trong '{tmp_dir}'.")
    return removed
