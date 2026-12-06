# -*- coding: utf-8 -*-
import os
import re
from typing import Tuple, List, Optional
from src.core.types import SubtitleBlock
from src.processors.subtitle_formatter import SubtitleFormatter
from src.audio.media_io import get_accurate_audio_duration_ms
from src.core.utils import clean_unicode_path
from src.core.logger import logger


class AssetService:
    """
    Domain Service chuyên biệt xử lý dữ liệu File Metadata, Sắp xếp số tự nhiên,
    và Tiền xử lý Phụ đề cho Hàng đợi âm thanh.
    """

    @staticmethod
    def format_bytes(size_bytes: int) -> str:
        if size_bytes <= 0:
            return "0 B"
        import math
        units = ["B", "KB", "MB", "GB", "TB"]
        i = min(int(math.floor(math.log(size_bytes, 1024))), len(units) - 1)
        p = math.pow(1024, i)
        s = round(size_bytes / p, 1)
        return f"{s} {units[i]}"

    @staticmethod
    def format_duration(duration_ms: int) -> str:
        if duration_ms <= 0:
            return "00:00"
        tot_sec = int(round(duration_ms / 1000.0))
        hrs = tot_sec // 3600
        mins = (tot_sec % 3600) // 60
        secs = tot_sec % 60
        if hrs > 0:
            return f"{hrs:02d}:{mins:02d}:{secs:02d}"
        return f"{mins:02d}:{secs:02d}"

    @staticmethod
    def get_media_inspector_info(file_path: str) -> dict:
        norm_p = os.path.normpath(file_path)
        is_online = os.path.exists(norm_p)
        ext = os.path.splitext(norm_p)[1].lower()
        video_exts = {'.mp4', '.mkv', '.mov', '.avi', '.webm', '.flv', '.wmv'}
        media_type = "VIDEO" if ext in video_exts else "AUDIO"
        size_bytes = 0
        size_str = "0 B"
        duration_ms = 0
        duration_str = "--:--"
        if is_online:
            try:
                size_bytes = os.path.getsize(norm_p)
                size_str = AssetService.format_bytes(size_bytes)
            except OSError:
                pass
            try:
                duration_ms = get_accurate_audio_duration_ms(norm_p)
                duration_str = AssetService.format_duration(duration_ms)
            except Exception:
                pass
        return {
            "is_online": is_online,
            "media_type": media_type,
            "format": ext.lstrip('.').upper() or "UNKNOWN",
            "size_bytes": size_bytes,
            "size_str": size_str,
            "duration_ms": duration_ms,
            "duration_str": duration_str
        }

    @staticmethod
    def relink_missing_files(missing_paths: List[str], search_dir: str) -> dict[str, str]:
        if not missing_paths or not os.path.isdir(search_dir):
            return {}
        needed = {os.path.basename(p).lower(): p for p in missing_paths}
        found_mapping = {}
        for root, _, files in os.walk(search_dir):
            for f in files:
                f_lower = f.lower()
                if f_lower in needed:
                    old_path = needed[f_lower]
                    candidate = os.path.join(root, f)
                    if os.path.isfile(candidate):
                        found_mapping[old_path] = candidate
                        del needed[f_lower]
                        if not needed:
                            return found_mapping
        return found_mapping

    # Logic n\u1eb1m \u1edf core.utils \u0111\u1ec3 t\u1ea7ng audio d\u00f9ng \u0111\u01b0\u1ee3c m\u00e0 kh\u00f4ng ph\u1ee5 thu\u1ed9c ng\u01b0\u1ee3c l\u00ean services
    clean_unicode_path = staticmethod(clean_unicode_path)

    @staticmethod
    def natural_sort_key(text: str) -> list:
        parts = re.split(r'(\d+)', text)
        return [(0, int(c)) if c.isdigit() else (1, c.lower()) for c in parts if c]

    @staticmethod
    def get_file_metadata(file_path: str, insert_order: int = 0) -> dict:
        target_p = file_path if (file_path and os.path.exists(file_path)) else AssetService.clean_unicode_path(file_path)
        try:
            stat = os.stat(target_p)
            return {
                "mtime": stat.st_mtime,
                "ctime": stat.st_ctime if stat.st_ctime > 0 else stat.st_mtime,
                "size": stat.st_size,
                "insert_order": insert_order
            }
        except OSError:
            return {
                "mtime": 0.0,
                "ctime": 0.0,
                "size": 0,
                "insert_order": insert_order
            }

    @classmethod
    def get_sort_value(cls, text: str, meta: dict, mode: str):
        if mode in ("Tên A → Z", "Tên Z → A"):
            return cls.natural_sort_key(text)
        elif mode in ("Sửa đổi: Mới nhất", "Sửa đổi: Cũ nhất"):
            return meta.get("mtime", 0.0)
        elif mode in ("Dung lượng: Lớn → Nhỏ", "Dung lượng: Nhỏ → Lớn"):
            return meta.get("size", meta.get("size_bytes", 0))
        elif mode == "Thứ tự nạp gốc":
            return meta.get("insert_order", 0)
        return text.lower()

    @staticmethod
    def clip_windows(audio_paths: List[str]) -> List[Tuple[str, int, int, float]]:
        """
        (đường dẫn, mốc bắt đầu ms, thời lượng TRÊN TIMELINE ms, tốc độ) của từng clip, theo thứ tự truyền vào.
        Timeline đang mở chứa đủ các clip này thì lấy vị trí/tốc độ người dùng đặt (phi tuyến); không thì nối đuôi
        theo thứ tự truyền vào, tốc độ 1x như trước.
        Quy đổi: giờ timeline = start + giờ trong clip / speed.
        """
        from src.core.sequence import active_sequence, media_key
        seq = active_sequence()
        layout = seq.media_layout() if seq else {}
        use_seq = bool(audio_paths) and all(media_key(p) in layout for p in audio_paths)
        windows, cursor = [], 0
        for p in audio_paths:
            start, speed = layout[media_key(p)] if use_seq else (cursor, 1.0)
            dur = int(round(max(0, get_accurate_audio_duration_ms(p)) / speed))
            windows.append((p, start, dur, speed))
            cursor += dur
        return windows

    @staticmethod
    def is_identity_window(window: Tuple[str, int, int, float]) -> bool:
        """Clip nằm ở 0, tốc độ 1x: giờ timeline trùng giờ trong clip, giữ nguyên khối được (kèm mốc từng từ)."""
        return window[1] == 0 and abs(window[3] - 1.0) < 1e-6

    @staticmethod
    def prepare_captions_for_editing(
        audio_paths: List[str],
        overrides: dict
    ) -> Tuple[Optional[List[str]], Optional[List[SubtitleBlock]], Optional[str], Optional[str]]:
        """
        [Virtual Merged Timeline Engine]:
        Gộp các kịch bản độc lập (mỗi file bắt đầu từ 00:00) thành 1 dòng thời gian liên tục duy nhất,
        cộng dồn thời lượng chuẩn xác theo Audio Duration của từng clip.
        """
        if not audio_paths:
            return None, None, None, None

        valid_audio_paths = []
        for p in audio_paths:
            clean_p = AssetService.clean_unicode_path(p)
            if clean_p and os.path.exists(clean_p):
                valid_audio_paths.append(clean_p)

        if not valid_audio_paths:
            return None, None, None, "Không tìm thấy tệp âm thanh hợp lệ nào trên đĩa."

        merged_blocks: List[SubtitleBlock] = []
        audio_paths_ordered = []

        # Duyệt mọi clip, kể cả clip phụ đề rỗng; mốc gộp lấy từ vị trí clip trên timeline
        for a_path, clip_start_ms, _dur, speed in AssetService.clip_windows(valid_audio_paths):
            audio_paths_ordered.append(a_path)
            cumulative_offset_sec = clip_start_ms / 1000.0

            sub_file = AssetService._find_subtitle_file(a_path, overrides)
            if sub_file and os.path.exists(sub_file) and os.path.getsize(sub_file) > 0:
                try:
                    with open(sub_file, "r", encoding="utf-8-sig", errors="replace") as f:
                        content = f.read()
                    raw_dicts = SubtitleFormatter.parse_srt(content) or []
                    clip_blocks: List[SubtitleBlock] = []
                    for d in raw_dicts:
                        block = SubtitleBlock.from_dict(d)
                        if block.is_header_metadata:
                            continue
                        clip_blocks.append(block)
                    if clip_blocks:
                        from src.services import word_timing_store
                        from src.core.types import shift_words
                        clip_blocks = word_timing_store.attach_words(clip_blocks, a_path)
                        for block in clip_blocks:
                            # Chuyển đổi chính xác sang toạ độ thời gian gộp toàn cục (kèm mốc từng từ + words_source)
                            s_sec = (block.start_ms / 1000.0) / speed + cumulative_offset_sec
                            e_sec = (block.end_ms / 1000.0) / speed + cumulative_offset_sec
                            tl_words = shift_words(block.words, cumulative_offset_sec, speed) if block.words else None
                            w_src = getattr(block, "words_source", "") if tl_words else ""
                            merged_blocks.append(
                                SubtitleBlock.from_seconds(
                                    s_sec, e_sec, block.text,
                                    words=tl_words, source=a_path, words_source=w_src,
                                )
                            )
                except Exception as err:
                    logger.warning(f"[Captions] Bỏ qua khối phụ đề của '{a_path}': {err}")

        # Clip trên timeline phi tuyến có thể không theo thứ tự Media Pool
        merged_blocks.sort(key=lambda b: b.start_ms)
        title_str = f"Kịch bản gộp {len(audio_paths_ordered)} clip ({len(merged_blocks)} câu thoại)"
        return audio_paths_ordered, merged_blocks, title_str, None

    @staticmethod
    def split_continuous_blocks_by_audio_clips(
        blocks: List[SubtitleBlock],
        audio_paths: List[str]
    ) -> List[Tuple[str, List[SubtitleBlock]]]:
        if not audio_paths:
            return []

        windows = AssetService.clip_windows([AssetService.clean_unicode_path(p) for p in audio_paths])
        if len(audio_paths) == 1 and AssetService.is_identity_window(windows[0]):
            return [(audio_paths[0], list(blocks))]

        clip_windows = [
            {"path": p, "start": s_ms / 1000.0, "end": (s_ms + d_ms) / 1000.0, "speed": speed, "blocks": []}
            for p, s_ms, d_ms, speed in windows
        ]
        from src.core.sequence import media_key
        by_key = {media_key(cw["path"]): cw for cw in clip_windows}
        # Câu đã biết nguồn về đúng clip đó (kể cả khi clip huỷ liên kết và bị dời đi, giờ lưu = độ lệch thực tế);
        # câu chưa rõ nguồn gán theo thời gian, rơi vào khoảng trống thì thuộc clip kế sau
        by_time = sorted(clip_windows, key=lambda cw: cw["start"])

        for b in blocks:
            mid_sec = (b.start_ms + b.end_ms) / 2000.0
            owner_clip = by_key.get(media_key(b.source)) if b.source else None
            if owner_clip is None:
                owner_clip = next((cw for cw in by_time[:-1] if mid_sec < cw["end"]), by_time[-1])
            clip_offset, speed = owner_clip["start"], owner_clip["speed"]
            local_start = max(0.0, (b.start_ms / 1000.0 - clip_offset) * speed)
            local_end = max(local_start + 0.1, (b.end_ms / 1000.0 - clip_offset) * speed)
            local_words = None
            if b.words:
                from src.core.types import Word
                local_words = [
                    Word(
                        start=round(max(0.0, (w.start - clip_offset) * speed), 3),
                        end=round(max(0.0, (w.end - clip_offset) * speed), 3),
                        word=w.word,
                    )
                    for w in b.words
                ]
            nb = SubtitleBlock.from_seconds(
                local_start, local_end, b.text,
                words=local_words,
                source=b.source,
                words_source=getattr(b, "words_source", "") if local_words else "",
            )
            nb.locked = b.locked
            nb.disabled = b.disabled
            owner_clip["blocks"].append(nb)

        return [(cw["path"], cw["blocks"]) for cw in clip_windows]

    @staticmethod
    def commit_demuxed_subtitles_to_disk(
        blocks: List[SubtitleBlock],
        audio_paths: List[str],
        overrides: dict = None,
        fmt: str = "srt"
    ) -> Tuple[bool, str, int]:
        if not blocks or not audio_paths:
            return False, "Không có dữ liệu kịch bản để lưu.", 0

        demuxed = AssetService.split_continuous_blocks_by_audio_clips(blocks, audio_paths)
        overrides = overrides or {}
        saved_count = 0
        failed: List[str] = []
        from src.services.subtitle_service import SubtitleService
        from src.services import script_source_registry
        writer = SubtitleService(engine=None, chunk_builder=None)
        for a_path, clip_blocks in demuxed:
            target_path = AssetService._find_subtitle_file(a_path, overrides)
            if not target_path:
                target_path = SubtitleService._output_path_for_file(a_path, fmt, overrides)

            ext = os.path.splitext(target_path)[1].lower().lstrip(".")
            chunk_dicts = [b.to_dict() for b in clip_blocks if not getattr(b, "is_header_metadata", False) and not b.is_metadata]
            try:
                # Ghi atomic: lỗi giữa chừng không phá file phụ đề đang có của clip
                writer.write_output(target_path, chunk_dicts, ext if ext in ("srt", "vtt", "txt", "json") else "srt")
                script_source_registry.remember(target_path, [a_path])
                saved_count += 1
            except Exception as err:
                logger.error(f"Không lưu được kịch bản '{target_path}': {err}", exc_info=True)
                failed.append(os.path.basename(target_path))

        if failed:
            return saved_count > 0, f"Đã lưu {saved_count} tệp, lỗi {len(failed)} tệp: {', '.join(failed)}", saved_count
        return True, f"Đã đồng bộ {saved_count} tệp kịch bản thành công.", saved_count

    @staticmethod
    def _canonical_path(path: str) -> str:
        if not path:
            return ""
        cleaned = re.sub(r'[\u200e\u200f\u200b\ufeff\u202a-\u202e\u2066-\u2069]', '', str(path))
        return os.path.normcase(os.path.normpath(os.path.abspath(cleaned.strip('"\' \t\r\n'))))

    @staticmethod
    def has_valid_subtitles(audio_path: str, overrides: dict = None) -> Tuple[bool, Optional[str]]:
        if not audio_path:
            return False, None
        overrides = overrides or {}
        sub_file = AssetService._find_subtitle_file(audio_path, overrides)
        if not sub_file or not os.path.exists(sub_file):
            return False, None
        try:
            if os.path.getsize(sub_file) == 0:
                return False, None
            content = AssetService._read_transcript_text(sub_file)
            if not content or not content.strip():
                return False, None
            return True, sub_file
        except Exception:
            return False, None

    @staticmethod
    def _find_subtitle_file(audio_path: str, overrides: dict) -> Optional[str]:
        """Phụ đề của media; bỏ qua file người dùng đã xoá khỏi Pool nếu file đó chưa bị ghi lại (QueueManager.detach_caption)."""
        found = AssetService._locate_subtitle_file(audio_path, overrides)
        if not found:
            return None
        canon_audio = AssetService._canonical_path(AssetService.clean_unicode_path(audio_path))
        detached = next((v.get("detached_caption") for k, v in overrides.items()
                         if AssetService._canonical_path(k) == canon_audio and isinstance(v, dict)), None)
        if detached:
            try:
                st = os.stat(found)
                if [os.path.normcase(os.path.abspath(found)), st.st_size, st.st_mtime_ns] == list(detached):
                    return None
            except OSError:
                return None
        return found

    @staticmethod
    def _locate_subtitle_file(audio_path: str, overrides: dict) -> Optional[str]:
        clean_audio = AssetService.clean_unicode_path(audio_path)
        canon_audio = AssetService._canonical_path(clean_audio)
        matched_override = {}
        for k, v in overrides.items():
            if AssetService._canonical_path(k) == canon_audio:
                matched_override = v
                break

        from src.services.subtitle_service import SubtitleService
        supported_formats = ["srt", "vtt", "txt"]

        def _resolve_existing_path(target: str) -> Optional[str]:
            if not target: return None
            candidates = [
                target,
                AssetService.clean_unicode_path(target),
                re.sub(r'[\u200e\u200f\u200b\ufeff\u202a-\u202e\u2066-\u2069]', '', target)
            ]
            for cand in candidates:
                if cand and os.path.isfile(cand) and os.path.getsize(cand) > 0:
                    return cand
            return None

        # 1. Tra cứu theo cấu hình đầu ra tùy chỉnh
        for fmt in supported_formats:
            cand = SubtitleService._output_path_for_file(clean_audio, fmt, {clean_audio: matched_override})
            res = _resolve_existing_path(cand)
            if res:
                return res

        # 2. Tra cứu tệp phụ đề nằm cùng thư mục gốc
        base_no_ext = os.path.splitext(os.path.normpath(clean_audio))[0]
        for fmt in supported_formats:
            cand = f"{base_no_ext}.{fmt}"
            res = _resolve_existing_path(cand)
            if res:
                return res

        # 3. Tra cứu quét thư mục cha không phân biệt hoa thường và khử LRM
        parent_dir = os.path.dirname(clean_audio)
        base_name_target = os.path.splitext(os.path.basename(clean_audio))[0].lower()
        clean_target_base = re.sub(r'[\u200e\u200f\u200b\ufeff\u202a-\u202e\u2066-\u2069]', '', base_name_target).strip()
        if os.path.isdir(parent_dir):
            try:
                # Tr\u00f9ng t\u00ean h\u1eb3n \u0111\u01b0\u1ee3c \u01b0u ti\u00ean; sau \u0111\u00f3 m\u1edbi nh\u1eadn "video01.vi.srt" (h\u1eadu t\u1ed1 ng\u00f4n ng\u1eef), c\u00f9ng quy \u01b0\u1edbc v\u1edbi
                # script_source_registry khi tra ng\u01b0\u1ee3c t\u1eeb k\u1ecbch b\u1ea3n ra media
                suffixed = None
                for fn in os.listdir(parent_dir):
                    fn_lower = fn.lower()
                    if any(fn_lower.endswith(f".{ext}") for ext in supported_formats):
                        fn_base = os.path.splitext(fn_lower)[0]
                        clean_fn_base = re.sub(r'[\u200e\u200f\u200b\ufeff\u202a-\u202e\u2066-\u2069]', '', fn_base).strip()
                        is_exact = clean_fn_base == clean_target_base
                        if not is_exact and (suffixed or os.path.splitext(clean_fn_base)[0] != clean_target_base):
                            continue
                        full_cand = os.path.join(parent_dir, fn)
                        if os.path.isfile(full_cand) and os.path.getsize(full_cand) > 0:
                            if is_exact:
                                return full_cand
                            suffixed = full_cand
                if suffixed:
                    return suffixed
            except OSError:
                pass

        return None

    @staticmethod
    def _read_transcript_text(file_path: str) -> Optional[str]:
        try:
            with open(file_path, "r", encoding="utf-8-sig", errors="replace") as f:
                content = f.read()
        except Exception:
            return None

        if not content or not content.strip():
            return None

        parsed = SubtitleFormatter.parse_srt(content) or []
        lines = [item["text"].strip() for item in parsed if item.get("text")]
        if lines:
            filtered = [
                l for l in lines
                if not re.match(r'^(Audio\s+|Path:\s*|Createdate:\s*|Size:\s*|Length:\s*)', l, re.IGNORECASE)
            ]
            if filtered:
                return "\n".join(filtered)

        raw_lines = [line.strip() for line in content.splitlines() if line.strip()]
        clean_lines = []
        for line in raw_lines:
            if re.match(r'^(Audio\s+|Path:\s*|Createdate:\s*|Size:\s*|Length:\s*)', line, re.IGNORECASE):
                continue
            if line.isdigit() or "-->" in line:
                continue
            clean_lines.append(line)

        return "\n".join(clean_lines) if clean_lines else None
