# -*- coding: utf-8 -*-
"""
Kho mốc thời gian từng từ (word timestamps) theo từng tệp audio, lưu trong cache của app.

Vì sao cần: SRT không chứa mốc từng từ, nên khối mở lại từ SRT phải đoán chữ nào thuộc khúc nào khi rechunk theo
nhịp thở -> chia chữ sai chỗ. Lúc trích xuất Whisper đã có sẵn mốc từng từ: lưu lại theo CLIP (không theo khối) để
tách/gộp/sửa khối về sau không làm hỏng dữ liệu, rồi khi rechunk thì gắn lại vào khối bằng dò khớp thời gian + chữ.

Mất cache (xoá, chuyển máy) hay audio đã đổi thì chỉ quay về cách đoán cũ, không lỗi.
"""
from __future__ import annotations

import difflib
import hashlib
import json
import os
from typing import List, Optional

from src.core.logger import logger
from src.core.types import SubtitleBlock, Word, shift_words
from src.core.cache_store import cache_dir, canon_path, file_signature, write_json_atomic
from src.processors.acoustic_aligner import AcousticAligner, block_tokens

STORE_VERSION = 1
WINDOW_PAD_SEC = 0.30     # Nới khoảng thời gian của khối khi lấy từ ứng viên (kéo mốc tay có thể lệch nhẹ)
MIN_MATCH_RATIO = 0.60    # Dưới mức này coi như khối đã viết lại: không gắn mốc, để thuật toán dùng cách đoán cũ


def _store_path(audio_path: str) -> str:
    key = hashlib.sha1(canon_path(audio_path).encode("utf-8")).hexdigest()
    return os.path.join(cache_dir("word_timings"), f"{key}.json")


def _norm(token: str) -> str:
    return "".join(ch for ch in token if ch.isalnum()).lower()


def _merge_ranges(ranges: List[List[float]]) -> List[List[float]]:
    if not ranges:
        return []
    ordered = sorted((float(a), float(b)) for a, b in ranges if float(b) > float(a))
    if not ordered:
        return []
    merged: List[List[float]] = [[ordered[0][0], ordered[0][1]]]
    for s, e in ordered[1:]:
        if s <= merged[-1][1] + 0.15:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s, e])
    return merged


def _range_covered(start_s: float, end_s: float, mms_ranges: List[List[float]], aligned_source: str) -> bool:
    if aligned_source == "mms":
        return True
    if not mms_ranges:
        return False
    mid = (start_s + end_s) / 2.0
    return any(rs - 0.15 <= start_s and end_s <= re_ + 0.15 or (rs <= mid <= re_) for rs, re_ in mms_ranges)


def _load_payload(audio_path: str) -> Optional[dict]:
    path = _store_path(audio_path)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            payload = json.load(f)
    except (OSError, ValueError):
        return None
    if payload.get("version") != STORE_VERSION or payload.get("signature") != file_signature(audio_path):
        return None
    return payload


def _pack_word_row(ws: float, we: float, tok: str, prob: Optional[float] = None) -> List:
    if prob is not None:
        return [round(ws, 3), round(we, 3), tok, round(float(prob), 3)]
    return [round(ws, 3), round(we, 3), tok]


def _unpack_word_row(row: List) -> Word:
    if len(row) >= 4 and row[3] is not None:
        return Word(start=float(row[0]), end=float(row[1]), word=str(row[2]), probability=float(row[3]))
    return Word(start=float(row[0]), end=float(row[1]), word=str(row[2]))


def save(audio_path: str, chunks: List[dict], source: str = "whisper") -> None:
    """Ghi toàn bộ từ của 1 clip (giờ tính trong chính tệp audio) kèm nguồn căn chỉnh ('mms' | 'whisper')."""
    words = [
        _pack_word_row(w.start, w.end, w.word.strip(), getattr(w, "probability", None))
        for ch in chunks if not ch.get("metadata_block")
        for w in (ch.get("words") or []) if w.word and w.word.strip()
    ]
    signature = file_signature(audio_path)
    if not words or signature is None:
        return
    src = "mms" if source == "mms" else "whisper"
    mms_ranges = [[words[0][0], words[-1][1]]] if src == "mms" else []
    payload = {
        "version": STORE_VERSION,
        "audio": canon_path(audio_path),
        "signature": signature,
        "aligned_source": src,
        "mms_ranges": mms_ranges,
        "words": words,
    }
    err = write_json_atomic(_store_path(audio_path), payload)
    if err:
        logger.warning(f"[WordTimings] Không lưu được mốc từng từ cho '{audio_path}': {err}")


def update_range(
    audio_path: str,
    blocks: List[SubtitleBlock],
    *,
    source: str = "mms",
    offset_sec: float = 0.0,
    speed: float = 1.0,
) -> bool:
    """
    Ghi đè / nâng cấp mốc từng từ cho một đoạn hoặc toàn bộ clip vào cache (quy về giờ cục bộ của tệp audio).
    Dùng sau khi chạy MMS Forced Alignment để mọi thao tác tách/gộp/rechunk về sau dùng lại ngay mốc chuẩn.
    """
    signature = file_signature(audio_path)
    if not blocks or signature is None:
        return False
    sp = max(0.25, float(speed or 1.0))
    new_words: List[List] = []
    block_spans: List[List[float]] = []
    for b in blocks:
        if getattr(b, "is_metadata", False) or getattr(b, "is_header_metadata", False):
            continue
        if not b.words:
            continue
        b_min: Optional[float] = None
        b_max: Optional[float] = None
        for w in b.words:
            tok = (w.word or "").strip()
            if not tok:
                continue
            ws = max(0.0, (float(w.start) - offset_sec) * sp)
            we = max(ws, (float(w.end) - offset_sec) * sp)
            new_words.append(_pack_word_row(ws, we, tok, getattr(w, "probability", None)))
            b_min = ws if b_min is None else min(b_min, ws)
            b_max = we if b_max is None else max(b_max, we)
        if b_min is not None and b_max is not None:
            block_spans.append([round(b_min, 3), round(b_max, 3)])
    if not new_words or not block_spans:
        return False

    merged_new_spans = _merge_ranges(block_spans)
    existing = _load_payload(audio_path)
    old_words = list(existing.get("words", [])) if existing else []
    old_source = str(existing.get("aligned_source", "whisper")) if existing else "whisper"
    old_ranges = list(existing.get("mms_ranges", [])) if existing else []

    # Chỉ thay thế đúng các khoảng từng khối vừa cập nhật, KHÔNG xoá nhầm các từ nằm giữa hai khối cách xa nhau
    def _overlaps_any_span(row_s: float, row_e: float) -> bool:
        for s_lo, s_hi in merged_new_spans:
            if row_e > s_lo + 0.01 and row_s < s_hi - 0.01:
                return True
        return False

    kept = [
        row for row in old_words
        if not _overlaps_any_span(float(row[0]), float(row[1]))
    ]
    merged_words = kept + new_words
    merged_words.sort(key=lambda r: (float(r[0]), float(r[1])))

    src = "mms" if source == "mms" else old_source
    mms_ranges = _merge_ranges(old_ranges + (merged_new_spans if source == "mms" else []))
    full_mms = (
        src == "mms"
        and (not kept or old_source == "mms" or (len(mms_ranges) == 1 and mms_ranges[0][0] <= merged_words[0][0] + 0.2 and mms_ranges[0][1] >= merged_words[-1][1] - 0.2))
    )
    payload = {
        "version": STORE_VERSION,
        "audio": canon_path(audio_path),
        "signature": signature,
        "aligned_source": "mms" if full_mms else ("whisper" if old_source != "mms" else "mms"),
        "mms_ranges": mms_ranges,
        "words": merged_words,
    }
    err = write_json_atomic(_store_path(audio_path), payload)
    if err:
        logger.warning(f"[WordTimings] Không cập nhật được mốc từng từ cho '{audio_path}': {err}")
        return False
    return True


def remove(audio_path: str) -> None:
    """Xoá tệp cache mốc từ của một tệp tạm (vd WAV cắt vùng In/Out sau khi đã gom về clip gốc)."""
    if not audio_path:
        return
    path = _store_path(audio_path)
    try:
        if os.path.isfile(path):
            os.remove(path)
    except OSError:
        pass


def load_with_meta(audio_path: str) -> tuple[List[Word], str, List[List[float]]]:
    """Trả về (words, aligned_source, mms_ranges) trong giờ cục bộ của clip."""
    payload = _load_payload(audio_path)
    if payload is None:
        return [], "", []
    words = [_unpack_word_row(row) for row in payload.get("words", []) if len(row) >= 3]
    src = str(payload.get("aligned_source", "whisper") or "whisper")
    ranges = [[float(a), float(b)] for a, b in (payload.get("mms_ranges") or []) if float(b) > float(a)]
    return words, src, ranges


def load(audio_path: str) -> List[Word]:
    """Mốc từng từ đã lưu của clip; rỗng nếu chưa có hoặc audio đã đổi (kích thước / thời điểm sửa khác)."""
    words, _src, _ranges = load_with_meta(audio_path)
    return words


def align_block(block: SubtitleBlock, pool: List[Word]) -> Optional[List[Word]]:
    """
    Mốc cho từng chữ của khối, lấy từ pool (giờ cùng hệ với khối). Chữ còn khớp lấy đúng mốc gốc; chữ thêm/sửa
    tay thì nội suy giữa 2 chữ khớp gần nhất. Chữ trả về luôn là chữ hiện tại của khối (giữ dấu câu, hoa/thường).
    """
    tokens, joiner = block_tokens(block.text)
    if not tokens or not pool:
        return None
    b_s, b_e = block.start_ms / 1000.0, block.end_ms / 1000.0
    cands = [w for w in pool if w.end > b_s - WINDOW_PAD_SEC and w.start < b_e + WINDOW_PAD_SEC]
    if not cands:
        return None
    if not joiner:
        # CJK không có ranh giới từ trong văn bản: so theo ký tự, word nhiều ký tự của Whisper chia đều thời lượng
        cands = [Word(start=w.start + k * (w.end - w.start) / len(chars),
                      end=w.start + (k + 1) * (w.end - w.start) / len(chars), word=ch)
                 for w in cands for chars in [block_tokens(w.word)[0] or [w.word]] for k, ch in enumerate(chars)]

    matcher = difflib.SequenceMatcher(a=[_norm(w.word) for w in cands], b=[_norm(t) for t in tokens], autojunk=False)
    times: List[Optional[tuple]] = [None] * len(tokens)
    for m in matcher.get_matching_blocks():
        for k in range(m.size):
            src = cands[m.a + k]
            times[m.b + k] = (src.start, src.end, getattr(src, "probability", None))
    matched = sum(1 for t in times if t is not None)
    if matched / len(tokens) < MIN_MATCH_RATIO:
        return None

    # Nội suy các đoạn chữ không khớp trong khoảng giữa mốc khớp trước và sau (hoặc biên khối)
    i = 0
    while i < len(tokens):
        if times[i] is not None:
            i += 1
            continue
        j = i
        while j < len(tokens) and times[j] is None:
            j += 1
        left = times[i - 1][1] if i > 0 else b_s
        right = times[j][0] if j < len(tokens) else b_e
        span = max(0.0, right - left) / (j - i)
        for k in range(i, j):
            times[k] = (left + (k - i) * span, left + (k - i + 1) * span, None)
        i = j

    return [Word(start=s, end=max(s, e), word=t, probability=p) for (s, e, p), t in zip(times, tokens)]


def attach_words(blocks: List[SubtitleBlock], audio_path: str, offset_sec: float = 0.0,
                 speed: float = 1.0) -> List[SubtitleBlock]:
    """
    Gắn mốc từng từ đã lưu vào các khối (giờ của khối = giờ trong audio / speed + offset_sec).
    Nếu cache đã được nâng cấp MMS cho vùng này thì tự động nâng cấp luôn khối đang chỉ mang mốc Whisper DTW.
    """
    pool, aligned_source, mms_ranges = load_with_meta(audio_path)
    if not pool:
        return blocks
    sp = max(0.25, float(speed or 1.0))
    shifted_pool = shift_words(pool, offset_sec, sp) if (offset_sec or sp != 1.0) else pool
    result = []
    for b in blocks:
        loc_s = max(0.0, (b.start_ms / 1000.0 - offset_sec) * sp)
        loc_e = max(loc_s, (b.end_ms / 1000.0 - offset_sec) * sp)
        cache_is_mms = _range_covered(loc_s, loc_e, mms_ranges, aligned_source)
        has_valid = AcousticAligner.words_matching_tokens(b) is not None
        if has_valid and (b.words_source == "mms" or not cache_is_mms):
            result.append(b)
            continue
        words = align_block(b, shifted_pool)
        if words:
            result.append(SubtitleBlock(
                start=b.start, end=b.end, text=b.text, is_metadata=b.is_metadata,
                words=words,
                words_source="mms" if cache_is_mms else (aligned_source or "whisper"),
                source=b.source, locked=b.locked, disabled=b.disabled,
            ))
        else:
            result.append(b)
    return result
