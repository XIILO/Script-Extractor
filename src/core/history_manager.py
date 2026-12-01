# -*- coding: utf-8 -*-
import copy
from collections import deque
from typing import Any, Optional


def _configured_max_steps() -> int:
    from src.core.system_settings import SystemSettingsManager  # import muộn: tránh vòng khi settings chưa khởi tạo
    return max(1, int(SystemSettingsManager().settings.max_history_steps))


class GenericHistoryManager:
    """
    Undo/Redo theo Memento: mỗi snapshot là bản deepcopy độc lập (sửa state hiện tại không làm hỏng lịch sử).
    Cả 2 stack đều giới hạn số bước để không phình RAM.
    """

    def __init__(self, max_steps: Optional[int] = None):
        # Mặc định theo "Số bước Undo tối đa" trong System Settings
        self.max_steps = max_steps if max_steps is not None else _configured_max_steps()
        # deque(maxlen) tự bỏ phần tử cũ nhất ở O(1), thay cho list.pop(0) là O(n)
        self._undo_stack: deque = deque(maxlen=self.max_steps)
        self._redo_stack: deque = deque(maxlen=self.max_steps)
        self.is_restoring: bool = False
        self.on_snapshot_saved = None

    @property
    def can_undo(self) -> bool:
        return bool(self._undo_stack)

    @property
    def can_redo(self) -> bool:
        return bool(self._redo_stack)

    def clear_history(self):
        self._undo_stack.clear()
        self._redo_stack.clear()

    def save_snapshot(self, current_state: Any, already_cloned: bool = False) -> bool:
        """Lưu snapshot; bỏ qua khi đang khôi phục hoặc trạng thái không đổi so với snapshot gần nhất."""
        if self.is_restoring or current_state is None:
            return False
        if self._undo_stack and self._undo_stack[-1] == current_state:
            return False
        self._undo_stack.append(current_state if already_cloned else copy.deepcopy(current_state))
        self._redo_stack.clear()
        if self.on_snapshot_saved is not None:
            self.on_snapshot_saved()
        return True

    def get_undo_state(self, current_state: Any, already_cloned: bool = False) -> Optional[Any]:
        """Trạng thái trước đó (bỏ qua các snapshot trùng trạng thái hiện tại), hoặc None."""
        while self._undo_stack and self._undo_stack[-1] == current_state:
            self._undo_stack.pop()
        if not self._undo_stack:
            return None
        self._redo_stack.append(current_state if already_cloned else copy.deepcopy(current_state))
        return self._undo_stack.pop()

    def get_redo_state(self, current_state: Any, already_cloned: bool = False) -> Optional[Any]:
        if not self._redo_stack:
            return None
        self._undo_stack.append(current_state if already_cloned else copy.deepcopy(current_state))
        return self._redo_stack.pop()


class ScriptHistoryManager(GenericHistoryManager):
    """History cho Script Editor, kèm bản gốc lúc mở file (để so sánh/khôi phục)."""

    def __init__(self, max_steps: Optional[int] = None):
        super().__init__(max_steps=max_steps)
        self._original_content = None

    def reset_with_original(self, content: str):
        self._original_content = content
        self.clear_history()

    def get_original(self) -> str | None:
        return self._original_content
