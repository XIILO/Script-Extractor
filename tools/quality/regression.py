# -*- coding: utf-8 -*-
"""
Chụp / so sánh kết quả các hàm thuần để phát hiện hồi quy khi refactor.

Dùng:
    .venv\\Scripts\\python.exe tools\\quality\\regression.py --record   # chụp baseline (chỉ khi CỐ Ý đổi hành vi)
    .venv\\Scripts\\python.exe tools\\quality\\regression.py            # so sánh, exit 1 nếu khác

Vì sao cần: các hàm này đã được tinh chỉnh bằng tay với nhiều ngưỡng đo trên clip thật và không có test đơn vị nào
bao. Fixture cố định dưới đây buộc mọi thay đổi cấu trúc phải chứng minh không đổi kết quả.
"""
from __future__ import annotations

import json
import io
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from src.core.types import ProcessingOptions, TranscriptionSegment, Word  # noqa: E402
from src.processors.acoustic_aligner import block_tokens  # noqa: E402
from src.processors.chunk_builder import ChunkBuilder  # noqa: E402
from src.processors.subtitle_formatter import SubtitleFormatter  # noqa: E402
from src.services.autoedit.timeline_engine import LocalCutProcessor  # noqa: E402

BASELINE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "regression")


# ----------------------------------------------------------------------
# Fixture: chunk_builder
# ----------------------------------------------------------------------
def _seg(text: str, start: float, end: float, with_words: bool = True) -> TranscriptionSegment:
    tokens = text.split()
    words = None
    if with_words and tokens:
        step = (end - start) / len(tokens)
        words = [Word(start=round(start + i * step, 3), end=round(start + (i + 1) * step, 3), word=token)
                 for i, token in enumerate(tokens)]
    return TranscriptionSegment(start=start, end=end, text=text, words=words)


def case_chunk_builder():
    """3 đoạn: có dấu câu, ngắt giữa cụm, và 1 đoạn không có word timing (nhánh dự phòng của chunker)."""
    frames = [
        _seg("Chào các bạn nhỏ, hôm nay chúng ta cùng xếp ba lô nhé.", 0.0, 4.2),
        _seg("Bên trong có một quyển vở và một cây thước.", 4.6, 8.0),
        _seg("Đoạn này không có mốc từng từ nên chunker phải tự chia theo độ dài.", 8.4, 12.0, with_words=False),
    ]
    d = ProcessingOptions()
    return list(ChunkBuilder().build(
        segments=frames,
        max_words=d.max_words,
        max_lines=d.max_lines,
        language="vi",
        mode=d.break_mode,
        time_offset=0.0,
        min_pause_duration=d.line_break_pause_duration_ms / 1000.0,
        use_punctuation_break=d.natural_break_use_punctuation,
        capitalize_first_letter=d.capitalize_first_letter,
        capitalize_each_word=d.capitalize_each_word,
        uppercase_all=d.uppercase_all,
        timestamp_offset_start=d.timestamp_offset_start,
        timestamp_offset_end=d.timestamp_offset_end,
        audio_source=None,
        is_forced_aligned=False,
    ))


# ----------------------------------------------------------------------
# Fixture: LocalCutProcessor.calculate_segments (toạ độ tính bằng frame)
# ----------------------------------------------------------------------
_CUT_FPS = 30
_CUT_FRAMES = 60 * _CUT_FPS  # video 60 giây


def _subs() -> list[dict]:
    return [
        {"id": 1, "start": 15, "end": 90, "text": "Xin chào các bạn"},
        {"id": 2, "start": 95, "end": 170, "text": "Hôm nay chúng ta"},
        {"id": 3, "start": 400, "end": 470, "text": "Cùng xem nhé"},
        {"id": 4, "start": _CUT_FRAMES - 5, "end": _CUT_FRAMES, "text": "Sát biên"},
        {"id": 5, "start": _CUT_FRAMES, "end": _CUT_FRAMES + 10, "text": "Ngoài video"},
    ]


def _cut(name: str, subs: list[dict], **kwargs) -> tuple[str, object]:
    cuts, mapping, metrics = LocalCutProcessor.calculate_segments(
        subs, _CUT_FRAMES, _CUT_FPS, **kwargs)
    return name, {"cuts": cuts, "mapping": mapping, "metrics": metrics}


def case_cut_segments() -> dict:
    """Các nhánh: tắt cắt, kịch bản rỗng, cắt cơ bản, xoá khoảng lặng có pad."""
    cases = [
        _cut("cut_off", _subs(), enable_cut=False),
        _cut("cut_empty", [], enable_cut=True),
        _cut("cut_basic", _subs(), enable_cut=True),
        _cut("cut_silence", _subs(), enable_cut=True, remove_silence=True,
             pad_in_sec=0.1, pad_out_sec=0.2, cut_pacing_mode="fixed", cut_pacing_exact=3),
    ]
    return dict(cases)


def case_srt_roundtrip() -> dict:
    """Xuất SRT rồi đọc lại: bỏ khối rỗng/metadata, qua mốc 1 giờ, dấu tiếng Việt."""
    chunks = [
        {"start": 0.0, "end": 1.9, "text": "Chào các bạn nhé!"},
        {"start": 1.9, "end": 4.5, "text": "Hôm nay chúng ta cùng xếp ba lô."},
        {"start": 3725.067, "end": 3727.5, "text": "Qua mốc một giờ."},
        {"start": 5.0, "end": 6.0, "text": "   "},
        {"start": 7.0, "end": 8.0, "text": "dòng metadata", "metadata_block": True},
    ]
    buf = io.StringIO()
    SubtitleFormatter.to_srt(buf, chunks)
    srt = buf.getvalue()
    return {"srt": srt, "parsed": SubtitleFormatter.parse_srt(srt)}


def case_tokenize() -> list:
    """Tách token: tiếng Việt có dấu câu, CJK không dấu cách, câu trộn, chuỗi rỗng."""
    samples = [
        "Chào các bạn, hôm nay trời đẹp quá!",
        "今天天气很好。我们出去走走。",
        "Video này dùng iPhone 15 Pro Max, giá 30 triệu.",
        "",
        "   ",
    ]
    return [{"text": s, "tokens": block_tokens(s)} for s in samples]


CASES = {
    "chunk_builder": case_chunk_builder,
    "cut_segments": case_cut_segments,
    "srt_roundtrip": case_srt_roundtrip,
    "tokenize": case_tokenize,
}



def _normalize(obj) -> str:
    def default(value):
        if hasattr(value, "start") and hasattr(value, "end") and hasattr(value, "word"):
            return {"start": value.start, "end": value.end, "word": value.word}
        return str(value)

    return json.dumps(obj, ensure_ascii=False, indent=1, sort_keys=True, default=default)


def main(argv: list[str]) -> int:
    try:  # console Windows mặc định cp1252, in tiếng Việt sẽ crash
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    os.makedirs(BASELINE_DIR, exist_ok=True)
    record = "--record" in argv
    failed = 0

    for name, case in CASES.items():
        path = os.path.join(BASELINE_DIR, f"{name}.json")
        current = _normalize(case())

        if record:
            with open(path, "w", encoding="utf-8", newline="\n") as f:
                f.write(current + "\n")
            print(f"Đã chụp baseline: {path}")
            continue

        if not os.path.isfile(path):
            print(f"Chưa có baseline ({path}). Chạy lại với --record.")
            return 2

        with open(path, encoding="utf-8") as f:
            expected = f.read().rstrip("\n")

        if current == expected:
            print(f"OK: {name} giống baseline.")
            continue

        import difflib
        failed += 1
        print(f"HỒI QUY: {name} khác baseline.")
        for line in list(difflib.unified_diff(expected.splitlines(), current.splitlines(),
                                              fromfile="baseline", tofile="hiện tại", lineterm=""))[:60]:
            print(line)

    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
