# -*- coding: utf-8 -*-
import os, sys, shutil
if getattr(sys, 'frozen', False):
    internal_dir = getattr(sys, '_MEIPASS', os.path.dirname(sys.executable))
    for sub in ('', 'av.libs', 'ctranslate2', 'onnxruntime/capi', 'numpy.libs'):
        dll_dir = os.path.join(internal_dir, sub)
        if os.path.isdir(dll_dir) and hasattr(os, 'add_dll_directory'):
            os.add_dll_directory(dll_dir)


def _bootstrap_external_app(base_dir: str | None = None, is_frozen: bool | None = None) -> dict:
    """
    Nạp lớp mã nguồn ngoài `<exe_dir>/app` đè lên bytecode đóng băng trong `.exe`.
    Nếu bản cập nhật trước crash khi khởi động (còn cờ `.booting`), tự động khôi phục từ `app_bak`.
    """
    frozen = getattr(sys, "frozen", False) if is_frozen is None else bool(is_frozen)
    if not frozen:
        return {"frozen": False, "overlay_active": False, "rolled_back": False, "pending_verify": False}

    root_dir = base_dir or os.path.dirname(sys.executable)
    app_dir = os.path.join(root_dir, "app")
    bak_dir = os.path.join(root_dir, "app_bak")
    pending_flag = os.path.join(app_dir, ".pending_verify")
    booting_flag = os.path.join(app_dir, ".booting")

    rolled_back = False
    has_backup = os.path.isdir(os.path.join(bak_dir, "src"))
    app_broken = not os.path.isdir(os.path.join(app_dir, "src"))

    # Case A: Bản mới crash lúc khởi động (.booting còn) + có app_bak -> khôi phục app_bak
    # Case B: Mất điện giữa chừng khi hoán đổi (mất app/src) + có app_bak -> khôi phục app_bak
    if (os.path.isfile(booting_flag) or app_broken) and has_backup:
        failed_dir = os.path.join(root_dir, "app_failed")
        try:
            if os.path.exists(failed_dir):
                shutil.rmtree(failed_dir, ignore_errors=True)
            if os.path.exists(app_dir):
                os.replace(app_dir, failed_dir)
            os.replace(bak_dir, app_dir)
            shutil.rmtree(failed_dir, ignore_errors=True)
            for name in (".booting", ".pending_verify"):
                fp = os.path.join(app_dir, name)
                if os.path.isfile(fp):
                    os.remove(fp)
            rolled_back = True
        except Exception:
            pass
    # Case C: Bản mới crash lúc khởi động (.booting còn) nhưng KHÔNG có app_bak -> cô lập app/ để chạy bytecode gốc trong .exe
    elif os.path.isfile(booting_flag) and not has_backup:
        failed_dir = os.path.join(root_dir, "app_failed")
        try:
            if os.path.exists(failed_dir):
                shutil.rmtree(failed_dir, ignore_errors=True)
            if os.path.exists(app_dir):
                os.replace(app_dir, failed_dir)
            rolled_back = True
        except Exception:
            pass

    pending_verify = False
    if not rolled_back and os.path.isfile(pending_flag):
        pending_verify = True
        try:
            with open(booting_flag, "w", encoding="utf-8") as f:
                f.write("booting")
        except OSError:
            pass

    overlay_active = False
    harness_dir = os.path.join(app_dir, "agent-harness")
    if os.path.isdir(os.path.join(app_dir, "src")):
        if app_dir not in sys.path:
            sys.path.insert(0, app_dir)
        overlay_active = True
    if os.path.isdir(harness_dir) and harness_dir not in sys.path:
        sys.path.insert(1 if overlay_active else 0, harness_dir)

    return {
        "frozen": True,
        "base_dir": root_dir,
        "overlay_active": overlay_active,
        "rolled_back": rolled_back,
        "pending_verify": pending_verify,
    }


_BOOT_OVERLAY_STATE = _bootstrap_external_app()

import atexit
import ctypes
import traceback
from src.core.utils import AppEnvironment
from PySide6.QtWidgets import QApplication, QMessageBox
from PySide6.QtCore import QSharedMemory, QTimer
from src.core.logger import logger
from src.ui.theme import APP_QSS

# --- 1. CHẨN ĐOÁN KHỞI ĐỘNG & GHI NHẬN SỰ CỐ NGHIÊM TRỌNG ---
def show_fatal_startup_error(title: str, message: str):
    if _BOOT_OVERLAY_STATE.get("frozen") and _BOOT_OVERLAY_STATE.get("pending_verify"):
        root_dir = _BOOT_OVERLAY_STATE.get("base_dir") or os.path.dirname(sys.executable)
        bak_dir = os.path.join(root_dir, "app_bak")
        app_dir = os.path.join(root_dir, "app")
        if os.path.isdir(os.path.join(bak_dir, "src")):
            try:
                failed_dir = os.path.join(root_dir, "app_failed")
                if os.path.exists(failed_dir):
                    shutil.rmtree(failed_dir, ignore_errors=True)
                if os.path.exists(app_dir):
                    os.replace(app_dir, failed_dir)
                os.replace(bak_dir, app_dir)
                shutil.rmtree(failed_dir, ignore_errors=True)
                for name in (".booting", ".pending_verify"):
                    fp = os.path.join(app_dir, name)
                    if os.path.isfile(fp):
                        os.remove(fp)
                message += "\n\n[Auto-Rollback] Hệ thống đã tự động khôi phục về phiên bản ổn định trước đó. Vui lòng mở lại ứng dụng."
            except Exception:
                pass
    try:
        with open("crash_log.txt", "w", encoding="utf-8") as f:
            f.write(f"=== PRODUCTION CRASH LOG ===\n{message}\n")
    except Exception:
        pass
    if sys.platform == "win32":
        ctypes.windll.user32.MessageBoxW(0, message, title, 0x10 | 0x0)
    sys.exit(1)


# --- 2. HẠ TẦNG PHẦN CỨNG & THIẾT LẬP DLL NATIVE TRỰC TIẾP QUA WINDOWS KERNEL ---
try:
    # Kích hoạt bộ hẹn giờ 1ms trên Windows để animation đạt 60-120 FPS không bị khựng nhịp
    if sys.platform == "win32":
        try:
            ctypes.windll.winmm.timeBeginPeriod(1)
            atexit.register(lambda: ctypes.windll.winmm.timeEndPeriod(1))
        except Exception:
            pass

    try:
        import psutil
        physical_cores = psutil.cpu_count(logical=False) or 4
    except ImportError:
        import multiprocessing
        physical_cores = max(1, (multiprocessing.cpu_count() // 2))

    cores_str = str(physical_cores)
    os.environ["OMP_NUM_THREADS"] = cores_str
    os.environ["OPENBLAS_NUM_THREADS"] = cores_str
    os.environ["VECLIB_MAXIMUM_THREADS"] = cores_str
    os.environ["NUMEXPR_NUM_THREADS"] = cores_str
    os.environ["OMP_WAIT_POLICY"] = "PASSIVE"
    os.environ["CT2_PACKED_GEMM"] = "1"
    os.environ["KMP_DUPLICATE_LIB_OK"] = "TRUE"
    os.environ["KMP_INIT_AT_FORK"] = "FALSE"
    os.environ["CT2_CUDA_ALLOW_FALLBACK"] = "1"
    os.environ["CUDA_MODULE_LOADING"] = "LAZY"
    # Ưu tiên Qt FFmpeg backend (hỗ trợ GPU D3D11VA/DXVA2/CUDA & EndOfMedia chuẩn);
    # chỉ fallback sang 'windows' nếu bản Portable thiếu DLL FFmpeg của PySide6.
    if getattr(sys, "frozen", False):
        _pyside_dir = os.path.join(AppEnvironment.get_internal_dir(), "PySide6")
        _has_qt_ffmpeg = os.path.isdir(_pyside_dir) and any(
            fn.lower().startswith("avcodec-") and fn.lower().endswith(".dll")
            for fn in os.listdir(_pyside_dir)
        )
        os.environ.setdefault("QT_MEDIA_BACKEND", "ffmpeg" if _has_qt_ffmpeg else "windows")
    # Ưu tiên giải mã video bằng GPU phần cứng trên Windows (D3D11VA / DXVA2 / CUDA) khi dùng FFmpeg backend
    os.environ.setdefault("QT_FFMPEG_DECODING_HW_DEVICE_TYPES", "d3d11va,dxva2,cuda")

    if sys.platform == "win32":
        base_dir = AppEnvironment.get_base_dir()
        internal_dir = AppEnvironment.get_internal_dir()
        
        dll_search_paths = [
            base_dir,
            internal_dir,
            os.path.join(internal_dir, "ctranslate2"),
        ]

        # Chạy từ source: cuBLAS nằm trong venv (nvidia-cublas-cu12), không được copy ra thư mục gốc như bản build
        if not AppEnvironment.is_frozen():
            dll_search_paths.append(os.path.join(sys.prefix, "Lib", "site-packages", "nvidia", "cublas", "bin"))

        for path in dll_search_paths:
            if os.path.exists(path):
                try:
                    os.add_dll_directory(path)
                except Exception:
                    pass
                if path not in os.environ.get("PATH", ""):
                    os.environ["PATH"] = path + os.pathsep + os.environ.get("PATH", "")

        ct2_dir = os.path.join(internal_dir, "ctranslate2")
        if os.path.exists(ct2_dir):
            try:
                ctypes.windll.kernel32.SetDllDirectoryW(ct2_dir)
            except Exception:
                pass

except Exception:
    show_fatal_startup_error("Lỗi Khởi Động Nghiêm Trọng", f"Hệ thống không thể tải cấu trúc hạ tầng:\n\n{traceback.format_exc()}")

APP_MUTEX_NAME = "SpeechToText_Ctranslate2_GPU_SingleInstance_SharedMem"


def setup_global_exception_handler():
    def handle_exception(exc_type, exc_value, exc_traceback):
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_traceback)
            return
        err_msg = "".join(traceback.format_exception(exc_type, exc_value, exc_traceback))
        logger.critical(f"UNCAUGHT EXCEPTION:\n{err_msg}")
        msg_box = QMessageBox()
        msg_box.setIcon(QMessageBox.Critical)
        msg_box.setWindowTitle("Lỗi Hệ Thống")
        msg_box.setText(f"Ứng dụng gặp sự cố ngoài dự kiến:\n{exc_value}\n\nThông tin chi tiết đã được ghi vào 'logs'.")
        msg_box.exec()
    sys.excepthook = handle_exception

def main():
    if "--check-cpu" in sys.argv:
        try:
            import multiprocessing
            cores = multiprocessing.cpu_count()
            print(f"CPU_OK cores={cores}")
            sys.exit(0)
        except Exception as e:
            print(f"CPU_CHECK_ERROR: {e}")
            sys.exit(1)

    if "--check-gpu" in sys.argv:
        try:
            from src.engines.base_engine import BaseCTranslate2Engine
            import ctranslate2
            if BaseCTranslate2Engine.is_cuda_available():
                print(f"GPU_OK count={ctranslate2.get_cuda_device_count()}")
                sys.exit(0)
            else:
                print("GPU_NOT_FOUND")
                sys.exit(1)
        except Exception as e:
            print(f"GPU_CRASH_ERROR: {e}")
            sys.exit(1)

    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Enterprise.SpeechToText.ScriptExtractor.Studio")
        except Exception:
            pass

    from PySide6.QtGui import QIcon, QFont, QFontDatabase
    from PySide6.QtCore import QObject, QEvent, Qt
    from PySide6.QtWidgets import QComboBox, QAbstractSpinBox

    # Bảo toàn tỉ lệ điểm ảnh chính xác trên màn hình HiDPI / tần số quét cao (>=120Hz)
    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)

    class GlobalWheelEventFilter(QObject):
        """
        Chặn lăn chuột làm đổi giá trị QComboBox/QSpinBox kể cả khi có Focus,
        đồng thời chuyển tiếp sự kiện lên Widget cha để cuộn panel mượt mà không bị nhảy thông số.
        """
        def eventFilter(self, obj, event):
            if event.type() == QEvent.Wheel:
                if isinstance(obj, (QComboBox, QAbstractSpinBox)):
                    # Cho phép cuộn khi popup dropdown của ComboBox đang mở thực tế
                    if isinstance(obj, QComboBox) and obj.view() and obj.view().isVisible():
                        return False
                    event.ignore()
                    parent = obj.parentWidget()
                    if parent:
                        QApplication.sendEvent(parent, event)
                    return True
            return super().eventFilter(obj, event)

    app = QApplication(sys.argv)

    fonts_dir = os.path.join(AppEnvironment.get_base_dir(), "src", "fonts")
    registered_families = []

    if os.path.exists(fonts_dir):
        for root, _, files in os.walk(fonts_dir):
            for file in files:
                if file.lower().endswith((".ttf", ".otf")):
                    font_path = os.path.join(root, file)
                    font_id = QFontDatabase.addApplicationFont(font_path)
                    if font_id != -1:
                        fams = QFontDatabase.applicationFontFamilies(font_id)
                        for f in fams:
                            if f not in registered_families:
                                registered_families.append(f)

    chosen_family = "Segoe UI"
    for pref in ["Roboto", "Montserrat"]:
        matched = next((f for f in registered_families if pref.lower() == f.lower() or pref.lower() in f.lower()), None)
        if matched:
            chosen_family = matched
            break

    # Compact Typography: 9pt cơ sở giúp toàn bộ UI thanh mảnh và tiết kiệm diện tích
    app_font = QFont(chosen_family, 9)
    app_font.setStyleStrategy(QFont.PreferAntialias | QFont.PreferQuality)
    app_font.setHintingPreference(QFont.PreferFullHinting)
    app_font.setWeight(QFont.Weight.Normal)
    app.setFont(app_font)

    wheel_filter = GlobalWheelEventFilter(app)
    app.installEventFilter(wheel_filter)
    app._wheel_filter = wheel_filter
    # Theme phải cài TRƯỚC khi tạo widget: ThemeManager bọc setStyleSheet để mọi stylesheet đổi được Sáng/Tối
    from src.core.system_settings import SystemSettingsManager
    from src.ui.theme_manager import theme
    theme.install(app, APP_QSS, SystemSettingsManager().settings.theme_mode)

    base_dir = AppEnvironment.get_base_dir()
    for ext in ["app_icon.ico", "app_icon.svg"]:
        ic_file = os.path.join(base_dir, "config", ext)
        if os.path.exists(ic_file):
            app.setWindowIcon(QIcon(ic_file))
            break

    setup_global_exception_handler()

    shared_mem = QSharedMemory(APP_MUTEX_NAME)
    is_post_swap = ("--after-update" in sys.argv) or ("--after-rollback" in sys.argv)
    if not shared_mem.create(1):
        acquired = False
        max_tries = 20 if is_post_swap else 1
        for _ in range(max_tries):
            shared_mem.attach()
            shared_mem.detach()
            if shared_mem.create(1):
                acquired = True
                break
            if is_post_swap:
                import time as _t
                _t.sleep(0.25)
        if not acquired:
            sys.exit(0)
    app._single_instance_mem = shared_mem

    try:
        from src.ui.main_window import AppWindow
        window = AppWindow()
        window.show()

        def _mark_boot_verified():
            try:
                from src.services.updater_service import mark_boot_verified
                mark_boot_verified(AppEnvironment.get_base_dir())
            except Exception:
                pass

        QTimer.singleShot(4000, _mark_boot_verified)
        if _BOOT_OVERLAY_STATE.get("rolled_back"):
            from src.core.event_bus import event_bus
            QTimer.singleShot(
                800,
                lambda: event_bus.notify.emit(
                    "warning",
                    "Bản cập nhật trước gặp lỗi khi khởi động nên đã tự động khôi phục về phiên bản ổn định.",
                    8000,
                ),
            )
        elif "--after-update" in sys.argv:
            from src.core.event_bus import event_bus
            from src.core.version import APP_VERSION
            QTimer.singleShot(
                800,
                lambda: event_bus.notify.emit(
                    "success",
                    f"Đã cập nhật thành công lên phiên bản v{APP_VERSION}.",
                    5000,
                ),
            )
        elif "--after-rollback" in sys.argv:
            from src.core.event_bus import event_bus
            from src.core.version import APP_VERSION
            QTimer.singleShot(
                800,
                lambda: event_bus.notify.emit(
                    "info",
                    f"Đã khôi phục thành công về phiên bản v{APP_VERSION}.",
                    5000,
                ),
            )
        sys.exit(app.exec())
    except Exception:
        show_fatal_startup_error("Lỗi Khởi Động Giao Diện", f"Không thể dựng cửa sổ ứng dụng:\n\n{traceback.format_exc()}")


if __name__ == "__main__":
    main()
