# -*- coding: utf-8 -*-
"""
Chạy pipeline trích xuất trên media thật và in bảng chẩn đoán (không cần mở app).

    .venv\\Scripts\\python.exe tools\\diagnostics\\clips_report.py "D:\\footage" --limit 5
    .venv\\Scripts\\python.exe tools\\diagnostics\\clips_report.py clip1.mp4 clip2.wav --out output\\bench
    .venv\\Scripts\\python.exe tools\\diagnostics\\clips_report.py "D:\\footage" --model "CTranslate2 - Whisper_v3 - small"

Mục đích: trước khi sửa tiếp phần ASR/chia câu, phải có số trên chính footage của mình (số khối, RTF, câu đầu).
Cột `khối` = 0 là trường hợp từng bị mất trắng; bảng này in rõ để không còn im lặng.
"""
from __future__ import annotations

import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from src.core.types import ProcessingOptions  # noqa: E402
from src.engines.model_manager import ModelManager  # noqa: E402
from src.engines.whisper_engine import WhisperEngine  # noqa: E402
from src.processors.chunk_builder import ChunkBuilder  # noqa: E402
from src.processors.subtitle_formatter import SubtitleFormatter  # noqa: E402
from src.services.subtitle_service import SubtitleService  # noqa: E402

MEDIA_EXT = (".mp4", ".mov", ".mkv", ".m4v", ".avi", ".webm", ".wav", ".mp3", ".m4a", ".flac", ".aac", ".ogg")


def _collect(paths: list[str], limit: int) -> list[str]:
    files: list[str] = []
    for p in paths:
        if os.path.isdir(p):
            for name in sorted(os.listdir(p)):
                if name.lower().endswith(MEDIA_EXT):
                    files.append(os.path.join(p, name))
        elif os.path.isfile(p):
            files.append(p)
    return files[:limit] if limit > 0 else files


def _pick_model(models_dir: str, wanted: str) -> tuple[str, str]:
    available = ModelManager(models_dir).scan_available_models()
    if not available:
        raise SystemExit(f"Không thấy model CTranslate2 nào trong '{models_dir}'. Đặt model vào models/ctranslate2/.")
    if wanted:
        for label, info in available.items():
            if wanted == label or wanted == os.path.basename(info["path"]):
                return label, info["path"]
        raise SystemExit(f"Không khớp model '{wanted}'. Có: {', '.join(available)}")
    # Mặc định chọn model mạnh nhất đang có (turbo) vì mục đích của tool là đo chất lượng thật;
    # muốn chạy nhanh để thử đường ống thì truyền --model small.
    for key in ("turbo", "small"):
        for label, info in available.items():
            if key in label.lower():
                return label, info["path"]
    label = next(iter(available))
    return label, available[label]["path"]


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    ap = argparse.ArgumentParser(description="Bảng chẩn đoán trích xuất trên media thật")
    ap.add_argument("paths", nargs="+", help="Tệp hoặc thư mục media")
    ap.add_argument("--limit", type=int, default=0, help="Chỉ lấy N tệp đầu (0 = tất cả)")
    ap.add_argument("--model", default="", help="Nhãn hoặc tên thư mục model (mặc định: small nếu có)")
    ap.add_argument("--models-dir", default=os.path.join(os.getcwd(), "models"))
    ap.add_argument("--device", default="auto", choices=("auto", "cpu", "cuda"))
    ap.add_argument("--compute", default="int8")
    ap.add_argument("--out", default="", help="Thư mục ghi .srt để so sánh giữa các lần chạy")
    ap.add_argument("--verbose", action="store_true", help="In cả log INFO của pipeline (mặc định chỉ WARNING)")
    args = ap.parse_args()

    if not args.verbose:
        import logging
        from src.core.logger import logger
        for handler in logger.handlers:
            if not isinstance(handler, logging.FileHandler):
                handler.setLevel(logging.WARNING)

    files = _collect(args.paths, args.limit)
    if not files:
        raise SystemExit("Không tìm thấy tệp media nào.")

    label, model_path = _pick_model(args.models_dir, args.model)
    print(f"Model: {label}  ({model_path})")
    print(f"Thiết bị: {args.device} / {args.compute}\n")

    options = ProcessingOptions(model_size=model_path, device=args.device, compute_type=args.compute)
    engine = WhisperEngine()
    service = SubtitleService(engine=engine, chunk_builder=ChunkBuilder())
    if args.out:
        os.makedirs(args.out, exist_ok=True)

    header = f"{'#':>2}  {'tệp':<34} {'dài':>7} {'khối':>5} {'giây':>7} {'RTF':>5}  câu đầu"
    print(header)
    print("-" * len(header))

    zero: list[str] = []
    for idx, path in enumerate(files, 1):
        name = os.path.basename(path)
        t0 = time.perf_counter()
        try:
            chunks, duration = service.transcribe_to_chunks(path, options)
        except Exception as err:
            print(f"{idx:>2}  {name[:34]:<34} {'':>7} {'LỖI':>5}  {err}")
            continue
        elapsed = time.perf_counter() - t0
        rtf = elapsed / duration if duration > 0 else 0.0
        sample = (chunks[0]["text"][:40] if chunks else "")
        print(f"{idx:>2}  {name[:34]:<34} {duration:>6.1f}s {len(chunks):>5} {elapsed:>6.1f}s {rtf:>5.2f}  {sample}")
        if not chunks:
            zero.append(name)
        if args.out and chunks:
            srt_path = os.path.join(args.out, os.path.splitext(name)[0] + ".srt")
            with open(srt_path, "w", encoding="utf-8", newline="\n") as f:
                SubtitleFormatter.to_srt(f, chunks)

    engine.release()
    if zero:
        print(f"\nCẢNH BÁO: {len(zero)} tệp ra 0 khối -> {', '.join(zero)}")
        print("Kiểm tra theo thứ tự: file có tiếng thoại không, vùng In/Out/keep_ms, và log [CHUNK] trong logs/app.log.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
