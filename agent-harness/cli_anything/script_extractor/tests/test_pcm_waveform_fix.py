# -*- coding: utf-8 -*-
import math
import sys
from pathlib import Path

import av
import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[4]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.audio import media_io


def test_frame_to_mono_float32_scales_stereo_and_big_endian_int16():
    # Stereo int16 at ~0.25 amplitude (8192 / 32768)
    t = np.linspace(0.0, 0.02, 960, endpoint=False)
    sig = (np.sin(2.0 * math.pi * 440.0 * t) * 8192.0).astype(np.int16)
    stereo = np.column_stack([sig, sig]).reshape(1, -1)
    frame = av.AudioFrame.from_ndarray(stereo, format="s16", layout="stereo")
    out = media_io._frame_to_mono_float32(frame)
    assert out.dtype == np.float32
    assert 0.20 < float(np.max(np.abs(out))) < 0.30

    # Mono big-endian int16 (>i2) array path
    class _FakeFmt:
        is_planar = False

    class _FakeLayout:
        nb_channels = 1

    class _FakeFrame:
        format = _FakeFmt()
        layout = _FakeLayout()

        def to_ndarray(self):
            return sig.astype(">i2")

    out_be = media_io._frame_to_mono_float32(_FakeFrame())
    assert out_be.dtype == np.float32
    assert 0.20 < float(np.max(np.abs(out_be))) < 0.30


def test_extract_waveform_peaks_pcm_s16be_stereo_mp4_not_clipped(tmp_path):
    mp4_path = tmp_path / "camera_s16be.mp4"
    with av.open(str(mp4_path), "w", format="mp4") as ct:
        vs = ct.add_stream("mpeg4", rate=30)
        vs.width, vs.height, vs.pix_fmt = 64, 64, "yuv420p"
        aus = ct.add_stream("pcm_s16be", rate=48000)
        aus.layout = "stereo"
        for idx in range(50):
            if idx < 30:
                vf = av.VideoFrame(64, 64, "yuv420p")
                for pkt in vs.encode(vf):
                    ct.mux(pkt)
            # First half quiet (~0.05), second half medium (~0.35)
            amp = 1600.0 if idx < 25 else 11500.0
            t = np.linspace(0.0, 0.02, 960, endpoint=False)
            sig = (np.sin(2.0 * math.pi * 440.0 * t) * amp).astype(np.int16)
            stereo = np.column_stack([sig, sig]).reshape(1, -1)
            af = av.AudioFrame.from_ndarray(stereo, format="s16", layout="stereo")
            af.sample_rate = 48000
            for pkt in aus.encode(af):
                ct.mux(pkt)
        for pkt in vs.encode():
            ct.mux(pkt)
        for pkt in aus.encode():
            ct.mux(pkt)

    arr = media_io.extract_waveform_peaks_progressive(str(mp4_path), num_peaks=60)
    assert arr is not None and len(arr) == 60
    # Must NOT be a solid 1.0 clipped bar
    assert float(np.max(arr[:, 0])) < 0.50
    assert float(np.min(arr[:, 0])) < 0.15
    assert float(np.mean(arr[35:, 0])) > float(np.mean(arr[:20, 0])) * 2.0

    # Non-numpy API must also work without NameError
    pairs = media_io.extract_waveform_peaks(str(mp4_path), num_peaks=60, as_numpy=False)
    assert len(pairs) == 60
