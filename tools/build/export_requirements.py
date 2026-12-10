# -*- coding: utf-8 -*-
"""
ENTERPRISE DEPENDENCY AUDITOR & REQUIREMENTS EXPORTER
Tự động phân tích mã nguồn AST + Phiên bản thực tế trong .venv + Gói GPU CUDA thiết yếu.
"""

import os
import sys
import ast
import importlib.metadata

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

MODULE_TO_PKG_MAP = {
    "PySide6": "PySide6",
    "faster_whisper": "faster-whisper",
    "ctranslate2": "ctranslate2",
    "onnxruntime": "onnxruntime",
    "av": "av",
    "numpy": "numpy",
    "httpx": "httpx",
    "psutil": "psutil",
    "PIL": "Pillow",
    "jinja2": "jinja2",
}

# Công cụ build nằm trong requirements-dev.txt, không được lọt vào requirements runtime
DEV_ONLY_PACKAGES = {"pyinstaller"}

# Chỉ giữ lại đúng 2 gói NVIDIA tối thiểu cho CTranslate2 Inference:
# 1. cuBLAS (Nhân ma trận Transformer)
# 2. cuDNN (Layer chuẩn hóa)
CUDA_HARDWARE_PACKAGES = [
    "nvidia-cublas-cu12",
    "nvidia-cudnn-cu12",
]

# Không được import trực tiếp nên AST scan bỏ sót: faster-whisper cần onnxruntime cho Silero VAD
INDIRECT_RUNTIME_PACKAGES = [
    "onnxruntime",
]


class CodebaseImportScanner(ast.NodeVisitor):
    def __init__(self):
        self.top_level_imports = set()

    def visit_Import(self, node):
        for alias in node.names:
            self.top_level_imports.add(alias.name.split('.')[0])
        self.generic_visit(node)

    def visit_ImportFrom(self, node):
        if node.module:
            self.top_level_imports.add(node.module.split('.')[0])
        self.generic_visit(node)


def scan_all_project_imports() -> set[str]:
    scanner = CodebaseImportScanner()
    for root, dirs, files in os.walk(BASE_DIR):
        if any(ex in root.lower() for ex in [".venv", "venv", ".git", "build", "dist", "__pycache__"]):
            continue
        # Chỉ quét mã chạy lúc runtime: tools/ và tests/ import thư viện dev (pytest, typesafe_sdk...) không được lọt vào requirements.txt
        if {"tools", "tests"} & set(os.path.relpath(root, BASE_DIR).replace("\\", "/").split("/")):
            continue
        for f in files:
            if f.endswith(".py") and f != "export_requirements.py":
                p = os.path.join(root, f)
                try:
                    with open(p, "r", encoding="utf-8", errors="ignore") as handle:
                        tree = ast.parse(handle.read(), filename=p)
                        scanner.visit(tree)
                except Exception:
                    pass
    return scanner.top_level_imports


def main():
    print("\n" + "=" * 65)
    print("🔍 \033[1;36mĐANG PHÂN TÍCH MÃ NGUỒN VÀ TRÍCH XUẤT REQUIREMENTS.TXT\033[0m")
    print("=" * 65)

    imported_modules = scan_all_project_imports()
    installed_packages = {}

    for mod in imported_modules:
        pkg_name = MODULE_TO_PKG_MAP.get(mod, mod)
        if pkg_name.lower() in DEV_ONLY_PACKAGES:
            continue
        try:
            version = importlib.metadata.version(pkg_name)
            installed_packages[pkg_name] = version
            print(f"  📦 Sử dụng: \033[1;32m{pkg_name:<24}\033[0m -> v{version}")
        except importlib.metadata.PackageNotFoundError:
            pass

    for extra_pkg in INDIRECT_RUNTIME_PACKAGES:
        try:
            installed_packages[extra_pkg] = importlib.metadata.version(extra_pkg)
        except importlib.metadata.PackageNotFoundError:
            pass

    for cuda_pkg in CUDA_HARDWARE_PACKAGES:
        try:
            version = importlib.metadata.version(cuda_pkg)
            installed_packages[cuda_pkg] = version
            print(f"  ⚡ CUDA Runtime: \033[1;33m{cuda_pkg:<24}\033[0m -> v{version}")
        except importlib.metadata.PackageNotFoundError:
            pass

    req_file_path = os.path.join(BASE_DIR, "requirements.txt")
    with open(req_file_path, "w", encoding="utf-8") as f:
        f.write("# ========================================================\n")
        f.write("# PRODUCTION LEAN REQUIREMENTS (STRICT RUNTIME ONLY)\n")
        f.write("# Python 3.11 (numpy 1.26.4 không có wheel cho 3.12+)\n")
        f.write("# ========================================================\n\n")

        for pkg, ver in sorted(installed_packages.items()):
            f.write(f"{pkg}=={ver}\n")

    print("\n" + "-" * 65)
    print(f"🎉 \033[1;32mĐÃ XUẤT THÀNH CÔNG: {req_file_path}\033[0m")
    print(f"📊 Số lượng package: \033[1;36m{len(installed_packages)}\033[0m")
    print("=" * 65 + "\n")


if __name__ == "__main__":
    main()
