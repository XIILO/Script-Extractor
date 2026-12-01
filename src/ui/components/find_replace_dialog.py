import re
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QCheckBox, QMessageBox
)
from PySide6.QtCore import Qt

class FindReplaceDialog(QDialog):
    """Hộp thoại Tìm kiếm & Thay thế hàng loạt Adobe Style cho Script Editor."""

    def __init__(self, parent=None, on_find_next=None, on_replace=None, on_replace_all=None):
        super().__init__(parent)
        self.setWindowTitle("Tìm & Thay thế")
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowContextHelpButtonHint)

        self.on_find_next = on_find_next
        self.on_replace = on_replace
        self.on_replace_all = on_replace_all

        self._build_ui()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(2, 2, 2, 2)
        layout.setSpacing(8)

        # Row 1: Find Text
        row1 = QHBoxLayout()
        lbl_find = QLabel("Tìm kiếm:")
        lbl_find.setFixedWidth(75)
        self.txt_find = QLineEdit(self)
        self.txt_find.setPlaceholderText("Nhập từ cần tìm...")
        row1.addWidget(lbl_find)
        row1.addWidget(self.txt_find)
        layout.addLayout(row1)

        # Row 2: Replace Text
        row2 = QHBoxLayout()
        lbl_replace = QLabel("Thay thế:")
        lbl_replace.setFixedWidth(75)
        self.txt_replace = QLineEdit(self)
        self.txt_replace.setPlaceholderText("Nhập nội dung thay thế...")
        row2.addWidget(lbl_replace)
        row2.addWidget(self.txt_replace)
        layout.addLayout(row2)

        # Row 3: Options
        row3 = QHBoxLayout()
        self.chk_match_case = QCheckBox("Phân biệt hoa/thường")
        self.chk_regex = QCheckBox("Regex")
        row3.addWidget(self.chk_match_case)
        row3.addWidget(self.chk_regex)
        row3.addStretch()
        layout.addLayout(row3)

        # Row 4: Buttons
        row4 = QHBoxLayout()
        btn_find = QPushButton("Tìm tiếp")
        btn_find.clicked.connect(self._handle_find)

        btn_rep = QPushButton("Thay thế")
        btn_rep.clicked.connect(self._handle_replace)

        btn_rep_all = QPushButton("Thay thế tất cả")
        btn_rep_all.setObjectName("primaryButton")
        btn_rep_all.clicked.connect(self._handle_replace_all)

        row4.addWidget(btn_find)
        row4.addWidget(btn_rep)
        row4.addWidget(btn_rep_all)
        layout.addLayout(row4)

    def get_search_options(self):
        find_text = self.txt_find.text()
        replace_text = self.txt_replace.text()
        is_case = self.chk_match_case.isChecked()
        is_regex = self.chk_regex.isChecked()
        return find_text, replace_text, is_case, is_regex

    def _validate_and_get_pattern(self) -> tuple[str, str, bool, bool] | None:
        find_text, replace_text, is_case, is_regex = self.get_search_options()
        if not find_text:
            return None

        # Kiểm tra tính hợp lệ của Regex trước khi đẩy xuống Controller
        if is_regex:
            try:
                re.compile(find_text)
                self.txt_find.setStyleSheet("")  # Trả lại màu viền bình thường
            except re.error as err:
                self.txt_find.setStyleSheet("border: 1px solid @{danger}; background-color: @{danger_container};")
                self.txt_find.setToolTip(f"Cú pháp Regex không hợp lệ: {err}")
                return None
        else:
            self.txt_find.setStyleSheet("")
            self.txt_find.setToolTip("")

        return find_text, replace_text, is_case, is_regex

    def _handle_find(self):
        opts = self._validate_and_get_pattern()
        if not opts: return
        find_text, _, is_case, is_regex = opts
        if self.on_find_next:
            self.on_find_next(find_text, is_case, is_regex)

    def _handle_replace(self):
        opts = self._validate_and_get_pattern()
        if not opts: return
        find_text, replace_text, is_case, is_regex = opts
        if self.on_replace:
            self.on_replace(find_text, replace_text, is_case, is_regex)

    def _handle_replace_all(self):
        opts = self._validate_and_get_pattern()
        if not opts: return
        find_text, replace_text, is_case, is_regex = opts
        if self.on_replace_all:
            self.on_replace_all(find_text, replace_text, is_case, is_regex)