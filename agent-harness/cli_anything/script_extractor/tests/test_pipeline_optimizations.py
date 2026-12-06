# -*- coding: utf-8 -*-
"""Unit tests for pipeline/RAM/disk optimizations (v2.1.64)."""
from __future__ import annotations

import os
import time
import wave
from pathlib import Path
from unittest.mock import patch

import numpy as np

from src.audio import media_io
from src.audio.envelope import AcousticEnvelope, compute_energy_envelope, create_envelope
from src.core import cache_store
from src.core.types import SubtitleBlock, Word
from src.processors import scene_detector
from src.services.subtitle_document_service import SubtitleDocumentService


def _write_test_wav(path: Path, samples_i16: np.ndarray, rate: int = 16000) -> str:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(samples_i16.astype(np.int16).tobytes())
    return str(path)


def test_envelope_int16_matches_float32_chunked_and_fallback():
    rng = np.random.default_rng(42)
    pcm_i16 = rng.integers(-28000, 28000, size=16000 * 3 + 123, dtype=np.int16)
    pcm_f32 = pcm_i16.astype(np.float32) / 32768.0

    # Default path: frame_size (320) % hop_size (160) == 0 (chunked O(chunk) RAM)
    rms_i16, hop_i16 = compute_energy_envelope(pcm_i16, frame_size=320, hop_size=160)
    rms_f32, hop_f32 = compute_energy_envelope(pcm_f32, frame_size=320, hop_size=160)
    assert hop_i16 == hop_f32
    assert rms_i16.dtype == np.float32
    assert rms_i16.shape == rms_f32.shape
    assert np.allclose(rms_i16, rms_f32, atol=1e-5, rtol=1e-4)

    # Non-multiple fallback path: frame_size (300) % hop_size (160) != 0
    rms_i16_fb, _ = compute_energy_envelope(pcm_i16, frame_size=300, hop_size=160)
    rms_f32_fb, _ = compute_energy_envelope(pcm_f32, frame_size=300, hop_size=160)
    assert rms_i16_fb.shape == rms_f32_fb.shape
    assert np.allclose(rms_i16_fb, rms_f32_fb, atol=1e-5, rtol=1e-4)


def test_media_io_get_envelope_shared_cache_and_clone_isolation(tmp_path):
    t = np.linspace(0, 2.0, 32000, endpoint=False)
    sig = (np.sin(2 * np.pi * 440 * t) * 16000).astype(np.int16)
    wav_path = _write_test_wav(tmp_path / "tone.wav", sig)

    media_io.prune_caches(None)
    env1 = media_io.get_envelope(wav_path)
    assert isinstance(env1, AcousticEnvelope)
    assert env1.rms.flags.writeable is False
    env1.vad_probs = np.ones(len(env1.rms), dtype=np.float32)

    # Second call must hit _ENVELOPE_CACHE, share rms buffer, and keep vad_probs isolated (None)
    with patch("src.audio.envelope.create_envelope", side_effect=AssertionError("should hit envelope cache")):
        env2 = media_io.get_envelope(wav_path)
    assert env2 is not None
    assert env2.rms is env1.rms
    assert env2.vad_probs is None

    # prune_caches keeping other paths evicts wav_path from _ENVELOPE_CACHE
    media_io.prune_caches({str(tmp_path / "other.wav")})
    assert len(media_io._ENVELOPE_CACHE._data) == 0


def test_scene_cuts_disk_cache_persists_across_ram_clear(tmp_path, monkeypatch):
    cache_root = tmp_path / "scene_cuts_cache"
    monkeypatch.setattr(cache_store, "cache_dir", lambda name: str(cache_root / name))

    dummy_video = tmp_path / "sample.mp4"
    dummy_video.write_bytes(b"fake video bytes for signature")

    norm_path = cache_store.canon_path(str(dummy_video))
    sig = cache_store.file_signature(str(dummy_video), nanos=True)
    assert sig is not None

    # Persist fake full-scan cuts to disk, clear RAM cache, then verify detect_scene_cuts reads disk without PyAV
    scene_detector._SCENE_CACHE.clear()
    scene_detector._save_disk_scene_cuts(norm_path, sig, 0.40, 0.60, 5.0, [1.25, 4.5, 9.75])

    with patch.dict("sys.modules", {"av": None}):
        full_cuts = scene_detector.detect_scene_cuts(str(dummy_video))
        assert full_cuts == [1.25, 4.5, 9.75]

        # Partial window query should also slice cached cuts without opening PyAV
        window_cuts = scene_detector.detect_scene_cuts(str(dummy_video), start_sec=2.0, end_sec=6.0)
        assert window_cuts == [4.5]


def test_prune_cache_dir_age_budget_and_tmp_protection(tmp_path):
    cdir = tmp_path / "cache_test"
    cdir.mkdir()

    now = time.time()
    old_file = cdir / "expired.json"
    old_file.write_bytes(b"a" * 500)
    os.utime(old_file, (now - 90 * 86400, now - 90 * 86400))

    oldest_live = cdir / "lru_oldest.json"
    oldest_live.write_bytes(b"b" * 1000)
    os.utime(oldest_live, (now - 3600, now - 3600))

    newest_live = cdir / "lru_newest.json"
    newest_live.write_bytes(b"c" * 1000)
    os.utime(newest_live, (now - 60, now - 60))

    active_tmp = cdir / "inflight.json.123.tmp"
    active_tmp.write_bytes(b"t" * 5000)
    os.utime(active_tmp, (now - 10, now - 10))

    removed, freed = cache_store.prune_cache_dir(str(cdir), max_bytes=1200, max_age_days=60.0)
    assert removed == 2
    assert freed == 1500
    assert not old_file.exists()
    assert not oldest_live.exists()
    assert newest_live.exists()
    assert active_tmp.exists()


def test_align_clip_slice_mms_dry_helper_handles_shifted_and_unshifted(tmp_path):
    dummy_audio = str(tmp_path / "clip.wav")
    samples = np.zeros(16000 * 5, dtype=np.float32)

    class _FakeAligner:
        def __init__(self):
            self.calls = []

        def align_blocks(self, audio_f32, blocks):
            self.calls.append([(b.start_ms, b.end_ms, b.text) for b in blocks])
            out = []
            for b in blocks:
                toks = b.text.split()
                s = b.start_ms / 1000.0
                e = b.end_ms / 1000.0
                step = (e - s) / max(1, len(toks))
                ws = [Word(word=t, start=s + i * step, end=s + (i + 1) * step) for i, t in enumerate(toks)]
                out.append(SubtitleBlock.from_seconds(s, e, b.text, words=ws, source=b.source, words_source="mms"))
            return out

    fake = _FakeAligner()
    recorded_cache = []

    b_mms = SubtitleBlock.from_seconds(
        10.0, 11.0, "da co",
        words=[Word(word="da", start=10.0, end=10.5), Word(word="co", start=10.5, end=11.0)],
        words_source="mms",
    )
    b_whisper = SubtitleBlock.from_seconds(11.0, 13.0, "can can lai", words_source="whisper")

    with patch("src.services.word_timing_store.update_range", side_effect=lambda p, blks, source="": recorded_cache.append((p, blks, source))):
        # Case 1: unshifted input with local_shift=10.0 (_align_blocks_with_mms path)
        aligned_unshifted, _ = SubtitleDocumentService._align_clip_slice_mms(
            dummy_audio,
            [b_mms, b_whisper],
            samples,
            local_shift=10.0,
            blocks_already_shifted=False,
            only_missing_or_whisper=True,
            aligner=fake,
        )
        assert len(fake.calls) == 1
        # Only b_whisper should be sent, shifted down by 10s -> [1000ms, 3000ms]
        assert fake.calls[0] == [(1000, 3000, "can can lai")]
        # Output restored back to clip-local [11000ms, 13000ms]
        assert aligned_unshifted[1].start_ms == 11000 and aligned_unshifted[1].end_ms == 13000
        assert aligned_unshifted[1].words_source == "mms"
        # word_timing_store also received clip-local coordinates [11000ms, 13000ms]
        assert recorded_cache[-1][1][0].start_ms == 11000

        # Case 2: already-shifted input with local_shift=10.0 (_rechunk_by_pacing path)
        b_shifted = SubtitleBlock.from_seconds(1.0, 3.0, "them moi", words_source="whisper")
        aligned_shifted, _ = SubtitleDocumentService._align_clip_slice_mms(
            dummy_audio,
            [b_shifted],
            samples,
            local_shift=10.0,
            blocks_already_shifted=True,
            only_missing_or_whisper=True,
            aligner=fake,
        )
        # Returned block stays in shifted coords [1000ms, 3000ms] for pacing
        assert aligned_shifted[0].start_ms == 1000 and aligned_shifted[0].end_ms == 3000
        # But word_timing_store got clip-local [11000ms, 13000ms]
        assert recorded_cache[-1][1][0].start_ms == 11000
