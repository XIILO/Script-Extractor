# -*- coding: utf-8 -*-
"""
Model tách giọng Kim_Vocal_2.onnx: lưu ở <thư mục model>/uvr/, tải khi người dùng dùng lần đầu (không đóng vào bộ
cài nên bộ cài không nặng thêm 67MB). Nguồn: bản phát hành chính thức của Ultimate Vocal Remover trên GitHub.
"""
from __future__ import annotations

import os
import threading
from typing import Callable, Optional

from src.core.types import RuntimePaths

MODEL_FILENAME = "Kim_Vocal_2.onnx"
MODEL_URL = "https://github.com/TRvlvr/model_repo/releases/download/all_public_uvr_models/Kim_Vocal_2.onnx"
MODEL_SIZE_BYTES = 66_759_214  # Dùng để nhận ra file tải dở / hỏng


class DownloadCancelled(Exception):
    is_cancellation = True  # run_in_background không ghi traceback lỗi cho trường hợp người dùng chủ động huỷ


def model_path() -> str:
    return os.path.join(RuntimePaths.detect().model_dir, "uvr", MODEL_FILENAME)


def is_available() -> bool:
    path = model_path()
    return os.path.isfile(path) and os.path.getsize(path) == MODEL_SIZE_BYTES


def download(on_progress: Optional[Callable[[float], None]] = None,
             cancel_event: Optional[threading.Event] = None) -> str:
    """Tải về file .part rồi mới đổi tên: lỗi/huỷ giữa chừng không để lại model hỏng mà app tưởng là dùng được."""
    import httpx

    path = model_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".part"
    try:
        with httpx.stream("GET", MODEL_URL, follow_redirects=True, timeout=60.0) as resp:
            resp.raise_for_status()
            done = 0
            with open(tmp, "wb") as f:
                for chunk in resp.iter_bytes(1 << 20):
                    if cancel_event is not None and cancel_event.is_set():
                        raise DownloadCancelled()
                    f.write(chunk)
                    done += len(chunk)
                    if on_progress:
                        on_progress(min(1.0, done / MODEL_SIZE_BYTES))
        if os.path.getsize(tmp) != MODEL_SIZE_BYTES:
            raise IOError(f"Model tải về không đủ dung lượng ({os.path.getsize(tmp)} byte).")
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return path
