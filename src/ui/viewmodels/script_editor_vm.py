# -*- coding: utf-8 -*-
from __future__ import annotations

import io
import os
import re
import time
import bisect
import copy
import tempfile
import unicodedata
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from PySide6.QtCore import QObject, Signal, QTimer, QThreadPool

from src.core.types import SubtitleBlock, Word, shift_words
from src.core.event_bus import event_bus
from src.core.history_manager import ScriptHistoryManager
from src.services.subtitle_document_service import SubtitleDocumentService, RechunkAudioError
from src.services import script_source_registry
from src.processors.subtitle_formatter import SubtitleFormatter
from src.core.async_tasks import AtomicAutosaveTask, FunctionTask, FunctionTaskSignals
from typing import Any


class ScriptEditorViewModel(QObject):
    """
    ViewModel chuyên trách quản lý toàn bộ Presentation State & Logic của Kịch bản:
    - Thuật toán Tự động Chống Chèn / Trùng Lấn mốc thời gian (Collision Avoidance).
    - Cơ chế Live Scrubbing & Trimming đồng bộ với Audio Wave và Video Preview.
    - Quản lý phiên làm việc Memento Undo/Redo nguyên tử.
    """

    blocks_rendered = Signal(list)                       # list[SubtitleBlock]
    text_content_updated = Signal(str)                  # Nội dung văn bản thô
    view_mode_switched = Signal(int, str)               # mode_index (0: Block, 1: Doc), tooltip
    info_updated = Signal(str, str)                     # title_text, role ("accent" | "muted")
    timeline_updated = Signal(list)                     # list[tuple[int, int]] (start_ms, end_ms)
    playback_highlight_changed = Signal(int)            # block index đang được phát
    block_highlight_requested = Signal(int, bool)       # index, is_highlighted
    scroll_to_block_requested = Signal(int)             # index cần scroll tới
    current_subtitle_text_changed = Signal(str)         # Văn bản phụ đề tại Playhead hiện tại
    single_block_timing_updated = Signal(int, int, int) # (index, start_ms, end_ms) - Micro-Scrub 60fps
    cut_preview_changed = Signal(int, int, str, str, int)  # (block_idx, char_pos, part1, part2, cut_ms)
    dirty_changed = Signal(bool)                        # Có thay đổi chưa xuất ra tệp
    rechunk_finished = Signal(int, int, str)            # số khối cũ, số khối mới (0 = không đổi), lỗi
    mms_align_finished = Signal(int, str)               # số khối đã căn MMS, lỗi

    def __init__(self, parent: Optional[QObject] = None):
        super().__init__(parent)
        self.current_file_path: Optional[str] = None
        self.current_format: str = "srt"
        self.active_audio_files: List[str] = []
        self.show_metadata: bool = False
        self.history = ScriptHistoryManager()
        self._blocks: List[SubtitleBlock] = []
        self._blocks_version: int = 0
        self._last_saved_state: Optional[List[dict]] = None
        self._last_document_text: str = ""
        self._current_playback_block_idx: int = -1
        self._last_playback_pos_ms: int = -1
        self._is_media_playing: bool = False
        self._last_cut_preview: Tuple[int, int, str, str] = (-1, -1, "", "")
        self._rechunk_job = None  # (signals, ảnh chụp khối lúc bấm) khi đang tái cấu trúc nền
        self._last_ui_edit_idx: int = -1
        self._last_ui_edit_ts: float = 0.0
        # Mỏ neo bất biến của khối đang gõ (index, SubtitleBlock gốc) để sửa/xoá/gõ lại không bao giờ mất mốc MMS
        self._edit_anchor: Optional[Tuple[int, SubtitleBlock]] = None

        # Bộ nhớ đệm Scrubbing Session
        self._is_in_scrub_session: bool = False
        self._scrub_origin_start_ms: int = 0
        self._scrub_origin_end_ms: int = 0

        # Cache hỗ trợ Binary Search O(log N)
        self._cached_markers: List[Tuple[int, int]] = []
        self._cached_starts: List[int] = []

        # Autosave Timer
        self.autosave_timer = QTimer(self)
        self.autosave_timer.setInterval(30000)
        self.autosave_timer.timeout.connect(self.trigger_autosave)
        self.autosave_timer.start()

        event_bus.ai_text_replaced.connect(self.replace_target_text_from_ai)

        # Cờ riêng, không dùng _last_saved_state: autosave cũng ghi đè biến đó nên không phản ánh việc đã xuất tệp
        self._is_dirty = False
        event_bus.script_modified.connect(lambda: self._set_dirty(True))

    @property
    def is_dirty(self) -> bool:
        return self._is_dirty

    def _set_dirty(self, dirty: bool) -> None:
        if self._is_dirty != dirty:
            self._is_dirty = dirty
            self.dirty_changed.emit(dirty)

    def _rebuild_markers_cache(self) -> None:
        self._cached_markers = [
            (b.start_ms, b.end_ms)
            for b in self._blocks
            if not b.is_metadata and not getattr(b, "is_header_metadata", False)
        ]
        self._cached_starts = [m[0] for m in self._cached_markers]

    # ---------------- State Accessors ----------------
    @property
    def blocks(self) -> List[SubtitleBlock]:
        return self._blocks

    @property
    def blocks_version(self) -> int:
        return self._blocks_version

    def update_blocks_cache(self, blocks: List[SubtitleBlock]) -> None:
        self._blocks = blocks
        self._blocks_version += 1
        self._rebuild_markers_cache()

    def get_timeline_markers(self) -> List[Tuple[int, int]]:
        return list(self._cached_markers)

    def _ensure_block_words(self, indices: Iterable[int]) -> None:
        """Tự động nạp lại mốc từ từ word_timing_store (nếu có) cho các khối bị thiếu trước khi tách/gộp/sửa."""
        audio_list = [p for p in (self.active_audio_files or []) if p and os.path.exists(p)]
        if not audio_list:
            return
        targets = [i for i in indices if 0 <= i < len(self._blocks)]
        if not targets:
            return
        from src.services import word_timing_store
        from src.services.asset_service import AssetService
        sub = [self._blocks[i] for i in targets]
        for a_path, start_ms, _dur, speed in AssetService.clip_windows(audio_list):
            sub = word_timing_store.attach_words(sub, a_path, offset_sec=start_ms / 1000.0, speed=speed)
        for i, updated in zip(targets, sub):
            self._blocks[i] = updated

    def update_block_content_from_ui(self, index: int, start: str, end: str, text: str):
        if 0 <= index < len(self._blocks):
            text = unicodedata.normalize("NFC", text) if text else ""
            blk = self._blocks[index]
            if blk.start != start or blk.end != end or blk.text != text:
                now = time.monotonic()
                if index != self._last_ui_edit_idx or (now - self._last_ui_edit_ts) >= 1.5:
                    self.save_snapshot()
                self._last_ui_edit_idx = index
                self._last_ui_edit_ts = now
                text_only_edit = (blk.start == start and blk.end == end and blk.text != text)
                timing_auto_adjusted = False
                if text_only_edit and not getattr(blk, "locked", False) and not getattr(blk, "disabled", False):
                    if self._edit_anchor is None or self._edit_anchor[0] != index:
                        if not blk.words:
                            self._ensure_block_words([index])
                            blk = self._blocks[index]
                        self._edit_anchor = (index, SubtitleBlock.from_dict(blk.to_dict()))
                    anchor_blk = self._edit_anchor[1]
                    from src.core.system_settings import SystemSettingsManager
                    edit_cfg = SystemSettingsManager().get_block_edit_config()
                    _w_upd, timing_auto_adjusted = SubtitleDocumentService.reconcile_block_text_edit(
                        blk,
                        text,
                        allow_edge_trim=bool(edit_cfg.get("edit_auto_trim_edges", True)),
                        anchor=anchor_blk,
                    )
                    if timing_auto_adjusted:
                        safe_s, safe_e = self.resolve_timing_collision(index, blk.start_ms, blk.end_ms)
                        blk.start = SubtitleBlock.ms_to_srt_time(safe_s)
                        blk.end = SubtitleBlock.ms_to_srt_time(safe_e)
                    else:
                        blk.start = start
                        blk.end = end
                    if (
                        anchor_blk.words
                        and blk.words
                        and len(blk.words) == len(anchor_blk.words)
                        and blk.words_source != "interpolated"
                        and all(
                            abs(w.start - aw.start) < 1e-6 and abs(w.end - aw.end) < 1e-6
                            for w, aw in zip(blk.words, anchor_blk.words)
                        )
                    ):
                        # Đã hoàn tất sửa chính tả 1:1 (mốc gốc bảo toàn nguyên vẹn):
                        # cập nhật nhãn chữ vào anchor để các thao tác xoá/sửa nối tiếp không bị lệch diff
                        anchor_blk.text = text
                        anchor_blk.words = [
                            Word(start=aw.start, end=aw.end, word=w.word)
                            for w, aw in zip(blk.words, anchor_blk.words)
                        ]
                else:
                    self._edit_anchor = None
                    blk.start = start
                    blk.end = end
                blk.text = text
                self._blocks_version += 1
                self._rebuild_markers_cache()
                if timing_auto_adjusted:
                    self.single_block_timing_updated.emit(index, blk.start_ms, blk.end_ms)
                self.timeline_updated.emit(self._cached_markers)
                if not getattr(blk, "is_metadata", False) and not getattr(blk, "is_header_metadata", False):
                    clean_idx = sum(
                        1 for b in self._blocks[:index]
                        if not b.is_metadata and not getattr(b, "is_header_metadata", False)
                    )
                    if clean_idx == self._current_playback_block_idx:
                        self.current_subtitle_text_changed.emit("" if getattr(blk, "disabled", False) else text)
                self._update_cut_preview()

    def has_content(self) -> bool:
        return bool(self._blocks) or bool(self.history.get_original())

    # ---------------- History & Snapshots ----------------
    def save_snapshot(self) -> None:
        self.history.save_snapshot([b.to_dict() for b in self._blocks], already_cloned=True)

    def undo(self, view_mode_index: int) -> Tuple[str, bool]:
        if view_mode_index == 1:
            return ("doc", True)

        if not self._blocks and not self.history.can_undo:
            return ("block", False)

        prev = self.history.get_undo_state([b.to_dict() for b in self._blocks], already_cloned=True)
        if prev is not None:
            self._apply_blocks([SubtitleBlock.from_dict(d) for d in prev])
            if self._last_saved_state is not None and [b.to_dict() for b in self._blocks] == self._last_saved_state:
                self._set_dirty(False)
            return ("block", True)
        return ("block", False)

    def redo(self, view_mode_index: int) -> Tuple[str, bool]:
        if view_mode_index == 1:
            return ("doc", True)

        nxt = self.history.get_redo_state([b.to_dict() for b in self._blocks], already_cloned=True)
        if nxt is not None:
            self._apply_blocks([SubtitleBlock.from_dict(d) for d in nxt])
            if self._last_saved_state is not None and [b.to_dict() for b in self._blocks] == self._last_saved_state:
                self._set_dirty(False)
            return ("block", True)
        return ("block", False)

    def restore_original(self) -> bool:
        orig = self.history.get_original()
        if not orig:
            return False

        self.save_snapshot()
        raw_dicts = SubtitleFormatter.parse_srt(orig)
        if raw_dicts:
            blocks = [SubtitleBlock.from_dict(d) for d in raw_dicts]
        else:
            blocks = [SubtitleBlock(start="00:00:00,000", end="00:00:05,000", text=orig)]

        self._apply_blocks(blocks)
        self.text_content_updated.emit(orig)
        return True

    # ---------------- Collision Avoidance & Interactive Trimming ----------------
    def resolve_timing_collision(self, index: int, req_start_ms: int, req_end_ms: int) -> Tuple[int, int]:
        """
        Thuật toán Chống Chèn / Trùng Mốc Thời Gian (Non-Overlapping Boundary Enforcement):
        - Mốc start của khối hiện tại không được lùi đè lên khối trước (start >= prev.end).
        - Mốc end của khối hiện tại không được tiến đè lên khối sau (end <= next.start).
        - Độ dài tối thiểu luôn bảo toàn >= 100ms.
        """
        min_dur = 100
        clamped_start = max(0, req_start_ms)
        clamped_end = max(clamped_start + min_dur, req_end_ms)

        # 1. Ràng buộc với Khối Liền Trước (Prev Block Collision Check)
        if index > 0 and index - 1 < len(self._blocks):
            prev_end = self._blocks[index - 1].end_ms
            if clamped_start < prev_end:
                clamped_start = prev_end
                if clamped_end < clamped_start + min_dur:
                    clamped_end = clamped_start + min_dur

        # 2. Ràng buộc với Khối Liền Sau (Next Block Collision Check)
        if index + 1 < len(self._blocks):
            next_start = self._blocks[index + 1].start_ms
            if clamped_end > next_start:
                clamped_end = next_start
                if clamped_start > clamped_end - min_dur:
                    clamped_start = max(0, clamped_end - min_dur)
                    # Kiểm tra lại với prev block nếu bị ép lùi
                    if index > 0:
                        prev_end = self._blocks[index - 1].end_ms
                        clamped_start = max(clamped_start, prev_end)

        return clamped_start, clamped_end

    def start_scrub_session(self, index: int):
        """Khởi động phiên kéo mốc thời gian: Lưu snapshot phục vụ Undo duy nhất 1 bước."""
        if 0 <= index < len(self._blocks):
            self._edit_anchor = None
            self._is_in_scrub_session = True
            self._scrub_origin_start_ms = self._blocks[index].start_ms
            self._scrub_origin_end_ms = self._blocks[index].end_ms
            self.save_snapshot()

    def scrub_block_time(self, index: int, edge: str, delta_ms: int) -> Tuple[int, int]:
        """Thực thi tinh chỉnh tăng/giảm mốc thời gian khi kéo chuột từ ô timeline (Optimistic 60fps)."""
        if not (0 <= index < len(self._blocks)):
            return 0, 0

        if edge == "start":
            target_start = self._scrub_origin_start_ms + delta_ms
            target_end = self._blocks[index].end_ms
        else:  # "end"
            target_start = self._blocks[index].start_ms
            target_end = self._scrub_origin_end_ms + delta_ms

        final_s, final_e = self.resolve_timing_collision(index, target_start, target_end)

        # Cập nhật trực tiếp dữ liệu khối mà KHÔNG kích hoạt reload toàn bộ danh sách 30 widgets
        self._blocks[index].start = SubtitleBlock.ms_to_srt_time(final_s)
        self._blocks[index].end = SubtitleBlock.ms_to_srt_time(final_e)
        self._blocks_version += 1
        self._rebuild_markers_cache()

        # Bắn tín hiệu micro-update nhẹ nhàng đạt 60fps mượt mà
        self.timeline_updated.emit(self._cached_markers)
        self.single_block_timing_updated.emit(index, final_s, final_e)

        if self._current_playback_block_idx == index:
            self.current_subtitle_text_changed.emit(self._blocks[index].text)

        return final_s, final_e

    def end_scrub_session(self, index: int):
        """Kết thúc phiên kéo chuột, cam kết trạng thái."""
        self._is_in_scrub_session = False
        event_bus.script_modified.emit()
        self.blocks_rendered.emit(self._blocks)

    def update_block_timing(self, index: int, new_start_ms: int, new_end_ms: int) -> bool:
        """Cập nhật mốc thời gian từ Waveform Canvas (ánh xạ chuẩn xác clean index)."""
        clean_indices = [
            i for i, b in enumerate(self._blocks)
            if not b.is_metadata and not getattr(b, "is_header_metadata", False)
        ]
        if not (0 <= index < len(clean_indices)):
            return False

        real_idx = clean_indices[index]
        if getattr(self._blocks[real_idx], "locked", False) or getattr(self._blocks[real_idx], "disabled", False):
            return False
        final_s, final_e = self.resolve_timing_collision(real_idx, new_start_ms, new_end_ms)
        self.save_snapshot()
        self._apply_block_timing_internal(real_idx, final_s, final_e)
        event_bus.script_modified.emit()
        return True

    def batch_update_blocks_timing(self, new_timings: List[Tuple[int, int]]) -> bool:
        """Cập nhật đồng loạt mốc thời gian của toàn bộ kịch bản (Ripple Shift) với 1 bản Undo duy nhất."""
        clean_indices = [
            i for i, b in enumerate(self._blocks)
            if not b.is_metadata and not getattr(b, "is_header_metadata", False)
        ]
        if not clean_indices or len(new_timings) != len(clean_indices):
            return False

        self._edit_anchor = None
        self.save_snapshot()
        for k, (s_ms, e_ms) in enumerate(new_timings):
            real_idx = clean_indices[k]
            blk = self._blocks[real_idx]
            old_s, old_e = blk.start_ms, blk.end_ms
            if blk.words and (s_ms - old_s) == (e_ms - old_e) and (s_ms != old_s):
                blk.words = shift_words(blk.words, (s_ms - old_s) / 1000.0)
            blk.start = SubtitleBlock.ms_to_srt_time(s_ms)
            blk.end = SubtitleBlock.ms_to_srt_time(e_ms)

        self._blocks_version += 1
        self._rebuild_markers_cache()
        self.timeline_updated.emit(self._cached_markers)
        self.blocks_rendered.emit(self._blocks)
        self._update_cut_preview()
        event_bus.script_modified.emit()
        return True

    def _apply_block_timing_internal(self, index: int, start_ms: int, end_ms: int):
        self._edit_anchor = None
        blk = self._blocks[index]
        old_s, old_e = blk.start_ms, blk.end_ms
        # Tịnh tiến nguyên khối trên Timeline -> dời luôn mốc từng từ đi cùng để tách/sửa chữ về sau không bị lệch
        if blk.words and (start_ms - old_s) == (end_ms - old_e) and (start_ms != old_s):
            blk.words = shift_words(blk.words, (start_ms - old_s) / 1000.0)
        blk.start = SubtitleBlock.ms_to_srt_time(start_ms)
        blk.end = SubtitleBlock.ms_to_srt_time(end_ms)
        self._blocks_version += 1

        self._rebuild_markers_cache()
        self.timeline_updated.emit(self._cached_markers)
        self.blocks_rendered.emit(self._blocks)
        self._update_cut_preview()

        if self._current_playback_block_idx == index:
            self.current_subtitle_text_changed.emit(self._blocks[index].text)

    # ---------------- Domain Business Actions ----------------
    def _apply_blocks(self, blocks: List[SubtitleBlock]) -> None:
        self._last_ui_edit_idx = -1
        self._last_ui_edit_ts = 0.0
        self._edit_anchor = None
        self._blocks = blocks
        self._blocks_version += 1
        self._rebuild_markers_cache()
        self._current_playback_block_idx = -1
        self.history.is_restoring = True
        self.blocks_rendered.emit(self._blocks)
        self.timeline_updated.emit(self._cached_markers)
        self._update_cut_preview()
        self.history.is_restoring = False
        event_bus.script_modified.emit()

    def split_block(self, target_index: int, cursor_position: int = -1) -> bool:
        if not (0 <= target_index < len(self._blocks)):
            return False
        from src.core.system_settings import SystemSettingsManager
        self._ensure_block_words([target_index])
        self.save_snapshot()
        new_blocks = SubtitleDocumentService.split_block(
            self._blocks,
            target_index=target_index,
            cursor_position=cursor_position,
            edit_config=SystemSettingsManager().get_block_edit_config(),
        )
        self._apply_blocks(new_blocks)
        return True

    def split_block_at_time(self, cut_time_ms: int) -> int:
        """
        Cắt đôi khối phụ đề tại mốc thời gian Playhead (Phím C - Razor Tool).
        Trả về index của khối mới được tạo, hoặc -1 nếu không có khối thoả mãn.
        """
        if not self._blocks:
            return -1
        from src.core.system_settings import SystemSettingsManager
        hit = [
            i for i, b in enumerate(self._blocks)
            if not b.is_metadata and not getattr(b, "is_header_metadata", False)
            and b.start_ms <= cut_time_ms <= b.end_ms
        ]
        if hit:
            self._ensure_block_words(hit)
        new_blocks, new_idx = SubtitleDocumentService.split_block_at_time(
            self._blocks,
            cut_time_ms,
            edit_config=SystemSettingsManager().get_block_edit_config(),
        )
        if new_idx != -1:
            self.save_snapshot()
            self._apply_blocks(new_blocks)
            return new_idx
        return -1

    def merge_blocks(self, selected_indices: Set[int]) -> int:
        if len(selected_indices) < 2:
            return -1
        from src.core.system_settings import SystemSettingsManager
        lo, hi = min(selected_indices), max(selected_indices)
        self._ensure_block_words(range(lo, hi + 1))
        self.save_snapshot()
        new_blocks, new_focus_idx = SubtitleDocumentService.merge_blocks(
            self._blocks,
            selected_indices,
            edit_config=SystemSettingsManager().get_block_edit_config(),
        )
        self._apply_blocks(new_blocks)
        return new_focus_idx

    def delete_blocks(self, selected_indices: Set[int]) -> bool:
        if not selected_indices:
            return False
        self.save_snapshot()
        new_blocks = SubtitleDocumentService.delete_blocks(self._blocks, selected_indices)
        self._apply_blocks(new_blocks)
        return True

    def replace_target_text_from_ai(self, new_text: str, target_index: Optional[int] = None) -> bool:
        if not self._blocks:
            return False
        idx = target_index if target_index is not None else 0
        if not (0 <= idx < len(self._blocks)):
            return False

        self.save_snapshot()
        self._blocks[idx].text = new_text
        self.block_highlight_requested.emit(idx, True)
        self._apply_blocks(self._blocks)
        return True

    # ---------------- View Mode Synchronization ----------------
    def _build_document_text(self, include_metadata: bool | None = None) -> str:
        """
        Sinh nội dung văn bản kịch bản cho Document Mode, tự động gắn Metadata nếu bật.
        include_metadata=None: theo trạng thái hiển thị hiện tại; True/False: ép cho lần xuất.
        """
        from src.services.asset_service import AssetService
        from src.audio.media_io import get_accurate_audio_duration_ms
        import time

        use_metadata = self.show_metadata if include_metadata is None else bool(include_metadata)
        clean_blocks = [b for b in self._blocks if not b.is_metadata]
        target_audio_list = self.active_audio_files or ([self.current_file_path] if self.current_file_path else [])

        if use_metadata and target_audio_list:
            clip_demuxed = AssetService.split_continuous_blocks_by_audio_clips(clean_blocks, target_audio_list)
            doc_sections = []
            for a_p, c_blocks in clip_demuxed:
                norm_p = AssetService.clean_unicode_path(a_p)
                meta = AssetService.get_file_metadata(norm_p)
                dur_ms = get_accurate_audio_duration_ms(norm_p)
                dur_sec = dur_ms / 1000.0 if dur_ms > 0 else 0.0
                created_str = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(meta.get("ctime", 0)))
                header = (
                    f"Audio {os.path.basename(norm_p)}\n"
                    f"Path: {norm_p}\n"
                    f"Createdate: {created_str}\n"
                    f"Size: {meta.get('size', 0)} bytes\n"
                    f"Length: {dur_sec:.2f}s\n"
                )
                body_lines = [b.text.strip() for b in c_blocks if b.text.strip()]
                body_text = "\n".join(body_lines) if body_lines else "[Chưa có phụ đề - Chỉ có Metadata]"
                doc_sections.append(f"{header}\n{body_text}\n")
            return "\n".join(doc_sections).strip()

        if self.current_format in ("srt", "vtt"):
            buf = io.StringIO()
            if self.current_format == "vtt":
                SubtitleFormatter.to_vtt(buf, [b.to_dict() for b in clean_blocks])
            else:
                SubtitleFormatter.to_srt(buf, [b.to_dict() for b in clean_blocks])
            return buf.getvalue()
        else:
            raw_lines = [b.text for b in clean_blocks if b.text.strip()]
            return "\n\n".join(raw_lines)

    def build_txt_for_export(self, include_metadata: bool = False) -> str:
        """
        Nội dung TXT để xuất, không phụ thuộc chế độ xem hiện tại.
        include_metadata=True: chèn khối Audio/Path/Createdate/Size/Length (nếu có media nguồn);
        ngược lại chỉ nội dung sạch, mỗi khối cách nhau một dòng trống.
        """
        if include_metadata:
            target_audio = self.active_audio_files or ([self.current_file_path] if self.current_file_path else [])
            if target_audio:
                return self._build_document_text(include_metadata=True)
            # Không có media nguồn để đọc metadata: xuất nội dung sạch (không rơi về định dạng khác)
        clean = [
            b.text.strip()
            for b in self._blocks
            if not getattr(b, "is_header_metadata", False) and not b.is_metadata and b.text.strip()
        ]
        return "\n\n".join(clean)

    def toggle_metadata_display(self, enabled: bool, current_view_index: int) -> int:
        """
        Bật/Tắt Metadata: Block Mode luôn giữ phụ đề thuần khiết 100%.
        Nếu bật Metadata khi đang ở Block Mode, tự động chuyển sang Document Mode.
        """
        self.show_metadata = enabled
        target_view = current_view_index
        if enabled and current_view_index == 0:
            target_view = 1
            self.switch_to_document_mode()
        elif current_view_index == 1:
            self.switch_to_document_mode()
        return target_view

    def switch_to_document_mode(self) -> None:
        formatted_text = self._build_document_text()
        self._last_document_text = formatted_text
        self.text_content_updated.emit(formatted_text)
        self.view_mode_switched.emit(1, "Đang ở chế độ: Soạn thảo Văn bản (Bấm để đổi)")

    def _sync_blocks_from_doc_impl(self, raw_content: str, coalesce_snapshot: bool = False) -> bool:
        """Đồng bộ văn bản Doc Editor vào danh sách SubtitleBlock (dùng chung cho chuyển tab & live renew)."""
        raw_content = unicodedata.normalize("NFC", raw_content or "")
        content = raw_content.strip()
        last_doc = getattr(self, "_last_document_text", "").strip()
        if self._blocks and (not content or content == last_doc):
            return False

        if not content:
            return False

        clean_lines = []
        for line in content.splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            if re.match(r'^(Audio\s+|Path:\s*|Createdate:\s*|Size:\s*|Length:\s*)', stripped, re.IGNORECASE):
                continue
            if stripped == "[Chưa có phụ đề - Chỉ có Metadata]":
                continue
            clean_lines.append(stripped)
        filtered_content = "\n".join(clean_lines).strip()

        def _maybe_snapshot():
            if not coalesce_snapshot:
                self.save_snapshot()
                return
            now = time.monotonic()
            if self._last_ui_edit_idx != -2 or (now - self._last_ui_edit_ts) >= 1.5:
                self.save_snapshot()
            self._last_ui_edit_idx = -2
            self._last_ui_edit_ts = now

        raw_dicts = SubtitleFormatter.parse_srt(filtered_content)
        if raw_dicts:
            _maybe_snapshot()
            blocks = [SubtitleBlock.from_dict(d) for d in raw_dicts if not d.get("metadata_block", False)]
            self._apply_blocks(blocks)
        else:
            existing_clean = [b for b in self._blocks if not b.is_metadata and not getattr(b, "is_header_metadata", False)]
            if existing_clean and len(clean_lines) == len(existing_clean):
                # Người dùng chỉnh sửa chính tả/chữ mà không đổi số khối: Bảo tồn 100% timecode và word boundaries
                _maybe_snapshot()
                for idx, line in enumerate(clean_lines):
                    existing_clean[idx].text = line
                self._apply_blocks(existing_clean)
            elif existing_clean and len(clean_lines) > 0:
                # Người dùng thêm/bớt câu: Phân bổ trong khung thời gian thực của audio thay vì bịa mốc từ 0.0s
                _maybe_snapshot()
                t_start_sec = existing_clean[0].start_ms / 1000.0
                t_end_sec = existing_clean[-1].end_ms / 1000.0
                total_dur = max(0.5, t_end_sec - t_start_sec)
                total_chars = sum(len(l) for l in clean_lines) or 1
                cur_s = t_start_sec
                reconciled_blocks = []
                for line in clean_lines:
                    span = max(0.2, total_dur * (len(line) / total_chars))
                    reconciled_blocks.append(SubtitleBlock.from_seconds(cur_s, cur_s + span, line))
                    cur_s += span
                self._apply_blocks(reconciled_blocks)
            else:
                lines = [l.strip() for l in filtered_content.split("\n") if l.strip()]
                blocks = []
                curr_sec = 0.0
                for line in lines:
                    dur = max(2.0, len(line) * 0.08)
                    blocks.append(SubtitleBlock.from_seconds(curr_sec, curr_sec + dur, line))
                    curr_sec += dur + 0.3
                self._apply_blocks(blocks)
        self._last_document_text = raw_content
        return True

    def sync_blocks_from_document_text(self, raw_content: str) -> bool:
        """Cập nhật live các caption block + timeline ngay khi gõ ở chế độ Văn bản (không đổi view)."""
        return self._sync_blocks_from_doc_impl(raw_content, coalesce_snapshot=True)

    def switch_to_blocks_mode(self, raw_content: str) -> None:
        if not self._sync_blocks_from_doc_impl(raw_content, coalesce_snapshot=False):
            self.blocks_rendered.emit(self._blocks)
            self.timeline_updated.emit(self._cached_markers)
        self.view_mode_switched.emit(0, "Đang ở chế độ: Khối phụ đề (Bấm để đổi)")

    # ---------------- File Storage & I/O ----------------
    def load_script(self, file_path: str) -> bool:
        if not os.path.exists(file_path):
            return False

        self.current_file_path = file_path
        ext = os.path.splitext(file_path)[1].lower().lstrip(".")
        self.current_format = ext or "srt"

        with open(file_path, "rb") as fb:
            raw_bytes = fb.read()
        content = ""
        for enc in ("utf-8-sig", "utf-8", "cp1258"):
            try:
                content = raw_bytes.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        else:
            content = raw_bytes.decode("utf-8", errors="replace")
        content = unicodedata.normalize("NFC", content)

        self.history.reset_with_original(content)
        self.text_content_updated.emit(content)

        if self.current_format in ("srt", "vtt"):
            raw_dicts = SubtitleFormatter.parse_srt(content) or [
                {"start": "00:00:00,000", "end": "00:00:05,000", "text": content}
            ]
            # Tự động lọc sạch các khối metadata cũ để Block View luôn thuần khiết 100%
            blocks = [SubtitleBlock.from_dict(d) for d in raw_dicts if not SubtitleBlock.from_dict(d).is_header_metadata]
            self._apply_blocks(blocks)
            self.view_mode_switched.emit(0, "Đang ở chế độ: Khối phụ đề (Bấm để đổi)")
        else:
            lines = [l.strip() for l in content.split("\n") if l.strip()]
            blocks = []
            curr_sec = 0.0
            for line in lines:
                dur = max(2.0, len(line) * 0.08)
                blocks.append(SubtitleBlock.from_seconds(curr_sec, curr_sec + dur, line))
                curr_sec += dur + 0.3
            self._apply_blocks(blocks)
            self.view_mode_switched.emit(1, "Đang ở chế độ: Soạn thảo Văn bản (Bấm để đổi)")

        self._last_saved_state = [b.to_dict() for b in blocks]
        self.info_updated.emit(os.path.basename(file_path), "accent")
        event_bus.script_loaded.emit(file_path, len(blocks))
        self._set_dirty(False)
        return True

    def last_cue_end_ms(self) -> int:
        """Mốc kết thúc câu cuối để đối chiếu thời lượng media; 0 khi mốc là tự sinh (TXT/JSON văn bản) nên không so được."""
        if self.current_format not in ("srt", "vtt"):
            return 0
        return max((b.end_ms for b in self._blocks if not b.is_header_metadata), default=0)

    def load_blocks_direct(self, blocks: List[SubtitleBlock], display_title: str, save_path: Optional[str] = None) -> None:
        self.current_file_path = save_path
        self.current_format = "srt"

        buf = io.StringIO()
        SubtitleFormatter.to_srt(buf, [b.to_dict() for b in blocks])
        orig_content = buf.getvalue()

        self.history.reset_with_original(orig_content)
        self.text_content_updated.emit(orig_content)
        self._apply_blocks(blocks)
        self._last_saved_state = [b.to_dict() for b in blocks]

        self.view_mode_switched.emit(0, "Đang ở chế độ: Khối phụ đề (Bấm để đổi)")
        self.info_updated.emit(display_title, "accent")
        event_bus.script_loaded.emit(display_title, len(blocks))
        self._set_dirty(False)

    def save_multi_clip_session(self, view_mode_index: int, plain_text: str) -> Tuple[bool, str]:
        """
        [Smart Two-Way Multi-Clip Save]:
        Đồng bộ kịch bản đã biên tập ngược lại tất cả các tệp phụ đề đơn lẻ trên ổ cứng.
        """
        from src.services.asset_service import AssetService

        if not self.active_audio_files:
            return False, "Không có danh sách tệp âm thanh nguồn để đồng bộ."

        if view_mode_index == 1:
            self.switch_to_blocks_mode(plain_text)

        if not self._blocks:
            return False, "Không có khối kịch bản nào để lưu."

        ok, msg, count = AssetService.commit_demuxed_subtitles_to_disk(
            self._blocks, self.active_audio_files
        )

        if ok and self.current_file_path:
            try:
                ext = os.path.splitext(self.current_file_path)[1].lower().lstrip(".")
                fmt = ext if ext in ("srt", "vtt", "txt", "json") else "srt"
                with open(self.current_file_path, "w", encoding="utf-8") as f:
                    if fmt == "srt":
                        SubtitleFormatter.to_srt(f, [b.to_dict() for b in self._blocks])
                    elif fmt == "vtt":
                        SubtitleFormatter.to_vtt(f, [b.to_dict() for b in self._blocks])
                    elif fmt == "txt":
                        SubtitleFormatter.to_txt(f, [b.to_dict() for b in self._blocks])
                    elif fmt == "json":
                        SubtitleFormatter.to_json(f, [b.to_dict() for b in self._blocks])
            except Exception:
                pass
            else:
                script_source_registry.remember(self.current_file_path, self.active_audio_files)

        if ok:
            self._last_saved_state = [b.to_dict() for b in self._blocks]
            self._set_dirty(False)
            return True, f"{count} tệp"
        return False, msg

    def save_to_disk(self, file_path: str, view_mode_index: int, plain_text: str) -> Tuple[bool, str]:
        try:
            if view_mode_index == 1:
                with open(file_path, "w", encoding="utf-8") as f:
                    f.write(plain_text)
                self.current_file_path = file_path
                script_source_registry.remember(file_path, self.active_audio_files)
                self._set_dirty(False)
                return True, ""

            if not self._blocks:
                return False, "Không có khối phụ đề nào để lưu."

            ext = os.path.splitext(file_path)[1].lower().lstrip(".")
            fmt = ext if ext in ("srt", "vtt", "txt", "json") else "srt"

            # Luôn lọc bỏ metadata khi ghi file phụ đề chuẩn để không làm hỏng trình phát NLE
            import json
            clean_save_blocks = [b for b in self._blocks if not getattr(b, "is_header_metadata", False) and not b.is_metadata]
            parent_dir = os.path.dirname(file_path)
            if parent_dir and not os.path.exists(parent_dir):
                os.makedirs(parent_dir, exist_ok=True)

            with open(file_path, "w", encoding="utf-8") as f:
                if fmt == "srt":
                    SubtitleFormatter.to_srt(f, [b.to_dict() for b in clean_save_blocks])
                elif fmt == "vtt":
                    SubtitleFormatter.to_vtt(f, [b.to_dict() for b in clean_save_blocks])
                elif fmt == "txt":
                    # Xuất văn bản thuần túy sạch sẽ không kèm timecode để làm content/Word
                    clean_lines = [b.text.strip() for b in clean_save_blocks if b.text.strip()]
                    f.write("\n\n".join(clean_lines) + "\n")
                elif fmt == "json":
                    # Xuất cấu trúc JSON chuẩn có toạ độ thời gian từng mili-giây
                    payload = [
                        {
                            "index": i,
                            "start": b.start,
                            "end": b.end,
                            "start_ms": b.start_ms,
                            "end_ms": b.end_ms,
                            "duration_ms": b.duration_ms,
                            "text": b.text.strip()
                        }
                        for i, b in enumerate(clean_save_blocks, 1)
                    ]
                    json.dump(payload, f, ensure_ascii=False, indent=2)

            self.current_file_path = file_path
            script_source_registry.remember(file_path, self.active_audio_files)
            self._last_saved_state = [b.to_dict() for b in self._blocks]
            self._set_dirty(False)
            return True, fmt.upper()
        except Exception as e:
            return False, str(e)

    def eject_script(self) -> None:
        self._edit_anchor = None
        self._blocks = []
        self._blocks_version += 1
        self._cached_markers.clear()
        self._cached_starts.clear()
        self.current_file_path = None
        self.active_audio_files.clear()
        # has_content() xét cả bản gốc trong lịch sử: không xóa thì sau khi đóng vẫn bị coi là còn kịch bản
        self.history.reset_with_original(None)
        self._last_saved_state = None
        self._current_playback_block_idx = -1
        self._last_playback_pos_ms = -1
        self._last_cut_preview = (-1, -1, "", "")
        self.blocks_rendered.emit([])
        self.text_content_updated.emit("")
        self.timeline_updated.emit([])
        self.current_subtitle_text_changed.emit("")
        self.cut_preview_changed.emit(-1, -1, "", "", -1)
        self.info_updated.emit("Chưa mở kịch bản", "muted")
        self._set_dirty(False)

    def trigger_autosave(self) -> None:
        curr = [b.to_dict() for b in self._blocks]
        if not curr or curr == self._last_saved_state:
            return
        self._last_saved_state = curr
        target_path = (self.current_file_path or os.path.join(tempfile.gettempdir(), "untitled")) + ".autosave.json"
        QThreadPool.globalInstance().start(AtomicAutosaveTask(target_path, curr))

    # ---------------- Playback Synchronization ----------------
    def set_media_playing(self, playing: bool) -> None:
        """Tắt Smart Cut Preview khi media đang play; bật lại ngay khi dừng/scrub playhead."""
        playing = bool(playing)
        if self._is_media_playing == playing:
            return
        self._is_media_playing = playing
        self._update_cut_preview()

    def _update_cut_preview(self, pos_ms: int | None = None) -> None:
        """Tính trước điểm chia từ (Smart Cut Preview) tại vị trí playhead khi không đang play."""
        target_ms = self._last_playback_pos_ms if pos_ms is None else int(pos_ms)
        if self._is_media_playing or target_ms < 0 or not self._blocks:
            nxt = (-1, -1, "", "")
            emit_ms = -1
        else:
            res = SubtitleDocumentService.preview_split_at_time(self._blocks, target_ms)
            if res is None:
                nxt = (-1, -1, "", "")
                emit_ms = -1
            else:
                nxt = res
                emit_ms = target_ms
        if nxt != self._last_cut_preview:
            self._last_cut_preview = nxt
            self.cut_preview_changed.emit(nxt[0], nxt[1], nxt[2], nxt[3], emit_ms)

    def sync_audio_playback_position(self, pos_ms: int) -> None:
        self._last_playback_pos_ms = int(pos_ms)
        if not self._blocks or not self._cached_markers:
            self.current_subtitle_text_changed.emit("")
            self._update_cut_preview(-1)
            return

        idx = bisect.bisect_right(self._cached_starts, pos_ms) - 1
        matched_idx = -1

        if 0 <= idx < len(self._cached_markers):
            s_ms, e_ms = self._cached_markers[idx]
            if s_ms <= pos_ms <= e_ms:
                matched_idx = idx

        if matched_idx == -1 and (idx + 1) < len(self._cached_markers):
            s_ms, e_ms = self._cached_markers[idx + 1]
            if s_ms <= pos_ms <= e_ms:
                matched_idx = idx + 1

        if matched_idx != self._current_playback_block_idx:
            # Hàm chạy 60 lần/giây khi phát: chỉ lọc danh sách khối (O(N)) lúc câu thoại thật sự đổi
            clean_blocks = [b for b in self._blocks if not b.is_metadata and not getattr(b, "is_header_metadata", False)]
            self._current_playback_block_idx = matched_idx
            self.playback_highlight_changed.emit(matched_idx)
            cur_blk = clean_blocks[matched_idx] if (0 <= matched_idx < len(clean_blocks)) else None
            cur_text = cur_blk.text if (cur_blk is not None and not getattr(cur_blk, "disabled", False)) else ""
            self.current_subtitle_text_changed.emit(cur_text)

        self._update_cut_preview(pos_ms)

    def find_next(self, fstr: str, case: bool, reg: bool, current_selected: Set[int]) -> int:
        start = (list(current_selected)[0] + 1) if current_selected else 0
        return SubtitleDocumentService.find_next(self._blocks, fstr, start, case, reg)

    def replace_current(self, fstr: str, rstr: str, case: bool, reg: bool, target_idx: int) -> bool:
        if not (0 <= target_idx < len(self._blocks)):
            return False

        updated_subset, total, _ = SubtitleDocumentService.replace_all([self._blocks[target_idx]], fstr, rstr, case, reg)
        if total > 0:
            self.save_snapshot()
            self._blocks[target_idx] = updated_subset[0]
            self._apply_blocks(self._blocks)
            self.block_highlight_requested.emit(target_idx, True)
            return True
        return False

    def replace_all(self, fstr: str, rstr: str, case: bool, reg: bool) -> Tuple[int, List[int]]:
        self.save_snapshot()
        updated_blocks, count, modified = SubtitleDocumentService.replace_all(self._blocks, fstr, rstr, case, reg)
        if count > 0:
            self._apply_blocks(updated_blocks)
        return count, modified

    @staticmethod
    def transform_string_case(text: str, mode: str) -> str:
        """Biến đổi kiểu chữ (logic chung với CLI, nằm ở SubtitleDocumentService)."""
        return SubtitleDocumentService.transform_string_case(text, mode)

    def transform_text_case(self, mode: str, target_indices: Optional[Set[int]] = None) -> int:
        """
        [Typography Transformation Engine]:
        Chuyển đổi kiểu viết hoa tức thì 0ms, tích hợp bảo vệ Undo Snapshot.
        Hỗ trợ: 'line', 'title', 'upper', 'lower'.
        """
        if not self._blocks:
            return 0

        targets = target_indices if target_indices is not None else set(range(len(self._blocks)))
        changes = {}
        for idx in targets:
            block = self._blocks[idx] if 0 <= idx < len(self._blocks) else None
            if (
                block is None
                or block.is_metadata
                or getattr(block, "is_header_metadata", False)
                or getattr(block, "locked", False)
                or getattr(block, "disabled", False)
                or not block.text.strip()
            ):
                continue
            new_txt = self.transform_string_case(block.text, mode)
            if new_txt != block.text:
                changes[idx] = new_txt

        return self.replace_block_texts(changes)

    def replace_block_texts(self, changes: Dict[int, str]) -> int:
        """Thay chữ nhiều khối trong một bước hoàn tác, giữ mốc thời gian. Trả số khối đã đổi."""
        # Chỉ ghi lịch sử hoàn tác khi thật sự đổi: không thì Ctrl+Z "không làm gì"
        if changes:
            self.save_snapshot()
            for idx, new_txt in changes.items():
                self._blocks[idx].text = new_txt
                SubtitleDocumentService.sync_words_to_text(self._blocks[idx])
            self._apply_blocks(self._blocks)
        return len(changes)

    def snap_adjacent_blocks(self, max_gap_ms: int = 800, mode: str = "out",
                             target_indices: Optional[Set[int]] = None) -> int:
        """
        [Caption Snap Engine]:
        Nối hai caption liền nhau theo kiểu đã chọn: kéo đuôi khối trước ("out"),
        kéo đầu khối sau ("in"), hoặc chia đôi khoảng hở ("center").
        Khoảng lặng dài hơn max_gap_ms được giữ nguyên.
        """
        clean_blocks = [b for b in self._blocks if not getattr(b, "is_header_metadata", False) and not b.is_metadata]
        if not clean_blocks or len(clean_blocks) < 2:
            return 0

        new_blocks, count = SubtitleDocumentService.snap_adjacent_blocks(
            self._blocks, max_gap_ms=max_gap_ms, mode=mode, target_indices=target_indices
        )
        if count > 0:
            self.save_snapshot()
            self._apply_blocks(new_blocks)
        return count

    @property
    def is_rechunking(self) -> bool:
        return self._rechunk_job is not None

    def start_rechunk(self, audio_source=None, target_indices: Optional[Set[int]] = None, **params) -> bool:
        """
        Tái cấu trúc khối trên luồng phụ: giải mã + phân tích audio dài làm đứng giao diện vài giây.
        Kết quả về qua rechunk_finished. params: tham số của SubtitleDocumentService.rechunk_blocks.
        """
        if self._rechunk_job is not None or not self._blocks:
            return False

        if isinstance(audio_source, (list, tuple)):
            audio_list = [p for p in audio_source if os.path.exists(p)]
        elif isinstance(audio_source, str) and os.path.exists(audio_source):
            audio_list = [audio_source]
        else:
            audio_list = [p for p in self.active_audio_files if os.path.exists(p)]

        # Luồng phụ làm việc trên bản sao: người dùng vẫn sửa được khối trong lúc chờ (sửa tại chỗ trên object)
        work_blocks = [copy.copy(b) for b in self._blocks]
        targets = set(target_indices) if target_indices else None
        signals = FunctionTaskSignals(self)
        signals.finished.connect(self._on_rechunk_done)
        signals.failed.connect(self._on_rechunk_failed)
        self._rechunk_job = (signals, [b.to_dict() for b in self._blocks])
        QThreadPool.globalInstance().start(FunctionTask(
            lambda: SubtitleDocumentService.rechunk_blocks(work_blocks, audio_list, target_indices=targets, **params),
            signals))
        return True

    def _finish_rechunk_job(self) -> list:
        signals, snapshot = self._rechunk_job
        self._rechunk_job = None
        signals.deleteLater()
        return snapshot

    def _on_rechunk_done(self, result) -> None:
        from src.core.logger import logger
        snapshot = self._finish_rechunk_job()
        new_blocks, old_n, new_n = result
        logger.info(f"[Rechunk] UI nhận kết quả: old_n={old_n}, new_n={new_n}")
        if new_n == 0:
            self.rechunk_finished.emit(0, 0, "")
            return
        # Kết quả tính trên kịch bản lúc bấm: đã sửa / mở kịch bản khác trong lúc chờ thì áp vào sẽ ghi đè mất
        if [b.to_dict() for b in self._blocks] != snapshot:
            self.rechunk_finished.emit(0, 0, "Kịch bản đã thay đổi trong lúc xử lý nên kết quả bị bỏ qua.")
            return
        # Chỉ ghi lịch sử hoàn tác khi thật sự đổi: không đổi gì mà vẫn snapshot thì Ctrl+Z "không làm gì"
        self.save_snapshot()
        self._apply_blocks(new_blocks)
        self.rechunk_finished.emit(old_n, new_n, "")

    def _on_rechunk_failed(self, error) -> None:
        from src.core.logger import logger
        self._finish_rechunk_job()
        logger.error(f"[Rechunk] UI nhận lỗi: {error}")
        msg = f"{error} Kịch bản giữ nguyên." if isinstance(error, RechunkAudioError) else f"Lỗi tái cấu trúc: {error}"
        self.rechunk_finished.emit(0, 0, msg)

    def start_mms_align(self, audio_source=None, target_indices: Optional[Set[int]] = None) -> bool:
        """Căn lại mốc từng từ bằng MMS-300M trên luồng phụ cho đúng các khối chọn (không tách/gộp/đổi chữ)."""
        if self._rechunk_job is not None or not self._blocks:
            return False

        if isinstance(audio_source, (list, tuple)):
            audio_list = [p for p in audio_source if os.path.exists(p)]
        elif isinstance(audio_source, str) and os.path.exists(audio_source):
            audio_list = [audio_source]
        else:
            audio_list = [p for p in self.active_audio_files if os.path.exists(p)]

        work_blocks = [copy.copy(b) for b in self._blocks]
        targets = set(target_indices) if target_indices else None
        signals = FunctionTaskSignals(self)
        signals.finished.connect(self._on_mms_align_done)
        signals.failed.connect(self._on_mms_align_failed)
        self._rechunk_job = (signals, [b.to_dict() for b in self._blocks])
        QThreadPool.globalInstance().start(FunctionTask(
            lambda: SubtitleDocumentService.align_blocks_mms(work_blocks, audio_list, target_indices=targets),
            signals,
        ))
        return True

    def _on_mms_align_done(self, result) -> None:
        snapshot = self._finish_rechunk_job()
        new_blocks, aligned_count = result
        if aligned_count <= 0:
            self.mms_align_finished.emit(0, "")
            return
        if [b.to_dict() for b in self._blocks] != snapshot:
            self.mms_align_finished.emit(0, "Kịch bản đã thay đổi trong lúc căn mốc nên kết quả bị bỏ qua.")
            return
        self.save_snapshot()
        self._apply_blocks(new_blocks)
        self.mms_align_finished.emit(aligned_count, "")

    def _on_mms_align_failed(self, error) -> None:
        from src.core.logger import logger
        self._finish_rechunk_job()
        logger.error(f"[MMS Align] UI nhận lỗi: {error}")
        msg = f"{error} Kịch bản giữ nguyên." if isinstance(error, RechunkAudioError) else f"Lỗi căn lại mốc từng từ: {error}"
        self.mms_align_finished.emit(0, msg)

    def inject_regenerated_blocks(self, start_ms: int, end_ms: int, new_blocks: List[SubtitleBlock]) -> int:
        """Xóa các block cũ trong vùng [start_ms, end_ms] và chèn block AI mới vào (kèm bù trừ timestamp)."""
        shifted_new = []
        for nb in new_blocks:
            shifted_s = nb.start_ms + start_ms
            shifted_e = nb.end_ms + start_ms
            
            shifted_words = None
            if nb.words:
                shifted_words = []
                for w in nb.words:
                    shifted_words.append(Word(
                        start=w.start + start_ms/1000.0,
                        end=w.end + start_ms/1000.0,
                        word=w.word
                    ))
                    
            shifted_new.append(SubtitleBlock(
                start=SubtitleBlock.ms_to_srt_time(shifted_s),
                end=SubtitleBlock.ms_to_srt_time(shifted_e),
                text=nb.text,
                is_metadata=nb.is_metadata,
                words=shifted_words,
                words_source=getattr(nb, "words_source", "") if shifted_words else "",
                source=getattr(nb, "source", ""),
            ))
        return self.replace_blocks_in_range(start_ms, end_ms, shifted_new)

    def replace_blocks_in_range(self, start_ms: int, end_ms: int, new_blocks: List[SubtitleBlock]) -> int:
        """Thay các block trong [start_ms, end_ms] bằng new_blocks (đã ở giờ timeline), một bản Undo."""
        return self.replace_blocks_in_ranges([(start_ms, end_ms)], new_blocks)

    def replace_blocks_in_ranges(self, ranges: list, new_blocks: List[SubtitleBlock]) -> int:
        """Như replace_blocks_in_range cho nhiều vùng cùng lúc (tạo phụ đề các vùng ngôn ngữ), vẫn một bản Undo."""
        self.save_snapshot()
        kept_blocks = [
            b for b in self._blocks
            if getattr(b, "is_header_metadata", False) or b.is_metadata
            or all(b.end_ms <= s or b.start_ms >= e for s, e in ranges)
        ]
        combined = kept_blocks + list(new_blocks)
        combined.sort(key=lambda x: (0 if getattr(x, "is_header_metadata", False) or x.is_metadata else 1, x.start_ms))
        self._apply_blocks(combined)
        return len(new_blocks)

    def apply_ai_corrected_blocks(self, new_blocks: List[SubtitleBlock]) -> None:
        """Áp dụng kết quả AI (LLM) sửa phụ đề theo Marker Comment với một bước Undo duy nhất."""
        self.save_snapshot()
        self._apply_blocks(list(new_blocks))

    def duplicate_blocks(self, copies: list) -> int:
        """
        Alt+kéo câu trên timeline: thêm bản sao (chỉ số theo khối không metadata, start ms, end ms), một bản Undo.
        Bỏ mốc từng chữ (chữ của bản gốc khớp âm thanh ở chỗ cũ, sai ở chỗ mới) và nguồn clip (bản sao có thể nằm
        trên clip khác: để trống thì lưu kịch bản tự suy clip theo vị trí).
        """
        clean = self._clean_indices()
        new_blocks = []
        for idx, s_ms, e_ms in copies:
            if 0 <= idx < len(clean):
                src = self._blocks[clean[idx]]
                blk = SubtitleBlock.from_seconds(s_ms / 1000.0, e_ms / 1000.0, src.text)
                blk.disabled = bool(src.disabled)
                new_blocks.append(blk)
        if not new_blocks:
            return 0
        self.save_snapshot()
        combined = self._blocks + new_blocks
        combined.sort(key=lambda x: (0 if getattr(x, "is_header_metadata", False) or x.is_metadata else 1, x.start_ms))
        self._apply_blocks(combined)
        return len(new_blocks)

    def paste_blocks(self, items: list) -> int:
        """Ctrl+V trên timeline: chèn các khối phụ đề (start_ms, end_ms, text, disabled) thành 1 bước Undo."""
        new_blocks = []
        for s_ms, e_ms, text, disabled in items:
            blk = SubtitleBlock.from_seconds(s_ms / 1000.0, e_ms / 1000.0, text)
            blk.disabled = bool(disabled)
            new_blocks.append(blk)
        if not new_blocks:
            return 0
        self.save_snapshot()
        combined = self._blocks + new_blocks
        combined.sort(key=lambda x: (0 if getattr(x, "is_header_metadata", False) or x.is_metadata else 1, x.start_ms))
        self._apply_blocks(combined)
        return len(new_blocks)

    def add_caption_block(self, start_ms: int, end_ms: int, text: str = "") -> int:
        """Thêm 1 khối phụ đề mới theo khoảng [start_ms, end_ms] (tạo 1 bước Undo), trả về chỉ số clean_index."""
        s_ms = max(0, int(min(start_ms, end_ms)))
        e_ms = max(0, int(max(start_ms, end_ms)))
        if e_ms <= s_ms:
            return -1
        self.save_snapshot()
        blk = SubtitleBlock.from_seconds(s_ms / 1000.0, e_ms / 1000.0, text)
        combined = self._blocks + [blk]
        combined.sort(key=lambda x: (0 if getattr(x, "is_header_metadata", False) or x.is_metadata else 1, x.start_ms))
        self._apply_blocks(combined)
        clean_idx = 0
        for item in self._blocks:
            if getattr(item, "is_header_metadata", False) or item.is_metadata:
                continue
            if item is blk:
                return clean_idx
            clean_idx += 1
        return -1

    def _clean_indices(self) -> List[int]:
        """Vị trí thật của các khối không phải metadata (thứ tự khớp khối trên timeline)."""
        return [i for i, b in enumerate(self._blocks) if not b.is_metadata and not getattr(b, "is_header_metadata", False)]

    def shift_blocks_in_range(self, start_ms: int, end_ms: int, delta_ms: int, source: str = "",
                              extra_indices=()) -> int:
        """
        Dời theo clip vừa kéo: câu của clip `source` (câu chưa rõ nguồn thì xét tâm nằm trong [start_ms, end_ms)),
        cộng các câu đang chọn trên timeline (extra_indices, chỉ số theo khối không metadata), mỗi câu dời đúng một lần.
        """
        return self.shift_clip_blocks([(start_ms, end_ms, source)], delta_ms, extra_indices)

    def shift_clip_blocks(self, owners: list, delta_ms: int, extra_indices=()) -> int:
        """
        Kéo nhóm trên timeline: câu của mọi clip trong owners [(start, end, source)] cùng câu đang chọn
        dời delta_ms, mỗi câu đúng một lần (câu đang chọn có thể chính là câu của clip được kéo), một bản Undo.
        """
        return self._retime_blocks(owners, 1.0, delta_ms, extra_indices) if delta_ms else 0

    def rescale_blocks_in_range(self, anchor_ms: int, end_ms: int, factor: float, source: str = "") -> int:
        """Clip đổi tốc độ (giữ mốc đầu): câu của clip co/giãn quanh anchor_ms theo factor = tốc độ cũ / tốc độ mới."""
        return self._retime_blocks([(anchor_ms, end_ms, source)], factor, anchor_ms * (1.0 - factor))

    def delete_timeline_items(self, owners: list, clean_indices) -> int:
        """
        Delete trên timeline: bỏ câu đang chọn trên C1 (chỉ số theo khối không metadata) cùng câu của các clip đã
        gỡ (owners = [(start, end, nguồn)] của clip đã liên kết, xem _owned_mask). Một bản Undo.
        """
        mask = [False] * len(self._blocks)
        for start_ms, end_ms, source in owners:
            mask = [a or b for a, b in zip(mask, self._owned_mask(start_ms, end_ms, source))]
        clean = self._clean_indices()
        for i in clean_indices:
            if 0 <= i < len(clean):
                mask[clean[i]] = True
        removed = sum(mask)
        if removed:
            self.save_snapshot()
            self._apply_blocks([b for b, hit in zip(self._blocks, mask) if not hit])
        return removed

    def remove_clip_blocks(self, start_ms: int, end_ms: int, source: str = "") -> int:
        """Clip rời track lời thoại: bỏ câu của nó khỏi kịch bản (file phụ đề trên đĩa giữ bản đã lưu)."""
        owned = self._owned_mask(start_ms, end_ms, source)
        removed = sum(owned)
        if removed:
            self.save_snapshot()
            self._apply_blocks([b for b, o in zip(self._blocks, owned) if not o])
        return removed

    def assign_block_sources(self, clean_indices, source: str) -> int:
        """Liên kết: các câu đang chọn trở thành câu của clip `source` (lưu về file phụ đề của clip đó)."""
        clean = self._clean_indices()
        targets = [clean[i] for i in clean_indices if 0 <= i < len(clean)]
        if not targets:
            return 0
        self.save_snapshot()
        for i in targets:
            self._blocks[i].source = source
        event_bus.script_modified.emit()
        return len(targets)

    def _owned_mask(self, start_ms: int, end_ms: int, source: str) -> List[bool]:
        from src.core.sequence import media_key
        key = media_key(source) if source else ""
        mask = []
        for b in self._blocks:
            if b.is_metadata or getattr(b, "is_header_metadata", False):
                mask.append(False)
            elif b.source and key:
                mask.append(media_key(b.source) == key)
            else:
                mask.append(start_ms <= (b.start_ms + b.end_ms) // 2 < end_ms)
        return mask

    def _retime_blocks(self, owners: list, factor: float, offset_ms: float, extra_indices=()) -> int:
        """
        Giờ mới = giờ cũ * factor + offset_ms cho câu thuộc clip (xem _owned_mask) và câu trong extra_indices,
        kèm mốc từng từ (shift_words) để rechunk/cắt khối sau đó vẫn khớp lời nói. Một bản Undo.
        """
        mask = [False] * len(self._blocks)
        for start_ms, end_ms, source in owners:
            mask = [a or b for a, b in zip(mask, self._owned_mask(start_ms, end_ms, source))]
        clean = self._clean_indices()
        for i in extra_indices:
            if 0 <= i < len(clean):
                mask[clean[i]] = True
        moved = 0
        result = []
        for b, hit in zip(self._blocks, mask):
            if hit:
                b = SubtitleBlock(
                    start=SubtitleBlock.ms_to_srt_time(max(0, int(round(b.start_ms * factor + offset_ms)))),
                    end=SubtitleBlock.ms_to_srt_time(max(0, int(round(b.end_ms * factor + offset_ms)))),
                    text=b.text,
                    is_metadata=b.is_metadata,
                    words=shift_words(b.words, offset_ms / 1000.0, 1.0 / factor),
                    words_source=getattr(b, "words_source", "") if b.words else "",
                    source=b.source,
                    locked=b.locked,
                    disabled=b.disabled,
                )
                moved += 1
            result.append(b)
        if moved:
            self.save_snapshot()
            result.sort(key=lambda x: (0 if getattr(x, "is_header_metadata", False) or x.is_metadata else 1, x.start_ms))
            self._apply_blocks(result)
        return moved

