# -*- coding: utf-8 -*-
import os
import bisect
from PySide6.QtWidgets import QFrame, QVBoxLayout, QSizePolicy
from PySide6.QtCore import Signal
from src.ui.components.video_preview import VideoPreviewWidget
from src.ui.components.audio_station_bar import AudioStationBar
from src.ui.components.visual_timeline import VisualTimelineCanvas
from src.core.logger import logger


class MediaStudioPanel(QFrame):
    """
    Composite Component Hợp nhất Media Studio chuẩn DaVinci Resolve:
    - Trọng tâm Video & Audio Monitor trung tâm chiếm diện tích cực đại.
    - Tích hợp Engine phát hiện Playhead Subtitle chuẩn xác O(log N).
    - Tự động theo vết Playhead để highlight clip đang phát trên Media Pool.
    """
    playback_position_changed = Signal(int)
    playback_state_changed = Signal(bool)
    seek_requested = Signal(int)
    active_clip_changed = Signal(str)
    block_hovered = Signal(int)
    block_unhovered = Signal()
    block_selected = Signal(int)
    audio_loaded = Signal(str, int)
    subtitle_range_changed = Signal(int, int, int)
    subtitles_batch_changed = Signal(list)
    blocks_duplicated = Signal(object)
    blocks_pasted = Signal(object)
    caption_block_created = Signal(int, int)
    blocks_moved_to_track = Signal(object, object, bool)
    clips_moved = Signal(object, int, object, str)
    link_requested = Signal(object, object, bool)
    clips_added = Signal(object)
    selection_deleted = Signal(object, object)
    clip_speed_changed = Signal(object, float, int)
    blocks_lock_changed = Signal(list, bool)
    blocks_disabled_changed = Signal(list, bool)
    timeline_changed = Signal()              # Thay đổi cấu trúc timeline (nạp/thêm/khôi phục)
    preview_files_dropped = Signal(list)     # Kéo thả Media / Phụ đề vào Video Preview
    files_dropped_to_pool = Signal(list)     # Tự nạp file kéo vào Timeline vào Media Pool
    caption_dropped = Signal(list, object)   # Kéo thả file phụ đề (.srt/.vtt) vào Timeline
    caption_track_focused = Signal(object)   # Bấm focus vào một track phụ đề (C1/C2...)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMinimumWidth(440)
        self.setObjectName("mediaStudioContainer")

        self._parsed_subtitles: list[tuple[int, int, str]] = []
        self._cached_starts: list[int] = []
        self._last_active_sub_idx: int = -1
        self._last_active_clip_path: str = ""
        self._current_clip_start_ms: int = -1
        self._current_clip_end_ms: int = -1

        self._build_ui()
        self._wire_internal_signals()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        self.video_preview = VideoPreviewWidget(self)
        self.video_preview.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        layout.addWidget(self.video_preview, 1)

        self.audio_station = AudioStationBar(self)
        self.audio_station.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        layout.addWidget(self.audio_station, 0)

        self.audio_station.set_video_output(self.video_preview.video_output_widget)
        self.audio_station.audio_engine.set_video_blank_callback(self.video_preview.set_video_blank)

    def _wire_internal_signals(self):
        self.audio_station.playback_position_changed.connect(self._on_playhead_advanced)
        self.audio_station.playback_position_changed.connect(self.playback_position_changed.emit)
        self.audio_station.playback_state_changed.connect(self.playback_state_changed.emit)
        self.audio_station.seek_requested.connect(self._on_playhead_advanced)
        self.audio_station.seek_requested.connect(self.seek_requested.emit)
        self.audio_station.block_hovered.connect(self.block_hovered.emit)
        self.audio_station.block_unhovered.connect(self.block_unhovered.emit)
        self.audio_station.block_selected.connect(self.block_selected.emit)

        self.audio_station.audio_loaded.connect(self._on_audio_loaded_internal)

        timeline_canvas = self.audio_station.findChild(VisualTimelineCanvas)
        if timeline_canvas:
            timeline_canvas.subtitle_range_changed.connect(self.subtitle_range_changed.emit)
            timeline_canvas.subtitles_batch_changed.connect(self.subtitles_batch_changed.emit)
            timeline_canvas.blocks_duplicated.connect(self.blocks_duplicated.emit)
            timeline_canvas.blocks_pasted.connect(self.blocks_pasted.emit)
            timeline_canvas.caption_block_created.connect(self.caption_block_created.emit)
            timeline_canvas.blocks_moved_to_track.connect(self.blocks_moved_to_track.emit)
        self.audio_station.subtitles_batch_changed.connect(self.subtitles_batch_changed.emit)
        self.audio_station.clips_moved.connect(self._on_timeline_layout_changed)
        self.audio_station.clips_moved.connect(self.clips_moved.emit)
        self.audio_station.link_requested.connect(self.link_requested.emit)
        self.audio_station.clips_added.connect(self._on_timeline_layout_changed)
        self.audio_station.selection_deleted.connect(self._on_timeline_layout_changed)
        self.audio_station.selection_deleted.connect(self.selection_deleted.emit)
        self.audio_station.clips_added.connect(self.clips_added.emit)
        self.audio_station.clip_speed_changed.connect(self._on_timeline_layout_changed)
        self.audio_station.clip_speed_changed.connect(self.clip_speed_changed.emit)
        self.audio_station.blocks_lock_changed.connect(self.blocks_lock_changed.emit)
        self.audio_station.blocks_disabled_changed.connect(self.blocks_disabled_changed.emit)
        self.audio_station.files_dropped_to_pool.connect(self.files_dropped_to_pool.emit)
        self.audio_station.caption_dropped.connect(self.caption_dropped.emit)
        self.audio_station.caption_track_focused.connect(self.caption_track_focused.emit)
        self.video_preview.files_dropped.connect(self.preview_files_dropped.emit)
        if hasattr(self.audio_station, "btn_fullscreen"):
            self.audio_station.btn_fullscreen.clicked.connect(self.video_preview.toggle_fullscreen)
            self.video_preview.fullscreen_changed.connect(self._sync_fullscreen_button)
        if timeline_canvas:
            timeline_canvas.track_state_changed.connect(self._refresh_subtitle_preview_visibility)

    def _sync_fullscreen_button(self, is_fullscreen: bool):
        btn = getattr(self.audio_station, "btn_fullscreen", None)
        if btn is None:
            return
        from src.ui.icons import get_icon
        btn.setIcon(get_icon("fullscreen_exit" if is_fullscreen else "fullscreen", "#48484a", 14))
        btn.setToolTip("Thoát toàn màn hình (F / Esc)" if is_fullscreen else "Toàn màn hình khung xem (F / F11)")

    def _on_timeline_layout_changed(self, *_args):
        # Cache khoảng clip đang phát đã cũ sau khi clip đổi chỗ
        self._current_clip_start_ms = -1
        self._current_clip_end_ms = -1
        self._last_active_clip_path = ""

    def toggle_timeline_fit(self):
        self.audio_station.timeline_canvas.toggle_fit_zoom()

    def toggle_timeline_snap(self):
        self.audio_station.timeline_canvas.toggle_snap()

    def set_timeline_tool(self, tool: str):
        self.audio_station.timeline_canvas.set_tool(tool)

    def set_timeline_edit_locked(self, locked: bool, reason: str = ""):
        self.audio_station.timeline_canvas.set_edit_locked(locked, reason)

    def open_clip_speed_dialog(self) -> bool:
        """Ctrl+F theo ngữ cảnh: True nếu đang chọn clip trên timeline (đã mở hộp tốc độ)."""
        return self.isVisible() and self.audio_station.timeline_canvas.open_speed_dialog()

    @property
    def timeline_sequence(self):
        return self.audio_station.timeline_canvas.sequence

    def timeline_media_paths(self) -> list[str]:
        """Media lời thoại (track A1) theo thời gian: nguồn của kịch bản; A2+ là nhạc nền/B-roll, không có phụ đề."""
        return self.timeline_sequence.dialogue_paths()

    def _on_playhead_advanced(self, pos_ms: int):
        """Bắt đúng câu thoại tại Playhead (O(log N)) và xác định clip đang phát để highlight Media Pool."""
        if pos_ms == getattr(self, "_last_advanced_pos_ms", -1):
            return
        self._last_advanced_pos_ms = pos_ms
        # 1. Đồng bộ câu thoại phụ đề sang Video Preview
        if self._parsed_subtitles and self._cached_starts:
            idx = bisect.bisect_right(self._cached_starts, pos_ms) - 1
            matched_idx = -1

            if 0 <= idx < len(self._parsed_subtitles):
                s_ms, e_ms, _ = self._parsed_subtitles[idx]
                if s_ms <= pos_ms <= e_ms:
                    matched_idx = idx

            if matched_idx == -1 and (idx + 1) < len(self._parsed_subtitles):
                s_ms, e_ms, _ = self._parsed_subtitles[idx + 1]
                if s_ms <= pos_ms <= e_ms:
                    matched_idx = idx + 1

            if matched_idx != self._last_active_sub_idx:
                self._last_active_sub_idx = matched_idx
                if 0 <= matched_idx < len(self._parsed_subtitles):
                    matched_text = self._parsed_subtitles[matched_idx][2]
                    self.video_preview.set_subtitle_text(matched_text)
                else:
                    self.video_preview.set_subtitle_text("")

        # 2. Xác định clip đang phát trên Media Pool (Interval Caching O(1))
        if self._current_clip_start_ms <= pos_ms <= self._current_clip_end_ms and self._last_active_clip_path:
            return

        canvas = getattr(self.audio_station, "timeline_canvas", None)
        if canvas and canvas.clip_segments:
            matched_clip = ""
            matched_start = -1
            matched_end = -1
            for seg in canvas.clip_segments:
                s_ms = seg.get("start_ms", 0)
                e_ms = seg.get("end_ms", 0)
                if s_ms <= pos_ms <= e_ms:
                    matched_clip = seg.get("path", "")
                    matched_start = s_ms
                    matched_end = e_ms
                    break

            self._current_clip_start_ms = matched_start
            self._current_clip_end_ms = matched_end

            if matched_clip and matched_clip != self._last_active_clip_path:
                self._last_active_clip_path = matched_clip
                self.active_clip_changed.emit(matched_clip)

    def _on_audio_loaded_internal(self, audio_path: str, duration_ms: int):
        from src.core.logger import logger
        logger.info(f"[MediaStudio] Kênh âm thanh đã sẵn sàng: '{os.path.basename(audio_path)}' ({duration_ms}ms, has_video={self.audio_station.has_video})")
        self.video_preview.set_has_video(
            has_video=self.audio_station.has_video,
            file_name=audio_path
        )
        self.audio_loaded.emit(audio_path, duration_ms)

    @property
    def is_loaded(self) -> bool:
        return self.audio_station.is_loaded

    # ---------------- Timeline (1 Project = 1 Timeline) ----------------
    def set_timeline_clips(self, paths: list[str]):
        """Nạp danh sách clip nối đuôi lên timeline duy nhất (V1/A1)."""
        from src.ui.components.audio_station_bar import AudioStationBar
        seq = self.timeline_sequence
        valid = [p for p in (paths or []) if os.path.exists(p)]
        seq.set_media_clips(AudioStationBar._build_clip_segments(valid))
        self.open_sequence(seq)
        return seq

    def open_sequence(self, seq):
        self._on_timeline_layout_changed()
        self.set_subtitle_blocks([])
        self.audio_station.open_sequence(seq)
        self.timeline_changed.emit()

    def append_to_timeline(self, paths: list[str]) -> bool:
        """Thêm clip vào cuối timeline hiện tại (nếu đang trống thì nạp thẳng)."""
        seq = self.timeline_sequence
        if not seq.all_clips():
            self.set_timeline_clips(paths)
            return True
        self.audio_station._on_media_dropped(paths, seq.end_ms(), None, import_to_pool=False)
        self.timeline_changed.emit()
        return True

    def replace_timeline(self, seq):
        """Mở dự án / dự án mới: thay toàn bộ timeline hiện tại bằng `seq`."""
        active_paths = {c["path"] for c in seq.all_clips() if c.get("path")}
        self.audio_station.timeline_canvas.prune_clip_peaks(active_paths)
        self.open_sequence(seq)

    def restore_sequence_state(self, snapshot):
        """Hoàn tác timeline: chép trạng thái snapshot vào timeline đang mở, giữ nguyên vị trí playhead."""
        seq = self.timeline_sequence
        canvas = self.audio_station.timeline_canvas
        saved_pos = int(getattr(canvas, "current_pos_ms", 0) or 0)
        old_fp = self.audio_station.playback_fingerprint(seq)
        saved_cap_blocks = {
            (t.name, getattr(t, "caption_source", "")): list(getattr(t, "subtitle_blocks", []) or [])
            for t in seq.tracks if t.kind == "caption" and getattr(t, "subtitle_blocks", None)
        }
        for attr in ("name", "tracks", "caption_main", "video_main", "audio_main", "active_caption_track", "_counters",
                     "edited", "markers", "markers_enabled", "markers_targeted", "markers_locked", "markers_synced", "in_out_synced"):
            setattr(seq, attr, getattr(snapshot, attr))
        for t in seq.tracks:
            if t.kind == "caption" and not getattr(t, "subtitle_blocks", None):
                prev_blks = saved_cap_blocks.get((t.name, getattr(t, "caption_source", "")))
                if prev_blks:
                    t.subtitle_blocks = list(prev_blks)
        self._on_timeline_layout_changed()
        canvas.set_sequence(seq)
        new_fp = self.audio_station.playback_fingerprint(seq)
        if seq.all_clips():
            total = max(1000, seq.end_ms())
            if new_fp != old_fp:
                self.audio_station.rebuild_playback()
            else:
                canvas.set_duration(total, keep_view=True)
                canvas.clip_segments = seq.all_clips()
                canvas.refresh_layout()
                canvas.set_position(min(saved_pos, total))
        else:
            canvas.set_duration(60000, keep_view=True)
            canvas.set_position(min(saved_pos, 60000))
        self._refresh_subtitle_preview_visibility()
        self.timeline_changed.emit()

    def _refresh_subtitle_preview_visibility(self):
        if hasattr(self, "_last_blocks_data"):
            self.set_subtitle_blocks(self._last_blocks_data)

    def toggle_play(self):
        self.audio_station.toggle_play()

    def pause(self):
        self.audio_station.pause()

    def seek(self, ms: int):
        self.audio_station.seek(ms)
        self._on_playhead_advanced(ms)

    def set_subtitle_blocks(self, blocks_data: list):
        self._last_blocks_data = blocks_data
        active_cap = self.audio_station.timeline_canvas._active_caption_track()
        if blocks_data is not None and blocks_data is not active_cap.subtitle_blocks:
            active_cap.subtitle_blocks = list(blocks_data)
        self.audio_station.set_subtitle_blocks(blocks_data)
        if not blocks_data or getattr(active_cap, "hidden", False):
            self._parsed_subtitles.clear()
            self._cached_starts.clear()
            self._last_active_sub_idx = -1
            self._last_advanced_pos_ms = -1
            self.video_preview.set_subtitle_text("")
            return

        new_parsed = []
        for b in blocks_data:
            s_ms = 0
            e_ms = 0
            txt = ""
            if isinstance(b, (tuple, list)):
                if len(b) >= 2:
                    s_ms = int(b[0])
                    e_ms = int(b[1])
                    txt = str(b[2]).strip() if len(b) >= 3 else ""
            elif isinstance(b, dict):
                if b.get("is_metadata") or b.get("metadata_block") or b.get("disabled"):
                    continue
                txt = str(b.get("text", "")).strip()
                if "start_ms" in b and "end_ms" in b:
                    s_ms = int(b["start_ms"])
                    e_ms = int(b["end_ms"])
                else:
                    from src.core.types import SubtitleBlock
                    raw_s = b.get("start", 0)
                    raw_e = b.get("end", 0)
                    s_ms = SubtitleBlock.srt_time_to_ms(raw_s) if isinstance(raw_s, str) else int(float(raw_s) * 1000)
                    e_ms = SubtitleBlock.srt_time_to_ms(raw_e) if isinstance(raw_e, str) else int(float(raw_e) * 1000)
            elif hasattr(b, "start_ms") and hasattr(b, "end_ms"):
                if getattr(b, "is_metadata", False) or getattr(b, "is_header_metadata", False) or getattr(b, "disabled", False):
                    continue
                s_ms = int(b.start_ms)
                e_ms = int(b.end_ms)
                txt = getattr(b, "text", "").strip()

            if e_ms > s_ms and txt:
                new_parsed.append((s_ms, e_ms, txt))

        if new_parsed:
            self._parsed_subtitles = new_parsed
            self._parsed_subtitles.sort(key=lambda item: item[0])
            self._cached_starts = [item[0] for item in self._parsed_subtitles]
            self._last_active_sub_idx = -1
            self._last_advanced_pos_ms = -1
            cur_pos = int(getattr(self.audio_station.timeline_canvas, "current_pos_ms", 0) or 0)
            self._on_playhead_advanced(cur_pos)
        else:
            self._parsed_subtitles.clear()
            self._cached_starts.clear()
            self._last_active_sub_idx = -1
            self._last_advanced_pos_ms = -1
            self.video_preview.set_subtitle_text("")

    def set_preview_subtitle_text(self, text: str):
        self.video_preview.set_subtitle_text(text)

    def set_cut_preview(self, preview: tuple[str, str, int] | None):
        self.audio_station.set_cut_preview(preview)

    def set_highlight_range(self, start_ms: int, end_ms: int, auto_pan: bool = False):
        self.audio_station.set_highlight_range(start_ms, end_ms, auto_pan=auto_pan)

    def clear_highlight_range(self):
        self.audio_station.clear_highlight_range()

    def close_studio(self):
        self._current_clip_start_ms = -1
        self._current_clip_end_ms = -1
        self._last_active_clip_path = ""
        self.set_subtitle_blocks([])
        self.audio_station.close_station()
        self.video_preview.set_has_video(False)
        self.video_preview.set_subtitle_text("")
