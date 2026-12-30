# -*- coding: utf-8 -*-
import os
from typing import Dict, Any, Optional, Tuple, List
from PySide6.QtCore import QObject, Signal

from src.core.utils import AppEnvironment
from src.core.event_bus import event_bus
from src.core.system_settings import SystemSettingsManager
from src.services.preset_service import PresetStore
from src.engines.base_engine import BaseCTranslate2Engine
from src.core.types import (
    WHISPER_LANGUAGE_OPTIONS, LANGUAGE_MULTI, LANGUAGE_AUTO_VAD,
    BREAK_MODES, PUNCTUATION_SPLIT_MODES, VAD_MODELS, ProcessingOptions
)
from src.core.utils import physical_cpu_cores, logical_cpu_cores
from src.core.config_rules import (
    DEVICE_OPTIONS,
    GPU_COMPUTE_OPTIONS,
    CPU_COMPUTE_OPTIONS,
    CAPITALIZATION_MODES,
    SYSTEM_DEFAULT_PRESETS,
    WhisperConstraintEngine,
    UIConstraintBundle,
    PARAM_BOUNDARIES
)

PRESET_STORE_RELATIVE_PATH = os.path.join("config", "presets", "whisper_v3.json")



# Giá trị dự phòng khi UI thiếu khoá: lấy từ ProcessingOptions (nguồn mặc định duy nhất), không viết cứng lần 2
_D = ProcessingOptions()

class WhisperConfigViewModel(QObject):
    preset_list_updated = Signal(list, str)
    config_applied = Signal(dict)

    def __init__(self, base_dir: Optional[str] = None, available_models: Optional[dict] = None, parent: Optional[QObject] = None):
        super().__init__(parent)
        self.base_dir = base_dir
        self.available_models = available_models or {}
        
        preset_path = self._resolve_preset_path()
        self.preset_store = PresetStore(preset_path, system_defaults=SYSTEM_DEFAULT_PRESETS)
        self.all_presets: Dict[str, Any] = {}
        self.current_preset_name: Optional[str] = None

        self.is_cuda_available: bool = BaseCTranslate2Engine.is_cuda_available()
        self.cpu_physical_cores: int = physical_cpu_cores()
        self.cpu_logical_cores: int = logical_cpu_cores()

    def _resolve_preset_path(self) -> str:
        base = self.base_dir or AppEnvironment.get_base_dir()
        return os.path.join(base, PRESET_STORE_RELATIVE_PATH)

    def refresh_presets(self) -> Tuple[List[str], Optional[str]]:
        self.all_presets = self.preset_store.load_all_presets()
        preset_names = sorted(list(self.all_presets.keys()), key=str.lower)

        if self.current_preset_name and self.current_preset_name in self.all_presets:
            active_name = self.current_preset_name
        elif preset_names:
            active_name = preset_names[0]
            self.current_preset_name = active_name
        else:
            active_name = None
            self.current_preset_name = None

        self.preset_list_updated.emit(preset_names, active_name or "")
        return preset_names, active_name

    def select_preset(self, name: str) -> Optional[dict]:
        name = name.strip()
        if not name or name not in self.all_presets:
            return None
        self.current_preset_name = name
        payload = self.all_presets[name]
        cfg = payload.get("config", payload)
        return self.parse_config_for_ui(cfg)

    def save_new_preset(self, name: str, config_data: dict) -> bool:
        name = name.strip()
        if not name:
            return False
        if self.preset_store.upsert(name, config_data):
            self.current_preset_name = name
            self.refresh_presets()
            event_bus.notify.emit("success", f"Đã lưu mẫu cấu hình '{name}' thành công.", 2500)
            return True
        event_bus.notify.emit("error", f"Không thể lưu mẫu cấu hình '{name}'.", 3000)
        return False

    def update_selected_preset(self, name: str, config_data: dict) -> bool:
        name = name.strip()
        if not name:
            event_bus.notify.emit("warning", "Vui lòng chọn một mẫu cấu hình để cập nhật.", 2500)
            return False

        if self.preset_store.upsert(name, config_data):
            self.current_preset_name = name
            self.all_presets = self.preset_store.load_all_presets()
            self.refresh_presets()
            event_bus.notify.emit("success", f"Đã ghi đè mẫu cấu hình '{name}' thành công.", 2500)
            return True
        event_bus.notify.emit("error", f"Không thể ghi đè mẫu cấu hình '{name}'. Vui lòng kiểm tra quyền ghi tệp!", 3500)
        return False

    def delete_selected_preset(self, name: str) -> bool:
        name = name.strip()
        if not name:
            event_bus.notify.emit("warning", "Vui lòng chọn một mẫu cấu hình để xóa.", 2500)
            return False

        if self.preset_store.delete(name):
            self.current_preset_name = None
            self.refresh_presets()
            event_bus.notify.emit("success", f"Đã xóa mẫu cấu hình '{name}'.", 2500)
            return True
        event_bus.notify.emit("error", f"Không thể xóa mẫu '{name}'.", 3000)
        return False

    def evaluate_constraints(
        self,
        device_label: str,
        break_mode_label: str,
        checked_formats: List[str],
        is_vad_active: bool,
        is_temp_fallback_active: bool,
        is_without_ts_checked: bool,
        current_compute: str = ""
    ) -> UIConstraintBundle:
        return WhisperConstraintEngine.evaluate_full_constraints(
            device_label=device_label,
            is_cuda_available=self.is_cuda_available,
            break_mode_label=break_mode_label,
            checked_formats=checked_formats,
            is_vad_active=is_vad_active,
            is_temp_fallback_active=is_temp_fallback_active,
            is_without_ts_checked=is_without_ts_checked,
            current_compute=current_compute
        )

    def build_processing_config(self, raw_ui: dict) -> dict:
        cap_key = CAPITALIZATION_MODES.get(raw_ui.get("cap_mode"), "none")
        stt_source = str(raw_ui.get("stt_source") or "local").strip().lower()
        if stt_source not in ("local", "api"):
            stt_source = "local"
        if stt_source == "api":
            pid = str(raw_ui.get("stt_api_provider") or "groq").strip().lower() or "groq"
            model_label = f"API - {pid}"
            model_path = f"api:{pid}"
        else:
            model_label = raw_ui.get("model_label", "")
            model_path = self.available_models.get(model_label, {}).get("path", "") if self.available_models else ""

        try:
            effective_hallucination = float(raw_ui.get("hallucination_threshold", _D.whisper.hallucination_silence_threshold))
        except (TypeError, ValueError):
            effective_hallucination = _D.whisper.hallucination_silence_threshold
        if effective_hallucination <= 0.0:
            effective_hallucination = _D.whisper.hallucination_silence_threshold

        raw_lang_lbl = raw_ui.get("language")
        if raw_lang_lbl in (None, "", LANGUAGE_AUTO_VAD):
            raw_lang = LANGUAGE_AUTO_VAD
        elif raw_lang_lbl in WHISPER_LANGUAGE_OPTIONS:
            raw_lang = WHISPER_LANGUAGE_OPTIONS[raw_lang_lbl]
        elif raw_lang_lbl == "Tự động đa ngôn ngữ (Whisper 30s)":
            raw_lang = LANGUAGE_MULTI
        elif raw_lang_lbl == "Tự động đa ngôn ngữ (VAD phân vùng)":
            raw_lang = LANGUAGE_AUTO_VAD
        elif raw_lang_lbl == LANGUAGE_MULTI:
            raw_lang = LANGUAGE_MULTI
        else:
            raw_lang = LANGUAGE_AUTO_VAD
        return {
            "model_label": model_label,
            "model_size": model_path,
            "stt_source": stt_source,
            "stt_api_provider": str(raw_ui.get("stt_api_provider") or "").strip().lower(),
            "stt_api_base_url": str(raw_ui.get("stt_api_base_url") or "").strip(),
            "stt_api_model": str(raw_ui.get("stt_api_model") or "").strip(),
            "connect_outputs": False,
            "language_code": None if raw_lang in (LANGUAGE_MULTI, LANGUAGE_AUTO_VAD) else raw_lang,
            "multilingual": (raw_lang == LANGUAGE_MULTI),
            "auto_vad_language": (raw_lang == LANGUAGE_AUTO_VAD),
            "output_format": "srt",
            "output_formats": ["srt"],
            "break_mode": BREAK_MODES.get(raw_ui.get("break_mode"), _D.break_mode),
            "natural_break_use_punctuation": PUNCTUATION_SPLIT_MODES.get(raw_ui.get("punct_split"), _D.natural_break_use_punctuation),
            "device": DEVICE_OPTIONS.get(raw_ui.get("device"), _D.device),
            "compute_type": raw_ui.get("compute_type", _D.compute_type),
            "cpu_threads": raw_ui.get("cpu_threads", _D.cpu_threads),
            "capitalize_first_letter": (cap_key == "first_letter"),
            "capitalize_each_word": (cap_key == "each_word"),
            "uppercase_all": (cap_key == "all_caps"),
            "max_words": raw_ui.get("max_words", _D.max_words),
            "max_lines": raw_ui.get("max_lines", _D.max_lines),
            "line_break_pause_duration_ms": raw_ui.get("pause_ms", _D.line_break_pause_duration_ms),
            # UI nhập bằng ms (dễ cảm nhận); pipeline dùng giây
            "timestamp_offset_start": float(raw_ui.get("off_start", _D.timestamp_offset_start * 1000) or 0.0) / 1000.0,
            "timestamp_offset_end": float(raw_ui.get("off_end", _D.timestamp_offset_end * 1000) or 0.0) / 1000.0,
            "without_timestamps": False,
            "word_timestamps": True,
            "forced_alignment": bool(raw_ui.get("forced_alignment", _D.forced_alignment)),
            "add_metadata": False,
            "beam_size": raw_ui.get("beam_size", _D.whisper.beam_size),
            "temperature": raw_ui.get("temperature", _D.whisper.temperature),
            "temperature_fallback": raw_ui.get("temp_fallback", _D.whisper.temperature_fallback),
            "hallucination_silence_threshold": effective_hallucination,
            "repetition_penalty": float(raw_ui.get("repetition_penalty", _D.whisper.repetition_penalty)),
            "no_repeat_ngram_size": int(raw_ui.get("no_repeat_ngram_size", _D.whisper.no_repeat_ngram_size)),
            "condition_on_previous_text": bool(raw_ui.get("condition_on_previous_text", _D.whisper.condition_on_previous_text)),
            "audio_normalization": False,
            # Khi bật MMS-300M (mặc định), Whisper tắt DTW và tập trung nhả chữ; DTW + hallucination_silence_threshold
            # tự động kích hoạt dự phòng cho ngôn ngữ phi-Latin hoặc khi tắt MMS.
            "vad_filter": bool(raw_ui.get("vad_enabled", _D.vad_filter)),
            "vad_model": VAD_MODELS.get(raw_ui.get("vad_model_label"), _D.vad_model),
            "vad_threshold": float(raw_ui.get("vad_threshold", _D.vad_threshold)),
            "vad_min_silence_duration_ms": int(raw_ui.get("vad_silence_ms", _D.min_silence_duration_ms)),
            "speech_pad_ms": int(raw_ui.get("speech_pad_ms", _D.speech_pad_ms)),
            "no_speech_threshold": _D.whisper.no_speech_threshold,
            "log_prob_threshold": _D.whisper.log_prob_threshold,
            "compression_ratio_threshold": _D.whisper.compression_ratio_threshold,
            "custom_initial_prompt": raw_ui.get("initial_prompt", "").strip()
        }

    @staticmethod
    def _find_label(mapping: dict, target_value) -> Optional[str]:
        for label, val in mapping.items():
            if val == target_value:
                return label
        return None

    def parse_config_for_ui(self, config: dict) -> dict:
        def _safe_float(val, default):
            if val is None or str(val).strip() in ("", "None", "null"):
                return default
            try:
                return float(val)
            except (ValueError, TypeError):
                return default

        def _safe_int(val, default):
            if val is None or str(val).strip() in ("", "None", "null"):
                return default
            try:
                return int(val)
            except (ValueError, TypeError):
                return default

        # Preset không ghi thiết bị/compute thì lấy mặc định trong System Settings (nếu máy hỗ trợ)
        settings = SystemSettingsManager().settings
        default_device = settings.default_device if (settings.default_device != "cuda" or self.is_cuda_available) else "cpu"
        default_dev_label = self._find_label(DEVICE_OPTIONS, default_device) or ("NVIDIA GPU" if self.is_cuda_available else "CPU")
        runs_on_gpu = self.is_cuda_available and default_device != "cpu"
        valid_computes = GPU_COMPUTE_OPTIONS if runs_on_gpu else CPU_COMPUTE_OPTIONS
        default_compute = settings.default_compute_type if settings.default_compute_type in valid_computes else valid_computes[0]
        if config.get("multilingual") or config.get("language_code") == LANGUAGE_MULTI:
            lang_label = self._find_label(WHISPER_LANGUAGE_OPTIONS, LANGUAGE_MULTI)
        elif config.get("language_code") and config.get("language_code") != LANGUAGE_AUTO_VAD:
            lang_label = self._find_label(WHISPER_LANGUAGE_OPTIONS, config.get("language_code")) or self._find_label(WHISPER_LANGUAGE_OPTIONS, LANGUAGE_AUTO_VAD)
        else:
            lang_label = self._find_label(WHISPER_LANGUAGE_OPTIONS, LANGUAGE_AUTO_VAD)
        # Ô luồng CPU không biểu diễn được 0 (= tự động): 0 hoặc thiếu thì hiện số nhân thật
        threads = _safe_int(config.get("cpu_threads"), _D.cpu_threads)
        if threads <= 0:
            threads = self.cpu_physical_cores
        model_size_cfg = str(config.get("model_size") or "").strip()
        stt_source = str(
            config.get("stt_source") or ("api" if model_size_cfg.lower().startswith("api:") else "local")
        ).strip().lower()
        if stt_source not in ("local", "api"):
            stt_source = "local"
        stt_api_provider = str(config.get("stt_api_provider") or "").strip().lower()
        if not stt_api_provider and model_size_cfg.lower().startswith("api:"):
            stt_api_provider = model_size_cfg.split(":", 1)[1].strip().lower()
        return {
            "stt_source": stt_source,
            "stt_api_provider": stt_api_provider,
            "stt_api_base_url": str(config.get("stt_api_base_url") or "").strip(),
            "stt_api_model": str(config.get("stt_api_model") or "").strip(),
            "model_label": config.get("model_label"),
            "device_label": self._find_label(DEVICE_OPTIONS, config.get("device")) or default_dev_label,
            "compute_type": config.get("compute_type") or default_compute,
            "cpu_threads": threads,
            # Preset lưu bằng giây; ô nhập hiển thị ms
            "off_start": int(round(_safe_float(config.get("timestamp_offset_start"), _D.timestamp_offset_start) * 1000)),
            "off_end": int(round(_safe_float(config.get("timestamp_offset_end"), _D.timestamp_offset_end) * 1000)),
            "language_label": lang_label,
            "formats": ["srt"],
            "beam_size": _safe_int(config.get("beam_size"), _D.whisper.beam_size),
            "temperature": _safe_float(config.get("temperature"), _D.whisper.temperature),
            "temp_fallback": bool(config.get("temperature_fallback", _D.whisper.temperature_fallback)),
            "hallucination": _safe_float(config.get("hallucination_silence_threshold"), _D.whisper.hallucination_silence_threshold),
            "repetition_penalty": _safe_float(config.get("repetition_penalty"), _D.whisper.repetition_penalty),
            "ngram": _safe_int(config.get("no_repeat_ngram_size"), _D.whisper.no_repeat_ngram_size),
            "condition_prev": bool(config.get("condition_on_previous_text", _D.whisper.condition_on_previous_text)),
            "prompt": str(config.get("custom_initial_prompt", _D.custom_initial_prompt) or ""),
            "vad_enabled": bool(config.get("vad_filter", _D.vad_filter)),
            "vad_model_label": self._find_label(VAD_MODELS, config.get("vad_model")) or self._find_label(VAD_MODELS, _D.vad_model),
            "vad_threshold": _safe_float(config.get("vad_threshold"), _D.vad_threshold),
            "vad_silence_ms": _safe_int(config.get("vad_min_silence_duration_ms", config.get("min_silence_duration_ms")), _D.min_silence_duration_ms),
            "speech_pad_ms": _safe_int(config.get("speech_pad_ms"), _D.speech_pad_ms),
            "forced_alignment": bool(config.get("forced_alignment", _D.forced_alignment)),
        }
