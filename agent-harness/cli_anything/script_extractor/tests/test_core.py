# -*- coding: utf-8 -*-
"""Unit tests for cli-anything-script-extractor core modules."""
from __future__ import annotations

import math
import os
import struct
import wave

import pytest

from cli_anything.script_extractor.core import project as proj_core
from cli_anything.script_extractor.core import subtitle as sub_core
from cli_anything.script_extractor.core import timeline as tl_core
from cli_anything.script_extractor.core.session import Session
from cli_anything.script_extractor.utils import backend


def _make_wav(path: str, duration_sec: float = 2.0, sample_rate: int = 16000) -> str:
    n_frames = int(duration_sec * sample_rate)
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        frames = bytearray()
        for i in range(n_frames):
            val = int(12000 * math.sin(2.0 * math.pi * 440.0 * i / sample_rate))
            frames.extend(struct.pack("<h", val))
        wf.writeframes(bytes(frames))
    return path


def _make_srt(path: str) -> str:
    with open(path, "w", encoding="utf-8") as f:
        f.write(
            "1\n00:00:00,000 --> 00:00:01,500\nhello world\n\n"
            "2\n00:00:01,600 --> 00:00:03,000\nsecond line\n"
        )
    return path


def test_models_list_headless():
    res = backend.list_models()
    assert "model_dir" in res
    assert isinstance(res["cuda_available"], bool)
    assert isinstance(res["models"], list)


def test_probe_and_cut_wav(tmp_path):
    wav = _make_wav(str(tmp_path / "tone.wav"), duration_sec=2.0)
    info = backend.probe_media(wav)
    assert info["has_audio"] is True
    assert 1950 <= info["duration_ms"] <= 2050

    out_wav = str(tmp_path / "cut.wav")
    cut = backend.cut_media(wav, 250, 1250, out_wav)
    assert os.path.isfile(out_wav)
    assert cut["duration_ms"] == 1000
    cut_info = backend.probe_media(out_wav)
    assert 950 <= cut_info["duration_ms"] <= 1050


def test_probe_missing_file_raises():
    with pytest.raises(FileNotFoundError):
        backend.probe_media("does_not_exist_12345.wav")


def test_cut_invalid_range_raises(tmp_path):
    wav = _make_wav(str(tmp_path / "tone.wav"), duration_sec=1.0)
    with pytest.raises(ValueError):
        backend.cut_media(wav, 800, 400, str(tmp_path / "bad.wav"))


def test_project_new_save_open_and_pool(tmp_path, monkeypatch):
    from src.services import project_service

    monkeypatch.setattr(project_service, "remember_recent", lambda path: None)
    sess = Session()
    proj_file = str(tmp_path / "demo.sesproj")
    wav = _make_wav(str(tmp_path / "clip.wav"), duration_sec=1.5)
    srt = _make_srt(str(tmp_path / "clip.srt"))

    info = proj_core.new_project(sess, name="Demo", output_path=proj_file)
    assert info["name"] == "Demo"
    assert os.path.isfile(proj_file)

    add_res = proj_core.pool_add(sess, [wav, srt, wav])  # duplicate wav ignored
    assert add_res["added_count"] == 2
    assert len(proj_core.pool_list(sess)["items"]) == 2

    proj_core.save_project(sess)
    sess2 = Session()
    opened = proj_core.open_project(sess2, proj_file)
    assert opened["name"] == "Demo"
    assert opened["pool_items"] == 2

    rem = proj_core.pool_remove(sess2, "clip.srt")
    assert rem["removed_count"] == 1
    assert len(proj_core.pool_list(sess2)["items"]) == 1


def test_cli_project_save_registers_project_for_gui(tmp_path, monkeypatch):
    """Dự án do CLI (AI điều khiển) tạo/lưu/mở phải được ghi vào danh sách gần đây để GUI mở tiếp."""
    from src.services import project_service

    seen: list[str] = []
    monkeypatch.setattr(project_service, "remember_recent", lambda path: seen.append(path))

    sess = Session()
    proj_file = str(tmp_path / "ai_demo.sesproj")

    proj_core.new_project(sess, name="AI Demo", output_path=proj_file)
    assert seen and seen[-1] == os.path.abspath(proj_file), seen

    seen.clear()
    proj_core.save_project(sess)          # lưu lại (autosave/one-shot) cũng phải ghi
    assert seen and seen[-1] == os.path.abspath(proj_file), seen

    seen.clear()
    proj_core.open_project(Session(), proj_file)
    assert seen and seen[-1] == os.path.abspath(proj_file), seen


def test_cli_project_unicode_and_spaces_path_registers_recent(tmp_path, monkeypatch):
    """Đường dẫn có dấu tiếng Việt + khoảng trắng: CLI vẫn lưu được và ghi đúng đường dẫn vào recent."""
    from src.services import project_service

    seen: list[str] = []
    monkeypatch.setattr(project_service, "remember_recent", lambda path: seen.append(path))

    folder = tmp_path / "Dự án thử nghiệm (bản 2)"
    proj_file = folder / "dự án của tôi.sesproj"
    sess = Session()
    proj_core.new_project(sess, name="Dự án", output_path=str(proj_file))

    assert os.path.isfile(proj_file)
    assert seen and seen[-1] == os.path.abspath(str(proj_file)), seen
    assert "Dự án thử nghiệm (bản 2)" in seen[-1]


def test_cli_index_exposes_every_command_for_ai(tmp_path):
    """`index --json` phải liệt kê đủ lệnh + tham số để AI dùng CLI mà không cần skill."""
    import json as _json

    from click.testing import CliRunner

    from cli_anything.script_extractor.script_extractor_cli import cli

    result = CliRunner().invoke(cli, ["index", "--json"])
    assert result.exit_code == 0, result.output
    payload = _json.loads(result.output)
    assert payload["tool"] == "cli-anything-script-extractor"

    def flatten(nodes):
        for node in nodes:
            yield node
            yield from flatten(node.get("subcommands") or [])

    by_path = {n["path"]: n for n in flatten(payload["commands"])}
    for required in ("project new", "project open", "project save", "pool add",
                     "marker list", "subtitle export", "timeline export", "index"):
        assert required in by_path, required

    save_flags = [f for p in by_path["project save"]["params"] for f in p.get("flags", [])]
    assert "--output" in save_flags and "-o" in save_flags, save_flags
    assert by_path["project save"]["help"], "thiếu mô tả lệnh"


def test_cli_activity_log_is_compact_capped_and_skips_readonly(tmp_path, monkeypatch):
    """Nhật ký AI: chỉ ghi thao tác thay đổi, tham số tinh gọn, gộp trùng, có trần số dòng."""
    from click.testing import CliRunner

    from cli_anything.script_extractor.script_extractor_cli import cli
    from src.core.sequence import Sequence
    from src.services import ai_activity, project_service

    monkeypatch.setattr(project_service, "remember_recent", lambda path: None)

    project = str(tmp_path / "Dự án (AI)" / "p.sesproj")
    (tmp_path / "Dự án (AI)").mkdir()
    project_service.save_project(project, [], {}, Sequence("Dự án (AI)"))
    srt = tmp_path / "a.srt"
    srt.write_text("1\n00:00:00,000 --> 00:00:01,000\nCâu.\n", encoding="utf-8")

    runner = CliRunner()
    runner.invoke(cli, ["--json", "--project", project, "pool", "add", str(srt)])
    runner.invoke(cli, ["--json", "--project", project, "pool", "add", str(srt)])
    entries = ai_activity.read(project, limit=10)
    assert entries, "không ghi nhật ký cho lệnh thay đổi"
    assert entries[0]["cmd"] == "pool add"
    assert "a.srt" in entries[0]["p"]["paths"]          # list -> "N items: a.srt"
    assert "json" not in entries[0]["p"]                 # bỏ tham số kỹ thuật

    before = len(ai_activity.read(project, limit=100))
    runner.invoke(cli, ["--json", "--project", project, "pool", "list"])   # chỉ đọc
    assert len(ai_activity.read(project, limit=100)) == before, "lệnh chỉ đọc không được ghi"


def test_activity_log_compacts_params_coalesces_and_has_line_cap(tmp_path):
    """Tham số dài bị cắt, thao tác lặp liên tiếp gộp thành 1 dòng có bộ đếm, và chặn trần MAX_LINES."""
    from src.services import ai_activity

    project = str(tmp_path / "p.sesproj")
    (tmp_path / "p.sesproj").write_text("{}", encoding="utf-8")

    compact = ai_activity.compact_params(
        {"json": True, "paths": [str(tmp_path / f"f{i}.wav") for i in range(5)],
         "note": "x" * 300, "empty": "", "flag": False},
        {"note": "khác"},
    )
    assert "json" not in compact and "empty" not in compact and "flag" not in compact
    assert compact["paths"].startswith("5 items: f0.wav")
    assert "…(+" in compact["note"]

    for _ in range(5):
        ai_activity.record(project, "pool add", {"paths": ["a.wav"]})
    entries = ai_activity.read(project, limit=5)
    assert len(entries) == 1 and entries[0]["n"] == 5

    other = str(tmp_path / "q.sesproj")
    (tmp_path / "q.sesproj").write_text("{}", encoding="utf-8")
    for index in range(ai_activity.MAX_LINES + 60):
        ai_activity.record(other, "subtitle edit", {"text": f"câu {index}"})
    assert len(ai_activity.read(other, limit=10_000)) <= ai_activity.MAX_LINES


def test_timeline_tracks_clips_and_markers(tmp_path):
    sess = Session()
    wav = _make_wav(str(tmp_path / "voice.wav"), duration_sec=3.0)

    c_res = tl_core.clip_add(sess, wav, at_ms=0)
    assert c_res["start_ms"] == 0
    assert c_res["audio_track"] == "A1"

    mv = tl_core.clip_move(sess, "0", 500)
    assert mv["start_ms"] == 500

    spd = tl_core.clip_set_speed(sess, "0", 1.5)
    assert spd["speed"] == 1.5

    dis = tl_core.clip_set_disabled(sess, "0", True)
    assert dis["disabled"] is True

    tr = tl_core.clip_trim(sess, "0", "out", 1500)
    assert tr["end_ms"] == 1500

    t2 = tl_core.track_add(sess, "caption")
    assert t2["name"] == "C2"
    foc = tl_core.track_focus_caption(sess, "C2")
    assert foc["active_caption_track"] == "C2"

    m1 = tl_core.marker_add(sess, 200, end_ms=800, name="Intro")
    assert m1["count"] == 1
    m2 = tl_core.marker_remove(sess, 0)
    assert m2["count"] == 0

    with pytest.raises(ValueError):
        tl_core.track_remove(sess, "C1")  # main track cannot be removed
    rm = tl_core.track_remove(sess, "C2")
    assert rm["removed"] == "C2"
    assert rm["active_caption_track"] == "C1"


def test_subtitle_edit_split_merge_snap_replace_export(tmp_path):
    sess = Session()
    srt = _make_srt(str(tmp_path / "test.srt"))
    info = sub_core.load_subtitles(sess, srt)
    assert info["count"] == 2

    sp = sub_core.split_block(sess, 0, 700)
    assert sp["count"] == 3

    ed = sub_core.edit_block(sess, 0, text="Updated", disabled=True, locked=True)
    assert ed["disabled"] is True and ed["locked"] is True

    # Locked block rejects text mutation
    with pytest.raises(ValueError):
        sub_core.edit_block(sess, 0, text="ShouldFail")

    # Unlock then merge (blocks 1 and 2 are both non-empty)
    sub_core.edit_block(sess, 0, locked=False)
    mg = sub_core.merge_blocks(sess, [1, 2])
    assert mg["count"] == 2

    rep = sub_core.replace_text(sess, "line", "segment")
    assert rep["replacements"] == 1

    sn = sub_core.snap_blocks(sess, gap_ms=500)
    assert sn["count"] == 2

    cs = sub_core.transform_case(sess, "upper")
    assert cs["changed_blocks"] >= 1

    out_vtt = str(tmp_path / "out.vtt")
    exp = sub_core.export_subtitles(sess, out_vtt, fmt="vtt")
    assert os.path.isfile(out_vtt) and exp["format"] == "vtt"
    with open(out_vtt, "r", encoding="utf-8") as f:
        assert f.read().startswith("WEBVTT")


def test_session_undo_redo(tmp_path):
    sess = Session()
    srt = _make_srt(str(tmp_path / "u.srt"))
    sub_core.load_subtitles(sess, srt)
    sub_core.delete_blocks(sess, [1])
    assert len(sess.subtitle_blocks) == 1
    assert sess.undo() is True
    assert len(sess.subtitle_blocks) == 2
    assert sess.redo() is True
    assert len(sess.subtitle_blocks) == 1


# ---------------------------------------------------------------------------
# Hồi quy nhóm 1: chọn model, giữ mốc từ JSON, lưu sau khi sửa, state REPL
# ---------------------------------------------------------------------------
_MODELS = {
    "CTranslate2 - Whisper_v3 - small": {"path": os.path.join("m", "Whisper_v3", "small")},
    "CTranslate2 - Whisper_v3 - large-turbo-v3": {"path": os.path.join("m", "Whisper_v3", "large-turbo-v3")},
}


@pytest.mark.parametrize("query", ["large-turbo-v3", "CTranslate2 - Whisper_v3 - large-turbo-v3"])
def test_resolve_model_by_variant_or_label(query):
    label, path = backend.resolve_model(query, _MODELS)
    assert label.endswith("large-turbo-v3")
    assert path == _MODELS[label]["path"]


def test_resolve_model_unknown_fails_loudly():
    with pytest.raises(ValueError, match="small, large-turbo-v3"):
        backend.resolve_model("medium", _MODELS)


def test_resolve_model_auto_prefers_tinyasr_vi():
    mixed = {
        "TinyASR - TinyASR - zh": {"path": os.path.join("m", "TinyASR", "zh")},
        "TinyASR - TinyASR - vi": {"path": os.path.join("m", "TinyASR", "vi")},
    }
    lbl, path = backend.resolve_model("auto", mixed)
    assert lbl == "TinyASR - TinyASR - vi"
    assert path == mixed[lbl]["path"]


def _make_words_json(path: str) -> str:
    import json
    data = [
        {"start": 0.0, "end": 1.0, "text": "hello world",
         "words": [{"start": 0.0, "end": 0.4, "word": "hello"}, {"start": 0.5, "end": 1.0, "word": "world"}]},
        {"start": 1.3, "end": 2.0, "text": "again", "words": [{"start": 1.3, "end": 2.0, "word": "again"}]},
    ]
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f)
    return path


def test_json_words_survive_load_edit_export_and_undo(tmp_path):
    import json
    sess = Session()
    sub_core.load_subtitles(sess, _make_words_json(str(tmp_path / "w.json")))
    assert [w.word for w in sess.subtitle_blocks[0].words] == ["hello", "world"]

    sub_core.snap_blocks(sess, gap_ms=800)
    assert sess.subtitle_blocks[0].end_ms == 1300
    sess.undo()
    assert sess.subtitle_blocks[0].end_ms == 1000 and sess.subtitle_blocks[0].words

    out = str(tmp_path / "out.json")
    sub_core.export_subtitles(sess, out)
    with open(out, encoding="utf-8") as f:
        assert json.load(f)[0]["words"][1]["word"] == "world"


def _invoke(args, obj=None):
    from click.testing import CliRunner
    from cli_anything.script_extractor.script_extractor_cli import cli
    return CliRunner().invoke(cli, args, obj={} if obj is None else obj)


def test_mutation_without_save_warns_and_in_place_writes(tmp_path):
    import json
    srt = _make_srt(str(tmp_path / "in.srt"))
    r = _invoke(["--json", "--subtitle", srt, "subtitle", "snap", "--mode", "out", "--gap-ms", "800"])
    assert r.exit_code == 0 and json.loads(r.output)["saved"] is None

    r = _invoke(["--json", "--subtitle", srt, "subtitle", "snap", "--mode", "out", "--gap-ms", "800", "--in-place"])
    assert r.exit_code == 0
    with open(srt, encoding="utf-8") as f:
        assert "00:00:01,600\nhello world" in f.read()

    r = _invoke(["--json", "--subtitle", srt, "subtitle", "snap", "--in-place", "-o", str(tmp_path / "x.srt")])
    assert r.exit_code == 1


def test_repl_dispatch_keeps_session_between_commands(tmp_path):
    from cli_anything.script_extractor.script_extractor_cli import cli
    obj: dict = {}
    srt = _make_srt(str(tmp_path / "in.srt"))
    for args in (["subtitle", "load", srt], ["subtitle", "delete", "0"]):
        try:
            cli.main(args=["--json", *args], prog_name="t", standalone_mode=False, obj=obj)
        except SystemExit:
            pass
    assert len(obj["session"].subtitle_blocks) == 1


# ---------------------------------------------------------------------------
# subtitle rechunk
# ---------------------------------------------------------------------------
def _make_fragmented_json(path: str) -> str:
    """8 khối 1 từ sát nhau: kịch bản vụn mà rechunk text phải gộp lại."""
    import json
    words = ["this", "is", "a", "very", "short", "test", "of", "rechunk."]
    data = [{"start": i * 0.3, "end": i * 0.3 + 0.25, "text": w,
             "words": [{"start": i * 0.3, "end": i * 0.3 + 0.25, "word": w}]} for i, w in enumerate(words)]
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f)
    return path


def test_rechunk_text_merges_fragments_and_keeps_words(tmp_path):
    sess = Session()
    sub_core.load_subtitles(sess, _make_fragmented_json(str(tmp_path / "f.json")))
    res = sub_core.rechunk(sess, [], "text", max_words=14, max_lines=2, use_punctuation=True)
    assert res["changed"] and res["rebuilt_from"] == 8 and res["count"] < 8
    # Engine viết hoa chữ đầu câu nên so không phân biệt hoa thường: chỉ cần không mất/đảo từ
    assert " ".join(b.text for b in sess.subtitle_blocks).lower().split() == \
        ["this", "is", "a", "very", "short", "test", "of", "rechunk."]
    assert all(b.words for b in sess.subtitle_blocks)
    assert sess.undo() and len(sess.subtitle_blocks) == 8


def test_rechunk_smart_without_audio_fails():
    sess = Session()
    with pytest.raises(ValueError, match="--audio"):
        sub_core.rechunk(sess, [], "smart")


def test_rechunk_cli_saves_and_validates_options(tmp_path):
    import json
    src = _make_fragmented_json(str(tmp_path / "f.json"))
    out = str(tmp_path / "out.json")
    r = _invoke(["--json", "--subtitle", src, "subtitle", "rechunk", "--preset", "youtube", "-o", out])
    assert r.exit_code == 0, r.output
    data = json.loads(r.output)
    assert data["method"] == "text" and data["saved"]["output"] == out
    with open(out, encoding="utf-8") as f:
        assert len(json.load(f)) == data["count"]

    r = _invoke(["--json", "--subtitle", src, "subtitle", "rechunk", "--method", "smart", "--preset", "shorts"])
    assert r.exit_code == 1 and "--preset" in r.output


# ---------------------------------------------------------------------------
# Mốc từng từ theo text sửa tay, clean, In/Out, doctor
# ---------------------------------------------------------------------------
def test_edit_text_keeps_word_timings_in_sync(tmp_path):
    sess = Session()
    sub_core.load_subtitles(sess, _make_words_json(str(tmp_path / "w.json")))
    sess.subtitle_blocks[0].words_source = "mms"
    sub_core.edit_block(sess, 0, text="hello there")  # cùng 2 từ: giữ mốc chính xác & giữ words_source='mms'
    assert [(w.word, w.start) for w in sess.subtitle_blocks[0].words] == [("hello", 0.0), ("there", 0.5)]
    assert sess.subtitle_blocks[0].words_source == "mms"

    sub_core.edit_block(sess, 0, text="hello out there")  # chèn từ mới: nội suy mượt & gắn nhãn 'interpolated'
    assert [w.word for w in sess.subtitle_blocks[0].words] == ["hello", "out", "there"]
    assert sess.subtitle_blocks[0].words[0].start == 0.0 and sess.subtitle_blocks[0].words[2].start == 0.5
    assert sess.subtitle_blocks[0].words_source == "interpolated"

    # Xoá từ đầu với auto_trim=True -> tự co start về mốc của từ kế tiếp; auto_trim=False -> giữ nguyên start
    sub_core.edit_block(sess, 0, text="out there", auto_trim=False)
    assert sess.subtitle_blocks[0].start_ms == 0
    sub_core.replace_text(sess, "again", "once")
    assert sess.subtitle_blocks[1].words[0].word == "once"


def test_clean_removes_fillers_and_hallucinations(tmp_path):
    import json
    data = [
        {"start": 0.0, "end": 1.0, "text": "Um, okay",
         "words": [{"start": 0.0, "end": 0.3, "word": "Um,"}, {"start": 0.4, "end": 1.0, "word": "okay"}]},
        {"start": 1.2, "end": 1.6, "text": "ừm", "words": [{"start": 1.2, "end": 1.6, "word": "ừm"}]},
        {"start": 2.0, "end": 4.0, "text": "no no no no no no"},
        {"start": 5.0, "end": 6.0, "text": "real sentence"},
    ]
    p = tmp_path / "c.json"
    p.write_text(json.dumps(data), encoding="utf-8")
    sess = Session()
    sub_core.load_subtitles(sess, str(p))
    res = sub_core.clean_blocks(sess)
    texts = [b.text for b in sess.subtitle_blocks]
    assert texts == ["okay", "real sentence"]
    assert {d["reason"] for d in res["dropped_blocks"]} == {"filler_only", "hallucination"}
    # Xoá từ đệm "Um," ở đầu câu -> giữ đúng mốc từ còn lại "okay" và tự co start về 0.4s
    assert sess.subtitle_blocks[0].start_ms == 400
    assert sess.subtitle_blocks[0].words == [Word(start=0.4, end=1.0, word="okay")]


def test_transcribe_range_shifts_to_source_time_and_clamps(tmp_path):
    wav = _make_wav(str(tmp_path / "long.wav"), duration_sec=40.0)
    seen = {}

    class FakeService:
        def transcribe_to_chunks(self, path, opts, keep_ms=None):
            seen["keep_ms"] = keep_ms
            return [
                {"start": 10.0, "end": 12.0, "text": "inside", "words": [{"start": 10.0, "end": 12.0, "word": "inside"}]},
                {"start": 9.0, "end": 10.5, "text": "edge"},
            ], 1.0

    chunks, _ = backend._transcribe_range(FakeService(), wav, None, 20_000, 25_000)
    # In 20s với 10s ngữ cảnh: đoạn cắt bắt đầu 10s, lead = 10s -> keep [10s, 15s] trong đoạn
    assert seen["keep_ms"] == [10_000, 15_000]
    assert chunks[0]["start"] == 20.0 and chunks[0]["end"] == 22.0
    assert chunks[0]["words"][0].start == 20.0
    assert chunks[1]["start"] == 20.0  # bị kẹp vào mốc In


def test_transcribe_range_rejects_empty_window(tmp_path):
    wav = _make_wav(str(tmp_path / "s.wav"), duration_sec=2.0)
    with pytest.raises(ValueError, match="In/Out"):
        backend._transcribe_range(object(), wav, None, 5_000, 6_000)


def test_doctor_reports_checks():
    res = backend.doctor()
    names = {c["name"] for c in res["checks"]}
    assert {"ctranslate2", "nvidia_driver", "cublas", "cuda_device", "pyav", "whisper_models"} <= names
    assert res["device"] in ("cpu", "cuda")


# ---------------------------------------------------------------------------
# Thời gian, phạm vi In/Out, kiểu chữ GUI, xuất theo khoảng, marker, timeline export
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("raw, ms", [("80000", 80000), ("80s", 80000), ("1.5s", 1500), ("250ms", 250),
                                     ("1:20", 80000), ("01:20.5", 80500), ("00:01:20,500", 80500)])
def test_time_param_accepts_ms_seconds_and_timecode(raw, ms):
    from cli_anything.script_extractor.script_extractor_cli import TIME
    assert TIME.convert(raw, None, None) == ms


def _make_three_srt(path: str) -> str:
    with open(path, "w", encoding="utf-8") as f:
        f.write("1\n00:00:00,000 --> 00:00:02,000\nHELLO there\n\n"
                "2\n00:00:02,500 --> 00:00:04,000\ndon't stop\n\n"
                "3\n00:00:05,000 --> 00:00:06,000\nlast one\n")
    return path


def test_case_matches_gui_semantics_and_respects_scope(tmp_path):
    sess = Session()
    sub_core.load_subtitles(sess, _make_three_srt(str(tmp_path / "a.srt")))
    scope = sub_core.indices_in_range(sess, 1000, 3000)  # chạm câu 0 và 1, như "In/Out (N câu)" của GUI
    assert scope == {0, 1}
    sub_core.transform_case(sess, "title", target_indices=scope)
    assert [b.text for b in sess.subtitle_blocks] == ["Hello There", "Don't Stop", "last one"]  # không "Don'T"
    sub_core.transform_case(sess, "sentence")
    assert sess.subtitle_blocks[0].text == "Hello there"
    res = sub_core.transform_case(sess, "sentence")
    assert res["changed_blocks"] == 0


def test_export_range_cuts_edges_and_rebases(tmp_path):
    sess = Session()
    sub_core.load_subtitles(sess, _make_three_srt(str(tmp_path / "a.srt")))
    out = str(tmp_path / "part.srt")
    res = sub_core.export_subtitles(sess, out, start_ms=1000, end_ms=5500)
    assert res["exported_blocks"] == 3 and res["rebased"]
    with open(out, encoding="utf-8") as f:
        txt = f.read()
    assert "00:00:00,000 --> 00:00:01,000\nHELLO there" in txt  # cắt mép In, dời gốc về 0
    assert "00:00:04,000 --> 00:00:04,500\nlast one" in txt     # cắt mép Out
    res = sub_core.export_subtitles(sess, out, start_ms=1000, end_ms=5500, rebase=False)
    with open(out, encoding="utf-8") as f:
        assert "00:00:01,000 --> 00:00:02,000" in f.read()
    with pytest.raises(ValueError, match="Không có câu"):
        sub_core.export_subtitles(sess, out, start_ms=4100, end_ms=4900)


def test_export_srt_words_uses_word_timings_and_keep_time(tmp_path):
    from src.core.types import SubtitleBlock, Word

    sess = Session()
    sess.subtitle_blocks = [
        SubtitleBlock.from_seconds(
            0.30, 1.60, "hello, world! again",
            words=[Word(0.35, 0.55, "hello,"), Word(0.90, 1.30, "world!"), Word(1.45, 1.70, "again")],
            words_source="mms",
        ),
        SubtitleBlock.from_seconds(1.20, 1.40, "no word timings"),
    ]
    out_dir = tmp_path / "phụ đề từng từ"
    out = str(out_dir / "Timeline words.srt")
    res = sub_core.export_subtitles(sess, out, fmt="srt_words", start_ms=400, end_ms=1500)
    assert res["format"] == "srt_words"
    assert res["exported_blocks"] == 4
    assert res["word_cues"] == 3 and res["fallback_blocks"] == 1
    assert res["rebased"] is True
    with open(out, encoding="utf-8") as f:
        txt = f.read()
    assert "00:00:00,000 --> 00:00:00,150\nhello," in txt
    assert "00:00:00,800 --> 00:00:01,000\nno word timings" in txt
    assert "00:00:01,050 --> 00:00:01,100\nagain" in txt

    keep = str(out_dir / "words_keep.srt")
    res_keep = sub_core.export_subtitles(sess, keep, fmt="srt_words", start_ms=400, end_ms=1500, rebase=False)
    assert res_keep["rebased"] is False
    with open(keep, encoding="utf-8") as f:
        txt_keep = f.read()
    assert "00:00:00,400 --> 00:00:00,550\nhello," in txt_keep
    assert "00:00:01,450 --> 00:00:01,500\nagain" in txt_keep

    with pytest.raises(ValueError, match="Không có mốc từng từ"):
        sub_core.export_subtitles(sess, out, fmt="srt_words", start_ms=5000, end_ms=6000)


def test_marker_edit_lock_and_range():
    sess = Session()
    tl_core.marker_add(sess, 60_000, end_ms=80_000, name="A")
    tl_core.marker_add(sess, 5_000, name="point")  # sắp theo thời gian -> chỉ số 0
    assert [m["name"] for m in sess.sequence.markers] == ["point", "A"]
    assert tl_core.marker_range(sess, 1) == (60_000, 80_000)
    with pytest.raises(ValueError, match="marker điểm"):
        tl_core.marker_range(sess, 0)
    tl_core.marker_edit(sess, 1, locked=True)
    with pytest.raises(ValueError, match="khoá"):
        tl_core.marker_remove(sess, 1)
    with pytest.raises(ValueError, match="khoá"):
        tl_core.marker_edit(sess, 1, name="B")
    res = tl_core.marker_edit(sess, 1, name="B", locked=False)  # mở khoá + sửa cùng lệnh
    assert res["marker"]["name"] == "B" and "locked" not in res["marker"]


def test_timeline_media_jobs_maps_trim_speed_and_skips_disabled(tmp_path):
    wav = _make_wav(str(tmp_path / "a.wav"), duration_sec=10.0)
    sess = Session()
    tl_core.clip_add(sess, wav, at_ms=1_000)
    clip = sess.sequence.all_clips()[0]
    clip["in_ms"] = 2_000          # clip đã trim mép đầu 2s
    plan = tl_core.timeline_media_jobs(sess, "audio_wav", 3_000, 5_000)
    assert [(j["start_ms"], j["end_ms"]) for j in plan["jobs"]] == [(4_000, 6_000)]  # giờ media
    clip["disabled"] = True
    plan = tl_core.timeline_media_jobs(sess, "audio_wav", 3_000, 5_000)
    assert plan["jobs"] == [] and plan["skipped_disabled"] >= 1
    clip["disabled"] = False
    assert tl_core.timeline_media_jobs(sess, "video_only", 3_000, 5_000)["jobs"] == []  # wav không có video


def test_export_media_modes_and_errors(tmp_path):
    wav = _make_wav(str(tmp_path / "a.wav"), duration_sec=4.0)
    res = backend.export_media(wav, "audio_wav", 1_000, 3_000, str(tmp_path / "o.wav"))
    assert res["duration_ms"] == 2_000 and os.path.getsize(res["output"]) > 1000
    assert backend.probe_media(res["output"])["duration_ms"] == pytest.approx(2_000, abs=60)
    res = backend.export_media(wav, "audio_mp3", 1_000, 3_000, output_dir=str(tmp_path))
    assert res["output"].endswith("_audio_00m01_00s-00m03_00s.mp3") and os.path.isfile(res["output"])
    with pytest.raises(ValueError, match="video"):
        backend.export_media(wav, "video_only", 0, 1_000, str(tmp_path / "v.mp4"))
    with pytest.raises(ValueError, match="ghi đè"):
        backend.export_media(wav, "audio_wav", 0, 1_000, wav)
    with pytest.raises(ValueError, match="In/Out"):
        backend.export_media(wav, "audio_wav", 3_000, 1_000, str(tmp_path / "x.wav"))


def test_cli_lang_region_and_range_conflicts(tmp_path):
    import json
    wav = _make_wav(str(tmp_path / "a.wav"), duration_sec=2.0)
    r = _invoke(["--json", "transcribe", "run", wav, "--lang-region", "bad"])
    assert r.exit_code == 1 and "IN-OUT:LANG" in json.loads(r.output)["error"]
    r = _invoke(["--json", "transcribe", "run", wav, "--lang-region", "0:00-0:01:en", "--in", "0"])
    assert r.exit_code == 1 and "--lang-region" in json.loads(r.output)["error"]
    srt = _make_three_srt(str(tmp_path / "a.srt"))
    r = _invoke(["--json", "--subtitle", srt, "subtitle", "snap", "--marker", "0"])
    assert r.exit_code == 1 and "--project" in json.loads(r.output)["error"]


# ---------------------------------------------------------------------------
# Chọn ngôn ngữ khi nói lẫn (src/services/subtitle_service.py, src/engines/whisper_engine.py)
# ---------------------------------------------------------------------------
from src.core.types import ProcessingOptions, TranscriptionInfo, TranscriptionSegment, WhisperOptions, Word  # noqa: E402
from src.engines.whisper_engine import WhisperEngine  # noqa: E402
from src.processors.chunk_builder import ChunkBuilder  # noqa: E402
from src.services.subtitle_service import SubtitleService  # noqa: E402


@pytest.mark.parametrize("langs, expected", [
    (["vi"], "vi"), (["en", "en"], "en"), (["en", "vi", "en"], "vi"),   # vi + en -> cả file bằng vi
    (["en", "zh"], None), (["vi", "zh"], None), (["vi", "en", "zh"], None), ([], None), ([None], None),
])
def test_pick_single_language(langs, expected):
    assert SubtitleService.pick_single_language(langs) == expected


def test_pack_windows_groups_short_speech_and_splits_long():
    wins = WhisperEngine._pack_windows([(0, 3), (4, 9), (10, 20), (30, 80)], 25.0)
    assert wins[0] == (0, 20)                     # 3 đoạn ngắn liền nhau gom 1 cửa sổ
    assert all(e - s <= 25.0 for s, e in wins)     # đoạn 50s bị cắt
    assert wins[-1][1] == 80


def test_opening_app_does_not_import_faster_whisper():
    """Mở cửa sổ chính không được kéo theo faster_whisper; thư viện chỉ nạp khi nạp model."""
    import subprocess
    import sys
    from pathlib import Path
    root = next(p for p in Path(__file__).resolve().parents if (p / "src" / "engines").is_dir())
    code = "import sys, src.ui.main_window; print('LOADED' if 'faster_whisper' in sys.modules else 'LAZY')"
    r = subprocess.run([sys.executable, "-c", code], cwd=root, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=120, env={**os.environ, "QT_QPA_PLATFORM": "offscreen"})
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip().endswith("LAZY")


def test_lazy_whisper_import_keeps_model_loading_and_reuse(monkeypatch):
    """Import trễ vẫn nạp đúng tham số, dùng lại model cùng cấu hình, và tách model chính với model dò."""
    import faster_whisper
    created = []

    class FakeModel:
        def __init__(self, **kwargs):
            created.append(kwargs)

    monkeypatch.setattr(faster_whisper, "WhisperModel", FakeModel)
    engine = WhisperEngine()
    monkeypatch.setattr(engine, "validate_model_path", lambda p: p)
    monkeypatch.setattr(engine, "configure_hardware_runtime", lambda d, c: ("cpu", "int8"))
    path = "D:/Mô hình/bản thử"
    main = engine.get_model(path, cpu_threads=2)
    probe = engine._get_probe_model(path, "cpu", "int8", 2)
    assert engine.get_model(path, cpu_threads=2) is main
    assert engine._get_probe_model(path, "cpu", "int8", 2) is probe
    assert main is not probe
    expected = dict(model_size_or_path=path, device="cpu", compute_type="int8", device_index=0,
                    local_files_only=True, cpu_threads=2)
    assert created == [expected, expected]

    # Import lỗi khi đổi model: báo lỗi nhưng không làm mất model đang dùng
    import sys
    monkeypatch.setitem(sys.modules, "faster_whisper", None)
    with pytest.raises(ImportError):
        engine.get_model(path + " 2", cpu_threads=2)
    with pytest.raises(ImportError):
        engine._get_probe_model(path + " 2", "cpu", "int8", 2)
    assert engine._model is main and engine._probe_model is probe


@pytest.fixture(autouse=True)
def _isolated_probe_cache(tmp_path, monkeypatch):
    """Cache dò ngôn ngữ của test ghi vào thư mục tạm, không làm bẩn cache/ của app."""
    from src.services import language_probe_cache
    monkeypatch.setattr(language_probe_cache, "cache_dir", lambda _name: str(tmp_path / "probe_cache"))


class _FakeEngine:
    """Engine giả: ghi lại ngôn ngữ mỗi lần transcribe, trả kết quả dò ngôn ngữ cho trước."""

    def __init__(self, probe, regions=None):
        self.probe, self.regions, self.calls, self.region_calls, self.probe_spans = probe, regions or [], [], 0, []

    def probe_languages(self, samples, options, on_progress=None, cancel_event=None, span_sec=None, max_windows=6,
                        should_stop=None):
        self.probe_spans.append(span_sec)
        return self.probe

    def detect_language_regions(self, samples, options, on_progress=None, cancel_event=None):
        self.region_calls += 1
        return self.regions

    def transcribe(self, audio, options, on_progress=None, cancel_event=None):
        self.calls.append(options.language_code)
        n = len(audio) / 16000.0
        seg = TranscriptionSegment(start=0.5, end=n - 0.5, text="xin chào",
                                   words=[Word(0.5, 1.0, " xin"), Word(1.0, n - 0.5, " chào")])
        return [seg], TranscriptionInfo(language=options.language_code or "en", duration=n)


def _run(engine, wav, **opt):
    opt.setdefault("forced_alignment", False)
    svc = SubtitleService(engine=engine, chunk_builder=ChunkBuilder())
    return svc.transcribe_to_chunks(wav, ProcessingOptions(**opt), keep_ms=opt.pop("keep", None))


def test_auto_mode_probes_whole_file_and_uses_vi_for_vi_en_mix(tmp_path):
    wav = _make_wav(str(tmp_path / "a.wav"), duration_sec=6.0)
    eng = _FakeEngine(probe=[(0, 2, "en", 0.95), (2, 4, "vi", 0.9), (4, 6, "en", 0.9)])
    _run(eng, wav)  # language_code=None = "Tự động nhận diện"
    assert eng.calls == ["vi"] and eng.region_calls == 0  # không còn giải mã cả file bằng 'en'


def test_auto_mode_single_language_gets_explicit_code(tmp_path):
    wav = _make_wav(str(tmp_path / "a.wav"), duration_sec=4.0)
    eng = _FakeEngine(probe=[(0, 2, "en", 0.9), (2, 4, "en", 0.4)])  # cửa sổ xác suất thấp bị bỏ
    _run(eng, wav)
    assert eng.calls == ["en"]


def test_auto_mode_other_mix_falls_back_to_regions(tmp_path):
    wav = _make_wav(str(tmp_path / "a.wav"), duration_sec=6.0)
    eng = _FakeEngine(probe=[(0, 3, "en", 0.9), (3, 6, "zh", 0.9)], regions=[(0, 3000, "en"), (3000, 6000, "zh")])
    _run(eng, wav)
    assert eng.region_calls == 1 and eng.calls == ["en", "zh"]


def test_auto_mode_unknown_keeps_old_behaviour(tmp_path):
    wav = _make_wav(str(tmp_path / "a.wav"), duration_sec=3.0)
    eng = _FakeEngine(probe=[])
    _run(eng, wav)
    assert eng.calls == [None]


def test_auto_vad_skips_slow_region_pass_when_probe_finds_vi(tmp_path):
    wav = _make_wav(str(tmp_path / "a.wav"), duration_sec=6.0)
    eng = _FakeEngine(probe=[(0, 3, "en", 0.9), (3, 6, "vi", 0.9)], regions=[(0, 3000, "en"), (3000, 6000, "vi")])
    _run(eng, wav, auto_vad_language=True)
    assert eng.calls == ["vi"] and eng.region_calls == 0


def test_auto_vad_still_scans_regions_when_probe_sees_only_en(tmp_path):
    wav = _make_wav(str(tmp_path / "a.wav"), duration_sec=6.0)
    eng = _FakeEngine(probe=[(0, 6, "en", 0.9)], regions=[(0, 3000, "en"), (3000, 6000, "vi")])
    _run(eng, wav, auto_vad_language=True)
    assert eng.region_calls == 1 and eng.calls == ["vi"]  # vùng vi+en gộp về vi sau khi dò kỹ


def test_in_out_keep_probes_only_the_kept_span(tmp_path):
    wav = _make_wav(str(tmp_path / "a.wav"), duration_sec=30.0)
    eng = _FakeEngine(probe=[(10, 20, "vi", 0.9)])
    svc = SubtitleService(engine=eng, chunk_builder=ChunkBuilder())
    svc.transcribe_to_chunks(wav, ProcessingOptions(forced_alignment=False), keep_ms=[10_000, 20_000])
    assert eng.probe_spans == [(10.0, 20.0)] and eng.calls[0] == "vi"


def test_regions_are_padded_and_trimmed_to_span(tmp_path):
    wav = _make_wav(str(tmp_path / "a.wav"), duration_sec=10.0)
    seen = []

    class Eng(_FakeEngine):
        def transcribe(self, audio, options, on_progress=None, cancel_event=None):
            seen.append(round(len(audio) / 16000.0, 2))
            # Chữ "cut" ở 0.2s của lát cắt rộng = trước mép vùng -> phải bị bỏ; "in" nằm trong vùng
            seg = TranscriptionSegment(start=0.2, end=3.0, text="cut in",
                                       words=[Word(0.2, 0.6, " cut"), Word(2.0, 3.0, " in")])
            return [seg], TranscriptionInfo(language=options.language_code, duration=len(audio) / 16000.0)

    svc = SubtitleService(engine=Eng(probe=[]), chunk_builder=ChunkBuilder())
    chunks, _ = svc.transcribe_to_chunks(wav, ProcessingOptions(forced_alignment=False), regions=[(4000, 7000, "vi")])
    # _language_spans phủ kín file: [0-4s theo clip] [4-7s vi] [7-10s theo clip]; vùng vi cắt rộng ±1.5s
    assert seen[1] == pytest.approx(3.0 + 2 * 1.5)
    # Ở vùng 2 và 3, "cut" rơi vào phần đệm (trước mép vùng) nên bị bỏ; chỉ vùng đầu (bắt đầu từ 0) còn "cut"
    words = [w for c in chunks for w in (c.get("words") or [])]
    cut_times = [w.start if hasattr(w, "start") else w["start"] for w in words
                 if (w.word if hasattr(w, "word") else w["word"]).strip() == "cut"]
    assert cut_times == [pytest.approx(0.2)]


@pytest.mark.parametrize("detected, stop", [
    ([(0, 25, "vi", 0.95)], False),                                     # 1 cửa sổ chưa đủ
    ([(0, 25, "vi", 0.95), (50, 75, "vi", 0.99)], True),               # 2 cửa sổ vi -> dừng
    ([(0, 25, "en", 0.95), (50, 75, "vi", 0.9), (75, 99, "vi", 0.9)], True),  # vi+en -> vi, đủ 2 vi
    ([(0, 25, "en", 0.99), (50, 75, "en", 0.99), (75, 99, "en", 0.99)], False),  # chỉ en: dò hết
    ([(0, 25, "vi", 0.95), (50, 75, "vi", 0.9), (75, 99, "zh", 0.9)], False),    # có zh: không chắc
    ([(0, 25, "vi", 0.95), (50, 75, "vi", 0.6)], False),              # cửa sổ xác suất thấp không tính
])
def test_probe_should_stop(detected, stop):
    assert SubtitleService.probe_should_stop(detected) is stop


def test_spread_order_covers_middle_and_ends_first():
    wins = [(i, i + 1) for i in range(6)]
    assert WhisperEngine._spread_order(wins)[:3] == [(3, 4), (0, 1), (5, 6)]
    assert sorted(WhisperEngine._spread_order(wins)) == wins


def test_whole_file_probe_is_cached_per_file(tmp_path):
    wav = _make_wav(str(tmp_path / "a.wav"), duration_sec=4.0)
    eng = _FakeEngine(probe=[(0, 2, "vi", 0.9), (2, 4, "vi", 0.9)])
    svc = SubtitleService(engine=eng, chunk_builder=ChunkBuilder())
    svc.transcribe_to_chunks(wav, ProcessingOptions(model_size="m/large"))
    svc.transcribe_to_chunks(wav, ProcessingOptions(model_size="m/large"))
    assert len(eng.probe_spans) == 1 and eng.calls == ["vi", "vi"]   # lần 2 dùng cache
    svc.transcribe_to_chunks(wav, ProcessingOptions(model_size="m/small"))
    assert len(eng.probe_spans) == 2                                  # đổi model -> dò lại
    _make_wav(wav, duration_sec=5.0)                                  # tệp đổi -> dò lại
    svc.transcribe_to_chunks(wav, ProcessingOptions(model_size="m/large"))
    assert len(eng.probe_spans) == 3


def test_in_out_probe_is_not_cached(tmp_path):
    wav = _make_wav(str(tmp_path / "a.wav"), duration_sec=30.0)
    eng = _FakeEngine(probe=[(10, 20, "vi", 0.9)])
    svc = SubtitleService(engine=eng, chunk_builder=ChunkBuilder())
    for _ in range(2):
        svc.transcribe_to_chunks(wav, ProcessingOptions(), keep_ms=[10_000, 20_000])
    assert len(eng.probe_spans) == 2


def test_find_probe_model_uses_small_sibling_only_when_present(tmp_path):
    fam = tmp_path / "Whisper_v3"
    for name in ("large-turbo-v3", "small"):
        (fam / name).mkdir(parents=True)
        (fam / name / "model.bin").write_bytes(b"x")
    assert WhisperEngine.find_probe_model(str(fam / "large-turbo-v3")) == str(fam / "small")
    assert WhisperEngine.find_probe_model(str(fam / "small")) is None   # chính nó là small -> dùng model chính
    (fam / "small" / "model.bin").unlink()
    assert WhisperEngine.find_probe_model(str(fam / "large-turbo-v3")) is None  # thiếu model.bin -> không dùng
    assert WhisperEngine.find_probe_model("") is None


def test_sustained_english_triggers_regions_and_prevents_overlap_and_prompt_bleed(tmp_path):
    """Cụm tiếng Anh dài (>=3.5s) xen trong 'vi' phải tách vùng, tắt prompt dấu câu và không đè giờ sang vùng sau."""
    wav = _make_wav(str(tmp_path / "tiếng việt dài.wav"), duration_sec=10.0)
    seen_punct = []

    class _RegEngine(_FakeEngine):
        def transcribe(self, audio, options, on_progress=None, cancel_event=None):
            seen_punct.append((options.language_code, bool(options.whisper.punctuation_enhanced)))
            n = len(audio) / 16000.0
            self.calls.append(options.language_code)
            # Tạo câu kéo dài chạm mép cuối để kiểm tra cơ chế kẹp giờ giữa 2 vùng kế tiếp
            seg = TranscriptionSegment(
                start=0.1, end=max(0.5, n), text=f"câu {options.language_code}",
                words=[Word(0.1, 0.4, f"câu"), Word(0.4, max(0.5, n - 0.1), options.language_code or "vi")],
            )
            return [seg], TranscriptionInfo(language=options.language_code or "vi", duration=n)

    # Cụm EN kéo dài 4.2s (>=3.5s, 4 cửa sổ liên tiếp) xen trong VI
    probe_wins = [
        (0.0, 1.4, "vi", 0.95), (1.0, 2.4, "vi", 0.94),
        (3.0, 4.4, "en", 0.93), (3.5, 4.9, "en", 0.96), (4.0, 5.4, "en", 0.95), (5.8, 7.2, "en", 0.92),
        (7.5, 8.9, "vi", 0.96),
    ]
    regs = [(0, 3500, "vi"), (3500, 7700, "en"), (7700, 10000, "vi")]
    eng = _RegEngine(probe=probe_wins, regions=regs)
    chunks, _dur = _run(eng, wav, auto_vad_language=True)

    assert eng.region_calls == 1
    assert eng.calls == ["vi", "en", "vi"]
    assert all(punct is False for _lg, punct in seen_punct)
    for i in range(len(chunks) - 1):
        assert chunks[i]["end"] <= chunks[i + 1]["start"] + 1e-6



def _whisper_kwargs(**whisper):
    return WhisperEngine._build_whisper_kwargs(ProcessingOptions(whisper=WhisperOptions(**whisper)))


def test_prompt_reset_is_reachable_with_condition_on_previous_text():
    """Lỗi file 34 phút: thử lại tới 0.4 mà ngưỡng reset 0.5 -> 1 cửa sổ lặp kéo lặp tới hết file."""
    kw = _whisper_kwargs(condition_on_previous_text=True, temperature_fallback=True)
    assert max(kw["temperature"]) > kw["prompt_reset_on_temperature"]  # faster-whisper reset khi temp > ngưỡng
    assert kw["temperature"][0] == 0.0
    kw = _whisper_kwargs(condition_on_previous_text=True, temperature_fallback=True, prompt_reset_on_temperature=5.0)
    assert max(kw["temperature"]) > kw["prompt_reset_on_temperature"]  # ngưỡng cấu hình sai vẫn được hạ xuống
    kw = _whisper_kwargs(temperature_fallback=False, temperature=0.0)
    assert kw["temperature"] == 0.0


# ---------------------------------------------------------------------------
# VAD chỉ góp ý: không tự xóa chữ / bỏ audio khi không có bằng chứng thứ 2
# ---------------------------------------------------------------------------
class _Env:
    """Envelope giả: 10ms/khung, sàn nhiễu 1.0; loud = các khoảng (giây) có năng lượng 5.0."""

    def __init__(self, dur, loud=()):
        import numpy as np
        self.hop_sec, self.noise_floor = 0.01, 1.0
        self.rms = np.ones(int(dur / 0.01))
        for s, e in loud:
            self.rms[int(s / 0.01):int(e / 0.01)] = 5.0


def _seg(t1, t2, text, ns=None, lp=None):
    return TranscriptionSegment(start=t1, end=t2, text=text, words=[Word(t1, t2, w) for w in text.split()][:1] or None,
                                no_speech_prob=ns, avg_logprob=lp)


def test_vad_postfilter_keeps_confident_audible_words_vad_missed():
    vad = [(0.0, 5.0)]  # VAD chỉ thấy lời ở 0-5s
    env = _Env(20, loud=[(0, 5), (10, 11)])
    real = _seg(10.0, 11.0, "Được", ns=0.0, lp=-0.4)          # có tiếng, Whisper chắc chắn -> giữ
    silent = _seg(15.0, 16.0, "Đi", ns=0.0, lp=-0.4)           # im lặng thật về năng lượng -> xóa
    unsure = _seg(10.0, 11.0, "abc", ns=0.9, lp=-0.4)          # Whisper tự cho là im lặng -> xóa
    loop = _seg(10.0, 11.0, "no no no no no no", ns=0.0, lp=-0.2)  # lặp vòng -> xóa
    kept = WhisperEngine._filter_segments_by_vad([real, silent, unsure, loop], vad, "vi", envelope=env)
    assert [s.text for s in kept] == ["Được"]


def test_vad_postfilter_without_evidence_keeps_old_behaviour():
    kept = WhisperEngine._filter_segments_by_vad([_seg(10.0, 11.0, "x")], [(0.0, 5.0)], "vi", envelope=None)
    assert kept == []  # không có độ tự tin lẫn năng lượng: VAD quyết như cũ


# ---------------------------------------------------------------------------
# Xuất phụ đề theo mốc (Timeline > Xuất): gốc 0 / giữ giờ timeline / khớp keyframe video
# ---------------------------------------------------------------------------
from src.core.types import SubtitleBlock  # noqa: E402
from src.services.subtitle_document_service import SubtitleDocumentService  # noqa: E402


def _blocks3():
    return [SubtitleBlock.from_seconds(10.0, 12.0, "một"), SubtitleBlock.from_seconds(12.5, 14.0, "hai"),
            SubtitleBlock.from_seconds(20.0, 21.0, "ba")]


def test_export_chunks_range_rebase_and_keep_time():
    bl = _blocks3()
    zero = SubtitleDocumentService.export_chunks(bl, 11_000, 15_000, origin_ms=11_000)
    assert [(c["start"], c["end"], c["text"]) for c in zero] == [(0.0, 1.0, "một"), (1.5, 3.0, "hai")]
    keep = SubtitleDocumentService.export_chunks(bl, 11_000, 15_000, origin_ms=None)
    assert keep[0]["start"] == 11.0 and keep[1]["end"] == 14.0
    # Video bắt đầu ở keyframe 10.4s (sớm hơn In 11s): phụ đề phải lệch theo, câu đầu ở 0.6s chứ không phải 0
    kf = SubtitleDocumentService.export_chunks(bl, 11_000, 15_000, origin_ms=10_400)
    assert kf[0]["start"] == pytest.approx(0.6)


def test_export_chunks_selection_and_disabled():
    bl = _blocks3()
    bl[1].disabled = True
    sel = SubtitleDocumentService.export_chunks(bl, block_indices={1, 2}, origin_ms=20_000)
    assert [(c["start"], c["text"]) for c in sel] == [(0.0, "ba")]   # khối tắt bị bỏ


def _make_gop_video(path: str, seconds: int = 4, fps: int = 10) -> str:
    import av
    import numpy as np
    with av.open(path, "w") as ct:
        st = ct.add_stream("mpeg4", rate=fps)
        st.width, st.height, st.pix_fmt = 64, 48, "yuv420p"
        st.codec_context.gop_size = fps  # keyframe mỗi 1 giây
        for i in range(seconds * fps):
            frame = av.VideoFrame.from_ndarray(np.full((48, 64, 3), i % 255, dtype=np.uint8), format="rgb24")
            for pkt in st.encode(frame):
                ct.mux(pkt)
        for pkt in st.encode():
            ct.mux(pkt)
    return path


def test_lossless_cut_reports_keyframe_anchor(tmp_path):
    from src.audio import media_io
    src = _make_gop_video(str(tmp_path / "g.mp4"))
    info: dict = {}
    ok, out = media_io.lossless_cut_media(src, 1500, 3000, str(tmp_path / "cut.mp4"), stream_mode="video_only", info=info)
    assert ok, out
    assert info["anchor_ms"] <= 1500 and 1500 - info["anchor_ms"] <= 1000   # keyframe trước điểm In, cách < 1 GOP
    ok, _ = media_io.lossless_cut_media(src, 1500, 3000, str(tmp_path / "cut2.mp4"), stream_mode="video_only")
    assert ok   # gọi kiểu cũ (không info) vẫn chạy


def test_lossless_cut_av1_falls_back_to_encoder_stream(tmp_path):
    """AV1: codec context là decoder libdav1d nên add_stream_from_template lỗi; phải fallback av1 và copy được."""
    import av
    import numpy as np
    from src.audio import media_io

    src = str(tmp_path / "av1.mp4")
    with av.open(src, "w") as ct:
        st = ct.add_stream("av1", rate=10)
        st.width, st.height, st.pix_fmt = 128, 96, "yuv420p"
        st.codec_context.gop_size = 10
        for i in range(40):
            frame = av.VideoFrame.from_ndarray(np.full((96, 128, 3), i % 255, dtype=np.uint8), format="rgb24")
            for pkt in st.encode(frame):
                ct.mux(pkt)
        for pkt in st.encode():
            ct.mux(pkt)
    with av.open(src) as ct:
        assert ct.streams.video[0].codec_context.name in ("libdav1d", "dav1d")

    info: dict = {}
    out = str(tmp_path / "cut.mp4")
    ok, res = media_io.lossless_cut_media(src, 1500, 3000, out, stream_mode="video_only", info=info)
    assert ok, res
    assert os.path.isfile(out) and os.path.getsize(out) > 0
    assert info["anchor_ms"] <= 1500
    with av.open(out) as ct:
        assert ct.streams.video and not ct.streams.audio
        vs = ct.streams.video[0]
        dur_ms = float(vs.duration * vs.time_base) * 1000.0
        assert sum(1 for _ in ct.decode(video=0)) > 0
    # Bắt đầu từ keyframe 1s và kết thúc ở Out 3s => đoạn xuất dài ~2s.
    assert 1800 <= dur_ms <= 2300


def test_condition_prev_is_blocked_without_temperature_fallback():
    """Tắt dự phòng nhiệt độ + nhớ ngữ cảnh = ngữ cảnh lặp không bao giờ xóa -> engine phải tắt nhớ ngữ cảnh."""
    kw = _whisper_kwargs(condition_on_previous_text=True, temperature_fallback=False, temperature=0.0)
    assert kw["condition_on_previous_text"] is False
    kw = _whisper_kwargs(condition_on_previous_text=True, temperature_fallback=True)
    assert kw["condition_on_previous_text"] is True


def test_gui_constraint_locks_condition_prev_without_fallback():
    from src.core.config_rules import WhisperConstraintEngine as WhisperConfigRules
    args = dict(device_label="CPU", is_cuda_available=False, break_mode_label="Ngắt tự nhiên", checked_formats=["srt"],
                is_vad_active=False, is_without_ts_checked=False)
    assert WhisperConfigRules.evaluate_full_constraints(is_temp_fallback_active=False, **args).condition_prev_enabled is False
    assert WhisperConfigRules.evaluate_full_constraints(is_temp_fallback_active=True, **args).condition_prev_enabled is True


# ---------------------------------------------------------------------------
# src.services.timeline_mapping: 1 công thức quy đổi giờ dùng chung cho GUI và CLI
# ---------------------------------------------------------------------------
from src.services import timeline_mapping as tmap  # noqa: E402


def _clip(start=10_000, end=30_000, in_ms=5_000, speed=None, path="a.wav"):
    c = {"path": path, "start_ms": start, "end_ms": end, "in_ms": in_ms}
    if speed is not None:
        c["speed"] = speed
    return c


def test_time_conversion_roundtrip_with_trim_and_speed():
    c = _clip(speed=2.0)
    assert tmap.timeline_to_media_ms(c, 12_000) == 5_000 + 4_000          # in_ms + (t - start) * speed
    assert tmap.media_to_timeline_ms(c, 9_000) == pytest.approx(12_000)    # chiều ngược lại


def test_language_region_written_and_read_back_on_trimmed_clip():
    """Lỗi cũ: ghi vùng thiếu in_ms nhưng đọc lại có trừ in_ms -> lệch đúng bằng đoạn đã trim."""
    c = _clip()  # clip trim 5s đầu, đặt ở 10s trên timeline
    s, e = tmap.timeline_to_media_ms(c, 12_000), tmap.timeline_to_media_ms(c, 15_000)
    jobs = tmap.language_region_jobs(c, [(s, e, "vi")])
    assert [(j["g1"], j["g2"], j["lang"]) for j in jobs] == [(12_000, 15_000, "vi")]


def test_in_out_jobs_and_context_window():
    clips = [_clip(), _clip(start=40_000, end=50_000, in_ms=0, path="b.wav"), dict(_clip(path="c.wav"), disabled=True)]
    jobs = tmap.in_out_region_jobs(clips, 20_000, 45_000)
    assert [(j["path"], j["s"], j["e"], j["g1"], j["g2"]) for j in jobs] == [
        ("a.wav", 15_000, 25_000, 20_000, 30_000), ("b.wav", 0, 5_000, 40_000, 45_000)]
    assert tmap.context_window(50_000, 60_000, 600_000) == (40_000, 70_000)
    assert tmap.context_window(3_000, 8_000, 600_000) == (0, 25_000)      # sát đầu: bù sang phải
    j = dict(jobs[0], lead=10_000)
    assert tmap.region_result_to_timeline(j, 12_000, 99_000) == (22_000, 30_000)  # kẹp trong vùng


def test_media_export_jobs_dedups_linked_clips_and_maps_trim():
    v = dict(_clip(), has_video=True)
    a = dict(_clip())  # A1 liên kết cùng media, cùng đoạn
    jobs, skipped, speed = tmap.media_export_jobs([v, a, dict(_clip(path="x"), disabled=True)], "media_copy",
                                                  12_000, 20_000, lambda p: p, lambda p: {"has_video": True, "has_audio": True})
    assert len(jobs) == 1 and skipped == 1 and speed is False
    assert (jobs[0]["s"], jobs[0]["e"], jobs[0]["g1"]) == (7_000, 15_000, 12_000)


def test_segmenters_share_one_lexicon():
    from src.processors import acoustic_aligner, chunk_builder, lexicon
    assert chunk_builder.NO_BREAK_AFTER is lexicon.NO_BREAK_WORDS is acoustic_aligner.NO_BREAK_WORDS
    assert chunk_builder.VALID_STANDALONE_WORDS is lexicon.VALID_STANDALONE_WORDS
    assert {"as", "very", "because", "mỗi", "cái"} <= lexicon.NO_BREAK_WORDS


def test_remove_fillers_is_shared_and_non_mutating():
    b = SubtitleBlock(start="00:00:00,000", end="00:00:01,000", text="Um, okay",
                      words=[Word(0.0, 0.3, "Um,"), Word(0.4, 1.0, "okay")])
    out, removed, dropped = SubtitleDocumentService.remove_fillers([b, SubtitleBlock.from_seconds(1, 2, "ừm")])
    assert [x.text for x in out] == ["okay"] and removed == 2 and dropped == [1]
    assert b.text == "Um, okay" and len(b.words) == 2        # khối gốc giữ nguyên cho Undo
    assert out[0].start_ms == 400
    assert out[0].words == [Word(0.4, 1.0, "okay")]          # giữ đúng mốc từ còn lại và tự co start


def test_snap_modes_out_in_center():
    def _make_sess():
        s = Session()
        s.subtitle_blocks = [
            SubtitleBlock.from_seconds(0.0, 1.0, "Câu một"),
            SubtitleBlock.from_seconds(1.4, 2.4, "Câu hai"),
        ]
        return s

    s_out = _make_sess()
    r_out = sub_core.snap_blocks(s_out, gap_ms=800, mode="out")
    assert r_out["snapped_count"] == 1 and r_out["mode"] == "out"
    assert s_out.subtitle_blocks[0].end_ms == 1400 and s_out.subtitle_blocks[1].start_ms == 1400

    s_in = _make_sess()
    r_in = sub_core.snap_blocks(s_in, gap_ms=800, mode="in")
    assert r_in["snapped_count"] == 1 and r_in["mode"] == "in"
    assert s_in.subtitle_blocks[0].end_ms == 1000 and s_in.subtitle_blocks[1].start_ms == 1000

    s_mid = _make_sess()
    r_mid = sub_core.snap_blocks(s_mid, gap_ms=800, mode="center")
    assert r_mid["snapped_count"] == 1 and r_mid["mode"] == "center"
    assert s_mid.subtitle_blocks[0].end_ms == 1200 and s_mid.subtitle_blocks[1].start_ms == 1200


def test_export_txt_with_metadata_and_without(tmp_path):
    wav = _make_wav(str(tmp_path / "demo.wav"), duration_sec=2.0)
    sess = Session()
    proj_core.new_project(sess, name="Demo")
    tl_core.clip_add(sess, wav, at_ms=0)
    sess.subtitle_blocks = [
        SubtitleBlock.from_seconds(0.0, 1.0, "Xin chào"),
        SubtitleBlock.from_seconds(1.0, 2.0, "Thế giới"),
    ]
    clean_txt = str(tmp_path / "clean.txt")
    sub_core.export_subtitles(sess, clean_txt, fmt="txt", include_metadata=False)
    clean_body = open(clean_txt, encoding="utf-8").read()
    assert "Path:" not in clean_body and "Xin chào" in clean_body

    meta_txt = str(tmp_path / "meta.txt")
    sub_core.export_subtitles(sess, meta_txt, fmt="txt", include_metadata=True)
    meta_body = open(meta_txt, encoding="utf-8").read()
    assert "Audio demo.wav" in meta_body and "Path:" in meta_body and "Createdate:" in meta_body
    assert "Size:" in meta_body and "Length:" in meta_body and "Xin chào" in meta_body

    # Không có media nguồn: vẫn xuất nội dung sạch, không lỗi
    sess_no_media = Session()
    sess_no_media.subtitle_blocks = [SubtitleBlock.from_seconds(0.0, 1.0, "Chỉ chữ")]
    fallback_txt = str(tmp_path / "fallback.txt")
    sub_core.export_subtitles(sess_no_media, fallback_txt, fmt="txt", include_metadata=True)
    fb_body = open(fallback_txt, encoding="utf-8").read()
    assert "Path:" not in fb_body and "Chỉ chữ" in fb_body


def test_transcribe_offsets_and_cli_flags():
    from click.testing import CliRunner
    from cli_anything.script_extractor.script_extractor_cli import cli
    from src.core.types import ProcessingOptions

    assert ProcessingOptions().timestamp_offset_end == 2.0
    runner = CliRunner()
    res = runner.invoke(cli, ["transcribe", "run", "--help"])
    assert res.exit_code == 0
    assert "--offset-start-ms" in res.output and "--offset-end-ms" in res.output
    res_snap = runner.invoke(cli, ["subtitle", "snap", "--help"])
    assert res_snap.exit_code == 0 and "--mode" in res_snap.output
    res_exp = runner.invoke(cli, ["subtitle", "export", "--help"])
    assert res_exp.exit_code == 0 and "--metadata" in res_exp.output
    assert "srt_words" in res_exp.output
    assert "--no-forced-align" in res.output and "--prompt" in res.output


def test_cli_split_merge_block_edit_options_and_words_source_json(tmp_path):
    import json

    src = tmp_path / "mms.json"
    src.write_text(json.dumps([
        {
            "start": 1.0, "end": 3.6, "text": "Vâng, hôm nay đi",
            "words_source": "mms",
            "words": [
                {"start": 1.0, "end": 1.4, "word": "Vâng,"},
                {"start": 2.2, "end": 2.6, "word": "hôm"},
                {"start": 2.65, "end": 3.0, "word": "nay"},
                {"start": 3.1, "end": 3.6, "word": "đi"},
            ],
        }
    ], ensure_ascii=False), encoding="utf-8")

    out_split = str(tmp_path / "split.json")
    r = _invoke([
        "--json", "--subtitle", str(src), "subtitle", "split", "0",
        "--at-ms", "1650", "--align-target", "right", "--offset-start-ms", "-50", "--no-capitalize", "--no-snap-gap",
        "-o", out_split,
    ])
    assert r.exit_code == 0, r.output
    data = json.loads(r.output)
    assert data["count"] == 2
    assert data["blocks"][0]["end_ms"] == 1650
    assert data["blocks"][1]["start_ms"] == 2150
    assert data["blocks"][1]["text"].startswith("hôm")
    assert data["blocks"][1]["words_source"] == "mms"

    # Kiểm tra JSON xuất ra giữ nguyên words_source='mms'
    saved = json.loads(open(out_split, encoding="utf-8").read())
    assert saved[1]["words_source"] == "mms"

    # Gộp lại bằng --timing-mode tight_mms & --no-lowercase
    out_merge = str(tmp_path / "merged.json")
    r2 = _invoke([
        "--json", "--subtitle", out_split, "subtitle", "merge", "0", "1",
        "--timing-mode", "tight_mms", "--no-lowercase", "-o", out_merge,
    ])
    assert r2.exit_code == 0, r2.output
    mdata = json.loads(r2.output)
    assert mdata["count"] == 1
    assert mdata["block"]["start_ms"] == 1000 and mdata["block"]["end_ms"] == 3600

    # Cắt theo ký tự (--at-char)
    r3 = _invoke(["--json", "--subtitle", str(src), "subtitle", "split", "0", "--at-char", "6"])
    assert r3.exit_code == 0, r3.output
    assert json.loads(r3.output)["count"] == 2


def test_cli_subtitle_align_and_rechunk_extended_options(tmp_path, monkeypatch):
    import json
    from unittest.mock import patch
    import numpy as np
    from src.audio import media_io
    from src.services import word_timing_store

    wav = _make_wav(str(tmp_path / "sample.wav"), duration_sec=5.0)
    monkeypatch.setattr(word_timing_store, "cache_dir", lambda name: str(tmp_path / "cache" / name))

    src = tmp_path / "interp.json"
    src.write_text(json.dumps([
        {"start": 0.5, "end": 1.8, "text": "Khối một", "words_source": "mms",
         "words": [{"start": 0.5, "end": 1.1, "word": "Khối"}, {"start": 1.2, "end": 1.8, "word": "một"}]},
        {"start": 2.0, "end": 3.5, "text": "Hôm nay\nrất đẹp", "words_source": "interpolated",
         "words": [
             {"start": 2.0, "end": 2.3, "word": "Hôm"},
             {"start": 2.3, "end": 2.7, "word": "nay"},
             {"start": 2.7, "end": 3.1, "word": "rất"},
             {"start": 3.1, "end": 3.5, "word": "đẹp"},
         ]},
    ], ensure_ascii=False), encoding="utf-8")

    class _FakeAligner:
        def __init__(self, *_a, **_kw):
            pass

        @staticmethod
        def is_available(_root):
            return True

        @staticmethod
        def default_model_dir(root):
            return os.path.join(root, "aligner", "mms_fa")

        def align_blocks(self, _audio, subset):
            b = subset[0]
            return [
                SubtitleBlock.from_seconds(
                    1.60, 2.90, b.text,
                    words=[
                        Word(1.60, 1.90, "Hôm"),
                        Word(1.95, 2.25, "nay"),
                        Word(2.30, 2.60, "rất"),
                        Word(2.65, 2.90, "đẹp"),
                    ],
                    source=b.source,
                    words_source="mms",
                )
            ]

    out_aligned = str(tmp_path / "aligned.json")
    samples = np.zeros(16000 * 5, dtype=np.int16)
    with patch.object(media_io, "decode_pcm16_range", return_value=samples), \
         patch("src.engines.ctc_aligner.CTCForcedAligner", _FakeAligner):
        r = _invoke([
            "--json", "--subtitle", str(src), "subtitle", "align",
            "--audio", wav, "--index", "1", "-o", out_aligned,
        ])
    assert r.exit_code == 0, r.output
    data = json.loads(r.output)
    assert data["aligned_count"] == 1 and data["changed"] is True
    saved = json.loads(open(out_aligned, encoding="utf-8").read())
    assert saved[1]["text"] == "Hôm nay\nrất đẹp"
    assert saved[1]["words_source"] == "mms"

    # Kiểm tra subtitle info báo đúng số lượng mms/interpolated
    r_info = _invoke(["--json", "--subtitle", out_aligned, "subtitle", "info"])
    assert r_info.exit_code == 0
    info = json.loads(r_info.output)
    assert info["mms_blocks"] == 2 and info["interpolated_blocks"] == 0

    # Kiểm tra rechunk text kèm --offset-start-ms & --auto-snap
    out_rc = str(tmp_path / "rc.json")
    r_rc = _invoke([
        "--json", "--subtitle", out_aligned, "subtitle", "rechunk",
        "--method", "text", "--max-words", "10", "--offset-end-ms", "50", "--auto-snap", "--snap-mode", "out",
        "-o", out_rc,
    ])
    assert r_rc.exit_code == 0, r_rc.output


def test_cli_marker_merge_move_lane_batch_remove_and_settings(tmp_path):
    import json

    proj = str(tmp_path / "mk.sesproj")
    assert _invoke(["--json", "project", "new", "--name", "MK", "-o", proj]).exit_code == 0
    assert _invoke(["--json", "--project", proj, "marker", "add", "--in", "1s", "--name", "A"]).exit_code == 0
    assert _invoke(["--json", "--project", proj, "marker", "add", "--in", "3s", "--name", "B"]).exit_code == 0
    assert _invoke(["--json", "--project", proj, "marker", "add", "--in", "6s", "--name", "C"]).exit_code == 0
    assert _invoke(["--json", "--project", proj, "marker", "edit", "2", "--lock"]).exit_code == 0

    # Gộp marker 0 và 1 thành marker vùng 1s..3s
    r_mg = _invoke(["--json", "--project", proj, "marker", "merge", "0", "1", "--name", "AB"])
    assert r_mg.exit_code == 0, r_mg.output
    mg = json.loads(r_mg.output)
    assert mg["marker"]["start"] == 1000 and mg["marker"]["end"] == 3000 and mg["count"] == 2

    # Dời tất cả marker mở khoá +500ms (marker khoá C đứng yên ở 6000ms)
    r_mv = _invoke(["--json", "--project", proj, "marker", "move", "--delta-ms", "500"])
    assert r_mv.exit_code == 0, r_mv.output
    mv = json.loads(r_mv.output)
    assert mv["moved_count"] == 1 and mv["skipped_locked"] == 1

    # Bật/tắt/sync marker lane
    r_ln = _invoke(["--json", "--project", proj, "marker", "lane", "--disable", "--no-sync"])
    assert r_ln.exit_code == 0, r_ln.output
    ln = json.loads(r_ln.output)
    assert ln["markers_enabled"] is False and ln["markers_synced"] is False
    assert _invoke(["--json", "--project", proj, "marker", "lane", "--enable", "--sync"]).exit_code == 0

    # Xoá hàng loạt theo vùng 0..10s: xoá AB (mở khoá), bỏ qua C (đang khoá)
    r_rm = _invoke(["--json", "--project", proj, "marker", "remove", "--in", "0", "--out", "10s"])
    assert r_rm.exit_code == 0, r_rm.output
    rm = json.loads(r_rm.output)
    assert rm["removed_count"] == 1 and rm["skipped_locked"] == 1 and rm["count"] == 1

    # Kiểm tra settings show + doctor onnxruntime + models list display_name
    r_set = _invoke(["--json", "settings", "show"])
    assert r_set.exit_code == 0
    sdata = json.loads(r_set.output)
    assert "block_edit_config" in sdata and "rechunk_config" in sdata

    r_doc = _invoke(["--json", "doctor"])
    doc = json.loads(r_doc.output)
    assert any(c["name"] == "onnxruntime" for c in doc["checks"])

    r_mod = _invoke(["--json", "models", "list"])
    mdata = json.loads(r_mod.output)
    assert "forced_aligner_available" in mdata and "onnx_providers" in mdata


def _make_speech_pattern_wav(path: str, duration_sec: float, bursts: list[tuple[float, float]], sample_rate: int = 16000) -> str:
    """Tạo WAV 16kHz có nền nhiễu nhỏ và các cụm âm có sườn lên/xuống mượt (80ms) để kiểm tra đạo hàm & thung lũng."""
    import numpy as np

    n = int(round(duration_sec * sample_rate))
    t = np.arange(n, dtype=np.float64) / sample_rate
    # Nền nhiễu nhỏ ổn định (~0.002 RMS)
    sig = 0.0028 * np.sin(2.0 * np.pi * 120.0 * t)
    ramp = 0.08
    for s, e in bursts:
        mask = (t >= s) & (t <= e)
        env = np.zeros(n, dtype=np.float64)
        env[mask] = 1.0
        up = (t >= s) & (t < s + ramp)
        dn = (t > e - ramp) & (t <= e)
        env[up] = (t[up] - s) / ramp
        env[dn] = (e - t[dn]) / ramp
        sig += 0.35 * env * np.sin(2.0 * np.pi * 320.0 * t)
    pcm = np.clip(sig * 32767.0, -32768, 32767).astype(np.int16)
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())
    return path


def test_cli_media_acoustics_and_continuous_tone_edge_case(tmp_path):
    import json

    wav = _make_speech_pattern_wav(
        str(tmp_path / "bursts.wav"),
        duration_sec=5.0,
        bursts=[(0.5, 1.8), (2.5, 3.8)],
    )
    r = _invoke(["--json", "media", "acoustics", wav])
    assert r.exit_code == 0, r.output
    data = json.loads(r.output)
    assert data["speech_region_count"] == 2
    r0, r1 = data["speech_regions"]
    assert 420 <= r0["start_ms"] <= 580 and 1720 <= r0["end_ms"] <= 1880
    assert 2420 <= r1["start_ms"] <= 2580 and 3720 <= r1["end_ms"] <= 3880
    assert r0["offset_slope"] < 0 and r0["offset_drop_ratio"] >= 0.70
    assert r0["following_pause_ms"] >= 550
    # Thung lũng ở giữa (1.8s..2.5s) có đáy phẳng & độ sụt cao
    mid_valleys = [v for v in data["valleys"] if 1700 <= v["start_ms"] <= 2000 and v["end_ms"] >= 2350]
    assert mid_valleys and mid_valleys[0]["flat_bottom"] is True
    assert mid_valleys[0]["entry_slope"] < 0 and mid_valleys[0]["drop_ratio"] >= 0.70

    # Zoom In/Out + profile 50ms: thấy đủ trạng thái falling -> floor -> rising
    r_prof = _invoke(["--json", "media", "acoustics", wav, "--in", "1.5s", "--out", "2.8s", "--profile-step-ms", "50"])
    assert r_prof.exit_code == 0, r_prof.output
    pdata = json.loads(r_prof.output)
    states = {b["state"] for b in pdata["profile"]}
    assert {"falling", "floor", "rising"} <= states

    # Biên vật lý: tệp âm liên tục 100% không có khoảng lặng -> vẫn nhận ra 1 vùng âm, không bị coi là im lặng
    loud = _make_wav(str(tmp_path / "continuous.wav"), duration_sec=2.0)
    r_loud = _invoke(["--json", "media", "acoustics", loud])
    assert r_loud.exit_code == 0, r_loud.output
    ldata = json.loads(r_loud.output)
    assert ldata["speech_region_count"] == 1 and ldata["speech_regions"][0]["duration_ms"] >= 1800


def test_cli_media_words_and_subtitle_inspect_acoustics(tmp_path, monkeypatch):
    import json
    from src.services import word_timing_store

    monkeypatch.setattr(word_timing_store, "cache_dir", lambda name: str(tmp_path / "cache" / name))
    wav = _make_speech_pattern_wav(
        str(tmp_path / "full.wav"),
        duration_sec=6.0,
        bursts=[(0.5, 1.8), (2.5, 3.8), (4.5, 5.4)],
    )

    # Trước khi có cache mốc từ -> trả cached=False kèm gợi ý, không crash
    r_empty = _invoke(["--json", "media", "words", wav])
    assert r_empty.exit_code == 0, r_empty.output
    empty_data = json.loads(r_empty.output)
    assert empty_data["cached"] is False and "hint" in empty_data

    # Lưu mốc gốc MMS vào word_timing_store
    word_timing_store.save(
        wav,
        [
            {"start": 0.5, "end": 1.8, "text": "xin chào",
             "words": [Word(0.55, 1.05, "xin"), Word(1.15, 1.75, "chào")]},
            {"start": 2.5, "end": 3.8, "text": "hôm nay",
             "words": [Word(2.55, 3.05, "hôm"), Word(3.20, 3.75, "nay")]},
        ],
        source="mms",
    )

    r_words = _invoke(["--json", "media", "words", wav, "--with-acoustics"])
    assert r_words.exit_code == 0, r_words.output
    wdata = json.loads(r_words.output)
    assert wdata["cached"] is True and wdata["aligned_source"] == "mms" and wdata["word_count"] == 4
    assert all(w["in_mms_range"] is True for w in wdata["words"])
    # Khe giữa "chào" (1.75s) và "hôm" (2.55s) có gap ~800ms và tụt sâu sát noise floor
    assert wdata["words"][1]["gap_after_ms"] == 800
    assert wdata["words"][1]["gap_drop_ratio"] >= 0.70

    # Lọc theo khoảng --in/--out
    r_slice = _invoke(["--json", "media", "words", wav, "--in", "2.4s", "--out", "4.0s"])
    assert [w["word"] for w in json.loads(r_slice.output)["words"]] == ["hôm", "nay"]

    # Đối chiếu tổng hợp subtitle + sóng âm + MMS ground truth:
    # - Block 0 (0.5..1.8s, mms): hợp lệ
    # - Block 1 (1.95..2.35s, whisper): nằm giữa khoảng lặng -> silent_block (nghi ảo giác)
    # - Block 2 (2.5..3.1s, interpolated): cắt ngang giữa cụm 2.5..3.8s -> mid_speech_end & needs_mms_align
    # - Cụm 4.5..5.4s không có subtitle -> untranscribed_speech (nghi sót lời)
    sub_json = tmp_path / "subs.json"
    sub_json.write_text(json.dumps([
        {"start": 0.5, "end": 1.8, "text": "xin chào", "words_source": "mms",
         "words": [{"start": 0.55, "end": 1.05, "word": "xin"}, {"start": 1.15, "end": 1.75, "word": "chào"}]},
        {"start": 1.95, "end": 2.35, "text": "ảo giác", "words_source": "whisper",
         "words": [{"start": 1.95, "end": 2.35, "word": "ảo giác"}]},
        {"start": 2.5, "end": 3.1, "text": "hôm", "words_source": "interpolated",
         "words": [{"start": 2.55, "end": 3.05, "word": "hôm"}]},
    ], ensure_ascii=False), encoding="utf-8")

    r_ins = _invoke(["--json", "--subtitle", str(sub_json), "subtitle", "inspect-acoustics", "--audio", wav])
    assert r_ins.exit_code == 0, r_ins.output
    ins = json.loads(r_ins.output)
    assert ins["raw_words_cached"] is True and ins["raw_words_source"] == "mms"
    assert ins["summary"]["silent_blocks_count"] == 1
    assert [b["index"] for b in ins["silent_blocks"]] == [1]
    assert "silent_block" in ins["blocks"][1]["acoustics"]["flags"]
    assert "mid_speech_end" in ins["blocks"][2]["acoustics"]["flags"]
    assert "needs_mms_align" in ins["blocks"][2]["acoustics"]["flags"]
    assert [w["word"] for w in ins["blocks"][0]["raw_mms_words"]] == ["xin", "chào"]
    # Phát hiện cụm 4.5..5.4s chưa có phụ đề
    assert ins["summary"]["untranscribed_speech_count"] >= 1
    assert any(u["start_ms"] >= 4300 and u["end_ms"] >= 5200 for u in ins["untranscribed_speech"])

    # Chế độ --no-words lược bỏ danh sách từng từ để gọn trên file dài
    r_compact = _invoke(["--json", "--subtitle", str(sub_json), "subtitle", "inspect-acoustics", "--audio", wav, "--no-words"])
    assert r_compact.exit_code == 0, r_compact.output
    cdata = json.loads(r_compact.output)
    assert "block_words" not in cdata["blocks"][0] and "raw_mms_words" not in cdata["blocks"][0]


def test_rechunk_text_single_word_preserves_mms_timings_and_short_words(tmp_path):
    import json
    from src.ui.panels.scripteditor.rechunk_dialog import format_rechunk_summary

    # Câu gồm cả từ lướt cực ngắn 50ms ("là": 0.42..0.47) — tuyệt đối không được nuốt mất hay kéo đè từ sau
    src = tmp_path / "mms_sentence.json"
    src.write_text(json.dumps([
        {
            "start": 0.10, "end": 1.15, "text": "Đây là ví dụ.", "words_source": "mms",
            "words": [
                {"start": 0.10, "end": 0.35, "word": "Đây"},
                {"start": 0.42, "end": 0.47, "word": "là"},
                {"start": 0.55, "end": 0.80, "word": "ví"},
                {"start": 0.85, "end": 1.15, "word": "dụ."},
            ],
        }
    ], ensure_ascii=False), encoding="utf-8")

    out_1w = str(tmp_path / "one_word.json")
    r = _invoke([
        "--json", "--subtitle", str(src), "subtitle", "rechunk",
        "--method", "text", "--max-words", "1", "--max-lines", "1", "--no-auto-snap", "-o", out_1w,
    ])
    assert r.exit_code == 0, r.output
    res = json.loads(r.output)
    assert res["changed"] is True and res["count"] == 4

    saved = json.loads(open(out_1w, encoding="utf-8").read())
    assert [c["text"] for c in saved] == ["Đây", "là", "ví", "dụ."]
    # Giữ nguyên mốc MMS từng từ kể cả từ 50ms ("là") và words_source='mms'
    assert saved[1]["start"] == pytest.approx(0.42, abs=0.01)
    assert saved[1]["end"] == pytest.approx(0.47, abs=0.01)
    assert all(c.get("words_source") == "mms" for c in saved)
    # Không chồng lấn giữa các khối liền kề
    for i in range(len(saved) - 1):
        assert saved[i]["end"] <= saved[i + 1]["start"] + 1e-6

    # Tóm tắt hộp thoại Rechunk hiển thị "1 từ / khối"
    title, detail = format_rechunk_summary({"mode": "text", "max_words": 1, "max_lines": 1, "max_chars_per_line": None})
    assert title == "Hiển thị" and "1 từ / khối" in detail





def test_cli_defaults_follow_app_settings(monkeypatch):
    """Mặc định CLI đọc từ settings của app: user đổi Cài đặt là CLI đổi theo."""
    from cli_anything.script_extractor.core import defaults

    class _S:
        rechunk_config = {
            "max_words": 9, "max_lines": 3, "offset_start_ms": 10, "offset_end_ms": -50,
            "use_mms_align": False, "use_vad_pacing": False,
        }
        snap_gap_ms = 450
        snap_mode = "center"

    monkeypatch.setattr(defaults, "_settings", lambda: _S())
    assert defaults.transcribe_defaults() == {
        "max_words": 9, "max_lines": 3, "offset_start_ms": 10, "offset_end_ms": -50,
        "forced_align": False, "vad": False,
    }
    assert defaults.snap_defaults() == {"gap_ms": 450, "mode": "center"}


def test_cli_defaults_fallback_when_settings_unavailable(monkeypatch):
    """Không đọc được settings -> dùng mặc định an toàn, không làm hỏng lệnh CLI."""
    from cli_anything.script_extractor.core import defaults

    monkeypatch.setattr(defaults, "_settings", lambda: None)
    d = defaults.transcribe_defaults()
    assert d["max_words"] == 15 and d["max_lines"] == 2
    assert d["offset_end_ms"] == 0 and d["vad"] is True
    assert defaults.snap_defaults() == {"gap_ms": 800, "mode": "out"}


def test_cli_defaults_reject_invalid_snap_mode(monkeypatch):
    from cli_anything.script_extractor.core import defaults

    class _S:
        rechunk_config = {}
        snap_gap_ms = "abc"
        snap_mode = "lung"

    monkeypatch.setattr(defaults, "_settings", lambda: _S())
    assert defaults.snap_defaults() == {"gap_ms": 800, "mode": "out"}


def test_apply_app_rechunk_uses_settings_profile(monkeypatch):
    """Auto-rechunk sau transcribe dùng đúng profile Rechunk trong Cài đặt."""
    from cli_anything.script_extractor.core import defaults
    from cli_anything.script_extractor.core import subtitle as core_sub

    monkeypatch.setattr(
        defaults, "rechunk_config",
        lambda has_audio=True, auto_after_generate=False: {
            "mode": "text", "max_words": 1, "max_lines": 1, "auto_snap": False, "use_mms_align": False,
            "use_punctuation": True, "max_chars_per_line": 42,
        },
    )
    sess = Session()
    sess.subtitle_blocks = [sub_core__block()]

    res = core_sub.apply_app_rechunk(sess, [])
    assert res["method"] == "text" and res["changed"] is True
    assert [b.text for b in sess.subtitle_blocks] == ["Đây", "là", "ví", "dụ."] or len(sess.subtitle_blocks) >= 3


def sub_core__block():
    from src.core.types import SubtitleBlock

    return SubtitleBlock.from_dict({
        "start": 0.10, "end": 1.15, "text": "Đây là ví dụ.", "words_source": "mms",
        "words": [
            {"start": 0.10, "end": 0.35, "word": "Đây"},
            {"start": 0.42, "end": 0.47, "word": "là"},
            {"start": 0.55, "end": 0.80, "word": "ví"},
            {"start": 0.85, "end": 1.15, "word": "dụ."},
        ],
    })


def test_transcribe_auto_rechunk_applies_and_rewrites_output(tmp_path, monkeypatch):
    """transcribe tự rechunk theo Cài đặt rồi ghi lại file (không còn phải gọi tay)."""
    import json as _json

    from cli_anything.script_extractor.core import defaults
    from cli_anything.script_extractor.utils import backend as backend_mod

    out = tmp_path / "out.srt"

    def fake_transcribe(audio_path, **kw):
        out.write_text("1\n00:00:00,100 --> 00:00:01,150\nĐây là ví dụ.\n", encoding="utf-8")
        return {
            "audio_path": audio_path, "range_ms": None, "model": "fake", "device": "cpu",
            "language": "vi", "format": kw.get("output_format"), "output_path": str(out),
            "elapsed_sec": 0.01, "audio_duration_sec": 2.0, "forced_alignment": True,
            "chunk_count": 1,
            "chunks": [{
                "start": 0.10, "end": 1.15, "text": "Đây là ví dụ.", "words_source": "mms",
                "words": [
                    {"start": 0.10, "end": 0.35, "word": "Đây"},
                    {"start": 0.42, "end": 0.47, "word": "là"},
                    {"start": 0.55, "end": 0.80, "word": "ví"},
                    {"start": 0.85, "end": 1.15, "word": "dụ."},
                ],
            }],
        }

    (tmp_path / "a.wav").write_bytes(b"RIFF")
    from src.services import project_service as _ps

    monkeypatch.setattr(_ps, "projects_root", lambda: str(tmp_path / "projects"))
    monkeypatch.setattr(_ps, "remember_recent", lambda p: None)
    monkeypatch.setattr(backend_mod, "transcribe_media", fake_transcribe)
    monkeypatch.setattr(defaults, "auto_rechunk_enabled", lambda: True)
    monkeypatch.setattr(
        defaults, "rechunk_config",
        lambda has_audio=True, auto_after_generate=False: {
            "mode": "text", "max_words": 1, "max_lines": 1, "auto_snap": False, "use_mms_align": False,
            "use_punctuation": True, "max_chars_per_line": 42,
        },
    )
    r = _invoke(["--json", "transcribe", "run", str(tmp_path / "a.wav")])
    assert r.exit_code == 0, r.output
    res = _json.loads(r.output)
    assert res["auto_rechunk"]["applied"] is True
    assert res["auto_rechunk"]["method"] == "text"
    assert res["chunk_count"] >= 3
    assert out.exists() and "-->" in out.read_text(encoding="utf-8")
    # Mặc định tự để lại dự án: .sesproj tồn tại + SRT nằm trong thư mục dự án
    assert res.get("project_path") and os.path.isfile(res["project_path"])
    assert res["project"]["caption_source"].startswith(str(tmp_path / "projects"))


def test_project_context_exposes_media_captions_and_human_markers(tmp_path, monkeypatch):
    """Dự án là trạm chung: AI đọc được media, câu phụ đề và ghi chú marker do người nhập."""
    from cli_anything.script_extractor.core import project as proj_core
    from cli_anything.script_extractor.core.session import Session
    from src.core.sequence import Sequence
    from src.services import project_service

    # Không đụng recent list thật của app khi test
    monkeypatch.setattr(project_service, "remember_recent", lambda p: None)

    srt = tmp_path / "p.srt"
    srt.write_text(
        "1\n00:00:01,000 --> 00:00:02,000\nXin chào\n\n"
        "2\n00:00:02,000 --> 00:00:03,000\nCác bạn\n",
        encoding="utf-8",
    )
    proj = tmp_path / "p.sesproj"
    sess = Session()
    sess.sequence = Sequence("P")
    assert proj_core.save_project(sess, str(proj))["saved"]
    sess.sequence.markers.append({"start": 1000, "end": 3000, "name": "Mở đầu", "note": "người dặn dò"})
    proj_core.attach_captions(sess, str(srt))
    proj_core.save_project(sess, str(proj))

    reopened = Session()
    proj_core.open_project(reopened, str(proj))
    ctx = proj_core.project_context(reopened)
    assert ctx["markers"][0]["note"] == "người dặn dò"
    cap = [t for t in ctx["tracks"] if t["kind"] == "caption"][0]
    assert cap["caption_count"] == 2
    assert [c["text"] for c in cap["captions"]] == ["Xin chào", "Các bạn"]


def test_create_project_from_transcription_self_contains_srt(tmp_path, monkeypatch):
    """transcribe không có --project: tự tạo .sesproj, copy SRT vào thư mục dự án, đăng ký recent."""
    from cli_anything.script_extractor.core import project as proj_core
    from cli_anything.script_extractor.core.session import Session
    from src.services import project_service

    root = tmp_path / "projects"
    monkeypatch.setattr(project_service, "projects_root", lambda: str(root))
    remembered = []
    monkeypatch.setattr(project_service, "remember_recent", lambda p: remembered.append(p))

    media = tmp_path / "m.MOV"
    media.write_bytes(b"not-a-real-video")
    srt = tmp_path / "sub.srt"
    srt.write_text("1\n00:00:01,000 --> 00:00:02,000\nXin chào\n", encoding="utf-8")

    sess = Session()
    res = proj_core.create_project_from_transcription(sess, str(media), str(srt), name="Auto")

    assert os.path.isfile(res["project_path"])
    assert os.path.dirname(res["caption_source"]) == os.path.dirname(res["project_path"])
    assert os.path.isfile(res["caption_source"])
    assert remembered and remembered[-1] == res["project_path"]


def test_settings_config_path_supports_unicode_and_spaces(tmp_path, monkeypatch):
    """Thư mục cài có dấu tiếng Việt/khoảng trắng vẫn đọc đúng system_settings.json."""
    import json
    from src.core.system_settings import SystemSettingsManager

    base = tmp_path / "Bản cài đặt Script Extractor"
    (base / "config").mkdir(parents=True)
    cfg = base / "config" / "system_settings.json"
    cfg.write_text(json.dumps({
        "rechunk_config": {"offset_start_ms": -50, "offset_end_ms": 1000}
    }, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(SystemSettingsManager, "_instance", None)
    mgr = SystemSettingsManager(base_dir=str(base))
    assert mgr.config_path == str(cfg)
    assert mgr.settings.rechunk_config["offset_start_ms"] == -50
    assert mgr.settings.rechunk_config["offset_end_ms"] == 1000


def test_cli_settings_show_reloads_and_reports_config_path(tmp_path, monkeypatch):
    """settings show phải đọc lại file GUI vừa lưu và trả về config_path."""
    import json
    from src.core.system_settings import SystemSettingsManager

    cfg_dir = tmp_path / "cfg"
    (cfg_dir / "config").mkdir(parents=True)
    cfg = cfg_dir / "config" / "system_settings.json"
    cfg.write_text(json.dumps({"rechunk_config": {"offset_start_ms": 0, "offset_end_ms": 0}}), encoding="utf-8")
    monkeypatch.setattr(SystemSettingsManager, "_instance", None)
    SystemSettingsManager(base_dir=str(cfg_dir))

    first = backend.get_settings()
    assert first["config_path"] == str(cfg)
    assert first["rechunk_config"]["offset_start_ms"] == 0

    cfg.write_text(json.dumps({"rechunk_config": {"offset_start_ms": -50, "offset_end_ms": 1000}}), encoding="utf-8")
    second = backend.get_settings()
    assert second["rechunk_config"]["offset_start_ms"] == -50
    assert second["rechunk_config"]["offset_end_ms"] == 1000
    assert second["config_read_ok"] is True

    cfg.write_text("{ hỏng", encoding="utf-8")
    broken = backend.get_settings()
    assert broken["config_read_ok"] is False
    assert broken["config_error"]


# ---------------------------------------------------------------------------
# Ổ cắm engine nhận giọng nói (src/engines/model_manager.py: ENGINE_SPECS)
# ---------------------------------------------------------------------------
def _register_fake_engine(monkeypatch):
    """Đăng ký thêm một loại model giả, chỉ trả chữ + mốc câu (không mốc từng từ, không điểm tin cậy)."""
    from src.core.types import TranscriptionInfo, TranscriptionSegment
    from src.engines import model_manager as mm
    from src.engines.base_engine import BaseSpeechEngine

    class FakeEngine(BaseSpeechEngine):
        released = 0

        def transcribe(self, audio_path, options, on_progress=None, cancel_event=None):
            return [TranscriptionSegment(0.2, 1.8, "Xin chào các bạn.")], TranscriptionInfo("vi", 2.0)

        def release(self):
            self.released += 1

    spec = mm.EngineSpec("Fake", "fake", "fake.onnx", FakeEngine)
    monkeypatch.setattr(mm, "ENGINE_SPECS", (*mm.ENGINE_SPECS, spec))
    return mm, FakeEngine


def _make_model_dir(root, *parts, marker):
    folder = root.joinpath(*parts)
    folder.mkdir(parents=True)
    (folder / marker).write_bytes(b"x")
    return str(folder)


def test_model_manager_picks_engine_by_model_type(tmp_path, monkeypatch):
    mm, FakeEngine = _register_fake_engine(monkeypatch)
    root = tmp_path / "thư mục model"
    whisper_dir = _make_model_dir(root, "ctranslate2", "Whisper_v3", "small", marker="model.bin")
    fake_dir = _make_model_dir(root, "fake", "Nhà A", "bản 1", marker="fake.onnx")

    mgr = mm.ModelManager(str(root))
    assert mgr.scan_available_models() == {
        "CTranslate2 - Whisper_v3 - small": {"path": whisper_dir},
        "Fake - Nhà A - bản 1": {"path": fake_dir},
    }

    mgr.release()  # chưa nạp engine nào: không được lỗi, không tạo engine thừa
    assert mgr._engine is None

    fake = mgr.get_engine(fake_dir)
    assert isinstance(fake, FakeEngine) and mgr.get_engine(fake_dir) is fake and fake.released == 0
    whisper = mgr.get_engine(whisper_dir)
    assert isinstance(whisper, WhisperEngine) and fake.released == 1  # đổi loại phải trả VRAM của engine cũ
    # Đường dẫn trống/không nhận ra: về engine mặc định, giữ nguyên engine đang có
    assert mgr.get_engine() is whisper and mgr.get_engine(str(tmp_path / "khong_co")) is whisper


def test_scan_models_in_custom_dir_without_engine_subfolder(tmp_path, monkeypatch):
    mm, _ = _register_fake_engine(monkeypatch)
    _make_model_dir(tmp_path, "small", marker="model.bin")
    _make_model_dir(tmp_path, "la", marker="fake.onnx")
    assert set(mm.ModelManager(str(tmp_path)).scan_available_models()) == {
        "CTranslate2 - General - small", "Fake - General - la"}


def test_subtitle_service_accepts_engine_without_word_timestamps(tmp_path, monkeypatch):
    import wave

    from src.core.types import ProcessingOptions
    from src.processors.chunk_builder import ChunkBuilder
    from src.services.subtitle_service import SubtitleService

    _, FakeEngine = _register_fake_engine(monkeypatch)
    wav = tmp_path / "tiếng nói.wav"
    with wave.open(str(wav), "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(16000)
        f.writeframes(b"\x00\x00" * 32000)
    opts = ProcessingOptions(language_code="vi", forced_alignment=False)
    chunks, _dur = SubtitleService(FakeEngine(), ChunkBuilder()).transcribe_to_chunks(str(wav), opts)
    assert " ".join(c["text"] for c in chunks).split() == "Xin chào các bạn.".split()


def test_whisper_options_are_separate_but_old_flat_presets_still_load():
    """Tham số giải mã nằm riêng trong options.whisper; preset/cài đặt cũ lưu phẳng vẫn đọc đúng."""
    import dataclasses

    common = {f.name for f in dataclasses.fields(ProcessingOptions)}
    assert not common & {f.name for f in dataclasses.fields(WhisperOptions)}

    opts = ProcessingOptions.from_dict({
        "max_words": 9, "beam_size": 8, "temperature_fallback": False, "hallucination_silence_threshold": "1.5",
        "khoa_la": 1, "whisper": "giá trị lạ",
    })
    assert opts.max_words == 9
    assert opts.whisper == WhisperOptions(beam_size=8, temperature_fallback=False, hallucination_silence_threshold=1.5)
    assert ProcessingOptions.from_dict({}) == ProcessingOptions()
    assert ProcessingOptions.from_dict({"hallucination_silence_threshold": "hỏng"}).whisper == WhisperOptions()
    # Đổi trường chung (service làm liên tục khi chia vùng ngôn ngữ) không được làm mất phần của Whisper
    assert dataclasses.replace(opts, word_timestamps=False).whisper is opts.whisper


def test_cli_export_per_clip_merged_and_srt_words(tmp_path):
    import json
    from types import SimpleNamespace
    from cli_anything.script_extractor.core import subtitle as sub_core
    from cli_anything.script_extractor.core.session import Session
    from src.core.types import SubtitleBlock, Word

    sess = Session()
    sess.subtitle_blocks = [
        SubtitleBlock.from_seconds(
            0.2, 1.4, "Xin chào",
            words=[Word(0.2, 0.7, "Xin"), Word(0.8, 1.4, "chào")],
        ),
        SubtitleBlock.from_seconds(
            10.5, 11.8, "Tập hai",
            words=[Word(10.5, 11.0, "Tập"), Word(11.1, 11.8, "hai")],
        ),
    ]
    sess.sequence = SimpleNamespace(
        tracks=[
            SimpleNamespace(
                track_type="audio",
                clips=[
                    SimpleNamespace(file_path=str(tmp_path / "clip1.mp4"), start_ms=0, duration_ms=5000, disabled=False),
                    SimpleNamespace(file_path=str(tmp_path / "clip2.mp4"), start_ms=10000, duration_ms=5000, disabled=False),
                ],
            )
        ]
    )

    # 1. Gộp 1 tệp (srt & srt_words)
    merged_srt = tmp_path / "merged.srt"
    res_m = sub_core.export_subtitles(sess, str(merged_srt), fmt="srt")
    assert res_m["exported_blocks"] == 2
    merged_words = tmp_path / "merged_words.srt"
    res_mw = sub_core.export_subtitles(sess, str(merged_words), fmt="srt_words")
    assert res_mw["exported_blocks"] == 4

    # 2. Mỗi clip 1 tệp (per-clip, rebase về 0 cho từng clip)
    per_dir = tmp_path / "per_clip_srt"
    res_pc = sub_core.export_subtitles_per_clip(sess, str(per_dir) + "/", fmt="srt")
    assert res_pc["scope"] == "per-clip" and res_pc["total_files"] == 2
    c2_body = (per_dir / "clip2.srt").read_text(encoding="utf-8")
    assert "00:00:00,500 --> 00:00:01,800" in c2_body and "Tập hai" in c2_body

    per_words_dir = tmp_path / "per_clip_words"
    res_pw = sub_core.export_subtitles_per_clip(sess, str(per_words_dir) + "/", fmt="srt_words")
    assert res_pw["format"] == "srt_words" and res_pw["total_files"] == 2
    c2_words_body = (per_words_dir / "clip2.srt").read_text(encoding="utf-8")
    assert "00:00:00,500 --> 00:00:01,000" in c2_words_body and "Tập" in c2_words_body

    # 3. CLI flags: transcribe run hỗ trợ srt_words; subtitle export hỗ trợ --scope
    r_tr = _invoke(["transcribe", "run", "--help"])
    assert r_tr.exit_code == 0 and "srt_words" in r_tr.output
    r_ex = _invoke(["subtitle", "export", "--help"])
    assert r_ex.exit_code == 0 and "--scope" in r_ex.output and "per-clip" in r_ex.output


def test_cjk_reconcile_merges_standalone_punctuation_no_orphan_cues():
    """Tiếng Trung không dấu cách: dấu ',' / '。' từ Whisper không được rơi thành cue riêng hay nhân đôi ',,'."""
    from types import SimpleNamespace
    from src.core.types import Word
    from src.processors.chunk_builder import ChunkBuilder

    seg_text = "我每天早上七点起床,洗脸刷牙以后,然后去学校。"
    whisper_words = [
        Word(0.0, 0.4, "我"), Word(0.4, 0.8, "每天"), Word(0.8, 1.2, "早上"),
        Word(1.2, 1.6, "七点"), Word(1.6, 2.35, "起床"), Word(2.35, 3.0, ","),
        Word(3.0, 3.6, "洗脸"), Word(3.6, 4.2, "刷牙"), Word(4.2, 4.92, "以后,"),
        Word(4.92, 5.4, "然后"), Word(5.4, 6.2, "去学校"), Word(6.2, 7.1, "。"),
    ]
    seg = SimpleNamespace(start=0.0, end=7.1, text=seg_text, words=whisper_words)
    chunks = ChunkBuilder().build([seg], max_words=8, max_lines=1, language="zh", mode="srt", time_offset=0.0)
    assert chunks
    for c in chunks:
        txt = c["text"].strip()
        assert txt not in (",", "。", "，"), f"Rơi dấu câu thành cue riêng: {txt!r}"
        assert ",," not in txt and "。。" not in txt, f"Bị nhân đôi dấu câu: {txt!r}"
        assert not txt.startswith((",", "。", "，")), f"Dấu câu nhảy lên đầu câu sau: {txt!r}"
        assert "," not in txt, f"Dấu phẩy tiếng Trung phải là toàn chiều rộng '，': {txt!r}"

    from src.processors.text_sanitizer import TextSanitizer
    assert TextSanitizer.normalize_cjk_punctuation("我每天早上七点起床,1,000元,12:30!") == "我每天早上七点起床，1,000元，12:30！"


def test_checkpoint_3_migrates_legacy_whisper_and_preset_once(tmp_path):
    """Nâng cấp lên schema 3 xóa cứng ctranslate2 cũ, chuyển preset Mặc Định sang TinyASR, hỗ trợ path có dấu."""
    import json
    from src.core.system_settings import SystemSettingsManager

    root = tmp_path / "Thư mục cài đặt tiếng Việt"
    legacy_bin = root / "models" / "ctranslate2" / "Whisper_v3" / "large-turbo-v3" / "model.bin"
    legacy_bin.parent.mkdir(parents=True, exist_ok=True)
    legacy_bin.write_bytes(b"weights")

    preset_file = root / "config" / "presets" / "whisper_v3.json"
    preset_file.parent.mkdir(parents=True, exist_ok=True)
    preset_file.write_text(
        json.dumps(
            {
                "version": 1,
                "presets": {
                    "Mặc Định": {
                        "name": "Mặc Định",
                        "config": {
                            "model_label": "CTranslate2 - Whisper_v3 - large-turbo-v3",
                            "model_size": "large-turbo-v3",
                            "auto_vad_language": False,
                            "vad_model": "silero",
                        },
                    }
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    cfg_file = root / "config" / "system_settings.json"
    cfg_file.write_text(
        json.dumps({"settings_schema_version": 2, "rechunk_config": {"use_mms_align": False}}),
        encoding="utf-8",
    )

    mgr = SystemSettingsManager.__new__(SystemSettingsManager)
    mgr._initialized = False
    mgr.__init__(base_dir=str(root))

    assert mgr.settings.settings_schema_version == 3
    assert mgr.settings.rechunk_config["use_mms_align"] is False
    assert not (root / "models" / "ctranslate2").exists()
    updated_preset = json.loads(preset_file.read_text(encoding="utf-8"))["presets"]["Mặc Định"]["config"]
    assert updated_preset["model_label"] == "TinyASR - TinyASR - vi"
    assert updated_preset["model_size"] == ""
    assert updated_preset["auto_vad_language"] is True
    assert updated_preset["vad_model"] == "firered"

    # Sau khi đã ở schema 3, lần load tiếp theo không xóa lại thư mục ctranslate2 nếu user tự thêm lại
    (root / "models" / "ctranslate2" / "manual.txt").parent.mkdir(parents=True, exist_ok=True)
    (root / "models" / "ctranslate2" / "manual.txt").write_text("keep", encoding="utf-8")
    mgr2 = SystemSettingsManager.__new__(SystemSettingsManager)
    mgr2._initialized = False
    mgr2.__init__(base_dir=str(root))
    assert (root / "models" / "ctranslate2" / "manual.txt").exists()


def test_ensure_default_checkpoint_models_downloads_missing_and_handles_errors(tmp_path, monkeypatch):
    """Chỉ tải model default còn thiếu, bỏ qua model đã có và ghi nhận mục lỗi mạng không làm dừng lô."""
    import threading
    from src.engines import model_manager as mm
    from src.services import tts_model_store as tts_store

    calls = []
    monkeypatch.setattr(mm, "stt_model_missing_bytes", lambda mid, models_dir=None: 0 if mid == "tinyasr-vi" else 100)
    monkeypatch.setattr(mm, "vad_model_missing_bytes", lambda vid, models_dir=None: 50)
    monkeypatch.setattr(mm, "aligner_model_missing_bytes", lambda aid, models_dir=None: 0)
    monkeypatch.setattr(tts_store, "voice_missing_bytes", lambda tid, models_dir=None: 200 if tid == "vi_VN-vais1000-medium" else 0)

    def _fake_stt(on_progress=None, cancel_event=None, *, model_id=None, models_dir=None):
        calls.append(("stt", model_id))
        if model_id == "tinyasr-zh":
            raise RuntimeError("offline")
        if on_progress:
            on_progress(1.0)
        return str(tmp_path)

    monkeypatch.setattr(mm, "download_stt_model", _fake_stt)
    monkeypatch.setattr(mm, "download_vad_model", lambda cb=None, ev=None, *, vad_id=None, models_dir=None: calls.append(("vad", vad_id)) or str(tmp_path))
    monkeypatch.setattr(tts_store, "download_voice", lambda cb=None, ev=None, *, model_id=None, models_dir=None: calls.append(("tts", model_id)) or str(tmp_path))

    progress_ticks = []
    summary = mm.ensure_default_checkpoint_models(
        models_dir=str(tmp_path),
        on_progress=lambda f, lbl: progress_ticks.append((f, lbl)),
    )
    assert "stt:tinyasr-vi" in summary["skipped"]
    assert "aligner:mms_fa" in summary["skipped"]
    assert "stt:tinyasr-en-es-it-pt" in summary["downloaded"]
    assert "vad:firered" in summary["downloaded"]
    assert "tts:vi_VN-vais1000-medium" in summary["downloaded"]
    assert summary["failed"] == ["stt:tinyasr-zh"]
    assert progress_ticks and progress_ticks[-1][0] == 1.0

    # Hủy trước khi chạy phải thoát sạch không tải mục nào
    calls.clear()
    ev = threading.Event()
    ev.set()
    summary_cancel = mm.ensure_default_checkpoint_models(models_dir=str(tmp_path), cancel_event=ev)
    assert summary_cancel["downloaded"] == [] and summary_cancel["failed"] == [] and calls == []
