from abc import ABCMeta, abstractmethod
from PySide6.QtWidgets import QWidget, QFormLayout, QSizePolicy, QComboBox, QSpinBox, QDoubleSpinBox
from PySide6.QtCore import Qt

class QABCMeta(type(QWidget), ABCMeta):
    """Metaclass kết hợp giữa Shiboken (Qt) và ABCMeta để triệt tiêu xung đột Metaclass."""
    pass

class BaseConfigPanel(QWidget, metaclass=QABCMeta):
    """
    Lớp cơ sở trừu tượng mang theo UIFactory dành riêng cho các Bảng cấu hình AI.
    Ép buộc tính nhất quán 100% trong toàn bộ ứng dụng.
    """
    # Panel bên chỉ rộng ~360px: cột nhãn hẹp lại để ô chọn (tên model, preset) không bị cắt chữ
    FORM_LABEL_MIN_WIDTH = 88
    FORM_LABEL_MAX_WIDTH = 116
    
    def __init__(self, parent=None, *args, **kwargs):
        super().__init__(parent, *args, **kwargs)

    @abstractmethod
    def get_config(self) -> dict:
        """Trả về dictionary chứa các thông số người dùng đã chọn."""
        pass

    def create_form_layout(self) -> QFormLayout:
        """Khởi tạo khung nhập liệu chuẩn mực của hệ thống (Design System)."""
        f_lay = QFormLayout()
        f_lay.setFieldGrowthPolicy(QFormLayout.ExpandingFieldsGrow)
        f_lay.setRowWrapPolicy(QFormLayout.DontWrapRows)
        f_lay.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        f_lay.setFormAlignment(Qt.AlignTop)
        f_lay.setHorizontalSpacing(12)
        f_lay.setVerticalSpacing(10)
        # [CRITICAL FIX]: Giao toàn quyền Margin cho component cha chứa nó để chống lẹm khung (Clipping)
        f_lay.setContentsMargins(0, 0, 0, 0)
        return f_lay

    def setup_control(self, widget: QWidget) -> QWidget:
        """Ép khuôn kích thước và triệt tiêu cuộn chuột vô tình trên các Form Input."""
        widget.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        widget.setMinimumWidth(50)
        widget.setMinimumHeight(28)  # Tăng min-height lên 28px để dropdown, text có đuôi (g, y) và outline không bị cắt lẹm
        if hasattr(widget, "setFocusPolicy"):
            widget.setFocusPolicy(Qt.StrongFocus)
        if isinstance(widget, QComboBox):
            widget.wheelEvent = lambda event: event.ignore()
            # [CRITICAL FIX]: Ngăn ComboBox bị kẹt do text dài, ép nó phải thu hẹp linh hoạt chống tràn viền
            widget.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            # Ô hẹp vẫn có thể cắt chữ (tên model dài): tooltip luôn hiện đầy đủ lựa chọn hiện tại
            widget.currentTextChanged.connect(widget.setToolTip)
        elif isinstance(widget, (QSpinBox, QDoubleSpinBox)):
            widget.wheelEvent = lambda event: event.ignore()
        return widget

    def normalize_form_label_widths(self, root: QWidget) -> None:
        """Quét vòng lặp toàn bộ Form, ép Label phải bằng nhau để cột control thẳng tắp."""
        forms = root.findChildren(QFormLayout)
        label_widgets = []
        for form in forms:
            for row in range(form.rowCount()):
                item = form.itemAt(row, QFormLayout.LabelRole)
                if item and item.widget():
                    label_widgets.append(item.widget())

        for lbl in label_widgets:
            lbl.setMinimumWidth(self.FORM_LABEL_MIN_WIDTH)
            lbl.setMaximumWidth(self.FORM_LABEL_MAX_WIDTH)
            lbl.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
            lbl.setWordWrap(True)
