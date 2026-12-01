# -*- coding: utf-8 -*-
"""
Sổ liên kết kịch bản -> media nguồn (lưu trong cache của app, không ghi gì vào tệp phụ đề).

Vì sao cần: SRT không có chỗ chứa metadata (thêm khối nào cũng thành câu phụ đề trong Premiere/trình phát), nên mở
lại 1 SRT thì app không biết audio gốc -> rechunk nhịp thở / chẻ theo đáy sóng bị khóa, hoặc tệ hơn là dùng nhầm
audio của clip đang chọn trong hàng đợi. Mỗi lần app ghi kịch bản (trích xuất, lưu, xuất, đồng bộ đa clip, liên kết tay)
thì ghi lại danh sách media theo đúng thứ tự (kịch bản gộp nhiều clip dựng timeline cộng dồn theo thứ tự này).

Khi mở kịch bản, tra lần lượt từ chính xác nhất xuống:
  1. Sổ liên kết: theo đường dẫn; tệp bị chuyển/đổi tên thì dò theo chữ ký (kích thước + thời điểm sửa giữ nguyên
     khi di chuyển/copy). Media bị chuyển thì thử đường dẫn tương đối so với kịch bản, rồi cùng tên cạnh kịch bản.
  2. Dòng "Path:" trong khối metadata (VTT/TXT/JSON có, SRT cũ của app cũng có).
  3. Media cùng tên, cùng thư mục với kịch bản (quy ước sidecar của app).
Mọi ứng viên phải qua kiểm tra thời lượng: kịch bản dài hơn media rõ rệt nghĩa là media đã bị thay / ghép nhầm.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import threading
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence

from src.core.logger import logger
from src.core.cache_store import canon_path, file_signature, write_json_atomic
from src.core.utils import AppEnvironment, clean_unicode_path

STORE_VERSION = 1
MAX_ENTRIES = 3000                 # Đủ cho vài năm dùng; quá thì bỏ bản ghi cũ nhất để tệp sổ không phình mãi
DURATION_TOLERANCE_MS = 1500       # Câu cuối được phép vượt media chút ít (đuôi phụ đề kéo dài, làm tròn mốc)
DURATION_TOLERANCE_RATIO = 0.02
MEDIA_EXTENSIONS = (".mp4", ".mov", ".mkv", ".m4v", ".avi", ".webm", ".wmv", ".flv",
                    ".wav", ".mp3", ".m4a", ".flac", ".aac", ".ogg", ".wma")  # Video trước: ưu tiên khi trùng tên
SCRIPT_EXTENSIONS = (".srt", ".vtt", ".txt", ".json")

_PATH_LINE_RE = re.compile(r"^\s*Path:\s*(.+?)\s*$", re.MULTILINE)
_lock = threading.Lock()  # Worker trích xuất và UI thread cùng ghi sổ


@dataclass
class SourceMatch:
    paths: List[str] = field(default_factory=list)
    via: str = ""      # "registry" | "metadata" | "sibling" | "" (không tìm được)
    note: str = ""     # Lý do bỏ ứng viên gần nhất (thiếu clip, lệch thời lượng...) để báo người dùng


# ----------------------------------------------------------------------
# Tiện ích
# ----------------------------------------------------------------------
def _store_path() -> str:
    return os.path.join(AppEnvironment.get_base_dir(), "cache", "script_sources.json")


def _signature(path: str) -> Optional[list]:
    # mtime đến nano giây: di chuyển / copy bằng Explorer giữ nguyên, còn 2 tệp nhỏ tạo cùng giây thì vẫn khác nhau
    return file_signature(path, nanos=True)


def _is_temp(path: str) -> bool:
    # Regenerate ghi SRT tạm vào %TEMP% rồi xóa: không đáng giữ trong sổ
    try:
        return os.path.commonpath([canon_path(path), canon_path(tempfile.gettempdir())]) == canon_path(tempfile.gettempdir())
    except ValueError:  # Khác ổ đĩa
        return False


def _fmt_sec(ms: int) -> str:
    s = max(0, int(round(ms / 1000.0)))
    return f"{s // 60}:{s % 60:02d}"


def _load() -> dict:
    try:
        with open(_store_path(), "r", encoding="utf-8") as f:
            data = json.load(f)
        if data.get("version") == STORE_VERSION and isinstance(data.get("entries"), dict):
            return data
    except (OSError, ValueError):
        pass
    return {"version": STORE_VERSION, "entries": {}}


def _save(data: dict) -> None:
    err = write_json_atomic(_store_path(), data)
    if err:
        logger.warning(f"[ScriptSources] Không ghi được sổ liên kết: {err}")


# ----------------------------------------------------------------------
# Ghi sổ
# ----------------------------------------------------------------------
def remember(script_path: str, media_paths: Sequence[str]) -> None:
    """Gọi SAU khi đã ghi xong tệp kịch bản (để chữ ký khớp tệp trên đĩa). Lỗi chỉ ghi log, không làm hỏng việc lưu."""
    if not script_path or not media_paths or _is_temp(script_path):
        return
    script_sig = _signature(script_path)
    if script_sig is None:
        return
    script_dir = os.path.dirname(os.path.abspath(script_path))
    sources = []
    for p in media_paths:
        clean_p = os.path.abspath(clean_unicode_path(p))
        if not os.path.isfile(clean_p):
            return  # Thiếu 1 clip thì timeline gộp sai: thà không ghi còn hơn ghi nửa vời
        try:
            rel = os.path.relpath(clean_p, script_dir)
        except ValueError:  # Khác ổ đĩa
            rel = ""
        sources.append({"path": clean_p, "rel": rel})

    with _lock:
        data = _load()
        entries: Dict[str, dict] = data["entries"]
        entries[canon_path(script_path)] = {"sig": script_sig, "sources": sources, "t": int(time.time())}
        if len(entries) > MAX_ENTRIES:
            for key in sorted(entries, key=lambda k: entries[k].get("t", 0))[:len(entries) - MAX_ENTRIES]:
                del entries[key]
        _save(data)


# ----------------------------------------------------------------------
# Tra cứu
# ----------------------------------------------------------------------
def _locate(abs_path: str, rel: str, script_dir: str) -> Optional[str]:
    """Media còn ở chỗ cũ; hoặc đi cùng kịch bản (chuyển cả thư mục); hoặc nằm ngay cạnh kịch bản."""
    candidates = [abs_path]
    if rel:
        candidates.append(os.path.normpath(os.path.join(script_dir, rel)))
    candidates.append(os.path.join(script_dir, os.path.basename(abs_path)))
    for cand in candidates:
        cand = clean_unicode_path(cand)
        if cand and os.path.isfile(cand):
            return cand
    return None


def _locate_all(raw_paths: List[str], rels: List[str], script_dir: str) -> tuple[List[str], str]:
    found, missing = [], []
    for p, rel in zip(raw_paths, rels):
        hit = _locate(p, rel, script_dir)
        (found if hit else missing).append(hit or p)
    if missing:
        sample = os.path.basename(missing[0])
        return [], (f"Không tìm thấy media nguồn '{sample}'." if len(raw_paths) == 1
                    else f"Thiếu {len(missing)}/{len(raw_paths)} clip nguồn (VD: '{sample}').")
    return found, ""


def _from_registry(script_path: str) -> tuple[List[str], str]:
    entries = _load()["entries"]
    entry = entries.get(canon_path(script_path))
    if entry is None:
        # Kịch bản bị chuyển chỗ / đổi tên: chữ ký giữ nguyên khi di chuyển hoặc copy bằng Explorer.
        # Nhiều bản ghi trùng chữ ký (copy ra nhiều nơi) mà trỏ khác media thì ưu tiên bản trùng tên tệp; vẫn mơ hồ thì
        # bỏ, không đoán bừa
        sig = _signature(script_path)
        same = [(k, e) for k, e in entries.items() if sig and e.get("sig") == sig]
        name = os.path.basename(canon_path(script_path))
        for group in (same, [(k, e) for k, e in same if os.path.basename(k) == name]):
            if group and all(e["sources"] == group[0][1]["sources"] for _, e in group):
                entry = group[0][1]
                break
    if not entry:
        return [], ""
    srcs = entry.get("sources") or []
    return _locate_all([s["path"] for s in srcs], [s.get("rel", "") for s in srcs],
                       os.path.dirname(os.path.abspath(script_path)))


def _metadata_texts(script_path: str) -> List[str]:
    try:
        with open(script_path, "r", encoding="utf-8-sig", errors="replace") as f:
            content = f.read()
    except OSError:
        return []
    if script_path.lower().endswith(".json"):
        # JSON escape xuống dòng trong text nên phải parse rồi mới dò được dòng "Path:"
        try:
            items = json.loads(content)
        except ValueError:
            return []
        return [str(it.get("text", "")) for it in items if isinstance(it, dict) and it.get("type") == "metadata"] \
            if isinstance(items, list) else []
    return [content]


def _from_metadata(script_path: str) -> tuple[List[str], str]:
    raw = []
    for text in _metadata_texts(script_path):
        for m in _PATH_LINE_RE.finditer(text):
            p = m.group(1)
            if os.path.splitext(p)[1].lower() in MEDIA_EXTENSIONS and p not in raw:
                raw.append(p)
    if not raw:
        return [], ""
    return _locate_all(raw, [""] * len(raw), os.path.dirname(os.path.abspath(script_path)))


def _from_sibling(script_path: str) -> List[str]:
    folder = os.path.dirname(os.path.abspath(script_path))
    stem = os.path.splitext(os.path.basename(script_path))[0]
    # "video01.vi.srt" (hậu tố ngôn ngữ) vẫn thuộc về "video01.mp4"
    stems = {stem.lower(), os.path.splitext(stem)[0].lower()}
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    hits = [n for n in names
            if os.path.splitext(n)[0].lower() in stems and os.path.splitext(n)[1].lower() in MEDIA_EXTENSIONS]
    if not hits:
        return []
    hits.sort(key=lambda n: (MEDIA_EXTENSIONS.index(os.path.splitext(n)[1].lower()), n.lower()))
    return [os.path.join(folder, hits[0])]


def check_duration(media_paths: Sequence[str], last_cue_end_ms: int) -> str:
    """'' nếu hợp lệ; ngược lại là câu giải thích. last_cue_end_ms <= 0 (văn bản không có mốc thật) thì bỏ qua."""
    if last_cue_end_ms <= 0:
        return ""
    from src.audio.media_io import get_accurate_audio_duration_ms
    durations = [get_accurate_audio_duration_ms(p) for p in media_paths]
    if not all(d > 0 for d in durations):
        return ""  # Không đọc được thời lượng thì không đủ căn cứ để từ chối
    total = sum(durations)
    if last_cue_end_ms > total + max(DURATION_TOLERANCE_MS, total * DURATION_TOLERANCE_RATIO):
        return (f"Kịch bản dài {_fmt_sec(last_cue_end_ms)} nhưng media chỉ dài {_fmt_sec(total)}: "
                f"có thể không đúng media nguồn.")
    return ""


def resolve(script_path: str, last_cue_end_ms: int) -> SourceMatch:
    """Tìm media nguồn của kịch bản. Tầng nào tìm ra mà qua kiểm tra thời lượng thì dừng; tầng 2-3 được ghi lại vào sổ."""
    if not script_path or not os.path.isfile(script_path):
        return SourceMatch()
    if os.path.splitext(script_path)[1].lower() in MEDIA_EXTENSIONS:
        return SourceMatch([script_path], "self")

    note = ""
    tiers = (("registry", lambda: _from_registry(script_path)),
             ("metadata", lambda: _from_metadata(script_path)),
             ("sibling", lambda: (_from_sibling(script_path), "")))
    for via, finder in tiers:
        paths, miss_note = finder()
        if not paths:
            note = note or miss_note
            continue
        mismatch = check_duration(paths, last_cue_end_ms)
        if mismatch:
            note = mismatch
            continue
        if via != "registry":
            remember(script_path, paths)
        return SourceMatch(paths, via)
    return SourceMatch([], "", note)
