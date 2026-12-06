# -*- coding: utf-8 -*-
import os
from src.core.logger import logger
from src.engines.base_engine import MODEL_MARKER_FILE
from src.engines.whisper_engine import WhisperEngine

CTRANSLATE2_MODELS_DIRNAME = "ctranslate2"
SNAPSHOTS_DIRNAME = "snapshots"
DEFAULT_MODEL_GROUP = "General"
MODEL_ARCHITECTURE_LABEL = "CTranslate2"

class ModelManager:
    """
    Đóng vai trò là Registry & Factory.
    Tách biệt hoàn toàn logic tìm kiếm File và khởi tạo Engine ra khỏi GUI.
    """
    
    def __init__(self, models_dir: str):
        self.models_dir = models_dir
        self._engine = None

    @staticmethod
    def _build_label(architecture: str, family: str, variant: str) -> str:
        return f"{architecture} - {family} - {variant}"

    @staticmethod
    def abstract_display_name(raw_label: str) -> str:
        """Ánh xạ tên model kỹ thuật sang nhãn sản phẩm trừu tượng cao (không lộ kiến trúc / tên model nội bộ)."""
        low = (raw_label or "").strip().lower()
        if not low:
            return "Lõi AI Mặc định"
        if "turbo" in low:
            return "Lõi Tiêu chuẩn (Nhanh & Chính xác)"
        if "distil" in low:
            return "Lõi Tăng tốc"
        if "large" in low:
            return "Lõi Độ chính xác cao"
        if "medium" in low:
            return "Lõi Cân bằng"
        if "small" in low:
            return "Lõi Nhẹ (Tốc độ nhanh)"
        if "base" in low or "tiny" in low:
            return "Lõi Siêu nhẹ"
        return "Lõi AI Tùy chỉnh"

    @classmethod
    def build_display_names(cls, raw_labels: list[str]) -> dict[str, str]:
        """Tạo bảng ánh xạ internal_key -> tên hiển thị trừu tượng duy nhất cho UI Cài đặt."""
        counts: dict[str, int] = {}
        mapping: dict[str, str] = {}
        for raw in raw_labels:
            base = cls.abstract_display_name(raw)
            n = counts.get(base, 0) + 1
            counts[base] = n
            mapping[raw] = base if n == 1 else f"{base} ({n})"
        return mapping

    @staticmethod
    def _normalize_snapshot_model_dir(root: str, marker_file: str) -> tuple[str, str]:
        """
        Chuẩn hóa đường dẫn model trong trường hợp cấu trúc huggingface cache:
        <model>/snapshots/<hash>/<marker_file>
        """
        norm_root = os.path.normpath(root)
        parts = norm_root.split(os.sep)
        if SNAPSHOTS_DIRNAME not in parts:
            return norm_root, norm_root

        snap_idx = parts.index(SNAPSHOTS_DIRNAME)
        display_dir = os.sep.join(parts[:snap_idx])
        candidate_runtime = display_dir

        if os.path.isfile(os.path.join(candidate_runtime, marker_file)):
            return display_dir, candidate_runtime
        return display_dir, norm_root

    @staticmethod
    def _prefer_new_path(existing_path: str, new_path: str) -> bool:
        """Ưu tiên path sạch (không snapshots/hash) nếu cùng một label model."""
        existing_is_snapshot = f"{os.sep}snapshots{os.sep}" in os.path.normpath(existing_path)
        new_is_snapshot = f"{os.sep}snapshots{os.sep}" in os.path.normpath(new_path)
        return existing_is_snapshot and not new_is_snapshot

    def _add_model(self, mapping: dict[str, dict[str, str]], label: str, path: str) -> None:
        if label not in mapping or self._prefer_new_path(mapping[label]["path"], path):
            mapping[label] = {"path": path}

    def scan_available_models(self) -> dict[str, dict[str, str]]:
        mapping: dict[str, dict[str, str]] = {}
        ct2_dir = os.path.join(self.models_dir, CTRANSLATE2_MODELS_DIRNAME)
        if not os.path.isdir(ct2_dir) and os.path.isdir(self.models_dir):
            # Thư mục model tùy chỉnh (System Settings) có thể chứa thẳng các model, không có lớp ctranslate2/
            ct2_dir = self.models_dir
        logger.info(f"Đang quét tìm các Model CTranslate2 trong thư mục: '{ct2_dir}'")
        if not os.path.exists(ct2_dir):
            logger.warning(f"Thư mục chứa Model không tồn tại: '{ct2_dir}'")
            return mapping

        stack = [ct2_dir]
        while stack:
            curr_dir = stack.pop()
            try:
                with os.scandir(curr_dir) as entries:
                    has_marker = False
                    subdirs = []
                    for entry in entries:
                        if entry.is_file() and entry.name == MODEL_MARKER_FILE:
                            has_marker = True
                        elif entry.is_dir() and not entry.name.startswith('.'):
                            subdirs.append(entry.path)
                    
                    if has_marker:
                        display_root, runtime_root = self._normalize_snapshot_model_dir(curr_dir, MODEL_MARKER_FILE)
                        rel_path = os.path.relpath(display_root, ct2_dir)
                        parts = [p for p in rel_path.split(os.sep) if p and p != "."]
                        if len(parts) >= 2:
                            family = parts[0]
                            variant = " - ".join(parts[1:])
                        elif len(parts) == 1:
                            family = DEFAULT_MODEL_GROUP
                            variant = parts[0]
                        else:
                            family = DEFAULT_MODEL_GROUP
                            variant = os.path.basename(display_root)
                        
                        label = self._build_label(MODEL_ARCHITECTURE_LABEL, family, variant)
                        self._add_model(mapping, label, runtime_root)
                        logger.info(f"  + Tìm thấy Model hợp lệ: [{label}] -> '{runtime_root}'")
                    else:
                        stack.extend(subdirs)
            except OSError as ex:
                logger.error(f"Lỗi đọc thư mục trong quá trình quét model '{curr_dir}': {ex}")
                continue

        logger.info(f"Đã hoàn tất quét Model. Tổng số Model phát hiện: {len(mapping)}")
        return mapping

    def get_engine(self) -> WhisperEngine:
        if self._engine is None:
            self._engine = WhisperEngine()
        return self._engine
