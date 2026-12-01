# -*- coding: utf-8 -*-
from PySide6.QtWidgets import (
    QFrame, QVBoxLayout, QHBoxLayout, QPushButton, QLabel, 
    QWidget, QSizePolicy
)
from PySide6.QtCore import Qt
from src.ui.icons import get_icon


class CollapsibleSection(QFrame):
    """
    Khung Accordion Native: Đóng mở tức thì 0ms, triệt tiêu hoàn toàn độ trễ và rung giật layout.
    Hỗ trợ hai phong cách hiển thị:
    - 'card': Khung thẻ bo góc nổi độc lập chuẩn Apple HIG.
    - 'datagrid': Nền trắng sạch, viền top trục hoành kéo dài fade vào màu trắng, phẳng hóa viền cạnh.
    """
    def __init__(self, title: str, icon_name: str = "sliders", is_expanded: bool = True, card_style: str = "card", has_switch: bool = False, is_enabled: bool = True, parent=None):
        super().__init__(parent)
        self.card_style = card_style
        self.has_switch = has_switch
        self._is_enabled = is_enabled
        self.setObjectName("datagridSection" if card_style == "datagrid" else "cardFrame")
        self._is_expanded = is_expanded
        self.title_text = title
        self.icon_name = icon_name

        # Dọc Preferred, không dùng Maximum: Maximum chặn chiều cao ở sizeHint (tính theo bề ngang mặc định) nên nhãn
        # tự xuống dòng trong panel hẹp bị cắt chữ. Không gian thừa của ScrollArea đã có addStretch cuối trang nhận
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)

        self._main_layout = QVBoxLayout(self)
        self._main_layout.setContentsMargins(0, 0, 0, 0)
        self._main_layout.setSpacing(0)

        # 1. Header Button
        self.header_btn = QPushButton(self)
        self.header_btn.setObjectName("accordionHeader")
        self.header_btn.setCursor(Qt.PointingHandCursor)
        self.header_btn.setFixedHeight(36)
        self.header_btn.setFocusPolicy(Qt.NoFocus)
        self.header_btn.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        btn_layout = QHBoxLayout(self.header_btn)
        h_padding = 16 if self.card_style == "datagrid" else 12
        btn_layout.setContentsMargins(h_padding, 0, h_padding, 0)
        btn_layout.setSpacing(8)
        
        self.lbl_title = QLabel(title, self.header_btn)
        self.lbl_title.setStyleSheet("font-weight: 600; font-size: 13px; color: #1d1d1f; background: transparent;")

        btn_layout.addWidget(self.lbl_title)
        btn_layout.addStretch()
        
        if self.has_switch:
            from src.ui.components.apple_switch import AppleSwitch
            self.chk_enable = AppleSwitch(self.header_btn)
            self.chk_enable.setChecked(self._is_enabled)
            self.chk_enable.toggled.connect(self._on_switch_toggled)
            btn_layout.addWidget(self.chk_enable)
        else:
            self.lbl_chevron = QLabel(self.header_btn)
            self.lbl_chevron.setStyleSheet("background: transparent;")
            self._update_chevron_icon()
            btn_layout.addWidget(self.lbl_chevron)

        # Gắn thẻ metadata trạng thái ban đầu cho UI Engine
        self.header_btn.setProperty("expanded", self._is_expanded)
        self.header_btn.clicked.connect(self.toggle)
        self._main_layout.addWidget(self.header_btn)

        # [Vách ngăn chống Lem Góc]: Đường kẻ 1px màu #F7F5F0 tương đồng với đường kẻ hàng Datagrid
        self.separator_line = QFrame(self)
        self.separator_line.setFrameShape(QFrame.HLine)
        sep_margin = 12 if self.card_style == "datagrid" else 0
        # Vạch dưới header không còn dùng: section chỉ có 1 đường kẻ ở đáy (QSS #datagridSection)
        self.separator_line.setStyleSheet("background: transparent; border: none;")
        self.separator_line.setFixedHeight(0)
        self._main_layout.addWidget(self.separator_line)

        # 2. Viewport Container (Không setStyleSheet trực tiếp để tránh ô nhiễm cascade lên toolbox con)
        self.content_area = QWidget(self)
        self.content_area.setContentsMargins(0, 0, 0, 0)
        self.content_area.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        
        # 3. Inner Wrapper
        self.inner_widget = QWidget(self.content_area)
        self.inner_widget.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)

        self.content_layout = QVBoxLayout(self.inner_widget)
        self._inner_h_margin = 16 if self.card_style == "datagrid" else 14
        # Cung cấp đúng 1 lớp đệm duy nhất cho toàn bộ không gian bên trong Card
        # Header đã cao 40px: lề trên nhỏ để dòng đầu không cách tiêu đề quá xa so với nhịp giữa các dòng
        self.content_layout.setContentsMargins(self._inner_h_margin, 4, self._inner_h_margin, 16)
        self.content_layout.setSpacing(12)

        area_layout = QVBoxLayout(self.content_area)
        area_layout.setContentsMargins(0, 0, 0, 0)
        area_layout.setSpacing(0)
        area_layout.addWidget(self.inner_widget)

        self._main_layout.addWidget(self.content_area)

        # 4. Khởi tạo trạng thái ban đầu (Chỉ dùng Visibility, cấm hack MaximumHeight gây nổ Layout)
        if not self._is_expanded:
            self.content_area.setVisible(False)
            self.separator_line.setVisible(False)
        else:
            self.content_area.setVisible(True)
            self.separator_line.setVisible(True)
            
        if self.has_switch:
            self.inner_widget.setEnabled(self._is_enabled)

    def _on_switch_toggled(self, checked: bool):
        self._is_enabled = checked
        # 1. Kích hoạt / Vô hiệu hóa (Gray out) toàn bộ form bên trong
        self.inner_widget.setEnabled(checked)
        
        # 2. Đồng bộ trạng thái vật lý: Bật -> Mở rộng Card | Tắt -> Thu gọn Card
        # Dùng cờ _internal_toggle để vượt qua rào chắn khóa Header
        self._internal_toggle = True
        try:
            if checked and not self._is_expanded:
                self.toggle()
            elif not checked and self._is_expanded:
                self.toggle()
        finally:
            self._internal_toggle = False
            
        if hasattr(self, "state_changed"):
            self.state_changed.emit(checked)
            
    def is_checked(self) -> bool:
        if self.has_switch: return self.chk_enable.isChecked()
        return True
        
    def set_checked(self, checked: bool):
        if self.has_switch: self.chk_enable.setChecked(checked)
        
    def set_settings_layout(self, layout):
        # Alias tương thích ngược cho AutomationModuleCard cũ
        self.set_content_layout(layout)

    def _update_chevron_icon(self):
        if not self.has_switch:
            icon_key = "chevron_down" if self._is_expanded else "chevron_right"
            self.lbl_chevron.setPixmap(get_icon(icon_key, "#86868b", 13).pixmap(13, 13))

    def set_content_layout(self, layout):
        """Gán layout nghiệp vụ vào Inner Wrapper."""
        QWidget().setLayout(self.content_layout)
        self.content_layout = layout
        # Header đã cao 40px: lề trên nhỏ để dòng đầu không cách tiêu đề quá xa so với nhịp giữa các dòng
        self.content_layout.setContentsMargins(self._inner_h_margin, 4, self._inner_h_margin, 16)
        self.inner_widget.setLayout(self.content_layout)

    def toggle(self):
        """Đóng mở tức thời 0ms đạt tốc độ tối đa."""
        # [CRITICAL FIX]: Khóa cứng UX. Nếu Card có Switch, cấm việc click Header làm đóng/mở Card.
        if getattr(self, "_internal_toggle", False) == False and self.has_switch:
            return
            
        self._is_expanded = not self._is_expanded
        self._update_chevron_icon()
        
        self.header_btn.setProperty("expanded", self._is_expanded)
        self.header_btn.style().unpolish(self.header_btn)
        self.header_btn.style().polish(self.header_btn)
        
        if self._is_expanded:
            self.content_area.setVisible(True)
            self.separator_line.setVisible(True)
        else:
            self.content_area.setVisible(False)
            self.separator_line.setVisible(False)

    def _on_animation_finished(self):
        pass
