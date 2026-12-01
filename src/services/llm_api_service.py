# -*- coding: utf-8 -*-
import json
import queue
import threading
from typing import Optional
from src.core.logger import logger

try:
    import httpx  # pyright: ignore[reportMissingImports]
except Exception:
    httpx = None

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
        if not LLMAPIService.is_available():
            token_queue.put("\n❌ Thư viện 'httpx' chưa được cài đặt trong môi trường Python.")
            token_queue.put(None)
            return

        # Chuẩn hóa Endpoint
        endpoint = base_url.rstrip("/")
        if not endpoint.endswith("/chat/completions"):
            endpoint += "/chat/completions"

        headers = {"Content-Type": "application/json"}
        if api_key:
            # Server local (LM Studio/Ollama) không cần key; "Bearer " rỗng bị vài proxy từ chối
            headers["Authorization"] = f"Bearer {api_key}"
        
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
                {"role": "user", "content": user_prompt}
            ],
            "temperature": 0.3 if is_replace_mode else 0.7,
            "stream": True
        }

        timeout_settings = httpx.Timeout(connect=10.0, read=60.0, write=20.0, pool=10.0)

        try:
            with httpx.Client(timeout=timeout_settings) as client:
                with client.stream("POST", endpoint, headers=headers, json=payload) as response:
                    response.raise_for_status()
                    
                    for line in response.iter_lines():
                        if cancel_event and cancel_event.is_set():
                            logger.info("🛑 Đã ngắt kết nối AI stream theo yêu cầu.")
                            break
                        if not line: continue
                        if line.startswith("data: "):
                            data_str = line[6:].strip()
                            if data_str == "[DONE]": break
                            try:
                                data_json = json.loads(data_str)
                                delta = data_json.get("choices", [{}])[0].get("delta", {})
                                content_chunk = delta.get("content", "")
                                if content_chunk:
                                    token_queue.put(content_chunk)
                            except json.JSONDecodeError:
                                pass
                            except Exception as e:
                                logger.warning(f"Lỗi bóc tách JSON chunk: {e}")

        except httpx.TimeoutException:
            token_queue.put("\n❌ Máy chủ AI không phản hồi (Quá thời gian kết nối).")
        except httpx.HTTPStatusError as exc:
            token_queue.put(f"\n❌ Lỗi phản hồi HTTP {exc.response.status_code}: {exc.response.text}")
        except httpx.RequestError as exc:
            token_queue.put(f"\n❌ Kết nối API thất bại: {str(exc)}")
        except Exception as ex:
            token_queue.put(f"\n❌ Sự cố ngoài dự kiến ở luồng AI: {str(ex)}")
            logger.error(f"Stream Error: {str(ex)}")
        finally:
            token_queue.put(None)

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
        endpoint = base_url.strip().rstrip("/")
        if not endpoint:
            raise RuntimeError("Chưa cấu hình Base URL cho AI Chat API.")
        if not endpoint.endswith("/chat/completions"):
            endpoint += "/chat/completions"

        headers = {"Content-Type": "application/json"}
        if api_key and api_key.strip():
            headers["Authorization"] = f"Bearer {api_key.strip()}"

        payload = {
            "model": (model_name or "local-model").strip(),
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": float(temperature),
            "stream": False,
        }
        timeout_cfg = httpx.Timeout(connect=10.0, read=timeout_sec, write=20.0, pool=10.0)
        try:
            with httpx.Client(timeout=timeout_cfg) as client:
                resp = client.post(endpoint, headers=headers, json=payload)
                resp.raise_for_status()
                data = resp.json()
                return str(data["choices"][0]["message"]["content"])
        except httpx.TimeoutException as ex:
            raise RuntimeError("Máy chủ AI không phản hồi kịp (quá thời gian kết nối).") from ex
        except httpx.HTTPStatusError as ex:
            raise RuntimeError(f"Lỗi HTTP {ex.response.status_code} từ AI API.") from ex
        except httpx.RequestError as ex:
            raise RuntimeError(f"Không kết nối được tới AI API: {ex}") from ex
