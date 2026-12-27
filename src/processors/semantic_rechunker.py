# -*- coding: utf-8 -*-
"""
Rechunk theo Ngữ nghĩa không ảo giác (LLM Boundary-Only Chunking):
- Chỉ gửi chuỗi token đã đánh số để LLM trả về các chỉ số bắt đầu khối mới.
- Giữ nguyên 100% chữ gốc và mốc thời gian từng từ (Word Timestamps).
"""
from __future__ import annotations

import json
import os
import re
from typing import List, Optional

from src.core.system_settings import SystemSettingsManager
from src.core.types import SubtitleBlock, TranscriptionSegment, Word
from src.core.utils import AppEnvironment
from src.core.logger import logger
from src.processors.acoustic_aligner import block_tokens
from src.processors.chunk_builder import ChunkBuilder, _looks_like_cjk_text
from src.services import local_llm
from src.services.llm_api_service import (
    API_CONFIG_RELATIVE_PATH,
    BUILTIN_BASE_URL,
    BUILTIN_PROVIDER_ID,
    LLMAPIService,
)

_JSON_ARRAY_RE = re.compile(r"\[[\s\d,]+\]")


def load_llm_api_config(base_dir: Optional[str] = None) -> tuple[str, str, str]:
    """Đọc cấu hình LLM hợp nhất (tôn trọng 'Trên máy này' / provider 'builtin' hoặc file cấu hình AI Chat)."""
    cfg = LLMAPIService.load_llm_config(base_dir)
    settings = SystemSettingsManager().settings
    engine = str(getattr(settings, "translate_engine", "builtin") or "builtin")
    model_id = local_llm.resolve_model_id(getattr(settings, "translate_builtin_model", None))
    explicit_builtin = (
        cfg.get("provider") == BUILTIN_PROVIDER_ID
        or str(cfg.get("base_url") or "").strip().lower().startswith(BUILTIN_BASE_URL)
    )
    use_builtin = explicit_builtin or (engine != "provider" and local_llm.missing_bytes(model_id) == 0)
    if use_builtin and (local_llm.missing_bytes(model_id) == 0 or explicit_builtin):
        real_url, real_key = (
            local_llm.ensure_running()
            if model_id == local_llm.DEFAULT_MODEL_ID
            else local_llm.ensure_running(model_id)
        )
        spec = local_llm.get_model_spec(model_id)
        return real_url, spec["label"], real_key
    return cfg["base_url"], cfg["model_name"], cfg["api_key"]


def _parse_split_indices(raw_text: str, n_words: int) -> List[int]:
    """Trích danh sách chỉ số bắt đầu khối hợp lệ, luôn bắt đầu bằng 0 và tăng dần."""
    if n_words <= 0:
        return []
    m = _JSON_ARRAY_RE.search(raw_text or "")
    parsed: list[int] = []
    if m:
        try:
            arr = json.loads(m.group(0))
            if isinstance(arr, list):
                parsed = [int(x) for x in arr if isinstance(x, (int, float))]
        except Exception:
            parsed = []
    if not parsed:
        parsed = [int(x) for x in re.findall(r"\b\d+\b", raw_text or "")]

    cleaned = sorted({idx for idx in parsed if 0 < idx < n_words})
    return [0] + cleaned


def _blocks_to_words(blocks: List[SubtitleBlock]) -> List[Word]:
    words: List[Word] = []
    for b in blocks:
        tokens, _ = block_tokens(b.text, b.words)
        if not tokens:
            continue
        if b.words and len(b.words) == len(tokens):
            words.extend(
                Word(start=w.start, end=w.end, word=tok, probability=getattr(w, "probability", None))
                for w, tok in zip(b.words, tokens)
            )
        else:
            b_s, b_e = b.start_ms / 1000.0, b.end_ms / 1000.0
            span = max(0.06, (b_e - b_s) / len(tokens))
            words.extend(
                Word(start=b_s + k * span, end=b_s + (k + 1) * span, word=tok)
                for k, tok in enumerate(tokens)
            )
    return words


def _split_batches(words: List[Word], target_batch_size: int = 120) -> List[List[Word]]:
    if len(words) <= target_batch_size:
        return [words] if words else []
    batches: List[List[Word]] = []
    start = 0
    while start < len(words):
        end = min(len(words), start + target_batch_size)
        if end < len(words):
            # Ưu tiên kết thúc batch tại chỗ nghỉ > 0.6s hoặc kết câu gần cuối batch
            best = end
            for k in range(end, max(start + target_batch_size // 2, start + 1), -1):
                gap = words[k].start - words[k - 1].end
                if gap >= 0.6 or words[k - 1].word.rstrip().endswith((".", "?", "!", "…")):
                    best = k
                    break
            end = best
        batches.append(words[start:end])
        start = end
    return batches


def rechunk_by_llm(
    blocks: List[SubtitleBlock],
    max_words: int = 12,
    max_chars_per_line: int = 42,
    max_lines: int = 2,
    base_dir: Optional[str] = None,
) -> List[SubtitleBlock]:
    """
    Gửi các batch từ đã đánh số sang LLM để chọn chỉ số cắt câu trọn nghĩa.
    Khối nào vẫn vượt trần sẽ tự chẻ phụ bằng ChunkBuilder DP.
    """
    all_words = _blocks_to_words(blocks)
    if len(all_words) <= 1:
        return blocks

    base_url, model_name, api_key = load_llm_api_config(base_dir)
    system_prompt = (
        "Bạn là chuyên gia chia phụ đề theo đúng ranh giới mệnh đề và ý nghĩa tự nhiên. "
        "KHÔNG ĐƯỢC viết lại hay sửa chữ. CHỈ trả về đúng một mảng JSON chứa các số nguyên là chỉ số bắt đầu mỗi khối phụ đề mới."
    )

    result_blocks: List[SubtitleBlock] = []
    cb = ChunkBuilder()

    for batch in _split_batches(all_words):
        compact = _looks_like_cjk_text("".join(w.word for w in batch))
        joiner = "" if compact else " "
        numbered = " ".join(f"[{idx}]{w.word.strip()}" for idx, w in enumerate(batch))
        max_total_chars = max(16, int(max_chars_per_line) * max(1, int(max_lines)))
        user_prompt = (
            f"Hãy chia {len(batch)} từ sau thành các khối phụ đề trọn ý, tự nhiên.\n"
            f"- Mỗi khối tối đa khoảng {max_words} từ và không vượt {max_total_chars} ký tự.\n"
            f"- Không tách rời từ ghép, cụm giới từ hoặc cặp chủ-vị ngắn.\n"
            f"- CHỈ trả về mảng JSON các chỉ số bắt đầu (ví dụ: [0, 7, 15]).\n\n"
            f"{numbered}"
        )
        raw_reply = LLMAPIService.fetch_ai_sync(
            base_url=base_url,
            api_key=api_key,
            model_name=model_name,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            temperature=0.1,
            timeout_sec=120.0,
        )
        starts = _parse_split_indices(raw_reply, len(batch))
        ends = starts[1:] + [len(batch)]

        for s_i, e_i in zip(starts, ends):
            chunk_words = batch[s_i:e_i]
            if not chunk_words:
                continue
            raw_text = joiner.join(w.word.strip() for w in chunk_words)
            if len(chunk_words) > max_words + 2 or len(raw_text) > max_total_chars + 10:
                seg = TranscriptionSegment(
                    start=chunk_words[0].start,
                    end=chunk_words[-1].end,
                    text=raw_text,
                    words=chunk_words,
                )
                out_w_src = "mms" if any(getattr(b, "words_source", "") == "mms" for b in blocks) else ""
                for c in cb.build(
                    segments=[seg],
                    max_words=max_words,
                    max_lines=max_lines,
                    language=None,
                    mode="natural",
                    time_offset=0.0,
                    use_punctuation_break=True,
                    max_chars_per_line=max_chars_per_line,
                    is_forced_aligned=(out_w_src == "mms"),
                ):
                    result_blocks.append(
                        SubtitleBlock.from_seconds(
                            c["start"], c["end"], c["text"], words=c.get("words"), words_source=out_w_src
                        )
                    )
            else:
                out_w_src = "mms" if any(getattr(b, "words_source", "") == "mms" for b in blocks) else ""
                formatted = ChunkBuilder._format_chunk_lines(
                    chunk_words=chunk_words,
                    max_lines=max_lines,
                    compact_joining=compact,
                    max_chars_per_line=max_chars_per_line,
                )
                result_blocks.append(
                    SubtitleBlock.from_seconds(
                        chunk_words[0].start,
                        max(chunk_words[0].start + 0.08, chunk_words[-1].end),
                        formatted,
                        words=list(chunk_words),
                        words_source=out_w_src,
                    )
                )

    return result_blocks or blocks
