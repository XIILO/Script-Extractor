# -*- coding: utf-8 -*-
"""Kiểm thử thư mục xuất theo dự án + lịch sử xuất (exports/ + export_history.json) và hộp thoại lịch sử."""
import os

from src.services import export_service as X

_QT_APP = None


def _get_app():
    global _QT_APP
    if _QT_APP is None:
        from PySide6.QtWidgets import QApplication
        _QT_APP = QApplication.instance() or QApplication([])
    return _QT_APP


def _fake_project(tmp_path, name="Du an thu"):
    folder = tmp_path / name
    folder.mkdir()
    project = folder / f"{name}.sesproj"
    project.write_text("{}", encoding="utf-8")
    return str(project), folder


def test_export_dirs_live_inside_project_folder(tmp_path):
    """Mọi bản xuất nằm trong <thư mục dự án>/exports, chia theo loại."""
    project, folder = _fake_project(tmp_path)
    for kind, sub in ((X.KIND_VIDEO, "video"), (X.KIND_AUDIO, "audio"), (X.KIND_SUBTITLE, "subtitles")):
        path = X.export_dir(project, kind)
        assert path == os.path.join(str(folder), "exports", sub)
        assert os.path.isdir(path)
    assert X.export_dir(None, X.KIND_VIDEO) is None  # dự án chưa lưu: không bịa thư mục


def test_unique_target_never_overwrites(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    first = X.unique_target(str(out), "ban xuat", ".srt")
    assert first.endswith("ban xuat.srt")
    open(first, "w", encoding="utf-8").close()
    second = X.unique_target(str(out), "ban xuat", ".srt")
    assert second.endswith("ban xuat (2).srt")
    open(second, "w", encoding="utf-8").close()
    assert X.unique_target(str(out), "ban xuat", ".srt").endswith("ban xuat (3).srt")


def test_record_and_load_history_marks_missing_and_scans_new_files(tmp_path):
    project, _folder = _fake_project(tmp_path)
    video_dir = X.export_dir(project, X.KIND_VIDEO)
    video = os.path.join(video_dir, "cat_01.mp4")
    with open(video, "wb") as f:
        f.write(b"x" * 2048)
    sub_dir = X.export_dir(project, X.KIND_SUBTITLE)
    sub = os.path.join(sub_dir, "phu_de.srt")
    with open(sub, "w", encoding="utf-8") as f:
        f.write("1\n00:00:01,000 --> 00:00:02,000\nXin chào\n")

    assert X.record_export(project, video, kind=X.KIND_VIDEO, mode="Video + Audio (Stream Copy)")
    assert X.record_export(project, sub, kind=X.KIND_SUBTITLE, mode="Phụ đề SRT")

    entries = X.load_history(project)
    assert [e["name"] for e in entries][:2] == ["phu_de.srt", "cat_01.mp4"]
    assert all(e["exists"] for e in entries)

    # Tệp bị xoá: vẫn giữ trong lịch sử nhưng đánh dấu thiếu tệp
    os.remove(video)
    by_name = {e["name"]: e for e in X.load_history(project)}
    assert by_name["cat_01.mp4"]["exists"] is False

    # Tệp có trong thư mục xuất nhưng chưa có trong chỉ mục: tự bổ sung
    manual = os.path.join(video_dir, "manual_copy.mp4")
    with open(manual, "wb") as f:
        f.write(b"y")
    names = [e["name"] for e in X.load_history(project)]
    assert "manual_copy.mp4" in names

    # Ghi atomic: không để lại tệp .tmp cạnh chỉ mục
    root = os.path.dirname(X.history_path(project))
    assert not [n for n in os.listdir(root) if n.endswith(".tmp")]


def test_history_json_is_utf8_and_atomic(tmp_path):
    project, _folder = _fake_project(tmp_path)
    audio_dir = X.export_dir(project, X.KIND_AUDIO)
    path = os.path.join(audio_dir, "tiếng Việt có dấu.wav")
    with open(path, "wb") as f:
        f.write(b"0")
    assert X.record_export(project, path, kind="âm thanh")

    with open(X.history_path(project), encoding="utf-8") as f:
        text = f.read()
    assert "tiếng Việt có dấu.wav" in text
    entry = X.load_history(project)[0]
    assert entry["kind"] == X.KIND_AUDIO
    assert entry["size"] == 1


def test_summary_and_size_format():
    entries = [
        {"kind": "video", "size": 1024, "exists": True},
        {"kind": "subtitles", "size": 0, "exists": False},
        {"kind": "audio", "size": 0, "exists": True},
    ]
    stats = X.summary(entries)
    assert stats["total"] == 3
    assert stats["missing"] == 1
    assert stats["counts"][X.KIND_VIDEO] == 1
    assert X.format_size(1024) == "1.0 KB"


def test_export_history_panel_lists_exports(tmp_path):
    """Panel hiển thị trong side panel (không phải hộp thoại rời) và liệt kê đủ bản xuất."""
    app = _get_app()
    from src.ui.panels.export_history_panel import ExportHistoryPanel

    project, _folder = _fake_project(tmp_path)
    video_dir = X.export_dir(project, X.KIND_VIDEO)
    path = os.path.join(video_dir, "ban_xuat.mp4")
    with open(path, "wb") as f:
        f.write(b"x" * 512)
    X.record_export(project, path, kind=X.KIND_VIDEO, mode="Video + Audio (Stream Copy)")

    panel = ExportHistoryPanel()
    try:
        panel.set_project(project)
        assert panel.tree.topLevelItemCount() == 1
        row = panel.tree.topLevelItem(0)
        assert row.text(0) == "ban_xuat.mp4"
        assert "Video" in row.toolTip(0)
        assert "1 bản xuất" in panel.lbl_summary.text()
        # Bảng tràn viền theo chuẩn tab Media: 3 cột, header chữ HOA, không còn dòng path ở chân thẻ
        from PySide6.QtWidgets import QLabel
        assert panel.tree.columnCount() == 3
        assert [panel.tree.headerItem().text(i) for i in range(3)] == ["TỆP", "DUNG LƯỢNG", "XUẤT LÚC"]
        assert row.text(1) and row.text(2)
        assert not any("Thư mục:" in lab.text() for lab in panel.findChildren(QLabel))
        # Trang không còn khung card: bảng sát mép, toolbar nằm ngay trên bảng
        assert panel.layout().contentsMargins().left() == 0
        assert panel.toolbar_frame.property("class") == "studio-toolbar"
        assert panel.btn_open_file.isEnabled()
        panel.show()
        app.processEvents()
        assert not panel.grab().isNull()
    finally:
        panel.close()


def test_export_history_panel_marks_missing_file(tmp_path):
    app = _get_app()
    from src.ui.panels.export_history_panel import ExportHistoryPanel

    project, _folder = _fake_project(tmp_path)
    audio_dir = X.export_dir(project, X.KIND_AUDIO)
    path = os.path.join(audio_dir, "da_xoa.wav")
    with open(path, "wb") as f:
        f.write(b"0")
    X.record_export(project, path, kind=X.KIND_AUDIO, mode="Audio WAV 48kHz")
    os.remove(path)

    panel = ExportHistoryPanel()
    try:
        panel.set_project(project)
        row = panel.tree.topLevelItem(0)
        assert "(thiếu tệp)" in row.text(0)
        assert not panel.btn_open_file.isEnabled()
        assert "1 tệp đã mất" in panel.lbl_summary.text()
        app.processEvents()
    finally:
        panel.close()


def test_export_history_panel_handles_unicode_and_spaces_in_path(tmp_path):
    """Đường dẫn có dấu tiếng Việt + khoảng trắng: panel vẫn đọc đúng lịch sử và không ghi đè tệp."""
    app = _get_app()
    from src.ui.panels.export_history_panel import ExportHistoryPanel

    project, _folder = _fake_project(tmp_path, name="Dự án thử nghiệm (bản 2)")
    video_dir = X.export_dir(project, X.KIND_VIDEO)
    path = os.path.join(video_dir, "bản xuất cuối.mp4")
    with open(path, "wb") as f:
        f.write(b"x" * 256)
    X.record_export(project, path, kind=X.KIND_VIDEO, mode="Video")

    panel = ExportHistoryPanel()
    try:
        panel.set_project(project)
        assert panel.tree.topLevelItemCount() == 1
        row = panel.tree.topLevelItem(0)
        assert row.text(0) == "bản xuất cuối.mp4"
        assert row.text(1)  # cột dung lượng
        assert "bản xuất cuối.mp4" in row.toolTip(0)
        app.processEvents()
        assert not panel.grab().isNull()
        # Chỉ đọc: không sinh thêm tệp lạ trong thư mục xuất
        assert sorted(os.listdir(video_dir)) == ["bản xuất cuối.mp4"]
    finally:
        panel.close()


def test_panel_tables_share_the_same_horizontal_inset():
    """Media Pool và Lịch sử xuất dùng chung mốc ngang: cùng token indentation, header cùng lề trái."""
    _get_app()
    from src.ui import design_tokens as T
    from src.ui.panels.export_history_panel import ExportHistoryPanel
    from src.ui.theme import APP_QSS

    assert T.TABLE_ROW_INDENT == 8

    panel = ExportHistoryPanel()
    try:
        assert panel.tree.indentation() == T.TABLE_ROW_INDENT
    finally:
        panel.close()

    def rule_body(selector: str) -> str:
        parts = APP_QSS.split(selector, 1)
        assert len(parts) == 2, f"Thiếu rule {selector}"
        # Kết thúc khối là "}" đứng đầu dòng (@{token} bên trong cũng có dấu })
        return parts[1].split("\n}", 1)[0]

    # Header 2 bảng phải cùng một lề trái (12px = indentation 8 + padding item 4)
    for selector in (
        "QTreeWidget#mediaPoolTree QHeaderView::section",
        "QTreeWidget#exportHistoryTree QHeaderView::section",
    ):
        body = rule_body(selector)
        assert "padding: 5px 8px 5px 12px;" in body, body

    # Bảng phẳng (rootIsDecorated=False) không được Qt cộng indentation -> bù 8px ở item
    history_item = rule_body("QTreeWidget#exportHistoryTree::item {")
    assert "padding: 2px 4px 2px 8px;" in history_item, history_item

    # Bảng có nhánh: indentation 8 + padding trái 5 -> icon cùng mốc ~16px như bảng Lịch sử
    media_item = rule_body("QTreeWidget#mediaPoolTree::item {")
    assert "padding: 2px 4px 2px 5px;" in media_item, media_item


def test_export_history_is_a_workspace_page_not_a_dialog(tmp_path):
    """Lịch sử xuất là 1 trang trong panel bên; nút ở chân thanh bên thay chỗ nút đổi theme."""
    app = _get_app()
    from src.ui.components.app_shell import SidebarNav
    from src.ui.main_window import AppWindow

    win = AppWindow()
    win.resize(1280, 800)
    win.show()
    try:
        assert len(SidebarNav.PAGES) == 5
        assert win.side_stack.count() == 5
        # Nút đổi giao diện sáng/tối đã rời thanh bên (chỉ còn trong Cài đặt > Giao diện)
        assert not hasattr(win.sidebar_nav, "btn_theme")
        assert not hasattr(win.sidebar_nav, "theme_toggle_requested")
        # Nút lịch sử xuất nằm đúng chỗ đó và mở đúng trang
        assert hasattr(win.sidebar_nav, "btn_history")
        win.show_workspace()
        win._fx.flush()
        win.sidebar_nav.btn_history.click()
        win._fx.flush()
        app.processEvents()
        assert win.side_stack.currentIndex() == SidebarNav.HISTORY_PAGE
        assert win.export_history_panel.isVisible()
        assert win.export_history_panel._project_path == win.project_path
        assert win.sidebar_nav.btn_history.property("active") is True

        # Toolbar phải nằm ở tầng 2 của header (giống tab Media) để chỉ còn MỘT đường kẻ dưới cùng
        page = win.side_stack.widget(SidebarNav.HISTORY_PAGE)
        toolbar = win.export_history_panel.toolbar_frame
        assert toolbar.parent() is page.header
        assert page.header.isAncestorOf(toolbar)
        assert not win.export_history_panel.isAncestorOf(toolbar)
    finally:
        win.close()


def test_script_save_as_defaults_into_project_exports(tmp_path, monkeypatch):
    """'Lưu kịch bản thành tệp mới' mặc định vào <dự án>/exports/subtitles, không đè tệp cũ."""
    app = _get_app()
    from src.core.types import SubtitleBlock
    from src.ui.main_window import AppWindow
    import src.ui.components.script_export_dialog as script_export_module

    project, _folder = _fake_project(tmp_path)
    win = AppWindow()
    captured = {}
    try:
        win.project_path = project
        panel = win.script_editor_panel
        panel.load_blocks_direct([
            SubtitleBlock(start="00:00:01,000", end="00:00:03,000", text="Xin chào"),
        ], "Test")

        class _FakeDialog:
            def __init__(self, default_path="", is_multi_clip=False, clip_count=1, parent=None):
                captured["default_path"] = default_path

        monkeypatch.setattr(script_export_module, "ScriptExportDialog", _FakeDialog)
        monkeypatch.setattr(panel.inline_card, "present", lambda dlg, **kw: captured.setdefault("dialog", dlg))

        panel._save_as_file()
        app.processEvents()

        path = captured.get("default_path", "")
        assert path, "Không có đường dẫn mặc định"
        assert os.path.normcase(os.path.dirname(path)) == os.path.normcase(
            X.export_dir(project, X.KIND_SUBTITLE))
        assert path.endswith(".srt")
        assert "dialog" in captured
    finally:
        win.close()


def test_script_export_writes_inside_exports_and_records_history(tmp_path):
    app = _get_app()
    from src.core.types import SubtitleBlock
    from src.ui.main_window import AppWindow

    project, _folder = _fake_project(tmp_path)
    win = AppWindow()
    try:
        win.project_path = project
        panel = win.script_editor_panel
        panel.load_blocks_direct([
            SubtitleBlock(start="00:00:01,000", end="00:00:03,000", text="Xin chào"),
            SubtitleBlock(start="00:00:04,000", end="00:00:06,000", text="Tạm biệt"),
        ], "Test")

        target = X.unique_target(X.export_dir(project, X.KIND_SUBTITLE), "kich_ban", ".srt")
        panel._apply_export("export", "srt", target, False)
        app.processEvents()

        assert os.path.isfile(target)
        entries = X.load_history(project)
        assert entries and entries[0]["name"] == os.path.basename(target)
        assert entries[0]["kind"] == X.KIND_SUBTITLE
        assert "Xin chào" in open(target, encoding="utf-8").read()
    finally:
        win.close()
