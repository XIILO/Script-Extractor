# -*- coding: utf-8 -*-
import pytest
from PySide6.QtWidgets import QApplication


@pytest.fixture(scope="session", autouse=True)
def _qt_app_session():
    """Giữ một thực thể QApplication sống xuyên suốt cả phiên pytest để tránh lỗi hủy C++ giữa các file test."""
    app = QApplication.instance() or QApplication([])
    yield app
