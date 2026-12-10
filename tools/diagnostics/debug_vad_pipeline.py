# -*- coding: utf-8 -*-
import os
import sys
import time

# Thiết lập đường dẫn root
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from src.core.types import RuntimePaths, ProcessingOptions
from src.audio import media_io
from src.audio.media_io import get_accurate_audio_duration_ms
from src.engines.model_manager import ModelManager
from src.services.subtitle_service import SubtitleService
from src.processors.chunk_builder import ChunkBuilder

def run_diagnostic(media_path: str = ""):
    print("=" * 70)
    print("🔬 HỆ THỐNG KIỂM TRA CHẨN ĐOÁN VAD & WHISPER PIPELINE")
    print("=" * 70)

    if not media_path:
        # Tự động tìm file video mẫu đầu tiên trong assets/source
        sample_dir = os.path.join("assets", "source")
        if os.path.exists(sample_dir):
            files = [os.path.join(sample_dir, f) for f in os.listdir(sample_dir) if f.lower().endswith((".mp4", ".mkv", ".mp3", ".wav"))]
            if files:
                media_path = files[0]

    if not media_path or not os.path.exists(media_path):
        print(f"❌ Không tìm thấy tệp media để test: {media_path}")
        print("👉 Cách dùng: python tools/diagnostics/debug_vad_pipeline.py <đường_dẫn_tệp_media>")
        return

    dur_ms = get_accurate_audio_duration_ms(media_path)
    print(f"📁 Tệp kiểm tra : {os.path.basename(media_path)}")
    print(f"⏱️ Thời lượng   : {dur_ms} ms ({dur_ms / 1000.0:.2f} giây)")

    # BƯỚC 1: QUÉT SILERO VAD
    print("\n--- [BƯỚC 1] QUÉT VAD PHÁT HIỆN KHOẢNG CÂM LẶNG ---")
    cuts = media_io.detect_silence_ranges(media_path, min_silence_ms=450, speech_pad_ms=150, vad_threshold=0.50)
    print(f"🔍 VAD phát hiện được {len(cuts)} đoạn câm lặng:")
    for idx, (s, e) in enumerate(cuts):
        print(f"   [{idx + 1:02d}] {s:6d} ms -> {e:6d} ms  (Dài: {(e - s) / 1000.0:.2f}s)")

    if not cuts:
        print("⚠️ Không có đoạn câm nào được phát hiện với ngưỡng hiện tại!")

    # BƯỚC 2: KIỂM TRA LÀM CÂM TRONG RAM
    print("\n--- [BƯỚC 2] KIỂM TRA LÀM CÂM MẢNG ÂM THANH TRONG RAM ---")
    chunk_builder = ChunkBuilder()
    paths = RuntimePaths.detect()
    mm = ModelManager(paths.model_dir)
    engine = mm.get_engine()
    service = SubtitleService(engine, chunk_builder)

    audio_muted = service._export_clean_audio_without_cuts(media_path, cuts)
    import numpy as np
    if isinstance(audio_muted, np.ndarray):
        zero_count = int(np.sum(audio_muted == 0.0))
        total_samples = len(audio_muted)
        print(f"✅ Đã tạo mảng âm thanh float32: {total_samples} mẫu (16kHz mono)")
        print(f"✅ Số mẫu bị làm câm (0.0): {zero_count} ({zero_count / total_samples * 100:.1f}% mảng âm thanh)")
    else:
        print(f"❌ THẤT BẠI: Hàm làm câm bị trả về đường dẫn gốc thay vì NumPy array: {audio_muted}")
        return

    # BƯỚC 3: QUÉT WHISPER & KIỂM TRA LỌC CHUNK
    print("\n--- [BƯỚC 3] CHẠY NHẬN DIỆN WHISPER & ĐỐI CHIẾU VẾT CẮT ---")
    available = mm.scan_available_models()
    model_path = ""
    for m_label, m_data in available.items():
        model_path = m_data.get("path", "")
        if model_path: break

    if not model_path:
        print("❌ Không tìm thấy Model Whisper trong thư mục models/!")
        return

    opts = ProcessingOptions(
        model_size=model_path,
        device="auto",
        compute_type="float16",
        vad_filter=True,
        word_timestamps=True
    )

    print(f"🚀 Đang nạp Model [{os.path.basename(model_path)}] và trích xuất...")
    cuts_sec = [(s / 1000.0, e / 1000.0) for s, e in cuts]
    segments_raw, info = engine.transcribe(audio_muted, opts)

    print(f"\n📊 KẾT QUẢ THÔ TỪ WHISPER ({len(segments_raw)} đoạn): ")
    leaked_count = 0
    for seg in segments_raw:
        is_in_cut = any(cs <= ((seg.start + seg.end) / 2.0) <= ce for cs, ce in cuts_sec)
        tag = "🚨 [LỌT VÀO VÙNG CẮT]" if is_in_cut else "   [HỢP LỆ]"
        if is_in_cut:
            leaked_count += 1
        print(f"{tag} [{seg.start:6.2f}s -> {seg.end:6.2f}s] {seg.text}")

    clean_segments = service._filter_segments_by_cuts(segments_raw, cuts_sec)
    print(f"\n🛡️ SAU BỘ LỌC ASR BOUNDARY: Còn lại {len(clean_segments)} / {len(segments_raw)} đoạn")
    print(f"👉 Tổng số đoạn bị triệt tiêu vì lọt vào vùng câm: {leaked_count}")
    print("=" * 70)

if __name__ == '__main__':
    arg_path = sys.argv[1] if len(sys.argv) > 1 else ""
    run_diagnostic(arg_path)
