# -*- coding: utf-8 -*-
"""CRUD preset Marker vùng (tên + màu + ghi chú). Hàm thuần trên list[dict], lưu trữ do SystemSettings đảm nhiệm."""
from __future__ import annotations

from typing import Any

PRESET_KEYS = ("name", "color", "note")
MAX_PRESETS = 50  # đủ rộng cho menu chuột phải mà không thành danh sách cuộn dài


def sanitize_presets(raw: Any) -> list[dict[str, str]]:
    """Đọc từ JSON người dùng có thể sửa tay: bỏ mục sai kiểu/trống tên/trùng tên, ép mọi trường về chuỗi."""
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    if not isinstance(raw, list):
        return out
    for item in raw:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name", "")).strip()
        if not name or name.casefold() in seen:
            continue
        seen.add(name.casefold())
        out.append({"name": name, "color": str(item.get("color", "") or ""), "note": str(item.get("note", "") or "")})
        if len(out) >= MAX_PRESETS:
            break
    return out


def find_preset(presets: list[dict[str, str]], name: str) -> int:
    key = (name or "").strip().casefold()
    return next((i for i, p in enumerate(presets) if p["name"].casefold() == key), -1)


def add_preset(presets: list[dict[str, str]], name: str, color: str = "", note: str = "") -> str:
    """Create. Trả '' nếu thành công, ngược lại là lý do lỗi (hiện thẳng cho người dùng)."""
    name = (name or "").strip()
    if not name:
        return "Tên preset không được để trống."
    if find_preset(presets, name) >= 0:
        return f"Đã có preset tên “{name}”."
    if len(presets) >= MAX_PRESETS:
        return f"Tối đa {MAX_PRESETS} preset — hãy xoá bớt trước khi thêm."
    presets.append({"name": name, "color": color or "", "note": note or ""})
    return ""


def update_preset(presets: list[dict[str, str]], name: str, *, color: str | None = None,
                  note: str | None = None, new_name: str | None = None) -> str:
    """Update: ghi đè màu/ghi chú và/hoặc đổi tên (không cho trùng tên preset khác)."""
    idx = find_preset(presets, name)
    if idx < 0:
        return f"Không tìm thấy preset “{name}”."
    if new_name is not None:
        new_name = new_name.strip()
        if not new_name:
            return "Tên preset không được để trống."
        other = find_preset(presets, new_name)
        if other >= 0 and other != idx:
            return f"Đã có preset tên “{new_name}”."
        presets[idx]["name"] = new_name
    if color is not None:
        presets[idx]["color"] = color
    if note is not None:
        presets[idx]["note"] = note
    return ""


def delete_preset(presets: list[dict[str, str]], name: str) -> bool:
    idx = find_preset(presets, name)
    if idx < 0:
        return False
    del presets[idx]
    return True
