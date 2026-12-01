# -*- coding: utf-8 -*-
"""
Hệ thống Motion Tokens chuẩn hóa chế độ phản hồi tức thì (Instant Zero-Latency Response).
"""
from PySide6.QtCore import QEasingCurve


class MotionTokens:
    @staticmethod
    def spring_bouncy() -> QEasingCurve:
        return QEasingCurve(QEasingCurve.Linear)

    @staticmethod
    def spring_smooth() -> QEasingCurve:
        return QEasingCurve(QEasingCurve.Linear)

    @staticmethod
    def spring_snappy() -> QEasingCurve:
        return QEasingCurve(QEasingCurve.Linear)

    @staticmethod
    def bezier_fluid() -> QEasingCurve:
        return QEasingCurve(QEasingCurve.Linear)

    @staticmethod
    def bezier_snappy() -> QEasingCurve:
        return QEasingCurve(QEasingCurve.Linear)

    # Thiết lập thời lượng 0ms để đạt tốc độ phản hồi tức thời tuyệt đối
    DURATION_ACCORDION_EXPAND = 0
    DURATION_DROPDOWN_EXPAND = 0
    DURATION_DRAWER_SLIDE = 0
    DURATION_MENU_FADE = 0
    DURATION_TOAST_BOUNCE = 0
