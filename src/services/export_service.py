# -*- coding: utf-8 -*-
"""Thư mục xuất + lịch sử xuất tài nguyên của một dự án.

Mọi tệp xuất nằm ngay trong thư mục lưu dự án, chia rõ theo loại để mở Explorer là thấy ngay:

    <thư mục dự án>/exports/video/       video cắt/gộp (mp4, mov, mkv, mxf...)
    <thư mục dự án>/exports/audio/       audio trích/gộp (wav, mp3, m4a...)
    <thư mục dự án>/exports/subtitles/   phụ đề (.srt, .vtt, .txt, .json...)

Chỉ mục đọc nhanh: ``exports/export_history.json`` — mỗi lần xuất ghi một mục (thời điểm, loại, chế độ xuất,
đường dẫn, dung lượng, thời lượng). Khi mở lịch sử, mục mà tệp đã bị xoá/đổi tên được đánh dấu ``exists=False``;
tệp có trong thư mục mà chưa có trong chỉ mục thì được bổ sung (``mode=""``) — nhờ vậy lịch sử luôn khớp đĩa.

Chỉ dùng thư viện chuẩn; ghi tệp theo kiểu atomic (``.tmp`` + ``os.replace``) và có khoá luồng vì phần xuất
media chạy trong luồng nền.
"""
from __future__ import annotations

import json
import os
import threading
import time

EXPORTS_DIRNAME = "exports"
HISTORY_FILENAME = "export_history.json"
HISTORY_VERSION = 1
HISTORY_LIMIT = 500

KIND_VIDEO = "video"
KIND_AUDIO = "audio"
KIND_SUBTITLE = "subtitles"

KIND_DIRS = {KIND_VIDEO: "video", KIND_AUDIO: "audio", KIND_SUBTITLE: "subtitles"}
KIND_LABELS = {KIND_VIDEO: "Video", KIND_AUDIO: "Âm thanh", KIND_SUBTITLE: "Phụ đề"}

VIDEO_EXTS = frozenset({".mp4", ".mov", ".mkv", ".m4v", ".avi", ".webm", ".mxf", ".wmv", ".ts", ".mts"})
AUDIO_EXTS = frozenset({".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".wma"})
SUBTITLE_EXTS = frozenset({".srt", ".vtt", ".txt", ".json", ".csv", ".tsv", ".ass", ".ssa"})

_EXTS_BY_KIND = {KIND_VIDEO: VIDEO_EXTS, KIND_AUDIO: AUDIO_EXTS, KIND_SUBTITLE: SUBTITLE_EXTS}

_HISTORY_LOCK = threading.Lock()


# --------------------------------------------------------------------------- loại tài nguyên
def normalize_kind(kind: str | None) -> str:
    """Chuẩn hoá tên loại (chấp nhận cả tiếng Việt) về một trong ba loại thư mục."""
    key = (kind or "").strip().lower()
    if key in (KIND_AUDIO, "âm thanh", "am thanh", "audio_only"):
        return KIND_AUDIO
    if key in (KIND_SUBTITLE, "subtitle", "phụ đề", "phu de", "caption", "captions"):
        return KIND_SUBTITLE
    return KIND_VIDEO


def kind_for_path(path: str | None) -> str:
    """Đoán loại theo phần mở rộng (mặc định là video)."""
    ext = os.path.splitext(path or "")[1].lower()
    for kind, exts in _EXTS_BY_KIND.items():
        if ext in exts:
            return kind
    return KIND_VIDEO


# --------------------------------------------------------------------------- thư mục đích
def project_exports_root(project_path: str | None) -> str | None:
    """<thư mục dự án>/exports. None khi dự án chưa được lưu (không có thư mục để bám vào)."""
    if not project_path:
        return None
    folder = os.path.dirname(os.path.abspath(project_path))
    if not folder:
        return None
    return os.path.join(folder, EXPORTS_DIRNAME)


def export_dir(project_path: str | None, kind: str, create: bool = True) -> str | None:
    """Thư mục xuất theo loại, tự tạo nếu cần. None khi dự án chưa lưu hoặc không tạo được."""
    root = project_exports_root(project_path)
    if root is None:
        return None
    path = os.path.join(root, KIND_DIRS[normalize_kind(kind)])
    if create:
        try:
            os.makedirs(path, exist_ok=True)
        except OSError:
            return None
    return path


def unique_target(directory: str, stem: str, ext: str) -> str:
    """Đường dẫn chưa tồn tại: ``ten``, ``ten (2)``, ``ten (3)``... để không ghi đè bản xuất cũ."""
    base = (stem or "export").strip() or "export"
    suffix = ext or ""
    if suffix and not suffix.startswith("."):
        suffix = "." + suffix
    candidate = os.path.join(directory, f"{base}{suffix}")
    if not os.path.exists(candidate):
        return candidate
    index = 2
    while True:
        candidate = os.path.join(directory, f"{base} ({index}){suffix}")
        if not os.path.exists(candidate):
            return candidate
        index += 1


# --------------------------------------------------------------------------- lịch sử
def history_path(project_path: str | None) -> str | None:
    root = project_exports_root(project_path)
    return os.path.join(root, HISTORY_FILENAME) if root else None


def _key(path: str) -> str:
    return os.path.normcase(os.path.abspath(path)) if path else ""


def _entry_from_file(path: str, kind: str | None = None, mode: str = "",
                     duration_ms: int | None = None, exported_at: float | None = None) -> dict:
    try:
        stat = os.stat(path)
        size, mtime = int(stat.st_size), float(stat.st_mtime)
    except OSError:
        size, mtime = 0, None
    return {
        "path": os.path.abspath(path),
        "kind": normalize_kind(kind or kind_for_path(path)),
        "name": os.path.basename(path),
        "ext": os.path.splitext(path)[1].lower(),
        "mode": mode or "",
        "size": size,
        "duration_ms": int(duration_ms) if duration_ms else None,
        "exported_at": float(exported_at if exported_at is not None else (mtime or time.time())),
    }


def _read_raw(path: str) -> list[dict]:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return []
    if isinstance(data, dict):
        data = data.get("exports") or []
    if not isinstance(data, list):
        return []
    return [item for item in data if isinstance(item, dict)]


def _write_raw(path: str, entries: list[dict]) -> bool:
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
    except OSError:
        return False
    body = {
        "version": HISTORY_VERSION,
        "updated_at": time.time(),
        "exports": [
            {k: item.get(k) for k in
             ("path", "kind", "name", "ext", "mode", "size", "duration_ms", "exported_at")}
            for item in entries
        ],
    }
    tmp = f"{path}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(body, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
        return True
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass
        return False


def record_export(project_path: str | None, path: str, *, kind: str | None = None, mode: str = "",
                  duration_ms: int | None = None) -> bool:
    """Ghi một bản xuất vào chỉ mục (bỏ mục trùng đường dẫn, mới nhất lên đầu)."""
    target = history_path(project_path)
    if not target or not path:
        return False
    entry = _entry_from_file(path, kind, mode, duration_ms, time.time())
    with _HISTORY_LOCK:
        entries = [item for item in _read_raw(target) if _key(str(item.get("path") or "")) != _key(entry["path"])]
        entries.insert(0, entry)
        return _write_raw(target, entries[:HISTORY_LIMIT])


def load_history(project_path: str | None, sync: bool = True) -> list[dict]:
    """Lịch sử xuất (mới nhất trước) + đối chiếu đĩa: ``exists=False`` cho tệp đã mất.

    sync=True: bổ sung tệp có trong ``exports/`` mà chỉ mục chưa biết, rồi ghi lại chỉ mục.
    """
    index_path = history_path(project_path)
    if not index_path:
        return []
    with _HISTORY_LOCK:
        raw = _read_raw(index_path)

    entries: dict[str, dict] = {}
    for item in raw:
        path = str(item.get("path") or "")
        if not path:
            continue
        entry = _entry_from_file(path, item.get("kind"), str(item.get("mode") or ""),
                                 item.get("duration_ms"), item.get("exported_at"))
        # Giữ nguyên thời điểm xuất đã ghi, không lấy mtime của tệp
        if item.get("exported_at"):
            try:
                entry["exported_at"] = float(item["exported_at"])
            except (TypeError, ValueError):
                pass
        if item.get("size"):
            try:
                entry["size"] = int(item["size"])
            except (TypeError, ValueError):
                pass
        entries[_key(path)] = entry

    added = False
    if sync:
        root = project_exports_root(project_path)
        for kind, dirname in KIND_DIRS.items():
            folder = os.path.join(root, dirname)
            try:
                names = os.listdir(folder)
            except OSError:
                continue
            for name in names:
                full = os.path.join(folder, name)
                if not os.path.isfile(full):
                    continue
                if os.path.splitext(name)[1].lower() not in _EXTS_BY_KIND[kind]:
                    continue
                if _key(full) in entries:
                    continue
                entries[_key(full)] = _entry_from_file(full, kind)
                added = True

    ordered = sorted(entries.values(), key=lambda e: e["exported_at"], reverse=True)
    for entry in ordered:
        entry["exists"] = os.path.isfile(entry["path"])

    if sync and (added or len(ordered) != len(raw)):
        with _HISTORY_LOCK:
            _write_raw(index_path, ordered[:HISTORY_LIMIT])
    return ordered


def summary(entries: list[dict]) -> dict:
    """Thống kê nhanh cho tiêu đề hộp thoại."""
    counts = {kind: 0 for kind in KIND_DIRS}
    total_size = 0
    missing = 0
    for entry in entries:
        counts[normalize_kind(entry.get("kind"))] = counts.get(normalize_kind(entry.get("kind")), 0) + 1
        total_size += int(entry.get("size") or 0)
        if not entry.get("exists", True):
            missing += 1
    return {"total": len(entries), "counts": counts, "size": total_size, "missing": missing}


def format_size(size: int) -> str:
    """Dung lượng dạng ngắn gọn cho bảng lịch sử."""
    value = float(max(0, int(size or 0)))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} TB"
