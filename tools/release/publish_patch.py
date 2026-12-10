# -*- coding: utf-8 -*-
"""
Công cụ phát hành 1 lệnh ở nhà:
  python tools/release/publish_patch.py 2.1.1 "Mô tả bản cập nhật"
Tự cập nhật APP_VERSION trong src/core/version.py, commit, gắn tag v<ver>, và push lên GitHub.
GitHub Actions sẽ tự động build file patch .zip + latest.json và đăng lên GitHub Releases.
"""
from __future__ import annotations

import argparse
import compileall
import os
import re
import subprocess
import sys

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
VERSION_FILE = os.path.join(BASE_DIR, "src", "core", "version.py")


def _run(cmd: list[str], check: bool = True) -> subprocess.CompletedProcess:
    print(f"> {' '.join(cmd)}")
    return subprocess.run(cmd, cwd=BASE_DIR, check=check)


def _update_version_file(new_ver: str) -> None:
    with open(VERSION_FILE, "r", encoding="utf-8") as f:
        content = f.read()
    updated, count = re.subn(
        r'(APP_VERSION\s*(?::\s*str\s*)?=\s*["\'])([^"\']+)(["\'])',
        rf"\g<1>{new_ver}\g<3>",
        content,
        count=1,
    )
    if count == 0:
        raise RuntimeError(f"Không tìm thấy APP_VERSION trong {VERSION_FILE}")
    if updated != content:
        with open(VERSION_FILE, "w", encoding="utf-8") as f:
            f.write(updated)
        print(f"[publish_patch] Đã cập nhật APP_VERSION = '{new_ver}'")


def main():
    parser = argparse.ArgumentParser(description="Phát hành bản cập nhật mới lên GitHub Releases")
    parser.add_argument("version", help="Số phiên bản mới (ví dụ: 2.1.1 hoặc v2.1.1)")
    parser.add_argument("notes", nargs="?", default="Cập nhật tính năng và sửa lỗi", help="Nội dung thay đổi")
    args = parser.parse_args()

    clean_ver = args.version.strip().lstrip("vV")
    if not re.match(r"^\d+\.\d+\.\d+$", clean_ver):
        print(f"Phiên bản '{args.version}' không đúng định dạng X.Y.Z (ví dụ: 2.1.6).", file=sys.stderr)
        sys.exit(1)

    tag_name = f"v{clean_ver}"
    tag_exists = subprocess.run(
        ["git", "rev-parse", "-q", "--verify", f"refs/tags/{tag_name}"],
        cwd=BASE_DIR,
        capture_output=True,
    )
    if tag_exists.returncode == 0:
        print(f"Tag '{tag_name}' đã tồn tại! Hãy chọn số phiên bản mới hơn.", file=sys.stderr)
        sys.exit(1)

    if not compileall.compile_dir(os.path.join(BASE_DIR, "src"), quiet=1):
        print("Phát hiện lỗi cú pháp Python trong src/. Đã hủy phát hành!", file=sys.stderr)
        sys.exit(1)

    _update_version_file(clean_ver)

    _run(["git", "add", "-A"])
    diff_res = subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=BASE_DIR)
    if diff_res.returncode != 0:
        _run(["git", "commit", "-m", f"release: {tag_name} - {args.notes}"])
    else:
        print("[publish_patch] Không có thay đổi mới để commit; tiếp tục gắn tag.")

    _run(["git", "tag", "-a", tag_name, "-m", args.notes])
    _run(["git", "push", "origin", "main", "--tags"])
    print(f"\n[publish_patch] Đã đẩy {tag_name} lên GitHub! GitHub Actions sẽ tự tạo Release trong ~15 giây.")


if __name__ == "__main__":
    main()
