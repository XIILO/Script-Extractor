# -*- coding: utf-8 -*-
import os
import sys
import json
import shutil
import subprocess
import time
import filecmp
from pathlib import Path
from typing import Tuple
from src.core.logger import logger

EXTENSION_FOLDER_NAME = "com.mycompany.myfirstextension"

class PremiereExtensionInstaller:
    r"""
    Domain Service chịu trách nhiệm cài đặt và cấu hình Adobe CEP Extension:
    1. Tự động sinh env.js lưu trực tiếp đường dẫn tuyệt đối của Python Executable và Project Root.
    2. Bật PlayerDebugMode trong Windows Registry (để Premiere cho phép nạp extension chưa ký).
    3. Triển khai vào thư mục User-Level (%APPDATA%/Adobe/CEP/extensions) - Không cần quyền Admin.
    4. Hỗ trợ Directory Junction (Dev Mode) hoặc Bản sao độc lập (Copy Mode).
    """

    @staticmethod
    def get_source_extension_dir() -> Path:
        """Xác định thư mục nguồn Premire_Extention bên trong workspace."""
        project_root = Path(__file__).resolve().parent.parent.parent
        return project_root / "Premire_Extention"

    @staticmethod
    def get_target_extension_dir() -> Path:
        """
        Xác định thư mục đích cài đặt Adobe CEP cấp độ Người dùng (User-Level):
        Hoàn toàn không yêu cầu quyền Quản trị viên (UAC Administrator).
        """
        if sys.platform == "win32":
            app_data = os.environ.get("APPDATA")
            if not app_data:
                app_data = str(Path.home() / "AppData" / "Roaming")
            target_base = Path(app_data) / "Adobe" / "CEP" / "extensions"
        elif sys.platform == "darwin":
            target_base = Path.home() / "Library" / "Application Support" / "Adobe" / "CEP" / "extensions"
        else:
            target_base = Path.home() / ".local" / "share" / "Adobe" / "CEP" / "extensions"

        return target_base / EXTENSION_FOLDER_NAME

    @classmethod
    def sync_backend_config(cls) -> Tuple[bool, str]:
        """Ghi lại thông số Python môi trường hiện tại và Project Root vào file env.js nạp đồng bộ."""
        try:
            source_dir = cls.get_source_extension_dir()
            project_root = source_dir.parent.resolve()
            python_path = str(Path(sys.executable).resolve())

            clean_project_root = str(project_root).replace("\\", "/")
            clean_python_path = python_path.replace("\\", "/")

            lines = [
                "window.__AI_ENV__ = {",
                '    projectRoot: "' + clean_project_root + '",',
                '    pythonExec: "' + clean_python_path + '"',
                "};",
                ""
            ]
            env_js_content = "\n".join(lines)
            env_file = source_dir / "env.js"
            with open(env_file, "w", encoding="utf-8") as f:
                f.write(env_js_content)

            cfg_data = {
                "project_root": clean_project_root,
                "python_exec": clean_python_path
            }
            with open(source_dir / "backend_config.json", "w", encoding="utf-8") as f:
                json.dump(cfg_data, f, indent=2, ensure_ascii=False)

            return True, f"Đã đồng bộ Python: {clean_python_path}"
        except Exception as e:
            err = f"Không thể ghi env.js: {e}"
            logger.error(err, exc_info=True)
            return False, err

    @classmethod
    def enable_player_debug_mode(cls) -> Tuple[bool, str]:
        """
        Tự động cấu hình Registry để Premiere Pro cho phép nạp Unsigned Extension.
        Duyệt qua toàn bộ các runtime CSXS từ 7.0 đến 18.0 (Premiere CC 2017 đến 2025+).
        """
        if sys.platform != "win32":
            return True, "Hệ điều hành không phải Windows, bỏ qua cấu hình Registry."

        try:
            import winreg
            base_key = winreg.HKEY_CURRENT_USER
            sub_root = r"Software\Adobe"
            
            count_updated = 0
            for ver in range(7, 19):
                key_path = f"{sub_root}\\CSXS.{ver}"
                try:
                    with winreg.CreateKeyEx(base_key, key_path, 0, winreg.KEY_SET_VALUE) as key:
                        winreg.SetValueEx(key, "PlayerDebugMode", 0, winreg.REG_SZ, "1")
                        count_updated += 1
                except Exception as reg_err:
                    logger.warning(f"Không thể đặt PlayerDebugMode cho CSXS.{ver}: {reg_err}")

            return True, f"Đã kích hoạt PlayerDebugMode trên {count_updated} phiên bản CSXS Adobe."
        except Exception as e:
            err_msg = f"Lỗi cấu hình Registry: {e}"
            logger.error(err_msg, exc_info=True)
            return False, err_msg

    @classmethod
    def stop_premiere(cls, timeout_seconds: float = 15.0) -> Tuple[bool, str]:
        """Dừng hẳn Premiere Pro trước khi thay đổi thư mục Extension."""
        if sys.platform != "win32":
            return True, "Bỏ qua dừng Premiere vì hệ điều hành không phải Windows."

        process_name = "Adobe Premiere Pro.exe"
        no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            probe = subprocess.run(
                ["tasklist", "/FI", f"IMAGENAME eq {process_name}", "/NH"],
                capture_output=True,
                text=True,
                encoding="mbcs",
                errors="replace",
                creationflags=no_window,
                check=False,
            )
            if process_name.lower() not in probe.stdout.lower():
                return True, "Premiere Pro không đang chạy."

            stopped = subprocess.run(
                ["taskkill", "/F", "/T", "/IM", process_name],
                capture_output=True,
                text=True,
                encoding="mbcs",
                errors="replace",
                creationflags=no_window,
                check=False,
            )
            if stopped.returncode != 0:
                detail = stopped.stderr.strip() or stopped.stdout.strip()
                return False, f"Không thể dừng {process_name}: {detail}"

            deadline = time.monotonic() + timeout_seconds
            while time.monotonic() < deadline:
                check = subprocess.run(
                    ["tasklist", "/FI", f"IMAGENAME eq {process_name}", "/NH"],
                    capture_output=True,
                    text=True,
                    encoding="mbcs",
                    errors="replace",
                    creationflags=no_window,
                    check=False,
                )
                if process_name.lower() not in check.stdout.lower():
                    return True, "Đã dừng Premiere Pro."
                time.sleep(0.25)

            return False, f"{process_name} vẫn chưa thoát sau {timeout_seconds:g} giây."
        except OSError as exc:
            err = f"Không thể gọi công cụ quản lý tiến trình Windows: {exc}"
            logger.error(err, exc_info=True)
            return False, err

    @staticmethod
    def _directories_differ(source_dir: Path, target_dir: Path) -> bool:
        """So sánh nội dung thực tế, không coi timestamp/quyền file là thay đổi."""
        if not target_dir.exists() or target_dir.is_symlink():
            return True

        comparison = filecmp.dircmp(str(source_dir), str(target_dir))
        if comparison.left_only or comparison.right_only or comparison.diff_files:
            return True
        return any(
            PremiereExtensionInstaller._directories_differ(
                source_dir / name, target_dir / name
            )
            for name in comparison.common_dirs
        )

    @classmethod
    def _needs_deployment(cls, mode: str, source_dir: Path, target_dir: Path) -> bool:
        if mode == "symlink" and sys.platform == "win32":
            if not target_dir.exists():
                return True
            try:
                # Path.is_symlink() is not reliable for Windows directory
                # junctions, while resolve() follows the junction correctly.
                return target_dir.resolve() != source_dir.resolve()
            except OSError:
                return True
        if mode == "symlink" and sys.platform != "win32":
            return not target_dir.is_symlink()
        return cls._directories_differ(source_dir, target_dir)

    @staticmethod
    def _is_link_or_junction(path: Path) -> bool:
        """Symlink hoặc Windows junction (reparse point). Path.is_symlink() của Python 3.11 bỏ sót junction."""
        try:
            st = os.lstat(path)
        except OSError:
            return False
        if path.is_symlink():
            return True
        import stat
        return bool(getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)

    @classmethod
    def install(
        cls, mode: str = "symlink", force_stop_premiere: bool = True
    ) -> Tuple[bool, str, str]:
        """
        Thực thi cài đặt Extension:
        :param mode: 'symlink' (Tạo Junction cho Developer) hoặc 'copy' (Sao chép cho End-User)
        :param force_stop_premiere: Dừng cưỡng bức Premiere trước khi thay đổi Extension.
        :return: (thành công, thông điệp, đường dẫn đích)
        """
        source_dir = cls.get_source_extension_dir()
        target_dir = cls.get_target_extension_dir()

        if not source_dir.exists():
            return False, f"Thư mục nguồn không tồn tại: {source_dir}", ""

        config_ok, config_msg = cls.sync_backend_config()
        if not config_ok:
            return False, config_msg, str(target_dir)

        reg_ok, reg_msg = cls.enable_player_debug_mode()
        if not reg_ok:
            logger.warning(f"Cảnh báo Registry: {reg_msg}")

        needs_deployment = cls._needs_deployment(mode, source_dir, target_dir)
        stop_msg = ""
        if not needs_deployment:
            msg = (
                f"Không có file cần cập nhật; giữ nguyên CEP đang chạy. "
                f"{config_msg} {reg_msg}"
            )
            logger.info(f"[PremiereInstaller] {msg} -> {target_dir}")
            return True, msg, str(target_dir)

        if force_stop_premiere:
            stopped, stop_msg = cls.stop_premiere()
            if not stopped:
                return False, stop_msg, str(target_dir)

        target_parent = target_dir.parent
        try:
            target_parent.mkdir(parents=True, exist_ok=True)
        except Exception as dir_err:
            return False, f"Không thể tạo thư mục Adobe CEP: {dir_err}", ""

        import stat

        def on_rm_error(func, path, exc_info):
            os.chmod(path, stat.S_IWRITE)
            try:
                func(path)
            except Exception:
                pass

        if cls._is_link_or_junction(target_dir):
            # Gỡ chính cái link. TUYỆT ĐỐI không rmtree: Python 3.11 không nhận ra junction,
            # rmtree sẽ đi xuyên qua và xóa luôn thư mục nguồn Premire_Extention trong project
            try:
                if sys.platform == "win32":
                    os.rmdir(target_dir)
                else:
                    target_dir.unlink()
            except OSError as link_err:
                return False, f"Không gỡ được liên kết extension cũ (đóng Premiere rồi thử lại): {link_err}", str(target_dir)

        try:
            if target_dir.exists():
                shutil.rmtree(target_dir, onerror=on_rm_error)

            # --- QUAN TRỌNG: CƯỠNG CHẾ XÓA CEFCache ---
            # Bắt buộc xóa bộ đệm Chromium ẩn để ép Premiere cập nhật giao diện (index.html)
            if sys.platform == "win32":
                temp_dir = os.environ.get("TEMP", "")
                if temp_dir:
                    cep_cache = Path(temp_dir) / "cep_cache"
                    if cep_cache.exists():
                        try:
                            shutil.rmtree(cep_cache, onerror=on_rm_error)
                            logger.info("Đã dọn dẹp Chromium Cache (CEFCache) thành công.")
                        except Exception:
                            pass

        except Exception as clean_err:
            logger.warning(f"Dọn dẹp bản cài đặt cũ: {clean_err}")

        try:
            if mode == "symlink" and sys.platform == "win32":
                junction_ok = False
                try:
                    import _winapi
                    _winapi.CreateJunction(str(source_dir.resolve()), str(target_dir.resolve()))
                    junction_ok = True
                except Exception as api_err:
                    # Truyền list tham số (không shell=True) để đường dẫn có ký tự đặc biệt không bị shell diễn giải
                    proc = subprocess.run(["cmd", "/c", "mklink", "/J", str(target_dir), str(source_dir)],
                                          capture_output=True, text=True)
                    if proc.returncode == 0:
                        junction_ok = True
                    else:
                        logger.warning(f"Tạo Junction thất bại ({proc.stderr.strip() or api_err}), chuyển sang chế độ Copy.")

                if junction_ok:
                    mode = "symlink (Junction)"
                else:
                    shutil.copytree(str(source_dir), str(target_dir), dirs_exist_ok=True)
                    mode = "copy (fallback)"
            elif mode == "symlink" and sys.platform != "win32":
                os.symlink(str(source_dir), str(target_dir))
                mode = "symlink"
            else:
                shutil.copytree(str(source_dir), str(target_dir), dirs_exist_ok=True)
                mode = "copy"

            details = " ".join(part for part in (stop_msg, reg_msg) if part)
            msg = f"Cài đặt thành công theo chế độ [{mode}]! {details}"
            logger.info(f"[PremiereInstaller] {msg} -> {target_dir}")
            return True, msg, str(target_dir)

        except Exception as install_err:
            err_str = f"Lỗi khi triển khai tập tin: {install_err}"
            logger.error(err_str, exc_info=True)
            return False, err_str, str(target_dir)
