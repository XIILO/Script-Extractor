---
name: "cli-anything-script-extractor"
description: "Headless CLI for Script Extractor Studio: make captions/subtitles from video or audio with Whisper CTranslate2 + FireRedVAD (whole file, a Mark In/Out range, or marked language regions), then clean, rechunk, snap, change letter case, edit and export SRT/VTT/TXT/JSON (whole or one range); export a range as video+audio, video only or audio only (copy/WAV/MP3); manage .sesproj projects, timelines and markers. Use when asked to transcribe, caption, subtitle, fix/re-time subtitles, or cut/export part of a video or its audio."
---

# cli-anything-script-extractor

Headless CLI for **Script Extractor Studio** (`Speech-To-Text-Ctranslate2_GPU`). It calls the same `src/` engines as the GUI (no Qt), so results match the app. Every command supports `--json`.

**Executable:** `dist\Script Extractor\cli-anything-script-extractor.exe` (built) or `.venv\Scripts\cli-anything-script-extractor.exe` (source checkout). Always pass `--json` and parse stdout (UTF-8).

## Recipe: video → finished captions

```bash
CLI=cli-anything-script-extractor
$CLI --json doctor                                                     # once: device (cpu/cuda), models, VAD
$CLI --json transcribe run SRC.mp4 --language vi -f json -o raw.json   # 1. speech-to-text (keep JSON!)
$CLI --json --subtitle raw.json subtitle clean -o clean.json           # 2. drop fillers + Whisper hallucinations
$CLI --json --subtitle clean.json subtitle rechunk --audio SRC.mp4 --merge-runs -o rechunk.json  # 3. re-split on breathing pauses
$CLI --json --subtitle rechunk.json subtitle snap -o snap.json         # 4. close gaps <= 800ms
$CLI --json --subtitle snap.json subtitle export -o final.srt          # 5. deliver
```

## Recipe: "export the clip from 1:00 to 1:20 (video only / audio only / with captions)"

```bash
$CLI --json media export SRC.mov --mode video_only --in 1:00 --out 1:20 -o clip_nosound.mov
$CLI --json media export SRC.mov --mode audio_mp3  --in 1:00 --out 1:20 -o clip.mp3
$CLI --json --subtitle snap.json subtitle export --in 1:00 --out 1:20 -o clip.srt   # times rebased to 0 = matches the clip
```

## Rules that matter

1. **Every call is a fresh session.** Mutating subtitle commands (`edit`, `split`, `merge`, `snap`, `rechunk`, `clean`, `replace`, `delete`, `case`) take `-o FILE` or `--in-place`. Without one, the result has `"saved": null` plus a `"warning"`, and the change is **lost**. Passing both is an error.
2. **Keep `.json` as the working format until the final export.** JSON keeps per-word timings (`words`), which `rechunk` needs for accurate splits. SRT/VTT drop them. Text edits keep `words` in sync: same word count keeps the timings, a different count drops them for that block.
3. **Pass an explicit `--language` when you know it** (`vi`, `en`, ...). It is the fastest option, and an explicit code enables the punctuation prompt. **Never force `en` on audio that contains Vietnamese**: Whisper then translates or summarises the Vietnamese into English and the content is lost. The reverse is safe: `vi` transcribes English sentences correctly. So for Vietnamese + English (code-switching), use `vi`.
   - `auto` (default) probes up to 6 speech windows across the whole file (middle, start and end first), not just the first 30 s. One language → the whole file uses that code. Vietnamese + English → the whole file uses `vi`. Other mixes → split by language regions. The probe stops early once 2 windows agree on a non-English language. Only-English files are always probed fully, so a Vietnamese passage can't be missed. Whole-file probe results are cached per file and model (`cache/language_probe/`), so re-running the same file skips the probe. The probe uses the `small` model next to the main model when present (~2.5 s/window on CPU instead of ~10.5 s, same decisions in tests), so `auto` on a 102 s Vi+En video took 77 s versus 64 s for an explicit `--language vi`, with identical output.
   - `auto_vad` does the same probe first. If it finds Vietnamese, it runs the whole file in `vi`; otherwise it scans every sentence (slow on CPU) and splits by region.
   - `--lang-region` is for when you know the boundaries. Each region is cut with ±1.5 s padding so words at the edges aren't clipped.
4. **Leave `--cpu-threads` unset**: it defaults to the number of physical cores. On a 4-core/8-thread CPU, 4 threads were ~15% faster than 8 with identical output. **Short runs are dominated by fixed cost** (model load, startup). `--in/--out` pays off only on long files: Whisper still hears the range plus ±10 s of context, so a 20 s range in a 102 s file took 60 s versus 65 s for the whole file (CPU, `large-turbo-v3`). On long files the work scales with the audio heard, so a short range there saves most of the time. Check `doctor` first: `device: cpu` means everything is several times slower than on a GPU.
5. **Indices are 0-based and shift.** Subtitle indices change after `merge`/`split`/`delete`/`rechunk`/`clean`. Markers are kept sorted by start time, so adding a marker earlier on the timeline renumbers the others. Re-run `subtitle list` / `marker list` before acting by index.
6. **`media export` without `-o` writes next to the source file**, using the GUI naming pattern `<name>[_audio|_video_nosound]_<In>-<Out>.<ext>`. Pass `-o` (or use `timeline export -o DIR`) if the source folder belongs to the user.

## Time values

Every time option (`--in/--out`, which are aliases of `--start-ms/--end-ms`, plus `marker add/edit` and `--lang-region`) accepts `80000` (ms), `80s`, `1.5s`, `250ms`, `1:20`, `01:20.5` or `00:01:20,500`.

## Commands

### `doctor`
`$CLI --json doctor` returns `{"ok", "device", "checks":[{"name","ok","detail","hint"?}]}` covering ctranslate2, nvidia_driver, cublas, cuda_device, pyav, whisper_models, firered_vad and mms_forced_aligner. The exit code is 1 only when a required piece (ctranslate2/pyav/models) is missing.

### `transcribe run SRC`
- `--model`: `small`, `large-turbo-v3` (default), a full label from `models list`, or a model directory. An unknown name fails and lists the models that exist.
- `--language`: `auto` (default) | `vi` | `en` | ... | `auto_vad` | `multi`.
- `--forced-align`: align exact word timestamps (~15–25 ms) using the offline MMS-300M ONNX forced aligner (`models/aligner/mms_fa`), skipping Whisper DTW.
- `--offset-start-ms` / `--offset-end-ms`: shift block start/end timestamps in ms (default start `0`, default end `+350` ms, matching GUI).
- `--in / --out`: Mark In/Out, using the GUI's region logic. Whisper hears ±10 s of context so it doesn't invent text, only words inside the range are kept, and times stay in source time (clamped to the range).
- `--lang-region IN-OUT:LANG` (repeatable, e.g. `--lang-region 0:00-1:02:en --lang-region 1:02-1:42:vi`): the GUI's "marked language regions". Each region is transcribed separately with its own language, and gaps between regions use `--language`. It cannot be combined with `--in/--out`.
- `--max-words` (default 15) / `--max-lines` (default 2): same defaults as the GUI.
- `-f srt|vtt|txt|json`, `-o FILE`. The result includes `chunks` (with `words`), `chunk_count`, `elapsed_sec` (real wall time of inference), `audio_duration_sec` (audio actually decoded, context included), `model`, `language` and `range_ms`.

### `media`
| Command | Purpose |
|---|---|
| `probe SRC` | `duration_ms`, `has_video` / `has_audio`, codecs |
| `export SRC --mode M [--in --out] [-o FILE]` | Same 5 modes as the GUI Export menu. `media_copy` = video+audio stream copy. `video_only` = video without sound. `audio_copy` = original audio, no re-encode (.m4a/.aac...). `audio_wav`, `audio_mp3`. Video copy starts at the keyframe before In, so it may be a few hundred ms longer. |
| `cut SRC --in --out -o OUT` | Older shortcut: `.wav` output = PCM, anything else = video+audio copy |

### `subtitle …` (load with global `--subtitle FILE`, accepts .srt/.vtt/.json)
Scope options: `snap`, `clean`, `rechunk` and `case` accept `--in/--out` or `--marker N`. This is the GUI's "In/Out (N câu)" scope: blocks that overlap the range. The result then includes a `scope` object.

| Command | Purpose |
|---|---|
| `info`, `list [--limit N --offset N]` | Inspect blocks (index, start/end ms, text, locked, disabled) |
| `clean [--no-fillers] [--no-hallucinations]` | Remove filler words (ờ, ừm, à, uh, um, ...) and drop hallucinated or repetition-loop blocks. `dropped_blocks` lists each with a reason. |
| `rechunk` | Same engine as the GUI Rechunk dialog (see below) |
| `snap [--gap-ms 800] [--mode out\|in\|center]` | Close gaps ≤ gap-ms: `out` extends previous end (default), `in` pulls next start, `center` meets in the middle |
| `case sentence\|title\|upper\|lower` | Same as the GUI "Kiểu chữ" menu. `sentence` capitalises the first letter of each caption line and lowers the rest. `title` capitalises each word without breaking apostrophes (`Don't`, not `Don'T`). |
| `edit IDX [--text T] [--start-ms] [--end-ms] [--lock/--unlock] [--disable/--enable]` | Edit one block (locked blocks refuse edits) |
| `split IDX --at-ms MS`, `merge IDX IDX...`, `delete IDX...` | Structural edits |
| `replace FIND REPL [--regex] [--match-case]` | Find/replace |
| `ai-fix-markers [--marker N]` | Fix misheard words or drop hallucinations in range markers using their `--note` comment via LLM (`--project` required) |
| `export -o FILE [-f fmt] [--in --out \| --marker N] [--keep-time] [--metadata]` | Write the whole file, or one range like the GUI's range export: blocks are cut at the range edges, fragments < 20 ms are dropped, and times are rebased to 0 unless `--keep-time`. Disabled blocks are skipped. `--metadata` (TXT) prepends `Audio/Path/Createdate/Size/Length` when `--project` has source media. When `--project` has markers, SRT/VTT/TXT exports include `# [MARKER ...]` / `NOTE` AI comments. |

**`rechunk` methods:**
- `--method smart` (default when `--audio` is given) splits on breathing pauses measured from the source audio/video. By default it only splits inside existing blocks. **Add `--merge-runs`** to merge fragmented runs first and re-split them. **Add `--forced-align`** to re-align exact word timestamps with MMS-300M ONNX before splitting. Tunables: `--pause-ms 120`, `--drop-ratio 0.45`, `--hybrid-max-words 16`, `--vad`, `--no-protect-connectors`.
- `--method text` (default without audio) re-flows by words, lines and reading speed: `--preset shorts|youtube|netflix`, `--max-words`, `--max-lines`, `--max-chars-per-line`, `--no-punctuation`.
- `--method llm` splits by meaning. It needs the app's LLM API config (`config/ai_chat_api.json`).
- `--scene-cut` aligns block edges to video cuts. Locked/disabled blocks are never moved.

### Projects, timeline and markers (`--project FILE.sesproj`, auto-saved after each change unless `--no-autosave`)
```bash
$CLI --json project new --name "Ep 01" -o ep01.sesproj
$CLI --json --project ep01.sesproj timeline clip-add video.mp4 --at-ms 0
$CLI --json --project ep01.sesproj marker add --in 1:00 --out 1:20 --name "Intro"   # no --out = point marker
$CLI --json --project ep01.sesproj marker edit 0 --name "Intro v2" --note "..." --color "#F44336"
$CLI --json --project ep01.sesproj marker edit 0 --lock            # locked = cannot edit/remove (unlock: --unlock)
$CLI --json --project ep01.sesproj timeline export --marker 0 --mode audio_wav -o out_dir
$CLI --json --project ep01.sesproj --subtitle subs.json subtitle export --marker 0 -o intro.srt
```
- `timeline export` follows the GUI's "Xuất vùng marker này" / In/Out export. Timeline time is converted to media time using each clip's trim (`in_ms`) and speed. Disabled clips are skipped, linked V1+A1 clips are exported once, and when several clips fall in the range the files are numbered `01_`, `02_`. Stream copy ignores clip speed, so the result carries a `warning` when a clip is sped up or slowed down.
- `--marker N` needs a range marker. A point marker is an error.
- Running the CLI with no command opens a REPL, where state persists and `session undo|redo|status` work.

## Output contract

- Success: a JSON object on stdout, exit 0. Mutations include `"saved": {"output", "format", "exported_blocks", "size_bytes"}` or `"saved": null` + `"warning"`.
- Error: `{"error": "<message>", "type": "<ExceptionType>"}` on stdout, exit 1. Messages say what to change (missing `--audio`, unknown model plus the list, locked marker, point marker used as a range, conflicting options...).
- Word timings are objects: `{"start": 12.34, "end": 12.6, "word": "hello"}`, with seconds as floats.

## Known engine behaviours (not CLI bugs)

- `merge` lower-cases the first letter of the merged-in text ("All right. okay,").
- `rechunk` capitalises sentence starts. It can occasionally leave a 5–10 ms overlap or a block slightly over `--hybrid-max-words`. Run `snap` afterwards, and spot-check with `subtitle list`.
- In an In/Out range, a word whose midpoint falls inside the range is kept even if its sentence started earlier (e.g. a lone "6," at the In point). Trim it with `edit` or `delete`.
- English words inside Vietnamese sentences ("photo editing software", "soft skin") usually come out right in `vi` mode. Rare terms or fast speech can still be transcribed phonetically: this is a model limit, not a language-selection bug.
