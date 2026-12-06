# -*- coding: utf-8 -*-
"""
CTC Forced Aligner chạy thuần trên ONNX Runtime + NumPy (không cần PyTorch).
Sử dụng mô hình Meta MMS-300M Forced Alignment (`model_uint8.onnx` + `vocab.json`)
để căn chỉnh mốc thời gian chính xác từng từ (~15-25ms) từ văn bản Whisper đã giải mã.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import threading
import time
import unicodedata
import urllib.error
import urllib.request
from typing import Callable, Dict, List, Optional, Tuple

import numpy as np

from src.core.logger import logger
from src.core.types import SubtitleBlock, TranscriptionSegment, Word
from src.core.utils import physical_cpu_cores

SAMPLE_RATE = 16000
MODEL_FILENAME = "model_uint8.onnx"
VOCAB_FILENAME = "vocab.json"
SPECIAL_TOKENS = {"<blank>", "<pad>", "</s>", "<unk>"}

MMS_FA_REPO = "onnx-community/mms-300m-1130-forced-aligner-ONNX"
MMS_FA_BASE_URL = f"https://huggingface.co/{MMS_FA_REPO}/resolve/main"
MMS_FA_FILES: Tuple[Tuple[str, str, str, int], ...] = (
    (VOCAB_FILENAME, "vocab.json", "0ff83fc9d044537f7c72d92db15b04917f1e50cada799957963bca61e4305971", 351),
    (MODEL_FILENAME, "onnx/model_uint8.onnx", "dc79e3bd48bffa9b4fb850d6195710d4eeb13e2fdf1f521eccbca512ab530254", 317341762),
)


class CTCForcedAligner:
    """Căn chỉnh mốc từ bằng CTC Viterbi trên ONNX Runtime."""

    _session_lock = threading.Lock()
    _download_lock = threading.Lock()
    _session_cache: Dict[str, Tuple[object, Dict[str, int], int]] = {}

    def __init__(self, model_dir: str, cpu_threads: int = 0):
        self.model_dir = os.path.abspath(model_dir)
        # 0 = tự lấy số nhân thật, cùng quy ước với ProcessingOptions.cpu_threads
        self.cpu_threads = max(1, int(cpu_threads or physical_cpu_cores()))
        self._session, self._vocab, self._blank_id = self._get_or_load(self.model_dir, self.cpu_threads)

    @staticmethod
    def default_model_dir(models_root: str) -> str:
        return os.path.join(models_root, "aligner", "mms_fa")

    @classmethod
    def is_available(cls, models_root: str) -> bool:
        d = cls.default_model_dir(models_root)
        return (
            os.path.isfile(os.path.join(d, MODEL_FILENAME))
            and os.path.isfile(os.path.join(d, VOCAB_FILENAME))
        )

    @classmethod
    def ensure_downloaded(
        cls,
        models_root: str,
        on_progress: Optional[Callable[[str], None]] = None,
        cancel_event: object = None,
        timeout: float = 30.0,
    ) -> str:
        """
        Tự động tải bộ model MMS-300M (vocab.json + model_uint8.onnx ~303 MB) nếu máy khách chưa có.
        Ghi file tạm `.part`, kiểm tra SHA-256 trước khi hoán đổi atomic để không bao giờ để lại tệp hỏng.
        """
        target_dir = cls.default_model_dir(models_root)
        if cls.is_available(models_root):
            return target_dir

        with cls._download_lock:
            if cls.is_available(models_root):
                return target_dir
            os.makedirs(target_dir, exist_ok=True)
            for fname, remote_rel, expected_sha, approx_size in MMS_FA_FILES:
                dst = os.path.join(target_dir, fname)
                if os.path.isfile(dst) and os.path.getsize(dst) > 0:
                    continue
                url = f"{MMS_FA_BASE_URL}/{remote_rel}"
                part_path = dst + ".part"
                last_err: Optional[Exception] = None
                for attempt in range(3):
                    if cancel_event is not None and cancel_event.is_set():
                        raise InterruptedError("Đã hủy tải gói dữ liệu căn mốc từ.")
                    try:
                        if on_progress:
                            on_progress("Đang tải gói dữ liệu căn mốc từ...")
                        logger.info(f"[CTCAligner] Đang tải '{fname}' từ {url} -> '{target_dir}'")
                        req = urllib.request.Request(url, headers={"User-Agent": "ScriptExtractor/1.0"})
                        h = hashlib.sha256()
                        downloaded = 0
                        last_emit = 0.0
                        with urllib.request.urlopen(req, timeout=timeout) as resp, open(part_path, "wb") as out_f:
                            total = int(resp.headers.get("Content-Length") or approx_size or 0)
                            while True:
                                if cancel_event is not None and cancel_event.is_set():
                                    raise InterruptedError("Đã hủy tải gói dữ liệu căn mốc từ.")
                                chunk = resp.read(262144)
                                if not chunk:
                                    break
                                out_f.write(chunk)
                                h.update(chunk)
                                downloaded += len(chunk)
                                now = time.monotonic()
                                if on_progress and total > 1024 * 1024 and (now - last_emit >= 0.25 or downloaded >= total):
                                    pct = min(100, int(downloaded * 100 / total))
                                    mb_done = downloaded / (1024 * 1024)
                                    mb_tot = total / (1024 * 1024)
                                    on_progress(f"Đang tải gói dữ liệu căn mốc từ ({pct}% — {mb_done:.0f}/{mb_tot:.0f} MB)...")
                                    last_emit = now
                        actual_sha = h.hexdigest().lower()
                        if expected_sha and actual_sha != expected_sha.lower():
                            raise ValueError(
                                f"Sai mã kiểm tra SHA-256 cho {fname} (kỳ vọng {expected_sha[:12]}, nhận {actual_sha[:12]})."
                            )
                        os.replace(part_path, dst)
                        logger.info(f"[CTCAligner] Đã tải xong '{fname}' ({downloaded} bytes).")
                        last_err = None
                        break
                    except InterruptedError:
                        if os.path.exists(part_path):
                            try:
                                os.remove(part_path)
                            except OSError:
                                pass
                        raise
                    except Exception as ex:
                        last_err = ex
                        if os.path.exists(part_path):
                            try:
                                os.remove(part_path)
                            except OSError:
                                pass
                        if attempt < 2:
                            time.sleep(1.0 * (attempt + 1))
                if last_err is not None:
                    raise last_err
        return target_dir

    @classmethod
    def _get_or_load(cls, model_dir: str, cpu_threads: int):
        with cls._session_lock:
            cached = cls._session_cache.get(model_dir)
            if cached is not None:
                return cached

            import onnxruntime as ort

            model_path = os.path.join(model_dir, MODEL_FILENAME)
            vocab_path = os.path.join(model_dir, VOCAB_FILENAME)
            if not os.path.isfile(model_path) or not os.path.isfile(vocab_path):
                raise FileNotFoundError(f"Thiếu model hoặc vocab MMS-FA tại: {model_dir}")

            with open(vocab_path, "r", encoding="utf-8") as f:
                vocab: Dict[str, int] = json.load(f)

            blank_id = int(vocab.get("<blank>", 0))

            opts = ort.SessionOptions()
            opts.intra_op_num_threads = cpu_threads
            opts.inter_op_num_threads = 1
            opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL

            t0 = time.perf_counter()
            from src.engines.ort_providers import create_ort_session
            sess, active_prov = create_ort_session(model_path, sess_options=opts, prefer_gpu=True, tag="CTCAligner")
            logger.info(f"[CTCAligner] Đã nạp '{MODEL_FILENAME}' ({active_prov}) trong {time.perf_counter() - t0:.2f}s")

            entry = (sess, vocab, blank_id)
            cls._session_cache[model_dir] = entry
            return entry

    def _normalize_word(self, word: str) -> str:
        """Chuẩn hoá từ (bỏ dấu tiếng Việt/Latin, giữ đ->d, bỏ dấu câu) về tập ký tự vocab MMS-FA."""
        if not word:
            return ""
        w = word.replace("đ", "d").replace("Đ", "d").lower()
        decomposed = unicodedata.normalize("NFKD", w)
        chars = [
            ch for ch in decomposed
            if unicodedata.category(ch) != "Mn" and ch in self._vocab and ch not in SPECIAL_TOKENS
        ]
        return "".join(chars)

    def is_alignable_text(self, text: str) -> bool:
        """Kiểm tra văn bản có đủ ký tự Latin/Việt thuộc vocab MMS-FA không (bảo vệ đoạn CJK/phi-Latin)."""
        alpha_chars = [ch for ch in (text or "") if ch.isalpha()]
        if not alpha_chars:
            return False
        supported = sum(1 for ch in alpha_chars if self._normalize_word(ch))
        return (supported / len(alpha_chars)) >= 0.5

    @staticmethod
    def _log_softmax(logits: np.ndarray) -> np.ndarray:
        m = np.max(logits, axis=-1, keepdims=True)
        shifted = logits - m
        return shifted - np.log(np.sum(np.exp(shifted), axis=-1, keepdims=True) + 1e-12)

    @staticmethod
    def _viterbi_align(
        log_probs: np.ndarray,
        target_ids: List[int],
        blank_id: int = 0,
    ) -> List[Tuple[int, int, float]]:
        """
        Thuật toán CTC Viterbi: khớp chuỗi ký tự `target_ids` vào ma trận `log_probs` [T, V].
        Trả về danh sách (start_frame, end_frame, mean_prob) tương ứng từng ký tự trong `target_ids`.
        """
        T = int(log_probs.shape[0])
        L = len(target_ids)
        if L == 0 or T == 0:
            return []

        # Chuỗi mở rộng: [blank, c0, blank, c1, ..., blank], độ dài S = 2*L + 1
        S = 2 * L + 1
        ext = np.full(S, blank_id, dtype=np.int32)
        ext[1::2] = np.asarray(target_ids, dtype=np.int32)

        if T < L:
            # Đoạn âm thanh quá ngắn so với số ký tự: chia đều tuyến tính để không lỗi
            step = T / float(L)
            return [(int(i * step), max(int(i * step) + 1, int((i + 1) * step)), 0.5) for i in range(L)]

        neg_inf = -1e9
        dp = np.full(S, neg_inf, dtype=np.float32)
        dp[0] = log_probs[0, ext[0]]
        if S > 1:
            dp[1] = log_probs[0, ext[1]]

        backptr = np.zeros((T, S), dtype=np.int16)
        can_skip = np.zeros(S, dtype=bool)
        if S > 2:
            can_skip[2:] = (ext[2:] != blank_id) & (ext[2:] != ext[:-2])

        idx_all = np.arange(S, dtype=np.int16)
        for t in range(1, T):
            emit = log_probs[t, ext]
            stay = dp
            step1 = np.empty(S, dtype=np.float32)
            step1[0] = neg_inf
            step1[1:] = dp[:-1]

            step2 = np.full(S, neg_inf, dtype=np.float32)
            step2[2:] = np.where(can_skip[2:], dp[:-2], neg_inf)

            # Chọn nhánh lớn nhất trong {stay (0), step1 (1), step2 (2)}
            best = stay
            src = idx_all.copy()

            m1 = step1 > best
            best = np.where(m1, step1, best)
            src = np.where(m1, np.maximum(0, idx_all - 1), src)

            m2 = step2 > best
            best = np.where(m2, step2, best)
            src = np.where(m2, np.maximum(0, idx_all - 2), src)

            dp = best + emit
            backptr[t] = src

        # Chọn trạng thái kết thúc tốt nhất (blank cuối hoặc ký tự cuối)
        last_s = S - 1 if (S == 1 or dp[S - 1] >= dp[S - 2]) else S - 2
        path = np.empty(T, dtype=np.int16)
        cur = int(last_s)
        for t in range(T - 1, -1, -1):
            path[t] = cur
            cur = int(backptr[t, cur])

        # Gom khung thời gian cho từng ký tự trong một lượt O(T) và chỉ tính exp trên đường đi Viterbi
        path_probs = np.exp(log_probs[np.arange(T), ext[path]])
        first_f = np.full(S, -1, dtype=np.int32)
        last_f = np.full(S, -1, dtype=np.int32)
        prob_sum = np.zeros(S, dtype=np.float64)
        counts = np.zeros(S, dtype=np.int32)
        for t_idx in range(T):
            st = int(path[t_idx])
            if first_f[st] == -1:
                first_f[st] = t_idx
            last_f[st] = t_idx
            prob_sum[st] += float(path_probs[t_idx])
            counts[st] += 1

        spans: List[Tuple[int, int, float]] = []
        for i in range(L):
            state_idx = 2 * i + 1
            cnt = int(counts[state_idx])
            if cnt > 0:
                sf = int(first_f[state_idx])
                ef = int(last_f[state_idx]) + 1
                p = float(prob_sum[state_idx] / cnt)
            else:
                # Dự phòng nếu Viterbi bỏ qua (rất hiếm khi T >= L)
                prev_end = spans[-1][1] if spans else 0
                sf = min(T - 1, prev_end)
                ef = min(T, sf + 1)
                p = 0.25
            spans.append((sf, ef, p))
        return spans

    def _run_window_log_probs(self, audio_16k: np.ndarray, s_pad: float, e_pad: float) -> Optional[np.ndarray]:
        """Chạy ONNX forward pass một lần cho cửa sổ [s_pad, e_pad] và trả về ma trận log_probs [T, V]."""
        i1 = int(round(s_pad * SAMPLE_RATE))
        i2 = int(round(e_pad * SAMPLE_RATE))
        chunk = np.asarray(audio_16k[i1:i2], dtype=np.float32)
        if chunk.size < 400:  # < 25ms
            return None

        mean = float(np.mean(chunk))
        std = float(np.std(chunk))
        norm_chunk = ((chunk - mean) / (std + 1e-7)).astype(np.float32, copy=False)

        input_name = self._session.get_inputs()[0].name
        logits = self._session.run(None, {input_name: norm_chunk[np.newaxis, :]})[0][0]
        if int(logits.shape[0]) <= 0:
            return None
        return self._log_softmax(logits)

    def _align_from_log_probs(
        self,
        log_probs: Optional[np.ndarray],
        s_pad: float,
        e_pad: float,
        seg_start: float,
        seg_end: float,
        raw_tokens: List[str],
    ) -> List[Word]:
        """Chạy CTC Viterbi và quy đổi ra danh sách Word từ ma trận log_probs [T, V]."""
        if log_probs is None or int(log_probs.shape[0]) <= 0:
            return self._uniform_fallback(raw_tokens, seg_start, seg_end)

        T = int(log_probs.shape[0])
        frame_dur = (e_pad - s_pad) / float(T)

        target_ids: List[int] = []
        word_char_ranges: List[Optional[Tuple[int, int]]] = []
        for tok in raw_tokens:
            norm_w = self._normalize_word(tok)
            if norm_w:
                c_start = len(target_ids)
                for ch in norm_w:
                    target_ids.append(self._vocab[ch])
                word_char_ranges.append((c_start, len(target_ids)))
            else:
                word_char_ranges.append(None)

        if not target_ids:
            return self._uniform_fallback(raw_tokens, seg_start, seg_end)

        char_spans = self._viterbi_align(log_probs, target_ids, blank_id=self._blank_id)

        aligned_times: List[Optional[Tuple[float, float, float]]] = []
        for cr in word_char_ranges:
            if cr is None:
                aligned_times.append(None)
            else:
                cs, ce = cr
                sf = char_spans[cs][0]
                ef = char_spans[ce - 1][1]
                prob = float(np.mean([char_spans[k][2] for k in range(cs, ce)]))
                ws = max(0.0, s_pad + sf * frame_dur)
                we = max(ws + 0.02, s_pad + ef * frame_dur)
                aligned_times.append((ws, we, prob))

        n = len(raw_tokens)
        words_out: List[Word] = []
        for idx, tok in enumerate(raw_tokens):
            val = aligned_times[idx]
            if val is not None:
                ws, we, _prob = val
            else:
                prev_end = max((aligned_times[j][1] for j in range(idx - 1, -1, -1) if aligned_times[j] is not None), default=seg_start)
                next_start = next((aligned_times[j][0] for j in range(idx + 1, n) if aligned_times[j] is not None), seg_end)
                ws = prev_end
                we = max(ws + 0.08, min(next_start, ws + 0.25) if next_start > ws else ws + 0.15)

            if words_out and ws < words_out[-1].end:
                ws = words_out[-1].end
                we = max(ws + 0.02, we)

            words_out.append(Word(word=tok, start=round(ws, 3), end=round(we, 3)))

        return words_out

    def align_segment(
        self,
        audio_16k: np.ndarray,
        seg_start: float,
        seg_end: float,
        text: str,
        pad_sec: float = 0.25,
    ) -> List[Word]:
        """Căn chỉnh từng từ trong 1 đoạn [seg_start, seg_end] trên mảng PCM 16kHz float32."""
        raw_tokens = [tok for tok in (text or "").strip().split() if tok]
        if not raw_tokens:
            return []

        total_dur = float(len(audio_16k)) / SAMPLE_RATE
        if total_dur <= 0.0:
            return []

        s_pad = max(0.0, float(seg_start) - pad_sec)
        e_pad = min(total_dur, float(seg_end) + pad_sec)
        if e_pad - s_pad < 0.08:
            e_pad = min(total_dur, s_pad + 0.20)

        log_probs = self._run_window_log_probs(audio_16k, s_pad, e_pad)
        return self._align_from_log_probs(log_probs, s_pad, e_pad, seg_start, seg_end, raw_tokens)

    def _align_grouped_windows(
        self,
        audio_16k: np.ndarray,
        items: List[Tuple[int, float, float, str]],
        pad_sec: float = 0.25,
        max_window_sec: float = 15.0,
        max_gap_sec: float = 1.0,
    ) -> Dict[int, List[Word]]:
        """Gom các khối kề nhau thành cửa sổ âm thanh <= 15s để giảm số lần nạp/chạy ONNX và bỏ đệm trùng lặp."""
        out: Dict[int, List[Word]] = {}
        total_dur = float(len(audio_16k)) / SAMPLE_RATE
        if total_dur <= 0.0 or not items:
            return out

        ordered = sorted(items, key=lambda x: (x[1], x[2], x[0]))
        groups: List[List[Tuple[int, float, float, str]]] = []
        for it in ordered:
            _idx, st, en, _txt = it
            if not groups:
                groups.append([it])
                continue
            g = groups[-1]
            g_start = g[0][1]
            prev_end = max(x[2] for x in g)
            new_span = (min(total_dur, max(prev_end, en) + pad_sec) - max(0.0, g_start - pad_sec))
            if (st - prev_end) <= max_gap_sec and new_span <= max_window_sec:
                g.append(it)
            else:
                groups.append([it])

        for grp in groups:
            if len(grp) == 1:
                idx, st, en, txt = grp[0]
                out[idx] = self.align_segment(audio_16k, st, en, txt, pad_sec=pad_sec)
                continue
            w_s = max(0.0, grp[0][1] - pad_sec)
            w_e = min(total_dur, max(x[2] for x in grp) + pad_sec)
            if w_e - w_s < 0.08:
                w_e = min(total_dur, w_s + 0.20)
            log_probs = self._run_window_log_probs(audio_16k, w_s, w_e)
            if log_probs is None or int(log_probs.shape[0]) <= 0:
                for idx, st, en, txt in grp:
                    raw_tokens = [tok for tok in txt.split() if tok]
                    out[idx] = self._uniform_fallback(raw_tokens, st, en) if raw_tokens else []
                continue
            T = int(log_probs.shape[0])
            frame_dur = (w_e - w_s) / float(T)
            for idx, st, en, txt in grp:
                raw_tokens = [tok for tok in txt.split() if tok]
                if not raw_tokens:
                    out[idx] = []
                    continue
                b_s = max(w_s, st - pad_sec)
                b_e = min(w_e, en + pad_sec)
                f1 = max(0, min(T - 1, int(math.floor((b_s - w_s) / frame_dur))))
                f2 = max(f1 + 1, min(T, int(math.ceil((b_e - w_s) / frame_dur))))
                sl_s = w_s + f1 * frame_dur
                sl_e = w_s + f2 * frame_dur
                out[idx] = self._align_from_log_probs(log_probs[f1:f2], sl_s, sl_e, st, en, raw_tokens)
        return out

    @staticmethod
    def _uniform_fallback(tokens: List[str], seg_start: float, seg_end: float) -> List[Word]:
        dur = max(0.08 * len(tokens), float(seg_end) - float(seg_start))
        step = dur / max(1, len(tokens))
        return [
            Word(
                word=tok,
                start=round(seg_start + i * step, 3),
                end=round(seg_start + (i + 1) * step, 3),
            )
            for i, tok in enumerate(tokens)
        ]

    def align_segments(
        self,
        audio_16k: np.ndarray,
        segments: List[TranscriptionSegment],
    ) -> List[TranscriptionSegment]:
        """Căn chỉnh toàn bộ danh sách segment và cập nhật `words` + mốc biên chặt của từng câu."""
        if not segments:
            return []
        pending: List[Tuple[int, float, float, str]] = [
            (i, seg.start, seg.end, seg.text)
            for i, seg in enumerate(segments)
            if self.is_alignable_text(seg.text)
        ]
        word_map = self._align_grouped_windows(audio_16k, pending)
        aligned: List[TranscriptionSegment] = []
        for i, seg in enumerate(segments):
            words = word_map.get(i)
            if words:
                aligned.append(
                    TranscriptionSegment(
                        start=words[0].start,
                        end=words[-1].end,
                        text=seg.text,
                        words=words,
                    )
                )
            else:
                aligned.append(seg)
        return aligned

    def align_blocks(
        self,
        audio_16k: np.ndarray,
        blocks: List[SubtitleBlock],
    ) -> List[SubtitleBlock]:
        """Căn chỉnh trực tiếp các SubtitleBlock (kể cả SRT ngoài hoặc chữ vừa sửa tay), bỏ qua metadata/locked/disabled/CJK."""
        if not blocks:
            return []
        pending: List[Tuple[int, float, float, str]] = []
        clean_texts: Dict[int, str] = {}
        for i, b in enumerate(blocks):
            if (
                b.is_metadata
                or getattr(b, "is_header_metadata", False)
                or getattr(b, "locked", False)
                or getattr(b, "disabled", False)
                or not (b.text and b.text.strip())
                or not self.is_alignable_text(b.text)
            ):
                continue
            ct = " ".join(b.text.split())
            clean_texts[i] = ct
            pending.append((i, b.start_ms / 1000.0, b.end_ms / 1000.0, ct))
        word_map = self._align_grouped_windows(audio_16k, pending)
        aligned: List[SubtitleBlock] = []
        for i, b in enumerate(blocks):
            words = word_map.get(i)
            if words:
                # Bảo toàn nguyên định dạng xuống dòng (\n) của khối 2 dòng nếu người dùng đã format sẵn
                orig_text = b.text.strip()
                nb = SubtitleBlock.from_seconds(
                    words[0].start,
                    words[-1].end,
                    orig_text or clean_texts[i],
                    words=words,
                    source=b.source,
                    words_source="mms",
                )
                nb.disabled = b.disabled
                nb.locked = b.locked
                aligned.append(nb)
            else:
                aligned.append(b)
        return aligned
