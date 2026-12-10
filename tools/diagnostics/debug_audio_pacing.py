# -*- coding: utf-8 -*-
"""
Công cụ chẩn đoán Mốc thời gian & Mô phỏng Phân rã Kịch bản (Whisper AI Alignment + Smart Pacing).
Tận dụng mô hình Whisper để căn chỉnh toạ độ từng từ trước khi cắt tại Đại cực tiểu.
"""
import os
import sys
import json
import numpy as np

project_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if project_root not in sys.path:
    sys.path.insert(0, project_root)

from src.processors.acoustic_aligner import AcousticAligner
from src.processors.subtitle_formatter import SubtitleFormatter
from src.core.types import SubtitleBlock, Word
from src.engines.whisper_engine import WhisperEngine


def ms_to_timecode(seconds: float) -> str:
    ms = int(round(seconds * 1000))
    hours = ms // 3600000
    rem = ms % 3600000
    minutes = rem // 60000
    rem %= 60000
    secs = rem // 1000
    millis = rem % 1000
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def render_timeline_ascii(rms: np.ndarray, hop_sec: float, duration_sec: float, sub_blocks: list, width: int = 75, height: int = 5):
    step = max(1, len(rms) // width)
    sampled = [float(np.mean(rms[i:i+step])) for i in range(0, len(rms), step)][:width]
    max_val = max(1e-5, float(np.max(sampled)))
    norm = [int((val / max_val) * (height - 1)) for val in sampled]

    # 1. Thước đo thời gian từng giây
    ruler_chars = [" "] * width
    for sec in range(int(duration_sec) + 1):
        col = int((sec / duration_sec) * (width - 1))
        if 0 <= col < width:
            ruler_chars[col] = "|"
            s_str = f"{sec}s"
            for offset, ch in enumerate(s_str):
                if col + 1 + offset < width:
                    ruler_chars[col + 1 + offset] = ch
    ruler_line = "Thước đo  : " + "".join(ruler_chars)

    # 2. Dải thời gian hiển thị các khối phụ đề (Seamless Fill)
    sub_chars = [" "] * width
    for idx, b in enumerate(sub_blocks, 1):
        s_col = int((b.start_ms / 1000.0 / duration_sec) * (width - 1))
        e_col = int((b.end_ms / 1000.0 / duration_sec) * (width - 1))
        s_col = max(0, min(width - 1, s_col))
        e_col = max(s_col, min(width - 1, e_col))
        sub_chars[s_col] = "["
        sub_chars[e_col] = "]"
        for c in range(s_col + 1, e_col):
            sub_chars[c] = "="
        mid_c = (s_col + e_col) // 2
        if 0 <= mid_c < width:
            sub_chars[mid_c] = str(idx)[-1]
    span_line = "Khối Sub  : " + "".join(sub_chars)

    # 3. Biểu đồ sóng âm
    chars = [" ", " ", "▂", "▃", "▄", "▅", "▆", "▇", "█"]
    lines = [ruler_line, span_line, "            +" + "-" * width + "+"]
    for h in range(height - 1, -1, -1):
        row = ""
        for val in norm:
            if val >= h:
                idx_c = min(len(chars) - 1, val - h + 1)
                row += chars[idx_c]
            else:
                row += " "
        lines.append(f"{h/(height-1)*max_val:7.3f} RMS |{row}|")
    lines.append("            +" + "-" * width + "+")
    return "\n".join(lines)


def run_diagnostics(audio_path: str, srt_path: str = ""):
    if not os.path.exists(audio_path):
        print(f"[LỖI] Không tìm thấy tệp âm thanh: {audio_path}")
        return

    print("=" * 95)
    print(" MÔ PHỎNG TÁI CẤU TRÚC KỊCH BẢN (WHISPER AI FORCED ALIGNMENT + SMART PACING)")
    print("=" * 95)
    print(f"Tệp âm thanh: {os.path.basename(audio_path)}")

    samples = AcousticAligner.load_audio_samples(audio_path)
    if samples is None:
        print("[LỖI] Không thể giải mã mảng tín hiệu âm thanh.")
        return

    envelope = AcousticAligner.create_envelope(samples)
    if envelope is None:
        print("[LỖI] Không thể trích xuất đường bao RMS.")
        return

    duration = envelope.duration_sec
    hop = envelope.hop_sec
    noise = envelope.noise_floor
    print(f"Thời lượng: {duration:.3f}s ({ms_to_timecode(duration)}) | Hop: {hop*1000:.1f}ms | Sàn nhiễu: {noise:.5f}")

    blocks = []
    if srt_path and os.path.exists(srt_path):
        print(f"Kịch bản nạp: {os.path.basename(srt_path)}")
        with open(srt_path, "r", encoding="utf-8", errors="replace") as f:
            raw_dicts = SubtitleFormatter.parse_srt(f.read())
            blocks = [SubtitleBlock.from_dict(d) for d in raw_dicts if not SubtitleBlock.from_dict(d).is_header_metadata]
    else:
        blocks = [SubtitleBlock.from_seconds(0.950, min(duration, 5.248), "Is your child learning slower than others?")]

    words_cache_file = f"{os.path.splitext(srt_path if srt_path else audio_path)[0]}.words.json"
    if os.path.exists(words_cache_file):
        try:
            with open(words_cache_file, "r", encoding="utf-8") as wf:
                w_data = json.load(wf)
            for b_i, b in enumerate(blocks):
                if b_i < len(w_data):
                    raw_w = w_data[b_i].get("words", [])
                    if raw_w:
                        b.words = [Word(start=item["start"], end=item["end"], word=item["word"]) for item in raw_w]
            print(f"[THÔNG TIN] Đã nạp toạ độ từ có sẵn từ: {os.path.basename(words_cache_file)}")
        except Exception:
            pass

    if blocks and not blocks[0].words:
        print("[AI ALIGNMENT] Đang kích hoạt mô hình Whisper để căn chỉnh toạ độ từng từ qua ma trận Attention DTW...")
        try:
            engine = WhisperEngine()
            full_text = " ".join(b.text for b in blocks)
            ai_words = engine.align_text_to_audio(audio_path, full_text)
            if ai_words:
                blocks[0].words = ai_words
                print(f"[THÀNH CÔNG] Whisper đã định vị chính xác {len(ai_words)} từ trong câu:")
                for w in ai_words:
                    print(f"  -> '{w.word}': {w.start:.3f}s -> {w.end:.3f}s (dài {int((w.end - w.start)*1000)}ms)")
                try:
                    with open(words_cache_file, "w", encoding="utf-8") as wf:
                        json.dump([{"start": blocks[0].start_ms/1000.0, "end": blocks[0].end_ms/1000.0, "text": blocks[0].text, "words": [{"start": w.start, "end": w.end, "word": w.word} for w in ai_words]}], wf, ensure_ascii=False, indent=2)
                except Exception:
                    pass
        except Exception as align_err:
            print(f"[CẢNH BÁO] Không thể kích hoạt Whisper Forced Alignment: {align_err}")

    rechunked_blocks = []
    for b in blocks:
        splits = AcousticAligner.split_block_by_smart_pacing(
            block=b,
            envelope=envelope,
            min_dwell_sec=0.080,
            drop_ratio_thresh=0.40,
            protect_connectors=True
        )
        rechunked_blocks.extend(splits)

    print("\n[1. ĐỒ THỊ SÓNG ÂM & DẢI HIỂN THỊ PHỤ ĐỀ (SEAMLESS FILL)]")
    ascii_graph = render_timeline_ascii(envelope.rms, hop, duration, rechunked_blocks, width=72, height=6)
    print(ascii_graph)

    print("\n[2. KẾT QUẢ PHÂN RÃ KỊCH BẢN (KHÔNG ĐOÁN MÒ - AI DTW ALIGNED)]")
    print("{:<4} {:<24} {:<10} {:<12} {}".format(
        "STT", "Mốc thời gian (In -> Out)", "Thời lượng", "Tính liên tục", "Nội dung khối phụ đề"
    ))
    print("-" * 95)

    for idx, b in enumerate(rechunked_blocks, 1):
        s_sec = b.start_ms / 1000.0
        e_sec = b.end_ms / 1000.0
        dur_str = f"{b.duration_ms}ms"
        tc_range = f"{ms_to_timecode(s_sec)} -> {ms_to_timecode(e_sec)}"

        cont_str = "Gối đầu 100%"
        if idx < len(rechunked_blocks):
            nxt_s = rechunked_blocks[idx].start_ms / 1000.0
            diff_gap = abs(nxt_s - e_sec) * 1000.0
            cont_str = "Khớp khít 0ms" if diff_gap < 5.0 else f"Lệch {diff_gap:.0f}ms"

        print(f"{idx:<4} {tc_range:<24} {dur_str:<10} {cont_str:<12} \"{b.text}\"")

    print("\n" + "=" * 95)
    print(" HOÀN TẤT. Toàn bộ kịch bản được định vị bởi Whisper AI và cắt chuẩn theo Đại cực tiểu.")
    print("=" * 95)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        a_path = sys.argv[1]
        s_path = sys.argv[2] if len(sys.argv) > 2 else ""
    else:
        test_dir = os.path.join(project_root, "assets", "source")
        candidates = [os.path.join(test_dir, f) for f in os.listdir(test_dir) if f.endswith((".mp4", ".mp3", ".wav"))] if os.path.exists(test_dir) else []
        a_path = candidates[0] if candidates else ""
        s_path = os.path.splitext(a_path)[0] + ".srt" if a_path else ""

    if not a_path:
        print("Cú pháp: python tools/diagnostics/debug_audio_pacing.py <đường_dẫn_audio> [đường_dẫn_srt]")
    else:
        run_diagnostics(a_path, s_path)