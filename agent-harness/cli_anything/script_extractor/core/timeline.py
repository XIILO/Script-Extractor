# -*- coding: utf-8 -*-
"""Headless multi-track timeline, clip, and marker operations."""
from __future__ import annotations

import os
from typing import Any

from cli_anything.script_extractor.core.session import Session
from cli_anything.script_extractor.utils.backend import ensure_project_env, probe_media

ensure_project_env()
from src.core.sequence import Track, clip_speed, media_key


def _find_track(session: Session, track_name: str) -> Track:
    low = track_name.strip().lower()
    for t in session.sequence.tracks:
        if t.name.lower() == low:
            return t
    raise KeyError(f"Track not found: {track_name}")


def _find_clip(session: Session, clip_ref: str) -> dict:
    clips = session.sequence.all_clips()
    if clip_ref.isdigit():
        idx = int(clip_ref)
        if 0 <= idx < len(clips):
            return clips[idx]
    ref_key = media_key(os.path.abspath(clip_ref))
    low = clip_ref.lower()
    for c in clips:
        if media_key(c.get("path", "")) == ref_key or c.get("name", "").lower() == low:
            return c
    raise KeyError(f"Clip not found on timeline: {clip_ref}")


def track_list(session: Session) -> dict[str, Any]:
    seq = session.sequence
    return {
        "active_caption_track": seq.active_caption_track.name,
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
    }


def track_add(session: Session, kind: str) -> dict[str, Any]:
    if kind not in ("caption", "video", "audio"):
        raise ValueError(f"Invalid track kind '{kind}'. Expected: caption | video | audio")
    session.push_undo()
    t = session.sequence.add_track(kind)
    return {"name": t.name, "kind": t.kind}


def track_remove(session: Session, track_name: str) -> dict[str, Any]:
    t = _find_track(session, track_name)
    if not session.sequence.can_remove(t):
        raise ValueError(f"Cannot remove track '{t.name}' (main track or non-empty).")
    session.push_undo()
    session.sequence.remove_track(t)
    return {"removed": t.name, "active_caption_track": session.sequence.active_caption_track.name}


def track_set_state(
    session: Session,
    track_name: str,
    *,
    muted: bool | None = None,
    hidden: bool | None = None,
    locked: bool | None = None,
    targeted: bool | None = None,
) -> dict[str, Any]:
    t = _find_track(session, track_name)
    session.push_undo()
    if muted is not None:
        t.muted = bool(muted)
    if hidden is not None:
        t.hidden = bool(hidden)
    if locked is not None:
        t.locked = bool(locked)
    if targeted is not None:
        t.targeted = bool(targeted)
    return {
        "name": t.name,
        "kind": t.kind,
        "muted": t.muted,
        "hidden": t.hidden,
        "locked": t.locked,
        "targeted": t.targeted,
    }


def track_focus_caption(session: Session, track_name: str) -> dict[str, Any]:
    t = _find_track(session, track_name)
    if t.kind != "caption":
        raise ValueError(f"Track '{t.name}' is kind '{t.kind}', not 'caption'.")
    session.push_undo()
    session.sequence.set_active_caption_track(t)
    return {"active_caption_track": t.name, "caption_source": getattr(t, "caption_source", "")}


def clip_list(session: Session) -> dict[str, Any]:
    seq = session.sequence
    items = []
    for idx, c in enumerate(seq.all_clips()):
        at = seq.track_of(c, "audio")
        vt = seq.track_of(c, "video")
        items.append({
            "index": idx,
            "name": c.get("name", ""),
            "path": c.get("path", ""),
            "start_ms": int(c["start_ms"]),
            "end_ms": int(c["end_ms"]),
            "duration_ms": int(c["end_ms"] - c["start_ms"]),
            "in_ms": int(c.get("in_ms", 0) or 0),
            "speed": clip_speed(c),
            "has_video": bool(c.get("has_video", False)),
            "disabled": bool(c.get("disabled", False)),
            "locked": bool(c.get("locked", False)),
            "audio_track": at.name if at else None,
            "video_track": vt.name if vt else None,
        })
    return {"count": len(items), "clips": items}


def clip_add(
    session: Session,
    media_path: str,
    *,
    at_ms: int | None = None,
    track_name: str | None = None,
) -> dict[str, Any]:
    seq = session.sequence
    info = probe_media(media_path)
    resolved = info["path"]
    if seq.contains_media(resolved):
        raise ValueError(f"Media is already placed on timeline: {os.path.basename(resolved)}")

    dur_ms = max(100, int(info["duration_ms"]))
    clip = {
        "path": resolved,
        "name": info["name"],
        "start_ms": 0,
        "end_ms": dur_ms,
        "in_ms": 0,
        "media_dur_ms": dur_ms,
        "src_dur_ms": dur_ms,
        "has_video": bool(info["has_video"]),
        "speed": 1.0,
        "captions_linked": True,
        "locked": False,
        "disabled": False,
        "color": "#007aff",
    }
    target_track = _find_track(session, track_name) if track_name else None
    a_track = seq.paired_track(target_track, "audio")
    v_track = seq.paired_track(target_track, "video") if clip["has_video"] else None
    pos = seq.end_ms() if at_ms is None else max(0, int(at_ms))

    session.push_undo()
    if not seq.place_new_clip(clip, pos, v_track, a_track):
        session.undo()
        raise ValueError(f"Not enough free space at {pos}ms on {a_track.name}.")
    seq.edited = True
    return {
        "added": clip["name"],
        "path": clip["path"],
        "start_ms": clip["start_ms"],
        "end_ms": clip["end_ms"],
        "audio_track": a_track.name,
        "video_track": v_track.name if v_track else None,
    }


def clip_move(session: Session, clip_ref: str, start_ms: int, track_name: str | None = None) -> dict[str, Any]:
    clip = _find_clip(session, clip_ref)
    if clip.get("locked"):
        raise ValueError(f"Clip '{clip.get('name')}' is locked.")
    target = _find_track(session, track_name) if track_name else None
    kind = target.kind if target else None
    session.push_undo()
    delta = session.sequence.move_clip(clip, int(start_ms), kind=kind, target=target)
    session.sequence.edited = True
    return {"name": clip["name"], "delta_ms": delta, "start_ms": clip["start_ms"], "end_ms": clip["end_ms"]}


def clip_trim(session: Session, clip_ref: str, edge: str, target_ms: int) -> dict[str, Any]:
    if edge not in ("in", "out"):
        raise ValueError("edge must be 'in' or 'out'")
    clip = _find_clip(session, clip_ref)
    if clip.get("locked"):
        raise ValueError(f"Clip '{clip.get('name')}' is locked.")
    session.push_undo()
    ok = session.sequence.trim_clip_edge(clip, edge, int(target_ms))
    if not ok:
        session.undo()
        raise ValueError(f"Cannot trim '{clip.get('name')}' {edge} edge to {target_ms}ms.")
    return {"name": clip["name"], "start_ms": clip["start_ms"], "end_ms": clip["end_ms"], "in_ms": clip.get("in_ms", 0)}


def clip_set_speed(session: Session, clip_ref: str, speed: float) -> dict[str, Any]:
    if speed <= 0.1 or speed > 10.0:
        raise ValueError("speed must be between 0.1 and 10.0")
    clip = _find_clip(session, clip_ref)
    if clip.get("locked"):
        raise ValueError(f"Clip '{clip.get('name')}' is locked.")
    session.push_undo()
    ok = session.sequence.set_clip_speed(clip, float(speed))
    if not ok:
        session.undo()
        raise ValueError(f"Cannot set speed={speed}x (would overlap adjacent clip).")
    return {"name": clip["name"], "speed": clip["speed"], "start_ms": clip["start_ms"], "end_ms": clip["end_ms"]}


def clip_set_disabled(session: Session, clip_ref: str, disabled: bool) -> dict[str, Any]:
    clip = _find_clip(session, clip_ref)
    session.push_undo()
    clip["disabled"] = bool(disabled)
    return {"name": clip["name"], "disabled": clip["disabled"]}


def clip_remove(session: Session, clip_ref: str) -> dict[str, Any]:
    clip = _find_clip(session, clip_ref)
    if clip.get("locked"):
        raise ValueError(f"Clip '{clip.get('name')}' is locked.")
    session.push_undo()
    for t in session.sequence.tracks:
        t.clips = [c for c in t.clips if c is not clip]
    session.sequence.edited = True
    return {"removed": clip.get("name", ""), "remaining_clips": len(session.sequence.all_clips())}


def marker_list(session: Session) -> dict[str, Any]:
    seq = session.sequence
    return {
        "markers_enabled": getattr(seq, "markers_enabled", True),
        "markers_locked": getattr(seq, "markers_locked", False),
        "markers_targeted": getattr(seq, "markers_targeted", True),
        "count": len(seq.markers),
        "markers": [dict(m, index=i) for i, m in enumerate(seq.markers)],
    }


def marker_add(
    session: Session,
    start_ms: int,
    *,
    end_ms: int | None = None,
    name: str = "Marker",
    color: str = "#4CAF50",
    note: str = "",
) -> dict[str, Any]:
    s = max(0, int(start_ms))
    e = max(s, int(end_ms)) if end_ms is not None else s
    session.push_undo()
    m = {"start": s, "end": e, "name": name, "color": color, "note": note}
    session.sequence.markers.append(m)
    session.sequence.markers.sort(key=lambda x: int(x["start"]))
    return {"added": m, "count": len(session.sequence.markers)}


def _marker_at(session: Session, index: int) -> dict:
    markers = session.sequence.markers
    if index < 0 or index >= len(markers):
        raise IndexError(f"Marker index out of range: {index} (có {len(markers)} marker)")
    return markers[index]


def _guard_marker_unlocked(session: Session, m: dict) -> None:
    # Giống VisualTimeline._is_marker_locked: khoá riêng marker hoặc khoá cả dải Marker đều chặn sửa/xoá
    if m.get("locked"):
        raise ValueError(f"Marker '{m.get('name', '')}' đang bị khoá — dùng 'marker edit IDX --unlock' trước.")
    if getattr(session.sequence, "markers_locked", False):
        raise ValueError("Dải Marker đang bị khoá.")


def marker_remove(session: Session, index: int) -> dict[str, Any]:
    m = _marker_at(session, index)
    _guard_marker_unlocked(session, m)
    session.push_undo()
    removed = session.sequence.markers.pop(index)
    return {"removed": removed, "count": len(session.sequence.markers)}


def marker_edit(session: Session, index: int, *, name: str | None = None, color: str | None = None,
                note: str | None = None, start_ms: int | None = None, end_ms: int | None = None,
                locked: bool | None = None) -> dict[str, Any]:
    """Sửa marker như hộp thoại Sửa marker / Khoá marker của GUI. Marker khoá chỉ cho mở khoá."""
    m = _marker_at(session, index)
    content_change = any(v is not None for v in (name, color, note, start_ms, end_ms))
    # --unlock trong cùng lệnh thì cho sửa luôn; còn lại marker khoá chặn mọi thay đổi nội dung
    if content_change and locked is not False:
        _guard_marker_unlocked(session, m)
    session.push_undo()
    m = session.sequence.markers[index]
    if name is not None:
        m["name"] = name
    if color is not None:
        m["color"] = color
    if note is not None:
        m["note"] = note
    if start_ms is not None or end_ms is not None:
        s = max(0, int(start_ms if start_ms is not None else m["start"]))
        e = int(end_ms if end_ms is not None else m.get("end", s))
        m["start"], m["end"] = s, max(s, e)
    if locked is not None:
        if locked:
            m["locked"] = True
        else:
            m.pop("locked", None)
    session.sequence.markers.sort(key=lambda x: int(x["start"]))
    return {"marker": dict(m, index=session.sequence.markers.index(m)), "count": len(session.sequence.markers)}


def marker_range(session: Session, index: int) -> tuple[int, int]:
    """Khoảng [start, end) của marker vùng (giờ timeline) cho --marker; marker điểm không có khoảng."""
    m = _marker_at(session, index)
    s, e = int(m["start"]), int(m.get("end", m["start"]))
    if e <= s:
        raise ValueError(f"Marker #{index} '{m.get('name', '')}' là marker điểm ({s}ms), không có khoảng để dùng.")
    return s, e


def timeline_media_jobs(session: Session, mode: str, in_ms: int | None, out_ms: int | None) -> dict[str, Any]:
    """Danh sách đoạn media cần xuất cho 1 vùng timeline: cùng logic với GUI (src.services.timeline_mapping)."""
    from src.audio import media_io
    from src.services.timeline_mapping import media_export_jobs

    if in_ms is not None and out_ms is not None and out_ms <= in_ms:
        raise ValueError("Khoảng In/Out không hợp lệ (Out phải lớn hơn In).")
    jobs, skipped, speed_change = media_export_jobs(session.sequence.all_clips(), mode, in_ms, out_ms,
                                                    media_io.resolve_media_path, media_io.probe_media_streams)
    return {
        "jobs": [{"path": j["path"], "name": j["name"], "start_ms": j["s"], "end_ms": j["e"],
                  "timeline_start_ms": j["g1"], "timeline_end_ms": j["g2"], "speed": j["speed"]} for j in jobs],
        "skipped_disabled": skipped,
        "has_speed_change": speed_change,
    }
