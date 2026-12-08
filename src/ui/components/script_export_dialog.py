# -*- coding: utf-8 -*-
import os
import weakref
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QLineEdit,
    QFileDialog, QFrame, QWidget
)
from PySide6.QtCore import Qt, QSize
from src.ui.components.segmented_control import SegmentedControl
from src.ui.components.apple_switch import AppleSwitch
from src.ui.icons import get_icon
from src.ui.theme_manager import theme


_FORMAT_SPECS = (
    ("srt", "SRT", "Chuẩn dựng phim Premiere Pro, DaVinci Resolve, YouTube"),
    ("vtt", "VTT", "Chuẩn phát Web HTML5, Facebook, Vimeo"),
    ("txt", "TXT", "Văn bản thuần sạch, không kèm mốc thời gian"),
    ("json", "JSON", "Dữ liệu toạ độ từng mili-giây cho lập trình"),
)


class ScriptExportDialog(QDialog):
    """Hộp thoại Xuất & Lưu Kịch Bản thiết kế cân đối cho InlineCard."""

    def __init__(self, default_path: str = "", is_multi_clip: bool = False, clip_count: int = 1, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Xuất Kịch Bản")
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowContextHelpButtonHint)
        self.is_multi_clip = is_multi_clip
        self.clip_count = clip_count
        self._selected_format = "srt"
        self._output_path = default_path or os.path.join(os.path.expanduser("~"), "Desktop", "script.srt")
        self._build_ui()
        self_ref = weakref.ref(self)

        def _on_theme(_mode: str = ""):
            obj = self_ref()
            if obj is not None:
                try:
                    obj._refresh_icons()
                except RuntimeError:
                    pass

        self._theme_slot = _on_theme
        theme.theme_changed.connect(self._theme_slot)
        self.destroyed.connect(lambda *_: self._disconnect_theme_slot(self._theme_slot))

    @staticmethod
    def _disconnect_theme_slot(slot):
        try:
            theme.theme_changed.disconnect(slot)
        except (RuntimeError, TypeError):
            pass

    def _refresh_icons(self, _mode: str = ""):
        self.btn_browse.setIcon(get_icon("folder", "text_secondary", 14))
        self.btn_browse.setIconSize(QSize(14, 14))

    def _build_ui(self):
        main_lay = QVBoxLayout(self)
        main_lay.setContentsMargins(0, 2, 0, 0)
        main_lay.setSpacing(12)

        # 1. Phạm vi lưu (khi là Multi-clip)
        self.scope_seg: SegmentedControl | None = None
        if self.is_multi_clip:
            scope_sec = QVBoxLayout()
            scope_sec.setContentsMargins(0, 0, 0, 0)
            scope_sec.setSpacing(5)

            scope_hdr = QHBoxLayout()
            scope_hdr.setContentsMargins(0, 0, 0, 0)
            scope_hdr.setSpacing(6)
            lbl_scope = QLabel("PHẠM VI LƯU", self)
            lbl_scope.setObjectName("inlineSectionLabel")
            scope_hdr.addWidget(lbl_scope)
            scope_hdr.addStretch(1)

            lbl_cnt = QLabel(f"{self.clip_count} clip", self)
            lbl_cnt.setObjectName("exportScopeCount")
            scope_hdr.addWidget(lbl_cnt)
            scope_sec.addLayout(scope_hdr)

            self.scope_seg = SegmentedControl(
                ["Gộp 1 tệp", "Mỗi clip 1 tệp"],
                button_height=30, expand=True, parent=self
            )
            self.scope_seg.group.button(0).setChecked(True)
            self.scope_seg.group.idToggled.connect(self._on_scope_changed)
            scope_sec.addWidget(self.scope_seg)
            main_lay.addLayout(scope_sec)

        # 2. Định dạng xuất & tùy chọn đi kèm
        fmt_sec = QVBoxLayout()
        fmt_sec.setContentsMargins(0, 0, 0, 0)
        fmt_sec.setSpacing(6)

        lbl_fmt = QLabel("ĐỊNH DẠNG", self)
        lbl_fmt.setObjectName("inlineSectionLabel")
        fmt_sec.addWidget(lbl_fmt)

        self.fmt_seg = SegmentedControl(
            [title for _k, title, _d in _FORMAT_SPECS],
            button_height=30, expand=True, parent=self
        )
        self.fmt_seg.group.button(0).setChecked(True)
        self.fmt_seg.group.idToggled.connect(self._on_format_changed)
        fmt_sec.addWidget(self.fmt_seg)

        self.fmt_info_box = QFrame(self)
        self.fmt_info_box.setObjectName("exportInfoBox")
        self.fmt_info_box.setAttribute(Qt.WA_StyledBackground, True)
        info_lay = QVBoxLayout(self.fmt_info_box)
        info_lay.setContentsMargins(10, 8, 10, 8)
        info_lay.setSpacing(8)

        self.lbl_fmt_desc = QLabel(_FORMAT_SPECS[0][2], self.fmt_info_box)
        self.lbl_fmt_desc.setObjectName("settingsHint")
        self.lbl_fmt_desc.setWordWrap(True)
        info_lay.addWidget(self.lbl_fmt_desc)

        self._meta_divider = QFrame(self.fmt_info_box)
        self._meta_divider.setObjectName("exportDivider")
        self._meta_divider.setFrameShape(QFrame.NoFrame)
        self._meta_divider.setVisible(False)
        info_lay.addWidget(self._meta_divider)

        # Tuỳ chọn riêng cho TXT: kèm khối metadata (Audio/Path/Createdate/Size/Length)
        self.chk_metadata = AppleSwitch(self.fmt_info_box)
        self.chk_metadata.setChecked(False)
        self.meta_row = QWidget(self.fmt_info_box)
        meta_lay = QHBoxLayout(self.meta_row)
        meta_lay.setContentsMargins(0, 0, 0, 0)
        meta_lay.setSpacing(10)

        meta_text_col = QVBoxLayout()
        meta_text_col.setContentsMargins(0, 0, 0, 0)
        meta_text_col.setSpacing(1)
        lbl_meta_title = QLabel("Kèm metadata (Ctrl+M)", self.meta_row)
        lbl_meta_title.setObjectName("settingsRowTitle")
        lbl_meta_hint = QLabel("Thêm Audio / Path / Createdate / Size / Length đầu tệp TXT", self.meta_row)
        lbl_meta_hint.setObjectName("settingsHint")
        lbl_meta_hint.setWordWrap(True)
        meta_text_col.addWidget(lbl_meta_title)
        meta_text_col.addWidget(lbl_meta_hint)

        meta_lay.addLayout(meta_text_col, 1)
        meta_lay.addWidget(self.chk_metadata, 0, Qt.AlignRight | Qt.AlignVCenter)
        self.meta_row.setVisible(False)
        info_lay.addWidget(self.meta_row)

        fmt_sec.addWidget(self.fmt_info_box)
        main_lay.addLayout(fmt_sec)

        # 3. Vị trí lưu tệp (hoặc ghi chú đồng bộ sidecar khi xuất từng clip)
        self.dest_container = QFrame(self)
        self.dest_container.setObjectName("inlineSubCard")
        self.dest_container.setAttribute(Qt.WA_StyledBackground, True)
        dest_lay = QVBoxLayout(self.dest_container)
        dest_lay.setContentsMargins(0, 0, 0, 0)
        dest_lay.setSpacing(5)

        self.lbl_dest = QLabel("VỊ TRÍ LƯU TỆP", self.dest_container)
        self.lbl_dest.setObjectName("inlineSectionLabel")
        dest_lay.addWidget(self.lbl_dest)

        self.path_row_widget = QWidget(self.dest_container)
        path_row = QHBoxLayout(self.path_row_widget)
        path_row.setContentsMargins(0, 0, 0, 0)
        path_row.setSpacing(6)

        self.txt_path = QLineEdit(self._output_path, self.path_row_widget)
        self.txt_path.setPlaceholderText("Chọn đường dẫn lưu tệp kịch bản...")
        self.txt_path.setFixedHeight(32)
        path_row.addWidget(self.txt_path, 1)

        self.btn_browse = QPushButton("Chọn...", self.path_row_widget)
        self.btn_browse.setCursor(Qt.PointingHandCursor)
        self.btn_browse.setFixedHeight(32)
        self.btn_browse.setMinimumWidth(84)
        self.btn_browse.clicked.connect(self._browse_location)
        path_row.addWidget(self.btn_browse)
        dest_lay.addWidget(self.path_row_widget)

        self.sync_info_box = QFrame(self.dest_container)
        self.sync_info_box.setObjectName("exportInfoBox")
        self.sync_info_box.setAttribute(Qt.WA_StyledBackground, True)
        sync_lay = QHBoxLayout(self.sync_info_box)
        sync_lay.setContentsMargins(10, 8, 10, 8)
        sync_lay.setSpacing(8)
        self.lbl_sync_info = QLabel(
            f"Sẽ đồng bộ trực tiếp {self.clip_count} tệp .srt cạnh từng file media nguồn.",
            self.sync_info_box,
        )
        self.lbl_sync_info.setObjectName("exportSyncHint")
        self.lbl_sync_info.setWordWrap(True)
        sync_lay.addWidget(self.lbl_sync_info, 1)
        self.sync_info_box.setVisible(False)
        dest_lay.addWidget(self.sync_info_box)

        main_lay.addWidget(self.dest_container)

        # 4. Nút hành động
        btn_bar = QHBoxLayout()
        btn_bar.setContentsMargins(0, 2, 0, 0)
        btn_bar.setSpacing(8)
        btn_bar.addStretch(1)

        self.btn_cancel = QPushButton("Hủy", self)
        self.btn_cancel.setCursor(Qt.PointingHandCursor)
        self.btn_cancel.setFixedHeight(32)
        self.btn_cancel.setMinimumWidth(72)
        self.btn_cancel.clicked.connect(self.reject)
        btn_bar.addWidget(self.btn_cancel)

        self.btn_save = QPushButton("Xuất kịch bản", self)
        self.btn_save.setObjectName("primaryButton")
        self.btn_save.setDefault(True)
        self.btn_save.setCursor(Qt.PointingHandCursor)
        self.btn_save.setFixedHeight(32)
        self.btn_save.setMinimumWidth(120)
        self.btn_save.clicked.connect(self.accept)
        btn_bar.addWidget(self.btn_save)

        main_lay.addLayout(btn_bar)
        self._refresh_icons()

    def _on_scope_changed(self, btn_id: int, checked: bool):
        if not checked:
            return
        is_sync_mode = (btn_id == 1)
        self.fmt_seg.setEnabled(not is_sync_mode)
        self.fmt_info_box.setEnabled(not is_sync_mode)
        self.lbl_dest.setText("ĐỒNG BỘ SIDECAR" if is_sync_mode else "VỊ TRÍ LƯU TỆP")
        self.path_row_widget.setVisible(not is_sync_mode)
        self.sync_info_box.setVisible(is_sync_mode)
        self.btn_save.setText("Đồng bộ ngay" if is_sync_mode else "Xuất kịch bản")
        show_meta = (not is_sync_mode and self._selected_format == "txt")
        self._meta_divider.setVisible(show_meta)
        self.meta_row.setVisible(show_meta)

    def _on_format_changed(self, btn_id: int, checked: bool):
        if not checked or not (0 <= btn_id < len(_FORMAT_SPECS)):
            return
        fmt_key, _title, desc = _FORMAT_SPECS[btn_id]
        self._selected_format = fmt_key
        self.lbl_fmt_desc.setText(desc)
        show_meta = (fmt_key == "txt")
        self._meta_divider.setVisible(show_meta)
        self.meta_row.setVisible(show_meta)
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
