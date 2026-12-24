# -*- coding: utf-8 -*-
import os
import gc
from abc import ABC, abstractmethod
from functools import lru_cache
from typing import Callable, Iterable, Any

try:
    import ctranslate2  # pyright: ignore[reportMissingImports]
except Exception:
    ctranslate2 = None

from src.core.types import (
    ProcessingOptions,
    TranscriptionSegment,
    TranscriptionInfo
)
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


class BaseSpeechEngine(ABC):
    """
    Giao kèo trừu tượng cho mọi Speech-to-Text Engine mà SubtitleService điều phối (đăng ký ở model_manager.ENGINE_SPECS).

    - `options.model_size` là đường dẫn thư mục model. Trường nào engine không hỗ trợ (beam_size, temperature...) thì bỏ qua.
    - Segment tính bằng giây trên audio đưa vào. `words`, `no_speech_prob`, `avg_logprob` để None nếu model không có:
      forced alignment (MMS) tự dựng mốc từng từ từ `text`.
    - `transcribe` phải ném TranscriptionCancelled khi cancel_event được đặt, không trả kết quả dở dang.
    - Thư viện nặng thì import trong hàm nạp model, không import ở đầu tệp (giữ app mở nhanh).
    """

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
