# -*- coding: utf-8 -*-
from PySide6.QtWidgets import QMenu
from src.ui.icons import get_icon


def populate_caption_edit_menu(
    menu: QMenu,
    scopes: dict,
    on_action,
    can_cut_at_playhead: bool = False,
    cut_shortcut: str = "C",
    merge_shortcut: str = "Ctrl+J",
    is_locked: bool = False,
):
    """
    Dựng các thao tác biên tập phụ đề dùng chung giữa Caption Track và Tab Biên tập kịch bản:
    - Cắt khối tại playhead
    - Gộp khối phụ đề (tự nhận diện đang chọn / vùng In-Out)
    - Snap khít phụ đề (< 800ms)
    - Tái cấu trúc (Rechunk)
    - Chuẩn hoá văn bản (kiểu chữ + dọn từ đệm)
    """
    all_count = scopes.get("all_count", 0)
    if all_count <= 0:
        return

    selected = scopes.get("selected") or set()
    selected_label = scopes.get("selected_label") or ""
    in_out = scopes.get("in_out") or set()
    in_out_span = scopes.get("in_out_span") or ""
    has_io = bool(scopes.get("has_in_out"))

    if can_cut_at_playhead:
        cut_suffix = f"\t{cut_shortcut}" if cut_shortcut else ""
        act_cut = menu.addAction(
            get_icon("scissors", "text_secondary"),
            f"Cắt tại playhead{cut_suffix}",
            lambda: on_action("cut_playhead", None, "tại playhead"),
        )
        if is_locked:
            act_cut.setEnabled(False)

    merge_suffix = f"\t{merge_shortcut}" if merge_shortcut else ""
    can_merge_sel = len(selected) >= 2
    can_merge_io = len(in_out) >= 2
    if can_merge_sel and can_merge_io and selected != in_out:
        merge_sub = QMenu("Gộp phụ đề", menu)
        merge_sub.setIcon(get_icon("link", "text_secondary"))
        merge_sub.addAction(
            f"{selected_label} (Đề xuất){merge_suffix}",
            lambda: on_action("merge", set(selected), selected_label),
        )
        merge_sub.addAction(
            f"In/Out ({in_out_span}, {len(in_out)} câu)",
            lambda: on_action("merge", set(in_out), f"In/Out ({in_out_span})"),
        )
        if is_locked:
            merge_sub.setEnabled(False)
        menu.addMenu(merge_sub)
    elif can_merge_sel:
        act_m1 = menu.addAction(
            get_icon("link", "text_secondary"),
            f"Gộp ({selected_label}){merge_suffix}",
            lambda: on_action("merge", set(selected), selected_label),
        )
        if is_locked:
            act_m1.setEnabled(False)
    elif can_merge_io:
        act_m2 = menu.addAction(
            get_icon("link", "text_secondary"),
            f"Gộp In/Out ({len(in_out)} câu)",
            lambda: on_action("merge", set(in_out), f"In/Out ({in_out_span})"),
        )
        if is_locked:
            act_m2.setEnabled(False)

    if all_count >= 2:
        snap_sub = QMenu("Snap khít (< 0.8s)", menu)
        snap_sub.setIcon(get_icon("minimize_2", "text_secondary"))
        snap_items = []
        if len(selected) >= 2:
            snap_items.append(("selected", selected_label, set(selected), selected_label, True))
        if len(in_out) >= 2:
            io_lbl = f"In/Out ({len(in_out)} câu)"
            snap_items.append(("in_out", io_lbl, set(in_out), io_lbl, True))
        snap_items.append(("all", f"Toàn bộ ({all_count} câu)", None, "toàn bộ", True))

        rec_key = "selected" if len(selected) >= 2 else ("in_out" if len(in_out) >= 2 else "all")
        snap_items.sort(key=lambda item: 0 if item[0] == rec_key else 1)
        for key, label, indices, info, enabled in snap_items:
            text = f"{label} (Đề xuất)" if key == rec_key else label
            act = snap_sub.addAction(
                text,
                lambda _checked=False, idx=indices, inf=info: on_action("snap", idx, inf),
            )
            act.setEnabled(enabled and not is_locked)
        if len(in_out) < 2:
            act_io_disabled = snap_sub.addAction(
                "In/Out (cần ≥ 2 câu)" if has_io else "In/Out (chưa đặt I/O)"
            )
            act_io_disabled.setEnabled(False)
        if is_locked:
            snap_sub.setEnabled(False)
        menu.addMenu(snap_sub)

    if selected:
        smart_indices = set(selected)
        smart_label = selected_label
    elif in_out:
        smart_indices = set(in_out)
        smart_label = f"In/Out ({len(in_out)} câu)"
    else:
        smart_indices = None
        smart_label = f"Toàn bộ ({all_count} câu)"

    rechunk_sub = QMenu("Chia lại câu", menu)
    rechunk_sub.setIcon(get_icon("layers", "text_secondary"))
    rechunk_items = []
    if selected:
        rechunk_items.append(("selected", selected_label, set(selected), True))
    if in_out:
        rechunk_items.append(("in_out", f"In/Out ({len(in_out)} câu)", set(in_out), True))
    rechunk_items.append(("all", f"Toàn bộ ({all_count} câu)", None, True))
    rec_rechunk = "selected" if selected else ("in_out" if in_out else "all")
    rechunk_items.sort(key=lambda item: 0 if item[0] == rec_rechunk else 1)
    for key, label, indices, enabled in rechunk_items:
        text = f"{label} (Đề xuất)" if key == rec_rechunk else label
        act = rechunk_sub.addAction(
            text,
            lambda _checked=False, idx=indices, k=key: on_action("rechunk", idx, k),
        )
        act.setEnabled(enabled and not is_locked)
    if not in_out:
        act_io_rc = rechunk_sub.addAction(
            "In/Out (chưa có câu)" if has_io else "In/Out (chưa đặt I/O)"
        )
        act_io_rc.setEnabled(False)
    if is_locked:
        rechunk_sub.setEnabled(False)
    menu.addMenu(rechunk_sub)

    # Một bấm: preset áp dụng ngay trên phạm vi đề xuất (đang chọn → In/Out → toàn bộ), không mở hộp thoại.
    from src.ui.panels.scripteditor.rechunk_dialog import QUICK_RECHUNK_LABELS
    quick_sub = QMenu(f"Tái cấu trúc nhanh ({smart_label})", menu)
    quick_sub.setIcon(get_icon("sparkles", "text_secondary"))
    for kind, label in QUICK_RECHUNK_LABELS:
        act_quick = quick_sub.addAction(
            label,
            lambda _checked=False, k=kind: on_action(f"rechunk_quick:{k}", smart_indices, smart_label),
        )
        act_quick.setEnabled(not is_locked)
    menu.addMenu(quick_sub)

    text_sub = QMenu(f"Kiểu chữ ({smart_label})", menu)
    text_sub.setIcon(get_icon("type", "text_secondary"))
    text_sub.addAction(
        "Viết hoa đầu câu",
        lambda: on_action("case_sentence", smart_indices, smart_label),
    )
    text_sub.addAction(
        "Viết Hoa Từng Từ",
        lambda: on_action("case_title", smart_indices, smart_label),
    )
    text_sub.addAction(
        "VIẾT HOA",
        lambda: on_action("case_upper", smart_indices, smart_label),
    )
    text_sub.addAction(
        "viết thường",
        lambda: on_action("case_lower", smart_indices, smart_label),
    )
    text_sub.addSeparator()
    text_sub.addAction(
        "Dọn từ đệm (ờ, ừm...)",
        lambda: on_action("clean_fillers", smart_indices, smart_label),
    )
    if is_locked:
        text_sub.setEnabled(False)
    menu.addMenu(text_sub)
