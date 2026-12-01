# -*- coding: utf-8 -*-
"""
Facade Module tương thích ngược 100% với toàn bộ hệ thống.
Tất cả các thành phần UI Audio Panel đã được module hóa chuẩn mực vào package src.ui.panels.audio
"""
from src.ui.panels.audio.panel import AudioPanel
from src.ui.panels.audio.sections import LoudnessNormSection, SfxEngineSection

__all__ = [
    "AudioPanel",
    "LoudnessNormSection",
    "SfxEngineSection",
]
