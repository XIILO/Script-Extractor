# -*- coding: utf-8 -*-
"""
Chụp / so sánh kết quả pipeline để phát hiện hồi quy khi refactor.

Dùng:
    .venv\\Scripts\\python.exe tools\\regression.py --record   # chụp baseline (làm 1 lần, hoặc khi cố ý đổi hành vi)
    .venv\\Scripts\\python.exe tools\\regression.py            # so sánh với baseline, exit 1 nếu khác

Vì sao cần: chunk_builder và các processor đã được tinh chỉnh bằng tay với nhiều ngưỡng đo trên clip thật, không có
test đơn vị nào bao. Fixture dưới đây cố định đầu vào để mọi thay đổi cấu trúc đều phải chứng minh không đổi kết quả.
"""
from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.core.types import ProcessingOptions, TranscriptionSegment, Word  # noqa: E402
from src.processors.chunk_builder import ChunkBuilder  # noqa: E402

BASELINE_NAME = "chunk_builder.json"
BASELINE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "regression")


def _seg(text: str, start: float, end: float, with_words: bool = True) -> TranscriptionSegment:
    tokens = text.split()
    words = None
    if with_words and tokens:
        step = (end - start) / len(tokens)
        words = [Word(start=round(start + i * step, 3), end=round(start + (i + 1) * step, 3), word=token)
                 for i, token in enumerate(tokens)]
    return TranscriptionSegment(start=start, end=end, text=text, words=words)


def _fixture() -> list[TranscriptionSegment]:
    """3 đoạn: có dấu câu, ngắt giữa cụm, và 1 đoạn không có word timing (nhánh dự phòng của chunker)."""
    return [
        _seg("Chào các bạn nhỏ, hôm nay chúng ta cùng xếp ba lô nhé.", 0.0, 4.2),
        _seg("Bên trong có một quyển vở và một cây thước.", 4.6, 8.0),
        _seg("Đoạn này không có mốc từng từ nên chunker phải tự chia theo độ dài.", 8.4, 12.0, with_words=False),
    ]


def _build_chunks() -> list[dict]:
    d = ProcessingOptions()
    # build() là generator: phải vật chất hoá thành list mới so sánh được
    return list(ChunkBuilder().build(
        segments=_fixture(),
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


def _normalize(chunks: list[dict]) -> str:
    def default(obj):
        if hasattr(obj, "start") and hasattr(obj, "end") and hasattr(obj, "word"):
            return {"start": obj.start, "end": obj.end, "word": obj.word}
        return str(obj)

    return json.dumps(chunks, ensure_ascii=False, indent=1, sort_keys=True, default=default)


def main(argv: list[str]) -> int:
    try:  # console Windows mặc định cp1252, in tiếng Việt sẽ crash
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    os.makedirs(BASELINE_DIR, exist_ok=True)
    path = os.path.join(BASELINE_DIR, BASELINE_NAME)
    current = _normalize(_build_chunks())

    if "--record" in argv:
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(current + "\n")
        print(f"Đã chụp baseline: {path}")
        return 0

    if not os.path.isfile(path):
        print(f"Chưa có baseline ({path}). Chạy lại với --record.")
        return 2

    with open(path, encoding="utf-8") as f:
        expected = f.read().rstrip("\n")

    if current == expected:
        print("OK: chunk_builder cho kết quả giống baseline.")
        return 0

    import difflib
    print("HỒI QUY: chunk_builder cho kết quả khác baseline.")
    for line in list(difflib.unified_diff(expected.splitlines(), current.splitlines(),
                                          fromfile="baseline", tofile="hiện tại", lineterm=""))[:60]:
        print(line)
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
