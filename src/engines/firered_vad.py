# -*- coding: utf-8 -*-
"""
Engine FireRedVAD (ONNX Runtime) - Chạy thuần ONNX + numpy, không cần PyTorch hay kaldi-native-fbank.
Model nguồn: subthx/firered-vad-onnx (chuyển từ FireRedTeam/FireRedVAD, Apache-2.0).
"""
from __future__ import annotations

import json
import os
import threading
from typing import Callable, Optional

import numpy as np

from src.core.logger import logger
from src.core.types import RuntimePaths

FIRERED_VAD_REPO = "subthx/firered-vad-onnx"
FIRERED_VAD_ONNX = "firered_vad.onnx"
FIRERED_VAD_CMVN = "firered_vad_cmvn.json"
FRAME_SHIFT_MS = 10
FRAME_LENGTH_MS = 25
SAMPLE_RATE = 16000
FRAME_SHIFT_SAMPLES = 160   # 10ms @ 16kHz
FRAME_LENGTH_SAMPLES = 400  # 25ms @ 16kHz
N_FFT = 512
NUM_MEL_BINS = 80
CHUNK_MAX_FRAMES = 6000     # 60 giây (6.000 * 10ms) mỗi lần suy luận ONNX để ổn định RAM/luồng
CHUNK_OVERLAP_FRAMES = 500  # 5 giây gối đầu để giữ ngữ cảnh trạng thái ẩn giữa các chunk dài
VAD_NORM_TARGET_PEAK = 0.85
VAD_NORM_LOWER_PEAK = 0.003
VAD_NORM_UPPER_PEAK = 0.75
VAD_NORM_MAX_GAIN = 12.0


def _build_kaldi_mel_filterbank() -> tuple[np.ndarray, np.ndarray]:
    """Khởi tạo cửa sổ Povey (400,) và ma trận Mel Filterbank chuẩn Kaldi (80, 257) thuần NumPy."""
    povey = (
        0.5 - 0.5 * np.cos(2.0 * np.pi * np.arange(FRAME_LENGTH_SAMPLES, dtype=np.float32) / (FRAME_LENGTH_SAMPLES - 1))
    ) ** np.float32(0.85)

    def _hz_to_mel(freq: np.ndarray | float) -> np.ndarray | float:
        return 1127.0 * np.log(1.0 + np.asarray(freq, dtype=np.float32) / 700.0)

    low_mel = float(_hz_to_mel(20.0))
    high_mel = float(_hz_to_mel(SAMPLE_RATE / 2.0))
    mel_points = np.linspace(low_mel, high_mel, NUM_MEL_BINS + 2, dtype=np.float32)
    fft_freqs = np.arange(N_FFT // 2 + 1, dtype=np.float32) * (float(SAMPLE_RATE) / float(N_FFT))
    fft_mels = _hz_to_mel(fft_freqs)

    fb_mat = np.zeros((NUM_MEL_BINS, N_FFT // 2 + 1), dtype=np.float32)
    for b in range(NUM_MEL_BINS):
        left, center, right = mel_points[b], mel_points[b + 1], mel_points[b + 2]
        up = (fft_mels - left) / max(1e-6, center - left)
        down = (right - fft_mels) / max(1e-6, right - center)
        fb_mat[b, :-1] = np.maximum(0.0, np.minimum(up[:-1], down[:-1]))
    return povey.astype(np.float32), fb_mat.astype(np.float32)


_POVEY_WINDOW, _KALDI_MEL_FB = _build_kaldi_mel_filterbank()


class FireRedVadEngine:
    """Singleton quản lý tải trọng số, trích Fbank 80-dim và hậu xử lý khoảng thoại FireRedVAD."""

    _instance: Optional["FireRedVadEngine"] = None
    _singleton_lock = threading.Lock()

    def __init__(self):
        self._lock = threading.Lock()
        self._session = None
        self._input_name: str = ""
        self._input_ndim: int = 3
        self._means: Optional[np.ndarray] = None
        self._inv_std: Optional[np.ndarray] = None
        self._loaded_dir: str = ""

    @classmethod
    def instance(cls) -> "FireRedVadEngine":
        if cls._instance is None:
            with cls._singleton_lock:
                if cls._instance is None:
                    cls._instance = cls()
        return cls._instance

    @staticmethod
    def default_model_dir() -> str:
        return os.path.join(RuntimePaths.detect().model_dir, "vad", "fireredvad")

    @classmethod
    def is_downloaded(cls, model_dir: Optional[str] = None) -> bool:
        d = model_dir or cls.default_model_dir()
        return (
            os.path.isfile(os.path.join(d, FIRERED_VAD_ONNX))
            and os.path.isfile(os.path.join(d, FIRERED_VAD_CMVN))
        )

    @classmethod
    def ensure_downloaded(
        cls,
        model_dir: Optional[str] = None,
        on_progress: Optional[Callable[[str, float | None], None]] = None,
    ) -> str:
        target_dir = model_dir or cls.default_model_dir()
        if cls.is_downloaded(target_dir):
            return target_dir

        os.makedirs(target_dir, exist_ok=True)
        from huggingface_hub import hf_hub_download

        for idx, fname in enumerate((FIRERED_VAD_CMVN, FIRERED_VAD_ONNX), start=1):
            dst = os.path.join(target_dir, fname)
            if os.path.isfile(dst):
                continue
            if on_progress:
                on_progress(f"Đang tải gói bộ lọc giọng nói ({idx}/2)...", None)
            logger.info(f"[FireRedVAD] Đang tải '{fname}' từ '{FIRERED_VAD_REPO}' -> '{target_dir}'")
            hf_hub_download(
                repo_id=FIRERED_VAD_REPO,
                filename=fname,
                local_dir=target_dir,
            )
        return target_dir

    def _ensure_loaded(
        self,
        model_dir: Optional[str] = None,
        on_progress: Optional[Callable[[str, float | None], None]] = None,
    ) -> None:
        target_dir = self.ensure_downloaded(model_dir=model_dir, on_progress=on_progress)
        if self._session is not None and self._loaded_dir == target_dir:
            return

        import onnxruntime as ort

        with open(os.path.join(target_dir, FIRERED_VAD_CMVN), "r", encoding="utf-8") as f:
            cmvn = json.load(f)
        self._means = np.asarray(cmvn["means"], dtype=np.float64)
        self._inv_std = np.asarray(cmvn["inverse_std_variances"], dtype=np.float64)

        opts = ort.SessionOptions()
        opts.intra_op_num_threads = max(1, min(2, os.cpu_count() or 1))
        opts.inter_op_num_threads = 1
        opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        onnx_path = os.path.join(target_dir, FIRERED_VAD_ONNX)
        from src.engines.ort_providers import create_ort_session
        self._session, active_prov = create_ort_session(onnx_path, sess_options=opts, prefer_gpu=True, tag="FireRedVAD")
        inp = self._session.get_inputs()[0]
        self._input_name = inp.name
        self._input_ndim = len(inp.shape) if inp.shape else 3
        self._loaded_dir = target_dir
        logger.info(f"[FireRedVAD] Đã nạp model ONNX ({active_prov}) từ '{onnx_path}' (ndim={self._input_ndim})")

    def release(self) -> None:
        with self._lock:
            self._session = None
            self._means = None
            self._inv_std = None
            self._loaded_dir = ""

    def extract_fbank(self, audio_f32: np.ndarray) -> np.ndarray:
        """
        Trích đặc trưng Kaldi 80-dim Fbank trên biên độ int16 và chuẩn hoá CMVN.
        Thuần NumPy (vectorized FFT) thay cho kaldi-native-fbank: đã so với kaldi_native_fbank 1.23.3 (dither 0,
        80 bin, 25/10ms) trên 20s PV_04, lệch log-mel lớn nhất 0.0003, cùng số khung. Kèm bù biên độ cho bản thu nhỏ
        tiếng để không bị CMVN đẩy xuống dưới ngưỡng giọng nói (engine đã chuẩn hoá đỉnh nên nhánh này hiếm khi chạy).
        """
        if audio_f32 is None or len(audio_f32) < FRAME_LENGTH_SAMPLES:
            return np.zeros((0, NUM_MEL_BINS), dtype=np.float32)

        arr_f32 = np.asarray(audio_f32, dtype=np.float32)
        if arr_f32.ndim > 1:
            arr_f32 = arr_f32.mean(axis=1)

        max_amp = float(np.max(np.abs(arr_f32))) if arr_f32.size > 0 else 0.0
        gain = 1.0
        if VAD_NORM_LOWER_PEAK < max_amp < VAD_NORM_UPPER_PEAK:
            gain = min(VAD_NORM_MAX_GAIN, VAD_NORM_TARGET_PEAK / max_amp)

        scale = np.float32(32768.0 * gain)
        total_samples = int(arr_f32.shape[0])
        n_frames = 1 + (total_samples - FRAME_LENGTH_SAMPLES) // FRAME_SHIFT_SAMPLES
        if n_frames <= 0:
            return np.zeros((0, NUM_MEL_BINS), dtype=np.float32)

        feat = np.empty((n_frames, NUM_MEL_BINS), dtype=np.float32)
        batch_frames = 3000  # Xử lý theo lô 30 giây (3000 frames) để giữ đỉnh RAM thấp
        eps = np.float32(1.1920929e-7)
        preemph = np.float32(0.97)
        mel_fb_T = _KALDI_MEL_FB.T

        for f_start in range(0, n_frames, batch_frames):
            f_end = min(n_frames, f_start + batch_frames)
            cnt = f_end - f_start
            s_start = f_start * FRAME_SHIFT_SAMPLES
            s_end = s_start + (cnt - 1) * FRAME_SHIFT_SAMPLES + FRAME_LENGTH_SAMPLES
            pcm_slice = np.ascontiguousarray(np.clip(arr_f32[s_start:s_end], -1.0, 1.0) * scale, dtype=np.float32)

            strides = (pcm_slice.strides[0] * FRAME_SHIFT_SAMPLES, pcm_slice.strides[0])
            frames = np.lib.stride_tricks.as_strided(
                pcm_slice,
                shape=(cnt, FRAME_LENGTH_SAMPLES),
                strides=strides,
            ).copy()

            # Kaldi frame extraction: remove_dc_offset=True -> preemph=0.97 -> Povey window
            frames -= np.mean(frames, axis=1, keepdims=True)
            frames[:, 1:] -= preemph * frames[:, :-1]
            frames[:, 0] *= np.float32(1.0 - 0.97)
            frames *= _POVEY_WINDOW

            spec = (np.abs(np.fft.rfft(frames, n=N_FFT, axis=1)) ** 2).astype(np.float32)
            mel_energies = np.maximum(spec @ mel_fb_T, eps)
            feat[f_start:f_end] = np.log(mel_energies)

        means = np.asarray(self._means, dtype=np.float32)
        inv_std = np.asarray(self._inv_std, dtype=np.float32)
        return ((feat - means) * inv_std).astype(np.float32)

    def predict_probs(self, feat: np.ndarray) -> np.ndarray:
        """Suy luận xác suất giọng nói từng frame (10ms/frame) có gối đầu ngữ cảnh 5s giữa các chunk."""
        total = int(feat.shape[0])
        if total == 0 or self._session is None:
            return np.zeros((0,), dtype=np.float32)

        if total <= CHUNK_MAX_FRAMES:
            inp_arr = feat[np.newaxis, :, :] if self._input_ndim == 3 else feat
            out = self._session.run(None, {self._input_name: inp_arr})[0]
            probs = np.squeeze(np.asarray(out, dtype=np.float32))
            if probs.ndim == 0:
                probs = np.array([float(probs)], dtype=np.float32)
            return probs[:total]

        chunks: list[np.ndarray] = []
        step = max(1, CHUNK_MAX_FRAMES - CHUNK_OVERLAP_FRAMES)
        pos = 0
        while pos < total:
            ctx_start = max(0, pos - CHUNK_OVERLAP_FRAMES) if pos > 0 else 0
            end = min(total, pos + step)
            sub = feat[ctx_start:end]
            inp_arr = sub[np.newaxis, :, :] if self._input_ndim == 3 else sub
            out = self._session.run(None, {self._input_name: inp_arr})[0]
            probs = np.squeeze(np.asarray(out, dtype=np.float32))
            if probs.ndim == 0:
                probs = np.array([float(probs)], dtype=np.float32)
            keep_from = pos - ctx_start
            chunks.append(probs[keep_from:sub.shape[0]])
            pos = end
        return np.concatenate(chunks, axis=0) if chunks else np.zeros((0,), dtype=np.float32)

    @staticmethod
    def _postprocess(
        probs: np.ndarray,
        audio_dur_sec: float,
        threshold: float = 0.40,
        min_silence_duration_ms: int = 500,
        speech_pad_ms: int = 300,
        min_speech_duration_ms: int = 200,
        smooth_window_size: int = 5,
    ) -> list[tuple[float, float]]:
        n = int(probs.shape[0])
        if n == 0 or audio_dur_sec <= 0:
            return []

        if smooth_window_size > 1 and n >= smooth_window_size:
            kernel = np.ones(smooth_window_size, dtype=np.float32) / float(smooth_window_size)
            smoothed = np.convolve(probs, kernel, mode="same")
        else:
            smoothed = probs

        # Hysteresis 2 ngưỡng: kích hoạt khi đỉnh đạt onset_th, duy trì đoạn thoại xuống tới offset_th
        # giúp không cắt cụt âm cuối câu, nguyên âm nhẹ hoặc giọng nói nhỏ giữa câu.
        onset_th = float(threshold)
        offset_th = max(0.12, min(onset_th * 0.65, onset_th - 0.12))
        active = smoothed >= offset_th
        if not np.any(active):
            return []

        # Tìm các đoạn liên tiếp [start_frame, end_frame] trên ngưỡng duy trì offset_th
        padded = np.concatenate(([False], active, [False]))
        diffs = np.diff(padded.astype(np.int8))
        raw_starts = np.where(diffs == 1)[0]
        raw_ends = np.where(diffs == -1)[0]

        starts_list: list[int] = []
        ends_list: list[int] = []
        for s_f, e_f in zip(raw_starts.tolist(), raw_ends.tolist()):
            if e_f > s_f and float(np.max(smoothed[s_f:e_f])) >= onset_th:
                starts_list.append(s_f)
                ends_list.append(e_f)

        if not starts_list:
            return []

        min_sil_frames = max(0, int(round(min_silence_duration_ms / FRAME_SHIFT_MS)))
        merged: list[list[int]] = []
        for s_f, e_f in zip(starts_list, ends_list):
            if merged and (s_f - merged[-1][1]) < min_sil_frames:
                merged[-1][1] = e_f
            else:
                merged.append([s_f, e_f])

        min_sp_frames = max(1, int(round(min_speech_duration_ms / FRAME_SHIFT_MS)))
        pad_sec = max(0.0, float(speech_pad_ms) / 1000.0)
        intervals: list[tuple[float, float]] = []
        for s_f, e_f in merged:
            if (e_f - s_f) < min_sp_frames:
                continue
            s_sec = max(0.0, (s_f * FRAME_SHIFT_MS) / 1000.0 - pad_sec)
            e_sec = min(audio_dur_sec, (e_f * FRAME_SHIFT_MS) / 1000.0 + pad_sec)
            if e_sec <= s_sec:
                continue
            if intervals and s_sec <= intervals[-1][1]:
                intervals[-1] = (intervals[-1][0], max(intervals[-1][1], e_sec))
            else:
                intervals.append((s_sec, e_sec))

        return [(round(s, 3), round(e, 3)) for s, e in intervals]

    def detect_speech_timestamps(
        self,
        audio_f32: np.ndarray,
        threshold: float = 0.40,
        min_silence_duration_ms: int = 500,
        speech_pad_ms: int = 300,
        min_speech_duration_ms: int = 200,
        smooth_window_size: int = 5,
        model_dir: Optional[str] = None,
        on_progress: Optional[Callable[[str, float | None], None]] = None,
    ) -> list[tuple[float, float]]:
        """Phát hiện danh sách đoạn thoại [(start_sec, end_sec), ...] trên PCM float32 16kHz."""
        if audio_f32 is None or len(audio_f32) == 0:
            return []
        arr_f32 = np.asarray(audio_f32, dtype=np.float32)
        audio_dur_sec = float(len(arr_f32)) / float(SAMPLE_RATE)
        with self._lock:
            self._ensure_loaded(model_dir=model_dir, on_progress=on_progress)
            feat = self.extract_fbank(arr_f32)
            probs = self.predict_probs(feat)

        clamped_th = min(0.95, max(0.05, float(threshold)))
        sil_ms = max(0, int(min_silence_duration_ms))
        pad_ms = max(0, int(speech_pad_ms))
        min_sp_ms = max(0, int(min_speech_duration_ms))
        smooth_w = max(1, int(smooth_window_size))

        intervals = self._postprocess(
            probs=probs,
            audio_dur_sec=audio_dur_sec,
            threshold=clamped_th,
            min_silence_duration_ms=sil_ms,
            speech_pad_ms=pad_ms,
            min_speech_duration_ms=min_sp_ms,
            smooth_window_size=smooth_w,
        )

        # Fallback thích ứng: nếu ngưỡng hiện tại quá gắt khiến mất sạch (hoặc < 2% thời lượng) trên file có âm thanh
        covered_sec = sum(e - s for s, e in intervals)
        if audio_dur_sec > 0.5 and covered_sec < min(0.4, audio_dur_sec * 0.02):
            rms = float(np.sqrt(np.mean(arr_f32 ** 2))) if arr_f32.size > 0 else 0.0
            max_prob = float(np.max(probs)) if probs.size > 0 else 0.0
            if rms > 0.002 and max_prob >= 0.15:
                relaxed_th = max(0.15, min(clamped_th * 0.55, max_prob * 0.75))
                relaxed = self._postprocess(
                    probs=probs,
                    audio_dur_sec=audio_dur_sec,
                    threshold=relaxed_th,
                    min_silence_duration_ms=max(250, sil_ms),
                    speech_pad_ms=max(300, pad_ms),
                    min_speech_duration_ms=min(150, min_sp_ms),
                    smooth_window_size=smooth_w,
                )
                if relaxed:
                    logger.info(
                        f"[FireRedVAD] Ngưỡng {clamped_th:.2f} quá gắt -> tự hạ ngưỡng thích ứng {relaxed_th:.2f} "
                        f"(thu được {len(relaxed)} đoạn thoại)."
                    )
                    return relaxed
        return intervals
