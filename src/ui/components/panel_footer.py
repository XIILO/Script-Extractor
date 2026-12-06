# -*- coding: utf-8 -*-
"""Chân panel cố định: hành động chính của riêng trang + dòng trạng thái/tiến trình kèm kế hoạch chạy khi hover.

Thay cho top bar cũ (1 nút đổi nghĩa theo trang + vùng thông báo + chip GPU): hành động nằm cạnh nội dung
nó tác động, và tiến trình hiện ở chân của MỌI trang nên chuyển trang khi đang chạy vẫn thấy.
"""
from __future__ import annotations

import html
import os
import time
from dataclasses import dataclass
from typing import Callable, Optional

from PySide6.QtCore import Qt, QEvent
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import (
    QFrame,
    QVBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QToolTip,
    QWidget,
)

from src.ui import design_tokens as T

PROGRESS_BUSY = -1  # Không biết tiến độ: thanh chạy qua lại


@dataclass
class PlanStep:
    key: str
    label: str
    status: str = "pending"  # "pending" | "active" | "done" | "error"


class ExecutionPlan:
    """
    Kế hoạch chạy trừu tượng cấp cao hiển thị khi hover vào thanh tiến trình.
    Tuyệt đối không lộ tên model kỹ thuật nội bộ (Whisper / MMS / FireRedVAD / CTranslate2 / ONNX).
    """

    def __init__(
        self,
        title: str,
        steps: list[tuple[str, str]],
        *,
        meta: list[tuple[str, str]] | None = None,
        files: list[str] | None = None,
    ):
        self.title: str = title
        self.steps: list[PlanStep] = [PlanStep(k, lbl) for k, lbl in steps]
        self.meta: list[tuple[str, str]] = list(meta or [])
        self.files: list[list[str]] = [
            [os.path.normcase(os.path.abspath(p)) if p else "", os.path.basename(p) or str(p), "pending"]
            for p in (files or [])
        ]
        self.started_at: float = time.monotonic()
        self.progress: Optional[int] = PROGRESS_BUSY
        self.current_message: str = ""
        if self.steps:
            self.steps[0].status = "active"

    def set_step(self, key: str) -> bool:
        """Đặt bước `key` là đang chạy, đánh dấu các bước trước đó đã xong."""
        idx = next((i for i, st in enumerate(self.steps) if st.key == key), -1)
        if idx < 0:
            return False
        for i, st in enumerate(self.steps):
            if i < idx:
                st.status = "done"
            elif i == idx:
                st.status = "active"
            elif st.status == "active":
                st.status = "pending"
        return True

    def mark_all_done(self) -> None:
        for st in self.steps:
            st.status = "done"
        self.progress = 100

    def update_file_status(self, path: str, status: str) -> None:
        if not self.files or not path:
            return
        norm = os.path.normcase(os.path.abspath(path))
        base = os.path.basename(path)
        mapped = status.lower().strip()
        if mapped in ("processing", "running", "active"):
            mapped = "active"
        elif mapped in ("done", "success", "completed"):
            mapped = "done"
        elif mapped in ("error", "failed"):
            mapped = "error"
        else:
            mapped = "pending"
        for row in self.files:
            if row[0] == norm or (base and row[1] == base):
                row[2] = mapped
                return

    def advance_from_message(self, message: str, progress: Optional[int] = None) -> None:
        """Suy luận bước hiện tại trong kế hoạch từ thông điệp tiến trình."""
        if progress is not None:
            self.progress = progress
        msg = (message or "").strip()
        if msg:
            self.current_message = msg
        low = msg.lower()
        if not low:
            return

        if any(k in low for k in ("hoàn tất", "đã hoàn thành", "đồng bộ")):
            if not self.set_step("export"):
                self.mark_all_done()
            return
        if any(k in low for k in ("chia lại", "tái cấu trúc", "rechunk")):
            self.set_step("rechunk")
            return
        if any(k in low for k in ("căn chỉnh mốc", "căn lại mốc", "gói dữ liệu căn mốc", "mốc từng từ")):
            self.set_step("align")
            return
        if any(k in low for k in ("nhận dạng giọng nói", "đang trích xuất", "đang giải mã")):
            self.set_step("asr")
            return
        if any(k in low for k in ("nhận diện ngôn ngữ", "dò ngôn ngữ", "ngôn ngữ")):
            self.set_step("lang")
            return
        if any(k in low for k in ("lọc tạp âm", "bộ lọc giọng nói", "phân tách đoạn thoại")):
            self.set_step("vad")
            return
        if any(k in low for k in ("chuẩn bị", "cắt đoạn", "tiền xử lý", "khởi tạo")):
            self.set_step("prep")

    def to_tooltip_html(self) -> str:
        elapsed = max(0, int(time.monotonic() - self.started_at))
        elapsed_str = f"{elapsed // 60:02d}:{elapsed % 60:02d}"
        pct_str = (
            f"{max(0, min(100, int(self.progress)))}%"
            if self.progress is not None and self.progress >= 0
            else "Đang xử lý..."
        )
        lines: list[str] = [
            f"<div style='min-width:270px;'>",
            f"<b>{html.escape(self.title)}</b>",
            f"<div style='color:#8a8a8e; margin-top:2px;'>Tiến độ: <b>{html.escape(pct_str)}</b> · Thời gian: {elapsed_str}</div>",
        ]
        if self.meta:
            meta_str = " · ".join(f"{html.escape(k)}: <b>{html.escape(v)}</b>" for k, v in self.meta if v)
            if meta_str:
                lines.append(f"<div style='color:#8a8a8e; margin-top:2px;'>{meta_str}</div>")

        if self.steps:
            lines.append("<div style='margin-top:6px;'><b>Các bước thực hiện:</b></div>")
            lines.append("<table cellspacing='0' cellpadding='1' style='margin-top:2px;'>")
            for idx, st in enumerate(self.steps, 1):
                if st.status == "done":
                    icon, style, state_txt = "✓", "color:#2e8b57;", ""
                elif st.status == "active":
                    icon, style, state_txt = "●", "color:#d97757; font-weight:600;", " (đang chạy)"
                elif st.status == "error":
                    icon, style, state_txt = "✕", "color:#d93025;", " (lỗi)"
                else:
                    icon, style, state_txt = "○", "color:#8a8a8e;", ""
                lines.append(
                    f"<tr><td style='{style} padding-right:6px;'>{icon}</td>"
                    f"<td style='{style}'>{idx}. {html.escape(st.label)}{state_txt}</td></tr>"
                )
            lines.append("</table>")

        if self.current_message:
            lines.append(
                f"<div style='margin-top:6px; color:#8a8a8e;'>Hiện tại: "
                f"<span style='color:#d97757;'>{html.escape(self.current_message)}</span></div>"
            )

        if self.files:
            done_n = sum(1 for _p, _b, s in self.files if s == "done")
            total_n = len(self.files)
            lines.append(f"<div style='margin-top:6px;'><b>Hàng đợi tệp ({done_n}/{total_n}):</b></div>")
            ordered = (
                [f for f in self.files if f[2] == "active"]
                + [f for f in self.files if f[2] == "pending"]
                + [f for f in self.files if f[2] in ("done", "error")]
            )
            shown = ordered[:5]
            for _p, base, st in shown:
                if st == "done":
                    ic, col = "✓", "#2e8b57"
                elif st == "active":
                    ic, col = "●", "#d97757"
                elif st == "error":
                    ic, col = "✕", "#d93025"
                else:
                    ic, col = "○", "#8a8a8e"
                short_name = base if len(base) <= 38 else (base[:35] + "...")
                lines.append(f"<div style='color:{col};'>{ic} {html.escape(short_name)}</div>")
            if total_n > len(shown):
                lines.append(f"<div style='color:#8a8a8e;'>… và {total_n - len(shown)} tệp khác</div>")

        lines.append("</div>")
        return "".join(lines)


class PanelFooter(QFrame):
    def __init__(self, text: str, tooltip: str, on_click: Callable[[], None], parent=None):
        super().__init__(parent)
        self.setObjectName("panelFooter")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self._activity = ""
        self._hint = ""
        self._plan: Optional[ExecutionPlan] = None

        lay = QVBoxLayout(self)
        lay.setContentsMargins(T.SPACING_MD, T.SPACING_SM, T.SPACING_MD, T.SPACING_MD)
        lay.setSpacing(T.SPACING_XS + 2)

        # Gom nhãn trạng thái + thanh tiến trình vào cùng vùng hover để rê chuột lên thanh tiến trình dễ dàng hiện kế hoạch chạy
        self.activity_box = QWidget(self)
        act_lay = QVBoxLayout(self.activity_box)
        act_lay.setContentsMargins(0, 0, 0, 0)
        act_lay.setSpacing(T.SPACING_XS + 2)

        self.lbl_status = QLabel(self.activity_box)
        self.lbl_status.setObjectName("panelFooterStatus")
        # Thông điệp dài (tên tệp) không được đẩy rộng panel
        self.lbl_status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        act_lay.addWidget(self.lbl_status)

        self.progress = QProgressBar(self.activity_box)
        self.progress.setObjectName("panelFooterProgress")
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(5)
        self.progress.hide()
        act_lay.addWidget(self.progress)
        lay.addWidget(self.activity_box)

        self.button = QPushButton(text, self)
        self.button.setObjectName("primaryButton")
        self.button.setCursor(Qt.PointingHandCursor)
        self.button.setFixedHeight(T.CONTROL_HEIGHT + 4)
        self.button.setToolTip(tooltip)
        self.button.clicked.connect(on_click)
        lay.addWidget(self.button)
        self._refresh()

    def set_hint(self, text: str):
        """Dòng phụ khi rảnh (VD thiết bị đang dùng); bị thay bởi trạng thái tiến trình khi đang chạy."""
        self._hint = text
        self._refresh()

    def set_execution_plan(self, plan: Optional[ExecutionPlan]):
        """Gắn kế hoạch chạy đang hoạt động để hiển thị chi tiết khi hover vào thanh tiến trình."""
        self._plan = plan
        self._refresh()

    def refresh_plan_tooltip(self):
        """Cập nhật tooltip tức thì khi tiến trình chuyển bước (kể cả khi người dùng đang giữ chuột hover)."""
        self._sync_tooltips(live_update=True)

    def set_activity(self, text: str, progress: Optional[int] = None):
        """progress: None = ẩn thanh, PROGRESS_BUSY = chưa rõ tiến độ, 0..100 = phần trăm."""
        self._activity = text
        if progress is None:
            self.progress.hide()
        else:
            if progress == PROGRESS_BUSY:
                self.progress.setRange(0, 0)
            else:
                self.progress.setRange(0, 100)
                self.progress.setValue(progress)
            self.progress.show()
        self._refresh(live_tooltip=True)

    def clear_activity(self):
        self._plan = None
        self.set_activity("", None)

    def set_button_visible(self, visible: bool):
        self.button.setVisible(visible)
        self._refresh()

    def _sync_tooltips(self, *, live_update: bool = False):
        text = self._activity or self._hint
        tip = self._plan.to_tooltip_html() if (self._plan is not None and (self._activity or not self.progress.isHidden())) else text
        self.lbl_status.setToolTip(tip)
        self.progress.setToolTip(tip)
        self.activity_box.setToolTip(tip)
        if live_update and tip and QToolTip.isVisible():
            if self.activity_box.underMouse() or self.progress.underMouse() or self.lbl_status.underMouse():
                QToolTip.showText(QCursor.pos(), tip, self.activity_box)

    def _refresh(self, *, live_tooltip: bool = False):
        text = self._activity or self._hint
        self.lbl_status.setText(text)
        self.lbl_status.setVisible(bool(text))
        self.activity_box.setVisible(bool(text) or not self.progress.isHidden())
        self._sync_tooltips(live_update=live_tooltip)
        # isHidden() = trạng thái tự thân, không phụ thuộc cha đang ẩn hay hiện.
        # Không gọi setVisible(True) khi chưa có parent (sẽ bật thành cửa sổ mini top-level bị chớp lúc khởi động!).
        want_visible = bool(text) or not self.button.isHidden() or not self.progress.isHidden()
        if self.parent() is None:
            if not want_visible:
                self.hide()
        else:
            self.setVisible(want_visible)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.ParentChange and self.parent() is not None:
            self._refresh()
