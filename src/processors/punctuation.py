# -*- coding: utf-8 -*-
"""
Bộ phân loại dấu câu chuẩn Unicode (đa ngôn ngữ, hỗ trợ ngoặc kép/ngoặc đơn bao ngoài).
Dùng chung cho ChunkBuilder và AcousticAligner để tránh lặp danh sách ký tự cứng.
"""
import re
import unicodedata

ABBREVIATIONS = {
    "mr", "mrs", "ms", "dr", "prof", "sr", "jr", "vs", "etc", "eg", "ie",
    "st", "co", "inc", "ltd", "approx", "no", "vol", "fig",
    "tp", "ô", "bà", "ông", "cô", "th", "tx", "tsp", "tbsp", "vn", "usa", "uk", "vv",
}

_CLOSING_WRAPPERS = {'"', "'", ")", "]", "}", ">", "»", "”", "’", "」", "』", "】", "》", "〉", "›", "〕"}
_SENTENCE_END_CHARS = {".", "?", "!", "…", "。", "？", "！", "؟", "।", "॥", "‽", "⁉", "⁈"}
_CLAUSE_BREAK_CHARS = {",", ";", ":", "—", "–", "―", "，", "；", "：", "、", "،", "؛"}
_MULTI_ABBREV_RE = re.compile(r"^(?:[a-z]\.){2,}$", re.IGNORECASE)
_NON_ALNUM_RE = re.compile(r"[^\w]", re.UNICODE)


def strip_closing_wrappers(token: str) -> str:
    """Loại bỏ khoảng trắng và các dấu đóng ngoặc ('\"', '”', ')', '」'...) ở cuối token."""
    s = (token or "").strip()
    while s and (s[-1] in _CLOSING_WRAPPERS or unicodedata.category(s[-1]) in ("Pe", "Pf")):
        s = s[:-1].rstrip()
    return s


def classify_token_boundary(token: str) -> str:
    """
    Phân loại ranh giới cuối token theo chuẩn Unicode:
    - 'sentence': kết thúc câu (. ? ! … 。 ？ ！ ؟ ...)
    - 'clause':   ngắt mệnh đề (, ; : — – ， ； ： 、 ، ؛)
    - 'none':     không phải ranh giới (kể cả số 3.14, giờ 12:30, tên miền google.com, viết tắt Mr.)
    """
    core = strip_closing_wrappers(token)
    if not core:
        return "none"

    ch = core[-1]
    if ch in _SENTENCE_END_CHARS:
        if ch == ".":
            stem = core[:-1]
            if not stem:
                return "none"
            if _MULTI_ABBREV_RE.match(core):
                return "none"
            # Một chữ cái viết tắt đơn lẻ (vd: "A.", "J.")
            if len(stem) == 1 and stem.isalpha():
                return "none"
            clean_stem = _NON_ALNUM_RE.sub("", stem).lower()
            if clean_stem in ABBREVIATIONS:
                return "none"
        return "sentence"

    if ch in _CLAUSE_BREAK_CHARS:
        return "clause"

    return "none"


def is_sentence_end_token(token: str) -> bool:
    return classify_token_boundary(token) == "sentence"


def is_clause_break_token(token: str) -> bool:
    return classify_token_boundary(token) == "clause"


def is_boundary_token(token: str) -> bool:
    return classify_token_boundary(token) != "none"
