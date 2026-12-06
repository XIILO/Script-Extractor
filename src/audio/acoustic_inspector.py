# -*- coding: utf-8 -*-
"""
Phân tích sóng âm thuần năng lượng + đạo hàm bậc 1/2 (không phụ thuộc VAD, không phụ thuộc Qt)
và đối chiếu với mốc từng từ gốc (word_timing_store) + các khối phụ đề.

Thiết kế hướng tới AI/CLI: trả JSON có cấu trúc gọn (speech_regions, valleys, flags, cảnh báo
untranscribed_speech / silent_blocks) thay vì xả mảng RMS 10ms thô gây phình token.
"""
from __future__ import annotations

import math
from typing import Any, List, Optional, Sequence

import numpy as np

from src.audio.envelope import AcousticEnvelope, create_envelope
from src.core.types import SubtitleBlock, Word
from src.processors.acoustic_aligner import AcousticAligner

_EPS = 1e-6
_MAX_PROFILE_BUCKETS = 600


def _to_db_above(val: float, floor: float) -> float:
    return round(20.0 * math.log10(max(val, _EPS) / max(floor, _EPS)), 2)


def _effective_thresholds(envelope: AcousticEnvelope) -> tuple[float, float, float, float]:
    """
    Tính (eff_floor, speech_thresh, quiet_thresh, dynamic_range_db) bền vững trên cả 4 chế độ vật lý:
    1) Giọng nói có khoảng nghỉ bình thường
    2) Giọng nói có nhạc nền
    3) Âm thanh liên tục lớn 100% (không có đoạn lặng -> phân vị 15% gần bằng đỉnh)
    4) Im lặng tuyệt đối
    """
    rms = envelope.rms
    if len(rms) == 0:
        return 1e-4, 0.005, 0.004, 0.0

    p95 = float(np.percentile(rms, 95))
    raw_floor = max(float(envelope.noise_floor), 1e-4)

    # Nếu toàn clip đều lớn liên tục (không có khoảng nghỉ thật), tránh lấy chính mức nói làm sàn nhiễu
    if raw_floor > 0.04 and (p95 / raw_floor) < 1.5:
        eff_floor = 0.005
    else:
        eff_floor = raw_floor

    dyn_db = max(0.0, 20.0 * math.log10(max(p95, _EPS) / max(eff_floor, _EPS)))
    if p95 <= 0.002:
        return eff_floor, 0.005, 0.004, dyn_db

    span = max(0.0, p95 - eff_floor)
    speech_thresh = max(0.005, eff_floor * 2.2, eff_floor + 0.12 * span)
    quiet_thresh = max(0.004, eff_floor * 1.8, eff_floor + 0.08 * span)
    # Đảm bảo quiet_thresh <= speech_thresh
    quiet_thresh = min(quiet_thresh, speech_thresh)
    return eff_floor, speech_thresh, quiet_thresh, dyn_db


def _smooth_rms(rms: np.ndarray) -> np.ndarray:
    if len(rms) < 3:
        return rms.astype(np.float64, copy=True)
    kernel = np.array([0.25, 0.5, 0.25], dtype=np.float64)
    padded = np.pad(rms.astype(np.float64), (1, 1), mode="edge")
    return np.convolve(padded, kernel, mode="valid")


def _derivative_valley_check(rms_slice: np.ndarray, hop_sec: float) -> tuple[bool, float]:
    """
    Kiểm tra đáy phẳng bằng đạo hàm bậc 1 & bậc 2 (cùng tiêu chí với AcousticAligner.detect_acoustic_pause_indices)
    và trả về (flat_bottom, min_d1_per_sec).
    """
    if len(rms_slice) < 3:
        d1_min = float(np.min(np.diff(rms_slice) / max(hop_sec, _EPS))) if len(rms_slice) >= 2 else 0.0
        return False, round(d1_min, 4)
    d1 = np.gradient(rms_slice, hop_sec)
    d2 = np.gradient(d1, hop_sec)
    flat = np.abs(d1) < (float(np.max(np.abs(d1))) * 0.15 + 1e-6)
    flat_bottom = bool(np.any(flat & (d2 >= 0)))
    return flat_bottom, round(float(np.min(d1)), 4)


def _runs_true(mask: np.ndarray) -> list[tuple[int, int]]:
    if len(mask) == 0:
        return []
    padded = np.concatenate(([False], mask, [False]))
    edges = np.flatnonzero(padded[1:] != padded[:-1])
    return list(zip(edges[0::2].tolist(), edges[1::2].tolist()))


def analyze_envelope(
    envelope: AcousticEnvelope,
    *,
    start_ms: Optional[int] = None,
    end_ms: Optional[int] = None,
    min_pause_ms: int = 120,
    min_speech_ms: int = 60,
    drop_ratio_min: float = 0.50,
    profile_step_ms: Optional[int] = None,
) -> dict[str, Any]:
    """
    Phân tích đường bao năng lượng trong khoảng [start_ms, end_ms] (mặc định toàn file).
    Luôn giữ `noise_floor` đo trên toàn file để cắt đoạn ngắn vẫn giữ đúng chuẩn nền nhiễu.
    """
    rms = envelope.rms
    hop = float(envelope.hop_sec or 0.010)
    total_ms = int(round(envelope.duration_sec * 1000.0))

    win_s_ms = max(0, int(start_ms or 0))
    win_e_ms = total_ms if end_ms is None else min(total_ms, int(end_ms))
    if win_e_ms <= win_s_ms:
        raise ValueError(f"Khoảng phân tích không hợp lệ: [{win_s_ms}..{win_e_ms}]ms (file dài {total_ms}ms).")

    eff_floor, speech_thresh, quiet_thresh, dyn_db = _effective_thresholds(envelope)
    smooth = _smooth_rms(rms)
    d1_full = np.gradient(smooth, hop) if len(smooth) >= 2 else np.zeros_like(smooth)

    s_idx = max(0, int(round((win_s_ms / 1000.0) / hop)))
    e_idx = min(len(rms), max(s_idx + 1, int(round((win_e_ms / 1000.0) / hop))))
    sub_rms = rms[s_idx:e_idx]
    sub_smooth = smooth[s_idx:e_idx]
    sub_d1 = d1_full[s_idx:e_idx]

    min_pause_frames = max(2, int(round((max(40, int(min_pause_ms)) / 1000.0) / hop)))
    min_speech_frames = max(1, int(round((max(20, int(min_speech_ms)) / 1000.0) / hop)))

    # 1. Vùng nói thuần năng lượng (nối các khe tắt ngắn < min_pause_ms do phụ âm tắc p/t/k)
    active_mask = sub_smooth >= speech_thresh
    raw_runs = _runs_true(active_mask)
    merged_runs: list[tuple[int, int]] = []
    for a, b in raw_runs:
        if merged_runs and (a - merged_runs[-1][1]) < min_pause_frames:
            merged_runs[-1] = (merged_runs[-1][0], b)
        else:
            merged_runs.append((a, b))
    speech_runs = [(a, b) for a, b in merged_runs if (b - a) >= min_speech_frames]

    # 2. Thung lũng / khoảng nghỉ (vùng nằm <= quiet_thresh)
    quiet_mask = sub_smooth <= quiet_thresh
    quiet_runs = _runs_true(quiet_mask)

    valleys: list[dict[str, Any]] = []
    for a, b in quiet_runs:
        dwell_frames = b - a
        dwell_ms = int(round(dwell_frames * hop * 1000.0))
        g_a, g_b = s_idx + a, s_idx + b
        v_s_sec, v_e_sec = g_a * hop, g_b * hop
        drop_ratio = AcousticAligner.get_valley_depth_ratio(v_s_sec, v_e_sec, envelope)
        v_slice = rms[g_a:g_b]
        v_min = float(np.min(v_slice)) if len(v_slice) else eff_floor
        min_rel = int(np.argmin(v_slice)) if len(v_slice) else 0
        floor_ratio = round(v_min / max(eff_floor, _EPS), 2)

        # Kiểm tra đạo hàm bậc 1 & 2 trên vùng thung lũng (mở rộng ±1 frame để bắt sườn rơi vào đáy)
        pad_a = max(0, g_a - 2)
        pad_b = min(len(smooth), g_b + 1)
        flat_bottom, entry_slope = _derivative_valley_check(smooth[pad_a:pad_b], hop)

        # Giữ lại nếu đủ dài (>= min_pause_ms) HOẶC là khe ngắn >= 80ms nhưng tụt sâu có đáy phẳng
        is_long_enough = dwell_ms >= min_pause_ms
        is_sharp_dip = dwell_ms >= 80 and drop_ratio >= max(drop_ratio_min, 0.65) and flat_bottom
        if not (is_long_enough or is_sharp_dip):
            continue

        if dwell_ms >= 300 and floor_ratio <= 1.8:
            kind = "silence"
        elif drop_ratio >= drop_ratio_min or floor_ratio <= 1.8:
            kind = "pause"
        else:
            kind = "dip"

        valleys.append({
            "start_ms": int(round(v_s_sec * 1000.0)),
            "end_ms": int(round(v_e_sec * 1000.0)),
            "dwell_ms": dwell_ms,
            "min_at_ms": int(round((g_a + min_rel) * hop * 1000.0)),
            "drop_ratio": round(float(drop_ratio), 3),
            "floor_ratio": floor_ratio,
            "flat_bottom": flat_bottom,
            "entry_slope": entry_slope,
            "kind": kind,
        })

    # 3. Đóng gói speech_regions kèm thông tin sườn tắt lời (đạo hàm đi xuống ở cuối vùng nói)
    speech_regions: list[dict[str, Any]] = []
    for idx_r, (a, b) in enumerate(speech_runs):
        g_a, g_b = s_idx + a, s_idx + b
        reg_rms = rms[g_a:g_b]
        peak_val = float(np.max(reg_rms)) if len(reg_rms) else eff_floor
        mean_val = float(np.mean(reg_rms)) if len(reg_rms) else eff_floor
        # Đo sườn tắt lời trong [end - 120ms, end + 60ms]
        tail_a = max(g_a, g_b - int(round(0.12 / hop)))
        tail_b = min(len(d1_full), g_b + int(round(0.06 / hop)))
        offset_slope = round(float(np.min(d1_full[tail_a:tail_b])), 4) if tail_b > tail_a else 0.0

        r_start_ms = int(round(g_a * hop * 1000.0))
        r_end_ms = int(round(g_b * hop * 1000.0))
        next_start_ms = int(round((s_idx + speech_runs[idx_r + 1][0]) * hop * 1000.0)) if idx_r + 1 < len(speech_runs) else win_e_ms
        following_pause_ms = max(0, next_start_ms - r_end_ms)
        offset_drop = AcousticAligner.get_valley_depth_ratio(
            r_end_ms / 1000.0,
            min(envelope.duration_sec, (r_end_ms + max(100, min(following_pause_ms, 400))) / 1000.0),
            envelope,
        )

        speech_regions.append({
            "start_ms": r_start_ms,
            "end_ms": r_end_ms,
            "duration_ms": max(0, r_end_ms - r_start_ms),
            "peak_db": _to_db_above(peak_val, eff_floor),
            "mean_db": _to_db_above(mean_val, eff_floor),
            "offset_slope": offset_slope,
            "offset_drop_ratio": round(float(offset_drop), 3),
            "following_pause_ms": following_pause_ms,
        })

    result: dict[str, Any] = {
        "duration_ms": total_ms,
        "range_ms": [win_s_ms, win_e_ms],
        "noise_floor_rms": round(eff_floor, 5),
        "speech_threshold_rms": round(speech_thresh, 5),
        "dynamic_range_db": round(dyn_db, 2),
        "speech_region_count": len(speech_regions),
        "valley_count": len(valleys),
        "speech_regions": speech_regions,
        "valleys": valleys,
    }

    # 4. Tuỳ chọn profile theo bước thời gian (zoom sóng âm dạng chữ cho LLM: rising / peak / falling / floor)
    if profile_step_ms is not None:
        step_ms = max(20, min(1000, int(profile_step_ms)))
        win_dur_ms = win_e_ms - win_s_ms
        effective_step_ms = step_ms
        if win_dur_ms / effective_step_ms > _MAX_PROFILE_BUCKETS:
            effective_step_ms = int(math.ceil(win_dur_ms / _MAX_PROFILE_BUCKETS))
        step_frames = max(1, int(round((effective_step_ms / 1000.0) / hop)))
        slope_thresh = max(0.04, (speech_thresh - eff_floor) * 1.5)

        buckets: list[dict[str, Any]] = []
        pos = 0
        n_sub = len(sub_rms)
        while pos < n_sub:
            end_p = min(n_sub, pos + step_frames)
            b_rms = float(np.mean(sub_smooth[pos:end_p]))
            b_d1 = float(np.mean(sub_d1[pos:end_p]))
            if b_rms <= quiet_thresh:
                state = "floor"
            elif b_d1 > slope_thresh:
                state = "rising"
            elif b_d1 < -slope_thresh:
                state = "falling"
            else:
                state = "peak"
            buckets.append({
                "t_ms": int(round((s_idx + pos) * hop * 1000.0)),
                "db": _to_db_above(b_rms, eff_floor),
                "d1": round(b_d1, 4),
                "state": state,
            })
            pos = end_p
        result["profile_step_ms"] = effective_step_ms
        if effective_step_ms != step_ms:
            result["profile_note"] = f"Tự giãn bước từ {step_ms}ms lên {effective_step_ms}ms để giới hạn <= {_MAX_PROFILE_BUCKETS} điểm."
        result["profile"] = buckets

    return result


def format_raw_words(
    words: Sequence[Word],
    aligned_source: str,
    mms_ranges: Sequence[Sequence[float]],
    *,
    start_ms: Optional[int] = None,
    end_ms: Optional[int] = None,
    envelope: Optional[AcousticEnvelope] = None,
) -> dict[str, Any]:
    """Định dạng danh sách mốc từng từ gốc từ word_timing_store kèm khoảng nghỉ và (tuỳ chọn) độ sụt sóng âm."""
    mms_ranges_ms = [[int(round(a * 1000.0)), int(round(b * 1000.0))] for a, b in mms_ranges]

    def _in_mms(ws_ms: int, we_ms: int) -> bool:
        if aligned_source == "mms":
            return True
        mid = (ws_ms + we_ms) / 2.0
        return any((rs - 150 <= ws_ms and we_ms <= re_ + 150) or (rs <= mid <= re_) for rs, re_ in mms_ranges_ms)

    items: list[dict[str, Any]] = []
    n_total = len(words)
    for i, w in enumerate(words):
        ws = int(round(w.start * 1000.0))
        we = int(round(w.end * 1000.0))
        if start_ms is not None and we <= start_ms:
            continue
        if end_ms is not None and ws >= end_ms:
            continue
        next_ws = int(round(words[i + 1].start * 1000.0)) if i + 1 < n_total else None
        gap_ms = max(0, next_ws - we) if next_ws is not None else None

        entry: dict[str, Any] = {
            "index": i,
            "start_ms": ws,
            "end_ms": we,
            "duration_ms": max(0, we - ws),
            "word": w.word.strip(),
            "gap_after_ms": gap_ms,
            "in_mms_range": _in_mms(ws, we),
        }
        if envelope is not None and gap_ms is not None and gap_ms >= 60 and next_ws is not None:
            entry["gap_drop_ratio"] = round(
                float(AcousticAligner.get_valley_depth_ratio(w.end, words[i + 1].start, envelope)), 3
            )
            entry["gap_floor_ratio"] = round(
                float(AcousticAligner.get_valley_energy_ratio(w.end, words[i + 1].start, envelope)), 2
            )
        items.append(entry)

    return {
        "cached": bool(n_total > 0),
        "aligned_source": aligned_source,
        "mms_ranges_ms": mms_ranges_ms,
        "range_ms": [start_ms, end_ms] if (start_ms is not None or end_ms is not None) else None,
        "total_words": n_total,
        "word_count": len(items),
        "words": items,
    }


def inspect_subtitles_with_acoustics(
    blocks: Sequence[SubtitleBlock],
    envelope: AcousticEnvelope,
    *,
    raw_words: Sequence[Word] = (),
    raw_words_source: str = "",
    raw_mms_ranges: Sequence[Sequence[float]] = (),
    start_ms: Optional[int] = None,
    end_ms: Optional[int] = None,
    include_words: bool = True,
) -> dict[str, Any]:
    """
    Hợp nhất 3 lớp: khối phụ đề hiện tại + sóng âm/đạo hàm + mốc từng từ gốc MMS.
    Phát hiện tự động:
    - `silent_blocks`: khối chữ nằm trên vùng sóng phẳng sát noise_floor (nghi ảo giác)
    - `untranscribed_speech`: cụm năng lượng rõ ràng nhưng không có phụ đề che phủ (nghi sót lời)
    - `mid_speech_end`: khối cắt ngang khi năng lượng chưa kịp rơi xuống đáy
    """
    rms = envelope.rms
    hop = float(envelope.hop_sec or 0.010)
    total_ms = int(round(envelope.duration_sec * 1000.0))
    win_s_ms = max(0, int(start_ms or 0))
    win_e_ms = total_ms if end_ms is None else min(total_ms, int(end_ms))
    if win_e_ms <= win_s_ms:
        raise ValueError(f"Khoảng kiểm tra không hợp lệ: [{win_s_ms}..{win_e_ms}]ms (file dài {total_ms}ms).")

    eff_floor, speech_thresh, quiet_thresh, dyn_db = _effective_thresholds(envelope)
    smooth = _smooth_rms(rms)

    # Phân tích vùng nói trên cùng cửa sổ để tìm untranscribed_speech
    ac_overview = analyze_envelope(envelope, start_ms=win_s_ms, end_ms=win_e_ms)

    active_blocks = [
        (i, b) for i, b in enumerate(blocks)
        if not b.is_metadata and b.end_ms > win_s_ms and b.start_ms < win_e_ms
    ]
    non_disabled_spans = [
        (b.start_ms, b.end_ms) for _, b in active_blocks if not b.disabled
    ]

    inspected: list[dict[str, Any]] = []
    silent_blocks: list[dict[str, Any]] = []
    clipped_count = 0
    src_counts = {"mms": 0, "interpolated": 0, "whisper": 0, "unaligned": 0}

    for pos, (idx, b) in enumerate(active_blocks):
        w_src = getattr(b, "words_source", "") if b.words else ""
        if not b.words:
            src_counts["unaligned"] += 1
        elif w_src == "mms":
            src_counts["mms"] += 1
        elif w_src == "interpolated":
            src_counts["interpolated"] += 1
        else:
            src_counts["whisper"] += 1

        bs = max(0, b.start_ms)
        be = min(total_ms, max(bs + 10, b.end_ms))
        i_s = max(0, min(len(rms) - 1, int(round((bs / 1000.0) / hop))))
        i_e = max(i_s + 1, min(len(rms), int(round((be / 1000.0) / hop))))

        b_rms = rms[i_s:i_e]
        b_smooth = smooth[i_s:i_e]
        peak_val = float(np.max(b_rms)) if len(b_rms) else eff_floor
        mean_val = float(np.mean(b_rms)) if len(b_rms) else eff_floor
        peak_db = _to_db_above(peak_val, eff_floor)
        mean_db = _to_db_above(mean_val, eff_floor)

        active_frames = b_smooth >= speech_thresh
        active_ratio = round(float(np.mean(active_frames)), 3) if len(active_frames) else 0.0

        nz = np.flatnonzero(active_frames)
        if len(nz):
            leading_floor_ms = int(round(int(nz[0]) * hop * 1000.0))
            trailing_floor_ms = int(round((len(active_frames) - 1 - int(nz[-1])) * hop * 1000.0))
        else:
            leading_floor_ms = max(0, b.end_ms - b.start_ms)
            trailing_floor_ms = leading_floor_ms

        next_b = active_blocks[pos + 1][1] if pos + 1 < len(active_blocks) else None
        gap_to_next_ms = max(0, next_b.start_ms - b.end_ms) if next_b is not None else None

        # Kiểm tra sườn tắt lời & thung lũng ngay tại đuôi khối
        probe_end_sec = min(
            envelope.duration_sec,
            (b.end_ms + max(120, min(gap_to_next_ms or 300, 400))) / 1000.0,
        )
        end_drop_ratio = round(
            float(AcousticAligner.get_valley_depth_ratio(b.end_ms / 1000.0, probe_end_sec, envelope)), 3
        )
        tail_a = max(0, i_e - int(round(0.10 / hop)))
        tail_b = min(len(smooth), int(round(probe_end_sec / hop)) + 1)
        end_flat_bottom, end_slope = _derivative_valley_check(smooth[tail_a:tail_b], hop)

        flags: list[str] = []
        is_silent = (active_ratio < 0.10 and peak_db < 6.0)
        if is_silent and not b.disabled:
            flags.append("silent_block")
            silent_blocks.append({
                "index": idx,
                "start_ms": b.start_ms,
                "end_ms": b.end_ms,
                "text": b.text,
                "peak_db": peak_db,
                "active_ratio": active_ratio,
            })
        if w_src != "mms":
            flags.append("needs_mms_align")
        if not is_silent and leading_floor_ms >= 250:
            flags.append("leading_silence")
        if not is_silent and trailing_floor_ms >= 300:
            flags.append("trailing_silence")
        if not is_silent and end_drop_ratio < 0.35 and trailing_floor_ms < 40 and (gap_to_next_ms is None or gap_to_next_ms < 80):
            flags.append("mid_speech_end")
            clipped_count += 1

        entry: dict[str, Any] = {
            "index": idx,
            "start_ms": b.start_ms,
            "end_ms": b.end_ms,
            "duration_ms": max(0, b.end_ms - b.start_ms),
            "text": b.text,
            "words_source": w_src,
            "locked": b.locked,
            "disabled": b.disabled,
            "acoustics": {
                "mean_db": mean_db,
                "peak_db": peak_db,
                "active_ratio": active_ratio,
                "leading_floor_ms": leading_floor_ms,
                "trailing_floor_ms": trailing_floor_ms,
                "end_drop_ratio": end_drop_ratio,
                "end_flat_bottom": end_flat_bottom,
                "end_slope": end_slope,
                "gap_to_next_ms": gap_to_next_ms,
                "flags": flags,
            },
        }

        if include_words:
            if b.words:
                bw_list: list[dict[str, Any]] = []
                for wi, w in enumerate(b.words):
                    ws_ms = int(round(w.start * 1000.0))
                    we_ms = int(round(w.end * 1000.0))
                    nxt_ms = int(round(b.words[wi + 1].start * 1000.0)) if wi + 1 < len(b.words) else None
                    g_ms = max(0, nxt_ms - we_ms) if nxt_ms is not None else None
                    w_item: dict[str, Any] = {
                        "start_ms": ws_ms,
                        "end_ms": we_ms,
                        "word": w.word.strip(),
                    }
                    if g_ms is not None and g_ms >= 60:
                        w_item["gap_after_ms"] = g_ms
                        w_item["gap_drop_ratio"] = round(
                            float(AcousticAligner.get_valley_depth_ratio(w.end, b.words[wi + 1].start, envelope)), 3
                        )
                    if getattr(w, "probability", None) is not None:
                        w_item["probability"] = round(float(w.probability), 3)
                    bw_list.append(w_item)
                entry["block_words"] = bw_list
                low_conf = [
                    {"word": w.word.strip(), "start_ms": int(round(w.start * 1000.0)), "probability": round(float(w.probability), 3)}
                    for w in b.words
                    if getattr(w, "probability", None) is not None and float(w.probability) < 0.25
                ]
                if low_conf:
                    entry["low_confidence_words"] = low_conf

            if raw_words:
                pad_s = (b.start_ms - 150) / 1000.0
                pad_e = (b.end_ms + 150) / 1000.0
                ov_raw = [
                    {
                        "start_ms": int(round(w.start * 1000.0)),
                        "end_ms": int(round(w.end * 1000.0)),
                        "word": w.word.strip(),
                    }
                    for w in raw_words
                    if w.end > pad_s and w.start < pad_e
                ]
                entry["raw_mms_words"] = ov_raw

        inspected.append(entry)

    # Tìm vùng có năng lượng giọng nói rõ ràng nhưng không có phụ đề che phủ (missed speech)
    untranscribed: list[dict[str, Any]] = []
    for reg in ac_overview["speech_regions"]:
        rs, re_ = reg["start_ms"], reg["end_ms"]
        dur = re_ - rs
        if dur < 250 or reg["peak_db"] < 8.0:
            continue
        # Hợp các khoảng chồng lấn để tránh đếm trùng khi 2 block giao nhau
        ov_spans = sorted((max(rs, bs), min(re_, be)) for bs, be in non_disabled_spans if min(re_, be) > max(rs, bs))
        covered = 0
        cur_s, cur_e = -1, -1
        for os_ms, oe_ms in ov_spans:
            if os_ms <= cur_e:
                cur_e = max(cur_e, oe_ms)
            else:
                if cur_e > cur_s:
                    covered += cur_e - cur_s
                cur_s, cur_e = os_ms, oe_ms
        if cur_e > cur_s:
            covered += cur_e - cur_s
        cov_ratio = covered / max(1, dur)
        if cov_ratio < 0.30:
            raw_in_span = [
                w.word.strip()
                for w in raw_words
                if (w.end * 1000.0) > rs and (w.start * 1000.0) < re_
            ] if raw_words else []
            untranscribed.append({
                "start_ms": rs,
                "end_ms": re_,
                "duration_ms": dur,
                "peak_db": reg["peak_db"],
                "mean_db": reg["mean_db"],
                "uncovered_ratio": round(1.0 - cov_ratio, 3),
                **({"raw_words_in_span": raw_in_span} if raw_in_span else {}),
            })

    return {
        "duration_ms": total_ms,
        "range_ms": [win_s_ms, win_e_ms],
        "noise_floor_rms": round(eff_floor, 5),
        "dynamic_range_db": round(dyn_db, 2),
        "raw_words_cached": bool(len(raw_words) > 0),
        "raw_words_source": raw_words_source,
        "raw_mms_ranges_ms": [[int(round(a * 1000.0)), int(round(b * 1000.0))] for a, b in raw_mms_ranges],
        "summary": {
            "blocks_inspected": len(inspected),
            "mms_blocks": src_counts["mms"],
            "interpolated_blocks": src_counts["interpolated"],
            "whisper_blocks": src_counts["whisper"],
            "unaligned_blocks": src_counts["unaligned"],
            "silent_blocks_count": len(silent_blocks),
            "untranscribed_speech_count": len(untranscribed),
            "clipped_boundary_blocks_count": clipped_count,
        },
        "silent_blocks": silent_blocks,
        "untranscribed_speech": untranscribed,
        "blocks": inspected,
    }


def load_envelope_for_file(audio_path: str) -> AcousticEnvelope:
    """Lấy AcousticEnvelope từ LRU cache dùng chung của media_io (tính trực tiếp trên PCM int16)."""
    from src.audio import media_io

    env = media_io.get_envelope(audio_path)
    if env is None:
        raise RuntimeError(f"Không dựng được đường bao năng lượng từ tệp: {audio_path}")
    return env
