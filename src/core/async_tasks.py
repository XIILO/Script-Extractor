# -*- coding: utf-8 -*-
import os
import json
from PySide6.QtCore import QObject, Signal, QRunnable
from src.core.logger import logger
from src.audio import media_io


class AsyncWorkerSignals(QObject):
    """Kênh phát tín hiệu bất đồng bộ từ QThreadPool về UI Thread an toàn."""
    waveform_ready = Signal(list)
    merge_completed = Signal(str)
    merge_failed = Signal()


class WaveformExtractTask(QRunnable):
    """Tác vụ bóc tách Peak/RMS sóng âm chạy nền siêu tốc có bảo vệ vòng đời."""
    def __init__(self, audio_path: str, signals: AsyncWorkerSignals):
        super().__init__()
        self.audio_path = audio_path
        self.signals = signals
        self.setAutoDelete(True)

    def run(self):
        try:
            peaks = media_io.extract_waveform_peaks(self.audio_path, 800)
            if peaks:
                try:
                    self.signals.waveform_ready.emit(peaks)
                except RuntimeError:
                    pass  # Bỏ qua an toàn nếu UI Receiver đã bị hủy khi đóng app
        except Exception as e:
            logger.error(f"Lỗi trích xuất waveform nền: {e}")


class AudioMergeTask(QRunnable):
    """Tác vụ ghép nối nhiều tệp âm thanh chạy nền với Chunked Buffer Stream I/O."""
    def __init__(self, file_paths: list[str], signals: AsyncWorkerSignals):
        super().__init__()
        self.file_paths = file_paths
        self.signals = signals
        self.setAutoDelete(True)

    def run(self):
        try:
            merged_file = media_io.concatenate_audio_files(self.file_paths)
            if merged_file and os.path.exists(merged_file):
                try:
                    self.signals.merge_completed.emit(merged_file)
                except RuntimeError:
                    pass
            else:
                try:
                    self.signals.merge_failed.emit()
                except RuntimeError:
                    pass
        except Exception as ex:
            logger.error(f"Lỗi AudioMergeTask: {ex}")
            try:
                self.signals.merge_failed.emit()
            except RuntimeError:
                pass


class AtomicAutosaveTask(QRunnable):
    """Tác vụ ghi file tự động chạy nền đảm bảo tính toàn vẹn (Atomic Write)."""
    def __init__(self, target_path: str, data: list):
        super().__init__()
        self.target_path = target_path
        self.data = data
        self.setAutoDelete(True)

    def run(self):
        temp_path = f"{self.target_path}.tmp"
        try:
            parent_dir = os.path.dirname(self.target_path)
            if parent_dir and not os.path.exists(parent_dir):
                os.makedirs(parent_dir, exist_ok=True)

            with open(temp_path, "w", encoding="utf-8") as f:
                json.dump(self.data, f, ensure_ascii=False, indent=2)
            os.replace(temp_path, self.target_path)
        except Exception as ex:
            logger.warning(f"Lỗi ghi autosave nền: {ex}")
            if os.path.exists(temp_path):
                try:
                    os.remove(temp_path)
                except OSError:
                    pass


class FunctionTaskSignals(QObject):
    finished = Signal(object)   # Kết quả của hàm
    failed = Signal(object)     # Exception


class FunctionTask(QRunnable):
    """
    Chạy 1 hàm thuần (không chạm widget) trên QThreadPool. Tạo signals ở luồng UI và nối vào phương thức của một
    QObject để kết quả về lại luồng UI theo hàng đợi sự kiện.
    """
    def __init__(self, fn, signals: FunctionTaskSignals):
        super().__init__()
        self.fn = fn
        self.signals = signals
        self.setAutoDelete(True)

    def run(self):
        try:
            result = self.fn()
        except Exception as e:
            logger.exception(f"Lỗi tác vụ nền: {e}")
            outcome, payload = self.signals.failed, e
        else:
            outcome, payload = self.signals.finished, result
        try:
            outcome.emit(payload)
        except RuntimeError:
            pass  # UI đã đóng
