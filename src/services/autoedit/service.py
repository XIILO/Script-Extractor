# -*- coding: utf-8 -*-
import os
import json
from typing import Dict, Any, Tuple
from src.core.logger import logger
from src.services.autoedit import config
from src.services.autoedit.media_utils import scan_folder, cleanup_workspace
from src.services.autoedit.prompt_engine import generate_director_prompt
from src.services.autoedit.timeline_engine import compute_initial_timeline
from src.services.autoedit.renderer import ExporterRegistry

class AutoEditService:
    """Facade Service tập trung điều phối toàn bộ nghiệp vụ dựng video tự động."""

    @staticmethod
    def reset_workspace() -> None:
        cleanup_workspace()

    @staticmethod
    def save_events_json(json_content: str) -> Tuple[bool, str, int]:
        content = json_content.strip()
        if not content:
            if os.path.exists(config.JSON_INPUT_PATH):
                os.remove(config.JSON_INPUT_PATH)
            return True, "JSON rỗng (đã xóa sự kiện)", 0
        try:
            parsed = json.loads(content)
            if not isinstance(parsed, list):
                return False, "Dữ liệu Events phải là một mảng JSON (Array).", 0
            os.makedirs(config.INPUT_DIR, exist_ok=True)
            with open(config.JSON_INPUT_PATH, "w", encoding="utf-8") as f:
                json.dump(parsed, f, indent=2, ensure_ascii=False)
            return True, f"Hợp lệ: {len(parsed)} sự kiện (đã lưu)", len(parsed)
        except Exception as e:
            return False, f"Lỗi cú pháp JSON: {e}", 0

    @staticmethod
    def build_prompt(director_config: Dict[str, Any], srt_text: str = None) -> str:
        broll_folder = (director_config or {}).get("sticker_folder")
        if broll_folder in ("Tất cả (Mặc định)", "Tất cả", "None", ""):
            broll_folder = None
        return generate_director_prompt(
            scan_folder("sfx"),
            scan_folder("broll", subfolder=broll_folder),
            director_config=director_config,
            srt_content=srt_text
        )

    @staticmethod
    def calculate_timeline(
        selected_bg: str = None,
        runtime_settings: dict = None,
        source_video: str = None,
        srt_text: str = None,
        events_json: str = None
    ) -> Tuple[dict, str]:
        return compute_initial_timeline(
            selected_bg_file=selected_bg,
            runtime_settings=runtime_settings,
            source_video_override=source_video,
            srt_override=srt_text,
            events_json_override=events_json
        )

    @staticmethod
    def _format_srt_time(seconds: float) -> str:
        """Chuyển đổi giây sang mốc thời gian chuẩn SRT 00:00:00,000."""
        total_ms = max(0, int(round(seconds * 1000.0)))
        hrs = total_ms // 3600000
        rem = total_ms % 3600000
        mins = rem // 60000
        rem %= 60000
        secs = rem // 1000
        ms = rem % 1000
        return f"{hrs:02d}:{mins:02d}:{secs:02d},{ms:03d}"

    @classmethod
    def export_timeline(cls, state_json_str: str, target: str = "premiere", filename: str = None) -> str:
        if not state_json_str:
            raise ValueError("Dữ liệu Timeline trống, không thể xuất file.")
        exporter = ExporterRegistry.get(target)
        state_dict = json.loads(state_json_str) if isinstance(state_json_str, str) else state_json_str
        out_path = exporter.export(state_dict, config.OUTPUT_DIR, filename=filename)
        logger.info(f"Xuất Timeline [{exporter.display_name}] thành công: {out_path}")

        # Tự động xuất tệp phụ đề đã dời mốc thời gian khớp 1:1 với Video đã cắt
        retimed_subs = state_dict.get("retimed_subtitles", [])
        fps = state_dict.get("fps", 30)
        if retimed_subs and fps > 0:
            try:
                base_no_ext = os.path.splitext(out_path)[0]
                retimed_srt_path = f"{base_no_ext}_retimed.srt"
                with open(retimed_srt_path, "w", encoding="utf-8") as f:
                    for idx, item in enumerate(retimed_subs, start=1):
                        s_sec = item["start"] / float(fps)
                        e_sec = item["end"] / float(fps)
                        t_str = item.get("text", "").strip()
                        f.write(f"{idx}\n{cls._format_srt_time(s_sec)} --> {cls._format_srt_time(e_sec)}\n{t_str}\n\n")
                logger.info(f"Đã xuất phụ đề đồng bộ (Retimed SRT): {retimed_srt_path}")
            except Exception as srt_err:
                logger.warning(f"Không thể ghi tệp phụ đề đồng bộ: {srt_err}")

        return out_path
