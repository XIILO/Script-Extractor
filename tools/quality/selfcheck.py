# -*- coding: utf-8 -*-
"""
Kiểm tra nhanh các bất biến thuần (không cần model/audio/GPU). Chạy sau mỗi lần sửa phần lõi:

    .venv\\Scripts\\python.exe tools\\quality\\selfcheck.py

Khác với tools\\quality\\regression.py (so snapshot đầu ra), file này khẳng định các quy tắc đã từng bị lệch giữa
menu và handler, và các bất biến của kho cache.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import threading

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from src.core.cache_store import write_json_atomic  # noqa: E402
from src.core.types import ProcessingOptions, TranscriptionSegment, Word  # noqa: E402
from src.processors.chunk_builder import ChunkBuilder  # noqa: E402
from src.processors.text_sanitizer import TextSanitizer  # noqa: E402
from src.services.timeline_mapping import video_export_spans  # noqa: E402

_fail = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global _fail
    if not ok:
        _fail += 1
    print(("OK   " if ok else "FAIL ") + name + (f"  [{detail}]" if detail and not ok else ""))


def _clip(path: str, start: int, end: int, *, video: bool = True, disabled: bool = False,
          in_ms: int = 0, speed: float = 1.0) -> dict:
    return {"path": path, "start_ms": start, "end_ms": end, "has_video": video,
            "disabled": disabled, "in_ms": in_ms, "speed": speed}


def test_video_spans() -> None:
    # Vùng chạm 1 clip video + 1 clip audio-only: chỉ còn 1 đoạn video (trước đây menu bật nhưng handler từ chối)
    clips = [_clip("a.mp4", 0, 10_000), _clip("b.wav", 0, 10_000, video=False)]
    check("video_spans: audio-only cùng vùng không tính", len(video_export_spans(clips, 0, 10_000)) == 1)

    # 2 clip liên kết V1+A1 cùng media, cùng đoạn: khử trùng còn 1 (trước đây menu tắt)
    clips = [_clip("a.mp4", 0, 10_000), _clip("a.mp4", 0, 10_000)]
    check("video_spans: V1+A1 liên kết khử trùng", len(video_export_spans(clips, 0, 10_000)) == 1)

    # 2 video khác nhau trong vùng: không ghép SRT được
    clips = [_clip("a.mp4", 0, 10_000), _clip("b.mp4", 10_000, 20_000)]
    check("video_spans: 2 video khác nhau = 2", len(video_export_spans(clips, 0, 20_000)) == 2)

    # Vùng nằm ngoài mọi clip
    check("video_spans: ngoài vùng = 0", len(video_export_spans(clips, 30_000, 40_000)) == 0)

    # Clip bị tắt không được tính
    check("video_spans: clip disabled bị loại",
          len(video_export_spans([_clip("a.mp4", 0, 10_000, disabled=True)], 0, 10_000)) == 0)

    # Trim + tốc độ: giờ media = in_ms + (g - start) * speed
    span = video_export_spans([_clip("a.mp4", 0, 10_000, in_ms=5_000, speed=2.0)], 0, 5_000)[0]
    check("video_spans: trim+tốc độ quy đổi đúng", span[1:] == (5_000, 15_000), str(span))

    # Không có range (xuất cả clip)
    check("video_spans: không range = cả clip",
          len(video_export_spans([_clip("a.mp4", 0, 10_000)], None, None)) == 1)


def test_hallucination_gate() -> None:
    """Cổng ảo giác không được xoá trắng segment dài (mất 30-60 giây phụ đề một cách im lặng)."""
    d = ProcessingOptions()

    def chunks_of(text: str, dur: float = 30.0) -> list:
        toks = text.split()
        step = dur / max(1, len(toks))
        words = [Word(start=round(i * step, 3), end=round((i + 1) * step, 3), word=t) for i, t in enumerate(toks)]
        return list(ChunkBuilder().build(
            segments=[TranscriptionSegment(start=0.0, end=dur, text=text, words=words)],
            max_words=d.max_words, max_lines=d.max_lines, language="vi", mode=d.break_mode,
            time_offset=0.0, min_pause_duration=0.05, use_punctuation_break=True,
            capitalize_first_letter=False, capitalize_each_word=False, uppercase_all=False,
            timestamp_offset_start=0.0, timestamp_offset_end=0.0, audio_source=None, is_forced_aligned=False))

    pool = "hôm nay chúng ta sẽ nói về cách dựng một video ngắn".split()
    long_text = " ".join((pool * 9)[:90])
    check("gate: segment 90 từ bị cờ vẫn giữ được khối",
          TextSanitizer.is_hallucination(long_text) and len(chunks_of(long_text)) > 0,
          f"hallu={TextSanitizer.is_hallucination(long_text)}")

    short_loop = "no no no no no"
    check("gate: vòng lặp ngắn vẫn bị loại",
          TextSanitizer.is_hallucination(short_loop) and len(chunks_of(short_loop, 5.0)) == 0)


def test_chunk_timing_invariants() -> None:
    """CPS guard được phép nới end, nhưng không được làm khối chồng lên nhau hay đảo thứ tự."""
    d = ProcessingOptions()
    pool = "hôm nay chúng ta sẽ nói về cách dựng video ngắn có phụ đề đẹp đồng bộ âm thanh".split()
    toks: list[str] = []
    i = 0
    while len(toks) < 60:
        toks.append(pool[i % len(pool)])
        i += 1
        if i % 7 == 0:
            toks.append(",")
    text = " ".join(toks)
    step = 0.15  # 60 từ nối liền nhau, không khoảng lặng: trường hợp dày nhất cho CPS guard
    words = [Word(start=round(k * step, 3), end=round((k + 1) * step, 3), word=t) for k, t in enumerate(toks)]
    chunks = list(ChunkBuilder().build(
        segments=[TranscriptionSegment(start=0.0, end=len(toks) * step, text=text, words=words)],
        max_words=d.max_words, max_lines=d.max_lines, language="vi", mode="natural", time_offset=0.0,
        min_pause_duration=0.05, use_punctuation_break=True, capitalize_first_letter=False,
        capitalize_each_word=False, uppercase_all=False, timestamp_offset_start=0.0,
        timestamp_offset_end=0.0, audio_source=None, is_forced_aligned=False))

    check("timing: end > start", all(c["end"] > c["start"] for c in chunks))
    check("timing: không chồng lấn",
          all(chunks[k]["end"] <= chunks[k + 1]["start"] + 1e-6 for k in range(len(chunks) - 1)))
    check("timing: thứ tự tăng",
          all(chunks[k]["start"] <= chunks[k + 1]["start"] for k in range(len(chunks) - 1)))


def test_timestamp_offsets() -> None:
    """Dời điểm đầu/cuối phải cộng đúng vào mọi khối, không làm hỏng thứ tự."""
    d = ProcessingOptions()
    text = "hôm nay chúng ta sẽ nói về cách dựng video ngắn, có phụ đề đẹp và đồng bộ âm thanh"
    toks = text.split()
    step = 2.0 / len(toks)
    words = [Word(start=round(10 + k * step, 3), end=round(10 + (k + 1) * step, 3), word=t)
             for k, t in enumerate(toks)]

    def build(**extra):
        return list(ChunkBuilder().build(
            segments=[TranscriptionSegment(start=10.0, end=12.0, text=text, words=words)],
            max_words=d.max_words, max_lines=d.max_lines, language="vi", mode="natural", time_offset=0.0,
            min_pause_duration=0.05, use_punctuation_break=True, capitalize_first_letter=False,
            capitalize_each_word=False, uppercase_all=False, audio_source=None, is_forced_aligned=False,
            **extra))

    base = build()
    shifted = build(timestamp_offset_start=0.2, timestamp_offset_end=-0.1)
    check("offset: dời điểm đầu +0.2s", abs((shifted[0]["start"] - base[0]["start"]) - 0.2) < 1e-6)
    check("offset: dời điểm cuối -0.1s", abs((shifted[-1]["end"] - base[-1]["end"]) + 0.1) < 1e-6)


def test_snap_modes() -> None:
    """Snap phải nối đúng mép theo kiểu cấu hình và tôn trọng ngưỡng/khoá."""
    import dataclasses
    from src.core.types import SubtitleBlock
    from src.services.subtitle_document_service import SubtitleDocumentService

    def pair(gap_ms: int, locked: bool = False):
        a = SubtitleBlock.from_seconds(0.0, 1.0, "A")
        b = SubtitleBlock.from_seconds((1000 + gap_ms) / 1000.0, (1000 + gap_ms + 600) / 1000.0, "B")
        return [dataclasses.replace(a, locked=True) if locked else a, b]

    out, n = SubtitleDocumentService.snap_adjacent_blocks(pair(400), mode="out")
    check("snap out: kéo đuôi khối trước", n == 1 and out[0].end_ms == out[1].start_ms == 1400)

    out, n = SubtitleDocumentService.snap_adjacent_blocks(pair(400), mode="in")
    check("snap in: kéo đầu khối sau", n == 1 and out[0].end_ms == out[1].start_ms == 1000)

    out, n = SubtitleDocumentService.snap_adjacent_blocks(pair(400), mode="center")
    check("snap center: chia đôi khoảng hở", n == 1 and out[0].end_ms == out[1].start_ms == 1200)

    out, n = SubtitleDocumentService.snap_adjacent_blocks(pair(900), mode="center")
    check("snap: quá ngưỡng thì giữ nguyên", n == 0)

    out, n = SubtitleDocumentService.snap_adjacent_blocks(pair(400, locked=True), mode="out")
    check("snap: khối khoá không bị đụng", n == 0)


def test_cache() -> None:
    d = tempfile.mkdtemp(prefix="stt_selfcheck_")
    try:
        p = os.path.join(d, "x.json")
        check("write_json: thành công trả None", write_json_atomic(p, {"a": 1, "việt": "ổn"}) is None)
        check("write_json: nội dung đúng",
              json.load(open(p, encoding="utf-8")) == {"a": 1, "việt": "ổn"})

        # Lỗi phải trả về chuỗi (để log kèm ngữ cảnh), không im lặng
        blocker = os.path.join(d, "blocker")
        open(blocker, "w").close()
        err = write_json_atomic(os.path.join(blocker, "y.json"), {"a": 1})
        check("write_json: lỗi trả chuỗi", bool(err), str(err))

        # 2 luồng ghi cùng key: tệp cuối phải là JSON hợp lệ (không bị trộn)
        target = os.path.join(d, "race.json")
        def writer(base: int) -> None:
            for i in range(40):
                write_json_atomic(target, {"n": base + i})
        ts = [threading.Thread(target=writer, args=(base,)) for base in (0, 1000)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        check("write_json: 2 luồng cùng key vẫn hợp lệ", isinstance(json.load(open(target, encoding="utf-8"))["n"], int))
    finally:
        shutil.rmtree(d, ignore_errors=True)


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    test_video_spans()
    test_hallucination_gate()
    test_chunk_timing_invariants()
    test_timestamp_offsets()
    test_snap_modes()
    test_cache()
    print()
    print("TẤT CẢ OK" if _fail == 0 else f"CÓ {_fail} KIỂM TRA THẤT BẠI")
    return 0 if _fail == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
