# -*- coding: utf-8 -*-
import time
import unicodedata
from typing import List, Set
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit,
    QPlainTextEdit, QMenu, QFrame, QScrollArea, QApplication
)
from PySide6.QtGui import QPainter, QColor, QTextCursor
from PySide6.QtCore import Qt, Signal, QEvent, QPoint, QTimer
from src.core.types import SubtitleBlock
from src.core.event_bus import event_bus
from src.ui.refresh_rate import frame_interval_ms, emit_period_sec, configure_precise_timer


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text) if text else ""


def _utf16_pos(text: str, py_idx: int) -> int:
    """Quy đổi chỉ số ký tự Python sang UTF-16 code units của QTextCursor (an toàn với emoji/UTF-8 4 byte)."""
    if py_idx <= 0:
        return 0
    return len(text[:py_idx].encode("utf-16-le")) // 2


def _py_pos_from_utf16(text: str, utf16_pos: int) -> int:
    """Quy đổi ngược từ UTF-16 code units của QTextCursor về chỉ số ký tự Python."""
    if utf16_pos <= 0 or not text:
        return 0
    encoded = text.encode("utf-16-le")
    clamped = min(len(encoded), max(0, int(utf16_pos) * 2))
    clamped -= clamped % 2
    return len(encoded[:clamped].decode("utf-16-le", errors="ignore"))


class TimeScrubLineEdit(QLineEdit):
    """
    QLineEdit nâng cấp hỗ trợ cử chỉ kéo chuột (Hold & Drag Number Scrubber):
    - Click thông thường: Nhập text thủ công như bình thường.
    - Click-Hold & Drag ngang: Tăng/giảm mốc thời gian mili-giây thời gian thực.
    """
    scrub_started = Signal(str)
    scrub_moved = Signal(str, int)
    scrub_finished = Signal()

    def __init__(self, edge_name: str, parent=None):
        super().__init__(parent)
        self.edge_name = edge_name
        self._press_pos: QPoint | None = None
        self._is_scrubbing: bool = False
        self._last_scrub_time: float = 0.0
        self.setFixedWidth(90)
        self.setAlignment(Qt.AlignCenter)
        self.setToolTip("Click để sửa văn bản\nGiữ và kéo chuột trái sang Trái / Phải để tinh chỉnh thời gian\n(Shift: Tinh chỉnh mịn | Ctrl: Nhanh)")

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._press_pos = event.globalPosition().toPoint()
            self._is_scrubbing = False
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if (event.buttons() & Qt.LeftButton) and self._press_pos is not None:
            curr_pos = event.globalPosition().toPoint()
            dx = curr_pos.x() - self._press_pos.x()

            if not self._is_scrubbing and abs(dx) >= 4:
                self._is_scrubbing = True
                self.setCursor(Qt.SizeHorCursor)
                self.grabMouse()
                self.scrub_started.emit(self.edge_name)

            if self._is_scrubbing:
                modifiers = QApplication.keyboardModifiers()
                if modifiers & Qt.ShiftModifier:
                    factor = 5
                elif modifiers & Qt.ControlModifier:
                    factor = 100
                else:
                    factor = 20

                delta_ms = dx * factor
                now = time.perf_counter()
                if (now - self._last_scrub_time >= min(0.004, emit_period_sec(self) * 0.5)):
                    self._last_scrub_time = now
                    self.scrub_moved.emit(self.edge_name, delta_ms)
                event.accept()
                return

        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            if self._is_scrubbing:
                self._is_scrubbing = False
                self.releaseMouse()
                self.unsetCursor()
                self.scrub_finished.emit()
                self._press_pos = None
                event.accept()
                return
            self._press_pos = None
        super().mouseReleaseEvent(event)


class CutPreviewTextEdit(QPlainTextEdit):
    """QPlainTextEdit kèm Smart Cut Preview: giữ nguyên IME tiếng Việt, vẽ vạch chia từ cam và an toàn UTF-8."""

    ime_committed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._cut_char_pos: int = -1
        self._has_ime_preedit: bool = False

    def set_cut_char_pos(self, pos: int):
        new_pos = int(pos) if pos is not None else -1
        if self._cut_char_pos == new_pos:
            return
        self._cut_char_pos = new_pos
        self.viewport().update()

    def inputMethodEvent(self, event):
        was_composing = self._has_ime_preedit
        self._has_ime_preedit = bool(event.preeditString())
        super().inputMethodEvent(event)
        if was_composing and not self._has_ime_preedit:
            self.ime_committed.emit()

    def focusOutEvent(self, event):
        if self._has_ime_preedit:
            im = QApplication.inputMethod()
            if im is not None:
                im.commit()
            self._has_ime_preedit = False
        super().focusOutEvent(event)
        self.ime_committed.emit()

    def paintEvent(self, event):
        super().paintEvent(event)
        txt = self.toPlainText()
        if not (0 < self._cut_char_pos < len(txt)):
            return
        c1 = self.textCursor()
        c1.setPosition(_utf16_pos(txt, self._cut_char_pos))
        r1 = self.cursorRect(c1)

        right_idx = self._cut_char_pos
        while right_idx < len(txt) and txt[right_idx].isspace():
            right_idx += 1
        divider_x = float(r1.left())
        if right_idx < len(txt):
            c2 = self.textCursor()
            c2.setPosition(_utf16_pos(txt, right_idx))
            r2 = self.cursorRect(c2)
            if abs(r2.top() - r1.top()) <= 4 and r2.left() > r1.left():
                divider_x = (r1.left() + r2.left()) / 2.0

        top_y = float(r1.top())
        bot_y = float(r1.bottom())
        if bot_y < 0 or top_y > self.viewport().height():
            return

        p = QPainter(self.viewport())
        p.setRenderHint(QPainter.Antialiasing, True)
        pen = p.pen()
        pen.setColor(QColor("#F97316"))
        pen.setWidthF(2.5)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        p.drawLine(int(round(divider_x)), int(round(top_y + 1)), int(round(divider_x)), int(round(bot_y - 1)))
        p.end()


class VirtualBlock(QFrame):
    """Widget đơn lẻ đại diện cho 1 khối Subtitle (Được tái sử dụng trong Pool)."""
    data_changed = Signal(int, str, str, str)
    block_clicked = Signal(int, str)
    menu_requested = Signal(object, int)
    block_hovered = Signal(int)
    block_unhovered = Signal()

    scrub_session_started = Signal(int, str)
    scrub_session_moved = Signal(int, str, int)
    scrub_session_finished = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.current_idx = -1
        self._is_updating = False
        self._cached_start = ""
        self._cached_end = ""
        self._cached_text = ""
        self._cached_state = ""

        self.setFixedHeight(105)
        self.setFrameShape(QFrame.NoFrame)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 4, 6, 4)
        layout.setSpacing(4)

        header = QHBoxLayout()
        self.lbl_idx = QLabel("#--")
        self.lbl_idx.setProperty("role", "accent")

        self.entry_start = TimeScrubLineEdit("start", self)
        self.entry_end = TimeScrubLineEdit("end", self)

        self.entry_start.scrub_started.connect(self._on_scrub_started)
        self.entry_start.scrub_moved.connect(self._on_scrub_moved)
        self.entry_start.scrub_finished.connect(self._on_scrub_finished)

        self.entry_end.scrub_started.connect(self._on_scrub_started)
        self.entry_end.scrub_moved.connect(self._on_scrub_moved)
        self.entry_end.scrub_finished.connect(self._on_scrub_finished)

        header.addWidget(self.lbl_idx)
        header.addWidget(self.entry_start)
        header.addWidget(QLabel("-->"))
        header.addWidget(self.entry_end)
        header.addStretch()
        layout.addLayout(header)

        self.text_area = CutPreviewTextEdit()
        self.text_area.setFixedHeight(55)
        # Loại bỏ StyleSheet cục bộ để tuân thủ 100% Theme.py (Single Source of Truth)
        # QPlainTextEdit sẽ tự động kế thừa font size 13px và kiểu chữ từ theme.py
        layout.addWidget(self.text_area)

        self.entry_start.textChanged.connect(self._on_user_edit)
        self.entry_end.textChanged.connect(self._on_user_edit)
        self.text_area.textChanged.connect(self._on_user_edit)
        self.text_area.ime_committed.connect(self._on_text_area_ime_committed)
        self._pending_repolish = False

        self.installEventFilter(self)
        self.text_area.viewport().installEventFilter(self)
        self.entry_start.installEventFilter(self)
        self.entry_end.installEventFilter(self)

    def _on_scrub_started(self, edge: str):
        if self.current_idx != -1:
            self.scrub_session_started.emit(self.current_idx, edge)

    def _on_scrub_moved(self, edge: str, delta_ms: int):
        if self.current_idx != -1:
            self.scrub_session_moved.emit(self.current_idx, edge, delta_ms)

    def _on_scrub_finished(self):
        if self.current_idx != -1:
            self.scrub_session_finished.emit(self.current_idx)

    def eventFilter(self, watched, event):
        ev_type = event.type()
        if ev_type == QEvent.ContextMenu:
            event.accept() # Chặn cứng Menu PySide mặc định
            if self.current_idx != -1:
                self.block_clicked.emit(self.current_idx, "right_click")
            exact_char_pos = -1
            if watched == self.text_area.viewport():
                local_pos = self.text_area.viewport().mapFromGlobal(event.globalPos())
                raw = self.text_area.toPlainText()
                qt_pos = self.text_area.cursorForPosition(local_pos).position()
                lead_ws = len(raw) - len(raw.lstrip())
                exact_char_pos = max(0, _py_pos_from_utf16(raw, qt_pos) - lead_ws)
            self.menu_requested.emit(event.globalPos(), exact_char_pos)
            return True
        elif ev_type == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
            modifiers = QApplication.keyboardModifiers()
            mode = "ctrl" if (modifiers & Qt.ControlModifier) else ("shift" if (modifiers & Qt.ShiftModifier) else "normal")
            self.block_clicked.emit(self.current_idx, mode)
        elif ev_type == QEvent.Enter:
            if self.current_idx != -1:
                self.block_hovered.emit(self.current_idx)
        elif ev_type == QEvent.Leave:
            self.block_unhovered.emit()
        return super().eventFilter(watched, event)

    def _on_text_area_ime_committed(self):
        if not self._is_updating and self.current_idx != -1:
            self._on_user_edit()
        if self._pending_repolish and not self._has_child_focus():
            self._pending_repolish = False
            self.style().unpolish(self)
            self.style().polish(self)

    def _has_child_focus(self) -> bool:
        return self.text_area.hasFocus() or self.entry_start.hasFocus() or self.entry_end.hasFocus()

    def set_data(self, index: int, block: SubtitleBlock, is_selected: bool, is_highlighted: bool, force: bool = False):
        if self.current_idx != index:
            # Giải phóng focus TRƯỚC khi bật _is_updating để IME tiếng Việt kịp commit chữ đang gõ vào khối cũ
            if self.text_area.hasFocus():
                self.text_area.clearFocus()
            if self.entry_start.hasFocus():
                self.entry_start.clearFocus()
            if self.entry_end.hasFocus():
                self.entry_end.clearFocus()

        same_idx = (self.current_idx == index) and not force
        self._is_updating = True
        self.current_idx = index

        idx_str = f"#{index + 1}"
        if self.lbl_idx.text() != idx_str:
            self.lbl_idx.setText(idx_str)
        if self._cached_start != block.start and not (same_idx and self.entry_start.hasFocus()):
            self._cached_start = block.start
            self.entry_start.setText(block.start)
        if self._cached_end != block.end and not (same_idx and self.entry_end.hasFocus()):
            self._cached_end = block.end
            self.entry_end.setText(block.end)
        blk_text = _nfc(block.text)
        if _nfc(self._cached_text) != blk_text and not (same_idx and self.text_area.hasFocus()):
            self._cached_text = blk_text
            self.text_area.setPlainText(blk_text)
            if self.text_area._cut_char_pos != -1:
                self.text_area.viewport().update()

        is_disabled = bool(getattr(block, "disabled", False))
        is_locked = bool(getattr(block, "locked", False))
        is_editable = not (is_disabled or is_locked)
        if self.entry_start.isEnabled() != is_editable:
            self.entry_start.setEnabled(is_editable)
            self.entry_end.setEnabled(is_editable)
        if self.text_area.isReadOnly() != (not is_editable):
            self.text_area.setReadOnly(not is_editable)

        new_state = "selected" if is_selected else ("highlighted" if is_highlighted else "normal")
        if self._cached_state != new_state:
            self._cached_state = new_state
            self.setProperty("blockState", new_state)
            # Tuyệt đối không unpolish/polish QFrame khi ô chữ bên trong đang giữ IME tiếng Việt (sẽ làm rớt tổ hợp phím)
            if self._has_child_focus():
                self._pending_repolish = True
            else:
                self._pending_repolish = False
                self.style().unpolish(self)
                self.style().polish(self)

        self._is_updating = False

    def set_cut_preview(self, char_pos: int, part1: str = "", part2: str = "", cut_ms: int = -1):
        self.text_area.set_cut_char_pos(char_pos)

    def update_timing_display(self, start_str: str, end_str: str):
        self._is_updating = True
        self._cached_start = start_str
        self._cached_end = end_str
        if self.entry_start.text() != start_str:
            self.entry_start.setText(start_str)
        if self.entry_end.text() != end_str:
            self.entry_end.setText(end_str)
        self._is_updating = False

    def _on_user_edit(self):
        if not self._is_updating and self.current_idx != -1:
            self._cached_start = self.entry_start.text()
            self._cached_end = self.entry_end.text()
            nfc_text = _nfc(self.text_area.toPlainText())
            self._cached_text = nfc_text
            self.data_changed.emit(self.current_idx, self._cached_start, self._cached_end, nfc_text)


class VirtualListManager(QScrollArea):
    """Trình quản lý danh sách ảo (Virtual Scrolling) với Pool 30 Widget tái sử dụng."""
    item_clicked = Signal(int, str)
    item_hovered = Signal(int)
    item_unhovered = Signal()
    time_scrub_started = Signal(int, str)
    time_scrub_moved = Signal(int, str, int)
    time_scrub_finished = Signal(int)
    block_updated = Signal(int, str, str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        self.setFrameShape(QScrollArea.NoFrame)
        self.setStyleSheet("QScrollArea { background-color: @{surface}; border: none; } "
                           "QWidget#virtualListContent { background-color: @{surface}; }")

        # Nền nội dung phải tô rõ màu surface: để mặc định thì lấy màu nền cửa sổ (be), khối phụ đề bị chìm
        self.content_widget = QWidget()
        self.content_widget.setObjectName("virtualListContent")
        self.content_widget.setAttribute(Qt.WA_StyledBackground, True)
        self.setWidget(self.content_widget)

        self.ITEM_HEIGHT = 105
        self._blocks: List[SubtitleBlock] = []
        self.selected_indices: Set[int] = set()
        self.temp_highlights: Set[int] = set()
        self.playback_idx: int = -1
        self.hover_idx: int = -1
        self.last_context_cursor_pos = -1
        self._last_vp_width: int = 0
        self._cut_preview: tuple[int, int, str, str, int] = (-1, -1, "", "", -1)
        self._force_reload: bool = False
        self._user_scroll_until: float = 0.0
        self._programmatic_scroll: bool = False

        # Gom sự kiện resize liên tiếp thành 1 lần render ở tần số màn hình (>=120fps)
        self._resize_timer = QTimer(self)
        self._resize_timer.setSingleShot(True)
        configure_precise_timer(self._resize_timer, frame_interval_ms(self))
        self._resize_timer.timeout.connect(self._render_viewport)

        self.MAX_POOL_SIZE = 30
        self.block_pool: list[VirtualBlock] = []

        self.verticalScrollBar().valueChanged.connect(self._render_viewport)
        self.verticalScrollBar().sliderPressed.connect(self._mark_user_scroll)
        self.verticalScrollBar().sliderMoved.connect(self._mark_user_scroll)
        self.context_menu = QMenu(self)

    def _ensure_pool_size(self, count: int):
        target = min(self.MAX_POOL_SIZE, max(0, count))
        while len(self.block_pool) < target:
            block = VirtualBlock(self.content_widget)
            block.data_changed.connect(self._on_block_edited)
            block.block_clicked.connect(self._on_block_clicked)
            block.block_hovered.connect(self.item_hovered.emit)
            block.block_unhovered.connect(self.item_unhovered.emit)
            block.menu_requested.connect(self._show_custom_context_menu)
            block.scrub_session_started.connect(self.time_scrub_started.emit)
            block.scrub_session_moved.connect(self.time_scrub_moved.emit)
            block.scrub_session_finished.connect(self.time_scrub_finished.emit)
            block.hide()
            self.block_pool.append(block)

    def _mark_user_scroll(self, *_args):
        self._user_scroll_until = time.monotonic() + 2.5

    def wheelEvent(self, event):
        self._mark_user_scroll()
        super().wheelEvent(event)

    def is_user_interacting(self) -> bool:
        """True khi người dùng đang multi-select, vừa cuộn danh sách, hoặc đang nhập/sửa nội dung một khối."""
        if len(self.selected_indices) > 1:
            return True
        if time.monotonic() < self._user_scroll_until:
            return True
        for w in self.block_pool:
            if w.isVisible() and (w.text_area.hasFocus() or w.entry_start.hasFocus() or w.entry_end.hasFocus()):
                return True
        return False

    def _show_custom_context_menu(self, global_pos, cursor_pos):
        if self.selected_indices:
            self.last_context_cursor_pos = cursor_pos
            self.context_menu.exec_(global_pos)
            QTimer.singleShot(0, self._clear_context_cursor_pos)

    def _clear_context_cursor_pos(self):
        self.last_context_cursor_pos = -1

    def focused_block_index(self) -> int:
        """Trả về chỉ số khối đang giữ focus bàn phím (ô chữ hoặc ô thời gian), -1 nếu không."""
        for w in self.block_pool:
            if w.isVisible() and w.current_idx != -1 and w._has_child_focus():
                return w.current_idx
        return -1

    def focused_text_cursor_pos(self, expected_idx: int) -> int:
        """Vị trí con trỏ chữ (theo ký tự Python, bỏ khoảng trắng đầu nếu có) khi ô chữ khối đang giữ focus."""
        for w in self.block_pool:
            if w.isVisible() and w.current_idx == expected_idx and w.text_area.hasFocus():
                raw = w.text_area.toPlainText()
                qt_pos = w.text_area.textCursor().position()
                py_pos = _py_pos_from_utf16(raw, qt_pos)
                lead_ws = len(raw) - len(raw.lstrip())
                return max(0, py_pos - lead_ws)
        return -1

    def contextMenuEvent(self, event):
        if self.selected_indices:
            self.last_context_cursor_pos = -1
            self.context_menu.exec_(event.globalPos())

    def load_blocks(self, new_blocks: List[SubtitleBlock], preserve_scroll: bool = True):
        old_scroll = self.verticalScrollBar().value()
        self.setUpdatesEnabled(False)
        try:
            self._blocks = list(new_blocks)
            self.selected_indices.clear()
            self.temp_highlights.clear()
            self.playback_idx = -1
            self.hover_idx = -1
            self.content_widget.setFixedHeight(max(1, len(self._blocks)) * self.ITEM_HEIGHT)
            if preserve_scroll:
                max_scroll = max(0, self.content_widget.height() - self.viewport().height())
                self.verticalScrollBar().setValue(min(old_scroll, max_scroll))
            self._force_reload = True
            try:
                self._render_viewport()
            finally:
                self._force_reload = False
        finally:
            self.setUpdatesEnabled(True)

    def update_single_block_timing(self, index: int, start_ms: int, end_ms: int):
        if not (0 <= index < len(self._blocks)):
            return
        s_str = SubtitleBlock.ms_to_srt_time(start_ms)
        e_str = SubtitleBlock.ms_to_srt_time(end_ms)
        self._blocks[index].start = s_str
        self._blocks[index].end = e_str

        for block_widget in self.block_pool:
            if block_widget.current_idx == index and block_widget.isVisible():
                block_widget.update_timing_display(s_str, e_str)
                break

    def get_blocks(self) -> List[SubtitleBlock]:
        for w in self.block_pool:
            if not w.isHidden() and w.text_area._has_ime_preedit and w.text_area.hasFocus():
                im = QApplication.inputMethod()
                if im is not None:
                    im.commit()
                break
        return list(self._blocks)

    def select_all(self):
        """Ctrl+A: chọn mọi khối; mốc Shift+bấm về khối đầu để chọn vùng sau đó vẫn đúng."""
        self.selected_indices = set(range(len(self._blocks)))
        self.last_clicked_idx = 0
        self._render_viewport()

    def _render_viewport(self, *args):
        scroll_y = self.verticalScrollBar().value()
        viewport_h = max(self.ITEM_HEIGHT, self.viewport().height())
        start_index = max(0, scroll_y // self.ITEM_HEIGHT)
        needed = min(self.MAX_POOL_SIZE, max(0, len(self._blocks) - start_index), (viewport_h // self.ITEM_HEIGHT) + 2)
        if needed > len(self.block_pool):
            self._ensure_pool_size(needed)
        visible_count = min(len(self.block_pool), (viewport_h // self.ITEM_HEIGHT) + 2)
        vp_width = self.viewport().width()
        self._last_vp_width = vp_width

        for i, block_widget in enumerate(self.block_pool):
            if i < visible_count:
                data_idx = start_index + i
                if data_idx < len(self._blocks):
                    target_y = data_idx * self.ITEM_HEIGHT
                    if block_widget.y() != target_y or block_widget.width() != vp_width:
                        block_widget.setGeometry(0, target_y, vp_width, self.ITEM_HEIGHT)

                    is_sel = data_idx in self.selected_indices
                    is_hl = (data_idx == self.playback_idx) or (data_idx == self.hover_idx) or (data_idx in self.temp_highlights)
                    block_widget.set_data(data_idx, self._blocks[data_idx], is_sel, is_hl, force=self._force_reload)
                    c_idx, c_pos, c_p1, c_p2, c_ms = self._cut_preview
                    if self._allow_cut_preview_for(data_idx):
                        block_widget.set_cut_preview(c_pos, c_p1, c_p2, c_ms)
                    else:
                        block_widget.set_cut_preview(-1)
                    if not block_widget.isVisible():
                        block_widget.show()
                else:
                    if block_widget.isVisible():
                        block_widget.hide()
            else:
                if block_widget.isVisible():
                    block_widget.hide()

    def showEvent(self, event):
        super().showEvent(event)
        if self._blocks and self.viewport().width() != self._last_vp_width:
            self._render_viewport()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._resize_timer.start()

    def _on_block_edited(self, index: int, start: str, end: str, text: str):
        if 0 <= index < len(self._blocks):
            # Phát tín hiệu cho ViewModel TRƯỚC khi ghi đè lên object chia sẻ, nếu không
            # update_block_content_from_ui sẽ tưởng dữ liệu chưa đổi và bỏ qua snapshot + timeline_updated
            self.block_updated.emit(index, start, end, text)
            blk = self._blocks[index]
            if blk.start != start or blk.end != end or blk.text != text:
                blk.start = start
                blk.end = end
                blk.text = text
            event_bus.script_modified.emit()

    def _on_block_clicked(self, index: int, mode: str):
        old_sel = set(self.selected_indices)
        if mode == "normal":
            self.selected_indices = {index}
            self.last_clicked_idx = index
        elif mode == "ctrl":
            if index in self.selected_indices:
                self.selected_indices.remove(index)
            else:
                self.selected_indices.add(index)
            self.last_clicked_idx = index
        elif mode == "shift":
            if not hasattr(self, 'last_clicked_idx'):
                self.last_clicked_idx = index
            start, end = min(self.last_clicked_idx, index), max(self.last_clicked_idx, index)
            self.selected_indices = set(range(start, end + 1))

        if self.selected_indices != old_sel:
            self._render_viewport()
        self.item_clicked.emit(index, mode)

    def scroll_to_index(self, index: int, ensure_center: bool = False):
        if not (0 <= index < len(self._blocks)):
            return
        viewport_h = self.viewport().height()
        target_y = index * self.ITEM_HEIGHT
        scroll_bar = self.verticalScrollBar()
        current_scroll = scroll_bar.value()

        self._programmatic_scroll = True
        try:
            if ensure_center:
                max_scroll = max(0, scroll_bar.maximum())
                desired_scroll = min(max_scroll, max(0, target_y - (viewport_h - self.ITEM_HEIGHT) // 2))
                scroll_bar.setValue(desired_scroll)
            else:
                if target_y < current_scroll:
                    scroll_bar.setValue(target_y)
                elif (target_y + self.ITEM_HEIGHT) > (current_scroll + viewport_h):
                    scroll_bar.setValue(target_y + self.ITEM_HEIGHT - viewport_h)
        finally:
            self._programmatic_scroll = False

    def set_active_playback_index(self, index: int, auto_scroll: bool = True):
        if self.playback_idx == index:
            return
        self.playback_idx = index
        old_val = self.verticalScrollBar().value()
        if auto_scroll and not self.is_user_interacting() and 0 <= index < len(self._blocks):
            self.scroll_to_index(index, ensure_center=False)
        if self.verticalScrollBar().value() == old_val:
            self._render_viewport()

    def select_and_center(self, index: int, ensure_center: bool = False):
        """Chọn khối theo chỉ số và chỉ cuộn nếu khối đang nằm ngoài khung nhìn (trừ khi ensure_center=True)."""
        if not (0 <= index < len(self._blocks)):
            return
        self.selected_indices = {index}
        self.last_clicked_idx = index
        self.scroll_to_index(index, ensure_center=ensure_center)
        self._render_viewport()

    def _allow_cut_preview_for(self, index: int) -> bool:
        """Chỉ preview đúng khối đang tương tác (hover / chọn); nếu không hover hay chọn khối khác thì cho khối dưới playhead."""
        c_idx = self._cut_preview[0]
        if index != c_idx or c_idx < 0:
            return False
        if self.hover_idx != -1:
            return self.hover_idx == index
        if self.selected_indices:
            return index in self.selected_indices
        return True

    def set_hover_index(self, index: int):
        if self.hover_idx == index:
            return
        self.hover_idx = index
        self._render_viewport()

    def clear_hover_index(self):
        if self.hover_idx != -1:
            self.hover_idx = -1
            self._render_viewport()

    def set_highlight(self, index: int, state: bool):
        if state:
            self.temp_highlights.add(index)
        else:
            self.temp_highlights.discard(index)
        self._render_viewport()

    def set_cut_preview(self, index: int, char_pos: int, part1: str = "", part2: str = "", cut_ms: int = -1):
        self._cut_preview = (index, char_pos, part1, part2, cut_ms)
        for block_widget in self.block_pool:
            if block_widget.isHidden():
                continue
            if char_pos > 0 and self._allow_cut_preview_for(block_widget.current_idx):
                block_widget.set_cut_preview(char_pos, part1, part2, cut_ms)
            else:
                block_widget.set_cut_preview(-1)
