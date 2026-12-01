#!/usr/bin/env python3
"""
get_context.py (Universal Enterprise Version 10/10)
---------------------------------------------------
Menu 2 buoc doc lap trong CUNG 1 FILE:
    [1] STEP 1: Tao Skeleton Context (Tree + Config/Infra + AST/Regex Signature).
    [2] STEP 2: Tao Full Content Context (Dua tren danh sach AI da chon).

Ho tro DA NGON NGU: Python (AST), JS/TS, Go, Java, C# (Regex).
Tu dong nap cau hinh cot loi (Docker, package.json, go.mod...).
"""

import argparse
import ast
import json
import os
import re
import subprocess
import sys
from pathlib import Path

# ======================================================================
# CONFIGURATION & CONSTANTS
# ======================================================================
EXCLUDE_DIRS = {
    "venv", ".venv", "__pycache__", "_AI_Context_Export", "Backup",
    ".git", "output", "input", "node_modules", ".idea", ".vscode",
    "assets",
    ".patch_backups", "build", "dist", ".tox", ".mypy_cache", ".pytest_cache",
    "vendor", "target", "bin", "obj"
}

BINARY_EXTS = {
    ".exe", ".dll", ".so", ".dylib", ".bin", ".pyc", ".pyd", ".whl",
    ".png", ".jpg", ".jpeg", ".gif", ".ico", ".webp", ".mp3", ".mp4", ".avi", ".mkv", ".mov",
    ".pdf", ".zip", ".rar", ".7z", ".tar", ".gz", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
    ".ttf", ".woff", ".woff2", ".eot", ".db", ".sqlite", ".sqlite3", ".pack", ".idx"
}

# Cac file cau hinh cot loi se duoc NHOI FULL NOI DUNG vao Step 1 vi chung ngan nhung quan trong
PRIORITY_FILES = {
    "docker-compose.yml", "docker-compose.yaml", "Dockerfile", ".env.example",
    "pyproject.toml", "package.json", "go.mod", "Makefile", "nginx.conf",
    "tsconfig.json", "pom.xml", "build.gradle"
}

DEFAULT_TREE_DEPTH = 5
SELECTION_START = "===SELECTED_FILES==="
SELECTION_END = "===END_SELECTED_FILES==="

AI_STEP1_INSTRUCTION_BLOCK = f"""
================================================================
[PROMPT CONTRACT - STEP 1: XÁC ĐỊNH TẬP TIN TRỌNG TÂM]
Dựa vào Cây thư mục, Cấu hình hạ tầng và Chữ ký hàm/class (Skeleton) ở trên:
Hãy phân tích và liệt kê CHÍNH XÁC các file cần đọc FULL nội dung để xử lý bài toán tiếp theo.

QUY TẮC PHẢN HỒI BẮT BUỘC:
1. Bọc danh sách file bên trong khối: {SELECTION_START} và {SELECTION_END}.
2. Mỗi dòng là MỘT đường dẫn tương đối (tuyệt đối không thêm số thứ tự, gạch đầu dòng, dấu backtick).
3. Không đặt bất kỳ lời giải thích nào BÊN TRONG khối quy ước này.
4. Mọi phân tích chiến lược kiến trúc vui lòng trình bày ở BÊN NGOÀI khối.

ĐỊNH DẠNG MẪU BẮT BUỘC:
{SELECTION_START}
src/core/task_manager.py
src/engines/whisper_engine.py
{SELECTION_END}
================================================================
"""

AI_STEP2_SYSTEM_HEADER = """# ================================================================
# ENTERPRISE SOFTWARE ARCHITECT & BULLETPROOF PATCH GENERATOR
# ================================================================
# VAI TRÒ (ROLE):
# Bạn là Senior Software Architect. Tuân thủ LEAN, DRY, SOLID, KISS, YAGNI.
# Xuất bản vá mã nguồn dạng JSON Manifest tương thích 100% với tools/apply_patch.py.

# RÀNG BUỘC THÉP (HARD INVARIANTS):
# 1. ZERO-LAZY: Tuyệt đối CẤM comment rút gọn như '// ... giữ nguyên', '# TODO'. Code phải đầy đủ 100%.
# 2. CONTEXT-FIRST: Không hallucinate tên hàm/biến. Code phải chuẩn cú pháp.
# 3. ACTION STRATEGY:
#    - Ưu tiên "replace_full" cho file < 300 dòng (loại bỏ 100% lỗi lệch dòng).
#    - Dùng "patch_block" khi sửa cục bộ file dài. Đoạn "search" phải đủ dài để là duy nhất.

# ĐỊNH DẠNG ĐẦU RA BẮT BUỘC (STRICT OUTPUT FORMAT):
# Phản hồi theo đúng 3 phần:
# 1. Phân Tích Chiến Lược Ngắn Gọn.
# 2. Khối Patch Manifest duy nhất (bọc trong ```json:patch.json ... ```).
# 3. Lệnh terminal thực thi 1 chạm (apply_patch.py).
# ================================================================

"""

# ======================================================================
# UTILITIES & TERMINAL HELPERS
# ======================================================================
def print_msg(msg: str, level: str = "info"):
    colors = {"info": "\033[94m", "success": "\033[92m", "warn": "\033[93m", "err": "\033[91m", "reset": "\033[0m"}
    prefix = {"info": "[i]", "success": "[+]", "warn": "[!]", "err": "[-]"}.get(level, "[*]")
    try:
        print(f"{colors.get(level, '')}{prefix} {msg}{colors.get('reset', '')}")
    except Exception:
        print(f"{prefix} {msg}")

def safe_read_text(path: Path) -> str:
    """Doc file voi co che Fallback Encoding, tranh crash tren Windows/Mac."""
    for enc in ('utf-8', 'utf-8-sig', 'latin-1', 'cp1252'):
        try:
            text = path.read_text(encoding=enc)
            return text if text.endswith("\n") else text + "\n"
        except UnicodeDecodeError:
            continue
    raise ValueError(f"Khong the decode file {path}")

def estimate_tokens(text: str) -> int:
    """Uoc luong so Token (~4 characters/token)."""
    return len(text) // 4

def make_block(label: str, lang: str, content: str) -> str:
    """Tao block code toi uu Token (Khong dung frame the ======= dai dong)."""
    return (
        f"// --- FILE: {label} ---\n"
        f"```{lang}\n{content.strip()}\n```\n\n"
    )

def open_folder(path: Path):
    try:
        if sys.platform.startswith("win"):
            os.startfile(str(path))  # type: ignore
        elif sys.platform == "darwin":
            subprocess.run(["open", str(path)], check=False)
        else:
            subprocess.run(["xdg-open", str(path)], check=False)
    except Exception:
        pass

# ======================================================================
# CORE FILE DISCOVERY & INFRASTRUCTURE PARSING
# ======================================================================
def collect_files_optimized(project_dir: Path, pattern: str = "*.*") -> list[Path]:
    """Pruning directory tree bang os.walk thay vi rglob de giam overhead thu muc giac."""
    results = []
    
    # 1. Kiem tra xem co the dung Git cho nhanh duoc khong (Bypass tat ca quy tac thu cong)
    if (project_dir / ".git").exists():
        try:
            proc = subprocess.run(["git", "-C", str(project_dir), "ls-files"], capture_output=True, text=True, check=True)
            files = proc.stdout.splitlines()
            for f in files:
                p = project_dir / f
                if p.is_file() and p.suffix.lower() not in BINARY_EXTS:
                    if pattern == "*.*" or p.match(pattern):
                        results.append(p)
            if results:
                return results
        except Exception:
            pass # Fallback xuong os.walk neu loi

    # 2. Fallback os.walk pruning in-place
    for root, dirs, files in os.walk(project_dir):
        # Cat tia in-place cac thu muc khong can thiet (.venv, node_modules, v.v.)
        dirs[:] = [d for d in dirs if d not in EXCLUDE_DIRS]
        current_root = Path(root)
        for file in files:
            p = current_root / file
            if p.suffix.lower() not in BINARY_EXTS:
                if pattern != "*.*" and not p.match(pattern):
                    continue
                results.append(p)
    return results

def build_tree(root: Path, max_depth: int = DEFAULT_TREE_DEPTH) -> list[str]:
    lines = [f"{root.name}\\"]
    def walk(path: Path, prefix: str, depth: int):
        if depth >= max_depth: return
        try:
            items = sorted(
                (p for p in path.iterdir() if p.name not in EXCLUDE_DIRS),
                key=lambda p: (not p.is_dir(), p.name.lower()),
            )
        except PermissionError: return
        for i, item in enumerate(items):
            is_last = i == len(items) - 1
            connector = "+-- " if is_last else "|-- "
            line = f"{prefix}{connector}{item.name}"
            if item.is_dir(): line += "\\"
            lines.append(line)
            if item.is_dir(): walk(item, prefix + ("    " if is_last else "|   "), depth + 1)
    walk(root, "", 0)
    return lines

def get_universal_dependencies(project_dir: Path) -> list[str]:
    """Phan tich Dependency cho DA NGON NGU (Python, Node.js, Go)"""
    deps = []
    
    # 1. Python (requirements.txt)
    req_file = project_dir / "requirements.txt"
    if req_file.exists():
        deps.append("=== Python Dependencies ===")
        deps.extend([l.strip() for l in req_file.read_text('utf-8').splitlines() if l.strip() and not l.startswith("#")])
    
    # 2. Node.js (package.json)
    pkg_file = project_dir / "package.json"
    if pkg_file.exists():
        try:
            data = json.loads(pkg_file.read_text('utf-8'))
            deps.append("=== Node.js Dependencies ===")
            for section in ['dependencies', 'devDependencies']:
                if section in data:
                    deps.extend([f"{k}: {v}" for k, v in data[section].items()])
        except Exception: pass
        
    # 3. Golang (go.mod)
    gomod_file = project_dir / "go.mod"
    if gomod_file.exists():
        deps.append("=== Go Dependencies ===")
        lines = gomod_file.read_text('utf-8').splitlines()
        deps.extend(lines[:25]) # Lay 25 dong dau la du context

    return deps

# ======================================================================
# UNIVERSAL SKELETON EXTRACTOR (AST for Python, Regex for Others)
# ======================================================================
class PythonSkeletonVisitor(ast.NodeVisitor):
    def __init__(self):
        self.lines = []
        self.indent_level = 0

    def add_line(self, text: str):
        self.lines.append("    " * self.indent_level + text)

    def visit_FunctionDef(self, node): self._handle_function(node, is_async=False)
    def visit_AsyncFunctionDef(self, node): self._handle_function(node, is_async=True)

    def _handle_function(self, node, is_async):
        for d in node.decorator_list: self.add_line(f"@{ast.unparse(d)}")
        kw = "async def" if is_async else "def"
        sig = ast.unparse(node.args)
        ret = f" -> {ast.unparse(node.returns)}" if node.returns else ""
        self.add_line(f"{kw} {node.name}({sig}){ret}:")
        doc = ast.get_docstring(node)
        if doc: self.add_line(f'    """{doc.strip().splitlines()[0][:120]}"""')
        self.add_line("") 

    def visit_ClassDef(self, node):
        for d in node.decorator_list: self.add_line(f"@{ast.unparse(d)}")
        bases = ", ".join(ast.unparse(b) for b in node.bases)
        header = f"class {node.name}({bases}):" if bases else f"class {node.name}:"
        self.add_line(header)
        doc = ast.get_docstring(node)
        if doc: self.add_line(f'    """{doc.strip().splitlines()[0][:120]}"""')
        
        has_fields = False
        self.indent_level += 1
        for item in node.body:
            if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
                default = f" = {ast.unparse(item.value)}" if item.value else ""
                self.add_line(f"{item.target.id}: {ast.unparse(item.annotation)}{default}")
                has_fields = True
            elif isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                self.visit(item)
        self.indent_level -= 1
        
        if not has_fields and not any(isinstance(i, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) for i in node.body):
            self.add_line("    pass\n")
        self.add_line("")

def extract_universal_skeleton(source: str, filepath: Path) -> str:
    """Tom luoc Code Logic ho tro DA NGON NGU."""
    ext = filepath.suffix.lower()

    # --- 1. Python -> Dung AST ---
    if ext == ".py":
        try:
            tree = ast.parse(source, filename=str(filepath))
            visitor = PythonSkeletonVisitor()
            for node in tree.body: # Parse Global Vars
                if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                    val = f" = {ast.unparse(node.value)}" if node.value else ""
                    visitor.lines.append(f"{node.target.id}: {ast.unparse(node.annotation)}{val}")
            if visitor.lines: visitor.lines.append("")
            visitor.visit(tree)
            return "\n".join(visitor.lines).strip() + "\n"
        except Exception:
            pass # Loi AST thi chuyen xuong Regex fallback

    # --- 2. JS, TS, Go, Java, C# -> Dung Smart Regex ---
    # Regex bat cac keywords: class, interface, type, function, func, struct, hoac arrow function (const/let = () =>)
    pattern = re.compile(
        r'^\s*(?:export\s+|public\s+|private\s+|protected\s+|async\s+|default\s+)*(?:class|interface|type|function|func|struct)\s+[A-Za-z0-9_]+'
        r'|^\s*(?:export\s+)?(?:const|let|var)\s+[A-Za-z0-9_]+\s*=\s*(?:async\s*)?(?:\([^)]*\)|[A-Za-z0-9_]+)\s*=>'
    )
    
    skeleton_lines = []
    lines = source.splitlines()
    for line in lines:
        if pattern.match(line):
            skeleton_lines.append(line.rstrip())
            
    if skeleton_lines:
        return "\n".join(skeleton_lines) + "\n"
        
    return "" # File khong co logic ro rang (vd: text file)

# ======================================================================
# SELECTION PARSING
# ======================================================================
def parse_selection(text: str) -> list[str]:
    m = re.search(re.escape(SELECTION_START) + r"(.*?)" + re.escape(SELECTION_END), text, re.DOTALL | re.IGNORECASE)
    if not m: return []
    paths, seen = [], set()
    raw_block = re.sub(r"^```[a-zA-Z]*\n?", "", m.group(1).strip(), flags=re.MULTILINE)
    raw_block = re.sub(r"```$", "", raw_block.strip(), flags=re.MULTILINE)

    for raw_line in raw_block.splitlines():
        line = re.sub(r"^\s*(?:\d+[\.\)]|[-*•])\s*", "", raw_line.strip()).strip("`\"'").strip()
        if not line or line.startswith("#") or line.startswith("//"): continue
        line = line.replace("\\", "/")
        while line.startswith("./"): line = line[2:]
        if line and line not in seen:
            seen.add(line)
            paths.append(line)
    return paths

def resolve_selected(project_dir: Path, rel_paths: list[str]) -> list[Path]:
    resolved = []
    for rel in rel_paths:
        candidate = project_dir / rel
        if candidate.is_file():
            resolved.append(candidate)
            continue
        # Fallback search by basename
        basename = Path(rel).name
        matches = [p for p in project_dir.rglob(basename) if p.is_file() and not any(part in EXCLUDE_DIRS for part in p.relative_to(project_dir).parts[:-1])]
        if len(matches) == 1:
            print_msg(f"'{rel}' => fix path => {matches[0].relative_to(project_dir)}", "warn")
            resolved.append(matches[0])
        else:
            print_msg(f"Bo qua hoac mo ho: {rel}", "err")
    return resolved

# ======================================================================
# EXECUTION WORKFLOWS
# ======================================================================
def execute_step_1(project_dir: Path, files_pattern: str, out_dir: Path):
    print("\n" + "="*55)
    print_msg(" [STEP 1] TAO SKELETON CONTEXT (UNIVERSAL)", "info")
    print("="*55)
    
    blocks = []
    print_msg("Dang dung cay thu muc...", "info")
    blocks.append(make_block("PROJECT_TREE", "text", "\n".join(build_tree(project_dir))))

    deps = get_universal_dependencies(project_dir)
    if deps:
        blocks.append(make_block("Dependencies (Multi-lang)", "text", "\n".join(deps)))

    files = collect_files_optimized(project_dir, files_pattern)
    
    # 1. NAP FULL CAU HINH HA TANG (Priority Files)
    print_msg("Dang nap Context tu cac file Cau hinh/Ha tang...", "info")
    priority_found = 0
    for f in files:
        if f.name in PRIORITY_FILES:
            try:
                rel = f.relative_to(project_dir)
                content = safe_read_text(f)
                lang = f.suffix.lstrip(".") or "yaml"
                blocks.append(make_block(f"{rel} [FULL CONFIG]", lang, content))
                priority_found += 1
            except Exception: pass
    if priority_found > 0: print_msg(f"Da nhung {priority_found} file cau hinh cot loi.", "success")

    # 2. TRICH XUAT SKELETON
    print_msg("Dang trich xuat Skeleton tu Source code...", "info")
    skel_count = 0
    for f in files:
        if f.name in PRIORITY_FILES: continue # Bo qua vi da nap full o tren
        try:
            rel = f.relative_to(project_dir)
            source = safe_read_text(f)
            content = extract_universal_skeleton(source, f)
            if content.strip():
                lang = f.suffix.lstrip(".") or "text"
                blocks.append(make_block(f"{rel} [SKELETON]", lang, content))
                skel_count += 1
        except Exception as e: pass

    final_text = "".join(blocks) + AI_STEP1_INSTRUCTION_BLOCK
    step1_file = out_dir / "Step1_Context.txt"
    step1_file.write_text(final_text, encoding="utf-8")

    print_msg(f"Hoan thanh Step 1: Nhan dien {skel_count} files skeleton", "success")
    print_msg(f"Uoc luong Token: ~{estimate_tokens(final_text):,} tokens", "warn")
    open_folder(out_dir)


def execute_step_2(project_dir: Path, files_pattern: str, out_dir: Path, selection_file: str = ""):
    print("\n" + "="*55)
    print_msg(" [STEP 2] TAO FULL CONTENT CONTEXT", "info")
    print("="*55)

    selection_text = ""
    if selection_file:
        sel_path = Path(selection_file)
        if sel_path.exists():
            selection_text = sel_path.read_text(encoding="utf-8")
            print_msg(f"Da doc AI reply tu file: {selection_file}", "success")
        else:
            print_msg(f"File khong ton tai: {selection_file}", "err")
            return
    else:
        print("DAN PHAN HOI CUA AI VAO TERMINAL:")
        print(" - Script se tu dong xu ly khi gap the ===END_SELECTED_FILES===")
        print(" - Nhan Enter 2 lan de lay FULL TOAN BO project (khong dung list).")
        print("-" * 55)

        lines = []
        consecutive_empty = 0
        try:
            while True:
                line = sys.stdin.readline()
                if not line: break
                lines.append(line)

                if SELECTION_END in line:
                    print_msg("Da nhan dien the ket thuc! Dang xu ly...", "success")
                    break

                if line.strip() == "":
                    consecutive_empty += 1
                    if consecutive_empty >= 2 and len(lines) <= 2:
                        print_msg("Khong nhap danh sach -> Chuyen sang che do lay FULL TOAN BO project...", "warn")
                        break
                else:
                    consecutive_empty = 0
        except KeyboardInterrupt:
            print_msg("Da huy boi nguoi dung.", "err")
            return
        selection_text = "".join(lines)

    blocks = [
        AI_STEP2_SYSTEM_HEADER.strip(),
        make_block("PROJECT_TREE", "text", "\n".join(build_tree(project_dir)))
    ]

    selected_rel = parse_selection(selection_text)
    if selected_rel:
        print_msg(f"AI da chon {len(selected_rel)} file. Dang lay full content...", "info")
        target_files = resolve_selected(project_dir, selected_rel)
    else:
        print_msg("Lay FULL content TOAN BO project (Tru file nhi phan)...", "warn")
        target_files = collect_files_optimized(project_dir, files_pattern)

    full_count = 0
    for f in target_files:
        try:
            rel = f.relative_to(project_dir)
            content = safe_read_text(f)
            lang = f.suffix.lstrip(".") or "txt"
            blocks.append(make_block(str(rel), lang, content))
            full_count += 1
        except Exception as e:
            print_msg(f"Loi doc file {rel}: {e}", "err")

    final_text = "\n".join(blocks)
    step2_file = out_dir / "Step2_Merged_Context.txt"
    step2_file.write_text(final_text, encoding="utf-8")

    print_msg(f"Hoan thanh Step 2: {full_count} files", "success")
    print_msg(f"Uoc luong Token: ~{estimate_tokens(final_text):,} tokens", "warn")
    open_folder(out_dir)

# ======================================================================
# MAIN ENTRY
# ======================================================================
def main():
    parser = argparse.ArgumentParser(description="AI Context Exporter (Universal Enterprise)")
    parser.add_argument("project_dir", nargs="?", default="", help="Duong dan thu muc project")
    parser.add_argument("--step", type=int, choices=[1, 2], help="Chi dinh chay truc tiep Step 1 hoac 2")
    parser.add_argument("--files", default="*.*", help="Glob pattern quet file (mac dinh: *.*)")
    parser.add_argument("--selection-file", default="", help="File txt chua phan hoi cua AI (dung cho Step 2)")
    args = parser.parse_args()

    raw_dir = args.project_dir.strip('"') if args.project_dir else ""
    project_dir = Path(raw_dir).resolve() if raw_dir else Path(__file__).resolve().parent

    if not project_dir.exists():
        print_msg(f"Thu muc khong ton tai: {project_dir}", "err")
        sys.exit(1)

    out_dir = project_dir / "_AI_Context_Export"
    out_dir.mkdir(exist_ok=True)

    choice = args.step
    if choice is None:
        print("="*55)
        print("  AI CONTEXT EXPORTER WORKFLOW (UNIVERSAL EDITION)   ")
        print("="*55)
        print("  [1] Step 1: Xuat SKELETON (Tree, Config, Logic Signatures)")
        print("  [2] Step 2: Xuat FULL CONTENT (Theo phan hoi AI)")
        print("  [0] Thoat")
        print("="*55)
        try:
            raw_choice = input("Chon buoc can chay (1/2): ").strip()
            if raw_choice == "1": choice = 1
            elif raw_choice == "2": choice = 2
            else:
                print_msg("Da thoat chuong trinh.", "warn")
                return
        except KeyboardInterrupt:
            print_msg("\nDa thoat chuong trinh.", "warn")
            return

    if choice == 1:
        execute_step_1(project_dir, args.files, out_dir)
    elif choice == 2:
        execute_step_2(project_dir, args.files, out_dir, args.selection_file)

if __name__ == "__main__":
    main()