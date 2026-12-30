# -*- coding: utf-8 -*-
"""
Engine STT TinyASR (Telegram INT4 Zipformer + Silero VAD + TinyLID) chạy thuần CPU SIMD qua C-API `tinyasr.dll`.
Hỗ trợ:
  - Word-level timestamps bản địa, beam decoding, gợi ý từ khóa (`custom_initial_prompt`), đa luồng CPU.
  - Mix đa ngôn ngữ tự động (Auto / Auto VAD / Vùng ngôn ngữ trên Timeline): dùng `TinyLID` nhận diện ngôn ngữ
    siêu nhanh trên CPU (~20ms/cửa sổ) và tự động định tuyến sang đúng gói `.tzf.gz` tương ứng trong `models/tinyasr/`
    với bộ nhớ đệm LRU (giữ tối đa 4 gói ~160 MB RAM).
Không thêm bất kỳ thư viện bên thứ ba nào (chỉ dùng `ctypes`, `gzip`, `json` chuẩn của Python + `numpy` sẵn có), giữ `RUNTIME_ABI = 1`.
"""
from __future__ import annotations

from collections import OrderedDict
import ctypes
import gzip
import json
import os
import threading
import unicodedata
from typing import Any, Callable, Iterable

import numpy as np

from src.core.logger import logger
from src.core.types import ProcessingOptions, TranscriptionInfo, TranscriptionSegment, Word
from src.core.utils import clean_unicode_path
from src.engines.base_engine import BaseSpeechEngine, EngineCapabilities, TranscriptionCancelled

TINYASR_DLL_NAME = "tinyasr.dll"
TINYASR_VAD_FILE = "silero_vad.onnx"
TINYASR_VAD_GZ_FILE = "silero_vad.onnx.gz"
TINYASR_LID_FILE = "tinylid.bin"
TINYASR_LID_GZ_FILE = "tinylid.bin.gz"
TINYASR_DEFAULT_SAMPLE_RATE = 16000
_CHUNK_SAMPLES = TINYASR_DEFAULT_SAMPLE_RATE * 5  # 5 giây mỗi nhịp push để kiểm tra cancel_event & cập nhật tiến độ mượt
_ERR_BUF_SIZE = 512
_MAX_CACHED_PACKS = 4  # Mỗi gói INT4 chỉ ~45-50 MB RAM -> 4 gói ~180 MB cho chuyển đổi đa ngữ tức thì

# Tham số quét TinyLID cho mix ngôn ngữ (cửa sổ hẹp + bỏ phiếu tâm + hít biên về thung lũng năng lượng)
_LID_WIN_SEC = 1.4
_LID_STEP_SEC = 0.35
_LID_MIN_CONF = 0.55
_LID_STRONG_CONF = 0.85
_LID_MIN_FOREIGN_MS = 1000   # Đảo ngoại ngữ ngắn hơn 1s chỉ giữ lại nếu xác suất đỉnh >= _LID_STRONG_CONF và đủ ổn định
_LID_HARD_MIN_FOREIGN_MS = 850  # Đảo ngoại ngữ < 850ms sau làm mịn / hít biên luôn là nhiễu đơn lẻ -> gộp lại
_EN_HOST_FOLD_MAX_MS = 3500  # Ngôn ngữ gốc chịu được EN ('vi') chỉ gộp từ/cụm mượn < 3.5s; câu tiếng Anh dài tách riêng
_LID_SCAN_CACHE_MAX = 4
_VALLEY_SEARCH_MS = 1100    # Biên đổi ngôn ngữ hít về điểm yên tĩnh nhất (khe nghỉ giữa 2 mệnh đề) trong ±1100ms
# Gói ưu tiên cho một số ngôn ngữ xuất hiện ở nhiều gói đa ngữ (tránh chọn gói phụ như en-fa/en-km cho tiếng Anh)
_PREFERRED_PACK_NAMES: dict[str, str] = {
    "en": "en-es-it-pt",
}
# Gói đơn ngữ chịu được code-switching tiếng Anh tự nhiên (vd vi.tzf.gz đọc tốt "dashboard", "real-time sync", "Let's take a quick break")
_EN_TOLERANT_HOSTS: set[str] = {"vi"}

_PUNCT_ONLY_CATS = {"Po", "Pd", "Pe", "Pf", "Pi", "Ps"}


def find_tinyasr_model_file(model_dir: str) -> str | None:
    """Tìm tệp model `.tzf` hoặc `.tzf.gz` trong thư mục model TinyASR."""
    norm = os.path.normpath(clean_unicode_path(model_dir)) if model_dir else ""
    if not norm or not os.path.isdir(norm):
        return None
    try:
        entries = sorted(os.listdir(norm))
    except OSError:
        return None
    for name in entries:
        low = name.lower()
        if low.endswith(".tzf") or low.endswith(".tzf.gz"):
            full = os.path.join(norm, name)
            if os.path.isfile(full):
                return full
    return None


def is_tinyasr_dir(model_dir: str) -> bool:
    """Kiểm tra thư mục có chứa gói model TinyASR (`.tzf` hoặc `.tzf.gz`) hợp lệ không."""
    return find_tinyasr_model_file(model_dir) is not None


def _base_lang_code(code: str | None) -> str:
    """Chuẩn hóa mã ngôn ngữ về dạng ISO cơ sở (vd 'zh-Hans' -> 'zh', 'uz-Cyrl' -> 'uz') để khớp SubtitleService."""
    raw = (code or "").strip().lower()
    if not raw:
        return ""
    return raw.split("-", 1)[0].split("_", 1)[0]


def _pack_langs_from_filename(tzf_path: str) -> list[str]:
    """Suy ra danh sách mã ngôn ngữ từ tên tệp gói (vd 'en-es-it-pt.tzf.gz' -> ['en', 'es', 'it', 'pt'])."""
    name = os.path.basename(tzf_path).lower()
    if name.endswith(".tzf.gz"):
        stem = name[:-7]
    elif name.endswith(".tzf"):
        stem = name[:-4]
    else:
        stem = os.path.splitext(name)[0]
    parts = [p.strip() for p in stem.split("-") if p.strip()]
    return parts


def discover_sibling_packs(model_dir: str) -> dict[str, str]:
    """
    Quét các gói TinyASR anh em cùng thư mục cha (vd `models/tinyasr/TinyASR/*`) -> ánh xạ `{lang_base: pack_dir}`.
    Ưu tiên: thư mục đang chọn (`model_dir`) -> gói đơn ngữ chuyên biệt -> gói đa ngữ.
    """
    norm = os.path.normpath(clean_unicode_path(model_dir)) if model_dir else ""
    if not norm or not os.path.isdir(norm):
        return {}
    parent = os.path.dirname(norm)
    candidates: list[tuple[int, str, list[str]]] = []

    def _inspect_dir(d: str, priority_boost: int) -> None:
        tzf = find_tinyasr_model_file(d)
        if not tzf:
            return
        langs = _pack_langs_from_filename(tzf)
        if langs:
            # Gói ít ngôn ngữ hơn (đơn ngữ) được ưu tiên hơn gói nhiều ngôn ngữ
            candidates.append((priority_boost, len(langs), d, langs))

    _inspect_dir(norm, 0)
    if parent and os.path.isdir(parent):
        try:
            for entry in sorted(os.scandir(parent), key=lambda e: e.name.lower()):
                if entry.is_dir() and os.path.normcase(entry.path) != os.path.normcase(norm):
                    _inspect_dir(entry.path, 1)
        except OSError:
            pass

    candidates.sort(key=lambda item: (item[0], item[1]))
    mapping: dict[str, str] = {}
    for _boost, _nlangs, d, langs in candidates:
        folder_low = os.path.basename(d).lower()
        for lg in langs:
            base = _base_lang_code(lg)
            if not base:
                continue
            preferred = _PREFERRED_PACK_NAMES.get(base)
            if base not in mapping or (preferred and folder_low == preferred):
                mapping[base] = os.path.normpath(d)
    return mapping


def resolve_tinyasr_dll(model_dir: str | None = None) -> str | None:
    """Định vị `tinyasr.dll` (biến môi trường -> `src/_native/` -> cạnh thư mục model -> thư mục `models/tinyasr/`)."""
    candidates: list[str] = []
    env_path = os.environ.get("TINYASR_DLL_PATH", "").strip()
    if env_path:
        candidates.append(clean_unicode_path(env_path))

    # 1. Đường dẫn chuẩn đi theo mã nguồn / gói patch: src/_native/tinyasr.dll
    src_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    candidates.append(os.path.join(src_dir, "_native", TINYASR_DLL_NAME))

    # 2. Nếu đặt cạnh thư mục model hoặc thư mục cha models/tinyasr/
    if model_dir:
        norm = os.path.normpath(clean_unicode_path(model_dir))
        candidates.append(os.path.join(norm, TINYASR_DLL_NAME))
        cur = norm
        for _ in range(3):
            parent = os.path.dirname(cur)
            if not parent or parent == cur:
                break
            candidates.append(os.path.join(parent, TINYASR_DLL_NAME))
            cur = parent

    for cand in candidates:
        if cand and os.path.isfile(cand):
            return os.path.normpath(cand)
    return None


def _read_maybe_gzip(path: str) -> bytes:
    """Đọc tệp thuần hoặc tự giải nén `.gz` trong RAM (hỗ trợ đường dẫn tiếng Việt/khoảng trắng qua `open`)."""
    with open(path, "rb") as f:
        raw = f.read()
    if path.lower().endswith(".gz") or raw[:2] == b"\x1f\x8b":
        return gzip.decompress(raw)
    return raw


def _find_aux_file(model_dir: str, plain_name: str, gz_name: str, extra_dirs: Iterable[str] = ()) -> str | None:
    """Tìm tệp phụ trợ (Silero VAD / TinyLID) trong thư mục model, các thư mục cha, gói anh em hoặc fallback toàn cục."""
    search_dirs: list[str] = []
    if model_dir:
        norm = os.path.normpath(clean_unicode_path(model_dir))
        search_dirs.append(norm)
        parent = os.path.dirname(norm)
        if parent and os.path.isdir(parent):
            search_dirs.append(parent)
            # Kiểm tra các gói anh em (vd `en-es-it-pt/tinylid.bin.gz` khi người dùng đang chọn gói đơn ngữ `vi`)
            try:
                for entry in sorted(os.scandir(parent), key=lambda e: e.name.lower()):
                    if entry.is_dir():
                        search_dirs.append(entry.path)
            except OSError:
                pass
        cur = parent
        for _ in range(2):
            if not cur:
                break
            search_dirs.append(os.path.join(cur, "vad", "silerovad"))
            nxt = os.path.dirname(cur)
            if nxt == cur:
                break
            search_dirs.append(nxt)
            cur = nxt
    search_dirs.extend(extra_dirs)

    seen: set[str] = set()
    for d in search_dirs:
        if not d:
            continue
        key = os.path.normcase(os.path.abspath(d))
        if key in seen:
            continue
        seen.add(key)
        for fname in (plain_name, gz_name):
            cand = os.path.join(d, fname)
            if os.path.isfile(cand):
                return cand
    return None


def find_default_tinylid_dir() -> str | None:
    """Tìm thư mục chứa cặp TinyLID (`tinylid.bin(.gz)` + `tinyasr.dll`) có sẵn trên máy cho mọi engine dùng chung."""
    try:
        from src.core.types import RuntimePaths
        base = os.path.join(RuntimePaths.detect().model_dir, "tinyasr")
    except Exception:
        base = os.path.join("models", "tinyasr")
    norm_base = os.path.normpath(clean_unicode_path(base))
    if not os.path.isdir(norm_base):
        return None
    for candidate_root in (norm_base, os.path.join(norm_base, "TinyASR")):
        if not os.path.isdir(candidate_root):
            continue
        lid_file = _find_aux_file(candidate_root, TINYASR_LID_FILE, TINYASR_LID_GZ_FILE)
        if lid_file and resolve_tinyasr_dll(os.path.dirname(lid_file)):
            return os.path.dirname(lid_file)
        try:
            for entry in sorted(os.scandir(candidate_root), key=lambda e: e.name.lower()):
                if entry.is_dir():
                    lid_sub = _find_aux_file(entry.path, TINYASR_LID_FILE, TINYASR_LID_GZ_FILE)
                    if lid_sub and resolve_tinyasr_dll(entry.path):
                        return os.path.normpath(entry.path)
        except OSError:
            pass
    return None


def _is_pure_punctuation(text: str) -> bool:
    s = (text or "").strip()
    if not s:
        return False
    return all(unicodedata.category(ch) in _PUNCT_ONLY_CATS for ch in s)


def _piece_words_to_segment(raw_words: list[dict[str, Any]]) -> TranscriptionSegment | None:
    """Chuyển danh sách JSON word của `tinyasr_file_next` thành `TranscriptionSegment` có `Word` chuẩn."""
    if not raw_words:
        return None
    text_parts: list[str] = []
    word_timings: list[Word] = []

    for item in raw_words:
        if not isinstance(item, dict):
            continue
        tok = str(item.get("text") or "")
        stripped = tok.strip()
        if not stripped:
            continue
        join = bool(item.get("join", False))
        try:
            start = max(0.0, float(item.get("start", 0.0)))
            end = max(start, float(item.get("end", start)))
        except (TypeError, ValueError):
            start, end = 0.0, 0.0

        if not text_parts:
            text_parts.append(stripped)
        elif join or _is_pure_punctuation(stripped):
            text_parts.append(stripped)
        else:
            text_parts.append(" " + stripped)

        # Nếu là dấu câu rời gắn vào từ trước, gộp luôn vào Word trước để đồng bộ chuẩn Whisper
        if word_timings and _is_pure_punctuation(stripped):
            prev = word_timings[-1]
            word_timings[-1] = Word(
                word=prev.word + stripped,
                start=prev.start,
                end=max(prev.end, end),
                probability=prev.probability,
            )
        else:
            if word_timings and start < word_timings[-1].start:
                start = word_timings[-1].start
                end = max(end, start)
            word_timings.append(
                Word(
                    word=stripped,
                    start=round(start, 3),
                    end=round(end, 3),
                    probability=1.0,
                )
            )

    full_text = "".join(text_parts).strip()
    if not full_text or not word_timings:
        return None
    seg_start = word_timings[0].start
    seg_end = max(seg_start, word_timings[-1].end)
    return TranscriptionSegment(
        start=round(seg_start, 3),
        end=round(seg_end, 3),
        text=full_text,
        words=word_timings,
        avg_logprob=None,
        no_speech_prob=0.0,
    )


def _match_pack_language(requested: str | None, supported_langs: list[str]) -> str | None:
    """Khớp mã ngôn ngữ người dùng chọn với danh sách mã ngôn ngữ mà gói `.tzf` hỗ trợ."""
    if not supported_langs:
        return None
    req = (requested or "").strip().lower()
    if not req or req == "auto":
        return None
    for code in supported_langs:
        if code.lower() == req:
            return code
    req_base = _base_lang_code(req)
    for code in supported_langs:
        if _base_lang_code(code) == req_base:
            return code
    return None


def _windows_to_language_regions(
    window_preds: list[tuple[float, float, str, float]],
    total_sec: float,
    bin_sec: float = _LID_STEP_SEC,
) -> list[tuple[int, int, str]]:
    """
    Tổng hợp kết quả dự đoán TinyLID trên các cửa sổ trượt thành danh sách vùng `[(start_ms, end_ms, lang)]` mượt,
    bỏ phiếu vào bin tâm của từng cửa sổ để biên ngôn ngữ bám sát thực tế (không tràn sang câu lân cận).
    """
    if not window_preds or total_sec <= 0.0:
        return []
    n_bins = max(1, int(np.ceil(total_sec / bin_sec)))
    bin_scores: list[dict[str, float]] = [{} for _ in range(n_bins)]
    bin_peaks: list[dict[str, float]] = [{} for _ in range(n_bins)]
    bin_counts: list[dict[str, int]] = [{} for _ in range(n_bins)]
    global_scores: dict[str, float] = {}

    for s_sec, e_sec, lang, prob in window_preds:
        if not lang or prob < _LID_MIN_CONF:
            continue
        base = _base_lang_code(lang)
        if not base:
            continue
        global_scores[base] = global_scores.get(base, 0.0) + prob
        # Chỉ bỏ phiếu vào bin chứa tâm cửa sổ -> biên vùng bám sát ranh giới đổi ngôn ngữ thực tế
        mid = 0.5 * (s_sec + e_sec)
        b_center = min(n_bins - 1, max(0, int(np.floor(mid / bin_sec))))
        bin_scores[b_center][base] = bin_scores[b_center].get(base, 0.0) + prob
        bin_counts[b_center][base] = bin_counts[b_center].get(base, 0) + 1
        if prob > bin_peaks[b_center].get(base, 0.0):
            bin_peaks[b_center][base] = prob

    if not global_scores:
        return []
    dominant_lang = max(global_scores.items(), key=lambda kv: kv[1])[0]
    fold_en = dominant_lang in _EN_TOLERANT_HOSTS

    # Chọn ngôn ngữ thắng ở mỗi bin (tạm giữ 'en' tách riêng để đo độ dài cụm trước khi quyết định gộp)
    labels: list[str] = []
    peaks: list[float] = []
    counts: list[int] = []
    for b in range(n_bins):
        scores = bin_scores[b]
        if scores:
            best_lg = max(scores.items(), key=lambda kv: kv[1])[0]
            labels.append(best_lg)
            peaks.append(bin_peaks[b].get(best_lg, 0.0))
            counts.append(bin_counts[b].get(best_lg, 0))
        else:
            labels.append("")
            peaks.append(0.0)
            counts.append(0)

    # Điền các bin trống: chỉ nối ngoại ngữ nếu cả 2 phía cùng khớp, còn lại về dominant_lang
    for b in range(n_bins):
        if not labels[b]:
            prev_lg = next((labels[i] for i in range(b - 1, -1, -1) if labels[i]), "")
            next_lg = next((labels[i] for i in range(b + 1, n_bins) if labels[i]), "")
            if prev_lg and prev_lg == next_lg:
                labels[b] = prev_lg
            else:
                labels[b] = dominant_lang

    # Lọc triệt để nhiễu đơn lẻ 1 bin (~0.35s): 1 cửa sổ đơn độc không thể là một câu nói ngoại ngữ
    smoothed = list(labels)
    for b in range(n_bins):
        left = smoothed[b - 1] if b > 0 else dominant_lang
        right = labels[b + 1] if b + 1 < n_bins else left
        if smoothed[b] != left and smoothed[b] != right:
            smoothed[b] = left if left == right else dominant_lang

    # Gom các bin liên tiếp cùng ngôn ngữ thành vùng [start_ms, end_ms, lang] kèm đỉnh xác suất + số cửa sổ thật
    total_ms = int(round(total_sec * 1000))
    raw_runs: list[list[Any]] = []
    run_start = 0
    run_lang = smoothed[0]
    run_peak = peaks[0]
    run_support = counts[0]
    for b in range(1, n_bins + 1):
        cur_lang = smoothed[b] if b < n_bins else None
        if cur_lang != run_lang:
            s_ms = int(round(run_start * bin_sec * 1000))
            e_ms = min(total_ms, int(round(b * bin_sec * 1000)))
            if e_ms > s_ms:
                raw_runs.append([s_ms, e_ms, run_lang, run_peak, run_support])
            if b < n_bins:
                run_start = b
                run_lang = smoothed[b]
                run_peak = peaks[b]
                run_support = counts[b]
        elif b < n_bins:
            if peaks[b] > run_peak:
                run_peak = peaks[b]
            run_support += counts[b]

    # Lọc đảo ngoại ngữ quá ngắn (<850ms luôn bỏ, <1s khi pk < 0.85, hoặc <3 cửa sổ thật nếu <1.2s)
    for i, run in enumerate(raw_runs):
        s_ms, e_ms, lg, pk, sup = run
        dur = e_ms - s_ms
        is_noise = lg != dominant_lang and (
            dur < _LID_HARD_MIN_FOREIGN_MS
            or (dur < _LID_MIN_FOREIGN_MS and pk < _LID_STRONG_CONF)
            or (dur < 1200 and sup < 3)
        )
        if is_noise:
            left_lg = raw_runs[i - 1][2] if i > 0 else dominant_lang
            right_lg = raw_runs[i + 1][2] if i + 1 < len(raw_runs) else left_lg
            run[2] = left_lg if left_lg == right_lg else dominant_lang

    # Nếu ngôn ngữ chính chịu được EN ('vi'): gộp từ/câu EN ngắn (<3.5s) vào host, GIỮ câu EN dài >=3.5s
    if fold_en:
        for i, run in enumerate(raw_runs):
            s_ms, e_ms, lg, _pk, _sup = run
            if lg == "en" and (e_ms - s_ms) < _EN_HOST_FOLD_MAX_MS:
                left_lg = raw_runs[i - 1][2] if i > 0 else dominant_lang
                right_lg = raw_runs[i + 1][2] if i + 1 < len(raw_runs) else left_lg
                run[2] = left_lg if left_lg == right_lg else dominant_lang

    # Gộp lại các vùng liền kề cùng ngôn ngữ sau khi lọc đảo nhiễu
    regions: list[tuple[int, int, str]] = []
    for s_ms, e_ms, lg, _pk, _sup in raw_runs:
        if regions and regions[-1][2] == lg:
            regions[-1] = (regions[-1][0], e_ms, lg)
        else:
            regions.append((s_ms, e_ms, lg))
    return regions


def _snap_region_boundaries_to_valleys(
    samples: np.ndarray,
    regions: list[tuple[int, int, str]],
    *,
    sr: int = TINYASR_DEFAULT_SAMPLE_RATE,
    search_ms: int = _VALLEY_SEARCH_MS,
) -> list[tuple[int, int, str]]:
    """
    Hít các mốc chuyển tiếp giữa 2 vùng ngôn ngữ về điểm yên tĩnh nhất (thung lũng RMS 60ms) trong ±search_ms,
    tránh cắt ngang giữa từ ở đầu/cuối câu ngoại ngữ xen kẽ.
    """
    if len(regions) <= 1 or samples.size < sr // 4:
        return regions
    # Khung 140ms lọc bỏ khe ngắt âm ngắn giữa các âm tiết (<80ms) để ưu tiên khoảng nghỉ thật giữa hai câu
    frame_len = max(1, int(sr * 0.14))  # 140ms
    hop = max(1, int(sr * 0.02))        # 20ms
    sq = np.asarray(samples, dtype=np.float32) ** 2
    csum = np.concatenate(([0.0], np.cumsum(sq, dtype=np.float64)))
    n_frames = max(1, (len(sq) - frame_len) // hop + 1)
    idx0 = np.arange(n_frames) * hop
    rms = np.sqrt(np.maximum(0.0, (csum[idx0 + frame_len] - csum[idx0]) / float(frame_len)))

    snapped = [list(r) for r in regions]
    for i in range(len(snapped) - 1):
        b_ms = snapped[i][1]
        min_ms = snapped[i][0] + 350
        max_ms = snapped[i + 1][1] - 350
        lo_ms = max(min_ms, b_ms - search_ms)
        hi_ms = min(max_ms, b_ms + search_ms)
        if hi_ms <= lo_ms:
            continue
        f_lo = max(0, int((lo_ms / 1000.0 * sr - frame_len * 0.5) / hop))
        f_hi = min(n_frames - 1, int((hi_ms / 1000.0 * sr - frame_len * 0.5) / hop))
        if f_hi <= f_lo:
            continue
        # Chọn tâm của khoảng lặng thấp nhất (ưu tiên khoảng nghỉ thật, tránh nhảy về khe ngắt giữa chữ)
        sub = rms[f_lo: f_hi + 1]
        centers_ms = ((np.arange(f_lo, f_hi + 1) * hop + frame_len * 0.5) / float(sr)) * 1000.0
        peak_e = float(np.max(sub)) + 1e-8
        score = (sub / peak_e) + 0.005 * (np.abs(centers_ms - b_ms) / float(max(1, search_ms)))
        best_f = int(np.argmin(score))
        # Mở rộng sang 2 bên của thung lũng phẳng (RMS <= max(min*2.0, peak*0.04)) rồi lấy điểm giữa khe nghỉ
        valley_thresh = max(float(sub[best_f]) * 2.0, peak_e * 0.04)
        l_idx = best_f
        while l_idx > 0 and float(sub[l_idx - 1]) <= valley_thresh:
            l_idx -= 1
        r_idx = best_f
        while r_idx + 1 < len(sub) and float(sub[r_idx + 1]) <= valley_thresh:
            r_idx += 1
        new_b = int(round(0.5 * (float(centers_ms[l_idx]) + float(centers_ms[r_idx]))))
        snapped[i][1] = new_b
        snapped[i + 1][0] = new_b

    return [(int(s), int(e), str(lg)) for s, e, lg in snapped if e > s]


def _filter_short_regions_post_snap(
    regions: list[tuple[int, int, str]],
    min_foreign_ms: int = _LID_HARD_MIN_FOREIGN_MS,
) -> list[tuple[int, int, str]]:
    """Loại đảo ngoại ngữ co lại dưới `min_foreign_ms` sau bước hít biên rồi gộp lại các vùng cùng ngôn ngữ."""
    if not regions:
        return []
    if len(regions) <= 1:
        return list(regions)
    totals: dict[str, int] = {}
    for s, e, lg in regions:
        totals[lg] = totals.get(lg, 0) + max(0, e - s)
    dominant = max(totals.items(), key=lambda kv: kv[1])[0]

    items = [[int(s), int(e), str(lg)] for s, e, lg in regions]
    for i, item in enumerate(items):
        s, e, lg = item
        if lg != dominant and (e - s) < min_foreign_ms:
            left_lg = items[i - 1][2] if i > 0 else dominant
            right_lg = items[i + 1][2] if i + 1 < len(items) else left_lg
            item[2] = left_lg if left_lg == right_lg else dominant

    merged: list[tuple[int, int, str]] = []
    for s, e, lg in items:
        if e <= s:
            continue
        if merged and merged[-1][2] == lg:
            merged[-1] = (merged[-1][0], e, lg)
        else:
            merged.append((s, e, lg))
    return merged


class _TinyAsrCLib:
    """Bọc mỏng `ctypes.CDLL` cho `tinyasr.dll` (cả `tinyasr_*` và `tinylid_*`), nạp 1 lần dùng chung."""

    _cache_lock = threading.Lock()
    _instances: dict[str, "_TinyAsrCLib"] = {}

    @classmethod
    def get(cls, dll_path: str) -> "_TinyAsrCLib":
        key = os.path.normcase(os.path.abspath(dll_path))
        with cls._cache_lock:
            inst = cls._instances.get(key)
            if inst is None:
                inst = cls(dll_path)
                cls._instances[key] = inst
            return inst

    def __init__(self, dll_path: str) -> None:
        self.dll_path = dll_path
        lib = ctypes.CDLL(dll_path)
        self.lib = lib

        # --- tinyasr core ---
        lib.tinyasr_version.argtypes = []
        lib.tinyasr_version.restype = ctypes.c_uint32

        lib.tinyasr_load.argtypes = [
            ctypes.c_char_p, ctypes.c_size_t,
            ctypes.c_char_p, ctypes.c_size_t,
            ctypes.c_char_p, ctypes.c_size_t,
        ]
        lib.tinyasr_load.restype = ctypes.c_void_p

        lib.tinyasr_free.argtypes = [ctypes.c_void_p]
        lib.tinyasr_free.restype = None

        lib.tinyasr_lang_count.argtypes = [ctypes.c_void_p]
        lib.tinyasr_lang_count.restype = ctypes.c_uint32

        lib.tinyasr_lang.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        lib.tinyasr_lang.restype = ctypes.c_char_p

        lib.tinyasr_set_threads.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        lib.tinyasr_set_threads.restype = None

        # --- tinyasr file transcription ---
        lib.tinyasr_file_new.argtypes = [
            ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32,
            ctypes.c_char_p, ctypes.c_size_t,
        ]
        lib.tinyasr_file_new.restype = ctypes.c_void_p

        lib.tinyasr_file_set_context.argtypes = [
            ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_float,
        ]
        lib.tinyasr_file_set_context.restype = None

        lib.tinyasr_file_push.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(ctypes.c_float), ctypes.c_size_t,
        ]
        lib.tinyasr_file_push.restype = None

        lib.tinyasr_file_finish.argtypes = [ctypes.c_void_p]
        lib.tinyasr_file_finish.restype = None

        lib.tinyasr_file_next.argtypes = [ctypes.c_void_p]
        lib.tinyasr_file_next.restype = ctypes.c_char_p

        lib.tinyasr_file_progress.argtypes = [ctypes.c_void_p]
        lib.tinyasr_file_progress.restype = ctypes.c_float

        lib.tinyasr_file_free.argtypes = [ctypes.c_void_p]
        lib.tinyasr_file_free.restype = None

        # --- tinylid (optional) ---
        self.has_tinylid = hasattr(lib, "tinylid_load") and hasattr(lib, "tinylid_detect")
        if self.has_tinylid:
            lib.tinylid_load.argtypes = [ctypes.c_char_p, ctypes.c_size_t]
            lib.tinylid_load.restype = ctypes.c_void_p

            lib.tinylid_free.argtypes = [ctypes.c_void_p]
            lib.tinylid_free.restype = None

            lib.tinylid_set_threads.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
            lib.tinylid_set_threads.restype = None

            lib.tinylid_set_vad.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t]
            lib.tinylid_set_vad.restype = ctypes.c_int32

            lib.tinylid_detect.argtypes = [
                ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_float), ctypes.c_size_t,
                ctypes.c_char_p,
                ctypes.c_char_p, ctypes.c_size_t,
                ctypes.POINTER(ctypes.c_float),
            ]
            lib.tinylid_detect.restype = ctypes.c_int32


def _load_audio_16k(audio_input: Any) -> np.ndarray:
    """Chuyển đầu vào (np.ndarray 16kHz hoặc đường dẫn tệp media) sang mảng float32 1D liên tục [-1, 1]."""
    if isinstance(audio_input, np.ndarray):
        arr = np.asarray(audio_input, dtype=np.float32)
        if arr.ndim > 1:
            arr = arr.mean(axis=-1).astype(np.float32, copy=False)
        return np.ascontiguousarray(arr, dtype=np.float32)
    from src.processors.acoustic_aligner import AcousticAligner
    path_str = clean_unicode_path(str(audio_input))
    arr = AcousticAligner.load_audio_samples(path_str)
    if arr is None:
        raise RuntimeError(f"Không giải mã được âm thanh 16kHz từ '{path_str}'")
    return np.ascontiguousarray(arr, dtype=np.float32)


class TinyASREngine(BaseSpeechEngine):
    """
    Engine STT TinyASR (Telegram INT4 Zipformer) chạy thuần CPU SIMD qua `tinyasr.dll`.
    Chạy trên luồng nền của `SubtitleService`, không chặn luồng UI Qt.
    Hỗ trợ đầy đủ mix đa ngôn ngữ (dò nhanh bằng `TinyLID` + tự động chuyển đổi gói `.tzf.gz` với LRU cache).
    """

    capabilities: EngineCapabilities = EngineCapabilities(
        provides_word_timestamps=True,
        supports_language_probe=True,
        supports_language_regions=True,
        needs_vad_chunking=False,
        supports_non_latin_words=True,
        supports_compute_type=False,
        supports_beam_decoding=True,
        supports_initial_prompt=True,
        supports_gpu_acceleration=False,
        always_uses_cpu_threads=True,
        runtime_label="TinyASR Rust INT4 (CPU SIMD)",
    )

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._clib: _TinyAsrCLib | None = None
        # LRU cache: norm_dir -> (model_handle, supported_langs, loaded_threads)
        self._pack_cache: OrderedDict[str, tuple[int, list[str], int]] = OrderedDict()
        self._lid_handle: int | None = None
        self._lid_threads: int = 0
        self._vad_bytes_cache: bytes | None = None
        self._lid_scan_cache: OrderedDict[tuple, list[tuple[float, float, str, float]]] = OrderedDict()

    def _effective_threads(self, options: ProcessingOptions) -> int:
        req = int(getattr(options, "cpu_threads", 0) or 0)
        if req > 0:
            return max(1, min(req, 16))
        cores = os.cpu_count() or 4
        return max(1, min(cores // 2 or 1, 4))

    def _ensure_clib_locked(self, model_dir: str | None) -> _TinyAsrCLib:
        if self._clib is not None:
            return self._clib
        dll_path = resolve_tinyasr_dll(model_dir)
        if not dll_path:
            raise RuntimeError(
                "Không tìm thấy runtime `tinyasr.dll` trong `src/_native/` hoặc thư mục model TinyASR."
            )
        self._clib = _TinyAsrCLib.get(dll_path)
        return self._clib

    def _ensure_vad_bytes_locked(self, model_dir: str) -> bytes:
        if self._vad_bytes_cache is not None:
            return self._vad_bytes_cache
        vad_file = _find_aux_file(model_dir, TINYASR_VAD_FILE, TINYASR_VAD_GZ_FILE)
        if not vad_file:
            raise FileNotFoundError(
                f"Không thấy `{TINYASR_VAD_GZ_FILE}` hoặc `{TINYASR_VAD_FILE}` cần cho TinyASR trong '{model_dir}'"
            )
        self._vad_bytes_cache = _read_maybe_gzip(vad_file)
        return self._vad_bytes_cache

    def _ensure_lid_locked(self, model_dir: str, threads: int) -> int | None:
        clib = self._ensure_clib_locked(model_dir)
        if not clib.has_tinylid:
            return None
        if self._lid_handle:
            if threads != self._lid_threads:
                clib.lib.tinylid_set_threads(self._lid_handle, int(threads))
                self._lid_threads = int(threads)
            return self._lid_handle
        lid_file = _find_aux_file(model_dir, TINYASR_LID_FILE, TINYASR_LID_GZ_FILE)
        if not lid_file:
            return None
        try:
            lid_bytes = _read_maybe_gzip(lid_file)
            lh = clib.lib.tinylid_load(lid_bytes, len(lid_bytes))
            if lh:
                clib.lib.tinylid_set_threads(lh, int(threads))
                try:
                    vad_bytes = self._ensure_vad_bytes_locked(model_dir)
                    clib.lib.tinylid_set_vad(lh, vad_bytes, len(vad_bytes))
                except Exception:
                    pass
                self._lid_handle = int(lh)
                self._lid_threads = int(threads)
                logger.info(f"[TinyASR] Đã nạp TinyLID từ '{os.path.basename(lid_file)}' (threads={threads})")
                return self._lid_handle
        except Exception as ex:
            logger.warning(f"[TinyASR] Không nạp được TinyLID ({ex}).")
        return None

    def _load_pack_locked(
        self,
        pack_dir: str,
        threads: int,
        on_progress: Callable[[str, float | None], None] | None = None,
    ) -> tuple[int, list[str]]:
        norm_dir = os.path.normpath(clean_unicode_path(pack_dir))
        if not norm_dir or not os.path.isdir(norm_dir):
            raise FileNotFoundError(f"Không tìm thấy thư mục model TinyASR: '{pack_dir}'")

        clib = self._ensure_clib_locked(norm_dir)
        key = os.path.normcase(os.path.abspath(norm_dir))
        cached = self._pack_cache.get(key)
        if cached is not None:
            handle, langs, prev_threads = cached
            if threads != prev_threads:
                clib.lib.tinyasr_set_threads(handle, int(threads))
                self._pack_cache[key] = (handle, langs, int(threads))
            self._pack_cache.move_to_end(key)
            return handle, langs

        asr_file = find_tinyasr_model_file(norm_dir)
        if not asr_file:
            raise FileNotFoundError(f"Không thấy tệp `.tzf` / `.tzf.gz` trong '{norm_dir}'")
        vad_bytes = self._ensure_vad_bytes_locked(norm_dir)

        if on_progress:
            on_progress(f"Đang nạp TinyASR ({os.path.basename(asr_file)})...", 0.0)

        asr_bytes = _read_maybe_gzip(asr_file)
        err = ctypes.create_string_buffer(_ERR_BUF_SIZE)
        handle = clib.lib.tinyasr_load(
            asr_bytes, len(asr_bytes),
            vad_bytes, len(vad_bytes),
            err, len(err),
        )
        if not handle:
            msg = err.value.decode("utf-8", errors="replace").strip() or "Lỗi nạp model không xác định"
            raise RuntimeError(f"TinyASR không nạp được '{os.path.basename(asr_file)}': {msg}")

        clib.lib.tinyasr_set_threads(handle, int(threads))
        n_langs = int(clib.lib.tinyasr_lang_count(handle))
        langs = []
        for idx in range(n_langs):
            raw_code = clib.lib.tinyasr_lang(handle, idx)
            if raw_code:
                langs.append(raw_code.decode("utf-8", errors="replace"))

        while len(self._pack_cache) >= _MAX_CACHED_PACKS:
            _old_key, (old_handle, _old_langs, _old_th) = self._pack_cache.popitem(last=False)
            try:
                clib.lib.tinyasr_free(old_handle)
            except Exception:
                pass

        self._pack_cache[key] = (int(handle), langs, int(threads))
        logger.info(
            f"[TinyASR] Đã nạp '{os.path.basename(asr_file)}' "
            f"(v{clib.lib.tinyasr_version()}, langs={langs}, threads={threads}, cache={len(self._pack_cache)})"
        )
        return int(handle), langs

    def _free_handles_locked(self) -> None:
        if self._clib:
            if self._lid_handle:
                try:
                    self._clib.lib.tinylid_free(self._lid_handle)
                except Exception:
                    pass
            for _k, (handle, _langs, _th) in self._pack_cache.items():
                try:
                    self._clib.lib.tinyasr_free(handle)
                except Exception:
                    pass
        self._lid_handle = None
        self._lid_threads = 0
        self._pack_cache.clear()
        self._lid_scan_cache.clear()
        self._vad_bytes_cache = None

    def _detect_lid_window_locked(
        self,
        lid_handle: int,
        samples_slice: np.ndarray,
        candidates_bytes: bytes | None,
    ) -> tuple[str, float]:
        assert self._clib is not None
        if samples_slice.size < 1600:
            return "", 0.0
        chunk = np.ascontiguousarray(samples_slice, dtype=np.float32)
        out_buf = ctypes.create_string_buffer(32)
        prob = ctypes.c_float(0.0)
        rc = self._clib.lib.tinylid_detect(
            lid_handle,
            chunk.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
            int(chunk.size),
            candidates_bytes,
            out_buf,
            len(out_buf),
            ctypes.byref(prob),
        )
        if rc == 1:
            return _base_lang_code(out_buf.value.decode("utf-8", errors="replace")), float(prob.value)
        return "", 0.0

    def _scan_lid_windows(
        self,
        samples: np.ndarray,
        options: ProcessingOptions,
        *,
        span_sec: tuple[float, float] | None = None,
        win_sec: float = _LID_WIN_SEC,
        step_sec: float = _LID_STEP_SEC,
        max_windows: int | None = None,
        allow_all_lid_langs: bool = False,
        on_progress: Callable[[str, float | None], None] | None = None,
        cancel_event: Any = None,
    ) -> list[tuple[float, float, str, float]]:
        """Quét TinyLID trên các cửa sổ trượt (chạy nền ngoài luồng UI, hỗ trợ cancel_event & cache tái dùng)."""
        sr = TINYASR_DEFAULT_SAMPLE_RATE
        total_sec = len(samples) / float(sr)
        if total_sec < 0.25:
            return []

        s0 = max(0.0, float(span_sec[0])) if span_sec else 0.0
        s1 = min(total_sec, float(span_sec[1])) if span_sec else total_sec
        if s1 - s0 < 0.25:
            return []

        if allow_all_lid_langs:
            cand_bytes: bytes | None = None
        else:
            siblings = discover_sibling_packs(options.model_size)
            if len(siblings) <= 1:
                only_lang = next(iter(siblings.keys()), "")
                return [(s0, s1, only_lang, 1.0)] if only_lang else []
            cand_bytes = ",".join(sorted(siblings.keys())).encode("utf-8")

        head_sig = samples[:64].tobytes() if samples.size >= 64 else samples.tobytes()
        tail_sig = samples[-64:].tobytes() if samples.size >= 64 else b""
        mid_idx = samples.size // 2
        mid_sig = samples[max(0, mid_idx - 32): min(samples.size, mid_idx + 32)].tobytes()
        cache_key = (
            int(samples.size), head_sig, mid_sig, tail_sig,
            round(s0, 3), round(s1, 3), round(win_sec, 3), round(step_sec, 3),
            int(max_windows or 0), cand_bytes or b"*",
        )
        with self._lock:
            cached_preds = self._lid_scan_cache.get(cache_key)
            if cached_preds is not None:
                self._lid_scan_cache.move_to_end(cache_key)
                return list(cached_preds)

        starts: list[float] = []
        if max_windows and (s1 - s0) > max_windows * step_sec * 1.5:
            span_len = max(0.1, (s1 - s0) - win_sec)
            for i in range(max_windows):
                frac = (i + 0.5) / float(max_windows)
                starts.append(s0 + frac * span_len)
        else:
            cur = s0
            while cur < s1 - 0.35:
                starts.append(cur)
                cur += step_sec
            if not starts:
                starts.append(s0)

        threads = self._effective_threads(options)
        out: list[tuple[float, float, str, float]] = []

        with self._lock:
            lid_handle = self._ensure_lid_locked(options.model_size, threads)
            if not lid_handle:
                return []
            for idx, st in enumerate(starts):
                if cancel_event and cancel_event.is_set():
                    raise TranscriptionCancelled("Đã hủy quá trình dò ngôn ngữ.")
                en = min(s1, st + win_sec)
                if en - st < 0.35:
                    continue
                i0 = int(round(st * sr))
                i1 = min(len(samples), int(round(en * sr)))
                sub = samples[i0:i1]
                # Bỏ qua cửa sổ im lặng tuyệt đối (< -80dB) để tăng tốc quét khoảng nghỉ
                if sub.size == 0 or float(np.max(np.abs(sub))) < 1e-4:
                    continue
                lg, prob = self._detect_lid_window_locked(lid_handle, sub, cand_bytes)
                if lg:
                    out.append((round(st, 3), round(en, 3), lg, round(prob, 4)))
                if on_progress and (idx == 0 or (idx + 1) % 10 == 0 or idx + 1 == len(starts)):
                    on_progress("TinyLID đang dò ngôn ngữ...", (idx + 1) / float(len(starts)))

            self._lid_scan_cache[cache_key] = list(out)
            while len(self._lid_scan_cache) > _LID_SCAN_CACHE_MAX:
                self._lid_scan_cache.popitem(last=False)
        return out

    def probe_languages(
        self,
        audio_samples: Any,
        options: ProcessingOptions,
        on_progress: Callable[[str, float | None], None] | None = None,
        cancel_event: Any = None,
        span_sec: tuple[float, float] | None = None,
        max_windows: int = 6,
        should_stop: Callable[[list], bool] | None = None,
        allow_all_lid_langs: bool = False,
    ) -> list[tuple[float, float, str, float]]:
        """Quét dày toàn vùng bằng TinyLID để không bỏ sót câu xen ngoại ngữ ngắn dù file dài 5-60 phút."""
        if cancel_event and cancel_event.is_set():
            raise TranscriptionCancelled("Đã hủy quá trình dò ngôn ngữ.")
        samples = _load_audio_16k(audio_samples)
        return self._scan_lid_windows(
            samples, options, span_sec=span_sec, win_sec=_LID_WIN_SEC, step_sec=_LID_STEP_SEC,
            max_windows=None, allow_all_lid_langs=allow_all_lid_langs,
            on_progress=on_progress, cancel_event=cancel_event,
        )

    def detect_language_regions(
        self,
        audio_samples: Any,
        options: ProcessingOptions,
        on_progress: Callable[[str, float | None], None] | None = None,
        cancel_event: Any = None,
        allow_all_lid_langs: bool = False,
    ) -> list[tuple[int, int, str]]:
        """Phân vùng ngôn ngữ chính xác cho audio nói lẫn bằng TinyLID trượt + gom vùng mượt."""
        if cancel_event and cancel_event.is_set():
            raise TranscriptionCancelled("Đã hủy quá trình phân vùng ngôn ngữ.")
        samples = _load_audio_16k(audio_samples)
        total_sec = len(samples) / float(TINYASR_DEFAULT_SAMPLE_RATE)
        if total_sec < 0.3:
            return []
        preds = self._scan_lid_windows(
            samples, options, win_sec=_LID_WIN_SEC, step_sec=_LID_STEP_SEC,
            max_windows=None, allow_all_lid_langs=allow_all_lid_langs,
            on_progress=on_progress, cancel_event=cancel_event,
        )
        regions = _windows_to_language_regions(preds, total_sec, bin_sec=_LID_STEP_SEC)
        regions = _snap_region_boundaries_to_valleys(samples, regions, sr=TINYASR_DEFAULT_SAMPLE_RATE)
        regions = _filter_short_regions_post_snap(regions)
        if regions:
            summary = ", ".join(f"{s/1000:.2f}-{e/1000:.2f}s:{lg}" for s, e, lg in regions[:12])
            logger.info(f"[TinyASR] TinyLID phân vùng ({len(regions)} vùng): {summary}")
        return regions

    def _resolve_pack_and_language_locked(
        self,
        default_dir: str,
        samples: np.ndarray,
        requested_lang: str | None,
        threads: int,
        on_progress: Callable[[str, float | None], None] | None = None,
    ) -> tuple[int, str]:
        """Chọn đúng gói `.tzf.gz` (kể cả gói anh em cho mix ngôn ngữ) và mã ngôn ngữ khớp cho `tinyasr_file_new`."""
        req_clean = (requested_lang or "").strip()
        req_base = _base_lang_code(req_clean) if req_clean and req_clean.lower() != "auto" else ""

        # 1. Nếu người dùng / SubtitleService chỉ định rõ ngôn ngữ -> tìm gói anh em phù hợp nhất
        target_dir = default_dir
        if req_base:
            siblings = discover_sibling_packs(default_dir)
            if req_base in siblings:
                target_dir = siblings[req_base]

        handle, langs = self._load_pack_locked(target_dir, threads, on_progress=on_progress)
        if not langs:
            raise RuntimeError("Gói model TinyASR không khai báo ngôn ngữ hợp lệ.")

        matched = _match_pack_language(req_clean, langs)
        if matched:
            return handle, matched

        if req_base:
            logger.warning(
                f"[TinyASR] Không thấy gói cho ngôn ngữ '{req_clean}' (gói hiện tại hỗ trợ {langs}); tự chọn ngôn ngữ phù hợp."
            )

        if len(langs) == 1:
            return handle, langs[0]

        # 2. Gói đa ngôn ngữ ở chế độ Auto: dùng TinyLID chọn ngôn ngữ đúng nhất trong gói
        lid_handle = self._ensure_lid_locked(target_dir, threads)
        if lid_handle and samples.size > 0:
            probe_n = min(samples.size, TINYASR_DEFAULT_SAMPLE_RATE * 60)
            cand_bytes = ",".join(langs).encode("utf-8")
            detected, prob = self._detect_lid_window_locked(lid_handle, samples[:probe_n], cand_bytes)
            matched_lid = _match_pack_language(detected, langs)
            if matched_lid:
                logger.info(f"[TinyASR] TinyLID nhận diện ngôn ngữ: '{matched_lid}' (p={prob:.2f})")
                return handle, matched_lid

        return handle, langs[0]

    def transcribe(
        self,
        audio_path: Any,
        options: ProcessingOptions,
        on_progress: Callable[[str, float | None], None] | None = None,
        cancel_event: Any = None,
    ) -> tuple[Iterable[TranscriptionSegment], TranscriptionInfo]:
        if cancel_event and cancel_event.is_set():
            raise TranscriptionCancelled("Đã hủy quá trình giải mã.")

        samples = _load_audio_16k(audio_path)
        duration = round(len(samples) / float(TINYASR_DEFAULT_SAMPLE_RATE), 3)
        threads = self._effective_threads(options)

        with self._lock:
            handle, api_lang = self._resolve_pack_and_language_locked(
                options.model_size,
                samples,
                getattr(options, "language_code", None),
                threads,
                on_progress=on_progress,
            )
            assert self._clib is not None
            lib = self._clib.lib
            norm_lang = _base_lang_code(api_lang) or api_lang

            if samples.size == 0:
                return [], TranscriptionInfo(language=norm_lang, duration=0.0)

            beam_val = int(getattr(getattr(options, "whisper", None), "beam_size", 0) or 0)
            beam = max(0, min(beam_val, 8))
            err = ctypes.create_string_buffer(_ERR_BUF_SIZE)
            f_handle = lib.tinyasr_file_new(
                handle,
                api_lang.encode("utf-8"),
                beam,
                err,
                len(err),
            )
            if not f_handle:
                msg = err.value.decode("utf-8", errors="replace").strip() or "Lỗi khởi tạo phiên giải mã"
                raise RuntimeError(f"TinyASR lỗi tạo phiên cho ngôn ngữ '{api_lang}': {msg}")

            segments: list[TranscriptionSegment] = []
            try:
                prompt = str(getattr(options, "custom_initial_prompt", "") or "").strip()
                if prompt:
                    lib.tinyasr_file_set_context(f_handle, None, None, prompt.encode("utf-8"), ctypes.c_float(0.0))

                def _drain_ready() -> None:
                    while True:
                        if cancel_event and cancel_event.is_set():
                            raise TranscriptionCancelled("Đã hủy quá trình giải mã.")
                        raw_ptr = lib.tinyasr_file_next(f_handle)
                        if not raw_ptr:
                            break
                        try:
                            parsed = json.loads(raw_ptr.decode("utf-8", errors="replace"))
                        except Exception as ex:
                            logger.warning(f"[TinyASR] Bỏ qua mảnh JSON không hợp lệ: {ex}")
                            continue
                        if isinstance(parsed, list):
                            seg = _piece_words_to_segment(parsed)
                            if seg is not None:
                                segments.append(seg)

                total = int(samples.size)
                offset = 0
                while offset < total:
                    if cancel_event and cancel_event.is_set():
                        raise TranscriptionCancelled("Đã hủy quá trình giải mã.")
                    end_idx = min(total, offset + _CHUNK_SAMPLES)
                    chunk = np.ascontiguousarray(samples[offset:end_idx], dtype=np.float32)
                    lib.tinyasr_file_push(
                        f_handle,
                        chunk.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
                        int(chunk.size),
                    )
                    _drain_ready()
                    offset = end_idx
                    if on_progress:
                        prog = float(lib.tinyasr_file_progress(f_handle))
                        ratio = prog if prog >= 0.0 else (offset / float(max(1, total)))
                        on_progress(f"TinyASR ({norm_lang})...", min(0.95, max(0.0, ratio)))

                lib.tinyasr_file_finish(f_handle)
                _drain_ready()
                if on_progress:
                    on_progress(f"TinyASR ({norm_lang}) hoàn tất", 1.0)
            finally:
                lib.tinyasr_file_free(f_handle)

        return segments, TranscriptionInfo(language=norm_lang, duration=duration)

    def release(self) -> None:
        with self._lock:
            self._free_handles_locked()
