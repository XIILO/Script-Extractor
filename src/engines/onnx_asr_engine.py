# -*- coding: utf-8 -*-
"""
Các Speech-to-Text Engine chạy thuần ONNX Runtime + NumPy (không thêm thư viện bên ngoài ABI).
Hiện hỗ trợ: SenseVoice Small INT8 (Anh / Trung / Nhật / Hàn / Quảng Đông) tối ưu cho CPU.
"""
from __future__ import annotations

import json
import os
import re
from typing import Any, Callable, Iterable

import numpy as np

from src.audio import media_io
from src.core.logger import logger
from src.core.types import ProcessingOptions, TranscriptionInfo, TranscriptionSegment
from src.engines import ort_providers
from src.engines.base_engine import BaseOnnxEngine, EngineCapabilities, TranscriptionCancelled
from src.engines.firered_vad import SAMPLE_RATE, extract_kaldi_fbank

SENSEVOICE_MODEL_FILE = "model.int8.onnx"
SENSEVOICE_TOKENS_FILE = "tokens.txt"
MOONSHINE_ENCODER_FILE = "encoder_model_int8.onnx"
MOONSHINE_DECODER_FILE = "decoder_model_int8.onnx"
MOONSHINE_TOKENIZER_FILE = "tokenizer.json"
MOONSHINE_CONFIG_FILE = "config.json"
_TAG_RE = re.compile(r"<\|[^|>]+\|>")


def is_sensevoice_dir(model_dir: str) -> bool:
    """True nếu thư mục chứa đủ bộ tệp SenseVoice ONNX (`model.int8.onnx` + `tokens.txt`)."""
    return (
        bool(model_dir)
        and os.path.isfile(os.path.join(model_dir, SENSEVOICE_MODEL_FILE))
        and os.path.isfile(os.path.join(model_dir, SENSEVOICE_TOKENS_FILE))
    )


def is_moonshine_dir(model_dir: str) -> bool:
    """True nếu thư mục chứa đủ bộ tệp Moonshine ONNX (`encoder_model_int8.onnx` + `decoder_model_int8.onnx` + `tokenizer.json`)."""
    return (
        bool(model_dir)
        and os.path.isfile(os.path.join(model_dir, MOONSHINE_ENCODER_FILE))
        and os.path.isfile(os.path.join(model_dir, MOONSHINE_DECODER_FILE))
        and os.path.isfile(os.path.join(model_dir, MOONSHINE_TOKENIZER_FILE))
        and os.path.isfile(os.path.join(model_dir, MOONSHINE_CONFIG_FILE))
    )


def _load_tokens(tokens_path: str) -> dict[int, str]:
    vocab: dict[int, str] = {}
    with open(tokens_path, "r", encoding="utf-8") as f:
        for idx, line in enumerate(f):
            raw = line.rstrip("\r\n")
            if not raw:
                continue
            parts = raw.rsplit(" ", 1)
            if len(parts) == 2 and parts[1].isdigit():
                vocab[int(parts[1])] = parts[0]
            else:
                vocab[idx] = raw
    return vocab


def _apply_lfr(feat: np.ndarray, window_size: int, window_shift: int) -> np.ndarray:
    """Gom khung Low Frame Rate (mặc định 7x6 -> 560 chiều) chuẩn SenseVoice."""
    n_frames = int(feat.shape[0])
    if n_frames == 0:
        return np.zeros((0, feat.shape[1] * window_size), dtype=np.float32)
    pad_left = max(0, (window_size - 1) // 2)
    padded = np.pad(feat, ((pad_left, window_size - 1), (0, 0)), mode="edge")
    out_frames = max(1, (n_frames + window_shift - 1) // window_shift)
    rows = [
        padded[i * window_shift : i * window_shift + window_size].reshape(-1)
        for i in range(out_frames)
    ]
    return np.asarray(rows, dtype=np.float32)


def _parse_float_vector(raw: str) -> np.ndarray | None:
    if not raw:
        return None
    vals = [float(x) for x in raw.replace(",", " ").split() if x]
    return np.asarray(vals, dtype=np.float32) if vals else None


def _ctc_greedy_decode(token_ids: np.ndarray, vocab: dict[int, str], blank_id: int = 0) -> tuple[str, str | None]:
    """Giải mã CTC greedy, tách thẻ ngôn ngữ SenseVoice (nếu có) và gộp text sạch."""
    collapsed: list[str] = []
    prev = -1
    for tid in token_ids.tolist():
        if tid != prev and tid != blank_id:
            tok = vocab.get(int(tid), "")
            if tok:
                collapsed.append(tok)
        prev = int(tid)
    raw_text = "".join(collapsed).replace("▁", " ")
    lang_match = re.search(r"<\|(zh|en|ja|ko|yue)\|>", raw_text)
    detected_lang = lang_match.group(1) if lang_match else None
    clean_text = re.sub(r"\s+", " ", _TAG_RE.sub("", raw_text)).strip()
    return clean_text, detected_lang


class OnnxSenseVoiceEngine(BaseOnnxEngine):
    """Engine STT SenseVoice Small INT8 chạy thuần ONNX Runtime trên CPU."""

    capabilities: EngineCapabilities = EngineCapabilities(
        provides_word_timestamps=False,
        supports_language_probe=False,
        supports_language_regions=False,
        needs_vad_chunking=True,
        supports_non_latin_words=True,
        supports_compute_type=False,
        supports_beam_decoding=False,
        supports_initial_prompt=False,
        supports_gpu_acceleration=True,
        always_uses_cpu_threads=True,
        runtime_label="ONNX Runtime (GPU / CPU)",
    )

    def __init__(self):
        super().__init__()
        self._vocab: dict[int, str] = {}
        self._meta: dict[str, str] = {}
        self._neg_mean: np.ndarray | None = None
        self._inv_stddev: np.ndarray | None = None
        self._lfr_m: int = 7
        self._lfr_n: int = 6
        self._last_threads: int = 0
        self._last_prefer_gpu: bool | None = None

    def _ensure_loaded(self, model_dir: str, options: ProcessingOptions) -> None:
        valid_dir = self.validate_model_files(model_dir, (SENSEVOICE_MODEL_FILE, SENSEVOICE_TOKENS_FILE))
        cpu_threads = ort_providers.default_onnx_cpu_threads(getattr(options, "cpu_threads", 0))
        prefer_gpu = ort_providers.resolve_prefer_gpu(getattr(options, "device", "auto"))
        if (
            self._session is not None
            and self._loaded_dir == valid_dir
            and self._last_threads == cpu_threads
            and self._last_prefer_gpu == prefer_gpu
        ):
            return

        self.release()
        model_path = os.path.join(valid_dir, SENSEVOICE_MODEL_FILE)
        tokens_path = os.path.join(valid_dir, SENSEVOICE_TOKENS_FILE)
        opts = ort_providers.build_onnx_session_options(cpu_threads=cpu_threads, allow_spinning=True)
        sess, active_prov = ort_providers.create_ort_session(
            model_path, sess_options=opts, prefer_gpu=prefer_gpu, tag="SenseVoiceONNX"
        )
        meta = dict(sess.get_modelmeta().custom_metadata_map or {})
        self._vocab = _load_tokens(tokens_path)
        self._meta = meta
        self._neg_mean = _parse_float_vector(meta.get("neg_mean", ""))
        self._inv_stddev = _parse_float_vector(meta.get("inv_stddev", ""))
        self._lfr_m = int(meta.get("lfr_window_size", 7) or 7)
        self._lfr_n = int(meta.get("lfr_window_shift", 6) or 6)
        self._session = sess
        self._loaded_dir = valid_dir
        self._last_threads = cpu_threads
        self._last_prefer_gpu = prefer_gpu
        logger.info(f"[SenseVoiceONNX] Đã nạp '{SENSEVOICE_MODEL_FILE}' ({active_prov}, threads={cpu_threads})")

    def _resolve_int_scalar(self, name: str, default_val: int, dtype_str: str) -> np.ndarray:
        dtype = np.int32 if "int32" in dtype_str else np.int64
        return np.array([int(self._meta.get(name, default_val))], dtype=dtype)

    def _language_id(self, language_code: str | None, dtype_str: str) -> np.ndarray:
        code = (language_code or "auto").strip().lower()
        key = f"lang_{code}" if f"lang_{code}" in self._meta else "lang_auto"
        return self._resolve_int_scalar(key, 0, dtype_str)

    @staticmethod
    def _load_audio_16k(audio_path: Any) -> np.ndarray:
        if isinstance(audio_path, np.ndarray):
            arr = np.asarray(audio_path, dtype=np.float32)
            return arr.mean(axis=1) if arr.ndim > 1 else arr
        samples = media_io.get_audio_samples_float32(str(audio_path))
        if samples is None:
            return np.zeros((0,), dtype=np.float32)
        return np.asarray(samples, dtype=np.float32)

    def transcribe(
        self,
        audio_path: Any,
        options: ProcessingOptions,
        on_progress: Callable[[str, float | None], None] | None = None,
        cancel_event: Any = None,
    ) -> tuple[Iterable[TranscriptionSegment], TranscriptionInfo]:
        if cancel_event and cancel_event.is_set():
            raise TranscriptionCancelled("Đã hủy trước khi nhận dạng SenseVoice ONNX.")

        notify = on_progress or (lambda _m, _p=None: None)
        arr = self._load_audio_16k(audio_path)
        dur = float(len(arr)) / float(SAMPLE_RATE) if arr.size > 0 else 0.0
        if arr.size < 400:
            return [], TranscriptionInfo(language=options.language_code, duration=dur)

        with self._lock:
            self._ensure_loaded(options.model_size, options)
            if cancel_event and cancel_event.is_set():
                raise TranscriptionCancelled("Đã hủy quá trình giải mã SenseVoice ONNX.")

            notify("Đang giải mã bằng SenseVoice ONNX (CPU)...", None)
            fbank = extract_kaldi_fbank(arr, scale=32768.0)
            lfr = _apply_lfr(fbank, self._lfr_m, self._lfr_n)
            if lfr.shape[0] == 0:
                return [], TranscriptionInfo(language=options.language_code, duration=dur)
            if self._neg_mean is not None and self._inv_stddev is not None and lfr.shape[1] == self._neg_mean.shape[0]:
                lfr = (lfr + self._neg_mean) * self._inv_stddev

            inps = self._session.get_inputs()
            len_dtype = np.int32 if "int32" in inps[1].type else np.int64
            feed = {
                inps[0].name: lfr[np.newaxis, :, :],
                inps[1].name: np.array([lfr.shape[0]], dtype=len_dtype),
            }
            if len(inps) > 2:
                feed[inps[2].name] = self._language_id(options.language_code, inps[2].type)
            if len(inps) > 3:
                feed[inps[3].name] = self._resolve_int_scalar("with_itn", 14, inps[3].type)

            logits = self._session.run(None, feed)[0]

        if cancel_event and cancel_event.is_set():
            raise TranscriptionCancelled("Đã hủy quá trình giải mã SenseVoice ONNX.")

        token_ids = np.argmax(np.asarray(logits)[0], axis=-1)
        text, detected_lang = _ctc_greedy_decode(token_ids, self._vocab)
        if not text:
            return [], TranscriptionInfo(language=detected_lang or options.language_code, duration=dur)

        return [
            TranscriptionSegment(
                start=0.0,
                end=round(dur, 3),
                text=text,
                words=None,
            )
        ], TranscriptionInfo(language=detected_lang or options.language_code, duration=dur)


class OnnxMoonshineEngine(BaseOnnxEngine):
    """Engine STT Moonshine ONNX INT8 siêu nhẹ cho CPU (nhận thẳng PCM 16kHz)."""

    capabilities: EngineCapabilities = EngineCapabilities(
        provides_word_timestamps=False,
        supports_language_probe=False,
        supports_language_regions=False,
        needs_vad_chunking=True,
        supports_non_latin_words=True,
        supports_compute_type=False,
        supports_beam_decoding=False,
        supports_initial_prompt=False,
        supports_gpu_acceleration=True,
        always_uses_cpu_threads=True,
        runtime_label="ONNX Runtime (GPU / CPU)",
    )

    def __init__(self):
        super().__init__()
        self._decoder_session: Any = None
        self._tokenizer: Any = None
        self._bos_id: int = 1
        self._eos_id: int = 2
        self._max_pos: int = 512
        self._last_threads: int = 0
        self._last_prefer_gpu: bool | None = None

    def release(self) -> None:
        with self._lock:
            self._decoder_session = None
            self._tokenizer = None
            super().release()

    def _ensure_loaded(self, model_dir: str, options: ProcessingOptions) -> None:
        valid_dir = self.validate_model_files(
            model_dir,
            (MOONSHINE_ENCODER_FILE, MOONSHINE_DECODER_FILE, MOONSHINE_TOKENIZER_FILE, MOONSHINE_CONFIG_FILE),
        )
        cpu_threads = ort_providers.default_onnx_cpu_threads(getattr(options, "cpu_threads", 0))
        prefer_gpu = ort_providers.resolve_prefer_gpu(getattr(options, "device", "auto"))
        if (
            self._session is not None
            and self._decoder_session is not None
            and self._loaded_dir == valid_dir
            and self._last_threads == cpu_threads
            and self._last_prefer_gpu == prefer_gpu
        ):
            return

        self.release()
        from tokenizers import Tokenizer

        with open(os.path.join(valid_dir, MOONSHINE_CONFIG_FILE), "r", encoding="utf-8") as f:
            cfg = json.load(f)
        self._bos_id = int(cfg.get("decoder_start_token_id", cfg.get("bos_token_id", 1)))
        self._eos_id = int(cfg.get("eos_token_id", 2))
        self._max_pos = max(32, int(cfg.get("max_position_embeddings", 512) or 512))
        self._tokenizer = Tokenizer.from_file(os.path.join(valid_dir, MOONSHINE_TOKENIZER_FILE))

        opts = ort_providers.build_onnx_session_options(cpu_threads=cpu_threads, allow_spinning=True)
        enc_path = os.path.join(valid_dir, MOONSHINE_ENCODER_FILE)
        dec_path = os.path.join(valid_dir, MOONSHINE_DECODER_FILE)
        enc_sess, active_prov = ort_providers.create_ort_session(
            enc_path, sess_options=opts, prefer_gpu=prefer_gpu, tag="MoonshineEnc"
        )
        dec_sess, _ = ort_providers.create_ort_session(
            dec_path, sess_options=opts, prefer_gpu=prefer_gpu, tag="MoonshineDec"
        )
        self._session = enc_sess
        self._decoder_session = dec_sess
        self._loaded_dir = valid_dir
        self._last_threads = cpu_threads
        self._last_prefer_gpu = prefer_gpu
        logger.info(f"[MoonshineONNX] Đã nạp '{valid_dir}' ({active_prov}, threads={cpu_threads})")

    def transcribe(
        self,
        audio_path: Any,
        options: ProcessingOptions,
        on_progress: Callable[[str, float | None], None] | None = None,
        cancel_event: Any = None,
    ) -> tuple[Iterable[TranscriptionSegment], TranscriptionInfo]:
        if cancel_event and cancel_event.is_set():
            raise TranscriptionCancelled("Đã hủy trước khi nhận dạng Moonshine ONNX.")

        notify = on_progress or (lambda _m, _p=None: None)
        arr = OnnxSenseVoiceEngine._load_audio_16k(audio_path)
        dur = float(len(arr)) / float(SAMPLE_RATE) if arr.size > 0 else 0.0
        if arr.size < 400:
            return [], TranscriptionInfo(language=options.language_code, duration=dur)

        with self._lock:
            self._ensure_loaded(options.model_size, options)
            if cancel_event and cancel_event.is_set():
                raise TranscriptionCancelled("Đã hủy quá trình giải mã Moonshine ONNX.")

            notify("Đang giải mã bằng Moonshine ONNX (CPU)...", None)
            enc_inp_name = self._session.get_inputs()[0].name
            enc_hidden = self._session.run(None, {enc_inp_name: arr[np.newaxis, :]})[0]

            dec_inps = self._decoder_session.get_inputs()
            ids_name = next((i.name for i in dec_inps if "input_ids" in i.name), dec_inps[0].name)
            enc_name = next((i.name for i in dec_inps if "encoder" in i.name), dec_inps[1].name)

            max_tokens = min(self._max_pos - 1, max(16, int(dur * 13) + 12))
            tokens = [self._bos_id]
            repeat_run = 0
            last_tok = -1
            for _ in range(max_tokens):
                if cancel_event and cancel_event.is_set():
                    raise TranscriptionCancelled("Đã hủy quá trình giải mã Moonshine ONNX.")
                logits = self._decoder_session.run(
                    None,
                    {
                        ids_name: np.array([tokens], dtype=np.int64),
                        enc_name: enc_hidden,
                    },
                )[0]
                next_id = int(np.argmax(np.asarray(logits)[0, -1, :]))
                if next_id == self._eos_id:
                    break
                repeat_run = (repeat_run + 1) if next_id == last_tok else 0
                if repeat_run >= 5:
                    break
                last_tok = next_id
                tokens.append(next_id)

            text = (self._tokenizer.decode(tokens[1:], skip_special_tokens=True) or "").strip()

        if not text:
            return [], TranscriptionInfo(language=options.language_code, duration=dur)
        return [
            TranscriptionSegment(
                start=0.0,
                end=round(dur, 3),
                text=text,
                words=None,
            )
        ], TranscriptionInfo(language=options.language_code, duration=dur)
