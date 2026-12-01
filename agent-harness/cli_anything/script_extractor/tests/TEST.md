# Test Plan: cli-anything-script-extractor

## 1. Test Inventory Plan
- `test_core.py`: 18 unit tests planned (project, pool, timeline, marker, subtitle, session undo/redo, backend probe/models)
- `test_full_e2e.py`: 12 E2E & CLI subprocess tests planned (real WAV generation/probe/cut, `.sesproj` round-trip, SRT/VTT/TXT/JSON export, `TestCLISubprocess` with `CLI_ANYTHING_FORCE_INSTALLED=1`)

## 2. Unit Test Plan
- `core/session.py`: snapshot capture/restore, undo/redo depth, status reporting, atomic JSON save.
- `core/project.py`: `new_project`, `open_project`, `save_project`, `pool_add` (media + `.srt` captions, dedup), `pool_remove`, invalid file/corrupt `.sesproj` errors.
- `core/timeline.py`: `track_add`, `track_remove` (main track protection), `track_set_state`, `track_focus_caption`, `clip_add`, `clip_move`, `clip_trim`, `clip_set_speed`, `clip_set_disabled`, `clip_remove`, `marker_add`, `marker_remove`.
- `core/subtitle.py`: `load_subtitles` (SRT/VTT/JSON), `edit_block` (locked guard), `split_block`, `merge_blocks` (preserving disabled/locked), `snap_blocks`, `replace_text`, `delete_blocks`, `transform_case`, `export_subtitles`.
- `utils/backend.py`: `list_models`, `probe_media`, `cut_media` (invalid range / missing file errors).
- Regression and new features (2026-11-29):
  - `resolve_model`: by variant name or full label; an unknown name fails with the list of available models.
  - JSON `words` survive load → edit → export → undo. `_sync_words` keeps timings when the word count matches and drops them when it changes (`edit`, `replace`).
  - `-o` / `--in-place` persistence: the no-save warning appears, in-place writes, and passing both is rejected. REPL dispatch keeps the session between commands.
  - `rechunk`: text mode merges fragments without losing words and keeps `words`; smart without `--audio` fails; CLI `--preset` saves output and is rejected with `--method smart`.
  - `clean`: removes fillers, drops filler-only and repetition-loop blocks, and drops stale `words`.
  - `_transcribe_range`: keep window = [lead, lead + range], chunks/words shifted to source time and clamped to In/Out; empty or out-of-file ranges are rejected.
  - `doctor`: reports ctranslate2, nvidia_driver, cublas, cuda_device, pyav, whisper_models and firered_vad.
  - Time values: ms, `80s`, `1.5s`, `250ms`, `1:20`, `01:20.5`, `00:01:20,500`.
  - `case`: GUI semantics (title keeps `Don't`, sentence capitalises per line), In/Out scope, no-op leaves no undo step.
  - `subtitle export` range: blocks cut at the edges, rebased to 0 (or `--keep-time`), and an empty range errors.
  - Markers: sorted by start, point marker rejected as a range, lock blocks edit/remove, unlock+edit in one call.
  - `timeline_media_jobs`: timeline → media time through clip `in_ms`, disabled clips skipped, no video stream → no job.
  - `export_media`: WAV/MP3 output duration and GUI naming, video_only on audio-only source, overwrite-source guard, reversed range.
  - CLI: malformed `--lang-region`, `--lang-region` + `--in` conflict, `--marker` without a project.

## 3. E2E Test Plan
- **Workflow 1: Media & Audio Pipeline**: Generate a real 3.0s 16kHz PCM WAV file, `media probe`, `media cut` [500..2000ms] to WAV, verify output WAV duration and size.
- **Workflow 2: `.sesproj` Project Round-Trip**: Create `.sesproj` via CLI, add WAV + SRT to Pool, add WAV to timeline, add `C2` caption track & focus it, add marker, reload via `src.services.project_service.load_project` and verify full fidelity.
- **Workflow 3: Subtitle Edit & Multi-Format Export**: Load SRT via CLI, export to VTT (`WEBVTT` header), TXT, and JSON, verify contents.
- **Workflow 4: Installed CLI Subprocess (`_resolve_cli`)**: Execute `cli-anything-script-extractor` as an external subprocess with `--help`, `--json models list`, `--json project new`, `--json pool add`, `--json timeline clip-add`, `--json media probe`, `--json subtitle export`.

## 4. Test Results (Part 2)

Run 2026-11-29, `..\.venv\Scripts\python -m pytest cli_anything/script_extractor/tests -v` (Python 3.11.9, pytest 9.2.0):

```text
test_core.py::test_models_list_headless PASSED
test_core.py::test_probe_and_cut_wav PASSED
test_core.py::test_probe_missing_file_raises PASSED
test_core.py::test_cut_invalid_range_raises PASSED
test_core.py::test_project_new_save_open_and_pool PASSED
test_core.py::test_timeline_tracks_clips_and_markers PASSED
test_core.py::test_subtitle_edit_split_merge_snap_replace_export PASSED
test_core.py::test_session_undo_redo PASSED
test_core.py::test_resolve_model_by_variant_or_label[large-turbo-v3] PASSED
test_core.py::test_resolve_model_by_variant_or_label[CTranslate2 - Whisper_v3 - large-turbo-v3] PASSED
test_core.py::test_resolve_model_unknown_fails_loudly PASSED
test_core.py::test_json_words_survive_load_edit_export_and_undo PASSED
test_core.py::test_mutation_without_save_warns_and_in_place_writes PASSED
test_core.py::test_repl_dispatch_keeps_session_between_commands PASSED
test_core.py::test_rechunk_text_merges_fragments_and_keeps_words PASSED
test_core.py::test_rechunk_smart_without_audio_fails PASSED
test_core.py::test_rechunk_cli_saves_and_validates_options PASSED
test_core.py::test_edit_text_keeps_word_timings_in_sync PASSED
test_core.py::test_clean_removes_fillers_and_hallucinations PASSED
test_core.py::test_transcribe_range_shifts_to_source_time_and_clamps PASSED
test_core.py::test_transcribe_range_rejects_empty_window PASSED
test_core.py::test_doctor_reports_checks PASSED
test_core.py::test_time_param_accepts_ms_seconds_and_timecode[80000-80000] PASSED
test_core.py::test_time_param_accepts_ms_seconds_and_timecode[80s-80000] PASSED
test_core.py::test_time_param_accepts_ms_seconds_and_timecode[1.5s-1500] PASSED
test_core.py::test_time_param_accepts_ms_seconds_and_timecode[250ms-250] PASSED
test_core.py::test_time_param_accepts_ms_seconds_and_timecode[1:20-80000] PASSED
test_core.py::test_time_param_accepts_ms_seconds_and_timecode[01:20.5-80500] PASSED
test_core.py::test_time_param_accepts_ms_seconds_and_timecode[00:01:20,500-80500] PASSED
test_core.py::test_case_matches_gui_semantics_and_respects_scope PASSED
test_core.py::test_export_range_cuts_edges_and_rebases PASSED
test_core.py::test_marker_edit_lock_and_range PASSED
test_core.py::test_timeline_media_jobs_maps_trim_speed_and_skips_disabled PASSED
test_core.py::test_export_media_modes_and_errors PASSED
test_core.py::test_cli_lang_region_and_range_conflicts PASSED
test_full_e2e.py::TestCLISubprocess::test_help PASSED
test_full_e2e.py::TestCLISubprocess::test_models_list_json PASSED
test_full_e2e.py::TestCLISubprocess::test_media_probe_and_cut_json PASSED
test_full_e2e.py::TestCLISubprocess::test_project_pool_timeline_roundtrip_with_gui_loader PASSED
test_full_e2e.py::TestCLISubprocess::test_subtitle_export_all_formats_json PASSED
test_full_e2e.py::TestCLISubprocess::test_error_returns_nonzero_and_json_payload PASSED
============================= 41 passed in 22.96s =============================
```

### Real-media E2E (manual, not in pytest: needs a speech video and minutes of CPU inference)

Source: 101.6 s phone video (MOV), English + Vietnamese classroom speech. CPU only (`doctor`: no NVIDIA driver), `large-turbo-v3` int8.

| Step (SKILL.md recipe) | Result |
|---|---|
| `transcribe run --language auto_vad -f json` | 35 blocks (before the max-words fix: 101), ~300 s wall |
| `transcribe run --language vi -f json` | 50 blocks, 65 s wall (explicit language is ~4–5× faster than `auto_vad`) |
| `subtitle clean -o` | 0 fillers, 0 dropped |
| `subtitle rechunk --audio SRC --merge-runs -o` | 35 → 41 blocks, ~3 s; per-word timings kept on all blocks |
| `subtitle snap -o` / `export -o final.srt` | 2 gaps closed / 41 blocks exported |
| `transcribe run --language vi --in 1:00 --out 1:20` | 7 blocks inside [60 s, 80 s] in source time; 60 s wall, 40 s of audio decoded (range + ±10 s context) |
| `transcribe run --lang-region 0:00-1:02:en --lang-region 1:02-1:42:vi` | 43 blocks, ~96 s wall; EN region good, VI region weaker than the whole-file run (no cross-region context) |
| `media export --in 1:00 --out 1:20` × 5 modes | media_copy: hevc+aac 20.3 s; video_only: hevc, no audio, 20.2 s; audio_copy: aac .m4a 20.05 s; audio_wav: pcm 20.0 s; audio_mp3: mp3 20.0 s |
| Project: `marker add 1:00–1:20`, `marker edit --lock`, `marker remove` | Locked marker refuses removal with a clear error |
| `timeline export --marker 0` (video_only, audio_mp3) | One file each (linked V1+A1 deduplicated), media range [60000, 80000]; a disabled clip gives a "nothing to export" error |
| `subtitle export --marker 0` | 9 blocks, rebased to 0 |
| Packaged exe | **Not rebuilt for this round** (per user request). The previous build matched the venv for `doctor`, range transcribe, `clean` and `rechunk`. |

Note: before 2026-11-29 the CLI reported the audio duration as `elapsed_sec`. It now reports real wall time in `elapsed_sec` and the decoded audio length in `audio_duration_sec`.


### Language selection for mixed Vietnamese + English (2026-11-29)

Source: the same 101.6 s segment (re-cut as WAV from `IMG_3733.MOV`, 14.33 s–1:55.93), CPU `large-turbo-v3`. Vietnamese section 1:02–1:36:

| Run | Route taken | Vietnamese section |
|---|---|---|
| `--language en` (what the old "auto" did: first 30 s = English) | whole file `en` | ❌ translated into English nonsense ("Here it was a photo editing software to make sure people think…") |
| `--language auto` (new) | probe en 0.97/0.99, vi 0.94/1.00 → whole file `vi` | ✅ "…photo editing software để làm cho người ta tin… avatar facebook… 49 lượt những cái app… soft skin" |
| `--language auto_vad` (new) | probe found `vi` → whole file `vi`, slow sentence scan skipped | ✅ same as above (49 blocks) |
| `--language auto --in 1:00 --out 1:20` (new) | probe on the range only → `vi` | ✅ best, punctuated: "Có cái chỗ deceive. Đấy là nó dùng một cái gì nhỉ? …" |
| `--lang-region 0:00-1:02:en --lang-region 1:02-1:42:vi` (new ±1.5 s edge padding) | 2 regions | ✅ "đấy là nó dùng một cái photo editing software… Cái làm soft skin Cái thêm filter vào đây" (before padding: "photo editing so quay", lost first words) |

Probe threshold: correct windows scored ≥ 0.94, while a short English tail was mis-guessed as `zh` 0.53. With a 0.50 threshold the file was treated as 3 languages and paid an extra ~3.7 min sentence scan, so `PROBE_MIN_PROB` is 0.70.

Timing on this CPU was noisy (the same `vi` pass took 59–140 s between runs). The probe adds 5 windows × ~15–20 s on CPU. `auto_vad` went from ~300–394 s to 206 s.


### Speed (2026-11-29, CPU 4 cores / 8 threads, `large-turbo-v3` int8)

| Change | Measurement |
|---|---|
| `--cpu-threads` 4 vs 8 (30 s Vietnamese clip, `--language vi`, 2 runs each) | 4: 33.1 / 35.2 s; 8: 42.2 / 37.8 s → 4 threads ~15% faster, identical text. The CLI default is now the physical core count. |
| Probe cache (`--language auto`, second run of the same file) | 30 s clip: 54 → 32 s; 102 s Vi+En video: 107 → 57 s |
| Probe with `small` instead of `large-turbo-v3` (same windows) | 102 s video: 5 windows 12.5 s vs 50.9 s; load 2.6 s vs 6.5 s. Agreement: 3/5 probe windows, 15/16 fine segments, 5/5 on the Vietnamese clip. Every disagreement was a mixed-language or very short window, and all of them fell below `PROBE_MIN_PROB`, so the final decision was the same on both files. |
| End-to-end `--language auto` (probe on `small`) | 102 s Vi+En: **77 s** (output identical to `--language vi` at 64 s); before: 107 s (large probe) / 238 s (large probe, 8 threads). 30 s clip: 40 s (was 54 s). |
| Probe order middle → start → end, early stop | Order verified in the log. Early stop is covered by unit tests only: neither real file had more than 2 single-language windows. |


### Hallucination loop on long files (2026-11-30, customer file `IMG_3736.MOV`, 34.4 min)

Cause: preset "Mặc Định" uses `condition_on_previous_text=True` with `vad_filter=False`. faster-whisper only resets the prompt when the fallback temperature exceeds `prompt_reset_on_temperature` (0.5), but the engine only retried up to 0.4, so a looping window became the prompt for every later window. Fix: `FALLBACK_TEMPERATURES = (0.0, 0.2, 0.4, 0.6, 0.8, 1.0)`, and the reset threshold is clamped below the highest temperature (`whisper_engine._build_whisper_kwargs`).

A/B on minutes 12:00–22:00. Minutes 14–18 are near-silent (VAD speech 4–30%, energy ≈ 1× noise floor); speech resumes at 19.

| Minute | Old (temps ≤ 0.4) | Fixed |
|---|---|---|
| 12–13 | correct | identical |
| 14–18 | "Đi Đi Đi…" loop starting at 14 | empty / real sentences at 15–16; a few fillers ("ừ ừ à") at 18 |
| 19–21 (speech) | **still "Đi Đi Đi…"** | correct lecture text ("Ok, now we take a look at number 2…") |
| Run time (CPU) | 3981 s | 980 s |


### VAD word loss (2026-11-30, same `IMG_3736.MOV` 12:00–22:00, preset "Mặc Định" + loop fix)

Words per minute:

| Minute | VAD off | VAD on, old cutting (`clip_timestamps`) | VAD on, energy-based cutting (reverted) | **VAD on, no cutting + 2-evidence post-filter (current)** |
|---|---|---|---|---|
| 15–18 (near silence) | a few real lines + "ừ à" | "Hãy subscribe…" hallucinations | "ừ…" + "Hãy subscribe…" | "ừ ừ ừ…" fillers, no "subscribe" |
| 19 | 98 | 37 | 0 | 61 |
| 20 | 84 | **0** | 0 | 78 |
| 21 | 142 | 143 | hallucination | 123 |

Conclusion: the word loss with VAD on came from cutting audio by VAD before decoding. Cutting is now disabled (`VAD_CLIP_AUDIO = False`). VAD only post-checks, and a word outside VAD speech is removed only with a second piece of evidence (Whisper `no_speech_prob`/`avg_logprob`, energy ≤ 1.5× noise floor, or hallucination/loop text). Remaining: filler loops ("ừ ừ ừ") in near-silent stretches, which `subtitle clean` / "Xoá từ đệm" removes.

### Summary Statistics
- **Total tests**: 41 (35 unit/CLI-runner tests + 6 E2E subprocess tests), 100% pass, 22.96 s.
- **Coverage notes**: Whisper inference itself is verified only by the manual real-media run above. Unit tests cover the range/keep logic with a fake service, so they stay fast and model-free. `rechunk --method llm` is not exercised (it needs an LLM API config).
