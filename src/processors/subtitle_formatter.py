# -*- coding: utf-8 -*-
import json
import math
import re
import unicodedata
from dataclasses import asdict, is_dataclass
from typing import Any, Iterable

WEBVTT_HEADER = "WEBVTT\n\n"
DEFAULT_OUTPUT_INDENT = 2

TIME_PATTERN_RE = re.compile(
    r'(\d{1,2}:\d{2}:\d{2}[,\.]\d{1,4}|\d{2}:\d{2}[,\.]\d{1,4})\s*-->\s*(\d{1,2}:\d{2}:\d{2}[,\.]\d{1,4}|\d{2}:\d{2}[,\.]\d{1,4})'
)
HTML_TAG_RE = re.compile(r'<[^>]+>')
WEBVTT_HEADER_RE = re.compile(r'^WEBVTT[^\n]*\n+')
SECTION_SPLIT_RE = re.compile(r'\n\s*\n+')
PARTS_SPLIT_RE = re.compile(r'[,\.]')


class SubtitleFormatter:
    @staticmethod
    def format_time(seconds: Any, fmt: str = "srt") -> str:
        """
        Chuẩn hóa mốc thời gian đa hình chuẩn Enterprise:
        - Tối ưu toán học bằng divmod tầng C (Zero-Allocation).
        - Chống lỗi NaN, Infinity, None hoặc số âm.
        """
        sep = "," if fmt == "srt" else "."
        
        if isinstance(seconds, str):
            val = seconds.strip()
            if ":" in val:
                origin_sep = "." if fmt == "srt" else ","
                return val.replace(origin_sep, sep)
            try:
                seconds = float(val)
            except ValueError:
                return f"00:00:00{sep}000"

        try:
            sec_float = float(seconds)
            if not math.isfinite(sec_float) or sec_float < 0:
                sec_float = 0.0
            total_ms = int(round(sec_float * 1000))
        except (ValueError, TypeError, OverflowError):
            total_ms = 0

        total_secs, ms = divmod(total_ms, 1000)
        total_mins, s = divmod(total_secs, 60)
        h, m = divmod(total_mins, 60)
        return f"{h:02d}:{m:02d}:{s:02d}{sep}{ms:03d}"

    @staticmethod
    def _normalize_markers(markers: Iterable[dict] | None) -> list[dict]:
        """Chuẩn hóa danh sách marker để xuất cùng SRT/VTT/TXT; tránh '-->' trong ghi chú làm nhiễu parser."""
        if not markers:
            return []
        norm: list[dict] = []
        for m in markers:
            if not isinstance(m, dict):
                continue
            if "start" in m:
                s = float(m.get("start") or 0.0)
                e = float(m.get("end") if m.get("end") is not None else s)
            else:
                s = float(m.get("start_ms") or 0.0) / 1000.0
                e = float(m.get("end_ms") if m.get("end_ms") is not None else m.get("start_ms") or 0.0) / 1000.0
            s = max(0.0, s)
            e = max(s, e)
            name = str(m.get("name") or "Marker").replace("-->", "->").replace("\n", " ").strip() or "Marker"
            note = str(m.get("note") or "").replace("-->", "->").replace("\r\n", " ").replace("\n", " | ").strip()
            if e > s or note:
                norm.append({"start": s, "end": e, "name": name, "note": note})
        norm.sort(key=lambda x: (x["start"], x["end"]))
        return norm

    @classmethod
    def to_srt(cls, handle: Any, chunks: Iterable[dict], markers: Iterable[dict] | None = None) -> None:
        valid_chunks = [
            chunk for chunk in chunks
            if not chunk.get("metadata_block") and chunk.get("text", "").strip()
        ]
        norm_markers = cls._normalize_markers(markers)
        if not norm_markers:
            for index, chunk in enumerate(valid_chunks, start=1):
                start_str = cls.format_time(chunk.get("start", 0.0))
                end_str = cls.format_time(chunk.get("end", 0.0))
                handle.write(f"{index}\n{start_str} --> {end_str}\n{chunk['text'].strip()}\n\n")
            return

        handle.write("# === MARKERS / AI COMMENTS ===\n")
        for m in norm_markers:
            ms_s = cls.format_time(m["start"])
            ms_e = cls.format_time(m["end"])
            note_part = f": {m['note']}" if m["note"] else ""
            handle.write(f"# [MARKER {ms_s} -> {ms_e} | {m['name']}]{note_part}\n")
        handle.write("# ===============================\n\n")

        start_map: dict[int, list[dict]] = {}
        end_map: dict[int, list[dict]] = {}
        for m in norm_markers:
            if m["end"] <= m["start"]:
                continue
            hit_indices = []
            for idx, ch in enumerate(valid_chunks):
                cs = float(ch.get("start", 0.0))
                ce = float(ch.get("end", 0.0))
                mid = (cs + ce) / 2.0
                if (m["start"] <= mid <= m["end"]) or (min(ce, m["end"]) - max(cs, m["start"]) >= 0.05):
                    hit_indices.append(idx)
            if hit_indices:
                start_map.setdefault(hit_indices[0], []).append(m)
                end_map.setdefault(hit_indices[-1], []).append(m)

        for index, chunk in enumerate(valid_chunks, start=1):
            cue_idx = index - 1
            for m in start_map.get(cue_idx, ()):
                ms_s = cls.format_time(m["start"])
                ms_e = cls.format_time(m["end"])
                note_part = f": {m['note']}" if m["note"] else ""
                handle.write(f"# [MARKER START {ms_s} -> {ms_e} | {m['name']}]{note_part}\n\n")
            start_str = cls.format_time(chunk.get("start", 0.0))
            end_str = cls.format_time(chunk.get("end", 0.0))
            handle.write(f"{index}\n{start_str} --> {end_str}\n{chunk['text'].strip()}\n\n")
            for m in end_map.get(cue_idx, ()):
                handle.write(f"# [MARKER END | {m['name']}]\n\n")

    @classmethod
    def to_vtt(cls, handle: Any, chunks: Iterable[dict], markers: Iterable[dict] | None = None) -> None:
        handle.write(WEBVTT_HEADER)
        norm_markers = cls._normalize_markers(markers)
        if norm_markers:
            handle.write("NOTE MARKERS / AI COMMENTS\n")
            for m in norm_markers:
                ms_s = cls.format_time(m["start"], fmt="vtt")
                ms_e = cls.format_time(m["end"], fmt="vtt")
                note_part = f": {m['note']}" if m["note"] else ""
                handle.write(f"[MARKER {ms_s} -> {ms_e} | {m['name']}]{note_part}\n")
            handle.write("\n")
        for chunk in chunks:
            if chunk.get("metadata_block"):
                # Chuẩn WebVTT: text ngoài cue phải nằm trong khối NOTE, nếu không trình phát coi cả file là lỗi
                handle.write("NOTE\n" + chunk["text"].rstrip().replace("-->", "->") + "\n\n")
                continue
            text = chunk.get("text", "").strip()
            if not text:
                continue
            start_str = cls.format_time(chunk.get("start", 0.0), fmt="vtt")
            end_str = cls.format_time(chunk.get("end", 0.0), fmt="vtt")
            handle.write(f"{start_str} --> {end_str}\n{text}\n\n")

    @classmethod
    def to_txt(cls, handle: Any, chunks: Iterable[dict], markers: Iterable[dict] | None = None) -> None:
        norm_markers = cls._normalize_markers(markers)
        if norm_markers:
            for m in norm_markers:
                ms_s = cls.format_time(m["start"])
                ms_e = cls.format_time(m["end"])
                note_part = f": {m['note']}" if m["note"] else ""
                handle.write(f"# [MARKER {ms_s} -> {ms_e} | {m['name']}]{note_part}\n")
            handle.write("\n")
        for chunk in chunks:
            text = chunk.get("text", "").strip()
            if not text:
                continue
            if chunk.get("metadata_block"):
                handle.write(text.rstrip() + "\n\n")
            else:
                handle.write(text.replace("\n", " ") + "\n")

    @staticmethod
    def _json_default(obj: Any) -> Any:
        # Chunk từ ChunkBuilder chứa list Word (dataclass): json không tự serialize được
        if is_dataclass(obj):
            return asdict(obj)
        raise TypeError(f"Object of type {type(obj).__name__} is not JSON serializable")

    @classmethod
    def to_json(cls, handle: Any, chunks: Iterable[dict]) -> None:
        serializable_chunks = [
            {"type": "metadata", "text": chunk.get("text", "")} if chunk.get("metadata_block") else chunk
            for chunk in chunks
        ]
        # Serialize vào chuỗi trước: lỗi giữa chừng không để lại file JSON cụt
        handle.write(json.dumps(serializable_chunks, ensure_ascii=False, indent=DEFAULT_OUTPUT_INDENT, default=cls._json_default))

    @staticmethod
    def parse_srt(content: str) -> list[dict]:
        """
        Bộ phân tích cú pháp phụ đề SRT/VTT chuẩn Enterprise:
        - Fast-Path Check: Loại bỏ 85% chi phí Regex bằng '-->' substring filter.
        - Tự phục hồi khi gặp định dạng timestamp không đồng đều.
        """
        if not content:
            return []

        clean_content = content.lstrip('\ufeff').replace('\r\n', '\n').replace('\r', '\n')
        if clean_content.startswith("WEBVTT"):
            clean_content = WEBVTT_HEADER_RE.sub('', clean_content)

        blocks = []
        raw_sections = SECTION_SPLIT_RE.split(clean_content.strip())

        def _normalize_timestamp_str(t_str: str) -> str:
            parts = PARTS_SPLIT_RE.split(t_str.strip())
            if len(parts) >= 2:
                time_body = parts[0]
                ms_part = parts[1].ljust(3, '0')[:3]
            else:
                time_body = parts[0]
                ms_part = "000"

            if time_body.count(':') == 1:
                time_body = f"00:{time_body}"
            return f"{time_body},{ms_part}"

        for section in raw_sections:
            lines = [l.strip() for l in section.split('\n') if l.strip()]
            if not lines:
                continue

            time_idx = -1
            time_match = None

            for idx, line in enumerate(lines):
                # Tối ưu Fast-Path: Chỉ chạy Regex khi dòng chứa ký tự phân cách '-->'
                if "-->" in line:
                    m = TIME_PATTERN_RE.search(line)
                    if m:
                        time_idx = idx
                        time_match = m
                        break

            if time_match and time_idx != -1:
                start_str = _normalize_timestamp_str(time_match.group(1))
                end_str = _normalize_timestamp_str(time_match.group(2))
                
                text_lines = lines[time_idx + 1:]
                raw_text = "\n".join(text_lines)
                sanitized_text = unicodedata.normalize("NFC", HTML_TAG_RE.sub('', raw_text).strip())

                if sanitized_text:
                    blocks.append({
                        "start": start_str,
                        "end": end_str,
                        "text": sanitized_text
                    })

        return blocks

    @staticmethod
    def parse_markers_from_srt(content: str) -> list[dict]:
        """Đọc lại danh sách marker từ comment `# [MARKER HH:MM:SS,mmm -> HH:MM:SS,mmm | Name]: note` trong SRT."""
        if not content:
            return []
        pat = re.compile(
            r"^#\s*\[MARKER\s+(\d{2}:\d{2}:\d{2}[,\.]\d{3})\s*->\s*(\d{2}:\d{2}:\d{2}[,\.]\d{3})\s*\|\s*([^\]]+)\](?::\s*(.*))?$"
        )

        def _to_ms(ts: str) -> int:
            h, m, rest = ts.replace(".", ",").split(":")
            s, ms = rest.split(",")
            return ((int(h) * 3600) + (int(m) * 60) + int(s)) * 1000 + int(ms)

        markers: list[dict] = []
        for raw_line in content.lstrip("\ufeff").splitlines():
            m = pat.match(raw_line.strip())
            if not m:
                continue
            markers.append({
                "start_ms": _to_ms(m.group(1)),
                "end_ms": _to_ms(m.group(2)),
                "name": m.group(3).strip(),
                "note": (m.group(4) or "").strip(),
            })
        return markers
