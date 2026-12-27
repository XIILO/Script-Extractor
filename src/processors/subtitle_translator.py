# -*- coding: utf-8 -*-
"""
Dịch phụ đề bằng LLM, giữ nguyên số câu (mỗi câu gốc = đúng một câu dịch) nên mốc thời gian không phải tính lại.
"""
from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field
from typing import Callable, List, Optional

from src.processors.text_sanitizer import TextSanitizer

BATCH_SIZE = 10     # Đủ ngữ cảnh để dịch liền mạch mà model nhỏ chưa bắt đầu bỏ/gộp dòng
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


def _build_prompt(lines: List[str], context: List[str], language: str, style_instruction: str = "") -> str:
    style_note = (style_instruction or "").strip() or "tự nhiên như lời nói."
    parts = [
        f"Dịch {len(lines)} câu phụ đề sau sang {language}.",
        f"- Phong cách dịch: {style_note}",
        "- Trả về đúng số dòng, mỗi dòng dạng 'số. bản dịch', không thêm lời dẫn hay giải thích.",
        "- Không gộp, không tách, không bỏ câu nào, kể cả câu cụt vì câu sau nói tiếp.",
        f"- Câu đã là {language} thì chép lại nguyên văn.",
        f"- Bản dịch chỉ dùng {language}; từ đang được giảng nghĩa thì giữ nguyên, phần nghĩa diễn đạt bằng từ khác.",
    ]
    if context:
        parts.append("\nCâu ngay trước (chỉ để hiểu ngữ cảnh, KHÔNG dịch):\n" + "\n".join(context))
    parts.append("\nCần dịch:\n" + "\n".join(f"{i}. {line}" for i, line in enumerate(lines, 1)))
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


def _build_spellcheck_prompt(lines: List[str], context: List[str]) -> str:
    parts = [
        f"Sửa lỗi chính tả, dấu thanh, lỗi đánh máy và dấu câu cho {len(lines)} câu phụ đề sau.",
        "- Trả về đúng số dòng, mỗi dòng dạng 'số. câu đã sửa', không thêm lời dẫn hay giải thích.",
        "- Chỉ viết số thứ tự một lần ở đầu dòng, KHÔNG lặp lại số thứ tự vào nội dung câu.",
        "- Giữ nguyên ngôn ngữ gốc, nghĩa gốc và văn phong nói (tuyệt đối KHÔNG dịch sang ngôn ngữ khác).",
        "- Không gộp, không tách, không bỏ câu nào; câu nào đã đúng chính tả thì giữ nguyên nội dung câu đó.",
    ]
    if context:
        parts.append("\nCâu ngay trước (chỉ để hiểu ngữ cảnh, KHÔNG sửa lại):\n" + "\n".join(context))
    parts.append("\nCần kiểm tra chính tả:\n" + "\n".join(f"{i}. {line}" for i, line in enumerate(lines, 1)))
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
        for i in batch:
            text = got.get(i) or _ask([i]).get(i)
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
) -> TranslationResult:
    """`ask(prompt) -> trả lời`. Câu thiếu trong cụm được hỏi lại riêng một lần; vẫn thiếu thì giữ chữ gốc và báo."""
    return _run_line_batches(
        texts,
        lambda lines, ctx: _build_prompt(lines, ctx, language, style_instruction=style_instruction),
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
) -> TranslationResult:
    """Sửa chính tả từng câu bằng LLM nhưng giữ nguyên ngôn ngữ gốc, số dòng và mốc thời gian."""
    return _run_line_batches(
        texts,
        _build_spellcheck_prompt,
        ask,
        on_progress=on_progress,
        cancel_event=cancel_event,
        empty_error_msg="Model không trả về câu sửa chính tả nào. Hãy thử model khác trong Cài đặt ▸ Cấu hình AI.",
    )
