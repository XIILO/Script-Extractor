# -*- coding: utf-8 -*-
"""Thông tin phiên bản ứng dụng và ABI của lớp runtime (PyInstaller _internal/.exe)."""
from __future__ import annotations

import re

APP_VERSION: str = "2.1.110"
RUNTIME_ABI: int = 1


def parse_version(version_str: str) -> tuple[int, ...]:
    """Chuẩn hóa chuỗi phiên bản (ví dụ 'v2.1.0', '2.1.3-beta') thành tuple số nguyên."""
    cleaned = str(version_str or "").strip().lstrip("vV")
    if not cleaned:
        return (0,)
    # Tách phần core trước dấu '-' hoặc '+' (semver pre-release/build)
    core = re.split(r"[-+]", cleaned, maxsplit=1)[0]
    parts: list[int] = []
    for seg in core.split("."):
        m = re.match(r"(\d+)", seg.strip())
        parts.append(int(m.group(1)) if m else 0)
    # Bỏ số 0 thừa ở cuối để '2.1' == '2.1.0'
    while len(parts) > 1 and parts[-1] == 0:
        parts.pop()
    return tuple(parts) or (0,)


def is_newer_version(candidate: str, current: str = APP_VERSION) -> bool:
    """Trả về True nếu phiên bản candidate mới hơn current."""
    return parse_version(candidate) > parse_version(current)
