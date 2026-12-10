# -*- coding: utf-8 -*-
"""
Chạy chuỗi bộ lọc FFmpeg (libavfilter có sẵn trong PyAV) trên tệp media, đọc theo từng frame.

Dùng bộ lọc của FFmpeg thay vì tự viết DSP bằng numpy: đã tối ưu C, xử lý luồng nên clip dài không phải nạp cả
file, và không cần thêm thư viện (scipy/noisereduce...). Chỉ dùng bộ lọc giữ nguyên thời lượng (lọc tần số, khử
ồn, chỉnh âm lượng): timeline phụ đề phải khớp media gốc.
"""
from __future__ import annotations

import threading
from typing import Callable, Iterator, Optional, Sequence, Tuple

import av
import av.filter
import numpy as np

# (tên bộ lọc, tham số) - tham số truyền dạng dict nên đường dẫn có ":" (VD C:/...) không cần escape
FilterSpec = Tuple[str, dict]

HIGHPASS: FilterSpec = ("highpass", {"f": "80"})
DENOISE: FilterSpec = ("afftdn", {"nf": "-25", "tn": "1"})
LOUDNORM: FilterSpec = ("loudnorm", {"I": "-16", "TP": "-1.5", "LRA": "11"})

# Độ trễ cố định của bộ lọc (đo bằng tiếng bíp ở 16/44.1/48kHz): afftdn đẩy tín hiệu muộn 25ms, phải bù để mốc
# thời gian của Whisper khớp media gốc. highpass/loudnorm không trễ.
_LATENCY_SEC = {"afftdn": 0.025}

# Các biến thể tiền xử lý dùng cho đo đạc (tools/diagnostics/eval_transcription.py)
PRESETS: dict[str, list[FilterSpec]] = {
    "goc": [],
    "cat_tram": [HIGHPASS],
    "khu_on": [DENOISE],
    "cat_tram_khu_on": [HIGHPASS, DENOISE],
    "loudnorm": [LOUDNORM],
    "speechnorm": [("speechnorm", {"e": "12.5", "r": "0.0001", "l": "1"})],
    "day_du": [HIGHPASS, DENOISE, LOUDNORM],
    "kenh_trai": [("pan", {"args": "mono|c0=c0"})],
    "kenh_phai": [("pan", {"args": "mono|c0=c1"})],
}


def iter_filtered(path: str, chain: Sequence[FilterSpec],
                  cancel_event: Optional[threading.Event] = None,
                  on_frame: Optional[Callable[[float], None]] = None) -> Iterator[av.AudioFrame]:
    """Sinh các frame đầu ra của chuỗi lọc. on_frame(giây đã đọc) để báo tiến trình."""
    with av.open(path) as container:
        stream = container.streams.audio[0]
        graph = av.filter.Graph()
        nodes = [graph.add_abuffer(template=stream)]
        for name, opts in chain:
            opts = dict(opts)
            positional = opts.pop("args", None)   # pan chỉ nhận cú pháp vị trí "mono|c0=c0"
            nodes.append(graph.add(name, positional, **opts) if positional else graph.add(name, **opts))
        nodes.append(graph.add("abuffersink"))
        for src, dst in zip(nodes, nodes[1:]):
            src.link_to(dst)
        graph.configure()

        def drain():
            while True:
                try:
                    yield graph.pull()
                except (av.BlockingIOError, av.EOFError):
                    return

        for frame in container.decode(stream):
            if cancel_event is not None and cancel_event.is_set():
                return
            graph.push(frame)
            yield from drain()
            if on_frame and frame.time is not None:
                on_frame(frame.time)
        graph.push(None)
        yield from drain()


def asr_chain(loudnorm: bool, highpass: bool, denoise: bool) -> list[FilterSpec]:
    """Chuỗi tiền xử lý trước Whisper theo cài đặt trang Âm thanh. Thứ tự: bỏ ù trầm và ồn trước, cân độ to sau cùng
    để loudnorm đo trên giọng đã sạch."""
    return [spec for on, spec in ((highpass, HIGHPASS), (denoise, DENOISE), (loudnorm, LOUDNORM)) if on]


def load_samples_16k(path: str, chain: Sequence[FilterSpec] = (),
                     cancel_event: Optional[threading.Event] = None) -> np.ndarray:
    """float32 mono 16kHz sau chuỗi lọc: định dạng Whisper cần (như media_io.get_audio_samples_float32).
    Bị huỷ thì trả về phần đã đọc; caller tự kiểm tra cancel_event."""
    # Trộn mono bằng trung bình các kênh như media_io; bộ trộn của FFmpeg cộng kênh với hệ số -3dB nên giọng
    # giống nhau ở 2 kênh bị to lên ~1.41 lần và vượt ±1
    full = list(chain) + [("aresample", {"out_sample_rate": "16000"}), ("aformat", {"sample_fmts": "fltp"})]
    parts = [f.to_ndarray().mean(axis=0) for f in iter_filtered(path, full, cancel_event)]
    samples = np.concatenate(parts).astype(np.float32, copy=False) if parts else np.zeros(0, np.float32)
    delay = int(round(sum(_LATENCY_SEC.get(name, 0.0) for name, _ in chain) * 16000))
    if delay and len(samples) > delay:
        # Kéo sớm lại đúng độ trễ, đệm 0 ở cuối để giữ nguyên độ dài
        samples = np.concatenate([samples[delay:], np.zeros(delay, np.float32)])
    return samples
