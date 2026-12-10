# -*- coding: utf-8 -*-
"""
Phần dùng chung giữa app và công cụ đóng gói (tools/release/build_patch.py, chạy trên GitHub Actions không cài thư viện app):
chỉ dùng thư viện chuẩn. Đừng import gì từ src.services ở đây: gói đó kéo theo numpy/Qt.
"""
from __future__ import annotations

import ast
import os
import sys
import warnings

# Gói nội bộ của app: không phải thư viện runtime
_LOCAL_TOP_PACKAGES = frozenset({"src", "cli_anything", "main", "tools", "tests"})
MAX_MANIFEST_RELEASES = 60


def _is_optional_import_context(stack: list[ast.AST]) -> bool:
    """Import nằm trong try/if/hàm/lớp không chạy chắc chắn lúc nạp module (thường là import tuỳ chọn hoặc lười)."""
    return any(isinstance(n, (ast.Try, ast.If, ast.FunctionDef, ast.AsyncFunctionDef, ast.With)) for n in stack)


def scan_required_modules(roots: list[str]) -> list[str]:
    """
    Thư viện bên thứ ba mà mã nguồn import vô điều kiện ở cấp module (thiếu là crash khi nạp).
    Bỏ qua thư viện chuẩn, gói nội bộ, import tương đối, và import nằm trong try/if/hàm (tuỳ chọn hoặc lười)
    để không chặn nhầm bản cập nhật.
    """
    stdlib = set(getattr(sys, "stdlib_module_names", ())) | {"__future__"}
    found: set[str] = set()
    for root in roots:
        if not os.path.isdir(root):
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in ("__pycache__", "tests", ".pytest_cache")]
            for fn in filenames:
                if not fn.endswith(".py"):
                    continue
                try:
                    with open(os.path.join(dirpath, fn), "r", encoding="utf-8") as f, warnings.catch_warnings():
                        warnings.simplefilter("ignore")
                        tree = ast.parse(f.read())
                except (SyntaxError, UnicodeDecodeError, OSError):
                    continue

                def visit(node: ast.AST, stack: list[ast.AST]):
                    for child in ast.iter_child_nodes(node):
                        if isinstance(child, (ast.Import, ast.ImportFrom)) and not _is_optional_import_context(stack):
                            if isinstance(child, ast.Import):
                                names = [a.name for a in child.names]
                            elif child.level == 0 and child.module:
                                names = [child.module]
                            else:
                                names = []
                            for name in names:
                                top = name.split(".", 1)[0]
                                if top and top not in stdlib and top not in _LOCAL_TOP_PACKAGES:
                                    found.add(top)
                        visit(child, stack + [child])

                visit(tree, [])
    return sorted(found)
