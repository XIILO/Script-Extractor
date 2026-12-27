# -*- coding: utf-8 -*-
"""
File dự án (.sesproj, JSON) như project của Premiere: lưu Media Pool + các Sequence.
Phụ đề KHÔNG nằm trong dự án: nguồn sự thật vẫn là file SRT cạnh từng media (Media Pool tự dò lại khi mở dự án),
nên mở dự án ở máy khác hay sửa SRT bằng công cụ khác vẫn khớp.
"""
import json
import os
import re
import shutil
import time

from src.core.logger import logger
from src.core.sequence import Sequence, Track

PROJECT_EXT = ".sesproj"
PROJECT_FILTER = "Dự án Script Extractor (*.sesproj)"
PROJECT_VERSION = 1
MAX_RECENT = 12

_VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".ts", ".flv", ".wmv"}
_PREVIEW_CACHE: dict[tuple[str, int], dict] = {}

_CLIP_KEYS = ("path", "name", "start_ms", "end_ms", "in_ms", "media_dur_ms", "has_video", "speed", "src_dur_ms", "captions_linked", "locked", "disabled")


def _clip_to_dict(clip: dict) -> dict:
    data = {k: clip[k] for k in _CLIP_KEYS if k in clip}
    if clip.get("markers"):
        # Chép từng marker: snapshot hoàn tác không được dùng chung list với clip đang sửa
        data["markers"] = [dict(m) for m in clip["markers"]]
    color = clip.get("color")
    # QColor (dựng từ Media Pool) hoặc chuỗi hex (nạp từ dự án): canvas nhận cả hai
    data["color"] = color.name() if hasattr(color, "name") else color
    return data


def _track_to_dict(t: Track, index: dict[int, int]) -> dict:
    td = {
        "kind": t.kind, "name": t.name, "muted": t.muted, "hidden": t.hidden, "locked": t.locked,
        "targeted": bool(getattr(t, "targeted", True)),
        "caption_source": getattr(t, "caption_source", "") or "",
        "caption_language": getattr(t, "caption_language", "") or "",
        "clips": [index[id(c)] for c in t.clips],
    }
    blocks = getattr(t, "subtitle_blocks", None)
    if t.kind == "caption" and blocks:
        td["subtitle_blocks"] = [b.to_dict() if hasattr(b, "to_dict") else dict(b) for b in blocks]
    return td


def sequence_to_dict(seq: Sequence) -> dict:
    """Clip có hình nằm trên MỘT track video và MỘT track âm thanh bằng chính một dict: lưu theo chỉ số để giữ liên kết."""
    index: dict[int, int] = {}
    clips: list[dict] = []
    for t in seq.tracks:
        for c in t.clips:
            if id(c) not in index:
                index[id(c)] = len(clips)
                clips.append(_clip_to_dict(c))
    tracks = [_track_to_dict(t, index) for t in seq.tracks]
    main = [seq.tracks.index(t) for t in (seq.caption_main, seq.video_main, seq.audio_main)]
    active_cap = getattr(seq, "active_caption_track", seq.caption_main)
    active_cap_idx = seq.tracks.index(active_cap) if active_cap in seq.tracks else main[0]
    return {"name": seq.name, "tracks": tracks, "clips": clips, "main": main, "active_caption": active_cap_idx,
            "counters": dict(seq._counters),
            "markers": [dict(m) for m in seq.markers],
            "markers_enabled": bool(getattr(seq, "markers_enabled", True)),
            "markers_targeted": bool(getattr(seq, "markers_targeted", True)),
            "markers_locked": bool(getattr(seq, "markers_locked", False)),
            "markers_synced": bool(getattr(seq, "markers_synced", True)),
            "in_out_synced": bool(getattr(seq, "in_out_synced", True))}


def sequence_from_dict(data: dict) -> Sequence:
    from src.core.types import SubtitleBlock

    seq = Sequence(data.get("name") or "Sequence")
    clips = [dict(c) for c in data.get("clips", [])]
    for c in clips:
        if "markers" in c:
            c["markers"] = [dict(m) for m in c["markers"]]  # Không dùng chung với snapshot hoàn tác
    tracks = []
    for td in data.get("tracks", []):
        parsed_blocks = []
        raw_blocks = td.get("subtitle_blocks")
        if td["kind"] == "caption" and isinstance(raw_blocks, list):
            for bd in raw_blocks:
                if isinstance(bd, SubtitleBlock):
                    parsed_blocks.append(bd)
                elif isinstance(bd, dict):
                    parsed_blocks.append(SubtitleBlock.from_dict(bd))
        t = Track(
            td["kind"], td["name"], [clips[i] for i in td.get("clips", []) if 0 <= i < len(clips)],
            bool(td.get("muted")), bool(td.get("hidden")), bool(td.get("locked")),
            bool(td.get("targeted", True)), str(td.get("caption_source") or ""),
            subtitle_blocks=parsed_blocks,
            caption_language=str(td.get("caption_language") or ""),
        )
        tracks.append(t)
    main = data.get("main") or []
    if len(tracks) >= 3 and len(main) == 3:
        seq.tracks = tracks
        seq.caption_main, seq.video_main, seq.audio_main = (tracks[i] for i in main)
        active_idx = data.get("active_caption")
        if isinstance(active_idx, int) and 0 <= active_idx < len(tracks) and tracks[active_idx].kind == "caption":
            seq.active_caption_track = tracks[active_idx]
        else:
            seq.active_caption_track = seq.caption_main
    seq._counters.update({k: int(v) for k, v in (data.get("counters") or {}).items()})
    seq.markers = [dict(m) for m in data.get("markers", [])]
    seq.markers_enabled = bool(data.get("markers_enabled", True))
    seq.markers_targeted = bool(data.get("markers_targeted", True))
    seq.markers_locked = bool(data.get("markers_locked", False))
    seq.markers_synced = bool(data.get("markers_synced", True))
    seq.in_out_synced = bool(data.get("in_out_synced", True))
    seq.edited = True
    return seq


def normalize_project_status(status: str | None) -> str:
    return "done" if str(status or "").strip().lower() == "done" else "in_progress"


def save_project(path: str, pool_state: list, overrides: dict, timeline: Sequence, *, status: str | None = None) -> bool:
    resolved_status = status
    if resolved_status is None and os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                existing = json.load(f)
            if isinstance(existing, dict) and existing.get("status") is not None:
                resolved_status = existing.get("status")
        except (OSError, ValueError, TypeError):
            pass
    seq_dict = sequence_to_dict(timeline)
    data = {
        "app": "Script Extractor Studio",
        "version": PROJECT_VERSION,
        "status": normalize_project_status(resolved_status),
        "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "media_pool": pool_state,
        "output_overrides": overrides,
        "timeline": seq_dict,
    }
    tmp = path + ".tmp"
    try:
        # Ghi atomic: mất điện/lỗi giữa chừng không làm hỏng file dự án đang có
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2, default=str)
        for attempt in range(4):
            try:
                os.replace(tmp, path)
                break
            except PermissionError:
                if attempt >= 3:
                    raise
                time.sleep(0.025)
        return True
    except OSError as ex:
        logger.error(f"[Project] Không lưu được dự án '{path}': {ex}")
        try:
            os.remove(tmp)
        except OSError:
            pass
        return False


def load_project(path: str) -> dict | None:
    """{'media_pool', 'output_overrides', 'timeline'}; None nếu file hỏng/không đọc được."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data.get("timeline"), dict):
            timeline = sequence_from_dict(data["timeline"])
        else:
            # Tương thích ngược với tệp dự án cũ có danh sách sequences
            seqs = data.get("sequences") or []
            open_idx = int(data.get("open_sequence", 0))
            if 0 <= open_idx < len(seqs):
                timeline = sequence_from_dict(seqs[open_idx])
            elif seqs:
                timeline = sequence_from_dict(seqs[0])
            else:
                timeline = Sequence("Timeline")
        return {
            "media_pool": data.get("media_pool", []),
            "output_overrides": data.get("output_overrides", {}),
            "timeline": timeline,
            "status": normalize_project_status(data.get("status")),
        }
    except (OSError, ValueError, KeyError, TypeError) as ex:
        logger.error(f"[Project] Không đọc được dự án '{path}': {ex}")
        return None


def projects_root() -> str:
    """Nơi app tự tạo thư mục dự án (người dùng chỉ đặt tên, không phải tự chọn chỗ lưu)."""
    return os.path.join(os.path.expanduser("~"), "Documents", "Script Extractor Studio")


def _safe_folder_name(name: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", name).strip().rstrip(". ")
    return re.sub(r"\s+", " ", cleaned) or "Dự án mới"


def suggest_project_name(base: str = "Dự án mới") -> str:
    """Tên chưa có thư mục trùng: 'Dự án mới', 'Dự án mới 2', ..."""
    root = projects_root()
    name, n = base, 1
    while os.path.exists(os.path.join(root, name)):
        n += 1
        name = f"{base} {n}"
    return name


def create_project_folder(name: str) -> str:
    """Tạo <gốc dự án>/<tên>/ (trùng thì thêm số) và trả về đường dẫn file .sesproj bên trong."""
    safe = suggest_project_name(_safe_folder_name(name))
    folder = os.path.join(projects_root(), safe)
    os.makedirs(folder, exist_ok=True)
    return os.path.join(folder, safe + PROJECT_EXT)


def project_name(path: str) -> str:
    return os.path.splitext(os.path.basename(path))[0]


def _iter_pool_paths(nodes) -> list[str]:
    paths: list[str] = []
    stack = list(nodes or [])
    while stack:
        node = stack.pop(0)
        if not isinstance(node, dict):
            continue
        p = node.get("path")
        if isinstance(p, str) and p:
            paths.append(p)
        children = node.get("children")
        if isinstance(children, list) and children:
            stack = list(children) + stack
    return paths


def inspect_project_preview(path: str) -> dict:
    """Đọc nhanh siêu dữ liệu nội dung .sesproj (video/clip đầu, số clip, tổng thời lượng) có cache theo mtime."""
    empty = {
        "preview_media": "",
        "has_video": False,
        "clip_count": 0,
        "duration_ms": 0,
        "clip_name": "",
        "media_exists": False,
        "status": "in_progress",
    }
    try:
        abs_p = os.path.abspath(path)
        st = os.stat(abs_p)
        key = (os.path.normcase(abs_p), int(getattr(st, "st_mtime_ns", int(st.st_mtime * 1e9))))
        cached = _PREVIEW_CACHE.get(key)
        if cached is not None:
            out = dict(cached)
            out["media_exists"] = bool(out["preview_media"] and os.path.isfile(out["preview_media"]))
            return out

        with open(abs_p, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError, TypeError):
        return empty

    tl = data.get("timeline")
    if not isinstance(tl, dict):
        seqs = data.get("sequences") or []
        tl = seqs[0] if seqs and isinstance(seqs[0], dict) else {}

    clips = tl.get("clips") if isinstance(tl.get("clips"), list) else []
    pool_paths = _iter_pool_paths(data.get("media_pool"))

    preview_media = ""
    has_video = False
    clip_name = ""
    max_end = 0
    for c in clips:
        if not isinstance(c, dict):
            continue
        end_ms = int(c.get("end_ms") or c.get("media_dur_ms") or c.get("src_dur_ms") or 0)
        if end_ms > max_end:
            max_end = end_ms
        c_path = str(c.get("path") or "")
        c_has_v = bool(c.get("has_video")) or (os.path.splitext(c_path)[1].lower() in _VIDEO_EXTS)
        if c_has_v and (not has_video or not preview_media):
            preview_media = c_path
            has_video = True
            clip_name = str(c.get("name") or (os.path.basename(c_path) if c_path else ""))
        elif not preview_media and c_path:
            preview_media = c_path
            clip_name = str(c.get("name") or os.path.basename(c_path))

    if not preview_media and pool_paths:
        for pp in pool_paths:
            if os.path.splitext(pp)[1].lower() in _VIDEO_EXTS:
                preview_media = pp
                has_video = True
                clip_name = os.path.basename(pp)
                break
        if not preview_media:
            preview_media = pool_paths[0]
            has_video = os.path.splitext(preview_media)[1].lower() in _VIDEO_EXTS
            clip_name = os.path.basename(preview_media)

    res = {
        "preview_media": preview_media,
        "has_video": bool(has_video),
        "clip_count": len(clips) if clips else len(pool_paths),
        "duration_ms": max_end,
        "clip_name": clip_name,
        "media_exists": bool(preview_media and os.path.isfile(preview_media)),
        "status": normalize_project_status(data.get("status")),
    }
    if len(_PREVIEW_CACHE) > 64:
        _PREVIEW_CACHE.clear()
    _PREVIEW_CACHE[key] = dict(res)
    return res


def set_project_status(path: str, status: str) -> bool:
    """Cập nhật trạng thái ('done' | 'in_progress') vào tệp .sesproj nguyên tử và làm mới cache preview."""
    if not path or not os.path.isfile(path):
        return False
    norm_status = normalize_project_status(status)
    abs_p = os.path.abspath(path)
    tmp = abs_p + ".tmp"
    try:
        with open(abs_p, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return False
        data["status"] = norm_status
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2, default=str)
        os.replace(tmp, abs_p)
        norm_key = os.path.normcase(abs_p)
        for k in [k for k in _PREVIEW_CACHE if k[0] == norm_key]:
            _PREVIEW_CACHE.pop(k, None)
        return True
    except (OSError, ValueError, TypeError) as ex:
        logger.error(f"[Project] Không cập nhật được trạng thái dự án '{path}': {ex}")
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        return False


# ---------------- Dự án gần đây (lưu trong system_settings.json) ----------------
def recent_projects() -> list[dict]:
    """Dự án gần đây còn tồn tại: [{'path', 'name', 'modified', ...}], mới mở nhất trước."""
    from src.core.system_settings import SystemSettingsManager
    manager = SystemSettingsManager()
    # Đọc lại file: CLI do AI chạy có thể vừa thêm dự án trong lúc GUI đang mở.
    reload = getattr(manager, "reload", None)
    if callable(reload):
        try:
            reload()
        except Exception:
            pass
    result = []
    for p in SystemSettingsManager().settings.recent_projects:
        if os.path.isfile(p):
            entry = {
                "path": p,
                "name": project_name(p),
                "modified": time.strftime("%d/%m/%Y %H:%M", time.localtime(os.path.getmtime(p))),
            }
            entry.update(inspect_project_preview(p))
            # Nhật ký AI (nếu có): số thao tác + vài lệnh gần nhất để trang chủ hiện badge
            try:
                from src.services import ai_activity
                entry.update(ai_activity.summary(p))
            except Exception:
                pass
            result.append(entry)
    return result


def remember_recent(path: str):
    from src.core.system_settings import SystemSettingsManager
    manager = SystemSettingsManager()
    key = os.path.normcase(os.path.abspath(path))
    items = [p for p in manager.settings.recent_projects if os.path.normcase(os.path.abspath(p)) != key]
    manager.settings.recent_projects = [os.path.abspath(path)] + items[:MAX_RECENT - 1]
    manager.save()


def forget_recent(path: str):
    from src.core.system_settings import SystemSettingsManager
    manager = SystemSettingsManager()
    key = os.path.normcase(os.path.abspath(path))
    manager.settings.recent_projects = [p for p in manager.settings.recent_projects
                                        if os.path.normcase(os.path.abspath(p)) != key]
    manager.save()


def _replace_recent(old_path: str, new_path: str):
    from src.core.system_settings import SystemSettingsManager
    manager = SystemSettingsManager()
    old_key = os.path.normcase(os.path.abspath(old_path))
    new_abs = os.path.abspath(new_path)
    new_key = os.path.normcase(new_abs)
    updated = []
    replaced = False
    for p in manager.settings.recent_projects:
        k = os.path.normcase(os.path.abspath(p))
        if k == old_key:
            if not replaced:
                updated.append(new_abs)
                replaced = True
        elif k != new_key:
            updated.append(p)
    if not replaced:
        updated.insert(0, new_abs)
    manager.settings.recent_projects = updated[:MAX_RECENT]
    manager.save()


def is_managed_project_folder(path: str) -> bool:
    """True nếu file .sesproj nằm trực tiếp trong một thư mục dự án con của projects_root()."""
    if not path:
        return False
    abs_file = os.path.abspath(path)
    parent = os.path.dirname(abs_file)
    grandparent = os.path.dirname(parent)
    root = os.path.abspath(projects_root())
    return (
        os.path.normcase(grandparent) == os.path.normcase(root)
        and os.path.normcase(parent) != os.path.normcase(root)
    )


def rename_project(old_path: str, new_name: str) -> str:
    """
    Đổi tên dự án (.sesproj) và đồng bộ thư mục cha nếu nằm trong projects_root() và trùng tên cũ.
    Trả về đường dẫn tệp .sesproj mới; ném FileExistsError nếu tên mới trùng dự án khác.
    """
    abs_old = os.path.abspath(old_path)
    if not os.path.isfile(abs_old):
        raise FileNotFoundError(f"Không tìm thấy tệp dự án: {abs_old}")

    safe = _safe_folder_name(new_name)
    cur_stem = project_name(abs_old)
    if safe == cur_stem:
        return abs_old

    parent = os.path.dirname(abs_old)
    ext = os.path.splitext(abs_old)[1] or PROJECT_EXT
    rename_parent = is_managed_project_folder(abs_old) and os.path.basename(parent) == cur_stem

    if rename_parent:
        grandparent = os.path.dirname(parent)
        target_folder = os.path.join(grandparent, safe)
        same_ci = os.path.normcase(target_folder) == os.path.normcase(parent)
        if not same_ci and os.path.exists(target_folder):
            raise FileExistsError(f"Đã tồn tại dự án '{safe}'.")

        tmp_file = os.path.join(parent, safe + ext)
        same_file_ci = os.path.normcase(tmp_file) == os.path.normcase(abs_old)
        if not same_file_ci and os.path.exists(tmp_file):
            raise FileExistsError(f"Đã tồn tại tệp dự án '{safe}'.")

        if same_file_ci:
            pivot = os.path.join(parent, f"__rename_tmp_{int(time.time() * 1000)}{ext}")
            os.replace(abs_old, pivot)
            os.replace(pivot, tmp_file)
        else:
            os.replace(abs_old, tmp_file)

        try:
            if same_ci:
                pivot_dir = os.path.join(grandparent, f"__rename_dir_{int(time.time() * 1000)}")
                os.replace(parent, pivot_dir)
                os.replace(pivot_dir, target_folder)
            else:
                os.replace(parent, target_folder)
        except OSError:
            try:
                os.replace(tmp_file, abs_old)
            except OSError:
                pass
            raise
        new_path = os.path.join(target_folder, safe + ext)
    else:
        target_file = os.path.join(parent, safe + ext)
        same_ci = os.path.normcase(target_file) == os.path.normcase(abs_old)
        if not same_ci and os.path.exists(target_file):
            raise FileExistsError(f"Đã tồn tại dự án '{safe}'.")
        if same_ci:
            pivot = os.path.join(parent, f"__rename_tmp_{int(time.time() * 1000)}{ext}")
            os.replace(abs_old, pivot)
            os.replace(pivot, target_file)
        else:
            os.replace(abs_old, target_file)
        new_path = target_file

    try:
        if os.path.isfile(abs_old + ".tmp"):
            os.remove(abs_old + ".tmp")
    except OSError:
        pass

    _replace_recent(abs_old, new_path)
    return new_path


def delete_project(path: str) -> bool:
    """
    Xóa dự án khỏi ổ đĩa và danh sách gần đây.
    Chỉ xóa thư mục cha nếu dự án nằm trong thư mục quản lý của Script Extractor Studio;
    tệp .sesproj độc lập ở thư mục ngoài chỉ xóa đúng tệp đó.
    """
    abs_path = os.path.abspath(path)
    forget_recent(abs_path)

    for cand in (abs_path + ".tmp",):
        try:
            if os.path.isfile(cand):
                os.remove(cand)
        except OSError:
            pass

    if is_managed_project_folder(abs_path):
        folder = os.path.dirname(abs_path)
        if os.path.isdir(folder):
            shutil.rmtree(folder)
    elif os.path.isfile(abs_path):
        os.remove(abs_path)

    return True
