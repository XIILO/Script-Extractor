# -*- coding: utf-8 -*-
"""Headless bridge to Script Extractor Studio core/services/engines (zero Qt imports)."""
from __future__ import annotations

import logging
import os
import sys
import time
from pathlib import Path
from typing import Any


def get_repo_root() -> Path:
    env_root = os.environ.get("SCRIPT_EXTRACTOR_ROOT", "").strip()
    if env_root:
        return Path(env_root).resolve()
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    # .../agent-harness/cli_anything/script_extractor/utils/backend.py -> repo root
    return Path(__file__).resolve().parents[4]


def ensure_project_env() -> Path:
    """Ensure repo root is on sys.path and CUDA/CTranslate2 DLL dirs are registered on Windows."""
    root = get_repo_root()
    if getattr(sys, "frozen", False):
        if sys.platform == "win32" and hasattr(os, "add_dll_directory"):
            internal_dir = Path(getattr(sys, "_MEIPASS", str(root / "_internal")))
            for sub in ("", "av.libs", "ctranslate2", "onnxruntime/capi", "numpy.libs"):
                d = internal_dir / sub if sub else internal_dir
                if d.is_dir():
                    try:
                        os.add_dll_directory(str(d))
                    except OSError:
                        pass
        return root

    root_str = str(root)
    if root_str not in sys.path:
        sys.path.insert(0, root_str)

    if sys.platform == "win32" and hasattr(os, "add_dll_directory"):
        candidates = [
            root,
            root / ".venv" / "Lib" / "site-packages" / "nvidia" / "cublas" / "bin",
            Path(sys.prefix) / "Lib" / "site-packages" / "nvidia" / "cublas" / "bin",
        ]
        for d in candidates:
            if d.is_dir():
                try:
                    os.add_dll_directory(str(d))
                except OSError:
                    pass
    return root


def configure_headless_logging(quiet: bool = False) -> None:
    """Prevent console logger pollution when --json output is requested."""
    ensure_project_env()
    from src.core.logger import logger

    if quiet:
        for h in list(logger.handlers):
            if isinstance(h, logging.StreamHandler) and getattr(h, "stream", None) in (sys.stdout, sys.stderr):
                h.setLevel(logging.CRITICAL + 1)


def _available_onnx_providers() -> list[str]:
    try:
        import onnxruntime as ort
        return list(ort.get_available_providers())
    except Exception:
        return []


def list_models() -> dict[str, Any]:
    """Return available ASR models, aligner/VAD status, and hardware capability."""
    ensure_project_env()
    from src.core.types import RuntimePaths
    from src.engines.base_engine import BaseCTranslate2Engine
    from src.engines.ctc_aligner import CTCForcedAligner
    from src.engines.firered_vad import FireRedVadEngine
    from src.engines.model_manager import ModelManager

    paths = RuntimePaths.detect()
    mgr = ModelManager(paths.model_dir)
    models = mgr.scan_available_models()
    cuda_ok = BaseCTranslate2Engine.is_cuda_available()
    display_map = ModelManager.build_display_names(list(models.keys()))
    items = [
        {
            "label": label,
            "display_name": display_map.get(label, label),
            "size": info.get("size", ""),
            "path": info.get("path", ""),
        }
        for label, info in models.items()
    ]
    return {
        "model_dir": paths.model_dir,
        "cuda_available": bool(cuda_ok),
        "default_device": "cuda" if cuda_ok else "cpu",
        "onnx_providers": _available_onnx_providers(),
        "forced_aligner_available": bool(CTCForcedAligner.is_available(paths.model_dir)),
        "vad_available": bool(FireRedVadEngine.is_downloaded()),
        "count": len(items),
        "models": items,
    }


def download_aligner() -> dict[str, Any]:
    """Tải và kiểm tra SHA-256 gói căn mốc từng từ (MMS-300M ONNX) nếu máy chưa có."""
    ensure_project_env()
    from src.core.types import RuntimePaths
    from src.engines.ctc_aligner import CTCForcedAligner

    model_dir = RuntimePaths.detect().model_dir
    already = CTCForcedAligner.is_available(model_dir)
    target_dir = CTCForcedAligner.ensure_downloaded(model_dir)
    return {
        "available": CTCForcedAligner.is_available(model_dir),
        "already_present": bool(already),
        "path": target_dir,
    }


def get_settings() -> dict[str, Any]:
    """Đọc cấu hình Rechunk và Cắt & Gộp hiện tại (Single Source of Truth chung với GUI)."""
    ensure_project_env()
    from src.core.system_settings import SystemSettingsManager
    from src.core.types import RuntimePaths
    from src.engines.ctc_aligner import CTCForcedAligner
    from src.engines.firered_vad import FireRedVadEngine

    mgr = SystemSettingsManager()
    reload = getattr(mgr, "reload", None)
    if callable(reload):
        try:
            reload()  # GUI có thể vừa lưu cài đặt trong lúc CLI/REPL còn mở
        except Exception:
            pass
    s = mgr.settings
    return {
        "settings_schema_version": getattr(s, "settings_schema_version", 2),
        "auto_rechunk_after_generate": bool(getattr(s, "auto_rechunk_after_generate", True)),
        "snap_gap_ms": int(getattr(s, "snap_gap_ms", 800)),
        "snap_mode": str(getattr(s, "snap_mode", "out") or "out"),
        "rechunk_config": mgr.get_rechunk_config(
            has_audio=True,
            vad_available=FireRedVadEngine.is_downloaded(),
            mms_available=CTCForcedAligner.is_available(RuntimePaths.detect().model_dir),
        ),
        "block_edit_config": mgr.get_block_edit_config(),
        "config_path": getattr(mgr, "config_path", ""),
        "config_read_ok": not bool(getattr(mgr, "last_load_error", "")),
        "config_error": getattr(mgr, "last_load_error", "") or None,
    }


def update_block_edit_settings(**updates: Any) -> dict[str, Any]:
    """Cập nhật cài đặt Cắt & Gộp (C / Ctrl+B / Ctrl+J / sửa chữ) lưu chung với GUI."""
    ensure_project_env()
    from src.core.system_settings import SystemSettingsManager

    mgr = SystemSettingsManager()
    reload = getattr(mgr, "reload", None)
    if callable(reload):
        try:
            reload()
        except Exception:
            pass
    cur = mgr.get_block_edit_config()
    changed: dict[str, Any] = {}
    for k, v in updates.items():
        if v is not None and k in cur:
            cur[k] = v
            changed[k] = v
    mgr.settings.block_edit_config = cur
    mgr.save()
    return {"updated": changed, "block_edit_config": mgr.get_block_edit_config()}


def update_rechunk_settings(**updates: Any) -> dict[str, Any]:
    """Cập nhật cài đặt Rechunk lưu chung với GUI."""
    ensure_project_env()
    from src.core.system_settings import SystemSettingsManager

    mgr = SystemSettingsManager()
    reload = getattr(mgr, "reload", None)
    if callable(reload):
        try:
            reload()
        except Exception:
            pass
    cur = dict(getattr(mgr.settings, "rechunk_config", None) or {})
    changed: dict[str, Any] = {}
    for k, v in updates.items():
        if v is None:
            continue
        if k == "auto_rechunk_after_generate":
            mgr.settings.auto_rechunk_after_generate = bool(v)
            changed[k] = bool(v)
        elif k == "snap_gap_ms":
            mgr.settings.snap_gap_ms = int(v)
            cur["snap_gap_ms"] = int(v)
            changed[k] = int(v)
        elif k == "snap_mode":
            mgr.settings.snap_mode = str(v)
            cur["snap_mode"] = str(v)
            changed[k] = str(v)
        else:
            cur[k] = v
            changed[k] = v
    mgr.settings.rechunk_config = cur
    mgr.save()
    return {"updated": changed, "rechunk_config": mgr.get_rechunk_config(has_audio=True, vad_available=True, mms_available=True)}


def doctor() -> dict[str, Any]:
    """Kiểm tra môi trường chạy và nói rõ vì sao GPU không dùng được (agent không đoán được từ cuda_available=false)."""
    import glob
    import shutil
    import subprocess

    ensure_project_env()
    checks: list[dict[str, Any]] = []

    def add(name: str, ok: bool, detail: str, hint: str = "") -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail, **({"hint": hint} if hint and not ok else {})})

    try:
        import ctranslate2
        add("ctranslate2", True, f"version {ctranslate2.__version__}")
    except Exception as ex:
        ctranslate2 = None
        add("ctranslate2", False, str(ex), "Cài lại dependency: .venv\\Scripts\\pip install -r requirements.txt")

    # Thứ tự kiểm tra theo chuỗi phụ thuộc: driver -> DLL cuBLAS -> CTranslate2 thấy GPU
    sys32 = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
    has_driver = os.path.isfile(os.path.join(sys32, "nvcuda.dll"))
    smi = shutil.which("nvidia-smi") or (os.path.join(sys32, "nvidia-smi.exe") if os.path.isfile(os.path.join(sys32, "nvidia-smi.exe")) else None)
    gpu_info = ""
    if smi:
        try:
            gpu_info = subprocess.run([smi, "--query-gpu=name,driver_version,memory.total", "--format=csv,noheader"],
                                      capture_output=True, text=True, timeout=10).stdout.strip()
        except Exception:
            gpu_info = ""
    add("nvidia_driver", has_driver, gpu_info or ("nvcuda.dll có trong System32" if has_driver else "không có nvcuda.dll"),
        "Không thấy driver NVIDIA: máy không có GPU NVIDIA hoặc chưa cài driver. Whisper sẽ chạy CPU (chậm hơn 5-10 lần).")

    root = get_repo_root()
    dll_dirs = [Path(getattr(sys, "_MEIPASS", root / "_internal"))] if getattr(sys, "frozen", False) else [
        root, root / ".venv" / "Lib" / "site-packages" / "nvidia" / "cublas" / "bin",
        Path(sys.prefix) / "Lib" / "site-packages" / "nvidia" / "cublas" / "bin"]
    cublas = [p for d in dll_dirs for p in glob.glob(str(d / "cublas64_*.dll"))]
    add("cublas", bool(cublas), cublas[0] if cublas else "không tìm thấy cublas64_*.dll",
        "Thiếu cuBLAS: .venv\\Scripts\\pip install nvidia-cublas-cu12 (bản build copy DLL vào _internal).")

    cuda_n = 0
    if ctranslate2 is not None:
        try:
            cuda_n = ctranslate2.get_cuda_device_count()
        except Exception:
            cuda_n = 0
    add("cuda_device", cuda_n > 0, f"{cuda_n} GPU CUDA",
        "CTranslate2 không thấy GPU: kiểm tra driver và cuBLAS ở trên." if has_driver else "Không có driver NVIDIA.")

    try:
        import av
        add("pyav", True, f"version {av.__version__} (giải mã audio/video)")
    except Exception as ex:
        add("pyav", False, str(ex), "Thiếu PyAV: không đọc được media.")

    models = list_models()
    add("whisper_models", models["count"] > 0,
        ", ".join(m["label"].rsplit(" - ", 1)[-1] for m in models["models"][:8]) or f"không có model trong {models['model_dir']}",
        f"Đặt model TinyASR/STT vào {models['model_dir']}.")

    try:
        from src.engines.firered_vad import FireRedVadEngine
        vad_ok = FireRedVadEngine.is_downloaded()
        add("firered_vad", vad_ok, "đã có model" if vad_ok else "chưa có model",
            "VAD tắt: --no-vad vẫn chạy được; mở app GUI một lần để tải FireRedVAD (cần cho auto_vad, rechunk --vad).")
    except Exception as ex:
        add("firered_vad", False, str(ex))

    try:
        ort_provs = _available_onnx_providers()
        add("onnxruntime", bool(ort_provs), ", ".join(ort_provs) if ort_provs else "không khả dụng",
            "Cài đặt onnxruntime-gpu hoặc onnxruntime để chạy VAD & Forced Alignment.")
    except Exception as ex:
        add("onnxruntime", False, str(ex))

    try:
        from src.core.types import RuntimePaths
        from src.engines.ctc_aligner import CTCForcedAligner
        fa_ok = CTCForcedAligner.is_available(RuntimePaths.detect().model_dir)
        add("mms_forced_aligner", fa_ok, "đã có model" if fa_ok else "chưa tải (tự tải lần đầu)",
            "Chạy 'models download-aligner' hoặc bật --forced-align để tự tải gói căn mốc từ (~303 MB).")
    except Exception as ex:
        add("mms_forced_aligner", False, str(ex))

    return {
        "ok": all(c["ok"] for c in checks if c["name"] in ("ctranslate2", "pyav", "whisper_models")),
        "device": "cuda" if cuda_n > 0 else "cpu",
        "app_root": str(root),
        "frozen": bool(getattr(sys, "frozen", False)),
        "checks": checks,
    }


def probe_media(path: str) -> dict[str, Any]:
    """Probe media duration, video/audio stream presence, and file size."""
    ensure_project_env()
    from src.audio import media_io

    resolved = media_io.resolve_media_path(path)
    if not resolved or not os.path.isfile(resolved):
        raise FileNotFoundError(f"Media file not found: {path}")

    duration_ms = int(media_io.get_accurate_audio_duration_ms(resolved) or 0)
    streams = media_io.probe_media_streams(resolved) or {}
    return {
        "path": resolved,
        "name": os.path.basename(resolved),
        "size_bytes": os.path.getsize(resolved),
        "duration_ms": duration_ms or int(streams.get("duration_ms") or 0),
        "duration_sec": round((duration_ms or int(streams.get("duration_ms") or 0)) / 1000.0, 3),
        "has_video": bool(streams.get("has_video", False)),
        "has_audio": bool(streams.get("has_audio", False)),
        "video_codec": streams.get("video_codec") or "",
        "audio_codec": streams.get("audio_codec") or "",
    }


def inspect_media_acoustics(
    media_path: str,
    *,
    start_ms: int | None = None,
    end_ms: int | None = None,
    min_pause_ms: int = 120,
    min_speech_ms: int = 60,
    drop_ratio_min: float = 0.50,
    profile_step_ms: int | None = None,
) -> dict[str, Any]:
    """Phân tích sóng âm thuần năng lượng + đạo hàm bậc 1/2 (không qua VAD) cho AI/CLI."""
    ensure_project_env()
    from src.audio import acoustic_inspector, media_io

    resolved = media_io.resolve_media_path(media_path)
    if not resolved or not os.path.isfile(resolved):
        raise FileNotFoundError(f"Media file not found: {media_path}")

    env = acoustic_inspector.load_envelope_for_file(resolved)
    report = acoustic_inspector.analyze_envelope(
        env,
        start_ms=start_ms,
        end_ms=end_ms,
        min_pause_ms=min_pause_ms,
        min_speech_ms=min_speech_ms,
        drop_ratio_min=drop_ratio_min,
        profile_step_ms=profile_step_ms,
    )
    return {"path": resolved, "name": os.path.basename(resolved), **report}


def inspect_media_words(
    media_path: str,
    *,
    start_ms: int | None = None,
    end_ms: int | None = None,
    with_acoustics: bool = False,
) -> dict[str, Any]:
    """Đọc mốc thời gian gốc từng từ (MMS/Whisper) từ word_timing_store của tệp media."""
    ensure_project_env()
    from src.audio import acoustic_inspector, media_io
    from src.services import word_timing_store

    resolved = media_io.resolve_media_path(media_path)
    if not resolved or not os.path.isfile(resolved):
        raise FileNotFoundError(f"Media file not found: {media_path}")
    if start_ms is not None and end_ms is not None and end_ms <= start_ms:
        raise ValueError(f"Khoảng không hợp lệ: Out ({end_ms}ms) phải lớn hơn In ({start_ms}ms).")

    words, aligned_source, mms_ranges = word_timing_store.load_with_meta(resolved)
    env = acoustic_inspector.load_envelope_for_file(resolved) if (with_acoustics and words) else None
    payload = acoustic_inspector.format_raw_words(
        words,
        aligned_source,
        mms_ranges,
        start_ms=start_ms,
        end_ms=end_ms,
        envelope=env,
    )
    out: dict[str, Any] = {"path": resolved, "name": os.path.basename(resolved), **payload}
    if not payload["cached"]:
        out["hint"] = (
            "Chưa có cache mốc từng từ cho tệp này. "
            "Chạy 'transcribe run <audio>' hoặc 'subtitle align --audio <audio>' để tạo."
        )
    return out


def cut_media(media_path: str, start_ms: int, end_ms: int, output_path: str) -> dict[str, Any]:
    """Extract a WAV segment or perform a lossless container cut."""
    ensure_project_env()
    from src.audio import media_io

    resolved = media_io.resolve_media_path(media_path)
    if not resolved or not os.path.isfile(resolved):
        raise FileNotFoundError(f"Media file not found: {media_path}")
    if end_ms <= start_ms:
        raise ValueError(f"end_ms ({end_ms}) must be greater than start_ms ({start_ms})")

    out_abs = os.path.abspath(output_path)
    os.makedirs(os.path.dirname(out_abs) or ".", exist_ok=True)
    ext = os.path.splitext(out_abs)[1].lower()

    if ext == ".wav":
        ok = media_io.extract_segment_to_wav(resolved, int(start_ms), int(end_ms), out_abs)
        method, msg = "wav_pcm", ""
    else:
        # lossless_cut_media trả (ok, thông báo): coi cả tuple là ok thì nuốt mất lý do lỗi thật của engine
        ok, msg = media_io.lossless_cut_media(resolved, int(start_ms), int(end_ms), out_abs)
        method = "lossless_cut"

    if not ok or not os.path.isfile(out_abs):
        raise RuntimeError(msg or f"Failed to cut media segment [{start_ms}..{end_ms}ms] -> {out_abs}")

    return {
        "source": resolved,
        "output": out_abs,
        "start_ms": int(start_ms),
        "end_ms": int(end_ms),
        "duration_ms": int(end_ms - start_ms),
        "method": method,
        "size_bytes": os.path.getsize(out_abs),
    }


EXPORT_MODES = ("media_copy", "video_only", "audio_copy", "audio_wav", "audio_mp3")


def export_media(src_path: str, mode: str, start_ms: int | None, end_ms: int | None,
                 output_path: str | None = None, *, output_dir: str | None = None,
                 name_prefix: str = "") -> dict[str, Any]:
    """Xuất đoạn media theo đúng 5 chế độ của menu Xuất trên timeline GUI (AppWindow._export_timeline_media).

    media_copy / video_only: stream copy (không render lại, video neo từ keyframe trước điểm In).
    audio_copy: audio gốc không nén lại; audio_wav / audio_mp3: chuyển định dạng.
    Không có -o thì đặt tên cạnh file nguồn theo mẫu của GUI: <tên><_audio|_video_nosound>_<In>-<Out><đuôi>.
    """
    ensure_project_env()
    from src.audio import media_io

    if mode not in EXPORT_MODES:
        raise ValueError(f"--mode phải là một trong: {', '.join(EXPORT_MODES)}")
    resolved = media_io.resolve_media_path(src_path)
    if not resolved or not os.path.isfile(resolved):
        raise FileNotFoundError(f"Media file not found: {src_path}")

    probe = media_io.probe_media_streams(resolved) or {}
    dur = int(probe.get("duration_ms") or media_io.get_accurate_audio_duration_ms(resolved) or 0)
    s = max(0, int(start_ms or 0))
    e = int(end_ms) if end_ms is not None else dur
    if dur:
        e = min(e, dur)
    if e <= s:
        raise ValueError(f"Khoảng In/Out không hợp lệ: [{s}..{e}]ms (file dài {dur}ms).")
    if mode == "video_only" and not probe.get("has_video"):
        raise ValueError("Tệp nguồn không có luồng video (đây là tệp âm thanh thuần).")
    if mode.startswith("audio_") and not probe.get("has_audio"):
        raise ValueError("Tệp nguồn không có luồng âm thanh.")

    if not output_path:
        src_ext = os.path.splitext(resolved)[1] or ".mp4"
        ext, tag = {
            "audio_wav": (".wav", "_audio"), "audio_mp3": (".mp3", "_audio"),
            "audio_copy": (probe.get("audio_ext") or ".m4a", "_audio"),
            "video_only": (src_ext, "_video_nosound"),
        }.get(mode, (src_ext, ""))

        def _tag(ms: int) -> str:
            sec = ms / 1000.0
            return f"{int(sec // 60):02d}m{sec % 60:05.2f}s".replace(".", "_")

        stem = os.path.splitext(os.path.basename(resolved))[0]
        output_path = os.path.join(output_dir or os.path.dirname(resolved),
                                   f"{name_prefix}{stem}{tag}_{_tag(s)}-{_tag(e)}{ext}")
    out_abs = os.path.abspath(output_path)
    if os.path.normcase(out_abs) == os.path.normcase(os.path.abspath(resolved)):
        raise ValueError("Không thể ghi đè lên tệp media nguồn. Hãy chọn tên khác.")

    if mode in ("media_copy", "video_only"):
        ok, res = media_io.lossless_cut_media(resolved, s, e, out_abs,
                                              stream_mode="both" if mode == "media_copy" else "video_only")
    else:
        ok, res = media_io.extract_audio_media(resolved, s, e, out_abs, audio_format=mode.split("_", 1)[1])
    if not ok:
        raise RuntimeError(res)
    final = res if isinstance(res, str) and os.path.isfile(res) else out_abs
    return {
        "source": resolved,
        "mode": mode,
        "output": final,
        "start_ms": s,
        "end_ms": e,
        "duration_ms": e - s,
        "size_bytes": os.path.getsize(final) if os.path.isfile(final) else 0,
    }


def resolve_model(query: str, available: dict[str, dict[str, str]]) -> tuple[str, str]:
    """Tìm model theo đường dẫn thư mục, label đầy đủ, hoặc tên biến thể (vd 'large-turbo-v3').

    ModelManager không ghi 'size' nên phải khớp theo label/tên thư mục. Không khớp thì báo lỗi kèm
    danh sách thay vì lặng lẽ lấy model đầu tiên: agent cần biết mình đang chạy model nào.
    """
    q = (query or "").strip()
    if not q or q.lower() == "auto":
        for lbl, info in available.items():
            if lbl.lower() == "tinyasr - tinyasr - vi":
                return lbl, info["path"]
        for lbl, info in available.items():
            if "tinyasr" in lbl.lower():
                return lbl, info["path"]
        if available:
            lbl, info = next(iter(available.items()))
            return lbl, info["path"]

    if q and os.path.isdir(q):
        abs_q = os.path.normcase(os.path.abspath(q))
        for lbl, info in available.items():
            if os.path.normcase(os.path.abspath(info.get("path", ""))) == abs_q:
                return lbl, info["path"]
        return os.path.basename(os.path.normpath(q)), os.path.abspath(q)

    q_low = q.lower()
    for lbl, info in available.items():
        variant = lbl.rsplit(" - ", 1)[-1].lower()
        base = os.path.basename(os.path.normpath(info.get("path", ""))).lower()
        if q_low in (lbl.lower(), variant, base):
            return lbl, info["path"]

    names = ", ".join(lbl.rsplit(" - ", 1)[-1] for lbl in available) or "(không có)"
    raise ValueError(f"Không tìm thấy model '{query}'. Model hiện có: {names}")




def _transcribe_range(service: Any, path: str, opts: Any, start_ms: int | None, end_ms: int | None):
    """Nhận dạng khoảng In/Out như 'Tạo phụ đề vùng' của GUI (AppWindow._run_region_jobs/_finish_marked_regions).

    Cắt đoạn kèm ngữ cảnh hai bên, SubtitleService chỉ giữ chữ nằm trong vùng (keep_ms), rồi dời giờ về theo
    media gốc và kẹp trong vùng. Trả về (chunks, audio_duration) với giờ tính trên file gốc.
    """
    from src.audio import media_io
    from src.core.types import shift_words
    from src.services.timeline_mapping import REGION_CONTEXT_MS, context_window

    dur = int(media_io.get_accurate_audio_duration_ms(path) or 0)
    s = max(0, int(start_ms or 0))
    e = int(end_ms) if end_ms is not None else dur
    if dur:
        e = min(e, dur)
    if e - s < 300:
        raise ValueError(f"Khoảng In/Out quá ngắn hoặc sai: [{s}..{e}]ms (file dài {dur}ms).")

    ps, pe = context_window(s, e, dur or (e + REGION_CONTEXT_MS))
    lead = s - ps

    wav = media_io.extract_segment_to_wav(path, ps, pe)
    if not wav or not os.path.isfile(wav):
        raise RuntimeError(f"Không cắt được đoạn âm thanh [{ps}..{pe}]ms từ {path}")
    try:
        chunks, audio_dur = service.transcribe_to_chunks(wav, opts, keep_ms=[lead, lead + e - s])
    finally:
        try:
            os.remove(wav)
        except OSError:
            pass

    off, g1, g2 = ps / 1000.0, s / 1000.0, e / 1000.0
    out = []
    cache_blocks = []
    for c in chunks:
        cs = max(g1, min(g2, float(c["start"]) + off))
        ce = max(g1, min(g2, float(c["end"]) + off))
        if ce <= cs:
            continue
        c = dict(c, start=cs, end=ce)
        if c.get("words"):
            c["words"] = shift_words(c["words"], off)
            cache_blocks.append(c)
        out.append(c)
    if cache_blocks:
        try:
            from src.core.types import SubtitleBlock
            from src.services import word_timing_store
            cache_src = "mms" if any(c.get("words_source") == "mms" for c in cache_blocks) else "whisper"
            word_timing_store.update_range(
                path,
                [SubtitleBlock.from_dict(c) for c in cache_blocks],
                source=cache_src,
            )
        except Exception:
            pass
    return out, audio_dur


def transcribe_media(
    audio_path: str,
    *,
    model_size: str = "auto",
    language: str = "auto",
    device: str = "auto",
    compute_type: str = "int8",
    output_format: str = "srt",
    output_path: str | None = None,
    vad_filter: bool = True,
    vad_threshold: float = 0.50,
    min_silence_ms: int = 120,
    speech_pad_ms: int = 300,
    max_words: int | None = None,
    max_lines: int | None = None,
    cpu_threads: int | None = None,
    start_ms: int | None = None,
    end_ms: int | None = None,
    lang_regions: list[tuple[int, int, str]] | None = None,
    forced_alignment: bool = True,
    offset_start_ms: int | None = None,
    offset_end_ms: int | None = None,
    initial_prompt: str = "",
) -> dict[str, Any]:
    """Run headless speech-to-text + VAD + Forced Alignment (cả file, vùng In/Out, hoặc vùng ngôn ngữ)."""
    ensure_project_env()
    from src.core.types import ProcessingOptions, RuntimePaths
    from src.engines.model_manager import ModelManager
    from src.processors.chunk_builder import ChunkBuilder
    from src.services.subtitle_service import SubtitleService

    resolved = os.path.abspath(audio_path)
    if not os.path.isfile(resolved):
        raise FileNotFoundError(f"Audio/video file not found: {audio_path}")

    fmt = (output_format or "srt").strip().lower()
    if fmt not in ("srt", "vtt", "txt", "json"):
        raise ValueError(f"Unsupported output format: {output_format}")

    paths = RuntimePaths.detect()
    mgr = ModelManager(paths.model_dir)
    available = mgr.scan_available_models()
    if not available:
        raise RuntimeError(f"No Whisper models found in {paths.model_dir}")

    model_label, model_path = resolve_model(model_size, available)

    lang = (language or "auto").strip().lower()
    opts = ProcessingOptions(
        # "auto" = tự dò ngôn ngữ trên toàn tệp như GUI
        language_code=None,
        output_format=fmt,
        model_label=model_label,
        model_size=model_path,
        device=device,
        compute_type=compute_type,
        cpu_threads=int(cpu_threads or 0),
        vad_filter=bool(vad_filter),
        vad_threshold=float(vad_threshold),
        min_silence_duration_ms=int(min_silence_ms),
        speech_pad_ms=int(speech_pad_ms),
        **({"max_words": int(max_words)} if max_words else {}),
        **({"max_lines": int(max_lines)} if max_lines else {}),
        **({"timestamp_offset_start": int(offset_start_ms) / 1000.0} if offset_start_ms is not None else {}),
        **({"timestamp_offset_end": int(offset_end_ms) / 1000.0} if offset_end_ms is not None else {}),
        audio_normalization=False,
        forced_alignment=bool(forced_alignment),
        custom_initial_prompt=(initial_prompt or "").strip(),
    )
    if lang != "auto":
        opts = SubtitleService.options_for_language(opts, lang)

    engine = mgr.get_engine(model_path)
    service = SubtitleService(engine=engine, chunk_builder=ChunkBuilder())
    if lang_regions and (start_ms is not None or end_ms is not None):
        raise ValueError("--lang-region và --start-ms/--end-ms không dùng chung được; chọn một.")
    t0 = time.perf_counter()
    if lang_regions:
        chunks, audio_dur = service.transcribe_to_chunks(resolved, opts, regions=[tuple(r) for r in lang_regions])
    elif start_ms is None and end_ms is None:
        chunks, audio_dur = service.transcribe_to_chunks(resolved, opts)
        if chunks:
            try:
                from src.services import word_timing_store
                cache_src = "mms" if any(c.get("words_source") == "mms" for c in chunks) else "whisper"
                word_timing_store.save(resolved, chunks, source=cache_src)
            except Exception:
                pass
    else:
        chunks, audio_dur = _transcribe_range(service, resolved, opts, start_ms, end_ms)

    written_path = ""
    if output_path:
        out_abs = os.path.abspath(output_path)
        os.makedirs(os.path.dirname(out_abs) or ".", exist_ok=True)
        service.write_output(out_abs, chunks, fmt)
        written_path = out_abs

    return {
        "audio_path": resolved,
        "range_ms": [start_ms, end_ms] if (start_ms is not None or end_ms is not None) else None,
        "model": model_label,
        "device": device,
        "language": lang,
        "format": fmt,
        "output_path": written_path,
        # transcribe_to_chunks trả độ dài audio đã nghe (gồm ±10s ngữ cảnh khi có In/Out), không phải thời gian chạy
        "elapsed_sec": round(time.perf_counter() - t0, 3),
        "audio_duration_sec": round(float(audio_dur), 3),
        "forced_alignment": bool(forced_alignment),
        "chunk_count": len(chunks),
        "chunks": chunks,
    }


# ---------------------------------------------------------------------------
# Update / Version management (tái sử dụng src.services.updater_service)
# ---------------------------------------------------------------------------

def _resolve_update_base_dir(app_dir: str | None = None) -> str:
    """Chuẩn hóa thư mục gốc ứng dụng (hỗ trợ đường dẫn có dấu tiếng Việt / khoảng trắng)."""
    ensure_project_env()
    from src.core.utils import AppEnvironment, clean_unicode_path

    raw = str(app_dir or "").strip()
    if raw:
        return os.path.abspath(clean_unicode_path(raw))
    return os.path.abspath(AppEnvironment.get_base_dir())


def _read_installed_version(base_dir: str) -> str:
    """Đọc APP_VERSION đang cài tại `base_dir/app/src/core/version.py` hoặc `base_dir/src/core/version.py`."""
    from src.core.version import APP_VERSION
    from src.services import updater_service

    for rel in (
        os.path.join("app", "src", "core", "version.py"),
        os.path.join("src", "core", "version.py"),
    ):
        ver_path = os.path.join(base_dir, rel)
        if os.path.isfile(ver_path):
            ver = updater_service._extract_version_from_file(ver_path)
            if ver and ver != "unknown":
                return ver
    return APP_VERSION


def _resolve_manifest_source(manifest_source: str | None = None) -> str:
    """Lấy nguồn manifest (URL hoặc đường dẫn cục bộ) từ tham số hoặc SystemSettings."""
    raw = str(manifest_source or "").strip()
    if raw:
        from src.core.utils import clean_unicode_path
        return raw if raw.lower().startswith(("http://", "https://")) else os.path.abspath(clean_unicode_path(raw))
    from src.core.system_settings import SystemSettings, SystemSettingsManager

    cfg_url = str(getattr(SystemSettingsManager().settings, "update_manifest_url", "") or "").strip()
    return cfg_url or SystemSettings.update_manifest_url


def _resolve_restart_exe(base_dir: str, exe_path: str | None = None) -> str:
    from src.core.utils import clean_unicode_path
    from src.services import updater_service

    raw = str(exe_path or "").strip()
    if raw:
        return os.path.abspath(clean_unicode_path(raw))
    portable_exe = os.path.join(base_dir, "Script Extractor.exe")
    if os.path.isfile(portable_exe):
        return portable_exe
    if updater_service.is_portable_frozen():
        return sys.executable
    return ""


def update_status(app_dir: str | None = None) -> dict[str, Any]:
    """Trả trạng thái phiên bản hiện tại, đường dẫn và sao lưu rollback (không gọi mạng)."""
    base_dir = _resolve_update_base_dir(app_dir)
    from src.core.version import RUNTIME_ABI
    from src.services import updater_service

    return {
        "base_dir": base_dir,
        "current_version": _read_installed_version(base_dir),
        "runtime_abi": int(RUNTIME_ABI),
        "is_portable_frozen": bool(updater_service.is_portable_frozen()),
        "has_app_overlay": os.path.isdir(os.path.join(base_dir, "app", "src")),
        "manifest_url": _resolve_manifest_source(None),
        "has_rollback_backup": bool(updater_service.has_rollback_backup(base_dir)),
        "rollback_version": updater_service.get_rollback_backup_version(base_dir),
        "staging_present": os.path.isdir(os.path.join(updater_service.get_staging_dir(base_dir), "app_new")),
    }


def update_check(
    *,
    manifest_source: str | None = None,
    app_dir: str | None = None,
    timeout: float = 15.0,
) -> dict[str, Any]:
    """Kiểm tra phiên bản mới nhất từ manifest URL hoặc tệp cục bộ."""
    base_dir = _resolve_update_base_dir(app_dir)
    cur_ver = _read_installed_version(base_dir)
    source = _resolve_manifest_source(manifest_source)
    from src.core.version import RUNTIME_ABI
    from src.services import updater_service

    info = updater_service.check_for_update(
        source,
        current_version=cur_ver,
        current_abi=RUNTIME_ABI,
        timeout=float(timeout),
    )
    return {
        "base_dir": base_dir,
        "manifest_source": source,
        "current_version": cur_ver,
        "latest_version": info.version,
        "is_newer": bool(info.is_newer),
        "requires_full_reinstall": bool(info.requires_full_reinstall),
        "reinstall_reason": updater_service.full_reinstall_reason(info) if info.requires_full_reinstall else "",
        "min_runtime_abi": int(info.min_runtime_abi),
        "published_at": info.published_at,
        "changelog": info.changelog,
        "cumulative_changelog": info.cumulative_changelog(),
        "skipped_versions": list(info.skipped_versions),
        "patch_url": info.patch_url,
        "patch_size_bytes": int(info.patch_size_bytes),
        "patch_sha256": info.patch_sha256,
        "missing_modules": list(info.missing_modules),
        "has_rollback_backup": bool(updater_service.has_rollback_backup(base_dir)),
        "rollback_version": updater_service.get_rollback_backup_version(base_dir),
    }


def update_apply(
    *,
    manifest_source: str | None = None,
    zip_path: str | None = None,
    app_dir: str | None = None,
    force: bool = False,
    stage_only: bool = False,
    restart: bool = False,
    exe_path: str | None = None,
    timeout: float = 30.0,
) -> dict[str, Any]:
    """Tải/giải nén bản vá vào staging và (khi không dùng stage_only) lên lịch hoán đổi nguyên tử."""
    base_dir = _resolve_update_base_dir(app_dir)
    cur_ver = _read_installed_version(base_dir)
    has_app_overlay = os.path.isdir(os.path.join(base_dir, "app", "src"))
    from src.core.utils import clean_unicode_path
    from src.core.version import RUNTIME_ABI
    from src.services import updater_service

    if zip_path:
        clean_zip = os.path.abspath(clean_unicode_path(zip_path))
        if not os.path.isfile(clean_zip):
            raise FileNotFoundError(f"Không tìm thấy tệp gói vá: {clean_zip}")
        meta = updater_service.inspect_patch_zip(clean_zip)
        expected_ver = str(meta.get("version") or "").strip() or None
        staged_dir = updater_service.stage_patch_from_zip(clean_zip, base_dir, expected_version=expected_ver)
        target_version = str(expected_ver or _read_installed_version(staged_dir) or "unknown")
        changelog = str(meta.get("changelog") or "")
    else:
        source = _resolve_manifest_source(manifest_source)
        info = updater_service.check_for_update(
            source,
            current_version=cur_ver,
            current_abi=RUNTIME_ABI,
            timeout=float(timeout),
        )
        if not info.is_newer and not force:
            return {
                "updated": False,
                "status": "up_to_date",
                "base_dir": base_dir,
                "current_version": cur_ver,
                "latest_version": info.version,
                "changelog": info.changelog,
            }
        if info.requires_full_reinstall:
            raise RuntimeError(updater_service.full_reinstall_reason(info))
        staged_dir = updater_service.stage_patch_from_url(info, base_dir, timeout=float(timeout))
        target_version = info.version
        changelog = info.cumulative_changelog()

    if stage_only:
        return {
            "updated": False,
            "status": "staged",
            "base_dir": base_dir,
            "current_version": cur_ver,
            "target_version": target_version,
            "staged_dir": staged_dir,
            "changelog": changelog,
        }

    if not has_app_overlay and not updater_service.is_portable_frozen():
        raise updater_service.UpdateEnvironmentError(
            "Thư mục đích không phải bản cài Portable (thiếu 'app/src'); hãy dùng --stage-only hoặc chỉ định --app-dir tới thư mục cài đặt."
        )

    target_exe = _resolve_restart_exe(base_dir, exe_path) if restart else ""
    script_path = updater_service.launch_swap_and_restart(base_dir, exe_path=target_exe, spawn=True)
    return {
        "updated": True,
        "status": "swap_scheduled",
        "base_dir": base_dir,
        "current_version": cur_ver,
        "target_version": target_version,
        "staged_dir": staged_dir,
        "script_path": script_path,
        "restart": bool(restart and bool(target_exe)),
        "changelog": changelog,
    }


def update_rollback(
    *,
    app_dir: str | None = None,
    restart: bool = False,
    exe_path: str | None = None,
) -> dict[str, Any]:
    """Khôi phục bản sao lưu trong `app_bak` trở lại `app`."""
    base_dir = _resolve_update_base_dir(app_dir)
    from src.services import updater_service

    if not updater_service.has_rollback_backup(base_dir):
        raise FileNotFoundError("Không có bản sao lưu hợp lệ trong app_bak để khôi phục.")

    prev_ver = updater_service.get_rollback_backup_version(base_dir)
    if restart:
        target_exe = _resolve_restart_exe(base_dir, exe_path)
        script_path = updater_service.launch_rollback_and_restart(base_dir, exe_path=target_exe, spawn=True)
        return {
            "rolled_back": True,
            "status": "rollback_scheduled",
            "base_dir": base_dir,
            "restored_version": prev_ver,
            "script_path": script_path,
            "restart": bool(target_exe),
        }

    ok = updater_service.rollback_update(base_dir)
    if not ok:
        raise RuntimeError("Khôi phục bản sao lưu thất bại.")
    return {
        "rolled_back": True,
        "status": "rolled_back",
        "base_dir": base_dir,
        "restored_version": _read_installed_version(base_dir),
    }
