# -*- coding: utf-8 -*-
"""
Tách giọng nói khỏi nhạc nền bằng model MDX-Net (Kim_Vocal_2.onnx của Ultimate Vocal Remover).

Chỉ dùng thư viện sẵn có của dự án (onnxruntime do faster-whisper kéo theo, numpy, av): không thêm PyTorch/
TensorFlow như Demucs/Spleeter. Chạy CPU (~1/3 thời lượng clip), xử lý theo đoạn ~6s và ghi WAV dần để clip dài
không giữ cả phổ trong RAM; audio nguồn giữ dạng int16 (clip 30 phút ~320MB).
"""
from __future__ import annotations

import os
import threading
import wave
from typing import Callable, Optional, Tuple

import av
import numpy as np

SAMPLE_RATE = 44100
# Tham số huấn luyện của Kim_Vocal_2 (khớp hình dạng đầu vào model: [batch, 4, 3072, 256])
N_FFT, HOP, DIM_F, DIM_T = 7680, 1024, 3072, 256
CHUNK = HOP * (DIM_T - 1)      # số mẫu mỗi lượt đưa vào model
TRIM = N_FFT // 2              # bỏ 2 mép mỗi lượt: mép STFT kém chính xác, lượt sau gối lên bù lại
GEN = CHUNK - 2 * TRIM         # phần giữa được giữ lại của mỗi lượt
_WINDOW = (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(N_FFT) / N_FFT)).astype(np.float32)  # Hann tuần hoàn như torch

ProgressFn = Callable[[float], None]


class SeparationCancelled(Exception):
    is_cancellation = True  # run_in_background không ghi traceback lỗi cho trường hợp người dùng chủ động huỷ


def _load_stereo_int16(path: str) -> np.ndarray:
    """(2, N) int16, 44.1kHz stereo (file mono được nhân đôi kênh)."""
    parts = []
    with av.open(path) as container:
        stream = container.streams.audio[0]
        resampler = av.AudioResampler(format="s16p", layout="stereo", rate=SAMPLE_RATE)
        for frame in container.decode(stream):
            parts.extend(f.to_ndarray() for f in resampler.resample(frame))
        parts.extend(f.to_ndarray() for f in resampler.resample(None))
    if not parts:
        raise ValueError("Tệp không có dữ liệu âm thanh.")
    return np.concatenate(parts, axis=1)


def _stft(x: np.ndarray) -> np.ndarray:
    """(C, L) -> (C, N_FFT//2+1, T) phức, tương đương torch.stft(center=True, pad reflect) model được huấn luyện."""
    pad = N_FFT // 2
    xp = np.pad(x, ((0, 0), (pad, pad)), mode="reflect")
    n_frames = 1 + (xp.shape[1] - N_FFT) // HOP
    idx = np.arange(N_FFT)[None, :] + HOP * np.arange(n_frames)[:, None]
    return np.fft.rfft(xp[:, idx] * _WINDOW, axis=-1).transpose(0, 2, 1)


def _istft(spec: np.ndarray, length: int) -> np.ndarray:
    frames = np.fft.irfft(spec.transpose(0, 2, 1), n=N_FFT, axis=-1) * _WINDOW
    channels, n_frames, _ = frames.shape
    total = N_FFT + HOP * (n_frames - 1)
    out = np.zeros((channels, total), np.float32)
    wsum = np.zeros(total, np.float32)
    for t in range(n_frames):
        s = t * HOP
        out[:, s:s + N_FFT] += frames[:, t]
        wsum[s:s + N_FFT] += _WINDOW ** 2
    out /= np.maximum(wsum, 1e-8)
    return out[:, N_FFT // 2:N_FFT // 2 + length]


def _to_model(spec: np.ndarray) -> np.ndarray:
    """(2, F, T) phức -> (1, 4, DIM_F, T): thứ tự [trái.thực, trái.ảo, phải.thực, phải.ảo] như lúc huấn luyện."""
    s = spec[:, :DIM_F]
    return np.stack([s[0].real, s[0].imag, s[1].real, s[1].imag])[None].astype(np.float32)


def _from_model(out: np.ndarray) -> np.ndarray:
    o = out[0]
    spec = np.zeros((2, N_FFT // 2 + 1, o.shape[-1]), np.complex64)
    spec[0, :DIM_F] = o[0] + 1j * o[1]
    spec[1, :DIM_F] = o[2] + 1j * o[3]
    return spec


def _segment(mix: np.ndarray, start: int) -> np.ndarray:
    """Đoạn CHUNK mẫu bắt đầu tại `start` của tín hiệu đã đệm TRIM mẫu 0 ở đầu (không cấp phát bản đệm cả file)."""
    seg = np.zeros((2, CHUNK), np.float32)
    lo, hi = start - TRIM, start - TRIM + CHUNK
    src_lo, src_hi = max(0, lo), min(mix.shape[1], hi)
    if src_hi > src_lo:
        seg[:, src_lo - lo:src_hi - lo] = mix[:, src_lo:src_hi].astype(np.float32) / 32768.0
    return seg


def _open_wav(path: str) -> wave.Wave_write:
    w = wave.open(path, "wb")
    w.setnchannels(2)
    w.setsampwidth(2)
    w.setframerate(SAMPLE_RATE)
    return w


def _pcm(x: np.ndarray) -> bytes:
    return (np.clip(x.T, -1.0, 1.0) * 32767.0).astype(np.int16).tobytes()


def separate_file(model_path: str, src_path: str, vocals_path: str, music_path: str,
                  high_quality: bool = False, on_progress: Optional[ProgressFn] = None,
                  cancel_event: Optional[threading.Event] = None) -> Tuple[str, str]:
    """
    Ghi `vocals_path` (giọng) và `music_path` (phần còn lại = bản gốc - giọng), WAV 44.1kHz stereo.
    high_quality: chạy thêm lượt với phổ đảo dấu rồi lấy trung bình (khử nhiễu ngẫu nhiên của model, chậm gấp đôi).
    Bị huỷ hoặc lỗi giữa chừng thì xoá file dở, không để lại kết quả nửa vời.
    """
    import onnxruntime as ort

    from src.engines.ort_providers import create_ort_session
    session, _prov = create_ort_session(model_path, prefer_gpu=True, tag="VocalSeparator")
    input_name = session.get_inputs()[0].name
    mix = _load_stereo_int16(src_path)
    n = mix.shape[1]
    steps = list(range(0, n, GEN))

    tmp_vocals, tmp_music = vocals_path + ".part", music_path + ".part"
    try:
        with _open_wav(tmp_vocals) as w_voc, _open_wav(tmp_music) as w_mus:
            for k, start in enumerate(steps):
                if cancel_event is not None and cancel_event.is_set():
                    raise SeparationCancelled()
                x = _to_model(_stft(_segment(mix, start)))
                y = session.run(None, {input_name: x})[0]
                if high_quality:
                    y = (y - session.run(None, {input_name: -x})[0]) * 0.5
                vocals = _istft(_from_model(y), CHUNK)[:, TRIM:TRIM + GEN]
                keep = min(GEN, n - start)
                vocals = vocals[:, :keep]
                original = mix[:, start:start + keep].astype(np.float32) / 32768.0
                w_voc.writeframes(_pcm(vocals))
                w_mus.writeframes(_pcm(original - vocals))
                if on_progress:
                    on_progress((k + 1) / len(steps))
        os.replace(tmp_vocals, vocals_path)
        os.replace(tmp_music, music_path)
    finally:
        for p in (tmp_vocals, tmp_music):
            if os.path.exists(p):
                os.remove(p)
    return vocals_path, music_path


def output_paths(src_path: str) -> Tuple[str, str]:
    """`<tên>_vocals.wav` và `<tên>_music.wav` cạnh tệp media gốc."""
    base = os.path.splitext(src_path)[0]
    return f"{base}_vocals.wav", f"{base}_music.wav"
