# -*- coding: utf-8 -*-
"""
Local API cho extension Premiere (CEP): /api/health, /api/transcribe, /api/timeline-waveform.

Bảo mật: server nhận đường dẫn file tùy ý nên KHÔNG được để trang web bất kỳ gọi tới.
- Origin: chỉ chấp nhận request không có Origin (Node/CLI) hoặc từ trang file:// (panel CEP gửi "null"/"file://").
  Trình duyệt luôn gửi Origin http(s) thật của trang web khi gọi chéo nguồn, nên các trang web bị chặn.
- Host: chỉ chấp nhận Host loopback để chặn DNS rebinding (tên miền lạ trỏ về 127.0.0.1).
"""
import io
import os
import re
import json
import threading
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from typing import Optional, Callable, Dict, Any, List
from urllib.parse import urlsplit

from src.core.logger import logger
from src.core.types import ProcessingOptions, RuntimePaths
from src.engines.base_engine import BaseCTranslate2Engine, BaseWhisperEngine
from src.engines.model_manager import ModelManager
from src.processors.chunk_builder import ChunkBuilder
from src.processors.subtitle_formatter import SubtitleFormatter
from src.services.subtitle_service import SubtitleService
from src.audio import media_io

API_HOST = "127.0.0.1"
API_PORT = 8765
MAX_BODY_BYTES = 10 * 1024 * 1024
WAVEFORM_PEAKS = 1200
MULTICLIP_SRT_NAME = "Premiere_MultiClip_Caption.srt"
LOOPBACK_HOSTNAMES = {"127.0.0.1", "localhost", "::1"}

_SRT_TIME_RE = re.compile(r'(\d{2}:\d{2}:\d{2}[,.]\d{3})\s*-->\s*(\d{2}:\d{2}:\d{2}[,.]\d{3})')


# ======================================================================
# Chuẩn hóa SRT cho Premiere
# ======================================================================
def _srt_to_ms(t_str: str) -> int:
    h, m, s, ms = (int(p) for p in re.split(r'[:,.]', t_str))
    return h * 3600000 + m * 60000 + s * 1000 + ms


def _ms_to_srt(ms: int) -> str:
    ms = max(0, ms)
    return f"{ms // 3600000:02d}:{(ms // 60000) % 60:02d}:{(ms // 1000) % 60:02d},{ms % 1000:03d}"


def make_premiere_compatible_srt(srt_text: str) -> Optional[str]:
    """
    Premiere từ chối SRT có cue chồng lấn, start >= end, cue rỗng hoặc xuống dòng LF.
    Trả về SRT đã sửa (CRLF, đánh số lại), hoặc None nếu không còn cue hợp lệ nào.
    """
    content = srt_text.lstrip("﻿").replace("\r\n", "\n").replace("\r", "\n")
    fixed_blocks: List[str] = []
    last_end_ms = -1
    for block in content.strip().split("\n\n"):
        lines = [l.strip() for l in block.split("\n") if l.strip()]
        time_idx = next((i for i, l in enumerate(lines) if _SRT_TIME_RE.search(l)), -1)
        if time_idx < 0:
            continue
        text = "\n".join(lines[time_idx + 1:]).strip()
        if not text:
            continue
        match = _SRT_TIME_RE.search(lines[time_idx])
        start_ms, end_ms = _srt_to_ms(match.group(1)), _srt_to_ms(match.group(2))
        if start_ms >= end_ms:
            end_ms = start_ms + 100
        if start_ms < last_end_ms:
            start_ms = last_end_ms + 10
            if start_ms >= end_ms:
                end_ms = start_ms + 100
        fixed_blocks.append(f"{len(fixed_blocks) + 1}\n{_ms_to_srt(start_ms)} --> {_ms_to_srt(end_ms)}\n{text}")
        last_end_ms = end_ms
    if not fixed_blocks:
        return None
    return "\r\n\r\n".join(b.replace("\n", "\r\n") for b in fixed_blocks) + "\r\n\r\n"


# ======================================================================
# Engine dùng chung khi app không truyền engine_provider (VD chạy server độc lập)
# ======================================================================
_fallback_model_manager: Optional[ModelManager] = None
_fallback_lock = threading.Lock()


def _fallback_engine() -> BaseWhisperEngine:
    global _fallback_model_manager
    with _fallback_lock:
        if _fallback_model_manager is None:
            _fallback_model_manager = ModelManager(RuntimePaths.detect().model_dir)
        return _fallback_model_manager.get_engine()


class _ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


# ======================================================================
# HTTP handler
# ======================================================================
class StudioApiRequestHandler(BaseHTTPRequestHandler):
    """Mỗi request chạy trên 1 thread riêng (ThreadingHTTPServer)."""

    # --- Bảo mật ---
    def _allowed_origin(self) -> Optional[str]:
        """Origin hợp lệ để phản hồi CORS ("" = không có Origin), None nếu bị chặn."""
        origin = self.headers.get("Origin")
        if origin is None:
            return ""
        if origin == "null" or origin.lower().startswith("file://"):
            return origin
        return None

    def _host_allowed(self) -> bool:
        host = self.headers.get("Host", "")
        try:
            hostname = urlsplit(f"//{host}").hostname or ""
        except ValueError:
            return False
        return hostname in LOOPBACK_HOSTNAMES

    def _guard(self) -> bool:
        if not self._host_allowed():
            logger.warning(f"[API Server] Chặn request Host lạ: {self.headers.get('Host')!r} ({self.command} {self.path})")
            self._send_json(403, {"success": False, "error": "Forbidden host"})
            return False
        if self._allowed_origin() is None:
            logger.warning(f"[API Server] Chặn request từ Origin lạ: {self.headers.get('Origin')!r} ({self.command} {self.path})")
            self._send_json(403, {"success": False, "error": "Forbidden origin"})
            return False
        return True

    # --- I/O ---
    def _send_json(self, status: int, payload: dict) -> None:
        body = b"" if status == 204 else json.dumps(payload, ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            origin = self._allowed_origin()
            if origin:
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Vary", "Origin")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.end_headers()
            if body:
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass  # Panel Premiere đóng/tải lại giữa chừng

    def _read_json_body(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length", 0))
        except ValueError:
            raise _ApiError(400, "Content-Length không hợp lệ")
        if length <= 0:
            return {}
        if length > MAX_BODY_BYTES:
            raise _ApiError(413, "Request quá lớn")
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise _ApiError(400, "Body không phải JSON hợp lệ")
        if not isinstance(data, dict):
            raise _ApiError(400, "Body phải là JSON object")
        return data

    # --- Routing ---
    def do_OPTIONS(self):
        if self._guard():
            self._send_json(204, {})

    def do_GET(self):
        if not self._guard():
            return
        if self.path == "/api/health":
            self._send_json(200, {"status": "ok", "service": "Script Extractor Studio API", "port": self.server.server_address[1]})
        else:
            self._send_json(404, {"error": "Not Found"})

    def do_POST(self):
        if not self._guard():
            return
        routes = {
            "/api/timeline-waveform": self._handle_timeline_waveform,
            "/api/transcribe": self._handle_transcribe,
        }
        handler = routes.get(self.path)
        if handler is None:
            self._send_json(404, {"error": "Endpoint not found"})
            return
        try:
            status, payload = handler(self._read_json_body())
        except _ApiError as err:
            status, payload = err.status, {"success": False, "error": err.message}
        except Exception as err:
            logger.error(f"Lỗi xử lý API {self.path}: {err}", exc_info=True)
            status, payload = 500, {"success": False, "error": str(err)}
        self._send_json(status, payload)

    # --- Endpoints ---
    @staticmethod
    def _handle_timeline_waveform(data: dict) -> tuple[int, dict]:
        clips = data.get("clips") or []
        if not clips:
            raise _ApiError(400, "Không có clips")
        peaks, dur_ms = media_io.render_timeline_waveform(clips, num_peaks=WAVEFORM_PEAKS)
        return 200, {"success": True, "peaks": peaks, "duration_ms": dur_ms}

    @staticmethod
    def _clips_from_request(data: dict) -> List[Dict[str, Any]]:
        clips = data.get("clips") or []
        if not clips and data.get("media_path"):
            media_path = str(data["media_path"])
            clips = [{
                "mediaPath": media_path,
                "name": os.path.basename(media_path),
                "startSec": data.get("start_sec", 0.0),
                "durationSec": data.get("duration_sec", 0.0),
                "inSec": 0.0,
                "outSec": 0.0,
            }]
        if not clips:
            raise _ApiError(400, "Không có tệp âm thanh nào được chỉ định.")
        return clips

    def _build_options(self, language: str) -> ProcessingOptions:
        config_provider = getattr(self.server, "config_provider", None)
        base_config: Dict[str, Any] = dict(config_provider() or {}) if callable(config_provider) else {}

        model_path = base_config.get("model_size") or ""
        model_label = base_config.get("model_label", "")
        if not model_path or not os.path.exists(model_path):
            available = ModelManager(RuntimePaths.detect().model_dir).scan_available_models()
            first = next(((lbl, info["path"]) for lbl, info in available.items() if os.path.exists(info["path"])), None)
            if first is None:
                raise _ApiError(500, "Không tìm thấy Model Whisper nào trong thư mục models/.")
            model_label, model_path = first

        device = base_config.get("device") or ("cuda" if BaseCTranslate2Engine.is_cuda_available() else "cpu")
        base_config.update({
            "model_label": model_label,
            "model_size": model_path,
            "device": device,
            "compute_type": base_config.get("compute_type") or ("float16" if device == "cuda" else "int8"),
            "language_code": None if language.lower() in ("auto", "none", "null", "") else language,
            "output_format": "srt",
            "connect_outputs": False,
            "punctuation_enhanced": True,
            "natural_break_use_punctuation": True,
            "add_metadata": False,
        })
        return ProcessingOptions.from_dict(base_config)

    def _handle_transcribe(self, data: dict) -> tuple[int, dict]:
        clips = self._clips_from_request(data)
        options = self._build_options(str(data.get("language") or "auto").strip())

        engine_provider = getattr(self.server, "engine_provider", None) or _fallback_engine
        service = SubtitleService(engine=engine_provider(), chunk_builder=ChunkBuilder())

        # Mixdown đúng các đoạn đã cắt trên Sequence: AI chỉ nghe đúng phần có trên timeline, mốc thời gian khớp Sequence
        mixdown = media_io.render_timeline_clips_to_wav(clips)
        if not mixdown:
            raise _ApiError(500, "Không thể dựng âm thanh cắt xén từ Timeline clips.")
        try:
            peaks = media_io.extract_waveform_peaks(mixdown, num_peaks=WAVEFORM_PEAKS)
            duration_ms = media_io.get_accurate_audio_duration_ms(mixdown)
            chunks, _ = service.transcribe_to_chunks(mixdown, options)
        finally:
            media_io.safe_remove(mixdown)

        if not chunks:
            return 200, {"success": False, "error": "Không phát hiện thấy câu thoại nào trong các đoạn clip đã chọn."}

        chunks.sort(key=lambda c: float(c.get("start", 0.0)))
        buffer = io.StringIO()
        SubtitleFormatter.to_srt(buffer, chunks)
        srt_text = make_premiere_compatible_srt(buffer.getvalue()) or buffer.getvalue()

        # Vẫn lưu cạnh media để người dùng import tay vào Premiere nếu cần
        media_dir = os.path.dirname(str(clips[0].get("mediaPath", ""))) or os.getcwd()
        srt_path = os.path.abspath(os.path.join(media_dir, MULTICLIP_SRT_NAME))
        try:
            with open(srt_path, "w", encoding="utf-8-sig", newline="") as f:
                f.write(srt_text)
        except OSError as err:
            logger.warning(f"[API Server] Không ghi được '{srt_path}': {err}")
            srt_path = ""

        return 200, {
            "success": True,
            "srt_path": srt_path,
            "srt_content": srt_text,
            "peaks": peaks,
            "duration_ms": duration_ms,
            "clip_count": len(clips),
            "message": f"Đã trích xuất thành công kịch bản cho {len(clips)} clip theo đúng trục thời gian Timeline!",
        }

    def log_message(self, format, *args):
        pass


class StudioLocalApiServer:
    def __init__(self, host: str = API_HOST, port: int = API_PORT,
                 config_provider: Optional[Callable[[], Dict[str, Any]]] = None,
                 engine_provider: Optional[Callable[[], BaseWhisperEngine]] = None):
        # Luôn bind loopback: server đọc/ghi file theo đường dẫn tùy ý, không được lộ ra mạng LAN
        if host not in LOOPBACK_HOSTNAMES:
            logger.warning(f"[API Server] Bỏ qua host '{host}', chỉ cho phép loopback -> dùng {API_HOST}")
            host = API_HOST
        self.host = host
        self.port = port
        self.config_provider = config_provider
        self.engine_provider = engine_provider
        self.httpd: Optional[ThreadingHTTPServer] = None
        self.server_thread: Optional[threading.Thread] = None

    def start(self) -> bool:
        try:
            self.httpd = ThreadingHTTPServer((self.host, self.port), StudioApiRequestHandler)
        except OSError as e:
            logger.warning(f"[API Server] Không thể khởi động Server trên cổng {self.port}: {e}")
            return False
        self.httpd.daemon_threads = True
        self.httpd.config_provider = self.config_provider
        self.httpd.engine_provider = self.engine_provider
        self.server_thread = threading.Thread(target=self.httpd.serve_forever, daemon=True, name="StudioLocalApi")
        self.server_thread.start()
        logger.info(f"[API Server] Đã kích hoạt Local Micro-API tại http://{self.host}:{self.port}")
        return True

    def stop(self):
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None
            logger.info("[API Server] Đã tắt Local Micro-API Server an toàn.")
