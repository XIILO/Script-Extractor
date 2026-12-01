# -*- coding: utf-8 -*-
"""
Chuẩn hóa độ to clip lời thoại theo EBU R128, 2 lượt: đo độ to cả clip rồi chỉnh 1 mức âm lượng cố định.

Không dùng loudnorm 1 lượt (chế độ động: nén lên xuống liên tục, nghe "thở" ở khoảng lặng) và không cắt khoảng lặng
như bộ xử lý SFX (prepare_clean_sfx): tệp xuất phải khớp từng mẫu với video gốc để ghép lại timeline. Giữ nguyên
độ dài, số kênh, tần số mẫu; chỉ đỉnh vượt trần mới bị bộ giới hạn ép xuống.
"""
from __future__ import annotations

import os
import threading
from typing import Callable, Optional

import av

from src.audio.clip_analyzer import measure_loudness
from src.audio.filter_chain import iter_filtered

TARGET_LUFS = -16.0     # mức lời thoại phổ biến cho video mạng xã hội (các nền tảng phát ở khoảng -14 ~ -16)
CEILING_DB = -1.5       # trần đỉnh thực, chừa chỗ cho bộ mã hóa AAC/MP3 khỏi vỡ tiếng
MAX_LIMIT_DB = 6.0      # bộ giới hạn ép đỉnh tối đa 6dB; cần hơn (clip nhỏ có tiếng động lớn) thì giảm mức tăng

ProgressFn = Callable[[float], None]


class NormalizeCancelled(Exception):
    is_cancellation = True  # run_in_background không ghi traceback lỗi cho trường hợp người dùng chủ động huỷ


def output_path(src_path: str) -> str:
    """`<tên>_norm.wav` cạnh tệp media gốc."""
    return os.path.splitext(src_path)[0] + "_norm.wav"


def plan_gain(lufs: float, true_peak_db: Optional[float]) -> float:
    gain = TARGET_LUFS - lufs
    if true_peak_db is not None:
        gain = min(gain, CEILING_DB + MAX_LIMIT_DB - true_peak_db)
    return gain


def normalize_file(src_path: str, dst_path: str, on_progress: Optional[ProgressFn] = None,
                   cancel_event: Optional[threading.Event] = None) -> float:
    """Ghi `dst_path` (WAV PCM 16-bit) và trả về mức đã chỉnh (dB). Bị huỷ hoặc lỗi thì xoá file dở."""
    with av.open(src_path) as container:
        stream = container.streams.audio[0]
        rate, layout = stream.rate, stream.layout.name
        duration = (float(stream.duration * stream.time_base) if stream.duration
                    else (container.duration or 0) / av.time_base)

    def progress(offset):
        if not on_progress or duration <= 0:
            return None
        return lambda t: on_progress(offset + 0.5 * min(1.0, t / duration))

    lufs, _, true_peak = measure_loudness(src_path, cancel_event, progress(0.0))
    if cancel_event is not None and cancel_event.is_set():
        raise NormalizeCancelled()
    if lufs is None or lufs < -70:
        raise ValueError("Clip im lặng, không có gì để chuẩn hóa.")
    gain = plan_gain(lufs, true_peak)

    chain = [("volume", {"volume": f"{gain:.2f}dB", "precision": "float"}),
             # latency=1: bù độ trễ nhìn trước 5ms của bộ giới hạn, giữ tệp xuất khớp mẫu với gốc
             # level=0: tắt tự nâng mức đầu ra (mặc định bật, sẽ đẩy cả clip lên sát 0dBFS)
             ("alimiter", {"limit": f"{10 ** (CEILING_DB / 20):.4f}", "level": "0", "latency": "1",
                           "attack": "5", "release": "50"}),
             ("aformat", {"sample_fmts": "s16"})]
    tmp = dst_path + ".part"
    try:
        with av.open(tmp, "w", format="wav") as out:
            out_stream = out.add_stream("pcm_s16le", rate=rate, layout=layout)
            for frame in iter_filtered(src_path, chain, cancel_event, progress(0.5)):
                frame.pts = None
                out.mux(out_stream.encode(frame))
            if cancel_event is not None and cancel_event.is_set():
                raise NormalizeCancelled()
            out.mux(out_stream.encode(None))
        os.replace(tmp, dst_path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return gain
