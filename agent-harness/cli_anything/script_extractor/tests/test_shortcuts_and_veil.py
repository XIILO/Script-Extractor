# -*- coding: utf-8 -*-
"""Kiểm thử hồi quy cho phím tắt chỉnh sửa khối (Ctrl+B / Ctrl+J) và bố cục skeleton lớp phủ."""
from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QRect, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractButton, QApplication, QListWidget, QPushButton, QScrollArea, QVBoxLayout, QWidget

from src.core.types import SubtitleBlock
from src.ui.components.transition_veil import SnapshotTransition
from src.ui.input_focus import is_typing_in_text_input
from src.ui.main_window import AppWindow
from src.ui.shortcut_engine import has_command_modifier


def _get_app():
    return QApplication.instance() or QApplication([])


def test_has_command_modifier():
    assert has_command_modifier("Ctrl+B") is True
    assert has_command_modifier("Ctrl+J") is True
    assert has_command_modifier("Alt+M") is True
    assert has_command_modifier("F5") is True
    assert has_command_modifier("Ctrl+Shift+X") is True
    assert has_command_modifier("C") is False
    assert has_command_modifier("Space") is False
    assert has_command_modifier("Shift+K") is False
    assert has_command_modifier("") is False


def test_context_menu_keeps_delete_action_last():
    """Quy ước: menu chuột phải luôn để hành động xoá ở cuối, kể cả khi nó là menu con (mũi tên)."""
    from PySide6.QtWidgets import QMenu, QMenuBar

    from src.ui.components.menu_text import (
        ensure_destructive_last,
        install_delete_last_guard,
        uninstall_delete_last_guard,
    )

    app = _get_app()
    assert install_delete_last_guard(app) is not None
    assert install_delete_last_guard(app) is install_delete_last_guard(app)  # idempotent

    # Đúng cấu trúc menu timeline trong báo lỗi: Xoá nằm giữa, sau nó còn Xuất và Dải Marker
    menu = QMenu()
    try:
        menu.addAction("Đặt điểm In tại đây (0:26.519)\tI")
        menu.addAction("Đồng bộ In/Out theo clip (Sync)")
        menu.addSeparator()
        menu.addAction("Tạo marker vùng")
        clear = QMenu("Xoá điểm In/Out", menu)
        clear.addAction("Xoá điểm In")
        clear.addAction("Xoá cả vùng In/Out\tCtrl+Shift+X")
        menu.addMenu(clear)
        menu.addAction("Xuất (In/Out 20.4s – 30.6s)")
        menu.addAction("Dải Marker")

        menu.show()
        app.processEvents()
        texts = [a.text() for a in menu.actions()]
        assert texts[-1] == "Xoá điểm In/Out", texts
        assert texts[-2] == "", texts                     # vạch ngăn cách trước nhóm xoá
        assert menu.actions()[-1].menu() is clear         # submenu còn nguyên
    finally:
        menu.close()

    # Menu không có hành động xoá thì giữ nguyên thứ tự
    plain = QMenu()
    plain.addAction("B")
    plain.addAction("A")
    assert ensure_destructive_last(plain) is False
    assert [a.text() for a in plain.actions()] == ["B", "A"]
    plain.close()

    # Menu của thanh MenuBar không bị đảo thứ tự
    bar = QMenuBar()
    try:
        file_menu = bar.addMenu("Tệp")
        file_menu.addAction("Xoá dự án")
        file_menu.addAction("Mở")
        file_menu.show()
        app.processEvents()
        assert [a.text() for a in file_menu.actions()] == ["Xoá dự án", "Mở"]
    finally:
        bar.close()

    assert uninstall_delete_last_guard(app) is True
    assert uninstall_delete_last_guard(app) is False


def test_settings_overlay_uses_same_duration_as_pages():
    """Mở Cài đặt phải dùng cùng thời lượng chuyển cảnh như các tab (trước đây hardcode 280ms → hiện nhanh hơn)."""
    from src.ui.components import transition_veil as veil

    assert veil.SETTINGS_MS == veil.PAGE_MS == veil.PANEL_MS == veil.TRANSITION_MS

    app = _get_app()
    win = AppWindow()
    try:
        win.resize(1280, 800)
        win.show()
        win.show_workspace()
        win._fx.flush()
        durations = []

        # Ghi lại thời lượng mà mỗi đường mở/đóng Cài đặt truyền cho lớp phủ (không chạy callback để khỏi đệ quy)
        win._fx.run = lambda apply, duration_ms, **_kw: durations.append(duration_ms)

        win._toggle_system_settings()
        assert durations == [veil.SETTINGS_MS], durations

        durations.clear()
        win._open_system_settings_dialog(0)
        assert durations == [veil.SETTINGS_MS], durations

        durations.clear()
        win._settings_open = True  # giả lập đang mở để đi vào nhánh đóng
        win._finish_settings(True)
        assert durations == [veil.SETTINGS_MS], durations
    finally:
        win._fx._teardown()
        win.close()
        win.deleteLater()
        app.processEvents()


def test_split_and_merge_shortcuts_while_cursor_in_text_area(monkeypatch):
    app = _get_app()
    win = AppWindow()
    monkeypatch.setattr(win, "_confirm_leave_project", lambda exiting=False: True)
    try:
        win.resize(1280, 800)
        win.show()
        win.show_workspace()
        win._show_page(1)
        win._fx.flush()
        QApplication.processEvents()

        blocks = [
            SubtitleBlock(start="00:00:01,000", end="00:00:05,000", text="Xin chao cac ban day la cau dau tien."),
            SubtitleBlock(start="00:00:05,200", end="00:00:09,000", text="Day la khoi thu hai de gop."),
        ]
        win.script_editor_panel.load_blocks_direct(blocks, "Test")
        QApplication.processEvents()
        QTest.qWait(40)

        vl = win.script_editor_panel.virtual_list
        vl._on_block_clicked(0, "normal")
        QApplication.processEvents()

        blk0 = next(w for w in vl.block_pool if w.isVisible() and w.current_idx == 0)
        blk0.text_area.setFocus()
        cur = blk0.text_area.textCursor()
        cur.setPosition(16)
        blk0.text_area.setTextCursor(cur)
        QApplication.processEvents()

        assert is_typing_in_text_input() is True

        # Ctrl+B phải tách đúng tại vị trí con trỏ (16) dù đang focus trong ô chữ
        QTest.keyClick(QApplication.focusWidget(), Qt.Key_B, Qt.ControlModifier)
        QApplication.processEvents()
        assert len(win.script_editor_panel.vm.blocks) == 3
        assert win.script_editor_panel.vm.blocks[0].text == "Xin chao cac ban"
        assert win.script_editor_panel.vm.blocks[1].text == "Day la cau dau tien."

        # Chọn lại 2 khối đầu và nhấn Ctrl+J trong khi con trỏ vẫn nằm trong ô chữ
        vl._on_block_clicked(0, "normal")
        vl._on_block_clicked(1, "ctrl")
        QApplication.processEvents()
        assert len(vl.selected_indices) == 2

        QTest.keyClick(QApplication.focusWidget(), Qt.Key_J, Qt.ControlModifier)
        QApplication.processEvents()
        assert len(win.script_editor_panel.vm.blocks) == 2
        assert "Xin chao cac ban" in win.script_editor_panel.vm.blocks[0].text
        assert "day la cau dau tien." in win.script_editor_panel.vm.blocks[0].text.lower()
    finally:
        win._fx._teardown()
        win.close()
        win.deleteLater()
        app.processEvents()


def test_skeleton_preserves_opaque_scroll_children_and_list_rows():
    app = _get_app()
    host = QWidget()
    host.resize(640, 420)
    scroll = QScrollArea(host)
    scroll.setGeometry(180, 10, 440, 380)
    scroll.setWidgetResizable(True)
    inner = QWidget()
    lay = QVBoxLayout(inner)
    lay.setContentsMargins(16, 16, 16, 16)
    btn = QPushButton("Nut trong ScrollArea", inner)
    btn.setMinimumHeight(40)
    lay.addWidget(btn)
    scroll.setWidget(inner)

    nav = QListWidget(host)
    nav.setGeometry(10, 10, 160, 380)
    nav.addItems(["Giao dien", "Cau hinh AI", "Phim tat"])

    host.show()
    app.processEvents()

    veil = SnapshotTransition(host)
    try:
        veil._region = QRect(0, 0, host.width(), host.height())
        veil._settle_layouts()
        _regions, items = veil._skeleton_blocks()
        assert len(items) >= 4  # 3 dòng QListWidget + nút bên trong QScrollArea
        out_rows = []
        row_count = veil._view_rows(nav, host, QRect(0, 0, 640, 420), out_rows)
        assert row_count == 3
        assert len(out_rows) == 3

        btn_tl = btn.mapTo(host, btn.rect().topLeft())
        btn_expected = QRect(btn_tl, btn.size())
        assert any(rect.toRect().center() == btn_expected.center() for rect, _r, _k in items)
    finally:
        veil._teardown()
        veil.deleteLater()
        host.close()
        host.deleteLater()
        app.processEvents()


def test_side_panel_springs_instead_of_jumping():
    """Bấm activity bar: panel bên trượt bằng lò xo (không bật ra tức thì) và không để lại lớp phủ "bóng ma"."""
    app = _get_app()
    win = AppWindow()
    try:
        win.resize(1280, 800)
        win.show()
        win.show_workspace()
        win._fx.flush()
        app.processEvents()

        def wait_veil_gone(limit: int = 400) -> None:
            """Chờ lớp chuyển cảnh của lần mở workspace tan hết trước khi đo hiệu ứng panel."""
            for _ in range(limit):
                if not win._fx.isVisible():
                    return
                QTest.qWait(10)

        wait_veil_gone()
        assert not win._fx.isVisible()

        def collect_frames(limit: int = 250) -> list[int]:
            """Gom bề rộng panel theo từng khung hình cho tới khi animation đứng yên (tối đa ~2.5s)."""
            frames = []
            for _ in range(limit):
                if not win._side_morph_running():
                    break
                frames.append(win.side_panel.width())
                QTest.qWait(10)
            return frames

        def assert_ease_in_out_no_overshoot() -> None:
            """Panel trượt bằng easing in/out: đi một chiều, không vọt quá đích như lò xo cũ."""
            curve = win._side_ease
            assert curve.type() == QEasingCurve.InOutCubic
            samples = [curve.valueForProgress(p / 20.0) for p in range(21)]
            assert samples[0] == 0.0 and abs(samples[-1] - 1.0) < 1e-9
            assert all(0.0 <= v <= 1.0 for v in samples), samples
            assert all(a <= b for a, b in zip(samples, samples[1:])), samples

        # 1. Mở panel: hiện ngay ở bề rộng 0 rồi nới dần, không bung nguyên khối một nhịp
        win._handle_nav_toggle(1)
        assert win.side_panel.isVisible()
        assert win._side_morph_running()
        assert_ease_in_out_no_overshoot()
        # Kéo giãn: lớp phủ mờ bật lên, khớp khít kích thước video_preview, preview tạm ẩn GPU
        assert win._resize_veil.isVisible()
        assert win.media_studio.video_preview._resize_suspended is True
        from PySide6.QtCore import QPoint, QRect
        pv = win.media_studio.video_preview
        expected_veil = QRect(pv.mapTo(win.media_studio, QPoint(0, 0)), pv.size()).intersected(
            win.media_studio.rect()
        )
        assert win._resize_veil.geometry() == expected_veil
        # Không có lớp chuyển cảnh nào được phủ lên (trước đây lớp skeleton còn đè lên video = "bóng ma")
        assert not win._fx.isVisible()
        frames = collect_frames()
        assert any(0 < w < win.SIDE_PANEL_MIN_W for w in frames), frames

        # 2. Tới đích: rộng đúng nấc đã nhớ, chờ settle + fade-out mượt rồi kiểm tra lớp phủ đã ẩn
        QTest.qWait(320)
        assert not win._side_morph_running()
        assert not win._fx.isVisible()
        # Lớp phủ mờ và trạng thái tạm dừng phải được trả lại sau khi thả tay
        assert not win._resize_veil.isVisible()
        assert win.media_studio.video_preview._resize_suspended is False
        assert win.side_panel.width() >= win.SIDE_PANEL_MIN_W
        assert win.side_panel.minimumWidth() == win.SIDE_PANEL_MIN_W
        assert win.side_panel.maximumWidth() == win.MAX_WIDGET_W

        # 3. Thu gọn: panel vẫn hiện trong lúc trượt (trước đây gọi hide() ngay => nội dung nhảy một nhịp)
        open_w = win.side_panel.width()
        win._handle_nav_toggle(1)
        assert win.side_panel.isVisible()
        assert win._side_morph_running()
        assert not win._fx.isVisible()
        frames = collect_frames()
        assert any(0 < w < open_w for w in frames), frames

        QTest.qWait(200)
        assert not win.side_panel.isVisible()
        assert not win._fx.isVisible()
        assert win.side_panel.maximumWidth() == win.MAX_WIDGET_W

        # 4. Bấm dồn dập liên tục (mở -> thu -> mở ...) vẫn chốt đúng trạng thái cuối, không kẹt nửa đường
        for _ in range(6):
            win._show_page(0)
            win._show_page(None)
        win._show_page(1)
        collect_frames()
        assert not win._side_morph_running()
        assert win.side_panel.isVisible()
        assert win.side_stack.currentIndex() == 1
        # Không bị kẹt ở bề rộng trung gian (ảnh chụp lỗi: panel co còn ~65px, nội dung bị cắt xén)
        assert win.side_panel.width() >= win.SIDE_PANEL_MIN_W
        assert win.side_panel.maximumWidth() == win.MAX_WIDGET_W

        # 5. Bố cục thích ứng: thu cửa sổ về mức tối thiểu thì panel không được đè lên vùng preview/timeline
        win._last_side_width = 900        # giả lập đã kéo panel rộng ở cửa sổ lớn
        win.resize(win.minimumWidth(), win.height())
        app.processEvents()
        win._apply_side_responsive()
        for _ in range(60):
            if not win._side_morph_running():
                break
            QTest.qWait(10)
        budget = win.main_h_splitter.width() - win.MEDIA_MIN_W
        assert win.side_panel.width() <= max(budget, win.SIDE_PANEL_MIN_W) + 2, (
            win.side_panel.width(), budget)

        # 6. Spam đúng một nút trong lúc trượt: bỏ qua (đảo trạng thái liên tục là vô nghĩa),
        #    nhưng bấm sang nút khác thì vẫn nhận vì đó là đổi ý thật.
        win._show_page(0)
        collect_frames()
        win._handle_nav_toggle(0)
        assert win._side_morph_running()
        win._handle_nav_toggle(0)                      # spam đúng nút vừa bấm
        assert win._side_morph_target == 0, "bấm lặp cùng một nút phải bị bỏ qua"
        win._handle_nav_toggle(1)                      # đổi sang nút khác
        assert win._active_page == 1
        collect_frames()
        assert win.side_panel.isVisible()
        assert win.side_panel.width() >= win.SIDE_PANEL_MIN_W
    finally:
        win._fx._teardown()
        win.close()
        win.deleteLater()
        app.processEvents()


def test_resize_veil_blur_snapshot_and_cleanup():
    """ResizeVeil tạo ảnh blur nhẹ (<=72px) không lỗi với mọi nhánh biên và giải phóng ngay khi tắt."""
    from PySide6.QtGui import QColor, QImage, QPixmap
    from src.ui.components.resize_veil import ResizeVeil, make_blurred_pixmap

    _get_app()
    assert make_blurred_pixmap(None) is None
    assert make_blurred_pixmap(QImage()) is None
    assert make_blurred_pixmap(QPixmap()) is None

    img = QImage(640, 360, QImage.Format_RGB32)
    img.fill(QColor(30, 120, 210))
    blurred = make_blurred_pixmap(img, target_width=180)
    assert blurred is not None and not blurred.isNull()
    assert blurred.width() <= 180
    assert abs((blurred.width() / blurred.height()) - (640 / 360)) < 0.15

    for opaque in (False, True):
        veil = ResizeVeil()
        if opaque:
            veil.set_opaque_backdrop(True)
        try:
            veil.resize(480, 360)
            veil.set_snapshot(img)
            assert veil._blurred_pixmap is not None
            veil.fade_in(duration_ms=40)
            if opaque:
                veil.show()
            from PySide6.QtTest import QTest
            QTest.qWait(70)
            assert veil._veil_opacity >= 0.95
            shot = veil.grab()
            assert not shot.isNull()
            if opaque:
                # Viền letterbox trên/dưới phải luôn đen khớp bề mặt video, không chớp trắng ở Light mode
                top_bar = shot.toImage().pixelColor(240, 4)
                assert top_bar.red() < 20 and top_bar.green() < 20 and top_bar.blue() < 20
            done_flag = []
            veil.fade_out(on_finished=lambda: done_flag.append(True), duration_ms=40)
            QTest.qWait(80)
            assert done_flag == [True]
            assert veil._veil_opacity <= 0.05
            assert veil._blurred_pixmap is None
        finally:
            veil.close()


def _wait_until(predicate, timeout_ms: int = 1000) -> bool:
    """Chờ theo điều kiện thay vì qWait cứng: timer Windows có thể trễ ~15ms mỗi nhịp."""
    import time
    deadline = time.perf_counter() + timeout_ms / 1000.0
    while not predicate() and time.perf_counter() < deadline:
        QTest.qWait(5)
    return bool(predicate())


def test_dwm_guard_release_never_drops_before_one_dwm_frame():
    """Nhả nút activity bar: lớp chắn DWM không được gỡ tức thì (lộ 1 frame đen của HWND vừa ẩn)."""
    from PySide6.QtGui import QPixmap
    from src.ui.components.resize_veil import DWM_APPLY_DELAY_MS, DwmSurfaceGuard

    app = _get_app()
    owner = QWidget()
    try:
        owner.resize(320, 180)
        owner.show()
        app.processEvents()
        guard = DwmSurfaceGuard(owner)
        covered = []
        guard.cover_then(QPixmap(32, 18), lambda: covered.append(True))
        _wait_until(lambda: covered == [True], 1000)
        app.processEvents()
        assert covered == [True] and guard.isVisible()

        # Caller xin gỡ ngay (hold=0, fade=0): vẫn phải giữ ít nhất 1 nhịp ghép DWM rồi mới ẩn
        released = []
        guard.hold_and_fade_out(hold_ms=0, fade_ms=0, on_finished=lambda: released.append(True))
        app.processEvents()
        assert guard.isVisible() and released == []
        _wait_until(lambda: released == [True], 1000)
        app.processEvents()
        assert released == [True] and not guard.isVisible()

        # Lớp chắn bám theo owner khi bố cục xê dịch (side panel trượt ra trong lúc chắn)
        guard.cover_then(None, lambda: None)
        owner.resize(260, 150)
        owner.move(owner.pos().x() + 15, owner.pos().y() + 9)
        app.processEvents()
        assert guard.geometry() == QRect(owner.mapToGlobal(owner.rect().topLeft()), owner.size())
        guard.cancel()
        assert not guard.isVisible()

        # Nhánh biên: đóng lớp chắn giữa lúc đang giữ -> ẩn ngay, gỡ event filter, không gọi lại callback cũ
        late = []
        reached = []
        guard.cover_then(None, lambda: reached.append(True))
        _wait_until(lambda: reached == [True], 1000)
        guard.hold_and_fade_out(hold_ms=30, fade_ms=30, on_finished=lambda: late.append(True))
        guard.close()
        owner.resize(300, 170)
        QTest.qWait(DWM_APPLY_DELAY_MS * 5)
        app.processEvents()
        assert late == [] and not guard.isVisible()

        # Owner bị ẩn: cover_then gọi callback ngay, không hiện lớp chắn
        owner.hide()
        direct = []
        guard2 = DwmSurfaceGuard(owner)
        guard2.cover_then(None, lambda: direct.append(True))
        assert direct == [True] and not guard2.isVisible()
    finally:
        owner.close()
        owner.deleteLater()
        app.processEvents()


def test_video_preview_resume_guard_paints_snapshot_not_black(monkeypatch):
    """Bằng chứng video: lúc trả lại QVideoWidget, lớp chắn tô đen kín ~80ms vì fade_out đã xóa ảnh nét
    trước khi _begin_dwm_guarded_resume lấy nó. Lớp chắn phải nhận đúng ảnh nét của khung hình."""
    from PySide6.QtGui import QColor, QImage
    from src.ui.components.resize_veil import DwmSurfaceGuard
    from src.ui.components.video_preview import VideoPreviewWidget

    covers = []
    original = DwmSurfaceGuard.cover_then

    def spy(self, pixmap, on_covered, **kwargs):
        covers.append(pixmap)
        return original(self, pixmap, on_covered, **kwargs)

    monkeypatch.setattr(DwmSurfaceGuard, "cover_then", spy)
    app = _get_app()
    w = VideoPreviewWidget()
    try:
        w.resize(640, 360)
        w.set_has_video(True, "sample.mp4")
        w.show()
        app.processEvents()
        frame = QImage(64, 36, QImage.Format_RGB32)
        frame.fill(QColor(200, 120, 40))
        monkeypatch.setattr(w, "_capture_freeze_snapshot", lambda: frame)

        w.begin_resize_suspend()
        assert _wait_until(lambda: w._stack.currentIndex() == 3)
        w.resize(520, 360)
        app.processEvents()
        w.end_resize_suspend()
        assert _wait_until(lambda: len(covers) >= 2, 2000), "pha resume phải che bằng DwmSurfaceGuard"
        resume_pix = covers[-1]
        assert resume_pix is not None and not resume_pix.isNull()
        assert _wait_until(lambda: not w._resize_suspended, 2000)
        # Kết thúc chuyển cảnh mới giải phóng snapshot
        assert w._freeze_veil._sharp_pixmap is None
    finally:
        w.close()
        w.deleteLater()
        app.processEvents()


def test_resize_veil_fade_out_keep_snapshot_until_callback():
    """fade_out(keep_snapshot=True) giữ ảnh tới lúc callback chạy; mặc định vẫn giải phóng như cũ."""
    from PySide6.QtGui import QColor, QImage
    from src.ui.components.resize_veil import ResizeVeil

    app = _get_app()
    host = QWidget()
    try:
        host.resize(320, 180)
        veil = ResizeVeil(host)
        veil.set_opaque_backdrop(True)
        img = QImage(32, 18, QImage.Format_RGB32)
        img.fill(QColor(10, 200, 90))
        host.show()
        for keep, dur in ((True, 0), (True, 30), (False, 0), (False, 30)):
            veil.set_snapshot(img)
            veil.fade_in(duration_ms=0)
            seen = []
            veil.fade_out(on_finished=lambda: seen.append(veil._sharp_pixmap), duration_ms=dur, keep_snapshot=keep)
            assert _wait_until(lambda: bool(seen), 1000)
            assert (seen[0] is not None) is keep
        veil.snap_hidden()
        assert veil._sharp_pixmap is None and veil._blurred_pixmap is None
    finally:
        host.close()
        host.deleteLater()
        app.processEvents()


def test_video_preview_suspend_fades_guard_instead_of_hard_drop(monkeypatch):
    """Đường tạm dừng (bấm/nhả nút activity bar) phải fade lớp chắn, không gỡ cứng fade_ms=0."""
    from src.ui.components.resize_veil import DWM_APPLY_DELAY_MS, DwmSurfaceGuard
    from src.ui.components.video_preview import VideoPreviewWidget

    calls = []
    original = DwmSurfaceGuard.hold_and_fade_out

    def spy(self, **kwargs):
        calls.append(kwargs)
        return original(self, **kwargs)

    monkeypatch.setattr(DwmSurfaceGuard, "hold_and_fade_out", spy)
    app = _get_app()
    w = VideoPreviewWidget()
    try:
        w.resize(640, 360)
        w.set_has_video(True, "sample.mp4")
        w.show()
        app.processEvents()
        w.begin_resize_suspend()
        _wait_until(lambda: bool(calls), 1000)
        app.processEvents()
        assert w._stack.currentIndex() == 3
        assert calls, "lớp chắn phải được nhả qua hold_and_fade_out"
        assert calls[0]["hold_ms"] >= DWM_APPLY_DELAY_MS
        assert calls[0]["fade_ms"] > 0
        w.end_resize_suspend()
        QTest.qWait(260)
        app.processEvents()
    finally:
        w.close()
        w.deleteLater()
        app.processEvents()


def test_video_preview_resize_suspend_hides_gpu_surface_and_auto_settles():
    """Khi kéo giãn, VideoPreviewWidget tạm ẩn QVideoWidget GPU sang lớp blur tĩnh rồi khôi phục 1 lần."""
    from PySide6.QtTest import QTest
    from src.ui.components.video_preview import VideoPreviewWidget

    app = _get_app()
    w = VideoPreviewWidget()
    try:
        w.resize(640, 360)
        w.set_has_video(True, "sample.mp4")
        w.set_subtitle_text("Phụ đề thử nghiệm")
        w.show()
        app.processEvents()
        assert w._stack.currentIndex() == 1

        # 1. Tạm dừng từ ngoài: DwmSurfaceGuard che trước ~24ms rồi mới ẩn QVideoWidget sang trang blur nội tuyến (3)
        w.begin_resize_suspend()
        assert w._resize_suspended is True
        assert w._dwm_guard is not None and w._dwm_guard.isVisible()
        _wait_until(lambda: w._stack.currentIndex() == 3, 1000)
        app.processEvents()
        assert w._stack.currentIndex() == 3
        assert w._freeze_veil.size() == w.size()
        assert not w._video_widget.updatesEnabled()
        assert not w._sub_overlay.isVisible()
        assert not w._subtitle_label.isVisible()

        # Đổi trạng thái trong lúc đang kéo: hoãn lại, không lật về QVideoWidget giữa chừng
        w.set_subtitle_text("Đổi phụ đề lúc đang kéo")
        w.set_video_blank(True)
        assert w._stack.currentIndex() == 3
        assert not w._subtitle_label.isVisible()

        # Kết thúc kéo: cross-fade mượt rồi trả về đúng trạng thái đích (trang 2 = blank)
        w.end_resize_suspend()
        QTest.qWait(220)
        app.processEvents()
        assert w._resize_suspended is False
        assert w._video_widget.updatesEnabled()
        assert w._freeze_veil._blurred_pixmap is None
        assert w._stack.currentIndex() == 2

        # 2. Kéo trực tiếp VideoPreviewWidget: tự đóng băng rồi qua DwmSurfaceGuard đánh thức QVideoWidget không chớp
        w.set_video_blank(False)
        assert w._stack.currentIndex() == 1
        w.resize(760, 420)
        app.processEvents()
        assert w._resize_suspended is True
        assert w._stack.currentIndex() == 3
        assert w._freeze_veil.size() == w.size()
        assert not w._video_widget.updatesEnabled()

        QTest.qWait(w.AUTO_RESIZE_SETTLE_MS + 320)
        app.processEvents()
        assert w._resize_suspended is False
        assert w._video_widget.updatesEnabled()
        assert not w._dwm_guard.isVisible()
        assert w._stack.currentIndex() == 1
    finally:
        w.close()


def test_resize_veil_controller_reusable_module_api():
    """ResizeVeilController + ResizeVeilStyle + fit_to hoạt động độc lập cho mọi cặp (host, target)."""
    from PySide6.QtCore import QRect
    from PySide6.QtGui import QColor, QImage
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QWidget
    from src.ui.components.resize_veil import ResizeVeilController, ResizeVeilStyle

    app = _get_app()
    host = QWidget()
    host.resize(600, 400)
    target = QWidget(host)
    target.setGeometry(40, 30, 420, 240)
    host.show()
    app.processEvents()

    events: list[str] = []
    img = QImage(320, 180, QImage.Format_RGB32)
    img.fill(QColor(20, 90, 180))

    style = ResizeVeilStyle(fade_in_ms=30, fade_out_ms=30, settle_ms=50)
    ctrl = ResizeVeilController(
        host,
        target,
        capture_fn=lambda: img,
        on_suspend=lambda: events.append("suspend"),
        on_resume=lambda: events.append("resume"),
        style=style,
    )
    try:
        ctrl.trigger()
        assert ctrl.is_active is True
        assert ctrl.veil.geometry() == QRect(40, 30, 420, 240)
        assert events == ["suspend"]

        # Gọi lại trigger khi đang kéo không gọi suspend lặp lại
        ctrl.trigger()
        assert events == ["suspend"]

        QTest.qWait(150)
        app.processEvents()
        assert ctrl.is_active is False
        assert not ctrl.veil.isVisible()
        assert events == ["suspend", "resume"]
    finally:
        ctrl.dispose()
        host.close()


def test_splitter_hold_keeps_veil_locked_until_mouse_release():
    """Nhấn-giữ thanh splitter phải giữ lớp phủ liên tục không chập chờn cho tới khi nhả chuột."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QSplitter, QVBoxLayout, QWidget
    from src.ui.components.resize_veil import ResizeVeilController, ResizeVeilStyle

    app = _get_app()
    host = QWidget()
    host.resize(640, 360)
    lay = QVBoxLayout(host)
    lay.setContentsMargins(0, 0, 0, 0)
    sp = QSplitter(Qt.Horizontal, host)
    sp.setHandleWidth(6)
    left = QWidget(sp)
    right = QWidget(sp)
    sp.addWidget(left)
    sp.addWidget(right)
    sp.setSizes([200, 440])
    lay.addWidget(sp)
    host.show()
    app.processEvents()

    events: list[str] = []
    style = ResizeVeilStyle(fade_in_ms=25, fade_out_ms=30, settle_ms=45)
    ctrl = ResizeVeilController(
        host,
        right,
        on_suspend=lambda: events.append("suspend"),
        on_resume=lambda: events.append("resume"),
        style=style,
    )
    ctrl.attach_splitter(sp)
    try:
        handle = sp.handle(1)
        # Bấm giữ thanh kéo: bật ngay lập tức và giữ nguyên dù đứng yên lâu hơn settle_ms rất nhiều
        QTest.mousePress(handle, Qt.LeftButton)
        app.processEvents()
        assert ctrl.is_held is True
        assert ctrl.is_active is True
        assert ctrl.veil.isVisible()
        assert events == ["suspend"]

        QTest.qWait(180)
        app.processEvents()
        assert ctrl.is_held is True
        assert ctrl.is_active is True
        assert ctrl.veil.isVisible()
        assert events == ["suspend"]

        # Nhả chuột: mới bắt đầu fade-out và trả về trạng thái bình thường
        QTest.mouseRelease(handle, Qt.LeftButton)
        QTest.qWait(120)
        app.processEvents()
        assert ctrl.is_held is False
        assert ctrl.is_active is False
        assert not ctrl.veil.isVisible()
        assert events == ["suspend", "resume"]
    finally:
        ctrl.dispose()
        host.close()


def test_alt_drag_caption_across_tracks_shifts_frozen_words():
    """Alt+kéo/đổi track phải dời mốc Word (frozen dataclass) mà không gán trực tiếp vào field."""
    from types import SimpleNamespace

    from src.core.sequence import Sequence
    from src.core.types import SubtitleBlock, Word

    seq = Sequence("Timeline")
    src = seq.caption_main
    target = seq.add_track("caption")
    seq.set_active_caption_track(src)

    block = SubtitleBlock.from_seconds(
        1.0, 2.0, "Xin chào",
        words=[Word(start=1.2, end=1.5, word="Xin", probability=0.9),
               Word(start=1.6, end=1.9, word="chào")],
        source="sample.wav", words_source="mms",
    )
    src.subtitle_blocks = [block]

    class FakeVM:
        def __init__(self):
            self.blocks = [block]

        def _apply_blocks(self, blocks):
            self.blocks = list(blocks)

    class FakeCanvas:
        def __init__(self):
            self.sequence = seq
            self._other_cap_cache = {}
            self.focused = []

        def _active_caption_track(self):
            return seq.active_caption_track

        def focus_caption_track(self, track):
            self.focused.append(track)
            seq.set_active_caption_track(track)

        def _set_selection(self, clips, blocks):
            self.selection = (list(clips), set(blocks))

        def update(self):
            pass

    canvas = FakeCanvas()
    vm = FakeVM()
    fake_self = SimpleNamespace(
        media_studio=SimpleNamespace(
            timeline_sequence=seq,
            audio_station=SimpleNamespace(timeline_canvas=canvas),
        ),
        script_editor_panel=SimpleNamespace(vm=vm),
    )

    AppWindow._on_blocks_moved_to_track(fake_self, target, [(0, 3000, 4000)], True)

    assert len(target.subtitle_blocks) == 1
    moved = target.subtitle_blocks[0]
    assert [w.word for w in moved.words] == ["Xin", "chào"]
    assert [(w.start, w.end) for w in moved.words] == [(3.2, 3.5), (3.6, 3.9)]
    assert moved.words[0].probability == 0.9
    assert moved.words_source == "mms"
    assert moved.source == "sample.wav"
    # Bản gốc trên track nguồn không bị đổi mốc; chế độ sao chép giữ nguyên VM.
    assert vm.blocks == [block]
    assert [(w.start, w.end) for w in block.words] == [(1.2, 1.5), (1.6, 1.9)]
    assert canvas.focused == [target]


def test_video_preview_fullscreen_preserves_caption_and_style(tmp_path):
    """Phím F bật/tắt toàn màn hình vẫn giữ phụ đề nổi và áp dụng đầy đủ font/màu/nền/vị trí từ Cài đặt."""
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtWidgets import QVBoxLayout
    from src.core.system_settings import SystemSettings, SystemSettingsManager
    from src.ui.components.system_settings_dialog import SystemSettingsDialog
    from src.ui.components.video_preview import VideoPreviewWidget
    from src.ui.main_window import AppWindow

    app = _get_app()
    mgr = SystemSettingsManager()
    orig_path, orig_settings = mgr.config_path, mgr.settings
    try:
        mgr.config_path = str(tmp_path / "sys_cfg.json")
        mgr.settings = SystemSettings()

        # 1. Thiết lập style trong SystemSettingsDialog (tab Giao diện) & lưu
        dlg = SystemSettingsDialog(start_page=0)
        try:
            dlg.cmb_pv_cap_weight.setCurrentIndex(max(0, dlg.cmb_pv_cap_weight.findData("bold")))
            dlg.spin_pv_cap_size.setValue(150)
            dlg.chk_pv_cap_italic.setChecked(True)
            dlg._pv_cap_text_color = "#FFE600"
            dlg._pv_cap_bg_color = "#112233"
            dlg.spin_pv_cap_bg_opacity.setValue(75)
            dlg.spin_pv_cap_bg_radius.setValue(12)
            dlg.chk_pv_cap_outline.setChecked(True)
            dlg.spin_pv_cap_outline_width.setValue(3)
            dlg.cmb_pv_cap_pos.setCurrentIndex(max(0, dlg.cmb_pv_cap_pos.findData("top")))
            dlg.spin_pv_cap_margin.setValue(10)
            dlg._action_save()
        finally:
            dlg.close()
            dlg.deleteLater()
            app.processEvents()

        saved_style = mgr.get_preview_caption_style()
        assert saved_style["font_weight"] == "bold"
        assert saved_style["font_size_pct"] == 150
        assert saved_style["italic"] is True
        assert saved_style["text_color"] == "#FFE600"
        assert saved_style["bg_color"] == "#112233"
        assert saved_style["bg_opacity"] == 75
        assert saved_style["outline_enabled"] is True
        assert saved_style["position"] == "top"

        # 2. Mở preview có video + phụ đề, bấm F bật toàn màn hình: phụ đề vẫn hiện & định vị ở top
        host = QWidget()
        lay = QVBoxLayout(host)
        vp = VideoPreviewWidget(host)
        lay.addWidget(vp)
        vp.set_has_video(True, "lesson.mp4")
        vp.set_subtitle_text("Hello students, let's check Activity 1!")
        vp.set_caption_style(saved_style)
        host.resize(640, 360)
        host.show()
        app.processEvents()
        assert vp._sub_overlay.isVisible()

        win = AppWindow()
        try:
            win.show_workspace()
            win.resize(1100, 720)
            win.show()
            app.processEvents()
            win.media_studio.video_preview.set_has_video(True, "lesson.mp4")
            win.media_studio.video_preview.set_subtitle_text("Phụ đề trong toàn màn hình")
            win.media_studio.video_preview.set_caption_style(saved_style)
            _wait_until(lambda: win.media_studio.video_preview._sub_overlay.isVisible(), 1500)
            assert win.media_studio.video_preview._sub_overlay.isVisible()

            # Gửi phím F qua eventFilter để bật toàn màn hình
            ev_f = QKeyEvent(QEvent.KeyPress, Qt.Key_F, Qt.NoModifier, "f")
            assert win.eventFilter(win, ev_f) is True
            app.processEvents()
            pv = win.media_studio.video_preview
            assert pv._is_fullscreen is True
            assert pv._sub_overlay.isVisible()
            assert bool(pv._sub_overlay.windowFlags() & Qt.WindowStaysOnTopHint)
            assert pv._sub_overlay.parentWidget() is pv
            # Vị trí top: phụ đề nằm ở nửa trên khung hình
            assert pv._sub_overlay.geometry().center().y() < pv.mapToGlobal(pv.rect().center()).y()
            assert pv._sub_overlay._font.italic() is True

            # Tắt hiển thị phụ đề -> ẩn overlay; bật lại -> hiện lại
            off_style = dict(saved_style)
            off_style["enabled"] = False
            pv.set_caption_style(off_style)
            assert not pv._sub_overlay.isVisible()
            pv.set_caption_style(saved_style)
            assert pv._sub_overlay.isVisible()

            # Bấm Esc thoát toàn màn hình -> trở lại nhúng bình thường và vẫn giữ phụ đề
            ev_esc = QKeyEvent(QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier)
            assert win.eventFilter(pv, ev_esc) is True
            app.processEvents()
            assert pv._is_fullscreen is False
            assert pv._sub_overlay.isVisible()
        finally:
            if win.media_studio.video_preview._is_fullscreen:
                win.media_studio.video_preview.toggle_fullscreen()
            win.close()
            win.deleteLater()
            host.close()
            host.deleteLater()
            app.processEvents()
    finally:
        mgr.config_path = orig_path
        mgr.settings = orig_settings


def test_no_blocking_modal_dialogs_covers_all_confirm_dialog_methods():
    """Mọi phương thức modal của ThemedConfirmDialog đều bị chặn tự động trong pytest để không treo chờ click tay."""
    from src.ui.components.themed_confirm_dialog import ThemedConfirmDialog

    for name in ("ask_confirm", "ask_save", "ask_info", "ask_warning", "ask_error", "ask_update"):
        fn = getattr(ThemedConfirmDialog, name)
        assert getattr(fn, "__func__", None) is not None or callable(fn)
        assert fn.__code__.co_name == "_handler", name
