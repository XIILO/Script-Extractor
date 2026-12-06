# -*- coding: utf-8 -*-
"""
Quản lý theme Sáng/Tối.

Mọi stylesheet (app-level lẫn inline trên từng widget) đi qua translate():
- `@{role}`  -> màu của role trong palette hiện tại (cách viết cho code mới).
- mã hex cũ   -> role theo LEGACY_HEX_ROLES rồi -> màu palette (để ~100 chỗ setStyleSheet cũ đổi theme được ngay,
                 không phải viết lại từng file trong 1 lần).

QWidget.setStyleSheet được bọc để lưu stylesheet NGUỒN trên widget; khi đổi theme, mọi widget được dịch lại từ nguồn.
Widget tự vẽ bằng QPainter lấy màu qua qcolor() và nghe tín hiệu theme_changed để vẽ lại / xóa cache.
"""
import re
import weakref
from functools import lru_cache
from typing import Optional

from PySide6.QtCore import QEvent, QObject, QTimer, Signal
from PySide6.QtGui import QColor, QPalette, QGuiApplication
from PySide6.QtWidgets import QApplication, QWidget

from src.core.logger import logger
from src.ui import design_tokens as T

_SOURCE_PROP = "_themeSourceQss"
_PLACEHOLDER_RE = re.compile(r"@\{([a-z_]+)\}")
# Một khai báo QSS "thuộc-tính: giá-trị" (giá trị dừng ở ; hoặc ngoặc nhọn)
_DECLARATION_RE = re.compile(r"(?P<prop>[a-zA-Z-]+)(?P<sep>\s*:\s*)(?P<value>[^;{}]+)")
_HEX_RE = re.compile(r"#[0-9a-fA-F]{6}\b")
# rgba() có màu nằm trong bảng legacy (VD rgba(217,119,87,0.4) = primary mờ) cũng phải đổi theo theme
_RGBA_RE = re.compile(r"rgba\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*([\d.]+)\s*\)")


class ThemeManager(QObject):
    theme_changed = Signal(str)  # "light" | "dark"

    _instance: Optional["ThemeManager"] = None

    def __init__(self):
        super().__init__()
        self._mode = "light"
        self._palette = T.LIGHT
        self._app_source_qss = ""
        self._original_set_style_sheet = None
        self._installed = False
        self._transition_hook = None   # hook(apply_fn): chạy việc đổi theme bên dưới một lớp chuyển cảnh
        self._styled_widgets: weakref.WeakSet[QWidget] = weakref.WeakSet()

    @classmethod
    def instance(cls) -> "ThemeManager":
        if cls._instance is None:
            cls._instance = ThemeManager()
        return cls._instance

    # ------------------------------------------------------------------
    @property
    def mode(self) -> str:
        return self._mode

    @property
    def palette(self) -> T.Palette:
        return self._palette

    def color(self, role_or_hex: str) -> str:
        """Màu hex của role ("primary") hoặc dịch 1 mã hex cũ ("#D97757") sang palette hiện tại."""
        if role_or_hex.startswith("#"):
            role = T.LEGACY_HEX_ROLES.get(role_or_hex.upper())
            return getattr(self._palette, role) if role else role_or_hex
        # Tên màu Qt ("white", "transparent") không phải role thì giữ nguyên
        return getattr(self._palette, role_or_hex, role_or_hex)

    def qcolor(self, role_or_hex: str, alpha: Optional[int] = None) -> QColor:
        c = QColor(self.color(role_or_hex))
        if alpha is not None:
            c.setAlpha(alpha)
        return c

    def translate(self, qss: str) -> str:
        return _translate_cached(self._mode, qss) if qss else qss

    # ------------------------------------------------------------------
    def install(self, app: QApplication, app_qss: str, mode: str = "light") -> None:
        """Gọi 1 lần lúc khởi động, TRƯỚC khi tạo widget (để mọi setStyleSheet sau đó đều được bọc)."""
        if self._original_set_style_sheet is None:
            self._original_set_style_sheet = QWidget.setStyleSheet
            original = self._original_set_style_sheet

            def themed_set_style_sheet(widget: QWidget, qss: str) -> None:
                mgr = ThemeManager.instance()
                widget.setProperty(_SOURCE_PROP, qss)
                if qss:
                    mgr._styled_widgets.add(widget)
                else:
                    mgr._styled_widgets.discard(widget)
                original(widget, mgr.translate(qss))

            QWidget.setStyleSheet = themed_set_style_sheet
        self._app_source_qss = app_qss
        app.installEventFilter(self)
        self.set_mode(mode, app)
        # Dịch sẵn bộ QSS cho theme đối diện ngay sau khởi động để lần bấm đổi Sáng/Tối đầu tiên không khựng
        other = "dark" if self._mode == "light" else "light"
        QTimer.singleShot(200, lambda m=other: self._prewarm_theme(m))

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() in (QEvent.Type.Polish, QEvent.Type.Show) and isinstance(watched, QWidget):
            if watched.isWindow() and watched.parentWidget() is None:
                self._apply_top_level_qss(watched)
            elif watched in self._styled_widgets:
                self._restyle_single_widget(watched)
        return False

    def _restyle_single_widget(self, widget: QWidget) -> None:
        original = self._original_set_style_sheet
        if original is None:
            return
        try:
            source = widget.property(_SOURCE_PROP)
            if not source:
                return
            translated = self.translate(source)
            if translated != widget.styleSheet():
                original(widget, translated)
        except RuntimeError:
            pass

    def _apply_top_level_qss(self, win: QWidget) -> None:
        original = self._original_set_style_sheet
        if original is None or not self._app_source_qss:
            return
        app_translated = self.translate(self._app_source_qss)
        own_source = win.property(_SOURCE_PROP)
        full_qss = f"{app_translated}\n{self.translate(own_source)}" if own_source else app_translated
        if win.styleSheet() != full_qss:
            original(win, full_qss)

    def _prewarm_theme(self, target_mode: str) -> None:
        if self._app_source_qss:
            _translate_cached(target_mode, self._app_source_qss)
        for widget in list(self._styled_widgets):
            try:
                source = widget.property(_SOURCE_PROP)
                if source:
                    _translate_cached(target_mode, source)
            except RuntimeError:
                pass

    def set_mode(self, mode: str, app: Optional[QApplication] = None) -> None:
        """mode: "light" | "dark" | "system"."""
        resolved = self._resolve_system_mode() if mode == "system" else mode
        if resolved not in T.PALETTES:
            resolved = "light"
        changed = resolved != self._mode
        if self._installed and not changed:
            return
        hook = self._transition_hook
        if hook is not None and changed:
            # Lớp chuyển cảnh gọi lại _apply_mode đúng một lần; tắt hook trong lúc đó để không lồng vô hạn
            self._transition_hook = None
            try:
                hook(lambda: self._apply_mode(resolved, changed, app))
            finally:
                self._transition_hook = hook
            return
        self._apply_mode(resolved, changed, app)

    def set_transition_hook(self, hook) -> None:
        """hook(apply_fn) bọc mỗi lần đổi theme thật (vd crossfade ảnh chụp). None để bỏ."""
        self._transition_hook = hook

    def _apply_mode(self, resolved: str, changed: bool, app: Optional[QApplication]) -> None:
        self._mode = resolved
        self._palette = T.PALETTES[resolved]

        app = app or QApplication.instance()
        if app is None:
            return
        # Đóng băng vẽ trên các cửa sổ đang hiện trong suốt quá trình đổi palette + QSS + icon -> chỉ vẽ lại 1 lần mượt mà
        all_top = list(app.topLevelWidgets())
        visible_top = [w for w in all_top if w.isVisible()] if changed else []
        for win in visible_top:
            win.setUpdatesEnabled(False)
        try:
            app.setPalette(self._qt_palette())
            if app.styleSheet():
                app.setStyleSheet("")
            for win in all_top:
                self._apply_top_level_qss(win)
            self._installed = True
            if changed:
                self._restyle_all_widgets()
                self.theme_changed.emit(resolved)
        finally:
            for win in visible_top:
                win.setUpdatesEnabled(True)
                win.update()
        logger.info(f"[Theme] Đang dùng theme '{resolved}'")

    # ------------------------------------------------------------------
    def _restyle_all_widgets(self) -> None:
        original = self._original_set_style_sheet
        if original is None:
            return
        for widget in list(self._styled_widgets):
            try:
                if widget.isWindow() and widget.parentWidget() is None:
                    self._apply_top_level_qss(widget)
                    continue
                if not widget.isVisible():
                    continue
                self._restyle_single_widget(widget)
            except RuntimeError:
                pass

    @staticmethod
    def _resolve_system_mode() -> str:
        hints = QGuiApplication.styleHints()
        scheme = getattr(hints, "colorScheme", lambda: None)()
        try:
            from PySide6.QtCore import Qt
            return "dark" if scheme == Qt.ColorScheme.Dark else "light"
        except AttributeError:
            return "light"

    def _qt_palette(self) -> QPalette:
        """QPalette cho các phần Qt tự vẽ không qua QSS (menu ngữ cảnh mặc định, viền focus, chữ disable...)."""
        p, pal = self._palette, QPalette()
        roles = {
            QPalette.Window: p.background, QPalette.WindowText: p.text,
            QPalette.Base: p.surface, QPalette.AlternateBase: p.surface_low,
            QPalette.Text: p.text, QPalette.PlaceholderText: p.text_muted,
            QPalette.Button: p.surface, QPalette.ButtonText: p.text,
            QPalette.Highlight: p.primary, QPalette.HighlightedText: p.on_primary,
            QPalette.ToolTipBase: p.surface, QPalette.ToolTipText: p.text,
            QPalette.Link: p.primary, QPalette.BrightText: p.on_primary,
        }
        # Light/Mid/Dark/Shadow: Qt dùng để vẽ viền 3D, đế QTabBar... để mặc định thì là trắng/xám chói trên theme tối
        roles.update({
            QPalette.Light: p.surface_high, QPalette.Midlight: p.surface_low,
            QPalette.Mid: p.outline_variant, QPalette.Dark: p.outline, QPalette.Shadow: p.outline,
        })
        for role, hex_color in roles.items():
            pal.setColor(role, QColor(hex_color))
        pal.setColor(QPalette.Disabled, QPalette.Text, QColor(p.text_muted))
        pal.setColor(QPalette.Disabled, QPalette.ButtonText, QColor(p.text_muted))
        pal.setColor(QPalette.Disabled, QPalette.WindowText, QColor(p.text_muted))
        return pal


_CHECK_SVG = ('<svg xmlns="http://www.w3.org/2000/svg" width="12" height="12" viewBox="0 0 24 24" fill="none" '
              'stroke="{color}" stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round">'
              '<polyline points="20 6 9 17 4 12"/></svg>')


@lru_cache(maxsize=4)
def _check_icon_path(mode: str) -> str:
    """
    File SVG dấu tích theo màu theme. QSS của Qt KHÔNG đọc được data: URI nên phải là file thật;
    url() trong QSS cần dấu '/' kể cả trên Windows.
    """
    import os
    import tempfile
    folder = os.path.join(tempfile.gettempdir(), "script_extractor_theme")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f"check_{mode}.svg")
    with open(path, "w", encoding="utf-8") as f:
        f.write(_CHECK_SVG.format(color=T.PALETTES[mode].on_primary))
    return path.replace("\\", "/")


_PLACEHOLDER_ALIASES = {
    "border": "outline_variant",
}


def _resolve_placeholder(palette: T.Palette, mode: str, name: str) -> str:
    if name == "check_icon":
        return _check_icon_path(mode)
    target = _PLACEHOLDER_ALIASES.get(name, name)
    val = getattr(palette, target, None)
    if val is not None:
        return val
    logger.warning(f"[Theme] Placeholder QSS không tồn tại '@{{{name}}}' — dùng fallback outline_variant.")
    return palette.outline_variant


@lru_cache(maxsize=4096)
def _translate_cached(mode: str, qss: str) -> str:
    palette = T.PALETTES[mode]
    qss = _PLACEHOLDER_RE.sub(lambda m: _resolve_placeholder(palette, mode, m.group(1)), qss)

    def map_hex(hex_code: str, prop: str) -> str:
        key = hex_code.upper()
        if key == "#FFFFFF" and prop.lower() in T.TEXT_COLOR_PROPERTIES:
            return palette.on_primary  # Chữ trắng cũ luôn nằm trên nền màu nhấn/đậm
        role = T.LEGACY_HEX_ROLES.get(key)
        return getattr(palette, role) if role else hex_code

    def map_rgba(m: re.Match, prop: str) -> str:
        r, g, b, a = m.groups()
        mapped = map_hex(f"#{int(r):02X}{int(g):02X}{int(b):02X}", prop)
        if not mapped.startswith("#") or mapped.upper() == f"#{int(r):02X}{int(g):02X}{int(b):02X}":
            return m.group(0)
        c = QColor(mapped)
        return f"rgba({c.red()}, {c.green()}, {c.blue()}, {a})"

    def map_declaration(m: re.Match) -> str:
        prop = m.group("prop")
        value = _HEX_RE.sub(lambda h: map_hex(h.group(0), prop), m.group("value"))
        value = _RGBA_RE.sub(lambda r: map_rgba(r, prop), value)
        return f"{prop}{m.group('sep')}{value}"

    return _DECLARATION_RE.sub(map_declaration, qss)


theme = ThemeManager.instance()
