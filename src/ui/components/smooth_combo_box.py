# -*- coding: utf-8 -*-
from PySide6.QtWidgets import QComboBox, QGraphicsOpacityEffect
from PySide6.QtCore import QPropertyAnimation, QParallelAnimationGroup, QPoint, Qt
from src.ui.motion import MotionTokens


class SmoothComboBox(QComboBox):
    """
    QComboBox nâng cấp chuẩn Studio:
    - Popup Dropdown trượt hạ xuống theo đường cong Bézier êm ái (150ms).
    - Đóng tức thì 0ms khi chọn item (Zero Latency).
    - Hoàn toàn tương thích 100% với API của QComboBox gốc.
    """
    def __init__(self, parent=None):
        super().__init__(parent)
        self._is_animating = False

    def showPopup(self):
        super().showPopup()
        if MotionTokens.DURATION_DROPDOWN_EXPAND <= 0:
            return
        popup = self.view().window()

        if not popup or self._is_animating:
            return

        # 1. Đo đạc hình học của Popup
        target_geo = popup.geometry()
        target_height = target_geo.height()
        start_y = target_geo.y() - 6  # Trượt nhẹ 6px từ trên xuống

        # 2. Thiết lập Opacity Effect cho Popup
        opacity_effect = QGraphicsOpacityEffect(popup)
        popup.setGraphicsEffect(opacity_effect)

        # 3. Xây dựng hoạt ảnh song song (Height + Position + Fade)
        anim_group = QParallelAnimationGroup(popup)

        # Hoạt ảnh trượt vị trí Y
        pos_anim = QPropertyAnimation(popup, b"pos")
        pos_anim.setDuration(MotionTokens.DURATION_DROPDOWN_EXPAND)
        pos_anim.setEasingCurve(MotionTokens.bezier_snappy())
        pos_anim.setStartValue(QPoint(target_geo.x(), start_y))
        pos_anim.setEndValue(QPoint(target_geo.x(), target_geo.y()))

        # Hoạt ảnh Fade in
        fade_anim = QPropertyAnimation(opacity_effect, b"opacity")
        fade_anim.setDuration(MotionTokens.DURATION_DROPDOWN_EXPAND)
        fade_anim.setStartValue(0.0)
        fade_anim.setEndValue(1.0)

        anim_group.addAnimation(pos_anim)
        anim_group.addAnimation(fade_anim)

        self._is_animating = True
        anim_group.finished.connect(lambda: setattr(self, "_is_animating", False))
        anim_group.start(QPropertyAnimation.DeleteWhenStopped)