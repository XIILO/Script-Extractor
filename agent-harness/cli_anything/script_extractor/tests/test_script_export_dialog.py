# -*- coding: utf-8 -*-
import os
import sys
from pathlib import Path

from PySide6.QtWidgets import QApplication

REPO_ROOT = Path(__file__).resolve().parents[4]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def _ensure_qapp():
    return QApplication.instance() or QApplication([])


def test_script_export_dialog_single_clip_formats_and_metadata(tmp_path):
    _ensure_qapp()
    from src.ui.components.script_export_dialog import ScriptExportDialog

    default_srt = str(tmp_path / "demo.srt")
    diag = ScriptExportDialog(default_path=default_srt, is_multi_clip=False, clip_count=1)
    diag.show()

    assert diag.scope_seg is None
    assert not diag.meta_row.isVisible()
    assert diag.get_export_action() == ("save_file", "srt", default_srt, False)

    # Switch to TXT -> shows metadata option and updates extension
    diag.fmt_seg.group.button(2).setChecked(True)
    assert diag.meta_row.isVisible()
    diag.chk_metadata.setChecked(True)
    assert diag.get_export_action() == ("save_file", "txt", str(tmp_path / "demo.txt"), True)

    # Switch to JSON -> hides metadata option and ignores chk_metadata
    diag.fmt_seg.group.button(3).setChecked(True)
    assert not diag.meta_row.isVisible()
    assert diag.get_export_action() == ("save_file", "json", str(tmp_path / "demo.json"), False)
    diag.close()
    diag.deleteLater()
    QApplication.processEvents()


def test_script_export_dialog_multi_clip_scope_and_inline_card(tmp_path):
    _ensure_qapp()
    from src.ui.components.inline_card import InlineCard
    from src.ui.components.script_export_dialog import ScriptExportDialog

    card = InlineCard()
    default_srt = str(tmp_path / "merged_script.srt")
    diag = ScriptExportDialog(default_path=default_srt, is_multi_clip=True, clip_count=3)
    card.present(diag, icon="save")

    assert diag.scope_seg is not None
    assert diag.path_row_widget.isVisible()
    assert not diag.sync_info_box.isVisible()

    # Switch to "Mỗi clip 1 tệp" -> sync sidecars mode
    diag.scope_seg.group.button(1).setChecked(True)
    assert not diag.fmt_seg.isEnabled()
    assert not diag.path_row_widget.isVisible()
    assert diag.sync_info_box.isVisible()
    assert diag.btn_save.text() == "Đồng bộ ngay"
    assert diag.get_export_action() == ("sync_sidecars", "srt", "", False)

    # Switch back to "Gộp 1 tệp"
    diag.scope_seg.group.button(0).setChecked(True)
    assert diag.fmt_seg.isEnabled()
    assert diag.path_row_widget.isVisible()
    assert not diag.sync_info_box.isVisible()
    assert diag.btn_save.text() == "Xuất kịch bản"
    card.cancel()
    card.deleteLater()
    QApplication.processEvents()
