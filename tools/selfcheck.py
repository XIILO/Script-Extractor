# -*- coding: utf-8 -*-
"""
Kiểm tra nhanh các bất biến thuần (không cần model/audio/GPU). Chạy sau mỗi lần sửa phần lõi:

    .venv\\Scripts\\python.exe tools\\selfcheck.py

Khác với tools\\regression.py (so snapshot đầu ra), file này khẳng định các quy tắc đã từng bị lệch giữa
menu và handler, và các bất biến của kho cache.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import threading

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.core.cache_store import write_json_atomic  # noqa: E402
from src.services.timeline_mapping import video_export_spans  # noqa: E402

_fail = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global _fail
    if not ok:
        _fail += 1
    print(("OK   " if ok else "FAIL ") + name + (f"  [{detail}]" if detail and not ok else ""))


def _clip(path: str, start: int, end: int, *, video: bool = True, disabled: bool = False,
          in_ms: int = 0, speed: float = 1.0) -> dict:
    return {"path": path, "start_ms": start, "end_ms": end, "has_video": video,
            "disabled": disabled, "in_ms": in_ms, "speed": speed}


def test_video_spans() -> None:
    # Vùng chạm 1 clip video + 1 clip audio-only: chỉ còn 1 đoạn video (trước đây menu bật nhưng handler từ chối)
    clips = [_clip("a.mp4", 0, 10_000), _clip("b.wav", 0, 10_000, video=False)]
    check("video_spans: audio-only cùng vùng không tính", len(video_export_spans(clips, 0, 10_000)) == 1)

    # 2 clip liên kết V1+A1 cùng media, cùng đoạn: khử trùng còn 1 (trước đây menu tắt)
    clips = [_clip("a.mp4", 0, 10_000), _clip("a.mp4", 0, 10_000)]
    check("video_spans: V1+A1 liên kết khử trùng", len(video_export_spans(clips, 0, 10_000)) == 1)

    # 2 video khác nhau trong vùng: không ghép SRT được
    clips = [_clip("a.mp4", 0, 10_000), _clip("b.mp4", 10_000, 20_000)]
    check("video_spans: 2 video khác nhau = 2", len(video_export_spans(clips, 0, 20_000)) == 2)

    # Vùng nằm ngoài mọi clip
    check("video_spans: ngoài vùng = 0", len(video_export_spans(clips, 30_000, 40_000)) == 0)

    # Clip bị tắt không được tính
    check("video_spans: clip disabled bị loại",
          len(video_export_spans([_clip("a.mp4", 0, 10_000, disabled=True)], 0, 10_000)) == 0)

    # Trim + tốc độ: giờ media = in_ms + (g - start) * speed
    span = video_export_spans([_clip("a.mp4", 0, 10_000, in_ms=5_000, speed=2.0)], 0, 5_000)[0]
    check("video_spans: trim+tốc độ quy đổi đúng", span[1:] == (5_000, 15_000), str(span))

    # Không có range (xuất cả clip)
    check("video_spans: không range = cả clip",
          len(video_export_spans([_clip("a.mp4", 0, 10_000)], None, None)) == 1)


def test_cache() -> None:
    d = tempfile.mkdtemp(prefix="stt_selfcheck_")
    try:
        p = os.path.join(d, "x.json")
        check("write_json: thành công trả None", write_json_atomic(p, {"a": 1, "việt": "ổn"}) is None)
        check("write_json: nội dung đúng",
              json.load(open(p, encoding="utf-8")) == {"a": 1, "việt": "ổn"})

        # Lỗi phải trả về chuỗi (để log kèm ngữ cảnh), không im lặng
        blocker = os.path.join(d, "blocker")
        open(blocker, "w").close()
        err = write_json_atomic(os.path.join(blocker, "y.json"), {"a": 1})
        check("write_json: lỗi trả chuỗi", bool(err), str(err))

        # 2 luồng ghi cùng key: tệp cuối phải là JSON hợp lệ (không bị trộn)
        target = os.path.join(d, "race.json")
        def writer(base: int) -> None:
            for i in range(40):
                write_json_atomic(target, {"n": base + i})
        ts = [threading.Thread(target=writer, args=(base,)) for base in (0, 1000)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        check("write_json: 2 luồng cùng key vẫn hợp lệ", isinstance(json.load(open(target, encoding="utf-8"))["n"], int))
    finally:
        shutil.rmtree(d, ignore_errors=True)


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    test_video_spans()
    test_cache()
    print()
    print("TẤT CẢ OK" if _fail == 0 else f"CÓ {_fail} KIỂM TRA THẤT BẠI")
    return 0 if _fail == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
