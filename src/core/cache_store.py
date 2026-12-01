# -*- coding: utf-8 -*-
"""
Tiện ích dùng chung cho các kho cache JSON của app (mốc từng từ, dò nhanh ngôn ngữ, sổ liên kết kịch bản).

Ba service từng chép tay cùng một bộ: chuẩn hoá đường dẫn, chữ ký tệp, ghi JSON nguyên tử. Gộp về đây để sửa một
chỗ là cả ba cùng đúng, thay vì ba bản trôi lệch nhau.
"""
from __future__ import annotations

import json
import os
from typing import Optional

from src.core.utils import AppEnvironment, clean_unicode_path


def cache_dir(name: str) -> str:
    return os.path.join(AppEnvironment.get_base_dir(), "cache", name)


def canon_path(path: str) -> str:
    return os.path.normcase(os.path.abspath(clean_unicode_path(path)))


def file_signature(path: str, nanos: bool = False) -> Optional[list]:
    """[kích thước, thời điểm sửa]. nanos=True giữ mtime tới nano giây (2 tệp nhỏ tạo trong cùng một giây vẫn khác)."""
    try:
        st = os.stat(clean_unicode_path(path))
        return [st.st_size, st.st_mtime_ns if nanos else int(st.st_mtime)]
    except OSError:
        return None


def write_json_atomic(path: str, payload: dict) -> bool:
    """Ghi ra .tmp rồi os.replace: tệp cũ không bị cắt nửa chừng nếu tiến trình chết giữa lúc ghi."""
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = f"{path}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp, path)
        return True
    except OSError:
        return False
