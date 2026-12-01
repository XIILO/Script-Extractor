# -*- coding: utf-8 -*-
import os
import re
from typing import List, Tuple
from PySide6.QtCore import QObject, Signal
from src.core.event_bus import event_bus
from src.core.utils import open_directory
from src.services.autoedit import config
from src.services.autoedit.service import AutoEditService

class AutoEditViewModel(QObject):
    timeline_recomputed = Signal(str)
    events_updated = Signal(str, bool)
    media_status_updated = Signal(str, str, str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.active_media_paths: List[str] = []
        self.active_srt_text: str = ""
        self.events_json_content: str = ""
        self.latest_state_json: str = ""

    def clear_all(self):
        self.active_media_paths = []
        self.active_srt_text = ""
        self.events_json_content = ""
        self.latest_state_json = ""
        AutoEditService.reset_workspace()
        self.media_status_updated.emit("Chưa nạp tệp", "", "Chưa có SRT", "#8e8e93")
        self.events_updated.emit("Chưa có sự kiện", False)
        event_bus.notify.emit("info", "Đã làm mới và giải phóng toàn bộ không gian Auto Edit!", 2500)

    def set_active_media(self, media_input, srt_text=None):
        if isinstance(media_input, (list, tuple)):
            self.active_media_paths = [p for p in media_input if p and os.path.exists(p)]
        elif isinstance(media_input, str) and media_input and os.path.exists(media_input):
            self.active_media_paths = [media_input]

        total_files = len(self.active_media_paths)
        if total_files == 1:
            src_label = os.path.basename(self.active_media_paths[0])
            src_tooltip = self.active_media_paths[0]
        elif total_files > 1:
            first_name = os.path.basename(self.active_media_paths[0])
            src_label = f"{total_files} tệp: {first_name} (+{total_files-1})"
            src_tooltip = "\n".join(self.active_media_paths)
        else:
            src_label = "Chưa nạp tệp Media"
            src_tooltip = ""

        if srt_text is not None:
            self.active_srt_text = srt_text
            blocks_cnt = len(re.findall(r'\d+\s*\n\d{2}:\d{2}:\d{2}', srt_text))
            if blocks_cnt > 0:
                srt_label = f"Đã sẵn sàng ({blocks_cnt} câu thoại)"
                srt_color = "#34c759"
            else:
                srt_label = "Kịch bản rỗng"
                srt_color = "#8e8e93"
        else:
            srt_label = "Kịch bản rỗng" if not self.active_srt_text else "Đã sẵn sàng"
            srt_color = "#8e8e93" if not self.active_srt_text else "#34c759"

        self.media_status_updated.emit(src_label, src_tooltip, srt_label, srt_color)

    def save_events(self, json_text: str):
        self.events_json_content = json_text
        ok, msg, count = AutoEditService.save_events_json(json_text)
        if ok:
            self.events_updated.emit(f"Đã nạp {count} sự kiện", True)
            event_bus.notify.emit("success", f"Đã lưu {count} sự kiện AI Timeline Events!", 2500)
        else:
            event_bus.notify.emit("error", msg, 3500)
        return ok

    def clear_events(self):
        self.events_json_content = ""
        AutoEditService.save_events_json("")
        self.events_updated.emit("Chưa có sự kiện AI", False)
        event_bus.notify.emit("info", "Đã xóa toàn bộ sự kiện AI Events!", 2000)

    def apply_ai_director_reply(self, reply_text: str):
        if not reply_text: return
        match = re.search(r'\[\s*\{.*\}\s*\]', reply_text, re.DOTALL)
        candidate = match.group(0) if match else reply_text.strip()
        ok, msg, count = AutoEditService.save_events_json(candidate)
        if ok and count > 0:
            self.events_json_content = candidate
            self.events_updated.emit(f"AI đã tạo {count} sự kiện", True)
            event_bus.notify.emit("success", f"AI đã tự động áp dụng {count} sự kiện nhịp điệu vào Timeline!", 3500)
        else:
            event_bus.notify.emit("warning", f"Phản hồi AI không khớp JSON chuẩn: {msg}", 4000)
        return ok

    def recompute_timeline(self, bg: str, settings: dict):
        if not self.active_media_paths and not self.active_srt_text.strip():
            return
        state, state_json = AutoEditService.calculate_timeline(
            selected_bg=bg,
            runtime_settings=settings,
            source_video=self.active_media_paths,
            srt_text=self.active_srt_text,
            events_json=self.events_json_content
        )
        self.latest_state_json = state_json
        self.timeline_recomputed.emit(state_json)

    def export_xml(self) -> Tuple[bool, str]:
        if not self.active_media_paths:
            return False, "Chưa có Tệp Media nguồn (Video/Audio) để tạo Sequence!\nVui lòng nhấp 'Chọn tệp...' hoặc nạp tệp từ Tab Tạo kịch bản."
        if not self.active_srt_text.strip():
            return False, "Chưa có kịch bản SRT để tính toán nhịp cắt và hiệu ứng!\nVui lòng kiểm tra kịch bản tại Tab Biên tập trước khi xuất."
        
        try:
            xml_path = AutoEditService.export_timeline(self.latest_state_json, target="premiere")
            open_directory(config.OUTPUT_DIR)
            event_bus.notify.emit("success", f"Đã xuất Timeline thành công: {os.path.basename(xml_path)}", 4000)
            return True, xml_path
        except Exception as e:
            return False, str(e)
