# -*- coding: utf-8 -*-
"""Headless .sesproj project & Media Pool operations."""
from __future__ import annotations

import os
import shutil
from typing import Any

from cli_anything.script_extractor.core.session import Session
from cli_anything.script_extractor.utils.backend import ensure_project_env, probe_media

ensure_project_env()
from src.core.sequence import Sequence, media_key
from src.services import project_service

CAPTION_EXTS = {".srt", ".vtt"}


def _remember_for_gui(project_path: str | None) -> None:
    """Đăng ký dự án vào danh sách gần đây của GUI để mở tiếp trên giao diện.

    CLI chạy ngầm (LLM điều khiển) không có GUI, nên nếu không ghi `settings.recent_projects`
    thì dự án vừa tạo/lưu sẽ "mất dấu" trong bảng dự án ở trang chủ.
    Lỗi ghi cấu hình không được phép làm hỏng lệnh CLI.
    """
    if not project_path:
        return
    try:
        project_service.remember_recent(os.path.abspath(project_path))
    except Exception:
        pass


def new_project(session: Session, name: str = "Sequence 1", output_path: str | None = None) -> dict[str, Any]:
    session.push_undo()
    session.pool_state = []
    session.overrides = {}
    session.sequence = Sequence(name or "Sequence 1")
    session.project_path = os.path.abspath(output_path) if output_path else None
    session.dirty = False
    if session.project_path:
        # Tạo thư mục đích trước khi ghi: AI hay tạo dự án trong thư mục mới (tên có dấu/khoảng trắng)
        os.makedirs(os.path.dirname(session.project_path) or ".", exist_ok=True)
        ok = project_service.save_project(session.project_path, session.pool_state, session.overrides, session.sequence)
        if not ok:
            raise RuntimeError(f"Failed to save new project to {session.project_path}")
        _remember_for_gui(session.project_path)
    return project_info(session)


def open_project(session: Session, path: str) -> dict[str, Any]:
    abs_path = os.path.abspath(path)
    if not os.path.isfile(abs_path):
        raise FileNotFoundError(f"Project file not found: {path}")
    data = project_service.load_project(abs_path)
    if data is None:
        raise ValueError(f"Invalid or corrupted .sesproj file: {path}")
    session.project_path = abs_path
    session.pool_state = list(data.get("media_pool", []))
    session.overrides = dict(data.get("output_overrides", {}))
    session.sequence = data["timeline"]
    session.dirty = False
    session._undo_stack.clear()
    session._redo_stack.clear()
    _remember_for_gui(abs_path)
    return project_info(session)


def save_project(session: Session, output_path: str | None = None) -> dict[str, Any]:
    target = os.path.abspath(output_path) if output_path else session.project_path
    if not target:
        raise ValueError("No project path specified. Pass --output/-o to save.")
    os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
    ok = project_service.save_project(target, session.pool_state, session.overrides, session.sequence)
    if not ok:
        raise RuntimeError(f"Failed to write project file: {target}")
    session.project_path = target
    session.dirty = False
    _remember_for_gui(target)
    return {"saved": True, "path": target, **project_info(session)}


def attach_captions(session: Session, subtitle_path: str, track_name: str | None = None) -> dict[str, Any]:
    """Gắn file phụ đề (.srt/.vtt) vào track phụ đề của dự án.

    `.sesproj` KHÔNG lưu block phụ đề; GUI đọc lại theo `caption_source` của track.
    Vì vậy CLI phải set đường dẫn này (và lưu dự án) thì caption mới hiện trên timeline.
    """
    abs_p = os.path.abspath(subtitle_path)
    if not os.path.isfile(abs_p):
        raise FileNotFoundError(f"Subtitle file not found: {subtitle_path}")
    if not abs_p.lower().endswith((".srt", ".vtt")):
        raise ValueError("Chỉ hỗ trợ phụ đề .srt/.vtt")
    seq = session.sequence
    caps = [t for t in seq.tracks if t.kind == "caption"]
    if not caps:
        raise ValueError("Dự án không có track phụ đề.")
    if track_name:
        wanted = track_name.strip().lower()
        track = next((t for t in caps if str(t.name).strip().lower() == wanted), None)
        if track is None:
            raise ValueError(
                f"Không thấy track phụ đề '{track_name}'. Có: {', '.join(str(t.name) for t in caps)}"
            )
    else:
        track = getattr(seq, "active_caption_track", None) or seq.caption_main

    from cli_anything.script_extractor.core import subtitle as sub_core

    info = sub_core.load_subtitles(session, abs_p)
    track.caption_source = abs_p
    track.subtitle_blocks = list(session.subtitle_blocks)
    seq.set_active_caption_track(track)
    session.dirty = True
    try:
        from src.services import ai_activity

        ai_activity.record(session.project_path, "attach captions", {
            "track": track.name,
            "blocks": len(track.subtitle_blocks),
            "file": os.path.basename(abs_p),
        })
    except Exception:
        pass
    return {
        "attached": True,
        "subtitle_path": abs_p,
        "track": track.name,
        "blocks": int(info.get("count", 0)),
        "project_path": session.project_path,
    }


def create_project_from_transcription(session: Session, media_path: str, subtitle_path: str,
                                      name: str | None = None) -> dict[str, Any]:
    """Tạo dự án thật từ 1 lần transcribe: media lên V1/A1, phụ đề vào C1, lưu + recent list.

    Dùng khi AI chạy CLI không truyền `--project`: kết quả không còn "mồ côi" — mở app là thấy dự án.
    """
    media_abs = os.path.abspath(media_path)
    stem = os.path.splitext(os.path.basename(media_abs))[0] or "Dự án mới"
    proj_name = (name or stem).strip() or stem
    target = project_service.create_project_folder(proj_name)
    # SRT nằm luôn trong thư mục dự án: đường dẫn không trỏ vào temp (tránh bị dọn mất).
    ext = os.path.splitext(subtitle_path)[1].lower() or ".srt"
    local_sub = os.path.join(os.path.dirname(target), os.path.splitext(os.path.basename(target))[0] + ext)
    src_sub = os.path.abspath(subtitle_path)
    if os.path.isfile(src_sub) and os.path.normcase(src_sub) != os.path.normcase(os.path.abspath(local_sub)):
        try:
            shutil.copy2(src_sub, local_sub)
            subtitle_path = local_sub
        except OSError:
            subtitle_path = src_sub

    session.push_undo()
    session.pool_state = []
    session.overrides = {}
    session.subtitle_path = None
    session.subtitle_blocks = []
    session.sequence = Sequence(proj_name)
    session.project_path = target
    session.dirty = True

    if os.path.isfile(media_abs):
        pool_add(session, [media_abs])
        try:
            from cli_anything.script_extractor.core import timeline as tl_core

            tl_core.clip_add(session, media_abs, at_ms=0)
        except Exception:
            # Media lạ/không probe được vẫn giữ dự án + phụ đề; clip có thể thêm sau bằng timeline clip-add
            pass

    attach_captions(session, subtitle_path)
    save_project(session, target)
    return {
        "project_path": target,
        "name": proj_name,
        "media": media_abs if os.path.isfile(media_abs) else "",
        "caption_source": os.path.abspath(subtitle_path),
    }


def project_context(session: Session, *, include_captions: bool = True,
                    caption_limit: int = 300) -> dict[str, Any]:
    """Toàn bộ ngữ cảnh dự án cho AI: media, timeline, phụ đề (chữ), marker + ghi chú, nhật ký AI.

    Đây là "trạm chung chuyển": người sửa (marker note, câu phụ đề, timeline) máy đọc được;
    máy sửa (nhật ký thao tác AI) người xem được trên trang chủ.
    """
    from cli_anything.script_extractor.core import subtitle as sub_core

    seq = session.sequence
    tracks: list[dict[str, Any]] = []
    for t in seq.tracks:
        item: dict[str, Any] = {
            "name": t.name,
            "kind": t.kind,
            "clips": [
                {
                    "path": c.get("path", ""),
                    "name": c.get("name", ""),
                    "start_ms": int(c.get("start_ms", 0)),
                    "end_ms": int(c.get("end_ms", 0)),
                    "in_ms": int(c.get("in_ms", 0)),
                    "speed": float(c.get("speed", 1.0) or 1.0),
                }
                for c in t.clips
            ],
        }
        if t.kind == "caption":
            src = str(getattr(t, "caption_source", "") or "")
            blocks = list(getattr(t, "subtitle_blocks", []) or [])
            if not blocks and src and os.path.isfile(src):
                try:
                    blocks = sub_core._parse_file_to_blocks(src)
                except Exception:
                    blocks = []
            active = [b for b in blocks if not getattr(b, "is_metadata", False)]
            item["caption_source"] = src
            item["caption_count"] = len(active)
            if include_captions:
                item["captions"] = [
                    {"start": round(b.start_ms / 1000.0, 3), "end": round(b.end_ms / 1000.0, 3), "text": b.text}
                    for b in active[:max(0, int(caption_limit))]
                ]
        tracks.append(item)

    markers: list[dict[str, Any]] = []
    for m in seq.markers:
        markers.append({
            "scope": "sequence",
            "start_ms": int(m.get("start", 0)),
            "end_ms": int(m.get("end", 0)),
            "name": m.get("name", ""),
            "note": m.get("note", ""),
            "color": m.get("color", ""),
            "locked": bool(m.get("locked", False)),
        })
    for clip in seq.all_clips():
        for m in clip.get("markers", []) or []:
            markers.append({
                "scope": f"clip:{clip.get('name', '')}",
                "start_ms": int(m.get("start", 0)),
                "end_ms": int(m.get("end", 0)),
                "name": m.get("name", ""),
                "note": m.get("note", ""),
                "color": m.get("color", ""),
                "locked": bool(m.get("locked", False)),
            })
    markers.sort(key=lambda x: x["start_ms"])

    try:
        media_paths = project_service._iter_pool_paths(session.pool_state)
        media_pool = [{"path": p, "name": os.path.basename(p)} for p in media_paths]
    except Exception:
        media_pool = []

    try:
        from src.services import ai_activity

        activity = ai_activity.summary(session.project_path)
    except Exception:
        activity = {}

    return {
        "project_path": session.project_path,
        "name": seq.name,
        "duration_ms": seq.end_ms() if hasattr(seq, "end_ms") else 0,
        "media_pool": media_pool,
        "tracks": tracks,
        "markers": markers,
        "ai_activity": activity,
    }


def project_info(session: Session) -> dict[str, Any]:
    seq = session.sequence
    return {
        "project_path": session.project_path,
        "name": seq.name,
        "dirty": session.dirty,
        "pool_items": len(session.pool_state),
        "tracks": [
            {
                "name": t.name,
                "kind": t.kind,
                "clips": len(t.clips),
                "muted": t.muted,
                "hidden": t.hidden,
                "locked": t.locked,
                "targeted": getattr(t, "targeted", True),
                "caption_source": getattr(t, "caption_source", ""),
            }
            for t in seq.tracks
        ],
        "active_caption_track": seq.active_caption_track.name,
        "duration_ms": seq.end_ms(),
        "markers_count": len(seq.markers),
    }


def pool_list(session: Session) -> dict[str, Any]:
    return {"count": len(session.pool_state), "items": list(session.pool_state)}


def pool_add(session: Session, paths: list[str]) -> dict[str, Any]:
    if not paths:
        raise ValueError("No file paths provided.")
    existing = {media_key(n.get("path", "")) for n in session.pool_state if n.get("path")}
    added: list[dict[str, Any]] = []
    session.push_undo()

    for raw in paths:
        abs_p = os.path.abspath(raw)
        if not os.path.isfile(abs_p):
            raise FileNotFoundError(f"Asset file not found: {raw}")
        k = media_key(abs_p)
        if k in existing:
            continue
        existing.add(k)
        ext = os.path.splitext(abs_p)[1].lower()
        if ext in CAPTION_EXTS:
            node = {"type": "caption", "path": abs_p, "name": os.path.basename(abs_p)}
        else:
            info = probe_media(abs_p)
            dur_ms = info["duration_ms"]
            mm, ss = divmod(dur_ms // 1000, 60)
            node = {
                "type": "file",
                "path": abs_p,
                "name": os.path.basename(abs_p),
                "meta": {
                    "duration_ms": dur_ms,
                    "duration_str": f"{mm:02d}:{ss:02d}",
                    "media_type": "VIDEO" if info["has_video"] else "AUDIO",
                    "format": ext.lstrip(".").upper() or "MEDIA",
                    "size_bytes": info["size_bytes"],
                    "is_online": True,
                },
                "color_tag": None,
            }
        session.pool_state.append(node)
        added.append(node)

    return {"added_count": len(added), "added": added, "total_pool": len(session.pool_state)}


def pool_remove(session: Session, path_or_name: str) -> dict[str, Any]:
    target_key = media_key(os.path.abspath(path_or_name))
    base_low = os.path.basename(path_or_name).lower()
    kept = []
    removed = []
    for node in session.pool_state:
        p = node.get("path", "")
        if media_key(p) == target_key or os.path.basename(p).lower() == base_low or node.get("name", "").lower() == base_low:
            removed.append(node)
        else:
            kept.append(node)
    if not removed:
        raise KeyError(f"Asset not found in Media Pool: {path_or_name}")
    session.push_undo()
    session.pool_state = kept
    return {"removed_count": len(removed), "removed": removed, "total_pool": len(session.pool_state)}
