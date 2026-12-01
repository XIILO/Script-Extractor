# -*- coding: utf-8 -*-
"""Header thống nhất cho mọi trang (mẫu Top App Bar của pyqt6-ui-designer, dạng 2 tầng cho panel hẹp).

Tầng 1: tên trang + điều khiển riêng (tab con). Tầng 2 (nếu trang có): toolbar công cụ của trang.
Cả hai nằm trong MỘT khối, kẻ 1 đường đáy duy nhất để tách khỏi nội dung. Trước đây tên trang và toolbar là
2 dải rời cùng màu với body nên không đọc ra là header. Không dồn vào 1 dòng như top bar của skill vì panel
chỉ rộng ~360px: Media/Kịch bản sẽ tràn.

Trang nào cũng có header kể cả khi không có tab con: người dùng luôn thấy mình đang ở đâu.
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QVBoxLayout, QLabel, QWidget, QSizePolicy

from src.ui import design_tokens as T


class PanelHeader(QFrame):
    def __init__(self, title: str, parent=None):
        super().__init__(parent)
        self.setObjectName("panelHeader")
        self.setAttribute(Qt.WA_StyledBackground, True)
        # Cao đúng theo nội dung: không thì khi ẩn toolbar (tab Cấu hình AI) header bị kéo giãn, tên trang trôi xuống
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        root = QVBoxLayout(self)
        # Đệm đáy bằng nhau dù có toolbar hay không: header các trang cao đều theo nhịp 4px
        root.setContentsMargins(0, T.SPACING_XS, 0, T.SPACING_XS)
        root.setSpacing(0)

        title_row = QWidget(self)
        title_row.setFixedHeight(44)
        self._lay = QHBoxLayout(title_row)
        self._lay.setContentsMargins(T.SPACING_MD, 0, T.SPACING_SM + 4, 0)
        self._lay.setSpacing(T.SPACING_SM)

        self.lbl_title = QLabel(title, title_row)
        self.lbl_title.setObjectName("panelHeaderTitle")
        self._lay.addWidget(self.lbl_title)

        # Chấm cạnh tên trang: tín hiệu nhẹ cho "có thay đổi chưa xuất" (kiểu chấm trên tab của VS Code/macOS)
        self.dot = QLabel(title_row)
        self.dot.setObjectName("panelHeaderDot")
        self.dot.setFixedSize(7, 7)
        self.dot.hide()
        self._lay.addWidget(self.dot, 0, Qt.AlignVCenter)
        self._lay.addStretch(1)
        root.addWidget(title_row)
        self._root = root
        self._title_row = title_row

    def set_dot(self, visible: bool, tooltip: str = ""):
        self.dot.setVisible(visible)
        self.dot.setToolTip(tooltip)

    def add_trailing(self, widget: QWidget):
        widget.setParent(self._title_row)
        self._lay.addWidget(widget)

    def set_toolbar(self, toolbar: QWidget):
        """Đưa toolbar của trang lên tầng 2 của header (lấy khỏi layout cũ trong panel)."""
        toolbar.setParent(self)
        self._root.addWidget(toolbar)
