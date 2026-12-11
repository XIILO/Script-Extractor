# -*- coding: utf-8 -*-
"""
Từ vựng trạng thái dùng chung cho menu chuột phải. Xem docs/MENU_DESIGN.md §5.

Chỉ dùng đúng các chuỗi này để lý do bị xám không trôi thành nhiều biến thể ("chưa có câu",
"chưa đặt I/O", "trống"… cho cùng một tình huống).

Kèm quy ước thứ tự: **hành động xoá luôn nằm cuối menu**, ngăn cách bằng 1 đường kẻ.
`install_delete_last_guard()` gắn bộ lọc sự kiện cấp ứng dụng nên áp cho MỌI menu chuột phải
(kể cả menu con và menu do panel/timeline/dashboard tự dựng), trừ menu của thanh MenuBar.
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QApplication, QMenu, QMenuBar

NO_IO = "(chưa đặt I/O)"
NEED_TWO = "(cần ≥ 2 câu)"
EMPTY = "(trống)"
OFF = "(đang tắt)"
BUSY = "(đang xử lý)"
EXPORTING = "(đang xuất)"
NO_VIDEO = "(không có video)"
NO_AUDIO = "(không có âm thanh)"
RECOMMENDED = "(Đề xuất)"


#: Tiền tố (đã bỏ dấu '&', viết thường) của một hành động phá huỷ dữ liệu.
DESTRUCTIVE_PREFIXES = ("xoá", "xóa", "xoá bỏ", "xóa bỏ", "delete", "remove", "destroy")


def action_key(action) -> str:
    """Chuỗi so khớp của action: bỏ '&' mnemonics, phần phím tắt sau tab, dấu '…' cuối."""
    text = (action.text() or "").replace("&", "")
    text = text.split("\t", 1)[0].strip().rstrip(".…").strip()
    return " ".join(text.lower().split())


def is_destructive_action(action) -> bool:
    """Action có phải là hành động xoá (cần đẩy xuống cuối menu) hay không."""
    if action is None or action.isSeparator():
        return False
    key = action_key(action)
    if not key:
        return False
    for prefix in DESTRUCTIVE_PREFIXES:
        if key == prefix:
            return True
        if key.startswith(prefix + " ") or key.startswith(prefix + "("):
            return True
    return False


def ensure_destructive_last(menu: QMenu) -> bool:
    """Đưa mọi action xoá xuống cuối `menu`, chèn 1 vạch ngăn cách phía trước.

    Áp cho cả action có menu con ("Xoá điểm In/Out >"): giữ nguyên QAction nên submenu không mất.
    Trả về True nếu menu bị đổi thứ tự (dùng cho test). Gọi lại nhiều lần vẫn an toàn.
    """
    actions = list(menu.actions())
    if not actions:
        return False

    non_sep = [a for a in actions if not a.isSeparator()]
    keep = [a for a in non_sep if not is_destructive_action(a)]
    doomed = [a for a in non_sep if is_destructive_action(a)]
    if not doomed:
        return False
    # Đã đúng thứ tự (nhóm xoá nằm cuối, giữ nguyên thứ tự tương đối)?
    if non_sep[len(keep):] == doomed:
        return False

    # Giữ nguyên thứ tự cũ của nhóm không xoá (kèm vạch ngăn cách của chúng), bỏ vạch cuối.
    ordered: list = []
    for action in actions:
        if is_destructive_action(action):
            continue
        ordered.append(action)
    while ordered and ordered[-1].isSeparator():
        ordered.pop()

    for action in actions:
        menu.removeAction(action)
    for action in ordered:
        menu.addAction(action)
    if ordered:
        menu.addSeparator()
    for action in doomed:
        menu.addAction(action)
    return True


def _inside_menubar(menu: QMenu) -> bool:
    """Menu thuộc cụm MenuBar (menu chuẩn của app) thì giữ nguyên bố cục gốc."""
    widget = menu.parentWidget()
    while widget is not None:
        if isinstance(widget, QMenuBar):
            return True
        widget = widget.parentWidget()
    return False


_GUARD_ATTR = "_jev_delete_last_guard"


class DeleteLastGuard(QObject):
    """Bộ lọc sự kiện: trước khi mọi QMenu hiện lên, đẩy hành động xoá xuống cuối."""

    def __init__(self, app: QApplication):
        super().__init__(app)
        self._app = app
        # Tự gỡ mình khi ứng dụng thoát để không còn bộ lọc/connection nào treo lại.
        app.aboutToQuit.connect(self.detach)

    def eventFilter(self, obj, event):  # noqa: N802 - API Qt
        if event.type() == QEvent.Show and isinstance(obj, QMenu) and not _inside_menubar(obj):
            try:
                ensure_destructive_last(obj)
            except (RuntimeError, AttributeError):
                # Menu đã bị huỷ trong lúc dựng: bỏ qua, không làm sập luồng UI.
                pass
        return False

    def detach(self) -> bool:
        """Gỡ bộ lọc khỏi QApplication và ngắt kết nối aboutToQuit (gọi được nhiều lần)."""
        app, self._app = self._app, None
        if app is None:
            return False
        try:
            app.removeEventFilter(self)
        except RuntimeError:
            pass
        try:
            app.aboutToQuit.disconnect(self.detach)
        except (RuntimeError, TypeError):
            pass
        if getattr(app, _GUARD_ATTR, None) is self:
            delattr(app, _GUARD_ATTR)
        self.setParent(None)
        self.deleteLater()
        return True


def install_delete_last_guard(app: QApplication | None = None) -> DeleteLastGuard | None:
    """Gắn guard 1 lần cho cả ứng dụng (idempotent). Không có QApplication thì trả None."""
    app = app or QApplication.instance()
    if app is None:
        return None
    guard = getattr(app, _GUARD_ATTR, None)
    if isinstance(guard, DeleteLastGuard):
        return guard
    guard = DeleteLastGuard(app)
    app.installEventFilter(guard)
    setattr(app, _GUARD_ATTR, guard)
    return guard


def uninstall_delete_last_guard(app: QApplication | None = None) -> bool:
    """Gỡ guard khỏi ứng dụng (dùng khi thoát / trong test). Trả True nếu có gỡ."""
    app = app or QApplication.instance()
    if app is None:
        return False
    guard = getattr(app, _GUARD_ATTR, None)
    if not isinstance(guard, DeleteLastGuard):
        return False
    return guard.detach()
