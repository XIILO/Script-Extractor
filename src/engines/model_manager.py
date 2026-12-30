# -*- coding: utf-8 -*-
import os
import shutil
import threading
import urllib.request
from dataclasses import dataclass
from typing import Callable, Any
from src.core.logger import logger
from src.core.utils import clean_unicode_path
from src.engines.base_engine import (
    MODEL_MARKER_FILE,
    BaseForcedAligner,
    BaseSpeechEngine,
    BaseVadEngine,
    EngineCapabilities,
    TranscriptionCancelled,
)
from src.engines.ctc_aligner import CTCForcedAligner
from src.engines.firered_vad import (
    FIRERED_VAD_CMVN,
    FIRERED_VAD_ONNX,
    FIRERED_VAD_REPO,
    SILERO_VAD_ONNX,
    SILERO_VAD_REMOTE,
    SILERO_VAD_REPO,
    FireRedVadEngine,
    SileroVadEngine,
)
from src.engines.onnx_asr_engine import (
    MOONSHINE_ENCODER_FILE,
    SENSEVOICE_MODEL_FILE,
    SENSEVOICE_TOKENS_FILE,
    OnnxMoonshineEngine,
    OnnxSenseVoiceEngine,
    is_moonshine_dir,
    is_sensevoice_dir,
)
from src.engines.remote_speech_engine import RemoteSpeechEngine
from src.engines.tinyasr_engine import (
    TINYASR_LID_GZ_FILE,
    TINYASR_VAD_GZ_FILE,
    TinyASREngine,
    is_tinyasr_dir,
)
from src.engines.whisper_engine import WhisperEngine

SNAPSHOTS_DIRNAME = "snapshots"
DEFAULT_MODEL_GROUP = "General"
DEFAULT_VAD_ID = "firered"
DEFAULT_ALIGNER_ID = "mms_fa"


@dataclass(frozen=True)
class EngineSpec:
    """Một loại model nhận giọng nói: tìm ở đâu, nhận ra bằng tệp/matcher nào, chạy bằng engine nào."""
    label: str          # Phần đầu của khóa model đã lưu trong cài đặt/preset: không đổi sau khi phát hành
    models_subdir: str  # Thư mục con trong models/
    marker_file: str    # Tệp chỉ loại model này mới có, dùng để nhận dạng thư mục model
    create: Callable[[], BaseSpeechEngine]
    matcher: Callable[[str], bool] | None = None
    capabilities: EngineCapabilities = EngineCapabilities()

    def matches_dir(self, model_dir: str) -> bool:
        """Kiểm tra thư mục model có thuộc loại engine này không."""
        norm_dir = os.path.normpath(clean_unicode_path(model_dir)) if model_dir else ""
        if not norm_dir or not os.path.isdir(norm_dir):
            return False
        if self.matcher is not None:
            return bool(self.matcher(norm_dir))
        return os.path.isfile(os.path.join(norm_dir, self.marker_file))


# Thêm loại model mới = viết một engine theo BaseSpeechEngine rồi thêm một dòng ở đây. Dòng đầu là engine mặc định.
ENGINE_SPECS: tuple[EngineSpec, ...] = (
    EngineSpec(
        "CTranslate2",
        "ctranslate2",
        MODEL_MARKER_FILE,
        WhisperEngine,
        capabilities=WhisperEngine.capabilities,
    ),
    EngineSpec(
        "SenseVoice",
        "onnx_sensevoice",
        SENSEVOICE_MODEL_FILE,
        OnnxSenseVoiceEngine,
        matcher=is_sensevoice_dir,
        capabilities=OnnxSenseVoiceEngine.capabilities,
    ),
    EngineSpec(
        "Moonshine",
        "onnx_moonshine",
        MOONSHINE_ENCODER_FILE,
        OnnxMoonshineEngine,
        matcher=is_moonshine_dir,
        capabilities=OnnxMoonshineEngine.capabilities,
    ),
    EngineSpec(
        "TinyASR",
        "tinyasr",
        "vi.tzf.gz",
        TinyASREngine,
        matcher=is_tinyasr_dir,
        capabilities=TinyASREngine.capabilities,
    ),
    EngineSpec(
        "RemoteAPI",
        "",
        "",
        RemoteSpeechEngine,
        matcher=lambda m: str(m or "").strip().lower().startswith("api:"),
        capabilities=RemoteSpeechEngine.capabilities,
    ),
)


@dataclass(frozen=True)
class VadSpec:
    """Đặc tả một backend VAD (Voice Activity Detection) cắm-rút."""
    id: str
    label: str
    create: Callable[[bool], BaseVadEngine]


def _create_firered_vad(prefer_gpu: bool = True) -> BaseVadEngine:
    return FireRedVadEngine.instance() if prefer_gpu else FireRedVadEngine(prefer_gpu=False)


def _create_silero_vad(prefer_gpu: bool = False) -> BaseVadEngine:
    return SileroVadEngine.instance() if not prefer_gpu else SileroVadEngine(prefer_gpu=False)


VAD_SPECS: tuple[VadSpec, ...] = (
    VadSpec(DEFAULT_VAD_ID, "FireRedVAD (ONNX)", _create_firered_vad),
    VadSpec("silero", "Silero VAD v5 (ONNX CPU)", _create_silero_vad),
)


class ModelDownloadCancelled(Exception):
    """Người dùng hủy tải model giữa chừng."""
    is_cancellation = True


STT_FAMILIES: tuple[tuple[str, str], ...] = (
    ("whisper", "Whisper (Đa ngôn ngữ · CTranslate2)"),
    ("erax", "EraX (Chuyên Tiếng Việt · CTranslate2)"),
    ("tinyasr", "TinyASR Telegram (INT4 CPU Siêu nhanh)"),
    ("moonshine", "Moonshine ONNX (Siêu nhẹ CPU)"),
    ("sensevoice", "SenseVoice ONNX (Siêu nhanh CPU Đa ngữ Á)"),
)


def classify_stt_family(raw_key: str) -> str:
    """Xác định họ model STT từ khóa `raw_key` để nhóm cascading trên UI."""
    low = (raw_key or "").strip().lower()
    if "tinyasr" in low:
        return "tinyasr"
    if "moonshine" in low:
        return "moonshine"
    if "sensevoice" in low:
        return "sensevoice"
    if "erax" in low:
        return "erax"
    if "ctranslate2" in low or "whisper" in low:
        return "whisper"
    return "custom"


BUILTIN_STT_MODELS: tuple[dict[str, Any], ...] = (
    {
        "id": "whisper-small",
        "family": "whisper",
        "label": "Whisper Small (~486 MB · Khuyên dùng CPU)",
        "languages": "Đa ngôn ngữ (99 thứ tiếng, có Tiếng Việt)",
        "summary": "Cân bằng tốc độ và độ chính xác; rất phù hợp chạy CPU/GPU phổ thông.",
        "engine_label": "CTranslate2",
        "subdir": os.path.join("ctranslate2", "Whisper", "small"),
        "raw_key": "CTranslate2 - Whisper - small",
        "repo_id": "Systran/faster-whisper-small",
        "files": (
            ("config.json", "config.json", 2_370),
            ("tokenizer.json", "tokenizer.json", 2_203_239),
            ("vocabulary.txt", "vocabulary.txt", 459_861),
            ("model.bin", "model.bin", 483_546_902),
        ),
    },
    {
        "id": "whisper-base",
        "family": "whisper",
        "label": "Whisper Base (~148 MB · Nhẹ & Nhanh)",
        "languages": "Đa ngôn ngữ (99 thứ tiếng)",
        "summary": "Gọn nhẹ, phản hồi nhanh cho video thu âm rõ giọng.",
        "engine_label": "CTranslate2",
        "subdir": os.path.join("ctranslate2", "Whisper", "base"),
        "raw_key": "CTranslate2 - Whisper - base",
        "repo_id": "Systran/faster-whisper-base",
        "files": (
            ("config.json", "config.json", 2_309),
            ("tokenizer.json", "tokenizer.json", 2_203_239),
            ("vocabulary.txt", "vocabulary.txt", 459_861),
            ("model.bin", "model.bin", 145_217_532),
        ),
    },
    {
        "id": "whisper-tiny",
        "family": "whisper",
        "label": "Whisper Tiny (~78 MB · Siêu nhẹ)",
        "languages": "Đa ngôn ngữ (99 thứ tiếng)",
        "summary": "Ít tốn RAM/VRAM nhất trong họ Whisper, ưu tiên tốc độ tối đa.",
        "engine_label": "CTranslate2",
        "subdir": os.path.join("ctranslate2", "Whisper", "tiny"),
        "raw_key": "CTranslate2 - Whisper - tiny",
        "repo_id": "Systran/faster-whisper-tiny",
        "files": (
            ("config.json", "config.json", 2_249),
            ("tokenizer.json", "tokenizer.json", 2_203_239),
            ("vocabulary.txt", "vocabulary.txt", 459_861),
            ("model.bin", "model.bin", 75_538_270),
        ),
    },
    {
        "id": "whisper-medium",
        "family": "whisper",
        "label": "Whisper Medium (~1.53 GB · Cân bằng cao)",
        "languages": "Đa ngôn ngữ (99 thứ tiếng, có Tiếng Việt)",
        "summary": "Nhận dạng câu dài và tiếng ồn nền tốt hơn bản Small.",
        "engine_label": "CTranslate2",
        "subdir": os.path.join("ctranslate2", "Whisper", "medium"),
        "raw_key": "CTranslate2 - Whisper - medium",
        "repo_id": "Systran/faster-whisper-medium",
        "files": (
            ("config.json", "config.json", 2_257),
            ("tokenizer.json", "tokenizer.json", 2_203_239),
            ("vocabulary.txt", "vocabulary.txt", 459_861),
            ("model.bin", "model.bin", 1_527_906_378),
        ),
    },
    {
        "id": "whisper-large-v3-turbo",
        "family": "whisper",
        "label": "Whisper Large v3 Turbo (~1.62 GB · Chính xác & Nhanh)",
        "languages": "Đa ngôn ngữ (99 thứ tiếng, rất chuẩn Tiếng Việt)",
        "summary": "Chất lượng ngang Large-v3 nhưng giải mã nhanh gấp nhiều lần.",
        "engine_label": "CTranslate2",
        "subdir": os.path.join("ctranslate2", "Whisper", "large-v3-turbo"),
        "raw_key": "CTranslate2 - Whisper - large-v3-turbo",
        "repo_id": "mobiuslabsgmbh/faster-whisper-large-v3-turbo",
        "files": (
            ("config.json", "config.json", 2_263),
            ("preprocessor_config.json", "preprocessor_config.json", 340),
            ("tokenizer.json", "tokenizer.json", 2_710_337),
            ("vocabulary.json", "vocabulary.json", 1_068_114),
            ("model.bin", "model.bin", 1_617_884_929),
        ),
    },
    {
        "id": "whisper-distil-large-v3",
        "family": "whisper",
        "label": "Distil-Whisper Large v3 (~1.52 GB · Tăng tốc Tiếng Anh)",
        "languages": "Tiếng Anh (English)",
        "summary": "Bản chưng cất nhanh hơn Large-v3 cho nội dung thuần tiếng Anh.",
        "engine_label": "CTranslate2",
        "subdir": os.path.join("ctranslate2", "Whisper", "distil-large-v3"),
        "raw_key": "CTranslate2 - Whisper - distil-large-v3",
        "repo_id": "Systran/faster-distil-whisper-large-v3",
        "files": (
            ("config.json", "config.json", 2_690),
            ("preprocessor_config.json", "preprocessor_config.json", 340),
            ("tokenizer.json", "tokenizer.json", 2_480_617),
            ("vocabulary.json", "vocabulary.json", 1_068_114),
            ("model.bin", "model.bin", 1_512_927_867),
        ),
    },
    {
        "id": "erax-wow-turbo-vi",
        "family": "erax",
        "label": "EraX WoW Turbo v1.1 (~1.62 GB · Chuyên Tiếng Việt)",
        "languages": "Tiếng Việt + Song ngữ Việt-Anh",
        "summary": "Tinh chỉnh chuyên sâu cho giọng Việt, từ địa phương và câu pha tiếng Anh.",
        "engine_label": "CTranslate2",
        "subdir": os.path.join("ctranslate2", "EraX", "erax-wow-turbo-v1.1"),
        "raw_key": "CTranslate2 - EraX - erax-wow-turbo-v1.1",
        "repo_id": "erax-ai/EraX-WoW-Turbo-V1.1-CT2",
        "files": (
            ("config.json", "config.json", 2_263),
            ("generation_config.json", "generation_config.json", 3_675),
            ("preprocessor_config.json", "preprocessor_config.json", 357),
            ("normalizer.json", "normalizer.json", 52_666),
            ("added_tokens.json", "added_tokens.json", 34_648),
            ("special_tokens_map.json", "special_tokens_map.json", 2_186),
            ("tokenizer_config.json", "tokenizer_config.json", 282_873),
            ("model.bin", "model.bin", 1_617_884_929),
        ),
    },
    {
        "id": "moonshine-tiny-vi",
        "family": "moonshine",
        "label": "Moonshine Tiny VI (~41 MB · Tiếng Việt siêu nhẹ)",
        "languages": "Tiếng Việt",
        "summary": "Cực nhẹ (~41 MB), chạy thẳng PCM 16kHz trên CPU rất nhanh.",
        "engine_label": "Moonshine",
        "subdir": os.path.join("onnx_moonshine", "Moonshine", "tiny-vi"),
        "raw_key": "Moonshine - Moonshine - tiny-vi",
        "repo_id": "onnx-community/moonshine-tiny-vi-ONNX",
        "files": (
            ("config.json", "config.json", 886),
            ("tokenizer.json", "tokenizer.json", 3_761_751),
            ("onnx/encoder_model_int8.onnx", "encoder_model_int8.onnx", 8_099_966),
            ("onnx/decoder_model_int8.onnx", "decoder_model_int8.onnx", 29_629_278),
        ),
    },
    {
        "id": "moonshine-tiny",
        "family": "moonshine",
        "label": "Moonshine Tiny (~31 MB · Tiếng Anh siêu nhẹ)",
        "languages": "Tiếng Anh (English)",
        "summary": "Chỉ ~31 MB, tối ưu cho máy chỉ có CPU cần tốc độ nhanh.",
        "engine_label": "Moonshine",
        "subdir": os.path.join("onnx_moonshine", "Moonshine", "tiny"),
        "raw_key": "Moonshine - Moonshine - tiny",
        "repo_id": "onnx-community/moonshine-tiny-ONNX",
        "files": (
            ("config.json", "config.json", 921),
            ("tokenizer.json", "tokenizer.json", 3_761_754),
            ("onnx/encoder_model_int8.onnx", "encoder_model_int8.onnx", 7_919_835),
            ("onnx/decoder_model_int8.onnx", "decoder_model_int8.onnx", 19_808_496),
        ),
    },
    {
        "id": "moonshine-base",
        "family": "moonshine",
        "label": "Moonshine Base (~66 MB · Tiếng Anh chính xác)",
        "languages": "Tiếng Anh (English)",
        "summary": "Chính xác hơn bản Tiny cho tiếng Anh mà vẫn rất nhẹ trên CPU.",
        "engine_label": "Moonshine",
        "subdir": os.path.join("onnx_moonshine", "Moonshine", "base"),
        "raw_key": "Moonshine - Moonshine - base",
        "repo_id": "onnx-community/moonshine-base-ONNX",
        "files": (
            ("config.json", "config.json", 922),
            ("tokenizer.json", "tokenizer.json", 3_761_754),
            ("onnx/encoder_model_int8.onnx", "encoder_model_int8.onnx", 20_488_801),
            ("onnx/decoder_model_int8.onnx", "decoder_model_int8.onnx", 41_922_783),
        ),
    },
    {
        "id": "sensevoice-small-int8",
        "family": "sensevoice",
        "label": "SenseVoice Small INT8 (~237 MB · Đa ngữ Á)",
        "languages": "Anh / Trung / Nhật / Hàn / Quảng Đông",
        "summary": "Non-autoregressive CTC chạy CPU cực nhanh cho cụm ngôn ngữ Đông Á & Anh.",
        "engine_label": "SenseVoice",
        "subdir": os.path.join("onnx_sensevoice", "SenseVoice", "small-int8"),
        "raw_key": "SenseVoice - SenseVoice - small-int8",
        "repo_id": "csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2025-09-09",
        "files": (
            (SENSEVOICE_TOKENS_FILE, SENSEVOICE_TOKENS_FILE, 315_894),
            (SENSEVOICE_MODEL_FILE, SENSEVOICE_MODEL_FILE, 237_115_547),
        ),
    },
    {
        "id": "tinyasr-vi",
        "family": "tinyasr",
        "label": "TinyASR Tiếng Việt (~37 MB · INT4 CPU siêu nhanh)",
        "languages": "Tiếng Việt (vi)",
        "summary": "Zipformer INT4 của Telegram (~37 MB), chạy thuần CPU SIMD, có sẵn dấu câu & word timestamps.",
        "engine_label": "TinyASR",
        "subdir": os.path.join("tinyasr", "TinyASR", "vi"),
        "raw_key": "TinyASR - TinyASR - vi",
        "repo_id": "TelegramMessenger/TinyASR",
        "files": (
            ("models/vi.tzf.gz", "vi.tzf.gz", 36_805_000),
            (f"models/{TINYASR_VAD_GZ_FILE}", TINYASR_VAD_GZ_FILE, 1_900_000),
        ),
    },
    {
        "id": "tinyasr-en-es-it-pt",
        "family": "tinyasr",
        "label": "TinyASR Anh / Tây Ban Nha / Ý / Bồ (~36 MB · INT4 CPU)",
        "languages": "Tiếng Anh / Tây Ban Nha / Ý / Bồ Đào Nha (tự nhận diện)",
        "summary": "Gói đa ngữ phương Tây của Telegram kèm TinyLID tự nhận diện ngôn ngữ, chỉ ~36 MB.",
        "engine_label": "TinyASR",
        "subdir": os.path.join("tinyasr", "TinyASR", "en-es-it-pt"),
        "raw_key": "TinyASR - TinyASR - en-es-it-pt",
        "repo_id": "TelegramMessenger/TinyASR",
        "files": (
            ("models/en-es-it-pt.tzf.gz", "en-es-it-pt.tzf.gz", 32_190_000),
            (f"models/{TINYASR_VAD_GZ_FILE}", TINYASR_VAD_GZ_FILE, 1_900_000),
            (f"models/{TINYASR_LID_GZ_FILE}", TINYASR_LID_GZ_FILE, 3_880_000),
        ),
    },
    {
        "id": "tinyasr-zh",
        "family": "tinyasr",
        "label": "TinyASR Tiếng Trung (~37 MB · INT4 CPU)",
        "languages": "Tiếng Trung Phổ Thông (zh)",
        "summary": "Gói Zipformer INT4 chuyên tiếng Trung (~37 MB), trả mốc từng chữ Hán trên CPU.",
        "engine_label": "TinyASR",
        "subdir": os.path.join("tinyasr", "TinyASR", "zh"),
        "raw_key": "TinyASR - TinyASR - zh",
        "repo_id": "TelegramMessenger/TinyASR",
        "files": (
            ("models/zh.tzf.gz", "zh.tzf.gz", 37_225_000),
            (f"models/{TINYASR_VAD_GZ_FILE}", TINYASR_VAD_GZ_FILE, 1_900_000),
        ),
    },
    {
        "id": "tinyasr-ja",
        "family": "tinyasr",
        "label": "TinyASR Tiếng Nhật (~39 MB · INT4 CPU)",
        "languages": "Tiếng Nhật (ja)",
        "summary": "Gói Zipformer INT4 chuyên tiếng Nhật (~39 MB), chạy siêu nhanh trên CPU.",
        "engine_label": "TinyASR",
        "subdir": os.path.join("tinyasr", "TinyASR", "ja"),
        "raw_key": "TinyASR - TinyASR - ja",
        "repo_id": "TelegramMessenger/TinyASR",
        "files": (
            ("models/ja.tzf.gz", "ja.tzf.gz", 38_797_000),
            (f"models/{TINYASR_VAD_GZ_FILE}", TINYASR_VAD_GZ_FILE, 1_900_000),
        ),
    },
    {
        "id": "tinyasr-ko",
        "family": "tinyasr",
        "label": "TinyASR Tiếng Hàn (~38 MB · INT4 CPU)",
        "languages": "Tiếng Hàn (ko)",
        "summary": "Gói Zipformer INT4 chuyên tiếng Hàn (~38 MB), có sẵn dấu câu & mốc từng từ.",
        "engine_label": "TinyASR",
        "subdir": os.path.join("tinyasr", "TinyASR", "ko"),
        "raw_key": "TinyASR - TinyASR - ko",
        "repo_id": "TelegramMessenger/TinyASR",
        "files": (
            ("models/ko.tzf.gz", "ko.tzf.gz", 37_750_000),
            (f"models/{TINYASR_VAD_GZ_FILE}", TINYASR_VAD_GZ_FILE, 1_900_000),
        ),
    },
    {
        "id": "tinyasr-en-ru-uk",
        "family": "tinyasr",
        "label": "TinyASR Anh / Nga / Ukraina (~38 MB · INT4 CPU)",
        "languages": "Tiếng Anh / Nga / Ukraina (tự nhận diện)",
        "summary": "Gói đa ngữ Anh-Nga-Ukraina kèm TinyLID tự chọn ngôn ngữ trên CPU.",
        "engine_label": "TinyASR",
        "subdir": os.path.join("tinyasr", "TinyASR", "en-ru-uk"),
        "raw_key": "TinyASR - TinyASR - en-ru-uk",
        "repo_id": "TelegramMessenger/TinyASR",
        "files": (
            ("models/en-ru-uk.tzf.gz", "en-ru-uk.tzf.gz", 33_450_000),
            (f"models/{TINYASR_VAD_GZ_FILE}", TINYASR_VAD_GZ_FILE, 1_900_000),
            (f"models/{TINYASR_LID_GZ_FILE}", TINYASR_LID_GZ_FILE, 3_880_000),
        ),
    },
    {
        "id": "tinyasr-fr-de",
        "family": "tinyasr",
        "label": "TinyASR Pháp / Đức (~37 MB · INT4 CPU)",
        "languages": "Tiếng Pháp / Đức (tự nhận diện)",
        "summary": "Gói đa ngữ Pháp-Đức kèm TinyLID tự chọn ngôn ngữ trên CPU.",
        "engine_label": "TinyASR",
        "subdir": os.path.join("tinyasr", "TinyASR", "fr-de"),
        "raw_key": "TinyASR - TinyASR - fr-de",
        "repo_id": "TelegramMessenger/TinyASR",
        "files": (
            ("models/fr-de.tzf.gz", "fr-de.tzf.gz", 32_300_000),
            (f"models/{TINYASR_VAD_GZ_FILE}", TINYASR_VAD_GZ_FILE, 1_900_000),
            (f"models/{TINYASR_LID_GZ_FILE}", TINYASR_LID_GZ_FILE, 3_880_000),
        ),
    },
    {
        "id": "tinyasr-yue",
        "family": "tinyasr",
        "label": "TinyASR Tiếng Quảng Đông (~40 MB · INT4 CPU)",
        "languages": "Tiếng Quảng Đông (yue)",
        "summary": "Gói Zipformer INT4 chuyên tiếng Quảng Đông (~40 MB) chạy thuần CPU.",
        "engine_label": "TinyASR",
        "subdir": os.path.join("tinyasr", "TinyASR", "yue"),
        "raw_key": "TinyASR - TinyASR - yue",
        "repo_id": "TelegramMessenger/TinyASR",
        "files": (
            ("models/yue.tzf.gz", "yue.tzf.gz", 39_740_000),
            (f"models/{TINYASR_VAD_GZ_FILE}", TINYASR_VAD_GZ_FILE, 1_900_000),
        ),
    },
)

BUILTIN_VAD_MODELS: tuple[dict[str, Any], ...] = (
    {
        "id": "firered",
        "label": "FireRedVAD ONNX (~2.5 MB · Lọc nhạc nền)",
        "summary": "Dùng Fbank 80-dim ONNX; giữ giọng nói ổn định kể cả khi có nhạc nền/hiệu ứng.",
        "subdir": os.path.join("vad", "fireredvad"),
        "repo_id": FIRERED_VAD_REPO,
        "files": (
            (FIRERED_VAD_CMVN, FIRERED_VAD_CMVN, 1_500),
            (FIRERED_VAD_ONNX, FIRERED_VAD_ONNX, 2_500_000),
        ),
    },
    {
        "id": "silero",
        "label": "Silero VAD v5 ONNX (~2.2 MB · Siêu nhẹ CPU)",
        "summary": "LSTM stateful 512 samples chạy cực nhanh trên CPU, tiêu tốn ít bộ nhớ nhất.",
        "subdir": os.path.join("vad", "silerovad"),
        "repo_id": SILERO_VAD_REPO,
        "files": (
            (SILERO_VAD_REMOTE, SILERO_VAD_ONNX, 2_243_022),
        ),
    },
)

BUILTIN_ALIGNER_MODELS: tuple[dict[str, Any], ...] = (
    {
        "id": DEFAULT_ALIGNER_ID,
        "label": "MMS-300M Forced Aligner (~303 MB · ONNX CPU)",
        "summary": "Căn chỉnh mốc thời gian chính xác từng từ (~15–25 ms) cho Latin/Tiếng Việt/chuyển tự.",
        "subdir": os.path.join("aligner", "mms_fa"),
        "size_bytes": 303_000_000,
    },
    {
        "id": "stt_native",
        "label": "Mốc từ có sẵn của Engine STT (0 MB · Không cần tải)",
        "summary": "Dùng trực tiếp mốc từ do Engine STT tạo ra (hoặc chia đều theo nhịp câu).",
        "subdir": "",
        "size_bytes": 0,
    },
)

_DOWNLOAD_LOCK = threading.Lock()


def _resolve_models_root(models_dir: str | None = None) -> str:
    if models_dir:
        return os.path.normpath(clean_unicode_path(models_dir))
    from src.core.types import RuntimePaths
    return os.path.normpath(clean_unicode_path(RuntimePaths.detect().model_dir))


def _spec_missing_bytes(spec: dict[str, Any], models_dir: str | None = None) -> int:
    root = _resolve_models_root(models_dir)
    dst_dir = os.path.join(root, spec["subdir"])
    missing = 0
    for _remote, local_name, approx_size in spec["files"]:
        if not os.path.isfile(os.path.join(dst_dir, local_name)):
            missing += int(approx_size)
    return missing


def _download_repo_files(
    spec: dict[str, Any],
    models_dir: str | None = None,
    on_progress: Callable[[float], None] | None = None,
    cancel_event: Any = None,
) -> str:
    from huggingface_hub import hf_hub_url

    root = _resolve_models_root(models_dir)
    dst_dir = os.path.join(root, spec["subdir"])
    with _DOWNLOAD_LOCK:
        os.makedirs(dst_dir, exist_ok=True)
        pending = [
            (remote, local_name, int(approx_size))
            for remote, local_name, approx_size in spec["files"]
            if not os.path.isfile(os.path.join(dst_dir, local_name))
        ]
        if not pending:
            if on_progress:
                on_progress(1.0)
            return dst_dir

        total_est = max(1, sum(sz for _, _, sz in pending))
        done_bytes = 0
        for remote, local_name, approx_size in pending:
            if cancel_event and cancel_event.is_set():
                raise ModelDownloadCancelled("Đã dừng tải model.")
            url = hf_hub_url(repo_id=spec["repo_id"], filename=remote)
            dst_path = os.path.join(dst_dir, local_name)
            part_path = dst_path + ".part"
            req = urllib.request.Request(url, headers={"User-Agent": "ScriptExtractor/2.0"})
            try:
                with urllib.request.urlopen(req, timeout=30.0) as resp, open(part_path, "wb") as out:
                    content_len = int(resp.headers.get("Content-Length") or approx_size or 0)
                    file_read = 0
                    while True:
                        if cancel_event and cancel_event.is_set():
                            raise ModelDownloadCancelled("Đã dừng tải model.")
                        chunk = resp.read(262_144)
                        if not chunk:
                            break
                        out.write(chunk)
                        file_read += len(chunk)
                        if on_progress:
                            cur = done_bytes + min(file_read, approx_size if content_len <= 0 else content_len)
                            on_progress(min(0.99, cur / float(total_est)))
                os.replace(part_path, dst_path)
            except Exception:
                if os.path.isfile(part_path):
                    try:
                        os.remove(part_path)
                    except OSError:
                        pass
                raise
            done_bytes += approx_size
        if on_progress:
            on_progress(1.0)
        logger.info(f"[ModelCatalog] Đã tải xong '{spec['label']}' -> '{dst_dir}'")
        return dst_dir


def list_builtin_stt_models() -> list[dict[str, Any]]:
    return [dict(item) for item in BUILTIN_STT_MODELS]


def get_stt_model_spec(model_id: str | None = None) -> dict[str, Any]:
    key = (model_id or "").strip().lower()
    for item in BUILTIN_STT_MODELS:
        if item["id"] == key or item["raw_key"].lower() == key:
            return dict(item)
    return dict(BUILTIN_STT_MODELS[0])


def stt_model_dir(model_id: str | None = None, models_dir: str | None = None) -> str:
    spec = get_stt_model_spec(model_id)
    return os.path.join(_resolve_models_root(models_dir), spec["subdir"])


def stt_model_missing_bytes(model_id: str | None = None, models_dir: str | None = None) -> int:
    return _spec_missing_bytes(get_stt_model_spec(model_id), models_dir=models_dir)


def download_stt_model(
    on_progress: Callable[[float], None] | None = None,
    cancel_event: Any = None,
    *,
    model_id: str | None = None,
    models_dir: str | None = None,
) -> str:
    return _download_repo_files(
        get_stt_model_spec(model_id),
        models_dir=models_dir,
        on_progress=on_progress,
        cancel_event=cancel_event,
    )


def delete_stt_model(model_id: str | None = None, models_dir: str | None = None) -> bool:
    target = stt_model_dir(model_id, models_dir=models_dir)
    if not os.path.isdir(target):
        return False
    shutil.rmtree(target, ignore_errors=False)
    return True


def list_builtin_vad_models() -> list[dict[str, Any]]:
    return [dict(item) for item in BUILTIN_VAD_MODELS]


def get_vad_model_spec(vad_id: str | None = None) -> dict[str, Any]:
    key = (vad_id or DEFAULT_VAD_ID).strip().lower()
    for item in BUILTIN_VAD_MODELS:
        if item["id"] == key:
            return dict(item)
    return dict(BUILTIN_VAD_MODELS[0])


def vad_model_missing_bytes(vad_id: str | None = None, models_dir: str | None = None) -> int:
    return _spec_missing_bytes(get_vad_model_spec(vad_id), models_dir=models_dir)


def download_vad_model(
    on_progress: Callable[[float], None] | None = None,
    cancel_event: Any = None,
    *,
    model_id: str | None = None,
    models_dir: str | None = None,
) -> str:
    return _download_repo_files(
        get_vad_model_spec(model_id),
        models_dir=models_dir,
        on_progress=on_progress,
        cancel_event=cancel_event,
    )


def delete_vad_model(vad_id: str | None = None, models_dir: str | None = None) -> bool:
    spec = get_vad_model_spec(vad_id)
    target = os.path.join(_resolve_models_root(models_dir), spec["subdir"])
    if not os.path.isdir(target):
        return False
    if spec["id"] == "firered":
        FireRedVadEngine.instance().release()
    elif spec["id"] == "silero":
        SileroVadEngine.instance().release()
    shutil.rmtree(target, ignore_errors=False)
    return True


def list_builtin_aligner_models() -> list[dict[str, Any]]:
    return [dict(item) for item in BUILTIN_ALIGNER_MODELS]


def get_aligner_model_spec(aligner_id: str | None = None) -> dict[str, Any]:
    key = (aligner_id or DEFAULT_ALIGNER_ID).strip().lower()
    for item in BUILTIN_ALIGNER_MODELS:
        if item["id"] == key:
            return dict(item)
    return dict(BUILTIN_ALIGNER_MODELS[0])


def aligner_model_missing_bytes(aligner_id: str | None = None, models_dir: str | None = None) -> int:
    spec = get_aligner_model_spec(aligner_id)
    if int(spec["size_bytes"]) <= 0:
        return 0
    root = _resolve_models_root(models_dir)
    return 0 if CTCForcedAligner.is_available(root) else int(spec["size_bytes"])


def download_aligner_model(
    on_progress: Callable[[float], None] | None = None,
    cancel_event: Any = None,
    *,
    model_id: str | None = None,
    models_dir: str | None = None,
) -> str:
    spec = get_aligner_model_spec(model_id)
    if int(spec["size_bytes"]) <= 0:
        if on_progress:
            on_progress(1.0)
        return ""
    root = _resolve_models_root(models_dir)
    if on_progress:
        on_progress(0.05)

    def _on_msg(_msg: str) -> None:
        if on_progress:
            on_progress(0.5)

    try:
        out = CTCForcedAligner.ensure_downloaded(root, on_progress=_on_msg, cancel_event=cancel_event)
    except InterruptedError as ex:
        raise ModelDownloadCancelled(str(ex)) from ex
    if on_progress:
        on_progress(1.0)
    return out


def delete_aligner_model(aligner_id: str | None = None, models_dir: str | None = None) -> bool:
    spec = get_aligner_model_spec(aligner_id)
    if not spec["subdir"]:
        return False
    root = _resolve_models_root(models_dir)
    target = os.path.join(root, spec["subdir"])
    if not os.path.isdir(target):
        return False
    CTCForcedAligner.clear_cache()
    shutil.rmtree(target, ignore_errors=False)
    return True


def capabilities_for_engine_label(engine_label: str | None) -> EngineCapabilities:
    """Tra bảng năng lực từ `ENGINE_SPECS` theo tên engine; không khớp thì dùng spec mặc định."""
    key = (engine_label or "").strip().lower()
    for spec in ENGINE_SPECS:
        if spec.label.lower() == key:
            return spec.capabilities
    return ENGINE_SPECS[0].capabilities


def capabilities_for_selection(
    item_data: str | None,
    available_models: dict[str, dict[str, str]] | None = None,
) -> EngineCapabilities:
    """Tự động nội suy năng lực UI/pipeline cho model đã cài hoặc mục catalog `catalog:<id>`."""
    data = str(item_data or "").strip()
    if data.startswith("api:"):
        return RemoteSpeechEngine.capabilities
    if data.startswith("catalog:"):
        spec = get_stt_model_spec(data.split(":", 1)[1])
        return capabilities_for_engine_label(spec.get("engine_label"))
    if available_models and data in available_models:
        model_path = (available_models[data] or {}).get("path", "")
        if model_path:
            return ModelManager.spec_for_model(model_path).capabilities
    prefix = data.split(" - ", 1)[0].strip() if " - " in data else ""
    if prefix:
        return capabilities_for_engine_label(prefix)
    return ENGINE_SPECS[0].capabilities


def _format_bytes_compact(num_bytes: int) -> str:
    if num_bytes >= 1_000_000_000:
        return f"~{num_bytes / 1e9:.2f} GB"
    if num_bytes > 0:
        return f"~{max(1, round(num_bytes / 1e6))} MB"
    return "0 MB"


def describe_stt_selection(
    item_data: str | None,
    available_models: dict[str, dict[str, str]] | None = None,
    models_dir: str | None = None,
) -> dict[str, Any]:
    """Trả về thông tin đầy đủ (runtime, ngôn ngữ, dung lượng, trạng thái, tóm tắt) cho model STT đang chọn."""
    data = str(item_data or "").strip()
    caps = capabilities_for_selection(data, available_models)
    catalog_spec = None
    if data.startswith("catalog:"):
        catalog_spec = get_stt_model_spec(data.split(":", 1)[1])
    elif data:
        low = data.lower()
        catalog_spec = next((dict(s) for s in BUILTIN_STT_MODELS if s["raw_key"].lower() == low), None)

    installed = bool(available_models and data in available_models and not data.startswith("catalog:"))
    if catalog_spec is not None:
        total_bytes = sum(int(sz) for _r, _l, sz in catalog_spec["files"])
        missing = _spec_missing_bytes(catalog_spec, models_dir=models_dir)
        status = "Đã tải sẵn trên máy" if (installed or missing == 0) else f"Chưa tải ({_format_bytes_compact(missing)} cần tải)"
        return {
            "title": catalog_spec["label"],
            "runtime": caps.runtime_label or catalog_spec["engine_label"],
            "languages": catalog_spec.get("languages", "Đa ngôn ngữ"),
            "size": _format_bytes_compact(total_bytes),
            "status": status,
            "summary": catalog_spec.get("summary", ""),
            "capabilities": caps,
        }

    path = (available_models or {}).get(data, {}).get("path", "")
    return {
        "title": data or "Chưa chọn model",
        "runtime": caps.runtime_label or "Local Engine",
        "languages": "Theo bộ trọng số trên máy",
        "size": "Đã cài cục bộ" if path else "—",
        "status": f"Thư mục: {os.path.basename(path)}" if path else "Chưa sẵn sàng",
        "summary": "Model cục bộ ngoài danh mục tải sẵn.",
        "capabilities": caps,
    }


@dataclass(frozen=True)
class AlignerSpec:
    """Đặc tả một backend Forced Aligner (căn chỉnh mốc từng từ)."""
    id: str
    label: str
    aligner_cls: type[BaseForcedAligner]
    create: Callable[..., BaseForcedAligner | None]


def _create_mms_aligner(
    models_root: str,
    cpu_threads: int = 0,
    on_progress: Callable[[str], None] | None = None,
    cancel_event: Any = None,
) -> BaseForcedAligner | None:
    if not CTCForcedAligner.is_available(models_root):
        try:
            CTCForcedAligner.ensure_downloaded(
                models_root,
                on_progress=on_progress,
                cancel_event=cancel_event,
            )
        except InterruptedError:
            raise TranscriptionCancelled("Đã hủy khi đang tải model MMS-300M.")
        except Exception as ex:
            logger.warning(f"  [FORCED ALIGN] Không tải được model MMS-300M ({ex}), giữ mốc gốc.")
            return None
    return CTCForcedAligner(CTCForcedAligner.default_model_dir(models_root), cpu_threads=cpu_threads)


ALIGNER_SPECS: tuple[AlignerSpec, ...] = (
    AlignerSpec(DEFAULT_ALIGNER_ID, "MMS-300M Forced Aligner (ONNX CPU)", CTCForcedAligner, _create_mms_aligner),
)


class VadManager:
    """Registry & lifecycle manager an toàn luồng cho các module VAD."""

    def __init__(self):
        self._lock = threading.Lock()
        self._vad: BaseVadEngine | None = None
        self._vad_key: tuple[str, bool] | None = None

    @staticmethod
    def spec_for_id(vad_id: str | None = None) -> VadSpec:
        key = (vad_id or DEFAULT_VAD_ID).strip().lower()
        for spec in VAD_SPECS:
            if spec.id == key:
                return spec
        return VAD_SPECS[0]

    def get_vad(self, vad_id: str | None = None, *, prefer_gpu: bool = True) -> BaseVadEngine:
        spec = self.spec_for_id(vad_id)
        key = (spec.id, bool(prefer_gpu))
        with self._lock:
            if self._vad is None or self._vad_key != key:
                if self._vad is not None:
                    self._vad.release()
                self._vad = spec.create(bool(prefer_gpu))
                self._vad_key = key
            return self._vad

    def release(self) -> None:
        with self._lock:
            if self._vad is not None:
                self._vad.release()
                self._vad = None
                self._vad_key = None


class AlignerManager:
    """Registry & lifecycle manager an toàn luồng cho các module Forced Aligner."""

    def __init__(self):
        self._lock = threading.Lock()
        self._aligner: BaseForcedAligner | None = None
        self._aligner_key: tuple[str, str, int] | None = None

    @staticmethod
    def spec_for_id(aligner_id: str | None = None) -> AlignerSpec:
        key = (aligner_id or DEFAULT_ALIGNER_ID).strip().lower()
        for spec in ALIGNER_SPECS:
            if spec.id == key:
                return spec
        return ALIGNER_SPECS[0]

    @classmethod
    def supports_language(cls, aligner_id: str | None = None, language: str | None = None) -> bool:
        return cls.spec_for_id(aligner_id).aligner_cls.supports_language_code(language)

    def get_aligner(
        self,
        aligner_id: str | None = None,
        *,
        models_root: str = "",
        cpu_threads: int = 0,
        on_progress: Callable[[str], None] | None = None,
        cancel_event: Any = None,
    ) -> BaseForcedAligner | None:
        spec = self.spec_for_id(aligner_id)
        root = os.path.normpath(clean_unicode_path(models_root)) if models_root else ""
        if not root:
            from src.core.types import RuntimePaths
            root = os.path.normpath(clean_unicode_path(RuntimePaths.detect().model_dir))
        key = (spec.id, root, int(cpu_threads or 0))
        with self._lock:
            if self._aligner is not None and self._aligner_key == key:
                return self._aligner
            if self._aligner is not None:
                self._aligner.release()
                self._aligner = None
                self._aligner_key = None
            instance = spec.create(root, cpu_threads=int(cpu_threads or 0), on_progress=on_progress, cancel_event=cancel_event)
            if instance is not None:
                self._aligner = instance
                self._aligner_key = key
            return instance

    def release(self) -> None:
        with self._lock:
            if self._aligner is not None:
                self._aligner.release()
                self._aligner = None
                self._aligner_key = None


class ModelManager:
    """
    Đóng vai trò là Registry & Factory.
    Tách biệt hoàn toàn logic tìm kiếm File và khởi tạo Engine ra khỏi GUI.
    """
    
    def __init__(self, models_dir: str):
        self.models_dir = models_dir
        self._engine: BaseSpeechEngine | None = None
        self._engine_spec: EngineSpec | None = None

    @staticmethod
    def _build_label(architecture: str, family: str, variant: str) -> str:
        return f"{architecture} - {family} - {variant}"

    @staticmethod
    def abstract_display_name(raw_label: str) -> str:
        """Ánh xạ tên model kỹ thuật sang nhãn sản phẩm trừu tượng cao (không lộ kiến trúc / tên model nội bộ)."""
        low = (raw_label or "").strip().lower()
        if not low:
            return "Lõi AI Mặc định"
        if "tinyasr" in low:
            return "Lõi TinyASR INT4 (Siêu nhanh CPU)"
        if "moonshine" in low:
            return "Lõi ONNX Siêu nhẹ (Moonshine)"
        if "sensevoice" in low:
            return "Lõi ONNX Đa ngữ (Siêu nhanh CPU)"
        if "erax" in low:
            return "Lõi Chuyên Tiếng Việt (EraX Turbo)"
        if "turbo" in low:
            return "Lõi Tiêu chuẩn (Nhanh & Chính xác)"
        if "distil" in low:
            return "Lõi Tăng tốc"
        if "large" in low:
            return "Lõi Độ chính xác cao"
        if "medium" in low:
            return "Lõi Cân bằng"
        if "small" in low:
            return "Lõi Nhẹ (Tốc độ nhanh)"
        if "base" in low or "tiny" in low:
            return "Lõi Siêu nhẹ"
        return "Lõi AI Tùy chỉnh"

    @classmethod
    def build_display_names(cls, raw_labels: list[str]) -> dict[str, str]:
        """Tạo bảng ánh xạ internal_key -> tên hiển thị trừu tượng duy nhất cho UI Cài đặt."""
        counts: dict[str, int] = {}
        mapping: dict[str, str] = {}
        for raw in raw_labels:
            base = cls.abstract_display_name(raw)
            n = counts.get(base, 0) + 1
            counts[base] = n
            mapping[raw] = base if n == 1 else f"{base} ({n})"
        return mapping

    @staticmethod
    def _normalize_snapshot_model_dir(root: str, marker_file: str) -> tuple[str, str]:
        """
        Chuẩn hóa đường dẫn model trong trường hợp cấu trúc huggingface cache:
        <model>/snapshots/<hash>/<marker_file>
        """
        norm_root = os.path.normpath(root)
        parts = norm_root.split(os.sep)
        if SNAPSHOTS_DIRNAME not in parts:
            return norm_root, norm_root

        snap_idx = parts.index(SNAPSHOTS_DIRNAME)
        display_dir = os.sep.join(parts[:snap_idx])
        candidate_runtime = display_dir

        if os.path.isfile(os.path.join(candidate_runtime, marker_file)):
            return display_dir, candidate_runtime
        return display_dir, norm_root

    @staticmethod
    def _prefer_new_path(existing_path: str, new_path: str) -> bool:
        """Ưu tiên path sạch (không snapshots/hash) nếu cùng một label model."""
        existing_is_snapshot = f"{os.sep}snapshots{os.sep}" in os.path.normpath(existing_path)
        new_is_snapshot = f"{os.sep}snapshots{os.sep}" in os.path.normpath(new_path)
        return existing_is_snapshot and not new_is_snapshot

    def _add_model(self, mapping: dict[str, dict[str, str]], label: str, path: str) -> None:
        if label not in mapping or self._prefer_new_path(mapping[label]["path"], path):
            mapping[label] = {"path": path}

    def scan_available_models(self) -> dict[str, dict[str, str]]:
        mapping: dict[str, dict[str, str]] = {}
        local_specs = [spec for spec in ENGINE_SPECS if spec.models_subdir]
        roots = {spec: os.path.join(self.models_dir, spec.models_subdir) for spec in local_specs}
        if os.path.isdir(self.models_dir) and not any(os.path.isdir(root) for root in roots.values()):
            # Thư mục model tùy chỉnh (System Settings) có thể chứa thẳng các model, không có lớp ctranslate2/
            roots = dict.fromkeys(local_specs, self.models_dir)
        for spec, root in roots.items():
            self._scan_engine_models(spec, root, mapping)
        logger.info(f"Đã hoàn tất quét Model. Tổng số Model phát hiện: {len(mapping)}")
        return mapping

    def _scan_engine_models(self, spec: EngineSpec, root_dir: str, mapping: dict[str, dict[str, str]]) -> None:
        logger.info(f"Đang quét tìm các Model {spec.label} trong thư mục: '{root_dir}'")
        if not os.path.exists(root_dir):
            logger.warning(f"Thư mục chứa Model không tồn tại: '{root_dir}'")
            return

        stack = [root_dir]
        while stack:
            curr_dir = stack.pop()
            try:
                with os.scandir(curr_dir) as entries:
                    has_marker = False
                    subdirs = []
                    for entry in entries:
                        if entry.is_file() and entry.name == spec.marker_file:
                            has_marker = True
                        elif entry.is_dir() and not entry.name.startswith('.'):
                            subdirs.append(entry.path)

                    if not has_marker and spec.matcher is not None:
                        has_marker = spec.matches_dir(curr_dir)
                    
                    if has_marker:
                        display_root, runtime_root = self._normalize_snapshot_model_dir(curr_dir, spec.marker_file)
                        rel_path = os.path.relpath(display_root, root_dir)
                        parts = [p for p in rel_path.split(os.sep) if p and p != "."]
                        if len(parts) >= 2:
                            family = parts[0]
                            variant = " - ".join(parts[1:])
                        elif len(parts) == 1:
                            family = DEFAULT_MODEL_GROUP
                            variant = parts[0]
                        else:
                            family = DEFAULT_MODEL_GROUP
                            variant = os.path.basename(display_root)
                        
                        label = self._build_label(spec.label, family, variant)
                        self._add_model(mapping, label, runtime_root)
                        logger.info(f"  + Tìm thấy Model hợp lệ: [{label}] -> '{runtime_root}'")
                    else:
                        stack.extend(subdirs)
            except OSError as ex:
                logger.error(f"Lỗi đọc thư mục trong quá trình quét model '{curr_dir}': {ex}")
                continue

    @staticmethod
    def spec_for_model(model_path: str) -> EngineSpec:
        """Loại engine của một thư mục model hoặc ID ảo (`api:...`); không nhận ra thì trả engine mặc định."""
        if model_path:
            for spec in ENGINE_SPECS:
                if not spec.models_subdir and spec.matcher is not None and spec.matcher(model_path):
                    return spec
            for spec in ENGINE_SPECS:
                if spec.models_subdir and spec.matches_dir(model_path):
                    return spec
        return ENGINE_SPECS[0]

    def get_engine(self, model_path: str = "") -> BaseSpeechEngine:
        """Engine chạy được `model_path`. Chỉ giữ một engine: đổi loại thì giải phóng engine cũ để không chiếm VRAM."""
        spec = self.spec_for_model(model_path)
        if self._engine is None or spec is not self._engine_spec:
            self.release()
            self._engine, self._engine_spec = spec.create(), spec
        return self._engine

    def release(self) -> None:
        """Giải phóng model đang nằm trong RAM/VRAM (nếu có)."""
        if self._engine is not None:
            self._engine.release()
