# -*- coding: utf-8 -*-
from typing import List, Optional
from PySide6.QtCore import QObject

from src.core.queue_manager import QueueManager
from src.core.event_bus import event_bus


class FileQueueViewModel(QObject):
    """
    ViewModel điều phối Quản lý Hàng đợi & Xác thực Dữ liệu Tệp tin:
    - Đóng vai trò lớp đệm giữa QueueManager / AssetService và AssetTreeWidget.
    - Xử lý xác thực nghiệp vụ khi biên tập phụ đề, gom nhóm và ghi đè cấu hình xuất tệp.
    """
    def __init__(self, queue_manager: QueueManager, parent: Optional[QObject] = None):
        super().__init__(parent)
        self.queue_manager = queue_manager

    # ---------------- Queue Operations ----------------
    def add_dropped_paths(self, paths: List[str]) -> None:
        self.queue_manager.process_dropped_paths(paths)

    def is_queue_empty(self) -> bool:
        return self.queue_manager.is_empty()

    def remove_files(self, paths: List[str]) -> None:
        if paths:
            self.queue_manager.remove_files(paths)
            event_bus.notify.emit("info", "Đã xóa các mục đã chọn khỏi hàng đợi.", 2000)

    def clear_all(self) -> None:
        self.queue_manager.clear_all()
        event_bus.notify.emit("info", "Đã xóa sạch hàng đợi.", 2000)

    def set_custom_output_name(self, file_path: str, raw_name: str) -> None:
        clean_name = raw_name.strip()
        if clean_name:
            self.queue_manager.set_custom_output_name(file_path, clean_name)

    def set_custom_output_dir(self, file_paths: List[str], target_dir: str) -> None:
        if file_paths and target_dir:
            self.queue_manager.set_custom_output_dir(file_paths, target_dir)

    def clear_override(self, file_paths: List[str]) -> None:
        if file_paths:
            self.queue_manager.clear_override(file_paths)

    # ---------------- Grouping Business Rules ----------------
    @staticmethod
    def validate_group_creation(valid_item_count: int, group_name: str) -> bool:
        if valid_item_count == 0:
            event_bus.notify.emit("warning", "Vui lòng chọn ít nhất 1 tệp âm thanh để tạo nhóm.", 2500)
            return False
        if not group_name or not group_name.strip():
            return False
        return True

    @staticmethod
    def notify_group_created(group_name: str, count: int) -> None:
        event_bus.notify.emit("success", f"Đã tạo nhóm '{group_name.strip()}' chứa {count} tệp.", 2500)

    @staticmethod
    def notify_ungrouped() -> None:
        event_bus.notify.emit("info", "Đã rã nhóm thành công.", 2000)
