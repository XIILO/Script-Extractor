# -*- coding: utf-8 -*-
"""
Facade Module tương thích ngược 100% với toàn bộ hệ thống.
Tất cả các thành phần UI AutoEdit đã được module hóa chuẩn mực vào package src.ui.panels.autoedit
"""
from src.ui.panels.autoedit.panel import AutoEditStudioPanel
from src.ui.panels.autoedit.widgets import InteractiveFramingCanvas, EventsInputDialog, AutomationModuleCard

__all__ = [
    "AutoEditStudioPanel",
    "InteractiveFramingCanvas",
    "EventsInputDialog",
    "AutomationModuleCard",
]
