# -*- coding: utf-8 -*-
"""
Module Quản lý Ràng buộc & Quy chuẩn Cấu hình (Declarative Constraint & Rule Engine).
Đóng vai trò là Single Source of Truth (SSOT) cho toàn bộ giới hạn tham số, logic khóa mờ (grayout),
ẩn/hiện, và cơ chế tự động điều chỉnh tham số tương thích cho Speech-To-Text Whisper.
"""

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple


DEVICE_OPTIONS: Dict[str, str] = {
    "Tự động": "auto",
    "NVIDIA GPU": "cuda",
    "CPU": "cpu"
}

GPU_COMPUTE_OPTIONS: List[str] = ["float16", "int8_float16", "bfloat16", "int8", "float32"]
CPU_COMPUTE_OPTIONS: List[str] = ["int8", "int16", "float32"]

DEFAULT_GPU_COMPUTE = "float16"
DEFAULT_CPU_COMPUTE = "int8"

CAPITALIZATION_MODES: Dict[str, str] = {
    "Mặc định": "none",
    "Viết hoa đầu dòng": "first_letter",
    "Viết hoa từng từ": "each_word",
    "Viết hoa toàn bộ": "all_caps"
}

SUBTITLE_FORMATS: Tuple[str, ...] = ("srt", "vtt")
TEXT_ONLY_FORMATS: Tuple[str, ...] = ("txt", "json")

SYSTEM_DEFAULT_PRESETS: Dict[str, Dict[str, Any]] = {}


@dataclass(frozen=True)
class ParamBoundary:
    min_val: float | int
    max_val: float | int
    step: float | int
    default_val: float | int
    unit: str = ""
    description: str = ""


@dataclass(frozen=True)
class UIConstraintBundle:
    compute_options: List[str]
    default_compute: str
    show_cpu_threads: bool
    cpu_threads_enabled: bool
    cpu_threads_tooltip: str

    show_punct_split: bool
    show_pause_ms: bool
    show_max_words: bool
    show_max_lines: bool
    pause_ms_enabled: bool
    pause_ms_tooltip: str
    punct_split_enabled: bool
    punct_split_tooltip: str

    without_ts_enabled: bool
    without_ts_forced: Optional[bool]
    without_ts_tooltip: str
    offsets_enabled: bool
    offsets_tooltip: str

    vad_silence_enabled: bool
    vad_silence_tooltip: str
    hallucination_enabled: bool
    hallucination_forced_val: Optional[float]
    hallucination_tooltip: str

    temperature_enabled: bool
    temperature_tooltip: str

    # Nhớ ngữ cảnh câu trước chỉ an toàn khi có dự phòng nhiệt độ: faster-whisper chỉ xóa ngữ cảnh khi thử lại ở
    # nhiệt độ cao, không có dự phòng thì 1 cửa sổ lặp kéo lặp tới hết file (IMG_3736, 2026-11-30)
    condition_prev_enabled: bool = True
    condition_prev_tooltip: str = "Sử dụng kết quả câu trước làm ngữ cảnh hỗ trợ câu tiếp theo"


PARAM_BOUNDARIES: Dict[str, ParamBoundary] = {
    "cpu_threads": ParamBoundary(min_val=1, max_val=64, step=1, default_val=8, unit="threads", description="Số luồng CPU tham gia xử lý tính toán"),
    "pause_ms": ParamBoundary(min_val=10, max_val=2000, step=50, default_val=50, unit="ms", description="Khoảng dừng im lặng tối thiểu để ngắt câu"),
    "max_words": ParamBoundary(min_val=1, max_val=60, step=1, default_val=15, unit="từ", description="Số từ tối đa cho mỗi khối phụ đề"),
    "max_lines": ParamBoundary(min_val=1, max_val=10, step=1, default_val=2, unit="dòng", description="Số dòng hiển thị tối đa trong 1 phụ đề"),
    "off_start": ParamBoundary(min_val=-5.0, max_val=5.0, step=0.05, default_val=0.0, unit="giây", description="Độ lệch thời gian bắt đầu khối"),
    "off_end": ParamBoundary(min_val=-5.0, max_val=5.0, step=0.05, default_val=0.0, unit="giây", description="Độ lệch thời gian kết thúc khối"),
    "beam_size": ParamBoundary(min_val=1, max_val=10, step=1, default_val=5, unit="", description="Độ rộng rẽ nhánh tìm kiếm tối ưu ASR"),
    "temperature": ParamBoundary(min_val=0.0, max_val=1.0, step=0.05, default_val=0.0, unit="", description="Nhiệt độ giải mã Softmax ngẫu nhiên"),
    "hallucination": ParamBoundary(min_val=0.0, max_val=5.0, step=0.1, default_val=2.0, unit="giây", description="Ngưỡng im lặng phát hiện và triệt tiêu ảo giác (Khuyên dùng 2.0s)"),
    # 1.0 = không phạt (mặc định faster-whisper). 1.2 phạt cả âm tiết lặp tự nhiên của tiếng Việt ("những", "người"...)
    # khiến model nhảy cóc qua cả đoạn có lời: PV_06 chỉ nhận 7.5s/34s; đo 9 clip PV: 1.0 nhận thêm 16% lời mà lại ít lặp
    # hơn. Chống lặp vòng đã có no_repeat_ngram_size=3
    "repetition_penalty": ParamBoundary(min_val=1.0, max_val=2.0, step=0.05, default_val=1.0, unit="", description="Hệ số phạt chống lặp từ (Khuyên dùng 1.0: tiếng Việt lặp âm tiết tự nhiên, phạt sẽ mất lời)"),
    "ngram": ParamBoundary(min_val=0, max_val=10, step=1, default_val=3, unit="ngrams", description="Cấm lặp lại các cụm N-gram (Khuyên dùng 3)"),
    "vad_silence": ParamBoundary(min_val=50, max_val=5000, step=50, default_val=120, unit="ms", description="Thời lượng im lặng tối thiểu của bộ lọc giọng nói VAD"),
}


def _sync_boundary_defaults() -> None:
    """Giá trị khởi tạo của ô nhập lấy từ ProcessingOptions (nguồn mặc định duy nhất) thay vì viết cứng lần 2."""
    import dataclasses
    from src.core.types import ProcessingOptions
    from src.core.utils import physical_cpu_cores
    d = ProcessingOptions()
    common = {
        "pause_ms": "line_break_pause_duration_ms", "max_words": "max_words", "max_lines": "max_lines",
        "off_start": "timestamp_offset_start", "off_end": "timestamp_offset_end",
        "vad_silence": "min_silence_duration_ms",
    }
    whisper = {
        "beam_size": "beam_size", "temperature": "temperature", "hallucination": "hallucination_silence_threshold",
        "repetition_penalty": "repetition_penalty", "ngram": "no_repeat_ngram_size",
    }
    for source, fields in ((d, common), (d.whisper, whisper)):
        for key, field in fields.items():
            PARAM_BOUNDARIES[key] = dataclasses.replace(PARAM_BOUNDARIES[key], default_val=getattr(source, field))
    # Ô số luồng không hiện được 0 (= tự động): khởi tạo bằng đúng số nhân thật mà 0 sẽ chọn
    PARAM_BOUNDARIES["cpu_threads"] = dataclasses.replace(PARAM_BOUNDARIES["cpu_threads"], default_val=physical_cpu_cores())


_sync_boundary_defaults()


class WhisperConstraintEngine:
    @staticmethod
    def get_boundary(param_name: str) -> ParamBoundary:
        if param_name not in PARAM_BOUNDARIES:
            raise KeyError(f"Tham số '{param_name}' không tồn tại trong Registry ranh giới hệ thống.")
        return PARAM_BOUNDARIES[param_name]

    @classmethod
    def evaluate_device_policy(
        cls,
        device_label: str,
        is_cuda_available: bool,
        current_compute: str = ""
    ) -> Tuple[List[str], str, bool, str]:
        device_code = DEVICE_OPTIONS.get(device_label, "auto")
        is_cuda_effective = (device_code in ("cuda", "auto")) and is_cuda_available

        if is_cuda_effective:
            valid_computes = GPU_COMPUTE_OPTIONS
            default_compute = current_compute if current_compute in valid_computes else DEFAULT_GPU_COMPUTE
            show_cpu_threads = False
            threads_tooltip = "Đang vận hành trên kiến trúc GPU CUDA song song cao tốc."
        else:
            valid_computes = CPU_COMPUTE_OPTIONS
            default_compute = current_compute if current_compute in valid_computes else DEFAULT_CPU_COMPUTE
            show_cpu_threads = True
            threads_tooltip = "Số luồng CPU tính toán đồng thời cho CTranslate2."

        return valid_computes, default_compute, show_cpu_threads, threads_tooltip

    @classmethod
    def evaluate_full_constraints(
        cls,
        device_label: str,
        is_cuda_available: bool,
        break_mode_label: str,
        checked_formats: List[str],
        is_vad_active: bool,
        is_temp_fallback_active: bool,
        is_without_ts_checked: bool,
        current_compute: str = ""
    ) -> UIConstraintBundle:
        computes, def_compute, show_threads, threads_tip = cls.evaluate_device_policy(
            device_label, is_cuda_available, current_compute
        )

        # Master Subtitle SRT luôn kích hoạt tính toán mốc thời gian
        without_ts_enabled = False
        without_ts_forced = False
        without_ts_tip = "Bắt buộc bật mốc thời gian chuẩn Master Subtitle Track (SRT)."

        if is_temp_fallback_active:
            temp_enabled = False
            temp_tip = "Nhiệt độ được điều khiển lũy tiến tự động khi đoạn khó / bị lặp (0.0 -> 0.2 -> ... -> 1.0)."
        else:
            temp_enabled = True
            temp_tip = "Nhiệt độ giải mã cố định theo giá trị do bạn thiết lập."

        return UIConstraintBundle(
            compute_options=computes,
            default_compute=def_compute,
            show_cpu_threads=show_threads,
            cpu_threads_enabled=show_threads,
            cpu_threads_tooltip=threads_tip,
            show_punct_split=True,
            show_pause_ms=True,
            show_max_words=True,
            show_max_lines=True,
            pause_ms_enabled=True,
            pause_ms_tooltip="Khoảng lặng giữa các từ để ngắt câu.",
            punct_split_enabled=True,
            punct_split_tooltip="Tự động ngắt khối theo dấu chấm, phẩy, hỏi, than.",
            without_ts_enabled=without_ts_enabled,
            without_ts_forced=without_ts_forced,
            without_ts_tooltip=without_ts_tip,
            offsets_enabled=True,
            offsets_tooltip="Tinh chỉnh mốc thời gian bắt đầu và kết thúc phụ đề.",
            vad_silence_enabled=is_vad_active,
            vad_silence_tooltip="Khoảng lặng tối thiểu giữa các lời thoại khi VAD hậu kiểm (VAD không cắt audio trước khi nhận dạng).",
            hallucination_enabled=True,
            hallucination_forced_val=None,
            hallucination_tooltip="Ngưỡng thời gian im lặng để triệt tiêu ảo giác Whisper (Khuyên dùng 2.0s).",
            temperature_enabled=temp_enabled,
            temperature_tooltip=temp_tip,
            condition_prev_enabled=is_temp_fallback_active,
            condition_prev_tooltip=(
                "Sử dụng kết quả câu trước làm ngữ cảnh hỗ trợ câu tiếp theo"
                if is_temp_fallback_active else
                "Cần bật 'Dự phòng nhiệt độ': không có dự phòng thì 1 đoạn ảo giác sẽ lặp lan tới hết file."
            ),
        )
