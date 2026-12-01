# -*- coding: utf-8 -*-
"""
Dùng AI (LLM) đọc comment/ghi chú trên các Marker vùng để sửa từ nghe nhầm, tên riêng,
thuật ngữ hoặc xóa câu ảo giác trong kịch bản phụ đề (giữ nguyên mốc thời gian).
"""
from __future__ import annotations

import json
import re
from typing import List, Optional, Tuple

from src.core.types import SubtitleBlock, Word
from src.processors.acoustic_aligner import block_tokens
from src.processors.semantic_rechunker import load_llm_api_config
from src.services.llm_api_service import LLMAPIService

_JSON_ARRAY_RE = re.compile(r"\[[\s\S]*\]")


def _parse_corrections_json(raw_reply: str) -> dict[int, str]:
    """Trích mảng JSON [{'id': int, 'text': str}, ...] từ phản hồi của LLM."""
    text = (raw_reply or "").strip()
    m = _JSON_ARRAY_RE.search(text)
    if not m:
        return {}
    try:
        arr = json.loads(m.group(0))
    except Exception:
        return {}
    if not isinstance(arr, list):
        return {}
    out: dict[int, str] = {}
    for item in arr:
        if not isinstance(item, dict):
            continue
        if "id" not in item or "text" not in item:
            continue
        try:
            idx = int(item["id"])
        except (TypeError, ValueError):
            continue
        out[idx] = str(item["text"])
    return out


def _sync_words_after_edit(old_words: Optional[List[Word]], new_text: str) -> Optional[List[Word]]:
    if not old_words:
        return None
    tokens, _ = block_tokens(new_text, None)
    if len(tokens) == len(old_words):
        return [Word(start=w.start, end=w.end, word=tok) for w, tok in zip(old_words, tokens)]
    return None


def fix_subtitles_with_marker_comments(
    blocks: List[SubtitleBlock],
    marker_regions: List[dict],
    base_dir: Optional[str] = None,
) -> Tuple[List[SubtitleBlock], dict]:
    """
    Sửa các khối phụ đề nằm trong danh sách marker_regions ([{'start_ms', 'end_ms', 'name', 'note'}])
    dựa theo ghi chú/comment của người dùng. Trả về (updated_blocks, stats).
    """
    work_blocks = list(blocks)
    deleted_indices: set[int] = set()
    modified_indices: set[int] = set()
    regions_processed = 0

    valid_regions = [
        r for r in (marker_regions or [])
        if int(r.get("end_ms", 0)) > int(r.get("start_ms", 0)) and (r.get("note") or "").strip()
    ]
    if not valid_regions or not work_blocks:
        return work_blocks, {"regions_processed": 0, "blocks_modified": 0, "blocks_deleted": 0}

    base_url, model_name, api_key = load_llm_api_config(base_dir)
    sys_prompt = (
        "Bạn là biên tập viên phụ đề chuyên nghiệp. Người dùng đã đánh dấu một vùng trên kịch bản "
        "kèm ghi chú/comment để cung cấp bối cảnh, sửa từ nghe nhầm, tên riêng, thuật ngữ hoặc chỉ ra câu ảo giác.\n"
        "Quy tắc BẮT BUỘC:\n"
        "1. Chỉ sửa các dòng phụ đề trong mục TARGET_BLOCKS theo đúng chỉ dẫn trong COMMENT.\n"
        "2. Giữ nguyên văn phong và các từ đã đúng; không tự ý bịa thêm nội dung ngoài comment.\n"
        "3. Nếu một block là ảo giác hoàn toàn cần xóa theo comment, trả về \"text\": \"\".\n"
        "4. Chỉ trả về duy nhất một mảng JSON hợp lệ có dạng: "
        "[{\"id\": <số nguyên>, \"text\": \"<nội dung đã sửa>\"}]."
    )

    for reg in valid_regions:
        r_start = int(reg["start_ms"])
        r_end = int(reg["end_ms"])
        r_name = (reg.get("name") or "Marker").strip()
        r_note = (reg.get("note") or "").strip()

        target_indices: List[int] = []
        for idx, b in enumerate(work_blocks):
            if idx in deleted_indices:
                continue
            if (
                b.is_metadata
                or getattr(b, "is_header_metadata", False)
                or getattr(b, "locked", False)
                or getattr(b, "disabled", False)
            ):
                continue
            mid = (b.start_ms + b.end_ms) / 2.0
            overlap = min(b.end_ms, r_end) - max(b.start_ms, r_start)
            if (r_start <= mid <= r_end) or overlap >= 100:
                target_indices.append(idx)

        if not target_indices:
            continue

        ctx_before = [
            f"[{i}] {work_blocks[i].text}"
            for i in range(max(0, target_indices[0] - 2), target_indices[0])
            if i not in deleted_indices and not work_blocks[i].is_metadata
        ]
        ctx_after = [
            f"[{i}] {work_blocks[i].text}"
            for i in range(target_indices[-1] + 1, min(len(work_blocks), target_indices[-1] + 3))
            if i not in deleted_indices and not work_blocks[i].is_metadata
        ]
        target_payload = [{"id": idx, "text": work_blocks[idx].text} for idx in target_indices]

        user_prompt = (
            f"MARKER: {r_name} ({r_start / 1000.0:.2f}s - {r_end / 1000.0:.2f}s)\n"
            f"COMMENT / CHỈ DẪN SỬA:\n{r_note}\n\n"
            f"CONTEXT_BEFORE (chỉ đọc):\n" + ("\n".join(ctx_before) if ctx_before else "(không có)") + "\n\n"
            f"TARGET_BLOCKS (JSON cần sửa):\n{json.dumps(target_payload, ensure_ascii=False)}\n\n"
            f"CONTEXT_AFTER (chỉ đọc):\n" + ("\n".join(ctx_after) if ctx_after else "(không có)")
        )

        raw_reply = LLMAPIService.fetch_ai_sync(
            base_url=base_url,
            model_name=model_name,
            api_key=api_key,
            messages=[
                {"role": "system", "content": sys_prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.1,
            timeout=60,
        )
        corrections = _parse_corrections_json(raw_reply)
        regions_processed += 1

        target_set = set(target_indices)
        for idx, new_txt in corrections.items():
            if idx not in target_set:
                continue
            cleaned = new_txt.strip()
            old_b = work_blocks[idx]
            if cleaned == "":
                deleted_indices.add(idx)
                modified_indices.discard(idx)
            elif cleaned != old_b.text.strip():
                nb = SubtitleBlock.from_seconds(
                    old_b.start_ms / 1000.0,
                    old_b.end_ms / 1000.0,
                    cleaned,
                    words=_sync_words_after_edit(old_b.words, cleaned),
                    source=old_b.source,
                )
                nb.disabled = old_b.disabled
                nb.locked = old_b.locked
                work_blocks[idx] = nb
                modified_indices.add(idx)

    final_blocks = [b for idx, b in enumerate(work_blocks) if idx not in deleted_indices]
    return final_blocks, {
        "regions_processed": regions_processed,
        "blocks_modified": len(modified_indices),
        "blocks_deleted": len(deleted_indices),
    }
