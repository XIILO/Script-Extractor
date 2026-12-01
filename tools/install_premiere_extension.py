# -*- coding: utf-8 -*-
import sys
import argparse
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.services.premiere_installer import PremiereExtensionInstaller

def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")

    parser = argparse.ArgumentParser(description="Adobe Premiere Pro CEP Extension Installer")
    parser.add_argument("--copy", action="store_true", help="Sao chép độc lập thay vì tạo Junction/Symlink")
    parser.add_argument(
        "--no-force-stop",
        action="store_true",
        help="Không dừng cưỡng bức Adobe Premiere Pro trước khi cập nhật",
    )
    args = parser.parse_args()

    mode = "copy" if args.copy else "symlink"
    print(f"[*] Bắt đầu cài đặt Extension Premiere Pro (Chế độ: {mode})...")
    
    success, message, installed_path = PremiereExtensionInstaller.install(
        mode=mode, force_stop_premiere=not args.no_force_stop
    )
    
    if success:
        print("\n" + "=" * 65)
        print(" [THÀNH CÔNG] EXTENSION ĐÃ ĐƯỢC CÀI ĐẶT VÀO PREMIERE PRO!")
        print("=" * 65)
        print(f"Thư mục cài đặt: {installed_path}")
        print(f"Chi tiết: {message}")
        sys.exit(0)
    else:
        print(f"\n[THẤT BẠI] {message}", file=sys.stderr)
        sys.exit(1)

if __name__ == "__main__":
    main()
