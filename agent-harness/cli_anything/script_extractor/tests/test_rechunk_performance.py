# -*- coding: utf-8 -*-
"""Kiểm thử hồi quy cho tối ưu hoá tốc độ Rechunk và gom cửa sổ CTCForcedAligner."""
from __future__ import annotations

import os
from unittest.mock import patch

import numpy as np

from src.core.types import SubtitleBlock, Word
from src.engines.ctc_aligner import CTCForcedAligner
from src.services.subtitle_document_service import SubtitleDocumentService
from src.ui.panels.scripteditor.rechunk_dialog import quick_config


def test_quick_config_respects_mms_override_and_sets_only_missing():
    cfg_auto = quick_config("smart", "all", use_mms_align=False)
    assert cfg_auto["use_mms_align"] is False
    assert cfg_auto["mms_only_missing_words"] is True

    cfg_manual = quick_config("smart", "all", use_mms_align=True)
    assert cfg_manual["use_mms_align"] is True
    assert cfg_manual["mms_only_missing_words"] is True


def test_mms_only_missing_words_skips_already_aligned_blocks(tmp_path):
    wav_path = str(tmp_path / "dummy.wav")
    with open(wav_path, "wb") as f:
        f.write(b"RIFF")

    blocks = [
        SubtitleBlock.from_seconds(
            0.0,
            2.0,
            "Xin chao cac ban",
            words=[
                Word(start=0.0, end=0.4, word="Xin"),
                Word(start=0.4, end=0.8, word="chao"),
                Word(start=0.8, end=1.2, word="cac"),
                Word(start=1.2, end=1.8, word="ban"),
            ],
        ),
        SubtitleBlock.from_seconds(2.2, 4.2, "Day la cau chua co moc tu"),
    ]
    samples = np.zeros(16000 * 5, dtype=np.int16)

    called_texts = []

    class _FakeAligner:
        def __init__(self, *_a, **_kw):
            pass

        @staticmethod
        def is_available(_root):
            return True

        @staticmethod
        def default_model_dir(root):
            return os.path.join(root, "aligner", "mms_fa")

        def align_blocks(self, _audio, subset):
            called_texts.extend(b.text for b in subset)
            return [
                SubtitleBlock.from_seconds(
                    2.2,
                    4.2,
                    subset[0].text,
                    words=[
                        Word(start=2.2, end=2.5, word="Day"),
                        Word(start=2.5, end=2.7, word="la"),
                        Word(start=2.7, end=3.0, word="cau"),
                        Word(start=3.0, end=3.3, word="chua"),
                        Word(start=3.3, end=3.5, word="co"),
                        Word(start=3.5, end=3.8, word="moc"),
                        Word(start=3.8, end=4.1, word="tu"),
                    ],
                )
            ]

    with patch("src.audio.media_io.decode_pcm16_range", return_value=samples), \
         patch("src.engines.ctc_aligner.CTCForcedAligner", _FakeAligner):
        SubtitleDocumentService.rechunk_blocks(
            blocks,
            [wav_path],
            method="smart",
            use_mms_align=True,
            mms_only_missing_words=True,
            auto_snap=False,
        )

    assert called_texts == ["Day la cau chua co moc tu"]


def test_viterbi_align_single_pass_and_grouped_windows():
    # Kiểm thử _viterbi_align lượt đơn O(T)
    T, V = 40, 10
    lp = np.full((T, V), -5.0, dtype=np.float32)
    lp[:15, 1] = -0.1
    lp[15:20, 0] = -0.1
    lp[20:35, 2] = -0.1
    lp[35:, 0] = -0.1
    spans = CTCForcedAligner._viterbi_align(lp, [1, 2], blank_id=0)
    assert len(spans) == 2
    assert spans[0][0] <= spans[0][1] <= spans[1][0] <= spans[1][1]
    assert spans[0][2] > 0.5 and spans[1][2] > 0.5

    # Kiểm thử gom cửa sổ _align_grouped_windows chỉ gọi _run_window_log_probs 1 lần cho 2 khối gần nhau
    aligner = CTCForcedAligner.__new__(CTCForcedAligner)
    aligner._vocab = {c: idx + 1 for idx, c in enumerate("abcdefghijklmnopqrstuvwxyz")}
    aligner._blank_id = 0

    run_calls = []

    def fake_run(_audio, s_pad, e_pad):
        run_calls.append((s_pad, e_pad))
        frames = max(20, int(round((e_pad - s_pad) * 50)))
        mat = np.full((frames, 30), -4.0, dtype=np.float32)
        mat[:, 0] = -0.5
        return mat

    aligner._run_window_log_probs = fake_run
    audio = np.zeros(16000 * 10, dtype=np.float32)
    blocks = [
        SubtitleBlock.from_seconds(0.5, 2.0, "hello world"),
        SubtitleBlock.from_seconds(2.3, 4.0, "test block"),
    ]
    out = aligner.align_blocks(audio, blocks)
    assert len(run_calls) == 1
    assert len(out) == 2
    assert len(out[0].words) == 2
    assert len(out[1].words) == 2
    assert 0.2 <= out[0].words[0].start <= out[0].words[-1].end <= 2.35
    assert 2.0 <= out[1].words[0].start <= out[1].words[-1].end <= 4.35
