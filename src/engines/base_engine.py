# -*- coding: utf-8 -*-
import os
import gc
import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass
from functools import lru_cache
from typing import Callable, Iterable, Any, Sequence

try:
    import ctranslate2  # pyright: ignore[reportMissingImports]
except Exception:
    ctranslate2 = None

from src.core.types import (
    ProcessingOptions,
    TranscriptionSegment,
    TranscriptionInfo
)
from src.core.utils import clean_unicode_path
from src.core.config_rules import (
    CPU_COMPUTE_OPTIONS,
    GPU_COMPUTE_OPTIONS,
    DEFAULT_CPU_COMPUTE as DEFAULT_CPU_COMPUTE_TYPE,
    DEFAULT_GPU_COMPUTE as DEFAULT_GPU_COMPUTE_TYPE,
)

# Cùng nguồn với danh sách UI hiển thị (config_rules) để UI và engine không lệch nhau
CPU_COMPUTE_TYPES = set(CPU_COMPUTE_OPTIONS)
GPU_COMPUTE_TYPES = set(GPU_COMPUTE_OPTIONS)
MODEL_MARKER_FILE = "model.bin"


class TranscriptionCancelled(Exception):
    """Người dùng hủy giữa chừng: kết quả dở dang không được coi là thành công (tránh ghi đè phụ đề cũ)."""


@dataclass(frozen=True)
class EngineCapabilities:
    """Khai báo năng lực của một STT engine để tầng điều phối và UI tự động thích ứng."""
    provides_word_timestamps: bool = False
    supports_language_probe: bool = False
    supports_language_regions: bool = False
    needs_vad_chunking: bool = False
    supports_non_latin_words: bool = True
    supports_compute_type: bool = False
    supports_beam_decoding: bool = False
    supports_initial_prompt: bool = False
    supports_gpu_acceleration: bool = True
    always_uses_cpu_threads: bool = False
    runtime_label: str = ""


class BaseSpeechEngine(ABC):
    """
    Giao kèo trừu tượng cho mọi Speech-to-Text Engine mà SubtitleService điều phối (đăng ký ở model_manager.ENGINE_SPECS).

    - `options.model_size` là đường dẫn thư mục model. `options.whisper` là của riêng Whisper, engine khác bỏ qua.
    - Segment tính bằng giây trên audio đưa vào. `words`, `no_speech_prob`, `avg_logprob` để None nếu model không có:
      forced alignment (MMS) tự dựng mốc từng từ từ `text`.
    - `transcribe` phải ném TranscriptionCancelled khi cancel_event được đặt, không trả kết quả dở dang.
    - Thư viện nặng thì import trong hàm nạp model, không import ở đầu tệp (giữ app mở nhanh).
    """

    capabilities: EngineCapabilities = EngineCapabilities()

    @abstractmethod
    def transcribe(
        self,
        audio_path: Any,
        options: ProcessingOptions,
        on_progress: Callable[[str, float | None], None] | None = None,
        cancel_event: Any = None,
    ) -> tuple[Iterable[TranscriptionSegment], TranscriptionInfo]:
        """Thực thi trích xuất âm thanh."""

    @abstractmethod
    def release(self) -> None:
        """Giải phóng model khỏi RAM/VRAM."""

    def detect_language_regions(
        self,
        audio_samples: Any,
        options: ProcessingOptions,
        on_progress: Callable[[str, float | None], None] | None = None,
        cancel_event: Any = None,
    ) -> list[tuple[int, int, str]]:
        """Tùy chọn: dùng VAD + detect_language phân vùng ngôn ngữ [(start_ms, end_ms, lang)]."""
        return []

    def probe_languages(
        self,
        audio_samples: Any,
        options: ProcessingOptions,
        on_progress: Callable[[str, float | None], None] | None = None,
        cancel_event: Any = None,
        span_sec: tuple[float, float] | None = None,
        max_windows: int = 6,
        should_stop: Callable[[list], bool] | None = None,
    ) -> list[tuple[float, float, str | None, float]]:
        """Tùy chọn: dò nhanh ngôn ngữ ở vài cửa sổ rải đều [(start_sec, end_sec, lang, prob)]; rỗng = không hỗ trợ."""
        return []


class BaseCTranslate2Engine(BaseSpeechEngine):
    """Phần dùng chung cho các engine chạy trên CTranslate2: chọn phần cứng, kiểm tra model, giữ model trong bộ nhớ."""

    def __init__(self):
        self._model: Any = None
        self._last_config: tuple | None = None

    @staticmethod
    def validate_model_path(model_path: str) -> str:
        if not model_path or not os.path.isdir(model_path):
            raise FileNotFoundError(f"Đường dẫn model không hợp lệ: '{model_path}'")
        if not os.path.isfile(os.path.join(model_path, MODEL_MARKER_FILE)):
            raise FileNotFoundError(f"Không tìm thấy file lõi '{MODEL_MARKER_FILE}' tại: '{model_path}'")
        return model_path

    @staticmethod
    @lru_cache(maxsize=1)
    def is_cuda_available() -> bool:
        """Kiểm tra GPU CUDA. Cache vì số GPU không đổi trong phiên mà UI gọi hàm này ở nhiều nơi."""
        if ctranslate2 is None:
            return False
        try:
            return ctranslate2.get_cuda_device_count() > 0
        except Exception:
            return False

    def configure_hardware_runtime(self, device: str, compute_type: str) -> tuple[str, str]:
        """Chuẩn hóa yêu cầu thiết bị/compute type thành cấu hình chạy được trên máy hiện tại."""
        requested_device = (device or "auto").strip().lower()
        requested_compute = (compute_type or "auto").strip().lower()

        use_cuda = requested_device != "cpu" and self.is_cuda_available()
        if use_cuda:
            target_compute = requested_compute if requested_compute in GPU_COMPUTE_TYPES else DEFAULT_GPU_COMPUTE_TYPE
            return "cuda", target_compute

        target_compute = requested_compute if requested_compute in CPU_COMPUTE_TYPES else DEFAULT_CPU_COMPUTE_TYPE
        return "cpu", target_compute

    def release(self) -> None:
        """Giải phóng VRAM/RAM và reset cache cấu hình để lần sau nạp lại model."""
        if self._model is not None:
            self._model = None
            gc.collect()
        self._last_config = None


class BaseOnnxEngine(BaseSpeechEngine):
    """Phần dùng chung cho các STT engine chạy trên ONNX Runtime (nhẹ, tối ưu CPU)."""

    def __init__(self):
        self._lock = threading.RLock()
        self._session: Any = None
        self._loaded_dir: str = ""

    @staticmethod
    def validate_model_files(model_dir: str, required_files: Sequence[str]) -> str:
        """Kiểm tra thư mục model ONNX tồn tại và đủ các tệp bắt buộc (hỗ trợ Unicode/khoảng trắng)."""
        norm_dir = os.path.normpath(clean_unicode_path(model_dir)) if model_dir else ""
        if not norm_dir or not os.path.isdir(norm_dir):
            raise FileNotFoundError(f"Đường dẫn model ONNX không hợp lệ: '{model_dir}'")
        missing = [f for f in required_files if not os.path.isfile(os.path.join(norm_dir, f))]
        if missing:
            raise FileNotFoundError(f"Thiếu tệp model ONNX ({', '.join(missing)}) tại: '{norm_dir}'")
        return norm_dir

    def release(self) -> None:
        """Giải phóng session ONNX và dọn bộ nhớ."""
        with self._lock:
            if self._session is not None:
                self._session = None
                gc.collect()
            self._loaded_dir = ""


class BaseVadEngine(ABC):
    """Giao kèo trừu tượng cho mọi module Voice Activity Detection (VAD) cắm-rút."""

    @abstractmethod
    def detect_speech_timestamps(
        self,
        audio_f32: Any,
        threshold: float = 0.40,
        min_silence_duration_ms: int = 500,
        speech_pad_ms: int = 300,
        min_speech_duration_ms: int = 200,
        smooth_window_size: int = 5,
        model_dir: str | None = None,
        on_progress: Callable[[str, float | None], None] | None = None,
    ) -> list[tuple[float, float]]:
        """Phát hiện danh sách đoạn thoại [(start_sec, end_sec), ...] trên PCM float32 16kHz."""

    @abstractmethod
    def release(self) -> None:
        """Giải phóng tài nguyên model VAD."""


class BaseForcedAligner(ABC):
    """Giao kèo trừu tượng cho mọi module căn chỉnh mốc từ (Forced Alignment)."""

    @classmethod
    def supports_language_code(cls, language: str | None) -> bool:
        """Kiểm tra nhanh theo mã ngôn ngữ trước khi cần nạp/tải model."""
        return True

    def supports_language(self, language: str | None, text: str = "") -> bool:
        """Kiểm tra xem aligner có hỗ trợ ngôn ngữ/văn bản này không."""
        if not self.supports_language_code(language):
            return False
        if text:
            return self.is_alignable_text(text)
        return True

    def is_alignable_text(self, text: str) -> bool:
        """True nếu đoạn văn bản phù hợp để căn chỉnh bằng aligner này."""
        return bool(text and text.strip())

    @abstractmethod
    def align_segments(self, audio_16k: Any, segments: list[Any]) -> list[Any]:
        """Căn chỉnh mốc từng từ cho danh sách TranscriptionSegment."""

    @abstractmethod
    def align_blocks(self, audio_16k: Any, blocks: list[Any]) -> list[Any]:
        """Căn chỉnh mốc từng từ cho danh sách SubtitleBlock."""

    def release(self) -> None:
        """Giải phóng session/cache của aligner (tùy chọn)."""
        return None
