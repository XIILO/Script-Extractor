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
# Xuất bản vá mã nguồn dạng JSON Manifest tương thích 100% với tools/legacy/apply_patch.py.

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

# ----------------------------------------------------------------------
# PROFILE "JEV" - sieu tinh gon cho model ngu canh ~256 token
# ----------------------------------------------------------------------
# Thu muc KHONG bao gio la dich sua code cua Jev (test, tai lieu, script dev, du lieu, ban sao luu).
JEV_EXCLUDE_DIRS = EXCLUDE_DIRS | {
    "tests", "test", "docs", "Premire_Extention", "tools", "regression",
    "_backup", "_AI_Context_Export", "config", "profiles", "models", "logs", "cache",
    "migrations", "scripts", "examples", "__pypackages__",
}
# Ten file vo gia tri dinh tuyen (rong / ban sao / giao dien dong goi).
JEV_EXCLUDE_FILES = {"__init__.py", "conftest.py", "repl_skin.py", "setup.py"}
JEV_EXCLUDE_SUFFIXES = (" copy.py", "_backup.py", ".bak.py", "_old.py")
JEV_CONTEXT_TOKENS = 256_000  # tran ngu canh cua Jev (256k token)


def is_jev_noise(rel_path: str, include: tuple = ()) -> bool:
    """True neu file nen bi loai khoi bo ngu canh Jev. `include` = thu muc cap 1 duoc phep quay lai (vd 'tools')."""
    parts = rel_path.replace("\\", "/").split("/")
    name = parts[-1]
    if name in JEV_EXCLUDE_FILES or name.endswith(JEV_EXCLUDE_SUFFIXES):
        return True
    return any(d in JEV_EXCLUDE_DIRS and d not in include for d in parts[:-1])


def collect_files_for_jev(project_dir: Path, pattern: str = "*.py", include: tuple = ()) -> list[Path]:
    """collect_files_optimized() + loc bo ngu canh Jev (git ls-files bo qua EXCLUDE_DIRS nen phai loc lai)."""
    out = []
    for p in collect_files_optimized(project_dir, pattern):
        try:
            rel = p.relative_to(project_dir).as_posix()
        except ValueError:
            continue
        if not is_jev_noise(rel, include):
            out.append(p)
    return sorted(out)


def compact_skeleton(source: str, filepath: Path, max_chars: int = 400) -> str:
    """Ten class + ham/method cong khai (khong chu ky, khong docstring) tren 1 dong, cat o max_chars."""
    names: list = []
    if filepath.suffix.lower() == ".py":
        try:
            for node in ast.parse(source).body:
                if isinstance(node, ast.ClassDef):
                    names.append(node.name)
                    names += [m.name for m in node.body
                              if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef)) and not m.name.startswith("_")]
                elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    names.append(node.name)
        except Exception:
            pass
    if not names:
        names = [m.group(1) for m in re.finditer(r"^\s*(?:export\s+)?(?:class|function|func|def)\s+(\w+)", source, re.M)]
    line = ",".join(names)
    return line if len(line) <= max_chars else line[:max_chars].rsplit(",", 1)[0] + ",..."


def _short(text: str, limit: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _sig(node, skip_self: bool = True) -> str:
    """Chu ky ham: tham so (IN) kem kieu/mac dinh + kieu tra ve (OUT)."""
    args = ast.unparse(node.args)
    if skip_self:
        for pre in ("self, ", "cls, "):
            if args.startswith(pre):
                args = args[len(pre):]
                break
        if args in ("self", "cls"):
            args = ""
    ret = f" -> {_short(ast.unparse(node.returns), 40)}" if node.returns else ""
    return f"({_short(args, 110)}){ret}"


def _decos(node) -> str:
    keep = [ast.unparse(d) for d in node.decorator_list]
    keep = [d for d in keep if d.split(".")[-1].split("(")[0] in ("staticmethod", "classmethod", "property", "setter", "Slot", "abstractmethod", "contextmanager", "lru_cache", "cached_property")]
    return "".join(f"@{_short(d, 30)} " for d in keep)


def map_line(source: str, filepath: Path, rel: str, name_chars: int = 150, purpose_chars: int = 60) -> str:
    """TIER A (dinh tuyen): 1 dong/file = duong dan, so dong, muc dich (docstring module/class dau), ten cong khai chinh."""
    n_lines = source.count(chr(10))
    purpose, names = "", []
    if filepath.suffix.lower() == ".py":
        try:
            tree = ast.parse(source)
            doc = ast.get_docstring(tree)
            classes = [n for n in tree.body if isinstance(n, ast.ClassDef)]
            if not doc and classes:
                doc = ast.get_docstring(classes[0])
            if doc:
                purpose = _short(doc.strip().splitlines()[0], purpose_chars)
            names = [c.name for c in classes]
            names += [n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and not n.name.startswith("_")]
            for c in classes:
                names += [m.name for m in c.body if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef)) and not m.name.startswith("_")]
        except Exception:
            pass
    if not names:
        names = [m.group(1) for m in re.finditer(r"^\s*(?:export\s+)?(?:class|function|func|def)\s+(\w+)", source, re.M)]
    seen, uniq = set(), []
    for x in names:
        if x not in seen:
            seen.add(x)
            uniq.append(x)
    joined = ",".join(uniq)
    if len(joined) > name_chars:
        joined = joined[:name_chars].rsplit(",", 1)[0] + ",+" + str(max(0, len(uniq) - joined[:name_chars].count(",") - 1))
    head = f"{rel} ({n_lines}d)"
    return f"{head} {purpose} | {joined}" if purpose else f"{head} | {joined}"


def signature_skeleton(source: str, filepath: Path, doc_chars: int = 60) -> str:
    """Skeleton giau thong tin cho Jev/AI: chu ky day du (IN/OUT), so dong, Signal Qt, truong dataclass, doc 1 dong.
    Ham/method private (_x) chi liet ke ten + dong de khong phinh. Fallback regex cho ngon ngu khac."""
    if filepath.suffix.lower() != ".py":
        return compact_skeleton(source, filepath, 600)
    try:
        tree = ast.parse(source)
    except Exception:
        return compact_skeleton(source, filepath, 600)
    out: list = []

    def doc_of(node) -> str:
        d = ast.get_docstring(node)
        return f" — {_short(d.strip().splitlines()[0], doc_chars)}" if d else ""

    def func_line(node, indent: str) -> str:
        kw = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
        return f"{indent}{_decos(node)}{kw} {node.name}{_sig(node)}  L{node.lineno}{doc_of(node)}"

    def members(body, indent: str):
        private = []
        for item in body:
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if item.name.startswith("_") and not item.name.startswith("__"):
                    private.append(f"{item.name} L{item.lineno}")
                elif item.name.startswith("__") and item.name != "__init__":
                    continue
                else:
                    out.append(func_line(item, indent))
            elif isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
                dflt = f" = {_short(ast.unparse(item.value), 30)}" if item.value is not None else ""
                out.append(f"{indent}{item.target.id}: {_short(ast.unparse(item.annotation), 40)}{dflt}")
            elif isinstance(item, ast.Assign) and isinstance(item.value, ast.Call) and ast.unparse(item.value.func).endswith("Signal"):
                for t in item.targets:
                    if isinstance(t, ast.Name):
                        out.append(f"{indent}signal {t.id} = {_short(ast.unparse(item.value), 60)}")
            elif isinstance(item, ast.ClassDef):
                class_lines(item, indent)
        if private:
            out.append(f"{indent}private: " + ", ".join(private))

    def class_lines(node, indent: str):
        bases = ", ".join(_short(ast.unparse(b), 30) for b in node.bases)
        out.append(f"{indent}class {node.name}({bases})  L{node.lineno}{doc_of(node)}" if bases else f"{indent}class {node.name}  L{node.lineno}{doc_of(node)}")
        members(node.body, indent + "  ")

    consts: list = []
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            class_lines(node, "")
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out.append(func_line(node, ""))
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            out.append(f"{node.target.id}: {_short(ast.unparse(node.annotation), 40)}")
        elif isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name) and node.targets[0].id.isupper():
            consts.append(f"{node.targets[0].id} L{node.lineno}")
    if consts:
        out.insert(0, "consts: " + ", ".join(consts))
    return chr(10).join(out)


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


def execute_step_2(project_dir: Path, files_pattern: str, out_dir: Path, selection_file: str = "", pick: str = "", quiet: bool = False, to_stdout: bool = False):
    """Tang C: ma nguon cua file/dai dong duoc chon.

    to_stdout=True: in thang ra man hinh, KHONG tao/ghi tep nao (khong dung _AI_Context_Export, khong dong vao
    duong dan cua nguoi dung) — dung khi AI chi can doc mot lan. Duong dan co dau tieng Viet/khoang trang deu qua
    pathlib nen giu nguyen.
    """
    print("\n" + "="*55)
    print_msg(" [STEP 2] TAO FULL CONTENT CONTEXT", "info")
    print("="*55)

    selection_text = ""
    if pick:  # AI/script goi truc tiep: --pick a.py,b.py (khong can the ===SELECTED_FILES===)
        selection_text = SELECTION_START + "\n" + "\n".join(x.strip() for x in pick.split(",") if x.strip()) + "\n" + SELECTION_END
    elif selection_file:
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

    blocks = [] if pick else [
        AI_STEP2_SYSTEM_HEADER.strip(),
        make_block("PROJECT_TREE", "text", "\n".join(build_tree(project_dir)))
    ]

    ranges: dict = {}
    if pick:
        clean = []
        for item in pick.split(","):
            m = re.match(r"^(.*?):(\d+)-(\d+)$", item.strip())
            if m:
                ranges[Path(m.group(1)).name] = (int(m.group(2)), int(m.group(3)))
                clean.append(m.group(1))
            elif item.strip():
                clean.append(item.strip())
        selection_text = SELECTION_START + chr(10) + chr(10).join(clean) + chr(10) + SELECTION_END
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
            label = str(rel)
            if f.name in ranges:
                a, b = ranges[f.name]
                content = chr(10).join(content.splitlines()[max(a, 1) - 1:b]) + chr(10)
                label = f"{rel} L{a}-{b}"
            blocks.append(make_block(label, lang, content))
            full_count += 1
        except Exception as e:
            print_msg(f"Loi doc file {rel}: {e}", "err")

    final_text = "\n".join(blocks)
    if to_stdout:
        # In thang ra man hinh: AI doc duoc ngay, khong phai mo lai tep (tiet kiem 1 lan doc = 1 lan token)
        print(final_text)
        print_msg(f"Hoan thanh Step 2: {full_count} files, ~{estimate_tokens(final_text):,} tokens (stdout, khong ghi tep)", "warn")
        return
    step2_file = out_dir / "Step2_Merged_Context.txt"
    step2_file.write_text(final_text, encoding="utf-8")

    print_msg(f"Hoan thanh Step 2: {full_count} files", "success")
    print_msg(f"Uoc luong Token: ~{estimate_tokens(final_text):,} tokens -> {step2_file}", "warn")
    if not quiet and not pick and not selection_file:
        open_folder(out_dir)

# ======================================================================
# MAIN ENTRY
# ======================================================================
def execute_jev(project_dir: Path, files_pattern: str, out_dir: Path, include: tuple = ()):
    """TIER A: ban do 1 dong/file da loc nhieu (de Jev/AI dinh tuyen)."""
    pattern = files_pattern if files_pattern != "*.*" else "*.py"
    files = collect_files_for_jev(project_dir, pattern, include)
    groups = {}
    for f in files:
        rel = f.relative_to(project_dir).as_posix()
        src = safe_read_text(f)
        entry = map_line(src, f, rel)
        if not entry:
            continue
        parts = rel.split("/")
        key = "/".join(parts[:2]) if len(parts) > 2 else (parts[0] if len(parts) > 1 else "root")
        groups.setdefault(key, []).append(entry)
    lines = []
    for key, items in sorted(groups.items()):
        lines.append(f"## {key} ({len(items)})")
        lines += items
    text = chr(10).join(lines) + chr(10)
    out = out_dir / "Jev_Context.txt"
    out.write_text(text, encoding="utf-8")
    print_msg(f"Jev MAP: {len(files)} file, {len(text):,} ky tu, ~{int(len(text) / 2.75):,} tokens (do thuc te ~2.75 ky tu/token) -> {out}", "success")
    return text


def execute_sig(project_dir: Path, pick: str, only: str = ""):
    """TIER B: chu ky day du (IN/OUT, dong, signal) CHI cho file duoc chon; in ra stdout de AI doc truc tiep.

    only: danh sach ten ham/class (cach nhau dau phay) -> chi in dong cua cac symbol do (kem dong consts/private),
    tranh tra tien cho ca file khi chi can 1-2 ham.
    """
    wanted = {x.strip() for x in (only or "").split(",") if x.strip()}
    paths = resolve_selected(project_dir, [x.strip() for x in pick.split(",") if x.strip()])
    for f in paths:
        src = safe_read_text(f)
        text = signature_skeleton(src, f)
        if wanted:
            kept, hit = [], 0
            for line in text.splitlines():
                s = line.strip()
                m = re.match(r"(?:async\s+)?(?:def|class)\s+([A-Za-z_]\w*)", s)
                if m:
                    if m.group(1) in wanted or any(w in m.group(1) for w in wanted):
                        kept.append(line)
                        hit += 1
                elif s.startswith(("consts:", "private:")):
                    kept.append(line)
            if not hit:
                print_msg(f"Khong co ham/class nao khop --only trong {f.name}; in ca file.", "warn")
                text = signature_skeleton(src, f)
            else:
                text = "\n".join(kept)
        print(f"### {f.relative_to(project_dir).as_posix()} ({src.count(chr(10))}d)")
        print(text)


HELP_EPILOG = """
TANG NGU CANH (mo dan A -> B -> C, chi xuong tang sau cho file that su can):
  A  tools/jev_router/ctx.py --jev [--include tools,docs]        Ban do 1 dong/file (~9k token)
  B  tools/jev_router/ctx.py --sig "a.py,b.py" [--only ham1,ham2]  Chu ky IN/OUT + so dong Lxxx, in ra man hinh
  C  tools/jev_router/ctx.py --step 2 --pick "a.py:100-220" [--stdout]  Ma nguon (--stdout = in thang, khong ghi tep)
CHE DO CU:
  tools/jev_router/ctx.py --step 1 [--files "*.py"]              Tree + skeleton day du (rat lon)
  tools/jev_router/ctx.py --step 2 [--selection-file reply.txt]  Full content theo phan hoi AI (dan vao terminal neu khong co file)
Khong tham so -> hien menu tuong tac.
"""


def _ask(prompt: str) -> str:
    try:
        return input(prompt).strip().strip('"')
    except (KeyboardInterrupt, EOFError):
        print()
        return ""


def interactive_menu(project_dir: Path, out_dir: Path, files_pattern: str) -> None:
    """Menu tuong tac: moi muc tuong ung 1 co dong lenh; sau khi chay in lai lenh tuong duong."""
    print("=" * 66)
    print("  CTX - NGU CANH TIET KIEM CHO JEV / AI")
    print(f"  Du an: {project_dir}")
    print("=" * 66)
    print("  TANG (mo dan A -> B -> C)                        Co tuong duong")
    print("  [A] Ban do 1 dong/file, ~9k token  <-- mac dinh   --jev [--include ..]")
    print("  [B] Chu ky IN/OUT + so dong Lxxx (in ra man hinh)  --sig \"a.py,b.py\"")
    print("  [C] Ma nguon cua file / dai dong                   --step 2 --pick \"a.py:100-220\"")
    print("  CHE DO CU")
    print("  [1] Step 1: Tree + Skeleton day du (rat lon)       --step 1")
    print("  [2] Step 2: Full content theo phan hoi AI          --step 2 [--selection-file f]")
    print("  [0] Thoat")
    print("=" * 66)
    choice = _ask("Chon (A/B/C/1/2/0, Enter = A): ").upper()
    exe = "python tools/jev_router/ctx.py"
    if choice in ("", "A"):
        inc = _ask("Thu muc cap 1 muon dua lai (vd tools,docs; Enter = khong): ")
        execute_jev(project_dir, files_pattern, out_dir, tuple(x for x in inc.split(",") if x.strip()))
        print_msg(f"Lenh tuong duong: {exe} --jev" + (f" --include {inc}" if inc else ""), "info")
    elif choice == "B":
        pick = _ask("Nhap file (cach nhau dau phay, vd src/audio/audio_engine.py,audio_station_bar.py): ")
        if not pick:
            print_msg("Chua nhap file nao.", "warn")
            return
        execute_sig(project_dir, pick)
        print_msg(f'Lenh tuong duong: {exe} --sig "{pick}"', "info")
    elif choice == "C":
        pick = _ask("Nhap file[:dong dau-dong cuoi] (vd src/ui/main_window.py:100-220,theme.py): ")
        if not pick:
            print_msg("Chua nhap file nao.", "warn")
            return
        execute_step_2(project_dir, files_pattern, out_dir, "", pick)
        print_msg(f'Lenh tuong duong: {exe} --step 2 --pick "{pick}"', "info")
    elif choice == "1":
        execute_step_1(project_dir, files_pattern, out_dir)
        print_msg(f"Lenh tuong duong: {exe} --step 1", "info")
    elif choice == "2":
        execute_step_2(project_dir, files_pattern, out_dir)
        print_msg(f"Lenh tuong duong: {exe} --step 2 [--selection-file f]", "info")
    else:
        print_msg("Da thoat chuong trinh.", "warn")


def main():
    parser = argparse.ArgumentParser(
        description="CTX - xuat ngu canh tiet kiem cho Jev/AI (3 tang A/B/C) + che do cu Step 1/2",
        epilog=HELP_EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("project_dir", nargs="?", default="", help="Duong dan thu muc project (mac dinh: goc du an, 2 cap tren ctx.py)")
    g = parser.add_argument_group("Tang A/B/C (khuyen dung)")
    g.add_argument("--jev", action="store_true", help="[A] Ban do 1 dong/file da loc nhieu (~9k token)")
    g.add_argument("--include", default="", help="[A] thu muc cap 1 cho phep quay lai, vd: tools,docs")
    g.add_argument("--sig", default="", help="[B] chu ky IN/OUT + so dong cua file chon (a.py,b.py), in ra stdout")
    g.add_argument("--only", default="", help="[B] chi in cac ham/class co ten nay (a,b) thay vi ca file")
    g.add_argument("--pick", default="", help="[C] (--step 2) file can lay ma nguon, cach nhau dau phay; them :100-220 de chi lay dai dong")
    g.add_argument("--stdout", action="store_true", help="[C] in ma nguon ra man hinh thay vi ghi _AI_Context_Export (khoi doc lai 2 lan)")
    o = parser.add_argument_group("Che do cu va tuy chon chung")
    o.add_argument("--step", type=int, choices=[1, 2, 3], help="1 = Tree+Skeleton day du; 2 = Full content; 3 = giong --jev")
    o.add_argument("--files", default="*.*", help="Glob pattern quet file (mac dinh: *.*; tang A mac dinh *.py)")
    o.add_argument("--selection-file", default="", help="(--step 2) file txt chua phan hoi cua AI")
    args = parser.parse_args()

    raw_dir = args.project_dir.strip('"') if args.project_dir else ""
    project_dir = Path(raw_dir).resolve() if raw_dir else Path(__file__).resolve().parents[2]  # ctx.py nằm ở tools/jev_router/ -> gốc dự án cách 2 cấps[2]

    if not project_dir.exists():
        print_msg(f"Thu muc khong ton tai: {project_dir}", "err")
        sys.exit(1)

    out_dir = project_dir / "_AI_Context_Export"
    out_dir.mkdir(exist_ok=True)

    if args.sig:
        execute_sig(project_dir, args.sig, args.only)
    elif args.jev or args.step == 3:
        execute_jev(project_dir, args.files, out_dir, tuple(x for x in args.include.split(",") if x))
    elif args.step == 1:
        execute_step_1(project_dir, args.files, out_dir)
    elif args.step == 2:
        execute_step_2(project_dir, args.files, out_dir, args.selection_file, args.pick, to_stdout=args.stdout)
    else:
        interactive_menu(project_dir, out_dir, args.files)


if __name__ == "__main__":
    main()
