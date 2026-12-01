# -*- coding: utf-8 -*-
"""
Cache kết quả dò nhanh ngôn ngữ (WhisperEngine.probe_languages) theo từng tệp audio, lưu trong cache của app.

Vì sao cần: mỗi lần detect_language tốn 1 lượt encoder cố định (~15-20s/cửa sổ trên CPU với large-turbo-v3),
nên tạo lại phụ đề cho cùng một tệp không nên dò lại. Lưu kết quả dò thô (không lưu quyết định) để đổi ngưỡng
hay luật chọn ngôn ngữ về sau vẫn dùng lại được. Tệp đổi (kích thước / thời điểm sửa) hoặc đổi model thì dò lại.
Chỉ dùng cho dò cả tệp: vùng In/Out của GUI là tệp tạm cắt mới mỗi lần, lưu chỉ làm rác cache.
"""
from __future__ import annotations

import hashlib
import json
import os
from typing import Optional

from src.core.logger import logger
from src.core.cache_store import cache_dir, canon_path, file_signature, write_json_atomic

STORE_VERSION = 1


def _key(audio_path: str, model_path: str) -> tuple[str, str]:
    canon = canon_path(audio_path)
    model = os.path.basename(os.path.normpath(model_path or ""))
    return canon, hashlib.sha1(f"{canon}|{model}".encode("utf-8")).hexdigest()


def load(audio_path: str, model_path: str) -> Optional[list[tuple[float, float, str | None, float]]]:
    """Kết quả dò đã lưu [(start_sec, end_sec, lang, prob)], hoặc None nếu chưa có / tệp hay model đã đổi."""
    canon, key = _key(audio_path, model_path)
    path = os.path.join(cache_dir("language_probe"), f"{key}.json")
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    if data.get("version") != STORE_VERSION or data.get("audio") != canon or data.get("signature") != file_signature(audio_path):
        return None
    return [(float(s), float(e), lg, float(p)) for s, e, lg, p in data.get("detected", [])]


def save(audio_path: str, model_path: str, detected: list) -> None:
    """Lỗi ghi chỉ ghi log: cache hỏng không được làm hỏng bước tạo phụ đề."""
    signature = file_signature(audio_path)
    if not detected or signature is None:
        return
    canon, key = _key(audio_path, model_path)
    path = os.path.join(cache_dir("language_probe"), f"{key}.json")
    payload = {"version": STORE_VERSION, "audio": canon, "signature": signature,
               "detected": [[round(s, 3), round(e, 3), lg, round(p, 4)] for s, e, lg, p in detected]}
    err = write_json_atomic(path, payload)
    if err:
        logger.warning(f"[Probe-Lang] Không lưu được cache dò ngôn ngữ cho '{audio_path}': {err}")
