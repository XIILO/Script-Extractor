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

BATCH_SIZE = 20     # Giảm số lượt gọi prompt-eval trên CPU mà vẫn giữ định dạng đánh số ổn định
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
        "- Trả về đúng số dòng, mỗi dòng dạng 'số. bản dịch', không thêm lời dẫn hay giải thích.",
        "- Chỉ viết số thứ tự một lần ở đầu dòng, KHÔNG lặp lại số thứ tự vào nội dung câu.",
        "- Không gộp, không tách, không bỏ câu nào, kể cả câu cụt vì câu sau nói tiếp.",
        f"- Câu đã là {language} thì giữ nguyên nội dung.",
        f"- Bản dịch chỉ dùng {language}; từ đang được giảng nghĩa thì giữ nguyên, phần nghĩa diễn đạt bằng từ khác.",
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
            "- Trả về đúng số dòng, mỗi dòng dạng 'số. bản dịch', không thêm lời dẫn hay giải thích.",
            "- Không gộp, không tách, không bỏ câu nào, kể cả câu cụt vì câu sau nói tiếp.",
            f"- Câu đã là {language} thì chép lại nguyên văn.",
            f"- Bản dịch chỉ dùng {language}; từ đang được giảng nghĩa thì giữ nguyên, phần nghĩa diễn đạt bằng từ khác.",
        ])
    if context:
        parts.append("\nCâu ngay trước (chỉ để hiểu ngữ cảnh, KHÔNG dịch):\n" + "\n".join(context))
    parts.append(("\n" if parts else "") + "Cần dịch:\n" + "\n".join(f"{i}. {line}" for i, line in enumerate(lines, 1)))
    return "\n".join(parts)


def _parse_reply(reply: str, count: int) -> dict[int, str]:
    """Lấy các dòng 'n. chữ' hợp lệ; số trùng thì giữ dòng đầu, số ngoài khoảng thì bỏ."""
    found: dict[int, str] = {}
    for line in (reply or "").splitlines():
        match = _LINE_RE.match(line)
        if match and 1 <= int(match.group(1)) <= count:
            found.setdefault(int(match.group(1)) - 1, match.group(2))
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


def _run_line_batches(
    texts: List[str],
    prompt_builder: Callable[[List[str], List[str]], str],
    ask: Callable[[str], str],
    on_progress: Optional[Callable[[int, int], None]] = None,
    cancel_event: Optional[threading.Event] = None,
    empty_error_msg: str = "Model không trả về kết quả nào. Hãy thử model khác trong Cài đặt ▸ Cấu hình AI.",
) -> TranslationResult:
    """Chạy LLM theo cụm giữ đúng số lượng câu; câu thiếu hỏi lại 1 lần, vẫn thiếu thì giữ nguyên chữ gốc."""
    flat = [" ".join(t.split()) for t in texts]
    out = list(texts)
    failed: List[int] = []
    todo = [i for i, t in enumerate(flat) if t]

    def _ask(indices: List[int]) -> dict[int, str]:
        if cancel_event is not None and cancel_event.is_set():
            raise TranslationCancelled()
        first = indices[0]
        context = [t for t in flat[max(0, first - CONTEXT_LINES):first] if t]
        try:
            reply = ask(prompt_builder([flat[i] for i in indices], context))
        except Exception as ex:
            # Hủy giữa lượt làm đứt kết nối tới model: đó là hủy, không phải lỗi
            if cancel_event is not None and cancel_event.is_set():
                raise TranslationCancelled() from ex
            raise
        return {indices[k]: v for k, v in _parse_reply(reply, len(indices)).items()}

    for start in range(0, len(todo), BATCH_SIZE):
        batch = todo[start:start + BATCH_SIZE]
        got = _ask(batch)
        missing = [i for i in batch if not got.get(i)]
        if len(missing) > 1:
            got.update(_ask(missing))
            missing = [i for i in missing if not got.get(i)]
        for i in batch:
            text = got.get(i) or (_ask([i]).get(i) if i in missing else None)
            if text:
                if not _ECHOED_NUM_RE.match(flat[i]):
                    while _ECHOED_NUM_RE.match(text):
                        stripped = _ECHOED_NUM_RE.sub("", text, count=1).strip()
                        if not stripped:
                            break
                        text = stripped
                out[i] = TextSanitizer.normalize_cjk_punctuation(_keep_two_lines(texts[i], text))
            else:
                failed.append(i)
        if on_progress:
            on_progress(min(start + BATCH_SIZE, len(todo)), len(todo))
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
) -> TranslationResult:
    """`ask(prompt) -> trả lời`. Câu thiếu trong cụm được hỏi lại; vẫn thiếu thì giữ chữ gốc và báo."""
    return _run_line_batches(
        texts,
        lambda lines, ctx: _build_prompt(
            lines, ctx, language, style_instruction=style_instruction, include_rules=include_rules
        ),
        ask,
        on_progress=on_progress,
        cancel_event=cancel_event,
        empty_error_msg="Model không trả về câu dịch nào. Hãy thử model khác trong Cài đặt ▸ Cấu hình AI.",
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
_SENT_SPLIT_RE = re.compile(r"(?<=[.?!。？！])\s*")
_JA_PARTICLES = frozenset("はがをにでともへのや")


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


def _lang_split_profile(lang_code: str) -> tuple[bool, int, int, int, int]:
    """(is_cjk_compact, line_cpl, max_cue_chars, min_cue_chars, min_dur_ms)."""
    code = (lang_code or "").strip().lower()
    if code in ("ja", "zh"):
        return True, 18, 34, 6, 900
    if code == "ko":
        return False, 22, 44, 8, 900
    return False, 38, 76, 10, 900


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


def _wrap_cue_lines(text: str, line_cpl: int, is_cjk: bool) -> str:
    txt = text.strip()
    if not txt or "\n" in txt or len(txt) <= line_cpl:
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
    best_k = max(1, len(words) // 2)
    best_diff = float("inf")
    for k in range(1, len(words)):
        l1 = " ".join(words[:k])
        l2 = " ".join(words[k:])
        diff = abs(len(l1) - len(l2))
        if l1.endswith((",", ";", ":", ".", "?", "!")):
            diff -= 4
        if diff < best_diff:
            best_diff = diff
            best_k = k
    return " ".join(words[:best_k]) + "\n" + " ".join(words[best_k:])


def split_translated_sentence(text: str, lang_code: str, span_ms: int) -> List[str]:
    """Chia một câu dịch hoàn chỉnh thành 1 hoặc nhiều khối phụ đề tự nhiên theo chuẩn ngôn ngữ đích."""
    is_cjk, line_cpl, max_cue_chars, min_cue_chars, min_dur_ms = _lang_split_profile(lang_code)
    cleaned = " ".join((text or "").split())
    if is_cjk:
        cleaned = TextSanitizer.normalize_cjk_punctuation(cleaned)
    if not cleaned:
        return []

    max_cues = max(1, int(span_ms) // min_dur_ms)
    if max_cues <= 1 or (len(cleaned) <= max_cue_chars and span_ms <= 6500):
        return [_wrap_cue_lines(cleaned, line_cpl, is_cjk)]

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
            target_k = len(words) // 2
            best_k, best_sc = None, float("inf")
            for k in range(2, len(words) - 1):
                l1 = " ".join(words[:k])
                l2 = " ".join(words[k:])
                if len(l1) < min_cue_chars or len(l2) < min_cue_chars:
                    continue
                sc = abs(len(l1) - len(l2))
                if l1.endswith((",", ";", ":", ".", "?", "!")):
                    sc -= 10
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
    # Giới hạn không vượt max_cues
    while len(final_pieces) > max_cues and len(final_pieces) >= 2:
        idx_min = min(range(len(final_pieces) - 1), key=lambda k: len(final_pieces[k]) + len(final_pieces[k + 1]))
        joiner = "" if is_cjk else " "
        final_pieces[idx_min:idx_min + 2] = [final_pieces[idx_min] + joiner + final_pieces[idx_min + 1]]

    return [_wrap_cue_lines(p, line_cpl, is_cjk) for p in final_pieces if p.strip()]


def distribute_span_timings(pieces: List[str], start_ms: int, end_ms: int) -> List[dict]:
    """Phân bổ mốc thời gian theo trọng số độ dài chữ nằm gọn trong [start_ms .. end_ms]."""
    from src.core.types import SubtitleBlock

    s0 = max(0, int(start_ms))
    e0 = max(s0 + 200, int(end_ms))
    clean = [p for p in pieces if p and p.strip()]
    if not clean:
        return []
    weights = [max(1, len(re.sub(r"\s+", "", p))) for p in clean]
    total_w = sum(weights)
    total_ms = e0 - s0
    out: List[dict] = []
    cur_s = s0
    acc_w = 0
    for idx, (txt, w) in enumerate(zip(clean, weights)):
        acc_w += w
        if idx == len(clean) - 1:
            cur_e = e0
        else:
            remain = len(clean) - 1 - idx
            prop_e = s0 + int(round(total_ms * (acc_w / total_w)))
            cur_e = max(cur_s + 120, min(e0 - remain * 120, prop_e))
        out.append({
            "start_ms": cur_s,
            "end_ms": max(cur_s + 80, cur_e),
            "start": SubtitleBlock.ms_to_srt_time(cur_s),
            "end": SubtitleBlock.ms_to_srt_time(max(cur_s + 80, cur_e)),
            "text": txt,
        })
        cur_s = out[-1]["end_ms"]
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
) -> SentenceTranslateResult:
    """Dịch theo câu trọn vẹn: gom mảnh -> dịch nguyên câu -> ngắt nhịp theo ngôn ngữ đích -> trải mốc giờ."""
    norm_cues = [(max(0, int(s)), max(int(s) + 80, int(e)), " ".join((t or "").split())) for s, e, t in cues]
    non_empty = [(i, item) for i, item in enumerate(norm_cues) if item[2]]
    if not non_empty:
        return SentenceTranslateResult()

    out_cues: List[dict] = []
    failed_spans: List[tuple[int, int]] = []
    total = len(non_empty)

    def _ask_span(slice_items: List[tuple[int, int, str]], prev_ctx: List[str], next_ctx: List[str]) -> List[tuple[int, int, str]]:
        if cancel_event is not None and cancel_event.is_set():
            raise TranslationCancelled()
        prompt = _build_span_user_prompt(
            [it[2] for it in slice_items],
            prev_ctx,
            next_ctx,
            include_rules=include_rules,
            language=language,
            style_instruction=style_instruction,
        )
        try:
            reply = ask(prompt)
        except Exception as ex:
            if cancel_event is not None and cancel_event.is_set():
                raise TranslationCancelled() from ex
            raise
        return _parse_span_reply(reply, len(slice_items))

    pos = 0
    while pos < total:
        end_pos = _choose_sentence_window_end([it for _, it in non_empty], pos)
        win_pairs = non_empty[pos:end_pos]
        win_cues = [it for _, it in win_pairs]
        prev_ctx = [non_empty[k][1][2] for k in range(max(0, pos - CONTEXT_LINES), pos)]
        next_ctx = [non_empty[k][1][2] for k in range(end_pos, min(total, end_pos + CONTEXT_LINES))]

        spans = _ask_span(win_cues, prev_ctx, next_ctx)
        # Sửa lỗ hổng nếu LLM bỏ sót một đoạn chỉ số giữa cửa sổ
        if not spans:
            fb = translate_texts(
                [c[2] for c in win_cues],
                language,
                ask,
                cancel_event=cancel_event,
                style_instruction=style_instruction,
                include_rules=True,
            )
            for idx_k, (cue_item, tr_text) in enumerate(zip(win_cues, fb.texts)):
                split_p = split_translated_sentence(tr_text, lang_code, cue_item[1] - cue_item[0])
                out_cues.extend(distribute_span_timings(split_p, cue_item[0], cue_item[1]))
                if idx_k in fb.failed:
                    orig_idx = win_pairs[idx_k][0]
                    failed_spans.append((orig_idx, orig_idx))
        else:
            # Điền các khoảng hổng chưa được phủ trong [0..len(win_cues)-1]
            resolved_spans: List[tuple[int, int, str, bool]] = []
            cursor = 0
            for s0, e0, tr_text in spans:
                if s0 > cursor:
                    gap_cues = win_cues[cursor:s0]
                    gap_spans = _ask_span(gap_cues, [win_cues[cursor - 1][2]] if cursor > 0 else prev_ctx, [win_cues[s0][2]])
                    if gap_spans:
                        for gs, ge, gtxt in gap_spans:
                            resolved_spans.append((cursor + gs, cursor + ge, gtxt, False))
                    else:
                        fb_gap = translate_texts(
                            [c[2] for c in gap_cues], language, ask,
                            cancel_event=cancel_event, style_instruction=style_instruction, include_rules=True,
                        )
                        for gk, gtxt in enumerate(fb_gap.texts):
                            resolved_spans.append((cursor + gk, cursor + gk, gtxt, gk in fb_gap.failed))
                resolved_spans.append((s0, e0, tr_text, False))
                cursor = e0 + 1
            if cursor < len(win_cues):
                gap_cues = win_cues[cursor:]
                gap_spans = _ask_span(gap_cues, [win_cues[cursor - 1][2]], next_ctx)
                if gap_spans:
                    for gs, ge, gtxt in gap_spans:
                        resolved_spans.append((cursor + gs, cursor + ge, gtxt, False))
                else:
                    fb_gap = translate_texts(
                        [c[2] for c in gap_cues], language, ask,
                        cancel_event=cancel_event, style_instruction=style_instruction, include_rules=True,
                    )
                    for gk, gtxt in enumerate(fb_gap.texts):
                        resolved_spans.append((cursor + gk, cursor + gk, gtxt, gk in fb_gap.failed))

            for s0, e0, tr_text, is_failed in resolved_spans:
                span_start = win_cues[s0][0]
                span_end = max(span_start + 200, win_cues[e0][1])
                split_p = split_translated_sentence(tr_text, lang_code, span_end - span_start)
                out_cues.extend(distribute_span_timings(split_p, span_start, span_end))
                if is_failed:
                    failed_spans.append((win_pairs[s0][0], win_pairs[e0][0]))

        pos = end_pos
        if on_progress:
            on_progress(pos, total)

    if cancel_event is not None and cancel_event.is_set():
        raise TranslationCancelled()
    if non_empty and not out_cues:
        raise RuntimeError("Model không trả về câu dịch nào. Hãy thử model khác trong Cài đặt ▸ Cấu hình AI.")
    return SentenceTranslateResult(out_cues, failed_spans)
