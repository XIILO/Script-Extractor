# -*- coding: utf-8 -*-
"""
ENTERPRISE BUILD PIPELINE & PRUNING ENGINE (BULLETPROOF HARD-CLEAN EDITION)
"""

import os
import sys
import shutil
import glob
import subprocess
import time
import gc

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DIST_ROOT = os.path.join(BASE_DIR, "dist")
DIST_DIR = os.path.join(DIST_ROOT, "Script Extractor")
BUILD_ROOT = os.path.join(BASE_DIR, "build")
INTERNAL_DIR = os.path.join(DIST_DIR, "_internal")
EXE_PATH = os.path.join(DIST_DIR, "Script Extractor.exe")


def log_step(step_num: int, title: str):
    print(f"\n\033[1;34m[{step_num}/5] {title}\033[0m")
    print("\033[1;30m" + "=" * 65 + "\033[0m")


def log_success(msg: str):
    print(f"\033[1;32m✅ {msg}\033[0m")


def log_warning(msg: str):
    print(f"\033[1;33m⚠️ {msg}\033[0m")


def log_error(msg: str):
    print(f"\033[1;31m❌ [CRITICAL] {msg}\033[0m")


def force_purge_directory(target_path: str, retries: int = 3, delay: float = 1.0):
    """
    Xóa cưỡng chế thư mục trên Windows: Giải phóng lock, gỡ thuộc tính Read-only,
    và dừng toàn bộ pipeline nếu không thể làm sạch (Zero-Dirty-Build State).
    """
    if not os.path.exists(target_path):
        return

    def remove_readonly(func, path, _):
        import stat
        try:
            os.chmod(path, stat.S_IWRITE)
            func(path)
        except Exception:
            pass

    for attempt in range(1, retries + 1):
        gc.collect()
        try:
            shutil.rmtree(target_path, onerror=remove_readonly)
            if not os.path.exists(target_path):
                return
        except Exception as e:
            if attempt == retries:
                log_error(f"Không thể xóa thư mục '{target_path}': {e}")
                log_error("Vui lòng đóng File Explorer, VS Code terminal hoặc tiến trình đang giữ file rồi thử lại!")
                sys.exit(1)
            time.sleep(delay)


def generate_multi_res_ico():
    svg_path = os.path.join(BASE_DIR, "config", "app_icon.svg")
    ico_path = os.path.join(BASE_DIR, "config", "app_icon.ico")
    if not os.path.exists(svg_path):
        return
    try:
        import io
        from PIL import Image
        from PySide6.QtGui import QImage, QPainter
        from PySide6.QtSvg import QSvgRenderer
        from PySide6.QtCore import Qt, QByteArray, QBuffer, QIODevice

        renderer = QSvgRenderer(svg_path)
        if not renderer.isValid():
            return
        icon_sizes = [16, 24, 32, 48, 64, 128, 256]
        pil_images = []
        for sz in icon_sizes:
            qimg = QImage(sz, sz, QImage.Format_ARGB32_Premultiplied)
            qimg.fill(Qt.transparent)
            p = QPainter(qimg)
            renderer.render(p)
            p.end()
            ba = QByteArray()
            buf = QBuffer(ba)
            buf.open(QIODevice.WriteOnly)
            qimg.save(buf, "PNG")
            pil_images.append(Image.open(io.BytesIO(bytes(ba.data()))).convert("RGBA"))
        pil_images[-1].save(ico_path, format="ICO", sizes=[(im.width, im.height) for im in pil_images], append_images=pil_images[:-1])
        log_success(f"Đã tạo file ICO hoàn chỉnh: '{ico_path}'")
    except Exception as e:
        log_warning(f"Lỗi tạo ICO: {e}")


def phase_check_environment():
    log_step(1, "Làm sạch toàn diện & Kiểm tra môi trường hệ thống")
    
    # 1. CƯỠNG CHẾ XÓA SẠCH DIST VÀ BUILD ĐỂ LOẠI BỎ RÁC CŨ
    print("🧹 Đang cưỡng chế dọn sạch thư mục dist và build...")
    force_purge_directory(BUILD_ROOT)
    force_purge_directory(DIST_ROOT)
    log_success("Môi trường build đã được làm sạch 100% (Zero-Pollution).")

    generate_multi_res_ico()
    in_venv = hasattr(sys, "real_prefix") or (sys.base_prefix != sys.prefix) or "venv" in sys.prefix.lower()
    if not in_venv:
        log_warning("Không phát hiện môi trường ảo.")
    else:
        log_success(f"Môi trường ảo kích hoạt: {sys.prefix}")
        
    required_libs = ["PySide6", "ctranslate2", "faster_whisper", "av", "onnxruntime"]
    missing = [l for l in required_libs if __import__('importlib.util').util.find_spec(l) is None]
    if missing:
        log_error(f"Thiếu các thư viện bắt buộc: {missing}")
        sys.exit(1)
    log_success("Tất cả thư viện cốt lõi đã sẵn sàng.")


def phase_execute_build():
    log_step(2, "Đóng gói ứng dụng bằng PyInstaller (Lean Mode)")
    spec_file = os.path.join(BASE_DIR, "STT_App.spec")
    try:
        import PyInstaller.__main__
        # Chỉ định thư mục xuất tường minh: mặc định PyInstaller dùng ./dist theo thư mục đang đứng, không theo vị trí script
        PyInstaller.__main__.run([spec_file, "--noconfirm", "--distpath", DIST_ROOT, "--workpath", BUILD_ROOT])
        log_success("PyInstaller hoàn thành tiến trình đóng gói.")
    except Exception as e:
        log_error(f"Tiến trình PyInstaller thất bại: {e}")
        sys.exit(1)


def phase_sync_assets():
    log_step(3, "Đồng bộ hóa tài nguyên ứng dụng (Bộ lọc chọn lọc)")
    os.makedirs(os.path.join(DIST_DIR, "assets", "temp"), exist_ok=True)
    
    def copy_filtered_tree(src, dst, apply_size_limit=True):
        if os.path.exists(dst):
            shutil.rmtree(dst, ignore_errors=True)
        os.makedirs(dst, exist_ok=True)
        for root, dirs, files in os.walk(src):
            dirs[:] = [d for d in dirs if d.lower() not in ["temp", "__pycache__", ".git"]]
            rel_dir = os.path.relpath(root, src)
            target_dir = os.path.join(dst, rel_dir) if rel_dir != "." else dst
            os.makedirs(target_dir, exist_ok=True)
            for f in files:
                if f.endswith(".log"):
                    continue
                if os.path.basename(src) == "config" and f in ("ai_chat_api.json", "system_settings.json"):
                    continue
                src_file = os.path.join(root, f)
                # Chỉ chặn file > 50MB nếu đang ở trong thư mục assets (tránh chặn model.bin trong models!)
                if apply_size_limit and os.path.getsize(src_file) > 50 * 1024 * 1024:
                    log_warning(f"Bỏ qua file dung lượng lớn trong assets: {f}")
                    continue
                shutil.copy2(src_file, os.path.join(target_dir, f))

    assets_to_copy = [
        ("models", "models", False),      # False = Cho phép copy model.bin
        ("config", "config", True),
        ("templates", "templates", True),
        ("assets", "assets", True)        # True = Chặn video rác > 50MB
    ]
    for src_name, dst_name, limit_flag in assets_to_copy:
        src_path = os.path.join(BASE_DIR, src_name)
        dst_path = os.path.join(DIST_DIR, dst_name)
        if not os.path.exists(src_path):
            continue
        if os.path.isdir(src_path):
            copy_filtered_tree(src_path, dst_path, apply_size_limit=limit_flag)
        else:
            shutil.copy2(src_path, dst_path)
        log_success(f"Đã đồng bộ sạch: '{src_name}' -> '{dst_name}'")

    # Hai cặp SKILL trong repo: CLI (đóng gói cho người dùng) và workflow Jev (tài liệu dev) — đóng gói cả hai
    # để dist khớp đúng repo, không còn bản skill nào chỉ tồn tại ngoài version control.
    for _rel, _dist_name in (
        (os.path.join("skills", "SKILL.md"), "jev-script-extractor-cli"),
        (os.path.join("skills", "jev-script-extractor-dev", "SKILL.md"), "jev-script-extractor-dev"),
    ):
        skill_src = os.path.join(BASE_DIR, "agent-harness", "cli_anything", "script_extractor", _rel)
        if os.path.isfile(skill_src):
            skill_dst = os.path.join(DIST_DIR, "skills", _dist_name, "SKILL.md")
            os.makedirs(os.path.dirname(skill_dst), exist_ok=True)
            shutil.copy2(skill_src, skill_dst)
            log_success(f"Đã đồng bộ sạch: '{_rel}' -> 'skills/{_dist_name}/SKILL.md'")

    # Đồng bộ lớp mã nguồn ngoài `app/` để bản Portable hỗ trợ Hot-Update ngay từ đầu
    app_overlay_dir = os.path.join(DIST_DIR, "app")
    if os.path.exists(app_overlay_dir):
        shutil.rmtree(app_overlay_dir, ignore_errors=True)

    def copy_python_tree(src_root: str, dst_root: str, skip_tests: bool = False):
        for root, dirs, files in os.walk(src_root):
            dirs[:] = [
                d for d in dirs
                if d not in ("__pycache__", ".git", ".pytest_cache") and not (skip_tests and d == "tests")
            ]
            rel = os.path.relpath(root, src_root)
            target_dir = os.path.join(dst_root, rel) if rel != "." else dst_root
            os.makedirs(target_dir, exist_ok=True)
            for fname in files:
                if fname.lower().endswith((".pyc", ".pyo", ".log")):
                    continue
                shutil.copy2(os.path.join(root, fname), os.path.join(target_dir, fname))

    src_dir = os.path.join(BASE_DIR, "src")
    if os.path.isdir(src_dir):
        copy_python_tree(src_dir, os.path.join(app_overlay_dir, "src"), skip_tests=False)
        log_success("Đã đồng bộ Hot-Update overlay: 'src' -> 'app/src'")

    cli_dir = os.path.join(BASE_DIR, "agent-harness", "cli_anything")
    if os.path.isdir(cli_dir):
        copy_python_tree(cli_dir, os.path.join(app_overlay_dir, "agent-harness", "cli_anything"), skip_tests=True)
        log_success("Đã đồng bộ Hot-Update overlay: 'cli_anything' -> 'app/agent-harness/cli_anything'")


def phase_optimize_size():
    log_step(4, "Tối ưu hóa dung lượng thông minh (Surgical Lean Pruning)")
    if not os.path.exists(INTERNAL_DIR):
        return
    freed_bytes = 0

    def safe_remove_file(fp, desc):
        nonlocal freed_bytes
        if os.path.exists(fp):
            sz = os.path.getsize(fp)
            try:
                os.remove(fp)
                freed_bytes += sz
                print(f"   🗑️ [File] Xóa {desc}: {os.path.basename(fp)} ({sz/(1024*1024):.1f} MB)")
            except Exception:
                pass

    def safe_remove_dir(dp, desc):
        nonlocal freed_bytes
        if os.path.exists(dp):
            sz = sum(os.path.getsize(os.path.join(r, f)) for r, _, fns in os.walk(dp) for f in fns)
            try:
                shutil.rmtree(dp)
                freed_bytes += sz
                print(f"   🗑️ [Folder] Xóa {desc}: {os.path.basename(dp)} ({sz/(1024*1024):.1f} MB)")
            except Exception:
                pass

    # Di chuyển các DLL CUDA cần thiết vào gốc _internal để ứng dụng nạp O(1)
    for root, _, files in os.walk(INTERNAL_DIR):
        if root == INTERNAL_DIR:
            continue
        for f in files:
            fl = f.lower()
            if fl.endswith(".dll") and (fl.startswith("cublas") or fl.startswith("cudnn")):
                src = os.path.join(root, f)
                dst = os.path.join(INTERNAL_DIR, f)
                if not os.path.exists(dst):
                    try:
                        shutil.move(src, dst)
                    except Exception:
                        pass

    # Xóa các thư mục NVIDIA thừa
    safe_remove_dir(os.path.join(INTERNAL_DIR, "nvidia"), "NVIDIA packages rác")

    # Dọn dẹp Qt plugins không sử dụng
    qt_dir = os.path.join(INTERNAL_DIR, "PySide6")
    if os.path.exists(qt_dir):
        for d in ["qml", "translations", "designer", "examples", "networkinformation", "QtVirtualKeyboard", "Qt3D", "scenegraph", "position", "sensors", "webview", "QtPdf", "QtNetworkAuth", "QtNfc", "QtBluetooth", "QtWebChannel", "QtWebSockets", "QtTextToSpeech"]:
            safe_remove_dir(os.path.join(qt_dir, d), "Qt Plugin thừa")
            safe_remove_dir(os.path.join(qt_dir, "plugins", d), "Qt Plugin thừa")
        safe_remove_dir(os.path.join(qt_dir, "resources"), "Qt Web Resources")

    # Xóa toàn bộ file dev/header/lib và test
    for ext in ["*.lib", "*.a", "*.h", "*.cpp", "*.pdb", "*.chm", "*.c"]:
        for fp in glob.glob(os.path.join(INTERNAL_DIR, "**", ext), recursive=True):
            safe_remove_file(fp, "C++ Dev Header/Lib")

    for root, dirs, _ in os.walk(INTERNAL_DIR):
        for d in list(dirs):
            if d.lower() in ["include", "test", "tests", "testing", "__pycache__", "idlelib", "turtledemo", "pip", "setuptools", "wheel", "share", "doc", "docs"]:
                safe_remove_dir(os.path.join(root, d), f"Dev/Test '{d}'")
                dirs.remove(d)

    log_success(f"Dọn dẹp hoàn tất! Tổng dung lượng đã giải phóng: {freed_bytes / (1024*1024):.2f} MB!")


def phase_verify_build():
    log_step(5, "Phân tích chuyên sâu & Chẩn đoán nguồn gốc dung lượng")
    
    def get_path_size(p):
        if not os.path.exists(p): return 0
        if os.path.isfile(p): return os.path.getsize(p)
        return sum(os.path.getsize(os.path.join(r, f)) for r, _, fns in os.walk(p) for f in fns)

    # 1. BẢNG PHÂN BỔ DUNG LƯỢNG GỐC CỦA THƯ MỤC DIST
    print("\n\033[1;35m📂 CHI TIẾT TỪNG THÀNH PHẦN TRONG DIST:\033[0m")
    print("-" * 65)
    dist_items = []
    if os.path.exists(DIST_DIR):
        for item in os.listdir(DIST_DIR):
            item_path = os.path.join(DIST_DIR, item)
            sz = get_path_size(item_path)
            dist_items.append((item, sz, os.path.isdir(item_path)))
            
    dist_items.sort(key=lambda x: x[1], reverse=True)
    for name, sz, is_dir in dist_items:
        icon = "📁" if is_dir else "📄"
        print(f"  {icon} {name:<30} : {sz / (1024**2):>9.2f} MB ({sz / (1024**3):>5.2f} GB)")
    print("-" * 65)

    # 2. TOP 25 FILE KHỔNG LỒ NHẤT TRONG TOÀN BỘ BẢN BUILD
    print("\n\033[1;31m🔍 TOP 25 FILE CHIẾM DUNG LƯỢNG LỚN NHẤT (HEAVIEST FILES AUDIT):\033[0m")
    print("-" * 65)
    all_files = []
    for root, _, files in os.walk(DIST_DIR):
        for f in files:
            fp = os.path.join(root, f)
            try:
                sz = os.path.getsize(fp)
                rel = os.path.relpath(fp, DIST_DIR)
                all_files.append((rel, sz))
            except OSError:
                pass

    all_files.sort(key=lambda x: x[1], reverse=True)
    for rel_path, sz in all_files[:25]:
        print(f"  ⚠️  {sz / (1024**2):>8.2f} MB  ->  {rel_path}")
    print("-" * 65)

    total_sz = get_path_size(DIST_DIR)
    print(f"\n\033[1;36m📊 TỔNG KẾT DUNG LƯỢNG BẢN BUILD THỰC TẾ: {total_sz / (1024**3):.2f} GB\033[0m")
    print("=" * 65 + "\n")


def main():
    start = time.time()
    phase_check_environment()
    phase_execute_build()
    phase_sync_assets()
    phase_optimize_size()
    phase_verify_build()
    print(f"\n⚡ Tổng thời gian thực thi: {time.time() - start:.1f} giây")


if __name__ == "__main__":
    main()
