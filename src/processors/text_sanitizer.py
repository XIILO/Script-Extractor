# -*- coding: utf-8 -*-
import os
import json
import re
import threading
from src.core.logger import logger
from src.core.utils import AppEnvironment

FIX_SPACE_BEFORE_PUNCT_RE = re.compile(r'\s+([.,?!:;])', re.UNICODE)
FIX_SPACE_AFTER_PUNCT_RE = re.compile(r'(?<!\w\.\w)(?<![A-Za-z0-9])([.,?!:;])(?=[A-Za-zÀ-ỹà-ỹ]{2,})', re.UNICODE)
CAPITALIZE_AFTER_END_PUNCT_RE = re.compile(r'([.?!]\s+)([a-zà-ỹ])', re.UNICODE)
WORD_TOKEN_RE = re.compile(r'\b\w+\b', re.UNICODE)
# Từ đệm / tiếng ậm ừ: dùng chung cho nút "Xoá từ đệm" của Script Editor và `subtitle clean` của CLI
FILLER_RE = re.compile(r'\b(ờ|ừm|ừ|à|ơ|hả|hử|kiểu như|thì là mà|dạ vâng|uhm|uh|um|ah|er)\b', re.IGNORECASE)
EDGE_PUNCTUATION = " \t.,!?…:;-–—\"'“”‘’()[]。，！？"


# Cụm đặc trưng của initial_prompt hệ thống (PUNCTUATION_PROMPT_MAP): Whisper v3 turbo đôi khi nhại lại
# ở đoạn lặng hoặc khác ngôn ngữ khi tắt DTW / không dùng VAD -> luôn lọc bỏ kể cả khi hallucinations.json cũ đã tồn tại.
_PROMPT_ECHO_RE = re.compile(
    r"(?:"
    r"dấu\s+câu\s+rõ\s+ràng\s*,?\s*ngữ\s+pháp\s+hoàn\s+chỉnh"
    r"|nội\s+dung\s+thuyết\s+minh\s+và\s+trao\s+đổi"
    r"|phát\s+âm\s+chuẩn\s+xác\s*,?\s*dấu\s+câu"
    r"|precise\s+punctuation\s*,?\s*capitalization"
    r"|clearly\s+enunciated\s+with\s+precise\s+punctuation"
    r"|文本转录标点符号规范"
    r"|正確な発音、適切な句読点"
    r"|정확한\s+발음과\s+문맥에\s+맞는\s+문장\s+부호"
    r")",
    re.IGNORECASE | re.UNICODE,
)


_CJK_CHAR_RE = re.compile(r"[\u4e00-\u9fff\u3040-\u30ff]")
_CJK_PUNCT_MAP = {",": "，", "?": "？", "!": "！", ";": "；", ":": "："}
_CJK_PUNCT_AFTER_RE = re.compile(r"(?<=[\u4e00-\u9fff\u3040-\u30ff])([,?!;:])")
_CJK_PUNCT_BEFORE_RE = re.compile(r"([,?!;:])(?=[\u4e00-\u9fff\u3040-\u30ff])")
_CJK_DIGIT_END_PUNCT_RE = re.compile(r"(?<=\d)([?!])(?=$|\s)")


class TextSanitizer:
    """
    Service tĩnh chịu trách nhiệm dọn dẹp, chuẩn hóa và triệt tiêu ảo giác (Thread-safe & Hot-reloading).
    Tối ưu hóa: Thuật toán quét lặp tuyến tính O(N) thông minh, phân biệt chính xác giữa
    thán từ cảm thán (VD: 'No no no!', 'Ha ha ha!') và vòng lặp ảo giác vô tận của Whisper.
    """
    _hallucination_regex = None
    _last_config_mtime = 0
    _lock = threading.Lock()

    @classmethod
    def _get_hallucination_regex(cls) -> re.Pattern:
        base_dir = AppEnvironment.get_base_dir()
        config_path = os.path.join(base_dir, "config", "presets", "hallucinations.json")
        current_mtime = os.path.getmtime(config_path) if os.path.exists(config_path) else 0

        if cls._hallucination_regex is not None and current_mtime == cls._last_config_mtime:
            return cls._hallucination_regex

        with cls._lock:
            if cls._hallucination_regex is not None and current_mtime == cls._last_config_mtime:
                return cls._hallucination_regex

            patterns = [
                r"subtitles?\s*by\s*amara\.org",
                r"cảm\s*ơn\s*các\s*bạn\s*đã\s*theo\s*dõi",
                r"cảm\s*ơn\s*các\s*bạn\s*đã\s*xem",
                r"cảm\s*ơn\s*quý\s*vị\s*và\s*các\s*bạn",
                r"hẹn\s*gặp\s*lại\s*các\s*bạn",
                r"chúc\s*các\s*bạn\s*một\s*ngày",
                r"thanks\s*for\s*watching",
                r"thank\s*you\s*for\s*watching",
                r"please\s*subscribe",
                r"subscribe\s*to\s*my\s*channel",
                r"hãy\s*đăng\s*ký\s*kênh",
                # Câu bịa gặp khi nhận dạng đoạn In/Out ngắn (large-v3-turbo, tiếng Việt)
                r"hãy\s*subscribe\s*cho\s*kênh.*",
                r".*để\s*không\s*bỏ\s*lỡ\s*những\s*video\s*hấp\s*dẫn",
                r"cảm\s*ơn\s*các\s*bạn\s*đã\s*theo\s*dõi\s*và\s*hẹn\s*gặp\s*lại",
                # Tên kênh YouTube lẫn trong dữ liệu huấn luyện: câu bịa nào cũng mang tên này, lời thật thì không
                r".*la\s*la\s*school.*",
                r".*ghiền\s*mì\s*gõ.*",
                r"like\s*and\s*subscribe",
                r"\[(?:nhạc|âm nhạc|music|thở dài|cười|vỗ tay|applause)\]",
                r"\((?:nhạc|âm nhạc|music|thở dài|cười)\)",
                r"^[\.\,\?\!\-\:\;\_\s\~♪♫]+$",
                r"^[bcdfghjklmnpqrstvwxyzBCDFGHJKLMNPQRSTVWXYZ][\.\,\?\!\s]*$"
            ]

            if not os.path.exists(config_path):
                try:
                    os.makedirs(os.path.dirname(config_path), exist_ok=True)
                    with open(config_path, "w", encoding="utf-8") as f:
                        json.dump({
                            "description": "Danh mục Regex phát hiện và loại bỏ ảo giác Whisper tự động.",
                            "patterns": patterns
                        }, f, ensure_ascii=False, indent=4)
                    logger.info(f"Đã tự động tạo file cấu hình ảo giác tại: {config_path}")
                except Exception as e:
                    logger.error(f"Lỗi tạo file cấu hình ảo giác: {e}")
            else:
                try:
                    with open(config_path, "r", encoding="utf-8") as f:
                        data = json.load(f)
                        if "patterns" in data and isinstance(data["patterns"], list):
                            patterns = data["patterns"]
                except Exception as e:
                    logger.error(f"Lỗi đọc file cấu hình ảo giác {config_path}: {e}")

            combined_pattern = r"^(?:" + r"|".join(patterns) + r")$"
            cls._hallucination_regex = re.compile(combined_pattern, re.IGNORECASE | re.UNICODE)
            cls._last_config_mtime = current_mtime
            return cls._hallucination_regex

    @classmethod
    def is_repetition_loop(cls, text: str) -> bool:
        """
        [HIGH-PERFORMANCE SMART REPETITION GUARD]:
        Phân biệt giữa thán từ cảm thán (VD: 'No no no!') và vòng lặp ảo giác thực sự của Whisper.
        Chỉ đánh dấu là ảo giác khi:
        - Cùng 1 từ lặp lại >= 5 lần liên tiếp.
        - Cụm 2 từ lặp lại >= 4 lần liên tiếp.
        - Tỷ lệ từ vựng độc nhất < 30% trên câu dài >= 8 từ (toàn bộ câu chỉ quanh quẩn vài từ lặp).
        """
        clean_text = text.strip()
        if not clean_text:
            return False

        tokens = [t.lower() for t in WORD_TOKEN_RE.findall(clean_text)]
        n = len(tokens)
        if n < 4:
            return False

        # 1. Quét lặp từ đơn liên tiếp >= 5 lần (VD: 'no no no no no')
        consecutive_count = 1
        for i in range(1, n):
            if tokens[i] == tokens[i - 1]:
                consecutive_count += 1
                if consecutive_count >= 5:
                    return True
            else:
                consecutive_count = 1

        # 2. Quét lặp cụm 2 từ liên tiếp >= 4 lần (VD: 'thank you thank you thank you thank you')
        if n >= 8:
            two_gram_repeats = 0
            for i in range(n - 3):
                if tokens[i] == tokens[i + 2] and tokens[i + 1] == tokens[i + 3]:
                    two_gram_repeats += 1
                    if two_gram_repeats >= 3:
                        return True
                else:
                    two_gram_repeats = 0

        # 3. Quét tỷ lệ đa dạng từ vựng: Chỉ coi là lặp nếu câu dài mà từ vựng nghèo nàn (< 30% độc nhất)
        if n >= 8:
            unique_ratio = len(set(tokens)) / float(n)
            if unique_ratio < 0.30:
                return True

        return False

    @classmethod
    def is_hallucination(cls, text: str) -> bool:
        """Kiểm tra toàn diện xem đoạn văn bản có phải là ảo giác hoặc vòng lặp rác hay không."""
        if not text:
            return False
        clean_text = text.strip()
        if not clean_text:
            return False

        if cls.is_repetition_loop(clean_text):
            return True

        if _PROMPT_ECHO_RE.search(clean_text):
            return True

        regex = cls._get_hallucination_regex()
        if regex.match(clean_text):
            return True
        # Pattern khớp nguyên câu (^...$) nên phải bỏ dấu câu bao quanh: Whisper hay trả "Thanks for watching!"
        core_text = clean_text.strip(EDGE_PUNCTUATION)
        return bool(core_text) and core_text != clean_text and bool(regex.match(core_text))

    @staticmethod
    def normalize_grammar(text: str) -> str:
        if not text: return text
        text = FIX_SPACE_BEFORE_PUNCT_RE.sub(r'\1', text)
        text = FIX_SPACE_AFTER_PUNCT_RE.sub(r'\1 ', text)
        
        def _capitalize_match(match):
            return match.group(1) + match.group(2).upper()
        
        text = CAPITALIZE_AFTER_END_PUNCT_RE.sub(_capitalize_match, text)
        text = text.strip()

        if text and text[0].isalpha():
            text = text[0].upper() + text[1:]

        return text

    @staticmethod
    def normalize_cjk_punctuation(text: str) -> str:
        """Chuẩn hoá dấu câu nửa chiều rộng (, ? ! ; :) cạnh chữ Trung/Nhật sang toàn chiều rộng (， ？ ！ ； ：)."""
        if not text or not _CJK_CHAR_RE.search(text):
            return text
        text = _CJK_PUNCT_AFTER_RE.sub(lambda m: _CJK_PUNCT_MAP[m.group(1)], text)
        text = _CJK_PUNCT_BEFORE_RE.sub(lambda m: _CJK_PUNCT_MAP[m.group(1)], text)
        text = _CJK_DIGIT_END_PUNCT_RE.sub(lambda m: _CJK_PUNCT_MAP[m.group(1)], text)
        return text
