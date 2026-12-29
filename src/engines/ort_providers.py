# -*- coding: utf-8 -*-
"""
Factory dùng chung cho ONNX Runtime InferenceSession (tự ưu tiên GPU CUDA / DirectML rồi fallback CPU).
"""
from __future__ import annotations

from typing import Any, Optional, Tuple
from src.core.logger import logger
from src.core.utils import physical_cpu_cores


def default_onnx_cpu_threads(requested_threads: int = 0, *, max_threads: int | None = None) -> int:
    """Số luồng CPU cho ONNX Runtime: dùng cấu hình hoặc số nhân vật lý (chặn trên nếu là model nhẹ)."""
    threads = int(requested_threads) if requested_threads and int(requested_threads) > 0 else physical_cpu_cores()
    threads = max(1, threads)
    if max_threads is not None and max_threads > 0:
        threads = min(threads, int(max_threads))
    return threads


def build_onnx_session_options(
    cpu_threads: int = 0,
    *,
    max_threads: int | None = None,
    allow_spinning: bool = True,
) -> Any:
    """Tạo `ort.SessionOptions` tối ưu cho CPU (Sequential, Memory Arena, Graph Optimization All)."""
    import onnxruntime as ort

    opts = ort.SessionOptions()
    opts.intra_op_num_threads = default_onnx_cpu_threads(cpu_threads, max_threads=max_threads)
    opts.inter_op_num_threads = 1
    opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    opts.enable_cpu_mem_arena = True
    opts.enable_mem_pattern = True
    opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    try:
        opts.add_session_config_entry("session.intra_op.allow_spinning", "1" if allow_spinning else "0")
    except Exception:
        pass
    return opts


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
