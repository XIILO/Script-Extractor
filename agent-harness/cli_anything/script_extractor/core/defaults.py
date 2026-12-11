# -*- coding: utf-8 -*-
"""Giá trị mặc định của CLI lấy từ settings của app (một nguồn sự thật).

Người dùng chỉnh Cài đặt trong GUI -> file config/system_settings.json đổi -> lần chạy CLI
kế tiếp tự dùng giá trị mới. Tham số truyền tay trên dòng lệnh chỉ áp cho phiên đó,
không ghi ngược vào settings.
"""
from __future__ import annotations

from typing import Any

# Dùng khi chưa đọc được settings (thiếu src/, file hỏng...) — khớp mặc định cũ của CLI.
_FALLBACK = {
    "max_words": 15,
    "max_lines": 2,
    "offset_start_ms": 0,
    "offset_end_ms": 0,
    "forced_align": True,
    "vad": True,
    "snap_gap_ms": 800,
    "snap_mode": "out",
}


def _settings():
    """Settings hiện tại của app; None nếu không đọc được (không làm hỏng lệnh CLI)."""
    try:
        from src.core.system_settings import SystemSettingsManager

        manager = SystemSettingsManager()
        reload = getattr(manager, "reload", None)
        if callable(reload):
            try:
                reload()  # GUI có thể vừa đổi settings; REPL cũng thấy giá trị mới
            except Exception:
                pass
        return getattr(manager, "settings", None)
    except Exception:
        return None


def _int(value: Any, fallback: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return fallback


def transcribe_defaults() -> dict[str, Any]:
    """Mặc định cho `transcribe run`, lấy từ Cài đặt → Rechunk (profile user đang dùng)."""
    settings = _settings()
    cfg = dict(getattr(settings, "rechunk_config", {}) or {}) if settings is not None else {}
    return {
        "max_words": _int(cfg.get("max_words"), _FALLBACK["max_words"]),
        "max_lines": _int(cfg.get("max_lines"), _FALLBACK["max_lines"]),
        "offset_start_ms": _int(cfg.get("offset_start_ms"), _FALLBACK["offset_start_ms"]),
        "offset_end_ms": _int(cfg.get("offset_end_ms"), _FALLBACK["offset_end_ms"]),
        "forced_align": bool(cfg.get("use_mms_align", _FALLBACK["forced_align"])),
        "vad": bool(cfg.get("use_vad_pacing", _FALLBACK["vad"])),
    }


def snap_defaults() -> dict[str, Any]:
    """Mặc định cho `subtitle snap`: ngưỡng + kiểu nối khít theo Cài đặt."""
    settings = _settings()
    mode = str(getattr(settings, "snap_mode", _FALLBACK["snap_mode"]) or _FALLBACK["snap_mode"])
    if mode not in ("out", "in", "center"):
        mode = _FALLBACK["snap_mode"]
    return {
        "gap_ms": _int(getattr(settings, "snap_gap_ms", _FALLBACK["snap_gap_ms"]), _FALLBACK["snap_gap_ms"]),
        "mode": mode,
    }


def auto_rechunk_enabled() -> bool:
    """Cài đặt → Rechunk → tự chia lại câu sau khi Generate (GUI bật mặc định)."""
    settings = _settings()
    if settings is None:
        return True
    return bool(getattr(settings, "auto_rechunk_after_generate", True))


def rechunk_config(has_audio: bool = True) -> dict[str, Any]:
    """Profile Rechunk hiện hành (đã quy đổi theo có audio hay không)."""
    settings = _settings()
    if settings is None:
        return {}
    try:
        from src.core.system_settings import SystemSettingsManager

        return SystemSettingsManager().get_rechunk_config(
            has_audio=bool(has_audio), vad_available=True, mms_available=True
        )
    except Exception:
        return dict(getattr(settings, "rechunk_config", {}) or {})
