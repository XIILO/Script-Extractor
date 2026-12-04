import os
from PySide6.QtCore import QObject, Signal

SUPPORTED_AUDIO_EXTENSIONS = (
    '.mp3', '.wav', '.m4a', '.flac', '.aac', '.ogg', '.opus', '.wma', '.aiff', '.aif', '.amr', '.mka', '.ac3', '.mp2', '.caf',
    '.mp4', '.mkv', '.mov', '.avi', '.webm', '.flv', '.m4v', '.wmv', '.ts', '.mts', '.m2ts', '.mpg', '.mpeg', '.3gp', '.ogv', '.vob',
)

class QueueSignals(QObject):
    file_added = Signal(str, str)
    file_removed = Signal(str)
    queue_cleared = Signal()
    override_updated = Signal(str, dict)
    file_relinked = Signal(str, str)

class QueueManager:
    """
    Controller chuyên biệt quản lý trạng thái Hàng đợi và Tùy chỉnh xuất file.
    Tách biệt hoàn toàn Data State khỏi UI (AppWindow).
    """
    def __init__(self):
        self.signals = QueueSignals()
        self._queue_set = set()
        self._output_overrides = {}

    def is_empty(self) -> bool:
        return len(self._queue_set) == 0

    def paths(self) -> list[str]:
        return list(self._queue_set)

    def replace_paths(self, paths: set[str]) -> None:
        """
        Đồng bộ lại tập file sau khi UI dựng lại cây (undo/redo, migration).
        Giữ nguyên override: undo có thể đưa file trở lại và người dùng mong tên/thư mục xuất vẫn còn.
        """
        self._queue_set = set(paths)

    def replace_overrides(self, overrides: dict) -> None:
        """Mở dự án: khôi phục tên/thư mục xuất riêng của từng clip."""
        self._output_overrides = {k: dict(v) for k, v in (overrides or {}).items() if k in self._queue_set}

    def get_overrides(self) -> dict:
        return dict(self._output_overrides)

    def process_dropped_paths(self, dropped_paths: list):
        for path in dropped_paths:
            if os.path.isfile(path) and path.lower().endswith(SUPPORTED_AUDIO_EXTENSIONS):
                self.add_file(path)
            elif os.path.isdir(path):
                for root, _, files in os.walk(path):
                    for f in files:
                        if f.lower().endswith(SUPPORTED_AUDIO_EXTENSIONS):
                            self.add_file(os.path.join(root, f))

    def add_file(self, file_path: str):
        if file_path not in self._queue_set:
            self._queue_set.add(file_path)
            self.signals.file_added.emit(file_path, os.path.basename(file_path))

    def remove_files(self, file_paths: list):
        for path in file_paths:
            if path in self._queue_set:
                self._queue_set.remove(path)
                self._output_overrides.pop(path, None)
                self.signals.file_removed.emit(path)

    def detach_caption(self, file_path: str, srt_path: str) -> None:
        """
        Xoá phụ đề kèm media khỏi Pool: không xoá file trên đĩa, chỉ ghi chữ ký (đường dẫn, kích thước, thời điểm sửa)
        để dò phụ đề bỏ qua đúng file đó. App ghi phụ đề mới cho clip thì file đổi nên tự gắn lại.
        """
        try:
            st = os.stat(srt_path)
        except OSError:
            return
        self._output_overrides.setdefault(file_path, {})["detached_caption"] = [
            os.path.normcase(os.path.abspath(srt_path)), st.st_size, st.st_mtime_ns]

    def clear_all(self):
        self._queue_set.clear()
        self._output_overrides.clear()
        self.signals.queue_cleared.emit()

    def relink_file(self, old_path: str, new_path: str):
        if old_path in self._queue_set:
            self._queue_set.remove(old_path)
            self._queue_set.add(new_path)
            if old_path in self._output_overrides:
                self._output_overrides[new_path] = self._output_overrides.pop(old_path)
            self.signals.file_relinked.emit(old_path, new_path)

    def set_custom_output_name(self, file_path: str, raw_name: str):
        safe_name = self._sanitize_filename(raw_name)
        if not safe_name: return
        self._output_overrides.setdefault(file_path, {})["output_name"] = safe_name
        self.signals.override_updated.emit(file_path, self._output_overrides[file_path])

    def set_custom_output_dir(self, file_paths: list, target_dir: str):
        for path in file_paths:
            self._output_overrides.setdefault(path, {})["new_dir"] = target_dir
            self.signals.override_updated.emit(path, self._output_overrides[path])

    def clear_override(self, file_paths: list):
        for path in file_paths:
            if path in self._output_overrides:
                self._output_overrides.pop(path)
            self.signals.override_updated.emit(path, {})

    @staticmethod
    def _sanitize_filename(name: str) -> str:
        invalid = '\\/:*?"<>|'
        for ch in invalid: name = name.replace(ch, "_")
        return name.strip().rstrip(".") or "output"
