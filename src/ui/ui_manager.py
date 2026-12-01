from typing import Type
from PySide6.QtWidgets import QWidget
from src.ui.panels.base_panel import BaseConfigPanel
from src.ui.panels.whisper_panel import WhisperPanel

class UIManager:
    """Factory điều phối và sinh ra đúng giao diện cấu hình cho từng loại Engine (Registry Pattern)."""
    _REGISTRY: dict[str, Type[BaseConfigPanel]] = {
        "whisper": WhisperPanel,
        "ctranslate2": WhisperPanel,
    }

    @classmethod
    def register_panel(cls, engine_type: str, panel_cls: Type[BaseConfigPanel]) -> None:
        """Đăng ký linh hoạt panel mới khi ứng dụng mở rộng thêm Engine."""
        cls._REGISTRY[engine_type.lower()] = panel_cls

    @classmethod
    def create_panel(
        cls, 
        parent_frame: QWidget, 
        engine_type: str = "whisper", 
        base_dir: str | None = None, 
        available_models: dict = None
    ) -> BaseConfigPanel:
        panel_class = cls._REGISTRY.get(engine_type.lower(), WhisperPanel)
        return panel_class(parent_frame, base_dir=base_dir, available_models=available_models)