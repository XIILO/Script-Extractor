# -*- coding: utf-8 -*-
"""
BULLETPROOF ATOMIC PATCH ENGINE (ENTERPRISE GRADE)
Tính năng:
- Smart Auto-Detection: Tự động nạp tools/legacy/patch.json hoặc patch.json nếu không truyền tham số
- 3-Tier Fallback Matching (Exact -> CRLF/LF Normalization -> Fuzzy Whitespace)
- Ambiguity Guard (Chống thay thế nhầm khi code trùng lặp)
- AST Syntax Validation (Kiểm tra cú pháp Python trước khi ghi đĩa)
- Manifest Schema Validation + JSON diagnostics
- SHA-256 Guard chống ghi đè file đã bị thay đổi sau preflight
- Hỗ trợ content_file, search_file và replace_file để tránh escape mã Python trong JSON
- Atomic Transaction & Auto Rollback (Toàn vẹn nguyên tử 100%)
- Explicit directory creation with rollback
"""
import os
import sys
import ast
import json
import hashlib
import shutil
import argparse
import tempfile
import re
from pathlib import Path
from datetime import datetime

SCRIPT_DIR = Path(__file__).resolve().parent

class PatchEngine:
    def __init__(self, manifest_path: Path, root_dir: Path | None = None, dry_run: bool = False):
        self.manifest_path = manifest_path.resolve()
        self.root_dir = (root_dir or self._infer_root()).resolve()
        self.dry_run = dry_run
        self.backup_dir = self.root_dir / ".patch_backups" / datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        self.modified_files = []
        self.created_files = []
        self.created_directories = []
        self.staged_writes = {}  # {Path: (action_type, new_content_str)}
        self.original_hashes = {}

    def _infer_root(self) -> Path:
        parent = self.manifest_path.parent
        if parent.name.lower() == "legacy" and parent.parent.name.lower() == "tools":
            return parent.parent.parent
        if parent.name.lower() == "tools":
            return parent.parent
        return parent

    def _resolve_target(self, rel_path: str) -> Path:
        if not isinstance(rel_path, str) or not rel_path.strip():
            raise ValueError("Action requires a non-empty 'path'.")
        target = (self.root_dir / rel_path).resolve()
        try:
            target.relative_to(self.root_dir)
        except ValueError as exc:
            raise ValueError(f"Path escapes project root: {rel_path}") from exc
        return target

    def _sha256(self, path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    def _remember_original(self, target: Path):
        if target.is_file() and target not in self.original_hashes:
            self.original_hashes[target] = self._sha256(target)

    def _ensure_parent_dirs(self, target: Path):
        missing = []
        current = target.parent
        while not current.exists():
            missing.append(current)
            current = current.parent
        target.parent.mkdir(parents=True, exist_ok=True)
        for directory in reversed(missing):
            if directory not in self.created_directories:
                self.created_directories.append(directory)

    def _validate_action(self, action: dict, index: int):
        if not isinstance(action, dict):
            raise ValueError(f"Action #{index} phải là object JSON.")
        action_type = action.get("action")
        rel_path = action.get("path")
        valid_actions = {"create", "replace_full", "patch_block", "delete", "create_dir", "mkdir"}
        if not isinstance(action_type, str) or action_type.lower() not in valid_actions:
            raise ValueError(f"Action #{index}: 'action' không hợp lệ.")
        if not isinstance(rel_path, str) or not rel_path.strip():
            raise ValueError(f"Action #{index}: 'path' phải là chuỗi không rỗng.")

        action_type = action_type.lower()
        if action_type in {"create", "replace_full"}:
            has_content = "content" in action
            has_content_file = "content_file" in action
            if has_content == has_content_file:
                raise ValueError(
                    f"Action #{index}: {action_type} cần đúng một trong 'content' hoặc 'content_file'."
                )
        elif action_type == "patch_block":
            if "search" not in action and "search_file" not in action:
                raise ValueError(f"Action #{index}: patch_block thiếu 'search' hoặc 'search_file'.")
            if "replace" not in action and "replace_file" not in action:
                raise ValueError(f"Action #{index}: patch_block thiếu 'replace' hoặc 'replace_file'.")
            if "search" in action and "search_file" in action:
                raise ValueError(f"Action #{index}: dùng 'search' hoặc 'search_file', không dùng cả hai.")
            if "replace" in action and "replace_file" in action:
                raise ValueError(f"Action #{index}: dùng 'replace' hoặc 'replace_file', không dùng cả hai.")

    def _read_text_reference(self, action: dict, inline_key: str, file_key: str) -> str:
        if file_key in action:
            source = self._resolve_target(action[file_key])
            if not source.is_file():
                raise FileNotFoundError(f"Không tìm thấy {file_key}: {action[file_key]}")
            return source.read_text(encoding="utf-8")
        value = action.get(inline_key)
        if not isinstance(value, str):
            raise ValueError(f"'{inline_key}' phải là chuỗi.")
        return value

    def _repair_inline_content_quotes(self, manifest_text: str) -> tuple[str, bool]:
        """Escape quote chưa hợp lệ trong các giá trị content inline của manifest."""
        content_key = re.compile(r'(?<!\\)"content"\s*:\s*"')
        repaired = []
        cursor = 0
        changed = False

        for match in content_key.finditer(manifest_text):
            if match.start() < cursor:
                continue
            repaired.append(manifest_text[cursor:match.end()])
            index = match.end()
            while index < len(manifest_text):
                char = manifest_text[index]
                if char == "\\":
                    repaired.append(char)
                    if index + 1 < len(manifest_text):
                        repaired.append(manifest_text[index + 1])
                        index += 2
                    else:
                        index += 1
                    continue

                if char == '"':
                    lookahead = index + 1
                    while lookahead < len(manifest_text) and manifest_text[lookahead] in " \t\r\n":
                        lookahead += 1
                    next_char = manifest_text[lookahead] if lookahead < len(manifest_text) else ""
                    if next_char in ",}]":
                        repaired.append(char)
                        index += 1
                        break
                    repaired.append('\\"')
                    changed = True
                    index += 1
                    continue

                repaired.append(char)
                index += 1
            cursor = index

        if cursor == 0:
            return manifest_text, False
        repaired.append(manifest_text[cursor:])
        return "".join(repaired), changed

    def load_manifest(self) -> list:
        if not self.manifest_path.exists():
            raise FileNotFoundError(f"Không tìm thấy file manifest: {self.manifest_path}")

        try:
            manifest_text = self.manifest_path.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ValueError(
                f"Manifest không phải UTF-8 hợp lệ: {self.manifest_path}"
            ) from exc

        try:
            data = json.loads(manifest_text)
        except json.JSONDecodeError as exc:
            repaired_manifest, repaired = self._repair_inline_content_quotes(manifest_text)
            if repaired:
                try:
                    data = json.loads(repaired_manifest)
                    print("  [AUTO-FIX] Escaped unquoted double quotes in inline manifest content.")
                except json.JSONDecodeError:
                    pass
                else:
                    if isinstance(data, list) and all(isinstance(item, dict) for item in data):
                        return data

            lines = manifest_text.splitlines()
            error_line = lines[exc.lineno - 1] if 0 < exc.lineno <= len(lines) else ""
            start = max(0, exc.colno - 61)
            end = min(len(error_line), exc.colno + 59)
            excerpt = error_line[start:end]
            caret = " " * (exc.colno - start - 1) + "^"
            if "Invalid \\escape" in exc.msg:
                hint = (
                    " Nếu đây là backslash trong mã Python (ví dụ \\w, \\s hoặc \\'), "
                    "hãy escape thành \\\\w, \\\\s hoặc \\\\' trong JSON; "
                    "hoặc dùng 'content_file' để đọc mã Python từ file riêng."
                )
            elif "Expecting ',' delimiter" in exc.msg:
                hint = (
                    " Có thể mã Python chứa dấu ngoặc kép chưa escape, ví dụ f\"{value}\". "
                    "Trong JSON phải viết f\\\"{value}\\\"; với mã dài, hãy dùng 'content_file'."
                )
            else:
                hint = ""
            raise ValueError(
                f"Manifest JSON không hợp lệ tại dòng {exc.lineno}, cột {exc.colno}: "
                f"{exc.msg}.{hint}\n{excerpt}\n{caret}"
            ) from exc

        if not isinstance(data, list) or not all(isinstance(item, dict) for item in data):
            raise ValueError("Manifest must be a JSON array of action objects.")
        return data

    def _read_action_content(self, action: dict, rel_path: str) -> str:
        """Đọc content inline hoặc mã nguồn thô từ content_file."""
        has_content = "content" in action
        content_file = action.get("content_file")

        if has_content and content_file:
            raise ValueError(
                f"Action '{rel_path}' không được dùng đồng thời 'content' và 'content_file'."
            )

        if content_file:
            source_path = self._resolve_target(content_file)
            if not source_path.is_file():
                raise FileNotFoundError(
                    f"Không tìm thấy content_file '{content_file}' cho '{rel_path}'."
                )
            try:
                return source_path.read_text(encoding="utf-8")
            except UnicodeDecodeError as exc:
                raise ValueError(
                    f"content_file không phải UTF-8 hợp lệ: {content_file}"
                ) from exc

        content = action.get("content", "")
        if not isinstance(content, str):
            raise ValueError(f"Content must be text: {rel_path}")
        return content

    def _normalize_line_endings(self, text: str) -> str:
        return text.replace("\r\n", "\n").replace("\r", "\n")

    def _is_already_applied(self, content: str, search_block: str, replace_block: str) -> bool:
        normalized_content = self._normalize_line_endings(content)
        normalized_search = self._normalize_line_endings(search_block)
        normalized_replace = self._normalize_line_endings(replace_block)
        return (
            normalized_search not in normalized_content
            and normalized_replace in normalized_content
            and normalized_content.count(normalized_replace) == 1
        )

    def _match_fuzzy_block(self, content: str, search_block: str, replace_block: str) -> str:
        """
        Thuật toán 3-Tier Matcher:
        Tier 1: Khớp chính xác 100%
        Tier 2: Chuẩn hóa ngắt dòng (CRLF -> LF)
        Tier 3: Chuẩn hóa khoảng trắng từng dòng (Fuzzy line-by-line)
        """
        # Tier 1: Exact Match
        if search_block in content:
            if content.count(search_block) > 1:
                raise ValueError("Ambiguity Alert: Đoạn code search xuất hiện NHIỀU HƠN 1 LẦN trong file! Cần thêm ngữ cảnh.")
            return content.replace(search_block, replace_block, 1)

        # Tier 2: CRLF Normalization
        norm_content = self._normalize_line_endings(content)
        norm_search = self._normalize_line_endings(search_block)
        norm_replace = self._normalize_line_endings(replace_block)

        if norm_search in norm_content:
            if norm_content.count(norm_search) > 1:
                raise ValueError("Ambiguity Alert: Đoạn code search xuất hiện NHIỀU HƠN 1 LẦN sau khi chuẩn hóa ngắt dòng!")
            return norm_content.replace(norm_search, norm_replace, 1)

        # Tier 3: Line-by-line Stripped Match
        c_lines = norm_content.splitlines(keepends=True)
        s_lines = [line.strip() for line in norm_search.splitlines()]
        while s_lines and not s_lines[0]:
            s_lines.pop(0)
        while s_lines and not s_lines[-1]:
            s_lines.pop()
        
        if not s_lines:
            raise ValueError("Đoạn search không chứa nội dung hợp lệ.")

        match_start = -1
        match_end = -1
        s_len = len(s_lines)

        for i in range(len(c_lines) - s_len + 1):
            window = [c_lines[i + j].strip() for j in range(s_len)]
            if window == s_lines:
                if match_start != -1:
                    raise ValueError("Ambiguity Alert (Fuzzy): Tìm thấy nhiều hơn 1 vị trí khớp thụt lề tương đối!")
                match_start = i
                match_end = i + s_len

        if match_start == -1:
            search_nonempty = [line for line in s_lines if line]
            content_nonempty = [
                (index, line.strip())
                for index, line in enumerate(c_lines)
                if line.strip()
            ]
            for offset in range(len(content_nonempty) - len(search_nonempty) + 1):
                window = [line for _, line in content_nonempty[offset:offset + len(search_nonempty)]]
                if window == search_nonempty:
                    if match_start != -1:
                        raise ValueError("Ambiguity Alert (Fuzzy): Tìm thấy nhiều hơn 1 vị trí khớp khi bỏ qua dòng trống!")
                    match_start = content_nonempty[offset][0]
                    match_end = content_nonempty[offset + len(search_nonempty) - 1][0] + 1

        if match_start != -1:
            base_indent = c_lines[match_start][:len(c_lines[match_start]) - len(c_lines[match_start].lstrip())]
            rep_lines = norm_replace.splitlines(keepends=True)
            adjusted_replace = []
            for r_idx, r_line in enumerate(rep_lines):
                if r_line.strip():
                    adjusted_replace.append(base_indent + r_line.lstrip() if r_idx > 0 and not r_line.startswith(base_indent) else r_line)
                else:
                    adjusted_replace.append(r_line)

            prefix = "".join(c_lines[:match_start])
            suffix = "".join(c_lines[match_end:])
            return prefix + "".join(adjusted_replace) + suffix

        # Tier 3.5: Function / Method Anchor Matcher
        first_search_line = s_lines[0]
        func_match = re.match(r'^(def|class)\s+([a-zA-Z0-9_]+)\b', first_search_line)
        if func_match:
            keyword, symbol_name = func_match.groups()
            pattern = re.compile(rf'^[ \t]*{keyword}\s+{symbol_name}\b', re.MULTILINE)
            matches = list(pattern.finditer(norm_content))
            if len(matches) == 1:
                match_start = matches[0].start()
                line_start = norm_content.rfind('\n', 0, match_start) + 1
                base_indent = norm_content[line_start:match_start]
                base_indent_len = len(base_indent)

                lines_after = norm_content[line_start:].splitlines(keepends=True)
                func_end_line_idx = len(lines_after)
                for line_index in range(1, len(lines_after)):
                    line_str = lines_after[line_index]
                    if not line_str.strip():
                        continue
                    current_indent_len = len(line_str) - len(line_str.lstrip())
                    if current_indent_len <= base_indent_len:
                        func_end_line_idx = line_index
                        break

                matched_func_text = "".join(lines_after[:func_end_line_idx])
                prefix = norm_content[:line_start]
                suffix = norm_content[line_start + len(matched_func_text):]

                rep_lines = norm_replace.splitlines(keepends=True)
                adjusted_replace = []
                for r_line in rep_lines:
                    if r_line.strip():
                        adjusted_replace.append(base_indent + r_line.lstrip() if not r_line.startswith(base_indent) else r_line)
                    else:
                        adjusted_replace.append(r_line)

                return prefix + "".join(adjusted_replace).rstrip() + "\n\n" + suffix.lstrip("\n")

        # Tier 4: SequenceMatcher diagnostic output
        import difflib
        matcher = difflib.SequenceMatcher(None, [line.strip() for line in c_lines], s_lines)
        match = matcher.find_longest_match(0, len(c_lines), 0, len(s_lines))
        hint_msg = "Không tìm thấy đoạn code cần thay thế trong file."
        if match.size > 2:
            best_line = match.a + 1
            hint_msg += f"\n  -> [DIAGNOSTIC] Đoạn gần giống nhất tại dòng {best_line} (khớp {match.size}/{len(s_lines)} dòng)."
        raise ValueError(hint_msg)

    def validate_syntax(self, file_path: Path, code_content: str):
        """Chốt chặn an toàn: Kiểm tra cú pháp Python và định dạng JSON trước khi ghi đĩa."""
        ext = file_path.suffix.lower()
        if ext == ".py":
            try:
                tree = ast.parse(code_content, filename=str(file_path))
                # AST Semantic Guard: Chặn lỗi viết nhầm boolean JSON (true/false/null) trong Python
                for node in ast.walk(tree):
                    if isinstance(node, ast.Name) and node.id in ("true", "false", "null"):
                        raise SyntaxError(
                            f"Phát hiện lỗi định danh JSON trong mã Python tại dòng {node.lineno}: "
                            f"'{node.id}' chưa được định nghĩa. Vui lòng dùng '{node.id.capitalize() if node.id != 'null' else 'None'}'."
                        )
            except SyntaxError as exc:
                raise SyntaxError(
                    f"Lỗi cú pháp Python trong '{file_path.name}' tại dòng {exc.lineno}: {exc.msg}"
                ) from exc
        elif ext == ".json":
            try:
                json.loads(code_content)
            except json.JSONDecodeError as exc:
                raise ValueError(
                    f"Nội dung tệp JSON '{file_path.name}' không hợp lệ tại dòng {exc.lineno}: {exc.msg}"
                ) from exc

    def _repair_embedded_string_newlines(self, code_content: str) -> str:
        """Escape newline thật bên trong string Python không dùng triple-quote.

        Inline JSON content chuyển chuỗi ``\\n`` thành newline thật trước khi
        engine nhận mã Python. Python không cho phép newline trong string đơn/double
        quote, nhưng ý định của manifest thường là giữ newline trong giá trị chuỗi.
        Chỉ sửa newline khi đang ở trong string và không đụng tới comment hoặc
        triple-quoted string.
        """
        repaired = []
        quote = None
        triple = False
        escaped = False
        in_comment = False
        index = 0

        while index < len(code_content):
            char = code_content[index]

            if in_comment:
                repaired.append(char)
                if char in "\r\n":
                    in_comment = False
                index += 1
                continue

            if quote is None:
                if char == "#":
                    in_comment = True
                    repaired.append(char)
                    index += 1
                    continue
                if char in "'\"":
                    if code_content[index:index + 3] == char * 3:
                        quote = char
                        triple = True
                        repaired.append(char * 3)
                        index += 3
                        continue
                    quote = char
                    triple = False
                    escaped = False
                repaired.append(char)
                index += 1
                continue

            if triple:
                if code_content[index:index + 3] == quote * 3 and not escaped:
                    repaired.append(quote * 3)
                    index += 3
                    quote = None
                    triple = False
                    continue
                repaired.append(char)
                escaped = char == "\\" and not escaped
                if char != "\\":
                    escaped = False
                index += 1
                continue

            if char in "\r\n":
                if not escaped:
                    repaired.append("\\n")
                    if char == "\r" and index + 1 < len(code_content) and code_content[index + 1] == "\n":
                        index += 1
                else:
                    repaired.append(char)
                escaped = False
                index += 1
                continue

            repaired.append(char)
            if char == quote and not escaped:
                quote = None
            escaped = char == "\\" and not escaped
            if char != "\\":
                escaped = False
            index += 1

        return "".join(repaired)

    def _validate_python_content(self, file_path: Path, code_content: str) -> str:
        """Validate Python and repair only the known inline-string newline failure."""
        try:
            self.validate_syntax(file_path, code_content)
            return code_content
        except SyntaxError as original_error:
            repaired_content = self._repair_embedded_string_newlines(code_content)
            if repaired_content == code_content:
                raise original_error
            try:
                self.validate_syntax(file_path, repaired_content)
            except SyntaxError:
                raise original_error
            print(f"  [AUTO-FIX] Escaped embedded string newline(s) in '{file_path.relative_to(self.root_dir)}'.")
            return repaired_content

    def preflight_and_stage(self, actions: list) -> bool:
        """Kiểm tra toàn diện trong RAM trước khi đụng vào ổ cứng"""
        print(f"[Preflight] Reading manifest: {self.manifest_path.name}")
        for idx, act in enumerate(actions):
            try:
                self._validate_action(act, idx + 1)
            except ValueError as exc:
                print(f"  [FAIL] {exc}")
                return False
            action_type = act.get("action", "").lower()
            rel_path = act.get("path", "")
            try:
                target = self._resolve_target(rel_path)
            except ValueError as exc:
                print(f"  [FAIL] Action #{idx + 1}: {exc}")
                return False

            if action_type in ["replace_full", "delete", "patch_block"]:
                if not target.is_file():
                    print(f"  [FAIL] Target must be an existing file for {action_type}: {rel_path}")
                    return False
                self._remember_original(target)
            if action_type in ["create_dir", "mkdir"]:
                if target.exists() and not target.is_dir():
                    print(f"  [FAIL] A file already exists at directory path: {rel_path}")
                    return False
                self.staged_writes[target] = ("create_dir", None)
                continue
            if action_type == "create" and target.exists():
                print(f"  [FAIL] Target already exists for create: {rel_path}")
                return False

            if action_type in ["create", "replace_full"]:
                try:
                    new_code = self._read_action_content(act, rel_path)
                    new_code = self._validate_python_content(target, new_code)
                except (FileNotFoundError, ValueError, SyntaxError) as e:
                    print(f"  [FAIL] Invalid syntax in '{rel_path}': {e}")
                    return False
                self.staged_writes[target] = (action_type, new_code)

            elif action_type == "patch_block":
                if target in self.staged_writes:
                    original_content = self.staged_writes[target][1]
                    if original_content is None:
                        print(f"  [FAIL] Cannot patch a file staged for deletion: {rel_path}")
                        return False
                else:
                    original_content = target.read_text(encoding="utf-8")

                try:
                    search_block = self._read_text_reference(act, "search", "search_file")
                    replace_block = self._read_text_reference(act, "replace", "replace_file")
                    if self._is_already_applied(original_content, search_block, replace_block):
                        print(f"  [SKIP] Already applied: {rel_path}")
                        continue
                    patched_code = self._match_fuzzy_block(original_content, search_block, replace_block)
                    patched_code = self._validate_python_content(target, patched_code)
                    self.staged_writes[target] = ("patch_block", patched_code)
                except (FileNotFoundError, OSError, ValueError, SyntaxError) as e:
                    print(f"  [FAIL] Patch failed for '{rel_path}': {e}")
                    return False

            elif action_type == "delete":
                self.staged_writes[target] = ("delete", None)

            else:
                print(f"  [FAIL] Unknown action: '{action_type}' at {rel_path}")
                return False

        print(f"[Preflight] Validated {len(actions)} action(s).")
        return True

    def backup_file(self, target_path: Path):
        if target_path.exists() and target_path not in self.modified_files:
            rel_path = target_path.relative_to(self.root_dir)
            backup_target = self.backup_dir / rel_path
            backup_target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target_path, backup_target)
            self.modified_files.append(target_path)

    def rollback(self):
        print("[Rollback] Restoring previous state.")
        for target_path in reversed(self.created_files):
            if target_path.exists():
                target_path.unlink()
        for target_path in reversed(self.created_directories):
            if target_path.is_dir() and not any(target_path.iterdir()):
                target_path.rmdir()
        for target_path in self.modified_files:
            rel_path = target_path.relative_to(self.root_dir)
            backup_target = self.backup_dir / rel_path
            if backup_target.exists():
                shutil.copy2(backup_target, target_path)
                print(f"  Restored: {rel_path}")

    def _atomic_write(self, target_path: Path, payload: str):
        self._ensure_parent_dirs(target_path)
        descriptor, temp_name = tempfile.mkstemp(
            prefix=f".{target_path.name}.", suffix=".tmp", dir=str(target_path.parent)
        )
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8", newline="") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_name, target_path)
        finally:
            if os.path.exists(temp_name):
                os.unlink(temp_name)

    def commit(self):
        """Phase 2: Ghi dữ liệu đồng loạt vào ổ cứng"""
        if self.dry_run:
            print("[Dry-run] Validation completed. No files changed.")
            return

        print("[Commit] Applying staged changes.")
        try:
            for target_path, (act_type, payload) in self.staged_writes.items():
                expected_hash = self.original_hashes.get(target_path)
                if expected_hash and self._sha256(target_path) != expected_hash:
                    raise RuntimeError(
                        f"Target changed after preflight; patch aborted: "
                        f"{target_path.relative_to(self.root_dir)}"
                    )
                existed = target_path.exists()
                self.backup_file(target_path)
                self._ensure_parent_dirs(target_path)

                if act_type in ["create", "replace_full", "patch_block"]:
                    self._atomic_write(target_path, payload or "")
                    if not existed:
                        self.created_files.append(target_path)
                    print(f"[{act_type}] {target_path.relative_to(self.root_dir)}")

                elif act_type == "create_dir":
                    if not existed:
                        target_path.mkdir(parents=True, exist_ok=False)
                        if target_path not in self.created_directories:
                            self.created_directories.append(target_path)
                    print(f"[create_dir] {target_path.relative_to(self.root_dir)}")

                elif act_type == "delete":
                    if target_path.exists():
                        target_path.unlink()
                        print(f"[delete] {target_path.relative_to(self.root_dir)}")

            print(f"[Done] Backup: {self.backup_dir.relative_to(self.root_dir)}")
        except Exception as e:
            print(f"[Commit] Failed: {e}")
            self.rollback()
            raise

    def run(self):
        try:
            actions = self.load_manifest()
            if not self.preflight_and_stage(actions):
                print("\nHủy bỏ quá trình vá mã nguồn. Ổ cứng chưa bị chạm vào.")
                sys.exit(1)
            self.commit()
        except Exception as e:
            print(f"\nLỖI HỆ THỐNG: {e}")
            sys.exit(1)

def resolve_manifest_path(input_path: str | None) -> Path:
    """Tự động tìm kiếm vị trí manifest phù hợp nhất"""
    if input_path:
        p = Path(input_path)
        if p.is_file():
            return p.resolve()
        alt_p = SCRIPT_DIR.parent / input_path
        if alt_p.is_file():
            return alt_p.resolve()
        return p.resolve()
    
    # Fallback tự động: 1. tools/legacy/patch.json -> 2. patch.json (gốc)
    script_dir_patch = SCRIPT_DIR / "patch.json"
    root_dir_patch = SCRIPT_DIR.parent / "patch.json"
    if script_dir_patch.is_file():
        return script_dir_patch
    if root_dir_patch.is_file():
        return root_dir_patch

    return script_dir_patch

def main():
    parser = argparse.ArgumentParser(description="Bulletproof Atomic Patch Engine")
    parser.add_argument("manifest", nargs="?", default=None, help="Đường dẫn patch.json (Mặc định: tools/legacy/patch.json hoặc ./patch.json)")
    parser.add_argument("--root", type=Path, default=None, help="Thư mục gốc dự án (mặc định: suy ra từ manifest)")
    parser.add_argument("--dry-run", action="store_true", help="Chạy giả lập kiểm tra tính hợp lệ mà không ghi file")
    args = parser.parse_args()

    target_manifest = resolve_manifest_path(args.manifest)
    if not target_manifest.exists():
        print(f"Không tìm thấy file patch manifest tại: {target_manifest}")
        print("Vui lòng tạo 'patch.json' tại thư mục 'tools/' hoặc thư mục gốc của dự án.")
        sys.exit(1)

    engine = PatchEngine(target_manifest, root_dir=args.root, dry_run=args.dry_run)
    engine.run()

if __name__ == "__main__":
    main()
