# -*- coding: utf-8 -*-
"""
STT Engine kết nối API ngoài (Groq Whisper, OpenAI, Deepgram, Custom OpenAI-compatible) dùng `httpx` có sẵn.
"""
from __future__ import annotations

import io
import json
import os
import tempfile
import wave
from dataclasses import replace
from typing import Any, Callable, Iterable, Optional

import numpy as np

try:
    import httpx
except Exception:
    httpx = None

from src.core.logger import logger
from src.core.types import ProcessingOptions, RuntimePaths, TranscriptionInfo, TranscriptionSegment, Word
from src.core.utils import AppEnvironment
from src.engines.base_engine import BaseSpeechEngine, EngineCapabilities, TranscriptionCancelled

STT_API_CONFIG_RELATIVE_PATH = os.path.join("config", "stt_api_config.json")
DEFAULT_STT_TIMEOUT_SEC = 60.0
MAX_OPENAI_CHUNK_SAMPLES = 600 * 16000  # ~10 phút audio mono 16kHz ≈ 19.2 MB WAV (< trần 25 MB của Groq/OpenAI)

STT_API_PROVIDERS: tuple[dict[str, Any], ...] = (
    {
        "id": "groq",
        "label": "Groq Whisper (Siêu nhanh)",
        "base_url": "https://api.groq.com/openai/v1",
        "default_model": "whisper-large-v3-turbo",
        "models": ("whisper-large-v3-turbo", "whisper-large-v3"),
        "requires_key": True,
        "show_url": False,
        "protocol": "openai",
        "hint": "Tốc độ rất nhanh, hỗ trợ Whisper Large v3 Turbo và word timestamps.",
    },
    {
        "id": "openai",
        "label": "OpenAI (Whisper / GPT-4o Transcribe)",
        "base_url": "https://api.openai.com/v1",
        "default_model": "gpt-4o-mini-transcribe",
        "models": ("gpt-4o-mini-transcribe", "gpt-4o-transcribe", "whisper-1"),
        "requires_key": True,
        "show_url": False,
        "protocol": "openai",
        "hint": "Dùng API key từ platform.openai.com (chọn whisper-1 nếu cần word timestamps).",
    },
    {
        "id": "deepgram",
        "label": "Deepgram (Nova-3)",
        "base_url": "https://api.deepgram.com/v1",
        "default_model": "nova-3",
        "models": ("nova-3", "nova-2"),
        "requires_key": True,
        "show_url": False,
        "protocol": "deepgram",
        "hint": "Hỗ trợ Nova-3 đa ngôn ngữ (code-switching), từ khóa và word timestamps chuẩn.",
    },
    {
        "id": "custom",
        "label": "Tùy chỉnh (OpenAI-compatible / Self-host)",
        "base_url": "http://localhost:8000/v1",
        "default_model": "whisper-1",
        "models": ("whisper-1", "whisper-large-v3-turbo"),
        "requires_key": False,
        "show_url": True,
        "protocol": "openai",
        "hint": "Dùng cho faster-whisper-server, whisper.cpp server hoặc proxy /audio/transcriptions.",
    },
)

DEFAULT_STT_API_CONFIG: dict[str, str] = {
    "provider": "groq",
    "base_url": "https://api.groq.com/openai/v1",
    "model_name": "whisper-large-v3-turbo",
    "api_key": "",
    "stt_source": "local",
}


def get_stt_api_provider(provider_id: str | None) -> dict[str, Any]:
    pid = str(provider_id or "").strip().lower()
    for preset in STT_API_PROVIDERS:
        if preset["id"] == pid:
            return preset
    return next(p for p in STT_API_PROVIDERS if p["id"] == "custom")


def infer_stt_provider_id(base_url: str | None) -> str:
    low = str(base_url or "").strip().lower()
    if "api.groq.com" in low:
        return "groq"
    if "api.openai.com" in low:
        return "openai"
    if "api.deepgram.com" in low:
        return "deepgram"
    return "custom"


def load_stt_api_config(base_dir: Optional[str] = None) -> dict[str, str]:
    """Đọc cấu hình STT API từ `config/stt_api_config.json`; thiếu hoặc hỏng trả về mặc định."""
    cfg = dict(DEFAULT_STT_API_CONFIG)
    root = base_dir or AppEnvironment.get_base_dir()
    path = os.path.join(root, STT_API_CONFIG_RELATIVE_PATH)
    if not os.path.isfile(path):
        return cfg
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        if not isinstance(data, dict):
            return cfg
        for k in ("base_url", "model_name", "api_key"):
            val = data.get(k, cfg[k])
            cfg[k] = cfg[k] if val is None else str(val).strip()
        src_mode = str(data.get("stt_source") or "local").strip().lower()
        cfg["stt_source"] = src_mode if src_mode in ("local", "api") else "local"
        pid = str(data.get("provider") or "").strip().lower()
        valid = {p["id"] for p in STT_API_PROVIDERS}
        cfg["provider"] = pid if pid in valid else infer_stt_provider_id(cfg["base_url"])
    except Exception as ex:
        logger.warning(f"[STT-API] Không đọc được {STT_API_CONFIG_RELATIVE_PATH}: {ex}")
    return cfg


def save_stt_api_config(
    base_dir: Optional[str] = None,
    *,
    provider_id: Optional[str] = None,
    base_url: str,
    model_name: str,
    api_key: str,
    stt_source: Optional[str] = None,
) -> dict[str, str]:
    """Ghi cấu hình STT API nguyên tử (.tmp + os.replace)."""
    root = base_dir or AppEnvironment.get_base_dir()
    path = os.path.join(root, STT_API_CONFIG_RELATIVE_PATH)
    new_base = str(base_url or "").strip()
    new_model = str(model_name or "").strip()
    new_key = str(api_key or "").strip()
    src_mode = str(stt_source or "api").strip().lower()
    if src_mode not in ("local", "api"):
        src_mode = "api"

    if not new_base:
        raise ValueError("Base URL STT API không được để trống.")
    if not new_base.lower().startswith(("http://", "https://")):
        raise ValueError("Base URL STT API phải bắt đầu bằng http:// hoặc https://.")
    if not new_model:
        raise ValueError("Tên model STT API không được để trống.")

    valid = {p["id"] for p in STT_API_PROVIDERS}
    pid = str(provider_id or "").strip().lower()
    if pid not in valid:
        pid = infer_stt_provider_id(new_base)
    preset = get_stt_api_provider(pid)
    if src_mode == "api" and preset.get("requires_key") and not new_key:
        raise ValueError(f"API key là bắt buộc cho {preset['label']}.")

    existing: dict = {}
    if os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8") as handle:
                raw = json.load(handle)
            if isinstance(raw, dict):
                existing = dict(raw)
        except Exception:
            existing = {}

    payload = dict(existing)
    payload.update({
        "provider": pid,
        "base_url": new_base,
        "model_name": new_model,
        "api_key": new_key,
        "stt_source": src_mode if stt_source is not None else str(existing.get("stt_source") or "local"),
    })

    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".stt_api.", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise
    return payload


def probe_stt_api_connection(
    *,
    provider_id: str,
    base_url: str,
    model_name: str,
    api_key: str,
    timeout: float = 10.0,
) -> tuple[bool, str, list[str]]:
    """Kiểm tra kết nối & xác thực tới STT API; trả (ok, thông báo, danh sách model phát hiện nếu có)."""
    if httpx is None:
        return False, "Thiếu thư viện httpx trong môi trường.", []
    url = str(base_url or "").strip().rstrip("/")
    if not url.lower().startswith(("http://", "https://")):
        return False, "Base URL không hợp lệ.", []
    if not str(model_name or "").strip():
        return False, "Chưa nhập hoặc chọn tên model.", []
    preset = get_stt_api_provider(provider_id)
    if preset.get("requires_key") and not str(api_key or "").strip():
        return False, f"Thiếu API key cho {preset['label']}.", []

    headers = {}
    probe_url = f"{url}/models"
    if preset.get("protocol") == "deepgram":
        headers["Authorization"] = f"Token {api_key.strip()}"
        probe_url = f"{url}/projects"
    elif str(api_key or "").strip():
        headers["Authorization"] = f"Bearer {api_key.strip()}"

    try:
        with httpx.Client(timeout=timeout) as client:
            resp = client.get(probe_url, headers=headers)
        if resp.status_code in (200, 204):
            discovered: list[str] = []
            if preset.get("protocol") != "deepgram" and resp.status_code == 200:
                try:
                    raw_models = (resp.json() or {}).get("data") or []
                    discovered = [
                        str(item.get("id") or "").strip()
                        for item in raw_models
                        if isinstance(item, dict) and str(item.get("id") or "").strip()
                    ]
                    if preset["id"] in ("groq", "openai"):
                        # Lọc ưu tiên model STT để dropdown không bị nhiễu bởi model chat
                        stt_only = [
                            m for m in discovered
                            if any(k in m.lower() for k in ("whisper", "transcribe", "stt", "asr"))
                        ]
                        if stt_only:
                            discovered = stt_only
                except Exception:
                    discovered = []
            if not discovered:
                discovered = list(preset.get("models") or ())
            return True, f"Kết nối thành công tới {preset['label']}.", discovered
        if resp.status_code == 401:
            return False, "Xác thực thất bại (HTTP 401): kiểm tra lại API key.", []
        if resp.status_code == 403:
            if preset.get("protocol") == "deepgram":
                return (
                    False,
                    "HTTP 403 khi kiểm tra /projects — nếu đây là API key giới hạn quyền chỉ dùng STT, bạn vẫn có thể bấm Lưu để dùng.",
                    [],
                )
            return False, "Xác thực thất bại (HTTP 403): kiểm tra lại API key.", []
        if resp.status_code == 404 and preset["id"] == "custom":
            return True, "Máy chủ phản hồi (endpoint /models không bắt buộc ở custom).", list(preset.get("models") or ())
        return False, f"Máy chủ trả về HTTP {resp.status_code}.", []
    except Exception as ex:
        return False, f"Không kết nối được: {ex}", []


def test_stt_api_connection(
    *,
    provider_id: str,
    base_url: str,
    model_name: str,
    api_key: str,
    timeout: float = 10.0,
) -> tuple[bool, str]:
    """Kiểm tra nhanh kết nối & xác thực tới máy chủ STT API ngoài."""
    ok, msg, _models = probe_stt_api_connection(
        provider_id=provider_id,
        base_url=base_url,
        model_name=model_name,
        api_key=api_key,
        timeout=timeout,
    )
    return ok, msg


class RemoteSpeechEngine(BaseSpeechEngine):
    """Speech-to-Text Engine gọi API ngoài (OpenAI, Groq, Deepgram, Self-host)."""

    capabilities: EngineCapabilities = EngineCapabilities(
        provides_word_timestamps=True,
        supports_language_probe=False,
        supports_language_regions=False,
        needs_vad_chunking=True,
        supports_non_latin_words=True,
        supports_compute_type=False,
        supports_beam_decoding=False,
        supports_initial_prompt=True,
        supports_gpu_acceleration=False,
        always_uses_cpu_threads=False,
        runtime_label="Kết nối API ngoài (HTTP)",
    )

    def release(self) -> None:
        return None

    @staticmethod
    def _encode_wav_bytes(audio_input: Any) -> tuple[bytes, float]:
        if isinstance(audio_input, np.ndarray):
            arr = np.asarray(audio_input, dtype=np.float32)
            if arr.ndim > 1:
                arr = arr.mean(axis=1)
            dur = float(len(arr)) / 16000.0
            pcm16 = np.clip(arr * 32767.0, -32768.0, 32767.0).astype("<i2")
            buf = io.BytesIO()
            with wave.open(buf, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(16000)
                wf.writeframes(pcm16.tobytes())
            return buf.getvalue(), dur
        path = str(audio_input)
        with open(path, "rb") as f:
            return f.read(), 0.0

    def _resolve_config(self, options: ProcessingOptions) -> dict[str, str]:
        saved = load_stt_api_config()
        pid = (getattr(options, "stt_api_provider", "") or saved["provider"] or "groq").strip().lower()
        base_url = (getattr(options, "stt_api_base_url", "") or saved["base_url"]).strip()
        model_name = (getattr(options, "stt_api_model", "") or saved["model_name"]).strip()
        api_key = (getattr(options, "stt_api_key", "") or saved["api_key"]).strip()
        return {
            "provider": pid,
            "base_url": base_url.rstrip("/"),
            "model_name": model_name,
            "api_key": api_key,
        }

    def transcribe(
        self,
        audio_path: Any,
        options: ProcessingOptions,
        on_progress: Callable[[str, float | None], None] | None = None,
        cancel_event: Any = None,
    ) -> tuple[Iterable[TranscriptionSegment], TranscriptionInfo]:
        if cancel_event and cancel_event.is_set():
            raise TranscriptionCancelled("Đã hủy trước khi gọi STT API.")
        if httpx is None:
            raise RuntimeError("Thiếu thư viện httpx để gọi STT API.")

        cfg = self._resolve_config(options)
        preset = get_stt_api_provider(cfg["provider"])
        if not cfg["base_url"] or not cfg["model_name"]:
            raise RuntimeError("Chưa cấu hình Base URL hoặc tên Model cho STT API.")
        if preset.get("requires_key") and not cfg["api_key"]:
            raise RuntimeError(f"Chưa nhập API key cho {preset['label']}.")

        notify = on_progress or (lambda _m, _p=None: None)
        notify(f"Đang gửi âm thanh tới {preset['label']}...", None)

        try:
            if preset.get("protocol") == "deepgram":
                wav_bytes, dur = self._encode_wav_bytes(audio_path)
                segments, info = self._transcribe_deepgram(wav_bytes, dur, cfg, options)
            elif isinstance(audio_path, np.ndarray) and len(np.asarray(audio_path)) > MAX_OPENAI_CHUNK_SAMPLES:
                segments, info = self._transcribe_openai_chunked(
                    np.asarray(audio_path, dtype=np.float32),
                    cfg,
                    options,
                    notify,
                    cancel_event,
                )
            else:
                wav_bytes, dur = self._encode_wav_bytes(audio_path)
                segments, info = self._transcribe_openai(wav_bytes, dur, cfg, options)
        except (httpx.TimeoutException, httpx.RequestError) as exc:
            if cancel_event and cancel_event.is_set():
                raise TranscriptionCancelled("Đã hủy khi gọi STT API.") from exc
            fb = self._pick_local_fallback()
            if fb is None:
                raise RuntimeError(
                    f"Mất kết nối tới STT API ({exc}) và chưa có mô hình cục bộ nào trên máy để dự phòng."
                ) from exc
            local_label, local_model_path, mgr = fb
            msg = f"Mất kết nối STT API — tự động chuyển sang mô hình local ({local_label})."
            logger.warning(f"[STT-Fallback] {msg} ({exc})")
            notify(msg, None)
            try:
                from src.core.event_bus import event_bus
                event_bus.notify.emit("warning", msg, 4500)
            except Exception:
                pass
            fallback_opts = replace(
                options,
                model_size=local_model_path,
                stt_api_provider="",
                stt_api_base_url="",
                stt_api_model="",
                stt_api_key="",
            )
            local_engine = mgr.get_engine(local_model_path)
            return local_engine.transcribe(
                audio_path, fallback_opts, on_progress=on_progress, cancel_event=cancel_event
            )

        if cancel_event and cancel_event.is_set():
            raise TranscriptionCancelled("Đã hủy sau khi gọi STT API.")
        return segments, info

    @staticmethod
    def _resolve_models_dir() -> str:
        return RuntimePaths.detect().model_dir

    @classmethod
    def _pick_local_fallback(cls) -> Optional[tuple[str, str, Any]]:
        """Tìm mô hình STT đã cài sẵn trên máy để dự phòng khi mất mạng (ưu tiên Whisper -> SenseVoice -> Moonshine)."""
        try:
            from src.engines.model_manager import ModelManager
            models_dir = cls._resolve_models_dir()
            mgr = ModelManager(models_dir)
            scanned = mgr.scan_available_models()
        except Exception:
            return None
        if not scanned:
            return None

        preferred_prefixes = ("whisper", "sensevoice", "moonshine")
        candidates = [
            (str(label), str((info or {}).get("path") or ""))
            for label, info in scanned.items()
            if label and (info or {}).get("path") and not str(label).lower().startswith("api:")
        ]
        for pref in preferred_prefixes:
            for label, model_path in candidates:
                if pref in label.lower() or pref in model_path.lower():
                    return label, model_path, mgr
        return (candidates[0][0], candidates[0][1], mgr) if candidates else None

    @staticmethod
    def _transcribe_openai(
        wav_bytes: bytes,
        dur: float,
        cfg: dict[str, str],
        options: ProcessingOptions,
    ) -> tuple[list[TranscriptionSegment], TranscriptionInfo]:
        url = f"{cfg['base_url']}/audio/transcriptions"
        headers = {"Authorization": f"Bearer {cfg['api_key']}"} if cfg["api_key"] else {}

        data: dict[str, Any] = {"model": cfg["model_name"], "response_format": "verbose_json"}
        if options.language_code and options.language_code not in ("multi", "auto_vad"):
            data["language"] = options.language_code
        if options.custom_initial_prompt and options.custom_initial_prompt.strip():
            data["prompt"] = options.custom_initial_prompt.strip()
        if "gpt-4o" in cfg["model_name"].lower():
            data["response_format"] = "json"
        else:
            data["timestamp_granularities[]"] = ["segment", "word"]

        with httpx.Client(timeout=DEFAULT_STT_TIMEOUT_SEC) as client:
            resp = client.post(url, headers=headers, data=data, files={"file": ("audio.wav", wav_bytes, "audio/wav")})
            if resp.status_code == 400 and data.get("response_format") == "verbose_json":
                # Fallback cho các model chỉ hỗ trợ json đơn giản
                data["response_format"] = "json"
                data.pop("timestamp_granularities[]", None)
                resp = client.post(url, headers=headers, data=data, files={"file": ("audio.wav", wav_bytes, "audio/wav")})

        if resp.status_code >= 400:
            raise RuntimeError(f"STT API lỗi HTTP {resp.status_code}: {resp.text[:240]}")

        payload = resp.json()
        raw_segs = payload.get("segments") or []
        raw_words = payload.get("words") or []
        lang = payload.get("language") or options.language_code
        out_dur = float(payload.get("duration") or dur or 0.0)

        if raw_segs:
            segments: list[TranscriptionSegment] = []
            for seg in raw_segs:
                txt = str(seg.get("text") or "").strip()
                if not txt:
                    continue
                s0 = float(seg.get("start") or 0.0)
                e0 = float(seg.get("end") or s0)
                seg_words = [
                    Word(start=float(w["start"]), end=float(w["end"]), word=str(w["word"]).strip())
                    for w in (seg.get("words") or raw_words)
                    if str(w.get("word") or "").strip() and float(w.get("end", 0.0)) >= s0 and float(w.get("start", 0.0)) <= e0
                ]
                segments.append(TranscriptionSegment(start=s0, end=e0, text=txt, words=seg_words or None))
            return segments, TranscriptionInfo(language=lang, duration=out_dur)

        full_text = str(payload.get("text") or "").strip()
        if not full_text:
            return [], TranscriptionInfo(language=lang, duration=out_dur)
        words = [
            Word(start=float(w["start"]), end=float(w["end"]), word=str(w["word"]).strip())
            for w in raw_words
            if str(w.get("word") or "").strip()
        ] or None
        return [TranscriptionSegment(start=0.0, end=round(out_dur, 3), text=full_text, words=words)], TranscriptionInfo(
            language=lang, duration=out_dur
        )

    def _transcribe_openai_chunked(
        self,
        arr: np.ndarray,
        cfg: dict[str, str],
        options: ProcessingOptions,
        notify: Callable[[str, float | None], None],
        cancel_event: Any = None,
    ) -> tuple[list[TranscriptionSegment], TranscriptionInfo]:
        """Tự chia nhỏ audio dài >10 phút để luôn nằm dưới trần upload 25 MB của OpenAI/Groq."""
        if arr.ndim > 1:
            arr = arr.mean(axis=1)
        total_samples = len(arr)
        merged: list[TranscriptionSegment] = []
        detected_lang = options.language_code
        idx = 0
        offset_samples = 0
        total_chunks = max(1, (total_samples + MAX_OPENAI_CHUNK_SAMPLES - 1) // MAX_OPENAI_CHUNK_SAMPLES)
        while offset_samples < total_samples:
            if cancel_event and cancel_event.is_set():
                raise TranscriptionCancelled("Đã hủy khi đang gửi STT API theo đoạn.")
            idx += 1
            end_sample = min(total_samples, offset_samples + MAX_OPENAI_CHUNK_SAMPLES)
            offset_sec = float(offset_samples) / 16000.0
            notify(f"Đang gửi đoạn {idx}/{total_chunks} tới STT API...", idx / total_chunks)
            chunk_wav, chunk_dur = self._encode_wav_bytes(arr[offset_samples:end_sample])
            segs, info = self._transcribe_openai(chunk_wav, chunk_dur, cfg, options)
            if info.language:
                detected_lang = info.language
            for seg in segs:
                shifted_words = (
                    [
                        Word(
                            start=round(w.start + offset_sec, 3),
                            end=round(w.end + offset_sec, 3),
                            word=w.word,
                            probability=getattr(w, "probability", 1.0),
                        )
                        for w in seg.words
                    ]
                    if seg.words
                    else None
                )
                merged.append(
                    TranscriptionSegment(
                        start=round(seg.start + offset_sec, 3),
                        end=round(seg.end + offset_sec, 3),
                        text=seg.text,
                        words=shifted_words,
                    )
                )
            offset_samples = end_sample
        return merged, TranscriptionInfo(language=detected_lang, duration=round(float(total_samples) / 16000.0, 3))

    @staticmethod
    def _transcribe_deepgram(
        wav_bytes: bytes,
        dur: float,
        cfg: dict[str, str],
        options: ProcessingOptions,
    ) -> tuple[list[TranscriptionSegment], TranscriptionInfo]:
        params: dict[str, Any] = {
            "model": cfg["model_name"],
            "smart_format": "true",
            "utterances": "true",
        }
        lang_code = str(options.language_code or "").strip().lower()
        if lang_code == "multi":
            # Nova-3 hỗ trợ nhận diện xen kẽ nhiều ngôn ngữ (code-switching) bằng language=multi
            params["language"] = "multi"
        elif lang_code in ("", "auto_vad", "auto"):
            params["detect_language"] = "true"
        else:
            params["language"] = options.language_code

        raw_prompt = str(getattr(options, "custom_initial_prompt", "") or "").strip()
        if raw_prompt:
            terms = [t.strip() for chunk in raw_prompt.splitlines() for t in chunk.split(",") if t.strip()][:50]
            if terms:
                key_param = "keyterm" if "nova-3" in cfg["model_name"].lower() else "keywords"
                params[key_param] = terms

        url = f"{cfg['base_url']}/listen"
        headers = {
            "Authorization": f"Token {cfg['api_key']}",
            "Content-Type": "audio/wav",
        }
        with httpx.Client(timeout=DEFAULT_STT_TIMEOUT_SEC) as client:
            resp = client.post(url, params=params, headers=headers, content=wav_bytes)
        if resp.status_code >= 400:
            raise RuntimeError(f"Deepgram API lỗi HTTP {resp.status_code}: {resp.text[:240]}")

        payload = resp.json()
        results = payload.get("results") or {}
        utterances = results.get("utterances") or []
        meta_dur = float((payload.get("metadata") or {}).get("duration") or dur or 0.0)
        channels = results.get("channels") or []
        detected_lang = (channels[0].get("detected_language") if channels else None) or options.language_code

        if utterances:
            segments: list[TranscriptionSegment] = []
            for utt in utterances:
                txt = str(utt.get("transcript") or "").strip()
                if not txt:
                    continue
                words = [
                    Word(start=float(w["start"]), end=float(w["end"]), word=str(w.get("punctuated_word") or w["word"]).strip())
                    for w in (utt.get("words") or [])
                    if str(w.get("word") or "").strip()
                ] or None
                segments.append(
                    TranscriptionSegment(start=float(utt.get("start") or 0.0), end=float(utt.get("end") or 0.0), text=txt, words=words)
                )
            return segments, TranscriptionInfo(language=detected_lang, duration=meta_dur)

        alts = (channels[0].get("alternatives") or []) if channels else []
        if alts:
            alt = alts[0]
            txt = str(alt.get("transcript") or "").strip()
            if txt:
                words = [
                    Word(start=float(w["start"]), end=float(w["end"]), word=str(w.get("punctuated_word") or w["word"]).strip())
                    for w in (alt.get("words") or [])
                    if str(w.get("word") or "").strip()
                ] or None
                return [
                    TranscriptionSegment(start=0.0, end=round(meta_dur, 3), text=txt, words=words)
                ], TranscriptionInfo(language=detected_lang, duration=meta_dur)
        return [], TranscriptionInfo(language=detected_lang, duration=meta_dur)
