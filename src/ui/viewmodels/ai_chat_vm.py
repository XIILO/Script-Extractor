# -*- coding: utf-8 -*-
import json
import os
import queue
import threading
from typing import Optional, Callable
from PySide6.QtCore import QObject, Signal

from src.core.utils import AppEnvironment
from src.core.event_bus import event_bus
from src.services.llm_api_service import LLMAPIService

API_CONFIG_RELATIVE_PATH = os.path.join("config", "ai_chat_api.json")


class AIChatViewModel(QObject):
    """
    ViewModel quản lý nghiệp vụ Kết nối Mạng LLM, Điều phối Luồng Stream và Cấu hình API.
    Thiết kế Single-Worker Concurrency, hỗ trợ ngắt kết nối tức thời (Graceful Abort).
    """
    token_received = Signal(str)
    stream_started = Signal()
    stream_finished = Signal(str)
    system_message = Signal(str, str, str)
    config_loaded = Signal(str, str, str)
    prompt_injected = Signal(str, bool)

    def __init__(self, base_dir: Optional[str] = None, parent: Optional[QObject] = None):
        super().__init__(parent)
        self.base_dir = base_dir
        self._is_streaming = False
        self._cancel_event = threading.Event()
        self._accumulated_tokens = []
        self._active_callback: Optional[Callable] = None
        self._active_replace_mode = False
        self._pending_replace_callback: Optional[Callable] = None
        self._is_next_send_replace = False

        event_bus.ai_prompt_requested.connect(self.inject_prompt_and_prepare)

    def _resolve_config_path(self) -> str:
        base = self.base_dir or AppEnvironment.get_base_dir()
        return os.path.join(base, API_CONFIG_RELATIVE_PATH)

    def load_api_config(self) -> None:
        path = self._resolve_config_path()
        if not os.path.exists(path):
            self.config_loaded.emit("http://localhost:1234/v1", "local-model", "lm-studio")
            return

        try:
            with open(path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            if isinstance(data, dict):
                base_url = str(data.get("base_url", "http://localhost:1234/v1"))
                model_name = str(data.get("model_name", "local-model"))
                api_key = str(data.get("api_key", "lm-studio"))
                self.config_loaded.emit(base_url, model_name, api_key)
        except Exception:
            self.config_loaded.emit("http://localhost:1234/v1", "local-model", "lm-studio")

    def save_api_config(self, base_url: str, model_name: str, api_key: str) -> bool:
        path = self._resolve_config_path()
        payload = {
            "base_url": base_url.strip(),
            "model_name": model_name.strip(),
            "api_key": api_key.strip()
        }
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False, indent=2)
            self.system_message.emit("Hệ thống", "Đã lưu cấu hình API thành công.", "system")
            return True
        except Exception as ex:
            self.system_message.emit("Hệ thống", f"Lưu cấu hình API thất bại: {ex}", "system")
            return False

    def cancel_stream(self):
        """Ra lệnh ngắt tiến trình stream hiện tại."""
        if self._is_streaming:
            self._cancel_event.set()
            self.system_message.emit("Hệ thống", "🛑 Đang dừng luồng AI...", "system")

    def send_prompt(
        self,
        prompt: str,
        base_url: str,
        model_name: str,
        api_key: str,
        is_replace_mode: bool = False,
        on_complete_callback: Optional[Callable] = None
    ) -> bool:
        if self._is_streaming:
            return False

        msg = prompt.strip()
        if not msg:
            return False

        clean_base_url = base_url.strip()
        if not clean_base_url:
            self.system_message.emit("Hệ thống", "⚠️ Vui lòng nhập Base URL!", "system")
            return False

        final_replace_mode = is_replace_mode or self._is_next_send_replace
        final_callback = on_complete_callback or self._pending_replace_callback

        self._is_next_send_replace = False
        self._pending_replace_callback = None

        self._is_streaming = True
        self._cancel_event.clear()
        self._accumulated_tokens = []
        self._active_callback = final_callback
        self._active_replace_mode = final_replace_mode

        clean_model = model_name.strip() or "local-model"
        clean_key = api_key.strip() or "lm-studio"

        self.system_message.emit("Bạn", msg, "user")
        self.stream_started.emit()

        threading.Thread(
            target=self._direct_stream_worker,
            args=(clean_base_url, clean_key, clean_model, msg, final_replace_mode),
            daemon=True
        ).start()
        return True

    def _direct_stream_worker(
        self, base_url: str, api_key: str, model_name: str, user_prompt: str, is_replace_mode: bool
    ):
        """Single-Worker tinh gọn: Bóc tách trực tiếp token và đẩy về UI Thread."""
        if not LLMAPIService.is_available():
            self.system_message.emit("Hệ thống", "❌ Thư viện 'httpx' chưa được cài đặt.", "system")
            self._finalize_stream()
            return

        token_queue = queue.Queue()

        def _network_fetch():
            LLMAPIService.fetch_ai_stream(
                base_url, api_key, model_name, user_prompt, is_replace_mode, token_queue, self._cancel_event
            )

        net_thread = threading.Thread(target=_network_fetch, daemon=True)
        net_thread.start()

        try:
            while True:
                try:
                    token = token_queue.get(timeout=60.0)
                    if token is None:
                        break
                    self._accumulated_tokens.append(token)
                    self.token_received.emit(token)
                except queue.Empty:
                    if self._cancel_event.is_set():
                        break
                    self.system_message.emit("Hệ thống", "⚠️ Kết nối AI quá hạn (Timeout).", "system")
                    break
        except Exception as e:
            self.system_message.emit("Hệ thống", f"❌ Lỗi xử lý luồng AI: {str(e)}", "system")
        finally:
            self._finalize_stream()

    def _finalize_stream(self):
        self._is_streaming = False
        full_reply = "".join(self._accumulated_tokens).strip()

        if self._active_replace_mode and full_reply.startswith('"') and full_reply.endswith('"'):
            full_reply = full_reply[1:-1].strip()

        self.stream_finished.emit(full_reply)

        if self._active_callback:
            self._active_callback(full_reply)
            self._active_callback = None

    def inject_prompt_and_prepare(
        self, prompt_text: str, is_replace_mode: bool = False, auto_send: bool = False, on_complete_callback: Optional[Callable] = None
    ):
        if is_replace_mode:
            self._is_next_send_replace = True
            self._pending_replace_callback = on_complete_callback
            self.system_message.emit("Hệ thống", "⚡ Đã chọn đoạn văn bản. Nhập yêu cầu cụ thể rồi bấm Gửi.", "system")

        self.prompt_injected.emit(prompt_text, auto_send)
