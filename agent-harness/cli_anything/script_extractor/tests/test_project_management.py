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


def test_welcome_dashboard_rename_and_delete_signals(tmp_path):
    _app = QApplication.instance() or QApplication([])
    dash = WelcomeDashboard()
    p = tmp_path / "Demo" / "Demo.sesproj"
    p.parent.mkdir(parents=True)
    p.write_text("{}", encoding="utf-8")

    dash.set_recent_projects([{"path": str(p), "name": "Demo", "modified": "05/12/2026 22:20"}])
    assert len(dash._row_cards) == 1
    card = dash._row_cards[0]

    renamed = []
    deleted = []
    dash.rename_project_requested.connect(renamed.append)
    dash.delete_project_requested.connect(deleted.append)

    card.btn_rename.click()
    card.btn_delete.click()
    assert renamed == [str(p)]
    assert deleted == [str(p)]

    # Kiểm tra inline card hỗ trợ chế độ đổi tên dự án
    accepted = []
    form = NameForm("Đổi tên dự án", "Đổi tên", "Demo", ok_text="Lưu tên")
    dash.inline_card.present(form, on_accept=lambda f: accepted.append(f.value()),
                             title="Đổi tên dự án", icon_name="edit", hint="Đổi tên từ 'Demo'", ok_text="Lưu tên")
    assert dash.inline_card.btn_confirm.text() == "Lưu tên"
    dash.inline_card.edit.setText("Demo Moi")
    dash.inline_card._handle_confirm()
    assert accepted == ["Demo Moi"]

    dash.close()
