# -*- coding: utf-8 -*-
"""
Đổi tốc độ âm thanh giữ nguyên cao độ bằng WSOLA (Waveform Similarity Overlap-Add, Verhelst & Roelands 1993).

Đổi tốc độ kiểu đơn giản (resample) làm giọng cao/trầm như chipmunk; OLA thường thì giữ cao độ nhưng các khung ghép
lệch pha tạo tiếng rè/lặp. WSOLA trước khi ghép mỗi khung sẽ dò quanh vị trí danh nghĩa (±TOLERANCE) để tìm đoạn
giống nhất với "phần nối tiếp tự nhiên" của khung trước, nên chỗ nối liền pha và giọng không méo.
Viết bằng numpy để không thêm thư viện (rubberband/librosa); đủ tốt cho giọng nói ở 16kHz mono.
"""
import numpy as np

FRAME_SEC = 0.020       # Khung 20ms: đủ dài chứa vài chu kỳ cao độ giọng nói, đủ ngắn để không nhoè âm tiết
TOLERANCE_SEC = 0.008   # Vùng dò ±8ms: lớn hơn một chu kỳ cao độ giọng trầm (~125Hz) để luôn tìm được điểm cùng pha


def wsola_stretch(pcm: np.ndarray, speed: float, sample_rate: int = 16000) -> np.ndarray:
    """
    speed > 1 nhanh hơn (ngắn lại), < 1 chậm hơn. Trả về int16 dài ≈ len(pcm) / speed.
    """
    if len(pcm) == 0 or abs(speed - 1.0) < 1e-3:
        return pcm

    x = pcm.astype(np.float32)
    n = int(sample_rate * FRAME_SEC)
    hs = n // 2                      # Bước ghép đầu ra (50% chồng lấn)
    ha = hs * speed                  # Bước đọc đầu vào
    tol = int(sample_rate * TOLERANCE_SEC)
    # Hann tuần hoàn: chồng 50% cộng lại đúng bằng 1, không tạo gợn biên độ
    win = (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(n) / n)).astype(np.float32)

    out_len = int(len(x) / speed)
    n_frames = out_len // hs + 1
    # Đệm 0 hai đầu để vùng dò (lệch âm ở đầu, vượt cuối) không phải xử lý biên riêng
    xp = np.concatenate([np.zeros(tol, np.float32), x, np.zeros(n + 2 * tol + int(ha) * 2 + hs, np.float32)])

    y = np.zeros(n_frames * hs + n, np.float32)
    wsum = np.zeros_like(y)
    prev = tol
    for k in range(n_frames):
        nominal = int(round(k * ha)) + tol
        if k == 0:
            pos = nominal
        else:
            # Khung chọn được phải giống nhất với đoạn nối tiếp tự nhiên của khung trước
            template = xp[prev + hs: prev + hs + n]
            lo = nominal - tol
            corr = np.correlate(xp[lo: lo + n + 2 * tol], template, mode="valid")
            pos = lo + int(np.argmax(corr))
        o = k * hs
        y[o: o + n] += xp[pos: pos + n] * win
        wsum[o: o + n] += win
        prev = pos

    # Mép đầu/cuối chỉ có nửa cửa sổ: chia cho tổng cửa sổ để không bị nhỏ dần
    np.divide(y, wsum, out=y, where=wsum > 1e-3)
    return np.clip(y[:out_len], -32768, 32767).astype(np.int16)
