# -*- coding: utf-8 -*-
"""
Chấm điểm thuật toán ngắt khối phụ đề so với SRT chuẩn do người dùng ngắt tay.

Bộ dữ liệu: 1 thư mục, mỗi clip gồm tệp media (wav/mp3/mp4...) và tệp cùng tên đuôi `.ref.srt`.
    phong_van_01.mp4 + phong_van_01.ref.srt

So "ngắt sau chữ nào": mỗi ranh giới khối (giữa end khối trước và start khối sau) được quy về khe giữa 2 chữ
gần nhất theo mốc từng từ của Whisper, rồi so khe với khe. Không so theo mili-giây vì cùng 1 khoảng lặng, người ngắt
tay hay đặt ngay đầu chữ sau còn máy đặt ở tâm khoảng lặng: lệch vài trăm ms nhưng cùng 1 chỗ ngắt.
Báo cả F1 khớp đúng khe và F1 cho phép lệch 1 chữ, kèm số khối vi phạm chuẩn đọc (tốc độ đọc, độ dài).

Mốc từng từ lấy từ cache (word_timing_store); chưa có thì chạy Whisper 1 lần rồi lưu cache.

Ví dụ:
    .venv\\Scripts\\python.exe tools\\diagnostics\\eval_segmentation.py D:\\bo_clip --dwell 40,80,120 --out ket_qua.json
"""
import argparse
import json
import os
import sys

project_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if project_root not in sys.path:
    sys.path.insert(0, project_root)
os.chdir(project_root)
import main  # noqa: F401  (đưa cuBLAS vào PATH như khi chạy app)

from src.core.types import SubtitleBlock, TranscriptionSegment, ProcessingOptions
from src.processors.acoustic_aligner import AcousticAligner
from src.processors.chunk_builder import ChunkBuilder
from src.processors.subtitle_formatter import SubtitleFormatter
from src.services import word_timing_store

MEDIA_EXTS = (".wav", ".mp3", ".m4a", ".flac", ".aac", ".mp4", ".mov", ".mkv")
SEGMENT_GAP_SEC = 1.2      # Như rechunk theo số từ: khoảng im > 1.2s tách thành đoạn riêng
MAX_CPS, MAX_LINE_CHARS = 20.0, 42
MIN_DUR, MAX_DUR = 1.0, 7.0


def load_ref(path: str) -> list:
    with open(path, encoding="utf-8-sig") as f:
        return [b for b in (SubtitleBlock.from_dict(d) for d in SubtitleFormatter.parse_srt(f.read()))
                if not b.is_metadata and b.text.strip()]


def get_words(media: str, model: str, lang: str) -> list:
    words = word_timing_store.load(media)
    if words:
        return words
    from src.engines.whisper_engine import WhisperEngine
    from src.services.subtitle_service import SubtitleService
    print(f"  (chưa có cache mốc từng từ, chạy Whisper: {os.path.basename(media)})")
    opts = ProcessingOptions.from_dict({"model_size": model, "language_code": lang, "device": "auto",
                                        "compute_type": "float16"})
    chunks, _ = SubtitleService(WhisperEngine(), ChunkBuilder()).transcribe_to_chunks(media, opts)
    word_timing_store.save(media, chunks)
    return word_timing_store.load(media) or [w for c in chunks for w in (c.get("words") or [])]


def split_segments(words: list) -> list:
    segs, cur = [], [words[0]]
    for w in words[1:]:
        if w.start - cur[-1].end > SEGMENT_GAP_SEC:
            segs.append(cur)
            cur = [w]
        else:
            cur.append(w)
    segs.append(cur)
    return segs


def system_extraction(words: list, media: str) -> list:
    """Như lúc trích xuất: ChunkBuilder có audio."""
    segs = [TranscriptionSegment(start=s[0].start, end=s[-1].end, text=" ".join(w.word for w in s), words=s)
            for s in split_segments(words)]
    chunks = ChunkBuilder().build(segments=segs, max_words=15, max_lines=2, language="vi", mode="natural",
                                  time_offset=0.0, min_pause_duration=0.05, energy_drop_ratio=0.5,
                                  use_punctuation_break=True, timestamp_offset_start=0.0,
                                  timestamp_offset_end=0.0, audio_source=media)
    return [SubtitleBlock.from_seconds(c["start"], c["end"], c["text"]) for c in chunks if c.get("text", "").strip()]


def system_smart(words: list, envelope, dwell_ms: int, drop: float) -> list:
    """Rechunk nhịp thở trên mỗi đoạn liền (giả lập người dùng gộp hết rồi bấm Tái cấu trúc)."""
    out = []
    for s in split_segments(words):
        block = SubtitleBlock.from_seconds(s[0].start, s[-1].end, " ".join(w.word.strip() for w in s), words=s)
        out.extend(AcousticAligner.split_block_by_smart_pacing(block, envelope, min_dwell_sec=dwell_ms / 1000.0,
                                                               drop_ratio_thresh=drop))
    return out


def gap_indices(blocks: list, words: list) -> list:
    """Chỉ số khe chữ (ngắt giữa chữ k và k+1) của từng ranh giới khối."""
    if len(words) < 2:
        return []
    gaps = [(words[k].end, words[k + 1].start) for k in range(len(words) - 1)]
    result = []
    for a, b in zip(blocks, blocks[1:]):
        lo, hi = min(a.end_ms, b.start_ms) / 1000.0, max(a.end_ms, b.start_ms) / 1000.0
        # Khe gần nhất với khoảng ranh giới (0 nếu chồng lên nhau)
        result.append(min(range(len(gaps)), key=lambda k: max(0.0, max(lo, min(gaps[k])) - min(hi, max(gaps[k])))))
    return result


def _f1(hb: list, rb: list, tol_words: int) -> tuple:
    used, hits = set(), 0
    for h in hb:
        best = min((j for j in range(len(rb)) if j not in used and abs(rb[j] - h) <= tol_words),
                   key=lambda j: abs(rb[j] - h), default=None)
        if best is not None:
            used.add(best)
            hits += 1
    p = hits / len(hb) if hb else (1.0 if not rb else 0.0)
    r = hits / len(rb) if rb else 1.0
    return hits, p, r, (2 * p * r / (p + r) if p + r else 0.0)


def score(hyp: list, ref: list, words: list) -> dict:
    hb, rb = gap_indices(hyp, words), gap_indices(ref, words)
    hits, p, r, f1 = _f1(hb, rb, 0)
    _, _, _, f1_near = _f1(hb, rb, 1)
    viol = 0
    for b in hyp:
        dur = max(0.001, (b.end_ms - b.start_ms) / 1000.0)
        chars = len(b.text.replace("\n", ""))
        if (chars / dur > MAX_CPS or dur < MIN_DUR or dur > MAX_DUR
                or any(len(line) > MAX_LINE_CHARS for line in b.text.split("\n"))):
            viol += 1
    return {"blocks": len(hyp), "ref_blocks": len(ref), "hits": hits, "precision": round(p, 3),
            "recall": round(r, 3), "f1": round(f1, 3), "f1_near": round(f1_near, 3), "violations": viol}


def main_cli():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder")
    ap.add_argument("--dwell", default="120", help="Các ngưỡng đáy (ms) cần thử, cách nhau dấu phẩy")
    ap.add_argument("--drop", type=float, default=0.45)
    ap.add_argument("--model", default=os.path.join("models", "ctranslate2", "Whisper_v3", "small"))
    ap.add_argument("--lang", default="vi")
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    dwells = [int(x) for x in args.dwell.split(",") if x.strip()]
    pairs = []
    for name in sorted(os.listdir(args.folder)):
        base, ext = os.path.splitext(name)
        ref = os.path.join(args.folder, base + ".ref.srt")
        if ext.lower() in MEDIA_EXTS and os.path.isfile(ref):
            pairs.append((os.path.join(args.folder, name), ref))
    if not pairs:
        sys.exit(f"Không thấy cặp <tên>.<media> + <tên>.ref.srt trong {args.folder}")

    systems = ["trich_xuat"] + [f"nhip_tho_{d}ms" for d in dwells]
    report, totals = {}, {s: {"hits": 0, "hyp": 0, "ref": 0, "viol": 0, "blocks": 0} for s in systems}
    for media, ref_path in pairs:
        name = os.path.basename(media)
        ref = load_ref(ref_path)
        words = get_words(media, args.model, args.lang)
        env = AcousticAligner.create_envelope(AcousticAligner.load_audio_samples(media))
        results = {"trich_xuat": score(system_extraction(words, media), ref, words)}
        for d in dwells:
            results[f"nhip_tho_{d}ms"] = score(system_smart(words, env, d, args.drop), ref, words)
        report[name] = results
        print(f"\n{name}  (đáp án: {len(ref)} khối)")
        print(f"  {'hệ thống':16s} {'khối':>5s} {'đúng':>5s} {'chính xác':>10s} {'độ phủ':>7s} {'F1':>6s} {'F1±1chữ':>8s} {'vi phạm chuẩn':>14s}")
        for s in systems:
            r = results[s]
            print(f"  {s:16s} {r['blocks']:5d} {r['hits']:5d} {r['precision']:10.2f} {r['recall']:7.2f} {r['f1']:6.2f} {r['f1_near']:8.2f} {r['violations']:14d}")
            t = totals[s]
            t["hits"] += r["hits"]; t["hyp"] += max(0, r["blocks"] - 1); t["ref"] += max(0, r["ref_blocks"] - 1)
            t["viol"] += r["violations"]; t["blocks"] += r["blocks"]

    print(f"\nTỔNG ({len(pairs)} clip)")
    print(f"  {'hệ thống':16s} {'chính xác':>10s} {'độ phủ':>7s} {'F1':>6s} {'% vi phạm chuẩn':>16s}")
    summary = {}
    for s in systems:
        t = totals[s]
        p = t["hits"] / t["hyp"] if t["hyp"] else 0.0
        r = t["hits"] / t["ref"] if t["ref"] else 0.0
        f1 = 2 * p * r / (p + r) if p + r else 0.0
        vr = t["viol"] / t["blocks"] if t["blocks"] else 0.0
        summary[s] = {"precision": round(p, 3), "recall": round(r, 3), "f1": round(f1, 3), "violation_rate": round(vr, 3)}
        print(f"  {s:16s} {p:10.2f} {r:7.2f} {f1:6.2f} {vr * 100:15.0f}%")
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump({"settings": vars(args), "clips": report, "summary": summary}, f, ensure_ascii=False, indent=2)
        print(f"\nĐã lưu: {args.out}")


if __name__ == "__main__":
    main_cli()
