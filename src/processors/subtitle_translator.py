# -*- coding: utf-8 -*-
"""
Dịch phụ đề bằng LLM, giữ nguyên số câu (mỗi câu gốc = đúng một câu dịch) nên mốc thời gian không phải tính lại.
"""
from __future__ import annotations

import math
import re
import threading
from dataclasses import dataclass, field
from typing import Callable, List, Optional

from src.processors.text_sanitizer import TextSanitizer

BATCH_SIZE = 20     # Giữ batch chuẩn cho câu hoàn chỉnh / sửa chính tả; mảnh vụn ngắn tự hạ xuống 6 dòng để chống trượt số dòng
SENTENCE_WINDOW_SIZE = 24  # Số mảnh tối đa trong 1 cửa sổ gom câu (khớp tự nhiên ngữ cảnh 1 đoạn ngắn)
CONTEXT_LINES = 2   # Câu liền trước gửi kèm để hiểu câu bị ngắt giữa chừng (không dịch lại)

TARGET_LANGUAGES = (
    ("en", "Tiếng Anh"), ("vi", "Tiếng Việt"), ("zh", "Tiếng Trung"), ("ja", "Tiếng Nhật"), ("ko", "Tiếng Hàn"),
    ("fr", "Tiếng Pháp"), ("de", "Tiếng Đức"), ("es", "Tiếng Tây Ban Nha"), ("th", "Tiếng Thái"),
)

BUILTIN_TRANSLATION_STYLES = (
    ("natural", "Tự nhiên (Lời nói)", "Tự nhiên như lời nói hằng ngày, trôi chảy, dễ nghe."),
    ("formal", "Trang trọng / Lịch sự", "Trang trọng, lịch sự, dùng từ chuẩn mực phù hợp thuyết trình hoặc tài liệu."),
    ("concise", "Ngắn gọn (TikTok / Reels)", "Ngắn gọn, súc tích, ưu tiên câu ngắn dễ đọc nhanh trên màn hình dọc."),
    ("humorous", "Hài hước / Bắt trend", "Trẻ trung, dí dỏm, tự nhiên kiểu mạng xã hội nhưng không làm sai nghĩa gốc."),
    ("educational", "Giảng dạy / Lớp học", "Rõ ràng, sư phạm, giữ nguyên thuật ngữ hoặc từ tiếng Anh đang được giảng giải."),
)


def resolve_translation_style(style_id: str | None, custom_styles: Optional[List[dict]] = None) -> tuple[str, str, str]:
    """Trả về (id, tên, chỉ dẫn) của phong cách dịch; không khớp thì về mặc định 'natural'."""
    key = (style_id or "").strip()
    for sid, label, instruction in BUILTIN_TRANSLATION_STYLES:
        if sid == key:
            return sid, label, instruction
    for item in (custom_styles or []):
        if isinstance(item, dict) and str(item.get("id", "")).strip() == key:
            name = str(item.get("name", "")).strip()
            instr = str(item.get("instruction", "")).strip()
            if name and instr:
                return key, name, instr
    return BUILTIN_TRANSLATION_STYLES[0]


def target_language(code: str) -> tuple[str, str]:
    """(mã, tên) ngôn ngữ đích; mã lạ (sửa tay tệp cài đặt) thì về ngôn ngữ đầu danh sách."""
    return next((item for item in TARGET_LANGUAGES if item[0] == code), TARGET_LANGUAGES[0])


_LINE_RE = re.compile(r"^\s*\**(\d+)\s*[.):、]\**\s*(.+?)\s*$")
_ECHOED_NUM_RE = re.compile(r"^\s*\d+\s*[.):、]\s*")
_VI_SPECIFIC_RE = re.compile(r"[ăâđêôơưĂÂĐÊÔƠƯáàảãạắằẳẵặấầẩẫậéèẻẽẹếềểễệíìỉĩịóòỏõọốồổỗộớờởỡợúùủũụứừửữựýỳỷỹỵ]")
_HAS_ALPHA_RE = re.compile(r"[A-Za-zÀ-ỹ]")
_HAS_CJK_KO_RE = re.compile(r"[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]")


class TranslationCancelled(Exception):
    is_cancellation = True


@dataclass
class TranslationResult:
    texts: List[str]
    # Chỉ số câu model không trả về dù đã hỏi lại: giữ chữ gốc để không mất câu
    failed: List[int] = field(default_factory=list)


@dataclass
class SentenceTranslateResult:
    # Danh sách cue đã gộp câu, dịch trọn vẹn và chia lại theo nhịp ngôn ngữ đích
    cues: List[dict] = field(default_factory=list)  # {"start_ms", "end_ms", "start", "end", "text"}
    failed_spans: List[tuple[int, int]] = field(default_factory=list)


def build_translation_system_prompt(language: str, style_instruction: str = "") -> str:
    """Prompt hệ thống bất biến cho toàn phiên dịch: giữ cố định ở đầu ngữ cảnh để tái sử dụng KV prefix cache."""
    style_note = (style_instruction or "").strip() or "tự nhiên như lời nói."
    return "\n".join([
        f"Bạn là người dịch phụ đề chuyên nghiệp sang {language}.",
        f"- Phong cách dịch: {style_note}",
        f"- BẮT BUỘC dịch toàn bộ sang {language}; tuyệt đối KHÔNG chép lại hay giữ nguyên câu ngôn ngữ gốc.",
        "- Trả về đúng số dòng, mỗi dòng dạng 'số. bản dịch', không thêm lời dẫn hay giải thích.",
        "- Chỉ viết số thứ tự một lần ở đầu dòng, KHÔNG lặp lại số thứ tự vào nội dung câu.",
        "- Không gộp, không tách, không bỏ câu nào, kể cả câu cụt vì câu sau nói tiếp.",
        f"- Chỉ giữ nguyên tên riêng hoặc thuật ngữ đang được giảng nghĩa nằm trong câu {language}.",
    ])


def build_spellcheck_system_prompt() -> str:
    """Prompt hệ thống bất biến cho sửa chính tả: tối ưu KV prefix cache giữa các cụm."""
    return "\n".join([
        "Bạn là biên tập viên sửa chính tả phụ đề chuyên nghiệp.",
        "- Sửa lỗi chính tả, dấu thanh, lỗi đánh máy và dấu câu cho từng dòng.",
        "- Trả về đúng số dòng, mỗi dòng dạng 'số. câu đã sửa', không thêm lời dẫn hay giải thích.",
        "- Chỉ viết số thứ tự một lần ở đầu dòng, KHÔNG lặp lại số thứ tự vào nội dung câu.",
        "- Giữ nguyên ngôn ngữ gốc, nghĩa gốc và văn phong nói (tuyệt đối KHÔNG dịch sang ngôn ngữ khác).",
        "- Không gộp, không tách, không bỏ câu nào; câu nào đã đúng chính tả thì giữ nguyên nội dung câu đó.",
    ])


def _build_prompt(
    lines: List[str],
    context: List[str],
    language: str,
    style_instruction: str = "",
    *,
    include_rules: bool = True,
) -> str:
    parts: List[str] = []
    if include_rules:
        style_note = (style_instruction or "").strip() or "tự nhiên như lời nói."
        parts.extend([
            f"Dịch {len(lines)} câu phụ đề sau sang {language}.",
            f"- Phong cách dịch: {style_note}",
            f"- BẮT BUỘC dịch sang {language}; tuyệt đối KHÔNG chép lại câu gốc.",
            "- Trả về đúng số dòng, mỗi dòng dạng 'số. bản dịch', không thêm lời dẫn hay giải thích.",
            "- Không gộp, không tách, không bỏ câu nào, kể cả câu cụt vì câu sau nói tiếp.",
            f"- Chỉ giữ nguyên tên riêng hoặc thuật ngữ chuyên ngành nằm trong câu {language}.",
        ])
    if context:
        parts.append("\nCâu ngay trước (chỉ để hiểu ngữ cảnh, KHÔNG dịch):\n" + "\n".join(context))
    parts.append(("\n" if parts else "") + "Cần dịch:\n" + "\n".join(f"{i}. {line}" for i, line in enumerate(lines, 1)))
    return "\n".join(parts)


def _is_same_text(a: str, b: str) -> bool:
    return " ".join((a or "").split()).lower() == " ".join((b or "").split()).lower()


def _looks_untranslated(src: str, cand: str, lang_code: str) -> bool:
    """Phát hiện model nhỏ nhại lại tiếng gốc thay vì dịch (để bỏ qua bản nhại hoặc hỏi lại)."""
    if not cand or not src:
        return False
    code = (lang_code or "").strip().lower()
    src_words = src.split()
    cand_tokens = [t.strip(".,!?;:\"'()[]{}-") for t in cand.split() if t.strip(".,!?;:\"'()[]{}-")]
    if code and code != "vi" and len(src_words) >= 2 and cand_tokens:
        vi_tokens = sum(1 for t in cand_tokens if _VI_SPECIFIC_RE.search(t))
        if (vi_tokens >= 3 and vi_tokens * 2 > len(cand_tokens)) or (
            len(cand_tokens) >= 2 and vi_tokens == len(cand_tokens)
        ):
            return True
    if code in ("ja", "zh", "ko") and _HAS_ALPHA_RE.search(cand) and not _HAS_CJK_KO_RE.search(cand):
        # Câu dịch sang Nhật/Trung/Hàn khi câu nguồn >= 2 từ phải có chữ đích (tránh trả nguyên chữ Latin gốc)
        if len(src_words) >= 2:
            return True
    if _is_same_text(src, cand) and len(src_words) >= 2:
        if code in ("ja", "zh", "ko") and not _HAS_CJK_KO_RE.search(src):
            return True
        if code != "vi" and _VI_SPECIFIC_RE.search(src):
            return True
        if not code and len(src_words) >= 3:
            return True
    return False


def _parse_reply(
    reply: str,
    count: int,
    source_lines: Optional[List[str]] = None,
    lang_code: str = "",
) -> dict[int, str]:
    """Lấy các dòng 'n. chữ' hợp lệ; ưu tiên bản đã dịch thay vì dòng model nhại lại nguyên văn ở đầu."""
    found: dict[int, str] = {}
    found_is_echo: dict[int, bool] = {}
    for line in (reply or "").splitlines():
        match = _LINE_RE.match(line)
        if not match or not (1 <= int(match.group(1)) <= count):
            continue
        idx = int(match.group(1)) - 1
        cand = match.group(2)
        src = source_lines[idx] if (source_lines and 0 <= idx < len(source_lines)) else ""
        is_echo = bool(src) and (_is_same_text(src, cand) or _looks_untranslated(src, cand, lang_code))
        if idx not in found or (found_is_echo.get(idx, False) and not is_echo):
            found[idx] = cand
            found_is_echo[idx] = is_echo
    return found


def _keep_two_lines(source: str, translated: str) -> str:
    """Câu gốc hiển thị 2 dòng thì ngắt bản dịch ở khoảng trắng gần giữa nhất."""
    if "\n" not in source.strip():
        return translated
    spaces = [m.start() for m in re.finditer(" ", translated)]
    if not spaces:
        return translated
    cut = min(spaces, key=lambda p: abs(p - len(translated) / 2))
    return f"{translated[:cut]}\n{translated[cut + 1:]}"


def _build_spellcheck_prompt(lines: List[str], context: List[str], *, include_rules: bool = True) -> str:
    parts: List[str] = []
    if include_rules:
        parts.extend([
            f"Sửa lỗi chính tả, dấu thanh, lỗi đánh máy và dấu câu cho {len(lines)} câu phụ đề sau.",
            "- Trả về đúng số dòng, mỗi dòng dạng 'số. câu đã sửa', không thêm lời dẫn hay giải thích.",
            "- Chỉ viết số thứ tự một lần ở đầu dòng, KHÔNG lặp lại số thứ tự vào nội dung câu.",
            "- Giữ nguyên ngôn ngữ gốc, nghĩa gốc và văn phong nói (tuyệt đối KHÔNG dịch sang ngôn ngữ khác).",
            "- Không gộp, không tách, không bỏ câu nào; câu nào đã đúng chính tả thì giữ nguyên nội dung câu đó.",
        ])
    if context:
        parts.append("\nCâu ngay trước (chỉ để hiểu ngữ cảnh, KHÔNG sửa lại):\n" + "\n".join(context))
    parts.append(("\n" if parts else "") + "Cần kiểm tra chính tả:\n" + "\n".join(f"{i}. {line}" for i, line in enumerate(lines, 1)))
    return "\n".join(parts)


_END_SENT_PUNCT = (".", "?", "!", "。", "？", "！")


def _has_line_shift(batch_lines: List[str], parsed: dict[int, str]) -> bool:
    """Phát hiện model gộp/tách dòng làm số thứ tự bị kéo lệch (kể cả khi tổng số dòng vẫn khớp)."""
    n = len(batch_lines)
    if n < 2 or not parsed:
        return False
    # 1. Trả về ít dòng hơn và chỉ có dải liên tục 0..K-1 (rớt phần đuôi)
    if len(parsed) < n and n >= 4 and set(parsed.keys()) == set(range(len(parsed))):
        return True
    # 2. Dấu kết câu ở nguồn nằm ở k nhưng trong bản trả lời lại nhảy sang k-1 hoặc k+1
    for k in range(n):
        src_k_end = batch_lines[k].rstrip().endswith(_END_SENT_PUNCT)
        if not src_k_end or parsed.get(k, "").rstrip().endswith(_END_SENT_PUNCT):
            continue
        for nb in (k - 1, k + 1):
            if 0 <= nb < n and not batch_lines[nb].rstrip().endswith(_END_SENT_PUNCT):
                if parsed.get(nb, "").rstrip().endswith(_END_SENT_PUNCT):
                    return True
    return False


def _run_line_batches(
    texts: List[str],
    prompt_builder: Callable[[List[str], List[str]], str],
    ask: Callable[[str], str],
    on_progress: Optional[Callable[[int, int], None]] = None,
    cancel_event: Optional[threading.Event] = None,
    empty_error_msg: str = "Model không trả về kết quả nào. Hãy thử model khác trong Cài đặt ▸ Cấu hình AI.",
    *,
    lang_code: str = "",
    reject_untranslated: bool = False,
    batch_size: int = BATCH_SIZE,
) -> TranslationResult:
    """Chạy LLM theo cụm giữ đúng số lượng câu; phát hiện trượt số dòng để chia nhỏ lại, không để lệch mốc."""
    flat = [" ".join(t.split()) for t in texts]
    out = list(texts)
    failed: List[int] = []
    todo = [i for i, t in enumerate(flat) if t]

    def _ask_raw(indices: List[int]) -> tuple[dict[int, str], dict[int, str]]:
        if cancel_event is not None and cancel_event.is_set():
            raise TranslationCancelled()
        first = indices[0]
        context = [t for t in flat[max(0, first - CONTEXT_LINES):first] if t]
        batch_lines = [flat[i] for i in indices]
        try:
            reply = ask(prompt_builder(batch_lines, context))
        except Exception as ex:
            # Hủy giữa lượt làm đứt kết nối tới model: đó là hủy, không phải lỗi
            if cancel_event is not None and cancel_event.is_set():
                raise TranslationCancelled() from ex
            raise
        parsed = _parse_reply(reply, len(indices), source_lines=batch_lines if reject_untranslated else None, lang_code=lang_code)
        res: dict[int, str] = {}
        for k, v in parsed.items():
            src_line = batch_lines[k]
            if reject_untranslated and _looks_untranslated(src_line, v, lang_code):
                continue
            res[indices[k]] = v
        return parsed, res

    def _solve_batch(indices: List[int]) -> dict[int, str]:
        if not indices:
            return {}
        batch_lines = [flat[i] for i in indices]
        parsed_raw, got = _ask_raw(indices)
        if len(indices) >= 2 and _has_line_shift(batch_lines, parsed_raw):
            mid = len(indices) // 2
            merged = _solve_batch(indices[:mid])
            merged.update(_solve_batch(indices[mid:]))
            return merged
        missing = [i for i in indices if not got.get(i)]
        if len(missing) > 1 and len(missing) < len(indices):
            _, retry_got = _ask_raw(missing)
            got.update(retry_got)
            missing = [i for i in missing if not got.get(i)]
        for i in list(missing):
            _, single_got = _ask_raw([i])
            if single_got.get(i):
                got[i] = single_got[i]
        # Nếu câu trước nuốt/lặp gần giống câu sau (trong khi câu gốc khác nhau) -> hỏi tách riêng từng câu
        if reject_untranslated and len(indices) >= 2:
            for idx_pos in range(1, len(indices)):
                prev_i, cur_i = indices[idx_pos - 1], indices[idx_pos]
                src_p_w = set(flat[prev_i].lower().split())
                src_c_w = set(flat[cur_i].lower().split())
                if not src_p_w or not src_c_w:
                    continue
                if len(src_p_w & src_c_w) * 2 >= min(len(src_p_w), len(src_c_w)) and flat[prev_i].lower() == flat[cur_i].lower():
                    continue
                p_txt = (got.get(prev_i) or "").rstrip(" .,!?;:。？！").lower()
                c_txt = (got.get(cur_i) or "").strip(" .,!?;:。？！").lower()
                if not p_txt or not c_txt:
                    continue
                pw = set(p_txt.split())
                cw = set(c_txt.split())
                min_w = min(len(pw), len(cw))
                high_overlap = (min_w >= 4 and len(pw & cw) * 3 >= min_w * 2 and len(src_p_w & src_c_w) * 2 < min(len(src_p_w), len(src_c_w)))
                if (len(c_txt) >= 6 and (p_txt == c_txt or p_txt.endswith(c_txt))) or high_overlap:
                    fix_targets = [indices[j] for j in range(max(0, idx_pos - 2), idx_pos + 1)]
                    for fix_i in fix_targets:
                        _, single_fix = _ask_raw([fix_i])
                        if single_fix.get(fix_i):
                            got[fix_i] = single_fix[fix_i]
        return got

    step_bs = max(1, int(batch_size or BATCH_SIZE))
    for start in range(0, len(todo), step_bs):
        batch = todo[start:start + step_bs]
        got = _solve_batch(batch)
        for i in batch:
            text = got.get(i)
            if text:
                if not _ECHOED_NUM_RE.match(flat[i]):
                    while _ECHOED_NUM_RE.match(text):
                        stripped = _ECHOED_NUM_RE.sub("", text, count=1).strip()
                        if not stripped:
                            break
                        text = stripped
                if reject_untranslated:
                    text = _dedupe_repeated_sentences(text)
                out[i] = TextSanitizer.normalize_cjk_punctuation(_keep_two_lines(texts[i], text))
            else:
                failed.append(i)
        if on_progress:
            on_progress(min(start + step_bs, len(todo)), len(todo))
    if cancel_event is not None and cancel_event.is_set():
        raise TranslationCancelled()
    if todo and len(failed) == len(todo):
        raise RuntimeError(empty_error_msg)
    return TranslationResult(out, failed)


def translate_texts(
    texts: List[str],
    language: str,
    ask: Callable[[str], str],
    on_progress: Optional[Callable[[int, int], None]] = None,
    cancel_event: Optional[threading.Event] = None,
    style_instruction: str = "",
    *,
    include_rules: bool = True,
    lang_code: str = "",
) -> TranslationResult:
    """`ask(prompt) -> trả lời`. Câu thiếu trong cụm được hỏi lại; vẫn thiếu thì giữ chữ gốc và báo."""
    non_empty_wc = [len(t.split()) for t in texts if t and t.strip()]
    avg_wc = (sum(non_empty_wc) / len(non_empty_wc)) if non_empty_wc else 10.0
    # Mảnh phụ đề cắt vụn (<= 6 từ/dòng) dễ bị model nhỏ gộp/trượt số dòng -> hạ cỡ batch còn 6 để giữ khít 1-1
    eff_batch = 6 if avg_wc <= 6.5 else BATCH_SIZE
    return _run_line_batches(
        texts,
        lambda lines, ctx: _build_prompt(
            lines, ctx, language, style_instruction=style_instruction, include_rules=include_rules
        ),
        ask,
        on_progress=on_progress,
        cancel_event=cancel_event,
        empty_error_msg="Model không trả về câu dịch nào. Hãy thử model khác trong Cài đặt ▸ Cấu hình AI.",
        lang_code=lang_code,
        reject_untranslated=True,
        batch_size=eff_batch,
    )


def spellcheck_texts(
    texts: List[str],
    ask: Callable[[str], str],
    on_progress: Optional[Callable[[int, int], None]] = None,
    cancel_event: Optional[threading.Event] = None,
    *,
    include_rules: bool = True,
) -> TranslationResult:
    """Sửa chính tả từng câu bằng LLM nhưng giữ nguyên ngôn ngữ gốc, số dòng và mốc thời gian."""
    return _run_line_batches(
        texts,
        lambda lines, ctx: _build_spellcheck_prompt(lines, ctx, include_rules=include_rules),
        ask,
        on_progress=on_progress,
        cancel_event=cancel_event,
        empty_error_msg="Model không trả về câu sửa chính tả nào. Hãy thử model khác trong Cài đặt ▸ Cấu hình AI.",
    )


# ---------------------------------------------------------------------------
# Dịch theo câu trọn vẹn -> chia lại theo nhịp ngôn ngữ đích (cho Track mới / SRT)
# ---------------------------------------------------------------------------
_SPAN_LINE_RE = re.compile(
    r"^\s*(?:\[\**\s*(\d+)(?:\s*[-–~]\s*(\d+))?\s*\**\]|\**\s*(\d+)(?:\s*[-–~]\s*(\d+))?\s*\**\s*[.):、:])\s*(.+?)\s*$"
)
_SENT_SPLIT_RE = re.compile(r"(?<!\d)(?<=[.?!])\s+|(?<=[。？！])\s*|(?<=\d[?!。？！])\s*")
_THOUSAND_GAP_RE = re.compile(r"(\d+)\.\s+(?=\d{3}\b)")
_ORDINAL_OR_NUM_RE = re.compile(r"^\d+\.?$")
_JA_PARTICLES = frozenset("はがをにでともへのや")


def _dedupe_repeated_sentences(text: str) -> str:
    """Chống model nhỏ lặp lại y hệt một câu hoặc một vế dài nhiều lần liên tiếp (tổng quát mọi ngôn ngữ)."""
    cleaned = " ".join((text or "").split())
    if len(cleaned) < 28:
        return cleaned
    parts = [p.strip() for p in _SENT_SPLIT_RE.split(cleaned) if p.strip()]
    if len(parts) >= 2:
        deduped: List[str] = []
        for p in parts:
            norm_p = re.sub(r"\s+", " ", p).strip().lower()
            if deduped and len(norm_p) >= 16 and re.sub(r"\s+", " ", deduped[-1]).strip().lower() == norm_p:
                continue
            deduped.append(p)
        if len(deduped) < len(parts):
            return " ".join(deduped)
    # Trường hợp lặp nguyên cả chuỗi không có dấu chấm ở giữa
    words = cleaned.split()
    if len(words) >= 8 and len(words) % 2 == 0:
        half = len(words) // 2
        if " ".join(words[:half]).lower() == " ".join(words[half:]).lower():
            return " ".join(words[:half])
    return cleaned


def build_sentence_translation_system_prompt(language: str, style_instruction: str = "") -> str:
    """Prompt hệ thống cho chế độ gom câu trọn vẹn + dịch tự nhiên theo ngữ pháp ngôn ngữ đích."""
    style_note = (style_instruction or "").strip() or "tự nhiên như lời nói."
    return "\n".join([
        f"Bạn là người dịch phụ đề chuyên nghiệp sang {language}.",
        f"- Phong cách dịch: {style_note}",
        "- Đầu vào gồm các mảnh phụ đề đánh số 1..N (nhiều mảnh liên tiếp ghép thành 1 câu hoàn chỉnh).",
        f"- Hãy gom các mảnh thuộc cùng một câu trọn vẹn rồi dịch nguyên câu sang {language} cho tự nhiên, đúng trật tự ngữ pháp {language}.",
        "- Mỗi câu dịch xuất đúng 1 dòng dạng: 'a-b. bản dịch' (hoặc 'a. bản dịch' nếu chỉ gồm 1 mảnh), KHÔNG lặp lại số thứ tự bên trong câu dịch.",
        "- Các khoảng số phải nối tiếp liên tục từ 1 đến hết, không bỏ sót và không chồng chéo; không thêm lời dẫn hay giải thích.",
    ])


def _build_span_user_prompt(lines: List[str], prev_ctx: List[str], next_ctx: List[str], *,
                            include_rules: bool = False, language: str = "", style_instruction: str = "") -> str:
    parts: List[str] = []
    if include_rules and language:
        parts.append(build_sentence_translation_system_prompt(language, style_instruction))
    if prev_ctx:
        parts.append("Câu ngay trước (chỉ để hiểu ngữ cảnh, KHÔNG dịch):\n" + "\n".join(prev_ctx))
    if next_ctx:
        parts.append("Mảnh ngay sau (chỉ để tham khảo ngữ cảnh, KHÔNG dịch):\n" + "\n".join(next_ctx))
    parts.append(f"Gom câu trọn vẹn (1..{len(lines)}) — Cần dịch:\n" + "\n".join(f"{i}. {line}" for i, line in enumerate(lines, 1)))
    return "\n\n".join(parts)


def _parse_span_reply(reply: str, count: int) -> List[tuple[int, int, str]]:
    """Phân tích các dòng 'a-b. bản dịch' (0-based inclusive), bảo đảm tăng dần và không chồng chéo."""
    raw: List[tuple[int, int, str]] = []
    for line in (reply or "").splitlines():
        m = _SPAN_LINE_RE.match(line)
        if not m:
            continue
        s_str = m.group(1) or m.group(3)
        e_str = m.group(2) or m.group(4) or s_str
        txt = m.group(5).strip()
        if not s_str or not txt:
            continue
        s1, e1 = int(s_str), int(e_str)
        if s1 > e1:
            s1, e1 = e1, s1
        if s1 < 1 or e1 > count:
            continue
        while _ECHOED_NUM_RE.match(txt):
            stripped = _ECHOED_NUM_RE.sub("", txt, count=1).strip()
            if not stripped:
                break
            txt = stripped
        raw.append((s1 - 1, e1 - 1, txt))

    raw.sort(key=lambda item: (item[0], item[1]))
    cleaned: List[tuple[int, int, str]] = []
    cursor = 0
    for s0, e0, txt in raw:
        if e0 < cursor:
            continue
        if s0 < cursor:
            s0 = cursor
        if s0 <= e0:
            cleaned.append((s0, e0, txt))
            cursor = e0 + 1
    return cleaned


_SOV_REORDER_CODES = {"ja", "zh", "ko", "de"}


def _extract_source_display_profile(source_rechunk_config: Optional[dict]) -> dict:
    """Chuẩn hóa thông số hiển thị & ngắt nhịp mà người dùng đã cấu hình cho ngôn ngữ gốc."""
    cfg = source_rechunk_config if isinstance(source_rechunk_config, dict) else {}
    mode = str(cfg.get("mode", "smart") or "smart").strip().lower()
    raw_cpl = cfg.get("llm_max_chars_per_line") if mode == "llm" else cfg.get("max_chars_per_line")
    raw_lines = cfg.get("llm_max_lines") if mode == "llm" else cfg.get("max_lines")
    src_cpl = int(raw_cpl or cfg.get("max_chars_per_line") or 42)
    if src_cpl <= 0:
        src_cpl = 42
    src_cpl = max(12, src_cpl)
    src_lines = max(1, min(3, int(raw_lines or cfg.get("max_lines") or 2)))
    raw_max_dur = float(cfg.get("max_duration_sec", 6.0) or 6.0)
    src_max_dur_ms = max(2500, int(round(raw_max_dur * 1000)))
    raw_min_dur = float(cfg.get("min_duration_sec", 0.9) or 0.9)
    src_min_dur_ms = max(700, min(1100, int(round(raw_min_dur * 1000)))) if raw_min_dur >= 0.7 else 900
    hard_gap_ms = max(180, int(cfg.get("hard_gap_ms", 350) or 350))
    short_merge_gap_ms = max(0, int(cfg.get("short_merge_gap_ms", 220) or 220))
    raw_mw = cfg.get("llm_max_words") if mode == "llm" else cfg.get("max_words")
    src_max_words = max(2, int(raw_mw or 14))
    return {
        "has_custom": bool(source_rechunk_config),
        "src_cpl": src_cpl,
        "src_lines": src_lines,
        "src_max_dur_ms": src_max_dur_ms,
        "src_min_dur_ms": src_min_dur_ms,
        "hard_gap_ms": hard_gap_ms,
        "short_merge_gap_ms": short_merge_gap_ms,
        "src_max_words": src_max_words,
    }


def _lang_split_profile(lang_code: str) -> tuple[bool, int, int, int, int]:
    """(is_cjk_compact, line_cpl, max_cue_chars, min_cue_chars, min_dur_ms)."""
    code = (lang_code or "").strip().lower()
    if code in ("ja", "zh"):
        return True, 18, 34, 6, 900
    if code == "ko":
        return False, 22, 44, 8, 900
    return False, 38, 76, 10, 900


def _resolved_target_split_profile(
    lang_code: str,
    source_rechunk_config: Optional[dict] = None,
) -> tuple[bool, int, int, int, int, int, int]:
    """Tính hồ sơ tách cue đích; nếu có `source_rechunk_config` thì kế thừa gu CPL/số dòng/thời lượng gốc."""
    is_cjk, line_cpl, max_cue_chars, min_cue_chars, min_dur_ms = _lang_split_profile(lang_code)
    max_lines = 2
    max_span_ms = 6500
    if not isinstance(source_rechunk_config, dict) or not source_rechunk_config:
        return is_cjk, line_cpl, max_cue_chars, min_cue_chars, min_dur_ms, max_lines, max_span_ms

    sp = _extract_source_display_profile(source_rechunk_config)
    code = (lang_code or "").strip().lower()
    src_cpl = sp["src_cpl"]
    max_lines = sp["src_lines"]
    if code in ("ja", "zh"):
        line_cpl = max(8, round(src_cpl * 18 / 42))
    elif code == "ko":
        line_cpl = max(10, round(src_cpl * 22 / 42))
    else:
        line_cpl = max(14, src_cpl)
    if max_lines <= 1:
        max_cue_chars = line_cpl
    else:
        pad = 2 if is_cjk else 0
        max_cue_chars = max(line_cpl, line_cpl * max_lines - pad)
    min_cue_chars = max(4 if is_cjk else 6, min(min_cue_chars, line_cpl // 2))
    min_dur_ms = sp["src_min_dur_ms"]
    max_span_ms = max(2500, sp["src_max_dur_ms"])
    return is_cjk, line_cpl, max_cue_chars, min_cue_chars, min_dur_ms, max_lines, max_span_ms


def _cjk_split_score(text: str, pos: int, target: int) -> float:
    """Chấm điểm vị trí cắt câu CJK gần `target`: ưu tiên dấu câu rồi tới sau trợ từ Nhật, tránh cắt giữa số/ASCII."""
    if pos <= 0 or pos >= len(text):
        return float("inf")
    left, right = text[pos - 1], text[pos]
    # Cấm cắt giữa chữ số hoặc chữ cái Latin liên tiếp (vd '2500' hoặc 'AI')
    if (left.isdigit() and right.isdigit()) or (left.isascii() and left.isalnum() and right.isascii() and right.isalnum()):
        return float("inf")
    # Tránh cắt ngay trước dấu câu hoặc ký hiệu đóng
    if right in "。？！、，.,?!:;：；）」』】)]%":
        return float("inf")
    dist = abs(pos - target)
    if left in "。？！.?!":
        return dist - 100.0
    if left in "、，,;；:：":
        return dist - 40.0
    if left in _JA_PARTICLES:
        return dist - 12.0
    if left.isspace():
        return dist - 8.0
    return float(dist)


def _space_split_score(words: List[str], k: int) -> float:
    """Chấm điểm vị trí cắt ở khoảng trắng (tổng quát mọi ngôn ngữ): ưu tiên dấu phẩy, tránh để từ quá ngắn/con số mồ côi ở rìa."""
    l1 = " ".join(words[:k])
    l2 = " ".join(words[k:])
    sc = float(abs(len(l1) - len(l2)))
    left_tok = words[k - 1]
    right_tok = words[k]
    if left_tok.endswith((",", ";", ":", ".", "?", "!", "—")):
        sc -= 18.0
    bare_l = left_tok.strip(".,!?;:\"'()[]{}-")
    bare_r = right_tok.strip(".,!?;:\"'()[]{}-")
    if bare_l and _ORDINAL_OR_NUM_RE.match(bare_l):
        sc += 24.0
    elif bare_l and not left_tok.endswith((",", ";", ":", ".", "?", "!")):
        # Tránh bỏ rơi mạo từ / giới từ / định từ ngắn sát mép cắt (vd 'am', 'in', 'the', '한', '네')
        if (bare_l.isascii() and len(bare_l) <= 3) or (not bare_l.isascii() and len(bare_l) <= 1):
            sc += 16.0
    if bare_r and not bare_r.isascii() and len(bare_r) <= 1 and not bare_r.isdigit():
        # Tránh tách danh từ phụ thuộc / hậu tố 1 ký tự sang đầu mảnh sau (vd '때', '수', '것')
        sc += 14.0
    return sc


def _wrap_cue_lines(text: str, line_cpl: int, is_cjk: bool, max_lines: int = 2) -> str:
    txt = text.strip()
    if not txt or "\n" in txt or max_lines <= 1 or len(txt) <= line_cpl:
        return txt
    if is_cjk:
        target = len(txt) // 2
        best_pos = None
        best_sc = float("inf")
        lo = max(2, int(len(txt) * 0.28))
        hi = min(len(txt) - 2, int(len(txt) * 0.72) + 1)
        for pos in range(lo, hi):
            sc = _cjk_split_score(txt, pos, target)
            if sc < best_sc:
                best_sc = sc
                best_pos = pos
        if best_pos is None:
            return txt
        l1 = txt[:best_pos].strip()
        l2 = txt[best_pos:].strip()
        return f"{l1}\n{l2}" if (l1 and l2) else txt
    words = txt.split()
    if len(words) <= 1:
        return txt
    best_k = min(range(1, len(words)), key=lambda idx_k: _space_split_score(words, idx_k))
    return " ".join(words[:best_k]) + "\n" + " ".join(words[best_k:])


def split_translated_sentence(
    text: str,
    lang_code: str,
    span_ms: int,
    *,
    source_rechunk_config: Optional[dict] = None,
) -> List[str]:
    """Chia một câu dịch hoàn chỉnh thành 1 hoặc nhiều khối phụ đề tự nhiên theo chuẩn ngôn ngữ đích & gu gốc."""
    is_cjk, line_cpl, max_cue_chars, min_cue_chars, min_dur_ms, max_lines, max_span_ms = (
        _resolved_target_split_profile(lang_code, source_rechunk_config)
    )
    cleaned = _THOUSAND_GAP_RE.sub(r"\1.", " ".join((text or "").split()))
    if is_cjk:
        cleaned = TextSanitizer.normalize_cjk_punctuation(cleaned)
    if not cleaned:
        return []

    max_cues = max(1, int(span_ms) // min_dur_ms)
    if max_cues <= 1 or (len(cleaned) <= max_cue_chars and span_ms <= max_span_ms):
        return [_wrap_cue_lines(cleaned, line_cpl, is_cjk, max_lines)]

    # 1. Tách sơ bộ ở dấu kết thúc câu bên trong nếu có nhiều câu
    raw_pieces = [p.strip() for p in _SENT_SPLIT_RE.split(cleaned) if p.strip()]
    merged_pieces: List[str] = []
    for p in raw_pieces:
        if merged_pieces and len(p) < min_cue_chars:
            joiner = "" if is_cjk else " "
            merged_pieces[-1] = merged_pieces[-1] + joiner + p
        else:
            merged_pieces.append(p)
    if not merged_pieces:
        merged_pieces = [cleaned]

    # 2. Nếu tổng thời gian dài (> 6.5s) hoặc mảnh dài quá max_cue_chars -> chia tiếp đến đạt ngưỡng đọc
    def _split_piece(piece: str, budget_cues: int) -> List[str]:
        if budget_cues <= 1 or len(piece) <= max_cue_chars:
            return [piece]
        if is_cjk:
            target = len(piece) // 2
            lo = max(min_cue_chars, int(len(piece) * 0.30))
            hi = min(len(piece) - min_cue_chars, int(len(piece) * 0.70)) + 1
            best_pos, best_sc = None, float("inf")
            for pos in range(lo, max(lo, hi)):
                sc = _cjk_split_score(piece, pos, target)
                if sc < best_sc:
                    best_sc, best_pos = sc, pos
            if best_pos is None:
                return [piece]
            left_p, right_p = piece[:best_pos].strip(), piece[best_pos:].strip()
        else:
            words = piece.split()
            if len(words) < 4:
                return [piece]
            best_k, best_sc = None, float("inf")
            for k in range(2, len(words) - 1):
                l1 = " ".join(words[:k])
                l2 = " ".join(words[k:])
                if len(l1) < min_cue_chars or len(l2) < min_cue_chars:
                    continue
                sc = _space_split_score(words, k)
                if sc < best_sc:
                    best_sc, best_k = sc, k
            if best_k is None:
                return [piece]
            left_p, right_p = " ".join(words[:best_k]), " ".join(words[best_k:])
        if not left_p or not right_p:
            return [piece]
        left_budget = max(1, round(budget_cues * len(left_p) / max(1, len(piece))))
        right_budget = max(1, budget_cues - left_budget)
        return _split_piece(left_p, left_budget) + _split_piece(right_p, right_budget)

    desired_total = min(max_cues, max(len(merged_pieces), math.ceil(len(cleaned) / max_cue_chars)))
    final_pieces: List[str] = []
    for p in merged_pieces:
        b = max(1, round(desired_total * len(p) / max(1, len(cleaned))))
        final_pieces.extend(_split_piece(p, b))
    # Giới hạn không vượt max_cues và tránh mảnh quá ngắn chớp nhoáng (< min_cue_chars hoặc ước lượng < 650ms)
    joiner = "" if is_cjk else " "
    total_w = max(1, sum(len(re.sub(r"\s+", "", x)) for x in final_pieces))
    while len(final_pieces) >= 2:
        too_many = len(final_pieces) > max_cues
        tiny_idx = next(
            (
                idx_p for idx_p, xp in enumerate(final_pieces)
                if len(xp) < min_cue_chars
                or (span_ms * len(re.sub(r"\s+", "", xp)) / total_w) < 650
            ),
            None,
        )
        if not too_many and tiny_idx is None:
            break
        if tiny_idx is not None:
            if tiny_idx == 0:
                idx_min = 0
            elif tiny_idx == len(final_pieces) - 1:
                idx_min = len(final_pieces) - 2
            else:
                idx_min = tiny_idx - 1 if len(final_pieces[tiny_idx - 1]) <= len(final_pieces[tiny_idx + 1]) else tiny_idx
        else:
            idx_min = min(range(len(final_pieces) - 1), key=lambda k: len(final_pieces[k]) + len(final_pieces[k + 1]))
        final_pieces[idx_min:idx_min + 2] = [final_pieces[idx_min] + joiner + final_pieces[idx_min + 1]]

    return [_wrap_cue_lines(p, line_cpl, is_cjk, max_lines) for p in final_pieces if p.strip()]


def distribute_span_timings(
    pieces: List[str],
    start_ms: int,
    end_ms: int,
    span_cues: Optional[List[tuple[int, int, str]]] = None,
) -> List[dict]:
    """Phân bổ mốc thời gian theo trọng số độ dài chữ (ưu tiên neo vào khe lặng thật trong `span_cues` nếu có)."""
    from src.core.types import SubtitleBlock

    s0 = max(0, int(start_ms))
    e0 = max(s0 + 200, int(end_ms))
    clean = [p for p in pieces if p and p.strip()]
    if not clean:
        return []
    internal_gaps: List[tuple[int, int]] = []
    if span_cues and len(span_cues) >= 2:
        for idx_g in range(len(span_cues) - 1):
            g_start = int(span_cues[idx_g][1])
            g_end = int(span_cues[idx_g + 1][0])
            if g_end - g_start >= 120 and s0 + 120 <= g_start and g_end <= e0 - 120:
                internal_gaps.append((g_start, g_end))
    weights = [max(1, len(re.sub(r"\s+", "", p))) for p in clean]
    total_w = sum(weights)
    total_ms = e0 - s0
    out: List[dict] = []
    cur_s = s0
    acc_w = 0
    for idx, (txt, w) in enumerate(zip(clean, weights)):
        acc_w += w
        next_s_override: Optional[int] = None
        if idx == len(clean) - 1:
            cur_e = e0
        else:
            remain = len(clean) - 1 - idx
            prop_e = s0 + int(round(total_ms * (acc_w / total_w)))
            min_e = cur_s + 120
            max_e = e0 - remain * 120
            cur_e = max(min_e, min(max_e, prop_e))
            if internal_gaps:
                tol = max(350, int(total_ms * 0.16))
                best_gap = min(
                    internal_gaps,
                    key=lambda g: abs(((g[0] + g[1]) // 2) - prop_e),
                )
                mid_g = (best_gap[0] + best_gap[1]) // 2
                if abs(mid_g - prop_e) <= tol and min_e <= best_gap[0] and best_gap[1] <= max_e + 120:
                    cur_e = max(min_e, min(max_e, best_gap[0]))
                    next_s_override = max(cur_e + 40, min(e0 - remain * 120, best_gap[1]))
        out.append({
            "start_ms": cur_s,
            "end_ms": max(cur_s + 80, cur_e),
            "start": SubtitleBlock.ms_to_srt_time(cur_s),
            "end": SubtitleBlock.ms_to_srt_time(max(cur_s + 80, cur_e)),
            "text": txt,
        })
        cur_s = next_s_override if next_s_override is not None else out[-1]["end_ms"]
    return out


def _choose_sentence_window_end(cues: List[tuple[int, int, str]], start: int) -> int:
    """Chọn điểm cuối cửa sổ gần SENTENCE_WINDOW_SIZE, ưu tiên dấu kết câu hoặc khoảng lặng >= 250ms."""
    n = len(cues)
    target = start + SENTENCE_WINDOW_SIZE
    if target >= n:
        return n
    lo = min(n, start + max(12, SENTENCE_WINDOW_SIZE - 6))
    hi = min(n, start + SENTENCE_WINDOW_SIZE + 6)
    best_cut = target
    best_score = -1.0
    for cut in range(lo, hi + 1):
        txt = cues[cut - 1][2].rstrip()
        gap = (cues[cut][0] - cues[cut - 1][1]) if cut < n else 1000
        score = -abs(cut - target) * 2.0
        if txt.endswith((".", "?", "!", "。", "？", "！")):
            score += 40.0
        elif txt.endswith((",", ";", "，", "；")):
            score += 10.0
        if gap >= 350:
            score += 30.0
        elif gap >= 180:
            score += 12.0
        if score > best_score:
            best_score = score
            best_cut = cut
    return best_cut


_RANGE_TOKEN_RE = re.compile(r"(\d+)\s*[-–~]\s*(\d+)")


def _deterministic_sentence_groups(
    cues: List[tuple[int, int, str]],
    *,
    hard_gap_ms: int = 350,
    balance_mode: str = "smart_balanced",
    lang_code: str = "",
    source_profile: Optional[dict] = None,
) -> Optional[List[tuple[int, int]]]:
    """Gom ranh giới xác định theo dấu câu, khe lặng gốc và mức độ giữ nhịp gốc của chế độ Điểm ngọt."""
    if not cues:
        return []
    sp = source_profile or _extract_source_display_profile(None)
    code = (lang_code or "").strip().lower()
    is_balanced = (balance_mode != "smart_sentence")
    is_sov = code in _SOV_REORDER_CODES
    keep_dur_ms = max(1800, int(sp["src_max_dur_ms"] * 0.45))
    keep_words = max(6, round(sp["src_max_words"] * 0.6))

    groups: List[tuple[int, int]] = []
    start = 0
    for i, (s, e, txt) in enumerate(cues):
        is_last = (i == len(cues) - 1)
        next_s = cues[i + 1][0] if not is_last else e
        gap = max(0, next_s - e)
        stripped = txt.rstrip()
        has_end_punct = stripped.endswith((".", "?", "!", "。", "？", "！"))
        has_clause_punct = stripped.endswith((",", ";", ":", "，", "；", "："))
        dur_i = max(0, e - s)
        wc_i = len(txt.split())
        span_len = i - start + 1

        # Trong chế độ Điểm ngọt cho ngôn ngữ thuận trật tự (SVO), giữ nguyên các khối vốn đã tách nhịp đẹp ở bản gốc
        keep_svo_rhythm = False
        if is_balanced and not is_sov and not is_last:
            next_dur = max(0, cues[i + 1][1] - cues[i + 1][0])
            next_wc = len(cues[i + 1][2].split())
            if has_clause_punct and (dur_i >= 1500 or wc_i >= 5):
                keep_svo_rhythm = True
            elif (dur_i >= keep_dur_ms or wc_i >= keep_words) and (next_dur >= 1600 or next_wc >= 5):
                keep_svo_rhythm = True

        if span_len >= 6 and not has_end_punct and not keep_svo_rhythm and (is_last or gap < hard_gap_ms):
            return None  # Mảnh không dấu câu & không khe hở kéo dài (>= 6 khối) -> cần LLM tìm ranh giới câu
        if is_last or has_end_punct or gap >= hard_gap_ms or keep_svo_rhythm:
            groups.append((start, i))
            start = i + 1
    return groups


def _enforce_balanced_span_cap(
    groups: List[tuple[int, int]],
    cues: List[tuple[int, int, str]],
    *,
    lang_code: str,
    balance_mode: str,
    source_profile: dict,
) -> List[tuple[int, int]]:
    """Áp trần an toàn cho mỗi cụm gộp ở chế độ Điểm ngọt: vượt trần thì tự tách tại khe nghỉ hoặc dấu phẩy giữa cụm."""
    if balance_mode == "smart_sentence" or not groups:
        return groups
    is_sov = (lang_code or "").strip().lower() in _SOV_REORDER_CODES
    cap_cues = 10 if is_sov else 6
    cap_ms = max(12000, source_profile["src_max_dur_ms"] * 2) if is_sov else max(8000, int(round(source_profile["src_max_dur_ms"] * 1.4)))

    def _split_if_needed(s0: int, e0: int) -> List[tuple[int, int]]:
        span_dur = cues[e0][1] - cues[s0][0]
        if e0 <= s0 or ((e0 - s0 + 1) <= cap_cues and span_dur <= cap_ms):
            return [(s0, e0)]
        mid_ms = (cues[s0][0] + cues[e0][1]) / 2.0
        best_k = (s0 + e0) // 2
        best_sc = -1e9
        for k in range(s0, e0):
            gap_k = max(0, cues[k + 1][0] - cues[k][1])
            cut_ms = (cues[k][1] + cues[k + 1][0]) / 2.0
            punct_bonus = 120.0 if cues[k][2].rstrip().endswith((",", ";", ":", "，", "；", "：")) else 0.0
            sc = punct_bonus + float(gap_k) - abs(cut_ms - mid_ms) / 40.0
            if sc > best_sc:
                best_sc = sc
                best_k = k
        return _split_if_needed(s0, best_k) + _split_if_needed(best_k + 1, e0)

    out: List[tuple[int, int]] = []
    for s0, e0 in groups:
        out.extend(_split_if_needed(s0, e0))
    return out


def _parse_group_ranges(reply: str, count: int) -> List[tuple[int, int]]:
    """Đọc các khoảng 'a-b' (0-based inclusive) phủ kín 0..count-1; tự vá phần thiếu hoặc chồng lấn."""
    raw: List[tuple[int, int]] = []
    for m in _RANGE_TOKEN_RE.finditer(reply or ""):
        s1, e1 = int(m.group(1)), int(m.group(2))
        if s1 > e1:
            s1, e1 = e1, s1
        if e1 < 1 or s1 > count:
            continue
        s0, e0 = max(0, s1 - 1), min(count - 1, e1 - 1)
        raw.append((s0, e0))
    if not raw:
        return [(0, count - 1)] if count <= 6 else [(i, min(count - 1, i + 4)) for i in range(0, count, 5)]
    raw.sort(key=lambda x: (x[0], x[1]))
    out: List[tuple[int, int]] = []
    cursor = 0
    for s0, e0 in raw:
        if e0 < cursor:
            continue
        if s0 > cursor:
            out.append((cursor, s0 - 1))
        s_eff = max(cursor, s0)
        if s_eff <= e0:
            out.append((s_eff, e0))
            cursor = e0 + 1
    if cursor < count:
        out.append((cursor, count - 1))
    return out


def _group_window_with_llm(
    cues: List[tuple[int, int, str]],
    ask_group: Callable[[str, str], str],
    *,
    balance_mode: str = "smart_balanced",
    language: str = "",
    lang_code: str = "",
) -> List[tuple[int, int]]:
    """Dùng LLM chỉ xuất khoảng số 'a-b, c-d' (~15 token, không lặp lại chữ) theo mức giữ nhịp đã chọn."""
    code = (lang_code or "").strip().lower()
    lang_label = language or "ngôn ngữ đích"
    if balance_mode == "smart_sentence":
        sys_g = (
            "Nối các mảnh phụ đề rời rạc thành từng CÂU TRỌN VẸN có đủ chủ ngữ, động từ và kết thúc ý "
            "(không ngắt giữa cụm từ hay cụm thời gian). "
            "Chỉ trả về các khoảng số dạng a-b nối nhau phủ hết 1..N, cách nhau bằng dấu phẩy. Không viết chữ."
        )
    elif code in _SOV_REORDER_CODES:
        sys_g = (
            f"Tìm ĐIỂM NGỌT giữ nhịp phụ đề khi dịch sang {lang_label}: "
            "chỉ gộp các mảnh vụn thuộc CÙNG một mệnh đề/câu hoàn chỉnh để sắp xếp lại ngữ pháp tự nhiên; "
            "KHÔNG gộp hai câu hoặc hai ý độc lập thành khối quá dài. "
            "Chỉ trả về các khoảng số dạng a-b nối nhau phủ hết 1..N, cách nhau bằng dấu phẩy. Không viết chữ."
        )
    else:
        sys_g = (
            f"Tìm ĐIỂM NGỌT giữ nhịp phụ đề gốc khi dịch sang {lang_label}: "
            "ưu tiên giữ tách các đoạn vốn đã đủ ý/có nhịp ngắt; chỉ gộp những mảnh quá ngắn bị chặt dở giữa cụm từ hoặc thiếu chủ-vị. "
            "Chỉ trả về các khoảng số dạng a-b nối nhau phủ hết 1..N, cách nhau bằng dấu phẩy. Không viết chữ."
        )
    user_g = (
        "Ví dụ 1..10 -> câu 1 từ 1 đến 6, câu 2 từ 7 đến 10:\n1-6, 7-10\n\n"
        f"Các mảnh 1..{len(cues)}:\n"
        + "\n".join(f"{i}. {c[2]}" for i, c in enumerate(cues, 1))
        + f"\nCác khoảng (1..{len(cues)}):"
    )
    reply = ask_group(sys_g, user_g)
    return _parse_group_ranges(reply, len(cues))


def translate_sentence_blocks(
    cues: List[tuple[int, int, str]],
    language: str,
    lang_code: str,
    ask: Callable[[str], str],
    on_progress: Optional[Callable[[int, int], None]] = None,
    cancel_event: Optional[threading.Event] = None,
    style_instruction: str = "",
    *,
    include_rules: bool = True,
    ask_group: Optional[Callable[[str, str], str]] = None,
    balance_mode: str = "smart_balanced",
    source_rechunk_config: Optional[dict] = None,
) -> SentenceTranslateResult:
    """Dịch theo ngữ cảnh câu (2 bước an toàn cho cả model nhỏ 2B–4B):
    - `balance_mode="smart_balanced"` (Điểm ngọt): tôn trọng cấu hình chia gốc & khe nghỉ nghệ thuật, chỉ gộp mảnh vụn cần thiết theo cặp ngôn ngữ.
    - `balance_mode="smart_sentence"`: gom thành câu trọn vẹn trước khi dịch rồi chia lại nhịp ngôn ngữ đích.
    """
    norm_cues = [(max(0, int(s)), max(int(s) + 80, int(e)), " ".join((t or "").split())) for s, e, t in cues]
    non_empty = [(i, item) for i, item in enumerate(norm_cues) if item[2]]
    if not non_empty:
        return SentenceTranslateResult()

    sp = _extract_source_display_profile(source_rechunk_config)
    hard_gap_ms = sp["hard_gap_ms"]
    total = len(non_empty)
    items_only = [it for _, it in non_empty]
    det = _deterministic_sentence_groups(
        items_only,
        hard_gap_ms=hard_gap_ms,
        balance_mode=balance_mode,
        lang_code=lang_code,
        source_profile=sp,
    )
    if det is not None:
        all_groups = det
    else:
        group_fn = ask_group if ask_group is not None else (lambda _s, u: ask(f"{_s}\n\n{u}"))
        all_groups = []
        pos = 0
        while pos < total:
            if cancel_event is not None and cancel_event.is_set():
                raise TranslationCancelled()
            end_pos = _choose_sentence_window_end(items_only, pos)
            win_cues = items_only[pos:end_pos]
            win_det = _deterministic_sentence_groups(
                win_cues,
                hard_gap_ms=hard_gap_ms,
                balance_mode=balance_mode,
                lang_code=lang_code,
                source_profile=sp,
            )
            if win_det is not None:
                local_groups = win_det
            else:
                local_groups = _group_window_with_llm(
                    win_cues,
                    group_fn,
                    balance_mode=balance_mode,
                    language=language,
                    lang_code=lang_code,
                )
            for s0, e0 in local_groups:
                all_groups.append((pos + s0, pos + e0))
            pos = end_pos

    all_groups = _enforce_balanced_span_cap(
        all_groups,
        items_only,
        lang_code=lang_code,
        balance_mode=balance_mode,
        source_profile=sp,
    )

    merged_texts = [
        " ".join(items_only[k][2] for k in range(s0, e0 + 1))
        for s0, e0 in all_groups
    ]
    tr_res = translate_texts(
        merged_texts,
        language,
        ask,
        on_progress=on_progress,
        cancel_event=cancel_event,
        style_instruction=style_instruction,
        include_rules=include_rules,
        lang_code=lang_code,
    )

    out_cues: List[dict] = []
    failed_spans: List[tuple[int, int]] = []
    failed_set = set(tr_res.failed)
    for g_idx, ((s0, e0), tr_text) in enumerate(zip(all_groups, tr_res.texts)):
        span_cues = items_only[s0:e0 + 1]
        span_start = span_cues[0][0]
        span_end = max(span_start + 200, span_cues[-1][1])
        pieces = split_translated_sentence(
            tr_text,
            lang_code,
            span_end - span_start,
            source_rechunk_config=source_rechunk_config,
        )
        out_cues.extend(distribute_span_timings(pieces, span_start, span_end, span_cues=span_cues))
        if g_idx in failed_set:
            failed_spans.append((non_empty[s0][0], non_empty[e0][0]))

    if cancel_event is not None and cancel_event.is_set():
        raise TranslationCancelled()
    if non_empty and not out_cues:
        raise RuntimeError("Model không trả về câu dịch nào. Hãy thử model khác trong Cài đặt ▸ Cấu hình AI.")
    return SentenceTranslateResult(out_cues, failed_spans)
