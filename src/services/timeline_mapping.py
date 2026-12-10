# -*- coding: utf-8 -*-
"""
Quy đổi giờ timeline <-> giờ của media trong clip, và lập danh sách việc cho các thao tác theo vùng trên timeline
(tạo phụ đề vùng In/Out, vùng ngôn ngữ đã đánh dấu, xuất media theo vùng).

Không phụ thuộc Qt: GUI (AppWindow) và CLI (cli_anything) dùng chung một công thức. Trước đây công thức nằm rải trong
main_window và bị chép sang CLI, sửa một chỗ là lệch chỗ kia.

Quy ước clip (dict của Sequence): start_ms/end_ms = vị trí trên timeline; in_ms = mép đầu đã trim (giờ của media);
tốc độ lấy qua clip_speed(). Giờ timeline t ứng với giờ media: in_ms + (t - start_ms) * speed.
"""
from __future__ import annotations

from typing import Callable, Iterable, Optional

from src.core.sequence import clip_speed, media_key

# Ngữ cảnh mỗi bên khi nhận dạng 1 vùng (In/Out, vùng ngôn ngữ): Whisper nghe vài giây sát vùng thì thiếu ngữ cảnh
# và bịa câu; đệm ±10s đo trên clip PV đúng 10/10 (xem SubtitleService._transcribe_keep)
REGION_CONTEXT_MS = 10_000

MEDIA_EXPORT_MODES = ("media_copy", "video_only", "audio_copy", "audio_wav", "audio_mp3")


def _clip_in(clip: dict) -> int:
    return int(clip.get("in_ms", 0) or 0)


def timeline_to_media_ms(clip: dict, t_ms: float) -> int:
    """Giờ timeline -> giờ của media trong clip (cộng bù in_ms nếu clip đã bị trim mép đầu, nhân tốc độ)."""
    return _clip_in(clip) + int(round((t_ms - int(clip["start_ms"])) * clip_speed(clip)))


def media_to_timeline_ms(clip: dict, m_ms: float) -> float:
    """Giờ của media trong clip -> giờ timeline."""
    return int(clip["start_ms"]) + (m_ms - _clip_in(clip)) / clip_speed(clip)


def region_job(clip: dict, g1: float, g2: float, lang: Optional[str] = None) -> dict:
    """Việc nhận dạng cho đoạn timeline [g1, g2) của 1 clip: s/e là giờ media, g1/g2 giờ timeline."""
    speed = clip_speed(clip)
    s = max(0, timeline_to_media_ms(clip, g1))
    return {"path": clip["path"], "lang": lang, "s": s, "e": int(round(s + (g2 - g1) * speed)),
            "g1": int(g1), "g2": int(g2), "speed": speed}


def in_out_region_jobs(
    clips: Iterable[dict],
    in_ms: int,
    out_ms: int,
    regions_provider: Optional[Callable[[str], list]] = None,
    clip_lang_provider: Optional[Callable[[str], Optional[str]]] = None,
) -> list[dict]:
    """
    Tạo phụ đề > Vùng In/Out: mỗi clip (đang bật) chạm vùng thành việc nhận dạng.
    Nếu clip có đánh dấu vùng ngôn ngữ (regions_provider) giao với [in_ms, out_ms) thì tách theo đúng
    ngôn ngữ đã đánh dấu; phần chưa đánh dấu dùng ngôn ngữ riêng của clip (clip_lang_provider) hoặc Cài đặt (None).
    """
    jobs = []
    for c in clips:
        if c.get("disabled", False):
            continue
        g1, g2 = max(in_ms, c["start_ms"]), min(out_ms, c["end_ms"])
        if g2 <= g1:
            continue
        default_lang = clip_lang_provider(c["path"]) if clip_lang_provider else None
        raw_regions = (regions_provider(c["path"]) if regions_provider else None) or []
        if not raw_regions:
            jobs.append(region_job(c, g1, g2, lang=default_lang))
            continue

        # Quy vùng ngôn ngữ (giờ media) sang giờ timeline rồi giao với [g1, g2)
        marked: list[tuple[int, int, str]] = []
        for rs_ms, re_ms, r_lang in sorted((int(r[0]), int(r[1]), r[2]) for r in raw_regions):
            if not r_lang:
                continue
            rg1 = max(g1, int(round(media_to_timeline_ms(c, rs_ms))))
            rg2 = min(g2, int(round(media_to_timeline_ms(c, re_ms))))
            if rg2 - rg1 >= 300:
                marked.append((rg1, rg2, r_lang))

        if not marked:
            jobs.append(region_job(c, g1, g2, lang=default_lang))
            continue

        cursor = g1
        for rg1, rg2, r_lang in sorted(marked, key=lambda x: x[0]):
            rg1 = max(cursor, rg1)
            if rg2 <= rg1:
                continue
            if rg1 - cursor >= 300:
                jobs.append(region_job(c, cursor, rg1, lang=default_lang))
            jobs.append(region_job(c, rg1, rg2, lang=r_lang))
            cursor = rg2
        if g2 - cursor >= 300:
            jobs.append(region_job(c, cursor, g2, lang=default_lang))
    return jobs


def language_region_jobs(clip: dict, regions: Iterable[tuple], only_lang: Optional[str] = None) -> list[dict]:
    """Vùng ngôn ngữ đã đánh dấu (giờ media) của 1 clip -> việc nhận dạng, cắt theo phần clip đang nằm trên timeline."""
    if clip.get("disabled", False):
        return []
    clip_in = _clip_in(clip)
    jobs = []
    for s_ms, e_ms, lang in regions:
        if only_lang and lang != only_lang:
            continue
        if e_ms <= clip_in:
            continue
        g1 = max(clip["start_ms"], media_to_timeline_ms(clip, s_ms))
        g2 = min(clip["end_ms"], media_to_timeline_ms(clip, e_ms))
        if g2 > g1:
            jobs.append(region_job(clip, g1, g2, lang))
    return jobs


def context_window(s_ms: int, e_ms: int, total_ms: int, context_ms: int = REGION_CONTEXT_MS) -> tuple[int, int]:
    """Đoạn cắt kèm ngữ cảnh hai bên; sát đầu/cuối media thì bù phần bị cụt sang bên kia để tổng ngữ cảnh vẫn ~2x."""
    ps, pe = max(0, s_ms - context_ms), min(total_ms, e_ms + context_ms)
    ps, pe = max(0, ps - (context_ms - (pe - e_ms))), min(total_ms, pe + (context_ms - (s_ms - ps)))
    return ps, pe


def region_result_to_timeline(job: dict, start_ms: float, end_ms: float) -> tuple[float, float]:
    """Giờ trong đoạn cắt (gồm ngữ cảnh phía trước dài job['lead']) -> giờ timeline, kẹp trong vùng [g1, g2]."""
    g1, g2, lead, speed = job["g1"], job["g2"], job["lead"], job["speed"]
    s = max(g1, min(g2, g1 + (start_ms - lead) / speed))
    e = max(g1, min(g2, g1 + (end_ms - lead) / speed))
    return s, e


def media_export_jobs(
    clips: Iterable[dict],
    mode: str,
    in_ms: Optional[int],
    out_ms: Optional[int],
    resolve_path: Callable[[str], Optional[str]],
    probe: Callable[[str], dict],
) -> tuple[list[dict], int, bool]:
    """
    Xuất media theo vùng (Timeline > Xuất): mỗi đoạn media cần cắt, đã quy về giờ media.
    Bỏ clip tắt; khử trùng clip V1+A1 liên kết (cùng media, cùng đoạn); bỏ clip không có luồng cần xuất.
    Trả về (jobs, số clip tắt bị bỏ, có clip đổi tốc độ). Mỗi job: path, name, s, e (giờ media), g1, g2 (giờ
    timeline), c_start, clip_in, speed, probe, clip (dict gốc, để tra track/mute/ẩn khi gộp). Stream copy không áp tốc độ nên có clip đổi tốc độ là kết quả lệch.
    """
    has_range = in_ms is not None and out_ms is not None
    jobs: list[dict] = []
    seen_ranges: set[tuple[str, int, int]] = set()
    seen_clip_ids: set[int] = set()
    skipped_disabled = 0
    has_speed_change = False
    for c in clips:
        if id(c) in seen_clip_ids:
            continue
        seen_clip_ids.add(id(c))
        if c.get("disabled", False):
            skipped_disabled += 1
            continue
        c_start, c_end = int(c.get("start_ms", 0)), int(c.get("end_ms", 0))
        g1, g2 = (max(in_ms, c_start), min(out_ms, c_end)) if has_range else (c_start, c_end)
        if g2 <= g1:
            continue
        src = resolve_path(c.get("path"))
        if not src:
            continue
        sp = clip_speed(c)
        if abs(sp - 1.0) > 1e-3:
            has_speed_change = True
        clip_in = _clip_in(c)
        s_ms = max(0, clip_in + int(round((g1 - c_start) * sp)))
        e_ms = max(s_ms + 1, clip_in + int(round((g2 - c_start) * sp)))
        media_dur = int(c.get("media_dur_ms", 0) or 0)
        if media_dur > 0:
            e_ms = min(e_ms, media_dur)
            if e_ms <= s_ms:
                continue
        key = (media_key(src), s_ms, e_ms)
        if key in seen_ranges:
            continue
        seen_ranges.add(key)
        info = probe(src) or {}
        if info.get("duration_ms", 0) > 0:
            e_ms = min(e_ms, int(info["duration_ms"]))
            if e_ms <= s_ms:
                continue
        if mode == "video_only" and not info.get("has_video"):
            continue
        if mode in ("audio_copy", "audio_wav", "audio_mp3") and not info.get("has_audio"):
            continue
        jobs.append({"path": src, "name": c.get("name") or src.replace("\\", "/").rsplit("/", 1)[-1],
                     "s": s_ms, "e": e_ms, "g1": int(g1), "g2": int(g2), "c_start": c_start, "clip_in": clip_in,
                     "speed": sp, "probe": info, "clip": c})
    return jobs, skipped_disabled, has_speed_change


def video_export_spans(clips: Iterable[dict], in_ms: Optional[int], out_ms: Optional[int]) -> list[tuple[str, int, int]]:
    """
    Các đoạn media CÓ video cần cắt cho vùng [in,out) (None,None = cả clip), đã khử trùng clip V1+A1 liên kết.

    Dùng chung cho menu ("Xuất toàn bộ: Video + SRT") và handler xuất. Trước đây menu đếm theo id() của clip còn
    handler đếm job sau khử trùng, nên có vùng menu bật mà handler từ chối (vùng chạm thêm clip audio-only) và
    ngược lại (2 clip liên kết cùng media thì handler gộp còn menu tắt).
    """
    has_range = in_ms is not None and out_ms is not None
    spans: list[tuple[str, int, int]] = []
    seen: set[tuple[str, int, int]] = set()
    seen_clip_ids: set[int] = set()
    for c in clips:
        if id(c) in seen_clip_ids:
            continue
        seen_clip_ids.add(id(c))
        if c.get("disabled", False) or not c.get("has_video"):
            continue
        c_start, c_end = int(c.get("start_ms", 0)), int(c.get("end_ms", 0))
        g1, g2 = (max(in_ms, c_start), min(out_ms, c_end)) if has_range else (c_start, c_end)
        if g2 <= g1:
            continue
        sp = clip_speed(c)
        clip_in = _clip_in(c)
        s_ms = max(0, clip_in + int(round((g1 - c_start) * sp)))
        e_ms = max(s_ms + 1, clip_in + int(round((g2 - c_start) * sp)))
        key = (media_key(c.get("path") or ""), s_ms, e_ms)
        if key in seen:
            continue
        seen.add(key)
        spans.append(key)
    return spans
