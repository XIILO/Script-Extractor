# -*- coding: utf-8 -*-
"""
Chuyển cảnh qua lớp skeleton bố cục (kiểu YouTube/LinkedIn/Linear khi đổi trang).

Trình tự mỗi lần đổi tab / sidebar / cài đặt / theme (tổng ~1s cố định):
  1. Phủ ảnh chụp ĐÚNG điểm ảnh đang hiển thị -> người dùng không thấy gì thay đổi.
  2. Chờ ~2 khung hình cho lớp phủ chắc chắn đã lên màn hình, rồi mới đổi giao diện thật bên dưới.
     (Cửa sổ có widget native - khung video GPU - nên hiện/ẩn panel được Windows áp ngay lập tức; đổi sớm hơn
     lớp phủ là lộ màn mới 1 khung hình = chớp.)
  3. Ảnh màn cũ tan vào lớp skeleton dựng tự động từ widget thật của màn MỚI (nền + các khối bo góc
     đúng vị trí nút, ô nhập, danh sách, khung video...).
  4. Khi UI bên dưới đã chạy đều, skeleton mờ dần để lộ màn mới.
Màn cũ không bao giờ hoà lẫn với màn mới: không còn "bóng ma"/khung của tab cũ lộ ra trong lúc chuyển.

Là cửa sổ Tool owned bởi cửa sổ chính, bỏ qua chuột (QVideoWidget vẽ đè mọi widget con; và để người dùng
bấm tiếp ngay trong lúc lộ dần).
"""
from __future__ import annotations

import time
from typing import Callable

from PySide6.QtCore import QEasingCurve, QEvent, QPoint, QPointF, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPainterPath, QPalette, QPixmap, QRegion
from PySide6.QtWidgets import (
    QAbstractButton, QAbstractItemView, QAbstractScrollArea, QAbstractSlider, QAbstractSpinBox, QApplication,
    QComboBox, QLabel, QLineEdit, QPlainTextEdit, QProgressBar, QScrollBar, QSplitterHandle, QStyle,
    QStyleOptionHeader, QStyleOptionViewItem, QTextEdit, QWidget,
)

from src.ui.theme_manager import theme
from src.ui.refresh_rate import frame_interval_ms, configure_precise_timer

TRANSITION_MS = 1000   # Tổng thời lượng mặc định, cố định cho mọi chuyển cảnh
THEME_MS = TRANSITION_MS
PAGE_MS = TRANSITION_MS
PANEL_MS = TRANSITION_MS
# Mở/đóng Cài đặt cũng là một lần chuyển cảnh toàn màn hình: dùng đúng thời lượng chung,
# không ngắn hơn kẻo lớp phủ hiện nhanh hơn các tab khác.
SETTINGS_MS = TRANSITION_MS
APPLY_DELAY_MS = 16    # ~2 khung hình >=120Hz: lớp phủ chắc chắn đã lên màn hình trước khi giao diện thật đổi
MIN_REGION_PX = 24     # Vùng phủ hẹp hơn mức này (theo bất kỳ chiều nào) thì đổi thẳng
REVEAL_DELAY_MS = 8    # Hiện cửa sổ ở độ mờ 0, chờ 1 khung >=120Hz cho nội dung mới lên rồi mới bật độ đục
COVER_MS = 260         # Ảnh màn cũ tan vào skeleton
MIN_REVEAL_MS = 480    # Skeleton lộ dần ra màn mới, không ngắn hơn mức này dù phía trước bị khựng
SETTLE_GAP_MS = 40.0   # Nhịp timer trễ hơn mức này = luồng UI còn bận dựng giao diện mới
SETTLE_MAX_SEC = 1.5   # Không giữ lớp phủ lâu hơn mức này dù UI chưa rảnh
READY_MAX_SEC = 5.0    # run(ready=...): chờ điều kiện sẵn sàng (frame video đầu...) tối đa chừng này
START_OPACITY = 0.999  # <1 để cửa sổ luôn ở chế độ layered, không bật/tắt style giữa chừng (gây chớp)
EASING = QEasingCurve.InOutSine

_IDLE, _PENDING, _COVER, _REVEAL = range(4)


def _ease(p: float) -> float:
    return QEasingCurve(EASING).valueForProgress(max(0.0, min(1.0, p)))


class SnapshotTransition(QWidget):
    def __init__(self, host: QWidget):
        super().__init__(host, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowTransparentForInput
                         | Qt.WindowDoesNotAcceptFocus | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_OpaquePaintEvent, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self._host = host
        self._snap: QPixmap | None = None       # màn cũ (điểm ảnh thật)
        self._skeleton: QPixmap | None = None   # bố cục giả của màn mới
        self._mix = 0.0                         # 0 = toàn ảnh cũ, 1 = toàn skeleton
        self._depth = 0
        self._state = _IDLE
        self._pending: Callable[[], object] | None = None
        self._t0 = 0.0
        self._cover_ms = 0.0
        self._total_ms = TRANSITION_MS
        self._stable_since = 0.0
        self._last_tick = 0.0
        self._applied_at = 0.0
        self._extra_painters: list[Callable[[QPainter], None]] = []
        self._overlay_syncs: list[Callable[[float | None], None]] = []
        self._skip_fn: Callable[[], bool] | None = None
        self._dwm_tweaked = False
        self._region = QRect()   # vùng đang phủ, toạ độ trong host: chỉ phần thật sự thay đổi
        self._ready_fn: Callable[[], bool] | None = None
        self._cover_limit_ms = float(COVER_MS)
        self._min_reveal_ms = float(MIN_REVEAL_MS)

        self._apply_timer = QTimer(self)
        self._apply_timer.setTimerType(Qt.PreciseTimer)
        self._apply_timer.setSingleShot(True)
        self._apply_timer.timeout.connect(self.flush)
        self._reveal_timer = QTimer(self)
        self._reveal_timer.setTimerType(Qt.PreciseTimer)
        self._reveal_timer.setSingleShot(True)
        self._reveal_timer.timeout.connect(self._raise_opacity)
        self._tick = QTimer(self)
        configure_precise_timer(self._tick, frame_interval_ms(self._host))
        self._tick.timeout.connect(self._on_tick)
        self._reveal_t0 = 0.0
        self._reveal_dur_ms = float(MIN_REVEAL_MS)
        self.hide()

    # ------------------------------------------------------------------ API
    def add_snapshot_painter(self, fn: Callable[[QPainter], None]) -> None:
        """fn(painter) vẽ thêm lên ảnh dựng bằng render() những gì nó không chụp được (vd frame video)."""
        self._extra_painters.append(fn)

    def add_overlay_sync(self, fn: Callable[[float | None], None]) -> None:
        """Đồng bộ độ đục các cửa sổ Tool nổi (vd phụ đề trên video) theo tiến trình lộ dần của lớp phủ."""
        self._overlay_syncs.append(fn)

    def _notify_overlay_sync(self, alpha: float | None) -> None:
        for fn in self._overlay_syncs:
            try:
                fn(alpha)
            except Exception:
                pass

    def set_skip_condition(self, fn: Callable[[], bool]) -> None:
        """fn() đúng thì bỏ hiệu ứng, đổi thẳng (vd đang có lớp phủ mở dự án)."""
        self._skip_fn = fn

    @property
    def active(self) -> bool:
        """Đang chạy bên trong một thay đổi (gọi lồng nhau thì chạy thẳng, không tạo chuyển cảnh mới)."""
        return self._depth > 0

    def flush(self) -> None:
        """Áp ngay thay đổi đang chờ (người dùng bấm tiếp trước khi lớp phủ kịp lên) để giữ đúng thứ tự và trạng thái."""
        self._apply_timer.stop()
        self._reveal_timer.stop()
        fn, self._pending = self._pending, None
        if fn is None:
            return
        self._depth += 1
        try:
            fn()
        finally:
            self._depth -= 1
            self._applied_at = time.perf_counter()
            if self._state == _PENDING:
                self._state = _COVER
                self._stable_since = 0.0
                self._last_tick = time.perf_counter()
                self._skeleton = None
                self._notify_overlay_sync(0.0)
                if self.isVisible():
                    self.raise_()

    def run(self, apply_fn: Callable[[], object], duration_ms: int = TRANSITION_MS, easing=None, scope=None,
            ready: Callable[[], bool] | None = None):
        """scope: vùng sẽ thay đổi - None = cả cửa sổ, một QWidget, hoặc hàm trả về QRect (toạ độ host).
        Chỉ vùng này được phủ + dựng skeleton; phần còn lại (preview, media track...) không bị đụng tới.
        ready: chỉ lộ màn mới khi ready() đúng (vd khung video đã có frame đầu), tối đa READY_MAX_SEC."""
        if self._depth > 0:
            return apply_fn()
        self.flush()
        region = self._resolve_region(scope)
        if region.width() < MIN_REGION_PX or region.height() < MIN_REGION_PX:
            # Vùng quá nhỏ/rỗng (panel bị kéo hẹp về 0...): đổi thẳng, không có gì để phủ
            return self._run_direct(apply_fn)
        same_region = region == self._region
        self._region = region
        if self.isVisible() and same_region and self._state in (_PENDING, _COVER):
            # Lớp phủ đang che: chụp chính nội dung nó đang vẽ (chính xác tuyệt đối, không phụ thuộc độ trễ màn hình)
            snap = self.grab()
        else:
            snap = self._capture() if self._can_animate() else None
        if snap is None:
            return self._run_direct(apply_fn)
        self._snap = snap
        self._skeleton = None
        self._mix = 0.0
        dur = max(120, int(duration_ms))
        self._total_ms = dur
        self._cover_limit_ms = min(float(COVER_MS), dur * 0.35)
        self._min_reveal_ms = min(float(MIN_REVEAL_MS), dur * 0.65)
        configure_precise_timer(self._tick, frame_interval_ms(self._host))
        self.setGeometry(QRect(self._host.mapToGlobal(region.topLeft()), region.size()))
        self._t0 = time.perf_counter()
        self._state = _PENDING
        self._pending = apply_fn
        self._ready_fn = ready
        self._notify_overlay_sync(0.0)
        if not self.isVisible() or self.windowOpacity() < 0.5:
            # Windows giữ nội dung cũ của cửa sổ đã ẩn và áp độ đục sớm hơn nội dung mới: bật ngay sẽ lộ ảnh của
            # LẦN TRƯỚC 1 khung hình. Hiện ở độ mờ 0, vẽ ảnh mới, đợi 1 khung rồi mới bật độ đục, rồi mới đổi UI.
            self.setWindowOpacity(0.0)
            if not self.isVisible():
                self.show()
                self._disable_dwm_transitions()
            self.raise_()
            self.repaint()
            self._reveal_timer.start(REVEAL_DELAY_MS)
        else:
            self.raise_()
            self.repaint()
            self.setWindowOpacity(START_OPACITY)
            self._apply_timer.start(APPLY_DELAY_MS)
        self._last_tick = time.perf_counter()
        self._tick.start()
        return None

    def defer(self, fn: Callable[[], object]) -> None:
        """Chạy fn cùng lúc với thay đổi đang chờ (phía sau lớp phủ) nếu có, không thì chạy ngay.
        Dùng cho các thay đổi nhỏ đi kèm (ẩn thẻ nhập tên vừa bấm...) để chúng không lộ ra trước khi phủ."""
        if self._state == _PENDING and self._pending is not None:
            prev = self._pending

            def chained():
                try:
                    fn()
                finally:
                    prev()
            self._pending = chained
            return
        fn()

    def _run_direct(self, apply_fn: Callable[[], object]):
        """Đổi ngay không hiệu ứng. Luôn đánh dấu đang chạy: hàm tự bọc chính nó (gọi lại run bên trong) sẽ chạy
        thẳng phần thân thay vì bọc tiếp -> không bao giờ đệ quy vô hạn dù vùng rỗng hay không chụp được."""
        self._depth += 1
        try:
            return apply_fn()
        finally:
            self._depth -= 1

    def _resolve_region(self, scope) -> QRect:
        host = self._host
        full = QRect(QPoint(0, 0), host.size())
        r = None
        try:
            if callable(scope) and not isinstance(scope, QWidget):
                r = scope()
            elif isinstance(scope, QWidget) and scope.isVisible():
                r = QRect(scope.mapTo(host, QPoint(0, 0)), scope.size())
        except Exception:
            r = None
        if r is None:
            return full
        return QRect(r).intersected(full)

    def _raise_opacity(self):
        if self._state != _PENDING or self._pending is None:
            return
        self.setWindowOpacity(START_OPACITY)
        self._apply_timer.start(APPLY_DELAY_MS)

    def wrap(self, fn: Callable, duration_ms: int = TRANSITION_MS) -> Callable:
        def _wrapped(*args, **kwargs):
            return self.run(lambda: fn(*args, **kwargs), duration_ms)
        return _wrapped

    # ------------------------------------------------------------------ vòng đời
    def _on_tick(self):
        now = time.perf_counter()
        gap_ms = (now - self._last_tick) * 1000.0
        self._last_tick = now
        if self._state == _PENDING:
            return
        if self._state == _REVEAL:
            elapsed_ms = (now - self._reveal_t0) * 1000.0
            p = min(1.0, max(0.0, elapsed_ms / max(1.0, self._reveal_dur_ms)))
            eased = _ease(p)
            self.setWindowOpacity(START_OPACITY * (1.0 - eased))
            self._notify_overlay_sync(eased)
            if p >= 1.0:
                self._teardown()
            return
        settling = now - self._applied_at < SETTLE_MAX_SEC
        if gap_ms > SETTLE_GAP_MS and settling:
            self._stable_since = 0.0
            return
        if not self._stable_since:
            self._stable_since = now
        if self._state == _COVER:
            if self._skeleton is None:
                # Layout màn mới đã xử lý xong (UI vừa chạy đều lại một nhịp): dựng skeleton theo nó
                self._skeleton = self._build_skeleton()
                self._cover_ms = 0.0
            else:
                # Tiến theo nhịp đã chạy, không theo đồng hồ tường: UI khựng (dựng workspace, khởi tạo khung video)
                # thì hình đứng lại một nhịp chứ không nhảy cóc nửa đoạn hoà tan.
                self._cover_ms += min(gap_ms, 20.0)
            self._mix = _ease(self._cover_ms / max(1.0, self._cover_limit_ms))
            self.update()
            if self._mix >= 1.0 and (now - self._stable_since >= 0.05 or not settling) and self._is_ready(now):
                self._start_reveal(now)

    def _is_ready(self, now: float) -> bool:
        fn = self._ready_fn
        if fn is None or now - self._applied_at >= READY_MAX_SEC:
            return True
        try:
            return bool(fn())
        except Exception:
            return True

    def _start_reveal(self, now: float):
        self._state = _REVEAL
        self._snap = None
        remaining = self._total_ms - (now - self._t0) * 1000.0
        self._reveal_dur_ms = float(max(self._min_reveal_ms, remaining))
        self._reveal_t0 = now
        self.setWindowOpacity(START_OPACITY)
        self._notify_overlay_sync(0.01)
        self.raise_()
        configure_precise_timer(self._tick, frame_interval_ms(self._host))
        if not self._tick.isActive():
            self._tick.start()

    def _teardown(self):
        self._ready_fn = None
        self._apply_timer.stop()
        self._reveal_timer.stop()
        self._tick.stop()
        self._state = _IDLE
        self.hide()
        self._snap = None
        self._skeleton = None
        self._notify_overlay_sync(None)

    # ------------------------------------------------------------------ chụp
    def _can_animate(self) -> bool:
        host = self._host
        if not host.isVisible() or host.isMinimized() or host.width() < 50 or host.height() < 50:
            return False
        if self._skip_fn is not None:
            try:
                if self._skip_fn():
                    return False
            except Exception:
                return False
        return True

    def _capture(self) -> QPixmap | None:
        # Ưu tiên điểm ảnh đang hiển thị: khớp tuyệt đối với màn hình (video GPU, phụ đề, hover, và cả lớp
        # chuyển cảnh trước nếu đang lộ dở) -> lúc phủ lên không có bước nhảy nào.
        pm = self._capture_screen()
        return pm if pm is not None else self._capture_render()

    def _capture_screen(self) -> QPixmap | None:
        host = self._host
        active = QApplication.activeWindow()
        if active is None or (active is not host and active.window() is not host and active.parentWidget() is not host):
            return None   # Cửa sổ không ở trên cùng: ảnh màn hình sẽ dính cửa sổ khác
        screen = host.screen()
        if screen is None:
            return None
        rect = QRect(host.mapToGlobal(self._region.topLeft()), self._region.size())
        sg = screen.geometry()
        if not sg.contains(rect):
            return None
        try:
            pm = screen.grabWindow(0, rect.x() - sg.x(), rect.y() - sg.y(), rect.width(), rect.height())
        except Exception:
            return None
        if pm.isNull() or pm.width() < rect.width() * 0.9:
            return None
        return pm

    def _capture_render(self) -> QPixmap | None:
        host = self._host
        try:
            # Tô sẵn nền: vùng WA_TranslucentBackground (viewport danh sách...) render ra đen đặc nếu không có nền
            R = self._region
            dpr = host.devicePixelRatioF()
            pm = QPixmap(max(1, round(R.width() * dpr)), max(1, round(R.height() * dpr)))
            pm.setDevicePixelRatio(dpr)
            pm.fill(host.palette().color(QPalette.Window))
            host.render(pm, QPoint(0, 0), QRegion(R), QWidget.RenderFlag.DrawChildren)
        except Exception:
            return None
        if pm.isNull():
            return None
        if self._extra_painters:
            p = QPainter(pm)
            p.translate(-R.topLeft())
            p.setRenderHint(QPainter.SmoothPixmapTransform, True)
            for fn in self._extra_painters:
                try:
                    p.save()
                    fn(p)
                except Exception:
                    pass
                finally:
                    p.restore()
            p.end()
        return pm

    def _settle_layouts(self) -> None:
        """Ép Qt tính xong toàn bộ layout & VirtualList đang chờ trước khi dựng skeleton để vị trí khớp màn thật."""
        host = self._host
        QApplication.sendPostedEvents(None, QEvent.LayoutRequest)

        def activate_tree(w: QWidget) -> None:
            if not w.isVisible():
                return
            lay = w.layout()
            if lay is not None:
                lay.activate()
            rt = getattr(w, "_resize_timer", None)
            render_vp = getattr(w, "_render_viewport", None)
            if rt is not None and callable(render_vp) and rt.isActive():
                rt.stop()
                render_vp()
            aft = getattr(w, "_auto_fit_timer", None)
            do_fit = getattr(w, "_do_auto_fit_columns", None)
            if aft is not None and callable(do_fit) and aft.isActive():
                aft.stop()
                do_fit()
            for c in w.children():
                if isinstance(c, QWidget) and not c.isWindow():
                    activate_tree(c)

        activate_tree(host)
        QApplication.sendPostedEvents(None, QEvent.LayoutRequest)
        activate_tree(host)

    # ------------------------------------------------------------------ skeleton
    def _build_skeleton(self) -> QPixmap:
        """Nền từng vùng lấy đúng màu của màn mới (khung video tối vẫn tối, panel trắng vẫn trắng) để lúc lộ ra
        không có cú đổi độ sáng; chi tiết thật được thay bằng các khối bo góc."""
        host = self._host
        self._settle_layouts()
        R = self._region
        # Đồng bộ lại hình học lớp phủ theo vị trí toàn cục hiện tại của host để không bao giờ lệch toạ độ
        target_geom = QRect(host.mapToGlobal(R.topLeft()), R.size())
        if self.geometry() != target_geom:
            self.setGeometry(target_geom)
        dpr = host.devicePixelRatioF()
        pm = QPixmap(max(1, round(R.width() * dpr)), max(1, round(R.height() * dpr)))
        pm.setDevicePixelRatio(dpr)
        pal = theme.palette
        pm.fill(QColor(pal.background))
        try:
            regions, blocks = self._skeleton_blocks()
        except Exception:
            regions, blocks = [], []
        small = self._small_render()
        p = QPainter(pm)
        p.translate(-R.topLeft())
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(Qt.NoPen)
        if small is not None:
            # small là ảnh thu nhỏ của riêng vùng R: đổi toạ độ host -> toạ độ trong R trước khi lấy màu
            sx = small.width() / max(1, R.width())
            sy = small.height() / max(1, R.height())
            # Nền chung = màu nền cửa sổ (không lấy đa số cả vùng: khung video đen chiếm phần lớn sẽ nhuộm đen tất cả)
            p.fillRect(QRectF(R), host.palette().color(QPalette.Window))
            off = QPointF(-R.left(), -R.top())
            p.setRenderHint(QPainter.SmoothPixmapTransform, True)
            for rect, kids in regions:
                if kids is None:
                    # Vùng vẽ tuỳ biến (timeline, track, waveform...): dùng chính ảnh thu nhỏ của nó phóng lại -> mờ
                    # như skeleton nhưng đúng từng track, clip, thước của màn thật
                    src = QRectF(rect.translated(off).left() * sx, rect.translated(off).top() * sy,
                                 rect.width() * sx, rect.height() * sy)
                    p.drawImage(rect, small, src)
                    continue
                # Vùng chứa: chỉ lấy màu ở phần lề lộ ra của chính nó, bỏ qua các widget con nằm trên
                col = self._median(small, rect.translated(off), sx, sy, [k.translated(off) for k in kids])
                if col is not None:
                    p.fillRect(rect, col)
        p.end()
        base = pm.toImage()
        p = QPainter(pm)
        p.translate(-R.topLeft())
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(Qt.NoPen)
        for rect, radius, kind in blocks:
            c = rect.center()
            bg = QColor(base.pixel(int(min(base.width() - 1, max(0, (c.x() - R.left()) * dpr))),
                                   int(min(base.height() - 1, max(0, (c.y() - R.top()) * dpr)))))
            # Khối luôn tương phản nhẹ với nền tại chỗ: nền sáng thì sẫm đi, nền tối thì sáng lên
            k = 0.05 if kind == "panel" else 0.10
            target = 0 if bg.lightnessF() > 0.5 else 255
            col = QColor(round(bg.red() + (target - bg.red()) * k),
                         round(bg.green() + (target - bg.green()) * k),
                         round(bg.blue() + (target - bg.blue()) * k))
            path = QPainterPath()
            path.addRoundedRect(rect, radius, radius)
            p.fillPath(path, col)
        # Nội dung đã có sẵn, không cần "nạp lại" (frame video đang hiện...): vẽ đúng như thật thay vì khối giả
        for fn in self._extra_painters:
            try:
                p.save()
                fn(p)
            except Exception:
                pass
            finally:
                p.restore()
        p.end()
        return pm

    def _small_render(self):
        """Ảnh thu nhỏ của màn mới, chỉ để lấy màu nền từng vùng."""
        host = self._host
        R = self._region
        try:
            full = QPixmap(R.size())
            full.fill(host.palette().color(QPalette.Window))
            host.render(full, QPoint(0, 0), QRegion(R), QWidget.RenderFlag.DrawChildren)
            return full.toImage().scaled(max(1, R.width() // 6), max(1, R.height() // 6),
                                         Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        except Exception:
            return None

    @staticmethod
    def _median(img, rect: QRectF, sx: float, sy: float, exclude=()) -> QColor | None:
        """Màu nền phổ biến nhất trong rect (toạ độ của img / s), bỏ các điểm nằm trong exclude. None nếu không còn điểm nào."""
        x0, y0 = max(0, int(rect.left() * sx)), max(0, int(rect.top() * sy))
        x1, y1 = min(img.width(), max(x0 + 1, int(rect.right() * sx))), min(img.height(), max(y0 + 1, int(rect.bottom() * sy)))
        ex = [(k.left() * sx, k.top() * sy, k.right() * sx, k.bottom() * sy) for k in exclude]
        if ex:
            # Nền lộ ra của vùng chứa nằm ở lề sát mép: chỉ dò 2 hàng điểm dọc 4 mép (nhanh, không lấy nhầm con)
            pts = []
            for i in (0, 1):
                pts += [(x, y0 + i) for x in range(x0, x1)] + [(x, y1 - 1 - i) for x in range(x0, x1)]
                pts += [(x0 + i, y) for y in range(y0, y1)] + [(x1 - 1 - i, y) for y in range(y0, y1)]
        else:
            step = max(1, int(((x1 - x0) * (y1 - y0)) ** 0.5 // 24))
            pts = [(x, y) for y in range(y0, y1, step) for x in range(x0, x1, step)]
        counts: dict[int, int] = {}
        for x, y in pts:
            if not (0 <= x < img.width() and 0 <= y < img.height()):
                continue
            if ex and any(a <= x + 0.5 <= c and b <= y + 0.5 <= d for a, b, c, d in ex):
                continue
            px = img.pixel(x, y)
            v = px & 0xF8F8F8   # gom màu gần nhau (chữ/viền khử răng cưa không lấn được nền)
            c = counts.get(v)
            if c is None:
                counts[v] = [1, (px >> 16) & 255, (px >> 8) & 255, px & 255]
            else:
                c[0] += 1; c[1] += (px >> 16) & 255; c[2] += (px >> 8) & 255; c[3] += px & 255
        if not counts:
            return None
        n, r, g, b = max(counts.values(), key=lambda c: c[0])
        return QColor(round(r / n), round(g / n), round(b / n))   # màu thật của nhóm, không phải màu đã làm tròn

    def _skeleton_blocks(self):
        """Dò cây widget đang hiện của màn mới: mỗi control lá thành một khối bo góc đúng chỗ của nó."""
        host = self._host
        host_rect = QRect(self._region)   # chỉ dò trong vùng đang phủ
        regions: list[tuple[QRectF, list | None]] = []   # vùng lớn: tô màu nền thật của màn mới
        panels: list[tuple[QRectF, float, str]] = []
        blocks: list[tuple[QRectF, float, str]] = []
        min_region = max(400, host_rect.width() * host_rect.height() * 0.012)

        def geom(w: QWidget, clip: QRect) -> QRect | None:
            # Dùng rect thật cắt theo vùng chứa/viewport (tránh visibleRegion() trả về rỗng khi con đè kín cha)
            r = QRect(w.mapTo(host, QPoint(0, 0)), w.size()).intersected(clip)
            return None if r.width() < 4 or r.height() < 4 else r

        def has_visible_kids(w: QWidget) -> bool:
            return any(isinstance(x, QWidget) and not x.isWindow() and x.isVisible()
                       and not isinstance(x, QScrollBar) for x in w.children())

        def visit(w: QWidget, clip: QRect):
            for c in w.children():
                if not isinstance(c, QWidget) or c.isWindow() or not c.isVisible():
                    continue
                if isinstance(c, (QScrollBar, QSplitterHandle)):
                    continue
                r = geom(c, clip)
                if r is None:
                    continue
                rf = QRectF(r)
                if isinstance(c, QAbstractButton):
                    if has_visible_kids(c):
                        # Nút chứa widget con (vd tiêu đề CollapsibleSection có QLabel + AppleSwitch): đệ quy theo con
                        if rf.width() * rf.height() >= min_region:
                            kids = [QRectF(g) for k in c.children()
                                    if isinstance(k, QWidget) and not k.isWindow() and k.isVisible()
                                    and (g := geom(k, r)) is not None]
                            regions.append((rf, kids))
                        visit(c, r)
                    else:
                        blocks.append((rf.adjusted(2, 2, -2, -2), min(rf.height() / 2.0, 8.0), "block"))
                elif isinstance(c, (QLineEdit, QComboBox, QAbstractSpinBox, QProgressBar)):
                    blocks.append((rf.adjusted(1, 1, -1, -1), min(rf.height() / 2.0, 8.0), "block"))
                elif isinstance(c, QAbstractSlider):
                    cy = rf.center().y()
                    blocks.append((QRectF(rf.left(), cy - 2, rf.width(), 4), 2.0, "block"))
                elif isinstance(c, QLabel):
                    if rf.width() * rf.height() >= 2400:
                        # Nhãn lớn có nền riêng (khung "Chưa có nguồn Video Preview" nền tối...): giữ màu nền thật
                        regions.append((rf, []))
                    cr = c.contentsRect()
                    content_r = QRect(c.mapTo(host, cr.topLeft()), cr.size()).intersected(r)
                    self._label_block(c, QRectF(content_r) if content_r.isValid() and not content_r.isEmpty() else rf, blocks)
                elif isinstance(c, QAbstractItemView):
                    n = self._view_rows(c, host, r, blocks)
                    regions.append((rf, []))
                    if n < 0:
                        panels.append((rf, 8.0, "panel"))
                        self._rows(rf, blocks, row_h=34.0)
                elif isinstance(c, (QPlainTextEdit, QTextEdit)):
                    panels.append((rf, 8.0, "panel"))
                    self._rows(rf, blocks, row_h=22.0)
                elif isinstance(c, QAbstractScrollArea):
                    vp = c.viewport()
                    if has_visible_kids(vp):
                        vp_clip = geom(vp, r) if vp.isVisible() else r
                        if rf.width() * rf.height() >= min_region:
                            kids = [QRectF(g) for k in c.children()
                                    if isinstance(k, QWidget) and not k.isWindow() and k.isVisible()
                                    and (g := geom(k, r)) is not None]
                            regions.append((rf, kids))
                        if vp_clip is not None:
                            visit(vp, vp_clip)
                    else:
                        panels.append((rf, 8.0, "panel"))
                elif has_visible_kids(c):
                    if rf.width() * rf.height() >= min_region:
                        kids = [QRectF(g) for k in c.children()
                                if isinstance(k, QWidget) and not k.isWindow() and k.isVisible()
                                and (g := geom(k, r)) is not None]
                        regions.append((rf, kids))
                    visit(c, r)
                elif rf.width() * rf.height() >= 2400:
                    # Vùng vẽ tuỳ biến lớn (khung video, timeline, track header, waveform...): ảnh thu nhỏ của nó
                    regions.append((rf, None))
        visit(host, host_rect)
        return regions, panels + blocks

    @staticmethod
    def _view_rows(view, host: QWidget, clip: QRect, out: list) -> int:
        """Danh sách/cây/bảng: khối đúng từng dòng và cột đang hiện theo đúng QStyle subElementRect & căn lề thật.
        Trả về số dòng đã dựng, -1 nếu không đọc được (để dùng dòng giả)."""
        try:
            from PySide6.QtWidgets import QTreeView, QTableView
            vp = view.viewport()
            fm = QFontMetrics(view.font())
            th = max(6.0, fm.height() * 0.6)
            model = view.model()
            if model is None:
                return -1
            headers = []
            if isinstance(view, QTreeView):
                headers.append(view.header())
            elif isinstance(view, QTableView):
                headers.append(view.horizontalHeader())
            for hv in headers:
                if hv is None or not hv.isVisible():
                    continue
                hvp = hv.viewport()
                h_style = hv.style()
                h_fm = QFontMetrics(hv.font())
                h_th = max(6.0, h_fm.height() * 0.56)
                for logical in range(hv.count()):
                    if hv.isSectionHidden(logical):
                        continue
                    x = hv.sectionViewportPosition(logical)
                    w = hv.sectionSize(logical)
                    text = str(model.headerData(logical, Qt.Horizontal) or "")
                    if not text or w < 12:
                        continue
                    opt_h = QStyleOptionHeader()
                    hv.initStyleOptionForIndex(opt_h, logical)
                    opt_h.rect = QRect(x, 0, w, hv.height())
                    lbl_r = h_style.subElementRect(QStyle.SE_HeaderLabel, opt_h, hv)
                    if not lbl_r.isValid() or lbl_r.width() < 4:
                        lbl_r = QRect(x + 6, 0, max(4, w - 12), hv.height())
                    tw = min(float(lbl_r.width()), h_fm.horizontalAdvance(text) * 0.92)
                    if tw < 4.0:
                        continue
                    h_align = opt_h.textAlignment
                    if h_align & Qt.AlignRight:
                        tx = lbl_r.right() - tw + 1.0
                    elif h_align & Qt.AlignHCenter:
                        tx = lbl_r.center().x() - tw / 2.0
                    else:
                        tx = float(lbl_r.left())
                    o = hvp.mapTo(host, QPoint(0, 0))
                    r = QRectF(o.x() + tx, o.y() + lbl_r.center().y() - h_th / 2.0, tw, h_th)
                    if clip.contains(r.center().toPoint()):
                        out.append((r, h_th / 2.0, "block"))
            y, rows, h = 1, 0, vp.height()
            probe_x = max(4, min(16, vp.width() // 2))
            v_style = view.style()
            vp_off = vp.mapTo(host, QPoint(0, 0))
            while y < h and rows < 60:
                idx = view.indexAt(QPoint(probe_x, y))
                if not idx.isValid():
                    # Bỏ qua lề trên nếu danh sách có padding rồi mới dừng
                    for dy in (4, 8, 12):
                        if y + dy < h:
                            idx = view.indexAt(QPoint(probe_x, y + dy))
                            if idx.isValid():
                                break
                if not idx.isValid():
                    break
                rr = view.visualRect(idx)
                if isinstance(view, QTreeView):
                    cols = view.header().count()
                elif isinstance(view, QTableView):
                    cols = view.horizontalHeader().count()
                else:
                    try:
                        cols = model.columnCount(idx.parent())
                    except TypeError:
                        cols = 1
                for col in range(cols):
                    if isinstance(view, QTreeView) and view.header().isSectionHidden(col):
                        continue
                    cidx = idx.sibling(idx.row(), col)
                    cr = view.visualRect(cidx)
                    if cr.width() < 8 or cr.right() < 0 or cr.left() > vp.width():
                        continue
                    text = str(cidx.data() or "")
                    ico = cidx.data(Qt.DecorationRole)
                    has_icon = ico is not None

                    # Status pill (GroupChildDelegate cột Trạng thái ở Media Pool): khớp đúng kích thước pill 18px
                    if cidx.data(Qt.UserRole + 5) is not None and text.strip():
                        p_font = view.font()
                        p_font.setPixelSize(10)
                        p_font.setBold(True)
                        p_fm = QFontMetrics(p_font)
                        max_pw = max(24.0, float(cr.width() - 8))
                        pw = min(max_pw, float(p_fm.horizontalAdvance(text.strip()) + 14))
                        px = vp_off.x() + cr.left() + 4.0
                        py = vp_off.y() + cr.top() + (cr.height() - 18.0) / 2.0
                        pr = QRectF(px, py, pw, 18.0).intersected(QRectF(clip))
                        if pr.width() >= 6.0 and pr.height() >= 6.0:
                            out.append((pr, 9.0, "block"))
                        continue

                    opt = QStyleOptionViewItem()
                    view.initViewItemOption(opt)
                    opt.rect = cr
                    opt.index = cidx
                    if text:
                        opt.text = text
                        opt.features |= QStyleOptionViewItem.HasDisplay
                    if has_icon:
                        opt.icon = ico
                        opt.features |= QStyleOptionViewItem.HasDecoration
                    align_val = cidx.data(Qt.TextAlignmentRole)
                    if align_val is not None:
                        try:
                            opt.displayAlignment = Qt.AlignmentFlag(int(align_val))
                        except Exception:
                            pass

                    if has_icon:
                        dec_r = v_style.subElementRect(QStyle.SE_ItemViewItemDecoration, opt, view)
                        if dec_r.isValid() and dec_r.width() >= 4 and dec_r.height() >= 4:
                            dr = QRectF(
                                vp_off.x() + dec_r.left(),
                                vp_off.y() + dec_r.top(),
                                float(dec_r.width()),
                                float(dec_r.height()),
                            ).intersected(QRectF(clip))
                            if dr.width() >= 4.0 and dr.height() >= 4.0:
                                out.append((dr, 4.0, "block"))
                    if text.strip():
                        txt_r = v_style.subElementRect(QStyle.SE_ItemViewItemText, opt, view)
                        if not txt_r.isValid() or txt_r.width() < 4:
                            txt_r = cr.adjusted(4, 0, -4, 0)
                        tw = min(float(txt_r.width()), fm.horizontalAdvance(text) * 0.92)
                        if tw > 4.0:
                            align = opt.displayAlignment
                            if align & Qt.AlignRight:
                                tx = float(txt_r.right()) - tw + 1.0
                            elif align & Qt.AlignHCenter:
                                tx = float(txt_r.center().x()) - tw / 2.0
                            else:
                                tx = float(txt_r.left())
                            tr = QRectF(
                                vp_off.x() + tx,
                                vp_off.y() + txt_r.center().y() - th / 2.0,
                                tw,
                                th,
                            ).intersected(QRectF(clip))
                            if tr.width() >= 4.0 and tr.height() >= 4.0:
                                out.append((tr, th / 2.0, "block"))
                y = rr.bottom() + 2
                rows += 1
            return rows
        except Exception:
            return -1

    @staticmethod
    def _label_block(label: QLabel, rf: QRectF, out: list):
        pm = label.pixmap()
        if pm is not None and not pm.isNull():
            sz = pm.deviceIndependentSize()
            pw = min(rf.width(), max(4.0, float(sz.width())))
            ph = min(rf.height(), max(4.0, float(sz.height())))
            align = label.alignment()
            if align & Qt.AlignRight:
                px = rf.right() - pw
            elif align & Qt.AlignLeft:
                px = rf.left()
            else:
                px = rf.center().x() - pw / 2.0
            if align & Qt.AlignTop:
                py = rf.top()
            elif align & Qt.AlignBottom:
                py = rf.bottom() - ph
            else:
                py = rf.center().y() - ph / 2.0
            out.append((QRectF(px, py, pw, ph), min(6.0, min(pw, ph) / 2.0), "block"))
            return
        text = label.text()
        if not text or not text.strip() or text.lstrip().startswith("<"):
            if text and text.lstrip().startswith("<"):
                out.append((QRectF(rf.left(), rf.center().y() - 4, rf.width() * 0.6, 8), 4.0, "block"))
            return
        fm = QFontMetrics(label.font())
        tw = min(rf.width(), float(fm.horizontalAdvance(text.split("\n")[0])) + 4)
        th = max(6.0, min(rf.height(), fm.height() * 0.62))
        align = label.alignment()
        if align & Qt.AlignHCenter:
            x = rf.center().x() - tw / 2
        elif align & Qt.AlignRight:
            x = rf.right() - tw
        else:
            x = rf.left()
        if not label.wordWrap() or tw < rf.width() - 4:
            out.append((QRectF(x, rf.center().y() - th / 2, tw, th), th / 2, "block"))
            return
        line_h = fm.height() + 2
        lines = max(1, min(4, int(rf.height() // line_h)))
        top = rf.center().y() - lines * line_h / 2
        for i in range(lines):
            w = rf.width() * (0.92 if i < lines - 1 else 0.55)
            lx = rf.center().x() - w / 2 if align & Qt.AlignHCenter else rf.left()
            out.append((QRectF(lx, top + i * line_h + 2, w, th), th / 2, "block"))

    @staticmethod
    def _rows(rf: QRectF, out: list, row_h: float):
        pad = 10.0
        y = rf.top() + pad
        i = 0
        while y + row_h * 0.5 < rf.bottom() - pad and i < 14:
            w = (rf.width() - 2 * pad) * (0.82 - 0.14 * (i % 3))
            out.append((QRectF(rf.left() + pad, y + row_h * 0.25, w, row_h * 0.4), row_h * 0.2, "block"))
            y += row_h
            i += 1

    # ------------------------------------------------------------------ vẽ
    def _disable_dwm_transitions(self):
        """Tắt hiệu ứng hiện/ẩn cửa sổ của Windows (DWM) cho lớp phủ: nó tự fade riêng, chồng lên gây chớp."""
        if self._dwm_tweaked:
            return
        self._dwm_tweaked = True
        try:
            import ctypes
            val = ctypes.c_int(1)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(int(self.winId()), 3, ctypes.byref(val), ctypes.sizeof(val))
        except Exception:
            pass

    def paintEvent(self, event):
        p = QPainter(self)
        r = self.rect()
        if self._skeleton is not None:
            p.drawPixmap(r, self._skeleton)
        if self._snap is not None and self._mix < 1.0:
            if self._skeleton is not None:
                p.setOpacity(1.0 - self._mix)
            p.drawPixmap(r, self._snap)
        elif self._skeleton is None:
            p.fillRect(r, QColor(theme.palette.background))
        p.end()
