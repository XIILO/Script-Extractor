# -*- coding: utf-8 -*-
import os
import json
import pathlib
from urllib.parse import quote, unquote
from src.core.logger import logger
from src.core.utils import AppEnvironment

ROOT_DIR = AppEnvironment.get_base_dir()
ASSETS_DIR = os.path.join(ROOT_DIR, "assets")
TEMP_ASSETS_DIR = os.path.join(ASSETS_DIR, "temp")
BACKGROUND_DIR = os.path.join(ASSETS_DIR, "background")
PROFILES_DIR = os.path.join(ROOT_DIR, "profiles")
TEMPLATES_DIR = os.path.join(ROOT_DIR, "templates")
INPUT_DIR = os.path.join(ROOT_DIR, "input")
OUTPUT_DIR = os.path.join(ROOT_DIR, "output")

JSON_INPUT_PATH = os.path.join(INPUT_DIR, "timeline_events.json")
SRT_PATH = os.path.join(INPUT_DIR, "subtitles.srt")

ASSET_CATEGORIES = [
    "background",
    "broll",
    "motions",
    "music",
    "sfx"
]

def format_file_uri(file_path: str, schema: str = "premiere") -> str:
    """
    Bộ chuyển đổi đường dẫn tập tin đa hình cho các phần mềm NLE:
    - Phòng vệ tự động (Idempotent): Nếu đầu vào đã là URI, giải mã ngược về OS path trước.
    - 'premiere' / 'davinci': file://localhost/C%3a/path (Chuẩn FCP7 XML / FCP X)
    - 'raw': Đường dẫn tuyệt đối chuẩn hệ điều hành
    """
    if not file_path:
        return ""

    clean_str = str(file_path).strip()
    if clean_str.startswith("file://localhost/"):
        clean_str = unquote(clean_str[len("file://localhost/"):])
    elif clean_str.startswith("file:///"):
        clean_str = unquote(clean_str[len("file:///"):])
    elif clean_str.startswith("file://"):
        clean_str = unquote(clean_str[len("file://"):])

    resolved = pathlib.Path(clean_str).resolve()
    as_posix = resolved.as_posix()
    drive = resolved.drive

    if schema == "raw":
        return str(resolved)

    if schema in ("premiere", "davinci"):
        if drive:
            drive_letter = drive[0]
            rest_path = as_posix[len(drive):]
            encoded_rest = quote(rest_path, safe="/")
            return f"file://localhost/{drive_letter}%3a{encoded_rest}"
        encoded_path = quote(as_posix, safe="/")
        if not encoded_path.startswith("/"):
            encoded_path = "/" + encoded_path
        return f"file://localhost{encoded_path}"

    return resolved.as_uri()

def path_to_premiere_uri(file_path: str) -> str:
    """Alias tương thích ngược cho Premiere Pro FCP XML URI."""
    return format_file_uri(file_path, schema="premiere")

DEFAULT_PROFILE = {
    "project_format": "vertical",
    "cut_source": "caption",
    "remove_silence": False,
    "pad_in_sec": 0.25,
    "pad_out_sec": 0.30,
    "min_silence_sec": 0.50,
    "cut_mode": "silence_only",
    "apply_cut_inpoint": True,
    "apply_cut_outpoint": True,
    "apply_cut_merged_point": True,
    "source_video_rotation": 0,
    "video_default_scale": 100,
    "video_zoom_min": 110,
    "video_zoom_max": 125,
    "zoom_interval_min": 2,
    "zoom_interval_max": 4,
    "bgm_volume_db": -18,
    "bgm_ducking": True,
    "sticker_default_scale": 50,
    "sticker_max_duration_sec": 3.5,
    "sticker_positions": ["center", "top_left", "top_right", "bottom_left", "bottom_right"],
    "framing_preset": "rule_of_thirds",
    "camera_framing": {
        "focus_x": 0.0,
        "focus_y": -0.15
    },
    "position_map": {
        "center": {"x": 0.0, "y": 0.0},
        "top_right": {"x": 0.35, "y": -0.35},
        "bottom_left": {"x": -0.35, "y": 0.35},
        "top_left": {"x": -0.35, "y": -0.35},
        "bottom_right": {"x": 0.35, "y": 0.35}
    },
    "image_buffer_duration_frames": 864000
}

def load_profile(profile_name="default.json") -> dict:
    """Nạp cấu hình profile kèm cơ chế an toàn fallback."""
    profile_path = os.path.join(PROFILES_DIR, profile_name)
    if os.path.exists(profile_path):
        try:
            with open(profile_path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
                return {**DEFAULT_PROFILE, **loaded}
        except Exception as e:
            logger.error(f"Lỗi đọc profile '{profile_name}': {e}. Dùng profile mặc định.")
    return DEFAULT_PROFILE.copy()
