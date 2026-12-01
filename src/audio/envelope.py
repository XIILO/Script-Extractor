# -*- coding: utf-8 -*-
"""Đường bao năng lượng RMS: tính 1 lần cho cả file, các bộ chia khối và dò khoảng lặng tra cứu O(1)."""
from typing import Optional, Tuple
import numpy as np

SAMPLE_RATE = 16000
DEFAULT_FRAME_SIZE = 320  # 20ms
DEFAULT_HOP_SIZE = 160    # 10ms
NOISE_FLOOR_PERCENTILE = 15
DEFAULT_NOISE_FLOOR = 0.002


class AcousticEnvelope:
    """RMS theo frame + sàn nhiễu (phân vị thấp: đoạn im lặng thật của chính file này)."""
    __slots__ = ('rms', 'hop_sec', 'noise_floor', 'duration_sec', 'vad_probs', 'vad_hop_sec')

    def __init__(self, rms: np.ndarray, hop_sec: float, duration_sec: float):
        self.rms = rms
        self.hop_sec = hop_sec
        self.duration_sec = duration_sec
        self.noise_floor = float(np.percentile(rms, NOISE_FLOOR_PERCENTILE)) if len(rms) > NOISE_FLOOR_PERCENTILE else DEFAULT_NOISE_FLOOR
        self.vad_probs: Optional[np.ndarray] = None
        self.vad_hop_sec: float = 0.010


def compute_energy_envelope(audio_samples: np.ndarray, frame_size: int = DEFAULT_FRAME_SIZE,
                            hop_size: int = DEFAULT_HOP_SIZE) -> Tuple[np.ndarray, float]:
    """
    RMS cửa sổ trượt qua tổng tích lũy: O(N), không cấp phát ma trận frame 2D.
    Tích lũy bằng float64 vì hiệu 2 tổng lớn gần nhau sẽ mất chính xác ở cuối file dài nếu dùng float32.
    """
    sample_count = len(audio_samples)
    if sample_count < frame_size:
        return np.array([0.0], dtype=np.float32), 0.0

    cumsum = np.empty(sample_count + 1, dtype=np.float64)
    cumsum[0] = 0.0
    np.cumsum(np.square(audio_samples, dtype=np.float32), out=cumsum[1:])

    n_frames = (sample_count - frame_size) // hop_size + 1
    window_sums = cumsum[frame_size:frame_size + n_frames * hop_size:hop_size] - cumsum[0:n_frames * hop_size:hop_size]
    rms = np.sqrt(np.maximum(0.0, window_sums / float(frame_size), dtype=np.float32))
    return rms, hop_size / float(SAMPLE_RATE)


def create_envelope(audio_samples: Optional[np.ndarray], frame_size: int = DEFAULT_FRAME_SIZE,
                    hop_size: int = DEFAULT_HOP_SIZE) -> Optional[AcousticEnvelope]:
    if audio_samples is None or len(audio_samples) < frame_size:
        return None
    rms, hop_sec = compute_energy_envelope(audio_samples, frame_size, hop_size)
    return AcousticEnvelope(rms=rms, hop_sec=hop_sec, duration_sec=len(audio_samples) / float(SAMPLE_RATE))
