# -*- coding: utf-8 -*-
"""Gộp các bản ghi undo của CÙNG một thao tác người dùng thành 1 bước.

Vì sao cần: một thao tác (vd cắt caption trên track) được ghi vào nhiều "miền" lịch sử khác nhau
(`script`, `timeline`, `pool`) — mỗi miền tự chụp snapshot. Trước đây Ctrl+Z phải bấm 2-3 lần vì
mỗi bản ghi là một bước. Các bản ghi phụ này xảy ra gần như tức thời (cùng một lượt event-loop,
cách nhau vài ms), còn hai thao tác thật của người dùng luôn cách nhau hàng trăm ms.

Quy tắc: bản ghi KHÁC miền đến trong vòng `window_ms` kể từ bản ghi trước được coi là phụ và bị bỏ.
Cùng miền thì luôn được ghi (mỗi thao tác thật vẫn có bước riêng).
"""
from __future__ import annotations


class UndoGestureCoalescer:
    """Bộ lọc bản ghi undo theo thời gian, thuần logic (dễ test, không phụ thuộc Qt)."""

    def __init__(self, window_ms: float = 250.0):
        self.window_ms = float(window_ms)
        self._last_ts: float | None = None
        self._last_domain: str = ""

    def reset(self) -> None:
        self._last_ts = None
        self._last_domain = ""

    def should_record(self, domain: str, now_ms: float) -> bool:
        """True nếu cần thêm một bước undo cho `domain`; False nếu đây là bản ghi phụ."""
        last_ts, last_domain = self._last_ts, self._last_domain
        # Luôn cập nhật mốc: chuỗi bản ghi phụ liên tiếp vẫn chỉ tính từ bản ghi được giữ gần nhất
        if last_ts is not None and domain != last_domain and (now_ms - last_ts) < self.window_ms:
            self._last_domain = last_domain          # giữ miền đã ghi, nuốt bản ghi phụ
            return False
        self._last_ts = now_ms
        self._last_domain = domain
        return True
