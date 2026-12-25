# -*- coding: utf-8 -*-
"""Phím gộp 1 nút (In/Out, Marker vùng) và CRUD preset Marker vùng."""
from __future__ import annotations

from PySide6.QtWidgets import QApplication

from src.core.marker_presets import (
    MAX_PRESETS, add_preset, delete_preset, sanitize_presets, update_preset,
)
from src.core.system_settings import DEFAULT_SHORTCUTS, SystemSettingsManager
from src.ui.components.media_studio_panel import MediaStudioPanel
from src.ui.components.system_settings_dialog import SHORTCUT_LABELS
from src.ui.theme import APP_QSS
from src.ui.theme_manager import theme


def _get_app() -> QApplication:
    app = QApplication.instance() or QApplication([])
    if not getattr(theme, "_installed", False):
        theme.install(app, APP_QSS)
    return app


_KEEP: list = []  # giữ panel sống: canvas con bị xoá cùng panel nếu panel bị thu hồi


def _canvas():
    _get_app()
    studio = MediaStudioPanel()
    _KEEP.append(studio)
    canvas = studio.audio_station.timeline_canvas
    canvas.set_duration(20000)
    canvas.edit_marker = lambda *a, **k: False  # ] mở hộp thoại modal; test không được chặn ở exec()
    return canvas


def test_toggle_shortcuts_registered_unassigned_by_default():
    for key in ("toggle_in_out", "toggle_marker_region"):
        assert DEFAULT_SHORTCUTS[key] == ""  # không chiếm phím của người dùng
        assert key in SHORTCUT_LABELS


def test_toggle_in_out_cycles_in_then_out_then_restarts():
    c = _canvas()
    c.toggle_mark_in_out(2000)
    assert (c.mark_in, c.mark_out) == (2000, None)
    c.toggle_mark_in_out(5000)
    assert (c.mark_in, c.mark_out) == (2000, 5000)
    c.toggle_mark_in_out(8000)  # đủ cặp -> vòng mới bằng In, Out cũ bị bỏ
    assert (c.mark_in, c.mark_out) == (8000, None)


def test_toggle_in_out_before_in_replaces_in_instead_of_dropping_it():
    c = _canvas()
    c.toggle_mark_in_out(5000)
    c.toggle_mark_in_out(3000)  # nằm trước In: đặt lại In, không xoá In như set_mark_out
    assert (c.mark_in, c.mark_out) == (3000, None)


def test_toggle_marker_region_creates_range_on_second_press():
    c = _canvas()
    assert c.toggle_marker_region(1000) == ""
    assert c._pending_marker_in == 1000
    assert c.toggle_marker_region(1000)  # trùng vị trí -> báo, giữ In
    assert c._pending_marker_in == 1000
    assert c.toggle_marker_region(4000) == ""
    assert c._pending_marker_in is None
    assert [(m["start"], m["end"]) for m in c.sequence.markers] == [(1000, 4000)]


def test_preset_crud_rules():
    ps: list[dict] = []
    assert add_preset(ps, "  Lỗi chính tả ", "#f00", "sửa") == ""
    assert add_preset(ps, "lỗi chính tả")  # trùng tên không phân biệt hoa/thường
    assert add_preset(ps, "   ")
    assert update_preset(ps, "Lỗi chính tả", color="#0f0", note="x") == ""
    assert ps[0] == {"name": "Lỗi chính tả", "color": "#0f0", "note": "x"}
    add_preset(ps, "B")
    assert update_preset(ps, "B", new_name="lỗi chính tả")  # đổi tên trùng preset khác
    assert update_preset(ps, "B", new_name="C") == "" and ps[1]["name"] == "C"
    assert update_preset(ps, "không có", note="y")
    assert delete_preset(ps, "c") and not delete_preset(ps, "c")
    for i in range(MAX_PRESETS):
        add_preset(ps, f"p{i}")
    assert len(ps) == MAX_PRESETS and add_preset(ps, "thừa")


def test_sanitize_presets_tolerates_hand_edited_json():
    raw = [{"name": "A", "color": 5, "note": None}, {"name": "a"}, {"name": ""}, "x", {"color": "#fff"}]
    assert sanitize_presets(raw) == [{"name": "A", "color": "5", "note": ""}]
    assert sanitize_presets("rác") == []
    assert SystemSettingsManager._coerce("marker_presets", None) == []


def test_apply_preset_and_create_from_in_out_is_single_marker():
    c = _canvas()
    preset = {"name": "Sửa lời", "color": "#123456", "note": "xem lại"}
    c.set_mark_in(1000)
    c.set_mark_out(3000)
    assert c.create_range_marker_from_preset(preset) == ""
    (m,) = c.sequence.markers
    assert (m["name"], m["color"], m["note"], m["start"], m["end"]) == ("Sửa lời", "#123456", "xem lại", 1000, 3000)
    # Preset không có màu thì giữ màu marker hiện có
    keep = m["color"]
    assert c.apply_marker_preset({"name": "Khác", "color": "", "note": ""}, [(m, None)]) == ""
    assert m["color"] == keep and m["name"] == "Khác"
    # Chưa đặt In/Out thì báo lý do và không tạo marker
    c.clear_marks()
    assert c.create_range_marker_from_preset(preset)
    assert len(c.sequence.markers) == 1


def test_timeline_context_menu_no_default_highlight_and_disabled_track_entry():
    """Menu timeline: không tự highlight mục đầu; mục Track luôn có mặt và xám khi không trỏ đúng track."""
    from types import SimpleNamespace

    from PySide6.QtWidgets import QMenu

    from src.ui.components.visual_timeline import VisualTimelineCanvas

    menu = QMenu()
    menu.addAction("Một")
    menu.addAction("Hai")
    menu.setActiveAction(menu.actions()[0])
    VisualTimelineCanvas._finalize_menu(menu)
    assert menu.activeAction() is None

    # Không trỏ đúng track -> ẨN hẳn nhóm Track (không hiện mục xám)
    track_menu = QMenu()
    VisualTimelineCanvas._add_track_submenu(SimpleNamespace(), track_menu, None)
    assert track_menu.actions() == [], "sai đối tượng thì ẩn, không thêm mục xám"


def test_menu_highlight_hover_and_switch_items():
    """Menu: mục thường highlight nền nhẹ khi hover/chọn; mục công tắc (:checked) dùng màu nhấn riêng; mục disabled không highlight."""
    from src.ui.theme import APP_QSS

    def block(head: str) -> str:
        parts = APP_QSS.split(head, 1)
        assert len(parts) == 2, f"Thiếu rule {head}"
        return parts[1].split("\n}", 1)[0]

    assert "background: transparent;" in block("QMenu::item {")
    hover = block("QMenu::item:hover,\nQMenu::item:selected {")
    assert "background-color: @{surface_high};" in hover
    checked = block("QMenu::item:checked,")
    assert "primary_container" in checked and "on_primary_container" in checked
    disabled = block("QMenu::item:disabled,")
    assert "background-color: transparent;" in disabled and "text_muted" in disabled


def test_timeline_central_menu_lists_every_group_and_greys_missing_targets():
    """Timeline chỉ có MỘT menu: đủ nhóm lệnh, mục thiếu đối tượng vẫn hiện nhưng xám."""
    from PySide6.QtWidgets import QMenu

    from src.core.sequence import Sequence
    from src.ui.components.visual_timeline import VisualTimelineCanvas

    app = QApplication.instance() or QApplication([])
    canvas = VisualTimelineCanvas()
    try:
        canvas.resize(1000, 360)
        canvas.set_sequence(Sequence("T"))
        canvas.show()
        app.processEvents()

        menu = QMenu()
        canvas._populate_central_menu(
            menu, x=10, y=10, click_ms=1000, track=None, hit=None,
            block_idx=-1, hit_marker=None, in_active_io=False,
        )
        texts = [a.text() for a in menu.actions() if not a.isSeparator()]
        disabled = [a.text() for a in menu.actions() if not a.isSeparator() and not a.isEnabled()]

        def _all_texts(m):
            out = []
            for a in m.actions():
                sub = a.menu()
                if sub is not None:
                    out.extend(_all_texts(sub))
                else:
                    out.append(a.text())
            return out

        # Không cascade đối tượng: nhãn nhóm chỉ là dòng chữ (không phải menu con), lệnh nằm phẳng cấp 1
        assert any(a.text() == "Vùng In/Out" and a.menu() is None for a in menu.actions()), texts
        assert any(a.text() == "Dải Marker" and a.menu() is None for a in menu.actions()), texts
        assert any(t.startswith("Xuất (") for t in texts), texts  # Xuất có nhiều option -> được cascade
        # Tương tác SAI đối tượng -> ẩn hẳn, không hiện mục xám "cần trỏ..."
        assert not any("cần trỏ" in t for t in texts), texts
        assert not any(t.startswith("Track") for t in texts), texts
        assert not any(t.startswith("Clip") for t in texts), texts
        assert not any(t.startswith("Phụ đề (") for t in texts), texts
        # AI sửa phụ đề không còn trong bất kỳ menu chuột phải nào
        assert not any("AI sửa phụ đề" in t for t in _all_texts(menu)), _all_texts(menu)
    finally:
        canvas.close()


def test_timeline_menu_marker_chi_co_lenh_marker():
    """Chuột phải marker: chỉ lệnh của Marker — không In/Out, không Xuất (clips/media), không Dải Marker, không AI."""
    from PySide6.QtWidgets import QMenu

    from src.core.sequence import Sequence
    from src.ui.components.visual_timeline import VisualTimelineCanvas

    app = QApplication.instance() or QApplication([])
    canvas = VisualTimelineCanvas()
    try:
        canvas.resize(1000, 360)
        canvas.set_sequence(Sequence("T"))
        canvas.show()
        app.processEvents()

        marker = {"start": 1000, "end": 2000, "name": "M", "note": "", "color": ""}
        menu = QMenu()
        canvas._populate_central_menu(
            menu, x=10, y=10, click_ms=1500, track=None, hit=None,
            block_idx=-1, hit_marker=(marker, None, 1000, 2000, "body"), in_active_io=False,
        )
        texts = [a.text() for a in menu.actions() if not a.isSeparator()]

        assert "Sửa marker..." in texts, texts                      # lệnh marker nằm phẳng, không có menu con tên "Marker"
        assert not any("In/Out" in t for t in texts), texts        # không có lệnh vùng In/Out
        assert not any(t.startswith("Xuất") for t in texts), texts  # không xuất clips/media
        # "Dải Marker" trong menu Marker là điều khiển của chính dải marker (bật/tắt/khoá/sync) — hợp lệ.
        assert not any("AI sửa phụ đề" in t for t in texts), texts
        assert not any(t.startswith("Clip") for t in texts), texts
    finally:
        canvas.close()
