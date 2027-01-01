# -*- coding: utf-8 -*-
"""Kiểm thử hồi quy cho chức năng tạo khối phụ đề mới trên Timeline bằng phím 1 (Mark In) -> phím 3 (Mark Out)."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from src.core.system_settings import DEFAULT_SHORTCUTS
from src.core.types import SubtitleBlock
from src.ui.components.media_studio_panel import MediaStudioPanel
from src.ui.components.system_settings_dialog import SHORTCUT_LABELS
from src.ui.panels.scripteditor.panel import ScriptEditorPanel
from src.ui.theme import APP_QSS
from src.ui.theme_manager import theme


def _get_app() -> QApplication:
    app = QApplication.instance() or QApplication([])
    if not getattr(theme, "_installed", False):
        theme.install(app, APP_QSS)
    return app


def test_caption_mark_shortcuts_registered_without_conflict():
    assert DEFAULT_SHORTCUTS["caption_mark_in"] == "1"
    assert DEFAULT_SHORTCUTS["caption_mark_out"] == "3"
    assert "caption_mark_in" in SHORTCUT_LABELS
    assert "caption_mark_out" in SHORTCUT_LABELS
    # Không trùng với bất kỳ phím tắt mặc định nào khác (chuỗi rỗng = chưa gán, không tính)
    seqs = [v for v in DEFAULT_SHORTCUTS.values() if v]
    assert len(seqs) == len(set(seqs))


def test_caption_mark_in_out_creates_block_and_validates_edges():
    app = _get_app()
    studio = MediaStudioPanel()
    editor = ScriptEditorPanel(media_studio=studio)
    canvas = studio.audio_station.timeline_canvas
    canvas.set_duration(20000)

    try:
        # 1. Bấm 3 trước khi bấm 1 -> báo nhắc, không tạo khối
        msg_no_in = canvas.set_caption_mark_out(3000)
        assert msg_no_in
        assert len(editor.vm.blocks) == 0

        # 2. Bấm 1 tại 2000ms -> di chuyển playhead tới 5500ms -> bấm 3 -> tạo khối #1 [2000, 5500]
        canvas.set_position(2000)
        assert canvas.set_caption_mark_in() == ""
        assert canvas._pending_caption_in == 2000

        # Bấm 3 trùng vị trí -> giữ nguyên điểm đầu để người dùng dời playhead
        assert canvas.set_caption_mark_out(2000)
        assert canvas._pending_caption_in == 2000

        # Bấm 3 khoảng quá ngắn (<50ms) -> giữ nguyên điểm đầu
        assert canvas.set_caption_mark_out(2030)
        assert canvas._pending_caption_in == 2000

        canvas.set_position(5500)
        assert canvas.set_caption_mark_out() == ""
        app.processEvents()

        assert canvas._pending_caption_in is None
        assert len(editor.vm.blocks) == 1
        assert editor.vm.blocks[0].start_ms == 2000
        assert editor.vm.blocks[0].end_ms == 5500
        assert canvas.sub_blocks == [(2000, 5500)]
        assert canvas.selected_blocks == {0}

        # 3. Đánh dấu ngược (phím 1 tại 9000ms, dời lùi về 5500ms chạm mép khối 1, bấm 3) -> tạo khối liền kề [5500, 9000]
        canvas.set_position(9000)
        assert canvas.set_caption_mark_in() == ""
        canvas.set_position(5500)
        assert canvas.set_caption_mark_out() == ""
        app.processEvents()

        assert len(editor.vm.blocks) == 2
        assert [(b.start_ms, b.end_ms) for b in editor.vm.blocks] == [(2000, 5500), (5500, 9000)]
        assert canvas.selected_blocks == {1}

        # 4. Khoảng chồng lên khối hiện có -> từ chối và giữ nguyên điểm đầu
        assert canvas.set_caption_mark_in(4000) == ""
        err_overlap = canvas.set_caption_mark_out(6500)
        assert err_overlap
        assert canvas._pending_caption_in == 4000
        assert len(editor.vm.blocks) == 2

        # 5. Esc (clear_selection) huỷ điểm đầu đang chờ
        canvas.clear_selection()
        assert canvas._pending_caption_in is None

        # 6. Track đang khoá hoặc ẩn -> từ chối
        active_cap = canvas._active_caption_track()
        active_cap.locked = True
        assert canvas.set_caption_mark_in(10000)
        active_cap.locked = False
        active_cap.hidden = True
        assert canvas.set_caption_mark_in(10000)
        active_cap.hidden = False

        # 7. Undo trả lại đúng trạng thái trước khi tạo khối thứ 2
        assert editor.vm.undo(0) == ("block", True)
        app.processEvents()
        assert len(editor.vm.blocks) == 1
        assert (editor.vm.blocks[0].start_ms, editor.vm.blocks[0].end_ms) == (2000, 5500)
    finally:
        editor.close()
        studio.close()
        editor.deleteLater()
        studio.deleteLater()
        app.processEvents()


def test_double_click_caption_requests_edit_on_timeline():
    from PySide6.QtCore import QPoint
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtTest import QTest

    from src.core.sequence import Sequence
    from src.ui.components.visual_timeline import VisualTimelineCanvas

    app = _get_app()
    seq = Sequence("DoubleClick")
    seq.caption_main.subtitle_blocks = [SubtitleBlock.from_seconds(1.0, 3.0, "Xin chào")]
    canvas = VisualTimelineCanvas()
    try:
        canvas.set_sequence(seq)
        canvas.set_subtitle_blocks(seq.caption_main.subtitle_blocks)
        canvas.set_duration(4000)
        canvas.resize(1000, 320)
        canvas.show()
        app.processEvents()

        requested = []
        canvas.caption_text_edit_requested.connect(lambda idx, rect: requested.append((idx, rect)))

        cap_top, cap_bottom = canvas._row(seq.caption_main)
        x = int((2000 - canvas.view_start_ms) / max(1.0, canvas.view_duration_ms) * canvas.width())
        y = int((cap_top + cap_bottom) / 2)
        # Gửi thẳng sự kiện double-click (QTest.mouseDClick để lại trạng thái chuột ảnh hưởng test timing sau).
        ev = QMouseEvent(
            QMouseEvent.MouseButtonDblClick, QPoint(x, y), Qt.LeftButton, Qt.LeftButton, Qt.NoModifier
        )
        app.sendEvent(canvas, ev)
        app.processEvents()

        assert requested and requested[0][0] == 0
        assert requested[0][1].size() == canvas.caption_block_rect(0).size()
    finally:
        canvas.hide()
        canvas.close()
        canvas.deleteLater()
        app.processEvents()
        QTest.qWait(100)
        app.processEvents()


def test_double_click_preview_requests_edit_only_with_subtitle():
    from PySide6.QtCore import QPoint
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtTest import QTest

    from src.ui.components.video_preview import VideoPreviewWidget

    app = _get_app()
    preview = VideoPreviewWidget()
    try:
        preview.resize(640, 360)
        preview.set_subtitle_text("Xin chào")
        preview.show()
        app.processEvents()

        preview_requested = []
        preview.subtitle_double_clicked.connect(lambda rect: preview_requested.append(rect))

        def _dblclick():
            ev = QMouseEvent(
                QMouseEvent.MouseButtonDblClick,
                QPoint(preview.width() // 2, preview.height() // 2),
                Qt.LeftButton, Qt.LeftButton, Qt.NoModifier,
            )
            app.sendEvent(preview, ev)
            app.processEvents()

        _dblclick()
        assert preview_requested and preview_requested[0].width() > 0

        # Không có phụ đề đang hiện thì không mở sửa từ preview.
        preview.set_subtitle_text("")
        preview_requested.clear()
        _dblclick()
        assert preview_requested == []
    finally:
        preview.hide()
        preview.close()
        preview.deleteLater()
        app.processEvents()
        QTest.qWait(100)
        app.processEvents()


def test_inline_caption_editor_enter_commits_esc_cancels():
    from PySide6.QtTest import QTest

    from src.ui.panels.scripteditor.panel import _InlineCaptionEditor

    app = _get_app()
    editor = _InlineCaptionEditor("Chữ cũ")
    events = []
    editor.edit_finished.connect(events.append)
    try:
        editor.show()
        app.processEvents()
        editor.setPlainText("Chữ mới")
        QTest.keyClick(editor, Qt.Key_Return)
        app.processEvents()
        assert events == ["Chữ mới"]
        assert not editor.isVisible()
    finally:
        editor.deleteLater()
        app.processEvents()

    editor2 = _InlineCaptionEditor("Chữ cũ")
    events2 = []
    editor2.edit_finished.connect(events2.append)
    try:
        editor2.show()
        app.processEvents()
        editor2.setPlainText("Bỏ đi")
        QTest.keyClick(editor2, Qt.Key_Escape)
        app.processEvents()
        assert events2 == [None]
        assert not editor2.isVisible()
    finally:
        editor2.deleteLater()
        QTest.qWait(50)
        app.processEvents()


def test_inline_caption_editor_cancels_when_panel_closes():
    app = _get_app()
    studio = MediaStudioPanel()
    editor = ScriptEditorPanel(media_studio=studio)
    canvas = studio.audio_station.timeline_canvas
    canvas.set_duration(4000)
    try:
        editor.load_blocks_direct([SubtitleBlock.from_seconds(1.0, 3.0, "Xin chào")], "Test")
        editor._update_timeline_blocks()
        canvas.set_position(1500)
        app.processEvents()
        editor._on_preview_subtitle_double_clicked(None)
        app.processEvents()
        inline = editor._inline_caption_editor
        assert inline is not None
        editor.close()
        assert editor._inline_caption_editor is None
        assert not inline.isVisible()
        app.processEvents()
        assert editor.vm.blocks[0].text == "Xin chào"
    finally:
        studio.close()
        studio.deleteLater()
        app.processEvents()


def test_inline_caption_edit_auto_syncs_timeline_preview_and_undo():
    from PySide6.QtCore import QRect
    from PySide6.QtTest import QTest

    app = _get_app()
    studio = MediaStudioPanel()
    editor = ScriptEditorPanel(media_studio=studio)
    canvas = studio.audio_station.timeline_canvas
    canvas.set_duration(6000)
    try:
        studio.resize(1000, 600)
        editor.resize(500, 600)
        studio.show()
        editor.show()
        app.processEvents()
        studio.audio_station.show()
        canvas.show()
        app.processEvents()
        blocks = [
            SubtitleBlock.from_seconds(1.0, 3.0, "Xin chào"),
            SubtitleBlock.from_seconds(3.5, 5.0, "Câu hai"),
        ]
        editor.load_blocks_direct(blocks, "Test")
        editor._update_timeline_blocks()
        canvas.set_position(1500)
        app.processEvents()

        # 1. Sửa inline ngay trên caption block timeline (widget con nằm đúng trên block).
        cap_top, cap_bottom = canvas._row(canvas._active_caption_track())
        v_dur = max(1.0, float(canvas.view_duration_ms))
        x1 = int((1000 - canvas.view_start_ms) / v_dur * canvas.width())
        x2 = int((3000 - canvas.view_start_ms) / v_dur * canvas.width())
        local = QRect(x1, int(cap_top) + 2, max(40, x2 - x1), max(20, int(cap_bottom - cap_top) - 4))
        anchor = QRect(canvas.mapToGlobal(local.topLeft()), local.size())
        editor._on_timeline_caption_edit_requested(0, anchor)
        app.processEvents()
        inline = editor._inline_caption_editor
        assert inline is not None and inline.parent() is canvas and inline.isVisible()
        assert inline.geometry().intersects(local.adjusted(-4, -4, 4, 4))
        inline.setPlainText("Xin chào đã sửa")
        QTest.keyClick(inline, Qt.Key_Return)
        app.processEvents()
        assert editor._inline_caption_editor is None
        assert editor.vm.blocks[0].text == "Xin chào đã sửa"
        assert editor.virtual_list._blocks[0].text == "Xin chào đã sửa"
        assert canvas.sub_texts[0] == "Xin chào đã sửa"
        assert studio.video_preview._current_text == "Xin chào đã sửa"

        # Undo trả lại chữ cũ và đồng bộ lại timeline.
        editor.vm.undo(0)
        app.processEvents()
        assert editor.vm.blocks[0].text == "Xin chào"
        assert canvas.sub_texts[0] == "Xin chào"

        # 2. Sửa inline ngay trên phụ đề preview (cửa sổ tool nhỏ, không phải hộp thoại).
        preview_anchor = studio.video_preview.subtitle_anchor_rect()
        editor._on_preview_subtitle_double_clicked(preview_anchor)
        app.processEvents()
        inline2 = editor._inline_caption_editor
        assert inline2 is not None and inline2.isWindow() and inline2.isVisible()
        assert inline2.windowFlags() & Qt.Tool
        # Ô sửa thế chỗ phụ đề đang hiện (cùng khung, chênh vài px cho con trỏ), phụ đề gốc tạm ẩn
        assert abs(inline2.width() - preview_anchor.width()) <= 6
        assert abs(inline2.height() - preview_anchor.height()) <= 3
        assert abs(inline2.geometry().center().x() - preview_anchor.center().x()) <= 3
        assert abs(inline2.geometry().bottom() - preview_anchor.bottom()) <= 3
        assert not studio.video_preview._subtitle_label.isVisible()
        assert not studio.video_preview._sub_overlay.isVisible()
        inline2.setPlainText("Xin chào từ preview")
        QTest.keyClick(inline2, Qt.Key_Return)
        app.processEvents()
        assert editor._inline_caption_editor is None
        assert editor.vm.blocks[0].text == "Xin chào từ preview"
        assert canvas.sub_texts[0] == "Xin chào từ preview"
        assert studio.video_preview._current_text == "Xin chào từ preview"
        assert studio.video_preview._subtitle_label.isVisible()   # sửa xong phụ đề hiện lại
    finally:
        if editor._inline_caption_editor is not None:
            editor._inline_caption_editor.cancel()
        editor.close()
        studio.close()
        editor.deleteLater()
        studio.deleteLater()
        app.processEvents()


def test_inline_editor_wears_caption_block_shape_and_follows_view():
    """Ô sửa phải trùng khít khối phụ đề (không phải hộp to đè lên), bám theo khi zoom và chỉ nới khi khối quá hẹp."""
    from src.ui.components.visual_timeline import VisualTimelineCanvas
    from src.ui.panels.scripteditor.panel import _InlineCaptionEditor

    app = _get_app()
    canvas = VisualTimelineCanvas()
    editors = []

    def edit(idx, text):
        ed = _InlineCaptionEditor(text, canvas)
        editors.append(ed)
        ed.attach_to_block(canvas, idx)
        ed.show()
        return ed

    try:
        canvas.resize(1000, 320)
        canvas.set_duration(10_000)
        texts = ["Câu dài vừa khung", "Hẹp", "Khối hẹp có nhiều chữ nằm sát mép phải của timeline"]
        spans = [(1000, 4000), (5000, 5300), (9700, 10_000)]
        canvas.set_subtitle_blocks([(s, e, t) for (s, e), t in zip(spans, texts)])
        canvas.show()
        app.processEvents()

        # Khối đủ rộng: trùng khít từng pixel; gõ thêm chữ không làm ô phình ra
        wide = edit(0, texts[0])
        assert wide.geometry() == canvas.caption_block_rect(0)
        wide.setPlainText("Rất nhiều chữ " * 20)
        assert wide.geometry() == canvas.caption_block_rect(0)

        # Zoom khi đang sửa: ô đi theo khối
        before = wide.geometry()
        canvas.set_zoom(2.0, 0.0)
        canvas.repaint()
        app.processEvents()
        rect = canvas.caption_block_rect(0)
        assert rect != before
        assert wide.geometry() == rect.intersected(canvas.rect())
        canvas.set_zoom(1.0)
        wide.cancel()

        # Xuống dòng: cao thêm vừa đủ, vẫn neo mép trên của khối
        multi = edit(0, "Một")
        multi.setPlainText("Một\nHai\nBa")
        assert multi.y() == canvas.caption_block_rect(0).y() and multi.height() > canvas.caption_block_rect(0).height()
        multi.cancel()

        # Khối hẹp: nới theo chữ nhưng có trần và không tràn khỏi canvas
        narrow = edit(2, texts[2])
        assert canvas.caption_block_rect(2).width() < narrow.width() <= narrow.BLOCK_MAX_GROW_W
        assert narrow.geometry().right() < canvas.width()
        assert narrow.height() == canvas.caption_block_rect(2).height()

        # Khối biến mất giữa lúc sửa: không lỗi, giữ nguyên vị trí
        kept = narrow.geometry()
        canvas.set_subtitle_blocks([])
        assert canvas.caption_block_rect(2).isEmpty()
        canvas.repaint()
        app.processEvents()
        assert narrow.geometry() == kept
    finally:
        for ed in editors:
            ed.cancel()
            ed.deleteLater()
        canvas.close()
        canvas.deleteLater()
        app.processEvents()


def test_subtitle_edit_box_matches_floating_subtitle_and_grows_with_text():
    """Khung ô sửa trên trang video trùng phụ đề nổi; co giãn theo chữ nhưng giữ tâm, mép đáy và không vượt vùng hình."""
    from src.ui.components.video_preview import VideoPreviewWidget

    app = _get_app()
    preview = VideoPreviewWidget()
    try:
        preview.resize(900, 600)
        preview.show()
        preview._stack.setCurrentIndex(1)
        for text in ("Là 3456", "Dòng một\nDòng hai dài hơn"):
            preview.set_subtitle_text(text)
            app.processEvents()
            shown = preview._sub_overlay.geometry()
            box = preview.subtitle_edit_box(text)[0]
            assert abs(box.width() - shown.width()) <= 4 and abs(box.height() - shown.height()) <= 2
            assert abs(box.center().x() - shown.center().x()) <= 2 and abs(box.bottom() - shown.bottom()) <= 2

        small = preview.subtitle_edit_box("Ngắn")[0]
        long = preview.subtitle_edit_box("rất nhiều chữ " * 40)[0]
        assert small.width() < long.width() <= preview.width() * 0.8
        assert long.height() > small.height() and abs(long.bottom() - small.bottom()) <= 1
        assert preview.subtitle_edit_box("")[0].width() > 24          # xoá hết chữ vẫn còn chỗ gõ
        assert preview.subtitle_edit_box("a\n")[0].height() > small.height()  # Shift+Enter thấy ngay dòng mới

        preview.set_subtitle_editing(True)
        preview.set_subtitle_text("Câu kế tiếp khi đang phát")
        assert not preview._sub_overlay.isVisible()
        preview.set_subtitle_editing(False)
        assert preview._sub_overlay.isVisible()
    finally:
        preview.close()
        preview.deleteLater()
        app.processEvents()


def test_ensure_caption_duration_respects_media_clips():
    """Không kéo dài thêm +1000ms hoặc nhảy lên 60s khi timeline đã có clip media."""
    app = _get_app()
    studio = MediaStudioPanel()
    canvas = studio.audio_station.timeline_canvas
    try:
        # 1. Đã có clip media dài 25s; phụ đề kết thúc tại 24.5s (trong 1s cuối) -> giữ nguyên 25000ms
        seq = canvas.sequence
        seq.audio_main.clips = [{"path": "clip.mp4", "start_ms": 0, "end_ms": 25000}]
        canvas.set_duration(25000)
        blocks_inside = [SubtitleBlock("00:00:22,000", "00:00:24,500", "Cuoi clip")]
        canvas.ensure_caption_duration(blocks_inside, keep_view=True)
        assert canvas.duration_ms == 25000

        # 2. Phụ đề nạp ngoài dài hơn clip (28s > 25s) -> chỉ mở vừa khít 28000ms, không cộng đệm +1000ms hay kéo lên 60s
        blocks_over = [SubtitleBlock("00:00:24,000", "00:00:28,000", "Dai hon clip")]
        canvas.ensure_caption_duration(blocks_over, keep_view=True)
        assert canvas.duration_ms == 28000

        # 3. Timeline chưa có clip media nào (chỉ biên tập SRT thuần) -> bảo đảm tối thiểu 60s và đệm +1000ms
        seq.audio_main.clips = []
        seq.video_main.clips = []
        canvas.set_duration(1000)
        canvas.ensure_caption_duration([SubtitleBlock("00:01:05,000", "00:01:08,000", "SRT only")], keep_view=False)
        assert canvas.duration_ms == 69000
    finally:
        studio.close()
        studio.deleteLater()
        app.processEvents()


def test_split_block_at_time_never_duplicates_words():
    """Cắt khối tại playhead không bao giờ lặp từ (khối 1 từ, CJK không dấu cách, hoặc words cũ không khớp text)."""
    from src.core.types import Word
    from src.services.subtitle_document_service import SubtitleDocumentService

    # 1. Khối chỉ có 1 từ: từ chối tách chứ không nhân đôi lặp chữ
    one_word = [SubtitleBlock("00:00:01,000", "00:00:03,000", "Plugin.")]
    res1, idx1 = SubtitleDocumentService.split_block_at_time(one_word, 2000)
    assert idx1 == -1
    assert len(res1) == 1 and res1[0].text == "Plugin."
    assert SubtitleDocumentService.preview_split_at_time(one_word, 2000) is None

    # 2. Câu CJK không khoảng trắng: tách đôi đúng theo ký tự, không lặp cả câu
    cjk = [SubtitleBlock("00:00:01,000", "00:00:03,000", "今天的状态非常好。")]
    res2, idx2 = SubtitleDocumentService.split_block_at_time(cjk, 2000)
    assert idx2 == 1 and len(res2) == 2
    assert res2[0].text + res2[1].text == "今天的状态非常好。"

    # 3. target.words bị lệch số từ / chứa từ lặp cũ nhưng target.text đã sửa chuẩn
    stale_words = [SubtitleBlock(
        "00:00:00,000", "00:00:03,000",
        "Sáng nay mình ngồi làm việc",
        words=[
            Word(0.0, 0.4, "Sáng"), Word(0.4, 0.8, "nay"),
            Word(0.8, 1.2, "tôi"), Word(1.2, 1.6, "tôi"),
            Word(1.6, 2.0, "ngồi"), Word(2.0, 2.5, "làm"), Word(2.5, 3.0, "việc"),
        ],
    )]
    res3, idx3 = SubtitleDocumentService.split_block_at_time(stale_words, 1500)
    assert idx3 == 1 and len(res3) == 2
    joined3 = f"{res3[0].text} {res3[1].text}".lower()
    assert joined3 == "sáng nay mình ngồi làm việc"
    assert "tôi" not in joined3

    # 4. Số lượng từ khớp nhưng nội dung chữ đã đổi khác words cũ -> phải giữ chữ của target.text
    edited = [SubtitleBlock(
        "00:00:00,000", "00:00:02,000",
        "Xin chào các bạn",
        words=[Word(0.0, 0.5, "Alo"), Word(0.5, 1.0, "chào"), Word(1.0, 1.5, "mọi"), Word(1.5, 2.0, "người")],
    )]
    res4, idx4 = SubtitleDocumentService.split_block_at_time(edited, 1000)
    assert idx4 == 1
    assert res4[0].text == "Xin chào" and res4[1].text == "Các bạn"
    assert [w.word for w in res4[0].words] == ["Xin", "chào"]
    assert [w.word for w in res4[1].words] == ["Các", "bạn"]

    # 5. Nhánh biên: rỗng, text trắng, khối khoá/tắt, cắt quá sát mép (< 80ms)
    assert SubtitleDocumentService.split_block_at_time([], 1000) == ([], -1)
    blank = [SubtitleBlock("00:00:00,000", "00:00:02,000", "   ")]
    assert SubtitleDocumentService.split_block_at_time(blank, 1000)[1] == -1
    locked_blk = [SubtitleBlock("00:00:00,000", "00:00:02,000", "Hai từ", locked=True)]
    assert SubtitleDocumentService.split_block_at_time(locked_blk, 1000)[1] == -1
    assert SubtitleDocumentService.split_block_at_time(edited, 40)[1] == -1


def test_narrow_caption_block_always_renders_cut_preview_divider():
    """Khối hẹp (<24px), chữ bị elide '…', CJK hoặc đang chọn/hover khối khác vẫn phải hiện playhead ảo chia chữ."""
    from PySide6.QtGui import QFontMetrics, QImage
    from src.ui.components.visual_timeline import VisualTimelineCanvas

    app = _get_app()
    canvas = VisualTimelineCanvas()
    try:
        canvas.resize(1000, 220)
        canvas.set_duration(20000)
        # Block 0: rất hẹp (~14px tại 1000px / 20s -> 280ms); Block 1: bị elide (~48px -> 960ms); Block 2: CJK
        canvas.set_subtitle_blocks([
            (1000, 1280, "Một hai ba bốn"),
            (2000, 2960, "Câu dài bị cắt đuôi elide trên timeline"),
            (4000, 5200, "今天的状态非常好。"),
        ])
        fm = QFontMetrics(canvas._font_cap)

        # 1. Khối rất hẹp (14px < 24px): vẫn tính được div_x nằm trong khối và tăng dần theo từ
        canvas.set_cut_preview(("Một", "hai ba bốn", 1140))
        dx1 = canvas._cut_preview_divider_x(50.0, 64.0, "Một hai ba bốn", None, fm)
        canvas.set_cut_preview(("Một hai ba", "bốn", 1200))
        dx3 = canvas._cut_preview_divider_x(50.0, 64.0, "Một hai ba bốn", None, fm)
        assert dx1 is not None and dx3 is not None
        assert 50.0 < dx1 < dx3 < 64.0

        # 2. Khối bị elide '…': từ nằm sau chỗ elide vẫn cho div_x hợp lệ bên trong khối
        long_txt = "Câu dài bị cắt đuôi elide trên timeline"
        elided = fm.elidedText(long_txt, Qt.ElideRight, 38)
        canvas.set_cut_preview(("Câu dài bị cắt đuôi elide", "trên timeline", 2700))
        dx_elided = canvas._cut_preview_divider_x(100.0, 148.0, long_txt, elided, fm)
        assert dx_elided is not None and 100.0 < dx_elided < 148.0

        # 3. CJK không khoảng trắng: vẫn tính được div_x
        canvas.set_cut_preview(("今天的", "状态非常好。", 4600))
        dx_cjk = canvas._cut_preview_divider_x(200.0, 260.0, "今天的状态非常好。", "今天的状态非常好。", fm)
        assert dx_cjk is not None and 200.0 < dx_cjk < 260.0

        # 4. Vẽ thật lên ảnh ngay cả khi đang chọn khối khác (selected_blocks={1}) và hover khối khác (2)
        canvas.selected_blocks = {1}
        canvas.hovered_block_idx = 2
        canvas.set_cut_preview(("Một hai", "ba bốn", 1140))
        canvas.set_position(1140)
        img = QImage(canvas.size(), QImage.Format_ARGB32)
        canvas.render(img)

        cap_top, cap_bottom = canvas._row(canvas._active_caption_track())
        mid_y = int((cap_top + cap_bottom) * 0.5)
        x1 = int((1000 / 20000.0) * 1000)
        x2 = int((1280 / 20000.0) * 1000)
        warn_rgb = canvas._cut_preview_pen.color().rgb()
        found_divider_px = any(
            img.pixelColor(px, mid_y).rgb() == warn_rgb
            for px in range(max(0, x1), min(canvas.width(), x2 + 2))
        )
        assert found_divider_px is True
    finally:
        canvas.close()
        canvas.deleteLater()
        app.processEvents()


def test_snapped_caption_transition_keeps_baseline_and_single_line_wrapping():
    """Chuyển giao giữa các caption snap nhau không được ép ngắt dòng sai hay làm nhảy trục dọc trên preview."""
    from src.ui.components.media_studio_panel import MediaStudioPanel
    from src.ui.components.video_preview import VideoPreviewWidget

    app = _get_app()
    vp = VideoPreviewWidget()
    studio = MediaStudioPanel()
    try:
        vp.resize(800, 450)
        vp.show()
        app.processEvents()

        # 1. Trạng thái không có video / âm thanh (_subtitle_label): câu 1 dòng dài vừa khung không bị bẻ thành 2 dòng
        rects_nonvideo = []
        for t in ("Hi", "Đây là một câu phụ đề dài hơn khá nhiều", "Ngắn"):
            vp.set_subtitle_text(t)
            app.processEvents()
            assert vp._subtitle_label.isVisible()
            rects_nonvideo.append(vp._subtitle_label.geometry())

        assert rects_nonvideo[1].width() > rects_nonvideo[0].width()
        assert rects_nonvideo[0].y() == rects_nonvideo[1].y() == rects_nonvideo[2].y()
        assert rects_nonvideo[0].height() == rects_nonvideo[1].height() == rects_nonvideo[2].height()

        vp.set_subtitle_text("Dòng một\nDòng hai")
        app.processEvents()
        two_line = vp._subtitle_label.geometry()
        assert abs(two_line.bottom() - rects_nonvideo[0].bottom()) <= 1

        # 2. Trạng thái video GPU (_SubtitleOverlay) qua MediaStudioPanel với các caption snap sát nhau
        studio.resize(800, 450)
        studio.video_preview.set_has_video(True, "snap_demo.mp4")
        studio.show()
        studio.set_subtitle_blocks([
            (0, 1000, "Hi"),
            (1000, 2000, "Đây là một câu phụ đề dài hơn khá nhiều"),
            (2000, 3000, "Ngắn"),
        ])
        app.processEvents()

        video_rects = []
        for ms, expected in (
            (500, "Hi"),
            (999, "Hi"),
            (1000, "Đây là một câu phụ đề dài hơn khá nhiều"),
            (1999, "Đây là một câu phụ đề dài hơn khá nhiều"),
            (2000, "Ngắn"),
        ):
            studio.seek(ms)
            app.processEvents()
            assert studio.video_preview._current_text == expected
            assert studio.video_preview._sub_overlay.isVisible()
            video_rects.append(studio.video_preview._sub_overlay.geometry())

        assert all(r.y() == video_rects[0].y() and r.height() == video_rects[0].height() for r in video_rects)
    finally:
        vp.close()
        vp.deleteLater()
        studio.close()
        studio.deleteLater()
        app.processEvents()


