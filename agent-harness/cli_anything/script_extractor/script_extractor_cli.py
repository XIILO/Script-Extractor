# -*- coding: utf-8 -*-
"""
Headless agent-native CLI & interactive REPL for Script Extractor Studio.
Supports `--json` machine-readable output on every command and `ReplSkin` interactive mode.
"""
from __future__ import annotations

import dataclasses
import json
import os
import shlex
import sys
from functools import wraps
from typing import Any, Callable

import click

from cli_anything.script_extractor import __version__
from cli_anything.script_extractor.core import defaults as cli_defaults
from cli_anything.script_extractor.core import project as proj_core
from cli_anything.script_extractor.core import subtitle as sub_core
from cli_anything.script_extractor.core import timeline as tl_core
from cli_anything.script_extractor.core.session import Session
from cli_anything.script_extractor.utils import backend
from cli_anything.script_extractor.utils.repl_skin import ReplSkin


def _json_default(obj: Any) -> Any:
    # Word là dataclass: default=str in ra chuỗi "Word(start=...)" khiến agent không parse được mốc từ
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return dataclasses.asdict(obj)
    return str(obj)


def _command_path(ctx: click.Context) -> str:
    """Đường dẫn lệnh cho nhật ký: 'pool add', 'timeline clip-move'… (bỏ tên gốc 'cli')."""
    parts: list[str] = []
    current: click.Context | None = ctx
    while current is not None:
        name = getattr(current, "info_name", None)
        if name and name != "cli":
            parts.append(str(name))
        current = current.parent
    return " ".join(reversed(parts))


def _record_activity(ctx: click.Context, payload: Any) -> None:
    """Ghi nhật ký thao tác AI (chỉ lệnh làm thay đổi dữ liệu). Không bao giờ làm hỏng lệnh."""
    try:
        obj = ctx.obj if isinstance(ctx.obj, dict) else {}
        session = obj.get("session")
        project = getattr(session, "project_path", None)
        if not project:
            return
        from src.services import ai_activity

        params = dict(getattr(ctx, "params", None) or {})
        defaults = {p.name: getattr(p, "default", None) for p in ctx.command.params}
        failed = isinstance(payload, dict) and bool(payload.get("error"))
        ai_activity.record(project, _command_path(ctx), params, ok=not failed, defaults=defaults)
    except Exception:
        pass


def _emit(ctx: click.Context, payload: Any, human_fn: Callable[[], None] | None = None) -> None:
    _record_activity(ctx, payload)
    if ctx.obj["json"] or human_fn is None:
        click.echo(json.dumps(payload, ensure_ascii=False, indent=2, default=_json_default))
    else:
        human_fn()


def _save_options(fn: Callable) -> Callable:
    """-o / --in-place cho lệnh sửa phụ đề: mỗi lần gọi CLI một-lệnh là một session mới, không lưu thì mất."""
    fn = click.option("--in-place", is_flag=True, help="Ghi đè lên file phụ đề đã nạp (--subtitle).")(fn)
    fn = click.option("-o", "--output", "save_path", default=None,
                      help="Lưu kết quả ra file (.srt/.vtt/.txt/.json theo đuôi file).")(fn)
    return fn


def _persist_subtitles(ctx: click.Context, res: dict, save_path: str | None, in_place: bool) -> dict:
    sess: Session = ctx.obj["session"]
    if save_path and in_place:
        raise click.UsageError("Chỉ dùng một trong -o hoặc --in-place.")
    target = save_path or (sess.subtitle_path if in_place else None)
    if in_place and not target:
        raise click.UsageError("--in-place cần file phụ đề đã nạp bằng --subtitle hoặc 'subtitle load'.")
    if target:
        res["saved"] = sub_core.export_subtitles(sess, target)
    elif not ctx.obj.get("in_repl"):
        res["saved"] = None
        res["warning"] = "Thay đổi chưa được lưu: thêm -o <file> hoặc --in-place."
    return res


def _sub_report(ctx: click.Context, res: dict, message: str) -> None:
    def _human():
        skin: ReplSkin = ctx.obj["skin"]
        skin.success(message)
        if res.get("saved"):
            skin.info(f"Đã lưu -> {res['saved']['output']}")
        elif res.get("warning"):
            skin.warning(res["warning"])
    _emit(ctx, res, _human)


class TimeMs(click.ParamType):
    """Mốc thời gian: ms ("80000"), giây ("80s", "80.5s"), hoặc timecode ("1:20", "01:20.5", "00:01:20,500")."""
    name = "time"

    def convert(self, value, param, ctx):
        if isinstance(value, int):
            return value
        v = str(value).strip().lower().replace(",", ".")
        try:
            if v.endswith("ms"):
                return int(round(float(v[:-2])))
            if v.endswith("s") and ":" not in v:
                return int(round(float(v[:-1]) * 1000))
            if ":" in v:
                parts = [float(p) for p in v.split(":")]
                if len(parts) > 3:
                    raise ValueError
                sec = 0.0
                for p in parts:
                    sec = sec * 60 + p
                return int(round(sec * 1000))
            return int(round(float(v)))
        except ValueError:
            self.fail(f"'{value}' không phải mốc thời gian (vd 80000, 80s, 1:20, 00:01:20,500)", param, ctx)


TIME = TimeMs()


def _range_options(fn: Callable) -> Callable:
    """--in/--out (hoặc --start-ms/--end-ms) và --marker N: phạm vi In/Out như trên timeline GUI."""
    fn = click.option("--marker", "marker_idx", type=int, default=None,
                      help="Dùng khoảng của marker vùng #N (cần --project) làm In/Out.")(fn)
    fn = click.option("--out", "--end-ms", "end_ms", type=TIME, default=None, help="Mark Out (ms, 80s, 1:20...).")(fn)
    fn = click.option("--in", "--start-ms", "start_ms", type=TIME, default=None, help="Mark In (ms, 80s, 1:20...).")(fn)
    return fn


def _resolve_range(ctx: click.Context, start_ms: int | None, end_ms: int | None,
                   marker_idx: int | None) -> tuple[int | None, int | None]:
    if marker_idx is None:
        return start_ms, end_ms
    if start_ms is not None or end_ms is not None:
        raise click.UsageError("Chỉ dùng một trong --marker hoặc --in/--out.")
    sess: Session = ctx.obj["session"]
    if not sess.project_path and not sess.sequence.markers:
        raise click.UsageError("--marker cần --project <file.sesproj> có marker (xem 'marker list').")
    return tl_core.marker_range(sess, marker_idx)


def _scope(ctx: click.Context, start_ms, end_ms, marker_idx) -> tuple[set[int] | None, dict]:
    """Tập câu trong phạm vi + mô tả phạm vi để báo lại trong kết quả JSON."""
    s, e = _resolve_range(ctx, start_ms, end_ms, marker_idx)
    idx = sub_core.indices_in_range(ctx.obj["session"], s, e)
    return idx, ({"scope": {"in_ms": s, "out_ms": e, "blocks": len(idx)}} if idx is not None else {})


def _guard(fn: Callable) -> Callable:
    """Uniform error handling for JSON and human modes."""
    @wraps(fn)
    def wrapper(ctx: click.Context, *args, **kwargs):
        try:
            return fn(ctx, *args, **kwargs)
        except Exception as ex:
            if ctx.obj.get("json"):
                click.echo(json.dumps({"error": str(ex), "type": type(ex).__name__}, ensure_ascii=False))
            else:
                ctx.obj["skin"].error(str(ex))
            ctx.exit(1)
    return wrapper


def _autosave_if_needed(ctx: click.Context) -> None:
    sess: Session = ctx.obj["session"]
    if ctx.obj.get("autosave") and sess.project_path:
        proj_core.save_project(sess, sess.project_path)


@click.group(invoke_without_command=True, epilog=(
    "Máy/AI đọc: 'index --json' (toàn bộ lệnh + tham số). Danh mục người đọc: 'index'."
))
@click.option("--json", "use_json", is_flag=True, help="Emit machine-readable JSON output.")
@click.option("--project", "project_path", default=None, help="Open an existing .sesproj project before running.")
@click.option("--subtitle", "subtitle_path", default=None, help="Load an existing .srt/.vtt/.json subtitle file before running.")
@click.option("--no-autosave", is_flag=True, help="Do not auto-save .sesproj after one-shot mutations.")
@click.version_option(version=__version__, prog_name="cli-anything-script-extractor")
@click.pass_context
def cli(ctx: click.Context, use_json: bool, project_path: str | None, subtitle_path: str | None, no_autosave: bool) -> None:
    """Headless CLI for Script Extractor Studio (Whisper CTranslate2, Media Pool, Timeline, Subtitles)."""
    backend.configure_headless_logging(quiet=use_json)
    try:
        # Mỗi lệnh (kể cả trong REPL) phải đọc lại cài đặt GUI vừa lưu, không dùng bản cũ trong RAM.
        from src.core.system_settings import SystemSettingsManager
        SystemSettingsManager().reload()
    except Exception:
        pass
    ctx.ensure_object(dict)
    # REPL gọi lại cli.main với cùng obj cho từng lệnh: tạo Session mới ở đây sẽ xoá sạch phụ đề/dự án
    # đã nạp ở lệnh trước, nên chỉ khởi tạo một lần.
    sess = ctx.obj.get("session")
    if sess is None:
        sess = ctx.obj["session"] = Session()
        ctx.obj["skin"] = ReplSkin("script_extractor", version=__version__)
    ctx.obj["json"] = bool(use_json)
    ctx.obj["autosave"] = not no_autosave

    if project_path:
        proj_core.open_project(sess, project_path)
    if subtitle_path:
        sub_core.load_subtitles(sess, subtitle_path)

    if ctx.invoked_subcommand is None:
        ctx.invoke(repl)


# ---------------------------------------------------------------------------
# models
# ---------------------------------------------------------------------------
@cli.group("models")
def models_grp() -> None:
    """Inspect available Whisper CTranslate2 models and GPU/CPU capability."""


@models_grp.command("list")
@click.pass_context
@_guard
def models_list_cmd(ctx: click.Context) -> None:
    """List Whisper CTranslate2 models found on this machine."""
    res = backend.list_models()

    def _human():
        skin: ReplSkin = ctx.obj["skin"]
        skin.status("Model Dir", res["model_dir"])
        skin.status("CUDA Available", str(res["cuda_available"]))
        skin.status("Forced Aligner", "ready" if res.get("forced_aligner_available") else "auto-download")
        skin.status("VAD", "ready" if res.get("vad_available") else "missing")
        skin.status("ONNX Providers", ", ".join(res.get("onnx_providers") or []) or "-")
        rows = [[m.get("display_name", m["label"]), m["label"], m["path"]] for m in res["models"]]
        if rows:
            skin.table(["Display", "Label", "Path"], rows)
        else:
            skin.warning("No ASR models found.")

    _emit(ctx, res, _human)


@models_grp.command("download-aligner")
@click.pass_context
@_guard
def models_download_aligner_cmd(ctx: click.Context) -> None:
    """Tải và xác thực SHA-256 gói căn mốc từng từ (Forced Alignment ~303 MB)."""
    res = backend.download_aligner()
    _emit(ctx, res, lambda: ctx.obj["skin"].success(
        f"Forced aligner sẵn sàng tại {res['path']}" + (" (đã có sẵn)" if res["already_present"] else "")
    ))


# ---------------------------------------------------------------------------
# settings
# ---------------------------------------------------------------------------
@cli.group("settings")
def settings_grp() -> None:
    """Inspect and update shared GUI/CLI settings (Rechunk, Cắt & Gộp)."""


@settings_grp.command("show")
@click.pass_context
@_guard
def settings_show_cmd(ctx: click.Context) -> None:
    """Show shared settings used by both GUI and CLI."""
    res = backend.get_settings()

    def _human():
        skin: ReplSkin = ctx.obj["skin"]
        skin.status("Config", str(res.get("config_path", "")))
        if res.get("config_error"):
            skin.status("Config error", str(res.get("config_error")))
        skin.status("Auto Rechunk", str(res["auto_rechunk_after_generate"]))
        skin.status("Snap", f"{res['snap_mode']} <= {res['snap_gap_ms']}ms")
        rc = res["rechunk_config"]
        skin.status("Rechunk", f"mode={rc.get('mode')}, align={rc.get('use_mms_align')}, vad={rc.get('use_vad_pacing')}")
        be = res["block_edit_config"]
        skin.status("Block Edit", f"split={be.get('split_align_target')}, merge={be.get('merge_timing_mode')}, auto_trim={be.get('edit_auto_trim_edges')}")

    _emit(ctx, res, _human)


@settings_grp.command("block-edit")
@click.option("--split-align", "split_align_target", type=click.Choice(["both", "right", "left", "none"]), default=None)
@click.option("--split-offset-start-ms", type=int, default=None)
@click.option("--split-offset-end-ms", type=int, default=None)
@click.option("--split-snap/--no-split-snap", "split_keep_gap_snap", default=None)
@click.option("--split-capitalize/--no-split-capitalize", "split_capitalize_second", default=None)
@click.option("--merge-timing", "merge_timing_mode", type=click.Choice(["keep_outer", "tight_mms"]), default=None)
@click.option("--merge-offset-start-ms", type=int, default=None)
@click.option("--merge-offset-end-ms", type=int, default=None)
@click.option("--merge-lowercase/--no-merge-lowercase", "merge_lowercase_joined", default=None)
@click.option("--edit-auto-trim/--no-edit-auto-trim", "edit_auto_trim_edges", default=None)
@click.pass_context
@_guard
def settings_block_edit_cmd(
    ctx: click.Context,
    split_align_target: str | None,
    split_offset_start_ms: int | None,
    split_offset_end_ms: int | None,
    split_keep_gap_snap: bool | None,
    split_capitalize_second: bool | None,
    merge_timing_mode: str | None,
    merge_offset_start_ms: int | None,
    merge_offset_end_ms: int | None,
    merge_lowercase_joined: bool | None,
    edit_auto_trim_edges: bool | None,
) -> None:
    """Cập nhật cài đặt Cắt & Gộp (đồng bộ 2 chiều với tab Cài đặt → Cắt & Gộp của GUI)."""
    res = backend.update_block_edit_settings(
        split_align_target=split_align_target,
        split_offset_start_ms=split_offset_start_ms,
        split_offset_end_ms=split_offset_end_ms,
        split_keep_gap_snap=split_keep_gap_snap,
        split_capitalize_second=split_capitalize_second,
        merge_timing_mode=merge_timing_mode,
        merge_offset_start_ms=merge_offset_start_ms,
        merge_offset_end_ms=merge_offset_end_ms,
        merge_lowercase_joined=merge_lowercase_joined,
        edit_auto_trim_edges=edit_auto_trim_edges,
    )
    _emit(ctx, res, lambda: ctx.obj["skin"].success(f"Đã cập nhật {len(res['updated'])} mục cài đặt Cắt & Gộp."))


@settings_grp.command("rechunk")
@click.option("--auto-after-gen/--no-auto-after-gen", "auto_rechunk_after_generate", default=None)
@click.option("--mode", type=click.Choice(["smart", "text", "llm"]), default=None)
@click.option("--max-words", type=int, default=None, help="Số từ tối đa mỗi khối cho chế độ Hiển thị (1..30; 1 = tách từng từ theo MMS).")
@click.option("--max-lines", type=int, default=None, help="Số dòng tối đa mỗi khối cho chế độ Hiển thị (1..5).")
@click.option("--max-chars-per-line", type=int, default=None, help="Ký tự tối đa mỗi dòng (0 = tự do).")
@click.option("--punctuation/--no-punctuation", "use_punctuation", default=None)
@click.option("--forced-align/--no-forced-align", "use_mms_align", default=None)
@click.option("--vad/--no-vad", "use_vad_pacing", default=None)
@click.option("--merge-runs/--no-merge-runs", default=None)
@click.option("--dwell-ms", type=int, default=None)
@click.option("--drop-ratio", type=float, default=None)
@click.option("--short-merge-gap-ms", type=int, default=None, help="[smart/MMS] Ngưỡng gộp cụm ngắn/cảm thán 1–2 từ (ms; 0 = tắt).")
@click.option("--hard-gap-ms", type=int, default=None, help="[smart/MMS] Ngưỡng khoảng lặng tách cứng thành cụm mới (ms).")
@click.option("--mms-tail-follow/--no-mms-tail-follow", "mms_tail_follow", default=None, help="[smart/MMS] Trượt mốc kết thúc theo sườn năng lượng đi xuống.")
@click.option("--hybrid-max-words", type=int, default=None)
@click.option("--hybrid-llm/--no-hybrid-llm", "hybrid_use_llm", default=None, help="[smart] Gọi AI ngữ nghĩa chẻ câu nói liền vượt trần Hybrid.")
@click.option("--offset-start-ms", type=int, default=None)
@click.option("--offset-end-ms", type=int, default=None)
@click.option("--scene-cut/--no-scene-cut", "scene_cut_aware", default=None)
@click.option("--auto-snap/--no-auto-snap", default=None)
@click.option("--snap-gap-ms", type=int, default=None)
@click.option("--snap-mode", type=click.Choice(["out", "in", "center"]), default=None)
@click.pass_context
@_guard
def settings_rechunk_cmd(
    ctx: click.Context,
    auto_rechunk_after_generate: bool | None,
    mode: str | None,
    max_words: int | None,
    max_lines: int | None,
    max_chars_per_line: int | None,
    use_punctuation: bool | None,
    use_mms_align: bool | None,
    use_vad_pacing: bool | None,
    merge_runs: bool | None,
    dwell_ms: int | None,
    drop_ratio: float | None,
    short_merge_gap_ms: int | None,
    hard_gap_ms: int | None,
    mms_tail_follow: bool | None,
    hybrid_max_words: int | None,
    hybrid_use_llm: bool | None,
    offset_start_ms: int | None,
    offset_end_ms: int | None,
    scene_cut_aware: bool | None,
    auto_snap: bool | None,
    snap_gap_ms: int | None,
    snap_mode: str | None,
) -> None:
    """Cập nhật cài đặt Rechunk mặc định (đồng bộ 2 chiều với tab Cài đặt → Rechunk của GUI)."""
    res = backend.update_rechunk_settings(
        auto_rechunk_after_generate=auto_rechunk_after_generate,
        mode=mode,
        max_words=max_words,
        max_lines=max_lines,
        max_chars_per_line=max_chars_per_line,
        use_punctuation=use_punctuation,
        use_mms_align=use_mms_align,
        use_vad_pacing=use_vad_pacing,
        merge_runs=merge_runs,
        dwell_ms=dwell_ms,
        drop_ratio=drop_ratio,
        short_merge_gap_ms=short_merge_gap_ms,
        hard_gap_ms=hard_gap_ms,
        mms_tail_follow=mms_tail_follow,
        hybrid_max_words=hybrid_max_words,
        hybrid_use_llm=hybrid_use_llm,
        offset_start_ms=offset_start_ms,
        offset_end_ms=offset_end_ms,
        scene_cut_aware=scene_cut_aware,
        auto_snap=auto_snap,
        snap_gap_ms=snap_gap_ms,
        snap_mode=snap_mode,
    )
    _emit(ctx, res, lambda: ctx.obj["skin"].success(f"Đã cập nhật {len(res['updated'])} mục cài đặt Rechunk."))


@cli.command("doctor")
@click.pass_context
@_guard
def doctor_cmd(ctx: click.Context) -> None:
    """Kiểm tra môi trường: model, PyAV, FireRedVAD, và vì sao GPU không dùng được."""
    res = backend.doctor()

    def _human():
        skin: ReplSkin = ctx.obj["skin"]
        for c in res["checks"]:
            (skin.success if c["ok"] else skin.warning)(f"{c['name']}: {c['detail']}")
            if c.get("hint"):
                skin.info(f"  -> {c['hint']}")
        skin.status("Device", res["device"])

    _emit(ctx, res, _human)
    if not res["ok"]:
        ctx.exit(1)


# ---------------------------------------------------------------------------
# update
# ---------------------------------------------------------------------------
@cli.group("update")
def update_grp() -> None:
    """Kiểm tra, tải và áp dụng cập nhật phiên bản (dùng cho tự động hóa / AI)."""


@update_grp.command("status")
@click.option("--app-dir", default=None, help="Thư mục gốc bản cài Script Extractor (mặc định: thư mục hiện tại).")
@click.pass_context
@_guard
def update_status_cmd(ctx: click.Context, app_dir: str | None) -> None:
    """Xem phiên bản hiện tại, URL manifest và trạng thái sao lưu rollback."""
    res = backend.update_status(app_dir=app_dir)

    def _human():
        skin: ReplSkin = ctx.obj["skin"]
        skin.status("Phiên bản", f"v{res['current_version']} (ABI={res['runtime_abi']})")
        skin.status("Thư mục", res["base_dir"])
        skin.status("Rollback", f"v{res['rollback_version']}" if res["has_rollback_backup"] else "Không có")

    _emit(ctx, res, _human)


@update_grp.command("check")
@click.option("--manifest", "manifest_source", default=None, help="URL hoặc đường dẫn tệp latest.json.")
@click.option("--app-dir", default=None, help="Thư mục gốc bản cài Script Extractor.")
@click.option("--timeout", type=float, default=15.0, show_default=True, help="Thời gian chờ mạng (giây).")
@click.pass_context
@_guard
def update_check_cmd(
    ctx: click.Context,
    manifest_source: str | None,
    app_dir: str | None,
    timeout: float,
) -> None:
    """Kiểm tra xem có phiên bản mới hơn hay không (chỉ đọc, không tải hay cài đặt)."""
    res = backend.update_check(manifest_source=manifest_source, app_dir=app_dir, timeout=timeout)

    def _human():
        skin: ReplSkin = ctx.obj["skin"]
        if res["is_newer"]:
            skin.info(f"Có bản mới: v{res['current_version']} -> v{res['latest_version']}")
            if res["requires_full_reinstall"] and res["reinstall_reason"]:
                skin.warning(res["reinstall_reason"])
            if res["cumulative_changelog"]:
                skin.info(res["cumulative_changelog"])
        else:
            skin.success(f"Đang ở phiên bản mới nhất (v{res['current_version']}).")

    _emit(ctx, res, _human)


@update_grp.command("apply")
@click.option("--manifest", "manifest_source", default=None, help="URL hoặc đường dẫn tệp latest.json.")
@click.option("--zip", "zip_path", default=None, help="Đường dẫn tệp gói vá .zip cục bộ.")
@click.option("--app-dir", default=None, help="Thư mục gốc bản cài Script Extractor.")
@click.option("--force", is_flag=True, help="Cho phép áp dụng lại kể cả khi phiên bản không mới hơn.")
@click.option("--stage-only", is_flag=True, help="Chỉ tải và giải nén kiểm tra vào _update_staging, chưa hoán đổi.")
@click.option("--restart", is_flag=True, help="Mở lại ứng dụng GUI sau khi hoán đổi xong.")
@click.option("--exe", "exe_path", default=None, help="Đường dẫn .exe để mở lại khi dùng --restart.")
@click.option("--yes", is_flag=True, help="Xác nhận từ người dùng để tải và áp dụng cập nhật.")
@click.option("--timeout", type=float, default=30.0, show_default=True, help="Thời gian chờ mạng (giây).")
@click.pass_context
@_guard
def update_apply_cmd(
    ctx: click.Context,
    manifest_source: str | None,
    zip_path: str | None,
    app_dir: str | None,
    force: bool,
    stage_only: bool,
    restart: bool,
    exe_path: str | None,
    yes: bool,
    timeout: float,
) -> None:
    """Tải và áp dụng bản cập nhật (bắt buộc truyền --yes trừ khi dùng --stage-only)."""
    if not yes and not stage_only:
        raise click.UsageError(
            "Cần xác nhận từ người dùng và truyền cờ --yes để áp dụng cập nhật "
            "(hoặc dùng --stage-only để chỉ tải/kiểm tra)."
        )
    res = backend.update_apply(
        manifest_source=manifest_source,
        zip_path=zip_path,
        app_dir=app_dir,
        force=force,
        stage_only=stage_only,
        restart=restart,
        exe_path=exe_path,
        timeout=timeout,
    )

    def _human():
        skin: ReplSkin = ctx.obj["skin"]
        st = res.get("status")
        if st == "up_to_date":
            skin.success(f"Đang ở phiên bản mới nhất (v{res['current_version']}).")
        elif st == "staged":
            skin.info(f"Đã giải nén kiểm tra bản v{res['target_version']} tại {res['staged_dir']}.")
        else:
            skin.success(f"Đã lên lịch cập nhật v{res['current_version']} -> v{res['target_version']}.")

    _emit(ctx, res, _human)


@update_grp.command("rollback")
@click.option("--app-dir", default=None, help="Thư mục gốc bản cài Script Extractor.")
@click.option("--restart", is_flag=True, help="Mở lại ứng dụng GUI sau khi khôi phục.")
@click.option("--exe", "exe_path", default=None, help="Đường dẫn .exe để mở lại khi dùng --restart.")
@click.option("--yes", is_flag=True, help="Xác nhận từ người dùng để khôi phục về phiên bản trước.")
@click.pass_context
@_guard
def update_rollback_cmd(
    ctx: click.Context,
    app_dir: str | None,
    restart: bool,
    exe_path: str | None,
    yes: bool,
) -> None:
    """Khôi phục ứng dụng về phiên bản sao lưu trong app_bak (bắt buộc truyền --yes)."""
    if not yes:
        raise click.UsageError(
            "Cần xác nhận từ người dùng và truyền cờ --yes để khôi phục về phiên bản trước."
        )
    res = backend.update_rollback(app_dir=app_dir, restart=restart, exe_path=exe_path)

    def _human():
        skin: ReplSkin = ctx.obj["skin"]
        skin.success(f"Đã khôi phục về phiên bản v{res['restored_version']} ({res['status']}).")

    _emit(ctx, res, _human)


# ---------------------------------------------------------------------------
# media
# ---------------------------------------------------------------------------
@cli.group("media")
def media_grp() -> None:
    """Probe and cut audio/video media files headless."""


@media_grp.command("probe")
@click.argument("path")
@click.pass_context
@_guard
def media_probe_cmd(ctx: click.Context, path: str) -> None:
    """Show container/codec/duration info of a media file."""
    res = backend.probe_media(path)
    _emit(ctx, res, lambda: ctx.obj["skin"].status(res["name"], f"{res['duration_ms']}ms | video={res['has_video']} | audio={res['has_audio']}"))


@media_grp.command("acoustics")
@click.argument("media_path")
@click.option("--in", "--start-ms", "start_ms", type=TIME, default=None, help="Mark In (ms, 80s, 1:20...).")
@click.option("--out", "--end-ms", "end_ms", type=TIME, default=None, help="Mark Out (ms, 80s, 1:20...).")
@click.option("--min-pause-ms", type=int, default=120, show_default=True, help="Độ dài tối thiểu của khoảng nghỉ/thung lũng (ms).")
@click.option("--min-speech-ms", type=int, default=60, show_default=True, help="Độ dài tối thiểu của cụm năng lượng lời nói (ms).")
@click.option("--drop-ratio", type=float, default=0.50, show_default=True, help="Ngưỡng độ sụt năng lượng (0..1) để xếp loại thung lũng.")
@click.option("--profile-step-ms", type=int, default=None,
              help="Xuất thêm lát cắt sóng âm theo bước (20..1000ms) kèm dB, đạo hàm d1 và nhãn rising/peak/falling/floor.")
@click.pass_context
@_guard
def media_acoustics_cmd(
    ctx: click.Context,
    media_path: str,
    start_ms: int | None,
    end_ms: int | None,
    min_pause_ms: int,
    min_speech_ms: int,
    drop_ratio: float,
    profile_step_ms: int | None,
) -> None:
    """Phân tích sóng âm thuần năng lượng + đạo hàm bậc 1/2 (không qua VAD): vùng nói, đáy nghỉ, điểm tắt lời."""
    res = backend.inspect_media_acoustics(
        media_path,
        start_ms=start_ms,
        end_ms=end_ms,
        min_pause_ms=min_pause_ms,
        min_speech_ms=min_speech_ms,
        drop_ratio_min=drop_ratio,
        profile_step_ms=profile_step_ms,
    )

    def _human():
        skin: ReplSkin = ctx.obj["skin"]
        skin.status(
            res["name"],
            f"range={res['range_ms'][0]}..{res['range_ms'][1]}ms | floor={res['noise_floor_rms']:.5f} | "
            f"dyn={res['dynamic_range_db']}dB | speech={res['speech_region_count']} | valleys={res['valley_count']}",
        )
        if res["speech_regions"]:
            skin.table(
                ["Start(ms)", "End(ms)", "Dur(ms)", "Peak(dB)", "Offset d1", "Drop", "NextPause(ms)"],
                [
                    [
                        str(r["start_ms"]), str(r["end_ms"]), str(r["duration_ms"]),
                        f"{r['peak_db']:+.1f}", f"{r['offset_slope']:+.2f}",
                        f"{r['offset_drop_ratio']:.2f}", str(r["following_pause_ms"]),
                    ]
                    for r in res["speech_regions"][:30]
                ],
            )

    _emit(ctx, res, _human)


@media_grp.command("words")
@click.argument("media_path")
@click.option("--in", "--start-ms", "start_ms", type=TIME, default=None, help="Chỉ lấy từ giao với khoảng từ Mark In.")
@click.option("--out", "--end-ms", "end_ms", type=TIME, default=None, help="Chỉ lấy từ giao với khoảng tới Mark Out.")
@click.option("--with-acoustics", is_flag=True, help="Đính kèm độ sụt sóng âm (drop_ratio/floor_ratio) cho các khe từ >= 60ms.")
@click.pass_context
@_guard
def media_words_cmd(
    ctx: click.Context,
    media_path: str,
    start_ms: int | None,
    end_ms: int | None,
    with_acoustics: bool,
) -> None:
    """Đọc mốc thời gian gốc từng từ (MMS/Whisper) trong cache bất biến của tệp media."""
    res = backend.inspect_media_words(
        media_path,
        start_ms=start_ms,
        end_ms=end_ms,
        with_acoustics=with_acoustics,
    )

    def _human():
        skin: ReplSkin = ctx.obj["skin"]
        if not res["cached"]:
            skin.warning(res.get("hint") or "Chưa có cache mốc từ.")
            return
        skin.status(
            res["name"],
            f"source={res['aligned_source']} | words={res['word_count']}/{res['total_words']} | mms_ranges={len(res['mms_ranges_ms'])}",
        )
        if res["words"]:
            skin.table(
                ["#", "Start(ms)", "End(ms)", "Gap(ms)", "MMS", "Word"],
                [
                    [
                        str(w["index"]), str(w["start_ms"]), str(w["end_ms"]),
                        "-" if w["gap_after_ms"] is None else str(w["gap_after_ms"]),
                        "Y" if w["in_mms_range"] else "",
                        w["word"],
                    ]
                    for w in res["words"][:40]
                ],
            )

    _emit(ctx, res, _human)


@media_grp.command("cut")
@click.argument("media_path")
@click.option("--in", "--start-ms", "start_ms", type=TIME, required=True, help="Segment start (ms, 80s, 1:20...).")
@click.option("--out", "--end-ms", "end_ms", type=TIME, required=True, help="Segment end (ms, 80s, 1:20...).")
@click.option("-o", "--output", "output_path", required=True, help="Output path (.wav for PCM, or media container for lossless cut).")
@click.pass_context
@_guard
def media_cut_cmd(ctx: click.Context, media_path: str, start_ms: int, end_ms: int, output_path: str) -> None:
    """Cut a range out of a media file into a new file."""
    res = backend.cut_media(media_path, start_ms, end_ms, output_path)
    _emit(ctx, res, lambda: ctx.obj["skin"].success(f"Cut {res['duration_ms']}ms -> {res['output']} ({res['method']})"))


@media_grp.command("export")
@click.argument("media_path")
@click.option("--mode", type=click.Choice(list(backend.EXPORT_MODES)), default="media_copy", show_default=True,
              help="media_copy = video+audio; video_only = video không tiếng; audio_copy = audio gốc (không nén lại); "
                   "audio_wav / audio_mp3 = audio đổi định dạng.")
@click.option("--in", "--start-ms", "start_ms", type=TIME, default=None, help="Mark In (mặc định: đầu file).")
@click.option("--out", "--end-ms", "end_ms", type=TIME, default=None, help="Mark Out (mặc định: cuối file).")
@click.option("-o", "--output", "output_path", default=None,
              help="File đích. Bỏ trống: đặt cạnh file nguồn theo mẫu tên của GUI.")
@click.pass_context
@_guard
def media_export_cmd(ctx: click.Context, media_path: str, mode: str, start_ms: int | None, end_ms: int | None,
                     output_path: str | None) -> None:
    """Xuất đoạn In/Out của một file: video+audio, video riêng, hoặc audio riêng (như menu Xuất của GUI)."""
    res = backend.export_media(media_path, mode, start_ms, end_ms, output_path)
    _emit(ctx, res, lambda: ctx.obj["skin"].success(f"Exported {mode} [{res['start_ms']}..{res['end_ms']}ms] -> {res['output']}"))


# ---------------------------------------------------------------------------
# transcribe
# ---------------------------------------------------------------------------
@cli.group("transcribe")
def transcribe_grp() -> None:
    """Run Whisper CTranslate2 + FireRedVAD speech-to-text."""


@transcribe_grp.command("run")
@click.argument("audio_path")
@click.option("--model", "model_size", default="auto", show_default=True, help="Tên/nhãn model STT ('auto' = ưu tiên TinyASR mặc định).")
@click.option("--language", default="auto", show_default=True,
              help="Mã ngôn ngữ ('vi', 'en', ...), 'auto' (dò 1 lần), 'auto_vad' (tự chia vùng khi nói lẫn ngôn ngữ), "
                   "'multi' (dò lại mỗi 30s). Chỉ định mã cụ thể cho kết quả tốt nhất: bật prompt dấu câu.")
@click.option("--device", default="auto", type=click.Choice(["auto", "cuda", "cpu"]), show_default=True)
@click.option("--compute-type", default="int8", show_default=True, help="Compute precision (int8, float16, float32).")
@click.option("-f", "--format", "output_format", default="srt",
              type=click.Choice(["srt", "srt_words", "vtt", "txt", "json"]), show_default=True,
              help="srt = SRT gộp theo câu; srt_words = SRT đơn từng từ (mỗi từ 1 cue); vtt/txt/json.")
@click.option("-o", "--output", "output_path", default=None, help="Output subtitle file path.")
@click.option("--vad/--no-vad", "vad", default=None,
              help="Lọc FireRedVAD (mặc định theo Cài đặt; --no-vad tắt cho riêng phiên này).")
@click.option("--vad-threshold", type=float, default=0.50, show_default=True)
@click.option("--min-silence-ms", type=int, default=120, show_default=True)
@click.option("--speech-pad-ms", type=int, default=300, show_default=True)
@click.option("--max-words", type=int, default=None, help="Số từ tối đa mỗi khối (mặc định theo Cài đặt → Rechunk).")
@click.option("--max-lines", type=int, default=None, help="Số dòng tối đa mỗi khối (mặc định theo Cài đặt → Rechunk).")
@click.option("--cpu-threads", type=int, default=None,
              help="Số luồng CPU (mặc định: số nhân thật). Luồng ảo không giúp: máy 4 nhân/8 luồng, 4 luồng nhanh hơn ~15%.")
@click.option("--in", "--start-ms", "start_ms", type=TIME, default=None,
              help="Mark In: chỉ nhận dạng từ mốc này (ms, 80s, 1:20...). Kết quả vẫn giữ giờ theo file gốc.")
@click.option("--out", "--end-ms", "end_ms", type=TIME, default=None,
              help="Mark Out. Model nghe thêm ±10s ngữ cảnh như GUI.")
@click.option("--lang-region", "lang_regions", multiple=True, metavar="IN-OUT:LANG",
              help="Vùng ngôn ngữ đánh dấu, lặp được (vd --lang-region 0:00-1:00:en --lang-region 1:00-1:42:vi). "
                   "Mỗi vùng chạy riêng đúng ngôn ngữ; phần xen giữa theo --language.")
@click.option("--forced-align/--no-forced-align", "forced_align", default=None,
              help="Căn chỉnh mốc từng từ chính xác (~15-25ms); mặc định theo Cài đặt → Rechunk (DTW dự phòng cho ngôn ngữ phi-Latin).")
@click.option("--prompt", "initial_prompt", default="",
              help="Từ khoá / tên riêng / thuật ngữ gợi ý nhận dạng chính xác hơn.")
@click.option("--offset-start-ms", type=int, default=None,
              help="Dời điểm bắt đầu mỗi khối (ms; mặc định theo Cài đặt → Rechunk). Âm = hiện sớm hơn.")
@click.option("--offset-end-ms", type=int, default=None,
              help="Dời điểm kết thúc mỗi khối (ms; mặc định theo Cài đặt → Rechunk). Dương = giữ lâu hơn.")
@click.option("--auto-rechunk/--no-auto-rechunk", "auto_rechunk", default=None,
              help="Tự chia lại câu + snap theo Cài đặt → Rechunk sau khi nhận dạng (như GUI). Mặc định theo Cài đặt.")
@click.option("--auto-project/--no-auto-project", "auto_project", default=True,
              help="Tự tạo/ghi dự án .sesproj và gắn phụ đề vào track (mặc định bật: mở app là thấy dự án).")
@click.pass_context
@_guard
def transcribe_run_cmd(
    ctx: click.Context,
    audio_path: str,
    model_size: str,
    language: str,
    device: str,
    compute_type: str,
    output_format: str,
    output_path: str | None,
    vad: bool | None,
    vad_threshold: float,
    min_silence_ms: int,
    speech_pad_ms: int,
    max_words: int | None,
    max_lines: int | None,
    cpu_threads: int,
    start_ms: int | None,
    end_ms: int | None,
    lang_regions: tuple[str, ...],
    forced_align: bool | None,
    initial_prompt: str,
    offset_start_ms: int | None,
    offset_end_ms: int | None,
    auto_rechunk: bool | None,
    auto_project: bool,
) -> None:
    """Transcribe audio/video with Whisper and emit the result JSON."""
    # Tham số không truyền tay -> lấy theo Cài đặt của app (user đổi settings là CLI đổi theo).
    defaults = cli_defaults.transcribe_defaults()
    if max_words is None:
        max_words = defaults["max_words"]
    if max_lines is None:
        max_lines = defaults["max_lines"]
    if offset_start_ms is None:
        offset_start_ms = defaults["offset_start_ms"]
    if offset_end_ms is None:
        offset_end_ms = defaults["offset_end_ms"]
    if forced_align is None:
        forced_align = bool(defaults["forced_align"])
    vad_filter = bool(defaults["vad"]) if vad is None else bool(vad)

    regions = []
    for spec in lang_regions:
        # "IN-OUT:LANG": tách LANG ở dấu ':' cuối, IN/OUT ở dấu '-' (timecode có thể chứa ':')
        span, _, lang = spec.rpartition(":")
        s_txt, sep, e_txt = span.partition("-")
        if not (span and sep and lang):
            raise click.UsageError(f"--lang-region '{spec}' phải có dạng IN-OUT:LANG, vd 1:00-1:42:vi")
        regions.append((TIME.convert(s_txt, None, ctx), TIME.convert(e_txt, None, ctx), lang.strip().lower()))
    transcribe_fmt = "srt" if output_format == "srt_words" else output_format
    res = backend.transcribe_media(
        audio_path,
        model_size=model_size,
        language=language,
        device=device,
        compute_type=compute_type,
        output_format=transcribe_fmt,
        output_path=output_path,
        vad_filter=vad_filter,
        vad_threshold=vad_threshold,
        min_silence_ms=min_silence_ms,
        speech_pad_ms=speech_pad_ms,
        max_words=max_words,
        max_lines=max_lines,
        cpu_threads=cpu_threads,
        start_ms=start_ms,
        end_ms=end_ms,
        lang_regions=regions or None,
        forced_alignment=forced_align,
        offset_start_ms=offset_start_ms,
        offset_end_ms=offset_end_ms,
        initial_prompt=initial_prompt,
    )
    # Giống GUI: Xong Generate là tự chia lại câu + snap theo Cài đặt → Rechunk.
    if auto_rechunk is None:
        auto_rechunk = cli_defaults.auto_rechunk_enabled()
    if (auto_rechunk or output_format == "srt_words") and res.get("chunks"):
        from cli_anything.script_extractor.core.session import Session
        from src.core.types import SubtitleBlock

        staged = Session()
        staged.subtitle_blocks = [SubtitleBlock.from_dict(dict(c)) for c in res["chunks"]]
        rechunk_changed = False
        if auto_rechunk:
            rechunk_res = sub_core.apply_app_rechunk(staged, [audio_path])
            rechunk_changed = bool(rechunk_res.get("changed"))
            if rechunk_changed:
                res["chunks"] = sub_core._blocks_to_chunks(staged.subtitle_blocks)  # giữ đúng shape JSON của transcribe
                res["chunk_count"] = len(staged.subtitle_blocks)
            res["auto_rechunk"] = {
                "applied": rechunk_changed,
                "method": rechunk_res.get("method"),
            }
        if res.get("output_path") and (output_format == "srt_words" or rechunk_changed):
            sub_core.export_subtitles(staged, res["output_path"], output_format)
    # Dự án là "trạm chung chuyển": mặc định luôn để lại .sesproj + phụ đề trong track C1.
    if auto_project and res.get("output_path") and output_format in ("srt", "srt_words", "vtt"):
        try:
            sess = ctx.obj["session"]
            if sess.project_path:
                proj_core.attach_captions(sess, res["output_path"])
            else:
                res["project"] = proj_core.create_project_from_transcription(
                    sess, audio_path, res["output_path"],
                    name=os.path.splitext(os.path.basename(audio_path))[0],
                )
            _autosave_if_needed(ctx)
            res["project_path"] = sess.project_path
            try:
                from src.services import ai_activity

                ai_activity.record(sess.project_path, "transcribe", {
                    "model": res.get("model"),
                    "language": res.get("language"),
                    "blocks": res.get("chunk_count"),
                    "file": os.path.basename(res["output_path"]),
                })
            except Exception:
                pass
        except Exception as exc:
            res["project_warning"] = f"Không lưu được dự án: {exc}"
    _emit(ctx, res, lambda: ctx.obj["skin"].success(f"Transcribed {res['chunk_count']} chunks in {res['elapsed_sec']}s -> {res['output_path'] or '(stdout)'}"))


# ---------------------------------------------------------------------------
# index — danh mục máy đọc được (AI dùng CLI mà không cần tài liệu ngoài)
# ---------------------------------------------------------------------------
def _command_params(cmd: click.Command) -> list[dict[str, Any]]:
    """Tham số của một lệnh Click -> dict thuần (JSON hoá được)."""
    out: list[dict[str, Any]] = []
    for param in cmd.params:
        info: dict[str, Any] = {
            "name": param.name,
            "kind": "argument" if isinstance(param, click.Argument) else "option",
            "required": bool(getattr(param, "required", False)),
            "type": getattr(getattr(param, "type", None), "name", "text"),
            "help": (getattr(param, "help", "") or "").strip(),
        }
        if isinstance(param, click.Option):
            info["flags"] = list(param.opts) + list(param.secondary_opts)
            info["multiple"] = bool(param.multiple)
            default = param.default
            info["default"] = (
                default if default is None or isinstance(default, (str, int, float, bool)) else str(default)
            )
        out.append(info)
    return out


def _command_tree(group: click.Group, prefix: tuple[str, ...] = ()) -> list[dict[str, Any]]:
    """Cây lệnh: đường dẫn, mô tả ngắn/dài, tham số và lệnh con của từng lệnh."""
    nodes: list[dict[str, Any]] = []
    for name in sorted(group.commands):
        cmd = group.commands[name]
        path = prefix + (name,)
        raw_help = (cmd.help or "").strip()
        summary = (cmd.get_short_help_str() or "").strip()
        if not summary and raw_help:
            summary = raw_help.splitlines()[0].strip()
        node: dict[str, Any] = {
            "path": " ".join(path),
            "summary": summary,
            "help": raw_help,
            "params": _command_params(cmd),
        }
        if isinstance(cmd, click.Group):
            node["subcommands"] = _command_tree(cmd, path)
        nodes.append(node)
    return nodes


def _flatten_tree(nodes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    flat: list[dict[str, Any]] = []
    for node in nodes:
        flat.append(node)
        flat.extend(_flatten_tree(node.get("subcommands") or []))
    return flat


@cli.command("index")
@click.option("--json", "as_json", is_flag=True,
              help="Xuất JSON đầy đủ (máy/AI đọc): tham số, mặc định, lệnh con.")
@click.pass_context
def index_cmd(ctx: click.Context, as_json: bool) -> None:
    """Liệt kê TOÀN BỘ lệnh, tham số và mô tả — đủ để AI dùng CLI mà không cần skill/tài liệu ngoài."""
    nodes = _command_tree(cli)
    if as_json:
        click.echo(json.dumps(
            {"tool": "cli-anything-script-extractor", "version": __version__, "commands": nodes},
            ensure_ascii=False, indent=2, default=_json_default,
        ))
        return
    obj = ctx.obj if isinstance(ctx.obj, dict) else {}
    skin: ReplSkin = obj.get("skin") or ReplSkin("script_extractor", version=__version__)
    skin.table(["Command", "What it does"], [[n["path"], n["summary"]] for n in _flatten_tree(nodes)])
    click.echo("\nChi tiết tham số một lệnh: <command> --help")
    click.echo("Bản máy đọc (đầy đủ tham số & mặc định): index --json")


# ---------------------------------------------------------------------------
# project
# ---------------------------------------------------------------------------
@cli.group("project")
def project_grp() -> None:
    """Create, open, inspect, and save .sesproj project files."""


@project_grp.command("new")
@click.option("--name", default="Sequence 1", show_default=True)
@click.option("-o", "--output", "output_path", default=None, help="Save path for .sesproj.")
@click.pass_context
@_guard
def project_new_cmd(ctx: click.Context, name: str, output_path: str | None) -> None:
    """Create a new empty project (optionally save it to a path)."""
    res = proj_core.new_project(ctx.obj["session"], name=name, output_path=output_path)
    _emit(ctx, res, lambda: ctx.obj["skin"].success(f"Created project '{res['name']}'"))


@project_grp.command("open")
@click.argument("path")
@click.pass_context
@_guard
def project_open_cmd(ctx: click.Context, path: str) -> None:
    """Open an existing .sesproj project."""
    res = proj_core.open_project(ctx.obj["session"], path)
    _emit(ctx, res, lambda: ctx.obj["skin"].success(f"Opened project '{res['name']}' ({res['pool_items']} assets)"))


@project_grp.command("info")
@click.pass_context
@_guard
def project_info_cmd(ctx: click.Context) -> None:
    """Show the current project name, tracks and pool size."""
    res = proj_core.project_info(ctx.obj["session"])
    _emit(ctx, res, lambda: ctx.obj["skin"].status(res["name"], f"tracks={len(res['tracks'])}, duration={res['duration_ms']}ms, pool={res['pool_items']}"))


@project_grp.command("context")
@click.option("--no-captions", is_flag=True, help="Bỏ danh sách câu (chỉ trả số lượng) để output gọn.")
@click.option("--caption-limit", type=int, default=300, show_default=True, help="Số câu phụ đề tối đa trả về mỗi track.")
@click.pass_context
@_guard
def project_context_cmd(ctx: click.Context, no_captions: bool, caption_limit: int) -> None:
    """Toàn bộ ngữ cảnh dự án cho AI: media, timeline, phụ đề, marker + ghi chú, nhật ký AI."""
    res = proj_core.project_context(
        ctx.obj["session"], include_captions=not no_captions, caption_limit=caption_limit
    )
    _emit(ctx, res, lambda: ctx.obj["skin"].status(
        "Project",
        f"{res['name']}: {len(res['media_pool'])} media, "
        f"{sum(t['caption_count'] for t in res['tracks'] if t['kind'] == 'caption')} câu, "
        f"{len(res['markers'])} marker",
    ))


@project_grp.command("save")
@click.option("-o", "--output", "output_path", default=None, help="Target .sesproj path.")
@click.pass_context
@_guard
def project_save_cmd(ctx: click.Context, output_path: str | None) -> None:
    """Save the current project to disk; also registers it in the GUI recent list."""
    res = proj_core.save_project(ctx.obj["session"], output_path=output_path)
    _emit(ctx, res, lambda: ctx.obj["skin"].success(f"Saved project -> {res['path']}"))


@project_grp.command("attach-captions")
@click.argument("subtitle_path")
@click.option("--track", "track_name", default=None, help="Tên track phụ đề (mặc định: track đang chọn).")
@click.pass_context
@_guard
def project_attach_captions_cmd(ctx: click.Context, subtitle_path: str, track_name: str | None) -> None:
    """Gắn .srt/.vtt vào track phụ đề của dự án để GUI hiển thị (set caption_source + autosave)."""
    res = proj_core.attach_captions(ctx.obj["session"], subtitle_path, track_name=track_name)
    _autosave_if_needed(ctx)
    _emit(ctx, res, lambda: ctx.obj["skin"].success(
        f"Đã gắn {res['blocks']} câu vào track {res['track']} -> {res['subtitle_path']}"
    ))


# ---------------------------------------------------------------------------
# pool
# ---------------------------------------------------------------------------
@cli.group("pool")
def pool_grp() -> None:
    """Manage Media Pool assets (video, audio, and .srt/.vtt captions)."""


@pool_grp.command("list")
@click.pass_context
@_guard
def pool_list_cmd(ctx: click.Context) -> None:
    """List Media Pool items."""
    res = proj_core.pool_list(ctx.obj["session"])

    def _human():
        rows = [[n.get("type", ""), n.get("name", ""), n.get("path", "")] for n in res["items"]]
        if rows:
            ctx.obj["skin"].table(["Type", "Name", "Path"], rows)
        else:
            ctx.obj["skin"].info("Media Pool is empty.")

    _emit(ctx, res, _human)


@pool_grp.command("add")
@click.argument("paths", nargs=-1, required=True)
@click.pass_context
@_guard
def pool_add_cmd(ctx: click.Context, paths: tuple[str, ...]) -> None:
    """Add media or subtitle files to the Media Pool."""
    res = proj_core.pool_add(ctx.obj["session"], list(paths))
    _autosave_if_needed(ctx)
    _emit(ctx, res, lambda: ctx.obj["skin"].success(f"Added {res['added_count']} item(s) to Media Pool"))


@pool_grp.command("remove")
@click.argument("path_or_name")
@click.pass_context
@_guard
def pool_remove_cmd(ctx: click.Context, path_or_name: str) -> None:
    """Remove an item from the Media Pool by path or name."""
    res = proj_core.pool_remove(ctx.obj["session"], path_or_name)
    _autosave_if_needed(ctx)
    _emit(ctx, res, lambda: ctx.obj["skin"].success(f"Removed {res['removed_count']} item(s) from Media Pool"))


# ---------------------------------------------------------------------------
# timeline
# ---------------------------------------------------------------------------
@cli.group("timeline")
def timeline_grp() -> None:
    """Manipulate multi-track timeline (C/V/A tracks and clips)."""


@timeline_grp.command("info")
@click.pass_context
@_guard
def tl_info_cmd(ctx: click.Context) -> None:
    """Show tracks, clips and duration of the sequence."""
    res = tl_core.track_list(ctx.obj["session"])
    _emit(ctx, res, lambda: ctx.obj["skin"].table(
        ["Name", "Kind", "Clips", "Targeted", "Locked", "Hidden/Muted"],
        [[t["name"], t["kind"], str(t["clips"]), str(t["targeted"]), str(t["locked"]), str(t["muted"] if t["kind"] == "audio" else t["hidden"])] for t in res["tracks"]],
    ))


@timeline_grp.command("track-add")
@click.argument("kind", type=click.Choice(["caption", "video", "audio"]))
@click.pass_context
@_guard
def tl_track_add_cmd(ctx: click.Context, kind: str) -> None:
    """Add a track to the sequence."""
    res = tl_core.track_add(ctx.obj["session"], kind)
    _autosave_if_needed(ctx)
    _emit(ctx, res, lambda: ctx.obj["skin"].success(f"Added {res['kind']} track {res['name']}"))


@timeline_grp.command("track-remove")
@click.argument("track_name")
@click.pass_context
@_guard
def tl_track_remove_cmd(ctx: click.Context, track_name: str) -> None:
    """Remove a track from the sequence."""
    res = tl_core.track_remove(ctx.obj["session"], track_name)
    _autosave_if_needed(ctx)
    _emit(ctx, res, lambda: ctx.obj["skin"].success(f"Removed track {res['removed']}"))


@timeline_grp.command("track-state")
@click.argument("track_name")
@click.option("--muted/--unmuted", default=None)
@click.option("--hidden/--visible", default=None)
@click.option("--locked/--unlocked", default=None)
@click.option("--targeted/--untargeted", default=None)
@click.pass_context
@_guard
def tl_track_state_cmd(ctx: click.Context, track_name: str, muted: bool | None, hidden: bool | None, locked: bool | None, targeted: bool | None) -> None:
    """Show or change track state (mute/lock/enabled)."""
    res = tl_core.track_set_state(ctx.obj["session"], track_name, muted=muted, hidden=hidden, locked=locked, targeted=targeted)
    _autosave_if_needed(ctx)
    _emit(ctx, res, lambda: ctx.obj["skin"].success(f"Updated track {res['name']}"))


@timeline_grp.command("track-focus")
@click.argument("track_name")
@click.pass_context
@_guard
def tl_track_focus_cmd(ctx: click.Context, track_name: str) -> None:
    """Set the focused track."""
    res = tl_core.track_focus_caption(ctx.obj["session"], track_name)
    _autosave_if_needed(ctx)
    _emit(ctx, res, lambda: ctx.obj["skin"].success(f"Focused caption track {res['active_caption_track']}"))


@timeline_grp.command("clip-list")
@click.pass_context
@_guard
def tl_clip_list_cmd(ctx: click.Context) -> None:
    """List clips on the timeline."""
    res = tl_core.clip_list(ctx.obj["session"])
    _emit(ctx, res, lambda: ctx.obj["skin"].table(
        ["#", "Name", "Start(ms)", "End(ms)", "Speed", "Disabled", "Tracks"],
        [[str(c["index"]), c["name"], str(c["start_ms"]), str(c["end_ms"]), f"{c['speed']}x", str(c["disabled"]), f"{c['video_track'] or '-'}/{c['audio_track'] or '-'}"] for c in res["clips"]],
    ))


@timeline_grp.command("clip-add")
@click.argument("media_path")
@click.option("--at-ms", type=int, default=None, help="Timeline start position in ms (defaults to end).")
@click.option("--track", "track_name", default=None, help="Target track name (e.g. V1, A1, V2).")
@click.pass_context
@_guard
def tl_clip_add_cmd(ctx: click.Context, media_path: str, at_ms: int | None, track_name: str | None) -> None:
    """Add a media clip to a timeline track."""
    res = tl_core.clip_add(ctx.obj["session"], media_path, at_ms=at_ms, track_name=track_name)
    _autosave_if_needed(ctx)
    _emit(ctx, res, lambda: ctx.obj["skin"].success(f"Added clip '{res['added']}' [{res['start_ms']}..{res['end_ms']}ms]"))


@timeline_grp.command("clip-move")
@click.argument("clip_ref")
@click.option("--start-ms", type=int, required=True)
@click.option("--track", "track_name", default=None)
@click.pass_context
@_guard
def tl_clip_move_cmd(ctx: click.Context, clip_ref: str, start_ms: int, track_name: str | None) -> None:
    """Move clips to another track or time."""
    res = tl_core.clip_move(ctx.obj["session"], clip_ref, start_ms, track_name=track_name)
    _autosave_if_needed(ctx)
    _emit(ctx, res, lambda: ctx.obj["skin"].success(f"Moved '{res['name']}' -> [{res['start_ms']}..{res['end_ms']}ms]"))


@timeline_grp.command("clip-trim")
@click.argument("clip_ref")
@click.option("--edge", type=click.Choice(["in", "out"]), required=True)
@click.option("--to-ms", type=int, required=True)
@click.pass_context
@_guard
def tl_clip_trim_cmd(ctx: click.Context, clip_ref: str, edge: str, to_ms: int) -> None:
    """Trim clip in/out points."""
    res = tl_core.clip_trim(ctx.obj["session"], clip_ref, edge, to_ms)
    _autosave_if_needed(ctx)
    _emit(ctx, res, lambda: ctx.obj["skin"].success(f"Trimmed '{res['name']}' -> [{res['start_ms']}..{res['end_ms']}ms]"))


@timeline_grp.command("clip-speed")
@click.argument("clip_ref")
@click.argument("speed", type=float)
@click.pass_context
@_guard
def tl_clip_speed_cmd(ctx: click.Context, clip_ref: str, speed: float) -> None:
    """Set playback speed of a clip."""
    res = tl_core.clip_set_speed(ctx.obj["session"], clip_ref, speed)
    _autosave_if_needed(ctx)
    _emit(ctx, res, lambda: ctx.obj["skin"].success(f"Set '{res['name']}' speed to {res['speed']}x"))


@timeline_grp.command("clip-enable")
@click.argument("clip_ref")
@click.option("--enable/--disable", default=True)
@click.pass_context
@_guard
def tl_clip_enable_cmd(ctx: click.Context, clip_ref: str, enable: bool) -> None:
    """Enable/disable clips; disabled clips are skipped on export."""
    res = tl_core.clip_set_disabled(ctx.obj["session"], clip_ref, not enable)
    _autosave_if_needed(ctx)
    _emit(ctx, res, lambda: ctx.obj["skin"].success(f"{'Disabled' if res['disabled'] else 'Enabled'} '{res['name']}'"))


@timeline_grp.command("clip-remove")
@click.argument("clip_ref")
@click.pass_context
@_guard
def tl_clip_remove_cmd(ctx: click.Context, clip_ref: str) -> None:
    """Remove clips from the timeline."""
    res = tl_core.clip_remove(ctx.obj["session"], clip_ref)
    _autosave_if_needed(ctx)
    _emit(ctx, res, lambda: ctx.obj["skin"].success(f"Removed '{res['removed']}'"))


# ---------------------------------------------------------------------------
# marker
# ---------------------------------------------------------------------------
@cli.group("marker")
def marker_grp() -> None:
    """Manage sequence markers."""


@marker_grp.command("list")
@click.pass_context
@_guard
def marker_list_cmd(ctx: click.Context) -> None:
    """List markers of the current sequence."""
    res = tl_core.marker_list(ctx.obj["session"])
    _emit(ctx, res, lambda: ctx.obj["skin"].table(
        ["#", "Start(ms)", "End(ms)", "Name", "Color"],
        [[str(m["index"]), str(m["start"]), str(m["end"]), m.get("name", ""), m.get("color", "")] for m in res["markers"]],
    ))


@marker_grp.command("add")
@click.option("--in", "--start-ms", "start_ms", type=TIME, required=True)
@click.option("--out", "--end-ms", "end_ms", type=TIME, default=None, help="Bỏ trống = marker điểm.")
@click.option("--name", default="Marker")
@click.option("--color", default="#4CAF50")
@click.option("--note", default="")
@click.pass_context
@_guard
def marker_add_cmd(ctx: click.Context, start_ms: int, end_ms: int | None, name: str, color: str, note: str) -> None:
    """Add a marker at a timecode (or at the current In point)."""
    res = tl_core.marker_add(ctx.obj["session"], start_ms, end_ms=end_ms, name=name, color=color, note=note)
    _autosave_if_needed(ctx)
    _emit(ctx, res, lambda: ctx.obj["skin"].success(f"Added marker '{name}' at {start_ms}ms"))


@marker_grp.command("remove")
@click.argument("indices", nargs=-1, type=int)
@click.option("--in", "--start-ms", "start_ms", type=TIME, default=None, help="Xoá mọi marker mở khoá chạm khoảng In/Out.")
@click.option("--out", "--end-ms", "end_ms", type=TIME, default=None)
@click.pass_context
@_guard
def marker_remove_cmd(ctx: click.Context, indices: tuple[int, ...], start_ms: int | None, end_ms: int | None) -> None:
    """Xoá 1 marker, nhiều marker theo chỉ số, hoặc toàn bộ marker mở khoá trong khoảng --in/--out."""
    if len(indices) == 1 and start_ms is None and end_ms is None:
        res = tl_core.marker_remove(ctx.obj["session"], indices[0])
        _autosave_if_needed(ctx)
        _emit(ctx, res, lambda: ctx.obj["skin"].success(f"Removed marker #{indices[0]}"))
        return
    res = tl_core.marker_remove_batch(ctx.obj["session"], list(indices) if indices else None, start_ms=start_ms, end_ms=end_ms)
    _autosave_if_needed(ctx)
    _emit(ctx, res, lambda: ctx.obj["skin"].success(f"Removed {res['removed_count']} marker(s) (skipped locked: {res['skipped_locked']})"))


@marker_grp.command("merge")
@click.argument("idx1", type=int)
@click.argument("idx2", type=int)
@click.option("--name", default=None)
@click.option("--color", default=None)
@click.option("--note", default=None)
@click.pass_context
@_guard
def marker_merge_cmd(ctx: click.Context, idx1: int, idx2: int, name: str | None, color: str | None, note: str | None) -> None:
    """Gộp 2 marker thành 1 marker vùng (giống 'Tạo marker vùng từ 2 marker đã chọn' của GUI)."""
    res = tl_core.marker_merge(ctx.obj["session"], idx1, idx2, name=name, color=color, note=note)
    _autosave_if_needed(ctx)
    _emit(ctx, res, lambda: ctx.obj["skin"].success(f"Merged markers #{idx1} & #{idx2} -> #{res['marker']['index']}"))


@marker_grp.command("move")
@click.argument("indices", nargs=-1, type=int)
@click.option("--delta-ms", type=int, required=True, help="Độ lệch thời gian (ms; âm = sớm hơn, dương = muộn hơn).")
@click.option("--in", "--start-ms", "start_ms", type=TIME, default=None)
@click.option("--out", "--end-ms", "end_ms", type=TIME, default=None)
@click.pass_context
@_guard
def marker_move_cmd(ctx: click.Context, indices: tuple[int, ...], delta_ms: int, start_ms: int | None, end_ms: int | None) -> None:
    """Dời một, nhiều, hoặc một khoảng marker cùng lúc (tự bỏ qua marker khoá)."""
    res = tl_core.marker_move(ctx.obj["session"], delta_ms, indices=list(indices) if indices else None, start_ms=start_ms, end_ms=end_ms)
    _autosave_if_needed(ctx)
    _emit(ctx, res, lambda: ctx.obj["skin"].success(f"Moved {res['moved_count']} marker(s) by {res['delta_ms']:+d}ms"))


@marker_grp.command("lane")
@click.option("--enable/--disable", "enabled", default=None)
@click.option("--lock/--unlock", "locked", default=None)
@click.option("--target/--untarget", "targeted", default=None)
@click.option("--sync/--no-sync", "synced", default=None)
@click.pass_context
@_guard
def marker_lane_cmd(ctx: click.Context, enabled: bool | None, locked: bool | None, targeted: bool | None, synced: bool | None) -> None:
    """Bật/tắt, khoá, đặt Target hoặc Sync cho dải Marker của sequence."""
    res = tl_core.marker_lane_state(ctx.obj["session"], enabled=enabled, locked=locked, targeted=targeted, synced=synced)
    _autosave_if_needed(ctx)
    _emit(ctx, res, lambda: ctx.obj["skin"].success(
        f"Marker lane: enabled={res['markers_enabled']}, locked={res['markers_locked']}, targeted={res['markers_targeted']}, synced={res['markers_synced']}"
    ))


@marker_grp.command("edit")
@click.argument("index", type=int)
@click.option("--name", default=None)
@click.option("--color", default=None, help="Mã màu, vd #4CAF50.")
@click.option("--note", default=None)
@click.option("--in", "--start-ms", "start_ms", type=TIME, default=None)
@click.option("--out", "--end-ms", "end_ms", type=TIME, default=None)
@click.option("--lock/--unlock", "locked", default=None, help="Khoá marker (chặn sửa/xoá) như GUI.")
@click.pass_context
@_guard
def marker_edit_cmd(ctx: click.Context, index: int, name: str | None, color: str | None, note: str | None,
                    start_ms: int | None, end_ms: int | None, locked: bool | None) -> None:
    """Sửa tên/màu/ghi chú/khoảng của marker, hoặc khoá/mở khoá."""
    res = tl_core.marker_edit(ctx.obj["session"], index, name=name, color=color, note=note,
                              start_ms=start_ms, end_ms=end_ms, locked=locked)
    _autosave_if_needed(ctx)
    _emit(ctx, res, lambda: ctx.obj["skin"].success(f"Updated marker #{res['marker']['index']}"))


@timeline_grp.command("export")
@click.option("--mode", type=click.Choice(list(backend.EXPORT_MODES)), default="media_copy", show_default=True)
@_range_options
@click.option("-o", "--output", "output_dir", required=True, help="Thư mục đích (mỗi clip trong vùng ra một file).")
@click.pass_context
@_guard
def tl_export_cmd(ctx: click.Context, mode: str, start_ms: int | None, end_ms: int | None, marker_idx: int | None,
                  output_dir: str) -> None:
    """Xuất media của vùng In/Out hoặc vùng marker trên timeline (giống 'Xuất vùng marker này' của GUI)."""
    s, e = _resolve_range(ctx, start_ms, end_ms, marker_idx)
    if (s is None) != (e is None):
        raise click.UsageError("Cần cả --in và --out (hoặc --marker); bỏ cả hai để xuất toàn bộ timeline.")
    plan = tl_core.timeline_media_jobs(ctx.obj["session"], mode, s, e)
    if not plan["jobs"]:
        raise ValueError("Không có clip media nào (đang bật, có luồng phù hợp) trong phạm vi đã chọn để xuất.")
    os.makedirs(output_dir, exist_ok=True)
    multi = len(plan["jobs"]) > 1
    outputs = []
    for i, j in enumerate(plan["jobs"], 1):
        # Nhiều clip thì đánh số "01_" như GUI để giữ thứ tự trên timeline
        r = backend.export_media(j["path"], mode, j["start_ms"], j["end_ms"], output_dir=output_dir,
                                 name_prefix=f"{i:02d}_" if multi else "")
        outputs.append(dict(r, timeline_start_ms=j["timeline_start_ms"], timeline_end_ms=j["timeline_end_ms"]))
    res: dict[str, Any] = {"mode": mode, "range_ms": [s, e], "exported": outputs, "skipped_disabled": plan["skipped_disabled"]}
    if plan["has_speed_change"]:
        res["warning"] = "Có clip đổi tốc độ: stream copy xuất media gốc ở tốc độ 1x."
    _emit(ctx, res, lambda: ctx.obj["skin"].success(f"Exported {len(outputs)} file(s) -> {output_dir}"))


# ---------------------------------------------------------------------------
# subtitle
# ---------------------------------------------------------------------------
@cli.group("subtitle")
def subtitle_grp() -> None:
    """Inspect, edit, split, merge, snap, rechunk, replace, and export subtitle files."""


@subtitle_grp.command("load")
@click.argument("path")
@click.pass_context
@_guard
def sub_load_cmd(ctx: click.Context, path: str) -> None:
    """Load a subtitle file into the session."""
    res = sub_core.load_subtitles(ctx.obj["session"], path)
    _emit(ctx, res, lambda: ctx.obj["skin"].success(f"Loaded {res['count']} subtitle blocks from {res['subtitle_path']}"))


@subtitle_grp.command("info")
@click.pass_context
@_guard
def sub_info_cmd(ctx: click.Context) -> None:
    """Show subtitle file info (block count, duration)."""
    res = sub_core.inspect_subtitles(ctx.obj["session"])
    _emit(ctx, res, lambda: ctx.obj["skin"].status(
        "Subtitles",
        f"count={res['count']}, duration={res['total_duration_ms']}ms, disabled={res['disabled_count']}, "
        f"mms={res['mms_blocks']}, interp={res['interpolated_blocks']}, unaligned={res['unaligned_blocks']}",
    ))


@subtitle_grp.command("list")
@click.option("--limit", type=int, default=0)
@click.option("--offset", type=int, default=0)
@click.pass_context
@_guard
def sub_list_cmd(ctx: click.Context, limit: int, offset: int) -> None:
    """List subtitle blocks."""
    res = sub_core.list_blocks(ctx.obj["session"], limit=limit, offset=offset)
    _emit(ctx, res, lambda: ctx.obj["skin"].table(
        ["#", "Start", "End", "Src", "Dis", "Text"],
        [
            [str(b["index"]), b["start"], b["end"], b.get("words_source") or "-", "Y" if b["disabled"] else "", b["text"]]
            for b in res["blocks"]
        ],
    ))


@subtitle_grp.command("edit")
@click.argument("index", type=int)
@click.option("--text", default=None)
@click.option("--start-ms", type=TIME, default=None)
@click.option("--end-ms", type=TIME, default=None)
@click.option("--lock/--unlock", default=None)
@click.option("--disable/--enable", default=None)
@click.option("--auto-trim/--no-auto-trim", default=None,
              help="Tự co mốc start/end khi xoá từ đầu/cuối (mặc định theo Cài đặt → Cắt & Gộp).")
@_save_options
@click.pass_context
@_guard
def sub_edit_cmd(ctx: click.Context, index: int, text: str | None, start_ms: int | None, end_ms: int | None,
                 lock: bool | None, disable: bool | None, auto_trim: bool | None,
                 save_path: str | None, in_place: bool) -> None:
    """Edit text or timing of one subtitle block."""
    res = sub_core.edit_block(ctx.obj["session"], index, text=text, start_ms=start_ms, end_ms=end_ms,
                              locked=lock, disabled=disable, auto_trim=auto_trim)
    _persist_subtitles(ctx, res, save_path, in_place)
    _sub_report(ctx, res, f"Updated block #{index}")


@subtitle_grp.command("split")
@click.argument("index", type=int)
@click.option("--at-ms", type=TIME, default=None, help="Mốc thời gian cắt (ms, 1.5s, 0:01.5...).")
@click.option("--at-char", type=int, default=None, help="Vị trí ký tự cắt theo con trỏ văn bản (như Ctrl+B).")
@click.option("--align-target", type=click.Choice(["both", "right", "left", "none"]), default=None,
              help="Nửa nào tự dịch về đúng mốc từ sau khi cắt (mặc định theo Cài đặt → Cắt & Gộp).")
@click.option("--offset-start-ms", type=int, default=None, help="Offset đầu nửa phải (ms).")
@click.option("--offset-end-ms", type=int, default=None, help="Offset đuôi nửa trái (ms).")
@click.option("--snap-gap/--no-snap-gap", "keep_gap_snap", default=None, help="Khít mép hai nửa sau khi cắt.")
@click.option("--capitalize/--no-capitalize", "capitalize_second", default=None, help="Viết hoa chữ cái đầu nửa phải.")
@_save_options
@click.pass_context
@_guard
def sub_split_cmd(ctx: click.Context, index: int, at_ms: int | None, at_char: int | None,
                  align_target: str | None, offset_start_ms: int | None, offset_end_ms: int | None,
                  keep_gap_snap: bool | None, capitalize_second: bool | None,
                  save_path: str | None, in_place: bool) -> None:
    """Split one block into two at a timecode."""
    edit_cfg = {
        "split_align_target": align_target,
        "split_offset_start_ms": offset_start_ms,
        "split_offset_end_ms": offset_end_ms,
        "split_keep_gap_snap": keep_gap_snap,
        "split_capitalize_second": capitalize_second,
    }
    res = sub_core.split_block(ctx.obj["session"], index, at_ms=at_ms, at_char=at_char, edit_config=edit_cfg)
    _persist_subtitles(ctx, res, save_path, in_place)
    _sub_report(ctx, res, f"Split block #{index} -> total {res['count']} blocks")


@subtitle_grp.command("merge")
@click.argument("indices", nargs=-1, type=int, required=True)
@click.option("--timing-mode", type=click.Choice(["keep_outer", "tight_mms"]), default=None,
              help="Mốc thời gian sau khi gộp: keep_outer (mép ngoài cũ) hoặc tight_mms (co sát mốc từ).")
@click.option("--offset-start-ms", type=int, default=None, help="Offset đầu khối gộp (ms).")
@click.option("--offset-end-ms", type=int, default=None, help="Offset đuôi khối gộp (ms).")
@click.option("--lowercase/--no-lowercase", "lowercase_joined", default=None, help="Hạ chữ thường đầu khối nối sau.")
@_save_options
@click.pass_context
@_guard
def sub_merge_cmd(ctx: click.Context, indices: tuple[int, ...], timing_mode: str | None,
                  offset_start_ms: int | None, offset_end_ms: int | None, lowercase_joined: bool | None,
                  save_path: str | None, in_place: bool) -> None:
    """Merge adjacent subtitle blocks."""
    edit_cfg = {
        "merge_timing_mode": timing_mode,
        "merge_offset_start_ms": offset_start_ms,
        "merge_offset_end_ms": offset_end_ms,
        "merge_lowercase_joined": lowercase_joined,
    }
    res = sub_core.merge_blocks(ctx.obj["session"], list(indices), edit_config=edit_cfg)
    _persist_subtitles(ctx, res, save_path, in_place)
    _sub_report(ctx, res, f"Merged into block #{res['merged_index']}")


@subtitle_grp.command("align")
@click.option("--audio", "audio_paths", multiple=True, help="File audio/video gốc (bỏ trống sẽ lấy từ --project).")
@click.option("--index", "block_indices", multiple=True, type=int, help="Chỉ căn lại các khối có chỉ số này (lặp được).")
@_range_options
@_save_options
@click.pass_context
@_guard
def sub_align_cmd(ctx: click.Context, audio_paths: tuple[str, ...], block_indices: tuple[int, ...],
                  start_ms, end_ms, marker_idx, save_path: str | None, in_place: bool) -> None:
    """Căn lại mốc từng từ không phá huỷ (giữ nguyên chữ/ngắt dòng, kẹp chống đè hàng xóm — như chuột phải GUI)."""
    if block_indices and (start_ms is not None or end_ms is not None or marker_idx is not None):
        raise click.UsageError("Chỉ dùng một trong --index hoặc --in/--out/--marker.")
    if block_indices:
        targets: set[int] | None = set(block_indices)
        scope: dict[str, Any] = {"scope": {"indices": sorted(targets)}}
    else:
        targets, scope = _scope(ctx, start_ms, end_ms, marker_idx)
    res = sub_core.align_blocks(ctx.obj["session"], list(audio_paths), target_indices=targets) | scope
    _persist_subtitles(ctx, res, save_path, in_place)
    _sub_report(ctx, res, f"Aligned word timings on {res['aligned_count']} block(s)")


@subtitle_grp.command("inspect-acoustics")
@click.option("--audio", "audio_path", default=None, help="File audio/video gốc (bỏ trống sẽ lấy clip đầu trên A1 của --project).")
@_range_options
@click.option("--words/--no-words", "include_words", default=True, show_default=True,
              help="Kèm chi tiết mốc từng từ của khối và mốc gốc MMS đối chiếu (tắt với --no-words để gọn trên file rất dài).")
@click.pass_context
@_guard
def sub_inspect_acoustics_cmd(
    ctx: click.Context,
    audio_path: str | None,
    start_ms: int | None,
    end_ms: int | None,
    marker_idx: int | None,
    include_words: bool,
) -> None:
    """Đối chiếu phụ đề với sóng âm (năng lượng + đạo hàm) và mốc gốc MMS: phát hiện sót lời, ảo giác, cắt ngang lời."""
    s, e = _resolve_range(ctx, start_ms, end_ms, marker_idx)
    res = sub_core.inspect_acoustics(
        ctx.obj["session"],
        audio_path=audio_path,
        start_ms=s,
        end_ms=e,
        include_words=include_words,
    )

    def _human():
        skin: ReplSkin = ctx.obj["skin"]
        sm = res["summary"]
        skin.status(
            "Acoustic Inspect",
            f"blocks={sm['blocks_inspected']} (mms={sm['mms_blocks']}, interp={sm['interpolated_blocks']}, "
            f"unaligned={sm['unaligned_blocks']}) | silent={sm['silent_blocks_count']} | "
            f"untranscribed={sm['untranscribed_speech_count']} | mid_cut={sm['clipped_boundary_blocks_count']}",
        )
        if res["silent_blocks"]:
            skin.warning(f"Silent block suspects: {[b['index'] for b in res['silent_blocks']]}")
        if res["untranscribed_speech"]:
            spans = [f"{u['start_ms']}..{u['end_ms']}ms ({u['peak_db']:+.1f}dB)" for u in res["untranscribed_speech"][:10]]
            skin.warning("Untranscribed speech: " + ", ".join(spans))

    _emit(ctx, res, _human)


@subtitle_grp.command("snap")
# Mặc định lấy theo Cài đặt của app (snap_gap_ms / snap_mode); truyền cờ để đổi riêng phiên này
@click.option("--gap-ms", type=int, default=None, help="Ngưỡng nối khít (ms; mặc định theo Cài đặt).")
@click.option("--mode", type=click.Choice(["out", "in", "center"]), default=None,
              help="Mép được kéo: out = đuôi khối trước, in = đầu khối sau, center = chia đôi khoảng hở (mặc định theo Cài đặt).")
@_range_options
@_save_options
@click.pass_context
@_guard
def sub_snap_cmd(ctx: click.Context, gap_ms: int | None, mode: str | None, start_ms, end_ms, marker_idx,
                 save_path: str | None, in_place: bool) -> None:
    """Snap block boundaries so blocks do not overlap."""
    defaults = cli_defaults.snap_defaults()
    gap_ms = defaults["gap_ms"] if gap_ms is None else gap_ms
    mode = defaults["mode"] if mode is None else mode
    targets, scope = _scope(ctx, start_ms, end_ms, marker_idx)
    res = sub_core.snap_blocks(ctx.obj["session"], gap_ms=gap_ms, mode=mode, target_indices=targets) | scope
    _persist_subtitles(ctx, res, save_path, in_place)
    _sub_report(ctx, res, f"Snapped {res['snapped_count']} blocks ({mode})")


@subtitle_grp.command("clean")
@click.option("--no-fillers", is_flag=True, help="Không xoá từ đệm (ờ, ừm, à, uh, um, ...).")
@click.option("--no-hallucinations", is_flag=True, help="Không loại câu ảo giác/lặp vòng của Whisper.")
@_range_options
@_save_options
@click.pass_context
@_guard
def sub_clean_cmd(ctx: click.Context, no_fillers: bool, no_hallucinations: bool, start_ms, end_ms, marker_idx,
                  save_path: str | None, in_place: bool) -> None:
    """Xoá từ đệm và câu ảo giác (nên chạy trước rechunk)."""
    targets, scope = _scope(ctx, start_ms, end_ms, marker_idx)
    res = sub_core.clean_blocks(ctx.obj["session"], fillers=not no_fillers, hallucinations=not no_hallucinations,
                                target_indices=targets) | scope
    _persist_subtitles(ctx, res, save_path, in_place)
    _sub_report(ctx, res, f"Removed {res['removed_fillers']} filler(s), dropped {len(res['dropped_blocks'])} block(s)")


@subtitle_grp.command("rechunk")
@click.option("--method", type=click.Choice(["smart", "text", "llm"]), default=None,
              help="smart = nhịp thở theo audio; text = chuẩn hiển thị (số từ/dòng/CPS); llm = ngắt theo nghĩa. "
                   "Mặc định: theo Cài đặt → Rechunk (mode).")
@click.option("--use-settings", is_flag=True,
              help="Giữ để tương thích: CLI luôn nạp cấu hình Rechunk từ Cài đặt trước, cờ này không còn cần thiết.")
@click.option("--audio", "audio_paths", multiple=True, help="File audio/video gốc (bắt buộc với smart, cần cho --scene-cut và --forced-align).")
@click.option("--preset", type=click.Choice(["shorts", "youtube", "netflix"]), default=None,
              help="[text] Bộ chuẩn hiển thị có sẵn; các tuỳ chọn số cụ thể vẫn ghi đè được.")
@click.option("--max-words", type=int, default=None, help="[text/llm] Số từ tối đa mỗi khối (mặc định 14 / 12).")
@click.option("--max-lines", type=int, default=None, help="[text/llm] Số dòng tối đa (mặc định 2).")
@click.option("--max-chars-per-line", type=int, default=None, help="[text/llm] Ký tự mỗi dòng (mặc định 42, 0 = không giới hạn).")
@click.option("--no-punctuation", is_flag=True, help="[text] Không ưu tiên ngắt ở dấu câu.")
@click.option("--pause-ms", type=int, default=None, help="[smart] Khoảng nghỉ tối thiểu giữa cụm từ (mặc định theo Cài đặt).")
@click.option("--drop-ratio", type=float, default=None, help="[smart] Độ sụt năng lượng (0..1; mặc định 0.45).")
@click.option("--hybrid-max-words", type=int, default=None, help="[smart] Trần số từ, quá thì chẻ mềm (0 = không giới hạn).")
@click.option("--merge-runs/--no-merge-runs", "merge_runs", default=None, help="[smart] Gộp các khối liền mạch rồi ngắt lại từ đầu.")
@click.option("--vad/--no-vad", "use_vad", default=None, help="[smart] Lọc nhạc nền để bắt khoảng nghỉ giọng nói.")
@click.option("--forced-align/--no-forced-align", "use_mms_align", default=None,
              help="Căn chỉnh mốc từng từ trước khi chia câu (dùng chung cho cả smart / text / llm khi có --audio).")
@click.option("--mms-only-missing", is_flag=True, help="Chỉ căn mốc những khối chưa có mốc từ chuẩn hoặc mới chèn từ (interpolated/whisper).")
@click.option("--no-protect-connectors", is_flag=True, help="[smart] Cho phép ngắt ngay sau từ nối tiếng Việt.")
@click.option("--short-merge-gap-ms", type=int, default=None, help="[smart/MMS] Ngưỡng gộp cụm ngắn/cảm thán (ms; 0 = tắt).")
@click.option("--hard-gap-ms", type=int, default=None, help="[smart/MMS] Ngưỡng khoảng lặng tách cứng (ms).")
@click.option("--mms-tail-follow/--no-mms-tail-follow", "mms_tail_follow", default=None, help="[smart/MMS] Ôm đuôi năng lượng đi xuống cho mốc kết thúc.")
@click.option("--hybrid-llm/--no-hybrid-llm", "hybrid_use_llm", default=None, help="[smart] Dùng AI ngữ nghĩa chẻ câu nói liền vượt trần Hybrid.")
@click.option("--scene-cut/--no-scene-cut", "scene_cut", default=None, help="Căn mốc khối vào điểm chuyển cảnh của video (--audio là video).")
@click.option("--offset-start-ms", type=int, default=None, help="Dời điểm bắt đầu mỗi khối sau rechunk (ms).")
@click.option("--offset-end-ms", type=int, default=None, help="Dời điểm kết thúc mỗi khối sau rechunk (ms).")
@click.option("--auto-snap/--no-auto-snap", "auto_snap", default=None, help="Tự động nối khít các khối liền kề sau khi chia câu.")
@click.option("--snap-gap-ms", type=int, default=None, help="Ngưỡng nối khít (ms) khi bật --auto-snap.")
@click.option("--snap-mode", type=click.Choice(["out", "in", "center"]), default=None, help="Kiểu nối khít khi bật --auto-snap.")
@_range_options
@_save_options
@click.pass_context
@_guard
def sub_rechunk_cmd(ctx: click.Context, method: str | None, use_settings: bool, audio_paths: tuple[str, ...], preset: str | None,
                    max_words: int | None, max_lines: int | None, max_chars_per_line: int | None, no_punctuation: bool,
                    pause_ms: int | None, drop_ratio: float | None, hybrid_max_words: int | None, merge_runs: bool | None,
                    use_vad: bool | None, use_mms_align: bool | None, mms_only_missing: bool,
                    no_protect_connectors: bool,
                    short_merge_gap_ms: int | None, hard_gap_ms: int | None, mms_tail_follow: bool | None,
                    hybrid_use_llm: bool | None, scene_cut: bool | None,
                    offset_start_ms: int | None, offset_end_ms: int | None,
                    auto_snap: bool | None, snap_gap_ms: int | None, snap_mode: str | None,
                    start_ms, end_ms, marker_idx, save_path: str | None, in_place: bool) -> None:
    """Re-split blocks into sentences using the shared rechunk config."""
    from src.services.subtitle_document_service import SubtitleDocumentService
    from src.core.system_settings import SystemSettingsManager

    cfg_base: dict[str, Any] = SystemSettingsManager().get_rechunk_config(
        has_audio=bool(audio_paths), vad_available=True, mms_available=True
    )

    method = method or cfg_base.get("mode") or ("smart" if audio_paths else "text")
    if preset and method != "text":
        raise click.UsageError("--preset chỉ dùng với --method text.")

    eff_mms = bool(use_mms_align) if use_mms_align is not None else bool(cfg_base.get("use_mms_align", False))
    eff_scene = bool(scene_cut) if scene_cut is not None else bool(cfg_base.get("scene_cut_aware", False))
    eff_off_s = int(offset_start_ms) if offset_start_ms is not None else int(cfg_base.get("offset_start_ms", 0))
    eff_off_e = int(offset_end_ms) if offset_end_ms is not None else int(cfg_base.get("offset_end_ms", 0))
    eff_auto_snap = bool(auto_snap) if auto_snap is not None else bool(cfg_base.get("auto_snap", False))
    eff_snap_gap = int(snap_gap_ms) if snap_gap_ms is not None else int(cfg_base.get("snap_gap_ms", 800))
    eff_snap_mode = snap_mode or str(cfg_base.get("snap_mode", "out") or "out")

    cpl = (int(cfg_base.get("max_chars_per_line", 42) or 42)) if max_chars_per_line is None else max_chars_per_line
    # Quy đổi tham số giống ScriptEditorPanel._apply_rechunk để CLI cho cùng kết quả với GUI
    if method == "smart":
        params: dict[str, Any] = dict(
            pause_ms=int(pause_ms if pause_ms is not None else cfg_base.get("dwell_ms", 120)),
            energy_drop_ratio=float(drop_ratio if drop_ratio is not None else cfg_base.get("drop_ratio", 0.45)),
            protect_connectors=(not no_protect_connectors) if no_protect_connectors else bool(cfg_base.get("protect_connectors", True)),
            merge_runs=bool(merge_runs) if merge_runs is not None else bool(cfg_base.get("merge_runs", False)),
            use_vad_pacing=bool(use_vad) if use_vad is not None else bool(cfg_base.get("use_vad_pacing", False)),
            hybrid_max_words=int(hybrid_max_words if hybrid_max_words is not None else cfg_base.get("hybrid_max_words", 16)),
            hybrid_use_llm=bool(hybrid_use_llm if hybrid_use_llm is not None else cfg_base.get("hybrid_use_llm", False)),
            short_merge_gap_ms=(int(short_merge_gap_ms) if short_merge_gap_ms is not None else (int(cfg_base["short_merge_gap_ms"]) if "short_merge_gap_ms" in cfg_base else None)),
            hard_gap_ms=(int(hard_gap_ms) if hard_gap_ms is not None else (int(cfg_base["hard_gap_ms"]) if "hard_gap_ms" in cfg_base else None)),
            mms_tail_follow=(bool(mms_tail_follow) if mms_tail_follow is not None else bool(cfg_base.get("mms_tail_follow", True))),
        )
    elif method == "llm":
        params = dict(
            max_words=max_words or int(cfg_base.get("llm_max_words", 12)),
            max_lines=max_lines or int(cfg_base.get("llm_max_lines", 2)),
            max_chars_per_line=cpl or int(cfg_base.get("llm_max_chars_per_line", 42)),
        )
    else:
        p = SubtitleDocumentService.RECHUNK_PRESETS.get(preset or "", {})
        if max_chars_per_line is None and "max_chars_per_line" in p:
            cpl = p["max_chars_per_line"]
        params = dict(
            max_words=max_words or p.get("max_words", int(cfg_base.get("max_words", 14))),
            max_lines=max_lines or p.get("max_lines", int(cfg_base.get("max_lines", 2))),
            use_punctuation=(not no_punctuation) if no_punctuation else bool(cfg_base.get("use_punctuation", True)),
            max_chars_per_line=cpl or None,
            max_cps=float(p.get("max_cps", 21.0)), min_duration_sec=float(p.get("min_duration_sec", 0.120)),
            max_duration_sec=p.get("max_duration_sec"), min_gap_sec=float(p.get("min_gap_sec", 0.005)),
        )
    params.update(
        use_mms_align=bool(eff_mms and audio_paths),
        mms_only_missing_words=bool(mms_only_missing),
        scene_cut_aware=bool(eff_scene and audio_paths),
        offset_start_ms=eff_off_s,
        offset_end_ms=eff_off_e,
        auto_snap=eff_auto_snap,
        snap_gap_ms=eff_snap_gap,
        snap_mode=eff_snap_mode,
    )

    targets, scope = _scope(ctx, start_ms, end_ms, marker_idx)
    res = sub_core.rechunk(ctx.obj["session"], list(audio_paths), method, target_indices=targets, **params) | scope
    _persist_subtitles(ctx, res, save_path, in_place)
    _sub_report(ctx, res, f"Rechunk ({method}): {res['rebuilt_from']} -> {res['rebuilt_to']} blocks"
                if res["changed"] else f"Rechunk ({method}): không có thay đổi")


@subtitle_grp.command("replace")
@click.argument("find")
@click.argument("replace_with")
@click.option("--match-case", is_flag=True)
@click.option("--regex", "is_regex", is_flag=True)
@_save_options
@click.pass_context
@_guard
def sub_replace_cmd(ctx: click.Context, find: str, replace_with: str, match_case: bool, is_regex: bool, save_path: str | None, in_place: bool) -> None:
    """Find and replace text across subtitle blocks."""
    res = sub_core.replace_text(ctx.obj["session"], find, replace_with, match_case=match_case, is_regex=is_regex)
    _persist_subtitles(ctx, res, save_path, in_place)
    _sub_report(ctx, res, f"Replaced {res['replacements']} occurrence(s)")


@subtitle_grp.command("delete")
@click.argument("indices", nargs=-1, type=int, required=True)
@_save_options
@click.pass_context
@_guard
def sub_delete_cmd(ctx: click.Context, indices: tuple[int, ...], save_path: str | None, in_place: bool) -> None:
    """Delete subtitle blocks by index."""
    res = sub_core.delete_blocks(ctx.obj["session"], list(indices))
    _persist_subtitles(ctx, res, save_path, in_place)
    _sub_report(ctx, res, f"Deleted {res['removed']} block(s)")


@subtitle_grp.command("case")
@click.argument("mode", type=click.Choice(["sentence", "title", "upper", "lower"]))
@_range_options
@_save_options
@click.pass_context
@_guard
def sub_case_cmd(ctx: click.Context, mode: str, start_ms, end_ms, marker_idx, save_path: str | None, in_place: bool) -> None:
    """Kiểu chữ như GUI: sentence = Viết hoa đầu câu (từng dòng), title = Viết Hoa Từng Từ, upper, lower."""
    targets, scope = _scope(ctx, start_ms, end_ms, marker_idx)
    res = sub_core.transform_case(ctx.obj["session"], mode, target_indices=targets) | scope
    _persist_subtitles(ctx, res, save_path, in_place)
    _sub_report(ctx, res, f"Transformed case ({mode}) on {res['changed_blocks']} block(s)")


@subtitle_grp.command("ai-fix-markers")
@click.option("--marker", "marker_idx", type=int, default=None,
              help="Chỉ chạy trên marker vùng #N (bỏ trống = mọi marker vùng có ghi chú).")
@_save_options
@click.pass_context
@_guard
def sub_ai_fix_markers_cmd(ctx: click.Context, marker_idx: int | None, save_path: str | None, in_place: bool) -> None:
    """Dùng AI (LLM) sửa phụ đề trong các marker vùng theo ghi chú/comment (--project bắt buộc)."""
    res = sub_core.ai_fix_markers(ctx.obj["session"], marker_index=marker_idx)
    _persist_subtitles(ctx, res, save_path, in_place)
    _sub_report(
        ctx,
        res,
        f"AI fixed {res['blocks_modified']} block(s), deleted {res['blocks_deleted']} across {res['regions_processed']} marker(s)",
    )


@subtitle_grp.command("export")
@click.option("-o", "--output", "output_path", required=True)
@click.option("-f", "--format", "fmt", default=None,
              type=click.Choice(["srt", "srt_words", "vtt", "txt", "json"]),
              help="srt = SRT gộp theo câu; srt_words = SRT đơn từng từ (mỗi từ một cue); vtt/txt/json.")
@click.option("--scope", "scope", default="merged",
              type=click.Choice(["merged", "per-clip"]), show_default=True,
              help="merged = gộp 1 tệp (mặc định); per-clip = xuất mỗi clip trên timeline thành 1 tệp riêng.")
@_range_options
@click.option("--keep-time", is_flag=True,
              help="Giữ giờ gốc khi xuất theo khoảng (mặc định dời về 0 tại điểm In, khớp đoạn media xuất cùng vùng).")
@click.option("--metadata", is_flag=True,
              help="TXT: kèm khối Audio/Path/Createdate/Size/Length như GUI (cần media nguồn trong timeline).")
@click.pass_context
@_guard
def sub_export_cmd(ctx: click.Context, output_path: str, fmt: str | None, scope: str,
                   start_ms, end_ms, marker_idx, keep_time: bool, metadata: bool) -> None:
    """Export subtitles to .srt (gộp) / SRT đơn từng từ (srt_words) / .vtt / .txt / .json."""
    if scope == "per-clip":
        if start_ms is not None or end_ms is not None or marker_idx is not None:
            raise ValueError("--scope per-clip không dùng chung với --start/--end/--marker.")
        res = sub_core.export_subtitles_per_clip(
            ctx.obj["session"], output_path, fmt=fmt, rebase=not keep_time, include_metadata=metadata
        )
        _emit(
            ctx,
            res,
            lambda: ctx.obj["skin"].success(
                f"Exported {res['total_files']} file(s) (per-clip, {res['format']}) -> {res['output_dir']}"
            ),
        )
        return

    s, e = _resolve_range(ctx, start_ms, end_ms, marker_idx)
    res = sub_core.export_subtitles(ctx.obj["session"], output_path, fmt=fmt, start_ms=s, end_ms=e,
                                    rebase=not keep_time, include_metadata=metadata)

    def _human():
        if res.get("format") == "srt_words":
            fb = int(res.get("fallback_blocks") or 0)
            note = f" ({fb} block fallback)" if fb else ""
            ctx.obj["skin"].success(
                f"Exported {res['exported_blocks']} word cues ({res['format']}){note} -> {res['output']}"
            )
        else:
            ctx.obj["skin"].success(
                f"Exported {res['exported_blocks']} blocks ({res['format']}) -> {res['output']}"
            )

    _emit(ctx, res, _human)


# ---------------------------------------------------------------------------
# session
# ---------------------------------------------------------------------------
@cli.group("session")
def session_grp() -> None:
    """Inspect session status and undo/redo history."""


@session_grp.command("status")
@click.pass_context
@_guard
def session_status_cmd(ctx: click.Context) -> None:
    """Show session state (project, subtitle, dirty flags)."""
    res = ctx.obj["session"].status()
    _emit(ctx, res, lambda: ctx.obj["skin"].status(res["project_name"], f"pool={res['pool_count']}, clips={res['clips_count']}, subs={res['subtitle_blocks_count']}, undo={res['undo_depth']}"))


@session_grp.command("undo")
@click.pass_context
@_guard
def session_undo_cmd(ctx: click.Context) -> None:
    """Undo the last change."""
    ok = ctx.obj["session"].undo()
    _emit(ctx, {"undone": ok, **ctx.obj["session"].status()})


@session_grp.command("redo")
@click.pass_context
@_guard
def session_redo_cmd(ctx: click.Context) -> None:
    """Redo the last undone change."""
    ok = ctx.obj["session"].redo()
    _emit(ctx, {"redone": ok, **ctx.obj["session"].status()})


# ---------------------------------------------------------------------------
# repl
# ---------------------------------------------------------------------------
@cli.command("repl")
@click.pass_context
def repl(ctx: click.Context) -> None:
    """Start interactive REPL session."""
    skin: ReplSkin = ctx.obj["skin"]
    # Trong REPL thay đổi còn nằm trong session, nên không cảnh báo "chưa lưu" sau mỗi lệnh sửa
    ctx.obj["in_repl"] = True
    skin.print_banner()
    pt_session = skin.create_prompt_session()

    while True:
        sess: Session = ctx.obj["session"]
        proj_label = os.path.basename(sess.project_path) if sess.project_path else sess.sequence.name
        try:
            line = skin.get_input(pt_session, project_name=proj_label, modified=sess.dirty).strip()
        except (EOFError, KeyboardInterrupt):
            skin.print_goodbye()
            break

        if not line:
            continue
        if line.lower() in ("exit", "quit", "q"):
            skin.print_goodbye()
            break
        if line.lower() in ("help", "?"):
            # Sinh từ chính cây lệnh Click: luôn đủ và không lệch với code
            skin.help({n["path"]: n["summary"] for n in _flatten_tree(_command_tree(cli))})
            continue

        try:
            args = shlex.split(line)
        except ValueError as ex:
            skin.error(f"Parse error: {ex}")
            continue

        try:
            cli.main(args=args, prog_name="cli-anything-script-extractor", standalone_mode=False, obj=ctx.obj)
        except click.ClickException as ex:
            skin.error(ex.format_message())
        except SystemExit:
            pass
        except Exception as ex:
            skin.error(str(ex))


def main() -> None:
    # Agent đọc stdout qua pipe: Windows để mã hoá cp1252 nên in tiếng Việt (lỗi, tên marker...) là crash
    # UnicodeEncodeError. Bản exe đã làm việc này trong cli_main.py; entry point của .venv cũng cần.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    cli(obj={})


if __name__ == "__main__":
    main()
