# -*- coding: utf-8 -*-
"""Headless subtitle parsing, editing, and export operations."""
from __future__ import annotations

import copy
import json
import os
import re
from typing import Any

from cli_anything.script_extractor.core.session import Session
from cli_anything.script_extractor.utils.backend import ensure_project_env

ensure_project_env()
from src.core.types import SubtitleBlock, Word
from src.processors.acoustic_aligner import block_tokens
from src.processors.subtitle_formatter import SubtitleFormatter
from src.processors.text_sanitizer import TextSanitizer
from src.services.subtitle_document_service import SubtitleDocumentService


def _parse_file_to_blocks(path: str) -> list[SubtitleBlock]:
    abs_p = os.path.abspath(path)
    if not os.path.isfile(abs_p):
        raise FileNotFoundError(f"Subtitle file not found: {path}")
    with open(abs_p, "r", encoding="utf-8-sig", errors="replace") as f:
        raw = f.read()

    ext = os.path.splitext(abs_p)[1].lower()
    if ext == ".json":
        data = json.loads(raw)
        items = data.get("chunks", data) if isinstance(data, dict) else data
        blocks = []
        for it in items:
            if not isinstance(it, dict):
                continue
            it = dict(it)
            for key in ("start", "end"):
                if it.get(key) is None and it.get(f"{key}_sec") is not None:
                    it[key] = float(it[f"{key}_sec"])
            # from_dict nhận cả giây (float, do transcribe -f json ghi) lẫn "HH:MM:SS,mmm" và giữ mốc
            # từng từ; mất 'words' thì rechunk/snap về sau chỉ còn nội suy chia đều.
            blocks.append(SubtitleBlock.from_dict(it))
        return blocks

    parsed = SubtitleFormatter.parse_srt(raw)
    return [
        SubtitleBlock(start=d["start"], end=d["end"], text=d.get("text", ""))
        for d in parsed
        if d.get("start") and d.get("end")
    ]


def _sync_words(block: SubtitleBlock) -> None:
    SubtitleDocumentService.sync_words_to_text(block)


def clean_blocks(session: Session, *, fillers: bool = True, hallucinations: bool = True,
                 target_indices: set[int] | None = None) -> dict[str, Any]:
    """Xoá câu ảo giác/lặp vòng (TextSanitizer) rồi từ đệm (logic chung với nút "Xoá từ đệm" của GUI)."""
    session.push_undo()
    blocks = session.subtitle_blocks
    dropped: list[dict[str, Any]] = []
    in_scope = [i for i, b in enumerate(blocks)
                if not (b.is_metadata or b.locked or b.disabled) and (target_indices is None or i in target_indices)]
    if hallucinations:
        bad = {i for i in in_scope if TextSanitizer.is_hallucination(blocks[i].text.strip())}
        dropped += [{"index": i, "text": blocks[i].text, "reason": "hallucination"} for i in sorted(bad)]
        keep_idx = [i for i in range(len(blocks)) if i not in bad]
        blocks = [blocks[i] for i in keep_idx]
        in_scope = {keep_idx.index(i) for i in in_scope if i not in bad}
        orig_index = keep_idx
    else:
        in_scope, orig_index = set(in_scope), list(range(len(blocks)))
    removed_fillers = 0
    if fillers:
        blocks, removed_fillers, filler_only = SubtitleDocumentService.remove_fillers(blocks, in_scope)
        dropped += [{"index": orig_index[i], "text": session.subtitle_blocks[orig_index[i]].text,
                     "reason": "filler_only"} for i in filler_only]
    session.subtitle_blocks = blocks
    return {"removed_fillers": removed_fillers, "dropped_blocks": sorted(dropped, key=lambda d: d["index"]),
            "count": len(blocks)}


def blocks_to_dicts(blocks: list[SubtitleBlock]) -> list[dict[str, Any]]:
    out = []
    for idx, b in enumerate(blocks):
        out.append({
            "index": idx,
            "start": b.start,
            "end": b.end,
            "start_ms": b.start_ms,
            "end_ms": b.end_ms,
            "duration_ms": max(0, b.end_ms - b.start_ms),
            "text": b.text,
            "locked": b.locked,
            "disabled": b.disabled,
            "is_metadata": b.is_metadata,
            "word_count": len(b.words) if b.words else 0,
            "words_source": getattr(b, "words_source", "") if b.words else "",
        })
    return out


def _blocks_to_chunks(blocks: list[SubtitleBlock]) -> list[dict[str, Any]]:
    chunks = []
    for b in blocks:
        if b.is_metadata or b.disabled:
            continue
        c: dict[str, Any] = {"start": b.start_ms / 1000.0, "end": b.end_ms / 1000.0, "text": b.text}
        if b.words:
            # Chỉ JSON ghi trường này (SRT/VTT/TXT bỏ qua) để vòng nạp → sửa → xuất không rơi mốc từ và nguồn mốc
            c["words"] = [{"start": w.start, "end": w.end, "word": w.word} for w in b.words]
            if getattr(b, "words_source", ""):
                c["words_source"] = b.words_source
        chunks.append(c)
    return chunks


def load_subtitles(session: Session, path: str) -> dict[str, Any]:
    blocks = _parse_file_to_blocks(path)
    session.push_undo()
    session.subtitle_path = os.path.abspath(path)
    session.subtitle_blocks = blocks
    return inspect_subtitles(session)


def inspect_subtitles(session: Session) -> dict[str, Any]:
    blocks = session.subtitle_blocks
    total_ms = max((b.end_ms for b in blocks if not b.is_metadata), default=0)
    active = [b for b in blocks if not b.is_metadata]
    return {
        "subtitle_path": session.subtitle_path,
        "count": len(blocks),
        "total_duration_ms": total_ms,
        "disabled_count": sum(1 for b in blocks if b.disabled),
        "locked_count": sum(1 for b in blocks if b.locked),
        "mms_blocks": sum(1 for b in active if b.words and getattr(b, "words_source", "") == "mms"),
        "interpolated_blocks": sum(1 for b in active if b.words and getattr(b, "words_source", "") == "interpolated"),
        "unaligned_blocks": sum(1 for b in active if not b.words),
    }


def list_blocks(session: Session, limit: int = 0, offset: int = 0) -> dict[str, Any]:
    items = blocks_to_dicts(session.subtitle_blocks)
    sliced = items[offset: offset + limit] if limit > 0 else items[offset:]
    return {"total": len(items), "offset": offset, "count": len(sliced), "blocks": sliced}


def edit_block(
    session: Session,
    index: int,
    *,
    text: str | None = None,
    start_ms: int | None = None,
    end_ms: int | None = None,
    locked: bool | None = None,
    disabled: bool | None = None,
    auto_trim: bool | None = None,
) -> dict[str, Any]:
    blocks = session.subtitle_blocks
    if index < 0 or index >= len(blocks):
        raise IndexError(f"Block index out of range: {index}")
    b = blocks[index]
    if b.locked and locked is not False and any(v is not None for v in (text, start_ms, end_ms, disabled)):
        raise ValueError(f"Block {index} is locked.")
    session.push_undo()
    b = session.subtitle_blocks[index]
    if text is not None:
        if start_ms is None and end_ms is None and b.words:
            if auto_trim is None:
                from src.core.system_settings import SystemSettingsManager
                allow_trim = bool(SystemSettingsManager().get_block_edit_config().get("edit_auto_trim_edges", True))
            else:
                allow_trim = bool(auto_trim)
            SubtitleDocumentService.reconcile_block_text_edit(b, text, allow_edge_trim=allow_trim)
            b.text = text
        else:
            b.text = text
            _sync_words(b)
    if start_ms is not None:
        b.start = SubtitleBlock.ms_to_srt_time(max(0, int(start_ms)))
    if end_ms is not None:
        b.end = SubtitleBlock.ms_to_srt_time(max(b.start_ms + 40, int(end_ms)))
    if locked is not None:
        b.locked = bool(locked)
    if disabled is not None:
        b.disabled = bool(disabled)
    return blocks_to_dicts(session.subtitle_blocks)[index]


def split_block(
    session: Session,
    index: int,
    at_ms: int | None = None,
    *,
    at_char: int | None = None,
    edit_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if index < 0 or index >= len(session.subtitle_blocks):
        raise IndexError(f"Block index out of range: {index}")
    b = session.subtitle_blocks[index]
    if (at_ms is None) == (at_char is None):
        raise ValueError("Specify exactly one of at_ms or at_char.")
    from src.core.system_settings import SystemSettingsManager
    eff_cfg = SystemSettingsManager().get_block_edit_config()
    if edit_config:
        eff_cfg.update({k: v for k, v in edit_config.items() if v is not None})

    session.push_undo()
    if at_char is not None:
        old_len = len(session.subtitle_blocks)
        new_blocks = SubtitleDocumentService.split_block(
            session.subtitle_blocks, index, int(at_char), edit_config=eff_cfg
        )
        new_idx = index + 1 if len(new_blocks) == old_len + 1 else -1
    else:
        assert at_ms is not None
        if not (b.start_ms < at_ms < b.end_ms):
            session.undo()
            raise ValueError(f"at_ms ({at_ms}) must lie strictly inside [{b.start_ms}, {b.end_ms}].")
        new_blocks, new_idx = SubtitleDocumentService.split_block_at_time(
            session.subtitle_blocks, int(at_ms), min_slice_ms=40, edit_config=eff_cfg
        )
    if new_idx == -1:
        session.undo()
        raise ValueError(f"Could not split block {index}.")
    session.subtitle_blocks = new_blocks
    return {"new_index": new_idx, "count": len(new_blocks), "blocks": blocks_to_dicts(new_blocks)[index:new_idx + 1]}


def merge_blocks(
    session: Session,
    indices: list[int],
    *,
    edit_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    idx_set = set(indices)
    if len(idx_set) < 2:
        raise ValueError("Provide at least 2 block indices to merge.")
    from src.core.system_settings import SystemSettingsManager
    eff_cfg = SystemSettingsManager().get_block_edit_config()
    if edit_config:
        eff_cfg.update({k: v for k, v in edit_config.items() if v is not None})
    session.push_undo()
    new_blocks, merged_idx = SubtitleDocumentService.merge_blocks(
        session.subtitle_blocks, idx_set, edit_config=eff_cfg
    )
    if merged_idx == -1:
        session.undo()
        raise ValueError("Failed to merge selected blocks.")
    session.subtitle_blocks = new_blocks
    return {"merged_index": merged_idx, "count": len(new_blocks), "block": blocks_to_dicts(new_blocks)[merged_idx]}


def align_blocks(
    session: Session,
    audio_paths: list[str],
    target_indices: set[int] | None = None,
) -> dict[str, Any]:
    """Căn lại mốc từng từ không phá huỷ (giữ nguyên chữ & ngắt dòng, kẹp chống đè hàng xóm)."""
    audio_list: list[str] = []
    raw_paths = list(audio_paths)
    if not raw_paths:
        clips = list(getattr(getattr(session.sequence, "audio_main", None), "clips", []) or [])
        raw_paths = list(dict.fromkeys(
            c["path"] for c in clips if c.get("path") and not c.get("disabled", False)
        ))
    for p in raw_paths:
        abs_p = os.path.abspath(p)
        if not os.path.isfile(abs_p):
            raise FileNotFoundError(f"Audio/video file not found: {p}")
        audio_list.append(abs_p)
    if not audio_list:
        raise ValueError("Cần --audio <file audio/video gốc> (hoặc --project có clip A1) để căn mốc từng từ.")

    new_blocks, aligned_count = SubtitleDocumentService.align_blocks_mms(
        copy.deepcopy(session.subtitle_blocks), audio_list, target_indices=target_indices
    )
    changed = aligned_count > 0
    if changed:
        session.push_undo()
        session.subtitle_blocks = new_blocks
    return {
        "changed": changed,
        "aligned_count": aligned_count,
        "count": len(session.subtitle_blocks),
    }


def inspect_acoustics(
    session: Session,
    audio_path: str | None = None,
    *,
    start_ms: int | None = None,
    end_ms: int | None = None,
    include_words: bool = True,
) -> dict[str, Any]:
    """Đối chiếu phụ đề hiện tại với sóng âm (năng lượng + đạo hàm) và mốc từng từ gốc MMS."""
    from src.audio import acoustic_inspector, media_io
    from src.services import word_timing_store

    candidate = audio_path
    if not candidate:
        clips = list(getattr(getattr(session.sequence, "audio_main", None), "clips", []) or [])
        candidate = next((c["path"] for c in clips if c.get("path") and not c.get("disabled", False)), None)
    if not candidate:
        raise ValueError("Cần --audio <file audio/video gốc> (hoặc --project có clip A1) để đối chiếu sóng âm.")

    resolved = media_io.resolve_media_path(candidate)
    if not resolved or not os.path.isfile(resolved):
        raise FileNotFoundError(f"Audio/video file not found: {candidate}")

    env = acoustic_inspector.load_envelope_for_file(resolved)
    raw_words, raw_src, raw_ranges = word_timing_store.load_with_meta(resolved)
    report = acoustic_inspector.inspect_subtitles_with_acoustics(
        session.subtitle_blocks,
        env,
        raw_words=raw_words,
        raw_words_source=raw_src,
        raw_mms_ranges=raw_ranges,
        start_ms=start_ms,
        end_ms=end_ms,
        include_words=include_words,
    )
    return {
        "audio": resolved,
        "subtitle_path": session.subtitle_path,
        **report,
    }


def snap_blocks(session: Session, gap_ms: int = 800, mode: str = "out",
                target_indices: set[int] | None = None) -> dict[str, Any]:
    """Nối khối liền nhau theo kiểu 'out' (kéo đuôi trước), 'in' (kéo đầu sau) hoặc 'center' (chia đôi)."""
    session.push_undo()
    new_blocks, snapped = SubtitleDocumentService.snap_adjacent_blocks(
        session.subtitle_blocks, int(gap_ms), mode=mode, target_indices=target_indices)
    session.subtitle_blocks = new_blocks
    return {"snapped_count": snapped, "count": len(new_blocks), "mode": mode, "gap_ms": int(gap_ms)}


def rechunk(session: Session, audio_paths: list[str], method: str, target_indices: set[int] | None = None,
            **params: Any) -> dict[str, Any]:
    """Tái cấu trúc khối bằng SubtitleDocumentService.rechunk_blocks (cùng engine với hộp thoại Rechunk của GUI).

    params: các tham số còn lại của rechunk_blocks (đã quy đổi sẵn ở tầng CLI). Khối khoá/tắt giữ nguyên chỗ.
    """
    audio_list = []
    for p in audio_paths:
        abs_p = os.path.abspath(p)
        if not os.path.isfile(abs_p):
            raise FileNotFoundError(f"Audio/video file not found: {p}")
        audio_list.append(abs_p)
    if method == "smart" and not audio_list:
        raise ValueError("--method smart cần --audio <file audio/video gốc> để đo nhịp thở.")

    # Engine có thể sửa tại chỗ trên object khối (GUI cũng đưa bản sao vào) nên chạy trên bản sao
    new_blocks, old_n, new_n = SubtitleDocumentService.rechunk_blocks(
        copy.deepcopy(session.subtitle_blocks), audio_list,
        method=method, smart_pacing_mode=(method == "smart"), target_indices=target_indices, **params
    )
    changed = new_n > 0
    # Chỉ ghi lịch sử hoàn tác khi thật sự đổi, giống GUI
    if changed:
        session.push_undo()
        session.subtitle_blocks = new_blocks
    return {
        "method": method,
        "changed": changed,
        "rebuilt_from": old_n,
        "rebuilt_to": new_n,
        "count": len(session.subtitle_blocks),
    }


def apply_app_rechunk(session: Session, audio_paths: list[str]) -> dict[str, Any]:
    """Chia lại câu + snap theo đúng profile Rechunk trong Cài đặt (như GUI sau khi Generate).

    Dùng cho `transcribe run` khi bật `auto_rechunk_after_generate`: CLI không tự đặt tham số
    nào ngoài profile, nên kết quả khớp GUI và tự đổi khi người dùng chỉnh Cài đặt.
    """
    from cli_anything.script_extractor.core import defaults

    cfg = defaults.rechunk_config(has_audio=bool(audio_paths), auto_after_generate=True)
    if not cfg:
        return {"method": None, "changed": False, "count": len(session.subtitle_blocks)}

    method = str(cfg.get("mode") or ("smart" if audio_paths else "text"))
    if method not in ("smart", "text", "llm"):
        method = "smart" if audio_paths else "text"

    common: dict[str, Any] = dict(
        use_mms_align=bool(cfg.get("use_mms_align", True)) and bool(audio_paths),
        mms_only_missing_words=bool(cfg.get("mms_only_missing_words", False)),
        scene_cut_aware=bool(cfg.get("scene_cut_aware", False)) and bool(audio_paths),
        offset_start_ms=int(cfg.get("offset_start_ms", 0)),
        offset_end_ms=int(cfg.get("offset_end_ms", 0)),
        auto_snap=bool(cfg.get("auto_snap", True)),
        snap_gap_ms=int(cfg.get("snap_gap_ms", 800)),
        snap_mode=str(cfg.get("snap_mode", "out") or "out"),
    )

    if method == "smart":
        params: dict[str, Any] = dict(
            pause_ms=int(cfg.get("dwell_ms", 120)),
            energy_drop_ratio=float(cfg.get("drop_ratio", 0.45)),
            protect_connectors=bool(cfg.get("protect_connectors", True)),
            merge_runs=bool(cfg.get("merge_runs", False)),
            use_vad_pacing=bool(cfg.get("use_vad_pacing", False)),
            hybrid_max_words=int(cfg.get("hybrid_max_words") or 0),
            hybrid_use_llm=bool(cfg.get("hybrid_use_llm", False)),
            short_merge_gap_ms=(220 if cfg.get("short_merge_gap_ms") is None else int(cfg["short_merge_gap_ms"])),
            hard_gap_ms=(350 if cfg.get("hard_gap_ms") is None else int(cfg["hard_gap_ms"])),
            mms_tail_follow=bool(cfg.get("mms_tail_follow", True)),
        )
    elif method == "llm":
        params = dict(
            max_words=int(cfg.get("max_words", 12)),
            max_lines=int(cfg.get("max_lines", 2)),
            max_chars_per_line=int(cfg.get("max_chars_per_line", 42)),
        )
    else:
        params = dict(
            max_words=int(cfg.get("max_words", 14)),
            max_lines=int(cfg.get("max_lines", 2)),
            use_punctuation=bool(cfg.get("use_punctuation", True)),
            max_chars_per_line=cfg.get("max_chars_per_line"),
            max_cps=float(cfg.get("max_cps", 21.0)),
            min_duration_sec=float(cfg.get("min_duration_sec", 0.12)),
            max_duration_sec=cfg.get("max_duration_sec"),
            min_gap_sec=float(cfg.get("min_gap_sec", 0.005)),
        )
    params.update(common)
    return rechunk(session, list(audio_paths), method, **params)


def replace_text(session: Session, find: str, replace: str, *, match_case: bool = False, is_regex: bool = False) -> dict[str, Any]:
    session.push_undo()
    new_blocks, total, affected = SubtitleDocumentService.replace_all(
        session.subtitle_blocks, find, replace, match_case, is_regex
    )
    for i in affected:
        if 0 <= i < len(new_blocks):
            _sync_words(new_blocks[i])
    session.subtitle_blocks = new_blocks
    return {"replacements": total, "affected_blocks": sorted(affected)}


def delete_blocks(session: Session, indices: list[int]) -> dict[str, Any]:
    idx_set = set(indices)
    session.push_undo()
    new_blocks = SubtitleDocumentService.delete_blocks(session.subtitle_blocks, idx_set)
    removed = len(session.subtitle_blocks) - len(new_blocks)
    session.subtitle_blocks = new_blocks
    return {"removed": removed, "count": len(new_blocks)}


def transform_case(session: Session, mode: str, target_indices: set[int] | None = None) -> dict[str, Any]:
    """Kiểu chữ giống menu "Kiểu chữ" của GUI (SubtitleDocumentService.transform_string_case)."""
    if mode not in ("sentence", "title", "upper", "lower"):
        raise ValueError("mode must be one of: sentence | title | upper | lower")
    changes: dict[int, str] = {}
    for idx, b in enumerate(session.subtitle_blocks):
        if target_indices is not None and idx not in target_indices:
            continue
        if b.is_metadata or b.locked or b.disabled or not b.text.strip():
            continue
        new_txt = SubtitleDocumentService.transform_string_case(b.text, mode)
        if new_txt != b.text:
            changes[idx] = new_txt
    if changes:  # Chỉ ghi lịch sử hoàn tác khi thật sự đổi, giống GUI
        session.push_undo()
        for idx, new_txt in changes.items():
            b = session.subtitle_blocks[idx]
            b.text = new_txt
            _sync_words(b)
    return {"mode": mode, "changed_blocks": len(changes)}


def indices_in_range(session: Session, start_ms: int | None, end_ms: int | None) -> set[int] | None:
    """Câu chạm khoảng [start, end) như phạm vi "In/Out (N câu)" của GUI (VisualTimeline._blocks_in_range).

    None = không giới hạn (toàn bộ). Thiếu một đầu thì lấy tới đầu/cuối kịch bản.
    """
    if start_ms is None and end_ms is None:
        return None
    s = 0 if start_ms is None else int(start_ms)
    e = (1 << 62) if end_ms is None else int(end_ms)
    if e <= s:
        raise ValueError(f"Khoảng không hợp lệ: Out ({e}ms) phải lớn hơn In ({s}ms).")
    return {i for i, b in enumerate(session.subtitle_blocks) if b.end_ms > s and b.start_ms < e}


def _range_chunks(blocks: list[SubtitleBlock], in_ms: int, out_ms: int, rebase: bool) -> list[dict[str, Any]]:
    """Câu trong [in, out) như Xuất > Phụ đề của vùng In/Out (AppWindow._export_timeline_captions).

    Cắt theo mép vùng, bỏ mảnh < 20ms, rebase = dời gốc về 0 tại điểm In để khớp đoạn media xuất cùng vùng.
    """
    shift = in_ms / 1000.0 if rebase else 0.0
    out = []
    for b in blocks:
        if b.is_metadata or b.disabled or b.end_ms <= in_ms or b.start_ms >= out_ms:
            continue
        s_cut, e_cut = max(b.start_ms, in_ms), min(b.end_ms, out_ms)
        if e_cut - s_cut < 20:
            continue
        c: dict[str, Any] = {"start": s_cut / 1000.0 - shift, "end": e_cut / 1000.0 - shift, "text": b.text}
        if b.words:
            kept = [w for w in b.words if s_cut / 1000.0 <= (w.start + w.end) / 2.0 < e_cut / 1000.0]
            if kept:
                c["words"] = [{"start": round(w.start - shift, 3), "end": round(w.end - shift, 3), "word": w.word}
                              for w in kept]
                if getattr(b, "words_source", ""):
                    c["words_source"] = b.words_source
        out.append(c)
    return out


def _collect_project_markers(
    session: Session,
    start_ms: int | None,
    end_ms: int | None,
    rebase: bool,
) -> list[dict[str, Any]]:
    """Thu thập marker của sequence/clip (cho ai-fix-markers); cắt theo vùng nếu có start_ms/end_ms."""
    seq = getattr(session, "sequence", None)
    if seq is None or not getattr(seq, "markers_enabled", True):
        return []
    entries: list[tuple[int, int, str, str]] = []
    for m in getattr(seq, "markers", []) or []:
        s = int(m.get("start", 0))
        e = int(m.get("end", s))
        entries.append((s, e, (m.get("name") or "Marker").strip(), (m.get("note") or "").strip()))
    for c in seq.all_clips() if hasattr(seq, "all_clips") else []:
        c_start = int(c.get("start_ms", 0))
        c_in = int(c.get("in_ms", 0) or 0)
        sp = float(c.get("speed", 1.0) or 1.0)
        for m in c.get("markers", []) or []:
            s = c_start + int(round((int(m.get("start", 0)) - c_in) / sp))
            e = c_start + int(round((int(m.get("end", m.get("start", 0))) - c_in) / sp))
            entries.append((s, e, (m.get("name") or "Marker").strip(), (m.get("note") or "").strip()))

    out: list[dict[str, Any]] = []
    has_range = start_ms is not None or end_ms is not None
    r_s = int(start_ms or 0)
    r_e = int(end_ms) if end_ms is not None else (1 << 62)
    for s_ms, e_ms, name, note in entries:
        if has_range:
            if e_ms < r_s or s_ms > r_e:
                continue
            s_ms = max(r_s, s_ms)
            e_ms = min(r_e, e_ms)
            if rebase:
                s_ms -= r_s
                e_ms -= r_s
        if e_ms > s_ms or note:
            out.append({"start_ms": s_ms, "end_ms": e_ms, "name": name, "note": note})
    return out


def ai_fix_markers(session: Session, marker_index: int | None = None) -> dict[str, Any]:
    """Dùng AI (LLM) sửa phụ đề trong các marker vùng có ghi chú/comment trên project đang mở."""
    from src.processors.marker_ai_fixer import fix_subtitles_with_marker_comments

    seq = getattr(session, "sequence", None)
    if seq is None:
        raise ValueError("Chưa nạp project (--project) chứa marker.")
    markers = _collect_project_markers(session, None, None, False)
    if marker_index is not None:
        all_seq = sorted(getattr(seq, "markers", []) or [], key=lambda x: int(x.get("start", 0)))
        if marker_index < 0 or marker_index >= len(all_seq):
            raise IndexError(f"Marker index out of range: {marker_index}")
        m = all_seq[marker_index]
        markers = [{
            "start_ms": int(m.get("start", 0)),
            "end_ms": int(m.get("end", m.get("start", 0))),
            "name": (m.get("name") or "Marker").strip(),
            "note": (m.get("note") or "").strip(),
        }]
    regions = [r for r in markers if r["end_ms"] > r["start_ms"] and r["note"]]
    if not regions:
        raise ValueError("Không có marker vùng nào có ghi chú/comment để AI sửa.")

    updated_blocks, stats = fix_subtitles_with_marker_comments(list(session.subtitle_blocks), regions)
    if stats.get("blocks_modified", 0) > 0 or stats.get("blocks_deleted", 0) > 0:
        session.push_undo()
        session.subtitle_blocks = updated_blocks
    return {**stats, "count": len(session.subtitle_blocks)}


def _txt_with_metadata(session: Session, blocks: list[SubtitleBlock]) -> str:
    """Văn bản TXT kèm khối Audio/Path/Createdate/Size/Length (giống GUI khi bật metadata)."""
    import time

    from src.services.asset_service import AssetService
    from src.audio.media_io import get_accurate_audio_duration_ms

    clean = [b for b in blocks if not getattr(b, "is_header_metadata", False) and not b.is_metadata]
    clips = list(getattr(getattr(session.sequence, "audio_main", None), "clips", []) or [])
    paths = list(dict.fromkeys(
        c["path"] for c in clips if c.get("path") and not c.get("disabled", False)
    ))
    if not paths:
        # Không có media nguồn để đọc metadata: xuất nội dung sạch thay vì bịa header
        return "\n".join(b.text.strip() for b in clean if b.text.strip()) + "\n"

    sections = []
    for a_path, part in AssetService.split_continuous_blocks_by_audio_clips(clean, paths):
        norm = AssetService.clean_unicode_path(a_path)
        meta = AssetService.get_file_metadata(norm)
        dur_ms = get_accurate_audio_duration_ms(norm)
        created = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(meta.get("ctime", 0)))
        header = (
            f"Audio {os.path.basename(norm)}\n"
            f"Path: {norm}\n"
            f"Createdate: {created}\n"
            f"Size: {meta.get('size', 0)} bytes\n"
            f"Length: {(dur_ms / 1000.0 if dur_ms > 0 else 0.0):.2f}s\n"
        )
        body = "\n".join(b.text.strip() for b in part if b.text.strip()) or "[Chưa có phụ đề - Chỉ có Metadata]"
        sections.append(f"{header}\n{body}\n")
    return "\n".join(sections).strip() + "\n"


def export_subtitles(session: Session, output_path: str, fmt: str | None = None, *,
                     start_ms: int | None = None, end_ms: int | None = None, rebase: bool = True,
                     include_metadata: bool = False) -> dict[str, Any]:
    out_abs = os.path.abspath(output_path)
    resolved_fmt = (fmt or os.path.splitext(out_abs)[1].lstrip(".") or "srt").lower()
    if resolved_fmt not in ("srt", "srt_words", "vtt", "txt", "json"):
        raise ValueError(f"Unsupported subtitle format: {resolved_fmt}")
    word_srt = resolved_fmt == "srt_words"
    fallback_blocks = 0
    if word_srt:
        if start_ms is None and end_ms is None:
            chunks, fallback_blocks = SubtitleDocumentService.export_word_chunks(session.subtitle_blocks)
        else:
            s = int(start_ms or 0)
            e = int(end_ms) if end_ms is not None else max((b.end_ms for b in session.subtitle_blocks), default=0)
            if e <= s:
                raise ValueError(f"Khoảng không hợp lệ: Out ({e}ms) phải lớn hơn In ({s}ms).")
            chunks, fallback_blocks = SubtitleDocumentService.export_word_chunks(
                session.subtitle_blocks, s, e, origin_ms=(s if rebase else 0)
            )
            if not chunks:
                raise ValueError(f"Không có mốc từng từ nào trong [{s}..{e}]ms để xuất.")
        if not chunks:
            raise ValueError("Không có mốc từng từ nào để xuất.")
    elif start_ms is None and end_ms is None:
        chunks = _blocks_to_chunks(session.subtitle_blocks)
    else:
        s = int(start_ms or 0)
        e = int(end_ms) if end_ms is not None else max((b.end_ms for b in session.subtitle_blocks), default=0)
        if e <= s:
            raise ValueError(f"Khoảng không hợp lệ: Out ({e}ms) phải lớn hơn In ({s}ms).")
        chunks = _range_chunks(session.subtitle_blocks, s, e, rebase)
        if not chunks:
            raise ValueError(f"Không có câu phụ đề hoạt động nào trong [{s}..{e}]ms để xuất.")
    sel_blocks: list[SubtitleBlock] = []
    if include_metadata and resolved_fmt == "txt":
        if start_ms is None and end_ms is None:
            sel_blocks = list(session.subtitle_blocks)
        else:
            s_b = int(start_ms or 0)
            e_b = int(end_ms) if end_ms is not None else max((b.end_ms for b in session.subtitle_blocks), default=0)
            sel_blocks = [b for b in session.subtitle_blocks if s_b <= (b.start_ms + b.end_ms) / 2 < e_b]
    os.makedirs(os.path.dirname(out_abs) or ".", exist_ok=True)
    with open(out_abs, "w", encoding="utf-8") as f:
        if word_srt or resolved_fmt == "srt":
            SubtitleFormatter.to_srt(f, chunks)
        elif resolved_fmt == "vtt":
            SubtitleFormatter.to_vtt(f, chunks)
        elif resolved_fmt == "txt":
            if include_metadata:
                f.write(_txt_with_metadata(session, sel_blocks))
            else:
                SubtitleFormatter.to_txt(f, chunks)
        else:
            SubtitleFormatter.to_json(f, chunks)
    result = {
        "output": out_abs,
        "format": resolved_fmt,
        **({"range_ms": [start_ms, end_ms], "rebased": rebase} if (start_ms is not None or end_ms is not None) else {}),
        "exported_blocks": len(chunks),
        "size_bytes": os.path.getsize(out_abs),
    }
    if word_srt:
        result["word_cues"] = len(chunks) - fallback_blocks
        result["fallback_blocks"] = fallback_blocks
    return result


def export_subtitles_per_clip(
    session: Session,
    output_path: str,
    fmt: str | None = None,
    *,
    rebase: bool = True,
    include_metadata: bool = False,
) -> dict[str, Any]:
    """Xuất phụ đề tách riêng mỗi clip trên timeline thành 1 tệp (giống tùy chọn 'Mỗi clip 1 tệp' ở GUI)."""
    clips = [
        c
        for tr in getattr(session.sequence, "tracks", [])
        if getattr(tr, "track_type", "") == "audio"
        for c in getattr(tr, "clips", [])
        if not getattr(c, "disabled", False) and getattr(c, "duration_ms", 0) > 0
    ]
    if not clips:
        raise ValueError("Dự án chưa có clip âm thanh nào đang bật trên timeline để tách theo từng clip.")
    clips.sort(key=lambda c: int(getattr(c, "start_ms", 0)))

    raw_out = str(output_path or "").strip()
    out_abs = os.path.abspath(raw_out)
    ext_from_path = os.path.splitext(out_abs)[1].lstrip(".").lower()
    resolved_fmt = (fmt or ext_from_path or "srt").lower()
    if resolved_fmt not in ("srt", "srt_words", "vtt", "txt", "json"):
        raise ValueError(f"Unsupported subtitle format: {resolved_fmt}")
    file_ext = "srt" if resolved_fmt == "srt_words" else resolved_fmt

    is_dir_target = raw_out.endswith(("/", "\\")) or os.path.isdir(out_abs) or not ext_from_path
    if is_dir_target:
        out_dir = out_abs
        prefix = ""
    else:
        out_dir = os.path.dirname(out_abs) or "."
        prefix = os.path.splitext(os.path.basename(out_abs))[0] + "_"
    os.makedirs(out_dir, exist_ok=True)

    exported: list[dict[str, Any]] = []
    skipped_empty: list[str] = []
    used_names: dict[str, int] = {}

    for idx, clip in enumerate(clips, 1):
        src_path = getattr(clip, "file_path", "") or getattr(clip, "name", "") or f"clip_{idx}"
        clip_stem = os.path.splitext(os.path.basename(src_path))[0] or f"clip_{idx}"
        base_name = f"{prefix}{clip_stem}"
        count = used_names.get(base_name.lower(), 0) + 1
        used_names[base_name.lower()] = count
        unique_name = base_name if count == 1 else f"{base_name}_{count}"
        clip_out = os.path.join(out_dir, f"{unique_name}.{file_ext}")

        s = int(getattr(clip, "start_ms", 0))
        e = s + int(getattr(clip, "duration_ms", 0))
        try:
            res = export_subtitles(
                session,
                clip_out,
                fmt=resolved_fmt,
                start_ms=s,
                end_ms=e,
                rebase=rebase,
                include_metadata=include_metadata,
            )
            res["clip"] = os.path.basename(src_path)
            exported.append(res)
        except ValueError:
            skipped_empty.append(os.path.basename(src_path))

    if not exported:
        raise ValueError("Không có clip nào chứa phụ đề hoạt động để xuất.")

    return {
        "scope": "per-clip",
        "format": resolved_fmt,
        "output_dir": out_dir,
        "exported": exported,
        "total_files": len(exported),
        "skipped_empty_clips": skipped_empty,
    }
