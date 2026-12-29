# -*- coding: utf-8 -*-
import json
import os
import queue
import tempfile
import threading
from typing import Optional
from src.core.logger import logger
from src.core.utils import AppEnvironment

try:
    import httpx  # pyright: ignore[reportMissingImports]
except Exception:
    httpx = None

API_CONFIG_RELATIVE_PATH = os.path.join("config", "ai_chat_api.json")

# Model tích hợp chạy ở cổng ngẫu nhiên: cấu hình lưu địa chỉ tượng trưng này, lúc gọi mới đổi sang địa chỉ thật
BUILTIN_PROVIDER_ID = "builtin"
BUILTIN_BASE_URL = "http://builtin.localhost/v1"
BUILTIN_TIMEOUT_SEC = 240.0  # Máy yếu chạy bằng CPU có thể mất hơn 1 phút cho một lượt trả lời

# Các nhà cung cấp LLM đều nói giao thức OpenAI-compatible (/chat/completions).
# requires_key=False: máy chủ tự host (hoặc proxy nội bộ) có thể không yêu cầu API key.
LLM_PROVIDERS = (
    {
        "id": BUILTIN_PROVIDER_ID, "label": "Tích hợp sẵn (Gemma 4 E2B)",
        "base_url": BUILTIN_BASE_URL, "default_model": "gemma-4-e2b",
        "models": ("gemma-4-e2b",),
        "requires_key": False, "is_local": True, "show_url": False,
        "hint": "Chạy ngay trên máy, không cần LM Studio. Lần gọi đầu mất vài giây để nạp model; tự tắt sau 5 phút không dùng.",
    },
    {
        "id": "lm_studio", "label": "LM Studio (tự host)",
        "base_url": "http://localhost:1234/v1", "default_model": "local-model",
        "models": ("local-model",),
        "requires_key": False, "is_local": True, "show_url": True,
        "hint": "Chạy server cục bộ trong LM Studio. Bấm Kiểm tra kết nối để nạp nhanh model đang mở.",
    },
    {
        "id": "ollama", "label": "Ollama (tự host)",
        "base_url": "http://localhost:11434/v1", "default_model": "llama3.1",
        "models": ("llama3.1", "qwen2.5:7b", "gemma2:9b"),
        "requires_key": False, "is_local": True, "show_url": True,
        "hint": "Chạy 'ollama serve' (hoặc Ollama Desktop). Bấm Kiểm tra kết nối để nạp danh sách model đã kéo.",
    },
    {
        "id": "openai", "label": "OpenAI (API key)",
        "base_url": "https://api.openai.com/v1", "default_model": "gpt-4o-mini",
        "models": ("gpt-4o-mini", "gpt-4o", "gpt-4.1-mini"),
        "requires_key": True, "is_local": False, "show_url": False,
        "hint": "Dùng API key lấy từ platform.openai.com.",
    },
    {
        "id": "gemini", "label": "Google Gemini (API key)",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai", "default_model": "gemini-2.5-flash",
        "models": ("gemini-2.5-flash", "gemini-2.5-pro", "gemini-2.0-flash"),
        "requires_key": True, "is_local": False, "show_url": False,
        "hint": "Dùng API key miễn phí/trả phí từ Google AI Studio (aistudio.google.com).",
    },
    {
        "id": "openrouter", "label": "OpenRouter (API key)",
        "base_url": "https://openrouter.ai/api/v1", "default_model": "openai/gpt-4o-mini",
        "models": ("openai/gpt-4o-mini", "google/gemini-2.5-flash", "anthropic/claude-3.5-sonnet"),
        "requires_key": True, "is_local": False, "show_url": False,
        "hint": "Dùng API key OpenRouter; tên model có dạng vendor/model.",
    },
    {
        "id": "deepseek", "label": "DeepSeek (API key)",
        "base_url": "https://api.deepseek.com/v1", "default_model": "deepseek-chat",
        "models": ("deepseek-chat", "deepseek-reasoner"),
        "requires_key": True, "is_local": False, "show_url": False,
        "hint": "Dùng API key DeepSeek.",
    },
    {
        "id": "groq", "label": "Groq (API key)",
        "base_url": "https://api.groq.com/openai/v1", "default_model": "llama-3.3-70b-versatile",
        "models": ("llama-3.3-70b-versatile", "llama-3.1-8b-instant", "qwen-qwq-32b"),
        "requires_key": True, "is_local": False, "show_url": False,
        "hint": "Dùng API key Groq.",
    },
    {
        "id": "custom", "label": "Tùy chỉnh",
        "base_url": "", "default_model": "",
        "models": (),
        "requires_key": False, "is_local": False, "show_url": True,
        "hint": "Nhập Base URL của máy chủ OpenAI-compatible bất kỳ; API key nếu máy chủ yêu cầu.",
    },
)
DEFAULT_LLM_PROVIDER_ID = "lm_studio"
DEFAULT_LLM_CONFIG = {
    "provider": DEFAULT_LLM_PROVIDER_ID,
    "base_url": "http://localhost:1234/v1",
    "model_name": "local-model",
    "api_key": "lm-studio",
}

class LLMAPIService:
    """
    Service chuyên biệt xử lý kết nối API mạng tới các mô hình ngôn ngữ lớn (LLM).
    Hỗ trợ luồng dữ liệu thời gian thực (Streaming) có khả năng ngắt kết nối an toàn (Interruptible).
    """
    
    @staticmethod
    def is_available() -> bool:
        """Kiểm tra xem thư viện mạng (httpx) có sẵn sàng không."""
        return httpx is not None

    @staticmethod
    def provider_presets() -> tuple[dict, ...]:
        return LLM_PROVIDERS

    @staticmethod
    def get_llm_provider(provider_id: str) -> dict:
        pid = str(provider_id or "").strip()
        for preset in LLM_PROVIDERS:
            if preset["id"] == pid:
                return preset
        return next(p for p in LLM_PROVIDERS if p["id"] == "custom")

    @staticmethod
    def infer_llm_provider_id(base_url: str) -> str:
        low = str(base_url or "").strip().lower()
        if low.startswith(BUILTIN_BASE_URL):
            return BUILTIN_PROVIDER_ID
        if ":1234" in low or "localhost:1234" in low:
            return "lm_studio"
        if ":11434" in low:
            return "ollama"
        if "api.openai.com" in low:
            return "openai"
        if "generativelanguage.googleapis.com" in low:
            return "gemini"
        if "openrouter.ai" in low:
            return "openrouter"
        if "api.deepseek.com" in low:
            return "deepseek"
        if "api.groq.com" in low:
            return "groq"
        return "custom"

    @staticmethod
    def load_llm_config(base_dir: Optional[str] = None) -> dict:
        """Đọc cấu hình LLM dùng chung (AI Chat, Rechunk ngữ nghĩa, Marker AI).

        Tương thích ngược với file cũ chỉ có base_url/model_name/api_key: provider được suy ra từ
        base_url; file thiếu hoặc hỏng trả về cấu hình local mặc định.
        """
        cfg = dict(DEFAULT_LLM_CONFIG)
        root = base_dir or AppEnvironment.get_base_dir()
        path = os.path.join(root, API_CONFIG_RELATIVE_PATH)
        if not os.path.isfile(path):
            return cfg

        try:
            with open(path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            if not isinstance(data, dict):
                return cfg

            def _text(key: str, default: str) -> str:
                value = data.get(key, default)
                return default if value is None else str(value).strip()

            cfg["base_url"] = _text("base_url", cfg["base_url"])
            cfg["model_name"] = _text("model_name", cfg["model_name"])
            cfg["api_key"] = _text("api_key", cfg["api_key"])
            provider = str(data.get("provider") or "").strip()
            valid_ids = {p["id"] for p in LLM_PROVIDERS}
            cfg["provider"] = (
                provider if provider in valid_ids
                else LLMAPIService.infer_llm_provider_id(cfg["base_url"])
            )
        except Exception as err:
            logger.warning(f"[LLM] Không đọc được {API_CONFIG_RELATIVE_PATH}: {err}")
        return cfg

    @staticmethod
    def save_llm_config(
        base_dir: Optional[str] = None,
        *,
        provider_id: Optional[str] = None,
        base_url: str,
        model_name: str,
        api_key: str,
    ) -> dict:
        """Ghi cấu hình LLM nguyên tử (.tmp cùng thư mục + os.replace), giữ các khóa lạ đã có."""
        root = base_dir or AppEnvironment.get_base_dir()
        path = os.path.join(root, API_CONFIG_RELATIVE_PATH)
        new_base = str(base_url or "").strip()
        new_model = str(model_name or "").strip()
        new_key = str(api_key or "").strip()

        existing: dict = {}
        if os.path.isfile(path):
            try:
                with open(path, "r", encoding="utf-8") as handle:
                    data = json.load(handle)
                if isinstance(data, dict):
                    existing = dict(data)
            except Exception:
                existing = {}

        ids = {p["id"] for p in LLM_PROVIDERS}
        if provider_id:
            pid = str(provider_id).strip()
            if pid not in ids:
                pid = LLMAPIService.infer_llm_provider_id(new_base)
        elif existing:
            old_base = str(existing.get("base_url") or "").strip().rstrip("/").lower()
            old_provider = str(existing.get("provider") or "").strip()
            if old_provider in ids and old_base == new_base.rstrip("/").lower():
                pid = old_provider
            else:
                pid = LLMAPIService.infer_llm_provider_id(new_base)
        else:
            pid = LLMAPIService.infer_llm_provider_id(new_base)

        if not new_base:
            raise ValueError("Base URL không được để trống.")
        if not new_base.lower().startswith(("http://", "https://")):
            raise ValueError("Base URL phải bắt đầu bằng http:// hoặc https://.")
        if not new_model:
            raise ValueError("Tên model không được để trống.")
        preset = LLMAPIService.get_llm_provider(pid)
        if preset.get("requires_key") and not new_key:
            raise ValueError(f"API key là bắt buộc cho {preset['label']}.")

        payload = dict(existing)
        payload.update({
            "provider": pid,
            "base_url": new_base,
            "model_name": new_model,
            "api_key": new_key,
        })

        directory = os.path.dirname(path)
        os.makedirs(directory, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(prefix=".ai_chat_api.", suffix=".tmp", dir=directory)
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

    @staticmethod
    def _resolve_endpoint(base_url: str, api_key: str) -> tuple[str, str]:
        """Địa chỉ tượng trưng của model tích hợp -> bật model rồi trả địa chỉ thật; nhà cung cấp khác giữ nguyên."""
        if not str(base_url or "").strip().lower().startswith(BUILTIN_BASE_URL):
            return base_url, api_key
        from src.services import local_llm
        return local_llm.ensure_running()

    @staticmethod
    def fetch_ai_stream(
        base_url: str, 
        api_key: str, 
        model_name: str, 
        user_prompt: str,
        is_replace_mode: bool,
        token_queue: queue.Queue,
        cancel_event: Optional[threading.Event] = None
    ):
        """
        Gửi Request HTTP và đẩy từng chữ (token) nhận được vào Queue để UI đọc.
        Hỗ trợ cờ cancel_event để đóng kết nối Socket ngay lập tức khi người dùng hủy.
        """
        is_builtin_local = str(base_url or "").strip().lower().startswith(BUILTIN_BASE_URL)
        if not LLMAPIService.is_available():
            token_queue.put("\n❌ Thư viện 'httpx' chưa được cài đặt trong môi trường Python.")
            token_queue.put(None)
            return

        try:
            base_url, api_key = LLMAPIService._resolve_endpoint(base_url, api_key)
        except Exception as ex:
            token_queue.put(f"\n❌ {ex}")
            token_queue.put(None)
            return

        endpoint = LLMAPIService._chat_endpoint(base_url)
        headers = LLMAPIService._build_headers(api_key)
        if is_replace_mode:
            system_instruction = (
                "Bạn là công cụ chỉnh sửa văn bản trực tiếp. "
                "YÊU CẦU BẮT BUỘC: CHỈ TRẢ VỀ NỘI DUNG VĂN BẢN ĐÃ ĐƯỢC CHỈNH SỬA/DỊCH/THAY THẾ. "
                "TUYỆT ĐỐI KHÔNG KÈM LỜI DẪN, KHÔNG LỜI CHÀO, KHÔNG GIẢI THÍCH, KHÔNG ĐẶT TRONG DẤU NGOẶC KÉP."
            )
        else:
            system_instruction = "Bạn là một trợ lý AI tinh thông xử lý văn bản, tóm tắt và dịch thuật phụ đề."

        payload = {
            "model": model_name,
            "messages": [
                {"role": "system", "content": system_instruction},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": 0.3 if is_replace_mode else 0.7,
            "stream": True,
        }
        if is_builtin_local:
            payload["cache_prompt"] = True

        read_timeout = BUILTIN_TIMEOUT_SEC if is_builtin_local else 60.0
        timeout_settings = httpx.Timeout(connect=10.0, read=read_timeout, write=20.0, pool=10.0)
        emitted_any = False

        try:
            emitted_any = LLMAPIService._stream_chat_completions(
                endpoint, headers, payload, timeout_settings, token_queue, cancel_event
            )
        except (httpx.TimeoutException, httpx.RequestError) as exc:
            fallback_done = False
            if (
                not is_builtin_local
                and not emitted_any
                and not (cancel_event and cancel_event.is_set())
            ):
                fb = LLMAPIService._resolve_local_fallback_endpoint()
                if fb is not None:
                    fb_url, fb_key, fb_model = fb
                    LLMAPIService._notify_offline_fallback(
                        f"Mất kết nối AI API — tự động chuyển sang LLM cục bộ ({fb_model})."
                    )
                    fb_payload = dict(payload)
                    fb_payload["model"] = fb_model
                    fb_payload["cache_prompt"] = True
                    fb_timeout = httpx.Timeout(connect=10.0, read=BUILTIN_TIMEOUT_SEC, write=20.0, pool=10.0)
                    try:
                        LLMAPIService._stream_chat_completions(
                            LLMAPIService._chat_endpoint(fb_url),
                            LLMAPIService._build_headers(fb_key),
                            fb_payload,
                            fb_timeout,
                            token_queue,
                            cancel_event,
                        )
                        fallback_done = True
                    except Exception as fb_ex:
                        token_queue.put(f"\n❌ Kết nối API thất bại và fallback local lỗi: {fb_ex}")
                        fallback_done = True
            if not fallback_done:
                if isinstance(exc, httpx.TimeoutException):
                    token_queue.put("\n❌ Máy chủ AI không phản hồi (Quá thời gian kết nối).")
                else:
                    token_queue.put(f"\n❌ Kết nối API thất bại: {str(exc)}")
        except httpx.HTTPStatusError as exc:
            token_queue.put(f"\n❌ Lỗi phản hồi HTTP {exc.response.status_code}: {exc.response.text}")
        except Exception as ex:
            token_queue.put(f"\n❌ Sự cố ngoài dự kiến ở luồng AI: {str(ex)}")
            logger.error(f"Stream Error: {str(ex)}")
        finally:
            token_queue.put(None)

    @staticmethod
    def _chat_endpoint(base_url: str) -> str:
        endpoint = str(base_url or "").strip().rstrip("/")
        if endpoint and not endpoint.endswith("/chat/completions"):
            endpoint += "/chat/completions"
        return endpoint

    @staticmethod
    def _build_headers(api_key: str) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if api_key and api_key.strip():
            # Server local (LM Studio/Ollama) không cần key; "Bearer " rỗng bị vài proxy từ chối
            headers["Authorization"] = f"Bearer {api_key.strip()}"
        return headers

    @staticmethod
    def _notify_offline_fallback(message: str) -> None:
        logger.warning(f"[LLM-Fallback] {message}")
        try:
            from src.core.event_bus import event_bus
            event_bus.notify.emit("warning", message, 4500)
        except Exception:
            pass

    @staticmethod
    def _pick_local_fallback_llm_id() -> Optional[str]:
        """Chọn model LLM cục bộ đã tải sẵn trên đĩa (không tự tải mạng khi đang offline)."""
        try:
            from src.core.system_settings import SystemSettingsManager
            from src.services import local_llm
        except Exception:
            return None

        preferred = None
        try:
            preferred = str(getattr(SystemSettingsManager().settings, "translate_builtin_model", "") or "").strip()
        except Exception:
            preferred = None
        if preferred and local_llm.is_available(preferred):
            return local_llm.resolve_model_id(preferred)
        for spec in local_llm.list_builtin_models():
            mid = spec.get("id")
            if mid and local_llm.is_available(mid):
                return mid
        return None

    @staticmethod
    def _resolve_local_fallback_endpoint() -> Optional[tuple[str, str, str]]:
        """Khởi động LLM cục bộ dự phòng nếu đã có đủ file trên máy."""
        model_id = LLMAPIService._pick_local_fallback_llm_id()
        if not model_id:
            return None
        try:
            from src.services import local_llm
            fb_url, fb_key = local_llm.ensure_running(model_id)
            return fb_url, fb_key, model_id
        except Exception as ex:
            logger.warning(f"[LLM-Fallback] Không khởi động được LLM cục bộ ({model_id}): {ex}")
            return None

    @staticmethod
    def _stream_chat_completions(
        endpoint: str,
        headers: dict[str, str],
        payload: dict,
        timeout_settings: "httpx.Timeout",
        token_queue: queue.Queue,
        cancel_event: Optional[threading.Event],
    ) -> bool:
        emitted_any = False
        with httpx.Client(timeout=timeout_settings) as client:
            with client.stream("POST", endpoint, headers=headers, json=payload) as response:
                response.raise_for_status()
                for line in response.iter_lines():
                    if cancel_event and cancel_event.is_set():
                        logger.info("🛑 Đã ngắt kết nối AI stream theo yêu cầu.")
                        break
                    if not line or not line.startswith("data: "):
                        continue
                    data_str = line[6:].strip()
                    if data_str == "[DONE]":
                        break
                    try:
                        data_json = json.loads(data_str)
                        delta = data_json.get("choices", [{}])[0].get("delta", {})
                        content_chunk = delta.get("content", "")
                        if content_chunk:
                            emitted_any = True
                            token_queue.put(content_chunk)
                    except json.JSONDecodeError:
                        pass
                    except Exception as e:
                        logger.warning(f"Lỗi bóc tách JSON chunk: {e}")
        return emitted_any

    @staticmethod
    def _post_chat_completions(
        endpoint: str,
        headers: dict[str, str],
        payload: dict,
        timeout_cfg: "httpx.Timeout",
    ) -> str:
        client = getattr(LLMAPIService, "_sync_client", None)
        if client is None or getattr(client, "is_closed", True):
            client = httpx.Client()
            LLMAPIService._sync_client = client
        resp = client.post(endpoint, headers=headers, json=payload, timeout=timeout_cfg)
        resp.raise_for_status()
        data = resp.json()
        return str(data["choices"][0]["message"]["content"])

    @staticmethod
    def probe_llm_api_connection(
        *,
        provider_id: str,
        base_url: str,
        model_name: str,
        api_key: str,
        timeout: float = 10.0,
    ) -> tuple[bool, str, list[str]]:
        """Kiểm tra kết nối & xác thực tới LLM API; trả (ok, thông báo, danh sách model từ /models)."""
        if not LLMAPIService.is_available():
            return False, "Thiếu thư viện httpx trong môi trường.", []
        url = str(base_url or "").strip().rstrip("/")
        if not url.lower().startswith(("http://", "https://")):
            return False, "Base URL không hợp lệ.", []
        if not str(model_name or "").strip():
            return False, "Chưa nhập hoặc chọn tên model.", []
        preset = LLMAPIService.get_llm_provider(provider_id)
        if preset.get("requires_key") and not str(api_key or "").strip():
            return False, f"Thiếu API key cho {preset['label']}.", []

        headers = LLMAPIService._build_headers(api_key)
        probe_url = f"{url}/models"
        try:
            with httpx.Client(timeout=timeout) as client:
                resp = client.get(probe_url, headers=headers)
            if resp.status_code in (200, 204):
                discovered: list[str] = []
                if resp.status_code == 200:
                    try:
                        raw_models = (resp.json() or {}).get("data") or []
                        discovered = [
                            str(item.get("id") or "").strip()
                            for item in raw_models
                            if isinstance(item, dict) and str(item.get("id") or "").strip()
                        ]
                    except Exception:
                        discovered = []
                if not discovered:
                    discovered = list(preset.get("models") or ())
                return True, f"Kết nối thành công tới {preset['label']}.", discovered
            if resp.status_code in (401, 403):
                return False, f"Xác thực thất bại (HTTP {resp.status_code}): kiểm tra lại API key.", []
            if resp.status_code == 404 and not preset.get("requires_key"):
                return True, f"Máy chủ phản hồi ({preset['label']}).", list(preset.get("models") or ())
            return False, f"Máy chủ trả về HTTP {resp.status_code}.", []
        except Exception as ex:
            if preset.get("is_local"):
                return False, f"Không kết nối được {preset['label']} ({url}) — hãy chắc chắn server đang chạy.", []
            return False, f"Không kết nối được: {ex}", []

    @staticmethod
    def fetch_ai_sync(
        base_url: str,
        api_key: str,
        model_name: str,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.1,
        timeout_sec: float = 45.0,
    ) -> str:
        """Gọi đồng bộ API chat completions (dùng cho luồng phụ tái cấu trúc ngữ nghĩa)."""
        if not LLMAPIService.is_available():
            raise RuntimeError("Thư viện 'httpx' chưa được cài đặt trong môi trường Python.")
        is_builtin_local = str(base_url or "").strip().lower().startswith(BUILTIN_BASE_URL)
        if is_builtin_local:
            timeout_sec = max(timeout_sec, BUILTIN_TIMEOUT_SEC)
        base_url, api_key = LLMAPIService._resolve_endpoint(base_url, api_key)
        endpoint = LLMAPIService._chat_endpoint(base_url)
        if not endpoint:
            raise RuntimeError("Chưa cấu hình Base URL cho AI Chat API.")

        headers = LLMAPIService._build_headers(api_key)
        payload = {
            "model": (model_name or "local-model").strip(),
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": float(temperature),
            "stream": False,
        }
        if is_builtin_local:
            payload["cache_prompt"] = True
        timeout_cfg = httpx.Timeout(connect=10.0, read=timeout_sec, write=20.0, pool=10.0)
        try:
            return LLMAPIService._post_chat_completions(endpoint, headers, payload, timeout_cfg)
        except httpx.HTTPStatusError as ex:
            raise RuntimeError(f"Lỗi HTTP {ex.response.status_code} từ AI API.") from ex
        except (httpx.TimeoutException, httpx.RequestError) as ex:
            if not is_builtin_local:
                fb = LLMAPIService._resolve_local_fallback_endpoint()
                if fb is not None:
                    fb_url, fb_key, fb_model = fb
                    LLMAPIService._notify_offline_fallback(
                        f"Mất kết nối AI API — tự động chuyển sang LLM cục bộ ({fb_model})."
                    )
                    fb_payload = dict(payload)
                    fb_payload["model"] = fb_model
                    fb_payload["cache_prompt"] = True
                    fb_timeout = httpx.Timeout(connect=10.0, read=max(timeout_sec, BUILTIN_TIMEOUT_SEC), write=20.0, pool=10.0)
                    try:
                        return LLMAPIService._post_chat_completions(
                            LLMAPIService._chat_endpoint(fb_url),
                            LLMAPIService._build_headers(fb_key),
                            fb_payload,
                            fb_timeout,
                        )
                    except Exception as fb_ex:
                        raise RuntimeError(
                            f"Mất kết nối AI API và fallback sang LLM cục bộ thất bại: {fb_ex}"
                        ) from fb_ex
            if isinstance(ex, httpx.TimeoutException):
                raise RuntimeError("Máy chủ AI không phản hồi kịp (quá thời gian kết nối).") from ex
            raise RuntimeError(f"Không kết nối được tới AI API: {ex}") from ex
