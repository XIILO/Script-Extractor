# -*- coding: utf-8 -*-
"""Harness đo phần chunking của Script Extractor Studio (lặp chunk_builder / cut_segments / srt / tokenize).

Vì sao nằm ở gốc repo: `fast-anything scan/port/verify/bench` kiểm tra "import được không" với cwd là
thư mục chứa file script, nên script phải ở gốc mới import được `src/...` (đặt trong `.fast/` hay
`tools/` sẽ bị đánh dấu "can't be imported from the app's folder" và mọi hàm bị loại).

Dùng:
    .venv\\Scripts\\python.exe bench_chunk_builder.py
    fast-anything scan  -- .venv\\Scripts\\python.exe bench_chunk_builder.py
    fast-anything bench
    fast-anything check --runs 5 --max-slowdown 3
"""
from __future__ import annotations

import io
import time

from src.core.types import ProcessingOptions, TranscriptionSegment, Word
from src.processors.acoustic_aligner import block_tokens
from src.processors.chunk_builder import ChunkBuilder
from src.processors.subtitle_formatter import SubtitleFormatter
from src.services.autoedit.timeline_engine import LocalCutProcessor

_SENTENCES = [
    "Chào các bạn nhỏ, hôm nay chúng ta cùng xếp ba lô nhé.",
    "Bên trong có một quyển vở và một cây thước.",
    "Video này dùng iPhone 15 Pro Max, giá 30 triệu đồng.",
    "今天天气很好。我们出去走走。",
    "Đoạn này không có mốc từng từ nên chunker phải tự chia theo độ dài.",
]


def make_segments(count: int) -> list[TranscriptionSegment]:
    segs: list[TranscriptionSegment] = []
    t = 0.0
    for i in range(count):
        text = _SENTENCES[i % len(_SENTENCES)]
        dur = 3.2 + (i % 5) * 0.4
        tokens = text.split()
        if i % 7 == 0:  # nhánh dự phòng: không có word timing
            words = None
        else:
            step = dur / len(tokens)
            words = [
                Word(start=round(t + j * step, 3), end=round(t + (j + 1) * step, 3), word=tok)
                for j, tok in enumerate(tokens)
            ]
        segs.append(TranscriptionSegment(start=round(t, 3), end=round(t + dur, 3), text=text, words=words))
        t += dur + 0.35
    return segs


def run_chunk_builder(segments, rounds: int) -> int:
    d = ProcessingOptions()
    total = 0
    for _ in range(rounds):
        chunks = list(ChunkBuilder().build(
            segments=segments,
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
        total += len(chunks)
    return total


def run_cut_segments(sub_count: int, rounds: int) -> int:
    fps = 30
    frames = 60 * 60 * fps  # video 1 giờ
    subs = [
        {"id": i, "start": i * 40, "end": i * 40 + 35, "text": f"Dòng phụ đề số {i}"}
        for i in range(sub_count)
    ]
    total = 0
    for _ in range(rounds):
        cuts, mapping, _metrics = LocalCutProcessor.calculate_segments(
            subs, frames, fps,
            enable_cut=True, remove_silence=True,
            pad_in_sec=0.1, pad_out_sec=0.2,
            cut_pacing_mode="fixed", cut_pacing_exact=3,
        )
        total += len(cuts) + len(mapping)
    return total


def run_subtitle_srt(chunks: int, rounds: int) -> int:
    data = [
        {"start": i * 2.5, "end": i * 2.5 + 2.1, "text": f"Phụ đề {i}: chào các bạn, hôm nay trời đẹp."}
        for i in range(chunks)
    ]
    total = 0
    for _ in range(rounds):
        buf = io.StringIO()
        SubtitleFormatter.to_srt(buf, data)
        total += len(SubtitleFormatter.parse_srt(buf.getvalue()))
    return total


def run_tokenize(samples: list[str], rounds: int) -> int:
    total = 0
    for _ in range(rounds):
        for s in samples:
            total += len(block_tokens(s))
    return total


def main() -> None:
    segments = make_segments(4000)  # ~40 phút audio
    texts = [
        "Chào các bạn, hôm nay trời đẹp quá! Video này dùng iPhone 15 Pro Max, giá 30 triệu.",
        "今天天气很好。我们出去走走，然后回家吃饭。",
        "Một câu rất dài không có dấu phẩy nào cả nhưng vẫn phải tách token đúng cách để kiểm tra hiệu năng",
    ] * 40

    plan = [
        ("chunk_builder", lambda: run_chunk_builder(segments, 4)),
        ("cut_segments", lambda: run_cut_segments(3000, 4)),
        ("srt_roundtrip", lambda: run_subtitle_srt(3000, 4)),
        ("tokenize", lambda: run_tokenize(texts, 4)),
    ]

    for name, fn in plan:
        t0 = time.perf_counter()
        result = fn()
        print(f"{name}: {result} items in {time.perf_counter() - t0:.2f}s", flush=True)


if __name__ == "__main__":
    main()
