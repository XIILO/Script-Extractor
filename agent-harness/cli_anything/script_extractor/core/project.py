# -*- coding: utf-8 -*-
"""Headless .sesproj project & Media Pool operations."""
from __future__ import annotations

import os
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
    return {
        "attached": True,
        "subtitle_path": abs_p,
        "track": track.name,
        "blocks": int(info.get("count", 0)),
        "project_path": session.project_path,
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
