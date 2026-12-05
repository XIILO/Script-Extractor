# -*- coding: utf-8 -*-
"""
Bộ điều phối cập nhật dùng chung cho cả kiểm tra ngầm lúc khởi động và nút 'Cập nhật' trong Cài đặt:
- Khóa single-flight chống chạy trùng / bấm đúp.
- Hỗ trợ hủy tải thực sự giữa chừng (threading.Event + dọn tệp tạm).
- Hỗ trợ 'Bỏ qua bản này' khi nhắc tự động lúc khởi động.
- Chặn cập nhật khi AI đang chạy; hỏi lưu dự án chưa lưu; tắt API server & giải phóng bộ nhớ trước khi hoán đổi.
"""
from __future__ import annotations

import os
import threading

from PySide6.QtCore import QObject, Qt, QThread, Signal
from PySide6.QtWidgets import QMessageBox, QProgressDialog, QPushButton, QWidget

from src.core.system_settings import SystemSettings, SystemSettingsManager
from src.core.utils import AppEnvironment
from src.core.version import APP_VERSION, RUNTIME_ABI
from src.services.updater_service import (
    UpdateCancelledError,
    UpdateInfo,
    check_for_update,
    full_reinstall_reason,
    is_portable_frozen,
    launch_swap_and_restart,
    stage_patch_from_url,
)


class _UpdateCheckThread(QThread):
    finished_ok = Signal(object)
    finished_err = Signal(str)

    def __init__(self, manifest_url: str, timeout: float, parent=None):
        super().__init__(parent)
        self._manifest_url = manifest_url
        self._timeout = timeout

    def run(self):
        try:
            info = check_for_update(self._manifest_url, timeout=self._timeout)
            self.finished_ok.emit(info)
        except Exception as ex:
            self.finished_err.emit(str(ex))


class _UpdateDownloadThread(QThread):
    progress_changed = Signal(int, int)
    finished_ok = Signal(str, str)
    finished_cancelled = Signal()
    finished_err = Signal(str)

    def __init__(
        self,
        info: UpdateInfo,
        base_dir: str,
        cancel_event: threading.Event,
        parent=None,
    ):
        super().__init__(parent)
        self._info = info
        self._base_dir = base_dir
        self._cancel_event = cancel_event

    def run(self):
        try:
            app_new_dir, staged_ver = stage_patch_from_url(
                self._info,
                self._base_dir,
                progress_cb=lambda done, total: self.progress_changed.emit(int(done), int(total)),
                cancel_event=self._cancel_event,
            )
            self.finished_ok.emit(app_new_dir, staged_ver)
        except UpdateCancelledError:
            self.finished_cancelled.emit()
        except Exception as ex:
            self.finished_err.emit(str(ex))


class UpdateController(QObject):
    """Singleton điều phối toàn bộ vòng đời kiểm tra, tải và áp dụng bản cập nhật."""

    _instance: UpdateController | None = None

    def __new__(cls, *args, **kwargs):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance

    def __init__(self, parent=None):
        if getattr(self, "_initialized", False):
            return
        super().__init__(parent)
        self._busy = False
        self._check_thread: _UpdateCheckThread | None = None
        self._dl_thread: _UpdateDownloadThread | None = None
        self._dl_progress: QProgressDialog | None = None
        self._cancel_event: threading.Event | None = None
        self._initialized = True

    @property
    def is_busy(self) -> bool:
        return self._busy

    @staticmethod
    def _find_app_window(widget: QWidget | None):
        cur = widget
        while cur is not None:
            if hasattr(cur, "task_manager") and hasattr(cur, "_confirm_leave_project"):
                return cur
            cur = cur.parentWidget() if hasattr(cur, "parentWidget") else None
        from PySide6.QtWidgets import QApplication
        for w in QApplication.topLevelWidgets():
            if hasattr(w, "task_manager") and hasattr(w, "_confirm_leave_project"):
                return w
        return None

    def check_updates(
        self,
        parent_widget: QWidget | None,
        *,
        silent: bool = False,
        trigger_button: QPushButton | None = None,
    ) -> bool:
        """Bắt đầu kiểm tra cập nhật. Trả về False nếu đang bận (single-flight)."""
        if self._busy:
            if not silent and parent_widget is not None:
                QMessageBox.information(
                    parent_widget,
                    "Đang xử lý",
                    "Quá trình kiểm tra hoặc tải cập nhật đang chạy, vui lòng chờ.",
                )
            return False

        mgr = SystemSettingsManager()
        cfg = mgr.settings
        if silent and not getattr(cfg, "auto_check_updates", True):
            return False

        manifest_url = (getattr(cfg, "update_manifest_url", "") or "").strip()
        if not manifest_url:
            manifest_url = SystemSettings.update_manifest_url
        if not manifest_url:
            return False

        app_win = self._find_app_window(parent_widget)
        if not silent and app_win is not None and getattr(app_win.task_manager, "is_running", False):
            QMessageBox.warning(
                parent_widget,
                "Đang xử lý AI",
                "Tiến trình trích xuất AI đang chạy. Vui lòng đợi hoàn tất hoặc hủy trước khi cập nhật.",
            )
            return False

        self._busy = True
        if trigger_button is not None:
            trigger_button.setEnabled(False)
            trigger_button.setText("Đang kiểm tra...")

        timeout = 8.0 if silent else 15.0
        self._check_thread = _UpdateCheckThread(manifest_url, timeout, self)
        self._check_thread.finished_ok.connect(
            lambda info: self._on_check_ok(info, parent_widget, silent=silent, trigger_button=trigger_button)
        )
        self._check_thread.finished_err.connect(
            lambda err: self._on_check_err(err, parent_widget, silent=silent, trigger_button=trigger_button)
        )
        self._check_thread.start()
        return True

    def _restore_trigger_button(self, trigger_button: QPushButton | None):
        if trigger_button is not None:
            try:
                trigger_button.setEnabled(True)
                trigger_button.setText("Cập nhật")
            except RuntimeError:
                pass

    def _on_check_err(
        self,
        err_msg: str,
        parent_widget: QWidget | None,
        *,
        silent: bool,
        trigger_button: QPushButton | None,
    ):
        self._busy = False
        self._restore_trigger_button(trigger_button)
        if not silent and parent_widget is not None:
            QMessageBox.warning(parent_widget, "Không thể kiểm tra cập nhật", f"Chi tiết lỗi:\n{err_msg}")

    def _on_check_ok(
        self,
        info: UpdateInfo,
        parent_widget: QWidget | None,
        *,
        silent: bool,
        trigger_button: QPushButton | None,
    ):
        self._restore_trigger_button(trigger_button)

        if not info.is_newer:
            self._busy = False
            if not silent and parent_widget is not None:
                QMessageBox.information(
                    parent_widget,
                    "Đã là bản mới nhất",
                    f"Bạn đang sử dụng phiên bản mới nhất (v{APP_VERSION}).",
                )
            return

        if info.requires_full_reinstall:
            self._busy = False
            if not silent and parent_widget is not None:
                QMessageBox.warning(
                    parent_widget,
                    "Cần bản Portable đầy đủ",
                    f"{full_reinstall_reason(info)}\n\nVui lòng tải gói Portable đầy đủ mới.",
                )
            return

        mgr = SystemSettingsManager()
        if silent and getattr(mgr.settings, "skipped_update_version", "") == info.version:
            self._busy = False
            return

        if not self._prompt_update_confirmation(info, parent_widget, silent=silent):
            self._busy = False
            return

        self._start_download(info, parent_widget)

    def _prompt_update_confirmation(
        self,
        info: UpdateInfo,
        parent_widget: QWidget | None,
        *,
        silent: bool,
    ) -> bool:
        size_mb = (
            f"{info.patch_size_bytes / (1024 * 1024):.2f} MB"
            if info.patch_size_bytes > 0
            else "nhẹ (~1 MB)"
        )
        notes = info.cumulative_changelog() or info.changelog or "(Không có ghi chú phát hành)"
        skipped = info.skipped_versions
        jump = (
            f"Cập nhật thẳng lên bản mới nhất, gộp luôn {len(skipped)} bản bạn chưa cài "
            f"(v{skipped[0]} → v{skipped[-1]}). Chỉ tải 1 gói, không cần cài lần lượt.\n\n"
            if skipped else ""
        )
        msg = (
            f"Phiên bản hiện tại: v{APP_VERSION}\n"
            f"Phiên bản mới: v{info.version} ({size_mb})\n\n"
            f"{jump}"
            f"Nội dung thay đổi:\n{notes}\n\n"
            "Bạn có muốn tải về và cập nhật ngay không?"
        )

        if not silent:
            return QMessageBox.question(parent_widget, f"Có bản cập nhật mới v{info.version}", msg) == QMessageBox.Yes

        box = QMessageBox(parent_widget)
        box.setIcon(QMessageBox.Question)
        box.setWindowTitle(f"Có bản cập nhật mới v{info.version}")
        box.setText(msg)
        btn_yes = box.addButton("Cập nhật ngay", QMessageBox.AcceptRole)
        btn_later = box.addButton("Để sau", QMessageBox.RejectRole)
        btn_skip = box.addButton("Bỏ qua bản này", QMessageBox.DestructiveRole)
        box.setDefaultButton(btn_yes)
        box.exec()
        clicked = box.clickedButton()
        if clicked == btn_skip:
            mgr = SystemSettingsManager()
            mgr.settings.skipped_update_version = info.version
            mgr.save()
            return False
        return clicked == btn_yes and clicked != btn_later

    def _start_download(self, info: UpdateInfo, parent_widget: QWidget | None):
        base_dir = AppEnvironment.get_base_dir()
        self._cancel_event = threading.Event()

        dlg = QProgressDialog("Đang tải gói cập nhật...", "Hủy", 0, 100, parent_widget)
        dlg.setWindowTitle("Cập nhật phần mềm")
        dlg.setWindowModality(Qt.WindowModal)
        dlg.setMinimumDuration(0)
        dlg.setValue(0)
        dlg.canceled.connect(self._cancel_event.set)
        self._dl_progress = dlg

        self._dl_thread = _UpdateDownloadThread(info, base_dir, self._cancel_event, self)
        self._dl_thread.progress_changed.connect(self._on_download_progress)
        self._dl_thread.finished_ok.connect(
            lambda _dir, ver: self._on_download_ok(ver, parent_widget)
        )
        self._dl_thread.finished_cancelled.connect(self._on_download_cancelled)
        self._dl_thread.finished_err.connect(
            lambda err: self._on_download_err(err, parent_widget)
        )
        self._dl_thread.start()

    def _close_progress_dialog(self):
        if self._dl_progress is not None:
            try:
                self._dl_progress.close()
            except RuntimeError:
                pass
            self._dl_progress = None

    def _on_download_progress(self, done: int, total: int):
        if self._dl_progress is None:
            return
        if total > 0:
            self._dl_progress.setValue(max(0, min(100, int(done * 100 / total))))
        else:
            self._dl_progress.setRange(0, 0)

    def _on_download_cancelled(self):
        self._close_progress_dialog()
        self._busy = False

    def _on_download_err(self, err_msg: str, parent_widget: QWidget | None):
        self._close_progress_dialog()
        self._busy = False
        QMessageBox.warning(parent_widget, "Tải cập nhật thất bại", f"Chi tiết lỗi:\n{err_msg}")

    def _on_download_ok(self, staged_version: str, parent_widget: QWidget | None):
        if self._dl_progress is not None:
            try:
                self._dl_progress.setValue(100)
            except RuntimeError:
                pass
        self._close_progress_dialog()

        try:
            self._apply_and_restart(staged_version, parent_widget)
        finally:
            self._busy = False

    def _apply_and_restart(self, staged_version: str, parent_widget: QWidget | None):
        base_dir = AppEnvironment.get_base_dir()
        if not is_portable_frozen():
            QMessageBox.information(
                parent_widget,
                "Đã kiểm chứng gói cập nhật",
                f"Gói cập nhật v{staged_version} hợp lệ và đã được giải nén vào '_update_staging/app_new'.\n\n"
                "Lưu ý: Cơ chế tự hoán đổi và khởi động lại chỉ áp dụng khi chạy bản Portable (.exe), "
                "nên mã nguồn dev hiện tại được giữ nguyên.",
            )
            return

        app_win = self._find_app_window(parent_widget)
        if app_win is not None:
            if getattr(app_win.task_manager, "is_running", False):
                QMessageBox.warning(
                    parent_widget,
                    "Đang xử lý AI",
                    "Tiến trình AI đang chạy nên tạm hoãn khởi động lại. Hãy thử cập nhật lại sau khi AI xong.",
                )
                return
            if not app_win._confirm_leave_project(exiting=True):
                return

        mgr = SystemSettingsManager()
        mgr.settings.skipped_update_version = ""
        mgr.save()

        if app_win is not None:
            try:
                if getattr(app_win, "api_server", None):
                    app_win.api_server.stop()
            except Exception:
                pass
            try:
                app_win.task_manager.clear_memory()
            except Exception:
                pass

        try:
            launch_swap_and_restart(base_dir)
        except Exception as ex:
            QMessageBox.critical(parent_widget, "Lỗi áp dụng cập nhật", f"Không thể khởi chạy trình hoán đổi:\n{ex}")
            return

        os._exit(0)
