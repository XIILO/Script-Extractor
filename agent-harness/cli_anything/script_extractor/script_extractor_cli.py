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


def _emit(ctx: click.Context, payload: Any, human_fn: Callable[[], None] | None = None) -> None:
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


@click.group(invoke_without_command=True)
@click.option("--json", "use_json", is_flag=True, help="Emit machine-readable JSON output.")
@click.option("--project", "project_path", default=None, help="Open an existing .sesproj project before running.")
@click.option("--subtitle", "subtitle_path", default=None, help="Load an existing .srt/.vtt/.json subtitle file before running.")
@click.option("--no-autosave", is_flag=True, help="Do not auto-save .sesproj after one-shot mutations.")
@click.version_option(version=__version__, prog_name="cli-anything-script-extractor")
@click.pass_context
def cli(ctx: click.Context, use_json: bool, project_path: str | None, subtitle_path: str | None, no_autosave: bool) -> None:
    """Headless CLI for Script Extractor Studio (Whisper CTranslate2, Media Pool, Timeline, Subtitles)."""
    backend.configure_headless_logging(quiet=use_json)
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
    res = backend.list_models()

    def _human():
        skin: ReplSkin = ctx.obj["skin"]
        skin.status("Model Dir", res["model_dir"])
        skin.status("CUDA Available", str(res["cuda_available"]))
        rows = [[m["label"], m["size"], m["path"]] for m in res["models"]]
        if rows:
            skin.table(["Label", "Size", "Path"], rows)
        else:
            skin.warning("No CTranslate2 models found.")

    _emit(ctx, res, _human)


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
    res = backend.probe_media(path)
    _emit(ctx, res, lambda: ctx.obj["skin"].status(res["name"], f"{res['duration_ms']}ms | video={res['has_video']} | audio={res['has_audio']}"))


@media_grp.command("cut")
@click.argument("media_path")
@click.option("--in", "--start-ms", "start_ms", type=TIME, required=True, help="Segment start (ms, 80s, 1:20...).")
@click.option("--out", "--end-ms", "end_ms", type=TIME, required=True, help="Segment end (ms, 80s, 1:20...).")
@click.option("-o", "--output", "output_path", required=True, help="Output path (.wav for PCM, or media container for lossless cut).")
@click.pass_context
@_guard
def media_cut_cmd(ctx: click.Context, media_path: str, start_ms: int, end_ms: int, output_path: str) -> None:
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
@click.option("--model", "model_size", default="large-turbo-v3", show_default=True, help="Whisper model size or label.")
@click.option("--language", default="auto", show_default=True,
              help="Mã ngôn ngữ ('vi', 'en', ...), 'auto' (dò 1 lần), 'auto_vad' (tự chia vùng khi nói lẫn ngôn ngữ), "
                   "'multi' (dò lại mỗi 30s). Chỉ định mã cụ thể cho kết quả tốt nhất: bật prompt dấu câu.")
@click.option("--device", default="auto", type=click.Choice(["auto", "cuda", "cpu"]), show_default=True)
@click.option("--compute-type", default="int8", show_default=True, help="Compute precision (int8, float16, float32).")
@click.option("-f", "--format", "output_format", default="srt", type=click.Choice(["srt", "vtt", "txt", "json"]), show_default=True)
@click.option("-o", "--output", "output_path", default=None, help="Output subtitle file path.")
@click.option("--no-vad", is_flag=True, help="Disable FireRedVAD filtering.")
@click.option("--vad-threshold", type=float, default=0.50, show_default=True)
@click.option("--min-silence-ms", type=int, default=120, show_default=True)
@click.option("--speech-pad-ms", type=int, default=300, show_default=True)
@click.option("--max-words", type=int, default=None, help="Số từ tối đa mỗi khối (mặc định 15, như GUI).")
@click.option("--max-lines", type=int, default=None, help="Số dòng tối đa mỗi khối (mặc định 2, như GUI).")
@click.option("--cpu-threads", type=int, default=None,
              help="Số luồng CPU (mặc định: số nhân thật). Luồng ảo không giúp: máy 4 nhân/8 luồng, 4 luồng nhanh hơn ~15%.")
@click.option("--in", "--start-ms", "start_ms", type=TIME, default=None,
              help="Mark In: chỉ nhận dạng từ mốc này (ms, 80s, 1:20...). Kết quả vẫn giữ giờ theo file gốc.")
@click.option("--out", "--end-ms", "end_ms", type=TIME, default=None,
              help="Mark Out. Model nghe thêm ±10s ngữ cảnh như GUI.")
@click.option("--lang-region", "lang_regions", multiple=True, metavar="IN-OUT:LANG",
              help="Vùng ngôn ngữ đánh dấu, lặp được (vd --lang-region 0:00-1:00:en --lang-region 1:00-1:42:vi). "
                   "Mỗi vùng chạy riêng đúng ngôn ngữ; phần xen giữa theo --language.")
@click.option("--forced-align", "forced_align", is_flag=True, default=False,
              help="Căn chỉnh mốc từ chính xác (~15-25ms) bằng MMS-300M ONNX Forced Aligner.")
@click.option("--offset-start-ms", type=int, default=None,
              help="Dời điểm bắt đầu mỗi khối (ms). Mặc định 0; âm = hiện sớm hơn.")
@click.option("--offset-end-ms", type=int, default=None,
              help="Dời điểm kết thúc mỗi khối (ms). Mặc định +350 như GUI; dương = giữ lâu hơn.")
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
    no_vad: bool,
    vad_threshold: float,
    min_silence_ms: int,
    speech_pad_ms: int,
    max_words: int,
    max_lines: int,
    cpu_threads: int,
    start_ms: int | None,
    end_ms: int | None,
    lang_regions: tuple[str, ...],
    forced_align: bool,
    offset_start_ms: int | None,
    offset_end_ms: int | None,
) -> None:
    regions = []
    for spec in lang_regions:
        # "IN-OUT:LANG": tách LANG ở dấu ':' cuối, IN/OUT ở dấu '-' (timecode có thể chứa ':')
        span, _, lang = spec.rpartition(":")
        s_txt, sep, e_txt = span.partition("-")
        if not (span and sep and lang):
            raise click.UsageError(f"--lang-region '{spec}' phải có dạng IN-OUT:LANG, vd 1:00-1:42:vi")
        regions.append((TIME.convert(s_txt, None, ctx), TIME.convert(e_txt, None, ctx), lang.strip().lower()))
    res = backend.transcribe_media(
        audio_path,
        model_size=model_size,
        language=language,
        device=device,
        compute_type=compute_type,
        output_format=output_format,
        output_path=output_path,
        vad_filter=not no_vad,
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
    )
    _emit(ctx, res, lambda: ctx.obj["skin"].success(f"Transcribed {res['chunk_count']} chunks in {res['elapsed_sec']}s -> {res['output_path'] or '(stdout)'}"))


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
    res = proj_core.new_project(ctx.obj["session"], name=name, output_path=output_path)
    _emit(ctx, res, lambda: ctx.obj["skin"].success(f"Created project '{res['name']}'"))


@project_grp.command("open")
@click.argument("path")
@click.pass_context
@_guard
def project_open_cmd(ctx: click.Context, path: str) -> None:
    res = proj_core.open_project(ctx.obj["session"], path)
    _emit(ctx, res, lambda: ctx.obj["skin"].success(f"Opened project '{res['name']}' ({res['pool_items']} assets)"))


@project_grp.command("info")
@click.pass_context
@_guard
def project_info_cmd(ctx: click.Context) -> None:
    res = proj_core.project_info(ctx.obj["session"])
    _emit(ctx, res, lambda: ctx.obj["skin"].status(res["name"], f"tracks={len(res['tracks'])}, duration={res['duration_ms']}ms, pool={res['pool_items']}"))


@project_grp.command("save")
@click.option("-o", "--output", "output_path", default=None, help="Target .sesproj path.")
@click.pass_context
@_guard
def project_save_cmd(ctx: click.Context, output_path: str | None) -> None:
    res = proj_core.save_project(ctx.obj["session"], output_path=output_path)
    _emit(ctx, res, lambda: ctx.obj["skin"].success(f"Saved project -> {res['path']}"))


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
    res = proj_core.pool_add(ctx.obj["session"], list(paths))
    _autosave_if_needed(ctx)
    _emit(ctx, res, lambda: ctx.obj["skin"].success(f"Added {res['added_count']} item(s) to Media Pool"))


@pool_grp.command("remove")
@click.argument("path_or_name")
@click.pass_context
@_guard
def pool_remove_cmd(ctx: click.Context, path_or_name: str) -> None:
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
    res = tl_core.track_add(ctx.obj["session"], kind)
    _autosave_if_needed(ctx)
    _emit(ctx, res, lambda: ctx.obj["skin"].success(f"Added {res['kind']} track {res['name']}"))


@timeline_grp.command("track-remove")
@click.argument("track_name")
@click.pass_context
@_guard
def tl_track_remove_cmd(ctx: click.Context, track_name: str) -> None:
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
    res = tl_core.track_set_state(ctx.obj["session"], track_name, muted=muted, hidden=hidden, locked=locked, targeted=targeted)
    _autosave_if_needed(ctx)
    _emit(ctx, res, lambda: ctx.obj["skin"].success(f"Updated track {res['name']}"))


@timeline_grp.command("track-focus")
@click.argument("track_name")
@click.pass_context
@_guard
def tl_track_focus_cmd(ctx: click.Context, track_name: str) -> None:
    res = tl_core.track_focus_caption(ctx.obj["session"], track_name)
    _autosave_if_needed(ctx)
    _emit(ctx, res, lambda: ctx.obj["skin"].success(f"Focused caption track {res['active_caption_track']}"))


@timeline_grp.command("clip-list")
@click.pass_context
@_guard
def tl_clip_list_cmd(ctx: click.Context) -> None:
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
    res = tl_core.clip_trim(ctx.obj["session"], clip_ref, edge, to_ms)
    _autosave_if_needed(ctx)
    _emit(ctx, res, lambda: ctx.obj["skin"].success(f"Trimmed '{res['name']}' -> [{res['start_ms']}..{res['end_ms']}ms]"))


@timeline_grp.command("clip-speed")
@click.argument("clip_ref")
@click.argument("speed", type=float)
@click.pass_context
@_guard
def tl_clip_speed_cmd(ctx: click.Context, clip_ref: str, speed: float) -> None:
    res = tl_core.clip_set_speed(ctx.obj["session"], clip_ref, speed)
    _autosave_if_needed(ctx)
    _emit(ctx, res, lambda: ctx.obj["skin"].success(f"Set '{res['name']}' speed to {res['speed']}x"))


@timeline_grp.command("clip-enable")
@click.argument("clip_ref")
@click.option("--enable/--disable", default=True)
@click.pass_context
@_guard
def tl_clip_enable_cmd(ctx: click.Context, clip_ref: str, enable: bool) -> None:
    res = tl_core.clip_set_disabled(ctx.obj["session"], clip_ref, not enable)
    _autosave_if_needed(ctx)
    _emit(ctx, res, lambda: ctx.obj["skin"].success(f"{'Disabled' if res['disabled'] else 'Enabled'} '{res['name']}'"))


@timeline_grp.command("clip-remove")
@click.argument("clip_ref")
@click.pass_context
@_guard
def tl_clip_remove_cmd(ctx: click.Context, clip_ref: str) -> None:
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
    res = tl_core.marker_add(ctx.obj["session"], start_ms, end_ms=end_ms, name=name, color=color, note=note)
    _autosave_if_needed(ctx)
    _emit(ctx, res, lambda: ctx.obj["skin"].success(f"Added marker '{name}' at {start_ms}ms"))


@marker_grp.command("remove")
@click.argument("index", type=int)
@click.pass_context
@_guard
def marker_remove_cmd(ctx: click.Context, index: int) -> None:
    res = tl_core.marker_remove(ctx.obj["session"], index)
    _autosave_if_needed(ctx)
    _emit(ctx, res, lambda: ctx.obj["skin"].success(f"Removed marker #{index}"))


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
    res = sub_core.load_subtitles(ctx.obj["session"], path)
    _emit(ctx, res, lambda: ctx.obj["skin"].success(f"Loaded {res['count']} subtitle blocks from {res['subtitle_path']}"))


@subtitle_grp.command("info")
@click.pass_context
@_guard
def sub_info_cmd(ctx: click.Context) -> None:
    res = sub_core.inspect_subtitles(ctx.obj["session"])
    _emit(ctx, res, lambda: ctx.obj["skin"].status("Subtitles", f"count={res['count']}, duration={res['total_duration_ms']}ms, disabled={res['disabled_count']}"))


@subtitle_grp.command("list")
@click.option("--limit", type=int, default=0)
@click.option("--offset", type=int, default=0)
@click.pass_context
@_guard
def sub_list_cmd(ctx: click.Context, limit: int, offset: int) -> None:
    res = sub_core.list_blocks(ctx.obj["session"], limit=limit, offset=offset)
    _emit(ctx, res, lambda: ctx.obj["skin"].table(
        ["#", "Start", "End", "Dis", "Text"],
        [[str(b["index"]), b["start"], b["end"], "Y" if b["disabled"] else "", b["text"]] for b in res["blocks"]],
    ))


@subtitle_grp.command("edit")
@click.argument("index", type=int)
@click.option("--text", default=None)
@click.option("--start-ms", type=int, default=None)
@click.option("--end-ms", type=int, default=None)
@click.option("--lock/--unlock", default=None)
@click.option("--disable/--enable", default=None)
@_save_options
@click.pass_context
@_guard
def sub_edit_cmd(ctx: click.Context, index: int, text: str | None, start_ms: int | None, end_ms: int | None, lock: bool | None, disable: bool | None, save_path: str | None, in_place: bool) -> None:
    res = sub_core.edit_block(ctx.obj["session"], index, text=text, start_ms=start_ms, end_ms=end_ms, locked=lock, disabled=disable)
    _persist_subtitles(ctx, res, save_path, in_place)
    _sub_report(ctx, res, f"Updated block #{index}")


@subtitle_grp.command("split")
@click.argument("index", type=int)
@click.option("--at-ms", type=int, required=True)
@_save_options
@click.pass_context
@_guard
def sub_split_cmd(ctx: click.Context, index: int, at_ms: int, save_path: str | None, in_place: bool) -> None:
    res = sub_core.split_block(ctx.obj["session"], index, at_ms)
    _persist_subtitles(ctx, res, save_path, in_place)
    _sub_report(ctx, res, f"Split block #{index} -> total {res['count']} blocks")


@subtitle_grp.command("merge")
@click.argument("indices", nargs=-1, type=int, required=True)
@_save_options
@click.pass_context
@_guard
def sub_merge_cmd(ctx: click.Context, indices: tuple[int, ...], save_path: str | None, in_place: bool) -> None:
    res = sub_core.merge_blocks(ctx.obj["session"], list(indices))
    _persist_subtitles(ctx, res, save_path, in_place)
    _sub_report(ctx, res, f"Merged into block #{res['merged_index']}")


@subtitle_grp.command("snap")
# 800ms khớp nút Snap của GUI và extension Premiere (SubtitleDocumentService mặc định cũng 800)
@click.option("--gap-ms", type=int, default=800, show_default=True)
@click.option("--mode", type=click.Choice(["out", "in", "center"]), default="out", show_default=True,
              help="Mép được kéo: out = đuôi khối trước, in = đầu khối sau, center = chia đôi khoảng hở.")
@_range_options
@_save_options
@click.pass_context
@_guard
def sub_snap_cmd(ctx: click.Context, gap_ms: int, mode: str, start_ms, end_ms, marker_idx,
                 save_path: str | None, in_place: bool) -> None:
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
                   "Mặc định: smart nếu có --audio, ngược lại text.")
@click.option("--audio", "audio_paths", multiple=True, help="File audio/video gốc (bắt buộc với smart, cần cho --scene-cut).")
@click.option("--preset", type=click.Choice(["shorts", "youtube", "netflix"]), default=None,
              help="[text] Bộ chuẩn hiển thị có sẵn; các tuỳ chọn số cụ thể vẫn ghi đè được.")
@click.option("--max-words", type=int, default=None, help="[text/llm] Số từ tối đa mỗi khối (mặc định 14 / 12).")
@click.option("--max-lines", type=int, default=None, help="[text/llm] Số dòng tối đa (mặc định 2).")
@click.option("--max-chars-per-line", type=int, default=None, help="[text/llm] Ký tự mỗi dòng (mặc định 42, 0 = không giới hạn).")
@click.option("--no-punctuation", is_flag=True, help="[text] Không ưu tiên ngắt ở dấu câu.")
@click.option("--pause-ms", type=int, default=120, show_default=True, help="[smart] Khoảng nghỉ tối thiểu giữa cụm từ.")
@click.option("--drop-ratio", type=float, default=0.45, show_default=True, help="[smart] Độ sụt năng lượng (0..1).")
@click.option("--hybrid-max-words", type=int, default=16, show_default=True, help="[smart] Trần số từ, quá thì chẻ bằng DP (0 = không giới hạn).")
@click.option("--merge-runs", is_flag=True, help="[smart] Gộp các khối liền mạch rồi ngắt lại từ đầu (cho kịch bản đã vụn).")
@click.option("--vad", "use_vad", is_flag=True, help="[smart] Dùng FireRedVAD bắt khoảng nghỉ khi có nhạc nền.")
@click.option("--forced-align", "use_mms_align", is_flag=True, help="[smart] Căn lại mốc từng từ bằng MMS-300M ONNX trước khi tách nhịp thở.")
@click.option("--no-protect-connectors", is_flag=True, help="[smart] Cho phép ngắt ngay sau từ nối tiếng Việt.")
@click.option("--scene-cut", is_flag=True, help="Căn mốc khối vào điểm chuyển cảnh của video (--audio là video).")
@_range_options
@_save_options
@click.pass_context
@_guard
def sub_rechunk_cmd(ctx: click.Context, method: str | None, audio_paths: tuple[str, ...], preset: str | None,
                    max_words: int | None, max_lines: int | None, max_chars_per_line: int | None, no_punctuation: bool,
                    pause_ms: int, drop_ratio: float, hybrid_max_words: int, merge_runs: bool, use_vad: bool,
                    use_mms_align: bool, no_protect_connectors: bool, scene_cut: bool, start_ms, end_ms, marker_idx,
                    save_path: str | None, in_place: bool) -> None:
    from src.services.subtitle_document_service import SubtitleDocumentService

    method = method or ("smart" if audio_paths else "text")
    if preset and method != "text":
        raise click.UsageError("--preset chỉ dùng với --method text.")
    cpl = 42 if max_chars_per_line is None else max_chars_per_line
    # Quy đổi tham số giống ScriptEditorPanel._apply_rechunk để CLI cho cùng kết quả với GUI
    if method == "smart":
        params: dict[str, Any] = dict(
            pause_ms=pause_ms, energy_drop_ratio=drop_ratio, protect_connectors=not no_protect_connectors,
            merge_runs=merge_runs, use_vad_pacing=use_vad, use_mms_align=use_mms_align,
            hybrid_max_words=hybrid_max_words,
        )
    elif method == "llm":
        params = dict(max_words=max_words or 12, max_lines=max_lines or 2, max_chars_per_line=cpl or 42)
    else:
        p = SubtitleDocumentService.RECHUNK_PRESETS.get(preset or "", {})
        if max_chars_per_line is None and "max_chars_per_line" in p:
            cpl = p["max_chars_per_line"]
        params = dict(
            max_words=max_words or p.get("max_words", 14), max_lines=max_lines or p.get("max_lines", 2),
            use_punctuation=not no_punctuation, max_chars_per_line=cpl or None,
            max_cps=float(p.get("max_cps", 21.0)), min_duration_sec=float(p.get("min_duration_sec", 0.120)),
            max_duration_sec=p.get("max_duration_sec"), min_gap_sec=float(p.get("min_gap_sec", 0.005)),
        )
    params["scene_cut_aware"] = bool(scene_cut and audio_paths)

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
    res = sub_core.replace_text(ctx.obj["session"], find, replace_with, match_case=match_case, is_regex=is_regex)
    _persist_subtitles(ctx, res, save_path, in_place)
    _sub_report(ctx, res, f"Replaced {res['replacements']} occurrence(s)")


@subtitle_grp.command("delete")
@click.argument("indices", nargs=-1, type=int, required=True)
@_save_options
@click.pass_context
@_guard
def sub_delete_cmd(ctx: click.Context, indices: tuple[int, ...], save_path: str | None, in_place: bool) -> None:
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
@click.option("-f", "--format", "fmt", default=None, type=click.Choice(["srt", "vtt", "txt", "json"]))
@_range_options
@click.option("--keep-time", is_flag=True,
              help="Giữ giờ gốc khi xuất theo khoảng (mặc định dời về 0 tại điểm In, khớp đoạn media xuất cùng vùng).")
@click.option("--metadata", is_flag=True,
              help="TXT: kèm khối Audio/Path/Createdate/Size/Length như GUI (cần media nguồn trong timeline).")
@click.pass_context
@_guard
def sub_export_cmd(ctx: click.Context, output_path: str, fmt: str | None, start_ms, end_ms, marker_idx,
                   keep_time: bool, metadata: bool) -> None:
    s, e = _resolve_range(ctx, start_ms, end_ms, marker_idx)
    res = sub_core.export_subtitles(ctx.obj["session"], output_path, fmt=fmt, start_ms=s, end_ms=e,
                                    rebase=not keep_time, include_metadata=metadata)
    _emit(ctx, res, lambda: ctx.obj["skin"].success(f"Exported {res['exported_blocks']} blocks ({res['format']}) -> {res['output']}"))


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
    res = ctx.obj["session"].status()
    _emit(ctx, res, lambda: ctx.obj["skin"].status(res["project_name"], f"pool={res['pool_count']}, clips={res['clips_count']}, subs={res['subtitle_blocks_count']}, undo={res['undo_depth']}"))


@session_grp.command("undo")
@click.pass_context
@_guard
def session_undo_cmd(ctx: click.Context) -> None:
    ok = ctx.obj["session"].undo()
    _emit(ctx, {"undone": ok, **ctx.obj["session"].status()})


@session_grp.command("redo")
@click.pass_context
@_guard
def session_redo_cmd(ctx: click.Context) -> None:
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
    help_map = {
        "models list": "List available Whisper CTranslate2 models",
        "media probe <path>": "Inspect media duration and streams",
        "media cut <path> --start-ms S --end-ms E -o OUT": "Extract WAV or lossless media segment",
        "transcribe run <audio> [-o out.srt]": "Transcribe audio/video with Whisper + FireRedVAD",
        "project new|open|info|save": "Manage .sesproj project files",
        "pool list|add|remove": "Manage Media Pool assets",
        "timeline info|track-*|clip-*": "Edit multi-track sequence",
        "marker list|add|remove": "Manage sequence markers",
        "subtitle load|list|edit|split|merge|snap|rechunk|replace|case|export": "Edit & export subtitles (-o FILE / --in-place to save)",
        "session status|undo|redo": "Inspect or undo/redo session state",
        "exit / quit": "Exit REPL",
    }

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
            skin.help(help_map)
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
