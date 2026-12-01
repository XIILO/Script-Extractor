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


def save(audio_path: str, chunks: List[dict]) -> None:
    """Ghi toàn bộ từ của 1 clip (giờ tính trong chính tệp audio). Lỗi chỉ ghi log: không được làm hỏng bước xuất SRT."""
    words = [
        [round(w.start, 3), round(w.end, 3), w.word.strip()]
        for ch in chunks if not ch.get("metadata_block")
        for w in (ch.get("words") or []) if w.word and w.word.strip()
    ]
    signature = file_signature(audio_path)
    if not words or signature is None:
        return
    payload = {"version": STORE_VERSION, "audio": canon_path(audio_path), "signature": signature, "words": words}
    err = write_json_atomic(_store_path(audio_path), payload)
    if err:
        logger.warning(f"[WordTimings] Không lưu được mốc từng từ cho '{audio_path}': {err}")


def load(audio_path: str) -> List[Word]:
    """Mốc từng từ đã lưu của clip; rỗng nếu chưa có hoặc audio đã đổi (kích thước / thời điểm sửa khác)."""
    path = _store_path(audio_path)
    if not os.path.isfile(path):
        return []
    try:
        with open(path, "r", encoding="utf-8") as f:
            payload = json.load(f)
    except (OSError, ValueError):
        return []
    if payload.get("version") != STORE_VERSION or payload.get("signature") != file_signature(audio_path):
        return []
    return [Word(start=float(s), end=float(e), word=str(t)) for s, e, t in payload.get("words", [])]


def align_block(block: SubtitleBlock, pool: List[Word]) -> Optional[List[Word]]:
    """
    Mốc cho từng chữ của khối, lấy từ pool (giờ cùng hệ với khối). Chữ còn khớp lấy đúng mốc Whisper; chữ thêm/sửa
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
            times[m.b + k] = (src.start, src.end)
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
            times[k] = (left + (k - i) * span, left + (k - i + 1) * span)
        i = j

    return [Word(start=s, end=max(s, e), word=t) for (s, e), t in zip(times, tokens)]


def attach_words(blocks: List[SubtitleBlock], audio_path: str, offset_sec: float = 0.0,
                 speed: float = 1.0) -> List[SubtitleBlock]:
    """
    Gắn mốc từng từ đã lưu vào các khối (giờ của khối = giờ trong audio / speed + offset_sec).
    Khối đã có mốc khớp số chữ thì giữ nguyên; khối không dò khớp được thì để trống như cũ.
    """
    pool = load(audio_path)
    if not pool:
        return blocks
    if offset_sec or speed != 1.0:
        pool = shift_words(pool, offset_sec, speed)
    result = []
    for b in blocks:
        if AcousticAligner.words_matching_tokens(b) is not None:
            result.append(b)
            continue
        words = align_block(b, pool)
        result.append(SubtitleBlock(
            start=b.start, end=b.end, text=b.text, is_metadata=b.is_metadata,
            words=words, source=b.source, locked=b.locked, disabled=b.disabled,
        )
                      if words else b)
    return result
