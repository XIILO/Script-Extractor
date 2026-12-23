# -*- coding: utf-8 -*-
"""Unit tests cho 6 nâng cấp độ chính xác & tốc độ MMS + Acoustic Pipeline."""
from __future__ import annotations

import json
import numpy as np
import pytest

from src.audio.acoustic_inspector import inspect_subtitles_with_acoustics
from src.audio.envelope import create_envelope
from src.core.types import SubtitleBlock, Word, shift_words
from src.engines.ctc_aligner import CTCForcedAligner, _detect_vi_context, _expand_numeric_token
from src.processors.acoustic_aligner import AcousticAligner
from src.services import word_timing_store


def test_voice_band_rms_strips_bass_bgm_and_splits_cleanly():
    # Audio 16kHz có tiếng bass/ù điều hoà 80Hz liên tục (biên độ lớn 0.35) + 2 cụm giọng nói 1000Hz cách nhau 420ms
    sr = 16000
    dur = 2.4
    t = np.linspace(0.0, dur, int(sr * dur), endpoint=False)
    sig = 0.35 * np.sin(2 * np.pi * 80.0 * t)  # bass/ù nền liên tục
    sig[int(0.15 * sr):int(0.85 * sr)] += 0.28 * np.sin(2 * np.pi * 1000.0 * t[int(0.15 * sr):int(0.85 * sr)])
    sig[int(1.27 * sr):int(2.00 * sr)] += 0.28 * np.sin(2 * np.pi * 1000.0 * t[int(1.27 * sr):int(2.00 * sr)])
    pcm_i16 = np.clip(sig * 32767.0, -32767, 32767).astype(np.int16)

    env = create_envelope(pcm_i16)
    assert env is not None and env.voice_rms is not None and env.high_rms is not None

    # Trong khoảng lặng thoại [0.95s..1.18s], RMS toàn dải vẫn rất cao do bass 80Hz, nhưng voice_rms tụt gần 0!
    pause_slice = slice(95, 118)
    assert float(np.mean(env.rms[pause_slice])) > 0.20
    assert float(np.mean(env.voice_rms[pause_slice])) < 0.02

    # Không cần FireRedVAD, Smart Pacing MMS vẫn tách chuẩn xác xuyên qua nền bass 80Hz!
    words = [
        Word(0.15, 0.38, "tiếng"),
        Word(0.40, 0.62, "nhạc"),
        Word(0.64, 0.85, "trầm"),
        Word(1.27, 1.50, "nhưng"),
        Word(1.52, 1.75, "vẫn"),
        Word(1.77, 2.00, "tách"),
    ]
    blk = SubtitleBlock.from_seconds(
        0.15, 2.05, "tiếng nhạc trầm nhưng vẫn tách", words=words, words_source="mms",
    )
    parts = AcousticAligner.split_block_by_smart_pacing(blk, env, min_dwell_sec=0.080)
    assert [p.text for p in parts] == ["tiếng nhạc trầm", "nhưng vẫn tách"]
    assert parts[1].start_ms == 1270


def test_fricative_high_band_onset_refinement_pulls_only_voiceless_fricatives():
    sr = 16000
    dur = 2.4
    t = np.linspace(0.0, dur, int(sr * dur), endpoint=False)
    sig = np.zeros_like(t, dtype=np.float32)
    # Cụm 1 [0.10..0.70]: giọng 800Hz
    sig[int(0.10 * sr):int(0.70 * sr)] = 0.25 * np.sin(2 * np.pi * 800.0 * t[int(0.10 * sr):int(0.70 * sr)])
    # Cụm 2 mở đầu bằng "xin" (phụ âm xát 'x'): hơi xát 4000Hz xuất hiện sớm 30ms ở [1.17..1.20], nguyên âm [1.20..1.80]
    sig[int(1.17 * sr):int(1.20 * sr)] = 0.12 * np.sin(2 * np.pi * 4000.0 * t[int(1.17 * sr):int(1.20 * sr)])
    sig[int(1.20 * sr):int(1.80 * sr)] = 0.25 * np.sin(2 * np.pi * 800.0 * t[int(1.20 * sr):int(1.80 * sr)])
    env = create_envelope(sig)
    assert env is not None and env.high_rms is not None

    words_fric = [
        Word(0.10, 0.30, "hôm"),
        Word(0.32, 0.50, "nay"),
        Word(0.52, 0.70, "đẹp"),
        Word(1.20, 1.40, "xin"),
        Word(1.42, 1.60, "chào"),
        Word(1.62, 1.80, "bạn"),
    ]
    blk_fric = SubtitleBlock.from_seconds(
        0.10, 1.85, "hôm nay đẹp xin chào bạn", words=words_fric, words_source="mms",
    )
    parts_fric = AcousticAligner.split_block_by_smart_pacing(blk_fric, env, min_dwell_sec=0.080)
    assert [p.text for p in parts_fric] == ["hôm nay đẹp", "xin chào bạn"]
    # "xin" được lùi nhẹ để ôm trọn tiếng xát 4000Hz (từ 1200ms -> ~1160..1180ms), tối đa 40ms
    assert 1160 <= parts_fric[1].start_ms <= 1185

    # Từ bắt đầu bằng nguyên âm ("ăn"): không được kéo lùi dù có nhiễu cao tần trước đó
    words_vowel = [
        Word(0.10, 0.30, "hôm"),
        Word(0.32, 0.50, "nay"),
        Word(0.52, 0.70, "đẹp"),
        Word(1.20, 1.40, "ăn"),
        Word(1.42, 1.60, "cơm"),
        Word(1.62, 1.80, "nha"),
    ]
    blk_vowel = SubtitleBlock.from_seconds(
        0.10, 1.85, "hôm nay đẹp ăn cơm nha", words=words_vowel, words_source="mms",
    )
    parts_vowel = AcousticAligner.split_block_by_smart_pacing(blk_vowel, env, min_dwell_sec=0.080)
    assert parts_vowel[1].start_ms == 1200


def test_spoken_numeric_expansion_vietnamese_and_english_preserves_display_tokens():
    assert _detect_vi_context(["giá", "250k", "năm", "2026"]) is True
    assert _detect_vi_context(["price", "$100", "in", "2026"]) is False

    assert "hai tram nam muoi" in _expand_numeric_token("250", is_vi=True)
    assert "phan tram" in _expand_numeric_token("50%", is_vi=True)
    assert "phay" in _expand_numeric_token("3.5", is_vi=True)
    assert "nghin" in _expand_numeric_token("10k", is_vi=True)
    assert "gio" in _expand_numeric_token("12:30", is_vi=True)
    assert "do la" in _expand_numeric_token("$100", is_vi=True)

    assert "two hundred fifty" in _expand_numeric_token("250", is_vi=False)
    assert "twenty twenty six" in _expand_numeric_token("2026", is_vi=False)
    assert "percent" in _expand_numeric_token("50%", is_vi=False)
    assert "point" in _expand_numeric_token("3.5", is_vi=False)
    assert "dollars" in _expand_numeric_token("$100", is_vi=False)

    aligner = CTCForcedAligner.__new__(CTCForcedAligner)
    aligner._vocab = {c: idx + 1 for idx, c in enumerate("abcdefghijklmnopqrstuvwxyz")}
    aligner._blank_id = 0
    assert aligner.is_alignable_text("250k 50%") is True

    # Chạy _align_from_log_probs với câu chứa số -> token "250k" và "50%" được căn thật (có probability != None)
    # và giữ nguyên chữ hiển thị gốc
    T = 120
    lp = np.full((T, 30), -4.0, dtype=np.float32)
    lp[:, 0] = -0.4
    out = aligner._align_from_log_probs(lp, 0.0, 2.4, 0.0, 2.4, ["giá", "250k", "giảm", "50%"])
    assert [w.word for w in out] == ["giá", "250k", "giảm", "50%"]
    assert all(w.probability is not None for w in out)


def test_viterbi_star_token_absorbs_leading_and_trailing_garbage():
    # 0..14: tạp âm/tiếng cười (token 9 cao, blank & target cực thấp -9.0)
    # 15..29: ký tự 1; 30..34: blank; 35..49: ký tự 2
    # 50..64: tạp âm cuối (token 9 cao, blank & target cực thấp -9.0)
    T, V = 65, 12
    lp = np.full((T, V), -9.0, dtype=np.float32)
    lp[0:15, 9] = -0.1
    lp[15:30, 1] = -0.1
    lp[30:35, 0] = -0.1
    lp[35:50, 2] = -0.1
    lp[50:65, 9] = -0.1

    spans = CTCForcedAligner._viterbi_align(lp, [1, 2], blank_id=0)
    # Wildcard đầu/cuối hấp thụ sạch đoạn tạp âm [0..14] và [50..64] -> ký tự 1 bám sát frame 15, ký tự 2 dừng tại 50!
    assert spans[0][0] == 15 and spans[0][1] == 30
    assert spans[1][0] == 35 and spans[1][1] == 50
    assert spans[0][2] > 0.8 and spans[1][2] > 0.8


def test_word_probability_roundtrips_shift_store_and_acoustic_inspector(tmp_path, monkeypatch):
    from src.core import cache_store

    monkeypatch.setattr(cache_store, "cache_dir", lambda name: str(tmp_path / name))
    audio_file = tmp_path / "dummy.wav"
    audio_file.write_bytes(b"0" * 1024)

    words = [
        Word(0.5, 0.9, "xin", probability=0.92),
        Word(0.95, 1.3, "chào", probability=0.14),  # độ tin cậy thấp
    ]
    shifted = shift_words(words, 2.0, 1.0)
    assert shifted is not None
    assert shifted[0].probability == 0.92 and shifted[1].probability == 0.14

    word_timing_store.save(str(audio_file), [{"words": words}], source="mms")
    loaded = word_timing_store.load(str(audio_file))
    assert len(loaded) == 2
    assert loaded[0].probability == 0.92 and loaded[1].probability == 0.14

    # Tương thích ngược với cache cũ chỉ có 3 phần tử [start, end, word]
    store_file = word_timing_store._store_path(str(audio_file))
    with open(store_file, "r", encoding="utf-8") as f:
        payload = json.load(f)
    payload["words"] = [[0.5, 0.9, "xin"], [0.95, 1.3, "chào"]]
    with open(store_file, "w", encoding="utf-8") as f:
        json.dump(payload, f)
    legacy = word_timing_store.load(str(audio_file))
    assert len(legacy) == 2 and legacy[0].probability is None

    # Acoustic Inspector báo low_confidence_words khi probability < 0.25
    env = create_envelope(np.full(16000 * 3, 5000, dtype=np.int16))
    blk = SubtitleBlock.from_seconds(0.5, 1.3, "xin chào", words=words, words_source="mms")
    rep = inspect_subtitles_with_acoustics([blk], env, include_words=True)
    assert len(rep["blocks"]) == 1
    assert rep["blocks"][0]["block_words"][0]["probability"] == 0.92
    assert rep["blocks"][0]["low_confidence_words"] == [{"word": "chào", "start_ms": 950, "probability": 0.14}]


@pytest.mark.parametrize("dtype", ["int16", "float32"])
def test_spectral_bands_match_frame_by_frame_reference(dtype):
    """Chia lô và cắt bin chỉ để nhanh hơn: phải khớp cách tính từng khung, kể cả tại chỗ nối các lô."""
    from src.audio import envelope as E
    frame, hop = E.DEFAULT_FRAME_SIZE, E.DEFAULT_HOP_SIZE
    n_frames = 2 * E._SPECTRAL_CHUNK_FRAMES + 3
    pcm = np.random.default_rng(7).normal(0, 0.1, (n_frames - 1) * hop + frame + 11)
    x = (pcm * 32767).astype(np.int16) if dtype == "int16" else pcm.astype(np.float32)
    voice, high = E.compute_spectral_bands(x)
    assert len(voice) == len(high) == n_frames and voice.dtype == high.dtype == np.float32

    hann = np.hanning(frame)
    window = hann / np.sqrt(np.mean(hann * hann))
    freqs = np.fft.rfftfreq(frame, 1.0 / E.SAMPLE_RATE)
    scale = 32768.0 if dtype == "int16" else 1.0
    power = np.array([np.abs(np.fft.rfft(x[i * hop:i * hop + frame] / scale * window)) ** 2 for i in range(n_frames)])
    for got, (lo_hz, hi_hz) in ((voice, E.VOICE_BAND_HZ), (high, E.HIGH_FRICATIVE_BAND_HZ)):
        band = (freqs >= lo_hz) & (freqs <= hi_hz)
        np.testing.assert_allclose(got, np.sqrt(power[:, band].sum(axis=1) * 2.0 / frame ** 2), rtol=1e-4)


def test_spectral_bands_audio_shorter_than_one_frame():
    from src.audio import envelope as E
    for n in (0, E.DEFAULT_FRAME_SIZE - 1):
        voice, high = E.compute_spectral_bands(np.zeros(n, np.int16))
        assert voice.tolist() == high.tolist() == [0.0]


@pytest.mark.parametrize("quiet_hops, is_pause", [(4, False), (16, True)])
def test_measure_boundary_dwell_covers_whole_dip(quiet_hops, is_pause):
    """Độ dài đáy phải bằng đúng đoạn lặng giữa 2 từ, tâm cắt nằm giữa đoạn đó."""
    from src.audio.envelope import AcousticEnvelope
    rms = np.full(120, 0.2, np.float32)
    rms[95:] = 0.001  # im lặng sau lời thoại để sàn nhiễu được ước lượng đúng
    lo = 50 - quiet_hops // 2
    rms[lo:lo + quiet_hops] = 0.001
    env = AcousticEnvelope(rms=rms, hop_sec=0.01, duration_sec=1.2)
    dwell, drop, is_u, cut = AcousticAligner._measure_boundary(
        Word(start=0.1, end=0.5, word=" a", probability=1.0), Word(start=0.5, end=0.9, word=" b", probability=1.0),
        env, 0.12, 0.45)
    assert dwell == pytest.approx(quiet_hops * 0.01) and drop > 0.9 and is_u is is_pause
    assert cut == pytest.approx((lo + (quiet_hops - 1) / 2) * 0.01)
