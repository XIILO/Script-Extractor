# -*- coding: utf-8 -*-
"""Build các port Rust trong `.fast/ports/` rồi chép thư viện vào `src/_native/`.

Vì sao đặt ở `src/_native`: `tools/release/build_patch.py` chỉ nén `src/` và
`agent-harness/cli_anything/` vào gói patch, nên thư viện nằm trong `src/` đi theo bản cập nhật
nhẹ — người dùng đã cài chỉ cần bấm cập nhật, không phải tải lại bản cài. `STT_App.spec` cũng
gom `src/_native` vào bản đóng gói để bản cài mới có sẵn.

Dùng: .venv\\Scripts\\python.exe tools\\build\\build_native.py
"""
from __future__ import annotations

import glob
import os
import shutil
import subprocess
import sys

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PORTS_DIR = os.path.join(BASE_DIR, ".fast", "ports")
OUT_DIR = os.path.join(BASE_DIR, "src", "_native")
LIB_SUFFIXES = ("*.dll", "*.so", "*.dylib")
# `.fast/ports/*/.cargo/config.toml` build với `-C target-cpu=native` (tối ưu cho đúng CPU máy dev),
# thư viện đó sẽ crash "illegal instruction" trên máy người dùng có CPU cũ hơn. Bản đem phân phối
# phải ép baseline x86-64-v2 (SSE4.2, mọi CPU từ ~2009) — lợi ích 9x đến từ việc bỏ lớp Python,
# không phải từ SIMD — nên RUSTFLAGS dưới đây ghi đè rustflags trong config của crate.
SHIPPED_RUSTFLAGS = "-C target-cpu=x86-64-v2"


def _build_env() -> dict:
    env = dict(os.environ)
    env["RUSTFLAGS"] = SHIPPED_RUSTFLAGS
    env.pop("CARGO_ENCODED_RUSTFLAGS", None)
    return env


def _target_lib_name(lib_path: str) -> str:
    """pyo3 xuất `.dll` trên Windows; Python chỉ import được phần mở rộng đuôi `.pyd`."""
    if lib_path.lower().endswith(".dll"):
        return os.path.basename(lib_path)[:-4] + ".pyd"
    return os.path.basename(lib_path)


def main() -> int:
    # console Windows mặc định cp1252: in tiếng Việt sẽ crash
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    crates = sorted(glob.glob(os.path.join(PORTS_DIR, "*", "Cargo.toml")))
    if not crates:
        print(f"Không thấy port nào trong {PORTS_DIR}. Chạy `fast-anything port` trước.")
        return 1

    os.makedirs(OUT_DIR, exist_ok=True)
    copied: list[str] = []
    for cargo_toml in crates:
        crate_dir = os.path.dirname(cargo_toml)
        name = os.path.basename(crate_dir)
        print(f"[build_native] cargo build --release: {name}")
        subprocess.run(["cargo", "build", "--release"], cwd=crate_dir, check=True, env=_build_env())

        release_dir = os.path.join(crate_dir, "target", "release")
        libs = [p for pattern in LIB_SUFFIXES for p in glob.glob(os.path.join(release_dir, pattern))]
        if not libs:
            print(f"[build_native] Không thấy thư viện trong {release_dir}")
            return 1
        for lib in libs:
            target = os.path.join(OUT_DIR, _target_lib_name(lib))
            shutil.copy2(lib, target)
            copied.append(target)
            print(f"[build_native]   -> {os.path.relpath(target, BASE_DIR)}")

    print(f"[build_native] Xong: {len(copied)} thư viện trong src/_native")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
