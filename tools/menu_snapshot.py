# -*- coding: utf-8 -*-
"""
Chụp / so sánh cây menu chuột phải của timeline để phát hiện hồi quy khi tái cấu trúc menu.

    .venv\\Scripts\\python.exe tools\\menu_snapshot.py --record
    .venv\\Scripts\\python.exe tools\\menu_snapshot.py

Vì sao cần: menu được dựng bởi ~9 hàm khác nhau, mỗi hàm tự quyết định ẩn/hiện/disable. Trước khi gom về một
chuẩn, phải có ảnh chụp "trước" để chứng minh mọi lệnh vẫn còn và chỉ đổi chỗ.
"""
from __future__ import annotations

import io
import json
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtWidgets import QApplication, QMenu  # noqa: E402

BASELINE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "regression", "menu_tree.json")
_app = None


def _tree(menu: QMenu, depth: int = 0) -> list:
    """Cây menu dạng [text, enabled, children]; bỏ separator, ghi rõ trạng thái tắt."""
    out = []
    for act in menu.actions():
        if act.isSeparator():
            continue
        node = [act.text().replace("\t", "  "), act.isEnabled()]
        if act.menu() is not None:
            node.append(_tree(act.menu(), depth + 1))
        out.append(node)
    return out


def _canvas():
    global _app
    _app = QApplication.instance() or QApplication([])
    from src.ui.components.visual_timeline import VisualTimelineCanvas
    c = VisualTimelineCanvas()
    c.sequence.audio_main.clips = [
        {"path": "a.mp4", "start_ms": 0, "end_ms": 30_000, "has_video": True, "has_audio": True},
        {"path": "b.mp4", "start_ms": 30_000, "end_ms": 60_000, "has_video": True, "has_audio": True},
    ]
    c.sub_blocks = [(0, 4_000), (4_500, 9_000), (30_000, 34_000)]
    c.sub_disabled = []
    c.duration_ms = 60_000
    return c


def _scenarios() -> dict:
    c = _canvas()
    out = {}

    # 1. Chỗ trống trên track, chưa có In/Out
    c.clear_marks()
    m = QMenu()
    c._add_track_submenu(m, c.sequence.audio_main, inline=True)
    c._add_timeline_export_menu(m)
    c._add_in_out_submenu(m, click_ms=5_000)
    c._add_marker_lane_submenu(m)
    out["track_trong_chua_io"] = _tree(m)

    # 2. Thước đo, bấm trong vùng In/Out (In/Out nằm thẳng cấp 1)
    c.mark_in, c.mark_out = 5_000, 25_000
    m = QMenu()
    c._add_in_out_submenu(m, click_ms=15_000, inline=True)
    c._add_marker_lane_submenu(m, inline=False)
    out["thuoc_trong_io"] = _tree(m)

    # 3. Chỗ trống trên track, đã có In/Out (In/Out là menu con)
    m = QMenu()
    c._add_timeline_export_menu(m)
    c._add_in_out_submenu(m, click_ms=15_000)
    c._add_language_regions_menu(m)
    out["track_trong_co_io"] = _tree(m)

    # 4. Chuột phải lên khối phụ đề trên timeline (inline: lệnh của khối nằm thẳng cấp 1)
    m = QMenu()
    c._add_caption_edit_menu(m, inline_primary=True, is_locked=False)
    out["khoi_phu_de_inline"] = _tree(m)

    # 5. Tạo phụ đề cho clip đang chọn
    m = QMenu()
    c._add_generate_menu(m, clip_paths=["a.mp4"])
    out["tao_phu_de_clip"] = _tree(m)

    # 6. Chọn 2 khối phụ đề (mục đề xuất phải đứng đầu)
    c._set_selection([], {0, 1})
    m = QMenu()
    c._add_caption_edit_menu(m, inline_primary=True, is_locked=False)
    out["khoi_phu_de_chon_2"] = _tree(m)

    # 7. Đang khoá chỉnh sửa
    m = QMenu()
    c._add_caption_edit_menu(m, inline_primary=True, is_locked=True)
    out["khoi_phu_de_khoa"] = _tree(m)

    return out


def main(argv: list[str]) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    data = _scenarios()
    current = json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True)

    if "--record" in argv:
        os.makedirs(os.path.dirname(BASELINE), exist_ok=True)
        with open(BASELINE, "w", encoding="utf-8", newline="\n") as f:
            f.write(current + "\n")
        print(f"Đã chụp {len(data)} kịch bản menu: {BASELINE}")
        return 0

    if not os.path.isfile(BASELINE):
        print(f"Chưa có baseline ({BASELINE}). Chạy lại với --record.")
        return 2
    with open(BASELINE, encoding="utf-8") as f:
        expected = f.read().rstrip("\n")
    if current == expected:
        print(f"OK: {len(data)} kịch bản menu giống baseline.")
        return 0

    import difflib
    print("HỒI QUY: cây menu khác baseline.")
    for line in list(difflib.unified_diff(expected.splitlines(), current.splitlines(),
                                          fromfile="baseline", tofile="hiện tại", lineterm=""))[:80]:
        print(line)
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
