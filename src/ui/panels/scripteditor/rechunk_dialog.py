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
    QVBoxLayout,
)

from src.core.system_settings import SystemSettingsManager


def build_rechunk_runtime_config(
    *,
    has_audio: bool = True,
    scope: str = "all",
    auto_after_generate: bool = False,
) -> Dict[str, Any]:
    """Đọc cấu hình Rechunk duy nhất từ Cài đặt -> Rechunk và chuẩn hoá thành dict chạy thực thi."""
    try:
        from src.engines.firered_vad import FireRedVadEngine
        vad_ok = FireRedVadEngine.is_downloaded()
    except Exception:
        vad_ok = False
    cfg = SystemSettingsManager().get_rechunk_config(
        has_audio=has_audio,
        vad_available=vad_ok,
        # MMS-300M hỗ trợ tự tải khi chạy lần đầu nên luôn sẵn sàng bật (rớt mạng sẽ tự fallback an toàn)
        mms_available=True,
    )
    mode = str(cfg.get("mode", "smart"))
    cfg["scope"] = scope
    # Sau Generate đã chạy MMS (nếu bật): chỉ căn thêm khối còn thiếu/chưa chuẩn MMS, tránh chạy lặp 2 lần
    cfg["mms_only_missing_words"] = bool(auto_after_generate)
    if mode == "llm":
        cfg["max_words"] = int(cfg.get("llm_max_words", 12))
        cfg["max_chars_per_line"] = int(cfg.get("llm_max_chars_per_line", 42))
        cfg["max_lines"] = int(cfg.get("llm_max_lines", 2))
        cfg["label"] = "Ngữ nghĩa AI"
    elif mode == "text":
        cpl = int(cfg.get("max_chars_per_line", 42) or 0)
        cfg["max_chars_per_line"] = cpl if cpl > 0 else None
        cfg["label"] = "Hiển thị"
    else:
        cfg["label"] = "Nhịp thở AI" + (" (gộp rồi ngắt)" if cfg.get("merge_runs", True) else "")
    return cfg


def rechunk_needs_media(has_audio: bool) -> bool:
    """Cấu hình đang lưu cần âm thanh (nhịp thở / căn mốc từng từ) mà kịch bản chưa có media nguồn."""
    rc = SystemSettingsManager().settings.rechunk_config
    return not has_audio and (rc.get("mode", "smart") == "smart" or bool(rc.get("use_mms_align", True)))


def format_rechunk_summary(cfg: Dict[str, Any]) -> tuple[str, str]:
    """Trả về (tiêu đề phương pháp, dòng tóm tắt thông số) hiển thị gọn trong thẻ chạy Rechunk."""
    mode = str(cfg.get("mode", "smart"))
    if mode == "llm":
        title = "AI ngữ nghĩa"
        parts = [
            f"≤ {int(cfg.get('max_words', 12))} từ",
            f"≤ {int(cfg.get('max_chars_per_line', 42))} ký tự/dòng",
            f"{int(cfg.get('max_lines', 2))} dòng",
        ]
    elif mode == "text":
        title = "Hiển thị"
        cpl = cfg.get("max_chars_per_line")
        mw = int(cfg.get("max_words", 14))
        parts = [
            "1 từ / khối" if mw <= 1 else f"≤ {mw} từ",
            f"CPL {cpl}" if cpl else "CPL tự do",
            f"{int(cfg.get('max_lines', 2))} dòng",
        ]
        if cfg.get("use_punctuation", True) and mw > 1:
            parts.append("Dấu câu")
    else:
        title = "Nhịp thở · Gộp rồi ngắt" if cfg.get("merge_runs", True) else "Nhịp thở · Chỉ chẻ thêm"
        parts = [
            f"Nghỉ ≥ {int(cfg.get('dwell_ms', 50))}ms",
            f"Sụt {int(round(float(cfg.get('drop_ratio', 0.8)) * 100))}%",
        ]
        sm_ms = int(cfg.get("short_merge_gap_ms", 220))
        hg_ms = int(cfg.get("hard_gap_ms", 350))
        if sm_ms > 0:
            parts.append(f"Gộp ngắn <{sm_ms}ms")
        parts.append(f"Tách cứng ≥{hg_ms}ms")
        if not cfg.get("mms_tail_follow", True):
            parts.append("Đuôi MMS gốc")
        cap = int(cfg.get("hybrid_max_words", 0))
        if cap > 0:
            parts.append(f"Hybrid ≤ {cap} từ (AI)" if cfg.get("hybrid_use_llm") else f"Hybrid ≤ {cap} từ")
        if cfg.get("use_vad_pacing"):
            parts.append("Lọc nhạc nền")

    if cfg.get("use_mms_align"):
        parts.append("Căn mốc từng từ")

    off_s = int(cfg.get("offset_start_ms", 0))
    off_e = int(cfg.get("offset_end_ms", 0))
    if off_s or off_e:
        parts.append(f"Dời {off_s:+d}/{off_e:+d}ms")
    if cfg.get("scene_cut_aware"):
        parts.append("Chuyển cảnh")
    if cfg.get("auto_snap", True):
        snap_lbl = {"out": "Kéo đuôi", "in": "Kéo đầu", "center": "Chia đôi"}.get(
            str(cfg.get("snap_mode", "out")), "Kéo đuôi"
        )
        parts.append(f"Snap {snap_lbl} {int(cfg.get('snap_gap_ms', 800))}ms")
    return title, " · ".join(parts)


class RechunkEngineDialog(QDialog):
    """Thẻ chọn phạm vi & chạy Rechunk gọn gàng (toàn bộ thông số cấu hình duy nhất tại Cài đặt -> Rechunk)."""

    open_settings_requested = Signal()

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
        self.setWindowTitle("Chia lại câu (Rechunk)")
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowContextHelpButtonHint)
        self._build_ui()
        self._refresh_summary()

    def _build_ui(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        # 1. Phạm vi áp dụng
        lbl_scope_h = QLabel("PHẠM VI ÁP DỤNG", self)
        lbl_scope_h.setObjectName("inlineSectionLabel")
        lay.addWidget(lbl_scope_h)

        self.cmb_scope: QComboBox | None = None
        if len(self._scope_options) >= 2:
            self.cmb_scope = QComboBox(self)
            self.cmb_scope.setFixedHeight(30)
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
            lbl_scope.setObjectName("settingsRowTitle")
            lbl_scope.setWordWrap(True)
            lay.addWidget(lbl_scope)

        # 2. Tóm tắt cấu hình đang lưu ở Cài đặt -> Rechunk
        lbl_cfg_h = QLabel("CẤU HÌNH ĐANG ÁP DỤNG", self)
        lbl_cfg_h.setObjectName("inlineSectionLabel")
        lay.addWidget(lbl_cfg_h)

        summary_card = QFrame(self)
        summary_card.setObjectName("rechunkSummaryCard")
        summary_card.setAttribute(Qt.WA_StyledBackground, True)
        summary_card.setStyleSheet(
            "QFrame#rechunkSummaryCard { background-color: @{surface_low}; "
            "border: 1px solid @{outline_variant}; border-radius: 8px; }"
        )
        sum_lay = QVBoxLayout(summary_card)
        sum_lay.setContentsMargins(10, 8, 10, 8)
        sum_lay.setSpacing(4)

        self.lbl_summary_title = QLabel("", summary_card)
        self.lbl_summary_title.setObjectName("settingsRowTitle")
        sum_lay.addWidget(self.lbl_summary_title)

        self.lbl_summary_detail = QLabel("", summary_card)
        self.lbl_summary_detail.setObjectName("settingsHint")
        self.lbl_summary_detail.setWordWrap(True)
        sum_lay.addWidget(self.lbl_summary_detail)

        self.btn_link_source = QPushButton("Chưa có media nguồn · Liên kết media...", summary_card)
        self.btn_link_source.setObjectName("btnLinkSource")
        self.btn_link_source.setCursor(Qt.PointingHandCursor)
        self.btn_link_source.setStyleSheet(
            "QPushButton#btnLinkSource { background: transparent; border: none; color: @{primary}; "
            "font-size: 11px; font-weight: 600; text-align: left; padding: 2px 0px 0px 0px; min-height: 0px; }"
            "QPushButton#btnLinkSource:hover { text-decoration: underline; }"
        )
        self.btn_link_source.clicked.connect(self._on_link_source_clicked)
        sum_lay.addWidget(self.btn_link_source)
        lay.addWidget(summary_card)

        # 3. Hàng nút thẳng hàng: Cấu hình... | Hủy | Áp dụng
        btn_box = QHBoxLayout()
        btn_box.setContentsMargins(0, 2, 0, 0)
        btn_box.setSpacing(6)

        self.btn_config = QPushButton("Cấu hình...", self)
        self.btn_config.setCursor(Qt.PointingHandCursor)
        self.btn_config.setFixedHeight(32)
        self.btn_config.setToolTip("Mở Cài đặt → Rechunk để chỉnh toàn bộ thông số")
        self.btn_config.clicked.connect(self._on_open_settings)
        btn_box.addWidget(self.btn_config)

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

    def _refresh_summary(self):
        cfg = self.get_configuration()
        title, detail = format_rechunk_summary(cfg)
        self.lbl_summary_title.setText(title)
        self.lbl_summary_detail.setText(detail)
        self.btn_link_source.setVisible(self._link_source is not None and rechunk_needs_media(self.has_audio))

    def _on_scope_changed(self, _idx: int):
        if self.cmb_scope is not None:
            self._selected_scope_key = self.cmb_scope.currentData()

    def _on_link_source_clicked(self):
        if not self._link_source or not self._link_source():
            return
        self.has_audio = True
        self._refresh_summary()

    def _on_open_settings(self):
        self.open_settings_requested.emit()
        self.reject()

    def get_configuration(self) -> Dict[str, Any]:
        return build_rechunk_runtime_config(
            has_audio=self.has_audio,
            scope=self._selected_scope_key,
            auto_after_generate=False,
        )
