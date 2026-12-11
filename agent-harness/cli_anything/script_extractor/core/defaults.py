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


def rechunk_config(has_audio: bool = True, auto_after_generate: bool = False) -> dict[str, Any]:
    """Profile Rechunk hiện hành, chuẩn hoá y như `build_rechunk_runtime_config` của GUI."""
    settings = _settings()
    if settings is None:
        return {}
    try:
        from src.core.system_settings import SystemSettingsManager

        cfg = dict(SystemSettingsManager().get_rechunk_config(
            has_audio=bool(has_audio), vad_available=_vad_available(), mms_available=True
        ))
    except Exception:
        cfg = dict(getattr(settings, "rechunk_config", {}) or {})
    if auto_after_generate:
        # Generate đã chạy MMS: chỉ căn thêm khối còn thiếu, không chạy lặp (như GUI)
        cfg["mms_only_missing_words"] = True
    mode = str(cfg.get("mode", "smart"))
    if mode == "llm":
        cfg["max_words"] = int(cfg.get("llm_max_words", 12))
        cfg["max_chars_per_line"] = int(cfg.get("llm_max_chars_per_line", 42))
        cfg["max_lines"] = int(cfg.get("llm_max_lines", 2))
    elif mode == "text":
        cpl = int(cfg.get("max_chars_per_line", 42) or 0)
        cfg["max_chars_per_line"] = cpl if cpl > 0 else None
    return cfg


def _vad_available() -> bool:
    try:
        from src.engines.firered_vad import FireRedVadEngine

        return bool(FireRedVadEngine.is_downloaded())
    except Exception:
        return False
