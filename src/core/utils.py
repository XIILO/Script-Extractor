# -*- coding: utf-8 -*-
import os
import re
import sys
import subprocess
import unicodedata

# Ký tự vô hình hay dính vào đường dẫn copy từ Explorer/Premiere (LRM, ZWSP, BOM, bidi override...)
_INVISIBLE_PATH_CHARS_RE = re.compile(r'[‎‏​﻿‪-‮⁦-⁩]')


def clean_unicode_path(path_str: str) -> str:
    """Thử các biến thể làm sạch của đường dẫn và trả về biến thể đầu tiên tồn tại; không tìm được thì trả nguyên bản."""
    if not path_str:
        return ""
    raw_p = str(path_str)
    if os.path.exists(raw_p):
        return raw_p

    stripped = raw_p.strip('"\' \t\r\n')
    if os.path.exists(stripped):
        return stripped

    normed = os.path.normpath(stripped)
    if os.path.exists(normed):
        return normed

    cleaned = _INVISIBLE_PATH_CHARS_RE.sub('', stripped).replace(' ', ' ')
    cleaned = unicodedata.normalize('NFC', cleaned).strip('"\' \t\r\n')
    cand = os.path.normpath(cleaned)
    if os.path.exists(cand):
        return cand

    return raw_p


class AppEnvironment:
    """
    Trình quản lý môi trường hệ thống (Single Source of Truth).
    Giải quyết triệt để vấn đề DRY (Don't Repeat Yourself) khi xác định đường dẫn.
    """
    @staticmethod
    def is_frozen() -> bool:
        """Kiểm tra ứng dụng đang chạy dưới dạng .exe đóng gói hay script Python."""
        return getattr(sys, "frozen", False)

    @staticmethod
    def get_base_dir() -> str:
        """Lấy thư mục gốc chứa cấu hình và dữ liệu ứng dụng."""
        if AppEnvironment.is_frozen():
            return os.path.dirname(sys.executable)
        return os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))

    @staticmethod
    def get_internal_dir() -> str:
        """Lấy thư mục chứa thư viện và binary hệ thống (_internal hoặc _MEIPASS)."""
        if AppEnvironment.is_frozen():
            base_exe_dir = os.path.dirname(sys.executable)
            internal_dir = os.path.join(base_exe_dir, "_internal")
            if os.path.exists(internal_dir):
                return internal_dir
            return getattr(sys, "_MEIPASS", base_exe_dir)
        return AppEnvironment.get_base_dir()


def open_directory(path: str | None) -> bool:
    """
    Mở thư mục trong OS File Manager chuẩn chuyên nghiệp:
    - Nếu truyền vào đường dẫn tệp: Mở thư mục và tự động chọn (Highlight) đúng tệp đó.
    - Nếu truyền vào thư mục: Mở trực tiếp thư mục.
    - Miễn nhiễm hoàn toàn với lỗi mở nhầm 'Documents' do sai cú pháp nháy kép trên Windows.
    """
    if not path:
        return False

    # Chuẩn hóa thành đường dẫn tuyệt đối trên đĩa
    norm_path = os.path.normpath(os.path.abspath(path))
    if not os.path.exists(norm_path):
        return False

    try:
        if sys.platform == "win32":
            if os.path.isfile(norm_path):
                # Cú pháp chuẩn Windows: /select, phải nằm NGOÀI dấu ngoặc kép
                # Tránh bug subprocess.list2cmdline tự bọc nháy kép biến thành "/select,..."
                subprocess.Popen(f'explorer /select,"{norm_path}"')
            else:
                os.startfile(norm_path)
        elif sys.platform == "darwin":
            if os.path.isfile(norm_path):
                subprocess.run(["open", "-R", norm_path], check=True)
            else:
                subprocess.run(["open", norm_path], check=True)
        else:
            target_dir = norm_path if os.path.isdir(norm_path) else os.path.dirname(norm_path)
            subprocess.run(["xdg-open", target_dir], check=True)
        return True
    except Exception:
        # Chốt chặn dự phòng: Mở thư mục cha trực tiếp bằng Win32 API native
        try:
            parent_dir = norm_path if os.path.isdir(norm_path) else os.path.dirname(norm_path)
            if sys.platform == "win32":
                os.startfile(parent_dir)
            return True
        except Exception:
            return False


def physical_cpu_cores() -> int:
    """Số nhân CPU thật. CTranslate2 chạy luồng ảo (hyper-threading) chậm hơn: máy 4 nhân/8 luồng, 4 luồng nhanh hơn ~15%."""
    try:
        import psutil
        return psutil.cpu_count(logical=False) or 4
    except ImportError:
        return os.cpu_count() or 4


def logical_cpu_cores() -> int:
    """Số luồng CPU (gồm hyper-threading). Dùng làm trần ô nhập luồng: người dùng vẫn có thể chọn nhiều hơn số nhân thật."""
    try:
        import psutil
        return psutil.cpu_count(logical=True) or 4
    except ImportError:
        return os.cpu_count() or 4
