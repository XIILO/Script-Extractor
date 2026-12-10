# -*- coding: utf-8 -*-
"""
Phân tích chất lượng âm thanh 1 clip trước khi tạo script: đo các vấn đề hay làm Whisper nghe sai và gợi ý xử lý.

Đọc 1 lượt theo luồng (clip dài không phải nạp cả file vào RAM):
- Độ to tích hợp (LUFS), dải động (LRA), đỉnh thực (dBTP): bộ lọc ebur128 của FFmpeg, chuẩn EBU R128.
- Ồn nền / mức giọng: phân vị của RMS từng 50ms (P10 ~ khoảng lặng, P95 ~ lúc nói); SNR = hiệu hai mức.
- Méo do vượt ngưỡng: tỉ lệ mẫu chạm ±1.
- Lệch kênh: mic cài áo thu 1 kênh, kênh còn lại gần như câm; trộn mono sẽ kéo giọng xuống 6dB và thêm ồn.
- Ù tần số thấp: tỉ lệ năng lượng dưới 80Hz trong các giây đang nói (tiếng điều hoà, gió, tay chạm mic).

Ngưỡng gợi ý là ngưỡng thực nghiệm tạm thời; đo WER trên clip thật bằng tools/diagnostics/eval_transcription.py để chỉnh.
"""
from __future__ import annotations

import os
import tempfile
import threading
from dataclasses import dataclass, field
from typing import Callable, Optional

import av
import numpy as np

from src.audio.filter_chain import iter_filtered

RATE = 16000
BLOCK = RATE // 20          # RMS mỗi 50ms
FFT_BLOCK = RATE            # Phổ mỗi 1s để đo ù tần số thấp
RUMBLE_HZ = 80
CLIP_LEVEL = 0.999
SILENT_DB = -90.0           # Sàn khi tính dB, tránh -inf ở đoạn im tuyệt đối

# Ngưỡng gợi ý
QUIET_LUFS = -30.0
CLIPPING_PCT = 0.1
CHANNEL_DIFF_DB = 10.0
SNR_LOW_DB, SNR_MID_DB = 15.0, 25.0
RUMBLE_PCT = 30.0


@dataclass
class ClipReport:
    path: str
    duration: float = 0.0
    channels: int = 1
    lufs: Optional[float] = None
    lra: Optional[float] = None
    true_peak_db: Optional[float] = None
    noise_floor_db: float = SILENT_DB
    speech_level_db: float = SILENT_DB
    clipping_pct: float = 0.0
    channel_diff_db: Optional[float] = None     # > 0: kênh trái to hơn; None với file mono
    rumble_pct: float = 0.0
    advice: list = field(default_factory=list)  # [(mức "warning"/"info"/"ok", nội dung)]

    @property
    def snr_db(self) -> float:
        return self.speech_level_db - self.noise_floor_db


def _db(x) -> np.ndarray:
    return np.maximum(SILENT_DB, 20.0 * np.log10(np.maximum(np.asarray(x, dtype=np.float64), 1e-9)))


def _read_r128(meta_path: str) -> tuple:
    """(I, LRA, đỉnh thực lớn nhất) từ log metadata ebur128: dòng cuối là giá trị tích hợp của cả clip."""
    integrated = lra = None
    peak = 0.0
    with open(meta_path, encoding="utf-8", errors="ignore") as f:
        for line in f:
            key, _, val = line.strip().partition("=")
            try:
                if key == "lavfi.r128.I":
                    integrated = float(val)
                elif key == "lavfi.r128.LRA":
                    lra = float(val)
                elif key == "lavfi.r128.true_peak":
                    peak = max(peak, float(val))
            except ValueError:
                continue
    return integrated, lra, (float(_db(peak)) if peak > 0 else None)


def _r128_chain(meta_path: str) -> list:
    """ebur128 không gắn số đo vào frame trả về: ametadata ghi ra file rồi đọc bằng _read_r128."""
    return [("ebur128", {"metadata": "1", "peak": "true"}),
            ("ametadata", {"mode": "print", "file": meta_path})]


def measure_loudness(path: str, cancel_event: Optional[threading.Event] = None,
                     on_frame: Optional[Callable[[float], None]] = None) -> tuple:
    """(LUFS tích hợp, LRA, đỉnh thực dBTP) của cả clip; giá trị None nếu clip im lặng."""
    fd, meta_path = tempfile.mkstemp(prefix="r128_", suffix=".txt")
    os.close(fd)
    try:
        for _ in iter_filtered(path, _r128_chain(meta_path), cancel_event, on_frame):
            pass
        return _read_r128(meta_path)
    finally:
        os.remove(meta_path)


def analyze(path: str, cancel_event: Optional[threading.Event] = None,
            on_progress: Optional[Callable[[float], None]] = None) -> Optional[ClipReport]:
    """Trả về None nếu bị huỷ giữa chừng."""
    report = ClipReport(path=path)
    with av.open(path) as container:
        stream = container.streams.audio[0]
        report.channels = stream.channels or 1
        sample_rate = stream.rate or RATE
        duration = (float(stream.duration * stream.time_base) if stream.duration
                    else (container.duration or 0) / av.time_base)

    fd, meta_path = tempfile.mkstemp(prefix="r128_", suffix=".txt")
    os.close(fd)
    chain = _r128_chain(meta_path) + [("aformat", {"sample_fmts": "fltp"})]
    resampler = av.AudioResampler(format="fltp", rate=RATE)   # giữ kênh, tự trộn trung bình (xem filter_chain)
    total = clipped = 0
    ch_energy = np.zeros(report.channels, np.float64)
    pending = np.zeros(0, np.float32)
    rms, low_frac, block_rms = [], [], []
    freqs = np.fft.rfftfreq(FFT_BLOCK, 1.0 / RATE)
    low_bins = freqs < RUMBLE_HZ

    def consume(mono: np.ndarray):
        nonlocal pending
        pending = np.concatenate([pending, mono])
        n_full = len(pending) // FFT_BLOCK * FFT_BLOCK
        for seg in pending[:n_full].reshape(-1, FFT_BLOCK):
            rms.extend(np.sqrt(np.mean(seg.reshape(-1, BLOCK) ** 2, axis=1)))
            power = np.abs(np.fft.rfft(seg)) ** 2
            low_frac.append(power[low_bins].sum() / max(power.sum(), 1e-12))
            block_rms.append(np.sqrt(np.mean(seg ** 2)))
        pending = pending[n_full:]

    progress = (lambda t: on_progress(min(1.0, t / duration))) if on_progress and duration > 0 else None
    try:
        for frame in iter_filtered(path, chain, cancel_event, progress):
            x = frame.to_ndarray()
            total += x.shape[1]
            clipped += int(np.count_nonzero(np.abs(x) >= CLIP_LEVEL))
            ch_energy[:x.shape[0]] += np.einsum("ij,ij->i", x, x, dtype=np.float64)
            for out in resampler.resample(frame):
                consume(out.to_ndarray().mean(axis=0))
        if cancel_event is not None and cancel_event.is_set():
            return None
        for out in resampler.resample(None):
            consume(out.to_ndarray().mean(axis=0))
        if len(pending) >= BLOCK:
            usable = pending[:len(pending) // BLOCK * BLOCK]
            rms.extend(np.sqrt(np.mean(usable.reshape(-1, BLOCK) ** 2, axis=1)))
        report.lufs, report.lra, report.true_peak_db = _read_r128(meta_path)
    finally:
        os.remove(meta_path)

    report.duration = duration or total / sample_rate
    if total:
        report.clipping_pct = 100.0 * clipped / (total * report.channels)
    if report.channels >= 2 and total:
        left, right = _db(np.sqrt(ch_energy[:2] / total))
        report.channel_diff_db = float(left - right)
    if rms:
        levels = _db(rms)
        report.noise_floor_db = float(np.percentile(levels, 10))
        report.speech_level_db = float(np.percentile(levels, 95))
    if block_rms:
        # Chỉ xét các giây đang nói (to hơn trung vị): khoảng lặng chỉ còn ồn nền, không phản ánh giọng bị ù
        block_db = _db(block_rms)
        loud = block_db >= np.median(block_db)
        report.rumble_pct = float(100.0 * np.mean(np.asarray(low_frac)[loud]))
    report.advice = advise(report)
    return report


def advise(r: ClipReport) -> list:
    tips = []
    if r.lufs is None or r.speech_level_db <= SILENT_DB + 1:
        return [("warning", "Không đo được âm thanh: clip im lặng hoặc không có tiếng.")]
    if r.channel_diff_db is not None and abs(r.channel_diff_db) >= CHANNEL_DIFF_DB:
        weak, strong = ("phải", "trái") if r.channel_diff_db > 0 else ("trái", "phải")
        tips.append(("warning", f"Kênh {weak} nhỏ hơn kênh {strong} {abs(r.channel_diff_db):.0f} dB "
                                f"(thường do mic cài áo thu 1 kênh): nên chỉ dùng kênh {strong}."))
    if r.clipping_pct >= CLIPPING_PCT:
        tips.append(("warning", f"Bị méo do thu quá to ({r.clipping_pct:.2f}% mẫu chạm ngưỡng): không khôi phục "
                                f"được. Nên bật Cân bằng độ to để AI không bỏ sót lời."))
    if r.snr_db < SNR_LOW_DB:
        tips.append(("warning", f"Ồn nền cao (giọng chỉ to hơn nền {r.snr_db:.0f} dB): nên bật Khử ồn nền."))
    elif r.snr_db < SNR_MID_DB:
        tips.append(("info", f"Ồn nền vừa (giọng to hơn nền {r.snr_db:.0f} dB): có thể thử Khử ồn nền."))
    if r.rumble_pct >= RUMBLE_PCT:
        tips.append(("info", f"Nhiều tiếng ù trầm ({r.rumble_pct:.0f}% năng lượng dưới {RUMBLE_HZ} Hz): "
                             f"nên bật Lọc tiếng ù trầm."))
    if r.lufs < QUIET_LUFS:
        tips.append(("info", f"Âm lượng nhỏ ({r.lufs:.0f} LUFS): nên bật Cân bằng độ to."))
    return tips or [("ok", "Âm thanh tốt, không cần xử lý thêm trước khi tạo script.")]
