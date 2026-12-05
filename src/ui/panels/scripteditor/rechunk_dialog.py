# -*- coding: utf-8 -*-
from __future__ import annotations

from typing import Any, Callable, Dict, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from src.core.system_settings import SystemSettingsManager
from src.ui.components.apple_switch import AppleSwitch
from src.ui.components.scrub_spinbox import ScrubSpinBox
from src.ui.components.segmented_control import SegmentedControl


class RechunkEngineDialog(QDialog):
    """Hộp thoại Tái Cấu Trúc Khối Phụ Đề (Re-chunk Engine) thống nhất toàn bộ thông số & mặc định."""

    save_defaults_requested = Signal()

    _CTRL_W = 116
    _COMBO_W = 116
    _CTRL_H = 26
    _ROW_H = 26

    def __init__(
        self,
        has_audio: bool = True,
        link_source: Optional[Callable[[], bool]] = None,
        scope_text: str = "Toàn bộ kịch bản",
        scope_options: Optional[list[tuple[str, str]]] = None,
        default_scope: str = "all",
        parent=None,
    ):
        super().__init__(parent)
        self.has_audio = has_audio
        self._link_source = link_source
        self._scope_text = scope_text
        self._scope_options = list(scope_options) if scope_options else []
        self._default_scope = default_scope
        self._selected_scope_key = default_scope
        self._saved_defaults = self._load_saved_defaults()
        self.setWindowTitle("Tái cấu trúc khối phụ đề")
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowContextHelpButtonHint)
        self._build_ui()
        self._apply_saved_defaults(self._saved_defaults)
        self._sync_stack_height()

    @staticmethod
    def _vad_available() -> bool:
        try:
            from src.engines.firered_vad import FireRedVadEngine
            return FireRedVadEngine.is_downloaded()
        except Exception:
            return False

    @staticmethod
    def _mms_available() -> bool:
        try:
            from src.core.types import RuntimePaths
            from src.engines.ctc_aligner import CTCForcedAligner
            return CTCForcedAligner.is_available(RuntimePaths.detect().model_dir)
        except Exception:
            return False

    def _load_saved_defaults(self) -> Dict[str, Any]:
        return SystemSettingsManager().get_rechunk_config(
            has_audio=self.has_audio,
            vad_available=self._vad_available(),
            mms_available=self._mms_available(),
        )

    @classmethod
    def _param_row(cls, label: str, control: QWidget, parent: QWidget, *, tooltip: str = "") -> QHBoxLayout:
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        lbl = QLabel(label, parent)
        lbl.setObjectName("settingsRowTitle")
        lbl.setMinimumHeight(cls._ROW_H)
        lbl.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        if tooltip:
            lbl.setToolTip(tooltip)
        row.addWidget(lbl, 1)
        row.addWidget(control, 0, Qt.AlignRight | Qt.AlignVCenter)
        return row

    @classmethod
    def _make_spin(
        cls,
        parent: QWidget,
        min_v: int,
        max_v: int,
        step: int,
        val: int,
        suffix: str = "",
        *,
        special: str = "",
        tooltip: str = "",
    ) -> ScrubSpinBox:
        sp = ScrubSpinBox(parent)
        sp.setRange(min_v, max_v)
        sp.setSingleStep(step)
        sp.setValue(val)
        if suffix:
            sp.setSuffix(suffix)
        if special:
            sp.setSpecialValueText(special)
        sp.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        sp.setFixedSize(cls._CTRL_W, cls._CTRL_H)
        if tooltip:
            sp.setToolTip(tooltip)
        return sp

    @staticmethod
    def _divider(parent: QWidget) -> QFrame:
        line = QFrame(parent)
        line.setFrameShape(QFrame.HLine)
        line.setFixedHeight(1)
        line.setStyleSheet("background-color: @{outline_variant}; border: none; margin: 2px 0px;")
        return line

    def _build_ui(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)

        # 1. Phạm vi áp dụng (thẳng mép 100% bề rộng)
        self.cmb_scope: QComboBox | None = None
        lbl_scope_h = QLabel("PHẠM VI ÁP DỤNG", self)
        lbl_scope_h.setObjectName("inlineSectionLabel")
        lay.addWidget(lbl_scope_h)

        if len(self._scope_options) >= 2:
            self.cmb_scope = QComboBox(self)
            self.cmb_scope.setFixedHeight(28)
            self.cmb_scope.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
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
            lbl_scope = QLabel(self._scope_text, self)
            lbl_scope.setObjectName("settingsHint")
            lbl_scope.setWordWrap(True)
            lay.addWidget(lbl_scope)

        # 2. Phương pháp (full-width 3 lựa chọn cân đối thẳng mép, không cắt chữ)
        lbl_method = QLabel("PHƯƠNG PHÁP", self)
        lbl_method.setObjectName("inlineSectionLabel")
        lay.addWidget(lbl_method)

        self.mode_seg = SegmentedControl(
            ["Nhịp thở", "Hiển thị", "Ngữ nghĩa"],
            button_height=28,
            expand=True,
            parent=self,
        )
        self.btn_grp = self.mode_seg.group
        self.rb_smart = self.btn_grp.button(0)
        self.rb_text = self.btn_grp.button(1)
        self.rb_llm = self.btn_grp.button(2)
        self.rb_smart.setToolTip("Ngắt theo nhịp thở & đáy năng lượng âm học (RMS + FireRedVAD)")
        self.rb_text.setToolTip("Ngắt theo số từ, số ký tự mỗi dòng và số dòng")
        self.rb_llm.setToolTip("Ngắt theo cấu trúc ngữ nghĩa bằng AI Chat")
        lay.addWidget(self.mode_seg)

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

        # 3. Khối thông số thẳng hàng theo 1 cột control bên phải
        card = QFrame(self)
        card.setObjectName("inlineSubCard")
        card.setAttribute(Qt.WA_StyledBackground, True)
        card_lay = QVBoxLayout(card)
        card_lay.setContentsMargins(0, 2, 0, 0)
        card_lay.setSpacing(4)

        self.stack = QStackedWidget(card)
        self.stack.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        # Trang 0: Nhịp thở AI
        pnl_smart = QWidget(self.stack)
        lay_smart = QVBoxLayout(pnl_smart)
        lay_smart.setContentsMargins(0, 0, 0, 0)
        lay_smart.setSpacing(4)

        self.way_seg = SegmentedControl(
            ["Chỉ chẻ thêm", "Gộp rồi ngắt"],
            button_height=28,
            expand=True,
            parent=pnl_smart,
        )
        self.smart_way_grp = self.way_seg.group
        self.rb_smart_split = self.smart_way_grp.button(0)
        self.rb_smart_merge = self.smart_way_grp.button(1)
        self.rb_smart_split.setToolTip("Giữ ranh giới khối hiện có, chỉ chẻ thêm tại khoảng nghỉ")
        self.rb_smart_merge.setToolTip("Gộp các khối cách nhau dưới 1,2 giây rồi ngắt lại từ đầu")
        lay_smart.addWidget(self.way_seg)

        self.spin_smart_dwell = self._make_spin(
            pnl_smart, 40, 500, 10, 50, " ms",
            tooltip="Thời lượng tối thiểu của khoảng nghỉ giữa các cụm từ",
        )
        lay_smart.addLayout(self._param_row("Khoảng nghỉ tối thiểu", self.spin_smart_dwell, pnl_smart))

        self.spin_smart_drop = self._make_spin(
            pnl_smart, 20, 90, 5, 80, " %",
            tooltip="Độ sâu sụt giảm năng lượng so với đỉnh phát âm liền trước",
        )
        lay_smart.addLayout(self._param_row("Độ sụt năng lượng", self.spin_smart_drop, pnl_smart))

        self.spin_smart_cap = self._make_spin(
            pnl_smart, 0, 30, 1, 8, " từ",
            special="Không giới hạn",
            tooltip="Nếu câu vượt quá số từ này sẽ tự động chẻ mềm theo điểm ngắt tự nhiên",
        )
        lay_smart.addLayout(self._param_row("Trần độ dài (Hybrid)", self.spin_smart_cap, pnl_smart))

        vad_ok = self._vad_available()
        self.chk_smart_vad = AppleSwitch(pnl_smart)
        self.chk_smart_vad.setEnabled(vad_ok)
        self.chk_smart_vad.setToolTip("Dùng FireRedVAD bắt khoảng nghỉ giọng nói kể cả khi có nhạc nền")
        lay_smart.addLayout(self._param_row("Lọc nhạc nền (FireRedVAD)", self.chk_smart_vad, pnl_smart))

        mms_ok = self._mms_available()
        self.chk_smart_mms = AppleSwitch(pnl_smart)
        self.chk_smart_mms.setEnabled(mms_ok)
        self.chk_smart_mms.setToolTip(
            "Ép chạy MMS-300M ONNX để căn lại mốc từng từ (~15–25ms, tốn ~15–20s/phút CPU). "
            "Tắt để dùng sẵn mốc từ nhanh (< 1 giây)."
        )
        lay_smart.addLayout(self._param_row("Căn lại mốc từ (MMS-300M)", self.chk_smart_mms, pnl_smart))

        self.chk_smart_protect = AppleSwitch(pnl_smart)
        lay_smart.addLayout(self._param_row("Bảo vệ từ nối tiếng Việt", self.chk_smart_protect, pnl_smart))
        self.stack.addWidget(pnl_smart)

        # Trang 1: Chuẩn hiển thị (người dùng tự cấu hình thông số, không preset)
        pnl_text = QWidget(self.stack)
        lay_text = QVBoxLayout(pnl_text)
        lay_text.setContentsMargins(0, 0, 0, 0)
        lay_text.setSpacing(4)

        self.spin_text_words = self._make_spin(pnl_text, 2, 30, 1, 14, " từ")
        lay_text.addLayout(self._param_row("Số từ tối đa / khối", self.spin_text_words, pnl_text))

        self.spin_text_cpl = self._make_spin(
            pnl_text, 0, 80, 2, 42, " ký tự",
            special="Tự do",
            tooltip="Số ký tự tối đa trên mỗi dòng (0 = tự do)",
        )
        lay_text.addLayout(self._param_row("Ký tự tối đa / dòng", self.spin_text_cpl, pnl_text))

        self.spin_text_lines = self._make_spin(pnl_text, 1, 3, 1, 2, " dòng")
        lay_text.addLayout(self._param_row("Số dòng tối đa", self.spin_text_lines, pnl_text))

        self.chk_text_punct = AppleSwitch(pnl_text)
        lay_text.addLayout(self._param_row("Ngắt theo dấu câu (. , ? !)", self.chk_text_punct, pnl_text))
        self.stack.addWidget(pnl_text)

        # Trang 2: AI ngữ nghĩa
        pnl_llm = QWidget(self.stack)
        lay_llm = QVBoxLayout(pnl_llm)
        lay_llm.setContentsMargins(0, 0, 0, 0)
        lay_llm.setSpacing(4)

        self.spin_llm_words = self._make_spin(pnl_llm, 4, 25, 1, 12, " từ")
        lay_llm.addLayout(self._param_row("Số từ tối đa / khối", self.spin_llm_words, pnl_llm))

        self.spin_llm_cpl = self._make_spin(pnl_llm, 16, 60, 2, 42, " ký tự")
        lay_llm.addLayout(self._param_row("Ký tự tối đa / dòng", self.spin_llm_cpl, pnl_llm))

        self.spin_llm_lines = self._make_spin(pnl_llm, 1, 2, 1, 2, " dòng")
        lay_llm.addLayout(self._param_row("Số dòng tối đa", self.spin_llm_lines, pnl_llm))

        lbl_llm_note = QLabel(
            "Dùng cấu hình API của AI Chat. Chỉ xác định vị trí ngắt câu — giữ nguyên chữ và mốc gốc.",
            pnl_llm,
        )
        lbl_llm_note.setObjectName("settingsHint")
        lbl_llm_note.setWordWrap(True)
        lay_llm.addWidget(lbl_llm_note)
        self.stack.addWidget(pnl_llm)

        card_lay.addWidget(self.stack)
        card_lay.addWidget(self._divider(card))

        # 4. Tuỳ chọn chung, Snap & Tự động (gom gọn từ System Settings về 1 chỗ)
        self.chk_scene_cut = AppleSwitch(card)
        self.chk_scene_cut.setEnabled(self.has_audio)
        self.chk_scene_cut.setToolTip("Dò điểm cắt cảnh trên video để tránh phụ đề vắt ngang cú chuyển cảnh")
        card_lay.addLayout(self._param_row("Khớp chuyển cảnh video", self.chk_scene_cut, card))

        self.chk_auto_snap = AppleSwitch(card)
        self.chk_auto_snap.setToolTip("Tự động nối mép hai khối liền kề khi khoảng hở nằm trong ngưỡng cho phép")
        self.chk_auto_snap.toggled.connect(self._sync_snap_controls_enabled)
        card_lay.addLayout(self._param_row("Tự động nối khối (Snap)", self.chk_auto_snap, card))

        self.cmb_snap_mode = QComboBox(card)
        self.cmb_snap_mode.setFixedSize(self._COMBO_W, self._CTRL_H)
        self.cmb_snap_mode.addItem("Kéo đuôi", "out")
        self.cmb_snap_mode.addItem("Kéo đầu", "in")
        self.cmb_snap_mode.addItem("Chia đôi", "center")
        self.cmb_snap_mode.setToolTip("Kéo đuôi khối trước / Kéo đầu khối sau / Chia đôi khoảng hở")
        card_lay.addLayout(self._param_row("Kiểu nối khối (Snap)", self.cmb_snap_mode, card))

        self.spin_snap_gap = self._make_spin(
            card, 50, 5000, 50, 800, " ms",
            tooltip="Bỏ qua khoảng lặng dài hơn ngưỡng này khi nối khối (dùng chung với Snap Timeline)",
        )
        card_lay.addLayout(self._param_row("Ngưỡng nối khối (Snap)", self.spin_snap_gap, card))

        card_lay.addWidget(self._divider(card))

        self.chk_auto_after_gen = AppleSwitch(card)
        self.chk_auto_after_gen.setToolTip(
            "Mỗi lần trích xuất phụ đề xong, tự động áp dụng cấu hình Rechunk này cho kết quả mới tạo"
        )
        card_lay.addLayout(self._param_row("Tự chạy sau khi tạo phụ đề", self.chk_auto_after_gen, card))

        lay.addWidget(card)

        self.btn_grp.idToggled.connect(self._on_mode_toggled)

        # 5. Hàng nút hành động thẳng đáy, vừa chiều ngang card
        btn_box = QHBoxLayout()
        btn_box.setContentsMargins(0, 4, 0, 0)
        btn_box.setSpacing(6)

        self.btn_save_default = QPushButton("Lưu mặc định", self)
        self.btn_save_default.setCursor(Qt.PointingHandCursor)
        self.btn_save_default.setFixedHeight(32)
        self.btn_save_default.setToolTip("Lưu cấu hình này làm mặc định mà chưa chạy chia lại ngay")
        self.btn_save_default.clicked.connect(self._on_save_defaults_clicked)
        btn_box.addWidget(self.btn_save_default)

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
        btn_apply.setMinimumWidth(84)
        btn_apply.clicked.connect(self.accept)
        btn_box.addWidget(btn_apply)
        lay.addLayout(btn_box)

    def _apply_saved_defaults(self, cfg: Dict[str, Any]):
        # Nhịp thở AI
        self.rb_smart_merge.setChecked(bool(cfg.get("merge_runs", True)))
        if not cfg.get("merge_runs", True):
            self.rb_smart_split.setChecked(True)
        self.spin_smart_dwell.setValue(int(cfg.get("dwell_ms", 50)))
        self.spin_smart_drop.setValue(int(round(float(cfg.get("drop_ratio", 0.80)) * 100)))
        self.spin_smart_cap.setValue(int(cfg.get("hybrid_max_words", 8)))
        self.chk_smart_vad.setChecked(bool(cfg.get("use_vad_pacing", True)) and self.chk_smart_vad.isEnabled())
        self.chk_smart_mms.setChecked(bool(cfg.get("use_mms_align", False)) and self.chk_smart_mms.isEnabled())
        self.chk_smart_protect.setChecked(bool(cfg.get("protect_connectors", True)))

        # Chuẩn hiển thị
        self.spin_text_words.setValue(int(cfg.get("max_words", 14)))
        self.spin_text_cpl.setValue(int(cfg.get("max_chars_per_line", 42) or 0))
        self.spin_text_lines.setValue(int(cfg.get("max_lines", 2)))
        self.chk_text_punct.setChecked(bool(cfg.get("use_punctuation", True)))

        # AI ngữ nghĩa
        self.spin_llm_words.setValue(int(cfg.get("llm_max_words", 12)))
        self.spin_llm_cpl.setValue(int(cfg.get("llm_max_chars_per_line", 42)))
        self.spin_llm_lines.setValue(int(cfg.get("llm_max_lines", 2)))

        # Chung + Snap + Tự động
        self.chk_scene_cut.setChecked(bool(cfg.get("scene_cut_aware", True)) and self.has_audio)
        self.chk_auto_snap.setChecked(bool(cfg.get("auto_snap", True)))
        snap_idx = self.cmb_snap_mode.findData(str(cfg.get("snap_mode", "out")))
        self.cmb_snap_mode.setCurrentIndex(snap_idx if snap_idx >= 0 else 0)
        self.spin_snap_gap.setValue(int(cfg.get("snap_gap_ms", 800)))
        self.chk_auto_after_gen.setChecked(bool(cfg.get("auto_rechunk_after_generate", True)))
        self._sync_snap_controls_enabled(self.chk_auto_snap.isChecked())

        mode = str(cfg.get("mode", "smart"))
        if mode == "smart" and not self.has_audio:
            mode = "text"
        if self.has_audio:
            self.rb_smart.setEnabled(True)
        else:
            self.rb_smart.setEnabled(False)

        mode_idx = {"smart": 0, "text": 1, "llm": 2}.get(mode, 0 if self.has_audio else 1)
        self.btn_grp.button(mode_idx).setChecked(True)
        self.stack.setCurrentIndex(mode_idx)

    def _sync_snap_controls_enabled(self, enabled: bool):
        self.cmb_snap_mode.setEnabled(bool(enabled))
        self.spin_snap_gap.setEnabled(bool(enabled))

    def _on_mode_toggled(self, b_id: int, checked: bool):
        if checked:
            self.stack.setCurrentIndex(b_id)
            self._sync_stack_height()

    def _sync_stack_height(self):
        cur = self.stack.currentWidget()
        if cur is not None:
            h = cur.sizeHint().height()
            if h > 0:
                self.stack.setFixedHeight(h)
        self.stack.updateGeometry()
        if self.layout() is not None:
            self.layout().activate()
        self.adjustSize()
        self.updateGeometry()
        p = self.parentWidget()
        while p is not None:
            p.updateGeometry()
            if p.objectName() == "inlineCard":
                break
            p = p.parentWidget()

    def _on_scope_changed(self, _idx: int):
        if self.cmb_scope is not None:
            self._selected_scope_key = self.cmb_scope.currentData()

    def _on_link_source_clicked(self):
        if not self._link_source or not self._link_source():
            return
        self.has_audio = True
        self.btn_link_source.hide()
        self.rb_smart.setEnabled(True)
        self.chk_scene_cut.setEnabled(True)
        self.chk_scene_cut.setChecked(True)
        self.rb_smart.setChecked(True)
        self._sync_stack_height()

    def _on_save_defaults_clicked(self):
        cfg = self.get_configuration()
        SystemSettingsManager().save_rechunk_config(cfg)
        self.save_defaults_requested.emit()
        self.reject()

    def get_configuration(self) -> Dict[str, Any]:
        mode = self.btn_grp.checkedId()
        scene_cut = self.chk_scene_cut.isChecked() and self.has_audio
        auto_snap = self.chk_auto_snap.isChecked()
        common = {
            "scene_cut_aware": scene_cut,
            "auto_snap": auto_snap,
            "snap_mode": str(self.cmb_snap_mode.currentData() or "out"),
            "snap_gap_ms": int(self.spin_snap_gap.value()),
            "auto_rechunk_after_generate": self.chk_auto_after_gen.isChecked(),
            "scope": self._selected_scope_key,
        }
        if mode == 0:
            return {
                **common,
                "mode": "smart",
                "dwell_ms": int(self.spin_smart_dwell.value()),
                "drop_ratio": self.spin_smart_drop.value() / 100.0,
                "protect_connectors": self.chk_smart_protect.isChecked(),
                "merge_runs": self.rb_smart_merge.isChecked(),
                "use_vad_pacing": self.chk_smart_vad.isChecked() and self.chk_smart_vad.isEnabled(),
                "use_mms_align": self.chk_smart_mms.isChecked() and self.chk_smart_mms.isEnabled(),
                "mms_only_missing_words": False,
                "hybrid_max_words": int(self.spin_smart_cap.value()),
                "label": "Nhịp thở AI" + (" (gộp rồi ngắt)" if self.rb_smart_merge.isChecked() else ""),
            }
        if mode == 2:
            return {
                **common,
                "mode": "llm",
                "max_words": int(self.spin_llm_words.value()),
                "max_chars_per_line": int(self.spin_llm_cpl.value()),
                "max_lines": int(self.spin_llm_lines.value()),
                "label": "Ngữ nghĩa AI",
            }
        cpl_val = int(self.spin_text_cpl.value())
        return {
            **common,
            "mode": "text",
            "max_words": int(self.spin_text_words.value()),
            "max_lines": int(self.spin_text_lines.value()),
            "max_chars_per_line": cpl_val if cpl_val > 0 else None,
            "max_cps": 20.0,
            "min_duration_sec": 0.4,
            "max_duration_sec": 6.0,
            "min_gap_sec": 0.02,
            "use_punctuation": self.chk_text_punct.isChecked(),
            "label": "Chuẩn hiển thị",
        }
