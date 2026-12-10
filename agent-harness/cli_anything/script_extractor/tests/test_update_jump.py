# -*- coding: utf-8 -*-
"""Cập nhật nhảy cóc: người dùng lâu không cập nhật cài thẳng bản mới nhất bằng 1 gói."""
from __future__ import annotations

import json
import os
import sys
import zipfile

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from src.services import updater_service as us  # noqa: E402


def _manifest(tmp_path, **extra) -> str:
    data = {
        "version": "2.1.22",
        "min_runtime_abi": 1,
        "changelog": "Kim playhead mượt",
        "patch_url": "Script_Extractor_patch_2.1.22.zip",
        "releases": [
            {"version": "2.1.22", "changelog": "Kim playhead mượt", "min_runtime_abi": 1},
            {"version": "2.1.21", "changelog": "Phụ đề tinh tế", "min_runtime_abi": 1},
            {"version": "2.1.20", "changelog": "Sửa xuất SRT", "min_runtime_abi": 1},
            {"version": "2.1.19", "changelog": "Bản cũ đã cài", "min_runtime_abi": 1},
            {"version": "2.1.18", "changelog": "Cũ hơn nữa", "min_runtime_abi": 1},
        ],
    }
    data.update(extra)
    p = tmp_path / "latest.json"
    p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return str(tmp_path)


def test_jump_lists_only_versions_after_current(tmp_path):
    info = us.check_for_update(_manifest(tmp_path), current_version="2.1.19", current_abi=1)
    assert info.is_newer and not info.requires_full_reinstall
    assert [r["version"] for r in info.releases_between] == ["2.1.20", "2.1.21", "2.1.22"]
    assert info.skipped_versions == ["2.1.20", "2.1.21"]
    notes = info.cumulative_changelog()
    assert notes.index("v2.1.22") < notes.index("v2.1.21") < notes.index("v2.1.20")
    assert "Bản cũ đã cài" not in notes


def test_one_step_update_has_no_skipped(tmp_path):
    info = us.check_for_update(_manifest(tmp_path), current_version="2.1.21", current_abi=1)
    assert info.skipped_versions == []
    assert "v2.1.22" in info.cumulative_changelog()


def test_old_manifest_without_history_still_works(tmp_path):
    p = tmp_path / "latest.json"
    p.write_text(json.dumps({"version": "2.1.22", "patch_url": "x.zip", "changelog": "abc"}), encoding="utf-8")
    info = us.check_for_update(str(tmp_path), current_version="2.1.5", current_abi=1)
    assert info.is_newer and info.skipped_versions == []
    assert "abc" in info.cumulative_changelog()


def test_intermediate_abi_bump_forces_full_reinstall(tmp_path):
    src = _manifest(tmp_path)
    data = json.loads((tmp_path / "latest.json").read_text(encoding="utf-8"))
    data["releases"][2]["min_runtime_abi"] = 2  # 2.1.20 đổi runtime nhưng manifest đích ghi nhầm ABI 1
    (tmp_path / "latest.json").write_text(json.dumps(data), encoding="utf-8")
    info = us.check_for_update(src, current_version="2.1.19", current_abi=1)
    assert info.requires_full_reinstall and info.min_runtime_abi == 2


def test_missing_runtime_module_forces_full_reinstall(tmp_path):
    info = us.check_for_update(
        _manifest(tmp_path, required_modules=["json", "zz_khong_ton_tai_123"]),
        current_version="2.1.10", current_abi=1,
    )
    assert info.missing_modules == ["zz_khong_ton_tai_123"]
    assert info.requires_full_reinstall
    assert "zz_khong_ton_tai_123" in us.full_reinstall_reason(info)


def test_long_history_is_truncated():
    rels = [{"version": f"2.1.{i}", "changelog": "x" * 50, "min_runtime_abi": 1} for i in range(1, 30)]
    info = us.UpdateInfo("2.1.29", 1, "", "", "", "", 0, True, False, releases_between=rels)
    notes = info.cumulative_changelog(max_releases=5)
    assert notes.splitlines()[0].startswith("v2.1.29")
    assert "và 24 bản cũ hơn" in notes


def test_scan_required_modules_skips_optional_and_lazy(tmp_path):
    pkg = tmp_path / "src"
    pkg.mkdir()
    (pkg / "a.py").write_text(
        "import os\nimport numpy as np\nfrom PySide6.QtCore import Qt\nfrom . import b\nfrom src.core import x\n"
        "try:\n    import optional_lib\nexcept ImportError:\n    optional_lib = None\n"
        "def f():\n    import lazy_lib\n",
        encoding="utf-8",
    )
    assert us.scan_required_modules([str(pkg)]) == ["PySide6", "numpy"]


def test_stage_zip_rejects_patch_needing_missing_module(tmp_path):
    z = tmp_path / "p.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("src/core/version.py", 'APP_VERSION = "2.1.22"\n')
        zf.writestr("patch_meta.json", json.dumps({"min_runtime_abi": 1, "required_modules": ["zz_khong_ton_tai_123"]}))
    with pytest.raises(RuntimeError, match="zz_khong_ton_tai_123"):
        us.stage_patch_from_zip(str(z), str(tmp_path / "base"), current_abi=1)


def test_build_patch_writes_history_and_modules(tmp_path):
    sys.path.insert(0, os.path.join(ROOT, "tools", "release"))
    try:
        import build_patch
    finally:
        sys.path.pop(0)
    _zip, manifest_path = build_patch.build_patch(version="9.9.9", notes="Thử", out_dir=str(tmp_path))
    data = json.loads(open(manifest_path, encoding="utf-8").read())
    assert data["releases"][0]["version"] == "9.9.9"
    assert "PySide6" in data["required_modules"]
    # Lịch sử lấy từ tag git (nếu có), mới nhất trước
    vers = [r["version"] for r in data["releases"]]
    from src.core.version import parse_version
    assert vers == sorted(vers, key=parse_version, reverse=True)
    with zipfile.ZipFile(_zip) as zf:
        meta = json.loads(zf.read("patch_meta.json"))
    assert meta["required_modules"] == data["required_modules"]


def test_build_patch_runs_without_third_party_packages(tmp_path):
    """GitHub Actions chỉ có Python trần: build_patch không được kéo numpy/Qt qua src.services (lỗi v2.1.22)."""
    import subprocess
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    r = subprocess.run(
        [sys.executable, "-S", os.path.join(ROOT, "tools", "release", "build_patch.py"), "--version", "0.0.1", "--out-dir", str(tmp_path)],
        capture_output=True, text=True, encoding="utf-8", env=env, cwd=ROOT,
    )
    assert r.returncode == 0, r.stderr[-800:]
    assert (tmp_path / "latest.json").is_file()
