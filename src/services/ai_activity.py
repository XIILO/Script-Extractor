# -*- coding: utf-8 -*-
"""Nhật ký thao tác AI cho một dự án — bản ghi **tối giản**, không phình file.

Vì sao cần: khi LLM chạy CLI hoàn toàn ngầm, người dùng mở lại giao diện chỉ thấy dự án mà
không biết AI đã làm gì. File này ghi lại *thao tác làm thay đổi dữ liệu* để GUI hiện badge
"AI đã sửa" và tooltip liệt kê vài thao tác gần nhất.

Tối ưu dung lượng (bắt buộc):
- Chỉ ghi lệnh **làm thay đổi** dữ liệu (`pool add`, `subtitle edit`, `timeline clip-move`…);
  mọi lệnh chỉ đọc (`list`, `info`, `probe`, `index`…) bị bỏ qua — đây là nguồn phình lớn nhất.
- Tham số được **tinh gọn**: bỏ giá trị mặc định/None/False, list chỉ lưu "N items: a, b, c",
  chuỗi dài cắt còn 120 ký tự, đường dẫn chỉ lưu tên tệp.
- **Gộp trùng**: cùng lệnh + cùng tham số lặp liên tiếp thì tăng bộ đếm `n` thay vì thêm dòng.
- **Xoay vòng**: mỗi file tối đa `MAX_LINES` dòng và `MAX_BYTES` byte; vượt thì cắt bớt dòng cũ
  (ghi lại phần đuôi, atomic) nên không bao giờ dài vô hạn.

Định dạng: 1 dòng JSON/nhật ký, khoá ngắn để tiết kiệm byte:
    {"ts": 1765..., "cmd": "pool add", "p": {...}, "ok": true, "n": 1}
"""
from __future__ import annotations

import json
import os
import tempfile
import time
from typing import Any

LOG_NAME = "ai_activity.jsonl"
MAX_LINES = 300          # trần số dòng mỗi dự án
MAX_BYTES = 160_000      # trần dung lượng (~160 KB, khoảng 300 dòng đầy đủ)
MAX_READ_BYTES = 48_000  # GUI chỉ đọc phần đuôi khi hiển thị
MAX_STRING = 120         # chuỗi dài hơn thì cắt
MAX_LIST_PREVIEW = 3     # list: "N items: a, b, c"

#: Lệnh KHÔNG làm thay đổi dữ liệu -> không ghi nhật ký.
READONLY_VERBS = frozenset({
    "list", "info", "show", "probe", "status", "words", "acoustics",
    "inspect-acoustics", "index", "doctor", "help",
})

#: Tham số kỹ thuật của CLI, không phải "hành động" -> bỏ.
NOISE_PARAMS = frozenset({"json", "use_json", "no_autosave", "skin", "ctx", "in_repl"})


# --------------------------------------------------------------------- đường dẫn
def log_path(project_path: str | None) -> str | None:
    """File nhật ký nằm cạnh .sesproj (đi theo dự án). Không có dự án thì không ghi."""
    if not project_path:
        return None
    folder = os.path.dirname(os.path.abspath(project_path))
    if not folder:
        return None
    return os.path.join(folder, LOG_NAME)


# --------------------------------------------------------------------- tinh gọn
def _short(value: Any) -> Any:
    """Giá trị gọn: list -> 'N items: a, b, c', str dài -> cắt, path -> tên tệp."""
    if isinstance(value, (list, tuple, set)):
        items = list(value)
        if not items:
            return None
        names = []
        for item in items[:MAX_LIST_PREVIEW]:
            text = os.path.basename(str(item)) if os.path.sep in str(item) else str(item)
            names.append(text[:60])
        suffix = f", … +{len(items) - MAX_LIST_PREVIEW}" if len(items) > MAX_LIST_PREVIEW else ""
        return f"{len(items)} items: {', '.join(names)}{suffix}"
    if isinstance(value, dict):
        scalar = {str(k): v for k, v in list(value.items())[:8]
                  if isinstance(v, (str, int, float, bool)) or v is None}
        return {k: _short(v) for k, v in scalar.items()} or None
    if isinstance(value, str):
        text = os.path.basename(value) if (os.path.sep in value or "/" in value) else value
        return text if len(text) <= MAX_STRING else text[:MAX_STRING] + f"…(+{len(text) - MAX_STRING})"
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, float)):
        return value
    return str(value)[:MAX_STRING]


def compact_params(params: dict[str, Any], defaults: dict[str, Any] | None = None) -> dict[str, Any]:
    """Giữ lại tham số thật sự mang thông tin: bỏ rỗng/mặc định, tinh gọn list/str/path."""
    defaults = defaults or {}
    out: dict[str, Any] = {}
    for key, value in params.items():
        if key in NOISE_PARAMS:
            continue
        if value is None or value is False or value == "" or value == () or value == []:
            continue
        if key in defaults and value == defaults[key]:
            continue
        short = _short(value)
        if short is None or short == "":
            continue
        out[key] = short
    return out


def is_mutating_command(command: str) -> bool:
    """Lệnh chỉ đọc (list/info/probe…) thì không ghi nhật ký."""
    last = command.rsplit(" ", 1)[-1].strip().lower()
    return last not in READONLY_VERBS


# --------------------------------------------------------------------- ghi / đọc
def _read_lines(path: str) -> list[dict]:
    entries: list[dict] = []
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    data = json.loads(line)
                except ValueError:
                    continue
                if isinstance(data, dict):
                    entries.append(data)
    except OSError:
        return []
    return entries


def _trim(entries: list[dict]) -> list[dict]:
    """Giữ phần đuôi theo trần số dòng và dung lượng."""
    tail = entries[-MAX_LINES:]
    while len(tail) > 1:
        size = sum(len(json.dumps(e, ensure_ascii=False)) + 1 for e in tail)
        if size <= MAX_BYTES:
            break
        tail = tail[len(tail) // 4:] or tail[-1:]
    return tail


def _write_atomic(path: str, entries: list[dict]) -> None:
    folder = os.path.dirname(path) or "."
    os.makedirs(folder, exist_ok=True)
    handle, tmp = tempfile.mkstemp(prefix=".ai_activity_", suffix=".tmp", dir=folder)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            for entry in entries:
                out.write(json.dumps(entry, ensure_ascii=False, separators=(",", ":")) + "\n")
        os.replace(tmp, path)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def record(project_path: str | None, command: str, params: dict[str, Any],
           *, ok: bool = True, defaults: dict[str, Any] | None = None) -> bool:
    """Ghi 1 thao tác vào nhật ký của dự án. Trả False nếu bỏ qua/lỗi (không bao giờ raise)."""
    if not is_mutating_command(command):
        return False
    path = log_path(project_path)
    if not path:
        return False

    entry: dict[str, Any] = {"ts": int(time.time()), "cmd": command}
    compact = compact_params(params, defaults)
    if compact:
        entry["p"] = compact
    if not ok:
        entry["ok"] = False

    try:
        entries = _read_lines(path) if os.path.exists(path) else []
        # Gộp thao tác lặp liên tiếp (AI hay chạy vòng lặp): cùng lệnh + cùng tham số
        if entries and entries[-1].get("cmd") == command and entries[-1].get("p", {}) == compact:
            entries[-1]["ts"] = entry["ts"]
            entries[-1]["n"] = int(entries[-1].get("n", 1)) + 1
        else:
            entry["n"] = 1
            entries.append(entry)
        _write_atomic(path, _trim(entries))
        return True
    except OSError:
        return False


def read(project_path: str | None, limit: int = 8) -> list[dict]:
    """Đọc `limit` thao tác mới nhất (mới nhất ở cuối -> trả về mới nhất trước)."""
    path = log_path(project_path)
    if not path or not os.path.exists(path):
        return []
    try:
        if os.path.getsize(path) > MAX_READ_BYTES:
            with open(path, "rb") as handle:
                handle.seek(-MAX_READ_BYTES, os.SEEK_END)
                chunk = handle.read().decode("utf-8", errors="replace")
            lines = chunk.splitlines()[1:]      # bỏ dòng đầu có thể bị cắt giữa
            entries = []
            for line in lines:
                try:
                    entries.append(json.loads(line))
                except ValueError:
                    continue
        else:
            entries = _read_lines(path)
    except OSError:
        return []
    return list(reversed(entries[-limit:]))


_SUMMARY_CACHE: dict[tuple[str, int, int], dict[str, Any]] = {}


def summary(project_path: str | None) -> dict[str, Any]:
    """Tóm tắt cho GUI: tổng số thao tác + mốc mới nhất + vài thao tác gần nhất.

    Có cache theo (đường dẫn, mtime, size) nên dựng lại lưới dự án nhiều lần (đổi view, resize)
    không đọc đĩa lặp lại — giữ nhẹ luồng giao diện.
    """
    path = log_path(project_path)
    if not path or not os.path.exists(path):
        return {"ai_count": 0, "ai_last_ts": None, "ai_last": []}
    try:
        stat = os.stat(path)
    except OSError:
        return {"ai_count": 0, "ai_last_ts": None, "ai_last": []}

    key = (path, int(stat.st_mtime), int(stat.st_size))
    cached = _SUMMARY_CACHE.get(key)
    if cached is not None:
        return cached

    entries = read(project_path, limit=5)
    total = len(_read_lines(path))
    result = {
        "ai_count": total,
        "ai_last_ts": entries[0]["ts"] if entries else None,
        "ai_last": [e.get("cmd", "") for e in entries],
    }
    if len(_SUMMARY_CACHE) > 64:
        _SUMMARY_CACHE.clear()
    _SUMMARY_CACHE[key] = result
    return result
