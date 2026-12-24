# -*- coding: utf-8 -*-
import os
import gc
import threading
import traceback
from PySide6.QtCore import QObject, Signal, QThread
from src.engines.model_manager import ModelManager
from src.processors.chunk_builder import ChunkBuilder
from src.services.subtitle_service import SubtitleService
from src.core.logger import logger


class TaskManagerSignals(QObject):
    """Kênh giao tiếp (Signal/Slot) chuẩn xác giữa Background Thread và Main UI Thread."""
    started = Signal()
    progress = Signal(str, object)
    finished = Signal(dict)
    error = Signal(str)
    file_status = Signal(str, str, object)


class TranscriptionWorker(QThread):
    """
    [Kiến trúc Concurrency]
    Thread công nhân chuyên biệt: Tách biệt hoàn toàn tác vụ AI nặng nề khỏi Main UI.
    """
    def __init__(self, engine, queue_snapshot, options, output_formats, output_configs, signals):
        super().__init__()
        self.engine = engine
        self.queue = queue_snapshot
        self.options = options
        self.output_formats = output_formats
        self.output_configs = output_configs
        self.signals = signals
        self.cancel_event = threading.Event()

    def run(self):
        try:
            # [TELEMETRY] Giám sát đầu vào hàng đợi từ UI Thread
            total_queue_items = len(self.queue)
            logger.info(f"🚀 [WORKER START] Nhận lệnh xử lý hàng loạt: {total_queue_items} tệp media.")
            for idx, q_item in enumerate(self.queue, 1):
                raw_path = q_item["path"] if isinstance(q_item, dict) else str(q_item)
                logger.info(f"   [{idx:02d}/{total_queue_items:02d}] Đầu vào: '{raw_path}'")

            chunk_builder = ChunkBuilder()
            service = SubtitleService(self.engine, chunk_builder)
            
            def on_progress(msg, val=None):
                self.signals.progress.emit(msg, val)
                
            def on_file_status(path, status, detail=None):
                self.signals.file_status.emit(path, status, detail)

            outputs = service.process_files(
                paths=self.queue,
                options=self.options,
                on_progress=on_progress,
                output_formats=self.output_formats,
                output_configs=self.output_configs,
                cancel_event=self.cancel_event,
                on_file_status=on_file_status
            )
            
            # [TELEMETRY] Đối soát kết quả đầu ra (Reconciliation Audit)
            generated_roots = {os.path.normcase(os.path.abspath(os.path.splitext(out_p)[0])) for out_p in outputs}
            dropped_files = []
            for q_item in self.queue:
                orig_path = q_item["path"] if isinstance(q_item, dict) else str(q_item)
                root_key = os.path.normcase(os.path.abspath(os.path.splitext(orig_path)[0]))
                if root_key not in generated_roots:
                    dropped_files.append(orig_path)

            if dropped_files:
                logger.error(f"⚠️ [AUDIT FAILED] CẢNH BÁO: Phát hiện {len(dropped_files)}/{total_queue_items} tệp BỊ DROP, không có phụ đề được tạo:")
                for drop_p in dropped_files:
                    logger.error(f"   ❌ FOOTAGE BỊ DROP: '{drop_p}'")
            else:
                logger.info(f"✅ [AUDIT PASSED] Toàn bộ {total_queue_items} tệp media đều đã sinh phụ đề thành công 100%!")

            if not outputs and not self.cancel_event.is_set() and self.queue:
                err_summary = (
                    "Không thể tạo phụ đề: Tất cả các tệp media được chọn đều bị lỗi cấu trúc dữ liệu "
                    "(thiếu moov atom / tải chưa hoàn tất) hoặc không thể giải mã âm thanh."
                )
                logger.error(err_summary)
                self.signals.error.emit(err_summary)
                return

            result = {
                "outputs": outputs,
                "total_requested": len(self.queue),
                "success_count": len(outputs),
                "dropped_count": len(dropped_files),
                "dropped_files": dropped_files,
                "connect_outputs": getattr(self.options, "connect_outputs", False),
                "output_formats": self.output_formats,
                "cancelled": self.cancel_event.is_set()
            }
            self.signals.finished.emit(result)
            
        except Exception as e:
            logger.error(f"Worker Error: {str(e)}\n{traceback.format_exc()}")
            self.signals.error.emit(f"Lỗi hệ thống trong quá trình trích xuất:\n{str(e)}")
        finally:
            gc.collect()

    def cancel(self):
        """Kích hoạt cờ yêu cầu dừng đột ngột (Graceful Shutdown)."""
        self.cancel_event.set()


class TranscriptionTaskManager(QObject):
    """
    Controller chính (Manager): Chịu trách nhiệm quản lý vòng đời của AI Engine và Worker.
    """
    def __init__(self, model_dir: str):
        super().__init__()
        self.model_manager = ModelManager(model_dir)
        self.signals = TaskManagerSignals()
        self._worker: TranscriptionWorker | None = None

    @property
    def is_running(self) -> bool:
        return self._worker is not None and self._worker.isRunning()

    def get_available_models(self) -> dict:
        """Quét và trả về danh sách Models AI sẵn có."""
        return self.model_manager.scan_available_models()

    def start_processing(self, queue_snapshot: list, options, output_formats: list, output_configs: dict):
        """Khởi chạy tiến trình nền."""
        if self.is_running:
            return

        engine = self.model_manager.get_engine(options.model_size)
        
        self._worker = TranscriptionWorker(
            engine=engine,
            queue_snapshot=queue_snapshot,
            options=options,
            output_formats=output_formats,
            output_configs=output_configs,
            signals=self.signals
        )
        
        self._worker.finished.connect(self._on_worker_finished)
        self._worker.start()
        self.signals.started.emit()

    def _on_worker_finished(self):
        """Dọn dẹp tham chiếu Worker khi thread kết thúc an toàn."""
        if self._worker:
            self._worker.deleteLater()
            self._worker = None

    def request_cancel(self):
        """Ra lệnh ngắt tiến trình đang chạy."""
        if self.is_running and self._worker:
            self._worker.cancel()

    def clear_memory(self):
        """Xả toàn bộ GPU/CPU RAM trước khi đóng ứng dụng."""
        if self.is_running:
            self.request_cancel()
            if self._worker:
                self._worker.wait()
        
        self.model_manager.release()
