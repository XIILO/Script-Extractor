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


def marker_remove_batch(
    session: Session,
    indices: list[int] | None = None,
    *,
    start_ms: int | None = None,
    end_ms: int | None = None,
) -> dict[str, Any]:
    """Xoá nhiều marker cùng lúc (theo danh sách chỉ số hoặc vùng In/Out), tự bỏ qua marker đang khoá."""
    if getattr(session.sequence, "markers_locked", False):
        raise ValueError("Dải Marker đang bị khoá.")
    markers = session.sequence.markers
    if indices:
        target_idxs = sorted({int(i) for i in indices})
        for i in target_idxs:
            _marker_at(session, i)
    elif start_ms is not None or end_ms is not None:
        s = 0 if start_ms is None else int(start_ms)
        e = (1 << 62) if end_ms is None else int(end_ms)
        if e <= s:
            raise ValueError(f"Khoảng không hợp lệ: Out ({e}ms) phải lớn hơn In ({s}ms).")
        target_idxs = [
            i for i, m in enumerate(markers)
            if int(m.get("end", m["start"])) >= s and int(m["start"]) <= e
        ]
    else:
        raise ValueError("Cần chỉ định danh sách chỉ số marker hoặc khoảng --in/--out.")

    unlocked_idxs = [i for i in target_idxs if not markers[i].get("locked")]
    skipped_locked = len(target_idxs) - len(unlocked_idxs)
    if not unlocked_idxs:
        if skipped_locked:
            raise ValueError("Tất cả marker trong phạm vi đều đang bị khoá.")
        return {"removed": [], "removed_count": 0, "skipped_locked": 0, "count": len(markers)}

    session.push_undo()
    del_set = set(unlocked_idxs)
    removed = [markers[i] for i in unlocked_idxs]
    session.sequence.markers[:] = [m for i, m in enumerate(markers) if i not in del_set]
    return {
        "removed": removed,
        "removed_count": len(removed),
        "skipped_locked": skipped_locked,
        "count": len(session.sequence.markers),
    }


def marker_merge(
    session: Session,
    idx1: int,
    idx2: int,
    *,
    name: str | None = None,
    color: str | None = None,
    note: str | None = None,
) -> dict[str, Any]:
    """Gộp 2 marker thành 1 marker vùng bao từ mốc nhỏ nhất đến lớn nhất (giống GUI)."""
    if idx1 == idx2:
        raise ValueError("Cần 2 chỉ số marker khác nhau để gộp thành marker vùng.")
    m1 = _marker_at(session, idx1)
    m2 = _marker_at(session, idx2)
    _guard_marker_unlocked(session, m1)
    _guard_marker_unlocked(session, m2)
    s = min(int(m1["start"]), int(m2["start"]))
    e = max(int(m1.get("end", m1["start"])), int(m2.get("end", m2["start"])))
    if e <= s:
        raise ValueError("Hai marker có cùng mốc thời gian — không thể tạo marker vùng có độ dài > 0.")
    session.push_undo()
    merged = {
        "start": s,
        "end": e,
        "name": name if name is not None else (m1.get("name") or m2.get("name") or "Marker vùng"),
        "color": color if color is not None else (m1.get("color") or m2.get("color") or "#4CAF50"),
        "note": note if note is not None else "\n".join(
            p for p in ((m1.get("note") or "").strip(), (m2.get("note") or "").strip()) if p
        ),
    }
    session.sequence.markers[:] = [
        m for i, m in enumerate(session.sequence.markers) if i not in (idx1, idx2)
    ]
    session.sequence.markers.append(merged)
    session.sequence.markers.sort(key=lambda x: int(x["start"]))
    return {"marker": dict(merged, index=session.sequence.markers.index(merged)), "count": len(session.sequence.markers)}


def marker_move(
    session: Session,
    delta_ms: int,
    *,
    indices: list[int] | None = None,
    start_ms: int | None = None,
    end_ms: int | None = None,
) -> dict[str, Any]:
    """Dời một hoặc nhiều marker cùng lúc theo delta_ms (âm = sớm hơn, dương = muộn hơn), bỏ qua marker khoá."""
    if getattr(session.sequence, "markers_locked", False):
        raise ValueError("Dải Marker đang bị khoá.")
    markers = session.sequence.markers
    if indices:
        target_idxs = sorted({int(i) for i in indices})
        for i in target_idxs:
            _marker_at(session, i)
    elif start_ms is not None or end_ms is not None:
        s = 0 if start_ms is None else int(start_ms)
        e = (1 << 62) if end_ms is None else int(end_ms)
        if e <= s:
            raise ValueError(f"Khoảng không hợp lệ: Out ({e}ms) phải lớn hơn In ({s}ms).")
        target_idxs = [
            i for i, m in enumerate(markers)
            if int(m.get("end", m["start"])) >= s and int(m["start"]) <= e
        ]
    else:
        target_idxs = list(range(len(markers)))

    unlocked_idxs = [i for i in target_idxs if not markers[i].get("locked")]
    skipped_locked = len(target_idxs) - len(unlocked_idxs)
    if not unlocked_idxs:
        return {"moved_count": 0, "skipped_locked": skipped_locked, "delta_ms": int(delta_ms)}

    min_s = min(int(markers[i]["start"]) for i in unlocked_idxs)
    shift = max(-min_s, int(delta_ms))
    session.push_undo()
    for i in unlocked_idxs:
        m = session.sequence.markers[i]
        m["start"] = int(m["start"]) + shift
        m["end"] = int(m.get("end", m["start"])) + shift
    session.sequence.markers.sort(key=lambda x: int(x["start"]))
    return {"moved_count": len(unlocked_idxs), "skipped_locked": skipped_locked, "delta_ms": shift}


def marker_lane_state(
    session: Session,
    *,
    enabled: bool | None = None,
    locked: bool | None = None,
    targeted: bool | None = None,
    synced: bool | None = None,
) -> dict[str, Any]:
    """Cập nhật trạng thái dải Marker của sequence (bật/tắt, khoá, Target, Sync theo clip)."""
    seq = session.sequence
    session.push_undo()
    if enabled is not None:
        seq.markers_enabled = bool(enabled)
    if locked is not None:
        seq.markers_locked = bool(locked)
    if targeted is not None:
        seq.markers_targeted = bool(targeted)
    if synced is not None:
        seq.markers_synced = bool(synced)
    return {
        "markers_enabled": bool(getattr(seq, "markers_enabled", True)),
        "markers_locked": bool(getattr(seq, "markers_locked", False)),
        "markers_targeted": bool(getattr(seq, "markers_targeted", True)),
        "markers_synced": bool(getattr(seq, "markers_synced", True)),
    }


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
