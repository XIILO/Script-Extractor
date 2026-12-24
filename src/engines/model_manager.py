# -*- coding: utf-8 -*-
import os
from dataclasses import dataclass
from typing import Callable
from src.core.logger import logger
from src.engines.base_engine import MODEL_MARKER_FILE, BaseSpeechEngine
from src.engines.whisper_engine import WhisperEngine

SNAPSHOTS_DIRNAME = "snapshots"
DEFAULT_MODEL_GROUP = "General"


@dataclass(frozen=True)
class EngineSpec:
    """Một loại model nhận giọng nói: tìm ở đâu, nhận ra bằng tệp nào, chạy bằng engine nào."""
    label: str          # Phần đầu của khóa model đã lưu trong cài đặt/preset: không đổi sau khi phát hành
    models_subdir: str  # Thư mục con trong models/
    marker_file: str    # Tệp chỉ loại model này mới có, dùng để nhận dạng thư mục model
    create: Callable[[], BaseSpeechEngine]


# Thêm loại model mới = viết một engine theo BaseSpeechEngine rồi thêm một dòng ở đây. Dòng đầu là engine mặc định.
ENGINE_SPECS: tuple[EngineSpec, ...] = (
    EngineSpec("CTranslate2", "ctranslate2", MODEL_MARKER_FILE, WhisperEngine),
)


class ModelManager:
    """
    Đóng vai trò là Registry & Factory.
    Tách biệt hoàn toàn logic tìm kiếm File và khởi tạo Engine ra khỏi GUI.
    """
    
    def __init__(self, models_dir: str):
        self.models_dir = models_dir
        self._engine: BaseSpeechEngine | None = None
        self._engine_spec: EngineSpec | None = None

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
        roots = {spec: os.path.join(self.models_dir, spec.models_subdir) for spec in ENGINE_SPECS}
        if os.path.isdir(self.models_dir) and not any(os.path.isdir(root) for root in roots.values()):
            # Thư mục model tùy chỉnh (System Settings) có thể chứa thẳng các model, không có lớp ctranslate2/
            roots = dict.fromkeys(ENGINE_SPECS, self.models_dir)
        for spec, root in roots.items():
            self._scan_engine_models(spec, root, mapping)
        logger.info(f"Đã hoàn tất quét Model. Tổng số Model phát hiện: {len(mapping)}")
        return mapping

    def _scan_engine_models(self, spec: EngineSpec, root_dir: str, mapping: dict[str, dict[str, str]]) -> None:
        logger.info(f"Đang quét tìm các Model {spec.label} trong thư mục: '{root_dir}'")
        if not os.path.exists(root_dir):
            logger.warning(f"Thư mục chứa Model không tồn tại: '{root_dir}'")
            return

        stack = [root_dir]
        while stack:
            curr_dir = stack.pop()
            try:
                with os.scandir(curr_dir) as entries:
                    has_marker = False
                    subdirs = []
                    for entry in entries:
                        if entry.is_file() and entry.name == spec.marker_file:
                            has_marker = True
                        elif entry.is_dir() and not entry.name.startswith('.'):
                            subdirs.append(entry.path)
                    
                    if has_marker:
                        display_root, runtime_root = self._normalize_snapshot_model_dir(curr_dir, spec.marker_file)
                        rel_path = os.path.relpath(display_root, root_dir)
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
                        
                        label = self._build_label(spec.label, family, variant)
                        self._add_model(mapping, label, runtime_root)
                        logger.info(f"  + Tìm thấy Model hợp lệ: [{label}] -> '{runtime_root}'")
                    else:
                        stack.extend(subdirs)
            except OSError as ex:
                logger.error(f"Lỗi đọc thư mục trong quá trình quét model '{curr_dir}': {ex}")
                continue

    @staticmethod
    def spec_for_model(model_path: str) -> EngineSpec:
        """Loại engine của một thư mục model; không nhận ra thì trả engine mặc định để nó tự báo lỗi đường dẫn."""
        if model_path:
            for spec in ENGINE_SPECS:
                if os.path.isfile(os.path.join(model_path, spec.marker_file)):
                    return spec
        return ENGINE_SPECS[0]

    def get_engine(self, model_path: str = "") -> BaseSpeechEngine:
        """Engine chạy được `model_path`. Chỉ giữ một engine: đổi loại thì giải phóng engine cũ để không chiếm VRAM."""
        spec = self.spec_for_model(model_path)
        if self._engine is None or spec is not self._engine_spec:
            self.release()
            self._engine, self._engine_spec = spec.create(), spec
        return self._engine

    def release(self) -> None:
        """Giải phóng model đang nằm trong RAM/VRAM (nếu có)."""
        if self._engine is not None:
            self._engine.release()
