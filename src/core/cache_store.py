# -*- coding: utf-8 -*-
"""
Tiện ích dùng chung cho các kho cache JSON của app (mốc từng từ, dò nhanh ngôn ngữ, sổ liên kết kịch bản).

Ba service từng chép tay cùng một bộ: chuẩn hoá đường dẫn, chữ ký tệp, ghi JSON nguyên tử. Gộp về đây để sửa một
chỗ là cả ba cùng đúng, thay vì ba bản trôi lệch nhau.
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from typing import Optional

from src.core.logger import logger
from src.core.utils import AppEnvironment, clean_unicode_path


def cache_dir(name: str) -> str:
    return os.path.join(AppEnvironment.get_base_dir(), "cache", name)


def canon_path(path: str) -> str:
    return os.path.normcase(os.path.abspath(clean_unicode_path(path)))


def file_signature(path: str, nanos: bool = False) -> Optional[list]:
    """[kích thước, thời điểm sửa]. nanos=True giữ mtime tới nano giây (2 tệp nhỏ tạo trong cùng một giây vẫn khác)."""
    try:
        st = os.stat(clean_unicode_path(path))
        return [st.st_size, st.st_mtime_ns if nanos else int(st.st_mtime)]
    except OSError:
        return None


def write_json_atomic(path: str, payload: dict) -> Optional[str]:
    """
    Ghi ra tệp tạm rồi os.replace: tệp cũ không bị cắt nửa chừng nếu tiến trình chết giữa lúc ghi.

    Tên tệp tạm có pid + thread id vì hai luồng có thể ghi cùng một key (worker trích xuất và UI rechunk dùng chung
    cache); nếu dùng chung một tên ".tmp" thì hai luồng sẽ giẫm lên nhau và os.replace có thể nhận tệp dở.
    Trả None nếu thành công, hoặc chuỗi lỗi để caller log kèm ngữ cảnh của mình.
    """
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp, path)
        return None
    except OSError as err:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        return str(err)


def prune_cache_dir(
    directory: str,
    *,
    max_bytes: int,
    max_age_days: float = 60.0,
) -> tuple[int, int]:
    """
    Dọn thư mục cache đĩa theo chính sách LRU (mtime) + tuổi tối đa:
    1. Xóa các tệp cũ hơn `max_age_days`.
    2. Nếu tổng dung lượng vẫn vượt `max_bytes`, xóa dần từ tệp cũ nhất cho tới dưới ngưỡng.
    Bỏ qua tệp `.tmp` mới (<1 giờ) để không đụng ghi nguyên tử đang diễn ra.
    Trả về `(số_tệp_đã_xóa, tổng_byte_giải_phóng)`.
    """
    if not directory or not os.path.isdir(directory):
        return 0, 0
    now = time.time()
    cutoff = now - max(0.0, float(max_age_days)) * 86400.0 if max_age_days > 0 else 0.0
    entries: list[tuple[float, int, str]] = []
    try:
        with os.scandir(directory) as it:
            for de in it:
                try:
                    if not de.is_file(follow_symlinks=False):
                        continue
                    st = de.stat(follow_symlinks=False)
                    if de.name.endswith(".tmp") and (now - st.st_mtime) < 3600.0:
                        continue
                    entries.append((st.st_mtime, st.st_size, de.path))
                except OSError:
                    continue
    except OSError:
        return 0, 0

    removed = 0
    freed = 0
    kept: list[tuple[float, int, str]] = []
    for mtime, size, path in entries:
        if cutoff > 0.0 and mtime < cutoff:
            try:
                os.unlink(path)
                removed += 1
                freed += size
                continue
            except OSError:
                pass
        kept.append((mtime, size, path))

    total_bytes = sum(item[1] for item in kept)
    if max_bytes >= 0 and total_bytes > max_bytes:
        kept.sort(key=lambda item: item[0])  # Cũ nhất xóa trước (LRU theo mtime)
        for _mtime, size, path in kept:
            if total_bytes <= max_bytes:
                break
            try:
                os.unlink(path)
                removed += 1
                freed += size
                total_bytes -= size
            except OSError:
                continue

    return removed, freed


def prune_all_disk_caches() -> dict[str, tuple[int, int]]:
    """Dọn định kỳ toàn bộ kho cache đĩa của ứng dụng (chạy nền sau khởi động, giới hạn tổng dung lượng)."""
    peak_dir = os.path.join(
        os.environ.get("LOCALAPPDATA") or tempfile.gettempdir(),
        "ScriptExtractorStudio",
        "peak_cache",
    )
    targets = (
        ("word_timings", cache_dir("word_timings"), 50 * 1024 * 1024, 90.0),
        ("language_probe", cache_dir("language_probe"), 10 * 1024 * 1024, 90.0),
        ("scene_cuts", cache_dir("scene_cuts"), 10 * 1024 * 1024, 90.0),
        ("peak_cache", peak_dir, 100 * 1024 * 1024, 60.0),
    )
    stats: dict[str, tuple[int, int]] = {}
    total_removed = 0
    total_freed = 0
    for name, path, budget, age_days in targets:
        cnt, freed = prune_cache_dir(path, max_bytes=budget, max_age_days=age_days)
        stats[name] = (cnt, freed)
        total_removed += cnt
        total_freed += freed
    if total_removed > 0:
        logger.info(
            f"[CacheStore] Đã dọn {total_removed} tệp cache cũ ({total_freed / (1024 * 1024):.1f} MB)."
        )
    return stats
