# -*- coding: utf-8 -*-
import os
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QPushButton, QFrame,
    QSizePolicy, QScrollArea, QLineEdit, QMenu, QToolButton
)
from PySide6.QtCore import Qt, Signal, QSize, QEvent, QRectF, QTimer
from PySide6.QtGui import QPainter, QPainterPath, QColor, QPixmap, QFontMetrics
from src.ui import design_tokens as T
from src.ui.icons import get_icon
from src.ui.theme_manager import theme
from src.core.utils import open_directory
from src.engines.base_engine import BaseCTranslate2Engine
from src.services.project_service import projects_root
from src.services.project_thumbnail import ProjectThumbnailLoader


def _format_duration_badge(duration_ms: int) -> str:
    ms = max(0, int(duration_ms or 0))
    if ms <= 0:
        return ""
    total_sec = ms // 1000
    h = total_sec // 3600
    m = (total_sec % 3600) // 60
    s = total_sec % 60
    return f"{h:d}:{m:02d}:{s:02d}" if h > 0 else f"{m:02d}:{s:02d}"


def _build_content_summary(item: dict) -> str:
    clip_name = str(item.get("clip_name") or "").strip()
    clip_count = int(item.get("clip_count") or 0)
    dur_str = _format_duration_badge(item.get("duration_ms") or 0)
    has_video = bool(item.get("has_video"))
    preview_media = str(item.get("preview_media") or "")
    media_exists = bool(item.get("media_exists", True)) if preview_media else True

    parts = []
    if clip_name:
        if preview_media and not media_exists:
            parts.append(f"{clip_name} (Offline)")
        else:
            parts.append(clip_name)
    elif clip_count > 0:
        parts.append("Video" if has_video else "Audio")
    else:
        parts.append("Dự án trống")

    if clip_count > 1:
        parts.append(f"{clip_count} clips")
    if dur_str:
        parts.append(dur_str)
    return " · ".join(parts)


class _ProjectThumbView(QWidget):
    """Bề mặt thumbnail 16:9 bo góc cho cả List (nhỏ) và Block (lớn, có badge nội dung/thời lượng)."""

    def __init__(self, item: dict, *, is_active: bool = False, compact: bool = False, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._compact = bool(compact)
        self._is_active = bool(is_active)
        self._is_done = str(item.get("status") or "in_progress").lower() == "done"
        self._has_video = bool(item.get("has_video"))
        self._preview_media = str(item.get("preview_media") or "")
        self._media_exists = bool(item.get("media_exists", False)) if self._preview_media else False
        self._clip_count = int(item.get("clip_count") or 0)
        self._clip_name = str(item.get("clip_name") or "").strip()
        self._duration_str = _format_duration_badge(item.get("duration_ms") or 0)
        self._pixmap: QPixmap | None = None
        if self._compact:
            self.setFixedSize(96, 54)
        else:
            self.setMinimumHeight(162)
            self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def set_pixmap(self, pixmap: QPixmap | None):
        self._pixmap = pixmap if (pixmap is not None and not pixmap.isNull()) else None
        self.update()

    def set_done(self, done: bool):
        self._is_done = bool(done)
        self.update()

    def _placeholder_spec(self) -> tuple[str, str]:
        if self._preview_media and not self._media_exists:
            return "alert_triangle", "Media Offline"
        if self._has_video:
            return "video", "Video"
        if self._clip_count > 0 or self._preview_media:
            return "music", "Âm thanh"
        return "layout", "Dự án trống"

    @staticmethod
    def _rect_path(rect: QRectF) -> QPainterPath:
        path = QPainterPath()
        path.addRect(rect)
        return path

    def paintEvent(self, event):
        w, h = self.width(), self.height()
        if w <= 2 or h <= 2:
            return
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing, True)
            p.setRenderHint(QPainter.SmoothPixmapTransform, True)

            r = QRectF(0, 0, w, h)
            clip_path = QPainterPath()
            if self._compact:
                clip_path.addRoundedRect(r, 7.0, 7.0)
            else:
                # Khớp đúng cung tròn border-radius: 12px của QFrame#dashboardProjectBlock trừ độ dày viền
                inset = float(max(1, self.x()))
                rad = max(0.0, 12.0 - inset)
                # Dùng addRoundedRect (cung tròn chuẩn thay cho quadTo) và mở rộng 0.5px để không lộ khe khử răng cưa sát viền
                clip_path.addRoundedRect(QRectF(-0.5, -0.5, w + 1.0, h + rad + 0.5), rad, rad)
                clip_path = clip_path.intersected(self._rect_path(r))
            p.setClipPath(clip_path)

            icon_name, fallback_label = self._placeholder_spec()
            if self._pixmap is not None and not self._pixmap.isNull():
                p.fillRect(r, QColor("#0F1014"))
                scaled = self._pixmap.scaled(w, h, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
                sx = max(0, (scaled.width() - w) // 2)
                sy = max(0, (scaled.height() - h) // 2)
                if self._is_done:
                    from PySide6.QtGui import QImage
                    gray = QPixmap.fromImage(scaled.toImage().convertToFormat(QImage.Format.Format_Grayscale8))
                    p.save()
                    p.setOpacity(0.50)
                    p.drawPixmap(0, 0, gray, sx, sy, w, h)
                    p.restore()
                else:
                    p.drawPixmap(0, 0, scaled, sx, sy, w, h)
            else:
                bg = theme.qcolor("inverse_surface") if (self._has_video or self._clip_count > 0) else theme.qcolor("primary_container")
                p.fillRect(r, bg)
                icon_color = theme.color("on_video") if (self._has_video or self._clip_count > 0) else theme.color("primary")
                ico_sz = 18 if self._compact else 26
                ico_pm = get_icon(icon_name, icon_color, ico_sz).pixmap(ico_sz, ico_sz)
                iy = (h - ico_sz) // 2 if self._compact else max(16, (h - ico_sz) // 2 - 8)
                p.save()
                if self._is_done:
                    p.setOpacity(0.42)
                p.drawPixmap((w - ico_sz) // 2, iy, ico_pm)
                if not self._compact:
                    f_sub = p.font()
                    f_sub.setPixelSize(11)
                    f_sub.setWeight(f_sub.Weight.Medium)
                    p.setFont(f_sub)
                    p.setPen(QColor(icon_color))
                    p.drawText(QRectF(10, iy + ico_sz + 4, w - 20, 18), Qt.AlignHCenter | Qt.AlignTop, fallback_label)
                p.restore()

            if self._is_done:
                veil = theme.qcolor("background", 115)
                p.fillRect(r, veil)

            # Lớp badge nội dung ở dạng Block
            if not self._compact:
                f_badge = p.font()
                f_badge.setPixelSize(10)
                f_badge.setBold(True)
                p.setFont(f_badge)
                fm = QFontMetrics(f_badge)

                badge_x = 8.0
                if self._is_active:
                    txt = "Đang mở"
                    bw = fm.horizontalAdvance(txt) + 14
                    pill = QRectF(badge_x, 8, bw, 19)
                    p.setPen(Qt.NoPen)
                    p.setBrush(theme.qcolor("primary"))
                    p.drawRoundedRect(pill, 9.5, 9.5)
                    p.setPen(theme.qcolor("on_primary"))
                    p.drawText(pill, Qt.AlignCenter, txt)
                    badge_x += bw + 6.0
                if self._is_done:
                    txt_d = "Done"
                    dw = fm.horizontalAdvance(txt_d) + 14
                    dpill = QRectF(badge_x, 8, dw, 19)
                    p.setPen(Qt.NoPen)
                    p.setBrush(QColor(58, 58, 62, 220))
                    p.drawRoundedRect(dpill, 9.5, 9.5)
                    p.setPen(QColor("#E5E5EA"))
                    p.drawText(dpill, Qt.AlignCenter, txt_d)

                dur_w = 0.0
                if self._duration_str:
                    dur_w = float(fm.horizontalAdvance(self._duration_str) + 12)
                    dpill = QRectF(w - dur_w - 8, h - 25, dur_w, 18)
                    p.setPen(Qt.NoPen)
                    p.setBrush(QColor(12, 13, 17, 200))
                    p.drawRoundedRect(dpill, 5.0, 5.0)
                    p.setPen(QColor("#F8FAFC"))
                    p.drawText(dpill, Qt.AlignCenter, self._duration_str)

                left_txt = self._clip_name or (f"{self._clip_count} clips" if self._clip_count > 1 else "")
                if left_txt:
                    max_lw = w - 24.0 - (dur_w + 6.0 if dur_w > 0 else 0.0)
                    if max_lw >= 44.0:
                        elided = fm.elidedText(left_txt, Qt.ElideRight, int(max_lw - 12))
                        lw = min(max_lw, float(fm.horizontalAdvance(elided) + 12))
                        lpill = QRectF(8, h - 25, lw, 18)
                        p.setPen(Qt.NoPen)
                        p.setBrush(QColor(12, 13, 17, 190))
                        p.drawRoundedRect(lpill, 5.0, 5.0)
                        p.setPen(QColor("#E2E8F0"))
                        p.drawText(lpill, Qt.AlignCenter, elided)
        finally:
            p.end()


class _ProjectCardBase(QFrame):
    """Lớp cơ sở dùng chung tín hiệu, đổi tên trực tiếp trên thẻ, nút hành động và menu chuột phải."""
    open_requested = Signal(str)
    rename_requested = Signal(str)
    rename_committed = Signal(str, str)
    open_folder_requested = Signal(str)
    delete_requested = Signal(str)
    forget_requested = Signal(str)
    status_toggled = Signal(str, str)  # (path, 'done' | 'in_progress')

    def __init__(self, item: dict, parent=None):
        super().__init__(parent)
        self.path = item["path"]
        self._project_name = str(item.get("name") or "")
        self.preview_media = str(item.get("preview_media") or "")
        self._status = "done" if str(item.get("status") or "in_progress").lower() == "done" else "in_progress"
        self._editing = False
        self._active_badge: QLabel | None = None
        self._done_badge: QLabel | None = None
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setCursor(Qt.ArrowCursor if self._status == "done" else Qt.PointingHandCursor)

    def _build_title_editor(self, parent: QWidget | None = None, *, compact_label: bool = False) -> QWidget:
        host = QWidget(parent or self)
        host.setAttribute(Qt.WA_TranslucentBackground, True)
        host.setFixedHeight(28)

        lay = QHBoxLayout(host)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        self.lbl_name = QLabel(self._project_name, host)
        self.lbl_name.setObjectName("dashboardRowTitle")
        self.lbl_name.setToolTip(self._project_name)
        self.lbl_name.setAlignment(Qt.AlignVCenter | Qt.AlignLeft)
        if compact_label:
            self.lbl_name.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        else:
            self.lbl_name.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        lay.addWidget(self.lbl_name, 0 if compact_label else 1)

        self._edit_wrap = QWidget(host)
        self._edit_wrap.setAttribute(Qt.WA_TranslucentBackground, True)
        ew_lay = QHBoxLayout(self._edit_wrap)
        ew_lay.setContentsMargins(0, 0, 0, 0)
        ew_lay.setSpacing(4)
        ew_lay.setAlignment(Qt.AlignVCenter)

        self.edit_name = QLineEdit(self._project_name, self._edit_wrap)
        self.edit_name.setObjectName("dashboardInlineRenameInput")
        self.edit_name.setFixedHeight(26)
        self.edit_name.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        if compact_label:
            self.edit_name.setMinimumWidth(220)
            self.edit_name.setMaximumWidth(340)
        self.edit_name.returnPressed.connect(self._commit_inline_rename)
        self.edit_name.installEventFilter(self)
        ew_lay.addWidget(self.edit_name, 1, Qt.AlignVCenter)

        self.btn_rename_save = QToolButton(self._edit_wrap)
        self.btn_rename_save.setObjectName("dashboardInlineSaveBtn")
        self.btn_rename_save.setFixedSize(26, 26)
        self.btn_rename_save.setCursor(Qt.PointingHandCursor)
        self.btn_rename_save.setToolTip("Lưu tên (Enter)")
        self.btn_rename_save.clicked.connect(self._commit_inline_rename)
        ew_lay.addWidget(self.btn_rename_save, 0, Qt.AlignVCenter)

        self.btn_rename_cancel = QToolButton(self._edit_wrap)
        self.btn_rename_cancel.setObjectName("dashboardInlineCancelBtn")
        self.btn_rename_cancel.setFixedSize(26, 26)
        self.btn_rename_cancel.setCursor(Qt.PointingHandCursor)
        self.btn_rename_cancel.setToolTip("Huỷ (Esc)")
        self.btn_rename_cancel.clicked.connect(self.cancel_inline_rename)
        ew_lay.addWidget(self.btn_rename_cancel, 0, Qt.AlignVCenter)

        self._edit_wrap.hide()
        lay.addWidget(self._edit_wrap, 1)
        return host

    def _trigger_rename_action(self):
        self.rename_requested.emit(self.path)
        self.start_inline_rename()

    def start_inline_rename(self):
        if self._editing:
            self.edit_name.setFocus()
            self.edit_name.selectAll()
            return
        self._editing = True
        self.setProperty("editing", True)
        self.style().unpolish(self)
        self.style().polish(self)
        self.lbl_name.hide()
        if self._active_badge is not None:
            self._active_badge.hide()
        self.edit_name.setText(self._project_name)
        self._edit_wrap.show()
        self.edit_name.setFocus()
        self.edit_name.selectAll()

    def cancel_inline_rename(self):
        if not self._editing:
            return
        self._editing = False
        self.setProperty("editing", False)
        self.style().unpolish(self)
        self.style().polish(self)
        self._edit_wrap.hide()
        self.lbl_name.show()
        if self._active_badge is not None:
            self._active_badge.show()

    def _commit_inline_rename(self):
        if not self._editing:
            return
        new_name = self.edit_name.text().strip()
        if not new_name:
            self.edit_name.setFocus()
            return
        if new_name == self._project_name:
            self.cancel_inline_rename()
            return
        self._project_name = new_name
        self.lbl_name.setText(new_name)
        self.lbl_name.setToolTip(new_name)
        self.cancel_inline_rename()
        self.rename_committed.emit(self.path, new_name)

    def eventFilter(self, obj, event):
        if obj is getattr(self, "edit_name", None) and event.type() == QEvent.KeyPress:
            if event.key() == Qt.Key_Escape:
                self.cancel_inline_rename()
                return True
        return super().eventFilter(obj, event)

    def _toggle_status(self):
        new_status = "in_progress" if self._status == "done" else "done"
        self.set_status(new_status)
        self.status_toggled.emit(self.path, new_status)

    def set_status(self, status: str):
        self._status = "done" if str(status or "in_progress").lower() == "done" else "in_progress"
        self._apply_status_visuals()

    def _apply_status_visuals(self):
        is_done = self._status == "done"
        self.setProperty("done", is_done)
        self.style().unpolish(self)
        self.style().polish(self)
        self.setCursor(Qt.ArrowCursor if is_done else Qt.PointingHandCursor)
        if hasattr(self, "thumb_view"):
            self.thumb_view.set_done(is_done)
        if self._done_badge is not None:
            self._done_badge.setVisible(is_done)
        if hasattr(self, "btn_status"):
            self.btn_status.setObjectName("dashboardStatusBtnDone" if is_done else "dashboardStatusBtn")
            self.btn_status.style().unpolish(self.btn_status)
            self.btn_status.style().polish(self.btn_status)
            self.btn_status.setText("Done" if is_done else "In progress")
            self.btn_status.setToolTip(
                "Đã hoàn thành (Done) — bấm để mở lại sang In progress"
                if is_done
                else "Đang thực hiện (In progress) — bấm để đánh dấu Done"
            )
            ico_sz = 12 if self.btn_status.height() <= 26 else 13
            self.btn_status.setIcon(
                get_icon("check", "text_muted" if is_done else "primary", ico_sz)
            )
        self.update()

    def _create_action_buttons(self, btn_size: int = 28) -> list[QToolButton]:
        self.btn_status = QToolButton(self)
        self.btn_status.setObjectName("dashboardStatusBtn")
        self.btn_status.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.btn_status.setFixedHeight(btn_size)
        self.btn_status.setCursor(Qt.PointingHandCursor)
        self.btn_status.clicked.connect(self._toggle_status)

        specs = [
            ("btn_rename", "dashboardRowAction", "Đổi tên dự án", self._trigger_rename_action),
            ("btn_folder", "dashboardRowAction", "Mở thư mục chứa", lambda: self.open_folder_requested.emit(self.path)),
            ("btn_delete", "dashboardRowDangerAction", "Xóa dự án", lambda: self.delete_requested.emit(self.path)),
        ]
        buttons: list[QToolButton] = [self.btn_status]
        for attr, obj_name, tip, slot in specs:
            btn = QToolButton(self)
            btn.setObjectName(obj_name)
            btn.setFixedSize(btn_size, btn_size)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setToolTip(tip)
            btn.clicked.connect(slot)
            setattr(self, attr, btn)
            buttons.append(btn)
        self._apply_status_visuals()
        return buttons

    def set_thumbnail(self, pixmap: QPixmap | None):
        if hasattr(self, "thumb_view"):
            self.thumb_view.set_pixmap(pixmap)

    def refresh_icons(self):
        ico_sz = 13 if self.btn_rename.width() <= 24 else 14
        self.btn_rename.setIcon(get_icon("edit", "text_secondary", ico_sz))
        self.btn_folder.setIcon(get_icon("folder_open", "text_secondary", ico_sz))
        self.btn_delete.setIcon(get_icon("trash", "danger", ico_sz))
        self._apply_status_visuals()
        if hasattr(self, "btn_rename_save"):
            self.btn_rename_save.setIcon(get_icon("check", "on_primary", 13))
            self.btn_rename_cancel.setIcon(get_icon("close", "text_secondary", 13))
        if hasattr(self, "thumb_view"):
            self.thumb_view.update()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.rect().contains(event.pos()):
            if self._editing:
                event.accept()
                return
            child = self.childAt(event.pos())
            if child in (self.btn_status, self.btn_rename, self.btn_folder, self.btn_delete):
                super().mouseReleaseEvent(event)
                return
            if self._status == "done":
                event.accept()
                return
            self.open_requested.emit(self.path)
            return
        super().mouseReleaseEvent(event)

    def contextMenuEvent(self, event):
        menu = QMenu(self)
        is_done = self._status == "done"
        if is_done:
            menu.addAction(
                get_icon("refresh", "primary"),
                "Chuyển lại Đang làm (In progress)",
                self._toggle_status,
            )
        else:
            menu.addAction(get_icon("folder_open", "text_secondary"), "Mở dự án", lambda: self.open_requested.emit(self.path))
            menu.addAction(
                get_icon("check", "primary"),
                "Đánh dấu Đã xong (Done)",
                self._toggle_status,
            )
        if is_done:
            menu.addAction(get_icon("folder_open", "text_secondary"), "Mở dự án", lambda: self.open_requested.emit(self.path))
        menu.addAction(get_icon("edit", "text_secondary"), "Đổi tên dự án", self._trigger_rename_action)
        menu.addAction(get_icon("folder", "text_secondary"), "Mở thư mục chứa", lambda: self.open_folder_requested.emit(self.path))
        menu.addSeparator()
        menu.addAction(get_icon("trash", "danger"), "Xóa dự án…", lambda: self.delete_requested.emit(self.path))
        menu.exec(event.globalPos())


def _ai_badge_text(item: dict) -> str:
    try:
        count = int(item.get("ai_count") or 0)
    except (TypeError, ValueError):
        return ""
    return f"AI · {count}" if count > 0 else ""


def _ai_badge_tooltip(item: dict) -> str:
    last = [str(name) for name in (item.get("ai_last") or []) if name]
    if not last:
        return "Có thao tác do AI chạy qua CLI"
    return "AI đã thao tác gần nhất:\n" + "\n".join(f"• {name}" for name in last)


def _attach_ai_badge(parent, layout, item: dict) -> None:
    """Badge nhỏ đánh dấu dự án có thao tác AI (chỉ hiện khi nhật ký có dữ liệu)."""
    text = _ai_badge_text(item)
    if not text:
        return
    badge = QLabel(text, parent)
    badge.setObjectName("dashboardAiBadge")
    badge.setToolTip(_ai_badge_tooltip(item))
    layout.addWidget(badge)


class _ProjectRowCard(_ProjectCardBase):
    """Thẻ dự án dạng danh sách ngang kèm thumbnail mini 16:9 và đổi tên trực tiếp tại chỗ."""

    def __init__(self, item: dict, is_active: bool = False, parent=None):
        super().__init__(item, parent)
        self.setObjectName("dashboardProjectRow")
        self.setFixedHeight(74)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 10, 14, 10)
        lay.setSpacing(14)

        self.thumb_view = _ProjectThumbView(item, is_active=is_active, compact=True, parent=self)
        lay.addWidget(self.thumb_view)

        info_lay = QVBoxLayout()
        info_lay.setContentsMargins(0, 0, 0, 0)
        info_lay.setSpacing(3)

        title_row = QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.setSpacing(8)
        title_row.addWidget(self._build_title_editor(self, compact_label=True))
        if is_active:
            lbl_badge = QLabel("Đang mở", self)
            lbl_badge.setObjectName("dashboardActiveBadge")
            self._active_badge = lbl_badge
            title_row.addWidget(lbl_badge)
        lbl_done = QLabel("Done", self)
        lbl_done.setObjectName("dashboardDoneBadge")
        lbl_done.setVisible(self._status == "done")
        self._done_badge = lbl_done
        title_row.addWidget(lbl_done)
        _attach_ai_badge(self, title_row, item)
        title_row.addStretch(1)
        info_lay.addLayout(title_row)

        summary = _build_content_summary(item)
        lbl_meta = QLabel(f"{summary}  ·  {item['modified']}", self)
        lbl_meta.setObjectName("dashboardRowMeta")
        lbl_meta.setToolTip(self.path)
        info_lay.addWidget(lbl_meta)
        lay.addLayout(info_lay, 1)

        for btn in self._create_action_buttons(28):
            lay.addWidget(btn)

        self.refresh_icons()


class _ProjectBlockCard(_ProjectCardBase):
    """Thẻ dự án dạng khối (Block) hiển thị thumbnail 16:9 lớn, đổi tên trực tiếp trên thẻ và thao tác nhanh."""
    MIN_WIDTH = 280

    def __init__(self, item: dict, is_active: bool = False, parent=None):
        super().__init__(item, parent)
        self.setObjectName("dashboardProjectBlock")
        self.setMinimumWidth(self.MIN_WIDTH)
        self.setFixedHeight(254)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        self.thumb_view = _ProjectThumbView(item, is_active=is_active, compact=False, parent=self)
        lay.addWidget(self.thumb_view, 1)

        body_host = QWidget(self)
        body_host.setAttribute(Qt.WA_TranslucentBackground, True)
        body_host.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        body = QVBoxLayout(body_host)
        body.setContentsMargins(14, 10, 12, 10)
        body.setSpacing(6)

        body.addWidget(self._build_title_editor(body_host, compact_label=False))

        footer = QHBoxLayout()
        footer.setContentsMargins(0, 0, 0, 0)
        footer.setSpacing(4)

        lbl_meta = QLabel(item["modified"], body_host)
        lbl_meta.setObjectName("dashboardRowMeta")
        lbl_meta.setToolTip(f"{_build_content_summary(item)}\n{self.path}")
        footer.addWidget(lbl_meta, 1)

        _attach_ai_badge(body_host, footer, item)

        for btn in self._create_action_buttons(26):
            footer.addWidget(btn)
        body.addLayout(footer)

        lay.addWidget(body_host, 0)
        self.refresh_icons()


class _NewProjectCard(QFrame):
    """Thẻ "Tạo dự án mới" đặt ngay trong lưới dự án.

    Bấm thẻ để nhập tên trực tiếp tại chỗ (không mở thanh nhập tên riêng phía trên danh sách):
    Enter xác nhận, Esc huỷ; xong việc thẻ trở về trạng thái rảnh.
    Toàn bộ màu/viền/bo góc lấy từ QSS của theme theo objectName (dashboardNewProjectCard,
    dashboardNewProjectInput, dashboardCreateTitle/Hint, dashboardIconTile) nên Light/Dark đều đúng;
    icon dùng role theme ("primary") chứ không dùng mã màu cứng.
    """

    opened = Signal()
    closed = Signal()
    activate_requested = Signal()

    BLOCK_HEIGHT = 254
    ROW_HEIGHT = 74
    DEFAULT_TITLE = "Tạo dự án mới"
    DEFAULT_HINT = "Khởi tạo timeline & phụ đề mới"

    def __init__(self, parent=None):
        super().__init__(parent)
        self._mode = "block"
        self._editing = False
        self._built = False
        self._current_dialog = None
        self._on_accept = None
        self._pending_text = ""
        self._title = self.DEFAULT_TITLE
        self._hint = self.DEFAULT_HINT
        self._tip = ""
        self._ok_text = "Tạo dự án"
        self._icon_name = "plus"
        self._hint_lbl = None
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setMinimumWidth(_ProjectBlockCard.MIN_WIDTH)
        self._lay = QVBoxLayout(self)
        self._lay.setContentsMargins(0, 0, 0, 0)
        self._lay.setSpacing(0)
        self._rebuild()

    # ---------------- dựng giao diện ----------------
    @staticmethod
    def _clear_layout(lay):
        while lay.count():
            item = lay.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
                continue
            child = item.layout()
            if child is not None:
                _NewProjectCard._clear_layout(child)
                child.deleteLater()

    def set_mode(self, mode: str):
        nxt = mode if mode in ("list", "block") else "block"
        if nxt == self._mode and self._built:
            return
        self._mode = nxt
        self._rebuild()

    def set_hint(self, hint: str):
        self._hint = hint or self.DEFAULT_HINT
        if self._hint_lbl is not None:
            self._hint_lbl.setText(self._hint)

    def _rebuild(self):
        self._clear_layout(self._lay)
        self._hint_lbl = None
        self._built = True
        is_block = self._mode == "block"
        self.setFixedHeight(self.BLOCK_HEIGHT if is_block else self.ROW_HEIGHT)
        self.setCursor(Qt.ArrowCursor if self._editing else Qt.PointingHandCursor)
        self._apply_surface()
        if self._editing:
            self._build_editor(is_block)
        else:
            self._build_idle(is_block)
        self.refresh_icons()

    def _apply_surface(self):
        # Thẻ dùng chung bề mặt với ô nhập tên (nền + viền mảnh) để trông như một thẻ thật trong lưới.
        if self.objectName() == "dashboardNewProjectCard":
            return
        self.setObjectName("dashboardNewProjectCard")
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()

    def _build_idle(self, is_block: bool):
        self.setToolTip("Tạo dự án mới (Ctrl+Alt+N)")
        lay = self._lay
        if is_block:
            lay.setContentsMargins(20, 20, 20, 20)
            lay.setSpacing(8)
            lay.setAlignment(Qt.AlignCenter)
            self.icon_box = QLabel(self)
            self.icon_box.setObjectName("dashboardBrandIcon")
            self.icon_box.setFixedSize(44, 44)
            self.icon_box.setAlignment(Qt.AlignCenter)
            lay.addWidget(self.icon_box, alignment=Qt.AlignCenter)

            lbl_title = QLabel(self._title, self)
            lbl_title.setObjectName("dashboardCreateTitle")
            lbl_title.setAlignment(Qt.AlignCenter)
            lay.addWidget(lbl_title)

            self._hint_lbl = QLabel(self._hint, self)
            self._hint_lbl.setObjectName("dashboardCreateHint")
            self._hint_lbl.setAlignment(Qt.AlignCenter)
            self._hint_lbl.setWordWrap(True)
            lay.addWidget(self._hint_lbl)

            lbl_kbd = QLabel("Ctrl+Alt+N", self)
            lbl_kbd.setObjectName("dashboardCreateHint")
            lbl_kbd.setAlignment(Qt.AlignCenter)
            lay.addWidget(lbl_kbd)
            return

        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(0)
        lay.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(12)

        self.icon_box = QLabel(self)
        self.icon_box.setObjectName("dashboardIconTile")
        self.icon_box.setFixedSize(34, 34)
        self.icon_box.setAlignment(Qt.AlignCenter)
        row.addWidget(self.icon_box)

        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(2)
        lbl_title = QLabel(self._title, self)
        lbl_title.setObjectName("dashboardRowTitle")
        col.addWidget(lbl_title)
        self._hint_lbl = QLabel(self._hint, self)
        self._hint_lbl.setObjectName("dashboardCreateHint")
        col.addWidget(self._hint_lbl)
        row.addLayout(col, 1)

        lbl_kbd = QLabel("Ctrl+Alt+N", self)
        lbl_kbd.setObjectName("dashboardCreateHint")
        row.addWidget(lbl_kbd, 0, Qt.AlignVCenter)
        lay.addLayout(row)

    def _build_editor(self, is_block: bool):
        tip = self._tip or f"Tự tạo thư mục trong {projects_root()}"
        self.setToolTip(tip)
        btn_h = T.CONTROL_HEIGHT + 6 if is_block else T.CONTROL_HEIGHT + 2
        edit_h = btn_h
        lay = self._lay
        row = None
        col = None
        if is_block:
            lay.setContentsMargins(18, T.SPACING_MD, 18, T.SPACING_MD)
            lay.setSpacing(T.SPACING_SM + 2)
            lay.setAlignment(Qt.AlignTop)
        else:
            lay.setContentsMargins(12, 10, 12, 10)
            lay.setSpacing(0)
            lay.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(12)

        self.icon_box = QLabel(self)
        self.icon_box.setObjectName("dashboardIconTile")
        icon_size = 30 if is_block else 34
        self.icon_box.setFixedSize(icon_size, icon_size)
        self.icon_box.setAlignment(Qt.AlignCenter)

        lbl_title = QLabel(self._title, self)
        lbl_title.setObjectName("dashboardRowTitle")
        lbl_title.setToolTip(tip)

        self.edit = QLineEdit(self)
        self.edit.setObjectName("dashboardNewProjectInput")
        self.edit.setFixedHeight(edit_h)
        self.edit.setPlaceholderText("Nhập tên dự án mới rồi nhấn Enter…")
        self.edit.setToolTip(tip)
        self.edit.returnPressed.connect(self._handle_confirm)
        self.edit.installEventFilter(self)
        self.edit.setText(self._pending_text)

        self.btn_cancel = QPushButton("Huỷ", self)
        self.btn_cancel.setObjectName("dashboardSecondaryBtn")
        self.btn_cancel.setCursor(Qt.PointingHandCursor)
        self.btn_cancel.setFixedHeight(btn_h)
        self.btn_cancel.setMinimumWidth(64)
        self.btn_cancel.setToolTip("Huỷ (Esc)")
        self.btn_cancel.clicked.connect(self.close_card)

        self.btn_confirm = QPushButton(self._ok_text, self)
        self.btn_confirm.setObjectName("primaryButton")
        self.btn_confirm.setCursor(Qt.PointingHandCursor)
        self.btn_confirm.setFixedHeight(btn_h)
        self.btn_confirm.setMinimumWidth(96)
        self.btn_confirm.setToolTip("Tạo dự án (Enter)")
        self.btn_confirm.clicked.connect(self._handle_confirm)

        if is_block:
            lay.addStretch(1)
            head = QHBoxLayout()
            head.setContentsMargins(0, 0, 0, 0)
            head.setSpacing(10)
            head.addWidget(self.icon_box)
            head.addWidget(lbl_title, 1)
            lay.addLayout(head)
            lay.addWidget(self.edit)

            lbl_kbd = QLabel("Enter để tạo · Esc để huỷ", self)
            lbl_kbd.setObjectName("dashboardCreateHint")
            lay.addWidget(lbl_kbd)
            lay.addStretch(1)

            btns = QHBoxLayout()
            btns.setContentsMargins(0, 0, 0, 0)
            btns.setSpacing(8)
            btns.addStretch(1)
            btns.addWidget(self.btn_cancel)
            btns.addWidget(self.btn_confirm)
            lay.addLayout(btns)
            return

        row.addWidget(self.icon_box)
        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(3)
        col.addWidget(lbl_title)
        col.addWidget(self.edit)
        row.addLayout(col, 1)
        row.addWidget(self.btn_cancel, 0, Qt.AlignVCenter)
        row.addWidget(self.btn_confirm, 0, Qt.AlignVCenter)
        lay.addLayout(row)

    def refresh_icons(self):
        box = getattr(self, "icon_box", None)
        if box is None:
            return
        if self._mode == "block":
            size = 16 if self._editing else 20
        else:
            size = 17
        box.setPixmap(get_icon(self._icon_name, "primary", size).pixmap(size, size))

    # ---------------- tương tác ----------------
    def present(self, dialog: QWidget, on_accept=None, title: str | None = None,
                icon_name: str | None = None, hint: str | None = None, ok_text: str | None = None):
        """Chuyển chính thẻ này sang chế độ nhập tên (không mở textbox rời)."""
        self._current_dialog = dialog
        self._on_accept = on_accept
        win_title = (title or getattr(dialog, "windowTitle", lambda: "")() or self.DEFAULT_TITLE).strip()
        self._title = win_title
        self._icon_name = icon_name or "folder_plus"
        self._tip = hint or f"Tự tạo thư mục trong {projects_root()}"
        self._pending_text = ""
        if hasattr(dialog, "edit") and isinstance(dialog.edit, QLineEdit):
            self._pending_text = dialog.edit.text()
        btn_ok = getattr(dialog, "btn_ok", None)
        self._ok_text = ok_text or (
            btn_ok.text() if isinstance(btn_ok, QPushButton) and btn_ok.text() else "Tạo dự án"
        )
        self._editing = True
        self._rebuild()
        self.opened.emit()
        self.show()
        self.edit.setFocus()
        self.edit.selectAll()

    def _handle_confirm(self):
        val = self.edit.text().strip()
        if not val:
            self.edit.setFocus()
            return
        dlg = self._current_dialog
        cb = self._on_accept
        if dlg is None:
            return
        if hasattr(dlg, "edit") and isinstance(dlg.edit, QLineEdit):
            dlg.edit.setText(val)
        # Gọi tạo dự án TRƯỚC khi đóng thẻ: chuyển cảnh chụp màn hình lúc thẻ còn nguyên, rồi thẻ đóng cùng lúc
        # đổi sang workspace phía sau lớp phủ (đóng trước thì hàng thẻ biến mất, danh sách nhảy lên trước khi phủ).
        self._current_dialog = self._on_accept = None
        if cb is not None:
            cb(dlg)
        self._current_dialog = dlg
        fx = getattr(self.window(), "_fx", None)
        if fx is not None and hasattr(fx, "defer"):
            fx.defer(self.close_card)
        else:
            self.close_card()

    def close_card(self):
        """Huỷ nhập tên: xoá form tạm và trả thẻ về trạng thái rảnh."""
        if self._current_dialog is not None:
            dlg = self._current_dialog
            self._current_dialog = None
            self._on_accept = None
            dlg.deleteLater()
        if not self._editing:
            return
        self._editing = False
        self._title = self.DEFAULT_TITLE
        self._icon_name = "plus"
        self._pending_text = ""
        self._rebuild()
        self.closed.emit()

    def eventFilter(self, obj, event):
        if obj is getattr(self, "edit", None) and event.type() == QEvent.KeyPress and event.key() == Qt.Key_Escape:
            self.close_card()
            return True
        return super().eventFilter(obj, event)

    def mouseReleaseEvent(self, event):
        if not self._editing and event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.activate_requested.emit()
            return
        super().mouseReleaseEvent(event)


class WelcomeDashboard(QWidget):
    """
    Trang chủ bố cục Studio tinh giản:
    - Trên: thanh điều hướng thương hiệu, trạng thái phần cứng, hành động dự án và tiện ích hệ thống.
    - Dưới: danh sách/khối dự án gần đây kèm tìm kiếm, đổi tên trực tiếp trên thẻ và trạng thái rỗng.
    """
    new_project_requested = Signal()
    open_project_requested = Signal()
    open_recent_requested = Signal(str)
    rename_project_requested = Signal(str)
    rename_committed = Signal(str, str)
    delete_project_requested = Signal(str)
    forget_recent_requested = Signal(str)
    project_status_toggled = Signal(str, str)
    resume_workspace_requested = Signal()
    settings_requested = Signal()
    # DEPRECATED: giữ signal để main_window bản cũ (patch cập nhật lệch tệp) còn connect được.
    theme_toggle_requested = Signal()

    RAIL_WIDTH = 280

    def __init__(self, parent=None):
        super().__init__(parent)
        self._recent_items: list[dict] = []
        self._row_cards: list[_ProjectCardBase] = []
        self._active_project_path: str | None = None
        self._has_active_content = False
        self._view_mode = self._load_saved_view_mode()
        self._grid_cols = 0
        self._reflow_timer = QTimer(self)
        self._reflow_timer.setSingleShot(True)
        self._reflow_timer.setInterval(0)
        self._reflow_timer.timeout.connect(self._relayout_grid)
        self._thumb_loader = ProjectThumbnailLoader(self)
        self._thumb_loader.thumbnail_ready.connect(self._on_thumbnail_ready)
        self._build_ui()
        self.new_project_requested.connect(self._cancel_all_card_edits)
        self.inline_card.activate_requested.connect(self.new_project_requested.emit)
        self.inline_card.opened.connect(self._cancel_all_card_edits)
        theme.theme_changed.connect(self._on_theme_changed)
        self.destroyed.connect(lambda *_: self._disconnect_theme_slot(self._on_theme_changed))

    @staticmethod
    def _disconnect_theme_slot(slot):
        try:
            theme.theme_changed.disconnect(slot)
        except (RuntimeError, TypeError, SystemError):
            pass

    @staticmethod
    def _load_saved_view_mode() -> str:
        """Bố cục mặc định của trang chủ là KHỐI.

        Bản cũ có thể đã lưu sẵn "list" mà người dùng không chủ động chọn, nên lần đầu chạy bản này
        ta đưa về "block" một lần (cờ `dashboard_layout_user_set`) rồi mới tôn trọng lựa chọn của người dùng.
        """
        try:
            from src.core.system_settings import SystemSettingsManager
            manager = SystemSettingsManager()
            settings = manager.settings
            if not getattr(settings, "dashboard_layout_user_set", False):
                settings.dashboard_layout = "block"
                settings.dashboard_layout_user_set = True
                manager.save()
                return "block"
            mode = getattr(settings, "dashboard_layout", "block")
            return mode if mode in ("list", "block") else "block"
        except Exception:
            return "block"

    def _build_ui(self):
        self.setObjectName("dashboardMain")
        self.setAttribute(Qt.WA_StyledBackground, True)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ---- 1. Thanh tiêu đề full-bleed tinh giản (Neo toàn bề ngang cửa sổ, hết cảm giác trống trải)
        top_bar_frame = QFrame(self)
        top_bar_frame.setObjectName("dashboardTopBar")
        top_bar_frame.setAttribute(Qt.WA_StyledBackground, True)
        top_bar_frame.setFixedHeight(56)
        self._top_bar_layout = QHBoxLayout(top_bar_frame)
        self._top_bar_layout.setContentsMargins(36, 0, 36, 0)
        self._top_bar_layout.setSpacing(10)

        self.brand_icon = QLabel(top_bar_frame)
        self.brand_icon.setObjectName("dashboardBrandIcon")
        self.brand_icon.setFixedSize(30, 30)
        self.brand_icon.setAlignment(Qt.AlignCenter)
        self._top_bar_layout.addWidget(self.brand_icon)

        title = QLabel("Script Extractor", top_bar_frame)
        title.setObjectName("dashboardTitle")
        self._top_bar_layout.addWidget(title)

        cuda_ready = BaseCTranslate2Engine.is_cuda_available()
        self.lbl_telemetry = QLabel("GPU CUDA" if cuda_ready else "CPU", top_bar_frame)
        self.lbl_telemetry.setObjectName("dashboardTelemetryOk" if cuda_ready else "dashboardTelemetryWarn")
        self.lbl_telemetry.setFixedHeight(22)
        self.lbl_telemetry.setAlignment(Qt.AlignCenter)
        self.lbl_telemetry.setToolTip("GPU NVIDIA CUDA sẵn sàng" if cuda_ready else "Đang chạy chế độ CPU")
        self._top_bar_layout.addWidget(self.lbl_telemetry, 0, Qt.AlignVCenter)

        self._top_bar_layout.addStretch(1)

        self.btn_resume = QPushButton("  Tiếp tục", top_bar_frame)
        self.btn_resume.setObjectName("dashboardResumeBtn")
        self.btn_resume.setCursor(Qt.PointingHandCursor)
        self.btn_resume.setFixedHeight(32)
        self.btn_resume.setIconSize(QSize(14, 14))
        self.btn_resume.clicked.connect(self.resume_workspace_requested.emit)
        self.btn_resume.hide()
        self._top_bar_layout.addWidget(self.btn_resume)

        self.btn_open = QPushButton("  Mở dự án…", top_bar_frame)
        self.btn_open.setObjectName("dashboardSecondaryBtn")
        self.btn_open.setCursor(Qt.PointingHandCursor)
        self.btn_open.setFixedHeight(32)
        self.btn_open.setIconSize(QSize(14, 14))
        self.btn_open.clicked.connect(self.open_project_requested.emit)
        self._top_bar_layout.addWidget(self.btn_open)

        # Không còn nút "Dự án mới" trên thanh tiêu đề: tạo dự án chỉ có một lối vào là thẻ trong lưới.
        # Phím tắt Ctrl+Alt+N vẫn phát new_project_requested như cũ (không đổi menu/phím tắt).
        sep = QFrame(top_bar_frame)
        sep.setObjectName("dashboardTopDivider")
        sep.setFixedSize(1, 18)
        self._top_bar_layout.addWidget(sep)

        root_dir = projects_root()
        self.btn_root_dir = QToolButton(top_bar_frame)
        self.btn_root_dir.setObjectName("dashboardUtilityBtn")
        self.btn_root_dir.setToolTip(f"Thư mục dự án ({root_dir})")
        self.btn_root_dir.setFixedSize(32, 32)
        self.btn_root_dir.setIconSize(QSize(15, 15))
        self.btn_root_dir.setCursor(Qt.PointingHandCursor)
        self.btn_root_dir.clicked.connect(lambda: os.makedirs(root_dir, exist_ok=True) or open_directory(root_dir))
        self._top_bar_layout.addWidget(self.btn_root_dir)

        self.btn_settings = QToolButton(top_bar_frame)
        self.btn_settings.setObjectName("dashboardUtilityBtn")
        self.btn_settings.setToolTip("Cài đặt hệ thống & phím tắt")
        self.btn_settings.setFixedSize(32, 32)
        self.btn_settings.setIconSize(QSize(15, 15))
        self.btn_settings.setCursor(Qt.PointingHandCursor)
        self.btn_settings.clicked.connect(self.settings_requested.emit)
        self._top_bar_layout.addWidget(self.btn_settings)

        root.addWidget(top_bar_frame)

        # ---- 2. Vùng nội dung chính tràn rộng cân đối (không bị addStretch bóp hẹp)
        main = QWidget(self)
        main.setObjectName("dashboardCanvas")
        main.setAttribute(Qt.WA_StyledBackground, True)
        main.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self._body_layout = QVBoxLayout(main)
        self._body_layout.setContentsMargins(36, 24, 36, 18)
        self._body_layout.setSpacing(16)

        header_row = QHBoxLayout()
        header_row.setContentsMargins(0, 0, 0, 0)
        header_row.setSpacing(10)
        heading = QLabel("Dự án gần đây", main)
        heading.setObjectName("dashboardSectionTitle")
        header_row.addWidget(heading)

        self.lbl_count = QLabel("0", main)
        self.lbl_count.setObjectName("dashboardCountBadge")
        header_row.addWidget(self.lbl_count)
        header_row.addStretch(1)

        self.txt_search = QLineEdit(main)
        self.txt_search.setObjectName("dashboardSearch")
        self.txt_search.setPlaceholderText("Tìm dự án...")
        self.txt_search.setClearButtonEnabled(True)
        self.txt_search.setFixedWidth(240)
        self.txt_search.textChanged.connect(lambda _t: self._rebuild_cards())
        header_row.addWidget(self.txt_search)

        view_toggle = QFrame(main)
        view_toggle.setObjectName("dashboardViewToggle")
        view_toggle.setFixedHeight(32)
        vt_lay = QHBoxLayout(view_toggle)
        vt_lay.setContentsMargins(3, 3, 3, 3)
        vt_lay.setSpacing(2)

        self.btn_view_list = QToolButton(view_toggle)
        self.btn_view_list.setObjectName("dashboardViewBtn")
        self.btn_view_list.setFixedSize(28, 24)
        self.btn_view_list.setIconSize(QSize(14, 14))
        self.btn_view_list.setCursor(Qt.PointingHandCursor)
        self.btn_view_list.setToolTip("Bố cục danh sách (List)")
        self.btn_view_list.clicked.connect(lambda: self.set_view_mode("list"))
        vt_lay.addWidget(self.btn_view_list)

        self.btn_view_block = QToolButton(view_toggle)
        self.btn_view_block.setObjectName("dashboardViewBtn")
        self.btn_view_block.setFixedSize(28, 24)
        self.btn_view_block.setIconSize(QSize(14, 14))
        self.btn_view_block.setCursor(Qt.PointingHandCursor)
        self.btn_view_block.setToolTip("Bố cục khối kèm ảnh xem trước (Block)")
        self.btn_view_block.clicked.connect(lambda: self.set_view_mode("block"))
        vt_lay.addWidget(self.btn_view_block)

        header_row.addWidget(view_toggle)
        self._body_layout.addLayout(header_row)

        # Thẻ tạo dự án nằm ngay trong lưới (ô đầu tiên), không còn thanh nhập tên riêng phía trên.
        self.inline_card = _NewProjectCard(main)

        self.scroll = QScrollArea(main)
        self.scroll.setObjectName("dashboardScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        # Màn hình chính không hiện thanh lăn: lưới dự án vẫn cuộn bằng con lăn chuột / phím trang,
        # chỉ bỏ thanh kéo-thả vì nó che mép thẻ và lệch tông nền. Không thêm màu/style mới:
        # nền lưới vẫn lấy từ QSS theme.py nên Light & Dark giữ nguyên.
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.viewport().installEventFilter(self)
        self.cards_host = QWidget(self.scroll)
        self.cards_host.setObjectName("dashboardCardsHost")
        self.cards_layout = QGridLayout(self.cards_host)
        self.cards_layout.setContentsMargins(0, 0, 0, 0)
        self.cards_layout.setHorizontalSpacing(14)
        self.cards_layout.setVerticalSpacing(14)
        self.scroll.setWidget(self.cards_host)
        self._body_layout.addWidget(self.scroll, 1)

        # empty_box chỉ còn dùng cho trạng thái "tìm không thấy" (không lặp lại nút tạo dự án).
        self.empty_box = QFrame(main)
        self.empty_box.setObjectName("dashboardEmpty")
        self.empty_box.setAttribute(Qt.WA_StyledBackground, True)
        e_lay = QVBoxLayout(self.empty_box)
        e_lay.setContentsMargins(24, 32, 24, 32)
        e_lay.setSpacing(10)
        e_lay.setAlignment(Qt.AlignCenter)

        self.empty_icon = QLabel(self.empty_box)
        self.empty_icon.setObjectName("dashboardEmptyIcon")
        self.empty_icon.setFixedSize(48, 48)
        self.empty_icon.setAlignment(Qt.AlignCenter)
        e_lay.addWidget(self.empty_icon, alignment=Qt.AlignCenter)

        self.lbl_empty_title = QLabel("Chưa có dự án nào", self.empty_box)
        self.lbl_empty_title.setObjectName("dashboardCardTitle")
        self.lbl_empty_title.setAlignment(Qt.AlignCenter)
        e_lay.addWidget(self.lbl_empty_title)

        self.lbl_empty_desc = QLabel("Thử từ khoá khác hoặc xoá bộ lọc tìm kiếm.", self.empty_box)
        self.lbl_empty_desc.setObjectName("dashboardCardDesc")
        self.lbl_empty_desc.setWordWrap(True)
        self.lbl_empty_desc.setAlignment(Qt.AlignCenter)
        e_lay.addWidget(self.lbl_empty_desc)

        self._body_layout.addWidget(self.empty_box, 1)

        footer_hint = QLabel("Ctrl+Alt+N  Dự án mới   ·   Ctrl+Alt+O  Mở dự án   ·   Ctrl+,  Cài đặt hệ thống", main)
        footer_hint.setObjectName("dashboardFooterHint")
        footer_hint.setAlignment(Qt.AlignCenter)
        self._body_layout.addWidget(footer_hint)

        root.addWidget(main, 1)
        self._sync_horizontal_margins()
        self._sync_view_toggle_state()
        self._refresh_icons()

    def _sync_horizontal_margins(self):
        pad_x = max(36, (self.width() - 1080) // 2)
        self._top_bar_layout.setContentsMargins(pad_x, 0, pad_x, 0)
        self._body_layout.setContentsMargins(pad_x, 28, pad_x, 18)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._sync_horizontal_margins()

    def view_mode(self) -> str:
        return self._view_mode

    def set_view_mode(self, mode: str, persist: bool = True):
        nxt = mode if mode in ("list", "block") else "block"
        changed = nxt != self._view_mode
        self._view_mode = nxt
        self._sync_view_toggle_state()
        self._refresh_icons()
        if persist and changed:
            try:
                from src.core.system_settings import SystemSettingsManager
                mgr = SystemSettingsManager()
                mgr.settings.dashboard_layout = nxt
                mgr.settings.dashboard_layout_user_set = True   # đánh dấu người dùng chủ động chọn
                mgr.save()
            except Exception:
                pass
        if changed:
            self._rebuild_cards()

    def _sync_view_toggle_state(self):
        for btn, mode in ((self.btn_view_list, "list"), (self.btn_view_block, "block")):
            active = (self._view_mode == mode)
            if btn.property("active") != active:
                btn.setProperty("active", active)
                btn.style().unpolish(btn)
                btn.style().polish(btn)

    def eventFilter(self, watched, event):
        if watched is getattr(getattr(self, "scroll", None), "viewport", lambda: None)() and event.type() == QEvent.Resize:
            if self._view_mode == "block" and self._row_cards:
                if self._block_columns() != self._grid_cols and not self._reflow_timer.isActive():
                    self._reflow_timer.start()
        return super().eventFilter(watched, event)

    def _block_columns(self) -> int:
        vp_w = self.scroll.viewport().width()
        avail = (vp_w - 4) if vp_w > 160 else max(760, min(1008, self.width() - 72 if self.width() > 200 else 1000))
        spacing = 16
        return max(1, min(3, (avail + spacing) // (_ProjectBlockCard.MIN_WIDTH + spacing)))

    def set_active_project(self, path: str | None, has_content: bool = False):
        self._active_project_path = path
        self._has_active_content = has_content
        self.btn_resume.setVisible(bool(path or has_content))
        self._rebuild_cards()

    def set_recent_projects(self, items: list[dict]):
        """items: [{'path', 'name', 'modified', ...}] mới nhất trước (project_service.recent_projects)."""
        self._recent_items = list(items)
        self._rebuild_cards()

    def _on_thumbnail_ready(self, media_path: str, pixmap: QPixmap):
        target = os.path.normcase(os.path.abspath(media_path))
        for card in self._row_cards:
            if card.preview_media and os.path.normcase(os.path.abspath(card.preview_media)) == target:
                card.set_thumbnail(pixmap)

    def _relayout_grid(self):
        # Xóa vị trí cũ trong grid mà không hủy card
        while self.cards_layout.count():
            self.cards_layout.takeAt(0)
        items: list[QWidget] = list(self._row_cards)
        if not self.inline_card.isHidden():
            items.insert(0, self.inline_card)
        for c in range(max(4, self._grid_cols) + 2):
            self.cards_layout.setColumnStretch(c, 0)
        for r in range(len(items) + 2):
            self.cards_layout.setRowStretch(r, 0)

        is_block = (self._view_mode == "block")
        cols = self._block_columns() if is_block else 1
        self._grid_cols = cols
        self.cards_layout.setHorizontalSpacing(16 if is_block else 0)
        self.cards_layout.setVerticalSpacing(16 if is_block else 10)

        for idx, widget in enumerate(items):
            row = idx // cols
            col = idx % cols
            self.cards_layout.addWidget(widget, row, col)

        for c in range(cols):
            self.cards_layout.setColumnStretch(c, 1)
        last_row = (len(items) + cols - 1) // cols if items else 0
        self.cards_layout.setRowStretch(last_row, 1)

    def _cancel_all_card_edits(self, except_card=None):
        for c in self._row_cards:
            if c is not except_card and getattr(c, "_editing", False):
                c.cancel_inline_rename()

    def _on_card_rename_started(self, sender_card: _ProjectCardBase, path: str):
        if self.inline_card.isVisible():
            self.inline_card.close_card()
        self._cancel_all_card_edits(except_card=sender_card)
        self.rename_project_requested.emit(path)

    def _on_card_status_toggled(self, path: str, new_status: str):
        key = os.path.normcase(os.path.abspath(path))
        for it in self._recent_items:
            if os.path.normcase(os.path.abspath(it["path"])) == key:
                it["status"] = new_status
                break
        self.project_status_toggled.emit(path, new_status)

    def _rebuild_cards(self):
        for card in self._row_cards:
            card.hide()
            self.cards_layout.removeWidget(card)
            card.setParent(None)
            card.deleteLater()
        self._row_cards.clear()

        query = self.txt_search.text().strip().lower()
        filtered = [
            it for it in self._recent_items
            if not query
            or query in it["name"].lower()
            or query in it["path"].lower()
            or query in str(it.get("clip_name") or "").lower()
        ]
        self.lbl_count.setText(str(len(filtered)))

        # Thẻ tạo dự án luôn nằm trong lưới ở ô đầu tiên; ẩn khi đang tìm kiếm để lưới chỉ hiện kết quả.
        self.inline_card.set_mode(self._view_mode)
        self.inline_card.set_hint(
            "Chưa có dự án nào — đặt tên rồi nhấn Enter để bắt đầu"
            if not filtered else _NewProjectCard.DEFAULT_HINT
        )
        self.inline_card.setVisible(not query)

        active_key = os.path.normcase(os.path.abspath(self._active_project_path)) if self._active_project_path else None
        card_cls = _ProjectBlockCard if self._view_mode == "block" else _ProjectRowCard
        for it in filtered:
            is_active = bool(active_key and os.path.normcase(os.path.abspath(it["path"])) == active_key)
            card = card_cls(it, is_active=is_active, parent=self.cards_host)
            card.open_requested.connect(self.open_recent_requested.emit)
            card.rename_requested.connect(lambda p, c=card: self._on_card_rename_started(c, p))
            card.rename_committed.connect(self.rename_committed.emit)
            card.open_folder_requested.connect(lambda p: open_directory(p))
            card.delete_requested.connect(self.delete_project_requested.emit)
            card.forget_requested.connect(self.forget_recent_requested.emit)
            card.status_toggled.connect(self._on_card_status_toggled)
            if it.get("has_video") and it.get("preview_media") and it.get("media_exists"):
                pix = self._thumb_loader.request(it["preview_media"])
                if pix is not None:
                    card.set_thumbnail(pix)
            self._row_cards.append(card)

        self._relayout_grid()

        # Lưới luôn hiện (ít nhất là thẻ tạo dự án); hộp thông báo chỉ dành cho "tìm không thấy".
        no_result = bool(query) and not filtered
        self.scroll.setVisible(not no_result)
        self.empty_box.setVisible(no_result)
        if no_result:
            self.lbl_empty_title.setText("Không tìm thấy dự án phù hợp")
            self.lbl_empty_desc.setText("Thử từ khoá khác hoặc xoá bộ lọc tìm kiếm.")

    def _refresh_icons(self):
        self.brand_icon.setPixmap(get_icon("waveform", "primary", 16).pixmap(16, 16))
        self.btn_open.setIcon(get_icon("folder_open", "text_secondary", 14))
        self.btn_resume.setIcon(get_icon("arrow_right_circle", "primary", 14))
        self.btn_root_dir.setIcon(get_icon("folder", "text_secondary", 15))
        self.btn_settings.setIcon(get_icon("settings", "text_secondary", 15))
        self.btn_view_list.setIcon(get_icon("list", "primary" if self._view_mode == "list" else "text_muted", 14))
        self.btn_view_block.setIcon(get_icon("grid", "primary" if self._view_mode == "block" else "text_muted", 14))
        self.empty_icon.setPixmap(get_icon("search", "text_muted", 22).pixmap(22, 22))
        self.inline_card.refresh_icons()
        for card in self._row_cards:
            card.refresh_icons()

    def _on_theme_changed(self, _mode: str):
        self._sync_view_toggle_state()
        self._refresh_icons()
