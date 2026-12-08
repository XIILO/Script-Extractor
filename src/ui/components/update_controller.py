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
from PySide6.QtWidgets import QFileDialog, QPushButton, QWidget

from src.core.system_settings import SystemSettings, SystemSettingsManager
from src.core.utils import AppEnvironment
from src.core.version import APP_VERSION, RUNTIME_ABI
from src.ui.components.themed_confirm_dialog import ThemedConfirmDialog, ThemedProgressDialog
from src.services.updater_service import (
    UpdateCancelledError,
    UpdateInfo,
    check_for_update,
    check_write_permission,
    full_reinstall_reason,
    get_rollback_backup_version,
    has_rollback_backup,
    inspect_patch_zip,
    is_portable_frozen,
    launch_rollback_and_restart,
    launch_swap_and_restart,
    stage_patch_from_url,
    stage_patch_from_zip,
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


class _OfflinePatchStageThread(QThread):
    finished_ok = Signal(str, str)
    finished_err = Signal(str)

    def __init__(self, zip_path: str, base_dir: str, parent=None):
        super().__init__(parent)
        self._zip_path = zip_path
        self._base_dir = base_dir

    def run(self):
        try:
            check_write_permission(self._base_dir)
            app_new_dir, staged_ver = stage_patch_from_zip(
                self._zip_path,
                self._base_dir,
                current_abi=RUNTIME_ABI,
            )
            self.finished_ok.emit(app_new_dir, staged_ver)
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
                ThemedConfirmDialog.ask_info(
                    parent_widget,
                    title="Đang xử lý",
                    message="Quá trình kiểm tra hoặc tải cập nhật đang chạy, vui lòng chờ.",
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
            ThemedConfirmDialog.ask_warning(
                parent_widget,
                title="Đang xử lý AI",
                message="Tiến trình trích xuất AI đang chạy. Vui lòng đợi hoàn tất hoặc hủy trước khi cập nhật.",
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
            ThemedConfirmDialog.ask_warning(
                parent_widget,
                title="Không thể kiểm tra cập nhật",
                message="Không kết nối được với máy chủ phát hành bản cập nhật.",
                detail=err_msg,
            )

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
                ThemedConfirmDialog.ask_info(
                    parent_widget,
                    title="Đã là bản mới nhất",
                    message=f"Bạn đang sử dụng phiên bản mới nhất (v{APP_VERSION}).",
                    icon_name="check_circle",
                )
            return

        if info.requires_full_reinstall:
            self._busy = False
            if not silent and parent_widget is not None:
                ThemedConfirmDialog.ask_warning(
                    parent_widget,
                    title="Cần bản Portable đầy đủ",
                    message="Phiên bản mới yêu cầu gói cài đặt Portable hoàn chỉnh.",
                    detail=f"{full_reinstall_reason(info)}\nVui lòng tải gói Portable đầy đủ mới.",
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
        summary = f"Hiện tại: v{APP_VERSION}  →  Mới: v{info.version} ({size_mb})\nBạn có muốn tải về và cập nhật ngay không?"
        detail = f"{jump}Nội dung thay đổi:\n{notes}"

        choice = ThemedConfirmDialog.ask_update(
            parent_widget,
            title=f"Có bản cập nhật mới v{info.version}",
            message=summary,
            detail=detail,
            allow_skip=silent,
        )
        if choice == ThemedConfirmDialog.DISCARD:
            mgr = SystemSettingsManager()
            mgr.settings.skipped_update_version = info.version
            mgr.save()
            return False
        return choice == ThemedConfirmDialog.SAVE

    def _start_download(self, info: UpdateInfo, parent_widget: QWidget | None):
        base_dir = AppEnvironment.get_base_dir()
        self._cancel_event = threading.Event()

        dlg = ThemedProgressDialog(
            parent_widget,
            title=f"Đang cập nhật v{info.version}",
            message="Đang tải gói cập nhật về máy...",
        )
        dlg.canceled.connect(self._cancel_event.set)
        dlg.show()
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
            pct = max(0, min(100, int(done * 100 / total)))
            self._dl_progress.setValue(pct)
            lbl = getattr(self._dl_progress, "lbl_msg", None)
            if lbl is not None:
                if done >= total:
                    lbl.setText("Đang kiểm chứng SHA-256, CRC và cú pháp toàn bộ mã nguồn...")
                else:
                    mb_done = done / (1024 * 1024)
                    mb_tot = total / (1024 * 1024)
                    lbl.setText(f"Đang tải gói cập nhật về máy ({mb_done:.2f} / {mb_tot:.2f} MB)...")
        else:
            self._dl_progress.setRange(0, 0)

    def _on_download_cancelled(self):
        self._close_progress_dialog()
        self._busy = False

    def _on_download_err(self, err_msg: str, parent_widget: QWidget | None):
        self._close_progress_dialog()
        self._busy = False
        ThemedConfirmDialog.ask_warning(
            parent_widget,
            title="Tải cập nhật thất bại",
            message="Không thể tải hoặc kiểm tra gói cập nhật.",
            detail=err_msg,
        )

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
            ThemedConfirmDialog.ask_info(
                parent_widget,
                title="Đã kiểm chứng gói cập nhật",
                message=f"Gói cập nhật v{staged_version} hợp lệ và đã giải nén vào '_update_staging/app_new'.",
                detail="Cơ chế tự hoán đổi và khởi động lại chỉ áp dụng khi chạy bản Portable (.exe); mã nguồn dev được giữ nguyên.",
                icon_name="check_circle",
            )
            return

        app_win = self._find_app_window(parent_widget)
        if app_win is not None:
            if getattr(app_win.task_manager, "is_running", False):
                ThemedConfirmDialog.ask_warning(
                    parent_widget,
                    title="Đang xử lý AI",
                    message="Tiến trình AI đang chạy nên tạm hoãn khởi động lại. Hãy thử cập nhật lại sau khi AI xong.",
                )
                return
            if not app_win._confirm_leave_project(exiting=True):
                return

        mgr = SystemSettingsManager()
        mgr.settings.skipped_update_version = ""
        mgr.save()

        if app_win is not None:
            try:
                app_win.task_manager.clear_memory()
            except Exception:
                pass

        try:
            launch_swap_and_restart(base_dir)
        except Exception as ex:
            ThemedConfirmDialog.ask_error(
                parent_widget,
                title="Lỗi áp dụng cập nhật",
                message="Không thể khởi chạy trình hoán đổi phiên bản mới.",
                detail=str(ex),
            )
            return

        os._exit(0)

    def install_offline_patch(self, parent_widget: QWidget | None) -> bool:
        """Cho phép chọn tệp Script_Extractor_patch_*.zip ngoại tuyến, kiểm chứng CRC/SHA-256/AST/ABI và cài đặt."""
        if self._busy:
            if parent_widget is not None:
                ThemedConfirmDialog.ask_info(
                    parent_widget,
                    title="Đang xử lý",
                    message="Quá trình cập nhật đang chạy, vui lòng chờ.",
                )
            return False

        app_win = self._find_app_window(parent_widget)
        if app_win is not None and getattr(app_win.task_manager, "is_running", False):
            ThemedConfirmDialog.ask_warning(
                parent_widget,
                title="Đang xử lý AI",
                message="Tiến trình trích xuất AI đang chạy. Vui lòng đợi hoàn tất hoặc hủy trước khi cập nhật.",
            )
            return False

        zip_path, _ = QFileDialog.getOpenFileName(
            parent_widget,
            "Chọn gói cập nhật ngoại tuyến (.zip)",
            "",
            "Script Extractor Patch (*.zip)",
        )
        if not zip_path:
            return False

        try:
            meta = inspect_patch_zip(zip_path)
        except Exception as ex:
            ThemedConfirmDialog.ask_warning(
                parent_widget,
                title="Tệp không hợp lệ",
                message="Không thể đọc thông tin gói cập nhật từ tệp .zip đã chọn.",
                detail=str(ex),
            )
            return False

        ver_str = meta.get("version", "unknown")
        size_mb = meta.get("size_bytes", 0) / (1024 * 1024)
        notes = meta.get("changelog") or os.path.basename(zip_path)
        ok = ThemedConfirmDialog.ask_confirm(
            parent_widget,
            title=f"Cài gói cập nhật v{ver_str}",
            message=(
                f"Hiện tại: v{APP_VERSION}  →  Gói đã chọn: v{ver_str} ({size_mb:.2f} MB)\n"
                f"Hệ thống sẽ kiểm chứng CRC, danh mục SHA-256 từng tệp và cú pháp mã nguồn trước khi áp dụng.\n\n"
                f"Ghi chú: {notes}"
            ),
            icon_name="check_circle",
            primary_text="Kiểm chứng & Cài đặt",
            cancel_text="Hủy",
        )
        if not ok:
            return False

        base_dir = AppEnvironment.get_base_dir()
        self._busy = True
        dlg = ThemedProgressDialog(
            parent_widget,
            title=f"Đang kiểm chứng v{ver_str}",
            message="Đang kiểm tra CRC, SHA-256 từng tệp và cú pháp AST...",
        )
        dlg.setRange(0, 0)
        dlg.btn_cancel.setEnabled(False)
        dlg.show()
        self._dl_progress = dlg

        self._dl_thread = _OfflinePatchStageThread(zip_path, base_dir, self)
        self._dl_thread.finished_ok.connect(lambda _dir, ver: self._on_download_ok(ver, parent_widget))
        self._dl_thread.finished_err.connect(lambda err: self._on_download_err(err, parent_widget))
        self._dl_thread.start()
        return True

    def trigger_rollback(self, parent_widget: QWidget | None) -> bool:
        """Khôi phục an toàn về phiên bản ổn định trước đó trong app_bak."""
        if self._busy:
            return False
        base_dir = AppEnvironment.get_base_dir()
        if not has_rollback_backup(base_dir):
            ThemedConfirmDialog.ask_info(
                parent_widget,
                title="Chưa có bản sao lưu",
                message="Không tìm thấy bản sao lưu của lần cập nhật trước trong thư mục ứng dụng.",
            )
            return False

        app_win = self._find_app_window(parent_widget)
        if app_win is not None and getattr(app_win.task_manager, "is_running", False):
            ThemedConfirmDialog.ask_warning(
                parent_widget,
                title="Đang xử lý AI",
                message="Tiến trình trích xuất AI đang chạy. Vui lòng đợi hoàn tất trước khi khôi phục phiên bản.",
            )
            return False

        bak_ver = get_rollback_backup_version(base_dir) or "trước đó"
        ok = ThemedConfirmDialog.ask_confirm(
            parent_widget,
            title=f"Khôi phục phiên bản v{bak_ver}",
            message=(
                f"Bạn có muốn quay lại bản sao lưu ổn định v{bak_ver} (từ bản hiện tại v{APP_VERSION}) không?\n"
                "Ứng dụng sẽ tự đóng và mở lại sau khi khôi phục."
            ),
            icon_name="rotate_ccw",
            tone="warning",
            primary_text=f"Khôi phục v{bak_ver}",
            cancel_text="Hủy",
        )
        if not ok:
            return False

        if not is_portable_frozen():
            ThemedConfirmDialog.ask_info(
                parent_widget,
                title="Chế độ mã nguồn (Dev)",
                message=f"Đã phát hiện bản sao lưu v{bak_ver}, nhưng tự hoán đổi chỉ chạy trên bản Portable (.exe).",
            )
            return False

        if app_win is not None:
            if not app_win._confirm_leave_project(exiting=True):
                return False
            try:
                app_win.task_manager.clear_memory()
            except Exception:
                pass

        try:
            launch_rollback_and_restart(base_dir)
        except Exception as ex:
            ThemedConfirmDialog.ask_error(
                parent_widget,
                title="Lỗi khôi phục phiên bản",
                message="Không thể khởi chạy trình khôi phục phiên bản trước.",
                detail=str(ex),
            )
            return False

        os._exit(0)
