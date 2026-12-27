# -*- coding: utf-8 -*-
"""
Trạm điều phối & gác cổng Jev (TypeSafe AI System One: Choice / Noul) kết hợp ctx.py:
- Tự động quét cấu trúc dự án mới nhất bằng ctx.py (không lo ARCHITECTURE.md bị lỗi thời khi tách/thêm file).
- `route`: Tầng 1 chọn nhóm thư mục từ cây dự án thật -> Tầng 2 rút AST Skeleton (ctx.extract_universal_skeleton)
  cho các file ứng viên và chốt đúng 1-4 file cần sửa + bộ quy tắc (crud/bugfix/optimize/ui).
- `gate`: Đọc `git diff` -> chấm các câu hỏi nhị phân Noul theo bộ quy tắc tương ứng + chạy compileall/pytest.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

JEV_DIR = Path(__file__).resolve().parent
REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(JEV_DIR) not in sys.path:
    sys.path.insert(0, str(JEV_DIR))   # ctx.py nằm cạnh router.py

import ctx as ctx_tool  # noqa: E402

DEFAULT_RULES_PATH = Path(__file__).resolve().with_name("rules.json")
JEV_INCLUDE = tuple(x for x in os.environ.get("JEV_INCLUDE_DIRS", "").split(",") if x)  # vd: tools
CODE_ROOTS = ("main.py", "src/", "tools/", "agent-harness/cli_anything/script_extractor/")


def load_env_file(env_path: Path) -> None:
    """Nạp biến môi trường từ .env.jev (nếu có) mà không ghi đè biến đã đặt sẵn."""
    if not env_path.is_file():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        key = k.strip()
        val = v.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = val


def resolve_jev_credentials(base_url_override: str = "", model_override: str = "") -> tuple[str, str, str]:
    """Trả về (api_key, base_url, model) theo thứ tự ưu tiên env JEV_* -> TYPESAFE_* -> OPENROUTER_*."""
    load_env_file(JEV_DIR / ".env.jev")   # vị trí chuẩn: cạnh router.py
    load_env_file(REPO_ROOT / ".env.jev")  # dự phòng cho máy cũ (không ghi đè biến đã nạp)
    api_key = (
        os.environ.get("JEV_API_KEY")
        or os.environ.get("TYPESAFE_API_KEY")
        or os.environ.get("OPENROUTER_API_KEY")
        or ""
    ).strip()

    base_url = (
        base_url_override
        or os.environ.get("JEV_BASE_URL")
        or os.environ.get("TYPESAFE_BASE_URL")
        or ""
    ).strip()
    if not base_url:
        base_url = "https://openrouter.ai/api" if api_key.startswith("sk-or-") else "https://api.typesafe.ai"

    model = (model_override or os.environ.get("JEV_MODEL") or "").strip()
    return api_key, base_url, model


def load_rules(rules_path: Path = DEFAULT_RULES_PATH) -> dict[str, Any]:
    return json.loads(rules_path.read_text(encoding="utf-8"))


def discover_project_map(project_dir: Path = REPO_ROOT) -> dict[str, list[str]]:
    """
    Dùng ctx.collect_files_optimized() quét trực tiếp cấu trúc mã nguồn hiện hành (luôn mới 100% sau mỗi lần sửa/tách file),
    gom nhóm theo thư mục cấp 2/3 để Jev định tuyến tầng 1.
    """
    all_files = ctx_tool.collect_files_for_jev(project_dir, "*.py", include=JEV_INCLUDE)
    buckets: dict[str, list[str]] = {}
    for p in all_files:
        try:
            rel = p.relative_to(project_dir).as_posix()
        except ValueError:
            continue
        if not any(rel == root or rel.startswith(root) for root in CODE_ROOTS):
            continue
        parts = rel.split("/")
        if rel == "main.py":
            bucket = "root"
        elif parts[0] == "src" and len(parts) >= 3:
            bucket = f"{parts[0]}/{parts[1]}"
        elif parts[0] == "agent-harness":
            bucket = "agent-harness/cli_anything"
        else:
            bucket = parts[0]
        buckets.setdefault(bucket, []).append(rel)

    for b in buckets:
        buckets[b].sort()
    return dict(sorted(buckets.items()))


def build_skeleton_bundle(rel_paths: list[str], project_dir: Path = REPO_ROOT, max_chars_per_file: int = 12500, level: str = "map") -> dict[str, str]:
    """Tóm tắt file ứng viên. level="map": 1 dòng/file (gửi cho Jev, rẻ token); level="sig": chữ ký đầy đủ (chỉ dùng chấm điểm cục bộ ở dry-run)."""
    out: dict[str, str] = {}
    for rel in rel_paths:
        p = project_dir / rel
        if not p.is_file():
            continue
        try:
            src = ctx_tool.safe_read_text(p)
            skel = ctx_tool.signature_skeleton(src, p) if level == "sig" else ctx_tool.map_line(src, p, rel)
        except Exception:
            skel = ""
        if not skel:
            skel = "(no top-level classes/functions)"
        if len(skel) > max_chars_per_file:
            skel = skel[:max_chars_per_file] + "\n# ... [truncated]"
        out[rel] = skel
    return out


def _create_client(api_key: str, base_url: str):
    try:
        from typesafe_sdk import TypeSafeClient
    except ImportError as ex:
        raise RuntimeError(
            "Chưa cài 'typesafe-sdk'. Hãy chạy: .\\.venv\\Scripts\\pip.exe install typesafe-sdk"
        ) from ex
    return TypeSafeClient(api_key=api_key, base_url=base_url)


def _batch_by_budget(files: list[str], skeletons: dict[str, str], request: str, budget_tokens: int = ctx_tool.JEV_CONTEXT_TOKENS) -> list[list[str]]:
    """Chia file ứng viên thành các lô sao cho (yêu cầu + skeleton + câu hỏi) vừa trần ngữ cảnh của Jev (~3 ký tự/token, chừa 25% dự phòng)."""
    cap = int(budget_tokens * 0.75) * 3 - len(request)
    batches: list[list[str]] = []
    cur: list[str] = []
    used = 0
    for f in files:
        cost = len(f) * 2 + len(skeletons.get(f, "")) + 12  # đường dẫn xuất hiện ở state + câu hỏi
        if cur and used + cost > cap:
            batches.append(cur)
            cur, used = [], 0
        cur.append(f)
        used += cost
    if cur:
        batches.append(cur)
    return batches


def _extract_choice(resp: Any, key: str) -> tuple[str, float]:
    ch = resp.choices[key]
    label = str(getattr(ch, "choice", "") or "")
    conf = float(getattr(ch, "confidence", 0.0) or 0.0)
    return label, conf


def _extract_noul(resp: Any, key: str) -> float:
    return float(getattr(resp.nouls[key], "noul", 0.0) or 0.0)


def _infer_task_type_heuristic(request: str) -> tuple[str, float]:
    low = request.lower()
    if any(k in low for k in ("phát hành", "release", "tag v", "bản mới", "latest.json", "xuất bản phiên bản")):
        return "release", 0.85
    if any(k in low for k in ("ctx.py", "jev", "skill", "rules.json", "workflow", "build_pipeline", "build_patch", "đóng gói", "router")):
        return "tooling", 0.85
    if any(k in low for k in ("gộp", "render", "stream copy", "nối clip", "xuất video", "xuất audio", "xuất media", "remux", "re-encode", "dựng lại")):
        return "media_export", 0.85
    if any(k in low for k in ("lỗi", "bug", "crash", "fix", "sửa lỗi", "đặc", "treo", "không load")):
        return "bugfix", 0.85
    if any(k in low for k in ("tối ưu", "nhanh", "chậm", "refactor", "tách", "cpu", "ram", "cache")):
        return "optimize", 0.85
    if any(k in low for k in ("ui", "giao diện", "card", "nút", "theme", "màu", "menu", "dialog")):
        return "ui", 0.85
    return "crud", 0.80


def _dry_run_route(request: str, project_map: dict[str, list[str]]) -> tuple[str, float, dict[str, float]]:
    low = request.lower()
    task_type, task_conf = _infer_task_type_heuristic(request)
    kw_map = {
        "src/audio": ("sóng âm", "waveform", "mp4", "audio", "pcm", "phát", "play", "wasapi", "mixdown", "đặc"),
        "src/engines": ("mms", "whisper", "vad", "gpu", "cpu", "onnx", "model"),
        "src/processors": ("rechunk", "nhịp thở", "câu", "ngắt", "dấu câu", "romanize", "srt", "vtt"),
        "src/services": ("project", "dự án", "sesproj", "export", "xuất", "update", "cập nhật", "rollback", "gộp", "render", "media", "nối clip", "stream copy"),
        "src/ui": ("timeline", "kéo", "clip", "track", "video", "trang chủ", "home", "cài đặt", "card", "menu", "theme", "dialog", "giao diện", "ui"),
        "src/core": ("config", "settings", "sequence", "queue", "hàng đợi", "version"),
        "tools": ("jev", "patch", "build_patch", "menu_snapshot"),
    }
    bucket_probs: dict[str, float] = {}
    for b in project_map:
        hits = sum(1 for kw in kw_map.get(b, ()) if kw in low)
        bucket_probs[b] = min(0.95, 0.40 + 0.20 * hits) if hits > 0 else 0.20
    return task_type, task_conf, bucket_probs


def _suggest_tests_for_files(files: list[str], rules: dict[str, Any]) -> list[str]:
    tests: list[str] = []
    norm_files = [f.replace("\\", "/") for f in files]
    file_tests = rules.get("file_tests", {})

    def _add(t: str) -> None:
        if t not in tests:
            tests.append(t)

    # 1. Chính tệp test bị sửa trong bản update + ánh xạ hẹp theo từng tệp (file_tests)
    unmatched: list[str] = []
    for f in norm_files:
        if "/tests/test_" in f or f.startswith("tests/test_"):
            _add(f)
            continue
        if f in file_tests:
            for t in file_tests[f]:
                _add(t)
        else:
            unmatched.append(f)

    # 2. Nhóm module (module_groups) và bộ dự phòng theo thư mục (fallback_tests) cho các tệp còn lại
    unmatched_set = set(unmatched)
    grouped: set[str] = set()
    for ginfo in rules.get("module_groups", {}).values():
        hit = unmatched_set.intersection(ginfo.get("files", []))
        if hit:
            grouped |= hit
            for t in ginfo.get("tests", []):
                _add(t)
    for f in sorted(unmatched_set - grouped):
        for prefix, fb in rules.get("fallback_tests", {}).items():
            if f.startswith(prefix):
                for t in fb:
                    _add(t)
                break
    return tests


def collect_changed_files(base_ref: str = "HEAD", repo: Path = REPO_ROOT) -> list[str]:
    """Lấy các tệp vừa sửa (working tree + untracked; nếu sạch và base_ref=='HEAD' thì lấy commit HEAD mới nhất)."""
    tracked = [x.strip() for x in _git(["diff", base_ref, "--name-only", "--diff-filter=d"], repo).splitlines() if x.strip()]
    untracked = [x.strip() for x in _git(["ls-files", "--others", "--exclude-standard"], repo).splitlines() if x.strip()]
    files = [
        f for f in dict.fromkeys(tracked + untracked)
        if not _is_private(f) and not f.startswith(".fast/")
    ]
    if not files and base_ref == "HEAD":
        files = [
            x.strip()
            for x in _git(["diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD"], repo).splitlines()
            if x.strip() and not _is_private(x.strip()) and not x.strip().startswith(".fast/")
        ]
    return files


def tests_for_changed_files(
    files: list[str] | None = None,
    *,
    base_ref: str = "HEAD",
    rules_path: Path = DEFAULT_RULES_PATH,
    repo: Path = REPO_ROOT,
) -> dict[str, Any]:
    """Chọn CHỈ các tệp unit test tương ứng với các module vừa cập nhật."""
    rules = load_rules(rules_path)
    changed = [f.replace("\\", "/") for f in files] if files is not None else collect_changed_files(base_ref, repo)
    suggested = [t for t in _suggest_tests_for_files(changed, rules) if (repo / t).is_file()]
    return {"changed_files": changed, "tests": suggested}


def run_related_tests(test_files: list[str], *, compile_files: list[str] | None = None, repo: Path = REPO_ROOT) -> int:
    """Biên dịch tệp sửa và chạy tuần tự từng tệp test liên quan (tránh chạy thừa module không sửa & tránh xung đột Qt)."""
    py = sys.executable
    env = dict(os.environ, PYTHONPATH=str(repo / "agent-harness"), PYTHONIOENCODING="utf-8")
    py_changed = [f for f in (compile_files or []) if f.endswith(".py") and (repo / f).is_file()]
    if py_changed:
        res = subprocess.run([py, "-m", "compileall", "-q", *py_changed], cwd=str(repo), env=env)
        if res.returncode != 0:
            return res.returncode
    valid_tests = [t for t in test_files if (repo / t).is_file()]
    for t in valid_tests:
        cmd = [py, "-m", "pytest", t, "-q"]
        print(f"[test-related] {' '.join(cmd)}")
        res = subprocess.run(cmd, cwd=str(repo), env=env)
        if res.returncode != 0:
            return res.returncode
    return 0


def route_request(
    request: str,
    *,
    rules_path: Path = DEFAULT_RULES_PATH,
    project_dir: Path = REPO_ROOT,
    base_url: str = "",
    model: str = "",
    dry_run: bool = False,
    max_files: int | None = None,
) -> dict[str, Any]:
    rules = load_rules(rules_path)
    task_types = rules.get("task_types", {})
    threshold = float(rules.get("confidence_threshold", 0.65))
    limit_files = max(1, int(max_files or rules.get("max_files_per_route", 4)))

    # Bước 0: Dùng ctx.py quét cấu trúc dự án mới nhất theo thời gian thực
    project_map = discover_project_map(project_dir)
    if not project_map:
        raise RuntimeError(f"ctx.py không tìm thấy tệp mã nguồn nào trong {project_dir}")

    if dry_run:
        task_type, task_conf, bucket_probs = _dry_run_route(request, project_map)
        ranked_buckets = sorted(bucket_probs.items(), key=lambda x: x[1], reverse=True)
        chosen_buckets = [b for b, p in ranked_buckets if p >= threshold][:2] or [ranked_buckets[0][0]]
        candidate_files = [f for b in chosen_buckets for f in project_map.get(b, [])]
        skeletons = build_skeleton_bundle(candidate_files, project_dir, level="sig")  # cục bộ, không tốn token

        low = request.lower()
        tokens = [w for w in low.replace("/", " ").replace("_", " ").split() if len(w) >= 3]
        file_scores: list[tuple[str, float]] = []
        for f, skel in skeletons.items():
            hay = (f + "\n" + skel).lower()
            hits = sum(1 for tok in tokens if tok in hay)
            hits += 3 * sum(1 for tok in tokens if f"class {tok}" in hay)  # nhắc đúng tên class -> gần như chắc chắn
            file_scores.append((f, min(0.95, 0.45 + 0.12 * hits) if hits > 0 else 0.30))
        file_scores.sort(key=lambda x: x[1], reverse=True)
        selected_files = [f for f, _p in file_scores[:limit_files]]
        file_probs = {f: round(p, 4) for f, p in file_scores[:limit_files]}
    else:
        api_key, resolved_url, resolved_model = resolve_jev_credentials(base_url, model)
        if not api_key:
            raise RuntimeError(
                "Thiếu JEV_API_KEY (hoặc TYPESAFE_API_KEY / OPENROUTER_API_KEY). "
                "Hãy đặt biến môi trường hoặc tạo tệp tools/jev_router/.env.jev, hoặc dùng --dry-run."
            )
        from typesafe_sdk import Choice, Noul

        client = _create_client(api_key, resolved_url)
        active_model = resolved_model or rules.get("model", "jev-latest")

        # Tầng 1: Jev phân loại tác vụ + chọn thư mục ứng viên từ bản đồ động của ctx.py
        criteria = {k: v.get("description", v.get("label", k)) for k, v in task_types.items()}
        q1: dict[str, Any] = {
            "task_type": Choice(
                instructions="Phân loại chính xác mục đích của yêu cầu thay đổi phần mềm.",
                criteria=criteria,
            )
        }
        for idx, (bucket, b_files) in enumerate(project_map.items()):
            q1[f"b_{idx}"] = Noul(
                instructions=f"Yêu cầu có liên quan tới nhóm thư mục '{bucket}' ({len(b_files)} tệp) không?"
            )
        resp1 = client.system_one(
            model=active_model,
            state={"request": request, "project_tree_map": project_map},
            questions=q1,
        )
        task_type, task_conf = _extract_choice(resp1, "task_type")
        if task_type not in task_types:
            task_type = "bugfix"
        bucket_probs = {
            bucket: _extract_noul(resp1, f"b_{idx}")
            for idx, bucket in enumerate(project_map)
        }
        ranked_buckets = sorted(bucket_probs.items(), key=lambda x: x[1], reverse=True)
        chosen_buckets = [b for b, p in ranked_buckets if p >= threshold][:2] or [ranked_buckets[0][0]]

        # Tầng 2: Rút AST Skeleton qua ctx.py cho đúng các file trong nhóm đã chọn -> Jev chốt 1-4 file cuối
        candidate_files = [f for b in chosen_buckets for f in project_map.get(b, [])]
        skeletons = build_skeleton_bundle(candidate_files, project_dir)
        ranked_files = []
        for batch in _batch_by_budget(candidate_files, skeletons, request):
            q2 = {f"f_{i}": Noul(instructions=f"Mở '{rel}'?") for i, rel in enumerate(batch)}
            resp2 = client.system_one(
                model=active_model,
                state={"request": request, "file_skeletons": {rel: skeletons.get(rel, "") for rel in batch}},
                questions=q2,
            )
            ranked_files += [(rel, _extract_noul(resp2, f"f_{i}")) for i, rel in enumerate(batch)]
        ranked_files.sort(key=lambda x: x[1], reverse=True)
        picked = [(f, p) for f, p in ranked_files if p >= threshold][:limit_files]
        if not picked and ranked_files:
            picked = ranked_files[: min(2, len(ranked_files))]
        selected_files = [f for f, _p in picked]
        file_probs = {f: round(p, 4) for f, p in picked}

    fixed = [f for f in task_types.get(task_type, {}).get("fixed_files", []) if (project_dir / f).is_file()]
    if fixed:
        selected_files = fixed
        file_probs = {f: 1.0 for f in fixed}
    gate_info = rules.get("gates", {}).get(task_type, {})
    target_ranges: dict[str, list[dict[str, Any]]] = {}
    if task_type != "release":
        stage3_client = None if dry_run else client
        target_ranges = pick_ranges(request, selected_files, project_dir, stage3_client,
                                    "" if dry_run else active_model, threshold)
    return {
        "request": request,
        "task_type": task_type,
        "task_label": task_types.get(task_type, {}).get("label", task_type),
        "task_confidence": round(task_conf, 4),
        "chosen_buckets": chosen_buckets,
        "discovered_files_total": sum(len(v) for v in project_map.values()),
        "target_files": selected_files,
        "target_ranges": target_ranges,
        "read_cmd": f'tools/jev_router/ctx.py --step 2 --pick "{ranges_to_pick_arg(target_ranges)}"' if target_ranges else "",
        "file_probs": file_probs,
        "suggested_tests": _suggest_tests_for_files(selected_files, rules),
        "gate_label": gate_info.get("label", ""),
        "gate_rules": {**rules.get("gates_common", {}).get("questions", {}), **gate_info.get("questions", {})},
        "checklist": task_types.get(task_type, {}).get("checklist", []),
        "hard_rules": rules.get("hard_rules", []),
        "dry_run": dry_run,
    }


# ---------------------------------------------------------------------------
# Tầng 3: từ file -> hàm/phương thức cụ thể (dải dòng), để AI chỉ đọc đúng đoạn cần sửa
# ---------------------------------------------------------------------------
SMALL_FILE_LINES = 150      # file ngắn hơn: đọc cả file, không cần chọn hàm
SYMBOL_BATCH = 60           # số hàm hỏi Jev mỗi lượt
MAX_RANGES_PER_FILE = 6


def list_symbols(path: Path) -> list[dict[str, Any]]:
    """Hàm/lớp/phương thức của một file .py: {name, start, end, doc} (số dòng 1-based, gồm cả decorator)."""
    import ast

    try:
        tree = ast.parse(ctx_tool.safe_read_text(path))
    except SyntaxError:
        return []
    out: list[dict[str, Any]] = []

    def visit(node: ast.AST, prefix: str) -> None:
        for ch in ast.iter_child_nodes(node):
            if isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                start = min([ch.lineno] + [d.lineno for d in ch.decorator_list])
                name = f"{prefix}{ch.name}"
                doc = (ast.get_docstring(ch) or "").strip().splitlines()
                out.append({"name": name, "start": start, "end": ch.end_lineno or ch.lineno, "doc": doc[0][:90] if doc else ""})
                if isinstance(ch, ast.ClassDef):
                    visit(ch, name + ".")

    visit(tree, "")
    return out


def _merge_ranges(items: list[dict[str, Any]], gap: int = 3) -> list[dict[str, Any]]:
    items = sorted(items, key=lambda x: x["start"])
    merged: list[dict[str, Any]] = []
    for it in items:
        if merged and it["start"] <= merged[-1]["end"] + gap:
            merged[-1]["end"] = max(merged[-1]["end"], it["end"])
            merged[-1]["name"] += f", {it['name']}"
            merged[-1]["prob"] = max(merged[-1]["prob"], it["prob"])
        else:
            merged.append(dict(it))
    return merged


def pick_ranges(request: str, files: list[str], project_dir: Path, client: Any = None, model: str = "",
                threshold: float = 0.65) -> dict[str, list[dict[str, Any]]]:
    """
    Với mỗi file đã chốt, chọn các hàm cần mở. client=None -> chấm cục bộ bằng từ khóa (dry-run);
    ngược lại hỏi Jev (Noul) theo lô. File ngắn -> cả file. Kết quả gộp các dải sát nhau.
    """
    result: dict[str, list[dict[str, Any]]] = {}
    low = request.lower()
    tokens = [w for w in low.replace("/", " ").replace("_", " ").replace(".", " ").split() if len(w) >= 3]
    for rel in files:
        path = project_dir / rel
        if not path.is_file():
            continue
        try:
            n_lines = len(ctx_tool.safe_read_text(path).splitlines())
        except Exception:
            continue
        symbols = list_symbols(path)
        if n_lines <= SMALL_FILE_LINES or not symbols:
            result[rel] = [{"name": "(cả file)", "start": 1, "end": n_lines, "prob": 1.0}]
            continue
        scored: list[dict[str, Any]] = []
        if client is None:
            for sy in symbols:
                hay = (sy["name"] + " " + sy["doc"]).lower().replace("_", " ")
                hits = sum(1 for t in tokens if t in hay)
                scored.append({**sy, "prob": min(0.95, 0.45 + 0.15 * hits) if hits else 0.20})
        else:
            from typesafe_sdk import Noul

            for i in range(0, len(symbols), SYMBOL_BATCH):
                batch = symbols[i:i + SYMBOL_BATCH]
                questions = {
                    f"s_{j}": Noul(instructions=f"Cần mở và có thể phải sửa '{sy['name']}' (dòng {sy['start']}-{sy['end']}) để thực hiện yêu cầu?")
                    for j, sy in enumerate(batch)
                }
                resp = client.system_one(
                    model=model,
                    state={"request": request, "file": rel,
                           "symbols": [f"{sy['name']} L{sy['start']}-{sy['end']} {sy['doc']}".strip() for sy in batch]},
                    questions=questions,
                )
                scored += [{**sy, "prob": _extract_noul(resp, f"s_{j}")} for j, sy in enumerate(batch)]
        # Phương thức cụ thể thay vì cả lớp: bỏ lớp bao nếu có phương thức con được chọn
        picked = [x for x in scored if x["prob"] >= threshold]
        names = {x["name"] for x in picked}
        picked = [x for x in picked if not any(n.startswith(x["name"] + ".") for n in names)]
        picked.sort(key=lambda x: x["prob"], reverse=True)
        picked = picked[:MAX_RANGES_PER_FILE] or sorted(scored, key=lambda x: x["prob"], reverse=True)[:2]
        result[rel] = _merge_ranges([{"name": x["name"], "start": x["start"], "end": x["end"], "prob": round(x["prob"], 4)} for x in picked])
    return result


def ranges_to_pick_arg(ranges: dict[str, list[dict[str, Any]]]) -> str:
    return ",".join(f"{f}:{r['start']}-{r['end']}" for f, rs in ranges.items() for r in rs)


# Tệp riêng/nhiễu không bao giờ đưa vào diff để chấm (cũng là tệp không được commit)
GATE_DIFF_EXCLUDE = ("config/system_settings.json", "_AI_Context_Export/")


def _is_private(path: str) -> bool:
    """Tệp riêng không bao giờ đưa vào diff: danh sách cố định hoặc bất kỳ .env* ở mọi thư mục."""
    p = path.replace("\\", "/")
    return p.startswith(GATE_DIFF_EXCLUDE) or os.path.basename(p).startswith(".env")


def _git(args: list[str], repo: Path) -> str:
    res = subprocess.run(["git", *args], cwd=str(repo), capture_output=True, text=True, encoding="utf-8", errors="replace")
    return res.stdout if res.returncode == 0 else ""


def _diff_priority(path: str) -> int:
    """Mã nguồn chấm trước, test sau, còn lại (tài liệu, cấu hình...) cuối cùng."""
    if "/tests/" in path or path.startswith("tests/"):
        return 1
    return 0 if path.startswith(("src/", "tools/")) else 2


def collect_git_diff(max_chars: int = 60000, per_file_chars: int = 9000, repo: Path = REPO_ROOT) -> str:
    """
    Diff các thay đổi CÒN SỐNG so với HEAD (cả staged lẫn unstaged) để Jev chấm.
    - Bỏ tệp bị xóa (thường là dọn dự án cũ, rất dài và không liên quan code đang sửa).
    - Bỏ tệp riêng/nhiễu (system_settings.json, .env.jev, _AI_Context_Export).
    - Có cả tệp MỚI chưa theo dõi (untracked), vì git diff thường bỏ sót chúng.
    - Mỗi tệp tối đa per_file_chars, tổng tối đa max_chars; mã nguồn xếp trước.
    """
    tracked = [x for x in _git(["diff", "HEAD", "--name-only", "--diff-filter=d"], repo).splitlines() if x.strip()]
    untracked = [x for x in _git(["ls-files", "--others", "--exclude-standard"], repo).splitlines() if x.strip()]
    files = [f for f in dict.fromkeys(tracked + untracked) if not _is_private(f)]
    files.sort(key=lambda f: (_diff_priority(f), f))

    parts: list[str] = []
    used = 0
    skipped: list[str] = []
    for f in files:
        if f in untracked and f not in tracked:
            fp = repo / f
            try:
                body = fp.read_text(encoding="utf-8") if fp.stat().st_size < 400_000 else ""
            except (OSError, UnicodeDecodeError):
                body = ""
            if not body:
                continue
            text = f"diff --git a/{f} b/{f}\nnew file\n" + "".join("+" + ln + "\n" for ln in body.splitlines())
        else:
            text = _git(["diff", "HEAD", "--", f], repo)
        if not text.strip():
            continue
        if len(text) > per_file_chars:
            text = text[:per_file_chars] + f"\n... [TRUNCATED {len(text) - per_file_chars} chars of {f}]\n"
        if used + len(text) > max_chars:
            skipped.append(f)
            continue
        parts.append(text)
        used += len(text)
    if skipped:
        parts.append(f"\n... [BỎ QUA {len(skipped)} tệp vì hết ngân sách: {', '.join(skipped[:8])}]\n")
    return "".join(parts)


def gate_diff(
    request: str,
    task_type: str,
    *,
    diff_text: str | None = None,
    pass_prob: float = 0.70,
    rules_path: Path = DEFAULT_RULES_PATH,
    base_url: str = "",
    model: str = "",
    dry_run: bool = False,
) -> dict[str, Any]:
    rules = load_rules(rules_path)
    gate_cfg = rules.get("gates", {}).get(task_type)
    if not gate_cfg:
        raise ValueError(f"Loại tác vụ không hợp lệ: '{task_type}'. Chọn: {', '.join(rules.get('gates', {}))}")

    diff_payload = diff_text if diff_text is not None else collect_git_diff()
    if not diff_payload.strip():
        return {
            "task_type": task_type,
            "passed": False,
            "reason": "Không có thay đổi git diff nào để kiểm duyệt.",
            "checks": [],
        }

    q_map: dict[str, str] = {**rules.get("gates_common", {}).get("questions", {}), **gate_cfg.get("questions", {})}
    if dry_run:
        probs = {qk: 0.90 for qk in q_map}
    else:
        api_key, resolved_url, resolved_model = resolve_jev_credentials(base_url, model)
        if not api_key:
            raise RuntimeError("Thiếu JEV_API_KEY để chạy gate. Hãy đặt biến môi trường hoặc dùng --dry-run.")
        from typesafe_sdk import Noul

        client = _create_client(api_key, resolved_url)
        questions = {qk: Noul(instructions=q_desc) for qk, q_desc in q_map.items()}
        resp = client.system_one(
            model=resolved_model or rules.get("model", "jev-latest"),
            state={"request": request, "task_type": task_type, "git_diff": diff_payload},
            questions=questions,
        )
        probs = {qk: _extract_noul(resp, qk) for qk in q_map}

    checks = []
    all_ok = True
    for qk, q_desc in q_map.items():
        p = round(probs.get(qk, 0.0), 4)
        ok = p >= pass_prob
        if not ok:
            all_ok = False
        checks.append({"rule": qk, "question": q_desc, "prob": p, "passed": ok})

    return {
        "task_type": task_type,
        "gate_label": gate_cfg.get("label", task_type),
        "pass_prob": pass_prob,
        "passed": all_ok,
        "checks": checks,
        "dry_run": dry_run,
    }


def run_deterministic_checks(test_files: list[str] | None = None) -> int:
    """Chạy compileall + menu_snapshot + pytest nhắm đúng tệp test được định tuyến."""
    py = sys.executable
    cmds = [
        [py, "-m", "compileall", "-q", "src", "tools/jev_router"],
        [py, "tools/quality/menu_snapshot.py"],
        [py, "tools/quality/regression.py"],     # snapshot hồi quy chunk_builder/aligner/formatter (cổng chặn; baseline ghi lại ở v2.1.76)
        [py, "tools/quality/selfcheck.py"],      # bất biến thuần: quy tắc 1 clip, ghi cache nguyên tử, khoá/khử trùng
    ]
    valid_tests = [t for t in (test_files or []) if (REPO_ROOT / t).is_file()]
    if valid_tests:
        cmds.append([py, "-m", "pytest", *valid_tests, "-q"])

    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO_ROOT / "agent-harness")
    for cmd in cmds:
        print(f"[check] {' '.join(cmd)}")
        res = subprocess.run(cmd, cwd=str(REPO_ROOT), env=env)
        if res.returncode != 0:
            return res.returncode
    return 0


def _print_route_brief(result: dict[str, Any]) -> None:
    print(f"=== JEV ROUTE + CTX.PY ({'DRY-RUN' if result.get('dry_run') else 'LIVE'}) ===")
    print(f"Quet dong    : {result['discovered_files_total']} tep | Nhom chon: {', '.join(result['chosen_buckets'])}")
    print(f"Yeu cau      : {result['request']}")
    print(f"Loai tac vu  : {result['task_type']} ({result['task_label']}) [conf={result['task_confidence']}]")
    print("File can mo  :")
    for f in result["target_files"]:
        p = result["file_probs"].get(f, 0.0)
        print(f"  - {f} ({p:.2f})")
    if result.get("target_ranges"):
        print("Doan can doc (tang 3):")
        for f, rs in result["target_ranges"].items():
            for r in rs:
                print(f"  - {f}:{r['start']}-{r['end']}  {r['name']} ({r['prob']:.2f})")
        print(f"Doc bang     : {result['read_cmd']}")
    print(f"Bo quy tac   : {result['gate_label']}")
    for qk, q_desc in result["gate_rules"].items():
        print(f"  * [{qk}] {q_desc}")
    if result.get("checklist"):
        print("Checklist    :")
        for item in result["checklist"]:
            print(f"  - {item}")
    if result.get("hard_rules"):
        print("Quy uoc cung :")
        for item in result["hard_rules"]:
            print(f"  ! {item}")
    if result["suggested_tests"]:
        tests_str = " ".join(result["suggested_tests"])
        print(f"Lenh test    : pytest {tests_str} -q")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Jev System-One Router + ctx.py Skeleton & Diff Gate")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_route = sub.add_parser("route", help="Quet ctx.py + phan loai yeu cau + chot dung file & bo quy tac")
    p_route.add_argument("request", help="Mo ta yeu cau sua/them/toi uu")
    p_route.add_argument("--max-files", type=int, default=0, help="So file toi da chot cho LLM")
    p_route.add_argument("--base-url", default="", help="URL API Jev (mac dinh tu env)")
    p_route.add_argument("--model", default="", help="Ten model Jev (mac dinh trong rules.json)")
    p_route.add_argument("--dry-run", action="store_true", help="Chay thu bang tu khoa khong can API key")
    p_route.add_argument("--json", action="store_true", help="Xuat JSON")

    p_gate = sub.add_parser("gate", help="Kiem duyet git diff bang bo quy tac Noul tuong ung")
    p_gate.add_argument("request", help="Mo ta yeu cau ban dau")
    p_gate.add_argument("--task", required=True,
                        help="Bo quy tac: crud|bugfix|optimize|ui|media_export|release|tooling (lay tu rules.json)")
    p_gate.add_argument("--pass-prob", type=float, default=0.70)
    p_gate.add_argument("--base-url", default="")
    p_gate.add_argument("--model", default="")
    p_gate.add_argument("--dry-run", action="store_true")
    p_gate.add_argument("--run-checks", action="store_true", help="Chay them compileall + menu_snapshot + pytest")
    p_gate.add_argument("--json", action="store_true")

    p_tc = sub.add_parser("test-changed", help="Chi chon va chay cac file test cua module lien quan toi thay doi")
    p_tc.add_argument("--base", default="HEAD", help="Moc git diff (mac dinh HEAD, hoac HEAD~1 cho commit vua roi)")
    p_tc.add_argument("--files", nargs="*", help="Danh sach tep chi dinh thay vi doc git diff")
    p_tc.add_argument("--run", action="store_true", help="Chay compileall + pytest cho dung cac module lien quan")
    p_tc.add_argument("--json", action="store_true")

    args = parser.parse_args(argv)
    if args.cmd == "route":
        res = route_request(
            args.request,
            base_url=args.base_url,
            model=args.model,
            dry_run=args.dry_run,
            max_files=args.max_files or None,
        )
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            _print_route_brief(res)
        return 0

    if args.cmd == "gate":
        try:
            res = gate_diff(
                args.request,
                args.task,
                pass_prob=args.pass_prob,
                base_url=args.base_url,
                model=args.model,
                dry_run=args.dry_run,
            )
        except ValueError as ex:            # --task không có trong rules.json: báo rõ thay vì traceback
            print(f"Loi: {ex}")
            return 2
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(f"=== JEV GATE [{res['task_type']}] -> {'PASS' if res['passed'] else 'FAIL'} ===")
            if res.get("reason"):
                print(res["reason"])
            for c in res["checks"]:
                mark = "PASS" if c["passed"] else "FAIL"
                print(f"  [{mark} {c['prob']:.2f}] {c['rule']}: {c['question']}")
        if not res["passed"]:
            return 2
        if args.run_checks:
            routed = route_request(args.request, dry_run=True)
            return run_deterministic_checks(routed.get("suggested_tests"))
        return 0

    if args.cmd == "test-changed":
        res = tests_for_changed_files(args.files, base_ref=args.base)
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print("Tep thay doi :", ", ".join(res["changed_files"]) or "(khong co)")
            print("Test lien quan:", ", ".join(res["tests"]) or "(khong co)")
        if args.run:
            return run_related_tests(res["tests"], compile_files=res["changed_files"])
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
