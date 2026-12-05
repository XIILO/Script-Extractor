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


@dataclass
class SystemSettings:
    """Domain Model lưu trữ toàn bộ các cờ tính năng, tham số hệ thống và phím tắt tùy biến."""
    enable_api_server: bool = True
    api_server_port: int = 8765
    api_server_host: str = "127.0.0.1"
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
    # Tự động tái cấu trúc khối ngay sau khi trích xuất xong (preset "Nhịp thở", chỉ chẻ thêm)
    auto_rechunk_after_generate: bool = True
    # Snap phụ đề: ngưỡng khoảng hở tối đa (ms) và mép được kéo khi nối hai khối liền nhau
    # 'out' = kéo đuôi khối trước, 'in' = kéo đầu khối sau, 'center' = chia đôi khoảng hở
    snap_gap_ms: int = 800
    snap_mode: str = "out"
    # Chế độ đặt vị trí khi kéo thả SRT từ Media Pool xuống Timeline: 'ask' | 'from_start' | 'from_playhead'
    srt_drop_placement: str = "ask"
    theme_mode: str = "light"             # 'light', 'dark', 'system'
    # Tiền xử lý audio trước Whisper (trang Âm thanh): mặc định tắt để đưa âm thanh gốc sạch vào Whisper/VAD
    # (tránh loudnorm 1 lượt kéo ồn nền / pumping ở khoảng lặng); chỉ bật thủ công với clip thu quá nhỏ hoặc méo.
    preprocess_loudnorm: bool = False
    preprocess_highpass: bool = False
    preprocess_denoise: bool = False
    shortcuts: Dict[str, str] = field(default_factory=lambda: dict(DEFAULT_SHORTCUTS))
    recent_projects: List[str] = field(default_factory=list)  # Đường dẫn .sesproj, mới mở nhất trước (trang chủ)
    dashboard_layout: str = "block"       # 'block' | 'list' trên giao diện chính dự án
    update_manifest_url: str = "https://github.com/XIILO/Script-Extractor/releases/latest/download/latest.json"
    auto_check_updates: bool = True
    skipped_update_version: str = ""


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
        self.base_dir = base_dir or AppEnvironment.get_base_dir()
        self.config_path = os.path.join(self.base_dir, "config", "system_settings.json")
        self.settings = SystemSettings()
        self.load()
        self._initialized = True

    def load(self) -> SystemSettings:
        if not os.path.exists(self.config_path):
            self.save()
            return self.settings

        try:
            with open(self.config_path, "r", encoding="utf-8") as f:
                raw_data = json.load(f)
            if isinstance(raw_data, dict):
                for k, v in raw_data.items():
                    if hasattr(self.settings, k):
                        setattr(self.settings, k, self._coerce(k, v))
        except Exception as ex:
            logger.error(f"Lỗi đọc file system_settings.json: {ex}", exc_info=True)
        if not (getattr(self.settings, "update_manifest_url", "") or "").strip():
            self.settings.update_manifest_url = SystemSettings.update_manifest_url
        return self.settings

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
        try:
            if isinstance(default, bool):
                return value if isinstance(value, bool) else default
            if isinstance(default, int):
                coerced = int(value)
                if key == "api_server_port" and not (1024 <= coerced <= 65535):
                    return default
                return max(1, coerced) if key == "max_history_steps" else coerced
            if isinstance(default, str):
                if key == "srt_drop_placement" and value not in ("ask", "from_start", "from_playhead"):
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

    def reset_to_defaults(self) -> None:
        self.settings = SystemSettings()
        self.save()
