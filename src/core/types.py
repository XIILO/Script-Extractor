# -*- coding: utf-8 -*-
import os
import re
import math
import unicodedata
from dataclasses import dataclass, field, fields
from typing import Any
from src.core.utils import AppEnvironment

# --- CÁC HẰNG SỐ CẤU HÌNH ---
LANGUAGES = {
    "Tự động nhận diện": None,
    "Tiếng Việt": "vi",
    "Tiếng Anh": "en",
    "Tiếng Trung Giản thể": "zh",
    "Tiếng Trung Phồn thể": "zh",
    "Tiếng Nhật": "ja",
    "Tiếng Hàn": "ko",
    "Tiếng Pháp": "fr",
    "Tiếng Đức": "de",
}

BREAK_MODES = {
    "Ngắt tự nhiên": "natural",
    "Ngắt cố định": "fixed",
}

PUNCTUATION_SPLIT_MODES = {
    "Bật": True,
    "Tắt": False,
}

CONNECT_MODES = {
    "Chia nhỏ theo tệp": False,
    "Nối tất cả thành một": True,
}

FORMATS = ["srt", "vtt", "txt", "json"]

VAD_MODELS = {
    "Bộ lọc giọng nói AI (Tiêu chuẩn)": "firered",
    "Silero VAD v5 (Siêu nhẹ CPU)": "silero",
}

PUNCTUATION_PROMPT_MAP = {
    "vi": "Xin chào quý khán giả, đây là nội dung thuyết minh và trao đổi với phát âm chuẩn xác, dấu câu rõ ràng, ngữ pháp hoàn chỉnh.",
    "en": "Welcome to this recording. The following speech is clearly enunciated with precise punctuation, capitalization, and proper sentence boundaries.",
    "zh": "欢迎收听本次录音。文本转录标点符号规范，句子边界清晰，词汇准确。",
    "ja": "こんにちは。正確な発音、適切な句読点、自然な文脈を保った高精度の文字起こしです。",
    "ko": "안녕하세요. 정확한 발음과 문맥에 맞는 문장 부호가 포함된 표준 전사본입니다.",
}
PUNCTUATION_PROMPT_DEFAULT = "Văn bản sau đây được phát âm rõ ràng, chuẩn ngữ pháp, đầy đủ dấu câu và ngữ nghĩa."

NO_SPACE_LANGUAGES = {"zh", "ja"}
NATURAL_PUNCTUATIONS = {'.', ',', '?', '!', '。', '，', '？', '！', ';', ':', '…'}

# Khối metadata do SubtitleService chèn đầu file ("Audio <tên>\nPath: ...")
_METADATA_HEADER_RE = re.compile(r'^Audio\s+[^\r\n]+\r?\nPath:\s*', re.IGNORECASE)


# --- CÁC LỚP DỮ LIỆU (DATACLASSES) ---
@dataclass(frozen=True)
class RuntimePaths:
    base_dir: str
    model_dir: str

    @classmethod
    def detect(cls) -> "RuntimePaths":
        """Thư mục model: custom_models_dir trong System Settings nếu tồn tại, ngược lại <app>/models."""
        from src.core.system_settings import SystemSettingsManager  # import muộn: system_settings phụ thuộc utils, tránh vòng
        base_dir = AppEnvironment.get_base_dir()
        custom_dir = (SystemSettingsManager().settings.custom_models_dir or "").strip()
        model_dir = custom_dir if custom_dir and os.path.isdir(custom_dir) else os.path.join(base_dir, "models")
        return cls(base_dir=base_dir, model_dir=model_dir)


# Mã ngôn ngữ đặc biệt đánh dấu trên clip/vùng:
# - LANGUAGE_MULTI: faster-whisper multilingual=True (nhận diện ngôn ngữ lại cho từng đoạn ~30s)
# - LANGUAGE_AUTO_VAD: dùng VAD tách đoạn thoại + Whisper detect_language() từng đoạn rồi gom vùng
LANGUAGE_MULTI = "multi"
LANGUAGE_AUTO_VAD = "auto_vad"

# Danh sách lựa chọn ngôn ngữ cho bảng Cài đặt chung (giữ nguyên LANGUAGES cho menu vùng/clip để không lẫn mã đặc biệt)
WHISPER_LANGUAGE_OPTIONS = {
    "Tự động nhận diện": None,
    "Tự động đa ngôn ngữ (Phân vùng thoại)": LANGUAGE_AUTO_VAD,
    "Tự động đa ngôn ngữ (Quét từng đoạn 30s)": LANGUAGE_MULTI,
    **{k: v for k, v in LANGUAGES.items() if v is not None},
}


@dataclass(frozen=True)
class WhisperOptions:
    """Tham số giải mã chỉ Whisper hiểu. Chỉ WhisperEngine đọc; engine khác có nhóm tham số riêng thì khai báo tương tự."""
    punctuation_enhanced: bool = True
    beam_size: int = 5
    best_of: int = 5
    temperature: float = 0.0
    temperature_fallback: bool = True
    hallucination_silence_threshold: float | None = 2.0

    # Thiết lập an toàn mặc định: Tắt condition_on_previous_text để triệt tiêu lây nhiễm ảo giác giữa các window
    condition_on_previous_text: bool = False
    prompt_reset_on_temperature: float = 0.5
    repetition_penalty: float = 1.0
    no_repeat_ngram_size: int = 3
    compression_ratio_threshold: float | None = 2.4
    log_prob_threshold: float | None = -1.0
    no_speech_threshold: float | None = 0.6
    without_timestamps: bool = False
    suppress_blank: bool = True
    suppress_tokens: list[int] | str | None = field(default_factory=lambda: [-1])

    @classmethod
    def from_dict(cls, data: dict) -> "WhisperOptions":
        """Lấy các khóa của Whisper trong cấu hình phẳng, bỏ qua khóa lạ."""
        valid_fields = {f.name for f in fields(cls)}
        clean_data = {k: v for k, v in data.items() if k in valid_fields}
        if clean_data.get("hallucination_silence_threshold") is not None:
            try:
                clean_data["hallucination_silence_threshold"] = float(clean_data["hallucination_silence_threshold"])
            except (ValueError, TypeError):
                clean_data["hallucination_silence_threshold"] = 2.0
        return cls(**clean_data)

    def __post_init__(self):
        if self.hallucination_silence_threshold is not None:
            object.__setattr__(self, 'hallucination_silence_threshold', float(self.hallucination_silence_threshold))


@dataclass(frozen=True)
class ProcessingOptions:
    multilingual: bool = False  # faster-whisper multilingual: dò ngôn ngữ lại cho từng đoạn thay vì 1 lần đầu file
    auto_vad_language: bool = False  # Dùng VAD tách đoạn thoại + detect_language() để tự gom vùng ngôn ngữ
    break_mode: str = "natural"
    connect_outputs: bool = False
    language_code: str | None = None
    output_format: str = "srt"
    max_words: int = 15
    max_lines: int = 2
    model_label: str = ""
    model_size: str = ""
    device: str = "auto"  # auto = GPU nếu có, không thì CPU (engine tự hạ cấp)
    
    timestamp_offset_start: float = 0.0
    # Giữ đuôi phụ đề thêm 2000ms (2s) sau từ cuối: đủ thời gian đọc, vẫn không chồng khối sau (chunker tự kẹp)
    timestamp_offset_end: float = 2.0

    min_silence_duration_ms: int = 120
    speech_pad_ms: int = 300
    vad_threshold: float = 0.50
    custom_initial_prompt: str = ""  # Từ khóa gợi ý người dùng nhập; engine nào không nhận gợi ý thì bỏ qua
    capitalize_first_letter: bool = False
    capitalize_each_word: bool = False
    uppercase_all: bool = False

    natural_break_use_punctuation: bool = True
    compute_type: str = "int8"
    cpu_threads: int = 0  # 0 = số nhân CPU thật (src.core.utils.physical_cpu_cores)
    word_timestamps: bool = True
    min_pause_duration: float = 0.0
    line_break_pause_duration_ms: int = 50
    vad_filter: bool = False
    vad_model: str = "firered"
    add_metadata: bool = False
    audio_normalization: bool = False
    forced_alignment: bool = True
    stt_api_provider: str = ""
    stt_api_base_url: str = ""
    stt_api_model: str = ""
    stt_api_key: str = ""

    whisper: WhisperOptions = field(default_factory=WhisperOptions)

    @classmethod
    def from_dict(cls, data: dict) -> "ProcessingOptions":
        clean_data = dict(data)

        if clean_data.get("language_code") == LANGUAGE_AUTO_VAD:
            clean_data["language_code"] = None
            clean_data["auto_vad_language"] = True
            clean_data["multilingual"] = False
        elif clean_data.get("language_code") == LANGUAGE_MULTI:
            clean_data["language_code"] = None
            clean_data["multilingual"] = True
            clean_data["auto_vad_language"] = False

        if "line_break_pause_duration_ms" in clean_data and "min_pause_duration" not in clean_data:
            clean_data["min_pause_duration"] = clean_data["line_break_pause_duration_ms"] / 1000.0

        if "vad_min_silence_duration_ms" in clean_data:
            clean_data["min_silence_duration_ms"] = clean_data["vad_min_silence_duration_ms"]

        # Preset/cài đặt lưu phẳng (mọi khóa cùng cấp): tách phần của Whisper ở đây để tệp cũ vẫn đọc được
        valid_fields = {f.name for f in fields(cls)} - {"whisper"}
        filtered_data = {k: v for k, v in clean_data.items() if k in valid_fields}
        return cls(**filtered_data, whisper=WhisperOptions.from_dict(clean_data))


@dataclass(frozen=True)
class TranscriptionInfo:
    language: str | None
    duration: float


@dataclass(frozen=True)
class Word:
    start: float
    end: float
    word: str
    probability: float | None = None


def shift_words(words: list | None, offset_sec: float, speed: float = 1.0) -> list[Word] | None:
    """
    Dời mốc từng từ cùng khối khi đổi hệ giờ (giờ trong clip -> giờ timeline). Chấp nhận Word hoặc dict.
    speed: tốc độ clip trên timeline phi tuyến (giờ timeline = giờ trong clip / speed + offset).
    """
    if not words:
        return words
    result = []
    for w in words:
        if isinstance(w, dict):
            w = Word(**w)
        result.append(Word(
            start=round(w.start / speed + offset_sec, 3),
            end=round(w.end / speed + offset_sec, 3),
            word=w.word,
            probability=getattr(w, "probability", None),
        ))
    return result


@dataclass(frozen=True)
class TranscriptionSegment:
    start: float
    end: float
    text: str
    words: list[Word] | None = None
    # Độ tự tin của chính Whisper cho segment (None = không có, vd segment dựng lại): dùng làm bằng chứng thứ 2
    # khi hậu kiểm VAD, để VAD sót tiếng nói nhỏ không tự ý xóa chữ Whisper đã nghe chắc chắn
    no_speech_prob: float | None = None
    avg_logprob: float | None = None


@dataclass
class SubtitleBlock:
    """Domain Entity đại diện cho một khối phụ đề chuẩn hoá (hỗ trợ toạ độ âm học từng từ)."""
    start: str  # Format: "00:00:00,000"
    end: str    # Format: "00:00:00,000"
    text: str
    is_metadata: bool = False
    words: list[Word] | None = None
    # Nguồn mốc từ: "mms" (Forced Alignment ~15-25ms), "whisper" (DTW), hoặc "" (chưa rõ)
    words_source: str = ""
    # Media nguồn của câu (timeline nhiều clip): lưu kịch bản trả câu về đúng file phụ đề của clip này kể cả khi
    # clip đã huỷ liên kết và bị dời đi. Rỗng = suy theo vị trí trên timeline như trước. Không ghi ra SRT.
    source: str = ""
    locked: bool = False
    disabled: bool = False

    def __post_init__(self):
        if isinstance(self.text, str) and self.text:
            self.text = unicodedata.normalize("NFC", self.text)

    @classmethod
    def from_seconds(cls, start_sec: float, end_sec: float, text: str, words: list[Word] | None = None,
                     source: str = "", words_source: str = "") -> "SubtitleBlock":
        return cls(
            start=cls.seconds_to_srt_time(start_sec),
            end=cls.seconds_to_srt_time(end_sec),
            text=text.strip(),
            words=words,
            words_source=words_source,
            source=source
        )

    @classmethod
    def from_dict(cls, data: dict) -> "SubtitleBlock":
        raw_start = data.get("start", "00:00:00,000")
        raw_end = data.get("end", "00:00:00,000")

        def normalize_time(raw_value: Any) -> str:
            if isinstance(raw_value, (int, float)):
                return cls.seconds_to_srt_time(float(raw_value))
            if isinstance(raw_value, str) and ":" not in raw_value:
                try:
                    return cls.seconds_to_srt_time(float(raw_value.replace(',', '.')))
                except ValueError:
                    return "00:00:00,000"
            return str(raw_value)

        words_data = data.get("words")
        parsed_words = None
        if words_data and isinstance(words_data, list):
            parsed_words = [
                Word(start=float(w["start"]), end=float(w["end"]), word=str(w["word"]))
                if isinstance(w, dict) else w
                for w in words_data
            ]

        return cls(
            start=normalize_time(raw_start),
            end=normalize_time(raw_end),
            text=data.get("text", "").strip(),
            is_metadata=bool(data.get("metadata_block", False)),
            words=parsed_words,
            words_source=str(data.get("words_source", "") or ""),
            source=str(data.get("source", "") or ""),
            locked=bool(data.get("locked", False)),
            disabled=bool(data.get("disabled", False)),
        )

    def to_dict(self) -> dict:
        res = {
            "start": self.start,
            "end": self.end,
            "text": self.text,
            "metadata_block": self.is_metadata
        }
        if self.words:
            res["words"] = [{"start": w.start, "end": w.end, "word": w.word} for w in self.words]
        if self.words_source:
            res["words_source"] = self.words_source
        if self.source:
            res["source"] = self.source  # Cho Undo/Redo giữ nguồn; bộ ghi SRT bỏ qua khoá lạ
        if self.locked:
            res["locked"] = True
        if self.disabled:
            res["disabled"] = True
        return res

    @property
    def start_ms(self) -> int:
        return self.srt_time_to_ms(self.start)

    @property
    def end_ms(self) -> int:
        return self.srt_time_to_ms(self.end)

    @property
    def duration_ms(self) -> int:
        return max(0, self.end_ms - self.start_ms)

    @property
    def is_header_metadata(self) -> bool:
        """Kiểm tra xem khối này có phải là Metadata Header hay không (Single Source of Truth)."""
        return self.is_metadata or bool(_METADATA_HEADER_RE.match(self.text.strip()))

    @staticmethod
    def srt_time_to_ms(t_str: Any) -> int:
        """[OPTIMIZED]: Sử dụng String Slicing tĩnh O(1), loại bỏ Regex để đạt tốc độ 60fps khi Scrubbing UI."""
        if not t_str:
            return 0
        if isinstance(t_str, (int, float)):
            val = float(t_str)
            return int(round(val if val > 10000 else val * 1000.0))
        
        t_str = str(t_str).strip().replace('.', ',')
        if not t_str:
            return 0
            
        try:
            # Fast Path: Định dạng chuẩn tuyệt đối HH:MM:SS,MMM (Chiếm 99% trường hợp)
            if len(t_str) == 12 and t_str[2] == ':' and t_str[5] == ':' and t_str[8] == ',':
                h = int(t_str[0:2])
                m = int(t_str[3:5])
                s = int(t_str[6:8])
                ms = int(t_str[9:12])
                return (h * 3600000) + (m * 60000) + (s * 1000) + ms
                
            # Fallback Path: Các định dạng dị thường (Không dùng Regex)
            parts = t_str.replace(':', ',').split(',')
            if len(parts) == 4:
                return (int(parts[0]) * 3600000) + (int(parts[1]) * 60000) + (int(parts[2]) * 1000) + int(parts[3].ljust(3, '0')[:3])
            elif len(parts) == 3:
                return (int(parts[0]) * 60000) + (int(parts[1]) * 1000) + int(parts[2].ljust(3, '0')[:3])
            elif len(parts) == 2:
                return (int(parts[0]) * 1000) + int(parts[1].ljust(3, '0')[:3])
            elif len(parts) == 1:
                return int(round(float(parts[0]) * 1000))
        except ValueError:
            pass
        return 0

    @staticmethod
    def ms_to_srt_time(ms: int) -> str:
        """[OPTIMIZED]: Tối ưu toán học bằng divmod (C/C++ layer) thay vì // và % rời rạc."""
        if not math.isfinite(ms) or ms < 0:
            return "00:00:00,000"
        
        ms_int = int(round(ms))
        s, sub_ms = divmod(ms_int, 1000)
        m, s = divmod(s, 60)
        h, m = divmod(m, 60)
        
        return f"{h:02d}:{m:02d}:{s:02d},{sub_ms:03d}"

    @staticmethod
    def seconds_to_srt_time(seconds: float) -> str:
        if not math.isfinite(seconds) or seconds < 0:
            seconds = 0.0
        return SubtitleBlock.ms_to_srt_time(int(round(seconds * 1000)))
