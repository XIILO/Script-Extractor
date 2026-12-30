# -*- coding: utf-8 -*-
"""
Engine STT TinyASR (Telegram INT4 Zipformer + Silero VAD + tùy chọn TinyLID) chạy thuần CPU SIMD qua C-API `tinyasr.dll`.
Không thêm bất kỳ thư viện bên thứ ba nào (chỉ dùng `ctypes`, `gzip`, `json` chuẩn của Python + `numpy` sẵn có), giữ `RUNTIME_ABI = 1`.
"""
from __future__ import annotations

import ctypes
import gzip
import json
import os
import threading
import unicodedata
from typing import Any, Callable, Iterable

import numpy as np

from src.core.logger import logger
from src.core.types import ProcessingOptions, TranscriptionInfo, TranscriptionSegment, Word
from src.core.utils import clean_unicode_path
from src.engines.base_engine import BaseSpeechEngine, EngineCapabilities, TranscriptionCancelled

TINYASR_DLL_NAME = "tinyasr.dll"
TINYASR_VAD_FILE = "silero_vad.onnx"
TINYASR_VAD_GZ_FILE = "silero_vad.onnx.gz"
TINYASR_LID_FILE = "tinylid.bin"
TINYASR_LID_GZ_FILE = "tinylid.bin.gz"
TINYASR_DEFAULT_SAMPLE_RATE = 16000
_CHUNK_SAMPLES = TINYASR_DEFAULT_SAMPLE_RATE * 5  # 5 giây mỗi nhịp push để kiểm tra cancel_event & cập nhật tiến độ mượt
_ERR_BUF_SIZE = 512

# Bảng tên tệp ưu tiên cho marker/matcher
_PUNCT_ONLY_CATS = {"Po", "Pd", "Pe", "Pf", "Pi", "Ps"}


def find_tinyasr_model_file(model_dir: str) -> str | None:
    """Tìm tệp model `.tzf` hoặc `.tzf.gz` trong thư mục model TinyASR."""
    norm = os.path.normpath(clean_unicode_path(model_dir)) if model_dir else ""
    if not norm or not os.path.isdir(norm):
        return None
    try:
        entries = sorted(os.listdir(norm))
    except OSError:
        return None
    for name in entries:
        low = name.lower()
        if low.endswith(".tzf") or low.endswith(".tzf.gz"):
            full = os.path.join(norm, name)
            if os.path.isfile(full):
                return full
    return None


def is_tinyasr_dir(model_dir: str) -> bool:
    """Kiểm tra thư mục có chứa gói model TinyASR (`.tzf` hoặc `.tzf.gz`) hợp lệ không."""
    return find_tinyasr_model_file(model_dir) is not None


def resolve_tinyasr_dll(model_dir: str | None = None) -> str | None:
    """Định vị `tinyasr.dll` (biến môi trường -> `src/_native/` -> cạnh thư mục model -> thư mục `models/tinyasr/`)."""
    candidates: list[str] = []
    env_path = os.environ.get("TINYASR_DLL_PATH", "").strip()
    if env_path:
        candidates.append(clean_unicode_path(env_path))

    # 1. Đường dẫn chuẩn đi theo mã nguồn / gói patch: src/_native/tinyasr.dll
    src_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    candidates.append(os.path.join(src_dir, "_native", TINYASR_DLL_NAME))

    # 2. Nếu đặt cạnh thư mục model hoặc thư mục cha models/tinyasr/
    if model_dir:
        norm = os.path.normpath(clean_unicode_path(model_dir))
        candidates.append(os.path.join(norm, TINYASR_DLL_NAME))
        cur = norm
        for _ in range(3):
            parent = os.path.dirname(cur)
            if not parent or parent == cur:
                break
            candidates.append(os.path.join(parent, TINYASR_DLL_NAME))
            cur = parent

    for cand in candidates:
        if cand and os.path.isfile(cand):
            return os.path.normpath(cand)
    return None


def _read_maybe_gzip(path: str) -> bytes:
    """Đọc tệp thuần hoặc tự giải nén `.gz` trong RAM (hỗ trợ đường dẫn tiếng Việt/khoảng trắng qua `open`)."""
    with open(path, "rb") as f:
        raw = f.read()
    if path.lower().endswith(".gz") or raw[:2] == b"\x1f\x8b":
        return gzip.decompress(raw)
    return raw


def _find_aux_file(model_dir: str, plain_name: str, gz_name: str, extra_dirs: Iterable[str] = ()) -> str | None:
    """Tìm tệp phụ trợ (Silero VAD / TinyLID) trong thư mục model, các thư mục cha hoặc fallback toàn cục."""
    search_dirs: list[str] = []
    if model_dir:
        norm = os.path.normpath(clean_unicode_path(model_dir))
        search_dirs.append(norm)
        cur = norm
        for _ in range(3):
            parent = os.path.dirname(cur)
            if not parent or parent == cur:
                break
            search_dirs.append(parent)
            search_dirs.append(os.path.join(parent, "vad", "silerovad"))
            cur = parent
    search_dirs.extend(extra_dirs)

    seen: set[str] = set()
    for d in search_dirs:
        if not d:
            continue
        key = os.path.normcase(os.path.abspath(d))
        if key in seen:
            continue
        seen.add(key)
        for fname in (plain_name, gz_name):
            cand = os.path.join(d, fname)
            if os.path.isfile(cand):
                return cand
    return None


def _is_pure_punctuation(text: str) -> bool:
    s = (text or "").strip()
    if not s:
        return False
    return all(unicodedata.category(ch) in _PUNCT_ONLY_CATS for ch in s)


def _piece_words_to_segment(raw_words: list[dict[str, Any]]) -> TranscriptionSegment | None:
    """Chuyển danh sách JSON word của `tinyasr_file_next` thành `TranscriptionSegment` có `Word` chuẩn."""
    if not raw_words:
        return None
    text_parts: list[str] = []
    word_timings: list[Word] = []

    for item in raw_words:
        if not isinstance(item, dict):
            continue
        tok = str(item.get("text") or "")
        # Bỏ các token xuống dòng thuần của tinypar nếu có
        stripped = tok.strip()
        if not stripped:
            continue
        join = bool(item.get("join", False))
        try:
            start = max(0.0, float(item.get("start", 0.0)))
            end = max(start, float(item.get("end", start)))
        except (TypeError, ValueError):
            start, end = 0.0, 0.0

        # Ghép chuỗi hiển thị đúng khoảng trắng theo cờ `join`
        if not text_parts:
            text_parts.append(stripped)
        elif join or _is_pure_punctuation(stripped):
            text_parts.append(stripped)
        else:
            text_parts.append(" " + stripped)

        # Nếu là dấu câu rời gắn vào từ trước, gộp luôn vào Word trước để đồng bộ chuẩn Whisper
        if word_timings and _is_pure_punctuation(stripped):
            prev = word_timings[-1]
            word_timings[-1] = Word(
                word=prev.word + stripped,
                start=prev.start,
                end=max(prev.end, end),
                probability=prev.probability,
            )
        else:
            if word_timings and start < word_timings[-1].start:
                start = word_timings[-1].start
                end = max(end, start)
            word_timings.append(
                Word(
                    word=stripped,
                    start=round(start, 3),
                    end=round(end, 3),
                    probability=1.0,
                )
            )

    full_text = "".join(text_parts).strip()
    if not full_text or not word_timings:
        return None
    seg_start = word_timings[0].start
    seg_end = max(seg_start, word_timings[-1].end)
    return TranscriptionSegment(
        start=round(seg_start, 3),
        end=round(seg_end, 3),
        text=full_text,
        words=word_timings,
        avg_logprob=None,
        no_speech_prob=0.0,
    )


def _match_pack_language(requested: str | None, supported_langs: list[str]) -> str | None:
    """Khớp mã ngôn ngữ người dùng chọn với danh sách mã ngôn ngữ mà gói `.tzf` hỗ trợ."""
    if not supported_langs:
        return None
    req = (requested or "").strip().lower()
    if not req or req == "auto":
        return None
    # 1. Khớp chính xác (không phân biệt hoa/thường)
    for code in supported_langs:
        if code.lower() == req:
            return code
    # 2. Khớp theo tiền tố ISO (vd 'zh-cn' -> 'zh', 'en-us' -> 'en', 'uz' -> 'uz-Latn')
    req_base = req.split("-", 1)[0].split("_", 1)[0]
    for code in supported_langs:
        c_low = code.lower()
        if c_low == req_base or c_low.split("-", 1)[0] == req_base:
            return code
    return None


class _TinyAsrCLib:
    """Bọc mỏng `ctypes.CDLL` cho `tinyasr.dll` (cả `tinyasr_*` và `tinylid_*`), nạp 1 lần dùng chung."""

    _cache_lock = threading.Lock()
    _instances: dict[str, "_TinyAsrCLib"] = {}

    @classmethod
    def get(cls, dll_path: str) -> "_TinyAsrCLib":
        key = os.path.normcase(os.path.abspath(dll_path))
        with cls._cache_lock:
            inst = cls._instances.get(key)
            if inst is None:
                inst = cls(dll_path)
                cls._instances[key] = inst
            return inst

    def __init__(self, dll_path: str) -> None:
        self.dll_path = dll_path
        lib = ctypes.CDLL(dll_path)
        self.lib = lib

        # --- tinyasr core ---
        lib.tinyasr_version.argtypes = []
        lib.tinyasr_version.restype = ctypes.c_uint32

        lib.tinyasr_load.argtypes = [
            ctypes.c_char_p, ctypes.c_size_t,
            ctypes.c_char_p, ctypes.c_size_t,
            ctypes.c_char_p, ctypes.c_size_t,
        ]
        lib.tinyasr_load.restype = ctypes.c_void_p

        lib.tinyasr_free.argtypes = [ctypes.c_void_p]
        lib.tinyasr_free.restype = None

        lib.tinyasr_lang_count.argtypes = [ctypes.c_void_p]
        lib.tinyasr_lang_count.restype = ctypes.c_uint32

        lib.tinyasr_lang.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        lib.tinyasr_lang.restype = ctypes.c_char_p

        lib.tinyasr_set_threads.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        lib.tinyasr_set_threads.restype = None

        # --- tinyasr file transcription ---
        lib.tinyasr_file_new.argtypes = [
            ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32,
            ctypes.c_char_p, ctypes.c_size_t,
        ]
        lib.tinyasr_file_new.restype = ctypes.c_void_p

        lib.tinyasr_file_set_context.argtypes = [
            ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_float,
        ]
        lib.tinyasr_file_set_context.restype = None

        lib.tinyasr_file_push.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(ctypes.c_float), ctypes.c_size_t,
        ]
        lib.tinyasr_file_push.restype = None

        lib.tinyasr_file_finish.argtypes = [ctypes.c_void_p]
        lib.tinyasr_file_finish.restype = None

        lib.tinyasr_file_next.argtypes = [ctypes.c_void_p]
        lib.tinyasr_file_next.restype = ctypes.c_char_p

        lib.tinyasr_file_progress.argtypes = [ctypes.c_void_p]
        lib.tinyasr_file_progress.restype = ctypes.c_float

        lib.tinyasr_file_free.argtypes = [ctypes.c_void_p]
        lib.tinyasr_file_free.restype = None

        # --- tinylid (optional) ---
        self.has_tinylid = hasattr(lib, "tinylid_load") and hasattr(lib, "tinylid_detect")
        if self.has_tinylid:
            lib.tinylid_load.argtypes = [ctypes.c_char_p, ctypes.c_size_t]
            lib.tinylid_load.restype = ctypes.c_void_p

            lib.tinylid_free.argtypes = [ctypes.c_void_p]
            lib.tinylid_free.restype = None

            lib.tinylid_set_threads.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
            lib.tinylid_set_threads.restype = None

            lib.tinylid_set_vad.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t]
            lib.tinylid_set_vad.restype = ctypes.c_int32

            lib.tinylid_detect.argtypes = [
                ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_float), ctypes.c_size_t,
                ctypes.c_char_p,
                ctypes.c_char_p, ctypes.c_size_t,
                ctypes.POINTER(ctypes.c_float),
            ]
            lib.tinylid_detect.restype = ctypes.c_int32


def _load_audio_16k(audio_input: Any) -> np.ndarray:
    """Chuyển đầu vào (np.ndarray 16kHz hoặc đường dẫn tệp media) sang mảng float32 1D liên tục [-1, 1]."""
    if isinstance(audio_input, np.ndarray):
        arr = np.asarray(audio_input, dtype=np.float32)
        if arr.ndim > 1:
            arr = arr.mean(axis=-1).astype(np.float32, copy=False)
        return np.ascontiguousarray(arr, dtype=np.float32)
    from src.processors.acoustic_aligner import AcousticAligner
    path_str = clean_unicode_path(str(audio_input))
    arr = AcousticAligner.load_audio_samples(path_str)
    if arr is None:
        raise RuntimeError(f"Không giải mã được âm thanh 16kHz từ '{path_str}'")
    return np.ascontiguousarray(arr, dtype=np.float32)


class TinyASREngine(BaseSpeechEngine):
    """
    Engine STT TinyASR (Telegram INT4 Zipformer) chạy thuần CPU SIMD qua `tinyasr.dll`.
    Hỗ trợ word-level timestamps bản địa, beam decoding, gợi ý từ khóa (`initial_prompt`),
    tự cắt cửa sổ trượt cho file dài (không cần VAD chunking ngoài) và nhận diện ngôn ngữ `tinylid` cho gói đa ngữ.
    """

    capabilities: EngineCapabilities = EngineCapabilities(
        provides_word_timestamps=True,
        supports_language_probe=False,
        supports_language_regions=False,
        needs_vad_chunking=False,
        supports_non_latin_words=True,
        supports_compute_type=False,
        supports_beam_decoding=True,
        supports_initial_prompt=True,
        supports_gpu_acceleration=False,
        always_uses_cpu_threads=True,
        runtime_label="TinyASR Rust INT4 (CPU SIMD)",
    )

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._clib: _TinyAsrCLib | None = None
        self._model_handle: int | None = None
        self._lid_handle: int | None = None
        self._loaded_dir: str | None = None
        self._loaded_threads: int = 0
        self._supported_langs: list[str] = []

    def _effective_threads(self, options: ProcessingOptions) -> int:
        req = int(getattr(options, "cpu_threads", 0) or 0)
        if req > 0:
            return max(1, min(req, 16))
        cores = os.cpu_count() or 4
        return max(1, min(cores // 2 or 1, 4))

    def _ensure_loaded(
        self,
        model_dir: str,
        threads: int,
        on_progress: Callable[[str, float | None], None] | None = None,
    ) -> None:
        norm_dir = os.path.normpath(clean_unicode_path(model_dir))
        if not norm_dir or not os.path.isdir(norm_dir):
            raise FileNotFoundError(f"Không tìm thấy thư mục model TinyASR: '{model_dir}'")

        if self._model_handle and self._loaded_dir == norm_dir:
            if self._clib and threads != self._loaded_threads:
                self._clib.lib.tinyasr_set_threads(self._model_handle, int(threads))
                self._loaded_threads = int(threads)
            return

        self._free_handles_locked()

        dll_path = resolve_tinyasr_dll(norm_dir)
        if not dll_path:
            raise RuntimeError(
                "Không tìm thấy runtime `tinyasr.dll` trong `src/_native/` hoặc thư mục model TinyASR."
            )

        asr_file = find_tinyasr_model_file(norm_dir)
        if not asr_file:
            raise FileNotFoundError(f"Không thấy tệp `.tzf` / `.tzf.gz` trong '{norm_dir}'")

        vad_file = _find_aux_file(norm_dir, TINYASR_VAD_FILE, TINYASR_VAD_GZ_FILE)
        if not vad_file:
            raise FileNotFoundError(
                f"Không thấy `{TINYASR_VAD_GZ_FILE}` hoặc `{TINYASR_VAD_FILE}` cần cho TinyASR trong '{norm_dir}'"
            )

        if on_progress:
            on_progress(f"Đang nạp TinyASR ({os.path.basename(asr_file)})...", 0.0)

        clib = _TinyAsrCLib.get(dll_path)
        asr_bytes = _read_maybe_gzip(asr_file)
        vad_bytes = _read_maybe_gzip(vad_file)
        err = ctypes.create_string_buffer(_ERR_BUF_SIZE)
        handle = clib.lib.tinyasr_load(
            asr_bytes, len(asr_bytes),
            vad_bytes, len(vad_bytes),
            err, len(err),
        )
        if not handle:
            msg = err.value.decode("utf-8", errors="replace").strip() or "Lỗi nạp model không xác định"
            raise RuntimeError(f"TinyASR không nạp được '{os.path.basename(asr_file)}': {msg}")

        clib.lib.tinyasr_set_threads(handle, int(threads))
        n_langs = int(clib.lib.tinyasr_lang_count(handle))
        langs = []
        for idx in range(n_langs):
            raw_code = clib.lib.tinyasr_lang(handle, idx)
            if raw_code:
                langs.append(raw_code.decode("utf-8", errors="replace"))

        lid_handle: int | None = None
        if len(langs) > 1 and clib.has_tinylid:
            lid_file = _find_aux_file(norm_dir, TINYASR_LID_FILE, TINYASR_LID_GZ_FILE)
            if lid_file:
                try:
                    lid_bytes = _read_maybe_gzip(lid_file)
                    lh = clib.lib.tinylid_load(lid_bytes, len(lid_bytes))
                    if lh:
                        clib.lib.tinylid_set_threads(lh, int(threads))
                        clib.lib.tinylid_set_vad(lh, vad_bytes, len(vad_bytes))
                        lid_handle = lh
                except Exception as ex:
                    logger.warning(f"[TinyASR] Không nạp được TinyLID ({ex}); dùng ngôn ngữ mặc định của gói.")

        self._clib = clib
        self._model_handle = int(handle)
        self._lid_handle = lid_handle
        self._loaded_dir = norm_dir
        self._loaded_threads = int(threads)
        self._supported_langs = langs
        logger.info(
            f"[TinyASR] Đã nạp '{os.path.basename(asr_file)}' "
            f"(v{clib.lib.tinyasr_version()}, langs={langs}, threads={threads}, tinylid={bool(lid_handle)})"
        )

    def _free_handles_locked(self) -> None:
        if self._clib:
            if self._lid_handle:
                try:
                    self._clib.lib.tinylid_free(self._lid_handle)
                except Exception:
                    pass
            if self._model_handle:
                try:
                    self._clib.lib.tinyasr_free(self._model_handle)
                except Exception:
                    pass
        self._lid_handle = None
        self._model_handle = None
        self._loaded_dir = None
        self._loaded_threads = 0
        self._supported_langs = []

    def _resolve_language(self, samples: np.ndarray, requested_lang: str | None) -> str:
        langs = self._supported_langs
        if not langs:
            raise RuntimeError("Gói model TinyASR không khai báo ngôn ngữ hợp lệ.")
        matched = _match_pack_language(requested_lang, langs)
        if matched:
            return matched
        if requested_lang and requested_lang.strip().lower() != "auto":
            logger.warning(
                f"[TinyASR] Gói hiện tại chỉ hỗ trợ {langs}, không có '{requested_lang}'; tự chọn ngôn ngữ phù hợp."
            )
        if len(langs) == 1:
            return langs[0]
        # Gói đa ngôn ngữ + Auto (hoặc không khớp): dùng TinyLID nếu có
        if self._lid_handle and self._clib and samples.size > 0:
            probe_n = min(samples.size, TINYASR_DEFAULT_SAMPLE_RATE * 60)
            cand_bytes = ",".join(langs).encode("utf-8")
            out_buf = ctypes.create_string_buffer(32)
            prob = ctypes.c_float(0.0)
            rc = self._clib.lib.tinylid_detect(
                self._lid_handle,
                samples.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
                int(probe_n),
                cand_bytes,
                out_buf,
                len(out_buf),
                ctypes.byref(prob),
            )
            if rc == 1:
                detected = out_buf.value.decode("utf-8", errors="replace").strip()
                if detected:
                    logger.info(f"[TinyASR] TinyLID nhận diện ngôn ngữ: '{detected}' (p={prob.value:.2f})")
                    return detected
        return langs[0]

    def transcribe(
        self,
        audio_path: Any,
        options: ProcessingOptions,
        on_progress: Callable[[str, float | None], None] | None = None,
        cancel_event: Any = None,
    ) -> tuple[Iterable[TranscriptionSegment], TranscriptionInfo]:
        if cancel_event and cancel_event.is_set():
            raise TranscriptionCancelled("Đã hủy quá trình giải mã.")

        samples = _load_audio_16k(audio_path)
        duration = round(len(samples) / float(TINYASR_DEFAULT_SAMPLE_RATE), 3)
        threads = self._effective_threads(options)

        with self._lock:
            self._ensure_loaded(options.model_size, threads, on_progress=on_progress)
            assert self._clib is not None and self._model_handle is not None
            lib = self._clib.lib
            lang = self._resolve_language(samples, getattr(options, "language_code", None))

            if samples.size == 0:
                return [], TranscriptionInfo(language=lang, duration=0.0)

            beam_val = int(getattr(getattr(options, "whisper", None), "beam_size", 0) or 0)
            beam = max(0, min(beam_val, 8))
            err = ctypes.create_string_buffer(_ERR_BUF_SIZE)
            f_handle = lib.tinyasr_file_new(
                self._model_handle,
                lang.encode("utf-8"),
                beam,
                err,
                len(err),
            )
            if not f_handle:
                msg = err.value.decode("utf-8", errors="replace").strip() or "Lỗi khởi tạo phiên giải mã"
                raise RuntimeError(f"TinyASR lỗi tạo phiên cho ngôn ngữ '{lang}': {msg}")

            segments: list[TranscriptionSegment] = []
            try:
                prompt = str(getattr(options, "custom_initial_prompt", "") or "").strip()
                if prompt:
                    lib.tinyasr_file_set_context(f_handle, None, None, prompt.encode("utf-8"), ctypes.c_float(0.0))

                def _drain_ready() -> None:
                    while True:
                        if cancel_event and cancel_event.is_set():
                            raise TranscriptionCancelled("Đã hủy quá trình giải mã.")
                        raw_ptr = lib.tinyasr_file_next(f_handle)
                        if not raw_ptr:
                            break
                        try:
                            parsed = json.loads(raw_ptr.decode("utf-8", errors="replace"))
                        except Exception as ex:
                            logger.warning(f"[TinyASR] Bỏ qua mảnh JSON không hợp lệ: {ex}")
                            continue
                        if isinstance(parsed, list):
                            seg = _piece_words_to_segment(parsed)
                            if seg is not None:
                                segments.append(seg)

                total = int(samples.size)
                offset = 0
                while offset < total:
                    if cancel_event and cancel_event.is_set():
                        raise TranscriptionCancelled("Đã hủy quá trình giải mã.")
                    end_idx = min(total, offset + _CHUNK_SAMPLES)
                    chunk = np.ascontiguousarray(samples[offset:end_idx], dtype=np.float32)
                    lib.tinyasr_file_push(
                        f_handle,
                        chunk.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
                        int(chunk.size),
                    )
                    _drain_ready()
                    offset = end_idx
                    if on_progress:
                        prog = float(lib.tinyasr_file_progress(f_handle))
                        ratio = prog if prog >= 0.0 else (offset / float(max(1, total)))
                        on_progress(f"TinyASR ({lang})...", min(0.95, max(0.0, ratio)))

                lib.tinyasr_file_finish(f_handle)
                _drain_ready()
                if on_progress:
                    on_progress(f"TinyASR ({lang}) hoàn tất", 1.0)
            finally:
                lib.tinyasr_file_free(f_handle)

        return segments, TranscriptionInfo(language=lang, duration=duration)

    def release(self) -> None:
        with self._lock:
            self._free_handles_locked()
