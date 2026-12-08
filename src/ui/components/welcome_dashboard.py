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
                dark = theme.mode == "dark"
                bg = QColor("#1C1D22") if dark else (QColor("#23252C") if (self._has_video or self._clip_count > 0) else theme.qcolor("primary_container"))
                p.fillRect(r, bg)
                icon_color = "#B4B6C2" if (dark or self._has_video or self._clip_count > 0) else theme.color("primary")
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
                veil = QColor(22, 23, 28, 120) if theme.mode == "dark" else QColor(240, 241, 245, 115)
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

        for btn in self._create_action_buttons(26):
            footer.addWidget(btn)
        body.addLayout(footer)

        lay.addWidget(body_host, 0)
        self.refresh_icons()


class _CreateProjectTile(QFrame):
    """Ô thao tác nhanh dạng nét đứt trong lưới Block (Tạo mới / Mở dự án) để bố cục cân đối khi ít dự án."""
    clicked = Signal()

    def __init__(
        self,
        title: str = "Tạo dự án mới",
        hint: str = "Khởi tạo timeline & phụ đề mới",
        icon_name: str = "plus",
        parent=None,
    ):
        super().__init__(parent)
        self._icon_name = icon_name
        self.setObjectName("dashboardCreateTile")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumWidth(_ProjectBlockCard.MIN_WIDTH)
        self.setFixedHeight(254)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 20, 20, 20)
        lay.setSpacing(8)
        lay.setAlignment(Qt.AlignCenter)

        self.icon_box = QLabel(self)
        self.icon_box.setObjectName("dashboardBrandIcon")
        self.icon_box.setFixedSize(44, 44)
        self.icon_box.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.icon_box, alignment=Qt.AlignCenter)

        lbl_title = QLabel(title, self)
        lbl_title.setObjectName("dashboardCreateTitle")
        lbl_title.setAlignment(Qt.AlignCenter)
        lay.addWidget(lbl_title)

        lbl_hint = QLabel(hint, self)
        lbl_hint.setObjectName("dashboardCreateHint")
        lbl_hint.setAlignment(Qt.AlignCenter)
        lay.addWidget(lbl_hint)

        self.refresh_icons()

    def refresh_icons(self):
        self.icon_box.setPixmap(get_icon(self._icon_name, "primary", 20).pixmap(20, 20))

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.rect().contains(event.pos()):
            self.clicked.emit()
            return
        super().mouseReleaseEvent(event)


class _NewProjectInlineCard(QFrame):
    """
    Thanh tạo dự án mới tinh giản (58px) căn thẳng với vùng nội dung, không chừa khoảng trống thừa.
    Tương thích giao diện .present(form, on_accept=...) / .close_card() của InlineCard.
    """
    opened = Signal()
    closed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("inlineCard")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._current_dialog = None
        self._on_accept = None
        self._icon_name = "folder_plus"

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 2)
        outer.setSpacing(0)

        self.surface = QFrame(self)
        self.surface.setObjectName("dashboardNewProjectCard")
        self.surface.setFixedHeight(58)
        outer.addWidget(self.surface)

        row = QHBoxLayout(self.surface)
        row.setContentsMargins(14, 10, 14, 10)
        row.setSpacing(12)

        self.icon_tile = QLabel(self.surface)
        self.icon_tile.setObjectName("dashboardIconTile")
        self.icon_tile.setFixedSize(34, 34)
        self.icon_tile.setAlignment(Qt.AlignCenter)
        row.addWidget(self.icon_tile)

        self.lbl_title = QLabel("Dự án mới", self.surface)
        self.lbl_title.setObjectName("dashboardRowTitle")
        row.addWidget(self.lbl_title)

        self.edit = QLineEdit(self.surface)
        self.edit.setObjectName("dashboardNewProjectInput")
        self.edit.setFixedHeight(34)
        self.edit.setMinimumWidth(200)
        self.edit.setPlaceholderText("Nhập tên dự án mới…")
        self.edit.returnPressed.connect(self._handle_confirm)
        self.edit.installEventFilter(self)
        row.addWidget(self.edit, 1)

        self.btn_cancel = QPushButton("Huỷ", self.surface)
        self.btn_cancel.setObjectName("dashboardSecondaryBtn")
        self.btn_cancel.setCursor(Qt.PointingHandCursor)
        self.btn_cancel.setFixedHeight(34)
        self.btn_cancel.setMinimumWidth(68)
        self.btn_cancel.clicked.connect(self.close_card)
        row.addWidget(self.btn_cancel)

        self.btn_confirm = QPushButton("Tạo dự án", self.surface)
        self.btn_confirm.setObjectName("primaryButton")
        self.btn_confirm.setCursor(Qt.PointingHandCursor)
        self.btn_confirm.setFixedHeight(34)
        self.btn_confirm.setMinimumWidth(104)
        self.btn_confirm.clicked.connect(self._handle_confirm)
        row.addWidget(self.btn_confirm)

        self._refresh_icons()
        theme.theme_changed.connect(lambda _m: self._refresh_icons())
        self.hide()

    def _refresh_icons(self):
        self.icon_tile.setPixmap(get_icon(getattr(self, "_icon_name", "folder_plus"), "primary", 17).pixmap(17, 17))

    def eventFilter(self, obj, event):
        if obj is self.edit and event.type() == QEvent.KeyPress and event.key() == Qt.Key_Escape:
            self.close_card()
            return True
        return super().eventFilter(obj, event)

    def present(self, dialog: QWidget, on_accept=None, title: str | None = None,
                icon_name: str | None = None, hint: str | None = None, ok_text: str | None = None):
        self._current_dialog = dialog
        self._on_accept = on_accept
        win_title = (title or getattr(dialog, "windowTitle", lambda: "")() or "Dự án mới").strip()
        self.lbl_title.setText(win_title)
        self._icon_name = icon_name or "folder_plus"
        tip = hint or f"Tự tạo thư mục trong {projects_root()}"
        self.lbl_title.setToolTip(tip)
        self.edit.setToolTip(tip)
        btn_ok = getattr(dialog, "btn_ok", None)
        btn_label = ok_text or (btn_ok.text() if isinstance(btn_ok, QPushButton) and btn_ok.text() else "Tạo dự án")
        self.btn_confirm.setText(btn_label)
        self._refresh_icons()
        default_text = ""
        if hasattr(dialog, "edit") and isinstance(dialog.edit, QLineEdit):
            default_text = dialog.edit.text()
        self.edit.setText(default_text)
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
        if self._current_dialog is not None:
            dlg = self._current_dialog
            self._current_dialog = None
            self._on_accept = None
            dlg.deleteLater()
        if self.isVisible():
            self.hide()
            self.closed.emit()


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
        self.inline_card.opened.connect(self._cancel_all_card_edits)
        theme.theme_changed.connect(self._on_theme_changed)

    @staticmethod
    def _load_saved_view_mode() -> str:
        try:
            from src.core.system_settings import SystemSettingsManager
            mode = getattr(SystemSettingsManager().settings, "dashboard_layout", "block")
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

        self.btn_new = QPushButton("  Dự án mới", top_bar_frame)
        self.btn_new.setObjectName("primaryButton")
        self.btn_new.setCursor(Qt.PointingHandCursor)
        self.btn_new.setFixedHeight(32)
        self.btn_new.setIconSize(QSize(14, 14))
        self.btn_new.clicked.connect(self.new_project_requested.emit)
        self._top_bar_layout.addWidget(self.btn_new)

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

        self.btn_theme = QToolButton(top_bar_frame)
        self.btn_theme.setObjectName("dashboardUtilityBtn")
        self.btn_theme.setFixedSize(32, 32)
        self.btn_theme.setIconSize(QSize(15, 15))
        self.btn_theme.setCursor(Qt.PointingHandCursor)
        self.btn_theme.clicked.connect(self.theme_toggle_requested.emit)
        self._top_bar_layout.addWidget(self.btn_theme)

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

        self.inline_card = _NewProjectInlineCard(main)
        self._body_layout.addWidget(self.inline_card)

        self.scroll = QScrollArea(main)
        self.scroll.setObjectName("dashboardScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.viewport().installEventFilter(self)
        self.cards_host = QWidget(self.scroll)
        self.cards_host.setObjectName("dashboardCardsHost")
        self.cards_layout = QGridLayout(self.cards_host)
        self.cards_layout.setContentsMargins(0, 0, 0, 0)
        self.cards_layout.setHorizontalSpacing(14)
        self.cards_layout.setVerticalSpacing(14)
        self.scroll.setWidget(self.cards_host)
        self._body_layout.addWidget(self.scroll, 1)

        self._extra_tiles: list[_CreateProjectTile] = []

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

        self.lbl_empty_desc = QLabel("Tạo một dự án mới để bắt đầu trích xuất phụ đề và dựng phim.", self.empty_box)
        self.lbl_empty_desc.setObjectName("dashboardCardDesc")
        self.lbl_empty_desc.setWordWrap(True)
        self.lbl_empty_desc.setAlignment(Qt.AlignCenter)
        e_lay.addWidget(self.lbl_empty_desc)

        self.btn_empty_new = QPushButton("Tạo dự án mới", self.empty_box)
        self.btn_empty_new.setObjectName("primaryButton")
        self.btn_empty_new.setCursor(Qt.PointingHandCursor)
        self.btn_empty_new.setFixedHeight(34)
        self.btn_empty_new.clicked.connect(self.new_project_requested.emit)
        e_lay.addSpacing(4)
        e_lay.addWidget(self.btn_empty_new, alignment=Qt.AlignCenter)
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
        items: list[QWidget] = list(self._row_cards) + list(self._extra_tiles)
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
        for tile in self._extra_tiles:
            tile.hide()
            self.cards_layout.removeWidget(tile)
            tile.setParent(None)
            tile.deleteLater()
        self._extra_tiles.clear()

        query = self.txt_search.text().strip().lower()
        filtered = [
            it for it in self._recent_items
            if not query
            or query in it["name"].lower()
            or query in it["path"].lower()
            or query in str(it.get("clip_name") or "").lower()
        ]
        self.lbl_count.setText(str(len(filtered)))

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

        if self._view_mode == "block" and filtered and not query:
            t_new = _CreateProjectTile("Tạo dự án mới", "Khởi tạo timeline & phụ đề mới", "plus", self.cards_host)
            t_new.clicked.connect(self.new_project_requested.emit)
            self._extra_tiles.append(t_new)
            if len(filtered) == 1:
                t_open = _CreateProjectTile("Mở dự án có sẵn…", "Chọn tệp .sesproj từ máy tính", "folder_open", self.cards_host)
                t_open.clicked.connect(self.open_project_requested.emit)
                self._extra_tiles.append(t_open)

        self._relayout_grid()

        has_cards = bool(filtered)
        self.scroll.setVisible(has_cards)
        self.empty_box.setVisible(not has_cards)
        if not has_cards:
            if query and self._recent_items:
                self.lbl_empty_title.setText("Không tìm thấy dự án phù hợp")
                self.lbl_empty_desc.setText("Thử từ khoá khác hoặc xoá bộ lọc tìm kiếm.")
                self.btn_empty_new.setVisible(False)
            else:
                self.lbl_empty_title.setText("Chưa có dự án nào")
                self.lbl_empty_desc.setText("Tạo một dự án mới để bắt đầu trích xuất phụ đề và dựng phim.")
                self.btn_empty_new.setVisible(True)

    def _refresh_icons(self):
        dark = theme.mode == "dark"
        self.brand_icon.setPixmap(get_icon("waveform", "primary", 16).pixmap(16, 16))
        self.btn_new.setIcon(get_icon("file_plus", "on_primary", 14))
        self.btn_open.setIcon(get_icon("folder_open", "text_secondary", 14))
        self.btn_resume.setIcon(get_icon("arrow_right_circle", "primary", 14))
        self.btn_root_dir.setIcon(get_icon("folder", "text_secondary", 15))
        self.btn_theme.icon_name = "sun" if dark else "moon"
        self.btn_theme.setToolTip("Chuyển sang giao diện sáng" if dark else "Chuyển sang giao diện tối")
        self.btn_theme.setIcon(get_icon(self.btn_theme.icon_name, "text_secondary", 15))
        self.btn_settings.setIcon(get_icon("settings", "text_secondary", 15))
        self.btn_view_list.setIcon(get_icon("list", "primary" if self._view_mode == "list" else "text_muted", 14))
        self.btn_view_block.setIcon(get_icon("grid", "primary" if self._view_mode == "block" else "text_muted", 14))
        self.empty_icon.setPixmap(get_icon("folder_open", "text_muted", 22).pixmap(22, 22))
        for card in self._row_cards:
            card.refresh_icons()
        for tile in getattr(self, "_extra_tiles", []):
            tile.refresh_icons()

    def _on_theme_changed(self, _mode: str):
        self._sync_view_toggle_state()
        self._refresh_icons()
