# -*- coding: utf-8 -*-
"""
Module Phân Đoạn & Gom Khối Phụ Đề Chuẩn Điện Ảnh (Semantic 2-Pass Adaptive Chunking Engine).
Kết hợp Bộ Ba Thuật Toán Hàn Gắn & Bộ Lọc Thán Từ Độc Lập:
1. Word-Text Reconciliation: Tự động bù từ bị Faster-Whisper nuốt chữ lúc căn mốc.
2. Smart Orphan Discrimination: Phân biệt chính xác giữa từ bị chém đứt đuôi và thán từ độc lập.
3. Dynamic Speech Cadence & Fusion Scoring: Tận dụng AcousticEnvelope tính sẵn để tối ưu tốc độ O(1).
"""
import os
import re
import unicodedata
from typing import Any, Iterable, List, Optional

from src.core.types import (
    TranscriptionSegment,
    Word,
    NATURAL_PUNCTUATIONS,
)
from src.processors.text_sanitizer import TextSanitizer
from src.processors.acoustic_aligner import AcousticAligner, AcousticEnvelope, looks_like_cjk_text as _looks_like_cjk_text
from src.processors.punctuation import is_sentence_end_token, is_clause_break_token
from src.processors.lexicon import NO_BREAK_WORDS as NO_BREAK_AFTER, VALID_STANDALONE_WORDS
from src.core.logger import logger

# Khóa nội bộ đánh dấu chunk CJK (nối không dấu cách); bị gỡ trước khi trả chunk ra ngoài
_COMPACT_KEY = "_compact"

# Chữ mang dấu câu chỉ được mở khối mới (tách khỏi chữ trước chưa kết vế) khi người nói ngừng ít nhất chừng này;
# ngắn hơn thì nó là đuôi vế câu trước bị đẩy sang (cùng mốc "lặng dài" gap_long của nhịp thở thông minh)
TAIL_SPLIT_MIN_PAUSE_SEC = 0.40

# Cổng ảo giác chỉ được xoá TRẮNG segment ngắn (dạng "Cảm ơn các bạn đã xem" / vòng lặp vài từ).
# Segment dài bị hàm này bắt thường chỉ vì tỷ lệ từ lặp thấp (bài hát, đọc danh sách) hoặc ASR lặp cục bộ;
# xoá cả 30-60 giây là mất nội dung im lặng, nên giữ lại để người dùng thấy và sửa.
HALLUCINATION_MAX_TOKENS_FOR_DROP = 40

SENTENCE_END_RE = re.compile(r'[.?!…。？！]+["\']?$', re.UNICODE)
CLAUSE_BREAK_RE = re.compile(r'[,;:—–，；：]+["\']?$', re.UNICODE)

CLEAN_WORD_RE = re.compile(r'[^\w\s]', re.UNICODE)
STRIP_NON_WORD_RE = re.compile(r'[^\w]', re.UNICODE)
MULTI_SPACE_RE = re.compile(r'\s+', re.UNICODE)

COMPACT_CJK_RE = re.compile(
    r"(?<=[^\w\s])\s+(?=[^\w\s])|"
    r"(?<=[\u4e00-\u9fff\u3400-\u4dbf\u3040-\u30ff\uac00-\ud7af])\s+|"
    r"\s+(?=[\u4e00-\u9fff\u3400-\u4dbf\u3040-\u30ff\uac00-\ud7af])",
    re.UNICODE,
)



ABBREVIATIONS = {
    "mr", "mrs", "ms", "dr", "prof", "sr", "jr", "vs", "etc", "eg", "ie",
    "st", "co", "inc", "ltd", "approx", "no", "vol", "fig",
    "tp", "ô", "bà", "ông", "cô", "th", "tx", "tsp", "tbsp", "vn", "usa", "uk"
}



class ChunkBuilder:
    """
    Thuật toán Phân Đoạn & Gom Khối Kịch Bản Tự Nhiên (Natural Balanced Chunking Engine):
    Tích hợp bộ ba: Bù từ tự động, Hàn gắn khối mồ côi có chọn lọc và Hút dính đáy sóng âm.
    """

    @staticmethod
    def _dedupe_stutter_words(words: list) -> list:
        if len(words) < 2:
            return words

        result = [words[0]]
        for w in words[1:]:
            prev = result[-1]
            prev_clean = CLEAN_WORD_RE.sub('', prev.word.strip().lower())
            curr_clean = CLEAN_WORD_RE.sub('', w.word.strip().lower())
            w_dur = w.end - w.start
            gap = max(0.0, w.start - prev.end)

            if curr_clean and curr_clean == prev_clean and gap < 0.05 and w_dur < 0.08:
                continue
            result.append(w)
        return result

    @staticmethod
    def _merge_standalone_punctuation(words: List[Word]) -> List[Word]:
        """Gộp các token chỉ gồm dấu câu (vd ',', '。') vào từ đứng trước, tránh rơi thành block riêng hoặc nhân đôi."""
        if not words:
            return words
        merged: List[Word] = []
        for w in words:
            tok = (w.word or "").strip()
            if not tok:
                continue
            if not STRIP_NON_WORD_RE.sub("", tok):
                if merged:
                    prev = merged[-1]
                    prev_text = prev.word.rstrip()
                    if not prev_text.endswith(tok):
                        merged[-1] = Word(
                            start=prev.start,
                            end=max(prev.end, w.end),
                            word=prev_text + tok,
                            probability=prev.probability,
                        )
                    elif w.end > prev.end:
                        merged[-1] = Word(
                            start=prev.start,
                            end=w.end,
                            word=prev.word,
                            probability=prev.probability,
                        )
                continue
            merged.append(w)
        return merged

    @staticmethod
    def _reconcile_missing_words(
        segment_text: str,
        words: List[Word],
        seg_start: float,
        seg_end: float,
        compact_joining: bool
    ) -> List[Word]:
        if not segment_text:
            return words

        words = ChunkBuilder._merge_standalone_punctuation(words)
        if compact_joining:
            from src.processors.acoustic_aligner import block_tokens
            tokens = [t for t in block_tokens(segment_text)[0] if t.strip()]
            if words and "".join(w.word.strip() for w in words) == "".join(segment_text.split()):
                return words
        else:
            tokens = segment_text.split()
        if not tokens:
            return words

        if len(words) == len(tokens):
            return words

        if not words:
            duration = max(0.05, seg_end - seg_start)
            time_per_tok = duration / len(tokens)
            curr_t = seg_start
            pseudo = []
            for t in tokens:
                pseudo.append(Word(start=curr_t, end=curr_t + time_per_tok, word=t))
                curr_t += time_per_tok
            return pseudo

        reconciled: List[Word] = []
        w_idx = 0
        num_whisper_words = len(words)

        for t_idx, token in enumerate(tokens):
            clean_tok = STRIP_NON_WORD_RE.sub('', token).lower()
            if not clean_tok:
                if reconciled and not reconciled[-1].word.rstrip().endswith(token):
                    prev = reconciled[-1]
                    reconciled[-1] = Word(start=prev.start, end=prev.end, word=prev.word.rstrip() + token, probability=prev.probability)
                continue
            matched = False

            for lookahead in range(min(3, num_whisper_words - w_idx)):
                cand_w = words[w_idx + lookahead]
                clean_cand = STRIP_NON_WORD_RE.sub('', cand_w.word).lower()
                if clean_tok and clean_tok == clean_cand:
                    w_idx += lookahead
                    reconciled.append(words[w_idx])
                    w_idx += 1
                    matched = True
                    break

            if not matched:
                prev_time = reconciled[-1].end if reconciled else seg_start
                next_time = words[w_idx].start if w_idx < num_whisper_words else seg_end
                safe_span = max(0.06, (next_time - prev_time) / max(1, (len(tokens) - t_idx)))
                interpolated_end = min(next_time, prev_time + safe_span)
                reconciled.append(Word(start=prev_time, end=interpolated_end, word=token))

        return ChunkBuilder._merge_standalone_punctuation(reconciled if reconciled else words)

    @staticmethod
    def _normalize_chunk_text(
        text: str,
        preserve_punctuation: bool,
        compact_joining: bool,
        capitalize_first_letter: bool = False,
        capitalize_each_word: bool = False,
        uppercase_all: bool = False,
        starts_sentence: bool = True,
    ) -> str:
        if not text:
            return text

        text = unicodedata.normalize("NFC", text)
        normalized = TextSanitizer.normalize_grammar(text)
        # normalize_grammar luôn viết hoa chữ đầu; khối nối tiếp câu trước ("... chúng ta | nói về dự án.") thì trả lại
        # đúng chữ gốc. Chỉ hạ khi chữ gốc vốn thường: tên riêng viết hoa sẵn vẫn giữ nguyên
        if not starts_sentence:
            src_first = next((ch for ch in text if ch.isalpha()), "")
            for idx, ch in enumerate(normalized):
                if ch.isalpha():
                    if src_first.islower():
                        normalized = normalized[:idx] + ch.lower() + normalized[idx + 1:]
                    break

        if not preserve_punctuation:
            normalized = "".join(ch for ch in normalized if ch not in NATURAL_PUNCTUATIONS)

        if compact_joining:
            normalized = COMPACT_CJK_RE.sub("", normalized)
            normalized = TextSanitizer.normalize_cjk_punctuation(normalized)
        else:
            normalized = MULTI_SPACE_RE.sub(" ", normalized).strip()

        # Bảo toàn ngắt dòng \n và dọn dẹp khoảng trắng trên từng dòng
        raw_lines = [MULTI_SPACE_RE.sub(" ", line).strip() for line in normalized.split("\n")]
        valid_lines = [line for line in raw_lines if line]
        normalized = "\n".join(valid_lines)

        if uppercase_all:
            return normalized.upper()
        elif capitalize_each_word:
            formatted_lines = []
            for line in valid_lines:
                formatted_lines.append(" ".join([w[0].upper() + w[1:] if w else "" for w in line.split(" ")]))
            return "\n".join(formatted_lines)
        elif capitalize_first_letter:
            for idx, ch in enumerate(normalized):
                if ch.isalpha():
                    return normalized[:idx] + ch.upper() + normalized[idx + 1:]
            return normalized

        return normalized

    @staticmethod
    def _format_chunk_lines(
        chunk_words: List[Word],
        max_lines: int,
        compact_joining: bool,
        max_chars_per_line: Optional[int] = None,
    ) -> str:
        """Định dạng các từ thành chuỗi văn bản có xuống dòng \\n theo dấu chấm câu, CPL và cân bằng 2 dòng."""
        if not chunk_words:
            return ""
        joiner = "" if compact_joining else " "
        if max_lines <= 1 or len(chunk_words) <= 2:
            return joiner.join(w.word.strip() for w in chunk_words)

        # 1. Ưu tiên ngắt dòng ngay sau dấu kết thúc câu (. ? !) hoặc ngắt mệnh đề mạnh
        lines: List[List[str]] = [[]]
        for idx, w in enumerate(chunk_words):
            lines[-1].append(w.word.strip())
            is_sentence_end = bool(SENTENCE_END_RE.search(w.word.rstrip()))
            is_not_last = (idx < len(chunk_words) - 1)
            if is_sentence_end and is_not_last and len(lines) < max_lines:
                lines.append([])

        if len(lines) > 1:
            return "\n".join(joiner.join(line_words) for line_words in lines if line_words)

        # 2. Nếu câu dài vượt CPL hoặc >= 8 từ, bẻ đôi cân đối cho phụ đề 2 dòng chuẩn truyền hình (đáy rộng nhẹ)
        full_text = joiner.join(w.word.strip() for w in chunk_words)
        need_wrap = (len(chunk_words) >= 8) or (max_chars_per_line is not None and len(full_text) > max_chars_per_line)
        if need_wrap and max_lines >= 2:
            toks = [w.word.strip() for w in chunk_words]
            best_split = len(toks) // 2
            best_score = float("inf")
            for k in range(1, len(toks)):
                l1 = joiner.join(toks[:k])
                l2 = joiner.join(toks[k:])
                n1, n2 = len(l1), len(l2)
                score = float(abs(n1 - n2))
                # Chuẩn Netflix/BBC: hơi ưu tiên dòng dưới dài hơn hoặc bằng dòng trên (kim tự tháp)
                if n1 <= n2:
                    score -= 2.0
                if max_chars_per_line is not None and max(n1, n2) > max_chars_per_line:
                    score += 80.0 * (max(n1, n2) - max_chars_per_line)
                if CLAUSE_BREAK_RE.search(toks[k - 1]):
                    score -= 12.0
                if STRIP_NON_WORD_RE.sub('', toks[k - 1]).lower() in NO_BREAK_AFTER:
                    score += 25.0
                if score < best_score:
                    best_score = score
                    best_split = k
            line1 = joiner.join(toks[:best_split])
            line2 = joiner.join(toks[best_split:])
            return f"{line1}\n{line2}"

        return full_text

    @staticmethod
    def _is_true_sentence_end(word: Word) -> bool:
        return is_sentence_end_token(word.word)

    @staticmethod
    def _calculate_chunk_loss(
        words: List[Word],
        i: int,
        j: int,
        max_words: int,
        acoustic_pause_indices: set[int],
        envelope: Optional[AcousticEnvelope],
        use_punctuation: bool,
        gap_median: float,
        gap_std: float,
        prefix_char_lens: List[int],
        prefix_sent_end: List[int],
        sent_end_flags: List[bool],
        clause_flags: List[bool],
        clean_words: List[str],
        max_chars_total: Optional[int] = None,
        max_cps: float = 21.0,
        min_duration_sec: float = 0.120,
        max_duration_sec: Optional[float] = None,
    ) -> float:
        """
        Chi phí của khối words[i:j] trong quy hoạch động (càng thấp càng tốt).
        Mọi thuộc tính theo từ được tính sẵn 1 lần (prefix sums, cờ dấu câu) nên mỗi lần gọi là O(1).
        """
        word_count = j - i
        if word_count < 1:
            return float('inf')

        # 1. Trần số từ: chỉ cho vượt 1 từ nếu từ đó kết câu hoặc kết vế (không đẩy dấu phẩy/chấm sang khối sau)
        last_w = words[j - 1]
        has_sentence_end = sent_end_flags[j - 1]
        has_clause_break = clause_flags[j - 1]
        if word_count > max_words and not (word_count == max_words + 1 and (has_sentence_end or has_clause_break)):
            return float('inf')

        total_chars = (prefix_char_lens[j] - prefix_char_lens[i]) + (word_count - 1)
        if max_chars_total is not None and word_count > 1 and total_chars > max_chars_total:
            return float('inf')

        is_last_in_sequence = (j == len(words))
        next_w = words[j] if not is_last_in_sequence else None

        clean_last = clean_words[j - 1]
        # Chữ mang dấu câu tự đóng vế ("đẹp hơn.", "set it up.") nên được đứng cuối dù nằm trong danh sách cấm ngắt
        if not is_last_in_sequence and clean_last in NO_BREAK_AFTER and not (has_sentence_end or clause_flags[j - 1]):
            return 5000.0  # Phạt cực nặng nếu ngắt sau mạo từ / giới từ kết nối

        # Không để dấu kết câu nằm giữa khối
        if use_punctuation and prefix_sent_end[j - 1] - prefix_sent_end[i] > 0:
            return float('inf')

        # Chữ mang dấu đóng vế câu nó thuộc về: không mở khối mới ngay trước nó khi chữ trước chưa kết vế
        # ("nhìn nó rất là | ảo, nhưng thật tế..." / "app nó chỉnh | sửa,"). Phạt nặng thay vì cấm hẳn
        # để DP luôn còn đường đi.
        if use_punctuation and i > 0 and (sent_end_flags[i] or clause_flags[i]) \
                and not (sent_end_flags[i - 1] or clause_flags[i - 1]):
            return 5000.0

        # Không kéo 1 từ đầu của vế B bám vào cuối khối A sau dấu phẩy/chấm ("... rất là ảo, nhưng | thực tế...")
        if use_punctuation and word_count >= 2 and (sent_end_flags[j - 2] or clause_flags[j - 2]) \
                and not (sent_end_flags[j - 1] or clause_flags[j - 1]):
            return 5000.0

        total_cost = 0.0

        # 2. Thành tố 1: Chi phí Độ dài Hình học
        if max_words <= 7:
            target_len = 2.2
            dev = float(word_count) - target_len
            total_cost += 0.8 * (dev ** 2)
        else:
            target_len = max(4.0, min(float(max_words), float(max_words) * 0.65))
            dev = float(word_count) - target_len
            total_cost += 1.25 * (dev ** 2)

        # 3. Thành tố 2: Chi phí Dấu câu & Mệnh đề Mở đầu (Punctuation & Hook Hierarchy)

        if use_punctuation:
            if has_sentence_end:
                total_cost -= 120.0  # Thưởng lớn cho điểm kết câu hoàn chỉnh
            elif has_clause_break:
                total_cost -= 45.0  # Thưởng cho dấu ngắt mệnh đề tự nhiên
                # Nhận diện Câu Chào / Hook mở đầu (2-4 từ đầu chuỗi hoặc sau dấu chấm)
                prev_is_sentence_end = (i == 0) or sent_end_flags[i - 1]
                if prev_is_sentence_end and word_count <= 4:
                    total_cost -= 65.0  # Thưởng bổ sung cho câu chào/hook tách khối riêng
                if next_w and next_w.word and next_w.word.strip() and next_w.word.strip()[0].isupper():
                    total_cost -= 25.0  # Thưởng nếu từ tiếp theo viết hoa
            else:
                total_cost += 15.0  # Phạt nhẹ nếu ngắt lửng lơ không dấu câu

        # 4. Thành tố 3: Chi phí m Học & Khoảng Lặng (Acoustic Valley & Cadence)
        if next_w is not None:
            gap = max(0.0, next_w.start - last_w.end)
            global_split_idx = j - 1
            if global_split_idx in acoustic_pause_indices:
                total_cost -= 55.0  # Thưởng ngắt tại nhịp thở tự nhiên
            if gap >= 0.350:
                total_cost -= min(90.0, gap * 150.0)  # Thưởng tỷ lệ thuận với khoảng lặng
            elif gap < 0.035 and not (has_sentence_end or has_clause_break):
                total_cost += 45.0  # Phạt nặng chém ngang dòng âm thanh liên tục

            # [Z-SCORE CADENCE REWARD]: Khuyến khích cắt tại nhịp thở tự nhiên của riêng Speaker này
            z_score = (gap - gap_median) / gap_std
            if z_score > 0.5:
                total_cost -= min(60.0, z_score * 12.0)

            if envelope is not None:
                valley_ratio = AcousticAligner.get_valley_energy_ratio(last_w.end, next_w.start, envelope)
                if valley_ratio <= 1.5:
                    total_cost -= 25.0  # Thưởng đáy sóng âm năng lượng thấp
                elif valley_ratio >= 4.0:
                    total_cost += 30.0  # Phạt ngắt giữa đỉnh âm lượng cao

        # 5. Thành tố 4: Chi phí Tốc độ đọc thị giác O(1) Prefix Query (Zero-Loop CPS) & Thời lượng
        chunk_dur = max(0.120, last_w.end - words[i].start)
        cps = total_chars / chunk_dur
        if cps > max_cps:
            total_cost += 3.0 * ((cps - max_cps) ** 2)
        elif cps < 4.0 and chunk_dur > 3.0:
            total_cost += 15.0
        if max_duration_sec is not None and word_count > 1 and chunk_dur > max_duration_sec:
            if chunk_dur > max_duration_sec * 1.25:
                return float('inf')
            total_cost += 400.0 * (chunk_dur - max_duration_sec)
        if chunk_dur < min_duration_sec and not has_sentence_end and not is_last_in_sequence:
            total_cost += 25.0

        # 6. Thành tố 5: Đánh giá Khối Ngắn Tự Nhiên (Natural Short-Phrase Evaluator)
        # Thay vì trừng phạt mù quáng, kiểm tra xem từ đơn / cụm 2 từ có rơi vào thung lũng âm học hoặc dấu câu không
        if word_count == 1:
            gap_after = (next_w.start - last_w.end) if next_w else 1.0
            is_acoustic_cut = (j - 1) in acoustic_pause_indices or gap_after >= 0.160
            # Phía trước cũng phải là ranh giới tự nhiên: chỉ có khoảng lặng phía sau thì đó là chữ cuối của cụm trước
            # bị tách rời (người nói ngập ngừng giữa "chỉnh ... sửa"), không phải câu 1 chữ đứng riêng
            gap_before = (words[i].start - words[i - 1].end) if i > 0 else 1.0
            left_pause = i > 0 and ((i - 1) in acoustic_pause_indices or gap_before >= 0.160)
            left_natural = i == 0 or sent_end_flags[i - 1] or clause_flags[i - 1] or left_pause
            # Chỉ có bằng chứng âm học (không dấu, không phải thán từ) thì phải đo được lặng thật CẢ HAI phía: chữ đầu
            # chuỗi (vd khi Hybrid DP chẻ phụ 1 khối) không biết phía trước nên không tính ("Thêm | filter vào đây")
            lexical = (clean_last in VALID_STANDALONE_WORDS) or has_sentence_end or has_clause_break
            is_standalone = (left_natural and lexical) or (left_pause and is_acoustic_cut)
            if is_standalone:
                total_cost -= 40.0  # Thưởng cho thán từ, câu gọi ngắn đứng riêng
            else:
                total_cost += 250.0  # Chỉ phạt vừa phải nếu bị ngắt vô căn cứ giữa mạch nói
        elif word_count == 2:
            gap_after = (next_w.start - last_w.end) if next_w else 1.0
            is_acoustic_cut = (j - 1) in acoustic_pause_indices or gap_after >= 0.150
            if has_sentence_end or has_clause_break or is_acoustic_cut:
                total_cost -= 30.0  # Thưởng cho cụm 2 từ có điểm ngắt tự nhiên

        return total_cost

    @staticmethod
    def _optimal_partition_dag(
        words: List[Word],
        max_words: int,
        acoustic_pause_indices: set[int],
        envelope: Optional[AcousticEnvelope],
        use_punctuation: bool,
        gap_median: float = 0.100,
        gap_std: float = 0.050,
        max_chars_total: Optional[int] = None,
        max_cps: float = 21.0,
        min_duration_sec: float = 0.120,
        max_duration_sec: Optional[float] = None,
    ) -> List[List[Word]]:
        """
        [Knuth-Plass Dynamic Programming DAG Chunker]:
        Tìm đường đi ngắn nhất toàn cục qua Đồ thị Có Hướng Không Chu Trình, đảm bảo tối ưu toán học.
        """
        num_words = len(words)
        if num_words == 0:
            return []

        # Tính sẵn thuộc tính từng từ 1 lần: DP gọi hàm chi phí O(N·max_words) lần
        sent_end_flags = [ChunkBuilder._is_true_sentence_end(w) for w in words]
        clause_flags = [is_clause_break_token(w.word) for w in words]

        # Vẫn chạy DP khi khối ngắn hơn max_words nếu bên trong có điểm ngắt âm học hoặc dấu câu,
        # để giữ được các câu ngắn 1-3 từ (câu chào, thán từ) thành khối riêng
        has_internal_splits = any(
            k in acoustic_pause_indices or sent_end_flags[k] or clause_flags[k]
            for k in range(num_words - 1)
        )
        total_raw_chars = sum(len(w.word.strip()) for w in words) + max(0, num_words - 1)
        exceeds_chars = max_chars_total is not None and total_raw_chars > max_chars_total
        exceeds_dur = max_duration_sec is not None and (words[-1].end - words[0].start) > max_duration_sec
        if num_words <= max_words and not has_internal_splits and not exceeds_chars and not exceeds_dur:
            return [words]

        dp = [float('inf')] * (num_words + 1)
        parent = [-1] * (num_words + 1)
        dp[0] = 0.0

        prefix_char_lens = [0] * (num_words + 1)
        prefix_sent_end = [0] * (num_words + 1)
        for idx, w in enumerate(words):
            prefix_char_lens[idx + 1] = prefix_char_lens[idx] + len(w.word.strip())
            prefix_sent_end[idx + 1] = prefix_sent_end[idx] + sent_end_flags[idx]
        clean_words = [STRIP_NON_WORD_RE.sub('', w.word).lower() for w in words]

        max_window = max_words + 2
        for j in range(1, num_words + 1):
            min_i = max(0, j - max_window)
            for i in range(j - 1, min_i - 1, -1):
                cost = ChunkBuilder._calculate_chunk_loss(
                    words=words,
                    i=i,
                    j=j,
                    max_words=max_words,
                    acoustic_pause_indices=acoustic_pause_indices,
                    envelope=envelope,
                    use_punctuation=use_punctuation,
                    gap_median=gap_median,
                    gap_std=gap_std,
                    prefix_char_lens=prefix_char_lens,
                    prefix_sent_end=prefix_sent_end,
                    sent_end_flags=sent_end_flags,
                    clause_flags=clause_flags,
                    clean_words=clean_words,
                    max_chars_total=max_chars_total,
                    max_cps=max_cps,
                    min_duration_sec=min_duration_sec,
                    max_duration_sec=max_duration_sec,
                )
                if dp[i] + cost < dp[j]:
                    dp[j] = dp[i] + cost
                    parent[j] = i

        # Truy vết ngược (Backtracking)
        chunks: List[List[Word]] = []
        curr = num_words
        while curr > 0:
            prev = parent[curr]
            if prev < 0:
                # Fallback an toàn nếu xảy ra ngắt quãng đồ thị ngoài dự kiến
                chunks.insert(0, words[:curr])
                break
            chunks.insert(0, words[prev:curr])
            curr = prev

        return [c for c in chunks if c]

    def _heal_orphan_chunks(self, chunks: List[dict], max_words: int) -> List[dict]:
        """
        [Universal Dual-Word Healer & Word Re-balancer - Defense-in-Depth]:
        Hàn gắn mồ côi có chọn lọc; tôn trọng tuyệt đối các câu chào, mệnh đề và thán từ do DAG sinh ra.
        """
        if len(chunks) < 2:
            return chunks

        # Shorts/TikTok keeps intentional 1-3 word rhythm from the DAG.
        if max_words <= 7:
            return chunks

        def tokens_of(chunk: dict) -> List[str]:
            # CJK không có dấu cách: đếm theo word của Whisper, không thì cả khối bị coi là 1 "từ" mồ côi
            if chunk.get(_COMPACT_KEY):
                return [w.word.strip() for w in chunk["words"]]
            return chunk["text"].strip().split()

        healed: List[dict] = []
        for curr in chunks:
            curr_text = curr["text"].strip()
            curr_tokens = tokens_of(curr)
            if len(curr_tokens) > 2 or not healed:
                healed.append(curr)
                continue

            prev = healed[-1]
            prev_text = prev["text"].strip()
            prev_tokens = tokens_of(prev)
            gap = curr["start"] - prev["end"]

            # Không hàn vào câu trước đã kết thúc; giữ câu chào/thán từ/cụm ngắn có nhịp nghỉ rõ (>= 120ms).
            # Khối ngắn tự mang dấu câu ("sửa," / "ảo,") mà câu trước chưa kết vế thì là đuôi vế câu trước bị tách:
            # chỉ giữ riêng khi người nói ngừng thật lâu, trước đây dấu câu này lại được coi là "cố ý" nên mồ côi mãi
            prev_last = prev_tokens[-1] if prev_tokens else ""
            curr_last = curr_tokens[-1] if curr_tokens else ""
            prev_closed = is_sentence_end_token(prev_last) or is_clause_break_token(prev_last)
            curr_punct = is_clause_break_token(curr_last) or is_sentence_end_token(curr_last)
            if curr_punct and not prev_closed:
                is_intentional_short_block = gap >= TAIL_SPLIT_MIN_PAUSE_SEC
            else:
                is_intentional_short_block = (
                    is_sentence_end_token(prev_last)
                    or curr_punct
                    or STRIP_NON_WORD_RE.sub('', curr_tokens[0]).lower() in VALID_STANDALONE_WORDS
                    or gap >= 0.120
                )
            if is_intentional_short_block:
                healed.append(curr)
                continue

            joiner = "" if curr.get(_COMPACT_KEY) else " "
            is_tail = curr_punct and not prev_closed
            # Từ bị rớt đuôi khi nói liền mạch: nối vào khối trước
            if len(prev_tokens) + len(curr_tokens) <= max_words + 2 and gap < (TAIL_SPLIT_MIN_PAUSE_SEC if is_tail else 0.120):
                prev["text"] = f"{prev['text']}{joiner}{curr['text']}".strip()
                prev["end"] = curr["end"]
                prev["words"] = prev["words"] + curr["words"]
                continue

            # Khối trước dài: chuyển 1-2 từ cuối của nó sang khối mồ côi cho cân. Không làm với đuôi vế câu có dấu:
            # chuyển chữ của câu trước sang đuôi đó là đi ngược hướng ("rất | là ảo,")
            if len(prev_tokens) >= 6 and gap <= 0.400 and not curr.get(_COMPACT_KEY) and not is_tail and not prev_closed:
                shift_count = max(1, min(2, len(prev_tokens) // 2))
                prev["text"] = " ".join(prev_tokens[:-shift_count])
                curr["text"] = " ".join(prev_tokens[-shift_count:] + curr_tokens)
                if len(prev["words"]) == len(prev_tokens):
                    curr["words"] = prev["words"][-shift_count:] + curr["words"]
                    prev["words"] = prev["words"][:-shift_count]
            healed.append(curr)

        return healed

    def build(
        self,
        segments: Iterable[TranscriptionSegment],
        max_words: int,
        max_lines: int,
        language: str | None,
        mode: str,
        time_offset: float,
        min_pause_duration: float = 0.0,
        energy_drop_ratio: float = 0.70,
        use_punctuation_break: bool = True,
        capitalize_first_letter: bool = False,
        capitalize_each_word: bool = False,
        uppercase_all: bool = False,
        timestamp_offset_start: float = 0.0,
        timestamp_offset_end: float = 0.0,
        audio_source: Any = None,
        max_chars_per_line: Optional[int] = None,
        max_cps: float = 21.0,
        min_duration_sec: float = 0.120,
        max_duration_sec: Optional[float] = None,
        min_gap_sec: float = 0.005,
        is_forced_aligned: bool = False,
    ) -> Iterable[dict]:
        limit = max(1, int(max_words or 1))
        is_single_word_mode = (limit == 1)
        user_pause_sec = float(min_pause_duration or 0.0)

        norm_lang = (language or "").strip().lower()
        is_cjk_env = any(norm_lang.startswith(p) for p in ("zh", "ja", "ko"))

        # Tối ưu hóa: Tái sử dụng AcousticEnvelope từ LRU cache dùng chung (không cấp phát bản sao float32)
        envelope = None
        if isinstance(audio_source, AcousticEnvelope):
            envelope = audio_source
        elif isinstance(audio_source, (str, bytes, os.PathLike)):
            from src.audio import media_io
            envelope = media_io.get_envelope(audio_source)
        elif audio_source is not None:
            raw_samples = AcousticAligner.load_audio_samples(audio_source)
            if raw_samples is not None:
                envelope = AcousticAligner.create_envelope(raw_samples)
                del raw_samples

        raw_chunks = []

        for segment in segments:
            seg_text = unicodedata.normalize("NFC", segment.text.strip())
            # Nơi lọc ảo giác duy nhất của pipeline. TextSanitizer đã tự bảo vệ câu thật:
            # regex phải khớp NGUYÊN câu, còn bộ dò lặp chỉ bắt vòng lặp dài (>= 5 lần), không bắt "No no no!"
            if not seg_text:
                continue
            if TextSanitizer.is_hallucination(seg_text):
                if len(seg_text.split()) < HALLUCINATION_MAX_TOKENS_FOR_DROP:
                    continue
                logger.warning(f"[CHUNK] Segment dài {len(seg_text.split())} từ bị cổng ảo giác bắt; "
                               f"vẫn giữ để không mất nội dung: {seg_text[:60]}...")

            compact_joining = is_cjk_env or _looks_like_cjk_text(seg_text)
            joiner = "" if compact_joining else " "
            raw_whisper_words = segment.words if getattr(segment, "words", None) is not None else []

            words = self._reconcile_missing_words(
                segment_text=seg_text,
                words=raw_whisper_words,
                seg_start=segment.start,
                seg_end=segment.end,
                compact_joining=compact_joining
            )

            if is_forced_aligned and not compact_joining and len(raw_whisper_words) == len(words):
                # Mốc từ đã được MMS Forced Alignment căn chuẩn (~15-25ms): giữ nguyên 100%,
                # chỉ đảm bảo đơn điệu tối thiểu, không chạy _dedupe_stutter_words hay snap_words_to_valleys.
                snapped_words: List[Word] = []
                for w in words:
                    ws = float(w.start)
                    if snapped_words and ws < snapped_words[-1].end:
                        ws = snapped_words[-1].end
                    we = max(ws + 0.02, float(w.end))
                    snapped_words.append(Word(start=ws, end=we, word=w.word))
            else:
                words = self._dedupe_stutter_words(words)
                if not words:
                    continue

                # Căn chỉnh sóng âm học O(1) qua Envelope kết hợp Trục X và Trục Y
                snapped_words = AcousticAligner.snap_words_to_valleys(words, envelope)
            adaptive_pause = AcousticAligner.compute_adaptive_speech_cadence(
                snapped_words, user_pause_sec=user_pause_sec
            )
            acoustic_pauses = AcousticAligner.detect_acoustic_pause_indices(
                snapped_words, envelope, adaptive_pause_duration=adaptive_pause, energy_drop_ratio=energy_drop_ratio
            )

            if is_single_word_mode:
                # Tách từng từ đơn lẻ 1:1 theo đúng mốc gốc (MMS/DTW) — không qua DAG cân bằng hay gộp mồ côi
                sub_chunks = [[w] for w in snapped_words]
            else:
                g_median, g_std = AcousticAligner.gap_statistics(snapped_words)

                max_chars_total = (max_chars_per_line * max_lines) if max_chars_per_line else None
                # Phân đoạn tối ưu toàn cục qua Động cơ Quy hoạch động Knuth-Plass DAG
                sub_chunks = self._optimal_partition_dag(
                    words=snapped_words,
                    max_words=limit,
                    acoustic_pause_indices=acoustic_pauses,
                    envelope=envelope,
                    use_punctuation=use_punctuation_break,
                    gap_median=g_median,
                    gap_std=g_std,
                    max_chars_total=max_chars_total,
                    max_cps=max_cps,
                    min_duration_sec=min_duration_sec,
                    max_duration_sec=max_duration_sec,
                )

            min_word_span = 0.02 if is_single_word_mode else 0.05
            for chunk_words in sub_chunks:
                if not chunk_words:
                    continue

                raw_start = max(0.0, chunk_words[0].start + time_offset + timestamp_offset_start)
                raw_end = max(raw_start + min_word_span, chunk_words[-1].end + time_offset + timestamp_offset_end)

                text_content = self._format_chunk_lines(
                    chunk_words=chunk_words,
                    max_lines=max_lines,
                    compact_joining=compact_joining,
                    max_chars_per_line=max_chars_per_line,
                )
                prev_text = raw_chunks[-1]["text"].rstrip() if raw_chunks else ""
                prev_last_tok = prev_text.split()[-1] if prev_text.split() else ""
                norm_text = self._normalize_chunk_text(
                    text_content,
                    preserve_punctuation=use_punctuation_break,
                    compact_joining=compact_joining,
                    capitalize_first_letter=capitalize_first_letter,
                    capitalize_each_word=capitalize_each_word,
                    uppercase_all=uppercase_all,
                    starts_sentence=not prev_text or is_sentence_end_token(prev_last_tok),
                )

                if norm_text:
                    raw_chunks.append({
                        "start": raw_start,
                        "end": raw_end,
                        "text": norm_text,
                        "words": list(chunk_words),
                        _COMPACT_KEY: compact_joining,
                    })

        # Quét dọn dẹp hàn gắn mồ côi thông minh có chọn lọc
        final_chunks = raw_chunks if is_single_word_mode else self._heal_orphan_chunks(raw_chunks, max_words=limit)

        SAFE_GAP_SEC = 0.0 if is_single_word_mode else max(0.005, float(min_gap_sec))
        MIN_DURATION = 0.020 if is_single_word_mode else max(0.080, float(min_duration_sec))
        MAX_READABLE_CPS = max(10.0, float(max_cps))  # Chuẩn tốc độ đọc quốc tế Netflix/BBC

        for idx in range(len(final_chunks)):
            curr = final_chunks[idx]
            has_next = (idx < len(final_chunks) - 1)
            nxt_start = final_chunks[idx + 1]["start"] if has_next else (curr["end"] + 1.0)

            # Chốt chặn tốc độ đọc CPS Guard: bỏ qua khi chia 1 từ/khối để giữ sát 100% mốc phát âm MMS
            if not is_single_word_mode:
                char_len = len(curr["text"].strip())
                cur_dur = max(0.05, curr["end"] - curr["start"])
                current_cps = char_len / cur_dur

                if current_cps > MAX_READABLE_CPS:
                    target_dur = char_len / MAX_READABLE_CPS
                    # Không được mở rộng thời gian tràn qua khoảng ngắt VAD (>= 120ms)
                    natural_gap = nxt_start - curr["end"]
                    available_end = (curr["end"] + 0.100) if natural_gap >= 0.120 else (nxt_start - SAFE_GAP_SEC)
                    max_extension = curr["start"] + target_dur
                    curr["end"] = max(curr["end"], min(available_end, max_extension))

            if has_next:
                nxt = final_chunks[idx + 1]
                if curr["end"] > nxt["start"] - SAFE_GAP_SEC:
                    if (nxt["start"] - SAFE_GAP_SEC - curr["start"]) >= MIN_DURATION:
                        curr["end"] = max(curr["start"] + MIN_DURATION, nxt["start"] - SAFE_GAP_SEC)
                    else:
                        nxt["start"] = curr["end"] + SAFE_GAP_SEC
                        if nxt["end"] <= nxt["start"]:
                            nxt["end"] = nxt["start"] + MIN_DURATION

        for chunk in final_chunks:
            chunk.pop(_COMPACT_KEY, None)
            yield chunk

# >>> fast-anything: src.processors.chunk_builder.ChunkBuilder._optimal_partition_dag >>>
# Uses the verified Rust port. FAST_ANYTHING_DISABLE=1 runs the Python above instead.
# Undo with:  fast-anything disable src.processors.chunk_builder.ChunkBuilder._optimal_partition_dag
def _fast_anything_load():
    import os, sys
    if os.environ.get("FAST_ANYTHING_DISABLE"):
        return None
    here = os.path.dirname(os.path.abspath(__file__))
    # src/_native: bản chạy từ source, overlay app/src của gói cập nhật patch, và _MEIPASS của bản đóng gói.
    # .fast/lib: nơi fast-anything dựng thư viện trên máy dev.
    candidates = [os.path.normpath(os.path.join(here, "..", "_native"))]
    if getattr(sys, "_MEIPASS", ""):
        candidates.append(os.path.join(sys._MEIPASS, "src", "_native"))
    candidates.append(os.path.normpath(os.path.join(here, "../../.fast/lib")))
    for lib in candidates:
        if lib in sys.path or not os.path.isdir(lib):
            continue
        sys.path.append(lib)
        try:
            from fa_src_processors_chunk_builder_chunkbuilder__optimal_partition_dag import _optimal_partition_dag
        except ImportError:
            continue
        return _optimal_partition_dag
    return None
_FAST_ANYTHING_RUST = _fast_anything_load()
del _fast_anything_load
if _FAST_ANYTHING_RUST is not None:
    # Bản Rust chỉ phủ nhánh envelope=None; nhánh acoustic (đo thung lũng RMS bằng numpy) giữ ở Python.
    ChunkBuilder._optimal_partition_dag_py = staticmethod(ChunkBuilder._optimal_partition_dag)

    def _fast_anything_dispatch(*args, **kwargs):
        envelope = kwargs.get("envelope", args[3] if len(args) > 3 else None)
        if envelope is None:
            return _FAST_ANYTHING_RUST(*args, **kwargs)
        return ChunkBuilder._optimal_partition_dag_py(*args, **kwargs)

    ChunkBuilder._optimal_partition_dag = staticmethod(_fast_anything_dispatch)
    del _fast_anything_dispatch
# <<< fast-anything: src.processors.chunk_builder.ChunkBuilder._optimal_partition_dag <<<
