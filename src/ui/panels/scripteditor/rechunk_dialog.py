# -*- coding: utf-8 -*-
from typing import Dict, Any, Callable, Optional
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QStackedWidget, QFrame, QComboBox, QWidget
)
from PySide6.QtCore import Qt
from src.ui.components.scrub_spinbox import ScrubSpinBox
from src.ui.components.segmented_control import SegmentedControl
from src.ui.components.apple_switch import AppleSwitch
from src.services.subtitle_document_service import SubtitleDocumentService


# Preset cho "thao tác nhanh": dùng chung cho nút trong hộp thoại và menu Tái cấu trúc nhanh,
# để hai nơi không lệch thông số.
QUICK_RECHUNK_LABELS: list[tuple[str, str]] = [
    ("smart", "Nhịp thở"),
    ("youtube", "Chuẩn YouTube"),
    ("shorts", "Chuẩn Shorts"),
    ("llm", "Ngữ nghĩa AI"),
]


def quick_config(kind: str, scope: str = "all") -> Dict[str, Any]:
    """Cấu hình sẵn cho một preset nhanh, đúng cấu trúc mà script editor panel nhận."""
    if kind == "smart":
        try:
            from src.engines.firered_vad import FireRedVadEngine
            vad_ok = FireRedVadEngine.is_downloaded()
        except Exception:
            vad_ok = False
        return {
            "mode": "smart",
            "dwell_ms": 120,
            "drop_ratio": 0.45,
            "protect_connectors": True,
            # Chỉ chẻ thêm: không phá ranh giới người dùng đã sửa tay
            "merge_runs": False,
            "use_vad_pacing": vad_ok,
            "use_mms_align": False,
            "hybrid_max_words": 16,
            "scene_cut_aware": False,
            "label": "Nhịp thở AI",
            "scope": scope,
        }
    if kind == "llm":
        return {
            "mode": "llm",
            "max_words": 12,
            "max_chars_per_line": 42,
            "max_lines": 2,
            "scene_cut_aware": False,
            "label": "Ngữ nghĩa AI",
            "scope": scope,
        }
    preset = SubtitleDocumentService.RECHUNK_PRESETS[kind]
    return {
        "mode": "text",
        "preset": kind,
        "max_words": int(preset["max_words"]),
        "max_lines": int(preset["max_lines"]),
        "max_chars_per_line": int(preset["max_chars_per_line"]),
        "max_cps": preset.get("max_cps", 21.0),
        "min_duration_sec": preset.get("min_duration_sec", 0.120),
        "max_duration_sec": preset.get("max_duration_sec"),
        "min_gap_sec": preset.get("min_gap_sec", 0.005),
        "use_punctuation": True,
        "scene_cut_aware": False,
        "label": preset["label"],
        "scope": scope,
    }


class RechunkEngineDialog(QDialog):
    """Hộp thoại Tái Cấu Trúc Khối Phụ Đề (Re-chunk Engine Dialog) thiết kế gọn cho InlineCard."""

    def __init__(self, has_audio: bool = True, link_source: Optional[Callable[[], bool]] = None,
                 scope_text: str = "Toàn bộ kịch bản",
                 scope_options: Optional[list[tuple[str, str]]] = None,
                 default_scope: str = "all",
                 parent=None):
        super().__init__(parent)
        self.has_audio = has_audio
        self._link_source = link_source
        self._scope_text = scope_text
        self._scope_options = list(scope_options) if scope_options else []
        self._default_scope = default_scope
        self._selected_scope_key = default_scope
        self._syncing_preset = False
        self.setWindowTitle("Tái cấu trúc khối phụ đề")
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowContextHelpButtonHint)
        self._build_ui()

    @staticmethod
    def _param_row(label: str, control: QWidget, parent: QWidget) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        lbl = QLabel(label, parent)
        lbl.setObjectName("settingsRowTitle")
        row.addWidget(lbl, 1)
        row.addWidget(control, 0, Qt.AlignRight | Qt.AlignVCenter)
        return row

    def _build_ui(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)

        # 0. Thao tác nhanh: một bấm là áp dụng ngay với thông số gợi ý (không cần chỉnh tay)
        lbl_quick = QLabel("THAO TÁC NHANH", self)
        lbl_quick.setObjectName("inlineSectionLabel")
        lay.addWidget(lbl_quick)

        quick_row = QHBoxLayout()
        quick_row.setContentsMargins(0, 0, 0, 0)
        quick_row.setSpacing(6)
        self.btn_quick_smart = self._quick_button("Nhịp thở", self._quick_smart, quick_row)
        self.btn_quick_smart.setEnabled(self.has_audio)
        self._quick_button("Chuẩn YouTube", lambda: self._quick_text("youtube"), quick_row)
        self._quick_button("Chuẩn Shorts", lambda: self._quick_text("shorts"), quick_row)
        self._quick_button("Ngữ nghĩa AI", self._quick_llm, quick_row)
        quick_row.addStretch(1)
        lay.addLayout(quick_row)

        hint_quick = QLabel("Bấm để áp dụng ngay; muốn chỉnh tay thì dùng các mục bên dưới.", self)
        hint_quick.setObjectName("settingsHint")
        hint_quick.setWordWrap(True)
        lay.addWidget(hint_quick)

        # 1. Phương pháp (3 chế độ: Nhịp thở / Chuẩn hiển thị / Ngữ nghĩa AI)
        lbl_method = QLabel("PHƯƠNG PHÁP", self)
        lbl_method.setObjectName("inlineSectionLabel")
        lay.addWidget(lbl_method)

        self.mode_seg = SegmentedControl(
            ["Nhịp thở", "Chuẩn hiển thị", "AI ngữ nghĩa"],
            button_height=32,
            expand=False,
            parent=self,
        )
        self.btn_grp = self.mode_seg.group
        self.rb_smart = self.btn_grp.button(0)
        self.rb_text = self.btn_grp.button(1)
        self.rb_llm = self.btn_grp.button(2)
        lay.addWidget(self.mode_seg, 0, Qt.AlignLeft)

        self.btn_link_source = QPushButton("Chưa có media nguồn · Liên kết media...", self)
        self.btn_link_source.setObjectName("btnLinkSource")
        self.btn_link_source.setCursor(Qt.PointingHandCursor)
        self.btn_link_source.setStyleSheet(
            "QPushButton#btnLinkSource { background: transparent; border: none; color: @{primary}; "
            "font-size: 11px; font-weight: 600; text-align: left; padding: 0px 2px; min-height: 0px; }"
            "QPushButton#btnLinkSource:hover { text-decoration: underline; }"
        )
        self.btn_link_source.clicked.connect(self._on_link_source_clicked)
        self.btn_link_source.setVisible(not self.has_audio and self._link_source is not None)
        lay.addWidget(self.btn_link_source)

        # 2. Phạm vi áp dụng
        self.cmb_scope: QComboBox | None = None
        if len(self._scope_options) >= 2:
            lbl_scope_h = QLabel("PHẠM VI ÁP DỤNG", self)
            lbl_scope_h.setObjectName("inlineSectionLabel")
            lay.addWidget(lbl_scope_h)

            self.cmb_scope = QComboBox(self)
            self.cmb_scope.setFixedHeight(30)
            target_idx = 0
            for idx, (s_key, s_label) in enumerate(self._scope_options):
                self.cmb_scope.addItem(s_label, s_key)
                if s_key == self._default_scope:
                    target_idx = idx
            self.cmb_scope.setCurrentIndex(target_idx)
            self._selected_scope_key = self.cmb_scope.currentData()
            self.cmb_scope.currentIndexChanged.connect(self._on_scope_changed)
            lay.addWidget(self.cmb_scope)
        else:
            lbl_scope = QLabel(f"Phạm vi: {self._scope_text}", self)
            lbl_scope.setObjectName("settingsHint")
            lbl_scope.setWordWrap(True)
            lay.addWidget(lbl_scope)

        # 3. Khối thông số
        card = QFrame(self)
        card.setObjectName("inlineSubCard")
        card.setAttribute(Qt.WA_StyledBackground, True)
        card_lay = QVBoxLayout(card)
        card_lay.setContentsMargins(0, 2, 0, 0)
        card_lay.setSpacing(8)

        self.stack = QStackedWidget(card)

        # Trang 0: Nhịp thở AI (kèm FireRedVAD + Hybrid DP cap)
        pnl_smart = QWidget(self.stack)
        lay_smart = QVBoxLayout(pnl_smart)
        lay_smart.setContentsMargins(0, 0, 0, 0)
        lay_smart.setSpacing(8)

        self.way_seg = SegmentedControl(["Chỉ chẻ thêm", "Gộp rồi ngắt"], button_height=32, expand=False, parent=pnl_smart)
        self.smart_way_grp = self.way_seg.group
        self.rb_smart_split = self.smart_way_grp.button(0)
        self.rb_smart_merge = self.smart_way_grp.button(1)
        self.rb_smart_split.setToolTip("Giữ ranh giới khối hiện có, chỉ chẻ thêm tại khoảng nghỉ")
        self.rb_smart_merge.setToolTip("Gộp các khối cách nhau dưới 1,2 giây rồi ngắt lại từ đầu")
        self.rb_smart_split.setChecked(True)
        lay_smart.addWidget(self.way_seg, 0, Qt.AlignLeft)

        self.spin_smart_dwell = ScrubSpinBox(pnl_smart)
        self.spin_smart_dwell.setRange(40, 500)
        self.spin_smart_dwell.setSingleStep(10)
        self.spin_smart_dwell.setValue(120)
        self.spin_smart_dwell.setSuffix(" ms")
        self.spin_smart_dwell.setFixedWidth(92)
        self.spin_smart_dwell.setToolTip("Thời lượng tối thiểu của khoảng nghỉ giữa các cụm từ (khuyên dùng 120–180 ms)")
        lay_smart.addLayout(self._param_row("Khoảng nghỉ tối thiểu", self.spin_smart_dwell, pnl_smart))

        self.spin_smart_drop = ScrubSpinBox(pnl_smart)
        self.spin_smart_drop.setRange(20, 90)
        self.spin_smart_drop.setSingleStep(5)
        self.spin_smart_drop.setValue(45)
        self.spin_smart_drop.setSuffix(" %")
        self.spin_smart_drop.setFixedWidth(92)
        self.spin_smart_drop.setToolTip("Độ sâu sụt giảm năng lượng so với đỉnh phát âm liền trước")
        lay_smart.addLayout(self._param_row("Độ sụt năng lượng", self.spin_smart_drop, pnl_smart))

        self.spin_smart_cap = ScrubSpinBox(pnl_smart)
        self.spin_smart_cap.setRange(0, 30)
        self.spin_smart_cap.setValue(16)
        self.spin_smart_cap.setSuffix(" từ")
        self.spin_smart_cap.setSpecialValueText("Không giới hạn")
        self.spin_smart_cap.setFixedWidth(106)
        self.spin_smart_cap.setToolTip("Chế độ Hybrid: nếu người nói liền hơi vượt số từ này, tự động chẻ mềm bằng DP")
        lay_smart.addLayout(self._param_row("Trần độ dài (Hybrid DP)", self.spin_smart_cap, pnl_smart))

        self.chk_smart_vad = AppleSwitch(pnl_smart)
        try:
            from src.engines.firered_vad import FireRedVadEngine
            self.chk_smart_vad.setChecked(FireRedVadEngine.is_downloaded())
        except Exception:
            self.chk_smart_vad.setChecked(False)
        self.chk_smart_vad.setToolTip("Dùng FireRedVAD bắt khoảng nghỉ giọng nói kể cả khi có nhạc nền")
        lay_smart.addLayout(self._param_row("Lọc nhạc nền (FireRedVAD)", self.chk_smart_vad, pnl_smart))

        self.chk_smart_mms = AppleSwitch(pnl_smart)
        try:
            from src.core.types import RuntimePaths
            from src.engines.ctc_aligner import CTCForcedAligner
            mms_ok = CTCForcedAligner.is_available(RuntimePaths.detect().model_dir)
        except Exception:
            mms_ok = False
        self.chk_smart_mms.setChecked(False)
        self.chk_smart_mms.setEnabled(mms_ok)
        self.chk_smart_mms.setToolTip(
            "Dùng MMS-300M ONNX căn chỉnh lại mốc từng từ (~15–25ms) trước khi cắt nhịp thở "
            "(hữu ích khi phụ đề chưa căn MMS, nhập từ SRT ngoài, hoặc vừa sửa chữ; +~15–20s/phút CPU)."
        )
        lay_smart.addLayout(self._param_row("Căn mốc từ (MMS-300M)", self.chk_smart_mms, pnl_smart))

        self.chk_smart_protect = AppleSwitch(pnl_smart)
        self.chk_smart_protect.setChecked(True)
        lay_smart.addLayout(self._param_row("Bảo vệ từ nối tiếng Việt", self.chk_smart_protect, pnl_smart))
        self.stack.addWidget(pnl_smart)

        # Trang 1: Chuẩn hiển thị (Preset nền tảng + CPL + Từ & dấu câu)
        pnl_text = QWidget(self.stack)
        lay_text = QVBoxLayout(pnl_text)
        lay_text.setContentsMargins(0, 0, 0, 0)
        lay_text.setSpacing(8)

        self.cmb_preset = QComboBox(pnl_text)
        self.cmb_preset.setFixedHeight(28)
        self.cmb_preset.addItem("Tuỳ chỉnh", None)
        for p_key, p_cfg in SubtitleDocumentService.RECHUNK_PRESETS.items():
            self.cmb_preset.addItem(p_cfg["label"], p_key)
        self.cmb_preset.currentIndexChanged.connect(self._on_preset_changed)
        lay_text.addLayout(self._param_row("Mẫu nền tảng", self.cmb_preset, pnl_text))

        self.spin_text_words = ScrubSpinBox(pnl_text)
        self.spin_text_words.setRange(2, 30)
        self.spin_text_words.setValue(14)
        self.spin_text_words.setFixedWidth(92)
        self.spin_text_words.valueChanged.connect(self._mark_preset_custom)
        lay_text.addLayout(self._param_row("Số từ tối đa / khối", self.spin_text_words, pnl_text))

        self.spin_text_cpl = ScrubSpinBox(pnl_text)
        self.spin_text_cpl.setRange(0, 80)
        self.spin_text_cpl.setValue(42)
        self.spin_text_cpl.setSuffix(" ký tự")
        self.spin_text_cpl.setSpecialValueText("Tự do")
        self.spin_text_cpl.setFixedWidth(92)
        self.spin_text_cpl.setToolTip("Characters Per Line (chuẩn YouTube/Netflix: 42 ký tự, Shorts: 18 ký tự)")
        self.spin_text_cpl.valueChanged.connect(self._mark_preset_custom)
        lay_text.addLayout(self._param_row("Ký tự tối đa / dòng (CPL)", self.spin_text_cpl, pnl_text))

        self.spin_text_lines = ScrubSpinBox(pnl_text)
        self.spin_text_lines.setRange(1, 3)
        self.spin_text_lines.setValue(2)
        self.spin_text_lines.setFixedWidth(92)
        self.spin_text_lines.valueChanged.connect(self._mark_preset_custom)
        lay_text.addLayout(self._param_row("Số dòng tối đa", self.spin_text_lines, pnl_text))

        self.chk_text_punct = AppleSwitch(pnl_text)
        self.chk_text_punct.setChecked(True)
        lay_text.addLayout(self._param_row("Ngắt theo dấu câu (. , ? !)", self.chk_text_punct, pnl_text))
        lay_text.addStretch(1)
        self.stack.addWidget(pnl_text)

        # Trang 2: AI ngữ nghĩa (LLM Boundary-Only)
        pnl_llm = QWidget(self.stack)
        lay_llm = QVBoxLayout(pnl_llm)
        lay_llm.setContentsMargins(0, 0, 0, 0)
        lay_llm.setSpacing(8)

        self.spin_llm_words = ScrubSpinBox(pnl_llm)
        self.spin_llm_words.setRange(4, 25)
        self.spin_llm_words.setValue(12)
        self.spin_llm_words.setFixedWidth(92)
        lay_llm.addLayout(self._param_row("Số từ tối đa / khối", self.spin_llm_words, pnl_llm))

        self.spin_llm_cpl = ScrubSpinBox(pnl_llm)
        self.spin_llm_cpl.setRange(16, 60)
        self.spin_llm_cpl.setValue(42)
        self.spin_llm_cpl.setSuffix(" ký tự")
        self.spin_llm_cpl.setFixedWidth(92)
        lay_llm.addLayout(self._param_row("Ký tự tối đa / dòng (CPL)", self.spin_llm_cpl, pnl_llm))

        self.spin_llm_lines = ScrubSpinBox(pnl_llm)
        self.spin_llm_lines.setRange(1, 2)
        self.spin_llm_lines.setValue(2)
        self.spin_llm_lines.setFixedWidth(92)
        lay_llm.addLayout(self._param_row("Số dòng tối đa", self.spin_llm_lines, pnl_llm))

        lbl_llm_note = QLabel(
            "Dùng cấu hình API của AI Chat. Chỉ xác định vị trí ngắt câu — giữ nguyên 100% chữ và mốc thời gian gốc.",
            pnl_llm,
        )
        lbl_llm_note.setObjectName("settingsHint")
        lbl_llm_note.setWordWrap(True)
        lay_llm.addWidget(lbl_llm_note)
        lay_llm.addStretch(1)
        self.stack.addWidget(pnl_llm)

        card_lay.addWidget(self.stack)

        # Tuỳ chọn chung: Khớp chuyển cảnh video
        self.chk_scene_cut = AppleSwitch(card)
        self.chk_scene_cut.setChecked(False)
        self.chk_scene_cut.setEnabled(self.has_audio)
        self.chk_scene_cut.setToolTip("Dò điểm cắt cảnh trên video để tránh phụ đề vắt ngang cú chuyển cảnh")
        card_lay.addLayout(self._param_row("Khớp chuyển cảnh video", self.chk_scene_cut, card))

        lay.addWidget(card)

        self.btn_grp.idToggled.connect(lambda b_id, chk: self.stack.setCurrentIndex(b_id) if chk else None)
        if self.has_audio:
            self.rb_smart.setChecked(True)
            self.stack.setCurrentIndex(0)
        else:
            self.rb_text.setChecked(True)
            self.stack.setCurrentIndex(1)
            self.rb_smart.setEnabled(False)

        # 4. Nút hành động
        btn_box = QHBoxLayout()
        btn_box.setContentsMargins(0, 2, 0, 0)
        btn_box.setSpacing(8)
        btn_box.addStretch(1)

        btn_cancel = QPushButton("Hủy", self)
        btn_cancel.setCursor(Qt.PointingHandCursor)
        btn_cancel.setFixedHeight(32)
        btn_cancel.clicked.connect(self.reject)
        btn_box.addWidget(btn_cancel)

        btn_apply = QPushButton("Áp dụng", self)
        btn_apply.setObjectName("primaryButton")
        btn_apply.setDefault(True)
        btn_apply.setCursor(Qt.PointingHandCursor)
        btn_apply.setFixedHeight(32)
        btn_apply.setMinimumWidth(92)
        btn_apply.clicked.connect(self.accept)
        btn_box.addWidget(btn_apply)
        lay.addLayout(btn_box)

    def _quick_button(self, label: str, handler: Callable[[], None], row: QHBoxLayout) -> QPushButton:
        btn = QPushButton(label, self)
        btn.setObjectName("quickPresetBtn")
        btn.setCursor(Qt.PointingHandCursor)
        btn.setFixedHeight(30)
        btn.clicked.connect(handler)
        row.addWidget(btn)
        return btn

    def _select_mode(self, index: int) -> None:
        """Chọn tab phương pháp; SegmentedControl tự phát idToggled để đổi trang stack."""
        self.btn_grp.button(index).setChecked(True)
        self.stack.setCurrentIndex(index)

    def _quick_smart(self) -> None:
        """Một bấm: nhịp thở, chỉ chẻ thêm (không phá ranh giới người dùng đã sửa), rồi áp dụng luôn."""
        cfg = quick_config("smart", self._selected_scope_key)
        self._select_mode(0)
        if cfg["merge_runs"]:
            self.rb_smart_merge.setChecked(True)
        else:
            self.rb_smart_split.setChecked(True)
        self.spin_smart_dwell.setValue(int(cfg["dwell_ms"]))
        self.spin_smart_drop.setValue(int(round(cfg["drop_ratio"] * 100)))
        self.spin_smart_cap.setValue(int(cfg["hybrid_max_words"]))
        self.chk_smart_protect.setChecked(bool(cfg["protect_connectors"]))
        self.accept()

    def _quick_text(self, preset_key: str) -> None:
        """Một bấm: chuẩn hiển thị theo nền tảng (YouTube/Shorts), rồi áp dụng luôn."""
        self._select_mode(1)
        idx = self.cmb_preset.findData(preset_key)
        if idx >= 0:
            self.cmb_preset.setCurrentIndex(idx)
        self.accept()

    def _quick_llm(self) -> None:
        cfg = quick_config("llm", self._selected_scope_key)
        self._select_mode(2)
        self.spin_llm_words.setValue(int(cfg["max_words"]))
        self.spin_llm_cpl.setValue(int(cfg["max_chars_per_line"]))
        self.spin_llm_lines.setValue(int(cfg["max_lines"]))
        self.accept()

    def _on_preset_changed(self, _idx: int):
        p_key = self.cmb_preset.currentData()
        if not p_key or p_key not in SubtitleDocumentService.RECHUNK_PRESETS:
            return
        preset = SubtitleDocumentService.RECHUNK_PRESETS[p_key]
        self._syncing_preset = True
        try:
            self.spin_text_words.setValue(int(preset["max_words"]))
            self.spin_text_lines.setValue(int(preset["max_lines"]))
            self.spin_text_cpl.setValue(int(preset["max_chars_per_line"]))
        finally:
            self._syncing_preset = False

    def _mark_preset_custom(self, *_args):
        if not self._syncing_preset and self.cmb_preset.currentIndex() != 0:
            self.cmb_preset.blockSignals(True)
            self.cmb_preset.setCurrentIndex(0)
            self.cmb_preset.blockSignals(False)

    def _on_scope_changed(self, _idx: int):
        if self.cmb_scope is not None:
            self._selected_scope_key = self.cmb_scope.currentData()

    def _on_link_source_clicked(self):
        if not self._link_source or not self._link_source():
            return
        self.has_audio = True
        self.btn_link_source.hide()
        self.btn_quick_smart.setEnabled(True)
        self.rb_smart.setEnabled(True)
        self.chk_scene_cut.setEnabled(True)
        self.rb_smart.setChecked(True)

    def get_configuration(self) -> Dict[str, Any]:
        mode = self.btn_grp.checkedId()
        scene_cut = self.chk_scene_cut.isChecked() and self.has_audio
        if mode == 0:
            return {
                "mode": "smart",
                "dwell_ms": self.spin_smart_dwell.value(),
                "drop_ratio": self.spin_smart_drop.value() / 100.0,
                "protect_connectors": self.chk_smart_protect.isChecked(),
                "merge_runs": self.rb_smart_merge.isChecked(),
                "use_vad_pacing": self.chk_smart_vad.isChecked(),
                "use_mms_align": self.chk_smart_mms.isChecked() and self.chk_smart_mms.isEnabled(),
                "hybrid_max_words": self.spin_smart_cap.value(),
                "scene_cut_aware": scene_cut,
                "label": "Nhịp thở AI" + (" (gộp rồi ngắt)" if self.rb_smart_merge.isChecked() else ""),
                "scope": self._selected_scope_key,
            }
        if mode == 2:
            return {
                "mode": "llm",
                "max_words": self.spin_llm_words.value(),
                "max_chars_per_line": self.spin_llm_cpl.value(),
                "max_lines": self.spin_llm_lines.value(),
                "scene_cut_aware": scene_cut,
                "label": "Ngữ nghĩa AI",
                "scope": self._selected_scope_key,
            }
        p_key = self.cmb_preset.currentData()
        preset = SubtitleDocumentService.RECHUNK_PRESETS.get(p_key, {})
        cpl_val = self.spin_text_cpl.value()
        return {
            "mode": "text",
            "preset": p_key,
            "max_words": self.spin_text_words.value(),
            "max_lines": self.spin_text_lines.value(),
            "max_chars_per_line": cpl_val if cpl_val > 0 else None,
            "max_cps": preset.get("max_cps", 21.0),
            "min_duration_sec": preset.get("min_duration_sec", 0.120),
            "max_duration_sec": preset.get("max_duration_sec"),
            "min_gap_sec": preset.get("min_gap_sec", 0.005),
            "use_punctuation": self.chk_text_punct.isChecked(),
            "scene_cut_aware": scene_cut,
            "label": preset.get("label") or "Chuẩn hiển thị",
            "scope": self._selected_scope_key,
        }
