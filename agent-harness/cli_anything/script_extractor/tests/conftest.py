# -*- coding: utf-8 -*-
import os
import weakref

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


def destroy_leftover_settings_dialogs(app=None) -> int:
    """
    Hủy tất định mọi SystemSettingsDialog KHÔNG có cha còn sót lại (test tạo xong chỉ close()).

    Nếu để Python GC phá vòng tham chiếu của hộp thoại đã dựng trang Hệ thống / Phím tắt, phía C++
    bị hủy sai thứ tự -> heap corruption (0xC0000374) làm chết cả tiến trình pytest ở một test bất kỳ
    phía sau. Trong app thật hộp thoại luôn có cha (settings_host) nên Qt hủy đúng thứ tự.
    """
    # Không quét app.topLevelWidgets(): tạo wrapper cho mọi cửa sổ cấp cao còn sót (AppWindow dở dang...)
    # sau mỗi test cũng chạm vùng nhớ nguy hiểm. Chỉ duyệt đúng các hộp thoại đã ghi nhận lúc tạo.
    import shiboken6

    if QApplication.instance() is None:
        return 0
    from PySide6.QtCore import QCoreApplication, QEvent

    leftovers = [
        w for w in list(_LIVE_SETTINGS_DIALOGS)
        if shiboken6.isValid(w) and w.parent() is None
    ]
    for w in leftovers:
        _LIVE_SETTINGS_DIALOGS.discard(w)
        w.close()
        w.deleteLater()
    if leftovers:
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    return len(leftovers)


_LIVE_SETTINGS_DIALOGS = weakref.WeakSet()


def install_settings_dialog_tracking() -> None:
    """Ghi nhận (weakref) mọi SystemSettingsDialog được tạo; gọi nhiều lần vẫn chỉ cài 1 lần."""
    from src.ui.components.system_settings_dialog import SystemSettingsDialog

    if getattr(SystemSettingsDialog.__init__, "_se_tracked", False):
        return
    original_init = SystemSettingsDialog.__init__

    def _tracked_init(self, *args, **kwargs):
        original_init(self, *args, **kwargs)
        _LIVE_SETTINGS_DIALOGS.add(self)

    _tracked_init._se_tracked = True
    _tracked_init._se_original = original_init
    SystemSettingsDialog.__init__ = _tracked_init


@pytest.fixture(scope="session", autouse=True)
def _track_settings_dialogs_session():
    install_settings_dialog_tracking()
    yield
    from src.ui.components.system_settings_dialog import SystemSettingsDialog

    original = getattr(SystemSettingsDialog.__init__, "_se_original", None)
    if original is not None:
        SystemSettingsDialog.__init__ = original


@pytest.fixture(autouse=True)
def _destroy_settings_dialogs_deterministically():
    yield
    destroy_leftover_settings_dialogs()


@pytest.fixture(autouse=True)
def _no_blocking_modal_dialogs(monkeypatch):
    """
    Hộp thoại xác nhận modal (vd "Lưu dự án trước khi thoát?" khi đóng cửa sổ có clip) sẽ treo test chờ người bấm.
    Chặn tại gốc không cho mở hộp thoại: trả giá trị thoát an toàn rồi báo lỗi ở teardown (tránh ném exception
    bên trong C++ closeEvent gây access violation). Test nào cần thì tự monkeypatch lại.
    """
    from src.ui.components.themed_confirm_dialog import ThemedConfirmDialog

    triggered: list[str] = []

    def _block(default_ret):
        def _handler(cls, parent=None, *, title="", **kw):
            triggered.append(title or "<modal>")
            return default_ret
        return classmethod(_handler)

    monkeypatch.setattr(ThemedConfirmDialog, "ask_confirm", _block(False))
    monkeypatch.setattr(ThemedConfirmDialog, "ask_save", _block(ThemedConfirmDialog.DISCARD))
    monkeypatch.setattr(ThemedConfirmDialog, "ask_info", _block(None))
    monkeypatch.setattr(ThemedConfirmDialog, "ask_warning", _block(None))
    monkeypatch.setattr(ThemedConfirmDialog, "ask_error", _block(None))
    monkeypatch.setattr(ThemedConfirmDialog, "ask_update", _block(ThemedConfirmDialog.CANCEL))
    yield
    if triggered:
        raise AssertionError(
            f"Test bật hộp thoại modal {triggered!r} (sẽ treo chờ người bấm): hãy monkeypatch nó trong test"
        )
