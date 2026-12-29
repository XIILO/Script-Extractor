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
import re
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
from src.engines.base_engine import BaseForcedAligner
from src.engines import ort_providers
from src.processors.acoustic_aligner import block_tokens
from src.processors.romanizer import is_romanizable_char, romanize_to_ascii

SAMPLE_RATE = 16000
MODEL_FILENAME = "model_uint8.onnx"
VOCAB_FILENAME = "vocab.json"
SPECIAL_TOKENS = {"<blank>", "<pad>", "</s>", "<unk>"}
NON_LATIN_LANGS = frozenset({"zh", "ja", "ko", "yue", "th", "lo", "my", "km", "ar", "ru", "uk", "he", "hi"})

# Wildcard (<*>) log-prob cho CTC Viterbi (chuẩn bài báo Meta MMS-FA / Torchaudio):
# - Đầu/cuối cửa sổ (-1.5): hấp thụ tiếng cười / hít thở / nhạc dạo mà không kéo lệch biên từ đầu/cuối.
# - Giữa các từ (-4.5): hấp thụ tiếng click/tạp âm ngắn mà không bao giờ cướp khung của ký tự khớp thật (-0.05..-1.5).
EDGE_STAR_LOG_PROB = -1.5
MID_STAR_LOG_PROB = -4.5

_VI_DIGITS = ("khong", "mot", "hai", "ba", "bon", "nam", "sau", "bay", "tam", "chin")
_EN_ONES = (
    "zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
    "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen",
)
_EN_TENS = ("", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety")
_VI_DIACRITIC_RE = re.compile(r"[ăâđêôơưàáảãạằắẳẵặầấẩẫậèéẻẽẹềếểễệìíỉĩịòóỏõọồốổỗộờớởỡợùúủũụừứửữựỳýỷỹỵ]", re.IGNORECASE)
_VI_HINT_WORDS = frozenset({
    "toi", "ban", "cua", "khong", "nay", "mot", "hai", "ngay", "nam", "trieu",
    "nghin", "ngan", "dong", "phan", "tram", "voi", "nhung", "duoc", "trong", "cho",
})


def _int_to_vi(n: int) -> str:
    """Chuyển số nguyên dương (0..999,999,999) sang chuỗi đọc không dấu tiếng Việt để MMS-FA căn âm học."""
    if n < 0:
        return "am " + _int_to_vi(-n)
    if n < 10:
        return _VI_DIGITS[n]
    if n < 20:
        u = n % 10
        if u == 0:
            return "muoi"
        if u == 5:
            return "muoi lam"
        return f"muoi {_VI_DIGITS[u]}"
    if n < 100:
        t, u = divmod(n, 10)
        head = f"{_VI_DIGITS[t]} muoi"
        if u == 0:
            return head
        if u == 1:
            return f"{head} mot"
        if u == 5:
            return f"{head} lam"
        return f"{head} {_VI_DIGITS[u]}"
    if n < 1000:
        h, rem = divmod(n, 100)
        head = f"{_VI_DIGITS[h]} tram"
        if rem == 0:
            return head
        if rem < 10:
            return f"{head} le {_VI_DIGITS[rem]}"
        return f"{head} {_int_to_vi(rem)}"
    if n < 1_000_000:
        k, rem = divmod(n, 1000)
        head = f"{_int_to_vi(k)} nghin"
        if rem == 0:
            return head
        if rem < 10:
            return f"{head} khong tram le {_VI_DIGITS[rem]}"
        if rem < 100:
            return f"{head} khong tram {_int_to_vi(rem)}"
        return f"{head} {_int_to_vi(rem)}"
    if n < 1_000_000_000:
        m, rem = divmod(n, 1_000_000)
        head = f"{_int_to_vi(m)} trieu"
        if rem == 0:
            return head
        if rem < 1000:
            return f"{head} {_int_to_vi(rem)}"
        return f"{head} {_int_to_vi(rem)}"
    return " ".join(_VI_DIGITS[int(ch)] for ch in str(n))


def _int_to_en(n: int) -> str:
    """Chuyển số nguyên (0..999,999,999) sang chuỗi đọc tiếng Anh cho MMS-FA."""
    if n < 0:
        return "minus " + _int_to_en(-n)
    if n < 20:
        return _EN_ONES[n]
    if n < 100:
        t, u = divmod(n, 10)
        return _EN_TENS[t] if u == 0 else f"{_EN_TENS[t]} {_EN_ONES[u]}"
    if n < 1000:
        h, rem = divmod(n, 100)
        return f"{_EN_ONES[h]} hundred" if rem == 0 else f"{_EN_ONES[h]} hundred {_int_to_en(rem)}"
    if 1900 <= n <= 2099 and n % 100 != 0 and (n < 2000 or n >= 2010):
        hi, lo = divmod(n, 100)
        lo_str = f"oh {_EN_ONES[lo]}" if lo < 10 else _int_to_en(lo)
        return f"{_int_to_en(hi)} {lo_str}"
    if n < 1_000_000:
        k, rem = divmod(n, 1000)
        return f"{_int_to_en(k)} thousand" if rem == 0 else f"{_int_to_en(k)} thousand {_int_to_en(rem)}"
    if n < 1_000_000_000:
        m, rem = divmod(n, 1_000_000)
        return f"{_int_to_en(m)} million" if rem == 0 else f"{_int_to_en(m)} million {_int_to_en(rem)}"
    return " ".join(_EN_ONES[int(ch)] for ch in str(n))


def _detect_vi_context(tokens: List[str]) -> bool:
    """Nhận diện nhanh ngữ cảnh tiếng Việt vs tiếng Anh để đọc đúng số trong tầng căn chỉnh."""
    joined = " ".join(tokens)
    if _VI_DIACRITIC_RE.search(joined):
        return True
    low_words = {re.sub(r"[^a-z]", "", t.lower()) for t in tokens}
    return bool(low_words & _VI_HINT_WORDS)


def _expand_numeric_token(tok: str, is_vi: bool) -> str:
    """
    Chuyển token chứa chữ số (250, 2026, 50%, 3.5, $100, 10k, 12:30, 1-5, v2...) sang dạng phát âm
    ASCII a-z nội bộ cho CTC Viterbi (không làm đổi văn bản hiển thị trên phụ đề).
    """
    s = (tok or "").strip().strip(".,;!?\"'()[]{}")
    if not s or not any(ch.isdigit() for ch in s):
        return s

    to_words = _int_to_vi if is_vi else _int_to_en

    # Giờ HH:MM (vd 12:30)
    m_time = re.fullmatch(r"(\d{1,2}):(\d{2})", s)
    if m_time:
        hh, mm = int(m_time.group(1)), int(m_time.group(2))
        if is_vi:
            return f"{to_words(hh)} gio" if mm == 0 else f"{to_words(hh)} gio {to_words(mm)}"
        return f"{to_words(hh)} oclock" if mm == 0 else f"{to_words(hh)} {to_words(mm)}"

    # Khoảng a-b (vd 1-5) hoặc ngày dd/mm (vd 20/11)
    m_range = re.fullmatch(r"(\d{1,4})([-–/])(\d{1,4})", s)
    if m_range:
        a, sep, b = int(m_range.group(1)), m_range.group(2), int(m_range.group(3))
        mid = ("den" if is_vi else "to") if sep in ("-", "–") else ("thang" if is_vi and a <= 31 and b <= 12 else "")
        return f"{to_words(a)} {mid} {to_words(b)}".strip()

    # Tiền tệ đầu chuỗi ($100, €50) + hậu tố (%, đ, d, k, m, b, kg, cm, km, ms, gb...)
    prefix_word = ""
    if s[0] == "$":
        prefix_word = "do la" if is_vi else "dollars"
        s = s[1:]
    elif s[0] == "€":
        prefix_word = "o ro" if is_vi else "euros"
        s = s[1:]
    elif s[0] == "£":
        prefix_word = "bang" if is_vi else "pounds"
        s = s[1:]

    suffix_map_vi = {
        "%": "phan tram", "đ": "dong", "vnd": "dong", "k": "nghin", "m": "trieu",
        "b": "ty", "h": "gio", "s": "giay", "ms": "mili giay", "kg": "ki lo gam",
        "g": "gam", "km": "ki lo met", "cm": "xen ti met", "mm": "mi li met",
        "gb": "ghi ga bai", "mb": "me ga bai",
    }
    suffix_map_en = {
        "%": "percent", "k": "thousand", "m": "million", "b": "billion",
        "h": "hours", "s": "seconds", "ms": "milliseconds", "kg": "kilograms",
        "km": "kilometers", "cm": "centimeters", "mm": "millimeters",
        "gb": "gigabytes", "mb": "megabytes",
    }
    m_num = re.fullmatch(r"(\d+(?:[.,]\d+)*)([%a-zA-ZđĐ]*)", s)
    if m_num:
        num_str, suf_raw = m_num.group(1), m_num.group(2).lower()
        # Phân biệt dấu phân cách hàng nghìn (1.000 / 250,000) với dấu thập phân (3.5 / 3,5)
        if re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+", num_str):
            spoken_num = to_words(int(re.sub(r"[.,]", "", num_str)))
        elif re.fullmatch(r"\d+[.,]\d+", num_str):
            ip, fp = re.split(r"[.,]", num_str, maxsplit=1)
            dot_word = "phay" if is_vi else "point"
            frac_spoken = (
                to_words(int(fp))
                if len(fp) <= 2 and not fp.startswith("0")
                else " ".join(to_words(int(d)) for d in fp)
            )
            spoken_num = f"{to_words(int(ip))} {dot_word} {frac_spoken}"
        else:
            spoken_num = to_words(int(re.sub(r"\D", "", num_str)))

        smap = suffix_map_vi if is_vi else suffix_map_en
        suf_word = smap.get(suf_raw, suf_raw)
        parts = [p for p in (spoken_num, suf_word, prefix_word) if p]
        return " ".join(parts)

    # Token pha chữ và số (vd v2, 3D, MP4, A1): chuyển từng cụm chữ số nội tuyến
    return re.sub(r"\d+", lambda m: f" {to_words(int(m.group(0)))} ", s)

MMS_FA_REPO = "onnx-community/mms-300m-1130-forced-aligner-ONNX"
MMS_FA_BASE_URL = f"https://huggingface.co/{MMS_FA_REPO}/resolve/main"
MMS_FA_FILES: Tuple[Tuple[str, str, str, int], ...] = (
    (VOCAB_FILENAME, "vocab.json", "0ff83fc9d044537f7c72d92db15b04917f1e50cada799957963bca61e4305971", 351),
    (MODEL_FILENAME, "onnx/model_uint8.onnx", "dc79e3bd48bffa9b4fb850d6195710d4eeb13e2fdf1f521eccbca512ab530254", 317341762),
)


class CTCForcedAligner(BaseForcedAligner):
    """Căn chỉnh mốc từ bằng CTC Viterbi trên ONNX Runtime."""

    _session_lock = threading.Lock()
    _download_lock = threading.Lock()
    _session_cache: Dict[Tuple[str, int], Tuple[object, str, Dict[str, int], int]] = {}
    _session_refs: Dict[Tuple[str, int], int] = {}

    def __init__(self, model_dir: str, cpu_threads: int = 0):
        self.model_dir = os.path.abspath(model_dir)
        # 0 = tự lấy số nhân vật lý thật, tối ưu cho model_uint8.onnx thuần CPU (SIMD AVX2/VNNI)
        self.cpu_threads = max(1, int(cpu_threads or physical_cpu_cores()))
        self._released = False
        self._session, self._input_name, self._vocab, self._blank_id = self._get_or_load(
            self.model_dir, self.cpu_threads
        )

    @classmethod
    def supports_language_code(cls, language: str | None) -> bool:
        """MMS-FA chỉ hỗ trợ tập chữ Latin/chuyển tự; nhóm phi-Latin (CJK/Thái/Nga/...) giữ mốc gốc."""
        return (language or "").strip().lower() not in NON_LATIN_LANGS

    def release(self) -> None:
        """Giải phóng tham chiếu phiên ONNX; xóa khỏi cache khi không còn thực thể nào giữ."""
        if getattr(self, "_released", False):
            return
        self._released = True
        model_dir = getattr(self, "model_dir", None)
        cpu_threads = getattr(self, "cpu_threads", None)
        with self._session_lock:
            if model_dir is not None and cpu_threads is not None:
                key = (model_dir, int(cpu_threads))
                rem = max(0, self._session_refs.get(key, 1) - 1)
                if rem == 0:
                    self._session_refs.pop(key, None)
                    self._session_cache.pop(key, None)
                else:
                    self._session_refs[key] = rem
            self._session = None

    @classmethod
    def clear_cache(cls) -> None:
        """Xóa toàn bộ session cached của MMS-FA."""
        with cls._session_lock:
            cls._session_cache.clear()
            cls._session_refs.clear()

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
        cache_key = (model_dir, int(cpu_threads))
        with cls._session_lock:
            cached = cls._session_cache.get(cache_key)
            if cached is not None:
                cls._session_refs[cache_key] = cls._session_refs.get(cache_key, 0) + 1
                return cached

            model_path = os.path.join(model_dir, MODEL_FILENAME)
            vocab_path = os.path.join(model_dir, VOCAB_FILENAME)
            if not os.path.isfile(model_path) or not os.path.isfile(vocab_path):
                raise FileNotFoundError(f"Thiếu model hoặc vocab MMS-FA tại: {model_dir}")

            with open(vocab_path, "r", encoding="utf-8") as f:
                vocab: Dict[str, int] = json.load(f)

            blank_id = int(vocab.get("<blank>", 0))

            # model_uint8.onnx là mô hình lượng tử hoá động INT8/UINT8 (DynamicQuantizeLinear + MatMulInteger/ConvInteger):
            # chạy trên GPU (CUDA/DirectML) sẽ bị cắt đồ thị thành hàng trăm mảnh CPU<->GPU và copy qua PCIe liên tục.
            # Chạy thuần CPUExecutionProvider với ORT_SEQUENTIAL + Memory Arena + SIMD nhân vật lý cho tốc độ nạp và suy luận nhanh nhất.
            opts = ort_providers.build_onnx_session_options(cpu_threads=cpu_threads, allow_spinning=True)

            t0 = time.perf_counter()
            sess, active_prov = ort_providers.create_ort_session(
                model_path, sess_options=opts, prefer_gpu=False, tag="CTCAligner"
            )
            input_name = sess.get_inputs()[0].name
            logger.info(
                f"[CTCAligner] Đã nạp '{MODEL_FILENAME}' thuần CPU ({active_prov}, threads={cpu_threads}) "
                f"trong {time.perf_counter() - t0:.2f}s"
            )

            entry = (sess, input_name, vocab, blank_id)
            cls._session_cache[cache_key] = entry
            cls._session_refs[cache_key] = cls._session_refs.get(cache_key, 0) + 1
            return entry

    def _normalize_word(self, word: str, *, is_vi: bool = True) -> str:
        """Chuẩn hoá từ (Latin/Việt, số/tiền/%, Hangul/Kana/Cyrillic/Greek qua romanize) về tập ký tự vocab MMS-FA."""
        if not word:
            return ""
        raw = _expand_numeric_token(word, is_vi=is_vi) if any(ch.isdigit() for ch in word) else word
        raw = romanize_to_ascii(raw)
        w = raw.replace("đ", "d").replace("Đ", "d").lower()
        decomposed = unicodedata.normalize("NFKD", w)
        chars = [
            ch for ch in decomposed
            if unicodedata.category(ch) != "Mn" and ch in self._vocab and ch not in SPECIAL_TOKENS
        ]
        return "".join(chars)

    def is_alignable_text(self, text: str) -> bool:
        """True nếu văn bản chủ yếu là Latin/Việt, số, hoặc chữ chuyển tự trực tiếp (Hàn, Kana Nhật, Cyrillic, Hy Lạp)."""
        alnum_chars = [ch for ch in (text or "") if ch.isalnum()]
        if not alnum_chars:
            return False
        supported = sum(
            1 for ch in alnum_chars
            if ch.isdigit() or is_romanizable_char(ch) or bool(self._normalize_word(ch))
        )
        return (supported / len(alnum_chars)) >= 0.5

    @staticmethod
    def _log_softmax(logits: np.ndarray) -> np.ndarray:
        x = np.asarray(logits, dtype=np.float32)
        m = np.max(x, axis=-1, keepdims=True)
        shifted = x - m
        sum_exp = np.sum(np.exp(shifted), axis=-1, keepdims=True, dtype=np.float32)
        return shifted - np.log(np.maximum(sum_exp, np.float32(1e-12)))

    @staticmethod
    def _viterbi_align(
        log_probs: np.ndarray,
        target_ids: List[int],
        blank_id: int = 0,
        *,
        edge_star_log_prob: Optional[float] = EDGE_STAR_LOG_PROB,
        mid_star_log_prob: Optional[float] = MID_STAR_LOG_PROB,
    ) -> List[Tuple[int, int, float]]:
        """
        Thuật toán CTC Viterbi (có wildcard `<*>` hấp thụ tạp âm/tiếng cười + cấp phát sẵn buffer tăng tốc 2-3x):
        khớp chuỗi ký tự `target_ids` vào ma trận `log_probs` [T, V].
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

        # Tính trước toàn bộ ma trận phát xạ [T, S] ngoài vòng lặp + gắn wildcard `<*>` ở blank đầu/cuối & giữa
        emit_mat = np.ascontiguousarray(log_probs[:, ext], dtype=np.float32)
        if edge_star_log_prob is not None:
            edge_floor = np.float32(edge_star_log_prob)
            np.maximum(emit_mat[:, 0], edge_floor, out=emit_mat[:, 0])
            if S > 1:
                np.maximum(emit_mat[:, S - 1], edge_floor, out=emit_mat[:, S - 1])
        if mid_star_log_prob is not None and S > 3:
            mid_floor = np.float32(mid_star_log_prob)
            np.maximum(emit_mat[:, 2:S - 1:2], mid_floor, out=emit_mat[:, 2:S - 1:2])

        neg_inf = np.float32(-1e9)
        dp = np.full(S, neg_inf, dtype=np.float32)
        dp[0] = emit_mat[0, 0]
        if S > 1:
            dp[1] = emit_mat[0, 1]

        backptr = np.zeros((T, S), dtype=np.int16)
        can_skip = np.zeros(S, dtype=bool)
        if S > 2:
            can_skip[2:] = (ext[2:] != blank_id) & (ext[2:] != ext[:-2])

        # Cấp phát sẵn toàn bộ mảng làm việc 1 lần ngoài vòng lặp -> 0 cấp phát/khung hình
        idx_all = np.arange(S, dtype=np.int16)
        idx_m1 = np.maximum(0, idx_all - 1)
        idx_m2 = np.maximum(0, idx_all - 2)
        step1 = np.full(S, neg_inf, dtype=np.float32)
        step2 = np.full(S, neg_inf, dtype=np.float32)
        best = np.empty(S, dtype=np.float32)
        src = np.empty(S, dtype=np.int16)
        m1 = np.empty(S, dtype=bool)
        m2 = np.empty(S, dtype=bool)
        skip_slice = can_skip[2:]

        for t in range(1, T):
            np.copyto(best, dp)
            np.copyto(src, idx_all)

            step1[1:] = dp[:-1]
            np.greater(step1, best, out=m1)
            best[m1] = step1[m1]
            src[m1] = idx_m1[m1]

            if S > 2:
                step2[2:] = np.where(skip_slice, dp[:-2], neg_inf)
                np.greater(step2, best, out=m2)
                best[m2] = step2[m2]
                src[m2] = idx_m2[m2]

            np.add(best, emit_mat[t], out=dp)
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
        """Chạy ONNX forward pass thuần CPU một lần cho cửa sổ [s_pad, e_pad] và trả về ma trận log_probs [T, V] float32."""
        i1 = int(round(s_pad * SAMPLE_RATE))
        i2 = int(round(e_pad * SAMPLE_RATE))
        chunk = np.asarray(audio_16k[i1:i2], dtype=np.float32)
        if chunk.size < 400:  # < 25ms
            return None

        mean = np.float32(np.mean(chunk, dtype=np.float64))
        inv_std = np.float32(1.0 / (float(np.std(chunk, dtype=np.float64)) + 1e-7))
        norm_chunk = np.ascontiguousarray((chunk - mean) * inv_std, dtype=np.float32)

        input_name = getattr(self, "_input_name", None) or self._session.get_inputs()[0].name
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

        is_vi = _detect_vi_context(raw_tokens)
        target_ids: List[int] = []
        word_char_ranges: List[Optional[Tuple[int, int]]] = []
        for tok in raw_tokens:
            norm_w = self._normalize_word(tok, is_vi=is_vi)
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
                ws, we, prob = val
                w_prob: Optional[float] = round(max(0.0, min(1.0, float(prob))), 3)
            else:
                prev_end = max((aligned_times[j][1] for j in range(idx - 1, -1, -1) if aligned_times[j] is not None), default=seg_start)
                next_start = next((aligned_times[j][0] for j in range(idx + 1, n) if aligned_times[j] is not None), seg_end)
                ws = prev_end
                we = max(ws + 0.08, min(next_start, ws + 0.25) if next_start > ws else ws + 0.15)
                w_prob = None

            if words_out and ws < words_out[-1].end:
                ws = words_out[-1].end
                we = max(ws + 0.02, we)

            words_out.append(Word(word=tok, start=round(ws, 3), end=round(we, 3), probability=w_prob))

        return words_out

    @staticmethod
    def _tokenize_for_align(text: str) -> List[str]:
        """Giữ nguyên tách từ theo khoảng trắng cho Latin/Hàn/Nga; chỉ tách ký tự cho CJK/Kana không có dấu cách."""
        cleaned = (text or "").strip()
        if not cleaned:
            return []
        if any(ch.isspace() for ch in cleaned):
            return [tok for tok in cleaned.split() if tok]
        return [tok for tok in block_tokens(cleaned)[0] if tok]

    def align_segment(
        self,
        audio_16k: np.ndarray,
        seg_start: float,
        seg_end: float,
        text: str,
        pad_sec: float = 0.25,
    ) -> List[Word]:
        """Căn chỉnh từng từ trong 1 đoạn [seg_start, seg_end] trên mảng PCM 16kHz float32."""
        raw_tokens = self._tokenize_for_align(text)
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
        max_window_sec: float = 12.0,
        max_gap_sec: float = 1.0,
    ) -> Dict[int, List[Word]]:
        """Gom các khối kề nhau thành cửa sổ âm thanh <= 12s (vừa khít L3 cache CPU cho self-attention O(T^2))."""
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
                    raw_tokens = self._tokenize_for_align(txt)
                    out[idx] = self._uniform_fallback(raw_tokens, st, en) if raw_tokens else []
                continue
            T = int(log_probs.shape[0])
            frame_dur = (w_e - w_s) / float(T)
            for idx, st, en, txt in grp:
                raw_tokens = self._tokenize_for_align(txt)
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
