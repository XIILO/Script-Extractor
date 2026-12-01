# -*- coding: utf-8 -*-
import json
import os
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from src.core.logger import logger  # logger chung của app: logger theo __name__ không có handler nên lỗi không vào file log

class PresetStore:
    """
    Service quản lý lưu trữ Preset xuống đĩa (JSON Storage Service).
    Đảm bảo tính toàn vẹn dữ liệu, chống hỏng file JSON và tương thích chuẩn ISO UTC hiện đại.
    """
    def __init__(self, storage_path: str, system_defaults: Optional[Dict[str, Dict[str, Any]]] = None):
        self.storage_path = storage_path
        self.system_defaults = system_defaults or {}

    def get_system_presets(self) -> Dict[str, Dict[str, Any]]:
        """Trả về danh sách Preset hệ thống mặc định (Read-only)."""
        return self.system_defaults

    def load_user_presets(self) -> Dict[str, Dict[str, Any]]:
        """Đọc danh sách Preset từ đĩa, hỗ trợ cả cấu trúc bọc 'presets' lẫn cấu trúc phẳng."""
        if not os.path.exists(self.storage_path):
            return {}

        try:
            with open(self.storage_path, "r", encoding="utf-8") as handle:
                payload = json.load(handle)
                if not isinstance(payload, dict):
                    return {}

                if "presets" in payload and isinstance(payload["presets"], dict):
                    return {str(k): v for k, v in payload["presets"].items() if isinstance(v, dict)}

                flat_presets = {}
                for k, v in payload.items():
                    if k not in ("version", "updated_at", "description") and isinstance(v, dict):
                        flat_presets[str(k)] = v
                return flat_presets

        except json.JSONDecodeError as ex:
            # File hỏng: cất sang .bak để lần lưu sau không ghi đè mất dữ liệu người dùng có thể cứu
            logger.error(f"File Preset hỏng '{self.storage_path}', đã chuyển sang .bak: {ex}")
            try:
                os.replace(self.storage_path, self.storage_path + ".bak")
            except OSError:
                pass
        except OSError as ex:
            # Lỗi đọc tạm thời (file đang bị khóa...): KHÔNG đổi tên file, chỉ báo lỗi
            logger.error(f"Không đọc được file Preset '{self.storage_path}': {ex}")
        return {}

    def load_all_presets(self) -> Dict[str, Dict[str, Any]]:
        all_presets = {}
        for name, config in self.system_defaults.items():
            all_presets[name] = {
                "name": name,
                "is_system": True,
                "config": config
            }
        
        user_presets = self.load_user_presets()
        for name, data in user_presets.items():
            if name not in self.system_defaults:
                config = data.get("config", data)
                all_presets[name] = {
                    "name": name,
                    "is_system": False,
                    "config": config,
                    "updated_at": data.get("updated_at", "")
                }
        return all_presets

    def save_user_presets(self, user_presets: Dict[str, Dict[str, Any]]) -> bool:
        """
        Ghi danh sách Preset người dùng xuống file JSON an toàn chuẩn Doanh nghiệp.
        Có cơ chế fallback ghi đè trực tiếp nếu Windows chặn os.replace.
        """
        try:
            os.makedirs(os.path.dirname(self.storage_path), exist_ok=True)
            payload = {
                "version": 1,
                "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "presets": user_presets,
            }
            temp_path = self.storage_path + ".tmp"
            with open(temp_path, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False, indent=2)

            try:
                os.replace(temp_path, self.storage_path)
            except OSError:
                if os.path.exists(self.storage_path):
                    os.remove(self.storage_path)
                os.rename(temp_path, self.storage_path)

            return True
        except Exception as ex:
            logger.error(f"Lưu file Preset thất bại '{self.storage_path}': {ex}", exc_info=True)
            return False

    def upsert(self, name: str, config: Dict[str, Any]) -> bool:
        clean_name = name.strip()
        if not clean_name or clean_name in self.system_defaults:
            return False

        user_presets = self.load_user_presets()
        user_presets[clean_name] = {
            "name": clean_name,
            "config": config,
            "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        return self.save_user_presets(user_presets)

    def delete(self, name: str) -> bool:
        clean_name = name.strip()
        if clean_name in self.system_defaults:
            return False

        user_presets = self.load_user_presets()
        if clean_name in user_presets:
            del user_presets[clean_name]
            self.save_user_presets(user_presets)
            return True
        return False
