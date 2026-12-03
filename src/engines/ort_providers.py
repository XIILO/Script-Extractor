# -*- coding: utf-8 -*-
"""
Factory dùng chung cho ONNX Runtime InferenceSession (tự ưu tiên GPU CUDA / DirectML rồi fallback CPU).
"""
from __future__ import annotations

from typing import Any, Optional, Tuple
from src.core.logger import logger


def create_ort_session(
    model_path: str,
    sess_options: Any = None,
    prefer_gpu: bool = True,
    tag: str = "ORT",
) -> Tuple[Any, str]:
    """
    Khởi tạo `onnxruntime.InferenceSession` ưu tiên GPU nếu runtime hỗ trợ:
      CUDAExecutionProvider -> DmlExecutionProvider -> CPUExecutionProvider.
    Nếu khởi tạo GPU thất bại (thiếu VRAM, thiếu cuDNN, lỗi driver...), tự động rơi về CPU.
    Trả về `(session, active_provider_name)`.
    """
    import onnxruntime as ort

    available = list(ort.get_available_providers())
    gpu_candidates = ["CUDAExecutionProvider", "DmlExecutionProvider"] if prefer_gpu else []
    for gpu_prov in gpu_candidates:
        if gpu_prov not in available:
            continue
        try:
            sess = ort.InferenceSession(
                model_path,
                sess_options=sess_options,
                providers=[gpu_prov, "CPUExecutionProvider"],
            )
            active = (sess.get_providers() or [gpu_prov])[0]
            return sess, active
        except Exception as ex:
            logger.warning(f"[{tag}] Khởi tạo ONNX với {gpu_prov} thất bại ({ex}), chuyển sang CPU.")

    sess = ort.InferenceSession(
        model_path,
        sess_options=sess_options,
        providers=["CPUExecutionProvider"],
    )
    active = (sess.get_providers() or ["CPUExecutionProvider"])[0]
    return sess, active
