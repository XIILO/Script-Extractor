# -*- coding: utf-8 -*-
"""
Khung quản lý, liên kết và xóa cứng mô hình Giọng đọc (Piper TTS).
- Tách hoàn toàn trọng số & runtime ra khỏi mã nguồn (`models/tts/piper/` hoặc thư mục người dùng tự liên kết),
  giữ `RUNTIME_ABI = 1` để mọi bản cập nhật nhỏ (patch) phát hành qua GitHub đều chạy mượt ở mọi máy.
"""
from __future__ import annotations

import io
import json
import os
import tempfile
import threading
import urllib.request
import zipfile
from typing import Any, Callable, Iterable, Optional

from src.core.logger import logger
from src.core.types import RuntimePaths
from src.core.utils import clean_unicode_path
from src.engines.model_manager import hard_delete_path

HF_VOICES_BASE = "https://huggingface.co/rhasspy/piper-voices/resolve/main/"
PIPER_WHEEL_URL = (
    "https://files.pythonhosted.org/packages/3e/01/"
    "8554117faaccb410c6010df0ab1f5e4ed0d754b1127a6d531b80cdfbb855/"
    "piper_tts-1.9.3-cp39-abi3-win_amd64.whl"
)
PIPER_RUNTIME_BYTES = 34_800_000
G2PW_BYTES = 113_000_000

BUILTIN_PIPER_VOICES: list[dict[str, Any]] = [
    {
        "id": "vi_VN-vais1000-medium",
        "label": "Tiếng Việt — vais1000 (Medium • Chuẩn nhất)",
        "language": "vi",
        "quality": "medium",
        "repo_prefix": "vi/vi_VN/vais1000/medium/vi_VN-vais1000-medium",
        "size_bytes": 63_200_000,
    },
    {
        "id": "vi_VN-25hours_single-low",
        "label": "Tiếng Việt — 25hours_single (Low • Nhẹ)",
        "language": "vi",
        "quality": "low",
        "repo_prefix": "vi/vi_VN/25hours_single/low/vi_VN-25hours_single-low",
        "size_bytes": 63_100_000,
    },
    {
        "id": "vi_VN-vivos-x_low",
        "label": "Tiếng Việt — vivos 65 giọng (x_low)",
        "language": "vi",
        "quality": "x_low",
        "repo_prefix": "vi/vi_VN/vivos/x_low/vi_VN-vivos-x_low",
        "size_bytes": 27_800_000,
    },
    {
        "id": "en_US-lessac-high",
        "label": "Tiếng Anh (Mỹ) — Lessac (High • Rõ nét nhất)",
        "language": "en",
        "quality": "high",
        "repo_prefix": "en/en_US/lessac/high/en_US-lessac-high",
        "size_bytes": 113_900_000,
    },
    {
        "id": "en_US-ryan-high",
        "label": "Tiếng Anh (Mỹ) — Ryan Nam (High)",
        "language": "en",
        "quality": "high",
        "repo_prefix": "en/en_US/ryan/high/en_US-ryan-high",
        "size_bytes": 120_800_000,
    },
    {
        "id": "en_US-amy-medium",
        "label": "Tiếng Anh (Mỹ) — Amy (Medium)",
        "language": "en",
        "quality": "medium",
        "repo_prefix": "en/en_US/amy/medium/en_US-amy-medium",
        "size_bytes": 63_200_000,
    },
    {
        "id": "en_GB-cori-high",
        "label": "Tiếng Anh (Anh) — Cori (High)",
        "language": "en",
        "quality": "high",
        "repo_prefix": "en/en_GB/cori/high/en_GB-cori-high",
        "size_bytes": 114_200_000,
    },
    {
        "id": "zh_CN-huayan-medium",
        "label": "Tiếng Trung — Huayan (Medium • Chuẩn nhất)",
        "language": "zh",
        "quality": "medium",
        "repo_prefix": "zh/zh_CN/huayan/medium/zh_CN-huayan-medium",
        "size_bytes": 63_200_000,
    },
    {
        "id": "zh_CN-chaowen-medium",
        "label": "Tiếng Trung — Chaowen (Medium)",
        "language": "zh",
        "quality": "medium",
        "repo_prefix": "zh/zh_CN/chaowen/medium/zh_CN-chaowen-medium",
        "size_bytes": 63_200_000,
    },
    {
        "id": "zh_CN-xiao_ya-medium",
        "label": "Tiếng Trung — Xiao Ya (Medium)",
        "language": "zh",
        "quality": "medium",
        "repo_prefix": "zh/zh_CN/xiao_ya/medium/zh_CN-xiao_ya-medium",
        "size_bytes": 63_200_000,
    },
    {
        "id": "ja_JP-kokoro-medium",
        "label": "Tiếng Nhật — Kokoro (Medium)",
        "language": "ja",
        "quality": "medium",
        "repo_prefix": "ja/ja_JP/kokoro/medium/ja_JP-kokoro-medium",
        "size_bytes": 63_200_000,
    },
    {
        "id": "ko_KR-kss-medium",
        "label": "Tiếng Hàn — KSS (Medium)",
        "language": "ko",
        "quality": "medium",
        "repo_prefix": "ko/ko_KR/kss/medium/ko_KR-kss-medium",
        "size_bytes": 63_200_000,
    },
]


class TtsDownloadCancelled(Exception):
    is_cancellation = True


def _resolve_models_root(models_dir: str | None = None) -> str:
    base = models_dir if models_dir else RuntimePaths.detect().model_dir
    return os.path.normpath(clean_unicode_path(base))


def tts_root_dir(models_dir: str | None = None) -> str:
    return os.path.join(_resolve_models_root(models_dir), "tts")


def piper_root_dir(models_dir: str | None = None) -> str:
    return os.path.join(tts_root_dir(models_dir), "piper")


def voices_dir(models_dir: str | None = None) -> str:
    return os.path.join(piper_root_dir(models_dir), "voices")


def runtime_dir(models_dir: str | None = None) -> str:
    return os.path.join(piper_root_dir(models_dir), "runtime")


def g2pw_dir(models_dir: str | None = None) -> str:
    return os.path.join(piper_root_dir(models_dir), "g2pW")


def is_runtime_available(models_dir: str | None = None) -> bool:
    rt = runtime_dir(models_dir)
    return (
        os.path.isfile(os.path.join(rt, "piper_tts", "voice.py"))
        and os.path.isdir(os.path.join(rt, "piper_tts", "espeak-ng-data"))
    )


def _is_voice_pair_valid(onnx_path: str) -> bool:
    return os.path.isfile(onnx_path) and os.path.getsize(onnx_path) > 0 and os.path.isfile(onnx_path + ".json")


def scan_voices_in_dir(directory: str) -> dict[str, dict[str, str]]:
    """Quét toàn bộ cặp `.onnx` + `.onnx.json` hợp lệ trong một thư mục (hoặc thư mục con trực tiếp)."""
    found: dict[str, dict[str, str]] = {}
    norm = os.path.normpath(clean_unicode_path(directory)) if directory else ""
    if not norm or not os.path.isdir(norm):
        return found

    def _check_folder(folder: str) -> None:
        try:
            entries = sorted(os.listdir(folder))
        except OSError:
            return
        for fname in entries:
            if not fname.lower().endswith(".onnx"):
                continue
            onnx_p = os.path.join(folder, fname)
            if _is_voice_pair_valid(onnx_p):
                vid = fname[:-5]
                if vid not in found:
                    found[vid] = {"id": vid, "onnx_path": onnx_p, "config_path": onnx_p + ".json", "dir": folder}

    _check_folder(norm)
    try:
        for entry in sorted(os.scandir(norm), key=lambda e: e.name.lower()):
            if entry.is_dir():
                _check_folder(entry.path)
    except OSError:
        pass
    return found


def scan_linked_voices(
    linked_dirs: Iterable[str] = (),
    models_dir: str | None = None,
) -> dict[str, dict[str, Any]]:
    """Trả về `{voice_id: info}` gồm giọng tải sẵn trong `models/tts/piper/voices/` và các thư mục liên kết ngoài."""
    merged: dict[str, dict[str, Any]] = {}
    local_root = voices_dir(models_dir)
    for vid, info in scan_voices_in_dir(local_root).items():
        merged[vid] = {**info, "source": "local", "linked_root": local_root}

    for ext in linked_dirs or ():
        ext_norm = os.path.normpath(clean_unicode_path(ext)) if ext else ""
        if not ext_norm or os.path.normcase(ext_norm) == os.path.normcase(os.path.abspath(local_root)):
            continue
        for vid, info in scan_voices_in_dir(ext_norm).items():
            if vid not in merged:
                merged[vid] = {**info, "source": "linked", "linked_root": ext_norm}
    return merged


def list_voices(
    linked_dirs: Iterable[str] = (),
    models_dir: str | None = None,
) -> list[dict[str, Any]]:
    """Danh sách hợp nhất giữa catalog mặc định và các model giọng nói ngoài đang liên kết."""
    discovered = scan_linked_voices(linked_dirs=linked_dirs, models_dir=models_dir)
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for spec in BUILTIN_PIPER_VOICES:
        vid = spec["id"]
        seen.add(vid)
        hit = discovered.get(vid)
        status = hit["source"] if hit else "missing"
        out.append({**spec, "status": status, "local_info": hit})

    for vid in sorted(discovered):
        if vid in seen:
            continue
        hit = discovered[vid]
        lang = vid.split("_", 1)[0] if "_" in vid else ""
        out.append({
            "id": vid,
            "label": f"{vid} (Liên kết ngoài)",
            "language": lang,
            "quality": "custom",
            "repo_prefix": "",
            "size_bytes": os.path.getsize(hit["onnx_path"]) if os.path.isfile(hit["onnx_path"]) else 0,
            "status": hit["source"],
            "local_info": hit,
        })
    return out


def get_voice_spec(
    voice_id: str | None = None,
    linked_dirs: Iterable[str] = (),
    models_dir: str | None = None,
) -> dict[str, Any]:
    key = (voice_id or "").strip()
    voices = list_voices(linked_dirs=linked_dirs, models_dir=models_dir)
    for v in voices:
        if v["id"] == key:
            return dict(v)
    return dict(voices[0]) if voices else {"id": "", "label": "", "size_bytes": 0, "status": "missing"}


def voice_missing_bytes(
    voice_id: str | None = None,
    linked_dirs: Iterable[str] = (),
    models_dir: str | None = None,
) -> int:
    spec = get_voice_spec(voice_id, linked_dirs=linked_dirs, models_dir=models_dir)
    hit = spec.get("local_info")
    missing = 0 if (hit and _is_voice_pair_valid(hit["onnx_path"])) else int(spec.get("size_bytes") or 0)
    if missing > 0 and not is_runtime_available(models_dir):
        missing += PIPER_RUNTIME_BYTES
    return missing


def validate_linked_voice_dir(folder_path: str) -> tuple[bool, int]:
    """Kiểm tra thư mục ngoài có chứa ít nhất một cặp `.onnx` + `.onnx.json` hợp lệ hay không."""
    found = scan_voices_in_dir(folder_path)
    return (len(found) > 0, len(found))


def link_voice_dir(folder_path: str, linked_dirs: Iterable[str]) -> list[str]:
    norm = os.path.normpath(clean_unicode_path(folder_path)) if folder_path else ""
    if not norm:
        return list(linked_dirs)
    existing = [os.path.normpath(clean_unicode_path(p)) for p in (linked_dirs or ()) if p]
    keys = {os.path.normcase(p) for p in existing}
    if os.path.normcase(norm) not in keys:
        existing.append(norm)
    return existing


def unlink_voice_dir(folder_path: str, linked_dirs: Iterable[str]) -> list[str]:
    norm_k = os.path.normcase(os.path.normpath(clean_unicode_path(folder_path))) if folder_path else ""
    return [
        os.path.normpath(clean_unicode_path(p))
        for p in (linked_dirs or ())
        if p and os.path.normcase(os.path.normpath(clean_unicode_path(p))) != norm_k
    ]


_RUNTIME_LOCK = threading.Lock()
_FILE_LOCKS_GUARD = threading.Lock()
_FILE_LOCKS: dict[str, threading.Lock] = {}


def _file_lock(dest_path: str) -> threading.Lock:
    clean = os.path.normpath(clean_unicode_path(dest_path)) if dest_path else ""
    key = os.path.normcase(clean)
    with _FILE_LOCKS_GUARD:
        lock = _FILE_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _FILE_LOCKS[key] = lock
        return lock


def _install_runtime_if_missing(
    models_dir: str | None = None,
    cancel_event: Any = None,
) -> str:
    """Tải khung runtime `piper_tts` trên luồng nền (không kèm train/) vào `models/tts/piper/runtime/`, giữ `RUNTIME_ABI = 1`."""
    rt = runtime_dir(models_dir)
    if cancel_event is not None and cancel_event.is_set():
        raise TtsDownloadCancelled()
    if is_runtime_available(models_dir):
        return rt
    parent = os.path.dirname(rt)
    with _RUNTIME_LOCK:
        if cancel_event is not None and cancel_event.is_set():
            raise TtsDownloadCancelled()
        if is_runtime_available(models_dir):
            return rt
        os.makedirs(parent, exist_ok=True)
        # Dọn thư mục staging cũ nếu còn sót từ phiên bị tắt ngang; mỗi lượt dùng thư mục tạm riêng tránh đụng luồng
        legacy_part = rt + ".part"
        if os.path.exists(legacy_part):
            hard_delete_path(legacy_part, stop_at_parents=(parent,))
        staging = tempfile.mkdtemp(prefix="runtime.part.", dir=parent)
        try:
            req = urllib.request.Request(PIPER_WHEEL_URL, headers={"User-Agent": "Script-Extractor/1.0"})
            with urllib.request.urlopen(req, timeout=60) as resp:
                raw = resp.read()
            if cancel_event is not None and cancel_event.is_set():
                raise TtsDownloadCancelled()
            staging_abs = os.path.abspath(staging)
            with zipfile.ZipFile(io.BytesIO(raw)) as zf:
                for member in zf.infolist():
                    if member.is_dir():
                        continue
                    fn = member.filename
                    if not fn.startswith("piper_tts/") or fn.startswith("piper_tts/train/"):
                        continue
                    dest = os.path.abspath(os.path.join(staging_abs, fn))
                    if os.path.commonpath([staging_abs, dest]) != staging_abs:
                        continue
                    os.makedirs(os.path.dirname(dest), exist_ok=True)
                    with zf.open(member) as src, open(dest, "wb") as dst:
                        dst.write(src.read())
            if not (
                os.path.isfile(os.path.join(staging, "piper_tts", "voice.py"))
                and os.path.isdir(os.path.join(staging, "piper_tts", "espeak-ng-data"))
            ):
                raise IOError("Gói runtime piper_tts tải về thiếu voice.py hoặc espeak-ng-data.")
            if os.path.exists(rt):
                hard_delete_path(rt, stop_at_parents=(parent,))
            os.replace(staging, rt)
            return rt
        finally:
            if os.path.exists(staging):
                hard_delete_path(staging, stop_at_parents=(parent,))


def _download_file_atomic(
    url: str,
    dest_path: str,
    *,
    cancel_event: Any = None,
    on_bytes: Optional[Callable[[int], None]] = None,
) -> None:
    """Tải tệp model trên luồng nền theo cơ chế tạm + `os.replace`, chuẩn hóa đường dẫn Unicode/khoảng trắng."""
    if cancel_event is not None and cancel_event.is_set():
        raise TtsDownloadCancelled()
    clean_dest = os.path.normpath(clean_unicode_path(dest_path)) if str(dest_path or "").strip() else ""
    if not clean_dest:
        raise ValueError("Đường dẫn tệp tải về không được để trống.")
    os.makedirs(os.path.dirname(clean_dest), exist_ok=True)
    with _file_lock(clean_dest):
        if cancel_event is not None and cancel_event.is_set():
            raise TtsDownloadCancelled()
        if os.path.isfile(clean_dest) and os.path.getsize(clean_dest) > 0:
            return
        part_path = f"{clean_dest}.part.{threading.get_ident()}"
        hard_delete_path(part_path)
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Script-Extractor/1.0"})
            with urllib.request.urlopen(req, timeout=60) as resp:
                with open(part_path, "wb") as out_f:
                    while True:
                        if cancel_event is not None and cancel_event.is_set():
                            raise TtsDownloadCancelled()
                        chunk = resp.read(262_144)
                        if not chunk:
                            break
                        out_f.write(chunk)
                        if on_bytes:
                            on_bytes(len(chunk))
            if not os.path.isfile(part_path) or os.path.getsize(part_path) <= 0:
                raise IOError(f"Tệp tải về rỗng hoặc không hợp lệ: {url}")
            os.replace(part_path, clean_dest)
        finally:
            if os.path.exists(part_path):
                hard_delete_path(part_path)


def download_voice(
    on_progress: Optional[Callable[[float], None]] = None,
    cancel_event: Any = None,
    *,
    model_id: str | None = None,
    models_dir: str | None = None,
) -> str:
    """Tải runtime (nếu thiếu) và gói giọng Piper `.onnx` + `.onnx.json` vào `models/tts/piper/voices/<id>/`."""
    spec = get_voice_spec(model_id, models_dir=models_dir)
    prefix = str(spec.get("repo_prefix") or "").strip()
    if not prefix:
        hit = spec.get("local_info")
        if hit:
            return hit["dir"]
        raise RuntimeError(f"Giọng '{spec.get('id')}' là model liên kết ngoài, không có URL tải.")

    total_est = max(1, voice_missing_bytes(spec["id"], models_dir=models_dir))
    if on_progress:
        on_progress(0.02)

    if not is_runtime_available(models_dir):
        _install_runtime_if_missing(models_dir=models_dir, cancel_event=cancel_event)

    vid = spec["id"]
    dst_dir = os.path.join(voices_dir(models_dir), vid)
    os.makedirs(dst_dir, exist_ok=True)
    downloaded = PIPER_RUNTIME_BYTES if not is_runtime_available(models_dir) else 0

    def _bump(n: int) -> None:
        nonlocal downloaded
        downloaded += n
        if on_progress:
            on_progress(min(0.99, downloaded / float(total_est)))

    for ext in (".onnx.json", ".onnx"):
        url = f"{HF_VOICES_BASE}{prefix}{ext}?download=true"
        dst = os.path.join(dst_dir, f"{vid}{ext}")
        if os.path.isfile(dst) and os.path.getsize(dst) > 0:
            continue
        _download_file_atomic(url, dst, cancel_event=cancel_event, on_bytes=_bump)

    if on_progress:
        on_progress(1.0)
    logger.info(f"[TTS] Đã tải giọng Piper '{vid}' -> '{dst_dir}'")
    return dst_dir


def _has_chinese_pinyin_voice(models_dir: str | None = None) -> bool:
    for info in scan_voices_in_dir(voices_dir(models_dir)).values():
        try:
            with open(info["config_path"], "r", encoding="utf-8") as f:
                cfg = json.load(f)
            if str(cfg.get("phoneme_type") or "").lower() == "pinyin":
                return True
        except Exception:
            pass
    return False


def delete_voice(voice_id: str | None = None, models_dir: str | None = None) -> bool:
    """
    Xóa cứng hoàn toàn gói giọng Piper trong `models/tts/piper/voices/<voice_id>` (không xóa thư mục liên kết ngoài).
    Nếu không còn giọng tiếng Trung pinyin thì dọn luôn `g2pW`/`bert-base-chinese`; không còn giọng nào thì dọn cả `runtime`.
    """
    vid = (voice_id or "").strip()
    if not vid:
        return False
    m_root = _resolve_models_root(models_dir)
    v_root = voices_dir(models_dir)
    target = os.path.join(v_root, vid)
    removed = False
    if os.path.isdir(target) or os.path.exists(target + ".part"):
        removed = hard_delete_path(target, stop_at_parents=(m_root,))
    else:
        # Hỗ trợ trường hợp người dùng chép trực tiếp `<vid>.onnx` + `<vid>.onnx.json` ngay dưới `voices/`
        for ext in (".onnx", ".onnx.json"):
            removed = hard_delete_path(os.path.join(v_root, f"{vid}{ext}"), stop_at_parents=(m_root,)) or removed

    if removed:
        if not _has_chinese_pinyin_voice(models_dir):
            for aux in (g2pw_dir(models_dir), os.path.join(piper_root_dir(models_dir), "bert-base-chinese")):
                hard_delete_path(aux, stop_at_parents=(m_root,))
        if not scan_voices_in_dir(v_root):
            hard_delete_path(piper_root_dir(models_dir), stop_at_parents=(m_root,))
    return removed


def delete_all_tts_resources(models_dir: str | None = None) -> bool:
    """Xóa cứng toàn bộ thư mục `models/tts` khỏi ổ đĩa (không chạm các thư mục liên kết ngoài)."""
    m_root = _resolve_models_root(models_dir)
    return hard_delete_path(tts_root_dir(models_dir), stop_at_parents=(m_root,))
