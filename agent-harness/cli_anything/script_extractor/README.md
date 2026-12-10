# cli-anything-script-extractor

Headless, agent-native CLI harness for **Script Extractor Studio** (`Speech-To-Text-Ctranslate2_GPU`).

## Features

- **100% Headless**: Runs directly against `src/core`, `src/engines`, `src/services`, `src/processors`, and `src/audio` with zero Qt/GUI dependency. It uses the same engines as the GUI, so results match.
- **Agent-Ready JSON**: Pass `--json` to any command for machine-readable output. Errors are `{"error", "type"}` with exit code 1.
- **Interactive REPL**: Run `cli-anything-script-extractor` with no arguments for a `ReplSkin` shell with undo/redo. State persists between commands.
- **Full Workflow Coverage**:
  - `doctor`: Checks models, PyAV, FireRedVAD and the NVIDIA driver/cuBLAS/CUDA chain, and says why the GPU is unavailable.
  - `models`: Lists CTranslate2 Whisper models and the CUDA/CPU runtime status.
  - `media`: Probes media and exports an In/Out range in the GUI's 5 modes (video+audio, video only, original audio, WAV, MP3).
  - `transcribe`: Runs Whisper CTranslate2 + FireRedVAD to SRT/VTT/TXT/JSON on the whole file, on a Mark In/Out range (same ±10 s context logic as the GUI), or per marked language region (`--lang-region`).
  - `subtitle`: Inspect, `clean` (fillers + hallucinations), `rechunk` (smart/text/llm, same engine as the GUI dialog), snap, `case` (same logic as the GUI "Kiểu chữ" menu), edit, split, merge, replace, delete, and export (whole file or one range, rebased to 0). `snap`/`clean`/`rechunk`/`case` accept an In/Out or marker scope. Mutations save with `-o FILE` / `--in-place`.
  - `project` & `pool`: Create, open, inspect and save `.sesproj` files and manage Media Pool assets.
  - `timeline` & `marker`: Multi-track `C`/`V`/`A` sequences, clips, speed, enable/disable; markers with edit/lock; `timeline export` of an In/Out or marker range (timeline → media time through clip trim and speed, like the GUI).
- Times accept `80000`, `80s`, `1:20`, `00:01:20,500`.
  - `session`: Undo/redo and session state (REPL).

## Install & run

```powershell
# From the repo root, inside the project venv (Python 3.11)
.venv\Scripts\pip install -e agent-harness
.venv\Scripts\cli-anything-script-extractor --json doctor
```

The packaged build ships `dist\Script Extractor\cli-anything-script-extractor.exe` (built by `tools/build/build_pipeline.py` from `STT_App.spec`).

## Tests

```powershell
cd agent-harness
..\.venv\Scripts\python -m pytest cli_anything/script_extractor/tests -q
```

See `tests/TEST.md` for coverage and the latest results, and `skills/SKILL.md` for the agent-facing guide (recipes, rules and the output contract).
