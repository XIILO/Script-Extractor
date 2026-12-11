# -*- coding: utf-8 -*-
import os

import pytest
from PySide6.QtWidgets import QApplication

# Cấm mọi lời gọi mạng trong bộ test: thread SSL của bộ kiểm tra cập nhật sống dài và đụng lúc
# teardown -> heap corruption (0xC0000374) trên Windows, làm cả bộ test chết ngẫu nhiên.
os.environ.setdefault("STT_NO_UPDATE_CHECK", "1")


@pytest.fixture(scope="session", autouse=True)
def _qt_app_session():
    """Giữ một thực thể QApplication sống xuyên suốt cả phiên pytest để tránh lỗi hủy C++ giữa các file test."""
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture(autouse=True)
def _no_blocking_modal_dialogs(monkeypatch):
    """
    Hộp thoại xác nhận modal (vd "Lưu dự án trước khi thoát?" khi đóng cửa sổ có clip) sẽ treo test chờ người bấm.
    Chặn tại gốc: bật hộp thoại thì lỗi ngay thay vì treo. Test nào cần thì tự monkeypatch lại.
    """
    from src.ui.components.themed_confirm_dialog import ThemedConfirmDialog

    def _fail(cls, parent=None, *, title="", **kw):
        raise AssertionError(f"Test bật hộp thoại modal '{title}' (sẽ treo chờ người bấm): hãy monkeypatch nó trong test")

    monkeypatch.setattr(ThemedConfirmDialog, "ask_confirm", classmethod(_fail))
