# -*- coding: utf-8 -*-
from PySide6.QtCore import QObject, Signal


class _AppEventBus(QObject):
    """
    Mediator Hub tập trung: Quản lý toàn bộ giao tiếp bất đồng bộ lỏng lẻo giữa các Panels.
    Tuân thủ Clean Architecture: Chỉ lưu trữ các Cross-cutting Event thực sự cần thiết.
    """
    # 1. Sự kiện tương tác AI Assistant
    ai_prompt_requested = Signal(str, bool, bool, object)  # prompt, is_replace, auto_send, callback
    ai_text_replaced = Signal(str)                        # replacement_text

    # 2. Sự kiện Trạng thái Kịch bản (Script Lifecycle)
    script_loaded = Signal(str, int)                      # file_path, block_count
    script_modified = Signal()                            # dirty_state_changed

    # 3. Kênh Thông báo Toast Tập trung
    notify = Signal(str, str, int)

    # 4. Kênh Điều Phối Media Hub (Hub-and-Spoke Inter-Tab Dispatch)
    dispatch_to_caption = Signal(list)                    # list of media paths
    dispatch_to_audio = Signal(list)                      # list of media paths
    dispatch_to_autoedit = Signal(list, str)              # list of media paths, srt_content

    # 5. Tiến trình tác vụ nền dài (VD tách giọng): hiện ở chân mọi trang. message "" = xoá; progress -1 = chưa rõ %
    activity = Signal(str, int)


# Khởi tạo Singleton Instance duy nhất cho toàn bộ Runtime
event_bus = _AppEventBus()
