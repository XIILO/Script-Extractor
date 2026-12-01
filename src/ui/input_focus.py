# -*- coding: utf-8 -*-
from PySide6.QtWidgets import QApplication, QLineEdit, QTextEdit, QPlainTextEdit, QKeySequenceEdit


def is_typing_in_text_input() -> bool:
    """Ô nhập chữ hoặc ô ghi phím tắt đang giữ focus thì phím tắt một chữ cái (K, J, L, C, F...) phải nhường."""
    focused = QApplication.focusWidget()
    if focused is None:
        return False
    if isinstance(focused, (QLineEdit, QTextEdit, QPlainTextEdit, QKeySequenceEdit)):
        return True
    # Focus có thể nằm ở viewport con của QTextEdit/QPlainTextEdit hoặc QLineEdit con trong QKeySequenceEdit
    return isinstance(focused.parentWidget(), (QTextEdit, QPlainTextEdit, QKeySequenceEdit))
