# -*- coding: utf-8 -*-
"""
Bộ điều phối phím tắt thống nhất, chống nhiễu cho Windows PowerToys / AutoHotkey / IME.

Nguyên tắc:
- Không dùng QShortcut / QAction.setShortcut() phân tán (tránh QShortcutMap mơ hồ khi SendInput gửi
  scanCode=0 hoặc chuyển đổi phím bổ trợ tổng hợp).
- Chuẩn hoá tổ hợp phím về mã nguyên sạch (chỉ giữ Ctrl/Shift/Alt/Meta, bỏ KeypadModifier/GroupSwitchModifier).
- Hỗ trợ fallback qua Windows Virtual Key (nativeVirtualKey) khi Shift+số, IME tiếng Việt (UniKey/EVKey),
  hoặc sự kiện giả lập trả về Key_unknown / ký tự không phải ASCII.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from PySide6.QtCore import QEvent, QKeyCombination, QSize, Qt, Signal
from PySide6.QtGui import QKeyEvent, QKeySequence
from PySide6.QtWidgets import QKeySequenceEdit, QLineEdit, QToolButton


SHORTCUT_MOD_MASK = (
    Qt.ControlModifier | Qt.ShiftModifier | Qt.AltModifier | Qt.MetaModifier
)

MODIFIER_ONLY_KEYS = frozenset({
    int(Qt.Key_Control),
    int(Qt.Key_Shift),
    int(Qt.Key_Alt),
    int(Qt.Key_Meta),
    int(Qt.Key_AltGr),
    int(Qt.Key_CapsLock),
    int(Qt.Key_NumLock),
    int(Qt.Key_ScrollLock),
})

# 0xFF: PowerToys / SendInput dummy suppression key; 0xE7: VK_PACKET
IGNORED_VIRTUAL_KEYS = frozenset({0xFF, 0xE7})


def _build_vk_to_qt_key() -> dict[int, Qt.Key]:
    mapping: dict[int, Qt.Key] = {
        0x08: Qt.Key_Backspace,
        0x09: Qt.Key_Tab,
        0x0D: Qt.Key_Return,
        0x1B: Qt.Key_Escape,
        0x20: Qt.Key_Space,
        0x21: Qt.Key_PageUp,
        0x22: Qt.Key_PageDown,
        0x23: Qt.Key_End,
        0x24: Qt.Key_Home,
        0x25: Qt.Key_Left,
        0x26: Qt.Key_Up,
        0x27: Qt.Key_Right,
        0x28: Qt.Key_Down,
        0x2E: Qt.Key_Delete,
        0x6B: Qt.Key_Plus,
        0x6D: Qt.Key_Minus,
        0xBA: Qt.Key_Semicolon,
        0xBB: Qt.Key_Equal,
        0xBC: Qt.Key_Comma,
        0xBD: Qt.Key_Minus,
        0xBE: Qt.Key_Period,
        0xBF: Qt.Key_Slash,
        0xC0: Qt.Key_QuoteLeft,
        0xDB: Qt.Key_BracketLeft,
        0xDC: Qt.Key_Backslash,
        0xDD: Qt.Key_BracketRight,
        0xDE: Qt.Key_Apostrophe,
    }
    for i in range(10):
        mapping[0x30 + i] = Qt.Key(int(Qt.Key_0) + i)
        mapping[0x60 + i] = Qt.Key(int(Qt.Key_0) + i)
    for i in range(26):
        mapping[0x41 + i] = Qt.Key(int(Qt.Key_A) + i)
    for i in range(24):
        mapping[0x70 + i] = Qt.Key(int(Qt.Key_F1) + i)
    return mapping


VK_TO_QT_KEY: dict[int, Qt.Key] = _build_vk_to_qt_key()


def clean_modifiers(mods) -> Qt.KeyboardModifier:
    """Lọc bỏ KeypadModifier / GroupSwitchModifier, chỉ giữ 4 phím bổ trợ chuẩn."""
    return Qt.KeyboardModifiers(mods) & SHORTCUT_MOD_MASK


def has_command_modifier(seq_str: str) -> bool:
    """Đúng khi phím tắt dùng phím lệnh (Ctrl/Alt/Meta hoặc F1-F24), không xung đột việc gõ chữ thường."""
    if not seq_str:
        return False
    seq = QKeySequence(seq_str)
    if seq.isEmpty():
        return False
    comb = seq[0]
    mods = clean_modifiers(comb.keyboardModifiers())
    if mods & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier):
        return True
    key_int = int(comb.key())
    return int(Qt.Key_F1) <= key_int <= int(Qt.Key_F24)


def normalize_sequence_code(seq_str: str) -> int | None:
    """Chuyển chuỗi QKeySequence thành mã kết hợp sạch (int) để tra O(1)."""
    if not seq_str:
        return None
    seq = QKeySequence(seq_str)
    if seq.isEmpty():
        return None
    comb = seq[0]
    key = comb.key()
    if int(key) in MODIFIER_ONLY_KEYS or key == Qt.Key_unknown:
        return None
    mods = clean_modifiers(comb.keyboardModifiers())
    return QKeyCombination(mods, key).toCombined()


def _append_unique(out: list[int], code: int) -> None:
    if code not in out:
        out.append(code)


def _add_key_with_aliases(out: list[int], mods: Qt.KeyboardModifier, key: Qt.Key) -> None:
    key_int = int(key)
    if key_int == 0 or key_int == int(Qt.Key_unknown) or key_int in MODIFIER_ONLY_KEYS:
        return
    _append_unique(out, QKeyCombination(mods, key).toCombined())

    if key == Qt.Key_Enter:
        _append_unique(out, QKeyCombination(mods, Qt.Key_Return).toCombined())
    elif key == Qt.Key_Backtab:
        _append_unique(out, QKeyCombination(mods | Qt.ShiftModifier, Qt.Key_Tab).toCombined())
    elif mods & Qt.ControlModifier:
        if key == Qt.Key_Plus:
            _append_unique(out, QKeyCombination(mods, Qt.Key_Equal).toCombined())
        elif key == Qt.Key_Equal:
            _append_unique(out, QKeyCombination(mods, Qt.Key_Plus).toCombined())


def key_candidates_from_event(event: QKeyEvent) -> list[int]:
    """
    Sinh danh sách ứng viên mã phím tắt theo thứ tự ưu tiên từ QKeyEvent.
    Trả về [] nếu là phím bổ trợ đơn thuần hoặc VK giả lập bị bỏ qua.
    """
    key_int = int(event.key())
    vk = int(event.nativeVirtualKey() or 0)
    if key_int in MODIFIER_ONLY_KEYS or vk in IGNORED_VIRTUAL_KEYS:
        return []

    mods = clean_modifiers(event.modifiers())
    candidates: list[int] = []

    if key_int not in (0, int(Qt.Key_unknown)):
        _add_key_with_aliases(candidates, mods, Qt.Key(key_int))

    vk_key = VK_TO_QT_KEY.get(vk)
    if vk_key is not None:
        _add_key_with_aliases(candidates, mods, vk_key)

    return candidates


def canonical_key_combination(event: QKeyEvent) -> QKeyCombination | None:
    """
    Chuẩn hoá tổ hợp phím để ghi vào ô cài đặt phím tắt:
    ưu tiên ánh xạ từ nativeVirtualKey khi Qt trả Key_unknown, Shift+số, hoặc ký tự IME không phải ASCII.
    """
    key_int = int(event.key())
    vk = int(event.nativeVirtualKey() or 0)
    if key_int in MODIFIER_ONLY_KEYS or vk in IGNORED_VIRTUAL_KEYS:
        return None

    mods = clean_modifiers(event.modifiers())
    vk_key = VK_TO_QT_KEY.get(vk)
    text = event.text() or ""
    non_ascii_text = bool(text) and any(ord(ch) > 127 for ch in text)
    shifted_digit_vk = bool(mods & Qt.ShiftModifier) and (0x30 <= vk <= 0x39 or 0x60 <= vk <= 0x69)

    if vk_key is not None and (
        key_int in (0, int(Qt.Key_unknown))
        or shifted_digit_vk
        or non_ascii_text
    ):
        chosen_key = vk_key
    elif key_int not in (0, int(Qt.Key_unknown)):
        chosen_key = Qt.Key(key_int)
    elif vk_key is not None:
        chosen_key = vk_key
    else:
        return None

    if chosen_key == Qt.Key_Enter:
        chosen_key = Qt.Key_Return
    elif chosen_key == Qt.Key_Backtab:
        mods = mods | Qt.ShiftModifier
        chosen_key = Qt.Key_Tab

    return QKeyCombination(mods, chosen_key)


@dataclass(frozen=True)
class ShortcutBinding:
    callback: Callable[[], None]
    skip_if_typing: bool = True
    req_media: bool = False
    allow_repeat: bool = False
    allow_in_fullscreen: bool = False
    predicate: Callable[[], bool] | None = None


class ShortcutDispatcher:
    """Bảng điều phối phím tắt O(1) duy nhất cho toàn cửa sổ."""

    def __init__(self) -> None:
        self._bindings: dict[int, ShortcutBinding] = {}

    def clear(self) -> None:
        self._bindings.clear()

    def bind_code(self, code: int, binding: ShortcutBinding, *, override: bool = False) -> bool:
        if override or code not in self._bindings:
            self._bindings[code] = binding
            return True
        return False

    def bind(self, seq_str: str, binding: ShortcutBinding, *, override: bool = False) -> bool:
        code = normalize_sequence_code(seq_str)
        if code is None:
            return False
        return self.bind_code(code, binding, override=override)

    def resolve(
        self,
        event: QKeyEvent,
        *,
        is_typing: bool,
        media_loaded: bool,
        is_fullscreen: bool,
    ) -> ShortcutBinding | None:
        for code in key_candidates_from_event(event):
            binding = self._bindings.get(code)
            if binding is None:
                continue
            if is_fullscreen and not binding.allow_in_fullscreen:
                continue
            if binding.skip_if_typing and is_typing:
                continue
            if binding.req_media and not media_loaded:
                continue
            if binding.predicate is not None and not binding.predicate():
                continue
            return binding
        return None

    def handle_event(
        self,
        event: QEvent,
        *,
        is_typing: bool,
        media_loaded: bool,
        is_fullscreen: bool,
    ) -> bool:
        etype = event.type()
        if etype not in (QEvent.ShortcutOverride, QEvent.KeyPress):
            return False
        if not isinstance(event, QKeyEvent):
            return False

        binding = self.resolve(
            event,
            is_typing=is_typing,
            media_loaded=media_loaded,
            is_fullscreen=is_fullscreen,
        )
        if binding is None:
            return False

        if etype == QEvent.ShortcutOverride:
            event.accept()
            return True

        if event.isAutoRepeat() and not binding.allow_repeat:
            event.accept()
            return True

        event.accept()
        binding.callback()
        return True


class PowerToysKeySequenceEdit(QKeySequenceEdit):
    """
    Ô ghi phím tắt tương thích PowerToys / AutoHotkey / UniKey (ghi ngay lần bấm đầu)
    kèm nút xoá (×) vector căn giữa tuyệt đối theo chiều dọc, đồng bộ theme Sáng/Tối.
    """

    _CLEAR_BTN_SIZE = 20

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._clear_enabled = False
        self.setFixedHeight(32)

        self._line_edit = self.findChild(QLineEdit)
        if self._line_edit is not None:
            self._line_edit.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            self._line_edit.setStyleSheet(
                "QLineEdit { padding: 0px 28px 0px 10px; min-height: 0px; border-radius: 6px; font-size: 12px; }"
            )

        self._clear_btn = QToolButton(self)
        self._clear_btn.setObjectName("kseClearBtn")
        self._clear_btn.setFixedSize(self._CLEAR_BTN_SIZE, self._CLEAR_BTN_SIZE)
        self._clear_btn.setIconSize(QSize(11, 11))
        self._clear_btn.setCursor(Qt.PointingHandCursor)
        self._clear_btn.setFocusPolicy(Qt.NoFocus)
        self._clear_btn.setToolTip("Xoá phím tắt")
        self._clear_btn.setStyleSheet(
            "QToolButton#kseClearBtn { background: transparent; border: none; border-radius: 4px; padding: 0px; margin: 0px; }"
            "QToolButton#kseClearBtn:hover { background-color: @{surface_high}; }"
            "QToolButton#kseClearBtn:pressed { background-color: @{surface_highest}; }"
        )
        self._clear_btn.hide()
        self._clear_btn.clicked.connect(self._on_clear_clicked)
        self.keySequenceChanged.connect(lambda _seq: self._sync_clear_btn())

        try:
            from src.ui.theme_manager import theme
            self._refresh_clear_icon()
            theme.theme_changed.connect(self._on_theme_changed)
            self.destroyed.connect(self._disconnect_theme)
        except Exception:
            pass

    def _refresh_clear_icon(self) -> None:
        from src.ui.icons import get_icon
        self._clear_btn.setIcon(get_icon("close", "text_muted", 11))

    def _on_theme_changed(self, _mode: str) -> None:
        self._refresh_clear_icon()

    def _disconnect_theme(self) -> None:
        try:
            from src.ui.theme_manager import theme
            theme.theme_changed.disconnect(self._on_theme_changed)
        except (RuntimeError, TypeError):
            pass

    def _on_clear_clicked(self) -> None:
        self.clear()
        self._sync_clear_btn()
        self.editingFinished.emit()

    def setClearButtonEnabled(self, enable: bool) -> None:  # noqa: N802
        # Không bật nút 'x' mặc định của Qt (bị lệch đáy do QKeySequenceEdit nội bộ); dùng nút vector căn giữa riêng
        super().setClearButtonEnabled(False)
        self._clear_enabled = bool(enable)
        self._sync_clear_btn()

    def setKeySequence(self, keySequence: QKeySequence | str) -> None:  # noqa: N802, N803
        super().setKeySequence(keySequence)
        self._sync_clear_btn()

    def _sync_clear_btn(self) -> None:
        vis = self._clear_enabled and not self.keySequence().isEmpty()
        self._clear_btn.setVisible(vis)
        if vis:
            self._reposition_clear_btn()
            self._clear_btn.raise_()

    def _reposition_clear_btn(self) -> None:
        sz = self._CLEAR_BTN_SIZE
        x = max(0, self.width() - sz - 6)
        y = max(0, (self.height() - sz) // 2)
        self._clear_btn.setGeometry(x, y, sz, sz)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self._line_edit is not None:
            self._line_edit.setGeometry(0, 0, self.width(), self.height())
        self._reposition_clear_btn()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        mods = clean_modifiers(event.modifiers())
        if key in (Qt.Key_Tab, Qt.Key_Backtab) and not (mods & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier)):
            super().keyPressEvent(event)
            return
        if key == Qt.Key_Escape and mods == Qt.NoModifier:
            super().keyPressEvent(event)
            return

        comb = canonical_key_combination(event)
        if comb is None:
            event.accept()
            return

        self.setKeySequence(QKeySequence(comb))
        self.editingFinished.emit()
        event.accept()


class ShortcutSearchEdit(QLineEdit):
    """
    Ô tìm kiếm phím tắt lai (Hybrid):
    - Mặc định vừa gõ tên chức năng bằng tiếng Việt, vừa bắt trực tiếp mọi tổ hợp phím tắt
      (Ctrl/Alt/Meta + phím, F1-F24, Delete, Shift+mũi tên, hoặc Space khi ô đang trống) để lọc thẳng chức năng tương ứng.
    - Khi bật chế độ Bắt phím (`capture_mode=True`): mọi phím đơn (C, I, O, M, [, ], 1, Shift+K...)
      cũng được bắt ngay như tổ hợp phím tắt và lọc khớp chính xác phím tắt đó.
    """

    capture_mode_changed = Signal(bool)
    shortcut_query_changed = Signal(str, object)  # (chuỗi hiển thị, list[int] | None)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._capture_mode: bool = False
        self._captured_codes: list[int] | None = None
        self._setting_capture_text: bool = False
        self.setClearButtonEnabled(True)
        self._sync_placeholder()
        self.textChanged.connect(self._on_text_changed)

    @property
    def capture_mode(self) -> bool:
        return self._capture_mode

    @property
    def captured_codes(self) -> list[int] | None:
        return list(self._captured_codes) if self._captured_codes is not None else None

    def set_capture_mode(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if self._capture_mode == enabled:
            return
        self._capture_mode = enabled
        self._sync_placeholder()
        self.capture_mode_changed.emit(enabled)
        if enabled:
            self.setFocus(Qt.OtherFocusReason)

    def _sync_placeholder(self) -> None:
        if self._capture_mode:
            self.setPlaceholderText("Đang bắt phím tắt — bấm trực tiếp bất kỳ phím / tổ hợp phím nào (Esc để thoát)...")
        else:
            self.setPlaceholderText("Gõ tên chức năng hoặc bấm trực tiếp tổ hợp phím tắt hiện tại (VD: Ctrl+J, F5, Space)...")

    def _on_text_changed(self, text: str) -> None:
        if not self._setting_capture_text:
            self._captured_codes = None
        self.shortcut_query_changed.emit(text, self.captured_codes)

    def _should_auto_capture(self, event: QKeyEvent) -> bool:
        key_int = int(event.key())
        vk = int(event.nativeVirtualKey() or 0)
        if key_int in MODIFIER_ONLY_KEYS or vk in IGNORED_VIRTUAL_KEYS:
            return False
        mods = clean_modifiers(event.modifiers())
        if self._capture_mode:
            return key_int != int(Qt.Key_Escape)
        # Tổ hợp có Ctrl / Alt / Meta: luôn bắt trực tiếp để tìm phím tắt (kể cả Ctrl+C / Ctrl+V / Ctrl+A / Ctrl+Z)
        if mods & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier):
            return True
        # Phím chức năng F1-F24 hoặc Delete khi ô trống / đang giữ tổ hợp bắt được
        if int(Qt.Key_F1) <= key_int <= int(Qt.Key_F24):
            return True
        if key_int == int(Qt.Key_Delete) and (not self.text() or self._captured_codes is not None):
            return True
        # Space khi ô đang trống hoặc đang hiển thị phím tắt vừa bắt
        if key_int == int(Qt.Key_Space) and (not self.text() or self._captured_codes is not None):
            return True
        # Shift + mũi tên / Home / End / phím số (Shift+1, Shift+3, Shift+Left, Shift+Right) khi ô trống hoặc đang ở kết quả bắt phím
        if (mods & Qt.ShiftModifier) and (not self.text() or self._captured_codes is not None):
            if key_int in (Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down, Qt.Key_Home, Qt.Key_End, Qt.Key_Tab, Qt.Key_Backtab):
                return True
        return False

    def _apply_captured_event(self, event: QKeyEvent) -> bool:
        comb = canonical_key_combination(event)
        if comb is None:
            return False
        codes = key_candidates_from_event(event)
        if not codes:
            codes = [comb.toCombined()]
        label = QKeySequence(comb).toString(QKeySequence.PortableText)
        if not label:
            return False
        self._captured_codes = codes
        self._setting_capture_text = True
        try:
            self.setText(label)
            self.selectAll()
        finally:
            self._setting_capture_text = False
        # Nếu text giống hệt lần trước, textChanged không phát -> phát thủ công để bảo đảm lọc khớp
        self.shortcut_query_changed.emit(label, list(codes))
        return True

    def event(self, event: QEvent) -> bool:
        if event.type() == QEvent.ShortcutOverride and isinstance(event, QKeyEvent):
            if self._should_auto_capture(event):
                event.accept()
                return True
        return super().event(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key_int = int(event.key())
        mods = clean_modifiers(event.modifiers())

        if key_int == int(Qt.Key_Escape) and mods == Qt.NoModifier:
            if self._capture_mode:
                self.set_capture_mode(False)
                event.accept()
                return
            if self.text():
                self.clear()
                event.accept()
                return
            super().keyPressEvent(event)
            return

        if key_int in MODIFIER_ONLY_KEYS:
            event.accept()
            return

        if self._should_auto_capture(event):
            if self._apply_captured_event(event):
                event.accept()
                return

        # Nếu đang hiển thị tổ hợp vừa bắt mà người dùng bấm Backspace hoặc gõ chữ thường -> xoá tổ hợp cũ để gõ tìm kiếm mới sạch sẽ
        if self._captured_codes is not None:
            if key_int in (int(Qt.Key_Backspace), int(Qt.Key_Delete)):
                self._captured_codes = None
                self.clear()
                event.accept()
                return
            if event.text() and event.text().isprintable():
                self._captured_codes = None
                self.blockSignals(True)
                self.clear()
                self.blockSignals(False)

        super().keyPressEvent(event)
