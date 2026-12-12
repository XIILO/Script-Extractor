# -*- coding: utf-8 -*-
"""Khoá dạng @staticmethod của 2 hàm nóng nhất trong ChunkBuilder.

Vì sao cần test này: `fast-anything` chỉ port được hàm module-level, `@staticmethod` và
`@classmethod` sang Rust; `_calculate_chunk_loss` + `_optimal_partition_dag` chiếm ~46%
thời gian chunking. Ai đó đổi lại thành instance method thì mất khả năng port mà không
có dấu hiệu nào khác báo.
"""
from __future__ import annotations

import inspect

from src.core.types import Word
from src.processors.chunk_builder import ChunkBuilder

_HOT_METHODS = ("_calculate_chunk_loss", "_optimal_partition_dag")


def test_hot_methods_are_static():
    for name in _HOT_METHODS:
        raw = inspect.getattr_static(ChunkBuilder, name)
        assert isinstance(raw, staticmethod), f"{name} phải là @staticmethod (điều kiện để port sang Rust)"


def _words(text: str, start: float = 0.0, step: float = 0.25) -> list[Word]:
    return [
        Word(start=start + i * step, end=start + (i + 1) * step, word=token)
        for i, token in enumerate(text.split())
    ]


def test_optimal_partition_keeps_every_word_in_order():
    """Gọi tĩnh (không cần instance) vẫn chia đúng: đủ từ, đúng thứ tự, tôn trọng trần số từ."""
    words = _words(
        "Chào các bạn nhỏ, hôm nay chúng ta cùng xếp ba lô nhé. "
        "Bên trong có một quyển vở và một cây thước."
    )
    max_words = 6
    chunks = ChunkBuilder._optimal_partition_dag(
        words=words,
        max_words=max_words,
        acoustic_pause_indices=set(),
        envelope=None,
        use_punctuation=True,
    )

    assert [w for chunk in chunks for w in chunk] == words, "không được mất hay đảo thứ tự từ"
    assert all(chunks), "không sinh khối rỗng"
    assert len(chunks) > 1, "câu có dấu câu phải bị chẻ thành nhiều khối"
    # Chunker cho phép vượt 1 từ khi từ cuối kết câu/kết vế, không bao giờ vượt quá max_words + 1
    assert all(len(chunk) <= max_words + 1 for chunk in chunks)


def test_optimal_partition_still_callable_through_instance():
    """Nhánh `self._optimal_partition_dag(...)` trong build() phải còn chạy được."""
    words = _words("Một câu ngắn để kiểm tra lời gọi qua instance.")
    via_instance = ChunkBuilder()._optimal_partition_dag(
        words=words,
        max_words=4,
        acoustic_pause_indices=set(),
        envelope=None,
        use_punctuation=True,
    )
    assert [w for chunk in via_instance for w in chunk] == words
