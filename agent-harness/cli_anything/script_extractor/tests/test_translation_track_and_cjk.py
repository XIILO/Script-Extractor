# -*- coding: utf-8 -*-
"""Unit test chuyên biệt cho chuẩn hóa CJK (TextSanitizer), chống lặp/tách cụm tổng quát (subtitle_translator)
và stack caption track theo ngôn ngữ (Sequence.resolve_translation_track)."""
from __future__ import annotations


def test_text_sanitizer_cjk_punctuation_normalization():
    from src.processors.text_sanitizer import TextSanitizer

    # Đổi dấu phẩy nửa chiều rộng trong câu CJK sang '，' và xử lý khoảng trắng dính chữ
    assert TextSanitizer.normalize_cjk_punctuation("我每天早上七点起床,") == "我每天早上七点起床，"
    assert TextSanitizer.normalize_cjk_punctuation("洗脸以后,我吃早饭。") == "洗脸以后，我吃早饭。"
    assert TextSanitizer.normalize_cjk_punctuation("洗脸以后, 我吃早饭。") == "洗脸以后， 我吃早饭。"
    # Không làm hỏng số có dấu phẩy hoặc câu Latin thuần
    assert TextSanitizer.normalize_cjk_punctuation("1,000 apples, 2,000 oranges.") == "1,000 apples, 2,000 oranges."


def test_subtitle_translator_universal_dedupe_anti_echo_and_styles():
    from src.processors.subtitle_translator import (
        _dedupe_repeated_sentences,
        _looks_untranslated,
        resolve_translation_style,
        split_translated_sentence,
        translate_texts,
    )

    # 1. _dedupe_repeated_sentences khử lặp cả có dấu chấm và không dấu chấm
    assert (
        _dedupe_repeated_sentences("Hello world today is great. Hello world today is great.")
        == "Hello world today is great."
    )
    assert (
        _dedupe_repeated_sentences("Die Größe der Gesellschaft verändert Die Größe der Gesellschaft verändert")
        == "Die Größe der Gesellschaft verändert"
    )
    assert _dedupe_repeated_sentences("OK OK") == "OK OK"

    # 2. _looks_untranslated phân biệt nhại toàn tiếng Việt vs có lẫn tên riêng Việt
    assert _looks_untranslated("Thiết bị dùng để tính toán", "Thiết bị dùng để tính toán", "en") is True
    assert _looks_untranslated("Thiết bị dùng để tính toán", "Thiết bị tính toán này", "ja") is True
    assert _looks_untranslated("Tôi sống ở Hà Nội", "I live in Hà Nội.", "en") is False
    assert _looks_untranslated("xin chào", "EN xin chào", "en") is False

    # 3. Không cắt đôi số thập phân / hàng nghìn / số thứ tự và không để cue < 650ms
    pieces = split_translated_sentence(
        "In 2. Reihe stehen 2. 500 Kühe auf der Wiese.",
        "de", 3600,
        source_rechunk_config={"max_chars_per_line": 26, "max_lines": 1, "max_duration_sec": 3.5},
    )
    assert any("2.500" in p for p in pieces)
    assert all(not p.rstrip().endswith("2.") for p in pieces)

    # 4. Phong cách dịch: tùy chỉnh + fallback về natural nếu id đã bị xóa
    custom = [{"id": "tech", "name": "Kỹ thuật", "instruction": "Ngắn gọn, chính xác thuật ngữ."}]
    sid, name, instr = resolve_translation_style("tech", custom)
    assert sid == "tech" and name == "Kỹ thuật" and "thuật ngữ" in instr
    fb_id, _, _ = resolve_translation_style("deleted_style", custom)
    assert fb_id == "natural"

    # 5. translate_texts loại câu lặp khi trả lời
    res = translate_texts(
        ["Hôm nay trời rất đẹp nhé bạn ơi"],
        "Tiếng Anh",
        lambda _p: "1. Today the weather is very nice indeed. Today the weather is very nice indeed.",
        lang_code="en",
        include_rules=False,
    )
    assert res.texts[0] == "Today the weather is very nice indeed."


def test_sequence_resolve_translation_track_stack_edge_cases():
    from src.core.sequence import Sequence
    from src.core.types import SubtitleBlock

    seq = Sequence("Demo")
    c1 = seq.caption_main
    c1.subtitle_blocks = [
        SubtitleBlock("00:00:00,000", "00:00:02,000", "xin chao"),
        SubtitleBlock("00:00:02,500", "00:00:04,500", "tam biet"),
    ]

    # 1. Dịch lần 1 sang 'en': tạo track C2 mới gắn caption_language='en'
    t_en1, created1 = seq.resolve_translation_track(c1, "en", [(0, 2000)])
    assert created1 is True and t_en1 is not c1
    t_en1.subtitle_blocks = [SubtitleBlock("00:00:00,000", "00:00:02,000", "hello")]
    t_en1.caption_language = "en"

    # 2. Dịch đoạn KHÁC [(2500, 4500)] vẫn sang 'en': ghi thẳng vào track C2 (không chồng giờ)
    t_en2, created2 = seq.resolve_translation_track(c1, "en", [(2500, 4500)])
    assert created2 is False and t_en2 is t_en1

    # 3. Dịch đoạn TRÙNG GIỜ [(1000, 2000)] sang 'en': phải tạo track 'en' mới bên trên thay vì ghi đè
    t_en_stack, created3 = seq.resolve_translation_track(c1, "en", [(1000, 2000)])
    assert created3 is True and t_en_stack is not t_en1
    t_en_stack.subtitle_blocks = [SubtitleBlock("00:00:01,000", "00:00:02,000", "hi")]

    # 4. Track 'ja' khác ngôn ngữ khi các track 'en' đều đã có nội dung: tạo track riêng không đụng vào 'en'
    t_ja, created4 = seq.resolve_translation_track(c1, "ja", [(0, 2000)])
    assert created4 is True and t_ja not in (c1, t_en1, t_en_stack)
    t_ja.subtitle_blocks = [SubtitleBlock("00:00:00,000", "00:00:02,000", "こんにちは")]
    t_ja.caption_language = "ja"

    # 5. Track bị khoá hoặc bị ẩn -> không được ghi vào, phải tạo track mới bên trên
    t_ja.locked = True
    t_ja2, created5 = seq.resolve_translation_track(c1, "ja", [(2500, 4500)])
    assert created5 is True and t_ja2 is not t_ja

    # 6. Dịch lại chính track đang chọn (src_track == top_lang_track) -> tạo track mới thay vì tự ghi đè
    t_ja2.subtitle_blocks = [SubtitleBlock("00:00:02,500", "00:00:04,500", "さようなら")]
    t_ja2.caption_language = "ja"
    t_ja3, created6 = seq.resolve_translation_track(t_ja2, "ja", [(0, 1000)])
    assert created6 is True and t_ja3 is not t_ja2

    # 7. Tận dụng track phụ đang trống trước khi tạo track mới; không chiếm C1 khi đã có track phụ trống
    empty_aux = seq.add_track("caption")
    t_fr, created7 = seq.resolve_translation_track(c1, "fr", [(0, 2000)])
    assert created7 is False and t_fr is empty_aux


def test_subtitle_translator_deep_cancel_retry_windows_and_timing():
    import threading
    from src.processors.subtitle_translator import (
        SENTENCE_WINDOW_SIZE,
        TranslationCancelled,
        _cjk_split_score,
        _parse_group_ranges,
        _parse_reply,
        distribute_span_timings,
        translate_sentence_blocks,
        translate_texts,
    )

    # 1. _parse_reply ưu tiên bản dịch thật thay vì dòng nhại ở trên, hỗ trợ số đánh dấu **1.** / 1) / 1、
    parsed = _parse_reply(
        "**1.** Thiết bị được sử dụng để tính toán\n"
        "2) Nó rất hữu ích nhé\n"
        "1. The device used for calculation\n"
        "2、 It is very helpful",
        2,
        source_lines=["Thiết bị được sử dụng để tính toán", "Nó rất hữu ích nhé"],
        lang_code="en",
    )
    assert parsed == {0: "The device used for calculation", 1: "It is very helpful"}

    # 2. _parse_group_ranges xử lý đảo đầu cuối, chồng lấn, vượt biên, thiếu đầu/đuôi & chuỗi hỏng
    assert _parse_group_ranges("5-2, 4-8, 99-120", 10) == [(0, 0), (1, 4), (5, 7), (8, 9)]
    assert _parse_group_ranges("khong co khoang nao", 8) == [(0, 4), (5, 7)]

    # 3. Huỷ giữa chừng trong translate_texts và translate_sentence_blocks
    ev = threading.Event()
    calls = 0

    def _ask_cancel(_p: str) -> str:
        nonlocal calls
        calls += 1
        ev.set()
        return "1. Hello"

    try:
        translate_texts(["Xin chào bạn"] * 25, "Tiếng Anh", _ask_cancel, cancel_event=ev, lang_code="en")
        assert False, "Phải ném TranslationCancelled khi cancel_event được set giữa các batch"
    except TranslationCancelled as ex:
        assert ex.is_cancellation is True and calls == 1

    ev2 = threading.Event()
    ev2.set()
    try:
        translate_sentence_blocks([(0, 1000, "Xin chào bạn")], "Tiếng Anh", "en", lambda _p: "1. Hi", cancel_event=ev2)
        assert False, "Phải ném TranslationCancelled ngay khi bắt đầu"
    except TranslationCancelled:
        pass

    # 4. Nhiều cửa sổ (> SENTENCE_WINDOW_SIZE=24) trong translate_sentence_blocks: mốc giờ đơn điệu & liền mạch
    many_cues = [(i * 800, (i + 1) * 800, f"mảnh ghép số {i}") for i in range(SENTENCE_WINDOW_SIZE + 8)]
    win_prompts = []

    def _ask_multi(p: str) -> str:
        win_prompts.append(p)
        if "Các mảnh 1.." in p:
            n_items = p.count("\n") - 2
            # Gom theo cụm 6 mảnh
            spans = []
            for s in range(1, n_items + 1, 6):
                spans.append(f"{s}-{min(n_items, s + 5)}")
            return ", ".join(spans)
        lines = [ln for ln in p.split("Cần dịch:\n", 1)[1].splitlines() if ln.strip()]
        return "\n".join(f"{ln.split('.', 1)[0]}. Translated sentence number {idx}." for idx, ln in enumerate(lines, 1))

    multi_res = translate_sentence_blocks(
        many_cues, "Tiếng Anh", "en", _ask_multi, include_rules=False, balance_mode="smart_sentence"
    )
    assert multi_res.failed_spans == []
    assert multi_res.cues[0]["start_ms"] == 0 and multi_res.cues[-1]["end_ms"] == many_cues[-1][1]
    assert all(
        multi_res.cues[i]["end_ms"] <= multi_res.cues[i + 1]["start_ms"]
        and multi_res.cues[i]["start_ms"] < multi_res.cues[i]["end_ms"]
        for i in range(len(multi_res.cues) - 1)
    )

    # 5. _cjk_split_score cấm cắt đôi '2500' và 'AI', distribute_span_timings giữ an toàn với span siêu ngắn
    s_txt = "AI技術2500年です"
    assert _cjk_split_score(s_txt, 1, 5) == float("inf")   # giữa A và I
    assert _cjk_split_score(s_txt, 5, 5) == float("inf")   # giữa 2 và 5
    tiny = distribute_span_timings(["A", "B"], 1000, 1080)
    assert len(tiny) == 2 and tiny[0]["start_ms"] == 1000 and tiny[-1]["end_ms"] >= 1200

    # 6. Chống trượt số dòng khi model gộp 2 dòng trong batch (kể cả rớt đuôi hoặc lệch dấu chấm câu)
    prompts_seen = []

    def _ask_shifted(p: str) -> str:
        prompts_seen.append(p)
        lines = [ln for ln in p.split("Cần dịch:\n", 1)[1].splitlines() if ln.strip()]
        if len(lines) == 6:
            # Giả lập model 2B gộp dòng 2+3 -> chỉ trả 1..5 (rớt đuôi 6) hoặc lệch dấu chấm từ dòng 4 sang 3
            return (
                "1. Dong mot\n"
                "2. Dong hai gop ba\n"
                "3. Dong bon ket thuc.\n"
                "4. Dong nam\n"
                "5. Dong sau"
            )
        # Khi chia nhỏ batch <= 3: model dịch khớp 1-1 chuẩn xác
        return "\n".join(
            f"{idx}. Dich {ln.split('. ', 1)[1]}" for idx, ln in enumerate(lines, 1)
        )

    src_6 = [
        "line one",
        "line two",
        "line three",
        "line four ends.",
        "line five",
        "line six",
    ]
    res_unshifted = translate_texts(src_6, "Tiếng Việt", _ask_shifted, include_rules=False, lang_code="vi")
    assert res_unshifted.failed == []
    assert res_unshifted.texts == [f"Dich {s}" for s in src_6]
    assert len(prompts_seen) >= 3  # batch 6 bị phát hiện trượt và chia nhỏ lại

    # 7. Chống trùng lặp/nuốt đuôi giữa 2 dòng kề nhau (overlap >= 2/3 từ)
    def _ask_overlap(p: str) -> str:
        lines = [ln for ln in p.split("Cần dịch:\n", 1)[1].splitlines() if ln.strip()]
        if len(lines) >= 2:
            return (
                "1. trong khi tiếng trò chuyện\n"
                "2. từ các quán cà phê ven vỉa hè\n"
                "3. từ các quán cà phê vỉa hè"
            )
        body = lines[0].split(". ", 1)[1]
        return "1. tiếng trò chuyện sôi nổi" if body == "chatter and laughter" else f"1. OK {body}"

    res_ov = translate_texts(
        ["while lively", "chatter and laughter", "from sidewalk cafes"],
        "Tiếng Việt",
        _ask_overlap,
        include_rules=False,
        lang_code="vi",
    )
    assert res_ov.texts[1] == "tiếng trò chuyện sôi nổi"
    assert res_ov.texts[2] == "OK from sidewalk cafes"
