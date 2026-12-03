# -*- coding: utf-8 -*-
"""
Đóng gói gói cập nhật nhẹ (Hot-Patch .zip + manifest latest.json) cho bản Portable.
Chỉ đóng gói mã nguồn Python (`src/` và `agent-harness/cli_anything/`) nên dung lượng ~1-2 MB,
thời gian build < 2 giây mà không cần chạy lại PyInstaller.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
import zipfile

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from src.core.version import APP_VERSION, RUNTIME_ABI


SKIP_DIR_NAMES = {"__pycache__", ".git", ".pytest_cache", "tests"}
SKIP_EXTENSIONS = (".pyc", ".pyo", ".log")


def _compute_sha256(file_path: str) -> str:
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        while True:
            chunk = f.read(262144)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest().lower()


def _add_tree_to_zip(zf: zipfile.ZipFile, src_dir: str, arc_prefix: str, skip_tests: bool = False) -> int:
    count = 0
    for root, dirs, files in os.walk(src_dir):
        dirs[:] = [
            d for d in sorted(dirs)
            if d not in SKIP_DIR_NAMES or (d == "tests" and not skip_tests)
        ]
        for fname in sorted(files):
            if fname.lower().endswith(SKIP_EXTENSIONS):
                continue
            full_path = os.path.join(root, fname)
            rel = os.path.relpath(full_path, src_dir).replace("\\", "/")
            arc_name = f"{arc_prefix}/{rel}"
            zf.write(full_path, arc_name)
            count += 1
    return count


def build_patch(
    version: str = APP_VERSION,
    notes: str = "Cập nhật tính năng và sửa lỗi",
    base_url: str = "",
    out_dir: str | None = None,
) -> tuple[str, str]:
    target_out = out_dir or os.path.join(BASE_DIR, "dist_patches")
    os.makedirs(target_out, exist_ok=True)

    safe_ver = version.strip().lstrip("vV")
    zip_name = f"Script_Extractor_patch_{safe_ver}.zip"
    zip_path = os.path.join(target_out, zip_name)
    manifest_path = os.path.join(target_out, "latest.json")
    published_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    patch_meta = {
        "version": safe_ver,
        "min_runtime_abi": RUNTIME_ABI,
        "published_at": published_at,
        "changelog": notes,
    }

    total_files = 0
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        zf.writestr("patch_meta.json", json.dumps(patch_meta, ensure_ascii=False, indent=2))
        src_root = os.path.join(BASE_DIR, "src")
        if os.path.isdir(src_root):
            total_files += _add_tree_to_zip(zf, src_root, "src", skip_tests=False)

        cli_root = os.path.join(BASE_DIR, "agent-harness", "cli_anything")
        if os.path.isdir(cli_root):
            total_files += _add_tree_to_zip(zf, cli_root, "agent-harness/cli_anything", skip_tests=True)

    sha256 = _compute_sha256(zip_path)
    size_bytes = os.path.getsize(zip_path)

    clean_base = base_url.strip()
    if clean_base:
        patch_url = f"{clean_base.rstrip('/')}/{zip_name}"
    else:
        patch_url = zip_name

    manifest = {
        "version": safe_ver,
        "min_runtime_abi": RUNTIME_ABI,
        "published_at": published_at,
        "changelog": notes,
        "patch_url": patch_url,
        "patch_sha256": sha256,
        "patch_size_bytes": size_bytes,
    }
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)

    print(f"[build_patch] Đã đóng gói {total_files} tệp -> {zip_path}")
    print(f"[build_patch] Dung lượng : {size_bytes / (1024 * 1024):.2f} MB ({size_bytes} bytes)")
    print(f"[build_patch] SHA-256    : {sha256}")
    print(f"[build_patch] Manifest   : {manifest_path}")
    return zip_path, manifest_path


def main():
    parser = argparse.ArgumentParser(description="Đóng gói bản cập nhật nhẹ (.zip + latest.json)")
    parser.add_argument("--version", default=APP_VERSION, help=f"Phiên bản patch (mặc định: {APP_VERSION})")
    parser.add_argument("--notes", default="Cập nhật tính năng và sửa lỗi", help="Nội dung changelog")
    parser.add_argument("--base-url", default="", help="URL gốc chứa file .zip (để trống nếu dùng tương đối/LAN)")
    parser.add_argument("--out-dir", default="", help="Thư mục xuất (mặc định: dist_patches)")
    args = parser.parse_args()

    out_dir = os.path.abspath(args.out_dir) if args.out_dir else None
    build_patch(version=args.version, notes=args.notes, base_url=args.base_url, out_dir=out_dir)


if __name__ == "__main__":
    main()
