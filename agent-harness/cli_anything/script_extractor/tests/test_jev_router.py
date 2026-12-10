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


def test_rules_json_paths_exist_in_repo():
    rules = jev_router.load_rules()
    assert (REPO_ROOT / "ctx.py").is_file()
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
