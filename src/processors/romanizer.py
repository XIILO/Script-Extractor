# -*- coding: utf-8 -*-
"""
Chuyển tự nhẹ thuần Python (không phụ thuộc thư viện ngoài) sang bảng chữ cái Latin ASCII (a-z)
cho lớp căn chỉnh âm học MMS-300M (`mms-300m-1130-forced-aligner` dùng chung không gian ký tự Latin).

Hỗ trợ chính xác theo quy tắc chuẩn:
- Tiếng Hàn (Hangul `0xAC00..0xD7A3`): phân giải toán học 19 âm đầu x 21 nguyên âm x 28 âm cuối.
- Tiếng Nhật (Hiragana & Katakana): bảng Hepburn chuẩn, xử lý âm ngắt `っ/ッ` và trường âm `ー`.
- Hệ Cyrillic (Nga, Ukraina, Bulgaria, Serbia...) và Hy Lạp (Greek).
"""
from __future__ import annotations

# Hangul Jamo tables (Revised Romanization -> ASCII thuần a-z)
_HANGUL_LEAD = (
    "g", "kk", "n", "d", "tt", "r", "m", "b", "pp",
    "s", "ss", "", "j", "jj", "ch", "k", "t", "p", "h",
)
_HANGUL_VOWEL = (
    "a", "ae", "ya", "yae", "eo", "e", "yeo", "ye", "o", "wa", "wae",
    "oe", "yo", "u", "wo", "we", "wi", "yu", "eu", "ui", "i",
)
_HANGUL_TAIL = (
    "", "k", "k", "k", "n", "n", "n", "t", "l", "k", "m", "l", "l", "l", "p", "l",
    "m", "p", "p", "t", "ss", "ng", "t", "t", "k", "t", "p", "h",
)

# Hiragana + Katakana (Hepburn ASCII)
_KANA_DIGRAPHS = {
    "きゃ": "kya", "きゅ": "kyu", "きょ": "kyo",
    "しゃ": "sha", "しゅ": "shu", "しょ": "sho",
    "ちゃ": "cha", "ちゅ": "chu", "ちょ": "cho",
    "にゃ": "nya", "にゅ": "nyu", "にょ": "nyo",
    "ひゃ": "hya", "ひゅ": "hyu", "ひょ": "hyo",
    "みゃ": "mya", "みゅ": "myu", "みょ": "myo",
    "りゃ": "rya", "りゅ": "ryu", "りょ": "ryo",
    "ぎゃ": "gya", "ぎゅ": "gyu", "ぎょ": "gyo",
    "じゃ": "ja", "じゅ": "ju", "じょ": "jo",
    "びゃ": "bya", "びゅ": "byu", "びょ": "byo",
    "ぴゃ": "pya", "ぴゅ": "pyu", "ぴょ": "pyo",
    "キャ": "kya", "キュ": "kyu", "キョ": "kyo",
    "シャ": "sha", "シュ": "shu", "ショ": "sho",
    "チャ": "cha", "チュ": "chu", "チョ": "cho",
    "ニャ": "nya", "ニュ": "nyu", "ニョ": "nyo",
    "ヒャ": "hya", "ヒュ": "hyu", "ヒョ": "hyo",
    "ミャ": "mya", "ミュ": "myu", "ミョ": "myo",
    "リャ": "rya", "リュ": "ryu", "リョ": "ryo",
    "ギャ": "gya", "ギュ": "gyu", "ギョ": "gyo",
    "ジャ": "ja", "ジュ": "ju", "ジョ": "jo",
    "ビャ": "bya", "ビュ": "byu", "ビョ": "byo",
    "ピャ": "pya", "ピュ": "pyu", "ピョ": "pyo",
    "ファ": "fa", "フィ": "fi", "フェ": "fe", "フォ": "fo",
    "ティ": "ti", "ディ": "di", "ウィ": "wi", "ウェ": "we", "ウォ": "wo",
    "ヴァ": "va", "ヴィ": "vi", "ヴ": "vu", "ヴェ": "ve", "ヴォ": "vo",
}

_KANA_SINGLE = {
    "あ": "a", "い": "i", "う": "u", "え": "e", "お": "o",
    "か": "ka", "き": "ki", "く": "ku", "け": "ke", "こ": "ko",
    "さ": "sa", "し": "shi", "す": "su", "せ": "se", "そ": "so",
    "た": "ta", "ち": "chi", "つ": "tsu", "て": "te", "と": "to",
    "な": "na", "に": "ni", "ぬ": "nu", "ね": "ne", "の": "no",
    "は": "ha", "ひ": "hi", "ふ": "fu", "へ": "he", "ほ": "ho",
    "ま": "ma", "み": "mi", "む": "mu", "め": "me", "も": "mo",
    "や": "ya", "ゆ": "yu", "よ": "yo",
    "ら": "ra", "り": "ri", "る": "ru", "れ": "re", "ろ": "ro",
    "わ": "wa", "を": "o", "ん": "n",
    "が": "ga", "ぎ": "gi", "ぐ": "gu", "げ": "ge", "ご": "go",
    "ざ": "za", "じ": "ji", "ず": "zu", "ぜ": "ze", "ぞ": "zo",
    "だ": "da", "ぢ": "ji", "づ": "zu", "で": "de", "ど": "do",
    "ば": "ba", "び": "bi", "ぶ": "bu", "べ": "be", "ぼ": "bo",
    "ぱ": "pa", "ぴ": "pi", "ぷ": "pu", "ぺ": "pe", "ぽ": "po",
    "ぁ": "a", "ぃ": "i", "ぅ": "u", "ぇ": "e", "ぉ": "o",
    "ゃ": "ya", "ゅ": "yu", "ょ": "yo",
    "ア": "a", "イ": "i", "ウ": "u", "エ": "e", "オ": "o",
    "カ": "ka", "キ": "ki", "ク": "ku", "ケ": "ke", "コ": "ko",
    "サ": "sa", "シ": "shi", "ス": "su", "セ": "se", "ソ": "so",
    "タ": "ta", "チ": "chi", "ツ": "tsu", "テ": "te", "ト": "to",
    "ナ": "na", "ニ": "ni", "ヌ": "nu", "ネ": "ne", "ノ": "no",
    "ハ": "ha", "ヒ": "hi", "フ": "fu", "ヘ": "he", "ホ": "ho",
    "マ": "ma", "ミ": "mi", "ム": "mu", "メ": "me", "モ": "mo",
    "ヤ": "ya", "ユ": "yu", "ヨ": "yo",
    "ラ": "ra", "リ": "ri", "ル": "ru", "レ": "re", "ロ": "ro",
    "ワ": "wa", "ヲ": "o", "ン": "n",
    "ガ": "ga", "ギ": "gi", "グ": "gu", "ゲ": "ge", "ゴ": "go",
    "ザ": "za", "ジ": "ji", "ズ": "zu", "ゼ": "ze", "ゾ": "zo",
    "ダ": "da", "ヂ": "ji", "ヅ": "zu", "デ": "de", "ド": "do",
    "バ": "ba", "ビ": "bi", "ブ": "bu", "ベ": "be", "ボ": "bo",
    "パ": "pa", "ピ": "pi", "プ": "pu", "ペ": "pe", "ポ": "po",
    "ァ": "a", "ィ": "i", "ゥ": "u", "ェ": "e", "ォ": "o",
    "ャ": "ya", "ュ": "yu", "ョ": "yo",
}

_CYRILLIC_MAP = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "yo",
    "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "kh", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "shch",
    "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
    # Ukraina / Belarus / Balkan bổ sung
    "і": "i", "ї": "yi", "є": "ye", "ґ": "g", "ў": "u",
    "ђ": "dj", "ј": "j", "љ": "lj", "њ": "nj", "ћ": "c", "џ": "dz",
}

_GREEK_MAP = {
    "α": "a", "β": "v", "γ": "g", "δ": "d", "ε": "e", "ζ": "z", "η": "i",
    "θ": "th", "ι": "i", "κ": "k", "λ": "l", "μ": "m", "ν": "n", "ξ": "x",
    "ο": "o", "π": "p", "ρ": "r", "σ": "s", "ς": "s", "τ": "t", "υ": "y",
    "φ": "f", "χ": "ch", "ψ": "ps", "ω": "o",
    "ά": "a", "έ": "e", "ή": "i", "ί": "i", "ό": "o", "ύ": "y", "ώ": "o",
}


def is_romanizable_char(ch: str) -> bool:
    """True nếu ký tự thuộc Hangul, Hiragana/Katakana, Cyrillic hoặc Hy Lạp."""
    if not ch:
        return False
    o = ord(ch)
    if 0xAC00 <= o <= 0xD7A3:
        return True
    if (0x3040 <= o <= 0x309F) or (0x30A0 <= o <= 0x30FF):
        return True
    low = ch.lower()
    return (low in _CYRILLIC_MAP) or (low in _GREEK_MAP)


def romanize_to_ascii(text: str) -> str:
    """Chuyển tự Hangul, Kana, Cyrillic, Greek sang chuỗi ASCII (giữ nguyên ký tự Latin/số khác)."""
    if not text:
        return ""
    out: list[str] = []
    n = len(text)
    i = 0
    sokuon_pending = False

    while i < n:
        ch = text[i]
        o = ord(ch)

        # 1. Hangul syllable decomposition
        if 0xAC00 <= o <= 0xD7A3:
            s_idx = o - 0xAC00
            lead_i = s_idx // (21 * 28)
            vowel_i = (s_idx % (21 * 28)) // 28
            tail_i = s_idx % 28
            out.append(_HANGUL_LEAD[lead_i] + _HANGUL_VOWEL[vowel_i] + _HANGUL_TAIL[tail_i])
            sokuon_pending = False
            i += 1
            continue

        # 2. Kana small tsu (geminate consonant)
        if ch in ("っ", "ッ"):
            sokuon_pending = True
            i += 1
            continue

        # 3. Kana prolonged sound mark
        if ch == "ー":
            if out and out[-1]:
                last_c = out[-1][-1]
                if last_c in "aeiou":
                    out.append(last_c)
            sokuon_pending = False
            i += 1
            continue

        # 4. Kana digraph (2 chars) or single char
        rom_kana = None
        if i + 1 < n and text[i:i + 2] in _KANA_DIGRAPHS:
            rom_kana = _KANA_DIGRAPHS[text[i:i + 2]]
            i += 2
        elif ch in _KANA_SINGLE:
            rom_kana = _KANA_SINGLE[ch]
            i += 1

        if rom_kana is not None:
            if sokuon_pending and rom_kana and rom_kana[0] not in "aeiou":
                out.append(rom_kana[0])
            sokuon_pending = False
            out.append(rom_kana)
            continue

        sokuon_pending = False
        low = ch.lower()
        if low in _CYRILLIC_MAP:
            out.append(_CYRILLIC_MAP[low])
        elif low in _GREEK_MAP:
            out.append(_GREEK_MAP[low])
        else:
            out.append(ch)
        i += 1

    return "".join(out)
