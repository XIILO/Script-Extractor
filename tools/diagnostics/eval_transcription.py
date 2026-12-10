# -*- coding: utf-8 -*-
"""
Đo ảnh hưởng của tiền xử lý âm thanh lên chất lượng script: chạy Whisper trên từng biến thể (gốc, cắt trầm, khử
ồn, chuẩn hóa độ to, chọn kênh...) rồi so với SRT đã sửa đúng chữ.

Bộ dữ liệu giống tools/diagnostics/eval_segmentation.py: <tên>.<media> + <tên>.ref.srt trong 1 thư mục.
Chỉ số:
- WER: tỉ lệ lỗi chữ (thay + thiếu + thừa) / số chữ đáp án, sau khi bỏ dấu câu và viết thường. Càng thấp càng tốt.
- F1±1 chữ: điểm ngắt khối lúc trích xuất so với đáp án (đáp án phải ngắt khối đúng ý người dùng).
- Thời gian tiền xử lý và chạy Whisper.

Không dùng cache mốc từng từ: mỗi biến thể phải nghe lại audio đã xử lý.

Ví dụ:
    .venv\\Scripts\\python.exe tools\\diagnostics\\eval_transcription.py D:\\bo_clip --presets goc,khu_on,loudnorm --lang vi
"""
import argparse
import json
import os
import re
import sys
import time
import unicodedata

project_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if project_root not in sys.path:
    sys.path.insert(0, project_root)
os.chdir(project_root)
import main  # noqa: F401  (đưa cuBLAS vào PATH như khi chạy app)

from src.audio import filter_chain
from src.core.types import ProcessingOptions, SubtitleBlock, Word
from src.engines.whisper_engine import WhisperEngine
from src.processors.chunk_builder import ChunkBuilder
from src.processors.acoustic_aligner import AcousticAligner
from src.services.subtitle_service import SubtitleService

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from eval_segmentation import MEDIA_EXTS, _f1, gap_indices, load_ref  # noqa: E402


def normalize_words(text: str) -> list:
    """Viết thường, bỏ dấu câu (giữ dấu thanh tiếng Việt), tách theo khoảng trắng."""
    text = unicodedata.normalize("NFC", text.lower())
    text = "".join(ch if ch.isalnum() or ch.isspace() or ch == "'" else " " for ch in text)
    return re.sub(r"\s+", " ", text).strip().split()


def word_errors(ref: list, hyp: list) -> int:
    """Khoảng cách Levenshtein theo chữ (quy hoạch động 2 hàng: RAM O(n))."""
    prev = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, 1):
        cur = [i] + [0] * len(hyp)
        for j, h in enumerate(hyp, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (r != h))
        prev = cur
    return prev[-1]


def transcribe(service: SubtitleService, media: str, opts: ProcessingOptions, samples) -> list:
    """Như app trích xuất (envelope đo trên bản gốc), nhưng Whisper nghe `samples` thay cho tiền xử lý theo cài đặt."""
    original = SubtitleService.__dict__["_preprocess_for_asr"]   # giữ nguyên đối tượng staticmethod để trả lại
    SubtitleService._preprocess_for_asr = staticmethod(lambda *_a, **_k: samples)
    try:
        chunks, _ = service.transcribe_to_chunks(media, opts)
    finally:
        SubtitleService._preprocess_for_asr = original
    return chunks


def main_cli():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder")
    ap.add_argument("--presets", default=",".join(filter_chain.PRESETS),
                    help=f"Các biến thể cách nhau dấu phẩy. Có: {', '.join(filter_chain.PRESETS)}")
    ap.add_argument("--model", default=os.path.join("models", "ctranslate2", "Whisper_v3", "small"))
    ap.add_argument("--lang", default="vi")
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    presets = [p.strip() for p in args.presets.split(",") if p.strip()]
    unknown = [p for p in presets if p not in filter_chain.PRESETS]
    if unknown:
        sys.exit(f"Biến thể không có: {unknown}")
    pairs = []
    for name in sorted(os.listdir(args.folder)):
        base, ext = os.path.splitext(name)
        ref = os.path.join(args.folder, base + ".ref.srt")
        if ext.lower() in MEDIA_EXTS and os.path.isfile(ref):
            pairs.append((os.path.join(args.folder, name), ref))
    if not pairs:
        sys.exit(f"Không thấy cặp <tên>.<media> + <tên>.ref.srt trong {args.folder}")

    opts = ProcessingOptions.from_dict({"model_size": args.model, "language_code": args.lang, "device": "auto",
                                        "compute_type": "float16"})
    service = SubtitleService(WhisperEngine(), ChunkBuilder())
    report, totals = {}, {p: {"err": 0, "ref": 0, "hits": 0, "hyp": 0, "rb": 0, "sec": 0.0} for p in presets}
    for media, ref_path in pairs:
        name = os.path.basename(media)
        ref = load_ref(ref_path)
        ref_words = normalize_words(" ".join(b.text for b in ref))
        print(f"\n{name}  (đáp án: {len(ref)} khối, {len(ref_words)} chữ)")
        print(f"  {'biến thể':16s} {'WER':>6s} {'lỗi':>5s} {'khối':>5s} {'F1±1chữ':>8s} {'lọc':>6s} {'whisper':>8s}")
        report[name] = {}
        for preset in presets:
            t0 = time.time()
            if preset == "goc":
                samples = AcousticAligner.load_audio_samples(media)   # đúng đường app khi tắt tiền xử lý
            else:
                samples = filter_chain.load_samples_16k(media, filter_chain.PRESETS[preset])
            t1 = time.time()
            chunks = transcribe(service, media, opts, samples)
            t2 = time.time()

            hyp_words = normalize_words(" ".join(c["text"] for c in chunks))
            errors = word_errors(ref_words, hyp_words)
            hyp = [SubtitleBlock.from_seconds(c["start"], c["end"], c["text"]) for c in chunks]
            # Mốc từng từ của chính biến thể để quy ranh giới về khe chữ
            words = [w if isinstance(w, Word) else Word(**w) for c in chunks for w in (c.get("words") or [])]
            hb, rb = gap_indices(hyp, words), gap_indices(ref, words)
            hits, _, _, f1_near = _f1(hb, rb, 1)
            wer = errors / max(1, len(ref_words))
            r = {"wer": round(wer, 4), "errors": errors, "blocks": len(hyp), "f1_near": round(f1_near, 3),
                 "filter_sec": round(t1 - t0, 1), "whisper_sec": round(t2 - t1, 1)}
            report[name][preset] = r
            print(f"  {preset:16s} {wer * 100:5.1f}% {errors:5d} {len(hyp):5d} {f1_near:8.2f} "
                  f"{r['filter_sec']:5.1f}s {r['whisper_sec']:7.1f}s")
            t = totals[preset]
            t["err"] += errors; t["ref"] += len(ref_words); t["sec"] += t2 - t0
            t["hits"] += hits; t["hyp"] += len(hb); t["rb"] += len(rb)

    print(f"\nTỔNG ({len(pairs)} clip)")
    print(f"  {'biến thể':16s} {'WER':>6s} {'F1±1chữ':>8s} {'thời gian':>10s}")
    summary = {}
    for preset in presets:
        t = totals[preset]
        wer = t["err"] / max(1, t["ref"])
        p = t["hits"] / t["hyp"] if t["hyp"] else 0.0
        r = t["hits"] / t["rb"] if t["rb"] else 0.0
        f1 = 2 * p * r / (p + r) if p + r else 0.0
        summary[preset] = {"wer": round(wer, 4), "f1_near": round(f1, 3), "sec": round(t["sec"], 1)}
        print(f"  {preset:16s} {wer * 100:5.1f}% {f1:8.2f} {t['sec']:9.1f}s")
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump({"settings": vars(args), "clips": report, "summary": summary}, f, ensure_ascii=False, indent=2)
        print(f"\nĐã lưu: {args.out}")


if __name__ == "__main__":
    main_cli()
