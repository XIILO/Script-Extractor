# -*- coding: utf-8 -*-
import sys
import types
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[4]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
TOOLS_JEV_DIR = REPO_ROOT / "tools" / "jev_router"
if str(TOOLS_JEV_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_JEV_DIR))

import router as jev_router  # noqa: E402
import ctx as ctx_tool  # noqa: E402


def test_rules_json_paths_exist_in_repo():
    rules = jev_router.load_rules()
    assert (REPO_ROOT / "tools" / "jev_router" / "ctx.py").is_file()
    for gkey, ginfo in rules["module_groups"].items():
        for rel in ginfo["files"]:
            assert (REPO_ROOT / rel).is_file(), f"Missing file in group {gkey}: {rel}"
        for rel in ginfo["tests"]:
            assert (REPO_ROOT / rel).is_file(), f"Missing test in group {gkey}: {rel}"


def test_dynamic_ctx_discovery_and_dry_run_routing():
    pmap = jev_router.discover_project_map()
    assert "src/audio" in pmap
    assert "src/audio/media_io.py" in pmap["src/audio"]

    r_bug = jev_router.route_request("Sửa lỗi sóng âm waveform bị đặc trên file MP4", dry_run=True)
    assert r_bug["task_type"] == "bugfix"
    assert r_bug["discovered_files_total"] >= 50
    assert "src/audio/media_io.py" in r_bug["target_files"]
    assert "root_cause_only" in r_bug["gate_rules"]

    r_ui = jev_router.route_request("Chỉnh giao diện card ScriptExportDialog theo theme", dry_run=True)
    assert r_ui["task_type"] == "ui"
    assert "src/ui/components/script_export_dialog.py" in r_ui["target_files"]
    assert "theme_tokens" in r_ui["gate_rules"]


def test_two_stage_ctx_skeleton_route_and_gate_with_mocked_sdk(monkeypatch):
    calls = []

    class _FakeChoice:
        def __init__(self, instructions, criteria):
            self.instructions = instructions
            self.criteria = criteria

    class _FakeNoul:
        def __init__(self, instructions):
            self.instructions = instructions

    class _FakeChoiceRes:
        def __init__(self, choice, confidence):
            self.choice = choice
            self.confidence = confidence

    class _FakeNoulRes:
        def __init__(self, val):
            self.noul = val

    class _FakeResp:
        def __init__(self, choices=None, nouls=None):
            self.choices = choices or {}
            self.nouls = nouls or {}

    class _FakeClient:
        def __init__(self, api_key, base_url):
            self.api_key = api_key
            self.base_url = base_url

        def system_one(self, model, state, questions):
            calls.append({"model": model, "state": state, "questions": questions})
            if "project_tree_map" in state:
                # Stage 1: chọn bucket src/engines
                nouls = {
                    k: _FakeNoulRes(0.92 if "src/engines" in q.instructions else 0.10)
                    for k, q in questions.items()
                    if k.startswith("b_")
                }
                return _FakeResp(choices={"task_type": _FakeChoiceRes("optimize", 0.91)}, nouls=nouls)
            if "file_skeletons" in state:
                # Stage 2: chọn đích danh ctc_aligner.py từ AST skeleton của ctx.py
                nouls = {
                    k: _FakeNoulRes(0.95 if "ctc_aligner.py" in q.instructions else 0.15)
                    for k, q in questions.items()
                }
                return _FakeResp(nouls=nouls)
            # Gate
            nouls = {k: _FakeNoulRes(0.88 if k != "resource_safety" else 0.40) for k in questions}
            return _FakeResp(nouls=nouls)

    fake_sdk = types.ModuleType("typesafe_sdk")
    fake_sdk.TypeSafeClient = _FakeClient
    fake_sdk.Choice = _FakeChoice
    fake_sdk.Noul = _FakeNoul

    monkeypatch.setitem(sys.modules, "typesafe_sdk", fake_sdk)
    monkeypatch.setenv("JEV_API_KEY", "sk-or-test-123")

    routed = jev_router.route_request("Tối ưu MMS-300M chạy thuần CPU")
    assert routed["task_type"] == "optimize"
    assert routed["chosen_buckets"] == ["src/engines"]
    assert routed["target_files"] == ["src/engines/ctc_aligner.py"]
    assert "CTCForcedAligner" in calls[1]["state"]["file_skeletons"]["src/engines/ctc_aligner.py"]

    gated = jev_router.gate_diff("Tối ưu MMS-300M", "optimize", diff_text="diff --git a/x.py b/x.py\n+pass\n")
    assert gated["passed"] is False
    assert [c["rule"] for c in gated["checks"] if not c["passed"]] == ["resource_safety"]


# ---------------------------------------------------------------------------
# Tính nhất quán của rules.json: không để cấu hình lệch khỏi mã nguồn
# ---------------------------------------------------------------------------
def _all_src_files():
    return sorted(p.relative_to(REPO_ROOT).as_posix() for p in (REPO_ROOT / "src").rglob("*.py") if "__pycache__" not in p.parts)


def test_every_src_file_has_a_test_suggestion():
    rules = jev_router.load_rules()
    missing = [f for f in _all_src_files() if not jev_router._suggest_tests_for_files([f], rules)]
    assert not missing, f"Tệp src không có test gợi ý (thêm vào module_groups hoặc fallback_tests): {missing[:10]}"


def test_every_test_file_is_mapped_or_explicitly_ignored():
    rules = jev_router.load_rules()
    mapped = {t for g in rules["module_groups"].values() for t in g["tests"]}
    mapped |= {t for fb in rules["fallback_tests"].values() for t in fb}
    mapped |= set(rules["ignored_tests"])
    tests_dir = REPO_ROOT / "agent-harness/cli_anything/script_extractor/tests"
    actual = {p.relative_to(REPO_ROOT).as_posix() for p in tests_dir.glob("test_*.py")}
    assert not (actual - mapped), f"Test chưa được gắn nhóm: {sorted(actual - mapped)}"
    for t in mapped:
        assert (REPO_ROOT / t).is_file(), t


def test_every_task_type_has_gate_and_valid_fixed_files():
    rules = jev_router.load_rules()
    assert set(rules["task_types"]) == set(rules["gates"])
    for name, info in rules["task_types"].items():
        for f in info.get("fixed_files", []):
            assert (REPO_ROOT / f).is_file(), f"{name}: thiếu {f}"
    assert rules["hard_rules"] and rules["gates_common"]["questions"]


def test_new_scenarios_route_to_the_right_type_and_files():
    rel = jev_router.route_request("Phát hành v9.9.9", dry_run=True)
    assert rel["task_type"] == "release" and "src/core/version.py" in rel["target_files"]
    assert any("tag" in c for c in rel["checklist"]) and "common_tests" in rel["gate_rules"]
    me = jev_router.route_request("Tối ưu gộp clip render nhanh hơn", dry_run=True)
    assert me["task_type"] == "media_export" and "src/services/media_merge.py" in me["target_files"]
    assert any("test_media_merge.py" in t for t in me["suggested_tests"])
    tl = jev_router.route_request("Sửa ctx.py và rules.json của jev", dry_run=True)
    assert tl["task_type"] == "tooling" and "tools/jev_router/rules.json" in tl["target_files"]


def test_skill_copies_in_repo_and_home_are_identical():
    import os
    home_copy = Path(os.path.expanduser("~/.agents/skills/jev-script-extractor-cli/SKILL.md"))
    repo_copy = REPO_ROOT / "agent-harness/cli_anything/script_extractor/skills/SKILL.md"
    if not home_copy.is_file():
        import pytest
        pytest.skip("Máy này không có thư mục skill toàn cục")
    assert home_copy.read_bytes() == repo_copy.read_bytes()


def test_jev_workflow_skill_has_context_budget_rules_and_stays_in_sync():
    """Skill workflow (đọc ít token) phải nằm trong repo + khớp bản ở home, và giữ đủ luật chống phình ngữ cảnh."""
    import os
    repo_copy = REPO_ROOT / "agent-harness/cli_anything/script_extractor/skills/jev-script-extractor-dev/SKILL.md"
    assert repo_copy.is_file(), "Thiếu bản SKILL workflow trong repo (cần version control)"
    text = repo_copy.read_text(encoding="utf-8")
    for marker in (
        "Ngân sách ngữ cảnh", "--stdout", "--only", "Tối đa **3 lần thử**", "media_io.py", "0,70",
        # Bài học thực chiến: mã hoá console, thứ tự gate/commit, nhịp chạy test, test flaky, tự kiểm bằng ảnh
        "PYTHONIOENCODING", "CHƯA commit", "bộ hẹp theo module",
        "test_single_source_rechunk_settings_page_and_compact_card", "QT_QPA_PLATFORM",
        "git checkout -- config/system_settings.json",
    ):
        assert marker in text, f"SKILL.md thiếu luật: {marker}"
    home_copy = Path(os.path.expanduser("~/.agents/skills/jev-script-extractor-dev/SKILL.md"))
    if home_copy.is_file():
        assert home_copy.read_bytes() == repo_copy.read_bytes(), "Bản skill ở home lệch với bản trong repo"


def test_media_export_routing_covers_audio_export_module():
    """Xuất media thật (stream copy/extract audio) nằm ở media_io.py -> phải nằm trong tệp cố định của media_export."""
    rules = jev_router.load_rules()
    fixed = rules["task_types"]["media_export"]["fixed_files"]
    assert "src/audio/media_io.py" in fixed
    assert len(fixed) <= rules["max_files_per_route"]
    routed = jev_router.route_request("Xuất audio gốc bị lỗi, các mục khác vẫn được", dry_run=True)
    assert routed["task_type"] == "media_export"
    assert "src/audio/media_io.py" in routed["target_files"]


def test_ctx_sig_only_filters_symbols(tmp_path, capsys):
    proj = tmp_path / "p"
    (proj / "src").mkdir(parents=True)
    (proj / "src" / "b.py").write_text(
        "def alpha(x: int) -> int:\n    return x\n\n\ndef beta(y: str) -> str:\n    return y\n",
        encoding="utf-8")
    ctx_tool.execute_sig(proj, "src/b.py", only="alpha")
    out = capsys.readouterr().out
    assert "alpha" in out and "beta" not in out


def test_ctx_step2_stdout_prints_without_writing_export_file(tmp_path, monkeypatch, capsys):
    """--stdout: in thẳng mã nguồn, KHÔNG ghi _AI_Context_Export (tránh đọc lại 2 lần)."""
    proj = tmp_path / "p"
    (proj / "src").mkdir(parents=True)
    (proj / "src" / "c.py").write_text("def gamma():\n    return 2\n", encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["ctx.py", str(proj), "--step", "2", "--pick", "src/c.py:1-2", "--stdout"])
    ctx_tool.main()
    out = capsys.readouterr().out
    assert "def gamma" in out
    assert not (proj / "_AI_Context_Export" / "Step2_Merged_Context.txt").exists()


def test_gate_accepts_every_task_type_declared_in_rules():
    """rules.json có 7 bộ quy tắc -> gate phải chấp nhận cả media_export/release/tooling, không chỉ 4 loại."""
    rules = jev_router.load_rules()
    assert set(rules["gates"]) == set(rules["task_types"])
    for task in ("media_export", "release", "tooling"):
        res = jev_router.gate_diff("yeu cau thu", task, diff_text="diff --git a/x b/x\n+pass\n", dry_run=True)
        assert res["passed"] is True and res["checks"], task


def test_gate_cli_accepts_all_task_types(monkeypatch, capsys):
    monkeypatch.setattr(jev_router, "collect_git_diff", lambda *a, **k: "diff --git a/x b/x\n+pass\n")
    for task in ("crud", "bugfix", "optimize", "ui", "media_export", "release", "tooling"):
        monkeypatch.setattr(sys, "argv", ["router.py", "gate", "yeu cau thu", "--task", task, "--dry-run"])
        assert jev_router.main() == 0, task
    assert "Loi" not in capsys.readouterr().out


def test_collect_git_diff_ignores_deleted_noise_and_includes_untracked(tmp_path):
    import subprocess

    def git(*a):
        subprocess.run(["git", *a], cwd=tmp_path, check=True, capture_output=True)

    git("init", "-q")
    git("config", "user.email", "t@t")
    git("config", "user.name", "t")
    (tmp_path / "old").mkdir()
    for i in range(30):
        (tmp_path / "old" / f"f{i}.txt").write_text("legacy line\n" * 200, encoding="utf-8")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "system_settings.json").write_text("{}", encoding="utf-8")
    git("add", "-A")
    git("commit", "-qm", "base")
    # Dọn dự án cũ (xóa hàng loạt), sửa code thật, thêm tệp mới, đổi tệp riêng
    import shutil
    shutil.rmtree(tmp_path / "old")
    (tmp_path / "src" / "a.py").write_text("x = 2\n", encoding="utf-8")
    (tmp_path / "src" / "new_feature.py").write_text("def hello():\n    return 'xin chào'\n", encoding="utf-8")
    (tmp_path / "config" / "system_settings.json").write_text('{"secret": 1}', encoding="utf-8")

    diff = jev_router.collect_git_diff(repo=tmp_path)
    assert "x = 2" in diff                      # sửa code thật có mặt
    assert "def hello" in diff                  # tệp mới chưa theo dõi có mặt
    assert "legacy line" not in diff            # tệp bị xóa hàng loạt không chiếm chỗ
    assert "secret" not in diff                 # tệp riêng bị loại
    assert diff.index("src/a.py") < diff.index("src/new_feature.py") or "src/a.py" in diff


def test_collect_git_diff_truncates_per_file(tmp_path):
    import subprocess

    def git(*a):
        subprocess.run(["git", *a], cwd=tmp_path, check=True, capture_output=True)

    git("init", "-q")
    git("config", "user.email", "t@t")
    git("config", "user.name", "t")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "big.py").write_text("a = 0\n", encoding="utf-8")
    (tmp_path / "src" / "small.py").write_text("b = 0\n", encoding="utf-8")
    git("add", "-A")
    git("commit", "-qm", "base")
    (tmp_path / "src" / "big.py").write_text("".join(f"a{i} = {i}\n" for i in range(5000)), encoding="utf-8")
    (tmp_path / "src" / "small.py").write_text("b = 1\n", encoding="utf-8")
    diff = jev_router.collect_git_diff(per_file_chars=2000, repo=tmp_path)
    assert "TRUNCATED" in diff and "b = 1" in diff   # tệp lớn không nuốt hết ngân sách của tệp nhỏ


# ---------------------------------------------------------------------------
# Tầng 3 (hàm/dải dòng) và tools/release/release.py
# ---------------------------------------------------------------------------
def test_stage3_picks_function_ranges_and_pick_arg():
    ranges = jev_router.pick_ranges("sửa export merged media", ["src/services/media_merge.py"], REPO_ROOT)
    rs = ranges["src/services/media_merge.py"]
    assert rs and all(r["start"] <= r["end"] for r in rs)
    assert any("export_merged" in r["name"] for r in rs)
    assert ranges_arg_ok(jev_router.ranges_to_pick_arg(ranges))
    small = REPO_ROOT / "src" / "__init__.py"
    assert small.is_file()


def ranges_arg_ok(arg: str) -> bool:
    return all(":" in item and "-" in item.rsplit(":", 1)[1] for item in arg.split(","))


def test_route_result_has_ranges_and_read_cmd():
    res = jev_router.route_request("Sửa lỗi export merged media", dry_run=True)
    assert res["target_ranges"] and res["read_cmd"].startswith("tools/jev_router/ctx.py --step 2 --pick")
    rel = jev_router.route_request("Phát hành v9.9.9", dry_run=True)
    assert rel["target_ranges"] == {}                 # phát hành không cần đọc hàm


def test_release_tool_pure_checks():
    sys.path.insert(0, str(REPO_ROOT / "tools" / "release"))
    import release

    assert release.validate_version("2.1.77", "2.1.76", {"v2.1.76"}) is None
    assert "lớn hơn" in release.validate_version("2.1.76", "2.1.76", set())
    assert "ĐÃ TỒN TẠI" in release.validate_version("2.1.77", "2.1.76", {"v2.1.77"})
    assert release.validate_version("2.1", "2.1.76", set())
    assert release.forbidden_in(["src/a.py", "config/system_settings.json", ".env.jev", "tools/jev_router/.env.jev", "_AI_Context_Export/x.txt"]) == [
        "config/system_settings.json", ".env.jev", "tools/jev_router/.env.jev", "_AI_Context_Export/x.txt"]
    assert release.new_modules(["numpy", "requests"], ["numpy"]) == ["requests"]
    msg = release.commit_message("2.1.77", "ghi chú có 'nháy' và `backtick` và $x")
    assert msg.startswith("release: v2.1.77 - ghi chú") and "Co-Authored-By" in msg


def test_build_pipeline_no_longer_ships_assets_or_skill_dirs():
    """Bản build/update từ v2.1.95 chỉ chở models/config/templates + app, không còn assets/skills."""
    from tools.build import build_pipeline

    sources = {src for src, _dst, _limit in build_pipeline.RESOURCE_DIRS}
    assert "assets" not in sources
    src_text = (REPO_ROOT / "tools" / "build" / "build_pipeline.py").read_text(encoding="utf-8")
    assert "jev-script-extractor-cli" not in src_text
    assert "jev-script-extractor-dev" not in src_text


def test_test_changed_selects_only_related_module_tests():
    sys.path.insert(0, str(REPO_ROOT / "tools" / "release"))
    import release

    rules = jev_router.load_rules()
    for src_f, tests in rules.get("file_tests", {}).items():
        assert (REPO_ROOT / src_f).is_file(), src_f
        for t in tests:
            assert (REPO_ROOT / t).is_file(), t

    # Sửa semantic_rechunker.py -> CHỈ chạy test_semantic_and_local_llm.py (không kéo theo audio/media/export)
    r_sem = jev_router.tests_for_changed_files(["src/processors/semantic_rechunker.py"])
    assert r_sem["tests"] == ["agent-harness/cli_anything/script_extractor/tests/test_semantic_and_local_llm.py"]

    # Sửa text_sanitizer.py -> CHỈ chạy test_translation_track_and_cjk.py
    r_san = jev_router.tests_for_changed_files(["src/processors/text_sanitizer.py"])
    assert r_san["tests"] == ["agent-harness/cli_anything/script_extractor/tests/test_translation_track_and_cjk.py"]

    # Sửa file test trực tiếp -> tự đưa chính file test đó vào danh sách chạy
    r_self = jev_router.tests_for_changed_files(["agent-harness/cli_anything/script_extractor/tests/test_semantic_and_local_llm.py"])
    assert r_self["tests"] == ["agent-harness/cli_anything/script_extractor/tests/test_semantic_and_local_llm.py"]

    # release._related_tests_for giữ đúng danh sách hẹp theo các tệp được phát hành
    rel_tests = release._related_tests_for(["src/services/local_llm.py", "src/core/version.py"])
    assert "agent-harness/cli_anything/script_extractor/tests/test_semantic_and_local_llm.py" in rel_tests
    assert not any("test_media_merge.py" in t or "test_pcm_waveform_fix.py" in t for t in rel_tests)


def test_router_collect_changed_files_fallback_and_compile_fail_abort(monkeypatch):
    import subprocess
    from types import SimpleNamespace

    # 1. Working tree sạch -> fallback sang diff-tree commit HEAD gần nhất, bỏ qua .fast/ và tệp riêng
    def _fake_git(args, _repo):
        if args[:2] == ["diff", "HEAD"]:
            return ""
        if args[:2] == ["ls-files", "--others"]:
            return ".fast/state.json\n"
        if args[:1] == ["diff-tree"]:
            return "src/processors/subtitle_translator.py\nconfig/system_settings.json\n.fast/state.json\n"
        return ""

    monkeypatch.setattr(jev_router, "_git", _fake_git)
    changed = jev_router.collect_changed_files("HEAD")
    assert changed == ["src/processors/subtitle_translator.py"]

    # 2. Gộp nhiều module khác nhau không trùng lặp test và vẫn không chạy module ngoài phạm vi
    multi = jev_router.tests_for_changed_files([
        "src/processors/subtitle_translator.py",
        "src/services/local_llm.py",
        "src/processors/semantic_rechunker.py",
    ])
    assert len(multi["tests"]) == len(set(multi["tests"]))
    assert set(multi["tests"]) == {
        "agent-harness/cli_anything/script_extractor/tests/test_llm_provider_config.py",
        "agent-harness/cli_anything/script_extractor/tests/test_translation_track_and_cjk.py",
        "agent-harness/cli_anything/script_extractor/tests/test_semantic_and_local_llm.py",
    }

    # 3. run_related_tests dừng ngay nếu compileall lỗi mà không chạy tiếp pytest
    cmds = []
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda cmd, **_kw: (cmds.append(cmd), SimpleNamespace(returncode=2 if "compileall" in cmd else 0))[1],
    )
    rc = jev_router.run_related_tests(
        ["agent-harness/cli_anything/script_extractor/tests/test_translation_track_and_cjk.py"],
        compile_files=["src/processors/subtitle_translator.py"],
    )
    assert rc == 2 and len(cmds) == 1 and "compileall" in cmds[0]
