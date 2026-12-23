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
_SPECTRAL_CHUNK_FRAMES = 256  # ~2.6s mỗi lô rfft: vừa cache CPU, nhanh hơn rõ so với lô 1024 (đo trên audio 60 phút)
VOICE_BAND_HZ = (250.0, 3400.0)       # Dải tần giọng nói chính (loại bass nhạc nền <250Hz & tiếng ù quạt/điều hòa)
HIGH_FRICATIVE_BAND_HZ = (2000.0, 6500.0)  # Dải phụ âm xát vô thanh (s, x, th, kh, ph, ch, tr, f, sh, h)


class AcousticEnvelope:
    """RMS toàn dải + RMS dải giọng nói (250-3400Hz) + RMS dải phụ âm xát (2000-6500Hz) & sàn nhiễu."""
    __slots__ = (
        'rms', 'hop_sec', 'noise_floor', 'duration_sec',
        'vad_probs', 'vad_hop_sec',
        'voice_rms', 'voice_noise_floor',
        'high_rms', 'high_noise_floor',
    )

    def __init__(
        self,
        rms: np.ndarray,
        hop_sec: float,
        duration_sec: float,
        *,
        noise_floor: Optional[float] = None,
        voice_rms: Optional[np.ndarray] = None,
        voice_noise_floor: Optional[float] = None,
        high_rms: Optional[np.ndarray] = None,
        high_noise_floor: Optional[float] = None,
    ):
        self.rms = rms
        self.hop_sec = hop_sec
        self.duration_sec = duration_sec
        if noise_floor is not None:
            self.noise_floor = float(noise_floor)
        else:
            self.noise_floor = float(np.percentile(rms, NOISE_FLOOR_PERCENTILE)) if len(rms) > NOISE_FLOOR_PERCENTILE else DEFAULT_NOISE_FLOOR
        self.vad_probs: Optional[np.ndarray] = None
        self.vad_hop_sec: float = 0.010

        self.voice_rms: Optional[np.ndarray] = voice_rms
        if voice_noise_floor is not None:
            self.voice_noise_floor = float(voice_noise_floor)
        elif voice_rms is not None and len(voice_rms) > NOISE_FLOOR_PERCENTILE:
            self.voice_noise_floor = float(np.percentile(voice_rms, NOISE_FLOOR_PERCENTILE))
        else:
            self.voice_noise_floor = self.noise_floor

        self.high_rms: Optional[np.ndarray] = high_rms
        if high_noise_floor is not None:
            self.high_noise_floor = float(high_noise_floor)
        elif high_rms is not None and len(high_rms) > NOISE_FLOOR_PERCENTILE:
            self.high_noise_floor = float(np.percentile(high_rms, NOISE_FLOOR_PERCENTILE))
        else:
            self.high_noise_floor = DEFAULT_NOISE_FLOOR

    def clone(self) -> "AcousticEnvelope":
        """Bản sao nhẹ chia sẻ mảng rms/voice_rms/high_rms (chỉ đọc), tách biệt vad_probs khỏi cache."""
        return AcousticEnvelope(
            rms=self.rms,
            hop_sec=self.hop_sec,
            duration_sec=self.duration_sec,
            noise_floor=self.noise_floor,
            voice_rms=self.voice_rms,
            voice_noise_floor=self.voice_noise_floor,
            high_rms=self.high_rms,
            high_noise_floor=self.high_noise_floor,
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


def compute_spectral_bands(
    audio_samples: np.ndarray,
    frame_size: int = DEFAULT_FRAME_SIZE,
    hop_size: int = DEFAULT_HOP_SIZE,
) -> Tuple[np.ndarray, np.ndarray]:
    """
    Tính đồng thời 2 đường bao băng tần trong 1 lượt rfft theo khối nhỏ (thuần NumPy, đỉnh RAM < 6MB):
    - `voice_rms` (250Hz – 3400Hz): loại bỏ tiếng bass nhạc nền / tiếng ù quạt / gió trầm.
    - `high_rms` (2000Hz – 6500Hz): bắt năng lượng phụ âm xát vô thanh mở đầu (s, x, th, kh, ph, ch, tr, f, sh, h).
    """
    sample_count = len(audio_samples)
    if sample_count < frame_size:
        z = np.array([0.0], dtype=np.float32)
        return z, z.copy()

    is_int16 = audio_samples.dtype == np.int16
    n_frames = (sample_count - frame_size) // hop_size + 1
    voice_rms = np.empty(n_frames, dtype=np.float32)
    high_rms = np.empty(n_frames, dtype=np.float32)

    # Cửa sổ Hann chuẩn hoá năng lượng để biên độ RMS băng tần đồng tỉ lệ với miền thời gian
    hann = np.hanning(frame_size)
    win_rms = float(np.sqrt(np.mean(hann * hann))) or 1.0
    window = (hann / win_rms).astype(np.float32)

    freqs = np.fft.rfftfreq(frame_size, d=1.0 / float(SAMPLE_RATE))
    v_bins = np.flatnonzero((freqs >= VOICE_BAND_HZ[0]) & (freqs <= VOICE_BAND_HZ[1]))
    h_bins = np.flatnonzero((freqs >= HIGH_FRICATIVE_BAND_HZ[0]) & (freqs <= HIGH_FRICATIVE_BAND_HZ[1]))
    v_lo, v_hi = (int(v_bins[0]), int(v_bins[-1]) + 1) if len(v_bins) > 0 else (1, len(freqs))
    h_lo, h_hi = (int(h_bins[0]), int(h_bins[-1]) + 1) if len(h_bins) > 0 else (1, len(freqs))

    # Chỉ tính năng lượng các bin thuộc 2 băng cần dùng
    lo, hi = min(v_lo, h_lo), max(v_hi, h_hi)

    # Hệ số Parseval cho phổ một phía rfft (bỏ DC/Nyquist nên nhân 2 / N^2)
    inv_scale = (2.0 / float(frame_size * frame_size)) / ((_INT16_SCALE * _INT16_SCALE) if is_int16 else 1.0)

    for f0 in range(0, n_frames, _SPECTRAL_CHUNK_FRAMES):
        f1 = min(n_frames, f0 + _SPECTRAL_CHUNK_FRAMES)
        s0 = f0 * hop_size
        s1 = (f1 - 1) * hop_size + frame_size
        seg = audio_samples[s0:s1]
        frames = np.lib.stride_tricks.sliding_window_view(seg, frame_size)[::hop_size]
        windowed = frames.astype(np.float32, copy=False) * window
        spec = np.fft.rfft(windowed, axis=1)[:, lo:hi]
        power = spec.real * spec.real + spec.imag * spec.imag
        voice_rms[f0:f1] = np.sqrt(np.maximum(0.0, np.sum(power[:, v_lo - lo:v_hi - lo], axis=1) * inv_scale)).astype(np.float32)
        high_rms[f0:f1] = np.sqrt(np.maximum(0.0, np.sum(power[:, h_lo - lo:h_hi - lo], axis=1) * inv_scale)).astype(np.float32)

    return voice_rms, high_rms


def create_envelope(audio_samples: Optional[np.ndarray], frame_size: int = DEFAULT_FRAME_SIZE,
                    hop_size: int = DEFAULT_HOP_SIZE) -> Optional[AcousticEnvelope]:
    if audio_samples is None or len(audio_samples) < frame_size:
        return None
    rms, hop_sec = compute_energy_envelope(audio_samples, frame_size, hop_size)
    voice_rms, high_rms = compute_spectral_bands(audio_samples, frame_size, hop_size)
    return AcousticEnvelope(
        rms=rms,
        hop_sec=hop_sec,
        duration_sec=len(audio_samples) / float(SAMPLE_RATE),
        voice_rms=voice_rms,
        high_rms=high_rms,
    )
