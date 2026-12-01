# -*- coding: utf-8 -*-
import os
import json
from typing import Optional, List
from src.core.types import SubtitleBlock
from src.services.autoedit.config import SRT_PATH

def parse_srt_string_to_simple_blocks(srt_text: str) -> List[dict]:
    """Bộ phân tích SRT độc lập (Self-contained) không phụ thuộc pysrt ngoài."""
    blocks = []
    raw_blocks = srt_text.strip().replace("\r\n", "\n").replace("\r", "\n").split("\n\n")
    for chunk in raw_blocks:
        lines = [line.strip() for line in chunk.split("\n") if line.strip()]
        if len(lines) >= 2:
            time_line = lines[1] if lines[0].isdigit() else lines[0]
            if "-->" in time_line:
                parts = time_line.split("-->")
                start_t = parts[0].strip()
                end_t = parts[1].strip()
                idx_str = lines[0] if lines[0].isdigit() else str(len(blocks) + 1)
                txt_lines = lines[2:] if lines[0].isdigit() else lines[1:]
                blocks.append({
                    "id": int(idx_str) if idx_str.isdigit() else len(blocks) + 1,
                    "start_ms": SubtitleBlock.srt_time_to_ms(start_t),
                    "end_ms": SubtitleBlock.srt_time_to_ms(end_t),
                    "text": " ".join(txt_lines)
                })
    return blocks

def generate_director_prompt(
    available_sfx: List[str],
    available_broll: List[str],
    director_config: Optional[dict] = None,
    srt_content: Optional[str] = None
) -> str:
    """Module sinh AI Director Prompt động, co giãn trường theo đúng tùy chọn của người dùng."""
    content = srt_content
    if not content and os.path.exists(SRT_PATH):
        try:
            with open(SRT_PATH, "r", encoding="utf-8") as f:
                content = f.read()
        except Exception as e:
            content = f"[Lỗi đọc SRT: {e}]"
    content = content or ""

    parsed = parse_srt_string_to_simple_blocks(content)
    total_subs = len(parsed)

    cfg = director_config or {}
    use_stickers = bool(cfg.get("use_stickers", True))
    use_sfx_in = bool(cfg.get("use_sfx_in", True))
    use_sfx_center = bool(cfg.get("use_sfx_center", True))
    use_sfx_out = bool(cfg.get("use_sfx_out", True))
    any_sfx = use_sfx_in or use_sfx_center or use_sfx_out

    density = int(cfg.get("density", 70))
    style = cfg.get("style", "Hài hước / Meme lôi cuốn")
    must_use = cfg.get("must_use", "").strip()
    custom_note = cfg.get("custom_note", "").strip()

    target_count = max(1, round(total_subs * (density / 100.0))) if total_subs > 0 else 0

    assets_lines = []
    if any_sfx and available_sfx:
        assets_lines.append(f"- Kho SFX (Hiệu ứng âm thanh): {available_sfx}")
    if use_stickers and available_broll:
        assets_lines.append(f"- Kho Lớp phủ (B-roll / Stickers / Memes): {available_broll}")
    assets_text = "\n".join(assets_lines) if assets_lines else "- (Không có tài nguyên khả dụng)"

    directives = [f"- Phong cách biên tập chủ đạo: {style}."]
    if total_subs > 0:
        directives.append(
            f"- MẬT ĐỘ HIỆU ỨNG: BẮT BUỘC tạo khoảng {target_count}/{total_subs} câu ({density}% kịch bản). "
            f"Phân bổ đều từ đầu đến cuối video, không để trống quá 1 câu thoại liên tiếp."
        )
    else:
        directives.append(f"- MẬT ĐỘ HIỆU ỨNG: Khoảng {density}% tổng số câu thoại trong kịch bản.")

    allowed_fields = ["srt_id"]
    if use_stickers:
        allowed_fields.append("broll")
    else:
        directives.append("- KHÔNG sử dụng lớp phủ B-roll (TUYỆT ĐỐI KHÔNG sinh trường 'broll').")

    if not any_sfx:
        directives.append("- KHÔNG sử dụng bất kỳ hiệu ứng âm thanh SFX nào.")
    else:
        if use_sfx_in:
            allowed_fields.append("sfx_in")
        else:
            directives.append("- KHÔNG chèn sfx_in (TUYỆT ĐỐI KHÔNG sinh trường 'sfx_in').")

        if use_sfx_center:
            allowed_fields.append("sfx_center")
        else:
            directives.append("- KHÔNG chèn sfx_center (TUYỆT ĐỐI KHÔNG sinh trường 'sfx_center').")

        if use_sfx_out:
            allowed_fields.append("sfx_out")
        else:
            directives.append("- KHÔNG chèn sfx_out (TUYỆT ĐỐI KHÔNG sinh trường 'sfx_out').")

    if must_use:
        directives.append(f"- BẮT BUỘC PHẢI DÙNG các tài nguyên sau: {must_use}.")
    if custom_note:
        directives.append(f"- YÊU CẦU ĐẶC BIỆT TỪ ĐẠO DIỄN: {custom_note}.")

    directives_text = "\n".join(directives)

    rules = []
    if use_stickers:
        rules.append("- 'broll': Chọn tên file chính xác từ Kho Lớp phủ, phù hợp với ngữ cảnh câu nói.")
    if use_sfx_in:
        rules.append("- 'sfx_in': Âm thanh xuất hiện nhanh gọn (Pop, Swoosh, Ting...) ở đầu câu thoại hoặc khi xuất hiện lớp phủ.")
    if use_sfx_center:
        rules.append("- 'sfx_center': Âm thanh cảm xúc, reaction (Boom, Wow, Laugh, Correct, Ding...) tạo điểm nhấn chính.")
    if use_sfx_out:
        rules.append("- 'sfx_out': Âm thanh khi sticker biến mất hoặc kết thúc ý câu thoại (Whoosh, Bye, Fade...). Có thể bỏ trống.")
    rules_text = "\n".join(rules) if rules else "- Không yêu cầu bổ sung hiệu ứng."

    sample_1 = {"srt_id": 1}
    sample_2 = {"srt_id": 3}
    if use_stickers:
        sample_1["broll"] = available_broll[0] if available_broll else "Hello.mp4"
        sample_2["broll"] = available_broll[1] if len(available_broll) > 1 else (available_broll[0] if available_broll else "Question.gif")
    if use_sfx_in:
        sample_1["sfx_in"] = "Pop.mp3"
    if use_sfx_center:
        sample_1["sfx_center"] = "wow.mp3"
        sample_2["sfx_center"] = "ding.mp3"
    if use_sfx_out:
        sample_1["sfx_out"] = "swoosh.mp3"

    sample_json_text = json.dumps([sample_1, sample_2], indent=2, ensure_ascii=False)
    allowed_fields_str = ", ".join(f"'{f}'" for f in allowed_fields)

    prompt_template = (
        "Đóng vai: Bạn là một Chuyên gia Dựng Video ngắn (Short-form Video Editor) hàng đầu với tư duy nhịp điệu và âm thanh đỉnh cao.\n"
        "Nhiệm vụ: Phân tích kịch bản SRT từng câu, lựa chọn các yếu tố nghe nhìn phù hợp nhất theo chỉ thị.\n\n"
        "CHỈ ĐƯỢC PHÉP CHỌN CÁC TỆP TIN CÓ TRONG KHO ASSETS DƯỚI ĐÂY:\n"
        f"{assets_text}\n\n"
        "KỊCH BẢN PHỤ ĐỀ (SRT):\n"
        f"{content}\n\n"
        "Ý ĐỒ ĐẠO DIỄN (DIRECTOR DIRECTIVES):\n"
        f"{directives_text}\n\n"
        "QUY TẮC THIẾT KẾ CÁC TRƯỜNG YÊU CẦU:\n"
        f"{rules_text}\n\n"
        "YÊU CẦU ĐẦU RA BẮT BUỘC:\n"
        "1. CHỈ TRẢ VỀ DUY NHẤT MỘT KHỐI JSON (ARRAY). Tuyệt đối không thêm bất kỳ lời dẫn hay giải thích nào.\n"
        f"2. Mỗi phần tử JSON CHỈ ĐƯỢC PHÉP chứa các trường sau: {allowed_fields_str}.\n"
        "   TUYỆT ĐỐI KHÔNG sinh trường 'position' hay bất kỳ trường nào khác nằm ngoài danh sách trên.\n\n"
        "CẤU TRÚC JSON MẪU:\n"
        f"{sample_json_text}\n"
    )
    return prompt_template
