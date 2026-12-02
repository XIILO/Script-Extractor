# -*- coding: utf-8 -*-
import os
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QLineEdit,
    QFileDialog, QFrame
)
from PySide6.QtCore import Qt
from src.ui.components.segmented_control import SegmentedControl
from src.ui.components.apple_switch import AppleSwitch, make_switch_row


_FORMAT_SPECS = (
    ("srt", "SRT", "Chuẩn dựng phim Premiere Pro, DaVinci Resolve, YouTube"),
    ("vtt", "VTT", "Chuẩn phát Web HTML5, Facebook, Vimeo"),
    ("txt", "TXT", "Văn bản thuần sạch, không kèm mốc thời gian"),
    ("json", "JSON", "Dữ liệu toạ độ từng mili-giây cho lập trình"),
)


class ScriptExportDialog(QDialog):
    """Hộp thoại Xuất & Lưu Kịch Bản thiết kế gọn cho InlineCard."""

    def __init__(self, default_path: str = "", is_multi_clip: bool = False, clip_count: int = 1, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Xuất Kịch Bản")
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowContextHelpButtonHint)
        self.is_multi_clip = is_multi_clip
        self.clip_count = clip_count
        self._selected_format = "srt"
        self._output_path = default_path or os.path.join(os.path.expanduser("~"), "Desktop", "script.srt")
        self._build_ui()

    def _build_ui(self):
        main_lay = QVBoxLayout(self)
        main_lay.setContentsMargins(0, 0, 0, 0)
        main_lay.setSpacing(10)

        # 1. Phạm vi lưu (khi là Multi-clip)
        self.scope_seg: SegmentedControl | None = None
        if self.is_multi_clip:
            lbl_scope = QLabel("PHẠM VI LƯU", self)
            lbl_scope.setObjectName("inlineSectionLabel")
            main_lay.addWidget(lbl_scope)

            self.scope_seg = SegmentedControl(
                ["Gộp 1 tệp", "Mỗi clip 1 tệp"],
                button_height=32, expand=False, parent=self
            )
            self.scope_seg.group.button(0).setChecked(True)
            self.scope_seg.group.idToggled.connect(self._on_scope_changed)
            main_lay.addWidget(self.scope_seg, 0, Qt.AlignLeft)

        # 2. Định dạng xuất
        lbl_fmt = QLabel("ĐỊNH DẠNG", self)
        lbl_fmt.setObjectName("inlineSectionLabel")
        main_lay.addWidget(lbl_fmt)

        self.fmt_seg = SegmentedControl(
            [title for _k, title, _d in _FORMAT_SPECS],
            button_height=32, expand=False, parent=self
        )
        self.fmt_seg.group.button(0).setChecked(True)
        self.fmt_seg.group.idToggled.connect(self._on_format_changed)
        main_lay.addWidget(self.fmt_seg, 0, Qt.AlignLeft)

        self.lbl_fmt_desc = QLabel(_FORMAT_SPECS[0][2], self)
        self.lbl_fmt_desc.setObjectName("settingsHint")
        self.lbl_fmt_desc.setWordWrap(True)
        main_lay.addWidget(self.lbl_fmt_desc)

        # Tuỳ chọn riêng cho TXT: kèm khối metadata (Audio/Path/Createdate/Size/Length)
        self.chk_metadata = AppleSwitch(self)
        self.chk_metadata.setChecked(False)
        self.meta_row = make_switch_row(
            "Kèm metadata (Ctrl+M)",
            "Chỉ áp dụng cho TXT: thêm khối Audio / Path / Createdate / Size / Length trước nội dung, "
            "giống khi bật hiển thị metadata trong trình biên tập.",
            self.chk_metadata,
        )
        self.meta_row.setVisible(False)
        main_lay.addWidget(self.meta_row)

        # 3. Vị trí lưu tệp
        self.dest_container = QFrame(self)
        self.dest_container.setObjectName("inlineSubCard")
        self.dest_container.setAttribute(Qt.WA_StyledBackground, True)
        dest_lay = QVBoxLayout(self.dest_container)
        dest_lay.setContentsMargins(0, 0, 0, 0)
        dest_lay.setSpacing(6)

        lbl_dest = QLabel("VỊ TRÍ LƯU TỆP", self.dest_container)
        lbl_dest.setObjectName("inlineSectionLabel")
        dest_lay.addWidget(lbl_dest)

        path_row = QHBoxLayout()
        path_row.setContentsMargins(0, 0, 0, 0)
        path_row.setSpacing(6)
        self.txt_path = QLineEdit(self._output_path, self.dest_container)
        self.txt_path.setFixedHeight(30)
        path_row.addWidget(self.txt_path, 1)

        self.btn_browse = QPushButton("Chọn...", self.dest_container)
        self.btn_browse.setCursor(Qt.PointingHandCursor)
        self.btn_browse.setFixedSize(64, 30)
        self.btn_browse.clicked.connect(self._browse_location)
        path_row.addWidget(self.btn_browse)
        dest_lay.addLayout(path_row)
        main_lay.addWidget(self.dest_container)

        # 4. Nút hành động
        btn_bar = QHBoxLayout()
        btn_bar.setContentsMargins(0, 2, 0, 0)
        btn_bar.setSpacing(8)
        btn_bar.addStretch(1)

        self.btn_cancel = QPushButton("Hủy", self)
        self.btn_cancel.setCursor(Qt.PointingHandCursor)
        self.btn_cancel.setFixedHeight(32)
        self.btn_cancel.clicked.connect(self.reject)
        btn_bar.addWidget(self.btn_cancel)

        self.btn_save = QPushButton("Xuất kịch bản", self)
        self.btn_save.setObjectName("primaryButton")
        self.btn_save.setDefault(True)
        self.btn_save.setCursor(Qt.PointingHandCursor)
        self.btn_save.setFixedHeight(32)
        self.btn_save.setMinimumWidth(110)
        self.btn_save.clicked.connect(self.accept)
        btn_bar.addWidget(self.btn_save)

        main_lay.addLayout(btn_bar)

    def _on_scope_changed(self, btn_id: int, checked: bool):
        if not checked:
            return
        is_sync_mode = (btn_id == 1)
        self.fmt_seg.setEnabled(not is_sync_mode)
        self.lbl_fmt_desc.setEnabled(not is_sync_mode)
        self.dest_container.setEnabled(not is_sync_mode)
        self.btn_save.setText("Đồng bộ ngay" if is_sync_mode else "Xuất kịch bản")
        self.meta_row.setVisible(not is_sync_mode and self._selected_format == "txt")

    def _on_format_changed(self, btn_id: int, checked: bool):
        if not checked or not (0 <= btn_id < len(_FORMAT_SPECS)):
            return
        fmt_key, _title, desc = _FORMAT_SPECS[btn_id]
        self._selected_format = fmt_key
        self.lbl_fmt_desc.setText(desc)
        self.meta_row.setVisible(fmt_key == "txt")
        cur_path = self.txt_path.text().strip()
        if cur_path:
            base, _ = os.path.splitext(cur_path)
            self.txt_path.setText(f"{base}.{fmt_key}")

    def _browse_location(self):
        fmt = self._selected_format
        filter_map = {
            "srt": "SubRip Subtitle (*.srt)",
            "vtt": "WebVTT Subtitle (*.vtt)",
            "txt": "Plain Text (*.txt)",
            "json": "JSON Data (*.json)",
        }
        target, _ = QFileDialog.getSaveFileName(
            self, "Chọn nơi lưu tệp kịch bản", self.txt_path.text(), filter_map.get(fmt, "All Files (*.*)")
        )
        if target:
            self.txt_path.setText(target)

    def get_export_action(self) -> tuple[str, str, str, bool]:
        """
        Trả về (action_type, format, destination_path, include_metadata):
        - action_type: 'save_file' | 'sync_sidecars'
        - include_metadata: chỉ có ý nghĩa với TXT
        """
        if self.is_multi_clip and self.scope_seg is not None and self.scope_seg.group.checkedId() == 1:
            return ("sync_sidecars", "srt", "", False)
        return ("save_file", self._selected_format, self.txt_path.text().strip(),
                bool(self.chk_metadata.isChecked() and self._selected_format == "txt"))
