# -*- coding: utf-8 -*-
from PySide6.QtWidgets import QMenu
from src.processors.subtitle_translator import TARGET_LANGUAGES, target_language
from src.ui.icons import get_icon
from src.ui.components.menu_text import EMPTY, NEED_TWO, NO_IO, RECOMMENDED


def populate_caption_edit_menu(
    menu: QMenu,
    scopes: dict,
    on_action,
    can_cut_at_playhead: bool = False,
    cut_shortcut: str = "C",
    merge_shortcut: str = "Ctrl+J",
    is_locked: bool = False,
    snap_gap_ms: int = 800,
    translate_language: str = "en",
    show_spellcheck: bool = True,
):
    """
    Dựng các thao tác biên tập phụ đề dùng chung giữa Caption Track và Tab Biên tập kịch bản:
    - Cắt khối tại playhead
    - Gộp khối phụ đề (tự nhận diện đang chọn / vùng In-Out)
    - Snap khít phụ đề (< 800ms)
    - Tái cấu trúc (Rechunk)
    - Dịch phụ đề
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

    # Luôn hiện đủ phạm vi; mục chưa đủ điều kiện thì mờ kèm lý do thay vì biến mất
    merge_sub = QMenu("Gộp phụ đề", menu)
    merge_sub.setIcon(get_icon("link", "text_secondary"))
    if selected:
        sel_lbl = f"{selected_label} {RECOMMENDED}" if can_merge_sel else f"{selected_label} {NEED_TWO}"
        act_ms = merge_sub.addAction(
            f"{sel_lbl}{merge_suffix if can_merge_sel else ''}",
            lambda: on_action("merge", set(selected), selected_label),
        )
        act_ms.setEnabled(can_merge_sel and not is_locked)
    io_merge_lbl = (f"In/Out ({in_out_span}, {len(in_out)} câu)" if can_merge_io
                    else (f"In/Out {NEED_TWO}" if has_io else f"In/Out {NO_IO}"))
    act_mi = merge_sub.addAction(
        f"{io_merge_lbl}{merge_suffix if (can_merge_io and not can_merge_sel) else ''}",
        lambda: on_action("merge", set(in_out), f"In/Out ({in_out_span})"),
    )
    act_mi.setEnabled(can_merge_io and not is_locked)
    menu.addMenu(merge_sub)

    snap_sub = QMenu(f"Snap khít (< {snap_gap_ms / 1000:.1f}s)", menu)
    snap_sub.setIcon(get_icon("minimize_2", "text_secondary"))
    snap_rec = "selected" if len(selected) >= 2 else ("in_out" if len(in_out) >= 2 else "all")
    snap_items = []
    if selected:
        snap_items.append(("selected",
                           selected_label if len(selected) >= 2 else f"{selected_label} {NEED_TWO}",
                           set(selected), len(selected) >= 2, selected_label))
    snap_items.append(("in_out",
                       f"In/Out ({len(in_out)} câu)" if len(in_out) >= 2
                       else (f"In/Out {NEED_TWO}" if has_io else f"In/Out {NO_IO}"),
                       set(in_out), len(in_out) >= 2, f"In/Out ({in_out_span})"))
    snap_items.append(("all", f"Toàn bộ ({all_count} câu)", None, all_count >= 2, "toàn bộ"))
    snap_items.sort(key=lambda item: 0 if (item[0] == snap_rec and item[3]) else 1)
    snap_modes = (
        ("out", "Snap Out (Kéo đuôi)"),
        ("in", "Snap In (Kéo đầu)"),
        ("center", "Snap Center (Gặp giữa)"),
    )
    for mode_key, mode_label in snap_modes:
        mode_menu = QMenu(mode_label, snap_sub)
        for key, label, indices, enabled, info in snap_items:
            text = f"{label} {RECOMMENDED}" if (key == snap_rec and enabled) else label
            act = mode_menu.addAction(
                text,
                lambda _checked=False, mk=mode_key, idx=indices, inf=info: on_action(f"snap:{mk}", idx, inf),
            )
            act.setEnabled(enabled and not is_locked)
        snap_sub.addMenu(mode_menu)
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
            f"In/Out {EMPTY}" if has_io else f"In/Out {NO_IO}"
        )
        act_io_rc.setEnabled(False)
    if is_locked:
        rechunk_sub.setEnabled(False)
    menu.addMenu(rechunk_sub)

    cur_code, cur_label = target_language(translate_language)
    act_translate = menu.addAction(
        get_icon("globe", "text_secondary"),
        f"Dịch sang {cur_label} ({smart_label})",
        lambda: on_action("translate", smart_indices, smart_label),
    )
    if is_locked:
        act_translate.setEnabled(False)

    lang_sub = QMenu(f"Dịch sang ngôn ngữ khác ({smart_label})", menu)
    lang_sub.setIcon(get_icon("globe", "text_secondary"))
    for code, lang_label in TARGET_LANGUAGES:
        act_lang = lang_sub.addAction(
            lang_label,
            lambda _checked=False, c=code: on_action(f"translate:{c}", smart_indices, smart_label),
        )
        act_lang.setCheckable(True)
        act_lang.setChecked(code == cur_code)
    if is_locked:
        lang_sub.setEnabled(False)
    menu.addMenu(lang_sub)

    if show_spellcheck:
        act_spellcheck = menu.addAction(
            get_icon("check_circle", "text_secondary"),
            f"Sửa chính tả ({smart_label})",
            lambda: on_action("spellcheck", smart_indices, smart_label),
        )
        if is_locked:
            act_spellcheck.setEnabled(False)

    act_align_mms = menu.addAction(
        get_icon("waveform", "text_secondary"),
        f"Căn lại mốc từng từ ({smart_label})",
        lambda: on_action("align_mms", smart_indices, smart_label),
    )
    if is_locked:
        act_align_mms.setEnabled(False)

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
