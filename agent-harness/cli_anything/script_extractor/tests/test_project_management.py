# -*- coding: utf-8 -*-
"""Kiểm thử đổi tên và xóa dự án tại giao diện chính (WelcomeDashboard + project_service)."""
import os
from PySide6.QtWidgets import QApplication

from src.services import project_service
from src.core.sequence import Sequence
from src.ui.components.inline_card import NameForm
from src.ui.components.welcome_dashboard import WelcomeDashboard


def test_rename_managed_and_standalone_project(tmp_path, monkeypatch):
    root = tmp_path / "StudioProjects"
    root.mkdir()
    monkeypatch.setattr(project_service, "projects_root", lambda: str(root))

    saved_recents = []

    class DummySettings:
        def __init__(self):
            self.recent_projects = []

    class DummyManager:
        _inst = None

        def __init__(self):
            if DummyManager._inst is None:
                self.settings = DummySettings()
                DummyManager._inst = self
            else:
                self.settings = DummyManager._inst.settings

        def save(self):
            saved_recents.append(list(self.settings.recent_projects))

    from src.core import system_settings
    monkeypatch.setattr(system_settings, "SystemSettingsManager", DummyManager)

    # 1. Dự án quản lý trong projects_root(): đổi tên cả file lẫn thư mục cha
    proj_file = project_service.create_project_folder("Du An Cu")
    assert project_service.save_project(proj_file, [], {}, Sequence("Seq"))
    project_service.remember_recent(proj_file)

    new_file = project_service.rename_project(proj_file, "Du An Moi")
    assert os.path.isfile(new_file)
    assert not os.path.exists(proj_file)
    assert not os.path.exists(os.path.dirname(proj_file))
    assert os.path.basename(os.path.dirname(new_file)) == "Du An Moi"
    assert os.path.basename(new_file) == "Du An Moi.sesproj"
    assert DummyManager().settings.recent_projects[0] == os.path.abspath(new_file)

    # Đổi tên trùng với một dự án đã tồn tại -> ném FileExistsError
    other = project_service.create_project_folder("Du An Khac")
    assert project_service.save_project(other, [], {}, Sequence("Seq"))
    try:
        project_service.rename_project(new_file, "Du An Khac")
        assert False, "Expected FileExistsError"
    except FileExistsError:
        pass

    # 2. Tệp .sesproj độc lập ngoài projects_root(): chỉ đổi tên tệp, giữ nguyên thư mục chứa
    ext_dir = tmp_path / "VideosFolder"
    ext_dir.mkdir()
    ext_proj = ext_dir / "solo.sesproj"
    sibling_video = ext_dir / "clip.mp4"
    sibling_video.write_bytes(b"video")
    assert project_service.save_project(str(ext_proj), [], {}, Sequence("Seq"))
    renamed_ext = project_service.rename_project(str(ext_proj), "solo_v2")
    assert os.path.isfile(renamed_ext)
    assert os.path.dirname(renamed_ext) == str(ext_dir)
    assert sibling_video.is_file()


def test_delete_managed_vs_standalone_project(tmp_path, monkeypatch):
    root = tmp_path / "StudioProjects"
    root.mkdir()
    monkeypatch.setattr(project_service, "projects_root", lambda: str(root))

    class DummySettings:
        def __init__(self):
            self.recent_projects = []

    class DummyManager:
        _inst = None

        def __init__(self):
            if DummyManager._inst is None:
                self.settings = DummySettings()
                DummyManager._inst = self
            else:
                self.settings = DummyManager._inst.settings

        def save(self):
            pass

    from src.core import system_settings
    monkeypatch.setattr(system_settings, "SystemSettingsManager", DummyManager)

    # 1. Dự án quản lý trong projects_root(): xóa cả thư mục dự án và gỡ khỏi recent
    p1 = project_service.create_project_folder("To Delete")
    assert project_service.save_project(p1, [], {}, Sequence("Seq"))
    project_service.remember_recent(p1)
    assert project_service.delete_project(p1) is True
    assert not os.path.exists(os.path.dirname(p1))
    assert os.path.abspath(p1) not in DummyManager().settings.recent_projects

    # 2. Tệp .sesproj độc lập ngoài projects_root(): chỉ xóa tệp .sesproj, không đụng video kế bên
    ext_dir = tmp_path / "ClientFootage"
    ext_dir.mkdir()
    video = ext_dir / "interview.mov"
    video.write_bytes(b"mov")
    p2 = ext_dir / "client.sesproj"
    assert project_service.save_project(str(p2), [], {}, Sequence("Seq"))
    assert project_service.delete_project(str(p2)) is True
    assert not p2.exists()
    assert video.is_file()


_QT_APP = None


def _get_app():
    global _QT_APP
    if _QT_APP is None:
        _QT_APP = QApplication.instance() or QApplication([])
    return _QT_APP


def test_welcome_dashboard_rename_and_delete_signals(tmp_path):
    _app = _get_app()
    dash = WelcomeDashboard()
    p = tmp_path / "Demo" / "Demo.sesproj"
    p.parent.mkdir(parents=True)
    p.write_text("{}", encoding="utf-8")
    p2 = tmp_path / "Second" / "Second.sesproj"
    p2.parent.mkdir(parents=True)
    p2.write_text("{}", encoding="utf-8")

    dash.set_view_mode("block", persist=False)
    dash.set_recent_projects([
        {"path": str(p), "name": "Demo", "modified": "05/12/2026 22:20"},
        {"path": str(p2), "name": "Second", "modified": "05/12/2026 22:25"},
    ])
    assert len(dash._row_cards) == 2
    card, card2 = dash._row_cards

    renamed_req = []
    committed = []
    deleted = []
    dash.rename_project_requested.connect(renamed_req.append)
    dash.rename_committed.connect(lambda path, name: committed.append((path, name)))
    dash.delete_project_requested.connect(deleted.append)

    # Nhấn nút sửa tên -> edit trực tiếp ngay trên thẻ đó, không bật inline_card ở trên
    card.btn_rename.click()
    assert renamed_req == [str(p)]
    assert card._editing is True
    assert dash.inline_card._editing is False

    # Sửa thẻ khác tự huỷ thẻ đang sửa trước đó
    card2.btn_rename.click()
    assert card._editing is False
    assert card2._editing is True
    card2.btn_rename_cancel.click()
    assert card2._editing is False

    # Sửa tên và bấm nút Lưu trên thẻ đầu
    card.btn_rename.click()
    card.edit_name.setText("Demo Moi")
    card.btn_rename_save.click()
    assert committed == [(str(p), "Demo Moi")]
    assert card._editing is False

    # Kiểm tra chế độ danh sách (List): edit trực tiếp + ẩn/hiện badge Đang mở đúng lúc
    dash.set_view_mode("list", persist=False)
    dash.set_active_project(str(p), has_content=True)
    row_card = dash._row_cards[0]
    row_card.btn_rename.click()
    assert row_card._editing is True
    assert row_card._active_badge is not None
    assert not row_card._active_badge.isVisibleTo(row_card)
    row_card.btn_rename_cancel.click()
    assert not row_card._editing
    assert row_card._active_badge.isVisibleTo(row_card)

    row_card.btn_delete.click()
    assert deleted == [str(p)]

    # Kiểm tra thanh tạo dự án mới
    accepted = []
    form = NameForm("Dự án mới", "Thư mục", "Du An 1", ok_text="Tạo dự án")
    dash.inline_card.present(form, on_accept=lambda f: accepted.append(f.value()), ok_text="Tạo dự án")
    assert dash.inline_card.btn_confirm.text() == "Tạo dự án"
    dash.inline_card.edit.setText("Demo Moi 2")
    dash.inline_card._handle_confirm()
    assert accepted == ["Demo Moi 2"]

    dash.close()


def _make_sample_video(path: str):
    import av
    import numpy as np

    with av.open(path, mode="w") as container:
        stream = container.add_stream("mpeg4", rate=24)
        stream.width = 160
        stream.height = 90
        stream.pix_fmt = "yuv420p"
        rgb = np.zeros((90, 160, 3), dtype=np.uint8)
        rgb[:, :, 0] = 220  # đỏ rực để nhận diện khung hợp lệ
        for i in range(6):
            frame = av.VideoFrame.from_ndarray(rgb, format="rgb24")
            for pkt in stream.encode(frame):
                container.mux(pkt)
        for pkt in stream.encode():
            container.mux(pkt)


def test_project_preview_thumbnail_and_list_block_switch(tmp_path):
    _app = _get_app()
    from src.services.project_thumbnail import extract_video_thumbnail_image, ProjectThumbnailLoader
    from src.ui.components.welcome_dashboard import _ProjectBlockCard, _ProjectRowCard

    vid = str(tmp_path / "sample.mp4")
    _make_sample_video(vid)

    # 1. Trích xuất thumbnail 16:9 hợp lệ từ video
    qimg = extract_video_thumbnail_image(vid)
    assert qimg is not None and not qimg.isNull()
    assert qimg.width() == 320 and qimg.height() == 180

    # 2. Đọc siêu dữ liệu .sesproj
    seq = Sequence("Seq")
    clip = {
        "path": vid,
        "name": "sample.mp4",
        "start_ms": 0,
        "end_ms": 5000,
        "has_video": True,
        "media_dur_ms": 5000,
    }
    seq.video_main.clips.append(clip)
    seq.audio_main.clips.append(clip)
    proj = str(tmp_path / "VideoProj.sesproj")
    assert project_service.save_project(proj, [], {}, seq)

    info = project_service.inspect_project_preview(proj)
    assert info["preview_media"] == vid
    assert info["has_video"] is True
    assert info["clip_count"] == 1
    assert info["duration_ms"] == 5000
    assert info["clip_name"] == "sample.mp4"
    assert info["media_exists"] is True

    # 3. Chuyển đổi qua lại giữa dạng Block (kèm thumbnail) và List trên WelcomeDashboard
    dash = WelcomeDashboard()
    dash.resize(1100, 680)
    dash.set_view_mode("block", persist=False)
    dash.set_recent_projects([{
        "path": proj,
        "name": "VideoProj",
        "modified": "05/12/2026 22:25",
        **info,
    }])
    assert dash.view_mode() == "block"
    assert len(dash._row_cards) == 1
    assert isinstance(dash._row_cards[0], _ProjectBlockCard)

    loader = ProjectThumbnailLoader()
    pix = loader.request(vid)
    if pix is None:
        loader._pool.waitForDone(3000)
        _app.processEvents()
        pix = loader.get_cached(vid)
    assert pix is not None and not pix.isNull()

    # Đổi sang dạng List
    dash.set_view_mode("list", persist=False)
    assert dash.view_mode() == "list"
    assert isinstance(dash._row_cards[0], _ProjectRowCard)

    # Render thử cả thẻ trống, audio, offline và video trong Light & Dark theme (chặn lỗi paintEvent)
    dash.set_view_mode("block", persist=False)
    dash.set_recent_projects([
        {"path": proj, "name": "VideoProj", "modified": "05/12/2026", **info},
        {"path": str(tmp_path / "Empty.sesproj"), "name": "Empty", "modified": "05/12/2026",
         "preview_media": "", "has_video": False, "clip_count": 0, "duration_ms": 0, "clip_name": "", "media_exists": False},
        {"path": str(tmp_path / "Audio.sesproj"), "name": "Audio", "modified": "05/12/2026",
         "preview_media": str(tmp_path / "voice.wav"), "has_video": False, "clip_count": 1, "duration_ms": 4200, "clip_name": "voice.wav", "media_exists": True},
        {"path": str(tmp_path / "Off.sesproj"), "name": "Offline", "modified": "05/12/2026",
         "preview_media": str(tmp_path / "missing.mp4"), "has_video": True, "clip_count": 1, "duration_ms": 2000, "clip_name": "missing.mp4", "media_exists": False},
    ])
    dash.show()
    _app.processEvents()
    pm_render = dash.grab()
    assert not pm_render.isNull()

    loader._pool.waitForDone(2000)
    dash._thumb_loader._pool.waitForDone(2000)
    dash.close()


def test_minimal_welcome_dashboard_and_themed_dialogs(tmp_path):
    _app = _get_app()
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QFrame
    from src.ui.components.themed_confirm_dialog import ThemedConfirmDialog, ThemedProgressDialog
    from src.ui.components.welcome_dashboard import WelcomeDashboard

    # 1. Màn hình chính tối giản không còn sidebar trái dashboardRail nhưng đủ mọi hành động
    dash = WelcomeDashboard()
    dash.resize(1100, 700)
    assert dash.findChild(QFrame, "dashboardRail") is None
    assert dash.btn_open is not None
    assert dash.btn_root_dir is not None
    # App chỉ còn MỘT theme: không còn nút chuyển Sáng/Tối trên dashboard
    assert not hasattr(dash, "btn_theme")
    assert dash.btn_settings is not None
    # Lưới dự án không hiện thanh lăn dọc: bỏ thanh kéo-thả che mép thẻ, chỉ giữ cuộn bằng con lăn
    assert dash.scroll.verticalScrollBarPolicy() == Qt.ScrollBarAlwaysOff
    assert not dash.scroll.verticalScrollBar().isVisible()
    dash.show()
    _app.processEvents()
    assert not dash.grab().isNull()
    dash.close()

    # 2. Hộp thoại Save & Update & Progress chuẩn theme hệ thống (render được cả detail cuộn)
    dlg_save = ThemedConfirmDialog(
        None,
        title="Lưu dự án?",
        message="Dự án hiện tại có thay đổi chưa lưu.",
        detail="2 clip trên Timeline",
        icon_name="save",
        tone="primary",
        primary_text="Lưu dự án",
        discard_text="Không lưu",
        cancel_text="Hủy",
    )
    assert dlg_save.btn_primary.text() == "Lưu dự án"
    assert dlg_save.btn_discard is not None and dlg_save.btn_cancel is not None
    dlg_save.close()

    dlg_upd = ThemedConfirmDialog(
        None,
        title="Có bản cập nhật mới v2.1.38",
        message="Hiện tại: v2.1.37 -> Mới: v2.1.38",
        detail="Nội dung thay đổi:\n- Giao diện mới tối giản\n- Thông báo chuẩn theme",
        icon_name="refresh",
        tone="primary",
        primary_text="Cập nhật ngay",
        discard_text="Bỏ qua bản này",
        cancel_text="Để sau",
    )
    assert dlg_upd.btn_primary.text() == "Cập nhật ngay"
    dlg_upd.close()

    dlg_info = ThemedConfirmDialog(
        None,
        title="Đã là bản mới nhất",
        message="Bạn đang dùng phiên bản mới nhất.",
        icon_name="check_circle",
        tone="primary",
        primary_text="Đã hiểu",
        discard_text=None,
        cancel_text=None,
    )
    assert dlg_info.btn_cancel is None
    dlg_info.close()

    prog = ThemedProgressDialog(None, title="Đang cập nhật", message="Đang tải...")
    prog.setValue(45)
    assert prog.lbl_pct.text() == "45%"
    prog.close()


def test_audio_engine_avoids_mid_load_audio_detach(tmp_path):
    """Đảm bảo AudioEngine.load giữ QAudioOutput ở trạng thái tháo trước khi setSource() để không deadlock."""
    from PySide6.QtCore import QThreadPool
    from src.audio.audio_engine import AudioEngine

    _app = _get_app()
    vid = tmp_path / "clip.mp4"
    _make_sample_video(str(vid))

    eng = AudioEngine()
    try:
        ok = eng.load(str(vid))
        assert ok is True
        # Trước và sau khi nạp video không có audio (hoặc video phát tiếng qua StreamingWasapiPlayer),
        # QMediaPlayer luôn giữ audioOutput=None để không bao giờ gắn/tháo giữa chừng gây deadlock Qt 6.11 FFmpeg.
        assert eng.player.audioOutput() is None
        QThreadPool.globalInstance().waitForDone(3000)
        _app.processEvents()
        assert eng.player.audioOutput() is None
    finally:
        eng._pcm_player.shutdown()
        eng.close()
        _app.processEvents()


def test_dashboard_list_alignment_and_no_forget_action(tmp_path):
    """Đảm bảo thẻ List khớp mép phải toolbox phía trên và chỉ giữ nút đổi tên/thư mục/xóa (bỏ Xoá khỏi danh sách)."""
    _app = _get_app()
    dash = WelcomeDashboard()
    dash.resize(1366, 800)
    p = tmp_path / "Demo" / "Demo.sesproj"
    p.parent.mkdir(parents=True)
    p.write_text("{}", encoding="utf-8")
    dash.set_view_mode("list", persist=False)
    dash.set_recent_projects([{"path": str(p), "name": "Demo", "modified": "06/12/2026 00:00"}])
    dash.show()
    _app.processEvents()

    row = dash._row_cards[0]
    assert not hasattr(row, "btn_forget")
    assert hasattr(row, "btn_rename") and hasattr(row, "btn_folder") and hasattr(row, "btn_delete")

    vt = dash.btn_view_list.parentWidget()
    vt_right = vt.mapTo(dash, vt.rect().topRight()).x()
    row_right = row.mapTo(dash, row.rect().topRight()).x()
    assert abs(vt_right - row_right) <= 1
    dash.close()


def test_recent_projects_and_badge_show_ai_activity(tmp_path, monkeypatch):
    """Trang chủ phải biết dự án có thao tác AI: recent_projects trả ai_count/ai_last + badge hiển thị."""
    import src.core.system_settings as settings_mod
    from src.core.sequence import Sequence
    from src.services import ai_activity, project_service
    from src.ui.components.welcome_dashboard import _ai_badge_text, _ai_badge_tooltip

    project = str(tmp_path / "Dự án AI.sesproj")
    project_service.save_project(project, [], {}, Sequence("Dự án AI"))
    ai_activity.record(project, "pool add", {"paths": ["a.wav", "b.srt"]})
    ai_activity.record(project, "subtitle edit", {"text": "câu đã sửa"})

    class _FakeSettings:
        recent_projects = [project]

    class _FakeManager:
        def __init__(self):
            self.settings = _FakeSettings()

    monkeypatch.setattr(settings_mod, "SystemSettingsManager", _FakeManager)

    items = project_service.recent_projects()
    assert items, "không đọc được danh sách gần đây"
    entry = items[0]
    assert entry["ai_count"] >= 2
    assert entry["ai_last"][0] == "subtitle edit"     # mới nhất trước
    assert entry["ai_last_ts"]
    assert _ai_badge_text(entry) == f"AI · {entry['ai_count']}"
    assert "subtitle edit" in _ai_badge_tooltip(entry)
    assert _ai_badge_text({}) == ""                    # dự án thường: không có badge


def test_settings_reload_sees_external_cli_write(tmp_path):
    """CLI ghi file cấu hình trong lúc GUI mở: reload() phải đọc lại recent_projects mới."""
    import json

    from src.core.system_settings import SystemSettings, SystemSettingsManager

    cfg = tmp_path / "config" / "system_settings.json"
    cfg.parent.mkdir()
    cfg.write_text(json.dumps({"recent_projects": ["C:/cu.sesproj"]}), encoding="utf-8")

    mgr = SystemSettingsManager.__new__(SystemSettingsManager)
    mgr.base_dir = str(tmp_path)
    mgr.config_path = str(cfg)
    mgr.settings = SystemSettings()
    mgr.load()
    assert mgr.settings.recent_projects == ["C:/cu.sesproj"]

    cfg.write_text(json.dumps({"recent_projects": ["C:/moi.sesproj"]}), encoding="utf-8")
    mgr.reload()
    assert mgr.settings.recent_projects == ["C:/moi.sesproj"]


def test_settings_reload_keeps_memory_when_file_broken(tmp_path):
    """File cấu hình đang ghi dở/hỏng: reload() không được thay bằng giá trị mặc định."""
    from src.core.system_settings import SystemSettings, SystemSettingsManager

    cfg = tmp_path / "config" / "system_settings.json"
    cfg.parent.mkdir()
    cfg.write_text('{"recent_projects": ["C:/giu.sesproj"]}', encoding="utf-8")

    mgr = SystemSettingsManager.__new__(SystemSettingsManager)
    mgr.base_dir = str(tmp_path)
    mgr.config_path = str(cfg)
    mgr.settings = SystemSettings()
    mgr.load()

    cfg.write_text("{ file dang ghi do", encoding="utf-8")
    mgr.reload()
    assert mgr.settings.recent_projects == ["C:/giu.sesproj"]


def test_recent_projects_refreshes_after_cli_creates_project(tmp_path, monkeypatch):
    """Trang chủ gọi recent_projects() phải reload cấu hình để thấy dự án CLI vừa tạo."""
    import src.core.system_settings as settings_mod

    project = str(tmp_path / "AI tao.sesproj")
    assert project_service.save_project(project, [], {}, Sequence("AI tạo"))
    calls = []

    class _Mgr:
        def __init__(self):
            self.settings = type("S", (), {"recent_projects": [project]})()

        def reload(self):
            calls.append(True)

    monkeypatch.setattr(settings_mod, "SystemSettingsManager", _Mgr)
    items = project_service.recent_projects()
    assert calls == [True], "recent_projects phải reload cấu hình từ đĩa"
    assert [i["path"] for i in items] == [project]


def test_settings_group_controls_share_one_width():
    """Trong cùng một khối, mọi điều khiển (segmented/ô số/nút) phải cùng bề rộng để thẳng cột."""
    from PySide6.QtWidgets import QPushButton, QSpinBox

    from src.ui.components.segmented_control import SegmentedControl
    from src.ui.components.system_settings_dialog import SystemSettingsDialog

    _app = _get_app()
    dlg = SystemSettingsDialog(None, ai_panel=None, start_page=0)
    try:
        seg = SegmentedControl(["Một", "Hai", "Ba"])
        rows = [
            dlg._row("Nhóm chọn", "", seg),
            dlg._row("Ô số", "", QSpinBox()),
            dlg._row("Nút", "", QPushButton("Cập nhật")),
        ]
        dlg._unify_control_widths(rows)
        widths = {row.layout().itemAt(row.layout().count() - 1).widget().width() for row in rows}
        assert len(widths) == 1, widths
        assert widths.pop() >= 200
    finally:
        dlg.close()


def test_undo_coalescer_collapses_secondary_records():
    """Một thao tác người dùng ghi vào nhiều miền lịch sử chỉ tốn MỘT bước undo."""
    from src.ui.undo_coalesce import UndoGestureCoalescer

    coalescer = UndoGestureCoalescer(window_ms=250)
    assert coalescer.should_record("script", 1000.0) is True
    assert coalescer.should_record("timeline", 1004.0) is False    # bản ghi phụ của cùng thao tác
    assert coalescer.should_record("timeline", 1400.0) is True     # thao tác mới
    assert coalescer.should_record("script", 1402.0) is False      # phụ của thao tác vừa rồi
    assert coalescer.should_record("script", 2000.0) is True       # cùng miền -> vẫn là bước riêng
    coalescer.reset()
    assert coalescer.should_record("timeline", 2001.0) is True     # sau undo/redo: mốc mới


def test_caption_cut_domain_records_collapse_to_one_step():
    """Cắt caption: script + timeline ghi sát nhau -> `_undo_order` chỉ còn 1 bước."""
    from collections import deque
    from types import SimpleNamespace

    from src.ui.main_window import AppWindow
    from src.ui.undo_coalesce import UndoGestureCoalescer

    fake = SimpleNamespace(
        _replaying_history=False,
        _loading_project=False,
        _undo_order=deque(maxlen=100),
        _redo_order=deque(maxlen=100),
        _undo_gesture=UndoGestureCoalescer(),
    )
    AppWindow._record_history_domain(fake, "script")
    AppWindow._on_timeline_history_committed(fake, True)
    assert list(fake._undo_order) == ["timeline"], list(fake._undo_order)

    # Thao tác thật tiếp theo vẫn có bước riêng
    AppWindow._record_history_domain(fake, "script")
    assert list(fake._undo_order) == ["timeline", "script"], list(fake._undo_order)


def test_delete_active_project_stops_autosave_and_removes_folder(tmp_path, monkeypatch):
    """Xoá dự án đang mở: không treo, không tự lưu lại vào thư mục vừa xoá, thư mục bị xoá thật."""
    from src.services import project_service
    from src.ui.components.themed_confirm_dialog import ThemedConfirmDialog
    from src.ui.main_window import AppWindow

    app = _get_app()
    folder = tmp_path / "Du an xoa"
    folder.mkdir()
    project = folder / "Du an xoa.sesproj"
    project_service.save_project(str(project), [], {}, Sequence("Du an xoa"))

    win = AppWindow()
    try:
        win.resize(1280, 800)
        win.show()
        win._apply_opened_project(str(project), project_service.load_project(str(project)))
        app.processEvents()
        assert win.project_path

        monkeypatch.setattr(ThemedConfirmDialog, "ask_confirm", staticmethod(lambda *a, **k: True))
        # Giả lập dự án nằm trong thư mục quản lý (đúng tình huống người dùng: mở dự án trong folder rồi xóa)
        monkeypatch.setattr(project_service, "is_managed_project_folder", lambda p: True)
        win._delete_project(str(project))
        # Hoãn sang event-loop để không huỷ thẻ đang phát signal (nguyên nhân treo trước đây)
        app.processEvents()
        app.processEvents()

        assert not folder.exists(), "thư mục dự án chưa bị xoá"
        assert win.project_path is None
        assert not win._autosave_timer.isActive()
        # Sau khi thư mục mất, không được lên lịch tự lưu nữa
        win._schedule_autosave()
        assert not win._autosave_timer.isActive()
    finally:
        win.close()


def test_dashboard_defaults_to_block_layout(monkeypatch):
    """Trang chủ mặc định bố cục KHỐI; chỉ đổi khi người dùng chủ động chọn (cờ user_set)."""
    import src.core.system_settings as settings_mod
    from src.ui.components.welcome_dashboard import WelcomeDashboard

    calls: list[str] = []

    class _Settings:
        dashboard_layout = "list"       # giá trị cũ còn sót
        dashboard_layout_user_set = False

    class _Manager:
        def __init__(self):
            self.settings = _Settings()

        def save(self):
            calls.append("save")

    monkeypatch.setattr(settings_mod, "SystemSettingsManager", _Manager)
    assert WelcomeDashboard._load_saved_view_mode() == "block"
    assert calls, "phải ghi lại lựa chọn mặc định một lần"


def test_system_page_drops_offline_patch_and_splits_update_group():
    """Cập nhật ngoại tuyến đã bị xoá hẳn; các mục cập nhật nằm ở nhóm riêng có nhãn 'Cập nhật'."""
    from PySide6.QtWidgets import QLabel

    from src.ui.components.system_settings_dialog import SYSTEM_PAGE_INDEX, SystemSettingsDialog

    _app = _get_app()
    dlg = SystemSettingsDialog(None, ai_panel=None, start_page=SYSTEM_PAGE_INDEX)
    try:
        dlg.show()
        _app.processEvents()
        assert not hasattr(dlg, "btn_offline_patch")
        assert dlg.btn_check_update is not None
        assert dlg.btn_rollback_update is not None

        page = dlg.pages.widget(SYSTEM_PAGE_INDEX)
        group_titles = [lab.text() for lab in page.findChildren(QLabel, "settingsGroupTitle")]
        assert "Ứng dụng" in group_titles, group_titles
        assert "Cập nhật" in group_titles, group_titles

        row_titles = [lab.text() for lab in page.findChildren(QLabel, "settingsRowTitle")]
        assert "Cập nhật trực tuyến" in row_titles, row_titles
        assert "Khôi phục bản trước" in row_titles, row_titles
        assert not any("ngoại tuyến" in t for t in row_titles), row_titles
    finally:
        dlg.close()


def test_theme_api_backward_compatible_after_removing_dark_theme():
    """Patch có thể chỉ cập nhật một phần tệp: API theme cũ phải còn chạy, không AttributeError/TypeError.

    Đây chính là lỗi bản 2.1.80: `core/system_settings.py` mới bỏ `theme_mode` trong khi `main.py`
    trên máy người dùng vẫn là bản cũ đọc `settings.theme_mode` -> crash khi khởi động.
    """
    from src.core.system_settings import SystemSettings
    from src.ui.components.welcome_dashboard import WelcomeDashboard
    from src.ui.theme import APP_QSS
    from src.ui.theme_manager import theme

    app = _get_app()

    settings = SystemSettings()
    assert settings.theme_mode == "light"      # khoá cũ vẫn đọc được

    theme.install(app, APP_QSS, settings.theme_mode)   # chữ ký cũ: 3 tham số
    theme.set_mode("dark")                             # no-op, không crash
    theme.set_transition_hook(lambda apply: apply())   # no-op, không crash
    assert theme.mode == "light"

    dash = WelcomeDashboard()
    try:
        assert hasattr(dash, "theme_toggle_requested")  # main_window cũ vẫn connect được
    finally:
        dash.close()


def test_single_theme_and_theme_signal_fires_once():
    """Chỉ còn một theme sáng: không còn palette tối, và `theme_changed` chỉ phát đúng 1 lần sau khi cài."""
    from src.ui import design_tokens as T
    from src.ui.theme import APP_QSS
    from src.ui.theme_manager import theme

    app = _get_app()
    assert theme.mode == "light"
    assert not hasattr(T, "DARK") and not hasattr(T, "PALETTES")

    if not getattr(theme, "_installed", False):
        theme.install(app, APP_QSS)

    seen: list[str] = []

    def _slot(mode: str) -> None:
        seen.append(mode)

    theme.theme_changed.connect(_slot)
    try:
        theme.apply_styles(app)
        assert seen == [], "Không được phát lại theme_changed sau lần cài đầu"
    finally:
        theme.theme_changed.disconnect(_slot)


def test_settings_lazy_pages_and_full_width():
    """Đảm bảo Cài đặt chỉ dựng trang đang mở lúc khởi tạo (tốc độ nhanh) và không bó hẹp 780px thừa khoảng trắng."""
    from src.ui.components.system_settings_dialog import SETTINGS_PAGES, SHORTCUTS_PAGE_INDEX, SystemSettingsDialog

    _app = _get_app()
    dlg = SystemSettingsDialog(None, ai_panel=None, start_page=0)
    try:
        assert dlg._page_built == [True] + [False] * (len(SETTINGS_PAGES) - 1)
        dlg.resize(1120, 700)
        dlg.show()
        _app.processEvents()
        card = dlg.pages.widget(0).findChild(type(dlg.nav.parentWidget()), "settingsCard")
        assert card is not None and card.width() > 780

        dlg.nav.setCurrentRow(SHORTCUTS_PAGE_INDEX)
        assert dlg._page_built[SHORTCUTS_PAGE_INDEX] is True
    finally:
        dlg.close()


def test_settings_rows_grouped_by_control_type():
    """Trong một khối Cài đặt, các dòng được sort theo loại điều khiển để công tắc luôn nằm liền nhau."""
    from PySide6.QtWidgets import QFrame, QPushButton, QSpinBox

    from src.ui.components.apple_switch import AppleSwitch
    from src.ui.components.system_settings_dialog import SYSTEM_PAGE_INDEX, SystemSettingsDialog

    _app = _get_app()
    dlg = SystemSettingsDialog(None, ai_panel=None, start_page=0)
    try:
        sw_a, sw_b = AppleSwitch(), AppleSwitch()
        rows = [
            dlg._row("Nút hành động", "", QPushButton("Cập nhật")),
            dlg._row("Công tắc 1", "", sw_a),
            dlg._row("Ô số", "", QSpinBox()),
            dlg._row("Công tắc 2", "", sw_b),
        ]
        ranks = [dlg._row_rank(r) for r in dlg._sort_rows_by_control(rows)]
        assert ranks == [0, 1, 1, 2], ranks  # giá trị → công tắc (liền nhau) → nút

        dlg.show()
        dlg.nav.setCurrentRow(SYSTEM_PAGE_INDEX)
        _app.processEvents()
        page = dlg.pages.widget(SYSTEM_PAGE_INDEX)
        cards = page.findChildren(QFrame, "settingsCard")
        assert cards
        for card in cards:
            lay = card.layout()
            row_ranks = []
            for index in range(lay.count()):
                widget = lay.itemAt(index).widget()
                if widget is not None and widget.objectName() != "settingsRowDivider":
                    row_ranks.append(dlg._row_rank(widget))
            assert row_ranks == sorted(row_ranks), row_ranks
    finally:
        dlg.close()


def test_subtitle_overlay_syncs_with_transition_opacity():
    """Đảm bảo phụ đề nổi ẩn trong lúc phủ/skeleton và tăng độ đục đồng bộ khi chuyển cảnh lộ dần."""
    from PySide6.QtWidgets import QWidget
    from src.ui.components.video_preview import VideoPreviewWidget

    _app = _get_app()
    host = QWidget()
    host.resize(800, 500)
    vp = VideoPreviewWidget(host)
    vp.resize(800, 500)
    host.show()
    vp.set_has_video(True, "clip.mp4")
    vp.set_subtitle_text("Phụ đề đồng bộ")
    _app.processEvents()

    vp.sync_transition_opacity(0.0)
    assert not vp._sub_overlay.isVisible()

    vp.sync_transition_opacity(0.5)
    assert vp._sub_overlay.isVisible()
    assert abs(vp._sub_overlay.windowOpacity() - 0.5) < 0.05

    vp.sync_transition_opacity(None)
    assert vp._sub_overlay.isVisible()
    assert abs(vp._sub_overlay.windowOpacity() - 1.0) < 0.05
    host.close()


def test_block_card_thumbnail_docks_flush_with_frame():
    """Đảm bảo thumbnail trên thẻ dự án dạng Block khít sát viền trên/trái/phải ở cả trạng thái thường lẫn sửa tên."""
    from src.ui.components.welcome_dashboard import _ProjectBlockCard

    _app = _get_app()
    item = {
        "path": "D:/demo/demo.sesproj",
        "name": "Demo Block",
        "modified": "06/12/2026 11:00",
        "clip_count": 1,
        "has_video": False,
        "preview_media": "",
    }
    card = _ProjectBlockCard(item, is_active=True)
    card.resize(320, 254)
    card.show()
    _app.processEvents()
    try:
        cr = card.contentsRect()
        tg = card.thumb_view.geometry()
        assert tg.top() == cr.top()
        assert tg.left() == cr.left()
        assert tg.right() == cr.right()

        card.start_inline_rename()
        _app.processEvents()
        cr2 = card.contentsRect()
        tg2 = card.thumb_view.geometry()
        assert tg2.top() == cr2.top()
        assert tg2.left() == cr2.left()
        assert tg2.right() == cr2.right()
    finally:
        card.close()


def test_media_pool_drag_preserves_visual_sorted_order(tmp_path):
    """Đảm bảo bôi đen và kéo thả từ Media Pool sang Timeline/Preview giữ đúng thứ tự đã sắp xếp."""
    from src.ui.components.asset_tree_widget import AssetTreeWidget

    _app = _get_app()
    sizes = {"clip_1.wav": 100, "clip_2.wav": 400, "clip_10.wav": 200, "clip_3.wav": 300}
    paths = []
    for name, sz in sizes.items():
        fp = tmp_path / name
        fp.write_bytes(b"\x00" * sz)
        paths.append(str(fp))

    tree = AssetTreeWidget()
    for p in paths:
        tree.add_file_item(p, os.path.basename(p))

    # 1. Sắp xếp Z -> A rồi chọn lộn xộn ngược/chéo: mimeData phải giữ đúng thứ tự hiển thị Z -> A
    tree.sort_tree("Tên Z → A")
    expected_za = ["clip_10.wav", "clip_3.wav", "clip_2.wav", "clip_1.wav"]
    assert [tree.topLevelItem(i).text(0) for i in range(tree.topLevelItemCount())] == expected_za

    tree.clearSelection()
    for row in (3, 1, 0, 2):
        tree.topLevelItem(row).setSelected(True)
    mime = tree.model().mimeData(tree.selectedIndexes())
    dragged = [os.path.basename(u.toLocalFile()) for u in mime.urls()]
    assert dragged == expected_za

    # 2. Sắp xếp theo Dung lượng lớn -> nhỏ rồi chọn ngược: vẫn đúng thứ tự hiển thị
    tree.sort_tree("Dung lượng: Lớn → Nhỏ")
    expected_sz = ["clip_2.wav", "clip_3.wav", "clip_10.wav", "clip_1.wav"]
    assert [tree.topLevelItem(i).text(0) for i in range(tree.topLevelItemCount())] == expected_sz
    tree.clearSelection()
    for row in (3, 2, 0):
        tree.topLevelItem(row).setSelected(True)
    mime2 = tree.model().mimeData(tree.selectedIndexes())
    dragged2 = [os.path.basename(u.toLocalFile()) for u in mime2.urls()]
    assert dragged2 == ["clip_2.wav", "clip_10.wav", "clip_1.wav"]
    tree.close()


def test_transition_skeleton_matches_media_pool_and_settings_subelements(tmp_path):
    """Đảm bảo skeleton lớp phủ transition khớp chính xác vị trí QStyle/contentsRect ở Media Pool và Settings."""
    from PySide6.QtCore import QPoint, QRect, Qt
    from PySide6.QtWidgets import QStyle, QStyleOptionViewItem
    from src.ui.components.asset_tree_widget import AssetTreeWidget
    from src.ui.components.system_settings_dialog import SystemSettingsDialog
    from src.ui.components.transition_veil import SnapshotTransition

    _app = _get_app()

    # 1. Settings: nhãn Cài đặt (có QSS padding 16px) và nav item (có QSS padding 10px) phải khớp subElementRect
    dlg = SystemSettingsDialog(start_page=0)
    dlg.resize(900, 620)
    dlg.show()
    _app.processEvents()
    try:
        fx = SnapshotTransition(dlg)
        fx._region = QRect(0, 0, dlg.width(), dlg.height())
        _regions, blocks = fx._skeleton_blocks()

        # Kiểm tra QLabel#settingsNavHeader khớp contentsRect (x=16, không bị lệch về x=0)
        lbl_nav = dlg.findChild(type(dlg.findChildren(object)[0]), "settingsNavHeader")
        if lbl_nav is None:
            from PySide6.QtWidgets import QLabel
            lbl_nav = dlg.findChild(QLabel, "settingsNavHeader")
        assert lbl_nav is not None
        cr = lbl_nav.contentsRect()
        exp_nav_x = lbl_nav.mapTo(dlg, cr.topLeft()).x()
        exp_nav_cy = lbl_nav.mapTo(dlg, cr.center()).y()
        assert any(
            abs(r.left() - exp_nav_x) <= 2.0 and abs(r.center().y() - exp_nav_cy) <= 2.0
            for r, _rad, kind in blocks if kind == "block"
        ), f"settingsNavHeader skeleton lệch khỏi x={exp_nav_x}, cy={exp_nav_cy}"

        # Kiểm tra item đầu của settingsNav khớp SE_ItemViewItemDecoration (không bị lệch trái)
        nav = dlg.nav
        idx0 = nav.model().index(0, 0)
        opt = QStyleOptionViewItem()
        nav.initViewItemOption(opt)
        opt.rect = nav.visualRect(idx0)
        opt.index = idx0
        opt.text = str(idx0.data() or "")
        opt.icon = idx0.data(Qt.DecorationRole)
        opt.features |= QStyleOptionViewItem.HasDecoration | QStyleOptionViewItem.HasDisplay
        dec_r = nav.style().subElementRect(QStyle.SE_ItemViewItemDecoration, opt, nav)
        dec_host = nav.viewport().mapTo(dlg, dec_r.topLeft())
        assert any(
            abs(r.left() - dec_host.x()) <= 2.0 and abs(r.top() - dec_host.y()) <= 2.0
            for r, _rad, kind in blocks if kind == "block"
        ), f"settingsNav icon skeleton lệch khỏi ({dec_host.x()}, {dec_host.y()})"
        fx.close()
    finally:
        dlg.close()

    # 2. Media Pool: cột Thời lượng căn phải (AlignRight) phải có khối skeleton bám mép phải ô
    from PySide6.QtWidgets import QVBoxLayout, QWidget
    fp = tmp_path / "sample_clip.wav"
    fp.write_bytes(b"\x00" * 512)
    host = QWidget()
    host.resize(340, 260)
    hlay = QVBoxLayout(host)
    hlay.setContentsMargins(0, 0, 0, 0)
    tree = AssetTreeWidget(parent=host)
    hlay.addWidget(tree)
    tree.add_file_item(str(fp), "sample_clip.wav")
    host.show()
    _app.processEvents()
    tree._do_auto_fit_columns()
    _app.processEvents()
    try:
        fx2 = SnapshotTransition(host)
        fx2._region = QRect(0, 0, host.width(), host.height())
        _regions2, blocks2 = fx2._skeleton_blocks()
        idx_dur = tree.model().index(0, 1)
        cr_dur = tree.visualRect(idx_dur)
        vp_off = tree.viewport().mapTo(host, QPoint(0, 0))
        dur_right = vp_off.x() + cr_dur.right()
        dur_cy = vp_off.y() + cr_dur.center().y()
        # Khối thời lượng phải nằm nửa bên phải của ô (căn phải), không bị dính mép trái
        dur_blocks = [
            r for r, _rad, kind in blocks2
            if kind == "block" and abs(r.center().y() - dur_cy) <= 3.0
            and r.left() >= vp_off.x() + cr_dur.left() - 2
            and r.right() <= dur_right + 2
        ]
        assert dur_blocks, "Không tìm thấy khối skeleton cho cột Thời lượng"
        assert abs(dur_blocks[0].right() - dur_right) <= 10.0, f"Cột Thời lượng bị lệch trái: {dur_blocks[0]} vs right={dur_right}"
        fx2.close()
    finally:
        # Hủy tất định: để Python GC phá vòng tham chiếu của host (AssetTreeWidget + SnapshotTransition)
        # làm hỏng bộ nhớ native -> crash cả tiến trình pytest ở test sau (access violation / 0xC0000374).
        from PySide6.QtCore import QCoreApplication, QEvent
        host.close()
        host.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

def test_new_project_card_inline_creation(tmp_path):
    """Tạo dự án ngay trên thẻ trong lưới: bấm thẻ -> nhập tên tại chỗ -> Enter (không còn textbox rời)."""
    _app = _get_app()
    from src.ui.components.inline_card import NameForm
    from src.ui.components.welcome_dashboard import WelcomeDashboard, _NewProjectCard

    dash = WelcomeDashboard()
    dash.resize(1100, 720)
    dash.set_view_mode("block", persist=False)
    dash.set_recent_projects([])
    dash.show()
    _app.processEvents()

    card = dash.inline_card
    assert isinstance(card, _NewProjectCard)
    # 1. Thẻ tạo dự án nằm ngay trong lưới (ô đầu tiên), không phải thanh nhập tên phía trên danh sách
    assert card.parent() is dash.cards_host
    assert dash.cards_layout.indexOf(card) == 0
    # 2. Không còn nút "Dự án mới" trùng lặp trên thanh tiêu đề / trạng thái rỗng
    assert not hasattr(dash, "btn_new")
    assert not hasattr(dash, "btn_empty_new")

    activated = []
    dash.new_project_requested.connect(lambda: activated.append(True))
    _click_card(card)
    assert activated == [True]

    accepted = []
    form = NameForm("Dự án mới", "Tên dự án:", "Demo")
    card.present(form, on_accept=lambda f: accepted.append(f.value()))
    _app.processEvents()
    assert card._editing is True
    assert card.edit.isVisible()
    assert card.edit.text() == "Demo"

    card.edit.setText("Phim thử")
    card.edit.returnPressed.emit()
    _app.processEvents()
    assert accepted == ["Phim thử"]
    assert card._editing is False
    assert card.height() == card.BLOCK_HEIGHT

    # 3. Huỷ: thẻ trở về trạng thái rảnh, không tạo dự án
    form2 = NameForm("Dự án mới", "Tên dự án:", "Khác")
    card.present(form2, on_accept=lambda f: accepted.append("KHONG"))
    assert card._editing is True
    card.close_card()
    assert card._editing is False
    assert accepted == ["Phim thử"]

    # 4. Đang tìm kiếm thì ẩn thẻ tạo để lưới chỉ còn kết quả
    dash.txt_search.setText("khong-co-gi")
    _app.processEvents()
    assert card.isHidden()
    dash.txt_search.clear()
    _app.processEvents()
    assert not card.isHidden()

    try:
        dash.close()
    finally:
        dash._thumb_loader._pool.waitForDone(2000)


def _click_card(widget):
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    pos = QPointF(widget.rect().center())
    event = QMouseEvent(
        QEvent.MouseButtonRelease, pos, widget.mapToGlobal(pos.toPoint()),
        Qt.LeftButton, Qt.NoButton, Qt.NoModifier,
    )
    widget.mouseReleaseEvent(event)


def test_cli_attach_captions_bridges_srt_into_project(tmp_path):
    """CLI gắn SRT vào track phụ đề -> .sesproj có caption_source để GUI đọc lại."""
    from cli_anything.script_extractor.core import project as proj_core
    from cli_anything.script_extractor.core.session import Session

    srt = tmp_path / "Phụ đề tiếng Việt.srt"
    srt.write_text("1\n00:00:01,000 --> 00:00:02,500\nXin chào các bạn\n", encoding="utf-8")
    proj = tmp_path / "Dự án có dấu.sesproj"
    sess = Session()
    assert proj_core.save_project(sess, str(proj))["saved"]

    res = proj_core.attach_captions(sess, str(srt))
    assert res["attached"] and res["track"] == "C1" and res["blocks"] == 1
    proj_core.save_project(sess, str(proj))

    data = project_service.load_project(str(proj))
    caps = [t for t in data["timeline"].tracks if t.kind == "caption"]
    assert caps and caps[0].caption_source == str(srt)


def test_cli_attach_captions_rejects_unknown_track(tmp_path):
    from cli_anything.script_extractor.core import project as proj_core
    from cli_anything.script_extractor.core.session import Session

    srt = tmp_path / "a.srt"
    srt.write_text("1\n00:00:00,500 --> 00:00:01,000\nHi\n", encoding="utf-8")
    sess = Session()
    try:
        proj_core.attach_captions(sess, str(srt), track_name="C9")
        assert False, "Expected ValueError"
    except ValueError as ex:
        assert "C9" in str(ex)


def test_settings_controls_share_ai_tab_width_and_never_overflow():
    """Ô nhập ở mọi tab Cài đặt rộng bằng tab Cấu hình AI, không bị cắt và không tràn khung kể cả ở cỡ cửa sổ nhỏ nhất."""
    from PySide6.QtWidgets import QApplication, QFrame, QKeySequenceEdit, QScrollArea

    from src.ui.components.segmented_control import SegmentedControl
    from src.ui.components.system_settings_dialog import SETTINGS_PAGES, SystemSettingsDialog
    from src.ui.panels.whisper_panel import AI_CONTROL_W

    app = QApplication.instance() or QApplication([])
    dlg = SystemSettingsDialog(None, ai_panel=None, start_page=0)
    try:
        dlg.resize(dlg.minimumSize())
        dlg.show()
        for idx in range(len(SETTINGS_PAGES)):
            dlg._on_nav_changed(idx)
            app.processEvents()
            page = dlg.pages.widget(idx)
            for card in page.findChildren(QFrame, "settingsCard"):
                for i in range(card.layout().count()):
                    control = dlg._row_control(card.layout().itemAt(i).widget())
                    if isinstance(control, dlg.WIDENABLE_CONTROLS):
                        assert control.width() == AI_CONTROL_W, (SETTINGS_PAGES[idx], control)
                    if isinstance(control, SegmentedControl):
                        assert all(control.rect().contains(b.geometry()) for b in control.group.buttons())  # nút không bị cắt
            if isinstance(page, QScrollArea):
                assert page.widget().width() <= page.viewport().width(), SETTINGS_PAGES[idx]
        assert dlg.findChildren(QKeySequenceEdit)  # tab Phím tắt (từng tràn mép phải) đã thực sự được dựng
    finally:
        dlg.close()
        dlg.deleteLater()
        app.processEvents()


def test_save_and_load_project_preserves_translation_caption_tracks(tmp_path):
    """Lưu & mở lại .sesproj phải giữ nguyên toàn bộ các track phụ đề/bản dịch (C1/C2/C3...) không cần tệp SRT riêng."""
    from src.core.types import SubtitleBlock, Word

    seq = Sequence("Demo")
    seq.caption_main.subtitle_blocks = [
        SubtitleBlock("00:00:00,000", "00:00:02,000", "Xin chào", words=[Word(0.0, 0.5, "Xin")]),
    ]
    t_en = seq.add_track("caption")
    t_en.caption_language = "en"
    t_en.subtitle_blocks = [
        SubtitleBlock("00:00:00,000", "00:00:02,000", "Hello", source="translate:en", locked=True),
    ]
    t_ja = seq.add_track("caption")
    t_ja.caption_language = "ja"
    t_ja.subtitle_blocks = [
        SubtitleBlock("00:00:00,000", "00:00:02,000", "こんにちは", source="translate:ja", disabled=True),
    ]
    seq.set_active_caption_track(t_en)

    proj = tmp_path / "translated.sesproj"
    assert project_service.save_project(str(proj), [], {}, seq)
    loaded = project_service.load_project(str(proj))
    assert loaded is not None

    r_seq = loaded["timeline"]
    caps = {t.name: t for t in r_seq.caption_tracks()}
    assert set(caps.keys()) == {"C1", "C2", "C3"}
    assert [b.text for b in caps["C1"].subtitle_blocks] == ["Xin chào"]
    assert caps["C1"].subtitle_blocks[0].words and caps["C1"].subtitle_blocks[0].words[0].word == "Xin"
    assert caps["C2"].caption_language == "en"
    assert [b.text for b in caps["C2"].subtitle_blocks] == ["Hello"]
    assert caps["C2"].subtitle_blocks[0].locked is True
    assert caps["C3"].caption_language == "ja"
    assert [b.text for b in caps["C3"].subtitle_blocks] == ["こんにちは"]
    assert caps["C3"].subtitle_blocks[0].disabled is True
    assert r_seq.active_caption_track.name == "C2"


def test_main_window_ctrl_s_and_reopen_preserves_translated_tracks(tmp_path, monkeypatch):
    """Ctrl+S khi đang đứng ở track dịch (C2) lưu đủ C1/C2 vào .sesproj, không ghi đè SRT gốc của C1, và mở lại còn nguyên."""
    import wave
    from src.core.types import SubtitleBlock
    from src.ui.main_window import AppWindow

    app = QApplication.instance() or QApplication([])
    root = tmp_path / "StudioProjects"
    root.mkdir()
    monkeypatch.setattr(project_service, "projects_root", lambda: str(root))

    wav_path = tmp_path / "clip.wav"
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(b"\x00\x00" * 32000)
    srt_path = tmp_path / "clip.srt"
    srt_path.write_text("1\n00:00:00,000 --> 00:00:01,500\nCâu gốc tiếng Việt\n", encoding="utf-8")

    proj_file = project_service.create_project_folder("Test Trans Save")
    win = AppWindow()
    try:
        win.project_path = proj_file
        win.queue_panel.import_paths([str(wav_path)])
        win._set_timeline_media([str(wav_path)])

        seq = win.media_studio.timeline_sequence
        t_en = seq.add_track("caption")
        t_en.caption_language = "en"
        t_en.subtitle_blocks = [
            SubtitleBlock("00:00:00,000", "00:00:01,500", "Original English line", source="translate:en"),
        ]
        seq.set_active_caption_track(t_en)
        win._on_caption_track_focused(t_en)
        # Sửa nhẹ bản dịch trên C2 rồi bấm Ctrl+S (_save_all)
        win.script_editor_panel.vm.replace_block_texts({0: "Edited English line"})
        assert win.script_editor_panel.vm.is_dirty is True
        win._save_all()

        assert win.script_editor_panel.vm.is_dirty is False
        # SRT gốc của clip không bị bản dịch C2 ghi đè
        assert "Câu gốc tiếng Việt" in srt_path.read_text(encoding="utf-8")

        # Mở lại dự án trên một cửa sổ mới hoàn toàn (giả lập thoát app và mở lại)
        data = project_service.load_project(proj_file)
        assert data is not None
        win2 = AppWindow()
        try:
            win2._apply_opened_project_inner(proj_file, data)

            reopened_seq = win2.media_studio.timeline_sequence
            caps = {t.name: t for t in reopened_seq.caption_tracks()}
            assert [b.text for b in caps["C1"].subtitle_blocks] == ["Câu gốc tiếng Việt"]
            assert [b.text for b in caps["C2"].subtitle_blocks] == ["Edited English line"]
            assert caps["C2"].caption_language == "en"
            assert reopened_seq.active_caption_track.name == "C2"
            assert [b.text for b in win2.script_editor_panel.vm.blocks] == ["Edited English line"]
            assert win2.media_studio.audio_station.timeline_canvas.sub_texts == ["Edited English line"]
        finally:
            win2.close()
            win2.deleteLater()
            app.processEvents()
    finally:
        win.close()
        win.deleteLater()
        app.processEvents()
