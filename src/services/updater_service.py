# -*- coding: utf-8 -*-
"""
Dịch vụ Portable Hot-Update:
- Kiểm tra manifest latest.json từ HTTP(S) hoặc thư mục LAN/NAS/cục bộ.
- Tải/đọc patch .zip, xác thực SHA-256, chống Zip Slip, kiểm tra min_runtime_abi.
- Giải nén vào _update_staging/app_new và gắn cờ .pending_verify.
- Sinh script _apply_update.cmd chạy nền để hoán đổi nguyên tử app -> app_bak, app_new -> app và khởi động lại.
- Hỗ trợ xác nhận boot thành công và rollback thủ công/tự động khi bản mới lỗi.

Cập nhật nhảy cóc (người dùng lâu không cập nhật, từ v2.1.5 lên thẳng v2.1.22):
- Mỗi gói patch chứa TRỌN mã nguồn `src/` (không phải diff), nên chỉ cần tải đúng 1 gói mới nhất; không phải cài lần
  lượt từng bản. app/ cũ được thay nguyên khối nên tệp đã xoá ở các bản giữa không còn sót lại.
- Manifest kèm `releases` (lịch sử phát hành) để hiện gộp ghi chú của mọi bản bị nhảy qua.
- Manifest/patch kèm `required_modules` (thư viện bên thứ ba mà mã nguồn mới import khi nạp module). Runtime đóng gói
  (_internal) của bản rất cũ có thể thiếu thư viện được thêm ở bản giữa mà người phát hành quên tăng RUNTIME_ABI:
  kiểm tra ngay trong tiến trình đang chạy và yêu cầu tải bản Portable đầy đủ thay vì cài rồi crash lúc khởi động.
"""
from __future__ import annotations

import ast
import hashlib
import importlib.util
import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import warnings
import zipfile
from dataclasses import dataclass, field
from typing import Callable

from src.core.update_compat import MAX_MANIFEST_RELEASES, scan_required_modules  # noqa: F401
from src.core.version import APP_VERSION, RUNTIME_ABI, is_newer_version, parse_version


class UpdateCancelledError(Exception):
    """Người dùng đã hủy quá trình tải/cập nhật."""


class UpdateEnvironmentError(RuntimeError):
    """Môi trường không đủ điều kiện cập nhật (thiếu quyền ghi, thiếu dung lượng đĩa)."""


def check_write_permission(base_dir: str) -> None:
    """Kiểm tra thư mục cài đặt có quyền ghi trước khi tải/hoán đổi (tránh lỗi ở Program Files)."""
    probe = os.path.join(base_dir, f".write_probe_{os.getpid()}")
    try:
        os.makedirs(base_dir, exist_ok=True)
        with open(probe, "w", encoding="utf-8") as f:
            f.write("ok")
        os.remove(probe)
    except OSError as ex:
        raise UpdateEnvironmentError(
            f"Không có quyền ghi vào thư mục ứng dụng:\n{base_dir}\n"
            f"Hãy di chuyển thư mục ra ngoài Program Files hoặc chạy với quyền phù hợp.\n({ex})"
        ) from ex


def check_disk_space(base_dir: str, required_bytes: int) -> None:
    """Kiểm tra dung lượng ổ đĩa trống (tối thiểu 50 MB hoặc 5 lần kích thước patch)."""
    min_needed = max(50 * 1024 * 1024, int(required_bytes or 0) * 5)
    try:
        usage = shutil.disk_usage(base_dir)
    except OSError:
        return
    if usage.free < min_needed:
        free_mb = usage.free / (1024 * 1024)
        need_mb = min_needed / (1024 * 1024)
        raise UpdateEnvironmentError(
            f"Ổ đĩa không đủ dung lượng trống để cập nhật (còn {free_mb:.1f} MB, cần tối thiểu {need_mb:.1f} MB)."
        )


def _urlopen_with_retry(
    req: urllib.request.Request,
    timeout: float,
    retries: int = 3,
    cancel_event: threading.Event | None = None,
):
    """Mở kết nối HTTP(S) có retry + backoff khi mạng chập chờn hoặc server trả 5xx/429."""
    last_err: Exception | None = None
    for attempt in range(retries):
        if cancel_event is not None and cancel_event.is_set():
            raise UpdateCancelledError("Đã hủy cập nhật.")
        try:
            return urllib.request.urlopen(req, timeout=timeout)
        except urllib.error.HTTPError as ex:
            last_err = ex
            if ex.code not in (429, 500, 502, 503, 504) or attempt >= retries - 1:
                raise
        except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as ex:
            last_err = ex
            if attempt >= retries - 1:
                raise
        time.sleep(1.0 * (attempt + 1))
    assert last_err is not None
    raise last_err


def _verify_staged_python_sanity(app_new_dir: str) -> None:
    """Kiểm chứng cú pháp Python (AST + UTF-8) cho TOÀN BỘ tệp .py vừa giải nén trước khi cho phép hoán đổi."""
    py_count = 0
    for root, _dirs, files in os.walk(app_new_dir):
        for fname in files:
            if not fname.lower().endswith(".py"):
                continue
            target = os.path.join(root, fname)
            rel = os.path.relpath(target, app_new_dir).replace("\\", "/")
            try:
                with open(target, "r", encoding="utf-8") as f:
                    with warnings.catch_warnings():
                        warnings.simplefilter("ignore", SyntaxWarning)
                        ast.parse(f.read(), filename=rel)
                py_count += 1
            except (SyntaxError, UnicodeDecodeError) as ex:
                raise ValueError(f"Gói cập nhật chứa mã nguồn lỗi cú pháp ({rel}): {ex}") from ex
    if py_count == 0:
        raise ValueError("Gói cập nhật không chứa tệp mã nguồn Python (.py) hợp lệ.")


def _verify_staged_file_hashes(app_new_dir: str, file_hashes: dict, strip_app_prefix: bool = False) -> None:
    """Đối chiếu SHA-256 từng tệp đã giải nén với danh mục trong patch_meta.json (chống thiếu/hỏng tệp hoặc bị AV cắt ngang)."""
    if not isinstance(file_hashes, dict) or not file_hashes:
        return
    for raw_rel, expected_hash in file_hashes.items():
        if not isinstance(raw_rel, str) or not isinstance(expected_hash, str):
            continue
        clean_rel = _validate_zip_member(raw_rel)
        rel_path = clean_rel[4:] if (strip_app_prefix and clean_rel.startswith("app/")) else clean_rel
        if not rel_path:
            continue
        target = os.path.join(app_new_dir, rel_path.replace("/", os.sep))
        if not os.path.isfile(target):
            raise ValueError(f"Gói cập nhật thiếu tệp bắt buộc sau giải nén: {rel_path}")
        actual_hash = compute_sha256(target)
        if actual_hash != expected_hash.strip().lower():
            raise ValueError(
                f"Tệp '{rel_path}' bị hỏng khi giải nén (SHA-256 kỳ vọng {expected_hash[:12]}, nhận {actual_hash[:12]})."
            )


def find_missing_modules(modules: list[str]) -> list[str]:
    """Các module không import được trong runtime đang chạy (bản .exe dùng chính _internal của nó)."""
    missing = []
    for name in modules or ():
        name = str(name or "").strip()
        if not name or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            continue
        try:
            if importlib.util.find_spec(name) is None:
                missing.append(name)
        except (ImportError, ValueError):
            missing.append(name)
    return missing


def _normalize_releases(raw) -> list[dict]:
    out: list[dict] = []
    if not isinstance(raw, list):
        return out
    for item in raw:
        if not isinstance(item, dict):
            continue
        ver = str(item.get("version") or "").strip().lstrip("vV")
        if not ver:
            continue
        out.append({
            "version": ver,
            "published_at": str(item.get("published_at") or "").strip(),
            "changelog": str(item.get("changelog") or "").strip(),
            "min_runtime_abi": int(item.get("min_runtime_abi", 1) or 1),
        })
    return out


@dataclass
class UpdateInfo:
    version: str
    min_runtime_abi: int
    published_at: str
    changelog: str
    patch_url: str
    patch_sha256: str
    patch_size_bytes: int
    is_newer: bool
    requires_full_reinstall: bool
    source_dir: str = ""
    current_version: str = APP_VERSION
    # Các bản mới hơn bản đang chạy, cũ -> mới (gồm cả bản đích), lấy từ `releases` của manifest
    releases_between: list = field(default_factory=list)
    required_modules: list = field(default_factory=list)
    missing_modules: list = field(default_factory=list)

    @property
    def skipped_versions(self) -> list[str]:
        """Các bản trung gian sẽ được nhảy qua (không gồm bản đích)."""
        return [r["version"] for r in self.releases_between if parse_version(r["version"]) < parse_version(self.version)]

    def cumulative_changelog(self, max_releases: int = 8, max_chars: int = 1800) -> str:
        """Ghi chú gộp từ mới nhất về cũ; quá dài thì cắt và ghi số bản còn lại."""
        rels = list(reversed(self.releases_between)) or [
            {"version": self.version, "changelog": self.changelog, "published_at": self.published_at}
        ]
        parts: list[str] = []
        used = 0
        shown = 0
        for r in rels:
            note = (r.get("changelog") or "").strip() or "(Không có ghi chú)"
            block = f"v{r['version']}: {note}"
            if shown >= max_releases or (shown and used + len(block) > max_chars):
                break
            parts.append(block)
            used += len(block)
            shown += 1
        rest = len(rels) - shown
        if rest > 0:
            parts.append(f"... và {rest} bản cũ hơn.")
        return "\n".join(parts)


def is_portable_frozen() -> bool:
    """Trả về True nếu đang chạy từ bản build PyInstaller (.exe)."""
    return bool(getattr(sys, "frozen", False))


def get_app_dir(base_dir: str) -> str:
    return os.path.join(base_dir, "app")


def get_backup_dir(base_dir: str) -> str:
    return os.path.join(base_dir, "app_bak")


def get_staging_dir(base_dir: str) -> str:
    return os.path.join(base_dir, "_update_staging")


def has_rollback_backup(base_dir: str) -> bool:
    """Kiểm tra có bản sao lưu app_bak/src hợp lệ để khôi phục hay không."""
    return os.path.isdir(os.path.join(get_backup_dir(base_dir), "src"))


def get_rollback_backup_version(base_dir: str) -> str | None:
    """Trả về số phiên bản của bản sao lưu app_bak (ví dụ '2.1.70'), hoặc None nếu chưa có bản sao lưu."""
    if not has_rollback_backup(base_dir):
        return None
    ver_py = os.path.join(get_backup_dir(base_dir), "src", "core", "version.py")
    ver = _extract_version_from_file(ver_py)
    return ver if ver and ver != "unknown" else "trước đó"


def compute_sha256(file_path: str) -> str:
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        while True:
            chunk = f.read(262144)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest().lower()


def _is_http_source(source: str) -> bool:
    low = source.strip().lower()
    return low.startswith("http://") or low.startswith("https://")


def _resolve_manifest_location(manifest_source: str) -> tuple[str, bool]:
    src = str(manifest_source or "").strip()
    if not src:
        raise ValueError("Chưa cấu hình nguồn cập nhật (URL hoặc thư mục LAN/cục bộ).")
    if _is_http_source(src):
        if src.endswith("/"):
            return src + "latest.json", True
        parsed = urllib.parse.urlparse(src)
        if not parsed.path.lower().endswith(".json") and not parsed.query:
            return src.rstrip("/") + "/latest.json", True
        return src, True

    expanded = os.path.abspath(src) if not src.startswith("\\\\") else src
    if os.path.isdir(expanded):
        expanded = os.path.join(expanded, "latest.json")
    return expanded, False


def _fetch_github_manifest_fallback(location: str, current_version: str, timeout: float) -> tuple[dict, str] | None:
    """
    Dự phòng khi GitHub `.../releases/latest/download/latest.json` trả 404 (ví dụ CI đang upload dở bản mới):
    truy vấn GitHub Releases API để tìm bản phát hành gần nhất đã đính kèm sẵn `latest.json`.
    """
    m = re.match(r"^https://github\.com/([^/]+)/([^/]+)/releases/", location.strip(), re.IGNORECASE)
    if not m:
        return None
    owner, repo = m.group(1), m.group(2)
    api_url = f"https://api.github.com/repos/{owner}/{repo}/releases?per_page=5"
    req = urllib.request.Request(
        api_url,
        headers={
            "User-Agent": f"ScriptExtractor/{current_version}",
            "Accept": "application/vnd.github+json",
            "Cache-Control": "no-cache",
        },
    )
    with _urlopen_with_retry(req, timeout=timeout, retries=2) as resp:
        releases = json.loads(resp.read().decode("utf-8"))
    if not isinstance(releases, list):
        return None
    for rel in releases:
        if not isinstance(rel, dict) or rel.get("draft") or rel.get("prerelease"):
            continue
        for asset in rel.get("assets") or ():
            if isinstance(asset, dict) and asset.get("name") == "latest.json":
                dl_url = str(asset.get("browser_download_url") or "").strip()
                if dl_url:
                    m_req = urllib.request.Request(
                        dl_url,
                        headers={
                            "User-Agent": f"ScriptExtractor/{current_version}",
                            "Cache-Control": "no-cache",
                            "Pragma": "no-cache",
                        },
                    )
                    with _urlopen_with_retry(m_req, timeout=timeout, retries=2) as m_resp:
                        data = json.loads(m_resp.read().decode("utf-8"))
                    return data, dl_url.rsplit("/", 1)[0] + "/"
    return None


def check_for_update(
    manifest_source: str,
    current_version: str = APP_VERSION,
    current_abi: int = RUNTIME_ABI,
    timeout: float = 15.0,
) -> UpdateInfo:
    """Đọc latest.json từ HTTP(S) hoặc đường dẫn cục bộ/UNC và trả về UpdateInfo."""
    location, is_http = _resolve_manifest_location(manifest_source)

    if is_http:
        req = urllib.request.Request(
            location,
            headers={
                "User-Agent": f"ScriptExtractor/{current_version}",
                "Cache-Control": "no-cache",
                "Pragma": "no-cache",
            },
        )
        try:
            with _urlopen_with_retry(req, timeout=timeout, retries=3) as resp:
                raw_bytes = resp.read()
            data = json.loads(raw_bytes.decode("utf-8"))
            source_dir = location.rsplit("/", 1)[0] + "/"
        except urllib.error.HTTPError as ex:
            if ex.code == 404:
                fb = _fetch_github_manifest_fallback(location, current_version, timeout)
                if fb is not None:
                    data, source_dir = fb
                    location = source_dir + "latest.json"
                else:
                    raise
            else:
                raise
    else:
        if not os.path.isfile(location):
            raise FileNotFoundError(f"Không tìm thấy tệp manifest: {location}")
        with open(location, "r", encoding="utf-8") as f:
            data = json.load(f)
        source_dir = os.path.dirname(location)

    if not isinstance(data, dict):
        raise ValueError("Manifest cập nhật không đúng định dạng JSON object.")

    version = str(data.get("version") or "").strip()
    if not version:
        raise ValueError("Manifest thiếu trường 'version'.")

    raw_patch_url = str(data.get("patch_url") or data.get("url") or "").strip()
    if not raw_patch_url:
        raise ValueError("Manifest thiếu trường 'patch_url'.")

    if _is_http_source(raw_patch_url):
        resolved_patch_url = raw_patch_url
    elif is_http:
        resolved_patch_url = urllib.parse.urljoin(location, raw_patch_url)
    elif os.path.isabs(raw_patch_url):
        resolved_patch_url = raw_patch_url
    else:
        resolved_patch_url = os.path.join(source_dir, raw_patch_url)

    min_abi = int(data.get("min_runtime_abi", 1) or 1)
    published_at = str(data.get("published_at") or "").strip()
    changelog = str(data.get("changelog") or "").strip()
    patch_sha256 = str(data.get("patch_sha256") or data.get("sha256") or "").strip().lower()
    patch_size = int(data.get("patch_size_bytes") or data.get("size_bytes") or 0)

    releases = _normalize_releases(data.get("releases"))
    target_key = parse_version(version)
    between = sorted(
        (r for r in releases
         if is_newer_version(r["version"], current_version) and parse_version(r["version"]) <= target_key),
        key=lambda r: parse_version(r["version"]),
    )
    # Bản trung gian nào đòi ABI cao hơn cũng tính (phòng manifest bản đích ghi thấp do lỗi phát hành)
    min_abi = max([min_abi] + [r["min_runtime_abi"] for r in between])
    required = [str(m) for m in (data.get("required_modules") or []) if isinstance(m, str)]
    missing = find_missing_modules(required) if is_newer_version(version, current_version) else []

    return UpdateInfo(
        version=version,
        min_runtime_abi=min_abi,
        published_at=published_at,
        changelog=changelog,
        patch_url=resolved_patch_url,
        patch_sha256=patch_sha256,
        patch_size_bytes=patch_size,
        is_newer=is_newer_version(version, current_version),
        requires_full_reinstall=min_abi > int(current_abi) or bool(missing),
        source_dir=source_dir,
        current_version=current_version,
        releases_between=between,
        required_modules=required,
        missing_modules=missing,
    )


def _extract_version_from_file(version_py_path: str) -> str:
    try:
        with open(version_py_path, "r", encoding="utf-8") as f:
            content = f.read()
        m = re.search(r'''APP_VERSION\s*(?::\s*str\s*)?=\s*["']([^"']+)["']''', content)
        if m:
            return m.group(1).strip()
    except Exception:
        pass
    return "unknown"


def _validate_zip_member(member_name: str) -> str:
    normalized = member_name.replace("\\", "/")
    if normalized.startswith("/") or re.match(r"^[A-Za-z]:", normalized):
        raise ValueError(f"Tệp zip chứa đường dẫn tuyệt đối không an toàn: {member_name}")
    parts = [p for p in normalized.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        raise ValueError(f"Tệp zip chứa đường dẫn vượt cấp (Zip Slip): {member_name}")
    return "/".join(parts)


def stage_patch_from_zip(
    zip_path: str,
    base_dir: str,
    expected_sha256: str = "",
    current_abi: int = RUNTIME_ABI,
) -> tuple[str, str]:
    """
    Kiểm tra SHA-256, chống Zip Slip, kiểm tra cấu trúc patch và giải nén vào
    `<base_dir>/_update_staging/app_new`. Trả về `(app_new_dir, staged_version)`.
    """
    if not os.path.isfile(zip_path):
        raise FileNotFoundError(f"Không tìm thấy tệp patch: {zip_path}")

    exp = (expected_sha256 or "").strip().lower()
    if exp:
        actual = compute_sha256(zip_path)
        if actual != exp:
            raise ValueError(
                f"Mã kiểm tra SHA-256 không khớp!\nKỳ vọng: {exp}\nThực tế: {actual}"
            )

    staging_dir = get_staging_dir(base_dir)
    app_new_dir = os.path.join(staging_dir, "app_new")
    if os.path.exists(app_new_dir):
        shutil.rmtree(app_new_dir, ignore_errors=True)
    os.makedirs(app_new_dir, exist_ok=True)

    with zipfile.ZipFile(zip_path, "r") as zf:
        corrupt_member = zf.testzip()
        if corrupt_member is not None:
            raise ValueError(f"Gói cập nhật bị lỗi CRC tại tệp: {corrupt_member}")

        safe_entries: list[tuple[zipfile.ZipInfo, str]] = []
        has_root_src = False
        has_app_prefixed_src = False
        meta_member: zipfile.ZipInfo | None = None
        parsed_meta: dict = {}

        for info in zf.infolist():
            clean_rel = _validate_zip_member(info.filename)
            if not clean_rel:
                continue
            if clean_rel == "src/core/version.py":
                has_root_src = True
            elif clean_rel == "app/src/core/version.py":
                has_app_prefixed_src = True
            if clean_rel in ("patch_meta.json", "app/patch_meta.json"):
                meta_member = info
            safe_entries.append((info, clean_rel))

        if not has_root_src and not has_app_prefixed_src:
            raise ValueError(
                "Tệp zip không phải gói patch hợp lệ (thiếu 'src/core/version.py')."
            )

        strip_app_prefix = has_app_prefixed_src and not has_root_src

        if meta_member is not None:
            try:
                parsed_meta = json.loads(zf.read(meta_member).decode("utf-8"))
                if not isinstance(parsed_meta, dict):
                    parsed_meta = {}
                min_abi = int(parsed_meta.get("min_runtime_abi", 1) or 1)
                if min_abi > int(current_abi):
                    raise RuntimeError(
                        f"Bản patch yêu cầu Runtime ABI {min_abi} (hiện tại: {current_abi}). "
                        "Vui lòng tải bản Portable đầy đủ mới."
                    )
                missing = find_missing_modules(parsed_meta.get("required_modules") or [])
                if missing:
                    raise RuntimeError(
                        "Bản patch cần thư viện mà bản cài hiện tại chưa có: " + ", ".join(missing)
                        + ". Vui lòng tải bản Portable đầy đủ mới."
                    )
            except RuntimeError:
                raise
            except Exception:
                parsed_meta = {}

        abs_app_new = os.path.abspath(app_new_dir)
        for info, clean_rel in safe_entries:
            rel_path = clean_rel[4:] if (strip_app_prefix and clean_rel.startswith("app/")) else clean_rel
            if not rel_path or info.is_dir():
                continue
            dest_path = os.path.abspath(os.path.join(abs_app_new, rel_path))
            if not (dest_path == abs_app_new or dest_path.startswith(abs_app_new + os.sep)):
                raise ValueError(f"Đường dẫn giải nén vượt khỏi vùng an toàn: {rel_path}")
            os.makedirs(os.path.dirname(dest_path), exist_ok=True)
            with zf.open(info, "r") as src_f, open(dest_path, "wb") as dst_f:
                shutil.copyfileobj(src_f, dst_f)

    _verify_staged_file_hashes(app_new_dir, parsed_meta.get("file_hashes") or {}, strip_app_prefix=strip_app_prefix)
    _verify_staged_python_sanity(app_new_dir)

    version_py = os.path.join(app_new_dir, "src", "core", "version.py")
    staged_version = _extract_version_from_file(version_py)
    meta_ver = str(parsed_meta.get("version") or "").strip().lstrip("vV")
    if meta_ver and staged_version != "unknown" and parse_version(staged_version) != parse_version(meta_ver):
        raise ValueError(
            f"Phiên bản trong mã nguồn (v{staged_version}) không khớp với metadata gói cập nhật (v{meta_ver})."
        )

    pending_flag = os.path.join(app_new_dir, ".pending_verify")
    with open(pending_flag, "w", encoding="utf-8") as f:
        json.dump(
            {"version": staged_version, "staged_at": time.strftime("%Y-%m-%d %H:%M:%S")},
            f,
            ensure_ascii=False,
        )

    return app_new_dir, staged_version


def full_reinstall_reason(info: UpdateInfo) -> str:
    if info.missing_modules:
        return (f"Phiên bản {info.version} cần thư viện mà bản cài hiện tại chưa có: "
                + ", ".join(info.missing_modules) + ".")
    return f"Phiên bản {info.version} yêu cầu Runtime ABI {info.min_runtime_abi} (hiện tại: {RUNTIME_ABI})."


def inspect_patch_zip(zip_path: str) -> dict:
    """Đọc nhanh thông tin phiên bản và ghi chú từ gói patch .zip ngoại tuyến mà chưa giải nén ra thư mục đích."""
    if not os.path.isfile(zip_path):
        raise FileNotFoundError(f"Không tìm thấy tệp patch: {zip_path}")
    info_out: dict = {"version": "unknown", "changelog": "", "min_runtime_abi": 1, "size_bytes": os.path.getsize(zip_path)}
    with zipfile.ZipFile(zip_path, "r") as zf:
        for member in zf.infolist():
            clean_rel = _validate_zip_member(member.filename)
            if clean_rel in ("patch_meta.json", "app/patch_meta.json"):
                try:
                    meta = json.loads(zf.read(member).decode("utf-8"))
                    if isinstance(meta, dict):
                        if meta.get("version"):
                            info_out["version"] = str(meta["version"]).strip().lstrip("vV")
                        info_out["changelog"] = str(meta.get("changelog") or "").strip()
                        info_out["min_runtime_abi"] = int(meta.get("min_runtime_abi", 1) or 1)
                except Exception:
                    pass
            elif clean_rel in ("src/core/version.py", "app/src/core/version.py") and info_out["version"] == "unknown":
                try:
                    content = zf.read(member).decode("utf-8")
                    m = re.search(r'''APP_VERSION\s*(?::\s*str\s*)?=\s*["']([^"']+)["']''', content)
                    if m:
                        info_out["version"] = m.group(1).strip()
                except Exception:
                    pass
    return info_out


def stage_patch_from_url(
    info: UpdateInfo,
    base_dir: str,
    progress_cb: Callable[[int, int], None] | None = None,
    timeout: float = 60.0,
    cancel_event: threading.Event | None = None,
) -> tuple[str, str]:
    """Tải gói patch từ HTTP(S) (hỗ trợ HTTP Range resume khi rớt mạng) hoặc copy từ LAN/cục bộ, kiểm chứng đầy đủ."""
    if info.requires_full_reinstall:
        raise RuntimeError(full_reinstall_reason(info) + " Vui lòng tải bản Portable đầy đủ.")

    check_write_permission(base_dir)
    check_disk_space(base_dir, info.patch_size_bytes)

    staging_dir = get_staging_dir(base_dir)
    os.makedirs(staging_dir, exist_ok=True)
    patch_zip = os.path.join(staging_dir, "patch.zip")
    part_zip = os.path.join(staging_dir, "patch.zip.part")

    try:
        if _is_http_source(info.patch_url):
            if not (info.patch_sha256 or "").strip():
                raise ValueError("Manifest từ máy chủ thiếu mã kiểm tra SHA-256 (từ chối cài đặt gói không có chữ ký băm).")
            if os.path.isfile(part_zip):
                try:
                    os.remove(part_zip)
                except OSError:
                    pass

            downloaded = 0
            total = int(info.patch_size_bytes or 0)
            max_stream_attempts = 3
            for stream_attempt in range(max_stream_attempts):
                if cancel_event is not None and cancel_event.is_set():
                    raise UpdateCancelledError("Người dùng đã hủy tải bản cập nhật.")
                headers = {
                    "User-Agent": f"ScriptExtractor/{APP_VERSION}",
                    "Cache-Control": "no-cache",
                }
                if downloaded > 0:
                    headers["Range"] = f"bytes={downloaded}-"
                req = urllib.request.Request(info.patch_url, headers=headers)
                try:
                    with _urlopen_with_retry(req, timeout=timeout, retries=3, cancel_event=cancel_event) as resp:
                        status_code = int(getattr(resp, "status", 200) or 200)
                        if downloaded > 0 and status_code != 206:
                            # Server không hỗ trợ Range -> tải lại từ byte 0
                            downloaded = 0
                        cl = int(resp.headers.get("Content-Length") or 0)
                        if status_code == 206 and cl > 0:
                            total = downloaded + cl
                        elif cl > 0:
                            total = cl
                        mode = "ab" if (downloaded > 0 and status_code == 206) else "wb"
                        with open(part_zip, mode) as out_f:
                            while True:
                                if cancel_event is not None and cancel_event.is_set():
                                    raise UpdateCancelledError("Người dùng đã hủy tải bản cập nhật.")
                                chunk = resp.read(65536)
                                if not chunk:
                                    break
                                out_f.write(chunk)
                                downloaded += len(chunk)
                                if progress_cb is not None:
                                    progress_cb(downloaded, total)
                    if total <= 0 or downloaded >= total:
                        break
                    if stream_attempt >= max_stream_attempts - 1:
                        raise IOError(f"Luồng tải bị ngắt giữa chừng ({downloaded}/{total} bytes).")
                except UpdateCancelledError:
                    raise
                except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException):
                    if stream_attempt >= max_stream_attempts - 1:
                        raise
                    time.sleep(1.0 * (stream_attempt + 1))

            os.replace(part_zip, patch_zip)
        else:
            if not os.path.isfile(info.patch_url):
                raise FileNotFoundError(f"Không tìm thấy tệp patch: {info.patch_url}")
            if cancel_event is not None and cancel_event.is_set():
                raise UpdateCancelledError("Người dùng đã hủy tải bản cập nhật.")
            total = os.path.getsize(info.patch_url)
            shutil.copy2(info.patch_url, part_zip)
            os.replace(part_zip, patch_zip)
            if progress_cb is not None:
                progress_cb(total, total)

        if info.patch_size_bytes > 0:
            actual_size = os.path.getsize(patch_zip)
            if actual_size != info.patch_size_bytes:
                raise ValueError(
                    f"Kích thước tệp tải về không khớp (kỳ vọng {info.patch_size_bytes} bytes, nhận {actual_size} bytes)."
                )

        app_new_dir, staged_ver = stage_patch_from_zip(
            patch_zip,
            base_dir,
            expected_sha256=info.patch_sha256,
            current_abi=RUNTIME_ABI,
        )
        if info.version and staged_ver != "unknown" and parse_version(staged_ver) != parse_version(info.version):
            raise ValueError(
                f"Phiên bản gói tải về (v{staged_ver}) không khớp với manifest (v{info.version})."
            )
        return app_new_dir, staged_ver
    except Exception:
        for fp in (part_zip, patch_zip):
            if os.path.isfile(fp):
                try:
                    os.remove(fp)
                except OSError:
                    pass
        raise


def launch_swap_and_restart(
    base_dir: str,
    exe_path: str | None = None,
    pid: int | None = None,
    spawn: bool = True,
) -> str:
    """
    Sinh script `_update_staging/_apply_update.ps1` chạy ẩn hoàn toàn (không cửa sổ console)
    để chờ PID hiện tại thoát, hoán đổi nguyên tử `app -> app_bak`, `app_new -> app`,
    dọn staging và mở lại ứng dụng.
    """
    staging_dir = get_staging_dir(base_dir)
    app_new_dir = os.path.join(staging_dir, "app_new")
    if not os.path.isdir(app_new_dir):
        raise FileNotFoundError("Không có bản cập nhật đã giải nén trong _update_staging/app_new.")

    os.makedirs(staging_dir, exist_ok=True)
    script_path = os.path.join(staging_dir, "_apply_update.ps1")
    target_pid = int(pid or os.getpid())
    target_exe = exe_path if exe_path is not None else (
        sys.executable if is_portable_frozen() else ""
    )

    def _ps_quote(s: str) -> str:
        return "'" + str(s).replace("'", "''") + "'"

    ps_content = f"""$ErrorActionPreference = 'Stop'
$BaseDir    = {_ps_quote(base_dir)}
$AppDir     = {_ps_quote(get_app_dir(base_dir))}
$BakDir     = {_ps_quote(get_backup_dir(base_dir))}
$BakPrevDir = Join-Path $BaseDir 'app_bak_prev'
$NewDir     = {_ps_quote(app_new_dir)}
$StageDir   = {_ps_quote(staging_dir)}
$ExePath    = {_ps_quote(target_exe)}
$TargetPid  = {target_pid}
$LogDir     = Join-Path $BaseDir 'logs'
New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
$LogFile    = Join-Path $LogDir 'updater.log'

function Write-Log([string]$msg) {{
    $ts = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'
    Add-Content -Path $LogFile -Value "[$ts] $msg" -Encoding UTF8
}}

try {{
    Write-Log "Bat dau cap nhat (PID=$TargetPid)"
    $exited = $false
    for ($i = 0; $i -lt 120; $i++) {{
        $p = Get-Process -Id $TargetPid -ErrorAction SilentlyContinue
        if (-not $p) {{ $exited = $true; break }}
        Start-Sleep -Milliseconds 250
    }}
    if (-not $exited) {{
        Write-Log "Huy hoan doi: tien trinh cu (PID=$TargetPid) van chua thoat sau 30 giay."
        exit 1
    }}
    Start-Sleep -Milliseconds 400

    $NewVerPy = Join-Path $NewDir 'src\\core\\version.py'
    if (-not (Test-Path $NewVerPy)) {{
        Write-Log "Huy hoan doi: thieu tep version.py trong ban moi ($NewVerPy)."
        exit 1
    }}

    $swapped = $false
    for ($attempt = 1; $attempt -le 12; $attempt++) {{
        try {{
            if (Test-Path $BakPrevDir) {{
                Remove-Item -Path $BakPrevDir -Recurse -Force
            }}
            if (Test-Path $BakDir) {{
                Move-Item -Path $BakDir -Destination $BakPrevDir -Force
            }}
            if (Test-Path $AppDir) {{
                Move-Item -Path $AppDir -Destination $BakDir -Force
            }}
            Move-Item -Path $NewDir -Destination $AppDir -Force
            if (-not (Test-Path (Join-Path $AppDir 'src\\core\\version.py'))) {{
                throw "Thieu src\\core\\version.py sau khi hoan doi."
            }}
            if (Test-Path $BakPrevDir) {{
                Remove-Item -Path $BakPrevDir -Recurse -Force -ErrorAction SilentlyContinue
            }}
            $swapped = $true
            break
        }} catch {{
            Write-Log "Lan thu $attempt that bai: $($_.Exception.Message)"
            if ((Test-Path $BakDir) -and (-not (Test-Path (Join-Path $AppDir 'src\\core\\version.py')))) {{
                try {{
                    if (Test-Path $AppDir) {{ Remove-Item -Path $AppDir -Recurse -Force -ErrorAction SilentlyContinue }}
                    Move-Item -Path $BakDir -Destination $AppDir -Force
                }} catch {{}}
            }}
            if ((Test-Path $BakPrevDir) -and (-not (Test-Path $BakDir))) {{
                try {{ Move-Item -Path $BakPrevDir -Destination $BakDir -Force }} catch {{}}
            }}
            Start-Sleep -Milliseconds 500
        }}
    }}

    if ($swapped) {{
        Write-Log "Hoan doi 3 buoc thanh cong -> khoi dong lai app."
    }} else {{
        Write-Log "Khong the hoan doi sau 12 lan thu -> giu nguyen ban on dinh."
    }}
    if ($ExePath -and $ExePath.ToLower().EndsWith('.exe') -and (Test-Path $ExePath)) {{
        Start-Process -FilePath $ExePath -ArgumentList '--after-update' -WorkingDirectory $BaseDir
    }}
}} catch {{
    Write-Log "Loi nghiem trong: $($_.Exception.Message)"
}} finally {{
    Start-Sleep -Milliseconds 300
    Remove-Item -Path $StageDir -Recurse -Force -ErrorAction SilentlyContinue
}}
"""

    with open(script_path, "w", encoding="utf-8-sig", newline="\r\n") as f:
        f.write(ps_content)

    if spawn and sys.platform == "win32":
        # Chỉ dùng CREATE_NO_WINDOW (không kết hợp DETACHED_PROCESS vì sẽ làm mất tác dụng ẩn cửa sổ trên Windows)
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        subprocess.Popen(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-WindowStyle",
                "Hidden",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                script_path,
            ],
            cwd=base_dir,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=flags,
            close_fds=True,
        )

    return script_path


def mark_boot_verified(base_dir: str) -> bool:
    """Xóa các cờ .pending_verify, .booting và dọn _update_staging thừa sau khi khởi động ổn định."""
    app_dir = get_app_dir(base_dir)
    removed = False
    for name in (".pending_verify", ".booting"):
        flag_path = os.path.join(app_dir, name)
        if os.path.isfile(flag_path):
            try:
                os.remove(flag_path)
                removed = True
            except OSError:
                pass
    staging_dir = get_staging_dir(base_dir)
    if os.path.isdir(staging_dir):
        shutil.rmtree(staging_dir, ignore_errors=True)
    return removed


def rollback_update(base_dir: str) -> bool:
    """Khôi phục `app_bak` trở lại `app` nếu có bản sao lưu hợp lệ."""
    app_dir = get_app_dir(base_dir)
    bak_dir = get_backup_dir(base_dir)
    failed_dir = os.path.join(base_dir, "app_failed")

    if not os.path.isdir(os.path.join(bak_dir, "src")):
        return False

    if os.path.exists(failed_dir):
        shutil.rmtree(failed_dir, ignore_errors=True)
    if os.path.exists(app_dir):
        try:
            os.replace(app_dir, failed_dir)
        except OSError:
            shutil.rmtree(app_dir, ignore_errors=True)

    os.replace(bak_dir, app_dir)
    shutil.rmtree(failed_dir, ignore_errors=True)
    mark_boot_verified(base_dir)
    return True


def launch_rollback_and_restart(
    base_dir: str,
    exe_path: str | None = None,
    pid: int | None = None,
    spawn: bool = True,
) -> str:
    """
    Sinh script chạy nền chờ tiến trình hiện tại thoát rồi khôi phục nguyên tử `app_bak -> app`
    và mở lại ứng dụng với cờ `--after-rollback`.
    """
    if not has_rollback_backup(base_dir):
        raise FileNotFoundError("Không tìm thấy bản sao lưu hợp lệ trong app_bak để khôi phục.")

    staging_dir = get_staging_dir(base_dir)
    os.makedirs(staging_dir, exist_ok=True)
    script_path = os.path.join(staging_dir, "_rollback_update.ps1")
    target_pid = int(pid or os.getpid())
    target_exe = exe_path if exe_path is not None else (
        sys.executable if is_portable_frozen() else ""
    )

    def _ps_quote(s: str) -> str:
        return "'" + str(s).replace("'", "''") + "'"

    ps_content = f"""$ErrorActionPreference = 'Stop'
$BaseDir   = {_ps_quote(base_dir)}
$AppDir    = {_ps_quote(get_app_dir(base_dir))}
$BakDir    = {_ps_quote(get_backup_dir(base_dir))}
$FailedDir = Join-Path $BaseDir 'app_failed'
$StageDir  = {_ps_quote(staging_dir)}
$ExePath   = {_ps_quote(target_exe)}
$TargetPid = {target_pid}
$LogDir    = Join-Path $BaseDir 'logs'
New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
$LogFile   = Join-Path $LogDir 'updater.log'

function Write-Log([string]$msg) {{
    $ts = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'
    Add-Content -Path $LogFile -Value "[$ts] $msg" -Encoding UTF8
}}

try {{
    Write-Log "Bat dau rollback ve app_bak (PID=$TargetPid)"
    $exited = $false
    for ($i = 0; $i -lt 120; $i++) {{
        $p = Get-Process -Id $TargetPid -ErrorAction SilentlyContinue
        if (-not $p) {{ $exited = $true; break }}
        Start-Sleep -Milliseconds 250
    }}
    if (-not $exited) {{
        Write-Log "Huy rollback: tien trinh cu (PID=$TargetPid) van chua thoat."
        exit 1
    }}
    Start-Sleep -Milliseconds 400

    for ($attempt = 1; $attempt -le 10; $attempt++) {{
        try {{
            if (Test-Path $FailedDir) {{
                Remove-Item -Path $FailedDir -Recurse -Force
            }}
            if (Test-Path $AppDir) {{
                Move-Item -Path $AppDir -Destination $FailedDir -Force
            }}
            Move-Item -Path $BakDir -Destination $AppDir -Force
            foreach ($flag in @('.booting', '.pending_verify')) {{
                $fp = Join-Path $AppDir $flag
                if (Test-Path $fp) {{ Remove-Item -Path $fp -Force -ErrorAction SilentlyContinue }}
            }}
            Remove-Item -Path $FailedDir -Recurse -Force -ErrorAction SilentlyContinue
            Write-Log "Rollback thanh cong -> khoi dong lai app."
            break
        }} catch {{
            Write-Log "Rollback lan $attempt that bai: $($_.Exception.Message)"
            if ((Test-Path $FailedDir) -and (-not (Test-Path $AppDir))) {{
                try {{ Move-Item -Path $FailedDir -Destination $AppDir -Force }} catch {{}}
            }}
            Start-Sleep -Milliseconds 500
        }}
    }}

    if ($ExePath -and $ExePath.ToLower().EndsWith('.exe') -and (Test-Path $ExePath)) {{
        Start-Process -FilePath $ExePath -ArgumentList '--after-rollback' -WorkingDirectory $BaseDir
    }}
}} catch {{
    Write-Log "Loi rollback: $($_.Exception.Message)"
}} finally {{
    Start-Sleep -Milliseconds 300
    Remove-Item -Path $StageDir -Recurse -Force -ErrorAction SilentlyContinue
}}
"""

    with open(script_path, "w", encoding="utf-8-sig", newline="\r\n") as f:
        f.write(ps_content)

    if spawn and sys.platform == "win32":
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        subprocess.Popen(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-WindowStyle",
                "Hidden",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                script_path,
            ],
            cwd=base_dir,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=flags,
            close_fds=True,
        )

    return script_path
