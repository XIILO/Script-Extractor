# -*- coding: utf-8 -*-
import os
import json
from typing import Any, Dict, List
from dataclasses import dataclass, field, asdict
from src.core.utils import AppEnvironment

from src.core.logger import logger  # logger chung của app: logger theo __name__ không có handler nên lỗi không vào file log

DEFAULT_SHORTCUTS: Dict[str, str] = {
    # Dự án & Tệp tin
    "new_project": "Ctrl+Alt+N",
    "open_project": "Ctrl+Alt+O",
    "save_project": "Ctrl+S",
    "add_media": "Ctrl+O",
    "open_script": "Ctrl+Shift+O",
    "save_as_script": "Ctrl+Shift+S",
    "export_xml": "Ctrl+E",
    "close_script": "Ctrl+W",
    "exit_app": "Ctrl+Q",
    # Chỉnh sửa & Media Pool
    "undo": "Ctrl+Z",
    "redo": "Ctrl+Y",
    "select_all": "Ctrl+A",
    "delete_selection": "Delete",
    "timeline_copy": "Ctrl+C",
    "timeline_cut": "Ctrl+X",
    "timeline_paste": "Ctrl+V",
    "group_clips": "Ctrl+G",
    "ungroup_clips": "Ctrl+Shift+G",
    "find_or_speed": "Ctrl+F",
    # Phát lại & Màn hình xem
    "play_pause": "Space",
    "play_pause_k": "K",
    "step_backward": "J",
    "step_forward": "L",
    "play_around": "Shift+K",
    "play_in_out": "Ctrl+Space",
    "step_backward_fast": "Shift+Left",
    "step_forward_fast": "Shift+Right",
    "toggle_mute": "Alt+M",
    "jump_start": "Shift+1",
    "jump_end": "Shift+3",
    "toggle_fullscreen": "F",
    # Khối phụ đề
    "caption_mark_in": "1",
    "caption_mark_out": "3",
    "razor_cut": "C",
    "split_block": "Ctrl+B",
    "join_blocks": "Ctrl+J",
    "jump_prev": "Ctrl+1",
    "jump_next": "Ctrl+3",
    "toggle_editor_mode": "Ctrl+Alt+T",
    "toggle_metadata": "Ctrl+M",
    # Công cụ timeline & Marker
    "tool_select": "V",
    "tool_track_forward": "A",
    "tool_track_backward": "Shift+A",
    "toggle_snap": "S",
    "zoom_in": "Ctrl+=",
    "zoom_out": "Ctrl+-",
    "zoom_reset": "Ctrl+0",
    "zoom_fit_toggle": "Z",
    "mark_in": "I",
    "mark_out": "O",
    "clear_in_out": "Ctrl+Shift+X",
    "trim_start_to_playhead": "Q",
    "trim_end_to_playhead": "E",
    "edge_to_playhead": "W",
    "toggle_enable": "Shift+E",
    "add_marker": "M",
    "marker_in": "[",
    "marker_out": "]",
    # Phím gộp 1 nút (bấm lần 1 = In, lần 2 = Out); mặc định trống để không chiếm phím của người dùng
    "toggle_in_out": "",
    "toggle_marker_region": "",
    "next_marker": "Shift+M",
    "prev_marker": "Ctrl+Shift+M",
    # Tác vụ & Điều hướng
    "run_ai": "F5",
    "recompute_or_regen": "Ctrl+R",
    "open_settings": "Ctrl+,",
    "go_home": "Ctrl+H",
    "toggle_ai_panel": "Ctrl+Alt+A",
    "page_media": "Shift+P",
    "page_script": "Shift+T",
    "page_audio": "Shift+S",
    "page_autoedit": "Ctrl+Alt+4",
}


DEFAULT_RECHUNK_CONFIG: Dict[str, Any] = {
    "mode": "smart",              # "smart" | "text" | "llm"
    # Nhịp thở AI
    "dwell_ms": 50,
    "drop_ratio": 0.80,
    "short_merge_gap_ms": 220,
    "hard_gap_ms": 350,
    "mms_tail_follow": True,
    "protect_connectors": True,
    "merge_runs": True,
    "use_vad_pacing": True,
    "use_mms_align": True,
    "mms_only_missing_words": True,
    "hybrid_max_words": 8,
    "hybrid_use_llm": False,
    # Chuẩn hiển thị
    "max_words": 14,
    "max_lines": 2,
    "max_chars_per_line": 42,
    "max_cps": 20.0,
    "min_duration_sec": 0.4,
    "max_duration_sec": 6.0,
    "min_gap_sec": 0.02,
    "use_punctuation": True,
    # AI ngữ nghĩa
    "llm_max_words": 12,
    "llm_max_chars_per_line": 42,
    "llm_max_lines": 2,
    # Dời mốc thời gian & Tuỳ chọn chung
    "offset_start_ms": 0,
    "offset_end_ms": 0,
    "scene_cut_aware": True,
    "auto_snap": True,
}


DEFAULT_BLOCK_EDIT_CONFIG: Dict[str, Any] = {
    # Cắt / Tách khối (Phím C & Ctrl+B)
    "split_align_target": "both",     # "both" | "right" | "left" | "none"
    "split_offset_start_ms": 0,       # Dời điểm đầu nửa phải (ms)
    "split_offset_end_ms": 0,         # Dời điểm cuối nửa trái (ms)
    "split_capitalize_second": True,  # Viết hoa chữ cái đầu của nửa tách ra
    "split_keep_gap_snap": False,     # Nối khít 2 nửa sau khi cắt (không chừa khe hở)
    # Gộp khối (Ctrl+J)
    "merge_timing_mode": "keep_outer",  # "keep_outer" | "tight_mms"
    "merge_offset_start_ms": 0,         # Dời điểm đầu sau khi gộp (ms)
    "merge_offset_end_ms": 0,           # Dời điểm cuối sau khi gộp (ms)
    "merge_lowercase_joined": True,     # Hạ chữ thường chữ đầu các khối nối sau
    # Sửa chữ trực tiếp trên khối
    "edit_auto_trim_edges": True,       # Tự co start/end theo mốc từ khi xoá chữ ở đầu/cuối khối
}


DEFAULT_LOCAL_LLM_CONFIG: Dict[str, Any] = {
    # Tối ưu mặc định cho llama-server: KV cache q8_0 + Flash Attention giảm ~50% RAM/VRAM KV và tăng tốc chú ý
    "context_tokens": 8192,      # Cửa sổ ngữ cảnh (-c)
    "max_reply_tokens": 2048,    # Giới hạn token trả lời (-n)
    "cache_type_k": "q8_0",      # K cache (-ctk): f16 | q8_0 | q4_0
    "cache_type_v": "q8_0",      # V cache (-ctv): f16 | q8_0 | q4_0
    "flash_attn": "on",          # Flash Attention (-fa): on | auto | off
    "threads": 0,                # Luồng sinh chữ (-t): 0 = Tự động (chừa 2 luồng UI)
    "threads_batch": 0,          # Luồng đọc prompt (-tb): 0 = Tự động (tận dụng nhân logic)
    "batch_size": 2048,          # Batch logic (-b)
    "ubatch_size": 512,          # Micro-batch vật lý (-ub)
    "gpu_mode": "auto",          # Thiết bị (-ngl): auto | gpu | cpu
}


DEFAULT_STT_VAD_CONFIG: Dict[str, Any] = {
    "enabled": False,
    "model": "firered",          # "firered" | "silero"
    "threshold": 0.50,
    "min_silence_ms": 120,
    "speech_pad_ms": 300,
}


DEFAULT_TTS_CONFIG: Dict[str, Any] = {
    "engine": "piper",
    "voice_id": "vi_VN-vais1000-medium",
    "linked_dirs": [],
}


DEFAULT_PREVIEW_CAPTION_STYLE: Dict[str, Any] = {
    "enabled": True,                  # Hiển thị phụ đề trên khung xem & toàn màn hình
    "font_family": "",                # "" = font mặc định hệ thống
    "font_size_pct": 100,             # Tỉ lệ cỡ chữ (% so với chuẩn, 60..220%)
    "font_weight": "semibold",        # "normal" | "medium" | "semibold" | "bold"
    "italic": False,                  # Chữ nghiêng
    "text_color": "#FFFFFF",          # Màu chữ (#RRGGBB)
    "text_opacity": 96,               # Độ mờ chữ (20..100%)
    "bg_enabled": True,               # Bật/tắt nền hộp phụ đề
    "bg_color": "#0C0C10",            # Màu nền hộp (#RRGGBB)
    "bg_opacity": 55,                 # Độ mờ nền hộp (0..100%)
    "bg_radius": 6,                   # Bo góc nền (0..24 px)
    "outline_enabled": False,         # Viền chữ (Outline)
    "outline_color": "#000000",       # Màu viền chữ (#RRGGBB)
    "outline_width": 2,               # Độ dày viền (1..6 px)
    "shadow_enabled": True,           # Đổ bóng chữ
    "position": "bottom",             # "bottom" | "middle" | "top"
    "margin_v_pct": 6,                # Khoảng cách từ mép trên/dưới (% chiều cao video, 2..30%)
    "max_width_pct": 78,              # Chiều rộng tối đa (% chiều rộng video, 40..95%)
}


def _norm_hex_color(raw: Any, fallback: str) -> str:
    txt = str(raw or "").strip()
    if len(txt) == 7 and txt.startswith("#"):
        hex_part = txt[1:]
        if all(c in "0123456789abcdefABCDEF" for c in hex_part):
            return "#" + hex_part.upper()
    return fallback


@dataclass
class SystemSettings:
    """Domain Model lưu trữ toàn bộ các cờ tính năng, tham số hệ thống và phím tắt tùy biến."""
    # Mặc định cho preset chưa lưu thiết bị/kiểu tính toán (không còn ô chỉnh riêng: Cấu hình AI đã có)
    default_device: str = "auto"          # 'auto', 'cuda', 'cpu'
    default_compute_type: str = "int8"    # 'float16', 'int8', 'float32'
    auto_cleanup_temp_files: bool = True
    max_history_steps: int = 30
    custom_models_dir: str = ""
    show_clip_names_on_waveform: bool = True
    # Thông báo góc màn hình loại thông tin/thành công (mặc định tắt); cảnh báo và lỗi luôn hiện để không bỏ lỡ thao tác thất bại
    show_info_toasts: bool = False
    # Tự động nạp kèm tệp phụ đề (.srt/.vtt) cùng tên khi đưa media vào Media Pool hoặc Timeline
    auto_import_srt_with_media: bool = True
    # Tự động tái cấu trúc khối ngay sau khi trích xuất xong (cấu hình hợp nhất từ tab Rechunk)
    auto_rechunk_after_generate: bool = True
    rechunk_config: Dict[str, Any] = field(default_factory=lambda: dict(DEFAULT_RECHUNK_CONFIG))
    # Quy tắc chi tiết khi Cắt (C / Ctrl+B), Gộp (Ctrl+J) và Sửa chữ trên khối phụ đề
    block_edit_config: Dict[str, Any] = field(default_factory=lambda: dict(DEFAULT_BLOCK_EDIT_CONFIG))
    # Snap phụ đề: ngưỡng khoảng hở tối đa (ms) và mép được kéo khi nối hai khối liền nhau
    # 'out' = kéo đuôi khối trước, 'in' = kéo đầu khối sau, 'center' = chia đôi khoảng hở
    snap_gap_ms: int = 800
    snap_mode: str = "out"
    # Dịch phụ đề (Cài đặt -> Cấu hình AI -> LLM): lệnh trong menu chạy thẳng theo các giá trị này
    translate_language: str = "en"        # mã trong subtitle_translator.TARGET_LANGUAGES
    translate_mode: str = "smart_balanced"  # 'smart_balanced' (Điểm ngọt theo cấu hình gốc) | 'smart_sentence' (Gộp câu) | 'line_by_line' (1-1)
    translate_style: str = "natural"      # id trong BUILTIN_TRANSLATION_STYLES hoặc custom_translation_styles
    custom_translation_styles: List[Dict[str, str]] = field(default_factory=list)  # [{"id", "name", "instruction"}]
    translate_engine: str = "builtin"     # 'builtin' = model trên máy | 'provider' = nhà cung cấp LLM đã cấu hình
    translate_builtin_model: str = "gemma-4-e2b"  # 'gemma-4-e2b' | 'qwen3.5-4b-q4' | 'qwen3.5-2b-q4'
    translate_output: str = "replace"     # 'replace' | 'new_track' | 'srt'
    enable_spellcheck: bool = True        # Bật/tắt lệnh Sửa chính tả (AI) trong menu ngữ cảnh & menu Chỉnh sửa
    auto_spellcheck_after_generate: bool = False  # Tự động chạy Sửa chính tả (AI) mỗi khi tạo xong phụ đề mới
    keep_local_llm_warm: bool = True    # Kích hoạt sẵn model LLM trong RAM khi mở app & giữ ấm giữa các lượt gọi
    # Tham số tối ưu & cấu hình runtime cho LLM tích hợp (llama-server)
    local_llm_config: Dict[str, Any] = field(default_factory=lambda: dict(DEFAULT_LOCAL_LLM_CONFIG))
    # Cấu hình lọc giọng nói (VAD) cho quá trình nhận dạng STT (tab Cấu hình AI -> Lọc thoại VAD)
    stt_vad_config: Dict[str, Any] = field(default_factory=lambda: dict(DEFAULT_STT_VAD_CONFIG))
    # Khung liên kết mô hình giọng đọc (TTS - Piper): lưu engine, voice mặc định & thư mục liên kết ngoài
    tts_config: Dict[str, Any] = field(default_factory=lambda: dict(DEFAULT_TTS_CONFIG))
    # Chế độ đặt vị trí khi kéo thả SRT từ Media Pool xuống Timeline: 'ask' | 'from_start' | 'from_playhead'
    srt_drop_placement: str = "ask"
    # DEPRECATED: app chỉ còn MỘT theme sáng. Giữ khoá để bản main.py/code cũ còn đọc
    # `settings.theme_mode` không bị AttributeError khi patch chỉ cập nhật một phần tệp.
    theme_mode: str = "light"
    # Tiền xử lý audio trước Whisper (trang Âm thanh): mặc định tắt để đưa âm thanh gốc sạch vào Whisper/VAD
    # (tránh loudnorm 1 lượt kéo ồn nền / pumping ở khoảng lặng); chỉ bật thủ công với clip thu quá nhỏ hoặc méo.
    preprocess_loudnorm: bool = False
    preprocess_highpass: bool = False
    preprocess_denoise: bool = False
    shortcuts: Dict[str, str] = field(default_factory=lambda: dict(DEFAULT_SHORTCUTS))
    preview_caption_style: Dict[str, Any] = field(default_factory=lambda: dict(DEFAULT_PREVIEW_CAPTION_STYLE))
    # Preset Marker vùng: [{"name", "color", "note"}] — CRUD ở menu chuột phải timeline
    marker_presets: List[Dict[str, str]] = field(default_factory=list)
    recent_projects: List[str] = field(default_factory=list)  # Đường dẫn .sesproj, mới mở nhất trước (trang chủ)
    dashboard_layout: str = "block"       # 'block' | 'list' trên giao diện chính dự án
    dashboard_layout_user_set: bool = False   # người dùng đã chủ động đổi bố cục (mặc định là khối)
    update_manifest_url: str = "https://github.com/XIILO/Script-Extractor/releases/latest/download/latest.json"
    auto_check_updates: bool = True
    skipped_update_version: str = ""
    # Phiên bản schema cấu hình để di chuyển mặc định 1 lần khi nâng cấp:
    # 2 = bật MMS-300M mặc định; 3 = checkpoint TinyASR + FireRedVAD + MMS-300M + Piper TTS & xóa Whisper cũ.
    settings_schema_version: int = 3


class SystemSettingsManager:
    """
    Service Singleton quản lý lưu/đọc cấu hình hệ thống xuống tệp JSON an toàn.
    """
    _instance = None

    def __new__(cls, *args, **kwargs):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance

    def __init__(self, base_dir: str | None = None):
        if getattr(self, "_initialized", False):
            return
        # Cùng một thư mục cài: GUI và CLI dùng chung <exe_dir>/config/system_settings.json.
        # Không dò hay lưu đường dẫn cài đặt ở nơi khác (máy khách có thể cài bất kỳ thư mục nào).
        self.base_dir = base_dir or AppEnvironment.get_base_dir()
        self.config_path = os.path.join(self.base_dir, "config", "system_settings.json")
        self.settings = SystemSettings()
        self.last_load_error = ""
        self.load()
        self._initialized = True

    def _apply_checkpoint_3_cleanup(self) -> None:
        """Thực thi dọn model Whisper cũ và chuyển preset Mặc Định sang TinyASR đúng 1 lần khi lên schema 3."""
        try:
            from src.engines import model_manager as mm

            seen: set[str] = set()
            candidates = [os.path.join(self.base_dir, "models")]
            custom = (getattr(self.settings, "custom_models_dir", "") or "").strip()
            if custom:
                candidates.append(custom)
            for mdir in candidates:
                norm = os.path.normcase(os.path.normpath(mdir))
                if norm in seen:
                    continue
                seen.add(norm)
                mm.purge_legacy_whisper_models(models_dir=mdir)
            mm.migrate_default_preset_to_tinyasr(self.base_dir)
        except Exception as ex:
            logger.warning(f"Lỗi dọn checkpoint 3: {ex}")

    def load(self) -> SystemSettings:
        self.last_load_error = ""
        if not os.path.exists(self.config_path):
            self._apply_checkpoint_3_cleanup()
            if not self.save():
                self.last_load_error = f"Không tạo được file cấu hình: {self.config_path}"
            return self.settings

        migrated = False
        try:
            with open(self.config_path, "r", encoding="utf-8") as f:
                raw_data = json.load(f)
            if isinstance(raw_data, dict):
                try:
                    raw_schema = int(raw_data.get("settings_schema_version", 1) or 1)
                except (TypeError, ValueError):
                    raw_schema = 1
                for k, v in raw_data.items():
                    if hasattr(self.settings, k):
                        setattr(self.settings, k, self._coerce(k, v))
                # Di chuyển 1 lần từ bản cũ (< v2.1.51): bật MMS-300M mặc định thay cho Whisper DTW;
                # sau khi nâng lên schema 2, nếu người dùng chủ động tắt sẽ luôn được tôn trọng.
                if raw_schema < 2:
                    if isinstance(self.settings.rechunk_config, dict):
                        self.settings.rechunk_config["use_mms_align"] = True
                    self.settings.settings_schema_version = 2
                    migrated = True
                # Checkpoint 3: xóa cứng model CTranslate2 Whisper cũ, chuyển preset Mặc Định sang TinyASR.
                if raw_schema < 3:
                    self._apply_checkpoint_3_cleanup()
                    if not isinstance(self.settings.tts_config, dict) or not self.settings.tts_config:
                        self.settings.tts_config = dict(DEFAULT_TTS_CONFIG)
                    self.settings.settings_schema_version = 3
                    migrated = True
        except Exception as ex:
            self.last_load_error = f"Lỗi đọc file system_settings.json: {ex}"
            logger.error(f"Lỗi đọc file system_settings.json: {ex}", exc_info=True)
        if not (getattr(self.settings, "update_manifest_url", "") or "").strip():
            self.settings.update_manifest_url = SystemSettings.update_manifest_url
        if migrated:
            self.save()
        return self.settings

    def reload(self) -> SystemSettings:
        """Đọc lại file cấu hình từ đĩa, bỏ giá trị đang giữ trong bộ nhớ.

        Dùng khi tiến trình khác (CLI do AI chạy) vừa ghi file cấu hình trong lúc ứng dụng
        đang mở — ví dụ `recent_projects` có dự án mới cần hiện ngay ở trang chủ.
        Chỉ đổi `self.settings` khi file đọc được và JSON hợp lệ: file đang bị ghi dở hoặc
        hỏng thì giữ nguyên bản trong bộ nhớ, tránh lần `save()` sau ghi đè mất cấu hình.
        """
        if not os.path.exists(self.config_path):
            self.last_load_error = f"Không tìm thấy file cấu hình: {self.config_path}"
            return self.settings
        try:
            with open(self.config_path, "r", encoding="utf-8") as f:
                json.load(f)
        except (OSError, ValueError) as ex:
            self.last_load_error = f"Không đọc được file cấu hình: {ex}"
            return self.settings
        self.settings = SystemSettings()
        return self.load()

    @staticmethod
    def _coerce(key: str, value: Any) -> Any:
        """
        Ép giá trị đọc từ JSON (người dùng có thể sửa tay) về đúng kiểu của mặc định.
        Sai kiểu thì dùng mặc định: giá trị như port="abc" đưa thẳng vào QSpinBox sẽ làm crash dialog.
        """
        default = getattr(SystemSettings(), key)
        if key == "shortcuts":
            merged = dict(DEFAULT_SHORTCUTS)
            if isinstance(value, dict):
                merged.update({str(a): str(s) for a, s in value.items()})
            return merged
        if key == "marker_presets":
            from src.core.marker_presets import sanitize_presets
            return sanitize_presets(value)
        if key == "rechunk_config":
            merged = dict(DEFAULT_RECHUNK_CONFIG)
            if isinstance(value, dict):
                for rk, def_v in DEFAULT_RECHUNK_CONFIG.items():
                    if rk not in value:
                        continue
                    rv = value[rk]
                    try:
                        if isinstance(def_v, bool):
                            merged[rk] = rv if isinstance(rv, bool) else def_v
                        elif isinstance(def_v, int):
                            merged[rk] = int(rv)
                        elif isinstance(def_v, float):
                            merged[rk] = float(rv)
                        elif isinstance(def_v, str):
                            merged[rk] = rv if isinstance(rv, str) else def_v
                    except (TypeError, ValueError):
                        pass
            if merged.get("mode") not in ("smart", "text", "llm"):
                merged["mode"] = "smart"
            merged["short_merge_gap_ms"] = max(0, min(800, int(merged.get("short_merge_gap_ms", 220))))
            merged["hard_gap_ms"] = max(150, min(1500, int(merged.get("hard_gap_ms", 350))))
            return merged
        if key == "block_edit_config":
            merged = dict(DEFAULT_BLOCK_EDIT_CONFIG)
            if isinstance(value, dict):
                for bk, def_v in DEFAULT_BLOCK_EDIT_CONFIG.items():
                    if bk not in value:
                        continue
                    bv = value[bk]
                    try:
                        if isinstance(def_v, bool):
                            merged[bk] = bv if isinstance(bv, bool) else def_v
                        elif isinstance(def_v, int):
                            merged[bk] = int(bv)
                        elif isinstance(def_v, str):
                            merged[bk] = bv if isinstance(bv, str) else def_v
                    except (TypeError, ValueError):
                        pass
            if merged.get("split_align_target") not in ("both", "right", "left", "none"):
                merged["split_align_target"] = "both"
            if merged.get("merge_timing_mode") not in ("keep_outer", "tight_mms"):
                merged["merge_timing_mode"] = "keep_outer"
            merged["split_offset_start_ms"] = max(-1000, min(1000, int(merged["split_offset_start_ms"])))
            merged["split_offset_end_ms"] = max(-1000, min(2000, int(merged["split_offset_end_ms"])))
            merged["merge_offset_start_ms"] = max(-1000, min(1000, int(merged["merge_offset_start_ms"])))
            merged["merge_offset_end_ms"] = max(-1000, min(2000, int(merged["merge_offset_end_ms"])))
            return merged
        if key == "local_llm_config":
            merged = dict(DEFAULT_LOCAL_LLM_CONFIG)
            if isinstance(value, dict):
                for lk, def_v in DEFAULT_LOCAL_LLM_CONFIG.items():
                    if lk not in value:
                        continue
                    lv = value[lk]
                    try:
                        if isinstance(def_v, int):
                            merged[lk] = int(lv)
                        elif isinstance(def_v, str):
                            merged[lk] = lv if isinstance(lv, str) else def_v
                    except (TypeError, ValueError):
                        pass
            merged["context_tokens"] = max(512, min(65536, int(merged["context_tokens"])))
            merged["max_reply_tokens"] = max(128, min(16384, int(merged["max_reply_tokens"])))
            if merged.get("cache_type_k") not in ("f16", "q8_0", "q4_0", "bf16", "f32"):
                merged["cache_type_k"] = "q8_0"
            if merged.get("cache_type_v") not in ("f16", "q8_0", "q4_0", "bf16", "f32"):
                merged["cache_type_v"] = "q8_0"
            if merged.get("flash_attn") not in ("on", "auto", "off"):
                merged["flash_attn"] = "on"
            merged["threads"] = max(0, min(128, int(merged["threads"])))
            merged["threads_batch"] = max(0, min(128, int(merged["threads_batch"])))
            merged["batch_size"] = max(128, min(8192, int(merged["batch_size"])))
            merged["ubatch_size"] = max(64, min(merged["batch_size"], int(merged["ubatch_size"])))
            if merged.get("gpu_mode") not in ("auto", "gpu", "cpu"):
                merged["gpu_mode"] = "auto"
            return merged
        if key == "stt_vad_config":
            merged = dict(DEFAULT_STT_VAD_CONFIG)
            if isinstance(value, dict):
                for vk, def_v in DEFAULT_STT_VAD_CONFIG.items():
                    if vk not in value:
                        continue
                    vv = value[vk]
                    try:
                        if isinstance(def_v, bool):
                            merged[vk] = vv if isinstance(vv, bool) else def_v
                        elif isinstance(def_v, int):
                            merged[vk] = int(vv)
                        elif isinstance(def_v, float):
                            merged[vk] = float(vv)
                        elif isinstance(def_v, str):
                            merged[vk] = vv if isinstance(vv, str) else def_v
                    except (TypeError, ValueError):
                        pass
            if merged.get("model") not in ("firered", "silero"):
                merged["model"] = "firered"
            merged["threshold"] = max(0.10, min(0.95, float(merged.get("threshold", 0.50))))
            merged["min_silence_ms"] = max(100, min(3000, int(merged.get("min_silence_ms", 120))))
            merged["speech_pad_ms"] = max(0, min(1000, int(merged.get("speech_pad_ms", 300))))
            return merged
        if key == "tts_config":
            merged = dict(DEFAULT_TTS_CONFIG)
            if isinstance(value, dict):
                eng = str(value.get("engine", merged["engine"]) or merged["engine"]).strip().lower()
                merged["engine"] = eng if eng in ("piper",) else "piper"
                vid = str(value.get("voice_id", merged["voice_id"]) or merged["voice_id"]).strip()
                if vid:
                    merged["voice_id"] = vid
                raw_dirs = value.get("linked_dirs", [])
                if isinstance(raw_dirs, list):
                    seen_dirs: set[str] = set()
                    clean_dirs: list[str] = []
                    for d in raw_dirs:
                        s = str(d or "").strip()
                        if not s:
                            continue
                        norm_k = os.path.normcase(os.path.normpath(s))
                        if norm_k not in seen_dirs:
                            seen_dirs.add(norm_k)
                            clean_dirs.append(os.path.normpath(s))
                    merged["linked_dirs"] = clean_dirs
            return merged
        if key == "preview_caption_style":
            merged = dict(DEFAULT_PREVIEW_CAPTION_STYLE)
            if isinstance(value, dict):
                for pk, def_v in DEFAULT_PREVIEW_CAPTION_STYLE.items():
                    if pk not in value:
                        continue
                    pv = value[pk]
                    try:
                        if isinstance(def_v, bool):
                            merged[pk] = pv if isinstance(pv, bool) else def_v
                        elif isinstance(def_v, int):
                            merged[pk] = int(pv)
                        elif isinstance(def_v, str):
                            merged[pk] = pv if isinstance(pv, str) else def_v
                    except (TypeError, ValueError):
                        pass
            merged["font_family"] = str(merged.get("font_family", "") or "").strip()
            merged["font_size_pct"] = max(60, min(220, int(merged["font_size_pct"])))
            if merged.get("font_weight") not in ("normal", "medium", "semibold", "bold"):
                merged["font_weight"] = "semibold"
            merged["text_color"] = _norm_hex_color(merged.get("text_color"), "#FFFFFF")
            merged["text_opacity"] = max(20, min(100, int(merged["text_opacity"])))
            merged["bg_color"] = _norm_hex_color(merged.get("bg_color"), "#0C0C10")
            merged["bg_opacity"] = max(0, min(100, int(merged["bg_opacity"])))
            merged["bg_radius"] = max(0, min(24, int(merged["bg_radius"])))
            merged["outline_color"] = _norm_hex_color(merged.get("outline_color"), "#000000")
            merged["outline_width"] = max(1, min(6, int(merged["outline_width"])))
            if merged.get("position") not in ("bottom", "middle", "top"):
                merged["position"] = "bottom"
            merged["margin_v_pct"] = max(2, min(30, int(merged["margin_v_pct"])))
            merged["max_width_pct"] = max(40, min(95, int(merged["max_width_pct"])))
            return merged
        if key == "custom_translation_styles":
            if not isinstance(value, list):
                return []
            cleaned: list[dict[str, str]] = []
            seen_ids: set[str] = set()
            for item in value:
                if not isinstance(item, dict):
                    continue
                sid = str(item.get("id", "")).strip()
                name = str(item.get("name", "")).strip()
                instr = str(item.get("instruction", "")).strip()
                if sid and name and instr and sid not in seen_ids:
                    seen_ids.add(sid)
                    cleaned.append({"id": sid, "name": name, "instruction": instr})
            return cleaned
        try:
            if isinstance(default, bool):
                return value if isinstance(value, bool) else default
            if isinstance(default, int):
                coerced = int(value)
                return max(1, coerced) if key == "max_history_steps" else coerced
            if isinstance(default, str):
                if key == "srt_drop_placement" and value not in ("ask", "from_start", "from_playhead"):
                    return default
                if key == "translate_output" and value not in ("replace", "new_track", "srt"):
                    return default
                if key == "translate_mode" and value not in ("smart_balanced", "smart_sentence", "line_by_line"):
                    return default
                return value if isinstance(value, str) else default
            if isinstance(default, list):
                return [str(x) for x in value] if isinstance(value, list) else default
        except (TypeError, ValueError):
            pass
        logger.warning(f"system_settings.json: giá trị '{key}'={value!r} không hợp lệ, dùng mặc định {default!r}")
        return default

    def save(self) -> bool:
        try:
            os.makedirs(os.path.dirname(self.config_path), exist_ok=True)
            temp_path = self.config_path + ".tmp"
            with open(temp_path, "w", encoding="utf-8") as f:
                json.dump(asdict(self.settings), f, ensure_ascii=False, indent=2)
            try:
                os.replace(temp_path, self.config_path)
            except OSError:
                if os.path.exists(self.config_path):
                    os.remove(self.config_path)
                os.rename(temp_path, self.config_path)
            return True
        except Exception as ex:
            logger.error(f"Lỗi ghi file system_settings.json: {ex}", exc_info=True)
            return False

    def get_rechunk_config(self, *, has_audio: bool = True, vad_available: bool = True, mms_available: bool = True) -> Dict[str, Any]:
        """Trả về bản sao cấu hình Rechunk hợp nhất hiện tại (kèm snap & tự chạy sau tạo phụ đề)."""
        s = self.settings
        cfg = dict(DEFAULT_RECHUNK_CONFIG)
        if isinstance(getattr(s, "rechunk_config", None), dict):
            cfg.update(s.rechunk_config)
        if not has_audio and cfg.get("mode") == "smart":
            cfg["mode"] = "text"
        cfg["use_vad_pacing"] = bool(cfg.get("use_vad_pacing", True)) and vad_available
        cfg["use_mms_align"] = bool(cfg.get("use_mms_align", True)) and mms_available
        cfg["scene_cut_aware"] = bool(cfg.get("scene_cut_aware", True)) and has_audio
        cfg["auto_rechunk_after_generate"] = bool(getattr(s, "auto_rechunk_after_generate", True))
        cfg["snap_mode"] = str(getattr(s, "snap_mode", "out") or "out")
        cfg["snap_gap_ms"] = int(getattr(s, "snap_gap_ms", 800))
        return cfg

    def save_rechunk_config(
        self,
        cfg: Dict[str, Any],
        *,
        auto_rechunk_after_generate: bool | None = None,
        snap_mode: str | None = None,
        snap_gap_ms: int | None = None,
    ) -> bool:
        """Lưu bền vững cấu hình Rechunk + Snap + Tự động sau trích xuất làm mặc định thống nhất."""
        merged = dict(DEFAULT_RECHUNK_CONFIG)
        if isinstance(self.settings.rechunk_config, dict):
            merged.update(self.settings.rechunk_config)
        for k in DEFAULT_RECHUNK_CONFIG:
            if k in cfg and cfg[k] is not None:
                merged[k] = cfg[k]
        # Map riêng trường UI tab AI ngữ nghĩa nếu caller truyền theo chuẩn get_configuration()
        if cfg.get("mode") == "llm":
            if "max_words" in cfg:
                merged["llm_max_words"] = int(cfg["max_words"])
            if "max_chars_per_line" in cfg and cfg["max_chars_per_line"] is not None:
                merged["llm_max_chars_per_line"] = int(cfg["max_chars_per_line"])
            if "max_lines" in cfg:
                merged["llm_max_lines"] = int(cfg["max_lines"])
        elif cfg.get("mode") == "text":
            for tk in ("max_words", "max_chars_per_line", "max_lines", "max_cps",
                       "min_duration_sec", "max_duration_sec", "min_gap_sec", "use_punctuation"):
                if tk in cfg:
                    merged[tk] = cfg[tk]
        self.settings.rechunk_config = self._coerce("rechunk_config", merged)
        if auto_rechunk_after_generate is not None:
            self.settings.auto_rechunk_after_generate = bool(auto_rechunk_after_generate)
        elif "auto_rechunk_after_generate" in cfg:
            self.settings.auto_rechunk_after_generate = bool(cfg["auto_rechunk_after_generate"])
        sm = snap_mode if snap_mode is not None else cfg.get("snap_mode")
        if sm in ("out", "in", "center"):
            self.settings.snap_mode = sm
        sg = snap_gap_ms if snap_gap_ms is not None else cfg.get("snap_gap_ms")
        if sg is not None:
            self.settings.snap_gap_ms = max(50, min(5000, int(sg)))
        return self.save()

    def get_block_edit_config(self) -> Dict[str, Any]:
        """Trả về bản sao cấu hình Cắt & Gộp khối hiện tại (kèm snap_mode đang dùng)."""
        s = self.settings
        cfg = dict(DEFAULT_BLOCK_EDIT_CONFIG)
        if isinstance(getattr(s, "block_edit_config", None), dict):
            cfg.update(s.block_edit_config)
        cfg["snap_mode"] = str(getattr(s, "snap_mode", "out") or "out")
        return cfg

    def get_preview_caption_style(self) -> Dict[str, Any]:
        """Trả về bản sao đã chuẩn hoá của cấu hình hiển thị phụ đề trên khung xem & toàn màn hình."""
        raw = getattr(self.settings, "preview_caption_style", None)
        return self._coerce("preview_caption_style", raw if isinstance(raw, dict) else {})

    def save_preview_caption_style(self, style: Dict[str, Any]) -> bool:
        self.settings.preview_caption_style = self._coerce("preview_caption_style", style)
        return self.save()

    def reset_to_defaults(self) -> None:
        self.settings = SystemSettings()
        self.save()
