# -*- coding: utf-8 -*-
"""
Phát hành phiên bản mới theo đúng quy trình dự án (xác định, không đoán):

  python tools/release/release.py 2.1.76 --notes "Ghi chú" --files src/a.py tools/b.py     # KIỂM TRA + in kế hoạch (không đổi gì)
  python tools/release/release.py 2.1.76 --notes "Ghi chú" --files ... --execute           # thực hiện thật

Các bước --execute: kiểm tra -> tăng APP_VERSION -> commit "release: vX.Y.Z - ghi chú" -> tag MỚI -> push main + tag
-> chờ CI và đối chiếu latest.json trên GitHub.

An toàn: chỉ add đúng các tệp trong --files (+ version.py); từ chối tệp riêng (system_settings.json, mọi .env*,
_AI_Context_Export); không bao giờ xóa/di chuyển/ghi đè tag; tag đã tồn tại -> dừng, hãy dùng số kế tiếp.
Chỉ chạy khi người dùng yêu cầu phát hành.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.core.update_compat import scan_required_modules  # noqa: E402
from src.core.version import APP_VERSION, parse_version  # noqa: E402

FORBIDDEN_PREFIXES = ("config/system_settings.json", "_AI_Context_Export/", "config/ai_chat_api.json")
VERSION_FILE = "src/core/version.py"
MANIFEST_URL = "https://github.com/XIILO/Script-Extractor/releases/latest/download/latest.json"
DEFAULT_TRAILER = "Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>"
TESTS_DIR = "agent-harness/cli_anything/script_extractor/tests"


def _git(*args: str, check: bool = True) -> str:
    res = subprocess.run(["git", *args], cwd=str(REPO_ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace")
    if check and res.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} lỗi: {res.stderr.strip() or res.stdout.strip()}")
    return res.stdout.strip()


def forbidden_in(files: list[str]) -> list[str]:
    """Các tệp riêng/nhạy cảm không được phép đưa vào commit phát hành (kể cả .env* ở bất kỳ thư mục nào)."""
    out = []
    for f in files:
        n = f.replace("\\", "/")
        if n.startswith("./"):
            n = n[2:]    # không lstrip("./"): sẽ ăn mất dấu chấm của .env
        if n.startswith(FORBIDDEN_PREFIXES) or os.path.basename(n).startswith(".env"):
            out.append(n)
    return out


def new_modules(local: list[str], published: list[str]) -> list[str]:
    """Thư viện bên thứ ba mới so với bản đã phát hành: hot-update không cài được, người dùng cũ có thể crash."""
    return sorted(set(local) - set(published))


def validate_version(new: str, current: str, existing_tags: set[str]) -> str | None:
    """Trả về lý do không hợp lệ, hoặc None nếu ổn."""
    if not re.fullmatch(r"\d+\.\d+\.\d+", new):
        return f"Số phiên bản '{new}' phải dạng X.Y.Z"
    if parse_version(new) <= parse_version(current):
        return f"Phiên bản {new} phải lớn hơn APP_VERSION hiện tại ({current})"
    if f"v{new}" in existing_tags:
        return f"Tag v{new} ĐÃ TỒN TẠI (không được xóa/ghi đè) - dùng số kế tiếp"
    return None


def commit_message(version: str, notes: str, trailer: str = DEFAULT_TRAILER) -> str:
    return f"release: v{version} - {notes.strip()}\n\n{trailer}\n"


def fetch_manifest(timeout: int = 20) -> dict:
    with urllib.request.urlopen(MANIFEST_URL, timeout=timeout) as r:  # noqa: S310 (URL cố định của dự án)
        return json.loads(r.read().decode("utf-8"))


def _run(cmd: list[str], label: str) -> bool:
    print(f"[check] {label}")
    env = dict(os.environ, PYTHONPATH=str(REPO_ROOT / "agent-harness"), PYTHONIOENCODING="utf-8")
    return subprocess.run(cmd, cwd=str(REPO_ROOT), env=env).returncode == 0


def _related_tests_for(files: list[str]) -> list[str]:
    """Định tuyến sang CHỈ các tệp unit test liên quan tới danh sách tệp của bản update."""
    try:
        jev_dir = REPO_ROOT / "tools" / "jev_router"
        if str(jev_dir) not in sys.path:
            sys.path.insert(0, str(jev_dir))
        import router as jev_router  # noqa: E402

        return jev_router.tests_for_changed_files(files)["tests"]
    except Exception:
        return []


def preflight(version: str, files: list[str], skip_tests: bool, accept_new_modules: bool, *, full_tests: bool = False) -> list[str]:
    """Danh sách lỗi chặn phát hành (rỗng = sẵn sàng)."""
    problems: list[str] = []
    tags = set(_git("tag", "-l").splitlines())
    remote_tags = {ln.split("refs/tags/")[-1] for ln in _git("ls-remote", "--tags", "origin", check=False).splitlines() if "refs/tags/" in ln}
    why = validate_version(version, APP_VERSION, tags | remote_tags)
    if why:
        problems.append(why)
    branch = _git("rev-parse", "--abbrev-ref", "HEAD")
    if branch != "main":
        problems.append(f"Đang ở nhánh '{branch}', phát hành phải từ 'main'")
    bad = forbidden_in(files)
    if bad:
        problems.append(f"Tệp riêng không được commit: {bad}")
    for f in files:
        if not (REPO_ROOT / f).exists():
            problems.append(f"--files: không thấy '{f}'")
    # Thư viện mới so với bản đã phát hành
    try:
        published = fetch_manifest().get("required_modules", [])
        local = scan_required_modules([str(REPO_ROOT / "src"), str(REPO_ROOT / "agent-harness" / "cli_anything")])
        added = new_modules(local, published)
        if added and not accept_new_modules:
            problems.append(f"Thư viện bên thứ ba MỚI {added}: bản vá nhẹ không cài được; cần build đầy đủ (tools/build/build_pipeline.py). "
                            "Nếu chắc chắn muốn phát hành patch, thêm --accept-new-modules")
    except Exception as ex:  # mạng lỗi không chặn, chỉ cảnh báo
        print(f"[warn] Không đọc được latest.json để đối chiếu thư viện: {ex}")
    if not skip_tests:
        py = sys.executable
        related = [] if full_tests else _related_tests_for(files)
        if related:
            for t in related:
                if not _run([py, "-m", "pytest", t, "-q", "-p", "no:cacheprovider"], f"pytest liên quan: {os.path.basename(t)}"):
                    problems.append(f"pytest lỗi ({t})")
        elif not _run([py, "-m", "pytest", TESTS_DIR, f"--ignore={TESTS_DIR}/test_full_e2e.py", "-q", "-p", "no:cacheprovider"], "pytest toàn bộ (bỏ test_full_e2e đã lỗi sẵn)"):
            problems.append("pytest có test lỗi")
        for cmd, label in (([py, "tools/quality/menu_snapshot.py"], "menu_snapshot"), ([py, "tools/quality/regression.py"], "regression"), ([py, "tools/quality/selfcheck.py"], "selfcheck")):
            if not _run(cmd, label):
                problems.append(f"{label} lỗi")
    return problems


def bump_version(version: str) -> None:
    p = REPO_ROOT / VERSION_FILE
    text = p.read_text(encoding="utf-8")
    new = re.sub(r'^(APP_VERSION\s*:\s*str\s*=\s*)"[^"]+"', rf'\g<1>"{version}"', text, count=1, flags=re.M)
    if new == text:
        raise RuntimeError("Không thấy dòng APP_VERSION để sửa")
    p.write_text(new, encoding="utf-8", newline="")


def wait_for_manifest(version: str, minutes: int = 6) -> bool:
    deadline = time.time() + minutes * 60
    while time.time() < deadline:
        try:
            m = fetch_manifest()
            if m.get("version") == version:
                print(f"[OK] latest.json = {m['version']}, {len(m.get('releases', []))} bản trong lịch sử, required_modules={m.get('required_modules')}")
                return True
        except Exception:
            pass
        time.sleep(15)
    return False


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Phát hành phiên bản mới (kiểm tra + commit + tag + push + chờ CI)")
    ap.add_argument("version", help="Số phiên bản mới, dạng X.Y.Z")
    ap.add_argument("--notes", required=True, help="Ghi chú phát hành (một dòng)")
    ap.add_argument("--files", nargs="+", required=True, help="Các tệp thuộc thay đổi cần commit (version.py tự thêm)")
    ap.add_argument("--execute", action="store_true", help="Thực hiện thật (mặc định chỉ kiểm tra + in kế hoạch)")
    ap.add_argument("--skip-tests", action="store_true", help="Bỏ qua bước chạy test (chỉ khi vừa chạy xong)")
    ap.add_argument("--full-tests", action="store_true", help="Chạy toàn bộ pytest thay vì chỉ các module liên quan")
    ap.add_argument("--accept-new-modules", action="store_true")
    ap.add_argument("--trailer", default=DEFAULT_TRAILER)
    a = ap.parse_args(argv)
    version = a.version.lstrip("vV")
    files = [f.replace("\\", "/") for f in a.files]
    if VERSION_FILE not in files:
        files.append(VERSION_FILE)

    problems = preflight(version, files, a.skip_tests, a.accept_new_modules, full_tests=a.full_tests)
    print(f"\n=== KẾ HOẠCH PHÁT HÀNH v{version} (hiện tại {APP_VERSION}) ===")
    print("Commit:", commit_message(version, a.notes, a.trailer).splitlines()[0])
    print("Tệp  :", ", ".join(files))
    print("Tag  : v" + version, "-> push main + tag -> chờ CI -> đối chiếu latest.json")
    if problems:
        print("\n[CHẶN] Chưa thể phát hành:")
        for p in problems:
            print("  -", p)
        return 2
    if not a.execute:
        print("\nKiểm tra ĐẠT. Thêm --execute để phát hành thật.")
        return 0

    bump_version(version)
    _git("add", "--", *files)
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as tf:
        tf.write(commit_message(version, a.notes, a.trailer))
        msg_path = tf.name
    try:
        _git("commit", "-F", msg_path)
    finally:
        os.unlink(msg_path)
    _git("tag", f"v{version}")
    _git("push", "origin", "main")
    _git("push", "origin", f"v{version}")
    print(f"Đã đẩy main + v{version}. Chờ CI dựng latest.json ...")
    if not wait_for_manifest(version):
        print("[CẢNH BÁO] Hết thời gian chờ mà latest.json chưa báo bản mới: xem tab Actions trên GitHub. "
              "KHÔNG xóa/di chuyển tag; nếu CI lỗi hãy sửa rồi phát hành số kế tiếp.")
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
