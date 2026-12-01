# -*- coding: utf-8 -*-
"""End-to-end and installed CLI subprocess tests for cli-anything-script-extractor."""
from __future__ import annotations

import json
import math
import os
import shutil
import struct
import subprocess
import sys
import wave

import pytest

from cli_anything.script_extractor.utils.backend import ensure_project_env


def _resolve_cli(name: str) -> list[str]:
    """Resolve installed CLI command; falls back to python -m for dev."""
    force = os.environ.get("CLI_ANYTHING_FORCE_INSTALLED", "").strip() == "1"
    path = shutil.which(name)
    if path:
        return [path]
    if force:
        raise RuntimeError(f"{name} not found in PATH. Install with: pip install -e .")
    module = "cli_anything.script_extractor.script_extractor_cli"
    return [sys.executable, "-m", module]


def _make_wav(path: str, duration_sec: float = 2.0, sample_rate: int = 16000) -> str:
    n_frames = int(duration_sec * sample_rate)
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        frames = bytearray()
        for i in range(n_frames):
            val = int(10000 * math.sin(2.0 * math.pi * 440.0 * i / sample_rate))
            frames.extend(struct.pack("<h", val))
        wf.writeframes(bytes(frames))
    return path


def _make_srt(path: str) -> str:
    with open(path, "w", encoding="utf-8") as f:
        f.write(
            "1\n00:00:00,000 --> 00:00:01,000\nFirst caption\n\n"
            "2\n00:00:01,200 --> 00:00:02,400\nSecond caption\n"
        )
    return path


class TestCLISubprocess:
    CLI_BASE = _resolve_cli("cli-anything-script-extractor")

    def _run(self, args: list[str], check: bool = True) -> subprocess.CompletedProcess:
        return subprocess.run(
            self.CLI_BASE + args,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=check,
        )

    def test_help(self):
        r = self._run(["--help"])
        assert r.returncode == 0
        assert "Headless CLI for Script Extractor Studio" in r.stdout

    def test_models_list_json(self):
        r = self._run(["--json", "models", "list"])
        assert r.returncode == 0
        data = json.loads(r.stdout)
        assert "model_dir" in data
        assert "cuda_available" in data
        assert isinstance(data["models"], list)

    def test_media_probe_and_cut_json(self, tmp_path):
        wav = _make_wav(str(tmp_path / "src.wav"), duration_sec=2.0)
        r_probe = self._run(["--json", "media", "probe", wav])
        assert r_probe.returncode == 0
        probe_data = json.loads(r_probe.stdout)
        assert probe_data["has_audio"] is True
        assert 1950 <= probe_data["duration_ms"] <= 2050

        out_wav = str(tmp_path / "seg.wav")
        r_cut = self._run(["--json", "media", "cut", wav, "--start-ms", "200", "--end-ms", "1200", "-o", out_wav])
        assert r_cut.returncode == 0
        cut_data = json.loads(r_cut.stdout)
        assert cut_data["duration_ms"] == 1000
        assert os.path.isfile(out_wav) and os.path.getsize(out_wav) > 44

    def test_project_pool_timeline_roundtrip_with_gui_loader(self, tmp_path):
        proj = str(tmp_path / "e2e.sesproj")
        wav = _make_wav(str(tmp_path / "voice.wav"), duration_sec=2.5)
        srt = _make_srt(str(tmp_path / "voice.srt"))

        r_new = self._run(["--json", "project", "new", "--name", "E2E Proj", "-o", proj])
        assert r_new.returncode == 0
        assert json.loads(r_new.stdout)["name"] == "E2E Proj"

        r_pool = self._run(["--json", "--project", proj, "pool", "add", wav, srt])
        assert r_pool.returncode == 0
        assert json.loads(r_pool.stdout)["added_count"] == 2

        r_clip = self._run(["--json", "--project", proj, "timeline", "clip-add", wav, "--at-ms", "500"])
        assert r_clip.returncode == 0
        assert json.loads(r_clip.stdout)["start_ms"] == 500

        r_mk = self._run(["--json", "--project", proj, "marker", "add", "--start-ms", "600", "--end-ms", "1200", "--name", "Hook"])
        assert r_mk.returncode == 0
        assert json.loads(r_mk.stdout)["count"] == 1

        r_c2 = self._run(["--json", "--project", proj, "timeline", "track-add", "caption"])
        assert r_c2.returncode == 0
        assert json.loads(r_c2.stdout)["name"] == "C2"

        r_foc = self._run(["--json", "--project", proj, "timeline", "track-focus", "C2"])
        assert r_foc.returncode == 0
        assert json.loads(r_foc.stdout)["active_caption_track"] == "C2"

        # Round-trip check with GUI's project_service.load_project
        ensure_project_env()
        from src.services import project_service
        loaded = project_service.load_project(proj)
        assert loaded is not None
        assert len(loaded["media_pool"]) == 2
        seq = loaded["timeline"]
        assert seq.name == "E2E Proj"
        assert seq.active_caption_track.name == "C2"
        assert len(seq.all_clips()) == 1
        assert seq.all_clips()[0]["start_ms"] == 500
        assert len(seq.markers) == 1 and seq.markers[0]["name"] == "Hook"

    def test_subtitle_export_all_formats_json(self, tmp_path):
        srt = _make_srt(str(tmp_path / "in.srt"))
        for fmt in ("vtt", "txt", "json"):
            out = str(tmp_path / f"out.{fmt}")
            r = self._run(["--json", "--subtitle", srt, "subtitle", "export", "-f", fmt, "-o", out])
            assert r.returncode == 0
            data = json.loads(r.stdout)
            assert data["format"] == fmt
            assert data["exported_blocks"] == 2
            assert os.path.isfile(out) and os.path.getsize(out) > 0

        with open(tmp_path / "out.vtt", "r", encoding="utf-8") as f:
            assert f.read().startswith("WEBVTT")
        with open(tmp_path / "out.json", "r", encoding="utf-8") as f:
            j = json.load(f)
            assert len(j) == 2

    def test_error_returns_nonzero_and_json_payload(self):
        r = self._run(["--json", "media", "probe", "non_existent_999.mp4"], check=False)
        assert r.returncode != 0
        err = json.loads(r.stdout)
        assert "error" in err
