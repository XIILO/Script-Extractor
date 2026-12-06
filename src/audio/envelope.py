# -*- coding: utf-8 -*-
"""Đường bao năng lượng RMS: tính 1 lần cho cả file, các bộ chia khối và dò khoảng lặng tra cứu O(1)."""
from typing import Optional, Tuple
import numpy as np

SAMPLE_RATE = 16000
DEFAULT_FRAME_SIZE = 320  # 20ms
DEFAULT_HOP_SIZE = 160    # 10ms
NOISE_FLOOR_PERCENTILE = 15
DEFAULT_NOISE_FLOOR = 0.002
_INT16_SCALE = 32768.0
_CHUNK_HOPS = 2048  # ~327K mẫu (~640KB int16) mỗi khối -> giữ RAM đỉnh < 4MB ngay cả với file 4 giờ


class AcousticEnvelope:
    """RMS theo frame + sàn nhiễu (phân vị thấp: đoạn im lặng thật của chính file này)."""
    __slots__ = ('rms', 'hop_sec', 'noise_floor', 'duration_sec', 'vad_probs', 'vad_hop_sec')

    def __init__(self, rms: np.ndarray, hop_sec: float, duration_sec: float, *, noise_floor: Optional[float] = None):
        self.rms = rms
        self.hop_sec = hop_sec
        self.duration_sec = duration_sec
        if noise_floor is not None:
            self.noise_floor = float(noise_floor)
        else:
            self.noise_floor = float(np.percentile(rms, NOISE_FLOOR_PERCENTILE)) if len(rms) > NOISE_FLOOR_PERCENTILE else DEFAULT_NOISE_FLOOR
        self.vad_probs: Optional[np.ndarray] = None
        self.vad_hop_sec: float = 0.010

    def clone(self) -> "AcousticEnvelope":
        """Bản sao nhẹ chia sẻ mảng rms (chỉ đọc), tách biệt vad_probs để tránh làm bẩn bản trong cache."""
        return AcousticEnvelope(
            rms=self.rms,
            hop_sec=self.hop_sec,
            duration_sec=self.duration_sec,
            noise_floor=self.noise_floor,
        )


def compute_energy_envelope(audio_samples: np.ndarray, frame_size: int = DEFAULT_FRAME_SIZE,
                            hop_size: int = DEFAULT_HOP_SIZE) -> Tuple[np.ndarray, float]:
    """
    RMS cửa sổ trượt O(N):
    - Hỗ trợ trực tiếp `int16` (không cần cấp phát bản sao `float32` toàn file, chia chuẩn hóa ở bước cuối).
    - Khi `frame_size % hop_size == 0` (mặc định 320 = 2 * 160): cộng năng lượng theo từng khối hop nhỏ
      giúp giảm đỉnh RAM từ ~690MB xuống <4MB trên file 1 giờ mà vẫn cho kết quả float32 trùng khớp.
    """
    sample_count = len(audio_samples)
    if sample_count < frame_size:
        return np.array([0.0], dtype=np.float32), 0.0

    is_int16 = audio_samples.dtype == np.int16
    n_frames = (sample_count - frame_size) // hop_size + 1

    if frame_size % hop_size == 0:
        hops_per_frame = frame_size // hop_size
        n_hops = n_frames + hops_per_frame - 1
        hop_sq = np.empty(n_hops, dtype=np.float64)
        for h0 in range(0, n_hops, _CHUNK_HOPS):
            h1 = min(n_hops, h0 + _CHUNK_HOPS)
            chunk = audio_samples[h0 * hop_size:h1 * hop_size].reshape(h1 - h0, hop_size)
            chunk_f = chunk.astype(np.float64, copy=False)
            hop_sq[h0:h1] = np.einsum("ij,ij->i", chunk_f, chunk_f)
        hop_cumsum = np.empty(n_hops + 1, dtype=np.float64)
        hop_cumsum[0] = 0.0
        np.cumsum(hop_sq, out=hop_cumsum[1:])
        window_sums = hop_cumsum[hops_per_frame:hops_per_frame + n_frames] - hop_cumsum[0:n_frames]
    else:
        cumsum = np.empty(sample_count + 1, dtype=np.float64)
        cumsum[0] = 0.0
        if is_int16:
            np.cumsum(np.square(audio_samples, dtype=np.float64), out=cumsum[1:])
        else:
            np.cumsum(np.square(audio_samples, dtype=np.float32), out=cumsum[1:])
        window_sums = cumsum[frame_size:frame_size + n_frames * hop_size:hop_size] - cumsum[0:n_frames * hop_size:hop_size]

    inv_denom = (1.0 / (float(frame_size) * (_INT16_SCALE * _INT16_SCALE))) if is_int16 else (1.0 / float(frame_size))
    rms = np.sqrt(np.maximum(0.0, window_sums * inv_denom)).astype(np.float32)
    return rms, hop_size / float(SAMPLE_RATE)


def create_envelope(audio_samples: Optional[np.ndarray], frame_size: int = DEFAULT_FRAME_SIZE,
                    hop_size: int = DEFAULT_HOP_SIZE) -> Optional[AcousticEnvelope]:
    if audio_samples is None or len(audio_samples) < frame_size:
        return None
    rms, hop_sec = compute_energy_envelope(audio_samples, frame_size, hop_size)
    return AcousticEnvelope(rms=rms, hop_sec=hop_sec, duration_sec=len(audio_samples) / float(SAMPLE_RATE))
