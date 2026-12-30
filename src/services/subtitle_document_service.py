# -*- coding: utf-8 -*-
import os
import re
import time
from typing import Any, Tuple, List, Set, Optional
from src.core.logger import logger
from src.core.types import SubtitleBlock, TranscriptionSegment, Word, shift_words
from src.processors.chunk_builder import _looks_like_cjk_text, ChunkBuilder
from src.processors.acoustic_aligner import AcousticAligner, block_tokens, _is_metadata_block as _is_meta
from src.services.asset_service import AssetService
from src.services import word_timing_store


class RechunkAudioError(Exception):
    """Chế độ nhịp thở cần sóng âm nhưng không đọc được audio nào: dừng hẳn thay vì lặng lẽ đổi sang chế độ khác."""


def _same_blocks(a: List[SubtitleBlock], b: List[SubtitleBlock]) -> bool:
    # Dung sai 2ms: đường đa clip quy đổi giờ cục bộ <-> giờ chung qua float nên mốc có thể lệch 1ms dù không tách gì
    return len(a) == len(b) and all(
        x.text == y.text
        and abs(x.start_ms - y.start_ms) <= 2
        and abs(x.end_ms - y.end_ms) <= 2
        and getattr(x, "words_source", "") == getattr(y, "words_source", "")
        for x, y in zip(a, b))


class SubtitleDocumentService:
    """
    Domain Service chuyên biệt xử lý mọi logic nghiệp vụ của văn bản phụ đề.
    Đảm bảo an toàn tuyệt đối chống ReDoS, bảo toàn mốc thời gian không chồng chéo (Non-overlapping).
    """

    @staticmethod
    def _compute_split_edges(
        start_ms: int,
        end_ms: int,
        w1: Optional[List[Word]],
        w2: Optional[List[Word]],
        ref_cut_ms: int,
        edit_config: Optional[dict] = None,
    ) -> Tuple[int, int]:
        """Tính cặp (end1_ms, start2_ms) khi tách khối theo cấu hình Cắt & Gộp (bảo đảm không chồng lấn & tối thiểu 50ms)."""
        lo = start_ms + 50
        hi = max(lo, end_ms - 50)
        cfg = edit_config or {}
        target_mode = str(cfg.get("split_align_target", "both") or "both")
        off_start = int(cfg.get("split_offset_start_ms", 0) or 0)
        off_end = int(cfg.get("split_offset_end_ms", 0) or 0)
        keep_gap_snap = bool(cfg.get("split_keep_gap_snap", False))
        snap_mode = str(cfg.get("snap_mode", "out") or "out")
        ref = max(lo, min(hi, int(ref_cut_ms)))

        if w1 and w2:
            w1_end = max(lo, min(hi, int(round(w1[-1].end * 1000))))
            w2_start = max(lo, min(hi, int(round(w2[0].start * 1000))))
            if w2_start < w1_end:
                mid = max(lo, min(hi, (w1_end + w2_start) // 2))
                w1_end, w2_start = mid, mid

            if target_mode == "none":
                base_end1, base_start2 = ref, ref
            elif target_mode == "right":
                base_start2 = w2_start
                base_end1 = min(ref, base_start2)
            elif target_mode == "left":
                base_end1 = w1_end
                base_start2 = max(ref, base_end1)
            else:  # "both"
                base_end1, base_start2 = w1_end, w2_start
        else:
            base_end1, base_start2 = ref, ref

        end1 = max(lo, min(hi, base_end1 + off_end))
        start2 = max(lo, min(hi, base_start2 + off_start))
        if end1 > start2:
            if target_mode == "left":
                start2 = min(hi, end1)
                end1 = min(end1, start2)
            else:
                end1 = max(lo, start2)
                start2 = max(start2, end1)

        if keep_gap_snap and end1 < start2:
            if snap_mode == "in":
                start2 = end1
            elif snap_mode == "center":
                m = (end1 + start2) // 2
                end1, start2 = m, m
            else:  # "out"
                end1 = start2
        return end1, start2

    @staticmethod
    def split_block(
        blocks: List[SubtitleBlock],
        target_index: int,
        cursor_position: int = -1,
        edit_config: Optional[dict] = None,
    ) -> List[SubtitleBlock]:
        """Tách một khối phụ đề làm hai tại vị trí con trỏ và bảo vệ mốc thời gian không bị âm."""
        if not (0 <= target_index < len(blocks)):
            return blocks

        target = blocks[target_index]
        if getattr(target, "locked", False) or getattr(target, "disabled", False):
            return blocks
        text = target.text.strip()
        if not text:
            return blocks

        if 0 < cursor_position < len(text):
            split_idx = cursor_position
        else:
            mid = len(text) // 2
            space_idx = text.find(" ", mid)
            split_idx = space_idx if space_idx != -1 else mid

        part1 = text[:split_idx].strip()
        part2 = text[split_idx:].strip()
        if not part1 or not part2:
            return blocks

        cfg = edit_config or {}
        if bool(cfg.get("split_capitalize_second", True)):
            for i, c in enumerate(part2):
                if c.isalpha():
                    part2 = part2[:i] + c.upper() + part2[i + 1:]
                    break

        start_ms = target.start_ms
        end_ms = target.end_ms
        total_dur = max(0, end_ms - start_ms)

        words = AcousticAligner.words_matching_tokens(target)
        t1 = block_tokens(part1)[0]
        t2 = block_tokens(part2)[0]
        w1: Optional[List[Word]] = None
        w2: Optional[List[Word]] = None
        w_src = getattr(target, "words_source", "")

        if words is not None and t1 and t2 and (len(t1) + len(t2) == len(words)):
            n1 = len(t1)
            w1 = [Word(start=w.start, end=w.end, word=tok) for w, tok in zip(words[:n1], t1)]
            w2 = [Word(start=w.start, end=w.end, word=tok) for w, tok in zip(words[n1:], t2)]
            ref_mid = int(round((w1[-1].end + w2[0].start) * 500))
            end1_ms, start2_ms = SubtitleDocumentService._compute_split_edges(
                start_ms, end_ms, w1, w2, ref_mid, edit_config=cfg
            )
            final_end_ms = max(end_ms, start2_ms + 50)
        else:
            min_dur = 100
            if total_dur < (2 * min_dur):
                end1_ms = start_ms + min_dur
                start2_ms = end1_ms
                final_end_ms = max(end_ms, start2_ms + min_dur)
            else:
                total_len = len(part1) + len(part2)
                ratio = len(part1) / total_len if total_len > 0 else 0.5
                calc_mid = start_ms + int(total_dur * ratio)
                ref_mid = max(start_ms + min_dur, min(end_ms - min_dur, calc_mid))
                end1_ms, start2_ms = SubtitleDocumentService._compute_split_edges(
                    start_ms, end_ms, None, None, ref_mid, edit_config=cfg
                )
                final_end_ms = max(end_ms, start2_ms + 50)
            w_src = ""

        block1 = SubtitleBlock(
            start=target.start,
            end=SubtitleBlock.ms_to_srt_time(end1_ms),
            text=part1,
            is_metadata=target.is_metadata,
            words=w1,
            words_source=w_src if w1 else "",
            source=target.source,
            locked=target.locked,
            disabled=target.disabled,
        )
        block2 = SubtitleBlock(
            start=SubtitleBlock.ms_to_srt_time(start2_ms),
            end=SubtitleBlock.ms_to_srt_time(final_end_ms),
            text=part2,
            is_metadata=target.is_metadata,
            words=w2,
            words_source=w_src if w2 else "",
            source=target.source,
            locked=target.locked,
            disabled=target.disabled,
        )

        new_blocks = list(blocks)
        new_blocks[target_index] = block1
        new_blocks.insert(target_index + 1, block2)
        return new_blocks

    @staticmethod
    def _resolve_split_at_time(
        blocks: List[SubtitleBlock],
        cut_time_ms: int,
        min_slice_ms: int = 80,
        capitalize_second: bool = True,
    ) -> Optional[Tuple[int, int, str, str, Optional[List[Word]], Optional[List[Word]]]]:
        """
        Tính toán trước (và dùng chung cho cắt thật) vị trí chia đôi khối tại mốc `cut_time_ms`.
        Trả về `(target_idx, split_char_pos, part1, part2, w1, w2)` hoặc None nếu không hợp lệ.
        """
        if not blocks:
            return None

        target_idx = -1
        for idx, b in enumerate(blocks):
            if b.is_metadata or getattr(b, "is_header_metadata", False) or getattr(b, "locked", False) or getattr(b, "disabled", False):
                continue
            if (b.start_ms + min_slice_ms) <= cut_time_ms <= (b.end_ms - min_slice_ms):
                target_idx = idx
                break

        if target_idx == -1:
            return None

        target = blocks[target_idx]
        text = (target.text or "").strip()
        if not text:
            return None

        start_ms = target.start_ms
        end_ms = target.end_ms
        cut_sec = cut_time_ms / 1000.0

        # Chỉ dùng mốc từ khi khớp 1-1 với token văn bản hiện tại (tránh lấy chữ cũ/lặp từ trong target.words)
        valid_words = AcousticAligner.words_matching_tokens(target)
        tokens, sep = block_tokens(text, valid_words)
        is_cjk = (sep == "")
        if len(tokens) < 2:
            # Khối chỉ có 1 từ / 1 đơn vị không thể chia đôi: tuyệt đối không nhân đôi lặp chữ
            return None

        if valid_words and len(valid_words) == len(tokens):
            if valid_words[0].start < start_ms / 1000.0 - 1.0 or valid_words[-1].end > end_ms / 1000.0 + 1.0:
                # Khối của phiên cũ mang mốc từ theo giờ trong clip -> kéo về đầu khối
                valid_words = shift_words(valid_words, start_ms / 1000.0 - valid_words[0].start)
            count_before = sum(1 for w in valid_words if ((w.start + w.end) / 2.0) <= cut_sec)
            split_tok_count = max(1, min(len(tokens) - 1, count_before))
            w1_raw: Optional[List[Word]] = valid_words[:split_tok_count]
            w2_raw: Optional[List[Word]] = valid_words[split_tok_count:]
        else:
            total_dur = max(1, end_ms - start_ms)
            ratio = max(0.0, min(1.0, (cut_time_ms - start_ms) / float(total_dur)))
            split_tok_count = max(1, min(len(tokens) - 1, int(round(len(tokens) * ratio))))
            w1_raw = None
            w2_raw = None

        # Luôn cắt chữ trực tiếp từ target.text / tokens hiện tại (không bao giờ chép lại w.word bị stale)
        matches = list(re.finditer(r"\S+", target.text))
        if not is_cjk and len(matches) == len(tokens):
            split_char_pos = matches[split_tok_count - 1].end()
            part1 = target.text[:split_char_pos].strip()
            part2 = target.text[split_char_pos:].strip()
        else:
            part1 = sep.join(tokens[:split_tok_count]).strip()
            part2 = sep.join(tokens[split_tok_count:]).strip()
            split_char_pos = max(1, min(len(target.text) - 1, len(part1))) if len(target.text) >= 2 else -1

        if not part1 or not part2:
            return None

        if capitalize_second and not is_cjk:
            for i, c in enumerate(part2):
                if c.isalpha():
                    part2 = part2[:i] + c.upper() + part2[i + 1:]
                    break

        w1: Optional[List[Word]] = None
        w2: Optional[List[Word]] = None
        if w1_raw and w2_raw:
            t1 = block_tokens(part1)[0]
            t2 = block_tokens(part2)[0]
            if len(t1) == len(w1_raw) and len(t2) == len(w2_raw):
                w1 = [Word(start=w.start, end=w.end, word=tok) for w, tok in zip(w1_raw, t1)]
                w2 = [Word(start=w.start, end=w.end, word=tok) for w, tok in zip(w2_raw, t2)]

        return target_idx, split_char_pos, part1, part2, w1, w2

    @staticmethod
    def preview_split_at_time(
        blocks: List[SubtitleBlock],
        cut_time_ms: int,
        min_slice_ms: int = 80
    ) -> Optional[Tuple[int, int, str, str]]:
        """Xem trước điểm chia từ (target_idx, char_pos, part1, part2) nếu cắt tại playhead."""
        resolved = SubtitleDocumentService._resolve_split_at_time(blocks, cut_time_ms, min_slice_ms)
        if not resolved:
            return None
        target_idx, char_pos, part1, part2, _w1, _w2 = resolved
        if char_pos < 0:
            return None
        return target_idx, char_pos, part1, part2

    @staticmethod
    def split_block_at_time(
        blocks: List[SubtitleBlock],
        cut_time_ms: int,
        min_slice_ms: int = 80,
        edit_config: Optional[dict] = None,
    ) -> Tuple[List[SubtitleBlock], int]:
        """
        Tách đôi khối phụ đề tại mốc thời gian Playhead cut_time_ms (Chuẩn Razor Tool Premiere Pro).
        Tôn trọng quy tắc trong Cài đặt -> Cắt & Gộp (căn nửa trái/phải/cả hai/playhead, offset đầu/đuôi, khít mép).
        """
        cfg = edit_config or {}
        cap_second = bool(cfg.get("split_capitalize_second", True))
        resolved = SubtitleDocumentService._resolve_split_at_time(
            blocks, cut_time_ms, min_slice_ms, capitalize_second=cap_second
        )
        if not resolved:
            return blocks, -1

        target_idx, _char_pos, part1, part2, w1, w2 = resolved
        target = blocks[target_idx]
        start_ms = target.start_ms
        end_ms = target.end_ms

        w_src = getattr(target, "words_source", "")
        end1_ms, start2_ms = SubtitleDocumentService._compute_split_edges(
            start_ms, end_ms, w1, w2, cut_time_ms, edit_config=cfg
        )

        block1 = SubtitleBlock(
            start=target.start,
            end=SubtitleBlock.ms_to_srt_time(end1_ms),
            text=part1,
            is_metadata=target.is_metadata,
            words=w1,
            words_source=w_src if w1 else "",
            source=target.source,
            locked=target.locked,
            disabled=target.disabled,
        )
        block2 = SubtitleBlock(
            start=SubtitleBlock.ms_to_srt_time(start2_ms),
            end=target.end,
            text=part2,
            is_metadata=target.is_metadata,
            words=w2,
            words_source=w_src if w2 else "",
            source=target.source,
            locked=target.locked,
            disabled=target.disabled,
        )

        new_blocks = list(blocks)
        new_blocks[target_idx] = block1
        new_blocks.insert(target_idx + 1, block2)
        return new_blocks, target_idx + 1

    @staticmethod
    def merge_blocks(
        blocks: List[SubtitleBlock],
        selected_indices: Set[int],
        edit_config: Optional[dict] = None,
    ) -> Tuple[List[SubtitleBlock], int]:
        """
        Gộp các khối đang chọn thành một khối duy nhất.
        Tự động khử bỏ các khối nằm xen giữa dải chọn để triệt tiêu hoàn toàn lỗi chồng chéo timecode.
        """
        if len(selected_indices) < 2:
            return blocks, -1

        sorted_indices = [
            i for i in sorted(list(selected_indices))
            if 0 <= i < len(blocks) and not getattr(blocks[i], "locked", False) and not getattr(blocks[i], "disabled", False)
        ]
        if len(sorted_indices) < 2:
            return blocks, -1
        first_idx = sorted_indices[0]
        last_idx = sorted_indices[-1]
        if any(getattr(blocks[i], "locked", False) or getattr(blocks[i], "disabled", False) for i in range(first_idx, last_idx + 1)):
            return blocks, -1

        cfg = edit_config or {}
        lowercase_joined = bool(cfg.get("merge_lowercase_joined", True))
        timing_mode = str(cfg.get("merge_timing_mode", "keep_outer") or "keep_outer")
        off_start = int(cfg.get("merge_offset_start_ms", 0) or 0)
        off_end = int(cfg.get("merge_offset_end_ms", 0) or 0)

        texts_to_merge = [blocks[i].text.strip() for i in range(first_idx, last_idx + 1) if blocks[i].text.strip()]
        if not texts_to_merge:
            return blocks, -1

        is_cjk = _looks_like_cjk_text(texts_to_merge[0])
        processed_parts = [texts_to_merge[0]]
        for txt in texts_to_merge[1:]:
            if not is_cjk and lowercase_joined:
                for i, c in enumerate(txt):
                    if c.isalpha():
                        txt = txt[:i] + c.lower() + txt[i + 1:]
                        break
            processed_parts.append(txt)

        joiner = "" if is_cjk else " "
        merged_text = joiner.join(processed_parts)

        # Bảo toàn mốc từng từ khi gộp khối để các bước tách / sửa / rechunk về sau vẫn chính xác tới từng từ
        merged_words: Optional[List[Word]] = None
        merged_w_src = ""
        non_empty_blocks = [blocks[i] for i in range(first_idx, last_idx + 1) if blocks[i].text.strip()]
        per_block_words = [AcousticAligner.words_matching_tokens(b) for b in non_empty_blocks]
        if non_empty_blocks and all(w is not None for w in per_block_words):
            flat_words = [w for wl in per_block_words for w in wl]
            merged_tokens = block_tokens(merged_text)[0]
            if len(flat_words) == len(merged_tokens):
                merged_words = [Word(start=w.start, end=w.end, word=tok) for w, tok in zip(flat_words, merged_tokens)]
                srcs = {getattr(b, "words_source", "") for b in non_empty_blocks}
                merged_w_src = srcs.pop() if len(srcs) == 1 else ""

        if timing_mode == "tight_mms" and merged_words:
            base_s_ms = int(round(merged_words[0].start * 1000))
            base_e_ms = int(round(merged_words[-1].end * 1000))
        else:
            base_s_ms = blocks[first_idx].start_ms
            base_e_ms = blocks[last_idx].end_ms

        final_s_ms = max(0, base_s_ms + off_start)
        final_e_ms = max(final_s_ms + 50, base_e_ms + off_end)

        # Kẹp chống chồng lấn với khối kề trước/sau khi có offset
        for p_idx in range(first_idx - 1, -1, -1):
            pb = blocks[p_idx]
            if not _is_meta(pb) and not getattr(pb, "disabled", False):
                final_s_ms = max(final_s_ms, pb.end_ms)
                break
        for n_idx in range(last_idx + 1, len(blocks)):
            nb = blocks[n_idx]
            if not _is_meta(nb) and not getattr(nb, "disabled", False):
                if nb.start_ms >= final_s_ms + 50:
                    final_e_ms = min(final_e_ms, nb.start_ms)
                break
        final_e_ms = max(final_s_ms + 50, final_e_ms)

        merged_start = SubtitleBlock.ms_to_srt_time(final_s_ms)
        merged_end = SubtitleBlock.ms_to_srt_time(final_e_ms)

        # Gộp câu của hai clip khác nhau thì không còn một nguồn rõ ràng: để trống, lúc lưu suy theo vị trí
        sources = {blocks[i].source for i in range(first_idx, last_idx + 1)}
        merged_block = SubtitleBlock(
            start=merged_start,
            end=merged_end,
            text=merged_text,
            is_metadata=blocks[first_idx].is_metadata,
            words=merged_words,
            words_source=merged_w_src,
            source=sources.pop() if len(sources) == 1 else "",
            locked=all(blocks[i].locked for i in range(first_idx, last_idx + 1)),
            disabled=all(blocks[i].disabled for i in range(first_idx, last_idx + 1)),
        )

        new_blocks = blocks[:first_idx] + [merged_block] + blocks[last_idx + 1:]
        return new_blocks, first_idx

    @staticmethod
    def reconcile_block_text_edit(
        block: SubtitleBlock,
        new_text: str,
        *,
        allow_edge_trim: bool = True,
        anchor: Optional[SubtitleBlock] = None,
    ) -> Tuple[bool, bool]:
        """
        Đồng bộ `block.words` theo văn bản người dùng vừa sửa tay (non-destructive khi truyền `anchor` gốc của phiên sửa):
        - Nếu sửa chính tả 1–1 (hoặc xóa trắng rồi gõ lại nhờ `anchor`) -> giữ nguyên mốc MMS gốc và `words_source`.
        - Nếu cắt/xoá từ ở ĐẦU / CUỐI khối -> tự động dời `block.start` / `block.end` về đúng mốc từ còn lại
          (và tự hồi về mốc gốc nếu người dùng gõ lại trong cùng phiên sửa).
        - Nếu chèn thêm từ mới hoặc tách 1 từ thành nhiều từ -> nội suy mượt tức thì nhưng hạ `words_source = ""`
          để báo hiệu khối có từ mới chưa qua MMS.
        Trả về `(words_updated, timing_updated)`.
        """
        import difflib

        if getattr(block, "locked", False) or getattr(block, "disabled", False):
            return False, False
        ref = anchor if anchor is not None else block
        old_words = AcousticAligner.words_matching_tokens(ref)
        if not old_words:
            return False, False
        prev_s_ms = block.start_ms
        prev_e_ms = block.end_ms
        new_tokens = block_tokens(new_text)[0]
        if not new_tokens:
            block.words = None
            block.words_source = ""
            return True, False

        def _norm_tok(t: str) -> str:
            return "".join(ch for ch in t if ch.isalnum()).lower()

        old_norm = [_norm_tok(w.word) for w in old_words]
        new_norm = [_norm_tok(t) for t in new_tokens]
        matcher = difflib.SequenceMatcher(a=old_norm, b=new_norm, autojunk=False)
        opcodes = matcher.get_opcodes()
        ref_src = getattr(ref, "words_source", "")
        if not any(tag == "equal" for tag, *_ in opcodes):
            # Nếu vẫn giữ nguyên số từ (vd thay 1 từ "again" -> "once"), ánh xạ 1-1 giữ nguyên mốc từ & hồi mốc gốc
            if len(new_tokens) == len(old_words):
                block.words = [Word(start=w.start, end=w.end, word=t) for w, t in zip(old_words, new_tokens)]
                block.words_source = ref_src
                if allow_edge_trim and (ref.start_ms != prev_s_ms or ref.end_ms != prev_e_ms):
                    block.start = ref.start
                    block.end = ref.end
                    return True, True
                return True, False
            # Văn bản bị viết lại hoàn toàn khác độ dài -> giữ mốc gốc, bỏ mốc từ cũ không còn khớp
            block.words = None
            block.words_source = ""
            if allow_edge_trim and (ref.start_ms != prev_s_ms or ref.end_ms != prev_e_ms):
                block.start = ref.start
                block.end = ref.end
                return True, True
            return True, False

        b_start_s = ref.start_ms / 1000.0
        b_end_s = ref.end_ms / 1000.0
        rebuilt: List[Word] = []
        has_interpolated = False
        for tag, i1, i2, j1, j2 in opcodes:
            if tag == "equal":
                for k in range(i2 - i1):
                    src = old_words[i1 + k]
                    rebuilt.append(Word(start=src.start, end=src.end, word=new_tokens[j1 + k]))
            elif tag == "replace":
                if (i2 - i1) != (j2 - j1):
                    has_interpolated = True
                span_s = old_words[i1].start
                span_e = old_words[i2 - 1].end
                cnt = max(1, j2 - j1)
                step = max(0.0, span_e - span_s) / cnt
                for k in range(cnt):
                    ws = span_s + k * step
                    rebuilt.append(Word(start=ws, end=max(ws, ws + step), word=new_tokens[j1 + k]))
            elif tag == "insert":
                has_interpolated = True
                left = old_words[i1 - 1].end if i1 > 0 else b_start_s
                right = old_words[i1].start if i1 < len(old_words) else b_end_s
                cnt = max(1, j2 - j1)
                step = max(0.0, right - left) / cnt
                for k in range(cnt):
                    ws = left + k * step
                    rebuilt.append(Word(start=ws, end=max(ws, ws + step), word=new_tokens[j1 + k]))

        if len(rebuilt) != len(new_tokens):
            block.words = None
            block.words_source = ""
            return True, False

        cur_s_ms = ref.start_ms if allow_edge_trim else prev_s_ms
        cur_e_ms = ref.end_ms if allow_edge_trim else prev_e_ms

        # Bảo vệ khi người dùng đang xoá chữ để gõ thay thế (còn khoảng trắng dư ở đầu/cuối): không co mốc quá sớm
        old_raw = ref.text or ""
        new_raw = new_text or ""
        pending_leading_type = (new_raw != new_raw.lstrip()) and (old_raw == old_raw.lstrip())
        pending_trailing_type = (new_raw != new_raw.rstrip()) and (old_raw == old_raw.rstrip())

        # Xoá thuần ở đầu khối -> dời start tới đúng start của từ đầu tiên còn lại
        first_op = opcodes[0]
        if (
            allow_edge_trim
            and not pending_leading_type
            and first_op[0] == "delete"
            and first_op[1] == 0
            and first_op[3] == 0
            and first_op[2] < len(old_words)
        ):
            cand_s = max(0, int(round(rebuilt[0].start * 1000)))
            if cand_s <= cur_e_ms - 50:
                cur_s_ms = cand_s

        # Xoá thuần ở cuối khối -> co end về đúng end của từ cuối cùng còn lại
        last_op = opcodes[-1]
        if (
            allow_edge_trim
            and not pending_trailing_type
            and last_op[0] == "delete"
            and last_op[2] == len(old_words)
            and last_op[4] == len(new_tokens)
            and last_op[1] > 0
        ):
            cand_e = max(cur_s_ms + 50, int(round(rebuilt[-1].end * 1000)))
            cur_e_ms = cand_e

        timing_updated = allow_edge_trim and (cur_s_ms != prev_s_ms or cur_e_ms != prev_e_ms)
        block.words = rebuilt
        block.words_source = "interpolated" if has_interpolated else ref_src
        if timing_updated:
            block.start = SubtitleBlock.ms_to_srt_time(cur_s_ms)
            block.end = SubtitleBlock.ms_to_srt_time(cur_e_ms)
        return True, timing_updated

    @staticmethod
    def delete_blocks(
        blocks: List[SubtitleBlock],
        selected_indices: Set[int]
    ) -> List[SubtitleBlock]:
        """Xóa các khối được chọn (bảo vệ khối đang bị khoá hoặc bị tắt)."""
        return [
            block for i, block in enumerate(blocks)
            if i not in selected_indices or getattr(block, "locked", False) or getattr(block, "disabled", False)
        ]

    @staticmethod
    def find_next(
        blocks: List[SubtitleBlock],
        find_str: str,
        start_index: int,
        match_case: bool,
        is_regex: bool
    ) -> int:
        """Tìm vị trí khối tiếp theo khớp với chuỗi tìm kiếm an toàn."""
        if not blocks or not find_str:
            return -1

        flags = 0 if match_case else re.IGNORECASE
        pattern = find_str if is_regex else re.escape(find_str)
        try:
            rx = re.compile(pattern, flags)
        except re.error:
            return -1

        total = len(blocks)
        for i in range(total):
            idx = (start_index + i) % total
            try:
                if rx.search(blocks[idx].text):
                    return idx
            except Exception as err:
                logger.warning(f"[Find] Lỗi khi so khớp khối {idx}: {err}")
                return -1
        return -1

    @staticmethod
    def replace_all(
        blocks: List[SubtitleBlock],
        find_str: str,
        replace_str: str,
        match_case: bool,
        is_regex: bool
    ) -> Tuple[List[SubtitleBlock], int, List[int]]:
        """Thay thế văn bản có bẫy lỗi escape character và zero-allocation an toàn."""
        if not blocks or not find_str:
            return blocks, 0, []

        flags = 0 if match_case else re.IGNORECASE
        pattern = find_str if is_regex else re.escape(find_str)
        try:
            rx = re.compile(pattern, flags)
        except re.error:
            return blocks, 0, []

        new_blocks = []
        total_replacements = 0
        modified_indices = []

        for idx, block in enumerate(blocks):
            if getattr(block, "locked", False) or getattr(block, "disabled", False):
                new_blocks.append(block)
                continue
            try:
                new_text, count = rx.subn(replace_str, block.text)
            except re.error:
                try:
                    safe_repl = replace_str.replace('\\', r'\\\\')
                    new_text, count = rx.subn(safe_repl, block.text)
                except Exception:
                    new_text, count = block.text, 0
            except Exception:
                new_text, count = block.text, 0

            if count > 0:
                nb = SubtitleBlock(
                    start=block.start,
                    end=block.end,
                    text=block.text,
                    is_metadata=block.is_metadata,
                    words=list(block.words) if block.words else None,
                    words_source=getattr(block, "words_source", ""),
                    source=block.source,
                    locked=block.locked,
                    disabled=block.disabled,
                )
                SubtitleDocumentService.reconcile_block_text_edit(nb, new_text)
                nb.text = new_text
                new_blocks.append(nb)
                total_replacements += count
                modified_indices.append(idx)
            else:
                new_blocks.append(block)

        if total_replacements == 0:
            return blocks, 0, []

        return new_blocks, total_replacements, modified_indices

    @staticmethod
    def snap_adjacent_blocks(
        blocks: List[SubtitleBlock],
        max_gap_ms: int = 800,
        mode: str = "out",
        target_indices: Optional[Set[int]] = None
    ) -> Tuple[List[SubtitleBlock], int]:
        """
        Nối hai khối liền nhau khi khoảng hở nằm trong (0, max_gap_ms]:
          - mode="out"    : kéo dài đuôi khối trước chạm đầu khối sau (mặc định cũ)
          - mode="in"     : kéo đầu khối sau lùi về đuôi khối trước (giữ nguyên khối trước)
          - mode="center" : chia đôi khoảng hở, hai mép gặp nhau ở giữa (lệch nửa mỗi bên)
        Khoảng hở lớn hơn ngưỡng được giữ nguyên (khoảng lặng tự nhiên).
        Khi có target_indices, chỉ snap các cặp liền kề cùng nằm trong phạm vi.
        """
        if not blocks or len(blocks) < 2:
            return blocks, 0

        new_blocks = list(blocks)
        snapped_count = 0
        min_len_ms = 40  # không để khối sau ngắn hơn mức này sau khi kéo

        for i in range(len(new_blocks) - 1):
            if target_indices is not None and (i not in target_indices or (i + 1) not in target_indices):
                continue
            curr_b = new_blocks[i]
            next_b = new_blocks[i + 1]

            if getattr(curr_b, "is_header_metadata", False) or getattr(next_b, "is_header_metadata", False):
                continue
            if curr_b.is_metadata or next_b.is_metadata:
                continue
            if (
                getattr(curr_b, "locked", False)
                or getattr(curr_b, "disabled", False)
                or getattr(next_b, "locked", False)
                or getattr(next_b, "disabled", False)
            ):
                continue

            curr_end = curr_b.end_ms
            next_start = next_b.start_ms
            gap = next_start - curr_end
            if not (0 < gap <= max_gap_ms):
                continue

            if mode == "in":
                if next_b.end_ms - curr_end < min_len_ms:
                    continue
                new_blocks[i + 1] = SubtitleDocumentService._with_edges(next_b, start_ms=curr_end)
            elif mode == "center":
                split = gap // 2
                new_curr_end = curr_end + split
                new_next_start = new_curr_end
                if next_b.end_ms - new_next_start < min_len_ms:
                    # Khối sau quá ngắn để nhận nửa khoảng hở: dồn hết về phía khối trước
                    new_curr_end = curr_end
                    new_next_start = curr_end
                new_blocks[i] = SubtitleDocumentService._with_edges(curr_b, end_ms=new_curr_end)
                new_blocks[i + 1] = SubtitleDocumentService._with_edges(next_b, start_ms=new_next_start)
            else:  # "out"
                new_blocks[i] = SubtitleDocumentService._with_edges(curr_b, end_ms=next_start)

            snapped_count += 1

        return new_blocks, snapped_count

    @staticmethod
    def _with_edges(block: SubtitleBlock, start_ms: Optional[int] = None, end_ms: Optional[int] = None) -> SubtitleBlock:
        """Bản sao của block với mép start/end thay đổi (giữ nguyên chữ, words, words_source, cờ khoá/tắt/nguồn)."""
        return SubtitleBlock(
            start=block.start if start_ms is None else SubtitleBlock.ms_to_srt_time(start_ms),
            end=block.end if end_ms is None else SubtitleBlock.ms_to_srt_time(end_ms),
            text=block.text,
            is_metadata=block.is_metadata,
            words=block.words,
            words_source=getattr(block, "words_source", "") if block.words else "",
            source=block.source,
            locked=block.locked,
            disabled=block.disabled,
        )

    @staticmethod
    def sync_words_to_text(block: SubtitleBlock) -> None:
        """Giữ mốc từng từ khớp với text sau khi sửa tay (sửa chữ / thay thế / kiểu chữ / xoá từ đệm).

        Rechunk/aligner chỉ dùng `words` khi số từ khớp số token của text (AcousticAligner.words_matching_tokens).
        Cùng số từ: giữ mốc, thay chữ theo text mới. Khác số từ: bỏ words để engine tự nội suy thay vì khớp nhầm.
        """
        if not block.words:
            block.words_source = ""
            return
        tokens, _ = block_tokens(block.text)
        if len(tokens) == len(block.words):
            block.words = [Word(start=w.start, end=w.end, word=t) for w, t in zip(block.words, tokens)]
        else:
            block.words = None
            block.words_source = ""

    @staticmethod
    def remove_fillers(blocks: List[SubtitleBlock], target_indices: Optional[Set[int]] = None
                       ) -> Tuple[List[SubtitleBlock], int, List[int]]:
        """Xoá từ đệm (text_sanitizer.FILLER_RE). Trả về (khối mới, số từ đệm đã xoá, chỉ số khối bị bỏ vì chỉ còn từ đệm).

        Khối khoá/tắt/metadata và khối ngoài target_indices giữ nguyên. Dọn luôn dấu câu mồ côi ("Um, okay" -> "okay"),
        giữ nguyên mốc MMS cho các từ còn lại và tự co đầu/cuối khối khi xoá từ đệm ở biên; an toàn cho Undo.
        """
        from src.processors.text_sanitizer import FILLER_RE
        out: List[SubtitleBlock] = []
        removed, dropped = 0, []
        for idx, b in enumerate(blocks):
            if (_is_meta(b) or getattr(b, "locked", False) or getattr(b, "disabled", False)
                    or (target_indices is not None and idx not in target_indices)):
                out.append(b)
                continue
            new_text, n = FILLER_RE.subn("", b.text.strip())
            if not n:
                out.append(b)
                continue
            new_text = re.sub(r"\s+([,.!?;:])", r"\1", re.sub(r"\s+", " ", new_text))
            new_text = re.sub(r"^[\s,;:]+", "", new_text).strip()
            removed += n
            if not new_text or not any(ch.isalnum() for ch in new_text):
                dropped.append(idx)
                continue
            nb = SubtitleBlock(
                start=b.start, end=b.end, text=b.text, is_metadata=b.is_metadata,
                words=list(b.words) if b.words else None,
                words_source=getattr(b, "words_source", ""),
                source=b.source, locked=b.locked, disabled=b.disabled,
            )
            SubtitleDocumentService.reconcile_block_text_edit(nb, new_text)
            nb.text = new_text
            out.append(nb)
        return out, removed, dropped

    @staticmethod
    def export_chunks(
        blocks: List[SubtitleBlock],
        in_ms: Optional[int] = None,
        out_ms: Optional[int] = None,
        block_indices: Optional[Set[int]] = None,
        origin_ms: Optional[int] = None,
    ) -> List[dict]:
        """Các câu để xuất phụ đề (Timeline > Xuất > Phụ đề), giờ tính bằng giây.

        Bỏ khối tắt/metadata; có [in_ms, out_ms) thì cắt theo mép và bỏ mảnh < 20ms; block_indices = chỉ các câu chọn.
        origin_ms: giờ timeline ứng với 0 trong file xuất (None = giữ nguyên giờ timeline). Vùng In/Out thường lấy
        in_ms; "Video + phụ đề khớp nhau" lấy mốc keyframe thực tế của đoạn video cắt ra.
        """
        base = int(origin_ms) if origin_ms is not None else 0
        chunks: List[dict] = []
        for idx, b in enumerate(blocks):
            if _is_meta(b) or getattr(b, "disabled", False):
                continue
            if block_indices is not None and idx not in block_indices:
                continue
            s_cut, e_cut = b.start_ms, b.end_ms
            if in_ms is not None and out_ms is not None:
                if e_cut <= in_ms or s_cut >= out_ms:
                    continue
                s_cut, e_cut = max(s_cut, int(in_ms)), min(e_cut, int(out_ms))
                if e_cut - s_cut < 20:
                    continue
            s_rel, e_rel = max(0, s_cut - base), max(0, e_cut - base)
            if e_rel <= s_rel:
                continue
            chunks.append({"start": s_rel / 1000.0, "end": e_rel / 1000.0, "text": b.text})
        return chunks

    @staticmethod
    def export_word_chunks(
        blocks: List[SubtitleBlock],
        in_ms: Optional[int] = None,
        out_ms: Optional[int] = None,
        block_indices: Optional[Set[int]] = None,
        origin_ms: Optional[int] = None,
    ) -> Tuple[List[dict], int]:
        """Các cue SRT từng từ (mỗi từ một cue) theo đúng block/chữ người dùng đang thấy.

        Cùng quy tắc chọn khối và cắt vùng In/Out như `export_chunks`, nhưng mỗi word của block
        thành một cue riêng; mốc từ được cắt gọn trong [in_ms, out_ms] và dời theo `origin_ms`.
        Không tự bịa mốc từ: block không có word mốc (hoặc không có word nào trong vùng) được giữ
        nguyên thành một cue block-level và đếm vào giá trị thứ hai để UI cảnh báo.
        Trả về (chunks, fallback_block_count).
        """
        base = int(origin_ms) if origin_ms is not None else 0
        has_range = in_ms is not None and out_ms is not None
        chunks: List[dict] = []
        fallback_blocks = 0

        for idx, b in enumerate(blocks):
            if _is_meta(b) or getattr(b, "disabled", False):
                continue
            if block_indices is not None and idx not in block_indices:
                continue

            s_cut, e_cut = b.start_ms, b.end_ms
            if has_range:
                if e_cut <= in_ms or s_cut >= out_ms:
                    continue
                s_cut, e_cut = max(s_cut, int(in_ms)), min(e_cut, int(out_ms))
                if e_cut - s_cut < 20:
                    continue

            emitted = False
            for w in (b.words or []):
                token = (w.word or "").strip()
                if not token:
                    continue
                try:
                    ws = int(round(float(w.start) * 1000.0))
                    we = int(round(float(w.end) * 1000.0))
                except (TypeError, ValueError):
                    continue
                if has_range:
                    if we <= in_ms or ws >= out_ms:
                        continue
                    ws = max(ws, int(in_ms))
                    we = min(we, int(out_ms))
                if we <= ws:
                    continue
                s_rel, e_rel = max(0, ws - base), max(0, we - base)
                if e_rel <= s_rel:
                    continue
                chunks.append({
                    "start": s_rel / 1000.0,
                    "end": e_rel / 1000.0,
                    "text": token,
                })
                emitted = True
            if not emitted:
                block_text = (b.text or "").strip()
                s_rel, e_rel = max(0, s_cut - base), max(0, e_cut - base)
                if block_text and e_rel > s_rel:
                    fallback_blocks += 1
                    chunks.append({
                        "start": s_rel / 1000.0,
                        "end": e_rel / 1000.0,
                        "text": block_text,
                    })

        chunks.sort(key=lambda c: c["start"])
        return chunks, fallback_blocks

    @staticmethod
    def export_mms_timings(
        blocks: List[SubtitleBlock],
        audio_list: Optional[List[str]] = None,
        in_ms: Optional[int] = None,
        out_ms: Optional[int] = None,
        block_indices: Optional[Set[int]] = None,
        origin_ms: Optional[int] = None,
        compact: bool = False,
    ) -> dict:
        """
        Xuất mốc thời gian gốc MMS từng từ (JSON) theo đúng phạm vi chọn trên timeline:
        - `blocks`: từng khối trong phạm vi kèm danh sách `words` (start_ms, end_ms, probability, words_source).
        - `raw_mms_words`: mốc từ gốc MMS lấy trực tiếp từ `word_timing_store` quy về giờ timeline (hoặc dời theo `origin_ms`).

        `compact=True` (schema v2) bỏ `raw_mms_words` khỏi file, chỉ giữ `raw_mms_word_count`; gom
        tên clip vào `clips` và tham chiếu bằng `clip_id` trên từng block. Các quy tắc lọc/cắt theo
        vùng In/Out, rebase `origin_ms`, `range_ms` và nội dung `blocks` giữ nguyên như schema v1.
        """
        base = int(origin_ms) if origin_ms is not None else 0
        has_range = in_ms is not None and out_ms is not None
        exported_blocks: List[dict] = []
        span_lo: Optional[int] = int(in_ms) if has_range else None
        span_hi: Optional[int] = int(out_ms) if has_range else None
        clips: List[dict] = []
        clip_ids: dict[str, int] = {}

        def _clip_id(source: str) -> Optional[int]:
            if not compact:
                return None
            name = os.path.basename(str(source or "").strip())
            if not name:
                return None
            key = name.casefold()
            if key not in clip_ids:
                clip_ids[key] = len(clips)
                clips.append({"id": clip_ids[key], "name": name})
            return clip_ids[key]

        for idx, b in enumerate(blocks):
            if _is_meta(b) or getattr(b, "disabled", False):
                continue
            if block_indices is not None and idx not in block_indices:
                continue
            s_cut, e_cut = b.start_ms, b.end_ms
            if has_range:
                if e_cut <= in_ms or s_cut >= out_ms:
                    continue
                s_cut, e_cut = max(s_cut, int(in_ms)), min(e_cut, int(out_ms))
                if e_cut - s_cut < 20:
                    continue
            s_rel, e_rel = max(0, s_cut - base), max(0, e_cut - base)
            if e_rel <= s_rel:
                continue
            if not has_range:
                span_lo = s_cut if span_lo is None else min(span_lo, s_cut)
                span_hi = e_cut if span_hi is None else max(span_hi, e_cut)

            w_rows: List[dict] = []
            for w in (b.words or []):
                ws_ms = int(round(float(w.start) * 1000.0))
                we_ms = int(round(float(w.end) * 1000.0))
                if has_range and (we_ms <= in_ms or ws_ms >= out_ms):
                    continue
                w_item: dict[str, Any] = {
                    "word": (w.word or "").strip(),
                    "start_ms": max(0, ws_ms - base),
                    "end_ms": max(0, we_ms - base),
                }
                if getattr(w, "probability", None) is not None:
                    w_item["probability"] = round(float(w.probability), 3)
                w_rows.append(w_item)

            block_entry = {
                "index": idx + 1,
                "start_ms": s_rel,
                "end_ms": e_rel,
                "text": b.text,
                "words_source": getattr(b, "words_source", "") or "",
                "words": w_rows,
            }
            if compact:
                block_entry["clip_id"] = _clip_id(getattr(b, "source", ""))
            exported_blocks.append(block_entry)

        raw_mms_words: List[dict] = []
        if audio_list and span_lo is not None and span_hi is not None:
            windows = AssetService.clip_windows([AssetService.clean_unicode_path(p) for p in audio_list])
            for a_path, clip_off_ms, _clip_dur_ms, speed in windows:
                pool, aligned_src, mms_ranges = word_timing_store.load_with_meta(a_path)
                if not pool:
                    continue
                sp = max(0.25, float(speed or 1.0))
                off_s = clip_off_ms / 1000.0
                for w in pool:
                    ws_tl = int(round((float(w.start) / sp + off_s) * 1000.0))
                    we_tl = int(round((float(w.end) / sp + off_s) * 1000.0))
                    if we_tl <= span_lo or ws_tl >= span_hi:
                        continue
                    in_mms = (
                        aligned_src == "mms"
                        or any(rs <= float(w.start) + 0.15 and float(w.end) <= re_ + 0.15 for rs, re_ in mms_ranges)
                    )
                    if not in_mms:
                        continue
                    row: dict[str, Any] = {
                        "word": (w.word or "").strip(),
                        "start_ms": max(0, ws_tl - base),
                        "end_ms": max(0, we_tl - base),
                        "source_clip": os.path.basename(a_path),
                    }
                    if getattr(w, "probability", None) is not None:
                        row["probability"] = round(float(w.probability), 3)
                    raw_mms_words.append(row)

        range_ms = (
            [max(0, span_lo - base), max(0, span_hi - base)]
            if (span_lo is not None and span_hi is not None)
            else None
        )
        if compact:
            return {
                "schema": "script_extractor_mms_timings_v2",
                "mode": "compact",
                "origin_ms": base,
                "range_ms": range_ms,
                "block_count": len(exported_blocks),
                "raw_mms_word_count": len(raw_mms_words),
                "clips": clips,
                "blocks": exported_blocks,
            }
        return {
            "schema": "script_extractor_mms_timings_v1",
            "origin_ms": base,
            "range_ms": range_ms,
            "block_count": len(exported_blocks),
            "raw_mms_word_count": len(raw_mms_words),
            "blocks": exported_blocks,
            "raw_mms_words": raw_mms_words,
        }

    @staticmethod
    def transform_string_case(text: str, mode: str) -> str:
        """Biến đổi kiểu chữ cho chuỗi văn bản tự do, bảo toàn nguyên vẹn ngắt dòng.

        mode: 'line'/'sentence' (Viết hoa đầu câu), 'title' (Viết Hoa Từng Từ), 'upper', 'lower'.
        Dùng chung cho Script Editor (GUI) và CLI để hai bên cho cùng kết quả.
        """
        if not text:
            return ""
        if mode == "upper":
            return text.upper()
        if mode == "lower":
            return text.lower()
        if mode == "title":
            # Không dùng str.title(): nó viết hoa cả chữ sau dấu nháy ("don't" -> "Don'T")
            return re.sub(r"\S+", lambda m: SubtitleDocumentService._capitalize_first_letter(m.group(0).lower()), text)
        if mode in ("line", "sentence"):
            # Viết hoa đầu mỗi dòng caption: hạ phần còn lại để đổi mượt từ VIẾT HOA / Từng Từ
            return "\n".join(SubtitleDocumentService._capitalize_first_letter(line.lower()) for line in text.split("\n"))
        return text

    @staticmethod
    def _capitalize_first_letter(word: str) -> str:
        # Chữ cái đầu tiên, bỏ qua ký tự mở đầu như "-", "“", "(" (hội thoại, trích dẫn trong phụ đề)
        for i, ch in enumerate(word):
            if ch.isalpha():
                return word[:i] + ch.upper() + word[i + 1:]
        return word

    RECHUNK_PRESETS = {
        "shorts": {
            "label": "Shorts / TikTok (1 dòng)",
            "max_words": 4,
            "max_lines": 1,
            "max_chars_per_line": 18,
            "max_cps": 22.0,
            "min_duration_sec": 0.40,
            "max_duration_sec": 2.5,
            "min_gap_sec": 0.02,
        },
        "youtube": {
            "label": "YouTube / Podcast (2 dòng)",
            "max_words": 14,
            "max_lines": 2,
            "max_chars_per_line": 42,
            "max_cps": 20.0,
            "min_duration_sec": 1.0,
            "max_duration_sec": 6.0,
            "min_gap_sec": 0.04,
        },
        "netflix": {
            "label": "Broadcast / Netflix",
            "max_words": 16,
            "max_lines": 2,
            "max_chars_per_line": 42,
            "max_cps": 17.0,
            "min_duration_sec": 0.83,
            "max_duration_sec": 7.0,
            "min_gap_sec": 0.08,
        },
    }

    @staticmethod
    def rechunk_blocks(
        blocks: List[SubtitleBlock],
        audio_list: List[str],
        smart_pacing_mode: bool = True,
        target_indices: Optional[Set[int]] = None,
        max_words: int = 15,
        max_lines: int = 2,
        use_punctuation: bool = True,
        pause_ms: int = 120,
        energy_drop_ratio: float = 0.45,
        protect_connectors: bool = True,
        merge_runs: bool = False,
        method: Optional[str] = None,
        use_vad_pacing: bool = False,
        hybrid_max_words: int = 0,
        hybrid_use_llm: bool = False,
        max_chars_per_line: Optional[int] = None,
        max_cps: float = 21.0,
        min_duration_sec: float = 0.120,
        max_duration_sec: Optional[float] = None,
        min_gap_sec: float = 0.005,
        scene_cut_aware: bool = False,
        use_mms_align: bool = False,
        mms_only_missing_words: bool = False,
        short_merge_gap_ms: Optional[int] = None,
        hard_gap_ms: Optional[int] = None,
        mms_tail_follow: bool = True,
        offset_start_ms: int = 0,
        offset_end_ms: int = 0,
        auto_snap: bool = False,
        snap_gap_ms: int = 800,
        snap_mode: str = "out",
    ) -> Tuple[List[SubtitleBlock], int, int]:
        """[DOMAIN LOGIC]: Tái cấu trúc khối phụ đề (Nhịp thở thông minh, Chuẩn hiển thị DP, hoặc Ngữ nghĩa AI).

        target_indices: chỉ dựng lại các khối này (mỗi dải liền nhau xử lý riêng); None = toàn bộ kịch bản.
        Khối metadata và khối đang bị khoá (`locked=True`) luôn giữ nguyên chỗ cũ.
        Chế độ nhịp thở không đọc được audio thì raise RechunkAudioError.
        """
        scope = [i for i, b in enumerate(blocks)
                 if not _is_meta(b) and not getattr(b, "locked", False) and not getattr(b, "disabled", False)
                 and (target_indices is None or i in target_indices)]
        if not scope:
            return blocks, 0, 0
        runs: List[List[int]] = []
        for i in scope:
            if runs and i == runs[-1][-1] + 1:
                runs[-1].append(i)
            else:
                runs.append([i])

        active_method = method or ("smart" if smart_pacing_mode else "text")
        partial_scope = target_indices is not None
        t_rechunk_start = time.perf_counter()
        scope_min_s = max(0.0, min(blocks[r[0]].start_ms for r in runs) / 1000.0 - 2.0)
        scope_max_s = max(blocks[r[-1]].end_ms for r in runs) / 1000.0 + 2.0
        logger.info(
            f"[Rechunk] Bắt đầu: method={active_method}, blocks={len(blocks)}, "
            f"scope={len(scope)}, runs={len(runs)}, window=[{scope_min_s:.1f}s..{scope_max_s:.1f}s], "
            f"vad={use_vad_pacing}, merge={merge_runs}, hybrid={hybrid_max_words}, scene_cut={scene_cut_aware}"
        )
        partial_win = (scope_min_s, scope_max_s)
        envelopes: dict = {}

        if active_method == "smart":
            # Trước đây thiếu audio thì rơi xuống nhánh dựng lại theo số từ nhưng mang theo max_words=999 của chế độ
            # nhịp thở -> gộp cả kịch bản thành vài khối khổng lồ mà không báo gì
            if not audio_list:
                raise RechunkAudioError("Không có tệp âm thanh để phân tích nhịp thở.")

            def rebuild(run_blocks: List[SubtitleBlock]) -> List[SubtitleBlock]:
                return SubtitleDocumentService._rechunk_by_pacing(
                    run_blocks, audio_list, envelopes, max(0.040, pause_ms / 1000.0), energy_drop_ratio,
                    protect_connectors, merge_runs, use_vad_pacing=use_vad_pacing,
                    hybrid_max_words=hybrid_max_words, hybrid_use_llm=hybrid_use_llm,
                    partial_window=partial_win,
                    use_mms_align=use_mms_align,
                    mms_only_missing_words=mms_only_missing_words,
                    short_merge_gap_sec=(max(0.0, short_merge_gap_ms / 1000.0) if short_merge_gap_ms is not None else None),
                    hard_gap_sec=(max(0.040, hard_gap_ms / 1000.0) if hard_gap_ms is not None else None),
                    mms_tail_follow=bool(mms_tail_follow),
                    max_chars_per_line=max_chars_per_line,
                    max_lines=max_lines,
                )
        elif active_method == "llm":
            from src.processors.semantic_rechunker import rechunk_by_llm
            cpl = int(max_chars_per_line) if max_chars_per_line else 42

            def rebuild(run_blocks: List[SubtitleBlock]) -> List[SubtitleBlock]:
                aligned_in = (
                    SubtitleDocumentService._align_blocks_with_mms(
                        run_blocks, audio_list, envelopes,
                        partial_window=partial_win,
                        mms_only_missing_words=mms_only_missing_words,
                    )
                    if (use_mms_align and audio_list)
                    else run_blocks
                )
                return rechunk_by_llm(
                    aligned_in, max_words=max_words, max_chars_per_line=cpl, max_lines=max_lines
                )
        else:
            def rebuild(run_blocks: List[SubtitleBlock]) -> List[SubtitleBlock]:
                aligned_in = (
                    SubtitleDocumentService._align_blocks_with_mms(
                        run_blocks, audio_list, envelopes,
                        partial_window=partial_win,
                        mms_only_missing_words=mms_only_missing_words,
                    )
                    if (use_mms_align and audio_list)
                    else run_blocks
                )
                return SubtitleDocumentService._rechunk_by_text(
                    aligned_in, audio_list, max_words, max_lines, use_punctuation,
                    max_chars_per_line=max_chars_per_line, max_cps=max_cps,
                    min_duration_sec=min_duration_sec, max_duration_sec=max_duration_sec,
                    min_gap_sec=min_gap_sec, is_forced_aligned=use_mms_align)

        result: List[SubtitleBlock] = []
        changed_ranges: List[Tuple[int, int]] = []
        changed, old_n, new_n, prev = False, 0, 0, 0
        for run in runs:
            s, e = run[0], run[-1] + 1
            old = blocks[s:e]
            new = rebuild(old)
            # So từng dải: báo "đã đổi" khi giống hệt đầu vào làm UI báo thành công sai và ghi lịch sử hoàn tác thừa
            if new and not _same_blocks(new, old):
                changed = True
            else:
                new = old
            result.extend(blocks[prev:s])
            rs = len(result)
            result.extend(new)
            changed_ranges.append((rs, len(result)))
            old_n += len(old)
            new_n += len(new)
            prev = e
        result.extend(blocks[prev:])

        if scene_cut_aware and audio_list:
            from src.processors.scene_detector import detect_scene_cuts, snap_blocks_to_scene_cuts
            raw_min_s = min(blocks[r[0]].start_ms for r in runs) / 1000.0
            raw_max_s = max(blocks[r[-1]].end_ms for r in runs) / 1000.0
            all_cuts: List[float] = []
            for a_path, start_ms, dur_ms, speed in AssetService.clip_windows(
                [AssetService.clean_unicode_path(p) for p in audio_list]
            ):
                offset_sec = start_ms / 1000.0
                sp = max(0.25, speed)
                clip_end_s = offset_sec + (dur_ms / 1000.0) / sp
                if clip_end_s < raw_min_s or offset_sec > raw_max_s:
                    continue
                loc_s = max(0.0, (raw_min_s - offset_sec) * sp - 1.0)
                loc_e = max(loc_s + 1.0, (raw_max_s - offset_sec) * sp + 1.0)
                cuts = detect_scene_cuts(a_path, start_sec=loc_s, end_sec=loc_e)
                for c in cuts:
                    all_cuts.append(round(offset_sec + c / sp, 3))
            if all_cuts:
                if not partial_scope:
                    snapped = snap_blocks_to_scene_cuts(result, all_cuts)
                    if not _same_blocks(snapped, result):
                        result = snapped
                        changed = True
                else:
                    for rs, re_ in changed_ranges:
                        sub = result[rs:re_]
                        snapped = snap_blocks_to_scene_cuts(sub, all_cuts)
                        if not _same_blocks(snapped, sub):
                            result[rs:re_] = snapped
                            changed = True

        if (offset_start_ms or offset_end_ms) and result:
            off_s = int(offset_start_ms)
            off_e = int(offset_end_ms)
            target_set = (
                {idx for rs, re_ in changed_ranges for idx in range(rs, re_)}
                if partial_scope
                else None
            )
            shifted: List[SubtitleBlock] = []
            offset_changed = False
            n_res = len(result)
            max_clip_end_ms = (
                max((int(s_ms) + int(d_ms) for _, s_ms, d_ms, _ in AssetService.clip_windows(audio_list)), default=0)
                if (audio_list and off_e > 0)
                else 0
            )
            for idx, b in enumerate(result):
                if (
                    _is_meta(b)
                    or getattr(b, "locked", False)
                    or getattr(b, "disabled", False)
                    or (target_set is not None and idx not in target_set)
                ):
                    shifted.append(b)
                    continue
                new_s = max(0, b.start_ms + off_s)
                if shifted:
                    prev_b = shifted[-1]
                    if not _is_meta(prev_b) and not getattr(prev_b, "disabled", False):
                        new_s = max(new_s, prev_b.end_ms)
                min_keep = min(50, max(20, b.end_ms - b.start_ms))
                new_e = max(new_s + min_keep, b.end_ms + off_e)
                if max_clip_end_ms > 0 and b.end_ms <= max_clip_end_ms and new_s + min_keep <= max_clip_end_ms:
                    new_e = min(new_e, max_clip_end_ms)
                # Không để mốc kết thúc chèn đè sang khối kế tiếp
                if idx + 1 < n_res:
                    nxt = result[idx + 1]
                    if not _is_meta(nxt) and not getattr(nxt, "disabled", False):
                        nxt_s = max(0, nxt.start_ms + (off_s if (target_set is None or (idx + 1) in target_set) else 0))
                        if nxt_s > new_s + min_keep:
                            new_e = min(new_e, nxt_s)
                if new_s != b.start_ms or new_e != b.end_ms:
                    nb = SubtitleBlock.from_seconds(
                        new_s / 1000.0, new_e / 1000.0, b.text, words=b.words,
                        source=b.source, words_source=getattr(b, "words_source", ""),
                    )
                    nb.disabled = b.disabled
                    nb.locked = b.locked
                    shifted.append(nb)
                    offset_changed = True
                else:
                    shifted.append(b)
            if offset_changed:
                result = shifted
                changed = True

        if auto_snap and result:
            snap_targets = (
                {idx for rs, re_ in changed_ranges for idx in range(rs, re_)}
                if partial_scope
                else None
            )
            snapped_res, snap_cnt = SubtitleDocumentService.snap_adjacent_blocks(
                result,
                max_gap_ms=int(snap_gap_ms),
                mode=str(snap_mode or "out"),
                target_indices=snap_targets,
            )
            if snap_cnt > 0:
                result = snapped_res
                changed = True
                logger.info(
                    f"[Rechunk] Tự động Snap ({snap_mode}, <= {snap_gap_ms}ms): khít {snap_cnt} khối."
                )

        logger.info(
            f"[Rechunk] Hoàn tất sau {(time.perf_counter() - t_rechunk_start) * 1000:.1f}ms: "
            f"{old_n} -> {new_n} khối (changed={changed})"
        )
        return (result, old_n, new_n) if changed else (blocks, 0, 0)

    @staticmethod
    def align_blocks_mms(
        blocks: List[SubtitleBlock],
        audio_list: List[str],
        target_indices: Optional[Set[int]] = None,
    ) -> Tuple[List[SubtitleBlock], int]:
        """
        Căn lại mốc từng từ bằng MMS-300M cho đúng các khối chọn (KHÔNG tách/gộp/đổi chữ),
        tự động lưu cập nhật vào word_timing_store và kẹp biên chống chồng lấn khối kế bên.
        Trả về `(new_blocks, aligned_count)`.
        """
        if not blocks:
            return blocks, 0
        if not audio_list:
            raise RechunkAudioError("Không có tệp âm thanh nguồn để căn mốc từ MMS.")

        scope = [
            i for i, b in enumerate(blocks)
            if not _is_meta(b)
            and not getattr(b, "locked", False)
            and not getattr(b, "disabled", False)
            and (b.text and b.text.strip())
            and (target_indices is None or i in target_indices)
        ]
        if not scope:
            return blocks, 0

        subset = [blocks[i] for i in scope]
        win_s = max(0.0, min(b.start_ms for b in subset) / 1000.0 - 1.5)
        win_e = max(b.end_ms for b in subset) / 1000.0 + 1.5
        aligned_sub = SubtitleDocumentService._align_blocks_with_mms(
            subset,
            audio_list,
            {},
            partial_window=(win_s, win_e),
            mms_only_missing_words=False,
        )
        if len(aligned_sub) != len(scope):
            return blocks, 0

        new_blocks = list(blocks)
        aligned_count = 0
        for idx, orig_b, al_b in zip(scope, subset, aligned_sub):
            if getattr(al_b, "words_source", "") != "mms" or not al_b.words:
                continue
            cand_s = al_b.start_ms
            cand_e = al_b.end_ms
            # Kẹp an toàn với khối liền trước / liền sau để không bao giờ tạo chồng lấn trên Timeline
            for p_i in range(idx - 1, -1, -1):
                pb = new_blocks[p_i]
                if not _is_meta(pb) and not getattr(pb, "disabled", False):
                    cand_s = max(cand_s, pb.end_ms)
                    break
            for n_i in range(idx + 1, len(new_blocks)):
                nb = new_blocks[n_i]
                if not _is_meta(nb) and not getattr(nb, "disabled", False):
                    if nb.start_ms >= cand_s + 50:
                        cand_e = min(cand_e, nb.start_ms)
                    break
            cand_e = max(cand_s + 50, cand_e)
            s_sec, e_sec = cand_s / 1000.0, cand_e / 1000.0
            clamped_words = [
                Word(
                    start=min(e_sec, max(s_sec, w.start)),
                    end=min(e_sec, max(min(e_sec, max(s_sec, w.start)), w.end)),
                    word=w.word,
                )
                for w in al_b.words
            ]
            updated = SubtitleBlock(
                start=SubtitleBlock.ms_to_srt_time(cand_s),
                end=SubtitleBlock.ms_to_srt_time(cand_e),
                text=orig_b.text,
                is_metadata=orig_b.is_metadata,
                words=clamped_words,
                words_source="mms",
                source=orig_b.source or al_b.source,
                locked=orig_b.locked,
                disabled=orig_b.disabled,
            )
            new_blocks[idx] = updated
            aligned_count += 1
        return new_blocks, aligned_count

    @staticmethod
    def _needs_mms_alignment(block: SubtitleBlock, *, only_missing_or_whisper: bool) -> bool:
        if not only_missing_or_whisper:
            return True
        if AcousticAligner.words_matching_tokens(block) is None:
            return True
        # Nếu khối mới chỉ có mốc Whisper DTW hoặc vừa có từ chèn thêm nội suy thì vẫn cần MMS căn lại chính xác
        return getattr(block, "words_source", "") in ("whisper", "interpolated")

    @staticmethod
    def _shift_block(
        block: SubtitleBlock,
        delta_sec: float,
        *,
        words_source: Optional[str] = None,
    ) -> SubtitleBlock:
        s_sec = block.start_ms / 1000.0 + delta_sec
        e_sec = block.end_ms / 1000.0 + delta_sec
        if delta_sec < 0.0:
            s_sec = max(0.0, s_sec)
            e_sec = max(0.05, e_sec)
        nb = SubtitleBlock.from_seconds(
            s_sec,
            e_sec,
            block.text,
            words=shift_words(block.words, delta_sec, 1.0),
            source=block.source,
            words_source=block.words_source if words_source is None else words_source,
        )
        nb.locked = block.locked
        nb.disabled = block.disabled
        return nb

    @staticmethod
    def _align_clip_slice_mms(
        a_path: str,
        work_blocks: List[SubtitleBlock],
        samples_f32,
        *,
        local_shift: float = 0.0,
        blocks_already_shifted: bool = False,
        only_missing_or_whisper: bool = False,
        aligner=None,
        models_root: Optional[str] = None,
    ) -> Tuple[List[SubtitleBlock], Any]:
        """
        Single source of truth căn chỉnh mốc từng từ bằng MMS-300M cho 1 clip (toàn bộ hoặc lát cửa sổ)
        và cập nhật `word_timing_store` ở giờ cục bộ clip. Dùng chung cho cả Rechunk Smart, Hiển thị & AI.
        """
        if not work_blocks or samples_f32 is None or len(samples_f32) == 0:
            return work_blocks, aligner

        need_idxs = [
            idx for idx, b in enumerate(work_blocks)
            if SubtitleDocumentService._needs_mms_alignment(b, only_missing_or_whisper=only_missing_or_whisper)
        ]
        if not need_idxs:
            return work_blocks, aligner

        try:
            from src.core.types import RuntimePaths
            from src.engines.ctc_aligner import CTCForcedAligner

            root = models_root or RuntimePaths.detect().model_dir
            if aligner is None:
                if not CTCForcedAligner.is_available(root):
                    CTCForcedAligner.ensure_downloaded(root)
                if not CTCForcedAligner.is_available(root):
                    logger.warning("[Rechunk] Chưa có model MMS-FA tại models/aligner/mms_fa, dùng mốc hiện có.")
                    return work_blocks, None
                aligner = CTCForcedAligner(CTCForcedAligner.default_model_dir(root))

            t_mms = time.perf_counter()
            if local_shift > 0.0 and not blocks_already_shifted:
                subset_local = [
                    SubtitleDocumentService._shift_block(work_blocks[idx], -local_shift)
                    for idx in need_idxs
                ]
            else:
                subset_local = [work_blocks[idx] for idx in need_idxs]

            aligned_sub = aligner.align_blocks(samples_f32, subset_local)
            out = list(work_blocks)
            cache_blocks: List[SubtitleBlock] = []
            for idx_pos, ab in zip(need_idxs, aligned_sub):
                if local_shift > 0.0:
                    restored = SubtitleDocumentService._shift_block(ab, local_shift, words_source="mms")
                    cache_blocks.append(restored)
                    out[idx_pos] = ab if blocks_already_shifted else restored
                else:
                    cache_blocks.append(ab)
                    out[idx_pos] = ab

            if cache_blocks:
                word_timing_store.update_range(a_path, cache_blocks, source="mms")
            logger.info(
                f"[Rechunk] MMS Forced Align '{os.path.basename(a_path)}' "
                f"({len(need_idxs)}/{len(work_blocks)} khối) trong {(time.perf_counter() - t_mms):.2f}s"
            )
            return out, aligner
        except Exception as ex:
            logger.warning(f"[Rechunk] MMS Forced Align lỗi ({ex}), giữ mốc hiện có.")
            return work_blocks, aligner

    @staticmethod
    def _align_blocks_with_mms(
        blocks: List[SubtitleBlock],
        audio_list: List[str],
        envelopes: dict,
        *,
        partial_window: Optional[Tuple[float, float]] = None,
        mms_only_missing_words: bool = False,
    ) -> List[SubtitleBlock]:
        """Căn chỉnh mốc từng từ bằng MMS-300M (dùng chung cho cả Hiển thị / Ngữ nghĩa AI) và lưu cập nhật vào cache."""
        from src.audio import media_io
        from src.core.types import RuntimePaths

        if not blocks or not audio_list:
            return blocks
        models_root = RuntimePaths.detect().model_dir

        windows = AssetService.clip_windows([AssetService.clean_unicode_path(p) for p in audio_list])
        if len(audio_list) == 1 and AssetService.is_identity_window(windows[0]):
            clips = [(audio_list[0], blocks, 0.0, 1.0)]
        else:
            clips = [
                (a_path, clip_blocks, start_ms / 1000.0, speed)
                for (a_path, clip_blocks), (_p, start_ms, _d, speed)
                in zip(AssetService.split_continuous_blocks_by_audio_clips(blocks, audio_list), windows)
            ]

        result: List[SubtitleBlock] = []
        aligner = None
        for a_path, clip_blocks, offset, speed in clips:
            if not clip_blocks:
                continue
            work = list(word_timing_store.attach_words(clip_blocks, a_path))
            needs_any = any(
                SubtitleDocumentService._needs_mms_alignment(b, only_missing_or_whisper=mms_only_missing_words)
                for b in work
            )
            if needs_any:
                sp = max(0.25, speed)
                if partial_window is not None:
                    pad_s = max(0.0, (partial_window[0] - offset) * sp)
                    pad_e = max(pad_s + 1.0, (partial_window[1] - offset) * sp)
                    pcm_slice = media_io.decode_pcm16_range(a_path, pad_s, pad_e)
                    samples_f32 = (pcm_slice.astype("float32") / media_io.PCM_SCALE) if (pcm_slice is not None and len(pcm_slice) > 0) else None
                    local_shift = pad_s
                else:
                    samples_f32 = AcousticAligner.load_audio_samples(a_path)
                    local_shift = 0.0
                work, aligner = SubtitleDocumentService._align_clip_slice_mms(
                    a_path,
                    work,
                    samples_f32,
                    local_shift=local_shift,
                    blocks_already_shifted=False,
                    only_missing_or_whisper=mms_only_missing_words,
                    aligner=aligner,
                    models_root=models_root,
                )
            if offset == 0.0 and speed == 1.0:
                result.extend(work)
            else:
                result.extend(
                    SubtitleBlock.from_seconds(
                        b.start_ms / 1000.0 / speed + offset,
                        b.end_ms / 1000.0 / speed + offset,
                        b.text,
                        words=shift_words(b.words, offset, speed),
                        source=a_path,
                        words_source=getattr(b, "words_source", ""),
                    )
                    for b in work
                )
        return result

    @staticmethod
    def _rechunk_by_pacing(blocks: List[SubtitleBlock], audio_list: List[str], envelopes: dict,
                           min_dwell: float, drop_ratio: float, protect_connectors: bool,
                           merge_runs: bool, use_vad_pacing: bool = False,
                           hybrid_max_words: int = 0,
                           hybrid_use_llm: bool = False,
                           partial_window: Optional[Tuple[float, float]] = None,
                           use_mms_align: bool = False,
                           mms_only_missing_words: bool = False,
                           short_merge_gap_sec: Optional[float] = None,
                           hard_gap_sec: Optional[float] = None,
                           mms_tail_follow: bool = True,
                           max_chars_per_line: Optional[int] = None,
                           max_lines: int = 2) -> List[SubtitleBlock]:
        """Nhịp thở trên từng clip (sàn nhiễu đo riêng mỗi tệp), rồi quy giờ cục bộ của clip về giờ timeline."""
        from src.audio import media_io
        windows = AssetService.clip_windows([AssetService.clean_unicode_path(p) for p in audio_list])
        if len(audio_list) == 1 and AssetService.is_identity_window(windows[0]):
            clips = [(audio_list[0], blocks, None, 1.0)]
        else:
            # Cùng thứ tự với clip_windows nên ghép cặp được mốc bắt đầu + tốc độ của clip trên timeline
            clips = [(a_path, clip_blocks, start_ms / 1000.0, speed) for (a_path, clip_blocks), (_p, start_ms, _d, speed)
                     in zip(AssetService.split_continuous_blocks_by_audio_clips(blocks, audio_list), windows)]

        result: List[SubtitleBlock] = []
        loaded_any = False
        aligner = None
        for a_path, clip_blocks, offset, speed in clips:
            if not clip_blocks:
                continue
            work_clip_blocks = list(word_timing_store.attach_words(clip_blocks, a_path))
            needs_mms_clip = use_mms_align and any(
                SubtitleDocumentService._needs_mms_alignment(b, only_missing_or_whisper=mms_only_missing_words)
                for b in work_clip_blocks
            )
            if a_path not in envelopes:
                t0 = time.perf_counter()
                if partial_window is not None:
                    clip_off_s = offset or 0.0
                    clip_sp = max(0.25, speed)
                    pad_s = max(0.0, (partial_window[0] - clip_off_s) * clip_sp)
                    pad_e = max(pad_s + 1.0, (partial_window[1] - clip_off_s) * clip_sp)
                    pcm_slice = media_io.decode_pcm16_range(a_path, pad_s, pad_e)
                    t1 = time.perf_counter()
                    if pcm_slice is not None and len(pcm_slice) > 0:
                        # Tính RMS trực tiếp trên int16 (zero-copy); chỉ cấp phát float32 nếu thật sự cần VAD/MMS
                        env = AcousticAligner.create_envelope(pcm_slice)
                        t2 = time.perf_counter()
                        sub_f32 = (pcm_slice.astype("float32") / media_io.PCM_SCALE) if (use_vad_pacing or needs_mms_clip) else None
                        if env is not None and use_vad_pacing and sub_f32 is not None:
                            AcousticAligner.attach_vad_probs(env, sub_f32, download_if_missing=False)
                        t3 = time.perf_counter()
                        logger.info(
                            f"[Rechunk] Window '{os.path.basename(a_path)}' [{pad_s:.1f}s..{pad_e:.1f}s]: "
                            f"decode={(t1 - t0) * 1000:.0f}ms, env={(t2 - t1) * 1000:.0f}ms, vad={(t3 - t2) * 1000:.0f}ms"
                        )
                        envelopes[a_path] = (env, pad_s, sub_f32 if needs_mms_clip else None)
                    else:
                        envelopes[a_path] = (None, 0.0, None)
                else:
                    env = media_io.get_envelope(a_path)
                    t1 = time.perf_counter()
                    samples = None
                    if env is not None and use_vad_pacing:
                        cached_vad = media_io.get_cached_vad_probs(a_path)
                        if cached_vad is not None:
                            env.vad_probs = cached_vad
                            env.vad_hop_sec = 0.010
                        else:
                            samples = AcousticAligner.load_audio_samples(a_path)
                            AcousticAligner.attach_vad_probs(env, samples, download_if_missing=False)
                            if env.vad_probs is not None:
                                media_io.put_cached_vad_probs(a_path, env.vad_probs)
                    if needs_mms_clip and samples is None and env is not None:
                        samples = AcousticAligner.load_audio_samples(a_path)
                    t2 = time.perf_counter()
                    logger.info(
                        f"[Rechunk] Full '{os.path.basename(a_path)}': "
                        f"env={(t1 - t0) * 1000:.0f}ms, vad+f32={(t2 - t1) * 1000:.0f}ms"
                    )
                    envelopes[a_path] = (env, 0.0, samples if needs_mms_clip else None)
            env, local_shift, samples_f32 = envelopes[a_path]
            if env is not None:
                loaded_any = True
                if local_shift > 0.0:
                    work_clip_blocks = [
                        SubtitleDocumentService._shift_block(b, -local_shift)
                        for b in work_clip_blocks
                    ]
                if needs_mms_clip:
                    if samples_f32 is None:
                        if local_shift > 0.0 and partial_window is not None:
                            clip_off_s = offset or 0.0
                            clip_sp = max(0.25, speed)
                            pad_e = max(local_shift + 1.0, (partial_window[1] - clip_off_s) * clip_sp)
                            pcm_s = media_io.decode_pcm16_range(a_path, local_shift, pad_e)
                            samples_f32 = (pcm_s.astype("float32") / media_io.PCM_SCALE) if (pcm_s is not None and len(pcm_s) > 0) else None
                        else:
                            samples_f32 = AcousticAligner.load_audio_samples(a_path)
                    work_clip_blocks, aligner = SubtitleDocumentService._align_clip_slice_mms(
                        a_path,
                        work_clip_blocks,
                        samples_f32,
                        local_shift=local_shift,
                        blocks_already_shifted=True,
                        only_missing_or_whisper=mms_only_missing_words,
                        aligner=aligner,
                    )
                clip_blocks = AcousticAligner.rechunk_by_smart_pacing(
                    work_clip_blocks, env, min_dwell_sec=min_dwell,
                    drop_ratio_thresh=drop_ratio, protect_connectors=protect_connectors,
                    merge_runs=merge_runs,
                    max_words=(0 if hybrid_use_llm else hybrid_max_words),
                    short_merge_gap_sec=short_merge_gap_sec,
                    hard_gap_sec=hard_gap_sec,
                    mms_tail_follow=mms_tail_follow,
                )
                if hybrid_max_words and hybrid_max_words > 0:
                    # Hybrid: ưu tiên AI ngữ nghĩa (nếu bật & sẵn sàng) cho câu nói liền không nghỉ, fallback DP
                    hyb_cpl = int(max_chars_per_line) if max_chars_per_line else 42
                    hyb_lines = max(1, int(max_lines or 2))
                    refined: List[SubtitleBlock] = []
                    for blk in clip_blocks:
                        toks, _ = block_tokens(blk.text, blk.words)
                        if len(toks) > hybrid_max_words:
                            llm_done = False
                            if hybrid_use_llm:
                                try:
                                    from src.processors.semantic_rechunker import rechunk_by_llm
                                    llm_pieces = rechunk_by_llm(
                                        [blk],
                                        max_words=hybrid_max_words,
                                        max_chars_per_line=hyb_cpl,
                                        max_lines=hyb_lines,
                                    )
                                    if llm_pieces:
                                        refined.extend(llm_pieces)
                                        llm_done = True
                                except Exception as ex:
                                    logger.debug(f"[Rechunk] Hybrid LLM fallback sang DP ({ex}).")
                            if not llm_done:
                                refined.extend(
                                    SubtitleDocumentService._rechunk_by_text(
                                        [blk], [], max_words=hybrid_max_words, max_lines=hyb_lines,
                                        use_punctuation=True, max_chars_per_line=hyb_cpl, envelope_override=env,
                                        is_forced_aligned=use_mms_align,
                                    )
                                )
                        else:
                            refined.append(blk)
                    clip_blocks = refined
                if local_shift > 0.0:
                    clip_blocks = [
                        SubtitleDocumentService._shift_block(b, local_shift)
                        for b in clip_blocks
                    ]
            if offset is None:
                result.extend(clip_blocks)
            else:
                result.extend(SubtitleBlock.from_seconds(
                    b.start_ms / 1000.0 / speed + offset, b.end_ms / 1000.0 / speed + offset, b.text,
                    words=shift_words(b.words, offset, speed), source=a_path,
                    words_source=getattr(b, "words_source", "")) for b in clip_blocks)
        if not loaded_any:
            name = os.path.basename(audio_list[0]) if len(audio_list) == 1 else "clip nào"
            raise RechunkAudioError(f"Không đọc được âm thanh của {name}.")
        return result

    @staticmethod
    def _rechunk_by_text(blocks: List[SubtitleBlock], audio_list: List[str], max_words: int, max_lines: int,
                         use_punctuation: bool, max_chars_per_line: Optional[int] = None,
                         max_cps: float = 21.0, min_duration_sec: float = 0.120,
                         max_duration_sec: Optional[float] = None, min_gap_sec: float = 0.005,
                         envelope_override=None, is_forced_aligned: bool = False) -> List[SubtitleBlock]:
        """Trải phẳng chữ rồi dựng lại khối bằng ChunkBuilder theo số từ / CPL / số dòng / dấu câu."""
        # Mốc từng từ trong cache rẻ (không giải mã audio): có thì mốc khối mới khớp lời nói thay vì chia đều theo chữ
        for a_path, start_ms, _dur, speed in AssetService.clip_windows(audio_list):
            blocks = word_timing_store.attach_words(blocks, a_path, offset_sec=start_ms / 1000.0, speed=speed)

        all_words: List[Word] = []
        for b in blocks:
            tokens, _ = block_tokens(b.text, b.words)
            if not tokens:
                continue
            if b.words and len(b.words) == len(tokens):
                all_words.extend(Word(start=w.start, end=w.end, word=tok) for w, tok in zip(b.words, tokens))
            else:
                b_s, b_e = b.start_ms / 1000.0, b.end_ms / 1000.0
                span = max(0.06, (b_e - b_s) / len(tokens))
                all_words.extend(Word(start=b_s + k * span, end=b_s + (k + 1) * span, word=tok)
                                 for k, tok in enumerate(tokens))
        if not all_words:
            return blocks

        groups: List[List[Word]] = [[all_words[0]]]
        for w in all_words[1:]:
            if w.start - groups[-1][-1].end > 1.2:
                groups.append([w])
            else:
                groups[-1].append(w)
        segments = []
        for g in groups:
            joiner = "" if _looks_like_cjk_text("".join(w.word for w in g)) else " "
            segments.append(TranscriptionSegment(start=g[0].start, end=g[-1].end,
                                                 text=joiner.join(w.word for w in g).strip(), words=g))

        env = envelope_override
        if env is None and len(audio_list) == 1:
            windows = AssetService.clip_windows([AssetService.clean_unicode_path(audio_list[0])])
            if windows and AssetService.is_identity_window(windows[0]):
                from src.audio import media_io
                env = media_io.get_envelope(audio_list[0])

        non_empty_blocks = [b for b in blocks if b.text and b.text.strip()]
        has_existing_mms = bool(non_empty_blocks) and all(
            b.words and getattr(b, "words_source", "") == "mms" for b in non_empty_blocks
        )
        eff_forced_aligned = bool(is_forced_aligned or has_existing_mms)
        eff_min_dur = 0.020 if max_words <= 1 else min_duration_sec

        # language=None: ChunkBuilder tự nhận CJK theo văn bản từng đoạn (trước đây gán cứng "vi")
        new_raw_chunks = ChunkBuilder().build(
            segments=segments, max_words=max_words, max_lines=max_lines, language=None, mode="natural",
            time_offset=0.0, min_pause_duration=0.05, energy_drop_ratio=0.5,
            use_punctuation_break=use_punctuation, timestamp_offset_start=0.0, timestamp_offset_end=0.0,
            audio_source=env, max_chars_per_line=max_chars_per_line, max_cps=max_cps,
            min_duration_sec=eff_min_dur, max_duration_sec=max_duration_sec, min_gap_sec=min_gap_sec,
            is_forced_aligned=eff_forced_aligned)
        out_w_src = "mms" if (eff_forced_aligned or any(getattr(b, "words_source", "") == "mms" for b in blocks)) else ""
        min_keep_sec = 0.02 if max_words <= 1 else 0.08
        max_clip_end_ms = (
            max((int(s_ms) + int(d_ms) for _, s_ms, d_ms, _ in AssetService.clip_windows(audio_list)), default=0)
            if audio_list
            else 0
        )
        max_clip_end_sec = (
            (max_clip_end_ms / 1000.0)
            if (max_clip_end_ms > 0 and all(b.end_ms <= max_clip_end_ms for b in non_empty_blocks))
            else 0.0
        )
        out_blocks: List[SubtitleBlock] = []
        for c in new_raw_chunks:
            if not c.get("text", "").strip():
                continue
            cs, ce = float(c["start"]), float(c["end"])
            if max_clip_end_sec > 0.0 and cs < max_clip_end_sec < ce:
                ce = max_clip_end_sec
            if (ce - cs) >= min_keep_sec:
                out_blocks.append(
                    SubtitleBlock.from_seconds(cs, ce, c["text"], words=c.get("words"), words_source=out_w_src)
                )
        return out_blocks
