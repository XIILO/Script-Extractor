# -*- coding: utf-8 -*-
import time
from bisect import bisect_left
from PySide6.QtWidgets import QWidget, QToolTip
from PySide6.QtCore import Qt, Signal, QPointF, QRectF, QRect, QEvent, QTimer
from PySide6.QtGui import (
    QPainter, QColor, QPen, QBrush, QLinearGradient, QPainterPath, QPolygonF, QImage, QPixmap, QTransform, QMouseEvent, QFont
)
from src.core.event_bus import event_bus
from src.ui.theme_manager import theme
from src.ui.shortcut_engine import clean_modifiers
from src.core.sequence import Sequence, Track, TRACK_LABEL, set_active_sequence, clip_speed, media_key
from src.processors.acoustic_aligner import block_tokens
from src.ui.components.marker_dialog import MARKER_COLORS
from src.ui.refresh_rate import (
    frame_interval_ms,
    emit_period_sec,
    configure_precise_timer,
    bind_screen_refresh_listener,
)


class VisualTimelineCanvas(QWidget):
    """
    Canvas PySide6 render Dạng sóng âm thanh Studio DAW chuyên nghiệp (Dual-Layer RMS & Peak Waveform).
    - Nhiều track theo Sequence (như Premiere): thước đo, các track phụ đề C*, video V*, âm thanh A*.
      C1 chứa khối phụ đề đang biên tập; A1 chứa các clip kèm sóng âm của bản mixdown.
    - Biên độ sóng âm thấp gọn chuẩn mực (Headroom 65%), nhấp nhô sắc nét tự nhiên, chống clipping cụt đầu.
    - Hardware Blitting với Cached Pixmap O(1) đạt 60fps mượt mà.
    - Hỗ trợ Hold & Drag Trim trực quan mốc thời gian phụ đề kèm Tự động Chống Chèn / Trùng lấn.
    """
    position_changed = Signal(int)
    zoom_changed = Signal(float)

    block_hovered = Signal(int)
    block_unhovered = Signal()
    block_selected = Signal(int)
    caption_text_edit_requested = Signal(int, object)  # (chỉ số câu sạch, QRect toàn cục để neo hộp sửa)
    subtitle_range_changed = Signal(int, int, int)
    subtitles_batch_changed = Signal(list)
    tracks_changed = Signal()
    # Tín hiệu mang dict clip khai báo `object`: kiểu `list` làm PySide chép từng dict sang QVariant, nơi nhận
    # sửa (tốc độ, liên kết) vào bản sao chứ không phải clip trên sequence.
    # ([(clip, start cũ ms)], độ dời ms, chỉ số câu C1 đang chọn dời cùng, "entered"/"left" A1 hoặc "")
    clips_moved = Signal(object, int, object, str)
    media_dropped = Signal(list, int, object)    # (đường dẫn, mốc thả ms, track dưới chuột hoặc None)
    clip_speed_requested = Signal(object, float)    # (các clip, tốc độ mới)
    link_requested = Signal(object, object, bool)     # (clip A1, chỉ số câu C1 đang chọn, True = liên kết / False = huỷ)
    tool_changed = Signal(str)
    edit_begin = Signal()
    generate_clips_requested = Signal(object)    # list[path]: tạo (lại) phụ đề trọn clip A1 đang chọn
    generate_regions_requested = Signal(object, object)  # (list[path], mã ngôn ngữ hoặc None = mọi vùng)
    selection_deleted = Signal(object, object)  # ([(clip đã gỡ, từng nằm trên A1)], chỉ số câu C1 đang chọn): Delete
    blocks_duplicated = Signal(object)  # list[(chỉ số câu gốc, start ms, end ms)]: Alt+kéo câu C1 = nhân bản
    blocks_pasted = Signal(object)      # list[(start_ms, end_ms, text, disabled)]: Ctrl+V dán câu C1 tại playhead
    markers_changed = Signal()  # Thêm / sửa / dời / xoá marker: lịch sử hoàn tác chốt bước
    export_requested = Signal(object, object, str, bool)  # (in ms, out ms) hoặc (None, None) = toàn bộ; srt/vtt/txt; dời gốc về 0
    export_media_requested = Signal(str, object, object, object)  # (mode, in_ms, out_ms, target_clips)
    export_blocks_requested = Signal(object, str, bool)  # (block_indices: set[int], fmt, dời gốc về 0)
    export_clip_with_captions_requested = Signal(object, object, object)  # (in ms, out ms, target_clips): video + .srt khớp
    generate_in_out_requested = Signal(int, int)  # (in ms, out ms): tạo phụ đề vùng In/Out theo ngôn ngữ ở Cài đặt
    generate_marker_region_requested = Signal(int, int, str)  # (in ms, out ms, comment/prompt)
    ai_fix_markers_requested = Signal(list)  # list[{'start_ms', 'end_ms', 'name', 'note'}]
    split_media_in_out_requested = Signal(int, int)  # (in ms, out ms): tách khúc media gốc không render lại
    language_region_requested = Signal(int, int, object)  # (in ms, out ms, mã ngôn ngữ hoặc None = xoá vùng)   # Bắt đầu một tương tác có thể sửa timeline: lịch sử hoàn tác chụp trạng thái trước
    track_state_changed = Signal()                # Tắt tiếng/ẩn/khoá/target track: cần dựng lại phần phát / lưu lịch sử
    caption_track_focused = Signal(object)        # Track phụ đề vừa được bấm focus (C1/C2...)
    blocks_moved_to_track = Signal(object, object, bool)  # (target_track, [(src_idx, new_s, new_e), ...], copy_mode)
    blocks_lock_changed = Signal(list, bool)      # (danh sách chỉ số câu, locked): đồng bộ sang ViewModel kịch bản
    blocks_disabled_changed = Signal(list, bool)  # (danh sách chỉ số câu, disabled): đồng bộ sang ViewModel kịch bản
    clips_trimmed = Signal()                      # Trim hoặc bật/tắt clip: dựng lại phần phát & lưu lịch sử
    snap_toggled = Signal(bool)                   # Đồng bộ trạng thái bật/tắt hít nam châm với thanh công cụ
    caption_action_requested = Signal(str, object, str)  # (action, target_indices: set[int] | None, scope_label_or_key)
    caption_block_created = Signal(int, int)      # (start_ms, end_ms): tạo khối phụ đề mới từ phím 1 (In) -> 3 (Out)

    SPEED_PRESETS = (0.5, 0.75, 1.0, 1.25, 1.5, 2.0)
    # Như Premiere: V = chọn, A = chọn theo track về sau, Shift+A = về trước (Shift+bấm: chỉ một track)
    TOOLS = ("select", "track_fwd", "track_bwd")

    # Mọi track dùng chung trục thời gian toàn cục nên chỉ khác nhau ở vùng y, không đổi dữ liệu
    RULER_HEIGHT = 20.0
    MARKER_LANE_HEIGHT = 16.0    # Dải riêng ngay dưới thước đo cho marker của sequence (tránh đè đầu kim playhead)
    HEADER_HEIGHT = RULER_HEIGHT + 1.0 + MARKER_LANE_HEIGHT
    CLIP_MARKER_HEIGHT = 8.0     # Dải mép dưới mỗi khối clip cho clip marker (tránh đè tên clip ở mép trên)
    CLIP_NAME_HEIGHT = 14.0      # Dải tên clip ở đầu mỗi khối clip trên track âm thanh
    TRACK_HEIGHT = {"caption": 26.0, "video": 30.0, "audio": 40.0}
    MAIN_AUDIO_HEIGHT = 72.0     # A1 cao hơn vì chứa sóng âm
    SNAP_THRESHOLD_PX = 8.0      # Ngưỡng hít nam châm theo pixel màn hình
    MIN_INOUT_SPAN_MS = 100      # Khoảng cách tối thiểu giữa In và Out để không trùng/đảo ngược
    INOUT_FLAG_W = 18.0          # Chiều rộng thẻ cờ I / O trên thước đo

    def __init__(self, parent=None):
        super().__init__(parent)
        self.sequence = Sequence()
        set_active_sequence(self.sequence)
        self.tool = "select"
        self.selected_clips: list[dict] = []
        self.selected_blocks: set[int] = set()
        # Mép vừa bấm: ("sub", idx, "in"|"out") hoặc ("clip", clip_dict, "in"|"out") để W dời mép tới playhead
        self.selected_edge: tuple[str, object, str] | None = None
        self._hovered_sub_edge: tuple[int, str] | None = None
        self._hovered_clip_edge: tuple[dict, str] | None = None
        self._active_clip_edge: tuple[dict, str] | None = None
        self.selected_marker: tuple[dict, dict | None] | None = None  # (marker, clip chứa nó hoặc None = sequence)
        self.selected_markers: list[tuple[dict, dict | None]] = []
        self._pending_marker_in: int | None = None
        self._pending_caption_in: int | None = None
        self._marker_drag: dict | None = None
        self._hovering_marker: bool = False
        # Kéo nhóm: [(clip, start gốc)] + câu C1 dời cùng; _clip_candidate là clip dưới chuột (đổi track khi kéo một clip)
        self._group: list[tuple[dict, int]] = []
        self._group_blocks: set[int] = set()
        self._group_delta = 0
        self._initial_seq_markers: list[tuple[dict, int, int]] = []
        self._initial_marks: tuple[int | None, int | None] | None = None
        self._synced_drag_marker_ids: set[int] = set()
        self._synced_drag_inout: bool = False
        # Kéo clip: vẽ nhóm đang kéo thành lớp ảnh riêng một lần rồi chỉ dời lớp ảnh theo chuột. Vẽ lại cả lớp
        # tĩnh (khối + sóng âm mọi clip) mỗi lần di chuột tốn ~18ms > 16ms/khung hình nên kéo bị giật.
        self._bake_only: set | None = None   # Chỉ vẽ các clip này (dựng lớp ảnh kéo)
        self._bake_skip: set = set()           # Bỏ qua các clip này (lớp tĩnh khi đang kéo)
        self._drag_overlays: dict = {}         # kind -> QPixmap của nhóm đang kéo tại vị trí gốc
        self._drag_dx = 0.0
        # In/Out (phím I/O như Premiere) trên trục timeline; dùng để đánh dấu vùng ngôn ngữ
        self.mark_in: int | None = None
        self.mark_out: int | None = None
        self._hovered_inout: str | None = None
        self._inout_drag: str | None = None
        # path media -> [[start_ms, end_ms, lang]] theo giờ của media (do cửa sổ chính cung cấp từ Media Pool)
        self.language_regions_provider = None
        self.speed_editor = None  # callable(clips): mở thẻ tốc độ (AudioStationBar gắn vào), thay hộp nhập số
        # Quét khung chọn (bấm-kéo trên chỗ trống của vùng track): gốc, khung hiện tại, vùng chọn có sẵn khi Ctrl/Shift
        self._marquee_origin: QPointF | None = None
        self._marquee_rect: QRectF | None = None
        self._marquee_press_selection: tuple[list, set] = ([], set())
        self._marquee_press_markers: list[tuple[dict, dict | None]] = []
        # Phím bổ trợ đọc lại liên tục khi đang kéo (nhấn trước hay sau khi bấm chuột đều như nhau):
        # vị trí chuột cuối để phát lại một lần di chuột khi chỉ nhấn/nhả phím mà chuột đứng yên
        self._last_drag_pos: QPointF | None = None
        self._press_pos: QPointF | None = None
        self._track_tool_shift: bool = False
        self._pending_block_toggle: int = -1
        self._replay_mods = None  # Phím bổ trợ của lần di chuột phát lại do nhấn/nhả phím  # Shift+bấm câu: nhả mà không kéo thì mới tính là thêm/bớt chọn
        self._clip_candidate: tuple[dict, str] | None = None
        self._clip_origin_start = 0
        self._clip_origin_track: Track | None = None
        self.setAcceptDrops(True)
        self._rows: list[tuple[Track, float, float]] = []  # (track, top, bottom) theo thứ tự hiển thị
        self._wave_top = 0.0
        self._wave_bottom = 0.0
        from src.core.system_settings import SystemSettingsManager
        self.show_clip_names: bool = getattr(SystemSettingsManager().settings, "show_clip_names_on_waveform", True)
        self.duration_ms = 0
        self.current_pos_ms = 0
        self.sub_blocks = []
        self.sub_texts: list[str] = []  # Song song với sub_blocks, chỉ để hiện chữ trên track C1
        self.sub_locked: list[bool] = []  # Song song với sub_blocks: câu đã khoá không cho kéo/trim/xoá
        self.sub_disabled: list[bool] = []  # Song song với sub_blocks: câu bị tắt tạm thời (Disable)
        self._sub_starts: list[int] = []
        self._sub_max_dur: int = 0
        self._sub_sorted: bool = True
        # Sóng âm riêng từng media (khóa media_key): clip chồng nhau trên nhiều track thì mỗi clip hiện đúng tiếng của nó
        self.clip_peaks: dict[str, list] = {}
        self.clip_segments: list[dict] = []

        self.zoom_level = 1.0
        self.view_start_ms = 0.0
        self._is_panning = False
        self._pan_start_x = 0
        self._pan_start_time = 0.0

        self.highlighted_range: tuple[int, int] | None = None
        self.hovered_block_idx: int = -1
        self._cut_preview: tuple[str, str, int] | None = None

        self._interaction_target: str = "none"  # "sub_in", "sub_out", "sub_body"
        self._active_idx: int = -1
        self._drag_start_x: float = 0.0
        self._drag_origin_time_ms: int = 0
        self._initial_sub_blocks: list = []
        self._has_dragged: bool = False

        self._is_scrubbing_playhead: bool = False
        self._last_seek_emit_perf: float = 0.0
        self._scrub_emit_min_sec: float = 0.004
        self._scrub_snap_targets: list[int] | None = None
        self._scrub_last_x: float = 0.0
        self._scrub_last_snap: bool = False
        self._scrub_autoscroll_last_perf: float = 0.0
        self._scrub_autoscroll_timer = QTimer(self)
        configure_precise_timer(self._scrub_autoscroll_timer, frame_interval_ms(self))
        self._scrub_autoscroll_timer.timeout.connect(self._on_scrub_autoscroll_tick)

        self._wave_shapes: list = []
        self._static_buffer_pixmap: QPixmap | None = None
        self._played_buffer_pixmap: QPixmap | None = None
        self._static_layer_dirty: bool = True
        self._elided_text_cache: dict[tuple[int, str, int], str] = {}
        self._resize_rebake_timer = QTimer(self)
        self._resize_rebake_timer.setSingleShot(True)
        self._resize_rebake_timer.setInterval(90)
        self._resize_rebake_timer.timeout.connect(self._on_resize_rebake)
        self._edit_locked: bool = False
        self._edit_lock_reason: str = ""
        self._media_export_busy: bool = False
        self._last_lock_warn_t: float = 0.0
        self.snap_enabled: bool = True
        self._snap_guide_ms: int | None = None
        self._clipboard: dict | None = None
        self._sub_drag_target_track: Track | None = None
        self._sub_drag_create_new_track: bool = False

        self.setAttribute(Qt.WA_OpaquePaintEvent, True)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.WheelFocus)

        self._relayout()
        theme.theme_changed.connect(self._on_theme_changed)

    def _compute_rows(self) -> tuple[list[tuple[Track, float, float]], float]:
        rows: list[tuple[Track, float, float]] = []
        y = self.HEADER_HEIGHT + 1.0
        for t in self.sequence.tracks:
            hgt = self.MAIN_AUDIO_HEIGHT if t is self.sequence.audio_main else self.TRACK_HEIGHT[t.kind]
            rows.append((t, y, y + hgt))
            y += hgt + 1.0  # 1px đường phân track
        return rows, y

    def _relayout(self):
        """Tính lại vùng y của từng track; chiều cao canvas co giãn theo số track."""
        self._rows, y = self._compute_rows()
        top, bottom = self._row(self.sequence.audio_main)
        self._wave_top, self._wave_bottom = top + self.CLIP_NAME_HEIGHT, bottom - 3.0
        self.setFixedHeight(int(y))
        self._build_theme_resources()  # Gradient sóng âm phụ thuộc vị trí A1
        self._invalidate_path_cache()
        self.update()
        self.tracks_changed.emit()

    def set_sequence(self, seq: Sequence):
        """Mở một sequence lên timeline (bấm đúp trong bin Sequences)."""
        self.sequence = seq
        set_active_sequence(seq)
        self.clip_segments = seq.all_clips()
        self.selected_clips = []
        self.selected_blocks = set()
        self.selected_edge = None
        self.selected_marker = None
        self._pending_marker_in = None
        self._pending_caption_in = None
        self._marker_drag = None
        self._sub_drag_target_track = None
        self._sub_drag_create_new_track = False
        self._relayout()

    def refresh_layout(self):
        """Gọi sau khi sequence đổi từ bên ngoài canvas (thêm track khi thả clip, dữ liệu sóng âm mới về)."""
        self._relayout()

    def _row(self, track: Track) -> tuple[float, float]:
        for t, top, bottom in self._rows:
            if t is track:
                return top, bottom
        if track is not None and track in getattr(self.sequence, "tracks", ()):
            # Track vừa được thêm trực tiếp vào Sequence trước khi canvas kịp relayout
            self._rows, _ = self._compute_rows()
            if not getattr(self, "_deferred_relayout_pending", False):
                self._deferred_relayout_pending = True

                def _flush_deferred_relayout():
                    self._deferred_relayout_pending = False
                    self._relayout()

                QTimer.singleShot(0, _flush_deferred_relayout)
            for t, top, bottom in self._rows:
                if t is track:
                    return top, bottom
        if track is not None and track is not self.sequence.caption_main:
            for t, top, bottom in self._rows:
                if t is self.sequence.caption_main:
                    return top, bottom
        cap_top = self.HEADER_HEIGHT + 1.0
        return cap_top, cap_top + float(self.TRACK_HEIGHT.get("caption", 26))

    def track_at(self, y: float) -> Track | None:
        return next((t for t, top, bottom in self._rows if top <= y < bottom + 1.0), None)

    def set_edit_locked(self, locked: bool, reason: str = ""):
        """Khoá chỉnh sửa timeline khi AI đang xử lý (Generate / Rechunk); vẫn cho phát, scrub playhead, zoom."""
        self._edit_locked = bool(locked)
        self._edit_lock_reason = reason or ""
        if self._edit_locked:
            self._interaction_target = "none"
            self._clip_candidate = None
            self._marker_drag = None
            self._marquee_origin = None
            self._marquee_rect = None
            self._drag_overlays.clear()
            self._bake_only = None
            self._bake_skip = set()
            self._active_idx = -1
            self._is_scrubbing_playhead = False
            self._scrub_autoscroll_timer.stop()
            self._has_dragged = False
            self._restore_cursor()
        self.update()

    def _guard_edit_lock(self) -> bool:
        if not self._edit_locked:
            return False
        now = time.monotonic()
        if now - self._last_lock_warn_t >= 1.5:
            self._last_lock_warn_t = now
            from src.core.event_bus import event_bus
            event_bus.notify.emit(
                "warning",
                self._edit_lock_reason or "Đang xử lý AI — tạm khoá chỉnh sửa timeline.",
                2500,
            )
        return True

    def add_track(self, kind: str) -> Track:
        if self._guard_edit_lock():
            return self.sequence.audio_main
        track = self.sequence.add_track(kind)
        self._relayout()
        return track

    def remove_track(self, track: Track) -> bool:
        if self._guard_edit_lock():
            return False
        was_active_cap = (track is self._active_caption_track())
        if not self.sequence.remove_track(track):
            return False
        if hasattr(self, "_other_cap_cache"):
            self._other_cap_cache.pop(id(track), None)
        if was_active_cap:
            self.selected_blocks = set()
            if self.selected_edge and self.selected_edge[0] == "sub":
                self.selected_edge = None
            self.caption_track_focused.emit(self.sequence.caption_main)
        self._relayout()
        return True

    def toggle_track_targeted(self, track: Track):
        """Bật/tắt target track (như C1/V1/A1 Premiere) để Ctrl+1/3 và Q/E chỉ tác động lên các track đang bật."""
        track.targeted = not bool(getattr(track, "targeted", True))
        self.update()
        self.tracks_changed.emit()
        self.track_state_changed.emit()

    def toggle_track_enabled(self, track: Track):
        """Track âm thanh: tắt/bật tiếng; track video/phụ đề: ẩn/hiện."""
        if track.kind == "audio":
            track.muted = not track.muted
        elif track.kind in ("video", "caption"):
            track.hidden = not track.hidden
        else:
            return
        self._invalidate_path_cache()
        self.update()
        self.tracks_changed.emit()
        self.track_state_changed.emit()

    def rename_track(self, track: Track, name: str):
        name = name.strip()
        if name and name != track.name:
            track.name = name
            self.tracks_changed.emit()

    # ---------------- Lock (Khoá mục đang chọn & theo Track) ----------------
    def _is_clip_locked(self, clip: dict) -> bool:
        if bool(clip.get("locked", False)):
            return True
        return any(t.locked and any(c is clip for c in t.clips) for t in self.sequence.tracks)

    def _active_caption_track(self) -> Track:
        act = getattr(self.sequence, "active_caption_track", None)
        if act is not None and act in self.sequence.tracks and act.kind == "caption":
            return act
        return self.sequence.caption_main

    def focus_caption_track(self, track: Track) -> bool:
        """Chuyển focus sang một track phụ đề (C1/C2...): nạp các khối phụ đề của track đó vào trình biên tập kịch bản."""
        if track is None or track.kind != "caption" or track not in self.sequence.tracks:
            return False
        if track is self._active_caption_track():
            return False
        self.sequence.set_active_caption_track(track)
        self.selected_blocks = set()
        if self.selected_edge and self.selected_edge[0] == "sub":
            self.selected_edge = None
        self.caption_track_focused.emit(track)
        self.track_state_changed.emit()
        self.update()
        return True

    def _is_block_locked(self, idx: int) -> bool:
        if self._active_caption_track().locked:
            return True
        return 0 <= idx < len(self.sub_locked) and bool(self.sub_locked[idx])

    def _warn_item_locked(self, msg: str = ""):
        now = time.monotonic()
        if now - self._last_lock_warn_t >= 1.5:
            self._last_lock_warn_t = now
            event_bus.notify.emit(
                "warning",
                msg or "Mục hoặc track đang bị khoá — mở khoá bằng chuột phải để chỉnh sửa.",
                2000,
            )

    def _is_track_disabled(self, track: Track | None) -> bool:
        if track is None:
            return False
        if track.kind == "audio":
            return bool(track.muted)
        if track.kind in ("video", "caption"):
            return bool(track.hidden)
        return False

    def _is_clip_disabled(self, clip: dict) -> bool:
        if bool(clip.get("disabled", False)):
            return True
        # tracks_of() quét mọi clip: gọi cho từng clip khi vẽ/hít mốc thành O(n²), chỉ cần khi có track đang tắt
        if not any(self._is_track_disabled(t) for t in self.sequence.tracks):
            return False
        tracks = self.sequence.tracks_of(clip)
        return bool(tracks) and all(self._is_track_disabled(t) for t in tracks)

    def _warn_item_disabled(self, msg: str = ""):
        now = time.monotonic()
        if now - self._last_lock_warn_t >= 1.5:
            self._last_lock_warn_t = now
            event_bus.notify.emit(
                "warning",
                msg or "Mục hoặc track đang bị tắt (Disable) — bật lại (Shift+E) trước khi thao tác.",
                2000,
            )

    def toggle_track_locked(self, track: Track):
        if self._guard_edit_lock() or track is None:
            return
        self.edit_begin.emit()
        track.locked = not track.locked
        self._invalidate_path_cache()
        self.update()
        self.track_state_changed.emit()
        event_bus.notify.emit("info", f"Đã {'khoá' if track.locked else 'mở khoá'} track {track.name}.", 1500)

    def set_selection_locked(self, locked: bool):
        if self._guard_edit_lock():
            return
        clips = list(self.selected_clips)
        blocks = sorted(self.selected_blocks)
        if not clips and not blocks:
            return
        self.edit_begin.emit()
        for c in clips:
            c["locked"] = bool(locked)
        if blocks:
            if len(self.sub_locked) < len(self.sub_blocks):
                self.sub_locked.extend([False] * (len(self.sub_blocks) - len(self.sub_locked)))
            for i in blocks:
                if 0 <= i < len(self.sub_locked):
                    self.sub_locked[i] = bool(locked)
            self.blocks_lock_changed.emit(blocks, bool(locked))
        if clips:
            self._invalidate_path_cache()
            self.track_state_changed.emit()
        self.update()
        n = len(clips) + len(blocks)
        event_bus.notify.emit("info", f"Đã {'khoá' if locked else 'mở khoá'} {n} mục đang chọn.", 1500)

    # ---------------- Snap (Hít nam châm) ----------------
    def set_snap_enabled(self, enabled: bool, notify: bool = False):
        enabled = bool(enabled)
        if self.snap_enabled == enabled:
            return
        self.snap_enabled = enabled
        if not enabled and self._snap_guide_ms is not None:
            self._snap_guide_ms = None
            self.update()
        self.snap_toggled.emit(enabled)
        if notify:
            event_bus.notify.emit("info", "Đã bật hít nam châm (Snap)." if enabled else "Đã tắt hít nam châm (Snap).", 1300)

    def toggle_snap(self):
        self.set_snap_enabled(not self.snap_enabled, notify=True)

    def _snap_tolerance_ms(self) -> int:
        return max(15, int(self.SNAP_THRESHOLD_PX * self.view_duration_ms / max(1.0, float(self.width()))))

    def _collect_snap_targets(
        self,
        exclude_clips: set[int] | None = None,
        exclude_blocks: set[int] | None = None,
        exclude_markers: set[int] | None = None,
        include_playhead: bool = True,
        exclude_inout: bool = False,
    ) -> list[int]:
        ex_c = exclude_clips or set()
        ex_b = exclude_blocks or set()
        ex_m = exclude_markers or set()
        targets: set[int] = {0}
        if include_playhead:
            targets.add(int(self.current_pos_ms))
        if not exclude_inout:
            if self.mark_in is not None:
                targets.add(int(self.mark_in))
            if self.mark_out is not None:
                targets.add(int(self.mark_out))
        if getattr(self.sequence, "markers_enabled", True):
            for m in self.sequence.markers:
                if id(m) in ex_m:
                    continue
                targets.add(int(m["start"]))
                targets.add(int(m["end"]))
        for t in self.sequence.tracks:
            if self._is_track_disabled(t):
                continue
            for c in t.clips:
                if self._is_clip_disabled(c):
                    continue
                if id(c) not in ex_c:
                    targets.add(int(c["start_ms"]))
                    targets.add(int(c["end_ms"]))
                sp = clip_speed(c)
                for m in c.get("markers", ()):
                    if id(m) in ex_m:
                        continue
                    targets.add(int(c["start_ms"] + m["start"] / sp))
                    targets.add(int(c["start_ms"] + m["end"] / sp))
        active_cap = self._active_caption_track()
        if not self._is_track_disabled(active_cap):
            blocks = self._initial_sub_blocks if self._initial_sub_blocks else self.sub_blocks
            for i, (bs, be) in enumerate(blocks):
                if i not in ex_b and not self._is_block_disabled(i):
                    targets.add(int(bs))
                    targets.add(int(be))
        for cap_t in self.sequence.caption_tracks():
            if cap_t is active_cap or self._is_track_disabled(cap_t):
                continue
            for blk in (getattr(cap_t, "subtitle_blocks", None) or ()):
                if getattr(blk, "is_metadata", False) or getattr(blk, "is_header_metadata", False):
                    continue
                if getattr(blk, "disabled", False):
                    continue
                targets.add(int(blk.start_ms))
                targets.add(int(blk.end_ms))
        return sorted(targets)

    def _snap_time(self, raw_ms: int, targets: list[int], lo: int | None = None, hi: int | None = None) -> tuple[int, int | None]:
        from PySide6.QtWidgets import QApplication
        if not self.snap_enabled or (QApplication.keyboardModifiers() & Qt.ControlModifier):
            return raw_ms, None
        tol = self._snap_tolerance_ms()
        best_t = None
        best_dist = tol + 1
        for t in targets:
            if (lo is not None and t < lo) or (hi is not None and t > hi):
                continue
            d = abs(t - raw_ms)
            if d <= tol and d < best_dist:
                best_dist = d
                best_t = t
        if best_t is not None:
            return best_t, best_t
        return raw_ms, None

    def _snap_delta(
        self,
        raw_delta: int,
        edge_origins: list[int],
        targets: list[int],
        lo: float | None = None,
        hi: float | None = None,
    ) -> tuple[int, int | None]:
        from PySide6.QtWidgets import QApplication
        if not self.snap_enabled or not edge_origins or (QApplication.keyboardModifiers() & Qt.ControlModifier):
            return raw_delta, None
        tol = self._snap_tolerance_ms()
        best_delta = raw_delta
        best_target = None
        best_dist = tol + 1
        for orig in edge_origins:
            cand = orig + raw_delta
            for t in targets:
                d = abs(t - cand)
                if d <= tol and d < best_dist:
                    adj = t - orig
                    if (lo is not None and adj < lo) or (hi is not None and adj > hi):
                        continue
                    best_dist = d
                    best_delta = adj
                    best_target = t
        return best_delta, best_target

    def _build_theme_resources(self):
        """
        Pen/brush/gradient dựng sẵn theo palette (tạo trong paintEvent mỗi frame thì tốn khi scrub 60fps).
        Màu theo vai trò: phần đã phát = primary, khối phụ đề = info.
        """
        primary, info = (theme.qcolor(r) for r in ("primary", "info"))

        def alpha(c: QColor, a: int) -> QColor:
            c = QColor(c)
            c.setAlpha(a)
            return c

        self._bg_color = theme.qcolor("surface")
        self._grid_pen = QPen(theme.qcolor("surface_low"), 1, Qt.SolidLine)
        self._ruler_sep_pen = QPen(theme.qcolor("outline_variant"), 1, Qt.SolidLine)
        self._sub_fill_color = alpha(info, 45)
        self._sub_border_pen = QPen(alpha(info, 140), 1)
        self._sub_handle_pen = QPen(info, 2.0, Qt.SolidLine)
        self._sub_text_pen = QPen(theme.qcolor("text"))
        self._clip_name_pen = QPen(theme.qcolor("text_secondary"))

        self._highlight_fill_color = alpha(info, 70)
        self._highlight_track_color = alpha(info, 22)  # Phủ nhạt xuống A1 để thấy đoạn âm thanh tương ứng
        self._highlight_border_pen = QPen(info, 1.8)
        self._selected_pen = QPen(primary, 2.0)
        self._selected_edge_pen = QPen(primary, 3)
        self._region_color = alpha(theme.qcolor("warning") if theme.qcolor("warning").isValid() else info, 150)
        self._region_text_pen = QPen(theme.qcolor("text"))
        self._in_color = info
        self._out_color = primary
        self._inout_fill = alpha(primary, 48)
        self._inout_track_fill = alpha(primary, 12)
        self._in_pen = QPen(alpha(info, 190), 1.2, Qt.DashLine)
        self._out_pen = QPen(alpha(primary, 190), 1.2, Qt.DashLine)
        self._inout_text_pen = QPen(theme.qcolor("on_primary"))
        self._center_line_pen = QPen(theme.qcolor("outline_variant"), 1)
        self._ruler_pen = QPen(theme.qcolor("text_muted"), 1)
        self._needle_pen = QPen(primary, 1.8)
        self._needle_brush = primary
        self._needle_outline_pen = QPen(theme.qcolor("surface"), 1.0)
        self._marker_lane_bg = theme.qcolor("surface_low")
        self._marker_sel_pen = QPen(theme.qcolor("text"), 1.5)
        self._locked_track_brush = QBrush(theme.qcolor("warning", 22), Qt.BDiagPattern)
        self._locked_sub_brush = QBrush(theme.qcolor("warning", 28), Qt.BDiagPattern)
        self._edge_tint_brush = theme.qcolor("primary", 55)
        self._edge_pen_hover = QPen(primary, 2.0)
        self._edge_pen_sel = QPen(primary, 2.5)
        cut_col = theme.qcolor("warning")
        if not cut_col.isValid():
            cut_col = info
        self._cut_preview_pen = QPen(cut_col, 2.5)
        self._cut_preview_pen.setCapStyle(Qt.RoundCap)
        self._cut_preview_cap_pen = QPen(cut_col, 1.6)
        self._cut_preview_cap_pen.setCapStyle(Qt.RoundCap)
        self._font_cap = QFont()
        self._font_cap.setPixelSize(10)
        self._font_cap_strike = QFont()
        self._font_cap_strike.setPixelSize(10)
        self._font_cap_strike.setStrikeOut(True)
        self._font_region = QFont()
        self._font_region.setPixelSize(9)
        self._font_region.setBold(True)
        self._font_inout = QFont()
        self._font_inout.setPixelSize(10)
        self._font_inout.setBold(True)

        def gradient(edge: QColor, mid: QColor) -> QLinearGradient:
            g = QLinearGradient(0, self._wave_top, 0, self._wave_bottom)
            g.setColorAt(0.0, edge)
            g.setColorAt(0.5, mid)
            g.setColorAt(1.0, edge)
            return g

        self._grad_unplayed_peak = gradient(theme.qcolor("text_secondary"), theme.qcolor("text_muted"))
        self._grad_unplayed_rms = gradient(theme.qcolor("text"), theme.qcolor("text_secondary"))
        self._grad_played_peak = gradient(theme.qcolor("primary_hover"), primary)
        self._grad_played_rms = gradient(primary, theme.qcolor("primary_pressed"))

    def _on_theme_changed(self, _mode: str):
        self._build_theme_resources()
        self._invalidate_path_cache(clear_text=True)
        self.update()

    def has_clip_peaks(self, path: str) -> bool:
        return media_key(path) in self.clip_peaks

    def set_clip_peaks(self, path: str, peaks):
        import numpy as np
        arr = peaks if isinstance(peaks, np.ndarray) else np.asarray(peaks, dtype=np.float32)
        if arr.ndim == 1 and len(arr) > 0:
            arr = np.column_stack((arr, arr * 0.65)).astype(np.float32)
        self.clip_peaks[media_key(path)] = arr
        self._invalidate_path_cache()

    def prune_clip_peaks(self, active_paths: set[str]):
        """Giải phóng mảng sóng âm của các media không còn dùng trong bộ sequence hiện tại."""
        keep = {media_key(p) for p in active_paths if p}
        stale = [k for k in self.clip_peaks if k not in keep]
        for k in stale:
            del self.clip_peaks[k]
        self.update()

    def set_show_clip_names(self, show: bool):
        """Bật hoặc tắt hiển thị thẻ tên clip trên dòng thời gian sóng âm."""
        if self.show_clip_names != show:
            self.show_clip_names = show
            self._invalidate_path_cache()
            self.update()

    def set_clip_segments(self, segments: list[dict]):
        """Thiết lập danh sách các phân đoạn clip media gộp để hiển thị trực quan từng khúc tên và màu."""
        self.clip_segments = list(segments) if segments else []
        self.sequence.set_media_clips(self.clip_segments)
        self.selected_clips = []
        self._invalidate_path_cache()
        self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # Khi đang kéo giãn cửa sổ/splitter, giữ buffer cũ để blit co giãn tức thì, chỉ bake lại sau khi dừng kéo
        if self._static_buffer_pixmap is not None:
            self._resize_rebake_timer.start()
        else:
            self._invalidate_path_cache()

    def _on_resize_rebake(self):
        self._invalidate_path_cache(clear_text=True)
        self.update()

    def _invalidate_path_cache(self, clear_text: bool = False):
        self._static_layer_dirty = True
        if clear_text:
            self._elided_text_cache.clear()

    @staticmethod
    def _clip_wave_paths(peaks, x1: float, x2: float, w: int, center_y: float,
                         max_amplitude_h: float) -> tuple[QPainterPath, QPainterPath] | None:
        """Đa giác peak/RMS của một clip, chỉ phần đang hiện trên màn hình, vector hóa bằng NumPy."""
        n = len(peaks)
        span = x2 - x1
        if n == 0 or span <= 0:
            return None
        i_start = max(0, int((0.0 - x1) / span * n))
        i_end = min(n, int((w - x1) / span * n) + 2)
        if i_end <= i_start:
            return None
        step = max(1, int((i_end - i_start) / max(1.0, min(span, w) * 1.2)))
        import numpy as np
        if isinstance(peaks, np.ndarray) and peaks.ndim == 2 and peaks.shape[1] >= 2:
            idx_arr = np.arange(i_start, i_end, step, dtype=np.float32)
            if len(idx_arr) == 0:
                return None
            sl = peaks[i_start:i_end:step]
            xs = (x1 + (idx_arr / float(n)) * span).tolist()
            p_vals = np.clip(sl[:, 0], 0.0, 1.0)
            r_vals = np.clip(np.minimum(p_vals, sl[:, 1]), 0.0, 1.0)
            p_hs = (p_vals * max_amplitude_h).tolist()
            r_hs = (r_vals * (max_amplitude_h * 0.8)).tolist()
            upper_p = [QPointF(x, center_y - ph) for x, ph in zip(xs, p_hs)]
            lower_p = [QPointF(x, center_y + ph) for x, ph in zip(xs, p_hs)]
            upper_r = [QPointF(x, center_y - rh) for x, rh in zip(xs, r_hs)]
            lower_r = [QPointF(x, center_y + rh) for x, rh in zip(xs, r_hs)]
        else:
            upper_p, lower_p, upper_r, lower_r = [], [], [], []
            for i in range(i_start, i_end, step):
                x = x1 + (i / n) * span
                item = peaks[i]
                peak_val = max(0.0, min(1.0, float(item[0] if isinstance(item, (tuple, list, np.ndarray)) else item)))
                rms_val = max(0.0, min(peak_val, float(item[1]) if isinstance(item, (tuple, list, np.ndarray)) else peak_val * 0.65))
                peak_h = peak_val * max_amplitude_h
                rms_h = rms_val * max_amplitude_h * 0.8
                upper_p.append(QPointF(x, center_y - peak_h))
                lower_p.append(QPointF(x, center_y + peak_h))
                upper_r.append(QPointF(x, center_y - rms_h))
                lower_r.append(QPointF(x, center_y + rms_h))

        def closed(upper, lower) -> QPainterPath:
            # Tâm trái -> sườn trên -> tâm phải -> sườn dưới -> tâm trái
            fx, lx = upper[0].x(), upper[-1].x()
            poly = QPolygonF([QPointF(fx, center_y), *upper, QPointF(lx, center_y), *reversed(lower), QPointF(fx, center_y)])
            path = QPainterPath()
            path.addPolygon(poly)
            path.closeSubpath()
            return path

        return closed(upper_p, lower_p), closed(upper_r, lower_r)

    @property
    def view_duration_ms(self) -> float:
        if self.duration_ms <= 0:
            return 1000.0
        return float(self.duration_ms) / max(1.0, self.zoom_level)

    def set_duration(self, duration_ms: int, keep_view: bool = False):
        # keep_view: dựng lại sau khi kéo clip thì giữ nguyên vùng đang xem/zoom
        self.duration_ms = max(1000, duration_ms)
        if not keep_view:
            self.view_start_ms = 0.0
        self.view_start_ms = max(0.0, min(self.view_start_ms, float(self.duration_ms) - self.view_duration_ms))
        self._invalidate_path_cache()
        self.update()

    def ensure_caption_duration(self, blocks: list, *, keep_view: bool = True) -> None:
        """Mở rộng timeline cho vừa phụ đề khi chưa có clip media; không cộng đệm thừa khi đã có clip."""
        max_end = max(
            (
                int(getattr(b, "end_ms", 0) or 0)
                for b in (blocks or ())
                if not getattr(b, "is_metadata", False) and not getattr(b, "is_header_metadata", False)
            ),
            default=0,
        )
        if max_end <= 0:
            return
        cur_dur = int(getattr(self, "duration_ms", 0) or 0)
        has_clips = bool(getattr(self, "sequence", None) and self.sequence.all_clips())
        needed = max(cur_dur, max_end) if has_clips else max(60000, max_end + 1000)
        if needed > cur_dur:
            self.set_duration(needed, keep_view=keep_view)

    def _playhead_px(self, pos_ms: float) -> tuple[int, int]:
        """(cột kết thúc lớp sóng đã phát, cột kim): paintEvent cắt lớp đã phát bằng int() nhưng đặt kim bằng round()."""
        x = ((float(pos_ms) - self.view_start_ms) / max(1.0, self.view_duration_ms)) * self.width()
        return int(x), int(round(x))

    def _playhead_x_f(self, pos_ms: float) -> float:
        return ((float(pos_ms) - self.view_start_ms) / max(1.0, self.view_duration_ms)) * self.width()

    def set_position(self, pos_ms: int | float):
        if self._is_scrubbing_playhead:
            return
        old_x = self._playhead_x_f(self.current_pos_ms)
        old_px = self._playhead_px(self.current_pos_ms)
        clamped = max(0.0, min(float(pos_ms), float(self.duration_ms)))
        self.current_pos_ms = int(round(clamped)) if isinstance(pos_ms, int) else clamped
        if self.zoom_level > 1.0:
            view_dur = self.view_duration_ms
            view_end = self.view_start_ms + view_dur
            if self.current_pos_ms > view_end - (view_dur * 0.1) or self.current_pos_ms < self.view_start_ms:
                self.view_start_ms = max(0.0, min(float(self.duration_ms) - view_dur, float(self.current_pos_ms) - view_dur * 0.15))
                self._invalidate_path_cache()
                self.update()
                return
        # Kim playhead vẽ bằng toạ độ thực (QPointF + Antialiasing): cập nhật mượt ở ngưỡng dịch chuyển >= 0.2px
        new_x = self._playhead_x_f(self.current_pos_ms)
        new_px = self._playhead_px(self.current_pos_ms)
        if new_px == old_px and abs(new_x - old_x) < 0.05:
            return
        left = max(0, min(old_px + new_px) - 8)
        right = min(self.width(), max(old_px + new_px) + 9)
        if right > left:
            self.update(left, 0, right - left, self.height())
        if self._cut_preview is not None:
            r_cut = self._cut_preview_dirty_rect(self._cut_preview)
            if not r_cut.isEmpty():
                self.update(r_cut)
        if self._pending_caption_in is not None:
            self._update_pending_caption_band()

    def _update_pending_caption_band(self):
        cap_top, cap_bottom = self._row(self._active_caption_track())
        self.update(0, max(0, int(cap_top) - 2), self.width(), int(cap_bottom - cap_top) + 4)

    def set_subtitle_blocks(self, blocks_data: list):
        normalized = []
        texts = []
        locked_flags = []
        disabled_flags = []
        if blocks_data:
            for b in blocks_data:
                if isinstance(b, (tuple, list)) and len(b) >= 2:
                    try:
                        normalized.append((int(b[0]), int(b[1])))
                        texts.append(str(b[2]) if len(b) >= 3 else "")
                        locked_flags.append(bool(b[3]) if len(b) >= 4 else False)
                        disabled_flags.append(bool(b[4]) if len(b) >= 5 else False)
                    except (ValueError, TypeError):
                        pass
                elif hasattr(b, "start_ms") and hasattr(b, "end_ms"):
                    if getattr(b, "is_metadata", False) or getattr(b, "is_header_metadata", False):
                        continue
                    normalized.append((int(b.start_ms), int(b.end_ms)))
                    texts.append(str(getattr(b, "text", "") or ""))
                    locked_flags.append(bool(getattr(b, "locked", False)))
                    disabled_flags.append(bool(getattr(b, "disabled", False)))
                elif isinstance(b, dict):
                    if b.get("is_metadata") or b.get("metadata_block"):
                        continue
                    if "start_ms" in b and "end_ms" in b:
                        try:
                            normalized.append((int(b["start_ms"]), int(b["end_ms"])))
                            texts.append(str(b.get("text", "") or ""))
                            locked_flags.append(bool(b.get("locked", False)))
                            disabled_flags.append(bool(b.get("disabled", False)))
                        except (ValueError, TypeError):
                            pass
                    elif "start" in b and "end" in b:
                        from src.core.types import SubtitleBlock
                        try:
                            s = SubtitleBlock.srt_time_to_ms(b["start"])
                            e = SubtitleBlock.srt_time_to_ms(b["end"])
                            normalized.append((s, e))
                            texts.append(str(b.get("text", "") or ""))
                            locked_flags.append(bool(b.get("locked", False)))
                            disabled_flags.append(bool(b.get("disabled", False)))
                        except Exception:
                            pass
        if len(normalized) != len(self.sub_blocks):
            self.selected_blocks.clear()
            if self.selected_edge and self.selected_edge[0] == "sub":
                self.selected_edge = None
        self.sub_blocks = normalized
        self.sub_texts = [" ".join(t.split()) for t in texts]
        self.sub_locked = locked_flags
        self.sub_disabled = disabled_flags
        if not normalized:
            self._cut_preview = None
        self._rebuild_sub_index()
        self.update()

    def _cut_preview_dirty_rect(self, preview: tuple[str, str, int] | None) -> QRect:
        """Tính vùng bẩn hẹp đúng khối C1 chứa vạch cắt xem trước thay vì vẽ lại cả hàng 1400px."""
        w = self.width()
        if w <= 0 or preview is None or self.duration_ms <= 0 or not self.sub_blocks:
            return QRect()
        cap_top, cap_bottom = self._row(self._active_caption_track())
        cy = int(cap_top)
        ch = int(cap_bottom - cap_top) + 2
        cut_ms = int(preview[2])
        v_dur = max(1.0, float(self.view_duration_ms))
        v_start = float(self.view_start_ms)
        for idx in self._visible_sub_slice(cut_ms, cut_ms + 1):
            s_ms, e_ms = self.sub_blocks[idx]
            if s_ms <= cut_ms <= e_ms:
                x1 = ((s_ms - v_start) / v_dur) * float(w)
                x2 = ((e_ms - v_start) / v_dur) * float(w)
                left = max(0, int(x1) - 6)
                right = min(w, int(x2) + 8)
                if right > left:
                    return QRect(left, cy, right - left, ch)
                return QRect()
        return QRect()

    def set_cut_preview(self, preview: tuple[str, str, int] | None):
        """Lưu thông tin Smart Cut Preview `(part1, part2, cut_ms)` để hiển thị ngay trong khối C1."""
        nxt = preview if (preview and len(preview) == 3 and preview[0] and preview[1]) else None
        if self._cut_preview == nxt:
            return
        old_rect = self._cut_preview_dirty_rect(self._cut_preview)
        self._cut_preview = nxt
        new_rect = self._cut_preview_dirty_rect(nxt)
        dirty = old_rect.united(new_rect) if (not old_rect.isEmpty() and not new_rect.isEmpty()) else (new_rect if not new_rect.isEmpty() else old_rect)
        if not dirty.isEmpty():
            self.update(dirty)

    def _cut_preview_divider_x(
        self,
        x1: float,
        x2: float,
        text: str,
        elided: str | None,
        fm,
    ) -> float | None:
        """Tính toạ độ X của playhead ảo chia chữ trên caption block (kể cả block quá hẹp hoặc bị elide '…')."""
        if self._cut_preview is None or not text:
            return None
        block_w = max(3.0, x2 - x1)
        if block_w < 6.0:
            return None
        p1_tokens, _ = block_tokens(self._cut_preview[0])
        all_tokens, sep = block_tokens(text)
        word_cnt = len(p1_tokens)
        n_tokens = len(all_tokens)
        if not (1 <= word_cnt < n_tokens):
            return None

        if block_w < 24.0 or elided is None:
            span = max(1.0, block_w - 4.0)
            div_x = x1 + 2.0 + (word_cnt / float(n_tokens)) * span
            return max(x1 + 1.5, min(x2 - 1.5, div_x))

        prefix = sep.join(all_tokens[:word_cnt])
        gap_w = float(fm.horizontalAdvance(sep)) * 0.5 if sep else 0.0
        ideal_x = x1 + 5.0 + float(fm.horizontalAdvance(prefix)) + gap_w
        if elided == text:
            return max(x1 + 3.0, min(x2 - 3.0, ideal_x))

        vis_text = elided.rstrip("…")
        vis_edge = min(x2 - 3.5, x1 + 5.0 + float(fm.horizontalAdvance(vis_text)))
        if ideal_x <= vis_edge + 2.0:
            return max(x1 + 3.0, min(x2 - 3.0, ideal_x))

        # Điểm chia rơi vào phần chữ bị '…' che khuất: rải đều từ mép chữ đang thấy tới sát mép phải khối
        vis_cnt = 0
        for i in range(1, n_tokens):
            cand = sep.join(all_tokens[:i])
            if x1 + 5.0 + float(fm.horizontalAdvance(cand)) <= vis_edge + 1.0:
                vis_cnt = i
            else:
                break
        rem_total = max(1, n_tokens - vis_cnt)
        rem_idx = max(1, word_cnt - vis_cnt)
        anchor_left = max(x1 + 3.0, vis_edge - 1.0)
        anchor_right = max(anchor_left + 1.0, x2 - 3.0)
        div_x = anchor_left + (rem_idx / float(rem_total)) * (anchor_right - anchor_left)
        return max(x1 + 3.0, min(x2 - 3.0, div_x))

    def _rebuild_sub_index(self):
        """Dựng chỉ mục nhị phân O(N) khi danh sách câu thay đổi để truy vấn O(log N + K) khi vẽ/hover/hit-test."""
        starts = []
        max_dur = 0
        is_sorted = True
        prev_s = -1
        for s_ms, e_ms in self.sub_blocks:
            starts.append(s_ms)
            if s_ms < prev_s:
                is_sorted = False
            prev_s = s_ms
            d = e_ms - s_ms
            if d > max_dur:
                max_dur = d
        self._sub_starts = starts
        self._sub_max_dur = max_dur
        self._sub_sorted = is_sorted

    def _visible_sub_slice(self, lo_ms: float, hi_ms: float) -> range:
        n = len(self.sub_blocks)
        if n == 0:
            return range(0)
        if len(self._sub_starts) != n:
            self._rebuild_sub_index()
        if not self._sub_sorted:
            return range(n)
        lo = bisect_left(self._sub_starts, lo_ms - self._sub_max_dur)
        hi = bisect_left(self._sub_starts, hi_ms)
        return range(max(0, lo), min(n, hi))

    def _in_caption_track(self, y: float) -> bool:
        top, bottom = self._row(self._active_caption_track())
        return top <= y < bottom + 1.0

    def zoom_in(self):
        self.set_zoom(self.zoom_level * 1.3)

    def zoom_out(self):
        self.set_zoom(self.zoom_level / 1.3)

    def reset_zoom(self):
        self.set_zoom(1.0)

    def toggle_fit_zoom(self):
        """Z: đang phóng to thì về vừa khung toàn timeline; đang vừa khung thì phóng 200% quanh playhead."""
        if self.zoom_level > 1.01:
            self.set_zoom(1.0)
            return
        ratio = (self.current_pos_ms - self.view_start_ms) / max(1.0, self.view_duration_ms)
        self.set_zoom(2.0, center_x_ratio=max(0.0, min(1.0, ratio)))

    def set_zoom(self, new_level: float, center_x_ratio: float = 0.5):
        # Giới hạn theo khung nhìn tuyệt đối thay vì bội số cố định: x15 của timeline 7 phút vẫn còn ~30s/khung,
        # không đủ sát để đặt điểm cắt. Sát nhất ~1s/khung (thước đo có vạch 0.1s), timeline ngắn vẫn được tối thiểu x15
        new_level = max(1.0, min(max(15.0, self.duration_ms / 1000.0), new_level))
        if abs(new_level - self.zoom_level) < 0.01:
            return

        old_view_dur = self.view_duration_ms
        current_focus_time = self.view_start_ms + center_x_ratio * old_view_dur

        self.zoom_level = new_level
        new_view_dur = self.view_duration_ms

        self.view_start_ms = max(0.0, min(float(self.duration_ms) - new_view_dur, current_focus_time - center_x_ratio * new_view_dur))
        if self.zoom_level <= 1.0:
            self.view_start_ms = 0.0

        self._invalidate_path_cache()
        self.zoom_changed.emit(self.zoom_level)
        self.update()

    def wheelEvent(self, event):
        mods = clean_modifiers(event.modifiers())
        is_alt = bool(mods & Qt.AltModifier)

        delta_y = event.angleDelta().y()
        delta_x = event.angleDelta().x()
        raw_delta = delta_y if delta_y != 0 else delta_x

        if raw_delta == 0:
            event.accept()
            return

        if is_alt:
            w = max(1.0, float(self.width()))
            pos_x = event.position().x() if hasattr(event, "position") else event.pos().x()
            x_ratio = max(0.0, min(1.0, pos_x / w))
            factor = 1.25 if raw_delta > 0 else (1.0 / 1.25)
            self.set_zoom(self.zoom_level * factor, center_x_ratio=x_ratio)
            event.accept()
            return

        if self.zoom_level > 1.0:
            shift_ms = (float(raw_delta) / 120.0) * (self.view_duration_ms * 0.15)
            max_start = max(0.0, float(self.duration_ms) - self.view_duration_ms)
            self.view_start_ms = max(0.0, min(max_start, self.view_start_ms - shift_ms))
            self._invalidate_path_cache()
            self.update()

        event.accept()

    def _paint_clip_blocks(self, p: QPainter, w: int, kinds=None):
        """Khối clip trên các track video/âm thanh (màu riêng từng clip, đánh số theo thứ tự trên A1)."""
        v_dur = self.view_duration_ms
        v_start = self.view_start_ms
        v_end = v_start + v_dur
        if self.duration_ms > 0:
            font_badge = p.font()
            font_badge.setPixelSize(9)
            font_badge.setBold(True)
            p.setFont(font_badge)
            fm = p.fontMetrics()
            clip_no = {id(s): i + 1 for i, s in enumerate(self.clip_segments)}

            for track, top, bottom in self._rows:
                if track.kind == "caption":
                    continue
                if kinds is not None and track.kind not in kinds:
                    continue
                track_dim = 0.4 if (track.muted or track.hidden) else 1.0
                for seg in track.clips:
                    if not self._bake_wants(seg):
                        continue
                    p.setOpacity(0.35 if seg.get("disabled", False) else track_dim)
                    cs_ms = seg.get("start_ms", 0)
                    ce_ms = seg.get("end_ms", 0)
                    if ce_ms < v_start or cs_ms > v_end:
                        continue

                    cx1 = ((cs_ms - v_start) / v_dur) * float(w)
                    cx2 = ((ce_ms - v_start) / v_dur) * float(w)
                    cw = max(2.0, cx2 - cx1)
                    color = QColor(seg.get("color") or theme.qcolor("primary"))

                    block_rect = QRectF(cx1 + 0.5, top + 0.5, cw - 1.0, bottom - top - 1.0)
                    fill = QColor(color)
                    fill.setAlpha(60 if track.kind == "video" else 26)
                    p.fillRect(block_rect, fill)
                    border = QColor(color)
                    border.setAlpha(150)
                    p.setPen(QPen(border, 1))
                    p.drawRect(block_rect)
                    p.fillRect(QRectF(cx1, top, cw, 2.0), color)
                    if seg.get("locked") or track.locked:
                        p.save()
                        p.setPen(QPen(theme.qcolor("warning"), 1, Qt.DashLine))
                        p.drawRect(block_rect.adjusted(0.5, 0.5, -0.5, -0.5))
                        p.restore()
                    if self._bake_only is not None and self._is_selected(seg):
                        p.setPen(self._selected_pen)
                        p.drawRect(block_rect.adjusted(1, 1, -1, -1))

                    if self.show_clip_names and cw >= 35.0:
                        no = clip_no.get(id(seg), 0)
                        dur_s = (ce_ms - cs_ms) / 1000.0
                        speed = clip_speed(seg)
                        # Tốc độ đặt ngay sau số thứ tự: clip hẹp bị cắt chữ ở cuối thì vẫn thấy
                        speed_txt = f" [{speed:g}x]" if abs(speed - 1.0) > 1e-6 else ""
                        # Đặt ngay sau số thứ tự (clip hẹp bị cắt chữ ở cuối thì vẫn thấy): clip đã huỷ liên kết phụ đề
                        link_txt = " [tách PĐ]" if seg.get("captions_linked") is False else ""
                        lock_txt = " [Khoá]" if seg.get("locked") else ""
                        dis_txt = " [Tắt]" if seg.get("disabled", False) else ""
                        badge_txt = fm.elidedText(f"#{no}{speed_txt}{link_txt}{lock_txt}{dis_txt} {seg.get('name', '')} ({dur_s:.1f}s)",
                                                  Qt.ElideRight, int(cw - 8))
                        # Track âm thanh: tên nằm ở dải trên để chừa chỗ cho sóng âm; video: căn giữa khối
                        name_rect = (QRectF(cx1 + 4, top + 2.0, cw - 8, self.CLIP_NAME_HEIGHT - 2.0)
                                     if track.kind == "audio" else QRectF(cx1 + 4, top, cw - 8, bottom - top))
                        p.setPen(self._clip_name_pen)
                        p.drawText(name_rect, Qt.AlignLeft | Qt.AlignVCenter, badge_txt)

        p.setOpacity(1.0)

    def _bake_wants(self, clip: dict) -> bool:
        if id(clip) in self._bake_skip:
            return False
        return self._bake_only is None or id(clip) in self._bake_only

    def _wave_geometry(self) -> tuple[float, float, float]:
        wave_area_h = self._wave_bottom - self._wave_top
        center_y = self._wave_top + (wave_area_h / 2.0)
        return center_y, wave_area_h, (wave_area_h / 2.0) * 0.65

    def _build_drag_overlays(self):
        """Ảnh của nhóm đang kéo (tách theo loại track để clip đơn đổi được track video/âm thanh độc lập)."""
        w, h = self.width(), self.height()
        ids = {id(c) for c, _ in self._group}
        if not ids or w <= 0 or h <= 0:
            return
        center_y, wave_area_h, max_amp = self._wave_geometry()
        self._bake_only = ids
        try:
            for kind in ("video", "audio"):
                pix = QPixmap(w, h)
                pix.fill(Qt.transparent)
                p = QPainter(pix)
                p.setRenderHint(QPainter.Antialiasing, True)
                self._paint_clip_blocks(p, w, kinds=(kind,))
                if kind == "audio":
                    shapes = self._build_wave_shapes(w, center_y, wave_area_h, max_amp)
                    for rect, row_center, t, (peak_path, rms_path), muted in shapes:
                        p.save()
                        p.setClipRect(rect)
                        if muted:
                            p.setOpacity(0.35)
                        p.setTransform(t, True)
                        p.fillPath(peak_path, self._grad_unplayed_peak)
                        p.fillPath(rms_path, self._grad_unplayed_rms)
                        p.restore()
                p.end()
                self._drag_overlays[kind] = pix
        finally:
            self._bake_only = None
        # Lớp tĩnh dựng lại MỘT lần, không kèm nhóm đang kéo
        self._bake_skip = ids
        self._static_buffer_pixmap = None

    def _clear_drag_overlays(self):
        if self._drag_overlays or self._bake_skip:
            self._drag_overlays = {}
            self._bake_skip = set()
            self._drag_dx = 0.0
            self._static_buffer_pixmap = None
            self._invalidate_path_cache()

    def is_dragging_clips(self) -> bool:
        """True khi người dùng đang giữ chuột kéo dời hoặc co giãn clip trên timeline."""
        return bool(
            self._drag_overlays
            or self._interaction_target in ("group_move", "clip_trim_start", "clip_trim_end", "clip_move")
        )

    def _bake_static_layer(self, w: int, h: int):
        if self._static_buffer_pixmap is not None and self._static_buffer_pixmap.width() == w and self._static_buffer_pixmap.height() == h:
            pixmap = self._static_buffer_pixmap
        else:
            pixmap = QPixmap(w, h)
        pixmap.fill(self._bg_color)
        p = QPainter(pixmap)
        p.setRenderHint(QPainter.Antialiasing, False)

        # Nhân 0.65 để sóng âm còn khoảng đệm 35%, không bị cụt đầu
        center_y, wave_area_h, max_amplitude_h = self._wave_geometry()

        # Nền dải Marker của sequence ngay dưới thước đo để tách lớp khỏi kim playhead
        p.fillRect(0, int(self.RULER_HEIGHT) + 1, w, int(self.MARKER_LANE_HEIGHT), self._marker_lane_bg)

        # Track bị khoá: tô nền sọc chéo mảnh để nhận biết ngay trên timeline
        for track, top, bottom in self._rows:
            if track.locked:
                p.fillRect(QRectF(0, top, w, bottom - top), self._locked_track_brush)

        # Lưới dọc chạy qua mọi track
        p.setPen(self._grid_pen)
        grid_step = max(30.0, w / 20.0)
        curr_grid_x = 0.0
        while curr_grid_x < w:
            p.drawLine(int(curr_grid_x), int(self.HEADER_HEIGHT) + 1, int(curr_grid_x), h)
            curr_grid_x += grid_step

        v_dur = self.view_duration_ms
        v_start = self.view_start_ms
        v_end = v_start + v_dur

        # 0. Khối clip
        self._paint_clip_blocks(p, w)

        p.setOpacity(1.0)
        # 1. Vẽ dạng sóng âm thanh (Waveform - tắt AA trên đa giác dày đặc để tăng tốc 6x)
        self._wave_shapes = self._build_wave_shapes(w, center_y, wave_area_h, max_amplitude_h)
        self._fill_wave_shapes(p, self._grad_unplayed_peak, self._grad_unplayed_rms)

        # 2. Đường phân track: dưới thước đo, dưới dải marker và dưới mỗi track
        p.setPen(self._ruler_sep_pen)
        p.drawLine(0, int(self.RULER_HEIGHT), w, int(self.RULER_HEIGHT))
        p.drawLine(0, int(self.HEADER_HEIGHT), w, int(self.HEADER_HEIGHT))
        for _t, _top, bottom in self._rows:
            p.drawLine(0, int(bottom), w, int(bottom))

        # 3. Vẽ Thước đo mốc thời gian (Ruler Track - Trên cùng)
        p.setPen(self._ruler_pen)
        font = p.font()
        font.setPixelSize(9)
        font.setBold(True)
        p.setFont(font)

        # [Tối ưu Responsive] Adaptive Tick Culling Engine
        v_dur_sec = v_dur / 1000.0
        pixel_per_sec = w / max(0.001, v_dur_sec)
        min_pixels_per_tick = 55.0  # Mỗi tick nhãn cần ít nhất 55px để không đè
        min_step_sec = min_pixels_per_tick / max(0.001, pixel_per_sec)

        tick_steps = [0.1, 0.2, 0.5, 1.0, 2.0, 5.0, 10.0, 15.0, 30.0, 60.0, 120.0, 300.0, 600.0]
        step_sec = 600.0
        for step in tick_steps:
            if step >= min_step_sec:
                step_sec = step
                break

        first_tick = (int(v_start / (step_sec * 1000.0))) * step_sec
        cur_sec = first_tick
        while cur_sec * 1000.0 <= v_end:
            if cur_sec * 1000.0 >= v_start:
                x = ((cur_sec * 1000.0 - v_start) / v_dur) * w
                p.drawLine(int(x), int(self.RULER_HEIGHT) - 5, int(x), int(self.RULER_HEIGHT))
                m, s = int(cur_sec // 60), int(cur_sec % 60)
                sub_s = int(round((cur_sec % 1) * 10))
                txt = f"{m:02d}:{s:02d}.{sub_s}" if step_sec < 1.0 else f"{m:02d}:{s:02d}"
                p.drawText(int(x) + 3, 12, txt)
            cur_sec += step_sec

        p.end()
        self._static_buffer_pixmap = pixmap

        if self._played_buffer_pixmap is not None and self._played_buffer_pixmap.width() == w and self._played_buffer_pixmap.height() == h:
            played_pix = self._played_buffer_pixmap
        else:
            played_pix = QPixmap(w, h)
        played_pix.fill(Qt.transparent)
        p_played = QPainter(played_pix)
        p_played.setRenderHint(QPainter.Antialiasing, False)
        self._fill_wave_shapes(p_played, self._grad_played_peak, self._grad_played_rms)
        p_played.end()
        self._played_buffer_pixmap = played_pix
        self._static_layer_dirty = False

    def _build_wave_shapes(self, w: int, center_y: float, wave_area_h: float, max_amplitude_h: float) -> list:
        """
        Sóng âm của từng clip trên track âm thanh chứa nó. Dựng ở hệ toạ độ chuẩn (vùng sóng của A1) để dùng chung
        gradient, rồi dời/co về track của clip bằng transform. Track tắt tiếng vẽ mờ.
        """
        shapes = []
        v_start, v_dur = self.view_start_ms, self.view_duration_ms
        for track, top, bottom in self._rows:
            if track.kind != "audio":
                continue
            row_top = top + self.CLIP_NAME_HEIGHT
            row_h = bottom - 3.0 - row_top
            row_center = row_top + row_h / 2.0
            t = QTransform()
            t.translate(0, row_center)
            t.scale(1.0, row_h / max(1.0, wave_area_h))
            t.translate(0, -center_y)
            for clip in track.clips:
                if not self._bake_wants(clip):
                    continue
                x1 = (clip["start_ms"] - v_start) / v_dur * w
                x2 = (clip["end_ms"] - v_start) / v_dur * w
                if x2 < 0 or x1 > w:
                    continue
                paths = self._clip_wave_paths(self.clip_peaks.get(media_key(clip["path"]), []), x1, x2, w,
                                              center_y, max_amplitude_h)
                if paths:
                    shapes.append((QRectF(x1, row_top, x2 - x1, row_h), row_center, t, paths, track.muted))
        return shapes

    def _paint_selected_clip_borders(self, p: QPainter, w: int, dirty_left: int = 0, dirty_right: int | None = None):
        """Vẽ viền clip đang chọn tách khỏi lớp tĩnh để bôi đen / chọn clip không phải bake lại sóng âm."""
        if not self.selected_clips or self.duration_ms <= 0:
            return
        d_right = w if dirty_right is None else dirty_right
        v_dur = self.view_duration_ms
        v_start = self.view_start_ms
        v_end = v_start + v_dur
        selected_ids = {id(c) for c in self.selected_clips}
        p.save()
        p.setPen(self._selected_pen)
        p.setBrush(Qt.NoBrush)
        for track, top, bottom in self._rows:
            if track.kind == "caption":
                continue
            for seg in track.clips:
                sid = id(seg)
                if sid not in selected_ids or sid in self._bake_skip:
                    continue
                cs_ms = seg.get("start_ms", 0)
                ce_ms = seg.get("end_ms", 0)
                if ce_ms < v_start or cs_ms > v_end:
                    continue
                cx1 = ((cs_ms - v_start) / v_dur) * w
                cx2 = ((ce_ms - v_start) / v_dur) * w
                cw = max(2.0, cx2 - cx1)
                if (cx1 + cw) < dirty_left or cx1 > d_right:
                    continue
                block_rect = QRectF(cx1, top, cw, bottom - top)
                p.drawRect(block_rect.adjusted(1, 1, -1, -1))
        p.restore()

    def _fill_wave_shapes(self, p: QPainter, peak_brush, rms_brush):
        for rect, row_center, t, (peak_path, rms_path), muted in self._wave_shapes:
            p.save()
            p.setClipRect(rect)
            if muted:
                p.setOpacity(0.35)
            p.setPen(self._center_line_pen)
            p.drawLine(int(rect.left()), int(row_center), int(rect.right()), int(row_center))
            p.setTransform(t, True)
            p.fillPath(peak_path, peak_brush)
            p.fillPath(rms_path, rms_brush)
            p.restore()

    def _hit_test_sub_body(self, x: float, y: float) -> int:
        if not self._in_caption_track(y) or not self.sub_blocks or self.duration_ms <= 0:
            return -1
        w = float(self.width())
        v_dur = max(1.0, float(self.view_duration_ms))
        v_start = float(self.view_start_ms)
        t_ms = self._ms_at(x)

        for idx in self._visible_sub_slice(t_ms, t_ms + 1):
            s_ms, e_ms = self.sub_blocks[idx]
            if e_ms < v_start or s_ms > (v_start + v_dur):
                continue
            x1 = ((s_ms - v_start) / v_dur) * w
            x2 = ((e_ms - v_start) / v_dur) * w
            if min(x1, x2) <= x <= max(x1, x2):
                return idx
        return -1

    def _hit_test_clip_edges(self, x: float, y: float) -> tuple[dict, str] | None:
        """Tạm thời tắt trim/chỉnh sửa mép clip trên track Video/Audio (chỉ áp dụng cho track Captions)."""
        return None
        track = self.track_at(y)
        if track is None or track.kind == "caption" or self.duration_ms <= 0:
            return None
        w = float(self.width())
        v_dur = max(1.0, float(self.view_duration_ms))
        v_start = float(self.view_start_ms)
        if w <= 1.0:
            return None
        for c in track.clips:
            x1 = ((float(c["start_ms"]) - v_start) / v_dur) * w
            x2 = ((float(c["end_ms"]) - v_start) / v_dur) * w
            bw = max(1.0, x2 - x1)
            inner_tol = min(7.0, max(2.0, bw * 0.3))
            outer_tol = 5.0
            if (x1 - outer_tol) <= x <= (x1 + inner_tol):
                return (c, "in")
            if (x2 - inner_tol) <= x <= (x2 + outer_tol):
                return (c, "out")
        return None

    def _hit_test_sub_edges(self, x: float, y: float) -> tuple[int, str] | None:
        """
        Bắt mép In/Out của khối phụ đề theo hướng bên trong khối:
        - Tại điểm giao nhau (A.end == B.start): rê bên trái vạch luôn chọn (A, 'out'), rê bên phải luôn chọn (B, 'in').
        - Đứng đúng vạch giao nhau: ưu tiên khối đang được chọn.
        - Khối hẹp: co vùng bắt vào trong để chừa phần thân ở giữa kéo di chuyển khối.
        """
        if not self._in_caption_track(y) or not self.sub_blocks or self.duration_ms <= 0:
            return None
        w = float(self.width())
        v_dur = max(1.0, float(self.view_duration_ms))
        v_start = float(self.view_start_ms)
        t_ms = self._ms_at(x)
        pad_ms = (8.0 / max(1.0, w)) * v_dur

        best_key = None
        best_res: tuple[int, str] | None = None
        outer_tol = 6.0

        for idx in self._visible_sub_slice(t_ms - pad_ms, t_ms + pad_ms):
            s_ms, e_ms = self.sub_blocks[idx]
            if e_ms < v_start or s_ms > (v_start + v_dur):
                continue
            x1 = ((s_ms - v_start) / v_dur) * w
            x2 = ((e_ms - v_start) / v_dur) * w
            bw = max(1.0, x2 - x1)
            inner_tol = min(7.0, max(2.0, bw * 0.35))
            sel_prio = 0 if idx in self.selected_blocks else 1

            # Kiểm tra mép IN (x1): ưu tiên khi con trỏ nằm bên trong khối (x >= x1)
            if x >= x1 and (x - x1) <= inner_tol:
                key = (0, x - x1, sel_prio, 0)
                if best_key is None or key < best_key:
                    best_key, best_res = key, (idx, "in")
            elif x < x1 and (x1 - x) <= outer_tol:
                key = (1, x1 - x, sel_prio, 0)
                if best_key is None or key < best_key:
                    best_key, best_res = key, (idx, "in")

            # Kiểm tra mép OUT (x2): ưu tiên khi con trỏ nằm bên trong khối (x <= x2)
            if x <= x2 and (x2 - x) <= inner_tol:
                key = (0, x2 - x, sel_prio, 1)
                if best_key is None or key < best_key:
                    best_key, best_res = key, (idx, "out")
            elif x > x2 and (x - x2) <= outer_tol:
                key = (1, x - x2, sel_prio, 1)
                if best_key is None or key < best_key:
                    best_key, best_res = key, (idx, "out")

        return best_res

    def _ms_at(self, x: float) -> int:
        ratio = max(0.0, min(1.0, x / max(1.0, float(self.width()))))
        return int(self.view_start_ms + ratio * self.view_duration_ms)

    def _clip_at(self, x: float, y: float) -> tuple[dict, str] | None:
        track = self.track_at(y)
        if track is None or track.kind == "caption":
            return None
        t = self._ms_at(x)
        clip = next((c for c in track.clips if c["start_ms"] <= t < c["end_ms"]), None)
        return (clip, track.kind) if clip else None

    # ---------------- Công cụ & vùng chọn ----------------
    def set_tool(self, tool: str):
        if tool not in self.TOOLS or tool == self.tool:
            return
        self.tool = tool
        self._restore_cursor()
        self.tool_changed.emit(tool)

    def _restore_cursor(self):
        if self.tool == "select":
            self.unsetCursor()
        else:
            self.setCursor(Qt.SplitHCursor)

    def select_all(self):
        """
        Ctrl+A trên timeline: mọi clip và mọi câu của track phụ đề đang hoạt động, như Premiere bỏ qua mục trên track
        khoá (không thì Delete ngay sau đó chỉ báo "đã bỏ qua mục khoá"). Mục bị tắt vẫn chọn để Shift+E bật lại được.
        """
        clips = list({id(c): c for t in self.sequence.tracks if t.kind != "caption" for c in t.clips
                      if not self._is_clip_locked(c)}.values())
        blocks = {i for i in range(len(self.sub_blocks)) if not self._is_block_locked(i)}
        self.selected_edge = None
        self._set_selection(clips, blocks)

    def clear_selection(self):
        if self._pending_caption_in is not None or self._pending_marker_in is not None:
            self._pending_caption_in = None
            self._pending_marker_in = None
            self.update()
        if self.selected_marker is not None or self.selected_markers:
            self.selected_marker = None
            self.selected_markers = []
            self.update()
        if self.selected_edge is not None:
            self.selected_edge = None
            self.update()
        if self.selected_clips or self.selected_blocks:
            self._set_selection([], set())

    def adjacent_boundary(self, direction: str) -> int | None:
        """
        Mốc đầu/cuối gần nhất trước ("prev") / sau ("next") playhead trên các track đang bật Target (Marker, C*, V*, A*).
        Hết mốc thì về đầu/cuối timeline như Premiere; None khi đã ở đó.
        """
        pos = int(self.current_pos_ms)
        end = int(self.duration_ms)
        points = {0, end}
        if getattr(self.sequence, "markers_enabled", True) and getattr(self.sequence, "markers_targeted", True):
            for m in self.sequence.markers:
                points.add(max(0, min(end, int(m["start"]))))
                points.add(max(0, min(end, int(m["end"]))))
        for track in self.sequence.tracks:
            if not getattr(track, "targeted", True) or self._is_track_disabled(track):
                continue
            if track is self._active_caption_track():
                for i, (s_ms, e_ms) in enumerate(self.sub_blocks):
                    if self._is_block_disabled(i):
                        continue
                    points.add(max(0, min(end, int(s_ms))))
                    points.add(max(0, min(end, int(e_ms))))
            elif track.kind == "caption":
                for b in getattr(track, "subtitle_blocks", []):
                    if getattr(b, "is_metadata", False) or getattr(b, "disabled", False):
                        continue
                    points.add(max(0, min(end, int(b.start_ms))))
                    points.add(max(0, min(end, int(b.end_ms))))
            elif track.kind != "caption":
                for c in track.clips:
                    if self._is_clip_disabled(c):
                        continue
                    points.add(max(0, min(end, int(c["start_ms"]))))
                    points.add(max(0, min(end, int(c["end_ms"]))))
        marks = sorted(points)
        # Dung sai 20ms: vị trí sau khi seek có thể lệch vài ms, bấm tiếp không được kẹt lại đúng mốc vừa tới
        if direction == "prev":
            before = [t for t in marks if t < pos - 20]
            return before[-1] if before else None
        after = [t for t in marks if t > pos + 20]
        return after[0] if after else None

    # ---------------- Trim khối phụ đề theo playhead (Q / E / W) ----------------
    # Chỉ khối phụ đề C1: clip media chưa có điểm vào (in-point) nên chưa cắt tỉa được. Không ripple: dời các khối
    # sau sẽ làm phụ đề lệch khỏi lời. Giới hạn giống kéo mép bằng chuột: không chồng khối kề, khối dài tối thiểu 80ms
    def copy_selection(self) -> str:
        """Ctrl+C trên timeline: sao chép khối phụ đề trên track đang focus hoặc marker trên dải Marker."""
        active_cap = self._active_caption_track()
        cap_name = getattr(active_cap, "name", "C1")
        sel_blocks = sorted(i for i in self.selected_blocks if 0 <= i < len(self.sub_blocks))
        if sel_blocks:
            origin = min(int(self.sub_blocks[i][0]) for i in sel_blocks)
            items = []
            for i in sel_blocks:
                s_ms, e_ms = int(self.sub_blocks[i][0]), int(self.sub_blocks[i][1])
                txt = self.sub_texts[i] if i < len(self.sub_texts) else ""
                dis = bool(i < len(self.sub_disabled) and self.sub_disabled[i])
                items.append((s_ms - origin, max(80, e_ms - s_ms), txt, dis))
            self._clipboard = {"kind": "captions", "items": items}
            return f"Đã sao chép {len(items)} khối phụ đề từ {cap_name}."

        sel_markers = list(self.selected_markers) if self.selected_markers else ([self.selected_marker] if self.selected_marker is not None else [])
        if sel_markers:
            seq_only = [m for m, cl in sel_markers if cl is None]
            if not seq_only:
                return "Chỉ hỗ trợ sao chép phụ đề và dải Marker — không áp dụng cho track Video/Audio."
            seq_only.sort(key=lambda mk: (int(mk["start"]), int(mk["end"])))
            origin = min(int(mk["start"]) for mk in seq_only)
            items = [(int(mk["start"]) - origin, max(0, int(mk["end"]) - int(mk["start"])), dict(mk)) for mk in seq_only]
            self._clipboard = {"kind": "markers", "items": items}
            return f"Đã sao chép {len(items)} marker." if len(items) > 1 else "Đã sao chép marker."

        if self.selected_clips:
            return "Chỉ hỗ trợ sao chép phụ đề và dải Marker — không áp dụng cho track Video/Audio."
        return "Chưa chọn khối phụ đề hoặc marker để sao chép."

    def cut_selection(self) -> str:
        """Ctrl+X trên timeline: cắt khối phụ đề trên track đang focus hoặc marker trên dải Marker."""
        if self._guard_edit_lock():
            return self._edit_lock_reason or "Đang xử lý AI — tạm khoá chỉnh sửa timeline."

        active_cap = self._active_caption_track()
        cap_name = getattr(active_cap, "name", "C1")
        sel_blocks = sorted(i for i in self.selected_blocks if 0 <= i < len(self.sub_blocks))
        if sel_blocks:
            active_blocks = [i for i in sel_blocks if not self._is_block_disabled(i)]
            if not active_blocks:
                self._warn_item_disabled()
                return "Khối phụ đề hoặc track đang bị tắt (Disable)."
            unlocked = [i for i in active_blocks if not self._is_block_locked(i)]
            if not unlocked:
                self._warn_item_locked()
                return f"Khối phụ đề hoặc track {cap_name} đang bị khoá."
            origin = min(int(self.sub_blocks[i][0]) for i in unlocked)
            items = []
            for i in unlocked:
                s_ms, e_ms = int(self.sub_blocks[i][0]), int(self.sub_blocks[i][1])
                txt = self.sub_texts[i] if i < len(self.sub_texts) else ""
                dis = bool(i < len(self.sub_disabled) and self.sub_disabled[i])
                items.append((s_ms - origin, max(80, e_ms - s_ms), txt, dis))
            self._clipboard = {"kind": "captions", "items": items}
            self.edit_begin.emit()
            self._set_selection(self.selected_clips, set())
            self.selection_deleted.emit([], unlocked)
            return f"Đã cắt {len(unlocked)} khối phụ đề từ {cap_name}."

        sel_markers = list(self.selected_markers) if self.selected_markers else ([self.selected_marker] if self.selected_marker is not None else [])
        if sel_markers:
            seq_only = [m for m, cl in sel_markers if cl is None]
            if not seq_only:
                return "Chỉ hỗ trợ cắt phụ đề và dải Marker — không áp dụng cho track Video/Audio."
            unlocked = [m for m in seq_only if not self._is_marker_locked(m, None)]
            if not unlocked:
                self._warn_item_locked()
                return "Marker hoặc dải Marker đang bị khoá."
            unlocked.sort(key=lambda mk: (int(mk["start"]), int(mk["end"])))
            origin = min(int(mk["start"]) for mk in unlocked)
            items = [(int(mk["start"]) - origin, max(0, int(mk["end"]) - int(mk["start"])), dict(mk)) for mk in unlocked]
            self._clipboard = {"kind": "markers", "items": items}
            self._delete_markers_batch([(m, None) for m in unlocked])
            return f"Đã cắt {len(items)} marker." if len(items) > 1 else "Đã cắt marker."

        if self.selected_clips:
            return "Chỉ hỗ trợ cắt phụ đề và dải Marker — không áp dụng cho track Video/Audio."
        return "Chưa chọn khối phụ đề hoặc marker để cắt."

    def paste_at_playhead(self) -> str:
        """Ctrl+V trên timeline: dán khối phụ đề vào track đang focus hoặc marker tại playhead."""
        if self._guard_edit_lock():
            return self._edit_lock_reason or "Đang xử lý AI — tạm khoá chỉnh sửa timeline."
        if not self._clipboard:
            return "Bộ nhớ tạm timeline đang trống."

        pos = max(0, int(self.current_pos_ms))
        kind = self._clipboard.get("kind")

        if kind == "captions":
            active_cap = self._active_caption_track()
            cap_name = getattr(active_cap, "name", "C1")
            if getattr(active_cap, "locked", False):
                self._warn_item_locked()
                return f"Track {cap_name} đang bị khoá — không thể dán phụ đề."
            if self._is_track_disabled(active_cap):
                self._warn_item_disabled()
                return f"Track {cap_name} đang bị ẩn/tắt — bật lại trước khi dán phụ đề."
            pasted = []
            for rel_s, dur, txt, dis in self._clipboard.get("items", []):
                s_ms = pos + int(rel_s)
                e_ms = min(int(self.duration_ms), s_ms + int(dur)) if self.duration_ms > 0 else (s_ms + int(dur))
                if e_ms - s_ms < 40:
                    continue
                if any(not (e_ms <= bs or s_ms >= be) for bs, be in self.sub_blocks):
                    return f"Vị trí playhead trên {cap_name} bị chồng lên khối phụ đề hiện có — dời playhead tới chỗ trống."
                pasted.append((s_ms, e_ms, txt, dis))
            if not pasted:
                return "Không đủ khoảng trống để dán phụ đề tại playhead."
            self.edit_begin.emit()
            self.blocks_pasted.emit(pasted)
            return ""

        if kind in ("marker", "markers"):
            if not getattr(self.sequence, "markers_enabled", True):
                return "Dải Marker đang tắt — bật lại trước khi dán marker."
            if not getattr(self.sequence, "markers_targeted", True):
                return "Dải Marker đang tắt Target — bật Target [M] trước khi dán marker."
            if getattr(self.sequence, "markers_locked", False):
                self._warn_item_locked()
                return "Dải Marker đang bị khoá — mở khoá trước khi dán marker."
            raw_items = (
                self._clipboard.get("items", [])
                if kind == "markers"
                else [(0, max(0, int(self._clipboard.get("dur", 0))), dict(self._clipboard["marker"]))]
            )
            pasted_pairs: list[tuple[dict, dict | None]] = []
            self.edit_begin.emit()
            for rel_s, dur, tmpl in raw_items:
                m = dict(tmpl)
                m["locked"] = False
                s_ms = pos + int(rel_s)
                if self.duration_ms > 0:
                    s_ms = min(int(self.duration_ms), max(0, s_ms))
                    e_ms = min(int(self.duration_ms), s_ms + max(0, int(dur)))
                else:
                    e_ms = s_ms + max(0, int(dur))
                m["start"] = s_ms
                m["end"] = e_ms
                self.sequence.markers.append(m)
                pasted_pairs.append((m, None))
            self._set_selection([], set())
            self._set_selected_markers(pasted_pairs)
            self.update()
            self.markers_changed.emit()
            return f"Đã dán {len(pasted_pairs)} marker tại playhead." if len(pasted_pairs) > 1 else "Đã dán marker tại playhead."

        return ""

    def _delete_markers_batch(self, items: list[tuple[dict, dict | None]]) -> int:
        """Xoá nhiều marker trong 1 bước Undo duy nhất, bỏ qua marker đang khoá/tắt."""
        if not items:
            return 0
        enabled = [
            (m, cl) for m, cl in items
            if not ((cl is None and not getattr(self.sequence, "markers_enabled", True))
                    or (cl is not None and self._is_clip_disabled(cl)))
        ]
        if not enabled:
            self._warn_item_disabled()
            return 0
        unlocked = [(m, cl) for m, cl in enabled if not self._is_marker_locked(m, cl)]
        if len(unlocked) < len(enabled):
            self._warn_item_locked("Đã bỏ qua marker hoặc dải Marker đang bị khoá.")
        if not unlocked:
            return 0
        del_ids = {id(m) for m, _cl in unlocked}
        self.edit_begin.emit()
        self.sequence.markers[:] = [x for x in self.sequence.markers if id(x) not in del_ids]
        for _m, cl in unlocked:
            if cl is not None and isinstance(cl.get("markers"), list):
                cl["markers"][:] = [x for x in cl["markers"] if id(x) not in del_ids]
        remaining = [x for x in self.selected_markers if id(x[0]) not in del_ids]
        self._set_selected_markers(remaining)
        if self.selected_edge and self.selected_edge[0] == "marker" and id(self.selected_edge[1]) in del_ids:
            self.selected_edge = None
        self.update()
        self.markers_changed.emit()
        return len(unlocked)

    def delete_selection(self) -> bool:
        """
        Delete khi đang thao tác trên timeline: gỡ clip đang chọn khỏi mọi track (clip có hình nằm trên cả V và A
        bằng cùng một dict nên gỡ cả hai) và báo câu C1 đang chọn để kịch bản xoá. False nếu không chọn gì.
        """
        if self._guard_edit_lock():
            return False
        sel_markers = list(self.selected_markers) if self.selected_markers else ([self.selected_marker] if self.selected_marker is not None else [])
        deleted_markers = False
        if sel_markers:
            deleted_markers = self._delete_markers_batch(sel_markers) > 0
        clips, blocks = list(self.selected_clips), sorted(self.selected_blocks)
        if not clips and not blocks:
            return deleted_markers
        enabled_clips = [c for c in clips if not self._is_clip_disabled(c)]
        enabled_blocks = [i for i in blocks if not self._is_block_disabled(i)]
        if not enabled_clips and not enabled_blocks:
            self._warn_item_disabled()
            return deleted_markers
        if len(enabled_clips) < len(clips) or len(enabled_blocks) < len(blocks):
            self._warn_item_disabled("Đã bỏ qua mục hoặc track đang bị tắt (Disable).")
        unlocked_clips = [c for c in enabled_clips if not self._is_clip_locked(c)]
        unlocked_blocks = [i for i in enabled_blocks if not self._is_block_locked(i)]
        if len(unlocked_clips) < len(enabled_clips) or len(unlocked_blocks) < len(enabled_blocks):
            self._warn_item_locked("Đã bỏ qua mục hoặc track đang bị khoá.")
        if not unlocked_clips and not unlocked_blocks:
            return deleted_markers
        clips, blocks = unlocked_clips, unlocked_blocks
        block_set = set(blocks)
        self.edit_begin.emit()
        # Ghi lại trước khi gỡ: chỉ clip A1 (lời thoại) sở hữu phụ đề, gỡ rồi thì không còn biết nó từng ở track nào
        removed = [(c, self.sequence.track_of(c, "audio") is self.sequence.audio_main) for c in clips]
        if clips:
            for t in self.sequence.tracks:
                t.clips = [c for c in t.clips if not any(c is x for x in clips)]
            self.sequence.edited = True
            self.clip_segments = self.sequence.all_clips()
        self.sub_blocks = [b for i, b in enumerate(self.sub_blocks) if i not in block_set]
        if self.sub_locked:
            self.sub_locked = [lk for i, lk in enumerate(self.sub_locked) if i not in block_set]
        self._rebuild_sub_index()
        self.selected_clips = [c for c in self.selected_clips if not any(c is x for x in clips)]
        self.selected_blocks = set()
        self.selected_edge = None
        self._invalidate_path_cache()
        self.update()
        self.selection_deleted.emit(removed, blocks)
        return True

    # ---------------- Marker (điểm / vùng, của sequence hoặc của clip) ----------------
    def _clip_rows(self, clip: dict) -> list[tuple[float, float]]:
        return [(top, bottom) for t, top, bottom in self._rows if any(c is clip for c in t.clips)]

    def _marker_entries(self) -> list[tuple[dict, dict | None, float, float]]:
        """(marker, clip hoặc None, giờ đầu, giờ cuối trên timeline). Marker clip lưu giờ của media: dời theo clip."""
        out = (
            [(m, None, float(m["start"]), float(m["end"])) for m in self.sequence.markers]
            if getattr(self.sequence, "markers_enabled", True)
            else []
        )
        for c in self.sequence.all_clips():
            markers = c.get("markers")
            if not markers or self._is_clip_disabled(c):
                continue
            sp = clip_speed(c)
            for m in markers:
                g1 = c["start_ms"] + m["start"] / sp
                if g1 <= c["end_ms"]:
                    out.append((m, c, g1, min(float(c["end_ms"]), c["start_ms"] + m["end"] / sp)))
        sel = self.selected_marker[0] if self.selected_marker else None
        # Vẽ vùng dài ở dưới, vùng ngắn/marker điểm ở trên, marker đang chọn trên cùng (hit-test duyệt ngược lại)
        out.sort(key=lambda e: (e[0] is sel, -(e[3] - e[2])))
        return out

    def _marker_at(self, x: float, y: float, allow_clip: bool = True):
        """(marker, clip, g1, g2, "start"/"end"/"body") dưới chuột; thước đo luôn trả về None để dành cho playhead."""
        if y <= self.RULER_HEIGHT:
            return None
        v_start, v_dur, w = self.view_start_ms, max(1.0, self.view_duration_ms), float(self.width())
        lane_top, lane_bottom = self.RULER_HEIGHT + 1.0, self.HEADER_HEIGHT
        for m, clip, g1, g2 in reversed(self._marker_entries()):
            if clip is not None and not allow_clip:
                continue
            zones = ([(lane_top, lane_bottom)] if clip is None
                     else [(bottom - self.CLIP_MARKER_HEIGHT - 1.0, bottom) for _t, bottom in self._clip_rows(clip)])
            if not any(a <= y <= b for a, b in zones):
                continue
            x1, x2 = (g1 - v_start) / v_dur * w, (g2 - v_start) / v_dur * w
            if g2 > g1:
                span_px = x2 - x1
                if span_px >= 14.0:
                    tol = min(5.0, span_px / 4.0)
                    if abs(x - x2) <= tol:
                        return m, clip, g1, g2, "end"
                    if abs(x - x1) <= tol:
                        return m, clip, g1, g2, "start"
                if x1 - 3.0 <= x <= x2 + 3.0:
                    return m, clip, g1, g2, "body"
            elif abs(x - x1) <= 5.5:
                return m, clip, g1, g2, "body"
        return None

    def _is_marker_locked(self, m: dict, clip: dict | None) -> bool:
        if m.get("locked"):
            return True
        if clip is None:
            return bool(getattr(self.sequence, "markers_locked", False))
        return self._is_clip_locked(clip)

    def toggle_marker_locked(self, m: dict, clip: dict | None):
        if self._guard_edit_lock():
            return
        self.edit_begin.emit()
        locked = not bool(m.get("locked"))
        m["locked"] = locked
        self.update()
        self.markers_changed.emit()
        event_bus.notify.emit("info", "Đã khoá marker." if locked else "Đã mở khoá marker.", 1500)

    def toggle_markers_enabled(self):
        if self._guard_edit_lock():
            return
        self.edit_begin.emit()
        enabled = not bool(getattr(self.sequence, "markers_enabled", True))
        self.sequence.markers_enabled = enabled
        if not enabled and self.selected_marker is not None and self.selected_marker[1] is None:
            self.selected_marker = None
        if not enabled and self.selected_edge is not None and self.selected_edge[0] == "marker":
            self.selected_edge = None
        self.update()
        self.tracks_changed.emit()
        self.markers_changed.emit()
        event_bus.notify.emit(
            "info",
            "Đã bật dải Marker." if enabled else "Đã tắt dải Marker.",
            1500,
        )

    def toggle_markers_targeted(self):
        if self._guard_edit_lock():
            return
        self.edit_begin.emit()
        targeted = not bool(getattr(self.sequence, "markers_targeted", True))
        self.sequence.markers_targeted = targeted
        self.update()
        self.tracks_changed.emit()
        event_bus.notify.emit(
            "info",
            "Đã bật Target dải Marker." if targeted else "Đã tắt Target dải Marker.",
            1500,
        )

    def toggle_markers_lane_locked(self):
        if self._guard_edit_lock():
            return
        self.edit_begin.emit()
        self.sequence.markers_locked = not bool(getattr(self.sequence, "markers_locked", False))
        self.update()
        self.tracks_changed.emit()
        self.markers_changed.emit()
        event_bus.notify.emit(
            "info",
            "Đã khoá dải Marker." if self.sequence.markers_locked else "Đã mở khoá dải Marker.",
            1500,
        )

    def toggle_markers_synced(self):
        if self._guard_edit_lock():
            return
        self.edit_begin.emit()
        self.sequence.markers_synced = not bool(getattr(self.sequence, "markers_synced", True))
        self.update()
        self.tracks_changed.emit()
        self.markers_changed.emit()
        event_bus.notify.emit(
            "info",
            "Đã bật đồng bộ Marker theo clip." if self.sequence.markers_synced else "Đã tắt đồng bộ Marker theo clip.",
            1500,
        )

    def toggle_in_out_synced(self):
        if self._guard_edit_lock():
            return
        self.edit_begin.emit()
        self.sequence.in_out_synced = not bool(getattr(self.sequence, "in_out_synced", True))
        self.update()
        self.tracks_changed.emit()
        event_bus.notify.emit(
            "info",
            "Đã bật đồng bộ In/Out theo clip." if self.sequence.in_out_synced else "Đã tắt đồng bộ In/Out theo clip.",
            1500,
        )

    def attach_marker_to_clip(self, m: dict, clip: dict):
        if self._guard_edit_lock() or self._is_marker_locked(m, None):
            return
        if self._is_clip_disabled(clip):
            self._warn_item_disabled("Clip đang bị tắt (Disable) — không thể gắn marker vào clip.")
            return
        if self._is_clip_locked(clip):
            event_bus.notify.emit("warning", "Clip đang bị khoá — không thể gắn marker vào clip.", 1800)
            return
        g1, g2 = float(m["start"]), float(m["end"])
        if g1 < clip["start_ms"] or g2 > clip["end_ms"]:
            event_bus.notify.emit("warning", "Marker vượt ra ngoài phạm vi clip — giữ trên dải Marker để dùng Đồng bộ theo clip.", 2500)
            return
        self.edit_begin.emit()
        s_m = max(0, self._media_ms(clip, g1))
        e_m = max(s_m, self._media_ms(clip, g2))
        self.sequence.markers = [x for x in self.sequence.markers if x is not m]
        m["start"], m["end"] = int(s_m), int(e_m)
        clip.setdefault("markers", []).append(m)
        self.selected_marker = (m, clip)
        self.update()
        self.markers_changed.emit()
        event_bus.notify.emit("info", f"Đã gắn marker vào clip {clip.get('name', '')}.", 1500)

    def sync_markers_for_moved_clips(
        self,
        moved: list[tuple[dict, int]],
        delta_ms: int,
        *,
        initial_markers: list[tuple[dict, int, int]] | None = None,
        emit_signals: bool = True,
    ) -> bool:
        """
        Đồng bộ sequence marker theo các clip vừa dời (Sync > Lock: kể cả marker/dải bị khoá vẫn đi theo clip).
        Hỗ trợ cả marker nằm gọn trong 1 clip lẫn marker vùng vắt ngang nhiều clip:
        dịch từng đầu mút (start / end) rơi vào các clip đã dời.
        """
        if not moved or not getattr(self.sequence, "markers_synced", True):
            return False
        if initial_markers is None and not delta_ms:
            return False
        orig_spans = [(old_s, old_s + (c["end_ms"] - c["start_ms"])) for c, old_s in moved]

        def _in_moved(t_ms: int) -> bool:
            return any(os_ <= t_ms <= oe_ for os_, oe_ in orig_spans)

        entries = initial_markers if initial_markers is not None else [
            (m, int(m["start"]), int(m["end"])) for m in self.sequence.markers
        ]
        changed = False
        for m, s, e in entries:
            s_hit, e_hit = _in_moved(s), _in_moved(e)
            if not s_hit and not e_hit:
                continue
            if s_hit and e_hit:
                dur = max(0, e - s)
                new_s = max(0, s + delta_ms)
                new_e = new_s + dur
            elif s_hit:
                new_s = max(0, min(e - 40, s + delta_ms))
                new_e = e
            else:
                new_s = s
                new_e = max(s + 40, e + delta_ms)
            if int(m["start"]) != int(new_s) or int(m["end"]) != int(new_e):
                m["start"], m["end"] = int(new_s), int(new_e)
                changed = True
        if changed and emit_signals:
            self.markers_changed.emit()
            self.update()
        return changed

    def sync_markers_for_clip_speed(self, clip: dict, old_speed: float, old_end_ms: int) -> bool:
        """Co giãn sequence marker nằm trên clip khi đổi tốc độ clip lúc Sync đang bật (Sync > Lock)."""
        if not getattr(self.sequence, "markers_synced", True):
            return False
        start_ms = int(clip["start_ms"])
        new_sp = max(1e-6, clip_speed(clip))
        ratio = old_speed / new_sp
        changed = False
        for m in self.sequence.markers:
            s, e = int(m["start"]), int(m["end"])
            s_hit = start_ms <= s <= old_end_ms
            e_hit = start_ms <= e <= old_end_ms
            if not s_hit and not e_hit:
                continue
            new_s = int(round(start_ms + (s - start_ms) * ratio)) if s_hit else s
            new_e = int(round(start_ms + (e - start_ms) * ratio)) if e_hit else e
            if e > s:
                new_e = max(new_s + 40, new_e)
            else:
                new_e = new_s
            if new_s != s or new_e != e:
                m["start"], m["end"] = max(0, new_s), max(0, new_e)
                changed = True
        if changed:
            self.markers_changed.emit()
            self.update()
        return changed

    def sync_in_out_for_moved_clips(
        self,
        moved: list[tuple[dict, int]],
        delta_ms: int,
        *,
        initial_marks: tuple[int | None, int | None] | None = None,
    ) -> bool:
        """Đồng bộ điểm In/Out theo các clip đã dời (hỗ trợ cả In/Out vắt ngang nhiều clip)."""
        if not moved or not getattr(self.sequence, "in_out_synced", True):
            return False
        m_in, m_out = initial_marks if initial_marks is not None else (self.mark_in, self.mark_out)
        if m_in is None and m_out is None:
            return False
        if initial_marks is None and not delta_ms:
            return False
        orig_spans = [(old_s, old_s + (c["end_ms"] - c["start_ms"])) for c, old_s in moved]

        def _in_moved(t_ms: int) -> bool:
            return any(os_ <= t_ms <= oe_ for os_, oe_ in orig_spans)

        in_hit = m_in is not None and _in_moved(int(m_in))
        out_hit = m_out is not None and _in_moved(int(m_out))
        if not in_hit and not out_hit:
            return False

        new_in = int(m_in) if m_in is not None else None
        new_out = int(m_out) if m_out is not None else None
        if in_hit and out_hit and new_in is not None and new_out is not None:
            if new_out > new_in:
                span = new_out - new_in
                new_in = max(0, new_in + delta_ms)
                new_out = new_in + span
            else:
                new_in = max(0, new_in + delta_ms)
                new_out = max(0, new_out + delta_ms)
        elif in_hit and new_in is not None:
            new_in = max(0, new_in + delta_ms)
            if new_out is not None and new_out > int(m_in):
                new_in = min(new_out - 40, new_in)
        elif out_hit and new_out is not None:
            new_out = max(0, new_out + delta_ms)
            if new_in is not None and int(m_out) > new_in:
                new_out = max(new_in + 40, new_out)

        if new_in != self.mark_in or new_out != self.mark_out:
            self.mark_in, self.mark_out = new_in, new_out
            return True
        return False

    def sync_in_out_for_clip_speed(self, clip: dict, old_speed: float, old_end_ms: int) -> bool:
        """Co giãn điểm In/Out nằm trên clip khi đổi tốc độ clip lúc Sync In/Out đang bật."""
        if not getattr(self.sequence, "in_out_synced", True):
            return False
        if self.mark_in is None and self.mark_out is None:
            return False
        start_ms = int(clip["start_ms"])
        new_sp = max(1e-6, clip_speed(clip))
        ratio = old_speed / new_sp
        m_in, m_out = self.mark_in, self.mark_out
        in_hit = m_in is not None and start_ms <= int(m_in) <= old_end_ms
        out_hit = m_out is not None and start_ms <= int(m_out) <= old_end_ms
        if not in_hit and not out_hit:
            return False
        new_in = max(0, int(round(start_ms + (int(m_in) - start_ms) * ratio))) if in_hit else m_in
        new_out = max(0, int(round(start_ms + (int(m_out) - start_ms) * ratio))) if out_hit else m_out
        if new_in is not None and new_out is not None and m_out is not None and m_in is not None and m_out > m_in:
            new_out = max(new_in + 40, new_out)
        if new_in != self.mark_in or new_out != self.mark_out:
            self.mark_in, self.mark_out = new_in, new_out
            self.update()
            return True
        return False

    def detach_marker_to_sequence(self, m: dict, clip: dict):
        if self._guard_edit_lock() or self._is_marker_locked(m, clip):
            return
        self.edit_begin.emit()
        sp = clip_speed(clip)
        g1 = int(round(clip["start_ms"] + m["start"] / sp))
        g2 = int(round(min(float(clip["end_ms"]), clip["start_ms"] + m["end"] / sp)))
        clip["markers"] = [x for x in clip.get("markers", []) if x is not m]
        m["start"], m["end"] = g1, max(g1, g2)
        self.sequence.markers.append(m)
        self.selected_marker = (m, None)
        self.update()
        self.markers_changed.emit()
        event_bus.notify.emit("info", "Đã tách marker ra dải Marker của timeline.", 1500)

    def _drag_marker(self, x: float):
        d = self._marker_drag
        m, clip = d["m"], d["clip"]
        if self._is_marker_locked(m, clip):
            if not d.get("lock_warned"):
                d["lock_warned"] = True
                event_bus.notify.emit("warning", "Marker đang bị khoá — mở khoá trước khi dời.", 1800)
            return
        if abs(x - d["x"]) <= 4.0 and not d["moved"]:
            return
        if not d["moved"]:
            d["moved"] = True
            self.setCursor(Qt.SizeHorCursor if d["edge"] in ("start", "end") else Qt.ClosedHandCursor)

        raw_delta_tl = (x - d["x"]) / max(1.0, float(self.width())) * self.view_duration_ms
        group_items = d.get("group")
        if group_items and len(group_items) > 1 and clip is None and d["edge"] == "body":
            exclude_ids = {id(mk) for mk, _s, _e in group_items}
            targets = self._collect_snap_targets(exclude_markers=exclude_ids)
            min_s = min(s0 for _mk, s0, _e0 in group_items)
            max_e = max(e0 for _mk, _s0, e0 in group_items)
            lo_shift = -float(min_s)
            hi_shift = float(self.duration_ms - max_e) if self.duration_ms > 0 else 1e9
            anchors = [int(round(d["start"]))]
            if d["end"] > d["start"]:
                anchors.append(int(round(d["end"])))
            snapped_delta, snap_ms = self._snap_delta(
                int(round(raw_delta_tl)), anchors, targets, lo=lo_shift, hi=hi_shift
            )
            self._snap_guide_ms = snap_ms
            shift_tl = int(round(max(lo_shift, min(hi_shift, float(snapped_delta)))))
            for mk, orig_s, orig_e in group_items:
                mk["start"] = int(orig_s + shift_tl)
                mk["end"] = int(orig_e + shift_tl)
            self.update()
            return

        s0, e0 = d["start"], d["end"]
        if clip is not None:
            sp = clip_speed(clip)
            g1_orig = clip["start_ms"] + s0 / sp
            g2_orig = clip["start_ms"] + e0 / sp
            lo_tl, hi_tl = float(clip["start_ms"]), float(clip["end_ms"])
            src_hi = int(clip.get("src_dur_ms", (clip["end_ms"] - clip["start_ms"]) * sp))
        else:
            g1_orig, g2_orig = float(s0), float(e0)
            lo_tl, hi_tl = 0.0, float(self.duration_ms)
            src_hi = int(self.duration_ms)

        targets = self._collect_snap_targets(exclude_markers={id(m)})
        if d["edge"] == "start" and e0 > s0:
            hi_bound = max(int(round(lo_tl)), int(round(g2_orig - 40)))
            new_g1, snap_ms = self._snap_time(
                int(round(g1_orig + raw_delta_tl)), targets, lo=int(round(lo_tl)), hi=hi_bound
            )
            self._snap_guide_ms = snap_ms
            new_g1 = max(lo_tl, min(g2_orig - 40.0, float(new_g1)))
            if clip is not None:
                m["start"] = int(max(0, min(e0 - 40, self._media_ms(clip, new_g1))))
            else:
                m["start"] = int(round(new_g1))
        elif d["edge"] == "end" and e0 > s0:
            lo_bound = min(int(round(hi_tl)), int(round(g1_orig + 40)))
            new_g2, snap_ms = self._snap_time(
                int(round(g2_orig + raw_delta_tl)), targets, lo=lo_bound, hi=int(round(hi_tl))
            )
            self._snap_guide_ms = snap_ms
            new_g2 = max(g1_orig + 40.0, min(hi_tl, float(new_g2)))
            if clip is not None:
                m["end"] = int(min(src_hi, max(s0 + 40, self._media_ms(clip, new_g2))))
            else:
                m["end"] = int(round(new_g2))
        elif g2_orig <= g1_orig:
            new_g1, snap_ms = self._snap_time(
                int(round(g1_orig + raw_delta_tl)), targets, lo=int(round(lo_tl)), hi=int(round(hi_tl))
            )
            self._snap_guide_ms = snap_ms
            new_g1 = max(lo_tl, min(hi_tl, float(new_g1)))
            pos_val = int(max(0, min(src_hi, self._media_ms(clip, new_g1)))) if clip is not None else int(round(new_g1))
            m["start"] = m["end"] = pos_val
        else:
            snapped_delta, snap_ms = self._snap_delta(
                int(round(raw_delta_tl)),
                [int(round(g1_orig)), int(round(g2_orig))],
                targets,
                lo=lo_tl - g1_orig,
                hi=hi_tl - g2_orig,
            )
            self._snap_guide_ms = snap_ms
            shift_tl = max(lo_tl - g1_orig, min(hi_tl - g2_orig, float(snapped_delta)))
            if clip is not None:
                shift_m = max(-s0, min(src_hi - e0, int(round(shift_tl * clip_speed(clip)))))
                m["start"], m["end"] = int(s0 + shift_m), int(e0 + shift_m)
            else:
                m["start"], m["end"] = int(round(g1_orig + shift_tl)), int(round(g2_orig + shift_tl))
        self.update()

    def _media_ms(self, clip: dict, t_ms: float) -> int:
        return int(round((t_ms - clip["start_ms"]) * clip_speed(clip)))

    def _set_selected_markers(self, items: list[tuple[dict, dict | None]]):
        self.selected_markers = list(items)
        self.selected_marker = items[-1] if items else None

    def _is_marker_selected(self, m: dict) -> bool:
        if any(x[0] is m for x in self.selected_markers):
            return True
        return self.selected_marker is not None and self.selected_marker[0] is m

    def _marker_global_span(self, m: dict, clip: dict | None) -> tuple[int, int]:
        for entry_m, entry_c, g1, g2 in self._marker_entries():
            if entry_m is m and entry_c is clip:
                return int(g1), int(g2)
        s = int(m.get("start", 0))
        e = int(m.get("end", s))
        return s, e

    def _collect_commented_markers(self, items: list[tuple[dict, dict | None]] | None = None) -> list[dict]:
        """Lấy danh sách marker vùng (g2 > g1) có ghi chú/comment để gửi AI sửa phụ đề."""
        source = (
            [(m, c, *self._marker_global_span(m, c)) for m, c in items]
            if items is not None
            else [(m, c, int(g1), int(g2)) for m, c, g1, g2 in self._marker_entries()]
        )
        out: list[dict] = []
        for m, _c, g1, g2 in source:
            note = (m.get("note") or "").strip()
            if g2 > g1 and note:
                out.append({
                    "start_ms": int(g1),
                    "end_ms": int(g2),
                    "name": (m.get("name") or "Marker").strip(),
                    "note": note,
                })
        return out

    def _create_range_marker(self, t1: int, t2: int, note: str = "", open_dialog: bool = False,
                             target_clip: dict | None = None) -> tuple[str, dict | None]:
        if self._guard_edit_lock():
            return self._edit_lock_reason or "Đang xử lý AI — tạm khoá chỉnh sửa timeline.", None
        t1, t2 = int(min(t1, t2)), int(max(t1, t2))
        if t2 <= t1:
            return "Khoảng Marker vùng phải có độ dài lớn hơn 0.", None
        clip = target_clip if target_clip is not None else next(
            (c for c in self.selected_clips if c["start_ms"] <= t1 < c["end_ms"]), None
        )
        if clip is not None and self._is_clip_disabled(clip):
            return "Clip đang bị tắt (Disable) — bật lại trước khi thêm marker.", None
        if clip is not None and self._is_clip_locked(clip):
            return "Clip đang bị khoá — mở khoá trước khi thêm marker.", None
        if clip is None and not getattr(self.sequence, "markers_enabled", True):
            return "Dải Marker đang tắt — bật lại trước khi thêm marker.", None
        if clip is None and not getattr(self.sequence, "markers_targeted", True):
            return "Dải Marker đang tắt Target — bật Target [M] trước khi thêm marker.", None
        if clip is None and getattr(self.sequence, "markers_locked", False):
            return "Dải Marker đang bị khoá — mở khoá trước khi thêm marker.", None

        self.edit_begin.emit()
        m = {"name": f"Marker {len(self._marker_entries()) + 1}", "color": MARKER_COLORS[0][1], "note": note}
        if clip is not None:
            t2_c = min(t2, clip["end_ms"])
            m.update(start=self._media_ms(clip, t1), end=self._media_ms(clip, t2_c))
            clip.setdefault("markers", []).append(m)
            g1, g2 = t1, t2_c
        else:
            m.update(start=t1, end=t2)
            self.sequence.markers.append(m)
            g1, g2 = t1, t2
        self._set_selection([], set())
        self._set_selected_markers([(m, clip)])
        self.update()
        self.markers_changed.emit()
        if open_dialog:
            self.edit_marker(m, clip, g1, g2)
        return "", m

    def set_marker_in(self, ms: int | None = None) -> str:
        """Phím [: đặt điểm đầu Marker vùng tạm tại playhead."""
        if self._guard_edit_lock():
            return self._edit_lock_reason or "Đang xử lý AI — tạm khoá chỉnh sửa timeline."
        pos = int(self.current_pos_ms if ms is None else ms)
        self._pending_marker_in = pos
        self.update()
        event_bus.notify.emit("info", f"Đã đặt Marker In tại {self._fmt_ms(pos)} — bấm ] để chốt Marker Out.", 2200)
        return ""

    def set_marker_out(self, ms: int | None = None, open_dialog: bool = True) -> str:
        """Phím ]: chốt điểm cuối và tạo ngay Marker vùng từ Marker In ([) hoặc từ marker điểm đang chọn."""
        if self._guard_edit_lock():
            return self._edit_lock_reason or "Đang xử lý AI — tạm khoá chỉnh sửa timeline."
        t_out = int(self.current_pos_ms if ms is None else ms)
        t_in = self._pending_marker_in
        if t_in is None and len(self.selected_markers) == 1:
            sm, sc = self.selected_markers[0]
            g1, g2 = self._marker_global_span(sm, sc)
            if g2 <= g1:
                t_in = g1
        if t_in is None:
            return "Đặt Marker In ([) trước khi đặt Marker Out (])."
        if t_out == t_in:
            return "Marker Out trùng vị trí Marker In — hãy di chuyển playhead tới vị trí khác."
        self._pending_marker_in = None
        err, _ = self._create_range_marker(t_in, t_out, open_dialog=open_dialog)
        return err

    def toggle_marker_region(self, ms: int | None = None) -> str:
        """1 phím thay cho [ và ]: chưa có Marker In thì đặt In, có rồi thì chốt Out và tạo vùng."""
        if self._pending_marker_in is None:
            return self.set_marker_in(ms)
        return self.set_marker_out(ms)

    def set_caption_mark_in(self, ms: int | None = None) -> str:
        """Phím 1: đặt điểm đầu (Mark In) cho khối phụ đề mới tại playhead trên track phụ đề đang chọn."""
        if self._guard_edit_lock():
            return self._edit_lock_reason or "Đang xử lý AI — tạm khoá chỉnh sửa timeline."
        active_cap = self._active_caption_track()
        cap_name = getattr(active_cap, "name", "C1")
        if getattr(active_cap, "locked", False):
            self._warn_item_locked()
            return f"Track {cap_name} đang bị khoá — không thể thêm khối phụ đề."
        if self._is_track_disabled(active_cap):
            self._warn_item_disabled()
            return f"Track {cap_name} đang bị ẩn/tắt — bật lại trước khi thêm khối phụ đề."
        pos = max(0, int(self.current_pos_ms if ms is None else ms))
        if self.duration_ms > 0:
            pos = min(int(self.duration_ms), pos)
        self._pending_caption_in = pos
        self.update()
        event_bus.notify.emit(
            "info",
            f"Đã đặt điểm đầu khối phụ đề tại {self._fmt_ms(pos)} ({cap_name}) — di chuyển playhead và bấm 3 để tạo khối.",
            2400,
        )
        return ""

    def set_caption_mark_out(self, ms: int | None = None) -> str:
        """Phím 3: chốt điểm cuối (Mark Out) tại playhead và tạo ngay khối phụ đề mới từ điểm đầu (phím 1)."""
        if self._guard_edit_lock():
            return self._edit_lock_reason or "Đang xử lý AI — tạm khoá chỉnh sửa timeline."
        active_cap = self._active_caption_track()
        cap_name = getattr(active_cap, "name", "C1")
        if getattr(active_cap, "locked", False):
            self._warn_item_locked()
            return f"Track {cap_name} đang bị khoá — không thể thêm khối phụ đề."
        if self._is_track_disabled(active_cap):
            self._warn_item_disabled()
            return f"Track {cap_name} đang bị ẩn/tắt — bật lại trước khi thêm khối phụ đề."
        if self._pending_caption_in is None:
            return "Hãy bấm phím 1 để đặt điểm đầu khối phụ đề trước khi bấm phím 3."
        t_in = int(self._pending_caption_in)
        t_out = max(0, int(self.current_pos_ms if ms is None else ms))
        if self.duration_ms > 0:
            t_out = min(int(self.duration_ms), t_out)
        s_ms, e_ms = min(t_in, t_out), max(t_in, t_out)
        if e_ms == s_ms:
            return "Điểm cuối trùng điểm đầu — hãy di chuyển playhead tới vị trí khác rồi bấm 3."
        if e_ms - s_ms < 50:
            return "Khối phụ đề quá ngắn (< 50ms) — hãy di chuyển playhead xa hơn rồi bấm 3."
        if any(not (e_ms <= bs or s_ms >= be) for bs, be in self.sub_blocks):
            return f"Khoảng {self._fmt_ms(s_ms)} – {self._fmt_ms(e_ms)} bị chồng lên khối phụ đề hiện có trên {cap_name}."
        self._pending_caption_in = None
        self.edit_begin.emit()
        self.caption_block_created.emit(s_ms, e_ms)
        self.update()
        return ""

    def merge_selected_markers_to_range(self, open_dialog: bool = True) -> str:
        """Gộp 2 marker đang chọn (Ctrl+Click) thành một Marker vùng duy nhất."""
        if self._guard_edit_lock():
            return self._edit_lock_reason or "Đang xử lý AI — tạm khoá chỉnh sửa timeline."
        if len(self.selected_markers) != 2:
            return "Hãy giữ Ctrl và chọn đúng 2 marker để tạo Marker vùng."
        (m1, c1), (m2, c2) = self.selected_markers
        if self._is_marker_locked(m1, c1) or self._is_marker_locked(m2, c2):
            return "Một trong hai marker đang bị khoá — mở khoá trước khi gộp."
        s1, e1 = self._marker_global_span(m1, c1)
        s2, e2 = self._marker_global_span(m2, c2)
        g1, g2 = min(s1, s2), max(e1, e2)
        if g2 <= g1:
            return "Hai marker đang chọn trùng vị trí."

        notes = [n for n in ((m1.get("note") or "").strip(), (m2.get("note") or "").strip()) if n]
        combined_note = "\n".join(notes)
        target_clip = c1 if (c1 is not None and c1 is c2) else None

        self.edit_begin.emit()
        for m_item, c_item in ((m1, c1), (m2, c2)):
            owner = self.sequence.markers if c_item is None else c_item.get("markers", [])
            owner[:] = [x for x in owner if x is not m_item]

        m_new = {
            "name": (m1.get("name") or f"Marker {len(self._marker_entries()) + 1}").strip(),
            "color": m1.get("color") or MARKER_COLORS[0][1],
            "note": combined_note,
        }
        if target_clip is not None:
            g2 = min(g2, target_clip["end_ms"])
            m_new.update(start=self._media_ms(target_clip, g1), end=self._media_ms(target_clip, g2))
            target_clip.setdefault("markers", []).append(m_new)
        else:
            m_new.update(start=int(g1), end=int(g2))
            self.sequence.markers.append(m_new)

        self._set_selection([], set())
        self._set_selected_markers([(m_new, target_clip)])
        self.update()
        self.markers_changed.emit()
        if open_dialog:
            self.edit_marker(m_new, target_clip, g1, g2)
        return ""

    def add_marker(self, use_in_out: bool = False) -> str:
        """
        M: marker điểm tại playhead; use_in_out: marker vùng theo In/Out. Đang chọn clip mà playhead / vùng nằm
        trên clip đó thì là marker của clip (đi theo clip), không thì của sequence. Trả lời nhắn khi không thêm được.
        """
        if self._guard_edit_lock():
            return self._edit_lock_reason or "Đang xử lý AI — tạm khoá chỉnh sửa timeline."
        if use_in_out and not self.has_in_out():
            return "Đặt In (I) và Out (O) trước khi thêm marker vùng."
        t1, t2 = (self.mark_in, self.mark_out) if use_in_out else (int(self.current_pos_ms),) * 2
        clip = next((c for c in self.selected_clips if c["start_ms"] <= t1 < c["end_ms"]), None)
        if clip is not None and self._is_clip_disabled(clip):
            return "Clip đang bị tắt (Disable) — bật lại trước khi thêm marker."
        if clip is not None and self._is_clip_locked(clip):
            return "Clip đang bị khoá — mở khoá trước khi thêm marker."
        if clip is None and not getattr(self.sequence, "markers_enabled", True):
            return "Dải Marker đang tắt — bật lại trước khi thêm marker."
        if clip is None and not getattr(self.sequence, "markers_targeted", True):
            return "Dải Marker đang tắt Target — bật Target [M] trước khi thêm marker."
        if clip is None and getattr(self.sequence, "markers_locked", False):
            return "Dải Marker đang bị khoá — mở khoá trước khi thêm marker."
        self.edit_begin.emit()
        m = {"name": f"Marker {len(self._marker_entries()) + 1}", "color": MARKER_COLORS[0][1], "note": ""}
        if clip is not None:
            t2 = min(t2, clip["end_ms"])
            m.update(start=self._media_ms(clip, t1), end=self._media_ms(clip, t2))
            clip.setdefault("markers", []).append(m)
        else:
            m.update(start=int(t1), end=int(t2))
            self.sequence.markers.append(m)
        self._set_selection([], set())
        self._set_selected_markers([(m, clip)])
        self.update()
        self.markers_changed.emit()
        return ""

    def adjacent_marker(self, direction: str) -> int | None:
        """Shift+M / Ctrl+Shift+M: đầu marker gần nhất sau / trước playhead."""
        pos = int(self.current_pos_ms)
        mk_targeted = bool(getattr(self.sequence, "markers_targeted", True))
        starts = sorted({
            int(g1)
            for _m, c, g1, _g2 in self._marker_entries()
            if c is not None or mk_targeted
        })
        if direction == "next":
            return next((t for t in starts if t > pos + 20), None)
        return next((t for t in reversed(starts) if t < pos - 20), None)

    def edit_marker(self, m: dict, clip: dict | None, g1: float, g2: float) -> bool:
        from src.ui.components.marker_dialog import MarkerDialog
        container_locked = (
            bool(getattr(self.sequence, "markers_locked", False))
            if clip is None else self._is_clip_locked(clip)
        )
        dlg = MarkerDialog(m, (g1, g2), clip["name"] if clip else "", self, read_only=container_locked)
        if dlg.exec() != MarkerDialog.Accepted or container_locked:
            return False
        self.edit_begin.emit()
        m.update(dlg.values())
        self.update()
        self.markers_changed.emit()
        return True

    # ---------------- Preset Marker vùng (CRUD) ----------------
    @staticmethod
    def _marker_presets() -> list[dict]:
        from src.core.system_settings import SystemSettingsManager
        return SystemSettingsManager().settings.marker_presets

    @staticmethod
    def _save_marker_presets():
        from src.core.system_settings import SystemSettingsManager
        SystemSettingsManager().save()

    def _apply_preset_to_marker(self, m: dict, preset: dict):
        m["name"] = preset["name"]
        if preset.get("color"):
            m["color"] = preset["color"]
        m["note"] = preset.get("note", "")

    def apply_marker_preset(self, preset: dict, entries: list | None = None, begin: bool = True) -> str:
        """Áp preset (tên/màu/ghi chú) lên các marker đã chọn, bỏ qua marker đang khoá."""
        entries = list(self.selected_markers if entries is None else entries)
        targets = [(m, c) for m, c in entries if not self._is_marker_locked(m, c)]
        if not targets:
            return "Marker đang bị khoá — mở khoá trước khi áp preset."
        if begin:
            self.edit_begin.emit()
        for m, _c in targets:
            self._apply_preset_to_marker(m, preset)
        self.update()
        self.markers_changed.emit()
        return ""

    def create_range_marker_from_preset(self, preset: dict) -> str:
        """Tạo Marker vùng theo In/Out rồi áp preset ngay (cùng 1 bước Undo)."""
        err = self.add_marker(use_in_out=True)
        if err:
            return err
        return self.apply_marker_preset(preset, list(self.selected_markers), begin=False)

    def _prompt_preset_name(self, title: str, default: str = "") -> str | None:
        from PySide6.QtWidgets import QInputDialog
        text, ok = QInputDialog.getText(self, title, "Tên preset:", text=default)
        return text.strip() if ok else None

    def _preset_result(self, err: str, ok_msg: str):
        event_bus.notify.emit("warning" if err else "success", err or ok_msg, 2200)

    def save_marker_as_preset(self, m: dict):
        from src.core.marker_presets import add_preset
        name = self._prompt_preset_name("Lưu preset Marker vùng", (m.get("name") or "").strip())
        if name is None:
            return
        err = add_preset(self._marker_presets(), name, m.get("color", ""), m.get("note", ""))
        if not err:
            self._save_marker_presets()
        self._preset_result(err, f"Đã lưu preset “{name}”.")

    def update_marker_preset(self, name: str, m: dict):
        from src.core.marker_presets import update_preset
        err = update_preset(self._marker_presets(), name, color=m.get("color", ""), note=m.get("note", ""))
        if not err:
            self._save_marker_presets()
        self._preset_result(err, f"Đã cập nhật preset “{name}” theo marker này.")

    def rename_marker_preset(self, name: str):
        from src.core.marker_presets import update_preset
        new_name = self._prompt_preset_name("Đổi tên preset", name)
        if new_name is None or new_name == name:
            return
        err = update_preset(self._marker_presets(), name, new_name=new_name)
        if not err:
            self._save_marker_presets()
        self._preset_result(err, f"Đã đổi tên preset thành “{new_name}”.")

    def delete_marker_preset(self, name: str):
        from src.core.marker_presets import delete_preset
        if delete_preset(self._marker_presets(), name):
            self._save_marker_presets()
            self._preset_result("", f"Đã xoá preset “{name}”.")

    def _add_marker_preset_menu(self, mk_sub, m: dict, is_locked: bool):
        """Menu con Preset trong menu Marker: chọn để áp, lưu mới / cập nhật / đổi tên / xoá."""
        from PySide6.QtWidgets import QMenu
        from src.ui.icons import get_icon
        presets = self._marker_presets()
        sub = QMenu(f"Preset marker vùng ({len(presets)})" if presets else "Preset marker vùng (trống)", mk_sub)
        sub.setIcon(get_icon("tag", "text_secondary"))
        mk_sub.addMenu(sub)
        for p in presets:
            act = sub.addAction(p["name"], lambda p=p: self._notify_if(self.apply_marker_preset(p)))
            act.setEnabled(not is_locked)
        if presets:
            sub.addSeparator()
        sub.addAction("Lưu marker này làm preset mới…", lambda: self.save_marker_as_preset(m))
        for title, handler in (
            ("Cập nhật preset từ marker này", lambda n: self.update_marker_preset(n, m)),
            ("Đổi tên preset", self.rename_marker_preset),
            ("Xoá preset", self.delete_marker_preset),
        ):
            manage = QMenu(title, sub)
            sub.addMenu(manage)
            manage.setEnabled(bool(presets))
            for p in presets:
                manage.addAction(p["name"], lambda n=p["name"], h=handler: h(n))

    @staticmethod
    def _notify_if(msg: str):
        if msg:
            event_bus.notify.emit("warning", msg, 2200)

    def _delete_marker(self, m: dict, clip: dict | None):
        if self._is_marker_locked(m, clip):
            event_bus.notify.emit("warning", "Marker đang bị khoá — mở khoá trước khi xoá.", 1800)
            return
        self.edit_begin.emit()
        owner = self.sequence.markers if clip is None else clip.get("markers", [])
        owner[:] = [x for x in owner if x is not m]
        self.selected_markers = [x for x in self.selected_markers if x[0] is not m]
        if self.selected_marker and self.selected_marker[0] is m:
            self.selected_marker = self.selected_markers[-1] if self.selected_markers else None
        if self.selected_edge and self.selected_edge[0] == "marker" and self.selected_edge[1] is m:
            self.selected_edge = None
        self.update()
        self.markers_changed.emit()

    def _add_marker_menu(self, menu, entry):
        """Chuột phải lên marker: lệnh của Marker nằm thẳng cấp 1 (không cascade đối tượng)."""
        from src.ui.icons import get_icon
        m, clip, g1, g2, _edge = entry
        g1, g2 = int(g1), int(g2)
        is_locked = self._is_marker_locked(m, clip)
        multi_n = len(self.selected_markers)
        m_name = (m.get("name") or "Marker").strip()
        if multi_n > 1:
            title = f"Marker · {multi_n} marker đã chọn"
        elif g2 > g1:
            title = f"Marker · {m_name} · {self._fmt_ms(g1)} – {self._fmt_ms(g2)}"
        else:
            title = f"Marker · {m_name} · {self._fmt_ms(g1)}"
        self._add_menu_section(menu, title, divider=not menu.isEmpty())
        mk_sub = menu

        if len(self.selected_markers) == 2:
            (m_a, c_a), (m_b, c_b) = self.selected_markers
            s_a, e_a = self._marker_global_span(m_a, c_a)
            s_b, e_b = self._marker_global_span(m_b, c_b)
            can_merge = (
                not self._is_marker_locked(m_a, c_a)
                and not self._is_marker_locked(m_b, c_b)
                and max(e_a, e_b) > min(s_a, s_b)
            )
            act_merge = mk_sub.addAction(
                get_icon("scissors", "primary"),
                "Tạo marker vùng từ 2 marker đã chọn",
                lambda: self.merge_selected_markers_to_range(open_dialog=True),
            )
            act_merge.setEnabled(can_merge)
            mk_sub.addSeparator()

        mk_sub.addAction(get_icon("edit", "text_secondary"), "Sửa marker..." if not is_locked else "Sửa marker (đang khoá)",
                         lambda: self.edit_marker(m, clip, g1, g2)).setEnabled(not is_locked)
        mk_sub.addAction(
            get_icon("unlock" if m.get("locked") else "lock", "warning" if m.get("locked") else "text_secondary"),
            "Mở khoá marker" if m.get("locked") else "Khoá marker",
            lambda: self.toggle_marker_locked(m, clip),
        )
        self._add_marker_preset_menu(mk_sub, m, is_locked)
        if clip is None:
            host_clip = next(
                (c for c in self.sequence.audio_main.clips if c["start_ms"] <= g1 and g2 <= c["end_ms"]),
                None,
            ) or next((c for c in self.sequence.all_clips() if c["start_ms"] <= g1 and g2 <= c["end_ms"]), None)
            if host_clip is not None and not self._is_clip_locked(host_clip):
                act_attach = mk_sub.addAction(
                    get_icon("link", "text_secondary"),
                    f"Gắn vào clip {host_clip.get('name', '')} (Sync theo clip)",
                    lambda c=host_clip: self.attach_marker_to_clip(m, c),
                )
                act_attach.setEnabled(not is_locked)
        else:
            act_detach = mk_sub.addAction(
                get_icon("link", "text_secondary"),
                "Tách ra dải Marker (Sequence)",
                lambda: self.detach_marker_to_sequence(m, clip),
            )
            act_detach.setEnabled(not is_locked)
        if g2 > g1:
            mk_sub.addSeparator()
            has_a1_mk = bool(self._clips_in_scope(g1, g2, clips=self.sequence.audio_main.clips))
            note_prompt = (m.get("note") or "").strip()
            act_mk_gen = mk_sub.addAction(
                get_icon("sparkles", "text_secondary"),
                "Tạo phụ đề vùng marker này" if has_a1_mk else "Tạo phụ đề vùng marker này (không chạm clip A1)",
                lambda p=note_prompt: self.generate_marker_region_requested.emit(g1, g2, p),
            )
            act_mk_gen.setEnabled(has_a1_mk)
        mk_sub.addSeparator()
        if multi_n > 1:
            any_unlocked = any(not self._is_marker_locked(sm, sc) for sm, sc in self.selected_markers)
            act_del = mk_sub.addAction(
                get_icon("trash", "text_secondary"),
                f"Xoá {multi_n} marker đã chọn\tDelete",
                self.delete_selection,
            )
            act_del.setEnabled(any_unlocked)
        else:
            act_del = mk_sub.addAction(get_icon("trash", "text_secondary"), "Xoá marker\tDelete", lambda: self._delete_marker(m, clip))
            act_del.setEnabled(not is_locked)

    @staticmethod
    def _fmt_ms(ms: float) -> str:
        s = max(0.0, ms / 1000.0)
        return f"{int(s // 60)}:{s % 60:06.3f}"

    @staticmethod
    def _contrast_text_color(bg: QColor) -> QColor:
        lum = 0.299 * bg.red() + 0.587 * bg.green() + 0.114 * bg.blue()
        return QColor("#111111" if lum > 155 else "#ffffff")

    def _paint_markers(self, painter, w: float, v_start: float, v_dur: float, h: int):
        """Marker sequence trên dải Marker riêng dưới thước đo; marker clip ở mép dưới mỗi khối clip."""
        painter.save()
        sel = self.selected_marker[0] if self.selected_marker else None
        font = painter.font()
        font.setPixelSize(9)
        font.setBold(True)
        painter.setFont(font)
        fm = painter.fontMetrics()
        lane_top, lane_h = self.RULER_HEIGHT + 1.0, self.MARKER_LANE_HEIGHT
        guide_y = self.HEADER_HEIGHT + 1.0

        for m, clip, g1, g2 in self._marker_entries():
            x1, x2 = (g1 - v_start) / v_dur * w, (g2 - v_start) / v_dur * w
            if x2 < -8 or x1 > w + 8:
                continue
            color = QColor(m.get("color") or MARKER_COLORS[0][1])
            is_sel = self._is_marker_selected(m)
            is_locked = self._is_marker_locked(m, clip)
            border_pen = (
                self._marker_sel_pen if is_sel
                else QPen(theme.qcolor("warning"), 1.2, Qt.DashLine) if is_locked
                else QPen(color.darker(145), 1.0)
            )

            if clip is None:
                if g2 > g1:
                    bar_w = max(4.0, x2 - x1)
                    bar = QRectF(x1, lane_top + 2.0, bar_w, lane_h - 4.0)
                    fill = QColor(color)
                    fill.setAlpha(210 if is_sel else 160)
                    painter.fillRect(bar, fill)
                    if bar_w >= 8.0:
                        painter.fillRect(QRectF(x1, bar.top(), 2.5, bar.height()), color)
                        painter.fillRect(QRectF(x1 + bar_w - 2.5, bar.top(), 2.5, bar.height()), color)
                    painter.setPen(border_pen)
                    painter.setBrush(Qt.NoBrush)
                    painter.drawRect(bar)
                    if (self.selected_edge is not None and self.selected_edge[0] == "marker"
                            and self.selected_edge[1] is m):
                        edge_side = self.selected_edge[2]
                        bracket_len = min(5.0, max(2.0, bar_w * 0.35))
                        ex = bar.left() if edge_side == "in" else bar.right()
                        dx = bracket_len if edge_side == "in" else -bracket_len
                        painter.fillRect(
                            QRectF(min(ex, ex + dx), bar.top() + 0.5, abs(dx), bar.height() - 1.0),
                            self._edge_tint_brush,
                        )
                        painter.setPen(self._edge_pen_sel)
                        painter.drawLine(QPointF(ex, bar.top()), QPointF(ex, bar.bottom()))
                        painter.drawLine(QPointF(ex, bar.top()), QPointF(ex + dx, bar.top()))
                        painter.drawLine(QPointF(ex, bar.bottom()), QPointF(ex + dx, bar.bottom()))
                    name = ("🔒 " + m.get("name", "")) if is_locked and m.get("name", "") else m.get("name", "")
                    if name and bar_w >= 28.0:
                        painter.setPen(self._contrast_text_color(color))
                        painter.drawText(
                            bar.adjusted(5.0, 0.0, -5.0, 0.0),
                            Qt.AlignLeft | Qt.AlignVCenter,
                            fm.elidedText(name, Qt.ElideRight, int(bar_w - 10)),
                        )
                else:
                    flag = QPolygonF([
                        QPointF(x1 - 4.5, lane_top + 2.0),
                        QPointF(x1 + 4.5, lane_top + 2.0),
                        QPointF(x1 + 4.5, lane_top + lane_h - 6.0),
                        QPointF(x1, lane_top + lane_h - 2.0),
                        QPointF(x1 - 4.5, lane_top + lane_h - 6.0),
                    ])
                    painter.setPen(border_pen)
                    painter.setBrush(color)
                    painter.drawPolygon(flag)
            else:
                for _top, bottom in self._clip_rows(clip):
                    if g2 > g1:
                        bar_w = max(4.0, x2 - x1)
                        bar = QRectF(x1, bottom - 6.0, bar_w, 5.0)
                        fill = QColor(color)
                        fill.setAlpha(220 if is_sel else 185)
                        painter.fillRect(bar, fill)
                        if bar_w >= 6.0:
                            painter.fillRect(QRectF(x1, bottom - self.CLIP_MARKER_HEIGHT, 2.0, self.CLIP_MARKER_HEIGHT), color)
                            painter.fillRect(QRectF(x1 + bar_w - 2.0, bottom - self.CLIP_MARKER_HEIGHT, 2.0, self.CLIP_MARKER_HEIGHT), color)
                        if is_sel:
                            painter.setPen(border_pen)
                            painter.setBrush(Qt.NoBrush)
                            painter.drawRect(bar)
                    else:
                        flag = QPolygonF([
                            QPointF(x1 - 4.0, bottom - 1.0),
                            QPointF(x1 + 4.0, bottom - 1.0),
                            QPointF(x1 + 4.0, bottom - 5.0),
                            QPointF(x1, bottom - 9.0),
                            QPointF(x1 - 4.0, bottom - 5.0),
                        ])
                        painter.setPen(border_pen)
                        painter.setBrush(color)
                        painter.drawPolygon(flag)

            if is_sel:
                # Marker đang chọn: chỉ dẫn dọc dưới phần header qua các track (không phủ đục thước đo)
                if g2 > g1:
                    hl = QColor(color)
                    hl.setAlpha(32)
                    painter.fillRect(QRectF(x1, guide_y, max(2.0, x2 - x1), h - guide_y), hl)
                else:
                    guide = QColor(color)
                    guide.setAlpha(140)
                    painter.setPen(QPen(guide, 1, Qt.DashLine))
                    painter.drawLine(QPointF(x1, guide_y), QPointF(x1, float(h)))

        if self._pending_marker_in is not None and v_dur > 0:
            px = (self._pending_marker_in - v_start) / v_dur * w
            if -8 <= px <= w + 8:
                pin_col = theme.qcolor("primary")
                painter.setPen(QPen(pin_col, 1.5, Qt.DashLine))
                painter.drawLine(QPointF(px, lane_top), QPointF(px, float(h)))
                painter.setPen(pin_col)
                painter.drawText(QRectF(px + 2.0, lane_top, 14.0, lane_h), Qt.AlignLeft | Qt.AlignVCenter, "[")
        painter.restore()

    def _block_at_playhead(self) -> int:
        t = self.current_pos_ms
        hits = [
            i for i in self._visible_sub_slice(t, t + 1)
            if self.sub_blocks[i][0] <= t < self.sub_blocks[i][1] and not self._is_block_disabled(i)
        ]
        chosen = [i for i in hits if i in self.selected_blocks]
        return (chosen or hits or [-1])[0]

    def _move_block_edge(self, idx: int, edge: str, t: int) -> bool:
        if self._is_block_disabled(idx):
            self._warn_item_disabled()
            return False
        if self._is_block_locked(idx):
            self._warn_item_locked()
            return False
        s_ms, e_ms = self.sub_blocks[idx]
        if edge == "in":
            prev_limit = self.sub_blocks[idx - 1][1] if idx > 0 else 0
            new = (max(prev_limit, min(e_ms - 80, t)), e_ms)
        else:
            next_limit = self.sub_blocks[idx + 1][0] if idx + 1 < len(self.sub_blocks) else self.duration_ms
            new = (s_ms, min(next_limit, max(s_ms + 80, t)))
        if new == (s_ms, e_ms):
            return False
        self.edit_begin.emit()
        subs = list(self.sub_blocks)
        subs[idx] = new
        self.sub_blocks = subs
        self._rebuild_sub_index()
        self.subtitles_batch_changed.emit(self.sub_blocks)
        self.update()
        return True

    def _is_block_disabled(self, idx: int) -> bool:
        if getattr(self._active_caption_track(), "hidden", False):
            return True
        return 0 <= idx < len(self.sub_disabled) and bool(self.sub_disabled[idx])

    def toggle_selection_disabled(self) -> str:
        """Shift+E: Bật/tắt (Enable/Disable) các clip hoặc khối phụ đề đang chọn như Premiere Pro."""
        if self._guard_edit_lock():
            return self._edit_lock_reason or "Đang xử lý AI — tạm khoá chỉnh sửa timeline."
        clips = list(self.selected_clips)
        blocks = sorted(i for i in self.selected_blocks if 0 <= i < len(self.sub_blocks))
        if not clips and not blocks:
            return "Chọn clip hoặc khối phụ đề trước để Bật/Tắt (Shift+E)."

        unlocked_clips = [c for c in clips if not self._is_clip_locked(c)]
        unlocked_blocks = [i for i in blocks if not self._is_block_locked(i)]
        if not unlocked_clips and not unlocked_blocks:
            self._warn_item_locked()
            return "Mục hoặc track đang bị khoá."

        any_enabled = any(not c.get("disabled", False) for c in unlocked_clips) or any(
            not (0 <= i < len(self.sub_disabled) and self.sub_disabled[i]) for i in unlocked_blocks
        )
        disable = bool(any_enabled)
        self.edit_begin.emit()

        if unlocked_clips:
            for c in unlocked_clips:
                c["disabled"] = disable
            self._invalidate_path_cache()
            self.clips_trimmed.emit()

        if unlocked_blocks:
            if len(self.sub_disabled) < len(self.sub_blocks):
                self.sub_disabled.extend([False] * (len(self.sub_blocks) - len(self.sub_disabled)))
            for i in unlocked_blocks:
                self.sub_disabled[i] = disable
            self.blocks_disabled_changed.emit(unlocked_blocks, disable)

        self.update()
        total = len(unlocked_clips) + len(unlocked_blocks)
        return f"Đã tắt {total} mục (Disable)." if disable else f"Đã bật lại {total} mục (Enable)."

    def trim_to_playhead(self, edge: str) -> str:
        """Q (edge='in') / E (edge='out'): chỉ trim đầu/cuối khối phụ đề trên track Captions (tạm tắt với Video/Audio)."""
        if self._guard_edit_lock():
            return self._edit_lock_reason or "Đang xử lý AI — tạm khoá chỉnh sửa timeline."
        if not getattr(self._active_caption_track(), "targeted", True):
            return f"Track phụ đề {self._active_caption_track().name} đang tắt Target."
        idx = self._block_at_playhead()
        if idx == -1:
            return "Playhead không nằm trên khối phụ đề nào."
        return "" if self._move_block_edge(idx, edge, int(self.current_pos_ms)) else "Khối đã ở sát giới hạn."

    def _move_marker_edge(self, m: dict, edge: str, t: int) -> bool:
        if self._is_marker_locked(m, None):
            self._warn_item_locked()
            return False
        hi_limit = int(self.duration_ms) if self.duration_ms > 0 else max(int(t), int(m["end"]))
        t = max(0, min(hi_limit, int(t)))
        s_ms, e_ms = int(m["start"]), int(m["end"])
        if e_ms <= s_ms:
            if t == s_ms:
                return False
            if t > s_ms:
                new_s, new_e, new_side = s_ms, t, "out"
            else:
                new_s, new_e, new_side = t, s_ms, "in"
        elif edge == "in":
            new_s, new_e, new_side = max(0, min(e_ms - 40, t)), e_ms, "in"
        else:
            new_s, new_e, new_side = s_ms, min(hi_limit, max(s_ms + 40, t)), "out"
        if (new_s, new_e) == (s_ms, e_ms):
            return False
        self.edit_begin.emit()
        m["start"] = int(new_s)
        m["end"] = int(new_e)
        self.selected_edge = ("marker", m, new_side)
        self.sequence.markers.sort(key=lambda x: x["start"])
        self.markers_changed.emit()
        self.update()
        return True

    def move_selected_edge_to_playhead(self) -> str:
        """W: Extend to Playhead — dời mép khối phụ đề (C1) hoặc marker trên dải Marker tới playhead."""
        if self._guard_edit_lock():
            return self._edit_lock_reason or "Đang xử lý AI — tạm khoá chỉnh sửa timeline."

        if self.selected_edge is not None and self.selected_edge[0] == "marker":
            if not getattr(self.sequence, "markers_enabled", True):
                return "Track Marker đang bị tắt."
            m = self.selected_edge[1]
            side = self.selected_edge[2]
            if any(x is m for x in self.sequence.markers):
                return "" if self._move_marker_edge(m, side, int(self.current_pos_ms)) else "Mép marker đã ở playhead hoặc bị khoá."
            self.selected_edge = None

        if self.selected_edge is None and self.selected_marker is not None and self.selected_marker[1] is None:
            if not getattr(self.sequence, "markers_enabled", True):
                return "Track Marker đang bị tắt."
            m = self.selected_marker[0]
            if any(x is m for x in self.sequence.markers):
                t = int(self.current_pos_ms)
                s_ms, e_ms = int(m["start"]), int(m["end"])
                if e_ms <= s_ms:
                    side = "out" if t >= s_ms else "in"
                elif t >= e_ms:
                    side = "out"
                elif t <= s_ms:
                    side = "in"
                else:
                    side = "in" if (t - s_ms) <= (e_ms - t) else "out"
                return "" if self._move_marker_edge(m, side, t) else "Mép marker đã ở playhead hoặc bị khoá."

        if self.selected_edge is None or self.selected_edge[0] != "sub":
            return "Bấm chọn mép khối phụ đề hoặc marker trên dải Marker trước."
        idx = int(self.selected_edge[1])
        edge = self.selected_edge[2]
        if idx < 0 or idx >= len(self.sub_blocks):
            return "Bấm chọn mép khối phụ đề hoặc marker trên dải Marker trước."
        return "" if self._move_block_edge(idx, edge, int(self.current_pos_ms)) else "Mép đã ở playhead hoặc bị khối kề chặn."

    def _is_selected(self, clip: dict) -> bool:
        return any(c is clip for c in self.selected_clips)

    def _set_selection(
        self,
        clips: list[dict],
        blocks: set[int],
        markers: list[tuple[dict, dict | None]] | None = None,
    ):
        new_clips = list(clips)
        new_blocks = set(blocks)
        new_markers = list(markers) if markers is not None else []
        same_clips = len(new_clips) == len(self.selected_clips) and all(
            a is b for a, b in zip(new_clips, self.selected_clips)
        )
        same_markers = len(new_markers) == len(self.selected_markers) and all(
            a[0] is b[0] and a[1] is b[1] for a, b in zip(new_markers, self.selected_markers)
        )
        if same_clips and new_blocks == self.selected_blocks and same_markers:
            if self._marquee_rect is not None:
                self.update()
            return
        self.selected_markers = new_markers
        self.selected_marker = new_markers[-1] if new_markers else None
        self.selected_clips = new_clips
        self.selected_blocks = new_blocks
        self.update()
        if len(new_blocks) == 1 and self._marquee_rect is None:
            self.block_selected.emit(next(iter(new_blocks)))

    def _select_from(self, t_ms: int, track: Track | None, forward: bool):
        """Chọn mọi clip/câu từ t_ms về sau (hoặc về trước), trên mọi track hoặc chỉ một track. Gồm cả mục nằm dưới chuột."""
        def hit(s_ms, e_ms):
            return e_ms > t_ms if forward else s_ms < t_ms
        tracks = [track] if track is not None else self.sequence.tracks
        clips = list({id(c): c for t in tracks if t.kind != "caption" for c in t.clips
                      if hit(c["start_ms"], c["end_ms"])}.values())
        blocks = set()
        if track is None or track is self._active_caption_track():
            blocks = {i for i, (s_ms, e_ms) in enumerate(self.sub_blocks) if hit(s_ms, e_ms)}
        self._set_selection(clips, blocks)

    def _refresh_track_tool(self, shift: bool, x: float, y: float):
        """
        Công cụ A: Shift (chỉ một track) đổi giữa chừng thì chọn lại theo điểm bấm ban đầu và kéo tiếp
        từ đúng chỗ, như nhấn Shift trước khi bấm.
        """
        if shift == self._track_tool_shift or self._press_pos is None:
            return
        self._track_tool_shift = shift
        for c, start in self._group:  # Trả nhóm cũ về chỗ trước khi chọn lại
            dur = c["end_ms"] - c["start_ms"]
            c["start_ms"], c["end_ms"] = start, start + dur
        for t in self.sequence.tracks:
            t.clips.sort(key=lambda c: c["start_ms"])
        if self._group_blocks:
            self.sub_blocks = list(self._initial_sub_blocks)
        press = self._press_pos
        self._select_from(self._ms_at(press.x()), self.track_at(press.y()) if shift else None, self.tool == "track_fwd")
        self._begin_group_drag(press.x(), None)
        if self._interaction_target == "group_move":
            self._drag_group(x, y)

    def _begin_group_drag(self, x: float, anchor: tuple[dict, str] | None):
        enabled_clips = [c for c in self.selected_clips if not self._is_clip_disabled(c)]
        enabled_blocks = [i for i in self.selected_blocks if not self._is_block_disabled(i)]
        if (self.selected_clips or self.selected_blocks) and not enabled_clips and not enabled_blocks:
            self._warn_item_disabled()
            self._clip_candidate = None
            return
        self._group = [(c, c["start_ms"]) for c in enabled_clips if not self._is_clip_locked(c)]
        self._group_blocks = {i for i in enabled_blocks if not self._is_block_locked(i)}
        if (enabled_clips or enabled_blocks) and not self._group and not self._group_blocks:
            self._warn_item_locked()
            self._clip_candidate = None
            return
        self._group_delta = 0
        self._initial_sub_blocks = list(self.sub_blocks)
        self._initial_seq_markers = [(m, int(m["start"]), int(m["end"])) for m in self.sequence.markers]
        self._initial_marks = (self.mark_in, self.mark_out)
        orig_spans = [(old_s, old_s + (c["end_ms"] - c["start_ms"])) for c, old_s in self._group]
        if orig_spans and getattr(self.sequence, "markers_synced", True):
            self._synced_drag_marker_ids = {
                id(m) for m, ms, me in self._initial_seq_markers
                if any(os_ <= ms <= oe_ or os_ <= me <= oe_ for os_, oe_ in orig_spans)
            }
        else:
            self._synced_drag_marker_ids = set()
        if orig_spans and getattr(self.sequence, "in_out_synced", True):
            self._synced_drag_inout = any(
                m is not None and any(os_ <= int(m) <= oe_ for os_, oe_ in orig_spans)
                for m in self._initial_marks
            )
        else:
            self._synced_drag_inout = False
        self._drag_start_x = x
        self._clip_candidate = (
            anchor
            if (anchor and not self._is_clip_locked(anchor[0]) and not self._is_clip_disabled(anchor[0]))
            else None
        )
        if self._clip_candidate:
            self._clip_origin_start = self._clip_candidate[0]["start_ms"]
            self._clip_origin_track = self.sequence.track_of(*self._clip_candidate)

    def _drag_group(self, x: float, y: float) -> bool:
        """
        Dời cả nhóm đang chọn theo chuột. Kéo đúng một clip thì còn đổi được track cùng loại.
        False khi chưa vượt ngưỡng kéo, để bấm thường vẫn là seek/chọn.
        """
        single = self._clip_candidate if len(self._group) == 1 else None
        target = self.track_at(y) if single else None
        target = (
            target
            if target is not None and single and target.kind == single[1] and not target.locked and not self._is_track_disabled(target)
            else None
        )
        cap_target = self._resolve_caption_drop_target(y) if (self._group_blocks and not self._group) else None
        want_create_cap = self._should_create_caption_track_at(y) if (self._group_blocks and not self._group and cap_target is None) else False
        if self._interaction_target != "group_move":
            changed_track = (target is not None and target is not self._clip_origin_track) or (cap_target is not None) or want_create_cap
            if abs(x - self._drag_start_x) <= 4.0 and not changed_track:
                return False
            self._interaction_target = "group_move"
            self._is_scrubbing_playhead = False
            self.setCursor(Qt.ClosedHandCursor)
            self._build_drag_overlays()
        self._sub_drag_target_track = cap_target
        self._sub_drag_create_new_track = want_create_cap

        ms_per_px = self.view_duration_ms / max(1.0, float(self.width()))
        wanted = int((x - self._drag_start_x) * ms_per_px)
        ex_clips = {id(c) for c, _ in self._group}
        ex_blocks = set(self._group_blocks)
        snap_targets = self._collect_snap_targets(
            exclude_clips=ex_clips,
            exclude_blocks=ex_blocks,
            exclude_markers=self._synced_drag_marker_ids,
            exclude_inout=self._synced_drag_inout,
        )
        edge_origins: list[int] = []
        for c, start in self._group:
            dur = c["end_ms"] - c["start_ms"]
            edge_origins.extend((start, start + dur))
        for i in self._group_blocks:
            if 0 <= i < len(self._initial_sub_blocks):
                edge_origins.extend(self._initial_sub_blocks[i])

        if single:
            clip, kind = single
            snapped_delta, snap_ms = self._snap_delta(wanted, edge_origins, snap_targets, lo=-self._clip_origin_start)
            self._snap_guide_ms = snap_ms
            self.sequence.move_clip(clip, self._clip_origin_start + snapped_delta, kind, target)
            delta = clip["start_ms"] - self._clip_origin_start
        else:
            # Đưa nhóm về vị trí gốc rồi mới tính giới hạn, để giới hạn không phụ thuộc lần di chuột trước
            for c, start in self._group:
                dur = c["end_ms"] - c["start_ms"]
                c["start_ms"], c["end_ms"] = start, start + dur
            lo, hi = (self.sequence.group_delta_bounds([c for c, _ in self._group]) if self._group
                      else (-float("inf"), float("inf")))
            if self._group_blocks and not ((self._alt_held() or cap_target is not None or want_create_cap) and not self._group):
                # Alt+kéo chỉ câu hoặc kéo sang track phụ đề khác: thả được ở bất kỳ chỗ trống nào, lúc thả mới kiểm tra chồng câu
                b_lo, b_hi = self._block_group_bounds()
                lo, hi = max(lo, b_lo), min(hi, b_hi)
            elif self._group_blocks:
                lo = max(lo, -min(self._initial_sub_blocks[i][0] for i in self._group_blocks))
            snapped_wanted, snap_ms = self._snap_delta(wanted, edge_origins, snap_targets, lo=lo, hi=hi)
            self._snap_guide_ms = snap_ms
            delta = int(max(lo, min(hi, snapped_wanted)))
            for c, start in self._group:
                dur = c["end_ms"] - c["start_ms"]
                c["start_ms"], c["end_ms"] = start + delta, start + delta + dur
            for t in self.sequence.tracks:
                t.clips.sort(key=lambda c: c["start_ms"])
        self._group_delta = delta
        # Marker và vùng In/Out đồng bộ di chuyển trực tiếp theo clip khi đang kéo
        if self._group:
            self.sync_markers_for_moved_clips(
                self._group, delta, initial_markers=self._initial_seq_markers, emit_signals=False
            )
            self.sync_in_out_for_moved_clips(self._group, delta, initial_marks=self._initial_marks)
        # Câu C1 đang chọn dời theo ngay để thấy; câu liên kết của clip được dời thật khi nhả chuột
        self.sub_blocks = [(s_ms + delta, e_ms + delta) if i in self._group_blocks else (s_ms, e_ms)
                           for i, (s_ms, e_ms) in enumerate(self._initial_sub_blocks)]
        self._drag_dx = delta / max(1.0, self.view_duration_ms) * self.width()
        self.update()
        return True

    def _shift_scope(self, idx: int):
        """
        Phạm vi của Shift+kéo mép IN/OUT: đang chọn nhiều câu và câu được kéo nằm trong vùng chọn thì chỉ cụm đó
        (sửa đúng đoạn cần sửa); không thì mọi câu như mặc định.
        """
        if len(self.selected_blocks) > 1 and idx in self.selected_blocks:
            return self.selected_blocks
        return range(len(self._initial_sub_blocks))

    def _block_group_bounds(self) -> tuple[float, float]:
        """Độ dời (min, max) để mọi câu đang kéo không chạm câu ngoài nhóm và không lùi qua 0."""
        blocks = self._initial_sub_blocks
        lo, hi = -float("inf"), float("inf")
        for i in self._group_blocks:
            s_ms, e_ms = blocks[i]
            prev_end = max((blocks[j][1] for j in range(len(blocks)) if j not in self._group_blocks and blocks[j][1] <= s_ms), default=0)
            next_start = min((blocks[j][0] for j in range(len(blocks)) if j not in self._group_blocks and blocks[j][0] >= e_ms), default=None)
            lo = max(lo, prev_end - s_ms)
            if next_start is not None:
                hi = min(hi, next_start - e_ms)
        return lo, hi

    def _alt_held(self) -> bool:
        # Lần phát lại khi vừa nhấn/nhả Alt dùng trạng thái của sự kiện phím (xem _live_mods)
        from PySide6.QtWidgets import QApplication
        mods = self._replay_mods if self._replay_mods is not None else QApplication.keyboardModifiers()
        return bool(mods & Qt.AltModifier)

    def _duplicate_dragged_blocks(self, indices: list[int]):
        """
        Alt lúc nhả chuột (như Premiere): câu gốc về chỗ cũ, bản sao nằm ở chỗ thả. Giới hạn khi kéo chỉ chặn chồng
        câu ngoài nhóm nên bản sao vẫn có thể đè lên chính câu gốc: chồng câu nào thì huỷ, báo người dùng.
        """
        from src.core.event_bus import event_bus
        orig, moved = self._initial_sub_blocks, self.sub_blocks
        self.sub_blocks = list(orig)
        self.update()
        copies = [(i, moved[i][0], moved[i][1]) for i in indices if moved[i] != orig[i]]
        if not copies:
            return
        if any(s_ms < oe and e_ms > os_ for _, s_ms, e_ms in copies for os_, oe in orig):
            event_bus.notify.emit("warning", "Bản sao sẽ chồng lên khối phụ đề khác: thả vào chỗ trống.", 2500)
            return
        self.blocks_duplicated.emit(copies)

    def _should_create_caption_track_at(self, y: float) -> bool:
        """Giống Premiere: kéo khối phụ đề kịch lên trên track phụ đề cao nhất (vùng thước/header) -> tự tạo track mới."""
        cap_tracks = self.sequence.caption_tracks()
        if not cap_tracks:
            return False
        top_cap = cap_tracks[0]
        try:
            top_y, _ = self._row(top_cap)
        except StopIteration:
            top_y = self.HEADER_HEIGHT + 1.0
        return y < top_y

    def _resolve_caption_drop_target(self, y: float) -> Track | None:
        """Trả về track phụ đề khác track đang focus nếu con trỏ đang nằm trên nó."""
        t = self.track_at(y)
        if t is not None and t.kind == "caption" and t is not self._active_caption_track():
            return t
        return None

    def _target_track_drop_blocked_reason(self, target_track: Track, ranges: list[tuple[int, int]]) -> str:
        """Kiểm tra điều kiện thả khối phụ đề lên `target_track`. Trả về chuỗi rỗng nếu hợp lệ."""
        t_name = getattr(target_track, "name", "C?")
        if getattr(target_track, "locked", False):
            return f"Track {t_name} đang bị khoá — không thể thả phụ đề."
        if self._is_track_disabled(target_track):
            return f"Track {t_name} đang bị ẩn/tắt — bật lại trước khi thả phụ đề."
        existing = [
            (int(blk.start_ms), int(blk.end_ms))
            for blk in (getattr(target_track, "subtitle_blocks", None) or ())
            if not getattr(blk, "is_metadata", False) and not getattr(blk, "is_header_metadata", False)
        ]
        for s_ms, e_ms in ranges:
            if any(s_ms < be and e_ms > bs for bs, be in existing):
                return f"Vị trí thả trên {t_name} bị chồng lên khối phụ đề hiện có — chọn chỗ trống."
        return ""

    def _commit_cross_track_block_drop(self, target_track: Track, indices: list[int], copy_mode: bool):
        """Hoàn tất kéo thả / Alt+kéo khối phụ đề sang một track phụ đề khác."""
        from src.core.event_bus import event_bus
        orig = list(self._initial_sub_blocks)
        moved = list(self.sub_blocks)
        self.sub_blocks = orig
        self._sub_drag_target_track = None
        self.update()
        items = [(i, int(moved[i][0]), int(moved[i][1])) for i in indices if 0 <= i < len(moved)]
        if not items:
            return
        reason = self._target_track_drop_blocked_reason(target_track, [(s, e) for _, s, e in items])
        if reason:
            event_bus.notify.emit("warning", reason, 2500)
            return
        self.blocks_moved_to_track.emit(target_track, items, bool(copy_mode))

    def _finish_group_drag(self):
        drop_target = self._sub_drag_target_track
        create_new = self._sub_drag_create_new_track
        self._sub_drag_target_track = None
        self._sub_drag_create_new_track = False
        if self._group_blocks and not self._group and create_new:
            blocks = sorted(self._group_blocks)
            self._group_blocks = set()
            new_track = self.add_track("caption")
            if new_track is not None and new_track.kind == "caption":
                self._commit_cross_track_block_drop(new_track, blocks, self._alt_held())
            return
        if self._group_blocks and not self._group and drop_target is not None:
            blocks = sorted(self._group_blocks)
            self._group_blocks = set()
            self._commit_cross_track_block_drop(drop_target, blocks, self._alt_held())
            return
        if self._group_blocks and not self._group and self._alt_held():
            blocks = sorted(self._group_blocks)
            self._group_blocks = set()
            self._duplicate_dragged_blocks(blocks)
            return
        anchor = self._clip_candidate
        moved = list(self._group)
        changed = any(c["start_ms"] != start for c, start in moved) or (
            anchor is not None and self.sequence.track_of(*anchor) is not self._clip_origin_track)
        dialogue = ""
        if anchor is not None and len(moved) == 1:
            main = self.sequence.audio_main
            now_track = self.sequence.track_of(*anchor)
            dialogue = ("entered" if now_track is main and self._clip_origin_track is not main else
                        "left" if self._clip_origin_track is main and now_track is not main else "")
        blocks = sorted(self._group_blocks)
        init_markers = self._initial_seq_markers
        init_marks = self._initial_marks
        self._group, self._group_blocks = [], set()
        self._initial_seq_markers = []
        self._initial_marks = None
        self._synced_drag_marker_ids = set()
        self._synced_drag_inout = False
        if changed or (blocks and self._group_delta):
            if moved:
                self.sequence.edited = True
                self.sync_markers_for_moved_clips(
                    moved, self._group_delta, initial_markers=init_markers, emit_signals=False
                )
                self.sync_in_out_for_moved_clips(moved, self._group_delta, initial_marks=init_marks)
                if any((int(m["start"]), int(m["end"])) != (os_, oe_) for m, os_, oe_ in init_markers):
                    self.markers_changed.emit()
            self.clips_moved.emit(moved, self._group_delta, blocks, dialogue)

    def selected_audio_main_clips(self) -> list[dict]:
        return [c for c in self.selected_clips if self.sequence.track_of(c, "audio") is self.sequence.audio_main]

    def open_speed_dialog(self) -> bool:
        """Ctrl+F khi đang chọn clip: hộp đổi tốc độ cho mọi clip đang chọn. False nếu không chọn clip nào."""
        if self._guard_edit_lock():
            return False
        if not self.selected_clips:
            return False
        active_clips = [c for c in self.selected_clips if not self._is_clip_disabled(c)]
        if not active_clips:
            self._warn_item_disabled()
            return True
        unlocked_clips = [c for c in active_clips if not self._is_clip_locked(c)]
        if not unlocked_clips:
            self._warn_item_locked()
            return True
        self.edit_begin.emit()
        if self.speed_editor is not None:
            self.speed_editor(list(unlocked_clips))
        return True

    def _begin_marquee(self, pos: QPointF, additive: bool):
        """Bắt đầu kéo bôi vùng chọn (marquee) thống nhất trên mọi track kể cả dải Marker."""
        clamped = QPointF(pos.x(), max(self.RULER_HEIGHT + 1.0, pos.y()))
        self._interaction_target = "marquee"
        self._marquee_origin = clamped
        self._marquee_rect = QRectF(clamped, clamped)
        self._marquee_press_selection = (list(self.selected_clips), set(self.selected_blocks))
        self._marquee_press_markers = list(self.selected_markers)
        if not additive:
            self.clear_selection()
        self.update()

    def _update_marquee(self, pos: QPointF, additive: bool):
        """Chọn mọi marker, phụ đề và clip chạm khung quét; giữ Ctrl/Shift thì cộng thêm vùng chọn lúc bấm."""
        if self._marquee_origin is None:
            return
        w = max(1.0, float(self.width()))
        v_start, v_dur = self.view_start_ms, self.view_duration_ms
        to_x = lambda ms: (ms - v_start) / v_dur * w

        clamped_pos = QPointF(pos.x(), max(self.RULER_HEIGHT + 1.0, pos.y()))
        rect = QRectF(self._marquee_origin, clamped_pos).normalized()
        self._marquee_rect = rect
        t_left = v_start + (rect.left() / w) * v_dur
        t_right = v_start + (rect.right() / w) * v_dur
        base_clips, base_blocks = self._marquee_press_selection if additive else ([], set())
        clips = list(base_clips)
        seen_clip_ids = {id(c) for c in clips}
        blocks = set(base_blocks)

        markers: list[tuple[dict, dict | None]] = list(self._marquee_press_markers) if additive else []
        seen_marker_ids = {id(m) for m, _c in markers}
        lane_top, lane_bottom = self.RULER_HEIGHT + 1.0, float(self.HEADER_HEIGHT)
        if (
            getattr(self.sequence, "markers_enabled", True)
            and v_dur > 0
            and lane_bottom >= rect.top()
            and lane_top <= rect.bottom()
        ):
            for m in self.sequence.markers:
                if id(m) in seen_marker_ids:
                    continue
                g1, g2 = float(m["start"]), float(m["end"])
                if g2 > g1:
                    mx1 = to_x(g1)
                    mx2 = max(mx1 + 4.0, to_x(g2))
                else:
                    cx = to_x(g1)
                    mx1, mx2 = cx - 4.5, cx + 4.5
                if mx2 >= rect.left() and mx1 <= rect.right():
                    markers.append((m, None))
                    seen_marker_ids.add(id(m))

        for track, top, bottom in self._rows:
            if bottom < rect.top() or top > rect.bottom():
                continue
            if track is self._active_caption_track():
                for i in self._visible_sub_slice(t_left, t_right):
                    s_ms, e_ms = self.sub_blocks[i]
                    if to_x(e_ms) >= rect.left() and to_x(s_ms) <= rect.right():
                        blocks.add(i)
            elif track.kind != "caption":
                for c in track.clips:
                    cid = id(c)
                    if cid not in seen_clip_ids and to_x(c["end_ms"]) >= rect.left() and to_x(c["start_ms"]) <= rect.right():
                        clips.append(c)
                        seen_clip_ids.add(cid)
        self._set_selection(clips, blocks, markers=markers)

    # ---------------- In/Out + vùng ngôn ngữ ----------------
    def set_mark_in(self, ms: int | None = None):
        val = int(self.current_pos_ms if ms is None else ms)
        if self.duration_ms > 0:
            val = max(0, min(self.duration_ms, val))
        self.mark_in = val
        if self.mark_out is not None and self.mark_out <= self.mark_in:
            self.mark_out = None
            event_bus.notify.emit("info", f"Đã đặt điểm In tại {self._fmt_ms(val)} (đặt lại điểm Out bằng phím O).", 1800)
        self.update()

    def set_mark_out(self, ms: int | None = None):
        val = int(self.current_pos_ms if ms is None else ms)
        if self.duration_ms > 0:
            val = max(0, min(self.duration_ms, val))
        self.mark_out = val
        if self.mark_in is not None and self.mark_in >= self.mark_out:
            self.mark_in = None
            event_bus.notify.emit("info", f"Đã đặt điểm Out tại {self._fmt_ms(val)} (đặt lại điểm In bằng phím I).", 1800)
        self.update()

    def toggle_mark_in_out(self, ms: int | None = None):
        """1 phím thay cho I và O: lần 1 đặt In, lần 2 đặt Out; đủ cặp thì lần kế bắt đầu vòng mới bằng In."""
        pos = int(self.current_pos_ms if ms is None else ms)
        if self.mark_in is None or self.has_in_out() or pos <= self.mark_in:
            # pos <= In: Out phải sau In, nên coi là đặt lại In thay vì xoá In như set_mark_out
            if self.has_in_out():
                self.mark_out = None
            self.set_mark_in(ms)
        else:
            self.set_mark_out(ms)

    def clear_mark_in(self):
        self.mark_in = None
        self.update()

    def clear_mark_out(self):
        self.mark_out = None
        self.update()

    def clear_marks(self):
        self.mark_in = self.mark_out = None
        self.update()

    def has_in_out(self) -> bool:
        return self.mark_in is not None and self.mark_out is not None and self.mark_out > self.mark_in

    def _inout_handle_rect(self, kind: str, w: float, v_start: float, v_dur: float) -> QRectF | None:
        mark = self.mark_in if kind == "in" else self.mark_out
        if mark is None or v_dur <= 0:
            return None
        mx = ((mark - v_start) / v_dur) * w
        fw = self.INOUT_FLAG_W
        if mx < -fw or mx > w + fw:
            return None
        fh = self.RULER_HEIGHT - 2.0
        # IN hướng ra bên trái vạch, OUT hướng ra bên phải vạch để hai thẻ không bao giờ đè nhau
        if kind == "in":
            rx = mx - fw if mx >= fw else mx
        else:
            rx = mx if mx <= (w - fw) else mx - fw
        return QRectF(rx, 1.0, fw, fh)

    def _hit_test_inout(self, x: float, y: float) -> str | None:
        if y < 0 or y > self.RULER_HEIGHT + 2 or self.duration_ms <= 0:
            return None
        w = float(self.width())
        v_start, v_dur = self.view_start_ms, self.view_duration_ms
        if v_dur <= 0 or w <= 0:
            return None

        hit_in = False
        r_in = self._inout_handle_rect("in", w, v_start, v_dur)
        if r_in is not None and self.mark_in is not None:
            ix = ((self.mark_in - v_start) / v_dur) * w
            hit_in = r_in.adjusted(-3.0, 0.0, 3.0, 0.0).contains(x, y) or abs(x - ix) <= 5.0

        hit_out = False
        r_out = self._inout_handle_rect("out", w, v_start, v_dur)
        if r_out is not None and self.mark_out is not None:
            ox = ((self.mark_out - v_start) / v_dur) * w
            hit_out = r_out.adjusted(-3.0, 0.0, 3.0, 0.0).contains(x, y) or abs(x - ox) <= 5.0

        if hit_in and hit_out and self.mark_in is not None and self.mark_out is not None:
            ix = ((self.mark_in - v_start) / v_dur) * w
            ox = ((self.mark_out - v_start) / v_dur) * w
            return "in" if x <= (ix + ox) * 0.5 else "out"
        if hit_in:
            return "in"
        if hit_out:
            return "out"
        return None

    def _blocks_in_range(self, start_ms: int, end_ms: int) -> set[int]:
        return {
            i for i in self._visible_sub_slice(start_ms, end_ms)
            if self.sub_blocks[i][1] > start_ms and self.sub_blocks[i][0] < end_ms
        }

    def _blocks_in_clips(self, clips: list[dict] | None) -> set[int]:
        out: set[int] = set()
        for c in clips or ():
            out.update(self._blocks_in_range(c["start_ms"], c["end_ms"]))
        return out

    def build_caption_scopes(self, main_clips: list[dict] | None = None) -> dict:
        """Tính sẵn các phạm vi câu phụ đề (đang chọn / In-Out / toàn bộ) để menu và dialog dùng chung."""
        clip_blocks = self._blocks_in_clips(main_clips)
        if self.selected_blocks:
            selected = set(self.selected_blocks)
            selected_label = f"{len(selected)} câu đang chọn"
        elif clip_blocks:
            selected = clip_blocks
            n_clips = len(main_clips or ())
            selected_label = f"{len(selected)} câu của {n_clips} clip đang chọn"
        else:
            selected = set()
            selected_label = ""

        has_io = self.has_in_out()
        in_out = self._blocks_in_range(self.mark_in, self.mark_out) if has_io else set()
        in_out_span = f"{self.mark_in / 1000:.1f}s – {self.mark_out / 1000:.1f}s" if has_io else ""
        return {
            "selected": selected,
            "selected_label": selected_label,
            "clip_blocks": clip_blocks,
            "has_in_out": has_io,
            "in_out": in_out,
            "in_out_span": in_out_span,
            "all_count": len(self.sub_blocks),
        }

    @staticmethod
    def _snap_gap_ms() -> int:
        """Ngưỡng snap đang đặt trong Cài đặt (ms). Lỗi đọc cấu hình thì dùng 800."""
        try:
            from src.core.system_settings import SystemSettingsManager
            return int(getattr(SystemSettingsManager().settings, "snap_gap_ms", 800))
        except Exception:
            return 800

    def _add_caption_edit_menu(
        self,
        menu,
        main_clips: list[dict] | None = None,
        inline_primary: bool = False,
        include_clip_select: bool = True,
        is_locked: bool = False,
    ):
        """
        Thao tác biên tập phụ đề (cắt, gộp, snap, rechunk, chuẩn hoá văn bản, chọn nhanh).
        inline_primary=True (chuột phải lên khối phụ đề C1): hiện trực tiếp; False: gom vào menu con.
        """
        if not self.sub_blocks:
            return
        from PySide6.QtWidgets import QMenu
        from src.ui.icons import get_icon
        from src.core.system_settings import SystemSettingsManager
        from src.ui.components.caption_menu import populate_caption_edit_menu

        target_menu = menu if inline_primary else QMenu("Biên tập phụ đề", menu)
        if not inline_primary:
            target_menu.setIcon(get_icon("file_text", "text_secondary"))

        scopes = self.build_caption_scopes(main_clips)
        in_out = scopes["in_out"]
        has_io = scopes["has_in_out"]
        can_cut = any(
            self.sub_blocks[i][0] < self.current_pos_ms < self.sub_blocks[i][1]
            for i in self._visible_sub_slice(self.current_pos_ms, self.current_pos_ms + 1)
        )
        populate_caption_edit_menu(
            target_menu,
            scopes,
            self.caption_action_requested.emit,
            can_cut_at_playhead=can_cut,
            is_locked=is_locked,
            snap_gap_ms=self._snap_gap_ms(),
            translate_language=SystemSettingsManager().settings.translate_language,
            show_spellcheck=bool(getattr(SystemSettingsManager().settings, "enable_spellcheck", True)),
        )

        if include_clip_select:
            clip_blocks = scopes["clip_blocks"]
            if (main_clips and clip_blocks and clip_blocks != self.selected_blocks) or (has_io and in_out and in_out != self.selected_blocks):
                target_menu.addSeparator()
            if main_clips and clip_blocks and clip_blocks != self.selected_blocks:
                target_menu.addAction(
                    get_icon("check_square", "text_secondary"),
                    f"Chọn {len(clip_blocks)} câu thuộc clip đang chọn",
                    lambda: self._set_selection(list(self.selected_clips), set(clip_blocks)),
                )
            if has_io and in_out and in_out != self.selected_blocks:
                target_menu.addAction(
                    get_icon("check_square", "text_secondary"),
                    f"Chọn {len(in_out)} câu trong vùng In/Out",
                    lambda: self._set_selection(list(self.selected_clips), set(in_out)),
                )
        if not inline_primary:
            menu.addMenu(target_menu)

    def _populate_in_out_actions(self, target_menu, click_ms: int | None = None):
        """Các phương thức chuẩn áp dụng cho đối tượng Vùng In/Out (không trùng lặp ở menu khác)."""
        from PySide6.QtWidgets import QMenu
        from src.core.types import LANGUAGES, LANGUAGE_MULTI
        from src.ui.icons import get_icon

        has_io = self.has_in_out()
        io_synced = bool(getattr(self.sequence, "in_out_synced", True))

        # ĐẶT điểm: tách hẳn khỏi XOÁ. Lệnh xoá luôn nằm ở dòng cuối cùng của menu (xem cuối hàm).
        has_marks = self.mark_in is not None or self.mark_out is not None
        if click_ms is not None:
            target_menu.addAction(
                f"Đặt điểm In tại đây ({self._fmt_ms(click_ms)})\tI",
                lambda ms=click_ms: self.set_mark_in(ms),
            )
            target_menu.addAction(
                f"Đặt điểm Out tại đây ({self._fmt_ms(click_ms)})\tO",
                lambda ms=click_ms: self.set_mark_out(ms),
            )
            target_menu.addSeparator()

        act_sync = target_menu.addAction(
            get_icon("link", "primary" if io_synced else "text_secondary"),
            "Đồng bộ In/Out theo clip (Sync)",
            self.toggle_in_out_synced,
        )
        act_sync.setCheckable(True)
        act_sync.setChecked(io_synced)
        target_menu.addSeparator()

        has_a1_in_io = has_io and bool(self._clips_in_scope(self.mark_in, self.mark_out, clips=self.sequence.audio_main.clips))
        # "Tạo phụ đề" nằm giữa Sync và "Xuất In/Out" theo yêu cầu; không lặp lại ở cấp ngoài.
        self._add_generate_menu(target_menu)

        if has_a1_in_io:
            lang_sub = QMenu("Gán ngôn ngữ", target_menu)
            lang_sub.setIcon(get_icon("globe", "text_secondary"))
            target_menu.addMenu(lang_sub)
            seen = set()
            for label, code in [("Tự động từng đoạn", LANGUAGE_MULTI)] + [(k, v) for k, v in LANGUAGES.items() if v]:
                if code in seen:
                    continue
                seen.add(code)
                lang_sub.addAction(label, lambda c=code: self.language_region_requested.emit(self.mark_in, self.mark_out, c))
            lang_sub.addSeparator()
            lang_sub.addAction(
                "Xoá vùng ngôn ngữ",
                lambda: self.language_region_requested.emit(self.mark_in, self.mark_out, None),
            )
        else:
            lang_lbl = (
                "Gán ngôn ngữ (chưa đặt I/O)" if not has_io
                else "Gán ngôn ngữ (không chạm A1)"
            )
            act_lang = target_menu.addAction(get_icon("globe", "text_secondary"), lang_lbl)
            act_lang.setEnabled(False)

        mk_locked = bool(getattr(self.sequence, "markers_locked", False))
        mk_lbl = (
            "Tạo marker vùng" if (has_io and not mk_locked)
            else "Tạo marker vùng (đang khoá)" if mk_locked
            else "Tạo marker vùng (chưa đặt I/O)"
        )
        act_mk = target_menu.addAction(
            get_icon("tag", "text_secondary"),
            mk_lbl,
            lambda: self.add_marker(use_in_out=True),
        )
        act_mk.setEnabled(has_io and not mk_locked)

        presets = self._marker_presets()
        if presets:
            preset_menu = QMenu("Tạo marker vùng từ preset", target_menu)
            preset_menu.setIcon(get_icon("tag", "text_secondary"))
            preset_menu.setEnabled(has_io and not mk_locked)
            target_menu.addMenu(preset_menu)
            for p in presets:
                preset_menu.addAction(p["name"], lambda p=p: self._notify_if(self.create_range_marker_from_preset(p)))

        # XOÁ điểm In/Out: luôn là dòng cuối cùng của menu
        if has_marks:
            target_menu.addSeparator()
            clear_menu = QMenu("Xoá điểm In/Out", target_menu)
            clear_menu.setIcon(get_icon("trash", "text_secondary"))
            target_menu.addMenu(clear_menu)
            act_clr_in = clear_menu.addAction("Xoá điểm In", self.clear_mark_in)
            act_clr_in.setEnabled(self.mark_in is not None)
            act_clr_out = clear_menu.addAction("Xoá điểm Out", self.clear_mark_out)
            act_clr_out.setEnabled(self.mark_out is not None)
            clear_menu.addAction("Xoá cả vùng In/Out\tCtrl+Shift+X", self.clear_marks)

    @staticmethod
    def _add_menu_section(menu, label: str, *, divider: bool = True) -> None:
        """Nhãn nhỏ (nằm ngay dưới dòng phân cách) cho biết các lệnh bên dưới thuộc đối tượng nào.

        Không phải menu con: nhãn chỉ để đọc, bấm không tác dụng; các lệnh của đối tượng vẫn nằm
        thẳng cấp 1 (không cascade đối tượng).
        """
        from PySide6.QtWidgets import QLabel, QWidgetAction

        if divider and not menu.isEmpty():
            menu.addSeparator()
        holder = QWidgetAction(menu)
        holder.setText(label)
        holder.setEnabled(False)  # chỉ để đọc: không hover, không chọn bằng bàn phím
        lbl = QLabel(label, menu)
        lbl.setObjectName("MenuSectionLabel")
        lbl.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        holder.setDefaultWidget(lbl)
        menu.addAction(holder)

    @staticmethod
    def _object_menu(menu, title: str, icon, inline: bool):
        """
        Chỗ đặt lệnh của một đối tượng trên menu chuột phải: đối tượng vừa bấm (inline) thì lệnh nằm thẳng cấp 1,
        đối tượng khác (track chứa nó, vùng In/Out, dải Marker...) thì gói trong menu con mang tên đối tượng.
        """
        if inline:
            if not menu.isEmpty():
                menu.addSeparator()
            return menu
        from PySide6.QtWidgets import QMenu
        sub = QMenu(title, menu)
        sub.setIcon(icon)
        menu.addMenu(sub)
        return sub

    def _add_generate_menu(self, parent_menu, *, clip_paths=None):
        """Tạo phụ đề dạng cascade: vùng In/Out · toàn timeline · clip đang chọn (nếu có).

        Trước đây mỗi menu tự thêm một action phẳng với nhãn riêng nên cùng một việc có nhiều cách gọi khác nhau.
        """
        from PySide6.QtWidgets import QMenu
        from src.ui.icons import get_icon

        has_io = self.has_in_out()
        a1_clips = [c for c in self.sequence.audio_main.clips if not self._is_clip_disabled(c)]
        can_io = has_io and bool(self._clips_in_scope(self.mark_in, self.mark_out, clips=a1_clips))
        can_all = bool(a1_clips)
        any_enabled = can_io or can_all or bool(clip_paths)

        root = QMenu("Tạo phụ đề" if any_enabled else "Tạo phụ đề (chưa có clip A1)", parent_menu)
        root.setIcon(get_icon("file_text", "primary" if any_enabled else "text_secondary"))
        root.setEnabled(any_enabled)
        parent_menu.addMenu(root)

        io_lbl = (f"Vùng In/Out ({self.mark_in / 1000:.1f}s – {self.mark_out / 1000:.1f}s)"
                  if has_io else "Vùng In/Out (đặt In = I, Out = O trước)")
        act_io = root.addAction(io_lbl, lambda: self.generate_in_out_requested.emit(self.mark_in, self.mark_out))
        act_io.setEnabled(can_io)

        # Toàn timeline = đúng đường In/Out với khoảng 0..hết timeline, nên không cần nhánh xử lý riêng.
        end_ms = max(0, int(self.duration_ms))
        if end_ms <= 0 and a1_clips:
            end_ms = max(int(c["end_ms"]) for c in a1_clips)
        if end_ms >= 60_000:
            dur_txt = f"{int(end_ms // 60_000)}m{int((end_ms % 60_000) // 1000):02d}s"
        else:
            dur_txt = f"{end_ms / 1000:.1f}s"
        act_all = root.addAction(
            f"Toàn bộ Timeline ({len(a1_clips)} clip A1 · {dur_txt})" if can_all else "Toàn bộ Timeline (trống)",
            lambda e=end_ms: self.generate_in_out_requested.emit(0, e),
        )
        act_all.setEnabled(can_all)

        if clip_paths:
            root.addAction(
                f"Clip đang chọn ({len(clip_paths)} clip)",
                lambda p=list(clip_paths): self.generate_clips_requested.emit(p),
            )
        return root

    def _add_in_out_submenu(self, menu, click_ms: int | None = None, inline: bool = False):
        """Lệnh vùng In/Out nằm thẳng cấp 1 (không cascade đối tượng).

        `inline` giữ lại cho tương thích công cụ cũ (menu_snapshot); lệnh luôn phẳng.
        """
        self._populate_in_out_actions(menu, click_ms=click_ms)

    def _add_track_submenu(self, menu, track, inline: bool = False):
        """Lệnh của Track tại vị trí chuột phải (inline: bấm vào chỗ trống của track)."""
        from src.ui.icons import get_icon

        if track is None:
            # Tương tác sai đối tượng (không có track dưới con trỏ) -> ẨN hẳn nhóm Track
            return

        kind_lbl = TRACK_LABEL.get(track.kind, track.kind)
        tr_menu = self._object_menu(menu, f"Track {track.name} ({kind_lbl})",
                                    get_icon("lock" if track.locked else "layers", "warning" if track.locked else "text_secondary"),
                                    inline)

        tr_menu.addAction(
            get_icon("unlock" if track.locked else "lock", "warning" if track.locked else "text_secondary"),
            ("Mở khoá" if track.locked else "Khoá") + f" track {track.name}",
            lambda tr=track: self.toggle_track_locked(tr),
        )
        if track.kind == "audio":
            tr_menu.addAction(
                ("Bật tiếng" if track.muted else "Tắt tiếng") + f" track {track.name}",
                lambda tr=track: self.toggle_track_enabled(tr),
            )
        elif track.kind in ("video", "caption"):
            tr_menu.addAction(
                ("Hiện" if track.hidden else "Ẩn") + f" track {track.name}",
                lambda tr=track: self.toggle_track_enabled(tr),
            )

        tr_menu.addSeparator()
        act_snap = tr_menu.addAction(
            get_icon("magnet", "primary" if self.snap_enabled else "text_secondary"),
            "Hít nam châm (Snap)\tS",
            self.toggle_snap,
        )
        act_snap.setCheckable(True)
        act_snap.setChecked(self.snap_enabled)

    def _add_marker_lane_submenu(self, menu, inline: bool = False):
        """Lệnh dải Marker nằm thẳng cấp 1 (không cascade đối tượng).

        `inline` giữ lại cho tương thích công cụ cũ (menu_snapshot); lệnh luôn phẳng.
        """
        from src.ui.icons import get_icon

        mk = menu
        mk_enabled = bool(getattr(self.sequence, "markers_enabled", True))
        mk_locked = bool(getattr(self.sequence, "markers_locked", False))
        can_add_mk = mk_enabled and (not mk_locked) and (self.duration_ms > 0)
        add_mk_lbl = (
            "Thêm marker tại playhead\tM" if can_add_mk
            else "Thêm marker tại playhead (dải Marker đang tắt)" if not mk_enabled
            else "Thêm marker tại playhead (dải Marker đang khoá)" if mk_locked
            else "Thêm marker tại playhead (chưa có media)"
        )
        act_add_mk = mk.addAction(add_mk_lbl, self.add_marker)
        act_add_mk.setEnabled(can_add_mk)
        mk.addAction(
            get_icon("eye" if mk_enabled else "eye_off", "text_secondary" if mk_enabled else "text_muted"),
            "Tắt dải Marker" if mk_enabled else "Bật dải Marker",
            self.toggle_markers_enabled,
        )
        mk_synced = bool(getattr(self.sequence, "markers_synced", True))
        act_mk_sync = mk.addAction("Đồng bộ dải Marker theo clip (Sync)", self.toggle_markers_synced)
        act_mk_sync.setCheckable(True)
        act_mk_sync.setChecked(mk_synced)
        mk.addAction(
            "Mở khoá dải Marker" if mk_locked else "Khoá dải Marker",
            self.toggle_markers_lane_locked,
        )

    def set_media_export_busy(self, busy: bool):
        self._media_export_busy = bool(busy)

    def _is_block_locked(self, idx: int) -> bool:
        if getattr(self._active_caption_track(), "locked", False):
            return True
        return 0 <= idx < len(self.sub_locked) and bool(self.sub_locked[idx])

    def _has_any_captions_in_scope(self, in_ms=None, out_ms=None, block_indices=None) -> bool:
        if not self.sub_blocks:
            return False
        for i, blk in enumerate(self.sub_blocks):
            s, e = blk[0], blk[1]
            if block_indices is not None and i not in block_indices:
                continue
            if in_ms is not None and out_ms is not None:
                if e <= in_ms or s >= out_ms or min(e, out_ms) - max(s, in_ms) < 20:
                    continue
            return True
        return False

    def _has_any_clips_in_scope(self, in_ms=None, out_ms=None, clips=None, include_disabled: bool = True) -> bool:
        source = list(clips) if clips is not None else self.sequence.all_clips()
        for c in source:
            if not include_disabled and c.get("disabled", False):
                continue
            if in_ms is not None and out_ms is not None:
                if int(c.get("end_ms", 0)) <= in_ms or int(c.get("start_ms", 0)) >= out_ms:
                    continue
            return True
        return False

    def _first_caption_ms(self, in_ms=None, out_ms=None, block_indices=None) -> int | None:
        """Giờ timeline của câu đầu tiên sẽ được xuất (đã cắt theo điểm In); None nếu không có câu nào."""
        first = None
        for i, blk in enumerate(self.sub_blocks or ()):
            s, e = blk[0], blk[1]
            if 0 <= i < len(self.sub_disabled) and self.sub_disabled[i]:
                continue
            if block_indices is not None and i not in block_indices:
                continue
            if in_ms is not None and out_ms is not None:
                if e <= in_ms or s >= out_ms or min(e, out_ms) - max(s, in_ms) < 20:
                    continue
                s = max(s, in_ms)
            first = s if first is None else min(first, s)
        return first

    def _active_caption_count(self, in_ms=None, out_ms=None, block_indices=None) -> int:
        if not self.sub_blocks:
            return 0
        count = 0
        for i, blk in enumerate(self.sub_blocks):
            s, e = blk[0], blk[1]
            if 0 <= i < len(self.sub_disabled) and self.sub_disabled[i]:
                continue
            if block_indices is not None and i not in block_indices:
                continue
            if in_ms is not None and out_ms is not None:
                if e <= in_ms or s >= out_ms:
                    continue
                if min(e, out_ms) - max(s, in_ms) < 20:
                    continue
            count += 1
        return count

    def _clips_in_scope(self, in_ms=None, out_ms=None, clips=None) -> list[dict]:
        source = list(clips) if clips is not None else self.sequence.all_clips()
        out = []
        seen: set[int] = set()
        for c in source:
            if id(c) in seen or c.get("disabled", False):
                continue
            seen.add(id(c))
            if in_ms is not None and out_ms is not None:
                if int(c.get("end_ms", 0)) <= in_ms or int(c.get("start_ms", 0)) >= out_ms:
                    continue
            out.append(c)
        return out

    def _add_export_submenu(
        self,
        parent_menu,
        title: str,
        *,
        in_ms=None,
        out_ms=None,
        clips=None,
        block_indices=None,
        include_captions: bool = True,
        include_media: bool = True,
    ):
        """Tạo nhánh menu con 'Xuất'. Mọi menu xuất tài nguyên đều đi qua đây để không lệch nhau."""
        from PySide6.QtWidgets import QMenu
        from src.ui.icons import get_icon

        exp_menu = QMenu(title, parent_menu)
        exp_menu.setIcon(get_icon("save", "primary"))
        parent_menu.addMenu(exp_menu)
        self._fill_export_menu(
            exp_menu,
            in_ms=in_ms,
            out_ms=out_ms,
            clips=clips,
            block_indices=block_indices,
            include_captions=include_captions,
            include_media=include_media,
        )
        return exp_menu

    def _add_caption_srt_export_menu(self, parent_menu, blocks):
        """Cascade Xuất SRT cho khối phụ đề: format → phạm vi → mốc giờ.

        Chỉ một nhóm Xuất SRT; mỗi cặp (format, phạm vi) xuất hiện đúng một lần, không có MMS gốc.
        """
        from PySide6.QtWidgets import QMenu
        from src.ui.icons import get_icon

        selected = set(blocks)
        sel_cnt = self._active_caption_count(block_indices=selected)
        all_cnt = self._active_caption_count()
        first_ms = self._first_caption_ms(block_indices=selected)
        sel_label = f"Đang chọn ({sel_cnt} câu)" if sel_cnt else "Đang chọn (đang tắt)"
        all_label = f"Toàn bộ ({all_cnt} câu)" if all_cnt else "Toàn bộ (đang tắt)"
        active_bg = bool(sel_cnt or all_cnt)
        root = QMenu("Xuất SRT", parent_menu)
        root.setIcon(get_icon("file_text", "primary" if active_bg else "text_secondary"))
        root.setEnabled(active_bg)
        parent_menu.addMenu(root)

        def emit_selected(fmt, rebase):
            self._caption_rebase_pref = rebase
            self.export_blocks_requested.emit(set(blocks), fmt, rebase)

        def emit_all(fmt):
            self.export_requested.emit(None, None, fmt, False)

        def add_scope_actions(fmt_menu, fmt):
            if first_ms is not None:
                sel_menu = QMenu(sel_label, fmt_menu)
                sel_menu.setEnabled(sel_cnt > 0)
                fmt_menu.addMenu(sel_menu)
                options = [
                    (True, "Bắt đầu từ 00:00 (khớp đoạn video cắt ra)"),
                    (False, f"Giữ giờ timeline (câu đầu ở {self._fmt_ms(first_ms)})"),
                ]
                pref = getattr(self, "_caption_rebase_pref", True)
                options.sort(key=lambda o: o[0] != pref)
                for rebase, text in options:
                    sel_menu.addAction(text, lambda rb=rebase, f=fmt: emit_selected(f, rb))
            else:
                act = fmt_menu.addAction(sel_label, lambda f=fmt: emit_selected(f, True))
                act.setEnabled(False)
            act_all = fmt_menu.addAction(all_label, lambda f=fmt: emit_all(f))
            act_all.setEnabled(all_cnt > 0)

        for fmt, label, icon_name in (
            ("srt", "SRT thường", "file_text"),
            ("srt_words", "SRT từng từ (MMS)", "sparkles"),
        ):
            fmt_menu = QMenu(label, root)
            fmt_menu.setIcon(get_icon(icon_name, "primary" if active_bg else "text_secondary"))
            root.addMenu(fmt_menu)
            add_scope_actions(fmt_menu, fmt)
        return root

    def _fill_export_menu(
        self,
        exp_menu,
        *,
        in_ms=None,
        out_ms=None,
        clips=None,
        block_indices=None,
        include_captions: bool = True,
        include_media: bool = True,
    ):
        """Đổ các nhóm xuất: SRT (cascade thường/từng từ) · Video · Audio · Toàn bộ (Video + SRT khớp)."""
        from PySide6.QtWidgets import QMenu
        from src.ui.icons import get_icon

        cap_cnt = 0
        if include_captions:
            cap_cnt = self._active_caption_count(in_ms=in_ms, out_ms=out_ms, block_indices=block_indices)
            has_disabled_caps = (cap_cnt == 0) and self._has_any_captions_in_scope(
                in_ms=in_ms, out_ms=out_ms, block_indices=block_indices
            )
            can_cap = cap_cnt > 0
            cap_state = f" ({cap_cnt} câu)" if can_cap else (" (đang tắt)" if has_disabled_caps else " (trống)")

            def emit_caption_export(fmt: str, rebase: bool):
                self._caption_rebase_pref = rebase
                if block_indices is not None:
                    self.export_blocks_requested.emit(set(block_indices), fmt, rebase)
                else:
                    self.export_requested.emit(in_ms, out_ms, fmt, rebase)

            # Xuất 1 phần (vùng / câu chọn) thì cho chọn mốc giờ, nhãn ghi giờ thật của câu đầu để khỏi phải đoán.
            # Gói cả SRT thường và SRT từng từ vào MỘT nhánh "Xuất SRT" để menu gọn, không lặp lựa chọn.
            partial = block_indices is not None or (in_ms is not None and out_ms is not None)
            first_ms = self._first_caption_ms(in_ms=in_ms, out_ms=out_ms, block_indices=block_indices) if partial else None
            icon_cap = get_icon("file_text", "primary" if can_cap else "text_secondary")
            icon_word = get_icon("sparkles", "primary" if can_cap else "text_secondary")

            def _add_srt_format(parent, label: str, fmt: str, icon):
                if not partial or first_ms is None:
                    act = parent.addAction(icon, label, lambda f=fmt: emit_caption_export(f, partial))
                    act.setEnabled(can_cap)
                    return
                sub = QMenu(label, parent)
                sub.setIcon(icon)
                sub.setEnabled(can_cap)
                parent.addMenu(sub)
                options = [
                    (True, "Bắt đầu từ 00:00 (khớp đoạn video cắt ra)"),
                    (False, f"Giữ giờ timeline (câu đầu ở {self._fmt_ms(first_ms)})"),
                ]
                pref = getattr(self, "_caption_rebase_pref", True)
                options.sort(key=lambda o: o[0] != pref)
                for rebase, text in options:
                    sub.addAction(text, lambda rb=rebase, f=fmt: emit_caption_export(f, rb))

            srt_menu = QMenu("Xuất SRT", exp_menu)
            srt_menu.setIcon(icon_cap)
            srt_menu.setEnabled(can_cap)
            exp_menu.addMenu(srt_menu)
            _add_srt_format(srt_menu, f"SRT thường{cap_state}...", "srt", icon_cap)
            _add_srt_format(srt_menu, f"SRT từng từ (MMS){cap_state}...", "srt_words", icon_word)

        active_clips: list[dict] = []
        has_video = False
        can_media = False
        if include_media:
            active_clips = self._clips_in_scope(in_ms=in_ms, out_ms=out_ms, clips=clips)
            has_media = bool(active_clips)
            has_video = any(c.get("has_video") for c in active_clips)
            has_disabled_clips = (not has_media) and self._has_any_clips_in_scope(
                in_ms=in_ms, out_ms=out_ms, clips=clips, include_disabled=True
            )
            media_busy = bool(self._media_export_busy)
            can_media = has_media and not media_busy
            media_state = (
                " (đang xuất)" if media_busy
                else " (đang tắt)" if (not has_media and has_disabled_clips)
                else " (trống)" if not has_media
                else ""
            )

            def emit_media(mode: str):
                self.export_media_requested.emit(mode, in_ms, out_ms, clips)

            sub_vid = QMenu(f"Xuất Video{media_state}...", exp_menu)
            sub_vid.setIcon(get_icon("video", "primary" if (can_media and has_video) else "text_secondary"))
            sub_vid.setEnabled(can_media and has_video)
            exp_menu.addMenu(sub_vid)
            sub_vid.addAction("Có tiếng (gốc)", lambda: emit_media("media_copy"))
            sub_vid.addAction("Không tiếng", lambda: emit_media("video_only"))

            sub_aud = QMenu(f"Xuất Audio{media_state}...", exp_menu)
            sub_aud.setIcon(get_icon("volume_2", "primary" if can_media else "text_secondary"))
            sub_aud.setEnabled(can_media)
            exp_menu.addMenu(sub_aud)
            sub_aud.addAction("Gốc (Stream Copy)", lambda: emit_media("audio_copy"))
            sub_aud.addAction("WAV 48kHz", lambda: emit_media("audio_wav"))
            sub_aud.addAction("MP3 192kbps", lambda: emit_media("audio_mp3"))

        # Toàn bộ = video cắt đúng vùng + .srt đã dời mốc về 0 để khớp. Vùng chạm 1 clip video: Stream Copy;
        # nhiều clip video: dựng gộp thành 1 tệp (media_merge) nên phụ đề khớp từng khung hình.
        if include_captions and include_media:
            from src.services.timeline_mapping import video_export_spans

            # Cùng một quy tắc với handler xuất: đếm đoạn media CÓ video sau khi khử trùng clip V1+A1 liên kết.
            spans = video_export_spans(active_clips, in_ms, out_ms)
            can_all = can_media and cap_cnt > 0 and bool(spans)
            exp_menu.addSeparator()
            if len(spans) > 1:
                all_lbl = f"Xuất toàn bộ (gộp {len(spans)} clip + SRT khớp)..."
            elif spans or not active_clips:
                all_lbl = "Xuất toàn bộ (Video + SRT khớp)..."
            else:
                all_lbl = "Xuất toàn bộ (vùng không có video)"
            act_all = exp_menu.addAction(
                get_icon("scissors", "primary" if can_all else "text_secondary"),
                all_lbl,
                lambda: self.export_clip_with_captions_requested.emit(in_ms, out_ms, clips),
            )
            act_all.setEnabled(can_all)

    def _add_timeline_export_menu(self, menu):
        """Nhánh 'Xuất ▶' trên menu chính: phạm vi là vùng In/Out nếu đã đặt, ngược lại toàn timeline."""
        from PySide6.QtWidgets import QMenu
        from src.ui.icons import get_icon

        has_io = self.has_in_out()
        has_any_content = bool(self._active_caption_count() > 0 or self._clips_in_scope())
        if has_io:
            span = f"In/Out {self.mark_in / 1000:.1f}s – {self.mark_out / 1000:.1f}s"
        else:
            span = "toàn timeline"
        root_exp = QMenu(f"Xuất ({span})" if has_any_content else "Xuất (chưa có nội dung)", menu)
        root_exp.setIcon(get_icon("save", "primary" if has_any_content else "text_secondary"))
        root_exp.setEnabled(has_any_content)
        menu.addMenu(root_exp)

        # Một phạm vi duy nhất: có In/Out thì cắt theo vùng, không thì cả timeline (trước đây dựng 2 nhánh trùng nhau).
        self._fill_export_menu(
            root_exp,
            in_ms=self.mark_in if has_io else None,
            out_ms=self.mark_out if has_io else None,
        )
        return root_exp

    def _add_export_all_captions_menu(self, menu):
        self._add_export_submenu(
            menu,
            f"Xuất toàn bộ phụ đề ({self._active_caption_count()} câu)",
            include_captions=True,
            include_media=False,
        )

    def _add_language_regions_menu(self, menu):
        paths = self._marked_region_paths()
        if not paths:
            return
        from PySide6.QtWidgets import QMenu
        from src.core.types import LANGUAGES, LANGUAGE_MULTI
        from src.ui.icons import get_icon

        names = {code: label for label, code in LANGUAGES.items() if code}
        names[LANGUAGE_MULTI] = "Tự động từng đoạn"
        counts = {}
        for _g1, _g2, lang in self._visible_language_regions():
            counts[lang] = counts.get(lang, 0) + 1

        reg = QMenu("Vùng ngôn ngữ đã đánh dấu", menu)
        reg.setIcon(get_icon("globe", "text_secondary"))
        menu.addMenu(reg)
        reg.addAction(
            f"Tạo phụ đề mọi vùng ({sum(counts.values())} vùng, {len(paths)} clip)",
            lambda: self.generate_regions_requested.emit(paths, None),
        )
        for lang, n in sorted(counts.items(), key=lambda kv: names.get(kv[0], kv[0])):
            lp = self._marked_region_paths(lang)
            reg.addAction(
                f"Chỉ tạo vùng {names.get(lang, lang.upper())} ({n} vùng)",
                lambda p=lp, l=lang: self.generate_regions_requested.emit(p, l),
            )
        reg.addSeparator()
        clips = self.sequence.audio_main.clips
        if clips:
            lo, hi = min(c["start_ms"] for c in clips), max(c["end_ms"] for c in clips)
            reg.addAction(
                get_icon("trash", "text_secondary"),
                f"Xoá mọi vùng ngôn ngữ đã đánh dấu ({len(paths)} clip)",
                lambda: self.language_region_requested.emit(int(lo), int(hi), None),
            )

    def _marked_region_paths(self, lang: str | None = None) -> list[str]:
        """Media của các clip A1 có vùng ngôn ngữ (chỉ vùng `lang` nếu có), mỗi media một lần, theo thứ tự timeline."""
        if self.language_regions_provider is None or self._is_track_disabled(self.sequence.audio_main):
            return []
        out = []
        for c in sorted(self.sequence.audio_main.clips, key=lambda c: c["start_ms"]):
            if self._is_clip_disabled(c):
                continue
            regions = self.language_regions_provider(c["path"])
            if c["path"] not in out and any(lang is None or r[2] == lang for r in regions):
                out.append(c["path"])
        return out

    def _visible_language_regions(self) -> list[tuple[float, float, str]]:
        """Vùng ngôn ngữ của các clip A1 đổi sang giờ timeline (dời theo vị trí, co giãn theo tốc độ clip)."""
        if self.language_regions_provider is None or self._is_track_disabled(self.sequence.audio_main):
            return []
        from src.services.timeline_mapping import media_to_timeline_ms
        out = []
        for c in self.sequence.audio_main.clips:
            if self._is_clip_disabled(c):
                continue
            for s_ms, e_ms, lang in self.language_regions_provider(c["path"]):
                # Vùng lưu theo giờ media tuyệt đối (tính cả in_ms của clip đã trim), cùng công thức với lúc ghi/đọc
                g1 = max(c["start_ms"], media_to_timeline_ms(c, s_ms))
                g2 = min(c["end_ms"], media_to_timeline_ms(c, e_ms))
                if g2 > g1:
                    out.append((g1, g2, lang))
        return out

    def _trigger_copy_from_menu(self):
        msg = self.copy_selection()
        if msg:
            event_bus.notify.emit("info", msg, 1800)

    def _trigger_cut_from_menu(self):
        msg = self.cut_selection()
        if msg:
            event_bus.notify.emit("info", msg, 1800)

    def _trigger_paste_from_menu(self):
        msg = self.paste_at_playhead()
        if msg:
            event_bus.notify.emit("info", msg, 2000)

    @staticmethod
    def _finalize_menu(menu) -> None:
        """Chuẩn hoá menu chuột phải: không tự highlight mục đầu tiên khi vừa mở.

        Mục không áp dụng cho đối tượng đang trỏ đã được xám ngay từ builder (setEnabled(False)).
        """
        try:
            menu.setActiveAction(None)
        except RuntimeError:
            pass

    def contextMenuEvent(self, event):
        """Chuột phải trên timeline: MỘT menu trung tâm cho mọi đối tượng (xem _populate_central_menu)."""
        self.setFocus(Qt.MouseFocusReason)  # Ctrl+Z sau thao tác menu phải hoàn tác timeline
        self.edit_begin.emit()
        x, y = event.pos().x(), event.pos().y()
        hit_marker = self._marker_at(x, y)
        clicked_track = self.track_at(y)
        hit = self._clip_at(x, y)
        block_idx = self._hit_test_sub_body(x, y)
        click_ms = max(0, min(self.duration_ms, int(self._ms_at(x)))) if self.duration_ms > 0 else None
        in_active_io = bool(
            self.has_in_out()
            and click_ms is not None
            and self.mark_in <= click_ms <= self.mark_out
        )

        # Chọn đúng đối tượng dưới con trỏ (giữ hành vi cũ: mục chưa chọn thì chọn riêng, đã chọn thì giữ vùng)
        if hit_marker is not None:
            self._set_selection([], set())
            if not self._is_marker_selected(hit_marker[0]):
                self._set_selected_markers([(hit_marker[0], hit_marker[1])])
            self.update()
        elif hit and not self._is_selected(hit[0]):
            self._set_selection([hit[0]], set())
        elif block_idx != -1 and block_idx not in self.selected_blocks:
            self._set_selection([], {block_idx})

        if clicked_track is not None and clicked_track.kind == "caption" and clicked_track is not self._active_caption_track():
            self.focus_caption_track(clicked_track)

        from PySide6.QtWidgets import QMenu
        menu = QMenu(self)
        self._populate_central_menu(
            menu, x=x, y=y, click_ms=click_ms, track=clicked_track,
            hit=hit, block_idx=block_idx, hit_marker=hit_marker, in_active_io=in_active_io,
        )
        self._finalize_menu(menu)
        menu.exec(event.globalPos())

    def _populate_central_menu(self, menu, *, x, y, click_ms, track, hit, block_idx, hit_marker, in_active_io,
                               show_track_section: bool = False):
        """Dựng menu chuột phải DUY NHẤT của timeline (trừ nhóm Track — xem dưới).

        Nguyên tắc: menu CHỈ hiện nhóm lệnh của đúng đối tượng đang trỏ (Marker / Clip / Phụ đề).
        Không trỏ đối tượng nào (bấm vùng trống) thì hiện nhóm chung của timeline: In/Out,
        Dải Marker, Vùng ngôn ngữ, Xuất. Nhóm của đối tượng khác bị ẩn hẳn, không hiện mục xám.

        Nhóm **Track** (thêm/mute/hide/lock/đổi tên/xoá track) chỉ hiện khi người dùng tương tác ở
        phần đầu panel (TimelineTrackHeader). Cấu trúc vẫn còn nguyên (`show_track_section=True`),
        ở đây chỉ ẩn đi để menu thao tác nội dung không lẫn lệnh quản lý track.
        """
        from PySide6.QtWidgets import QMenu
        from src.ui.icons import get_icon

        # 0. Đang khoá chỉnh sửa (AI chạy) -> báo lý do ngay đầu menu
        if self._edit_locked:
            act_lock = menu.addAction(self._edit_lock_reason or "Đang xử lý AI — tạm khoá chỉnh sửa timeline")
            act_lock.setEnabled(False)
            menu.addSeparator()

        # Đối tượng đang trỏ: mỗi menu CHỈ một đối tượng — ưu tiên thứ ngay dưới con trỏ,
        # rồi tới vùng đang chọn. Không trộn Clip + Phụ đề + Marker trong cùng một menu.
        clips = list(self.selected_clips)
        main_clips = self.selected_audio_main_clips()
        blocks = sorted(self.selected_blocks)
        if hit_marker is not None:
            mode = "marker"
        elif block_idx != -1:
            mode = "caption"
        elif hit is not None:
            mode = "clip"
        elif blocks:
            mode = "caption"
        elif clips:
            mode = "clip"
        else:
            mode = "timeline"
        # Chốt lại theo dữ liệu thật: không có đối tượng thì rơi về menu timeline (không menu rỗng).
        if mode == "caption" and not blocks:
            mode = "clip" if clips else "timeline"
        if mode == "clip" and not clips:
            mode = "timeline"

        # 1. Marker ngay dưới con trỏ (menu marker là menu duy nhất của đối tượng này)
        if mode == "marker" and hit_marker is not None:
            self._add_marker_menu(menu, hit_marker)

        # 2. Dán phụ đề đang có trong clipboard (chỉ ở vùng trống)
        if mode == "timeline" and self._clipboard and self._clipboard.get("kind") == "captions":
            act_paste = menu.addAction(
                "Dán phụ đề tại playhead\tCtrl+V",
                self._trigger_paste_from_menu,
            )
            active_cap = self._active_caption_track()
            act_paste.setEnabled(
                active_cap is not None
                and not getattr(active_cap, "locked", False)
                and not self._is_track_disabled(active_cap)
            )
            menu.addSeparator()

        track = self.track_at(y)

        # 1. Đối tượng Clip. Bấm chuột phải lên clip: các lệnh nằm thẳng cấp 1, khỏi mở thêm menu tên clip.
        if mode == "clip" and clips:
            clip_title = (
                f"Clip: {clips[0].get('name', 'Clip')}" if len(clips) == 1 else f"Clip đang chọn ({len(clips)} clip)"
            )
            self._add_menu_section(menu, clip_title, divider=not menu.isEmpty())
            clip_menu = menu

            any_clip_unlocked = any(not self._is_clip_locked(c) and not self._is_clip_disabled(c) for c in clips)
            current = clip_speed(clips[0])
            sub_sp = clip_menu.addMenu(f"Tốc độ ({current:g}x)" if any_clip_unlocked else f"Tốc độ ({current:g}x — khoá/tắt)")
            sub_sp.setIcon(get_icon("zap", "text_secondary"))
            sub_sp.setEnabled(any_clip_unlocked)
            for sp in self.SPEED_PRESETS:
                act = sub_sp.addAction(f"{sp:g}x", lambda v=sp: self.clip_speed_requested.emit(clips, v))
                act.setCheckable(True)
                act.setChecked(all(abs(sp - clip_speed(c)) < 1e-6 for c in clips))
            sub_sp.addSeparator()
            sub_sp.addAction("Tuỳ chỉnh… (Ctrl+F)", self.open_speed_dialog)

            any_main_unlocked = bool(main_clips) and any(not self._is_clip_locked(c) and not self._is_clip_disabled(c) for c in main_clips)
            sub_link = QMenu("Liên kết phụ đề", clip_menu)
            sub_link.setIcon(get_icon("link", "text_secondary"))
            act_link = sub_link.addAction("Liên kết với clip", lambda: self.link_requested.emit(main_clips, blocks, True))
            act_unlink = sub_link.addAction("Huỷ liên kết", lambda: self.link_requested.emit(main_clips, blocks, False))
            act_link.setEnabled(any_main_unlocked and (bool(blocks) or any(c.get("captions_linked") is False for c in main_clips)))
            act_unlink.setEnabled(any_main_unlocked and any(c.get("captions_linked", True) for c in main_clips))
            if not main_clips:
                act_link.setText("Liên kết (chọn clip A1)")
            elif not any_main_unlocked:
                act_link.setText("Liên kết (đang khoá/tắt)")
            clip_blocks = self._blocks_in_clips(main_clips) if main_clips else set()
            if clip_blocks and clip_blocks != self.selected_blocks:
                sub_link.addSeparator()
                sub_link.addAction(
                    get_icon("check_square", "text_secondary"),
                    f"Chọn {len(clip_blocks)} câu của clip",
                    lambda cb=set(clip_blocks): self._set_selection(list(self.selected_clips), cb),
                )
            clip_menu.addMenu(sub_link)

            active_main_paths = list(dict.fromkeys(
                c["path"] for c in sorted(main_clips, key=lambda c: c["start_ms"]) if not c.get("disabled", False)
            ))
            self._add_generate_menu(clip_menu, clip_paths=active_main_paths)

            self._add_export_submenu(
                clip_menu,
                "Xuất clip" if len(clips) == 1 else f"Xuất ({len(clips)} clip)",
                in_ms=None,
                out_ms=None,
                clips=clips,
                block_indices=clip_blocks if clip_blocks else None,
                include_captions=bool(clip_blocks),
                include_media=True,
            )

            clip_menu.addSeparator()
            clip_noun = "clip" if len(clips) == 1 else f"{len(clips)} clip"
            any_clip_unlocked_raw = any(not c.get("locked", False) for c in clips)
            clip_menu.addAction(
                get_icon("lock" if any_clip_unlocked_raw else "unlock", "warning" if not any_clip_unlocked_raw else "text_secondary"),
                ("Khoá " if any_clip_unlocked_raw else "Mở khoá ") + clip_noun,
                lambda lk=any_clip_unlocked_raw: self.set_selection_locked(lk),
            )
            clip_menu.addSeparator()
            act_del_clip = clip_menu.addAction(
                get_icon("trash", "text_secondary"),
                f"Xoá {clip_noun}\tDelete" if any_clip_unlocked else f"Xoá {clip_noun} (khoá)",
                self.delete_selection,
            )
            act_del_clip.setEnabled(any_clip_unlocked)

        # 2. Đối tượng Khối phụ đề: bấm lên câu thì lệnh câu nằm thẳng cấp 1 (cùng quy tắc với clip)
        if mode == "caption" and blocks:
            cap_title = f"Phụ đề #{blocks[0] + 1}" if len(blocks) == 1 else f"Phụ đề ({len(blocks)} câu)"
            self._add_menu_section(menu, cap_title, divider=not menu.isEmpty())
            cap_menu = menu

            any_blk_eff_unlocked = any(not self._is_block_locked(i) and not self._is_block_disabled(i) for i in blocks)
            self._add_caption_edit_menu(
                cap_menu,
                main_clips=main_clips,
                inline_primary=True,
                include_clip_select=False,
                is_locked=not any_blk_eff_unlocked,
            )
            self._add_caption_srt_export_menu(cap_menu, blocks)
            cap_menu.addSeparator()
            cap_menu.addAction("Sao chép\tCtrl+C", self._trigger_copy_from_menu)
            act_cut_blk = cap_menu.addAction("Cắt\tCtrl+X", self._trigger_cut_from_menu)
            act_cut_blk.setEnabled(any_blk_eff_unlocked)
            if self._clipboard and self._clipboard.get("kind") == "captions":
                active_cap = self._active_caption_track()
                act_paste_blk = cap_menu.addAction("Dán tại playhead\tCtrl+V", self._trigger_paste_from_menu)
                act_paste_blk.setEnabled(not getattr(active_cap, "locked", False) and not self._is_track_disabled(active_cap))
            cap_menu.addSeparator()
            blk_noun = "phụ đề" if len(blocks) == 1 else f"{len(blocks)} câu"
            any_blk_unlocked = any(
                not (0 <= i < len(self.sub_locked) and self.sub_locked[i]) for i in blocks
            )
            cap_menu.addAction(
                get_icon("lock" if any_blk_unlocked else "unlock", "warning" if not any_blk_unlocked else "text_secondary"),
                ("Khoá " if any_blk_unlocked else "Mở khoá ") + blk_noun,
                lambda lk=any_blk_unlocked: self.set_selection_locked(lk),
            )
            cap_menu.addSeparator()
            act_del_blk = cap_menu.addAction(
                get_icon("trash", "text_secondary"),
                f"Xoá {blk_noun}\tDelete" if any_blk_eff_unlocked else f"Xoá {blk_noun} (khoá)",
                self.delete_selection,
            )
            act_del_blk.setEnabled(any_blk_eff_unlocked)

        # Bật / Tắt (Enable) trực tiếp cấp 1 như Premiere Pro (Shift+E)
        if mode in ("clip", "caption") and (clips or blocks):
            any_sel_unlocked = (
                any(not self._is_clip_locked(c) for c in clips)
                or any(not self._is_block_locked(i) for i in blocks)
            )
            any_sel_enabled = (
                any(not c.get("disabled", False) for c in clips)
                or any(not (0 <= i < len(self.sub_disabled) and self.sub_disabled[i]) for i in blocks)
            )
            menu.addSeparator()
            act_enable = menu.addAction(
                "Enable\tShift+E" if any_sel_unlocked else "Enable (đang khoá)\tShift+E",
                self.toggle_selection_disabled,
            )
            act_enable.setCheckable(True)
            act_enable.setChecked(any_sel_enabled)
            act_enable.setEnabled(any_sel_unlocked)


        # 3. Nhóm chung của timeline: In/Out · Dải Marker · Vùng ngôn ngữ · Xuất.
        #    Không có đối tượng dưới con trỏ -> MỌI nhóm đều là menu cascade (nhất quán).
        if mode == "timeline":
            self._add_menu_section(menu, "Vùng In/Out", divider=not menu.isEmpty())
            self._add_in_out_submenu(menu, click_ms=click_ms)
            self._add_menu_section(menu, "Dải Marker")
            self._add_marker_lane_submenu(menu)
            if self._marked_region_paths():
                self._add_menu_section(menu, "Vùng ngôn ngữ")
                self._add_language_regions_menu(menu)
            if menu.actions() and not menu.actions()[-1].isSeparator():
                menu.addSeparator()
            self._add_timeline_export_menu(menu)

        # 5. Nhóm Track: ẨN khỏi menu nội dung; chỉ hiện khi làm việc ở đầu panel track
        if show_track_section:
            self._add_track_submenu(menu, track)

        # 6. Nhóm của đối tượng KHÔNG phải đối tượng đang trỏ: ẨN hẳn (không hiện mục xám)
        #    Mỗi menu chỉ có lệnh của đúng một đối tượng.

        # 7. Đang khoá chỉnh sửa (AI chạy): xám toàn bộ, chỉ còn dòng lý do đọc được
        if self._edit_locked:
            for act in menu.actions():
                if not act.isSeparator():
                    act.setEnabled(False)


    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.clear_selection()
            event.accept()
            return
        if self._replay_drag_for_modifier(event):
            return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        if self._replay_drag_for_modifier(event):
            return
        super().keyReleaseEvent(event)

    def _live_mods(self, event):
        """
        Phím bổ trợ cho lần di chuột này. Dùng trực tiếp modifiers sạch của event thay vì OR với
        QApplication.keyboardModifiers() để tránh dính phím bổ trợ giả lập từ PowerToys/AutoHotkey.
        """
        if self._replay_mods is not None:
            return self._replay_mods
        return clean_modifiers(event.modifiers())

    def _replay_drag_for_modifier(self, event) -> bool:
        """Nhấn/nhả Shift/Ctrl khi đang kéo mà chuột đứng yên: áp dụng ngay bằng một lần di chuột tại chỗ."""
        if event.key() not in (Qt.Key_Shift, Qt.Key_Control, Qt.Key_Alt) or event.isAutoRepeat():
            return False
        # _last_drag_pos chỉ có giá trị giữa lúc bấm và nhả chuột trái; modifiers của sự kiện phím đã phản ánh
        # trạng thái SAU khi nhấn/nhả nên dùng thẳng, không dựa vào trạng thái toàn cục của QApplication
        if self._last_drag_pos is None:
            return False
        p = self._last_drag_pos
        self._replay_mods = event.modifiers()
        try:
            self.mouseMoveEvent(QMouseEvent(QEvent.MouseMove, p, self.mapToGlobal(p), Qt.NoButton, Qt.LeftButton,
                                            self._replay_mods))
        finally:
            self._replay_mods = None
        event.accept()
        return True

    def dragEnterEvent(self, event):
        if self._edit_locked:
            event.ignore()
            return
        # Nhận cả tài nguyên kéo từ Media Pool lẫn file kéo trực tiếp từ Explorer (Premiere Pro style)
        # Dùng CopyAction để QTreeWidget (InternalMove) không tự xoá mục gốc khỏi Media Pool sau khi thả
        if event.mimeData().hasUrls():
            event.setDropAction(Qt.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if self._edit_locked:
            event.ignore()
            return
        if event.mimeData().hasUrls():
            event.setDropAction(Qt.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dropEvent(self, event):
        if self._guard_edit_lock():
            event.ignore()
            return
        paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        if not paths:
            event.ignore()
            return
        pos = event.position()
        self.setFocus(Qt.MouseFocusReason)
        self.edit_begin.emit()
        self.media_dropped.emit(paths, self._ms_at(pos.x()), self.track_at(pos.y()))
        event.setDropAction(Qt.CopyAction)
        event.accept()

    def _select_marker_for_interaction(self, hit_marker, x: float):
        m, clip, g1, g2, edge = hit_marker
        keep_group = (
            clip is None
            and edge == "body"
            and len(self.selected_markers) > 1
            and self._is_marker_selected(m)
        )
        if keep_group:
            preserved = list(self.selected_markers)
            self._set_selection([], set())
            self._set_selected_markers(preserved)
        else:
            self._set_selection([], set())
            self._set_selected_markers([(m, clip)])
        if clip is None and edge in ("start", "end"):
            self.selected_edge = ("marker", m, "in" if edge == "start" else "out")
        else:
            self.selected_edge = None
        group_payload = (
            [
                (mk, int(mk["start"]), int(mk["end"]))
                for mk, cl in self.selected_markers
                if cl is None and not self._is_marker_locked(mk, None)
            ]
            if keep_group
            else None
        )
        self._marker_drag = {
            "m": m, "clip": clip, "edge": edge, "x": x,
            "start": m["start"], "end": m["end"], "g1": g1,
            "is_region": g2 > g1, "moved": False,
            "group": group_payload,
            "collapse_on_click": keep_group,
        }
        self._interaction_target = "marker"
        self.update()

    def _clear_hovered_block(self):
        if self.hovered_block_idx != -1:
            self.hovered_block_idx = -1
            self.highlighted_range = None
            self.block_unhovered.emit()
            self.update()

    def _begin_playhead_scrub(self, x: float):
        self._interaction_target = "none"
        self._is_scrubbing_playhead = True
        self._scrub_snap_targets = self._collect_snap_targets(include_playhead=False)
        self.setCursor(Qt.SizeHorCursor)
        self._handle_seek(x, force_emit=True)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.edit_begin.emit()
            x = event.position().x()
            y = event.position().y()

            mods = clean_modifiers(event.modifiers())
            additive = bool(mods & (Qt.ControlModifier | Qt.ShiftModifier))
            self.setFocus(Qt.MouseFocusReason)  # Esc bỏ chọn + nhấn Shift/Ctrl giữa chừng cần canvas giữ focus
            self._press_pos = QPointF(event.position())
            self._last_drag_pos = QPointF(event.position())
            self._pending_block_toggle = -1

            # 1. Thước đo thời gian: ưu tiên kéo thẻ In/Out nếu bấm trúng, không thì điều khiển playhead
            if y <= self.RULER_HEIGHT:
                hit_io = self._hit_test_inout(x, y)
                if hit_io is not None:
                    self._inout_drag = hit_io
                    self._interaction_target = "inout"
                    self._hovered_inout = hit_io
                    self.setCursor(Qt.SizeHorCursor)
                    self.update()
                    event.accept()
                    return
                self._begin_playhead_scrub(x)
                event.accept()
                return

            # 2. Dải Marker của sequence: chọn/kéo marker, Shift+Click chọn dải, hoặc kéo bôi vùng (marquee) chọn nhiều marker
            if y <= self.HEADER_HEIGHT:
                hit_marker = self._marker_at(x, y, allow_clip=False)
                if hit_marker is not None:
                    if self._guard_edit_lock():
                        event.accept()
                        return
                    if mods & Qt.ControlModifier:
                        hm, hclip = hit_marker[0], hit_marker[1]
                        preserved = list(self.selected_markers)
                        self._set_selection([], set())
                        if any(item[0] is hm for item in preserved):
                            new_items = [item for item in preserved if item[0] is not hm]
                        else:
                            new_items = preserved + [(hm, hclip)]
                        self._set_selected_markers(new_items)
                        self.selected_edge = None
                        self._interaction_target = "none"
                        self.update()
                        event.accept()
                        return
                    if (mods & Qt.ShiftModifier) and self.selected_marker is not None and self.selected_marker[1] is None:
                        anchor_m = self.selected_marker[0]
                        hm = hit_marker[0]
                        t_lo = min(float(anchor_m["start"]), float(hm["start"]))
                        t_hi = max(float(anchor_m["end"]), float(hm["end"]))
                        in_span = [
                            (mk, None) for mk in self.sequence.markers
                            if float(mk["end"]) >= t_lo and float(mk["start"]) <= t_hi
                        ]
                        self._set_selection([], set())
                        self._set_selected_markers(in_span or [(hm, None)])
                        self.selected_edge = None
                        self._interaction_target = "none"
                        self.update()
                        event.accept()
                        return
                    self._select_marker_for_interaction(hit_marker, x)
                    event.accept()
                    return
                if self._edit_locked:
                    self._guard_edit_lock()
                    event.accept()
                    return
                self._begin_marquee(event.position(), additive)
                event.accept()
                return

            if self._edit_locked:
                hit = self._clip_at(x, y)
                body_idx = self._hit_test_sub_body(x, y) if self._in_caption_track(y) else -1
                if hit:
                    self._set_selection([hit[0]], set())
                elif body_idx != -1:
                    self._set_selection([], {body_idx})
                self._guard_edit_lock()
                event.accept()
                return

            # 3. Công cụ chọn theo track (A / Shift+A): chọn từ chỗ bấm về sau/trước rồi kéo cả nhóm
            if self.tool in ("track_fwd", "track_bwd"):
                self._track_tool_shift = bool(mods & Qt.ShiftModifier)
                only_track = self.track_at(y) if self._track_tool_shift else None
                self._select_from(self._ms_at(x), only_track, self.tool == "track_fwd")
                self._interaction_target = "none"
                self._begin_group_drag(x, None)
                event.accept()
                return

            # 4. Clip marker ở mép dưới clip (chỉ khi đang dùng công cụ Chọn V)
            if self.tool == "select":
                hit_marker = self._marker_at(x, y, allow_clip=True)
                if hit_marker is not None:
                    self._select_marker_for_interaction(hit_marker, x)
                    event.accept()
                    return

            # Nếu bấm vào một track phụ đề khác (C2, C3...): chuyển focus sang track đó để nạp vào trình biên tập kịch bản
            clicked_track = self.track_at(y)
            if clicked_track is not None and clicked_track.kind == "caption" and clicked_track is not self._active_caption_track():
                self.focus_caption_track(clicked_track)

            # Track video/âm thanh: ưu tiên bắt mép clip (trim In/Out hoặc nhấn W), sau đó mới chọn/kéo thân clip
            if not self._in_caption_track(y):
                self._interaction_target = "none"
                self.selected_edge = None  # Bấm thước đo thì giữ: chọn mép rồi dời playhead mới bấm W
                if self.tool == "select":
                    clip_edge = self._hit_test_clip_edges(x, y)
                    if clip_edge is not None:
                        c_obj, c_side = clip_edge
                        self.selected_edge = ("clip", c_obj, c_side)
                        self._set_selection([c_obj], set())
                        if self._is_clip_disabled(c_obj):
                            self._warn_item_disabled()
                            self.update()
                            event.accept()
                            return
                        if self._is_clip_locked(c_obj):
                            self._warn_item_locked()
                            self.update()
                            event.accept()
                            return
                        self._active_clip_edge = (c_obj, c_side)
                        self._drag_start_x = x
                        self._has_dragged = False
                        self._interaction_target = f"clip_{c_side}"
                        self.setCursor(Qt.SizeHorCursor)
                        self.update()
                        event.accept()
                        return
                hit = self._clip_at(x, y)
                if hit:
                    clip = hit[0]
                    if additive:
                        clips = ([c for c in self.selected_clips if c is not clip] if self._is_selected(clip)
                                 else self.selected_clips + [clip])
                        self._set_selection(clips, self.selected_blocks)
                    elif not self._is_selected(clip):
                        self._set_selection([clip], set())
                    if self._is_selected(clip):
                        self._begin_group_drag(x, hit)
                else:
                    self._begin_marquee(event.position(), additive)
                self.update()
                event.accept()
                return

            # Ctrl+bấm câu trên C1: thêm/bớt câu khỏi vùng chọn (chọn phụ đề + clip rồi Liên kết).
            # Shift để dành cho kéo "áp dụng cho tất cả" (giữ trước hay sau khi bấm đều được): Shift+bấm rồi nhả
            # mà không kéo mới tính là thêm/bớt chọn
            body_idx = self._hit_test_sub_body(x, y)
            ctrl = bool(mods & Qt.ControlModifier)
            if body_idx != -1 and ctrl:
                self._set_selection(self.selected_clips, self.selected_blocks ^ {body_idx})
                event.accept()
                return
            if body_idx != -1 and mods & Qt.ShiftModifier:
                self._pending_block_toggle = body_idx
            elif body_idx != -1 and body_idx not in self.selected_blocks:
                self._set_selection([], {body_idx})

            w = float(self.width())
            ratio = max(0.0, min(1.0, x / w)) if w > 0 else 0.0
            self._drag_start_x = x
            self._drag_origin_time_ms = int(self.view_start_ms + ratio * self.view_duration_ms)
            self._initial_sub_blocks = list(self.sub_blocks)
            self._has_dragged = False

            # 1. Kiểm tra biên khối phụ đề (ưu tiên đồng bộ vùng chọn về đúng khối sở hữu mép vừa bấm)
            sub_edge = self._hit_test_sub_edges(x, y)
            self.selected_edge = ("sub", sub_edge[0], sub_edge[1]) if sub_edge is not None else None
            if sub_edge is not None:
                if not (mods & Qt.ShiftModifier):
                    self._set_selection([], {sub_edge[0]})
                elif sub_edge[0] not in self.selected_blocks:
                    self._set_selection(self.selected_clips, self.selected_blocks | {sub_edge[0]})
                if self._is_block_disabled(sub_edge[0]):
                    self._warn_item_disabled()
                    self.update()
                    event.accept()
                    return
                if self._is_block_locked(sub_edge[0]):
                    self._warn_item_locked()
                    self.update()
                    event.accept()
                    return
                self._active_idx, edge_type = sub_edge
                self._interaction_target = f"sub_{edge_type}"
                self.setCursor(Qt.SizeHorCursor)
                self.update()
                event.accept()
                return

            # 2. Kiểm tra thân khối phụ đề: chỉ highlight vùng của khối
            sub_body_idx = self._hit_test_sub_body(x, y)
            in_group = sub_body_idx in self.selected_blocks and (len(self.selected_blocks) > 1 or self.selected_clips)
            if in_group and not mods & Qt.ShiftModifier:
                # Câu nằm trong vùng chọn nhiều mục: kéo cả nhóm (câu + clip đang chọn) như Premiere
                self._interaction_target = "none"
                self._begin_group_drag(x, None)
                event.accept()
                return
            if sub_body_idx != -1:
                if self._is_block_disabled(sub_body_idx):
                    self._warn_item_disabled()
                    self.update()
                    event.accept()
                    return
                if self._is_block_locked(sub_body_idx):
                    self._warn_item_locked()
                    self.update()
                    event.accept()
                    return
                self._active_idx = sub_body_idx
                self._interaction_target = "sub_body"
                s_ms, e_ms = self.sub_blocks[sub_body_idx]
                self.highlighted_range = (s_ms, e_ms)
                self.update()
                event.accept()
                return

            # 3. Chỗ trống trên C1: quét khung chọn
            self._begin_marquee(event.position(), additive)
            self.update()

    def caption_block_rect(self, idx: int) -> QRect:
        """Khung khối phụ đề đúng như paintEvent vẽ (toạ độ canvas, kể cả nét viền); QRect rỗng nếu sai chỉ số."""
        if not (0 <= idx < len(self.sub_blocks)):
            return QRect()
        s_ms, e_ms = self.sub_blocks[idx]
        scale = float(self.width()) / max(1.0, float(self.view_duration_ms))
        x1 = (s_ms - self.view_start_ms) * scale
        x2 = (e_ms - self.view_start_ms) * scale
        top, bottom = self._row(self._active_caption_track())
        return QRect(int(x1), int(top) + 2, int(max(3.0, x2 - x1)) + 1, int(bottom - top) - 3)

    def caption_edit_style(self) -> tuple[QFont, QColor, QColor, QColor, QColor]:
        """(font, nền, nền chữ bôi chọn, màu chữ, viền) để ô sửa inline trông y như chính khối phụ đề."""
        swatch = QImage(2, 1, QImage.Format_RGB32)
        swatch.fill(self._bg_color)
        painter = QPainter(swatch)
        painter.fillRect(0, 0, 2, 1, self._sub_fill_color)
        painter.fillRect(1, 0, 1, 1, self._highlight_fill_color)
        painter.end()
        return (self._font_cap, swatch.pixelColor(0, 0), swatch.pixelColor(1, 0),
                self._sub_text_pen.color(), self._selected_pen.color())

    def mouseDoubleClickEvent(self, event):
        hit_marker = self._marker_at(event.position().x(), event.position().y(), allow_clip=(self.tool == "select"))
        if hit_marker is not None and event.button() == Qt.LeftButton:
            m, clip, g1, g2, _edge = hit_marker
            self.edit_marker(m, clip, g1, g2)
            event.accept()
            return
        if event.button() == Qt.LeftButton:
            idx = self._hit_test_sub_body(event.position().x(), event.position().y())
            if idx != -1:
                if self._is_block_disabled(idx):
                    self._warn_item_disabled()
                    event.accept()
                    return
                if self._is_block_locked(idx):
                    self._warn_item_locked()
                    event.accept()
                    return
                if self._guard_edit_lock():
                    event.accept()
                    return
                local = self.caption_block_rect(idx)
                anchor = QRect(self.mapToGlobal(local.topLeft()), local.size())
                self.caption_text_edit_requested.emit(idx, anchor)
                event.accept()
                return
        super().mouseDoubleClickEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            target_mode = self._interaction_target
            has_dragged = self._has_dragged
            active_idx = self._active_idx
            if target_mode == "inout":
                self._inout_drag = None
                self._interaction_target = "none"
                self._snap_guide_ms = None
                self._last_drag_pos = None
                self._press_pos = None
                self._restore_cursor()
                QToolTip.hideText()
                self.update()
                event.accept()
                return

            if target_mode == "marker":
                drag = self._marker_drag
                self._marker_drag = None
                self._snap_guide_ms = None
                self._interaction_target = "none"
                self._last_drag_pos = None
                self._press_pos = None
                self._restore_cursor()
                if drag and drag["moved"]:
                    self.markers_changed.emit()
                elif drag and drag.get("collapse_on_click"):
                    self._set_selected_markers([(drag["m"], drag["clip"])])
                self.update()
                event.accept()
                return

            self._interaction_target = "none"
            self._active_idx = -1
            self._is_scrubbing_playhead = False
            self._scrub_autoscroll_timer.stop()
            self._has_dragged = False
            self._last_drag_pos = None
            self._press_pos = None
            self._snap_guide_ms = None
            pending_toggle, self._pending_block_toggle = self._pending_block_toggle, -1
            self._restore_cursor()
            if pending_toggle != -1 and not has_dragged:
                self._set_selection(self.selected_clips, self.selected_blocks ^ {pending_toggle})

            if target_mode == "marquee":
                self._marquee_origin = self._marquee_rect = None
                self._marquee_press_markers = []
                self.update()
                event.accept()
                return

            if target_mode == "group_move":
                self._clear_drag_overlays()
                self._finish_group_drag()
                self._clip_candidate = None
                self.update()
                event.accept()
                return
            self._group, self._group_blocks, self._clip_candidate = [], set(), None

            drop_target = self._sub_drag_target_track
            create_new = self._sub_drag_create_new_track
            self._sub_drag_target_track = None
            self._sub_drag_create_new_track = False
            if target_mode == "sub_body" and has_dragged and active_idx != -1 and create_new:
                new_track = self.add_track("caption")
                if new_track is not None and new_track.kind == "caption":
                    self._commit_cross_track_block_drop(new_track, [active_idx], self._alt_held())
                event.accept()
                return
            if target_mode == "sub_body" and has_dragged and active_idx != -1 and drop_target is not None:
                self._commit_cross_track_block_drop(drop_target, [active_idx], self._alt_held())
                event.accept()
                return

            if target_mode == "sub_body" and has_dragged and active_idx != -1 and self._alt_held():
                self._duplicate_dragged_blocks([active_idx])
                event.accept()
                return

            if target_mode in ("clip_in", "clip_out"):
                self._active_clip_edge = None
                if has_dragged:
                    self.clips_trimmed.emit()
                self.update()
                event.accept()
                return

            if target_mode.startswith("sub_") and has_dragged:
                # Luôn phát batch_changed để đồng bộ toàn bộ chuỗi mốc thời gian đã trượt mượt mà
                self.subtitles_batch_changed.emit(self.sub_blocks)
                self.update()
                event.accept()
                return

            if self._is_scrubbing_playhead:
                self._is_scrubbing_playhead = False
                self._scrub_autoscroll_timer.stop()
                self._scrub_snap_targets = None
                self._snap_guide_ms = None
                self.position_changed.emit(self.current_pos_ms)
                self.update()
                event.accept()
                return

        super().mouseReleaseEvent(event)

    def leaveEvent(self, event):
        super().leaveEvent(event)
        if self._hovered_sub_edge is not None:
            self._hovered_sub_edge = None
            self.update()
        if self._hovered_clip_edge is not None:
            self._hovered_clip_edge = None
            self.update()
        if self._hovered_inout is not None:
            self._hovered_inout = None
            QToolTip.hideText()
            self.update()
        if self._hovering_marker:
            self._hovering_marker = False
            QToolTip.hideText()
        if self.hovered_block_idx != -1:
            self.hovered_block_idx = -1
            self.block_unhovered.emit()
            self.update()

    def mouseMoveEvent(self, event):
        x = event.position().x()
        y = event.position().y()
        w = float(self.width())

        if self._interaction_target == "inout" and self._inout_drag and (event.buttons() & Qt.LeftButton):
            ratio = max(0.0, min(1.0, x / max(1.0, w)))
            raw_ms = max(0, min(self.duration_ms, int(self.view_start_ms + ratio * self.view_duration_ms)))
            if self._inout_drag == "in":
                lo = 0
                hi = (self.mark_out - self.MIN_INOUT_SPAN_MS) if self.mark_out is not None else self.duration_ms
                cur_val = self.mark_in
            else:
                lo = (self.mark_in + self.MIN_INOUT_SPAN_MS) if self.mark_in is not None else 0
                hi = self.duration_ms
                cur_val = self.mark_out
            hi = max(lo, hi)
            targets = [t for t in self._collect_snap_targets(include_playhead=True) if t != cur_val]
            snapped_ms, snap_ms = self._snap_time(raw_ms, targets, lo=lo, hi=hi)
            self._snap_guide_ms = snap_ms
            clamped = max(lo, min(hi, snapped_ms))
            if self._inout_drag == "in":
                self.mark_in = clamped
                tip = f"Điểm In: {self._fmt_ms(clamped)}"
            else:
                self.mark_out = clamped
                tip = f"Điểm Out: {self._fmt_ms(clamped)}"
            if self.has_in_out():
                tip += f" · Vùng: {(self.mark_out - self.mark_in) / 1000:.2f}s"
            QToolTip.showText(event.globalPosition().toPoint(), tip, self)
            self.update()
            event.accept()
            return
        if self._interaction_target == "marker" and self._marker_drag and (event.buttons() & Qt.LeftButton):
            self._drag_marker(x)
            event.accept()
            return
        if self._is_scrubbing_playhead and (event.buttons() & Qt.LeftButton):
            # Mặc định kéo playhead bám 1:1 theo trỏ chuột mượt mà; giữ Shift khi kéo để hít (snap) vào các mốc cắt
            snap_flag = bool(self._live_mods(event) & Qt.ShiftModifier)
            self._scrub_last_x = float(x)
            self._scrub_last_snap = snap_flag
            self._handle_seek(x, snap=snap_flag)
            if self.zoom_level > 1.0 and (x < 28.0 or x > w - 28.0):
                if not self._scrub_autoscroll_timer.isActive():
                    self._scrub_autoscroll_timer.start()
            elif self._scrub_autoscroll_timer.isActive():
                self._scrub_autoscroll_timer.stop()
            event.accept()
            return
        if not (event.buttons() & Qt.LeftButton):
            hit_marker = self._marker_at(x, y, allow_clip=(self.tool == "select"))
            if hit_marker is not None:
                m, _clip, g1, g2, edge = hit_marker
                self._clear_hovered_block()
                self.setCursor(Qt.SizeHorCursor if edge in ("start", "end") else Qt.OpenHandCursor)
                name = m.get("name") or "Marker"
                when = (self._fmt_ms(g1) if g2 <= g1
                        else f"{self._fmt_ms(g1)} – {self._fmt_ms(g2)} ({(g2 - g1) / 1000:.2f}s)")
                tip = f"{name} ({when})" + ("\n" + m["note"] if m.get("note") else "")
                QToolTip.showText(event.globalPosition().toPoint(), tip, self)
                self._hovering_marker = True
                event.accept()
                return
            if self._hovering_marker:
                self._hovering_marker = False
                QToolTip.hideText()
            if y <= self.RULER_HEIGHT:
                self._clear_hovered_block()
                hit_io = self._hit_test_inout(x, y)
                if hit_io != self._hovered_inout:
                    self._hovered_inout = hit_io
                    self.update()
                if hit_io is not None:
                    self.setCursor(Qt.SizeHorCursor)
                    val = self.mark_in if hit_io == "in" else self.mark_out
                    name = "Điểm In" if hit_io == "in" else "Điểm Out"
                    tip = f"{name}: {self._fmt_ms(val)} (kéo để chỉnh)"
                    if self.has_in_out():
                        tip += f"\nVùng In/Out: {(self.mark_out - self.mark_in) / 1000:.2f}s"
                    QToolTip.showText(event.globalPosition().toPoint(), tip, self)
                else:
                    QToolTip.hideText()
                    playhead_x = ((float(self.current_pos_ms) - self.view_start_ms) / max(1.0, self.view_duration_ms)) * w
                    if abs(x - playhead_x) <= 6.0:
                        self.setCursor(Qt.SizeHorCursor)
                    else:
                        self._restore_cursor()
                event.accept()
                return
            if self._hovered_inout is not None:
                self._hovered_inout = None
                QToolTip.hideText()
                self.update()
        if event.buttons() & Qt.LeftButton:
            self._last_drag_pos = QPointF(event.position())
            live_mods = self._live_mods(event)
            if self.tool in ("track_fwd", "track_bwd") and (self._group or self._group_blocks or self._press_pos):
                self._refresh_track_tool(bool(live_mods & Qt.ShiftModifier), x, y)

        if self._interaction_target == "marquee" and (event.buttons() & Qt.LeftButton):
            self._update_marquee(event.position(), bool(live_mods & (Qt.ControlModifier | Qt.ShiftModifier)))
            event.accept()
            return

        if (self._group or self._group_blocks) and (event.buttons() & Qt.LeftButton) and self._drag_group(x, y):
            event.accept()
            return

        if self._interaction_target in ("clip_in", "clip_out") and self._active_clip_edge and (event.buttons() & Qt.LeftButton):
            if abs(x - self._drag_start_x) > 3.0:
                self._has_dragged = True
            if self._has_dragged:
                c_obj, c_side = self._active_clip_edge
                ratio_c = max(0.0, min(1.0, x / w)) if w > 0 else 0.0
                raw_ms = int(self.view_start_ms + ratio_c * self.view_duration_ms)
                targets = self._collect_snap_targets(include_playhead=True)
                snapped_ms, snap_ms = self._snap_time(raw_ms, targets)
                self._snap_guide_ms = snap_ms
                if self.sequence.trim_clip_edge(c_obj, c_side, snapped_ms):
                    self.clip_segments = self.sequence.all_clips()
                    self._invalidate_path_cache()
                self.setCursor(Qt.SizeHorCursor)
                self.update()
            event.accept()
            return

        # Ngoài track C1 thì bỏ hover phụ đề (nhưng vẫn hover mép clip V/A khi không giữ chuột). Đang kéo câu thì vẫn kéo tiếp
        if not self._in_caption_track(y) and not self._interaction_target.startswith("sub_"):
            self._clear_hovered_block()
            if self._hovered_sub_edge is not None:
                self._hovered_sub_edge = None
                self.update()
            if not (event.buttons() & Qt.LeftButton):
                c_edge = self._hit_test_clip_edges(x, y) if self.tool == "select" else None
                prev_c = self._hovered_clip_edge
                same_c = (
                    (c_edge is None and prev_c is None)
                    or (c_edge is not None and prev_c is not None and c_edge[0] is prev_c[0] and c_edge[1] == prev_c[1])
                )
                if not same_c:
                    self._hovered_clip_edge = c_edge
                    self.update()
                if c_edge is not None:
                    self.setCursor(Qt.SizeHorCursor)
                else:
                    self._restore_cursor()
            else:
                self._restore_cursor()
            event.accept()
            return

        mods = self._live_mods(event)
        is_shift = bool(mods & Qt.ShiftModifier)

        target_mode = self._interaction_target
        idx = self._active_idx
        ratio = max(0.0, min(1.0, x / w)) if w > 0 else 0.0
        target_ms = int(self.view_start_ms + ratio * self.view_duration_ms)

        # =========================================================================
        # NHÓM 1: KÉO DỜI / CO GIÃN CAPTION BLOCKS (CHỈ ẢNH HƯỞNG CAPTION)
        # =========================================================================
        if target_mode.startswith("sub_") and 0 <= idx < len(self._initial_sub_blocks) and (event.buttons() & Qt.LeftButton):
            delta_px = abs(x - self._drag_start_x)
            delta_py = abs(y - self._press_pos.y()) if (target_mode == "sub_body" and self._press_pos is not None) else 0.0
            if delta_px > 4.0 or delta_py > 4.0:
                self._has_dragged = True

            if self._has_dragged:
                s_orig, e_orig = self._initial_sub_blocks[idx]
                dur_orig = max(80, e_orig - s_orig)
                prev_blk = self.sub_blocks[idx] if 0 <= idx < len(self.sub_blocks) else (s_orig, e_orig)
                prev_snap = self._snap_guide_ms
                prev_target = self._sub_drag_target_track
                prev_create_new = self._sub_drag_create_new_track

                if target_mode == "sub_body":
                    self.setCursor(Qt.ClosedHandCursor)
                    delta_ms = target_ms - self._drag_origin_time_ms
                    if is_shift:
                        self._sub_drag_target_track = None
                        self._sub_drag_create_new_track = False
                        if self._active_caption_track().locked:
                            self._warn_item_locked()
                            event.accept()
                            return
                        # Giữ Shift: Di chuyển tịnh tiến TOÀN BỘ mọi block Caption không bị khoá
                        min_s = min(bs for bs, _ in self._initial_sub_blocks)
                        max_e = max(be for _, be in self._initial_sub_blocks)
                        lo_d = -min_s
                        hi_d = max(0, self.duration_ms - max_e)
                        targets = self._collect_snap_targets(exclude_blocks=set(range(len(self._initial_sub_blocks))))
                        clamped_delta, snap_ms = self._snap_delta(delta_ms, [s_orig, e_orig], targets, lo=lo_d, hi=hi_d)
                        self._snap_guide_ms = snap_ms
                        clamped_delta = max(lo_d, min(hi_d, clamped_delta))

                        self.sub_blocks = [
                            (bs, be) if (self._is_block_locked(k) or self._is_block_disabled(k))
                            else (max(0, bs + clamped_delta), max(80, be + clamped_delta))
                            for k, (bs, be) in enumerate(self._initial_sub_blocks)
                        ]
                    else:
                        # Không Shift: Tương tác đơn lẻ, chỉ di chuyển duy nhất block đang kéo (hoặc kéo sang track phụ đề khác)
                        hover_cap = self._resolve_caption_drop_target(y)
                        want_create_cap = self._should_create_caption_track_at(y) if hover_cap is None else False
                        self._sub_drag_target_track = hover_cap
                        self._sub_drag_create_new_track = want_create_cap
                        prev_limit = self._initial_sub_blocks[idx - 1][1] if idx > 0 else 0
                        next_limit = self._initial_sub_blocks[idx + 1][0] if idx + 1 < len(self._initial_sub_blocks) else self.duration_ms
                        if (mods & Qt.AltModifier) or (hover_cap is not None) or want_create_cap:
                            # Alt = nhân bản hoặc kéo sang track phụ đề khác/tạo track mới: đi qua được câu bên cạnh tới chỗ trống khác
                            prev_limit, next_limit = 0, max(self.duration_ms, e_orig)
                        lo_d = prev_limit - s_orig
                        hi_d = (next_limit - dur_orig) - s_orig
                        targets = self._collect_snap_targets(exclude_blocks={idx})
                        snapped_d, snap_ms = self._snap_delta(delta_ms, [s_orig, e_orig], targets, lo=lo_d, hi=hi_d)
                        self._snap_guide_ms = snap_ms
                        new_s = max(prev_limit, min(next_limit - dur_orig, s_orig + snapped_d))
                        new_subs = list(self._initial_sub_blocks)
                        new_subs[idx] = (new_s, new_s + dur_orig)
                        self.sub_blocks = new_subs
                        if self.highlighted_range is not None:
                            self.highlighted_range = (new_s, new_s + dur_orig)
                        if self._sub_drag_target_track is not prev_target or self._sub_drag_create_new_track != prev_create_new:
                            self.update()

                elif target_mode in ("sub_in", "sub_start"):
                    self.setCursor(Qt.SizeHorCursor)
                    delta_in = target_ms - s_orig
                    if is_shift:
                        # Giữ Shift: dời mốc In của mọi câu, hoặc chỉ cụm đang chọn nếu câu này nằm trong đó
                        scope = self._shift_scope(idx)
                        targets = self._collect_snap_targets(exclude_blocks=set(scope))
                        snapped_d, snap_ms = self._snap_delta(delta_in, [s_orig], targets)
                        self._snap_guide_ms = snap_ms
                        new_subs = []
                        for k, (bs, be) in enumerate(self._initial_sub_blocks):
                            if k not in scope or self._is_block_locked(k) or self._is_block_disabled(k):
                                new_subs.append((bs, be))
                                continue
                            prev_limit = self._initial_sub_blocks[k - 1][1] if k > 0 else 0
                            new_bs = max(prev_limit, min(be - 80, bs + snapped_d))
                            new_subs.append((new_bs, be))
                        self.sub_blocks = new_subs
                    else:
                        # Không Shift: Chỉ trim In của duy nhất block đang chọn, không làm đổi các block khác
                        prev_limit = self._initial_sub_blocks[idx - 1][1] if idx > 0 else 0
                        targets = self._collect_snap_targets(exclude_blocks={idx})
                        snapped_ms, snap_ms = self._snap_time(target_ms, targets, lo=prev_limit, hi=e_orig - 80)
                        self._snap_guide_ms = snap_ms
                        new_s = max(prev_limit, min(e_orig - 80, snapped_ms))
                        new_subs = list(self._initial_sub_blocks)
                        new_subs[idx] = (new_s, e_orig)
                        self.sub_blocks = new_subs

                elif target_mode in ("sub_out", "sub_end"):
                    self.setCursor(Qt.SizeHorCursor)
                    delta_out = target_ms - e_orig
                    if is_shift:
                        # Giữ Shift: dời mốc Out của mọi câu, hoặc chỉ cụm đang chọn nếu câu này nằm trong đó
                        scope = self._shift_scope(idx)
                        targets = self._collect_snap_targets(exclude_blocks=set(scope))
                        snapped_d, snap_ms = self._snap_delta(delta_out, [e_orig], targets)
                        self._snap_guide_ms = snap_ms
                        new_subs = []
                        for k, (bs, be) in enumerate(self._initial_sub_blocks):
                            if k not in scope or self._is_block_locked(k) or self._is_block_disabled(k):
                                new_subs.append((bs, be))
                                continue
                            next_limit = self._initial_sub_blocks[k + 1][0] if k + 1 < len(self._initial_sub_blocks) else self.duration_ms
                            new_be = min(next_limit, max(bs + 80, be + snapped_d))
                            new_subs.append((bs, new_be))
                        self.sub_blocks = new_subs
                    else:
                        # Không Shift: Chỉ trim Out của duy nhất block đang chọn, không làm đổi các block khác
                        next_limit = self._initial_sub_blocks[idx + 1][0] if idx + 1 < len(self._initial_sub_blocks) else self.duration_ms
                        targets = self._collect_snap_targets(exclude_blocks={idx})
                        snapped_ms, snap_ms = self._snap_time(target_ms, targets, lo=s_orig + 80, hi=next_limit)
                        self._snap_guide_ms = snap_ms
                        new_e = min(next_limit, max(s_orig + 80, snapped_ms))
                        new_subs = list(self._initial_sub_blocks)
                        new_subs[idx] = (s_orig, new_e)
                        self.sub_blocks = new_subs

                cur_blk = self.sub_blocks[idx] if 0 <= idx < len(self.sub_blocks) else (s_orig, e_orig)
                if (not is_shift and cur_blk == prev_blk and self._snap_guide_ms == prev_snap
                        and self._sub_drag_target_track is prev_target
                        and self._sub_drag_create_new_track == prev_create_new):
                    event.accept()
                    return
                if not is_shift and self._snap_guide_ms is None and prev_snap is None and w > 0:
                    v_dur = max(1.0, float(self.view_duration_ms))
                    v_start = float(self.view_start_ms)
                    min_ms = min(prev_blk[0], cur_blk[0], s_orig)
                    max_ms = max(prev_blk[1], cur_blk[1], e_orig)
                    left = max(0, int(((min_ms - v_start) / v_dur) * w) - 16)
                    right = min(int(w), int(((max_ms - v_start) / v_dur) * w) + 18)
                    if right > left:
                        self.update(left, 0, right - left, self.height())
                    else:
                        self.update()
                else:
                    self.update()
                event.accept()
                return

        if not (event.buttons() & Qt.LeftButton):
            sub_edge = self._hit_test_sub_edges(x, y)
            if sub_edge != self._hovered_sub_edge:
                self._hovered_sub_edge = sub_edge
                self.update()
            if sub_edge is not None:
                self.setCursor(Qt.SizeHorCursor)
            elif self._hit_test_sub_body(x, y) != -1:
                self.setCursor(Qt.OpenHandCursor)
            else:
                self._restore_cursor()

        if event.buttons() & Qt.LeftButton:
            if self._is_scrubbing_playhead:
                self._handle_seek(x)
            return

        if self.duration_ms > 0 and self.sub_blocks and self._in_caption_track(y):
            ratio = max(0.0, min(1.0, x / max(1.0, self.width())))
            time_at_cursor = int(self.view_start_ms + ratio * self.view_duration_ms)
            matched_idx = -1

            for idx in self._visible_sub_slice(time_at_cursor, time_at_cursor + 1):
                s_ms, e_ms = self.sub_blocks[idx]
                if s_ms <= time_at_cursor <= e_ms:
                    matched_idx = idx
                    break

            if matched_idx != self.hovered_block_idx:
                self.hovered_block_idx = matched_idx
                if matched_idx != -1:
                    s_ms, e_ms = self.sub_blocks[matched_idx]
                    self.highlighted_range = (s_ms, e_ms)
                    self.block_hovered.emit(matched_idx)
                else:
                    self.highlighted_range = None
                    self.block_unhovered.emit()
                self.update()

    def showEvent(self, event):
        super().showEvent(event)
        bind_screen_refresh_listener(self, self._sync_display_pacing)
        self._sync_display_pacing()

    def _sync_display_pacing(self):
        configure_precise_timer(self._scrub_autoscroll_timer, frame_interval_ms(self))
        self._scrub_emit_min_sec = min(0.004, emit_period_sec(self) * 0.5)

    def _on_scrub_autoscroll_tick(self):
        """Tự động cuộn vùng nhìn timeline kiểu Premiere Pro khi đang zoom mà kéo playhead ra sát/quá mép."""
        if not self._is_scrubbing_playhead or self.zoom_level <= 1.0 or self.duration_ms <= 0:
            self._scrub_autoscroll_timer.stop()
            return
        w = float(self.width())
        if w <= 0.0:
            return
        edge = 28.0
        x = self._scrub_last_x
        if x < edge:
            overshoot = min(220.0, edge - x)
            direction = -1.0
        elif x > w - edge:
            overshoot = min(220.0, x - (w - edge))
            direction = 1.0
        else:
            self._scrub_autoscroll_timer.stop()
            return

        now = time.perf_counter()
        dt_scale = ((now - self._scrub_autoscroll_last_perf) / 0.016) if self._scrub_autoscroll_last_perf > 0.0 else 0.5
        self._scrub_autoscroll_last_perf = now
        dt_scale = max(0.2, min(2.0, dt_scale))
        step_ms = direction * self.view_duration_ms * (0.008 + 0.042 * (overshoot / 220.0)) * dt_scale
        max_start = max(0.0, float(self.duration_ms) - self.view_duration_ms)
        new_start = max(0.0, min(max_start, self.view_start_ms + step_ms))
        clamped_x = max(0.0, min(w, x))
        if abs(new_start - self.view_start_ms) >= 0.5:
            self.view_start_ms = new_start
            self._invalidate_path_cache()
            self._handle_seek(clamped_x, snap=self._scrub_last_snap)
            self.update()
        else:
            self._handle_seek(clamped_x, snap=self._scrub_last_snap)

    def _handle_seek(self, x: float, force_emit: bool = False, exact_ms: int | None = None, snap: bool = False):
        w = self.width()
        if w <= 0 or self.duration_ms <= 0:
            return
        old_x = self._playhead_x_f(self.current_pos_ms)
        old_px = self._playhead_px(self.current_pos_ms)
        old_snap = self._snap_guide_ms
        if exact_ms is None:
            ratio = max(0.0, min(1.0, x / w))
            target_ms = int(self.view_start_ms + ratio * self.view_duration_ms)
            if snap:
                targets = (
                    self._scrub_snap_targets
                    if self._scrub_snap_targets is not None
                    else self._collect_snap_targets(include_playhead=False)
                )
                target_ms, snap_ms = self._snap_time(
                    target_ms,
                    targets,
                    lo=0,
                    hi=self.duration_ms,
                )
                self._snap_guide_ms = snap_ms
        else:
            target_ms = int(exact_ms)
        self.current_pos_ms = max(0, min(self.duration_ms, target_ms))
        new_x = self._playhead_x_f(self.current_pos_ms)
        new_px = self._playhead_px(self.current_pos_ms)
        if self._snap_guide_ms != old_snap:
            self.update()
        elif new_px != old_px or abs(new_x - old_x) >= 0.2:
            left = max(0, min(old_px + new_px) - 8)
            right = min(w, max(old_px + new_px) + 9)
            if right > left:
                self.update(left, 0, right - left, self.height())
            if self._cut_preview is not None:
                r_cut = self._cut_preview_dirty_rect(self._cut_preview)
                if not r_cut.isEmpty():
                    self.update(r_cut)
            if self._pending_caption_in is not None:
                self._update_pending_caption_band()

        now_perf = time.perf_counter()
        if force_emit or (now_perf - self._last_seek_emit_perf >= self._scrub_emit_min_sec):
            self._last_seek_emit_perf = now_perf
            self.position_changed.emit(self.current_pos_ms)

    def set_highlight_range(self, start_ms: int, end_ms: int, auto_pan: bool = True):
        self.highlighted_range = (start_ms, end_ms)
        if auto_pan and self.duration_ms > 0:
            view_dur = self.view_duration_ms
            v_start = self.view_start_ms
            v_end = v_start + view_dur
            if start_ms < v_start or start_ms > v_end:
                new_start = max(0.0, min(float(self.duration_ms) - view_dur, float(start_ms) - (view_dur * 0.15)))
                self.view_start_ms = new_start
                self._invalidate_path_cache()
        self.update()

    def clear_highlight_range(self):
        if self.highlighted_range is not None:
            self.highlighted_range = None
            self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.Antialiasing, False)
            w = self.width()
            h = self.height()

            if w <= 10 or self.duration_ms <= 0:
                painter.fillRect(0, 0, w, h, self._bg_color)
                return

            dirty = event.rect().intersected(QRect(0, 0, w, h))
            if dirty.isEmpty():
                return
            painter.setClipRect(dirty)

            if (
                self._static_buffer_pixmap is None
                or self._static_layer_dirty
                or (self._static_buffer_pixmap.size() != self.size() and not self._resize_rebake_timer.isActive())
            ):
                self._bake_static_layer(w, h)

            if self._static_buffer_pixmap:
                if self._static_buffer_pixmap.size() == self.size():
                    painter.drawPixmap(dirty, self._static_buffer_pixmap, dirty)
                else:
                    painter.drawPixmap(QRect(0, 0, w, h), self._static_buffer_pixmap)
            for kind, pix in self._drag_overlays.items():
                dy = 0
                anchor = self._clip_candidate
                if anchor is not None and anchor[1] == kind and len(self._group) == 1 and self._clip_origin_track:
                    now = self.sequence.track_of(*anchor)
                    if now is not None and now is not self._clip_origin_track:
                        dy = int(self._row(now)[0] - self._row(self._clip_origin_track)[0])
                painter.drawPixmap(int(round(self._drag_dx)), dy, pix)
            self._paint_selected_clip_borders(painter, w, dirty.left(), dirty.right())

            v_dur = max(1.0, float(self.view_duration_ms))
            v_start = float(self.view_start_ms)
            playhead_x = ((float(self.current_pos_ms) - v_start) / v_dur) * float(w)
            px = int(round(playhead_x))

            active_cap = self._active_caption_track()
            cap_top, cap_bottom = self._row(active_cap)
            cap_y = int(cap_top) + 2
            cap_h = int(cap_bottom - cap_top) - 4

            # 0b. Các track phụ đề khác không đang focus (C1/C2...): chỉ mục O(log M + V) + cache elidedText
            if self.duration_ms > 0:
                other_caps = [ct for ct in self.sequence.caption_tracks() if ct is not active_cap and getattr(ct, "subtitle_blocks", None)]
                if other_caps:
                    dirty_s_ms_o = v_start + (max(0, dirty.left() - 6) / float(w)) * v_dur
                    dirty_e_ms_o = v_start + (min(w, dirty.right() + 6) / float(w)) * v_dur
                    painter.setFont(self._font_cap)
                    fm_o = painter.fontMetrics()
                    if not hasattr(self, "_other_cap_cache"):
                        self._other_cap_cache = {}
                    for cap_t in other_caps:
                        o_blocks = cap_t.subtitle_blocks
                        cid = id(cap_t)
                        cache_entry = self._other_cap_cache.get(cid)
                        sig = (id(o_blocks), len(o_blocks))
                        if cache_entry is None or cache_entry[0] != sig:
                            rows = []
                            starts = []
                            max_d = 0
                            is_sorted = True
                            prev_s = -1
                            for blk in o_blocks:
                                if getattr(blk, "is_metadata", False):
                                    continue
                                bs, be = int(blk.start_ms), int(blk.end_ms)
                                if bs < prev_s:
                                    is_sorted = False
                                prev_s = bs
                                dur = be - bs
                                if dur > max_d:
                                    max_d = dur
                                starts.append(bs)
                                rows.append((bs, be, getattr(blk, "text", "") or "",
                                             bool(getattr(blk, "locked", False)),
                                             bool(getattr(blk, "disabled", False))))
                            cache_entry = (sig, starts, max_d, is_sorted, rows)
                            if len(self._other_cap_cache) > 16:
                                self._other_cap_cache.clear()
                            self._other_cap_cache[cid] = cache_entry
                        _, starts, max_d, is_sorted, rows = cache_entry
                        if not rows:
                            continue
                        if is_sorted:
                            lo_i = max(0, bisect_left(starts, dirty_s_ms_o - max_d))
                            hi_i = min(len(rows), bisect_left(starts, dirty_e_ms_o))
                            idx_iter = range(lo_i, hi_i)
                        else:
                            idx_iter = range(len(rows))
                        otop, obot = self._row(cap_t)
                        oy = int(otop) + 2
                        oh = int(obot - otop) - 4
                        track_hidden = bool(getattr(cap_t, "hidden", False))
                        track_locked = bool(getattr(cap_t, "locked", False))
                        for ri in idx_iter:
                            bs, be, btxt, blk_lk, blk_dis = rows[ri]
                            if be < dirty_s_ms_o or bs > dirty_e_ms_o:
                                continue
                            bx1 = ((bs - v_start) / v_dur) * float(w)
                            bx2 = ((be - v_start) / v_dur) * float(w)
                            bw = max(3.0, bx2 - bx1)
                            b_dis = track_hidden or blk_dis
                            painter.setOpacity(0.30 if b_dis else 0.72)
                            painter.fillRect(int(bx1), oy, int(bw), oh, self._sub_fill_color)
                            if track_locked or blk_lk:
                                painter.fillRect(int(bx1), oy, int(bw), oh, self._locked_sub_brush)
                            painter.setPen(self._sub_border_pen)
                            painter.drawRect(int(bx1), oy, int(bw), oh)
                            if btxt and bw >= 24.0:
                                avail = int(bw - 10)
                                avail_bucket = (avail >> 2) << 2
                                c_key = (cid, ri, btxt, avail_bucket)
                                elided = self._elided_text_cache.get(c_key)
                                if elided is None:
                                    if len(self._elided_text_cache) > 1024:
                                        self._elided_text_cache.clear()
                                    elided = fm_o.elidedText(btxt, Qt.ElideRight, avail_bucket)
                                    self._elided_text_cache[c_key] = elided
                                painter.setPen(self._sub_text_pen)
                                painter.drawText(QRectF(bx1 + 5, oy, avail, oh), Qt.AlignLeft | Qt.AlignVCenter, elided)
                        painter.setOpacity(1.0)

            # 1. Track C1: khối phụ đề kèm chữ (culling theo vùng dirty + cache elidedText để đạt 60fps)
            cut_divider_draw: tuple[float, float] | None = None
            if self.duration_ms > 0 and self.sub_blocks:
                painter.setFont(self._font_cap)
                fm = painter.fontMetrics()
                dirty_s_ms = v_start + (max(0, dirty.left() - 6) / float(w)) * v_dur
                dirty_e_ms = v_start + (min(w, dirty.right() + 6) / float(w)) * v_dur
                sel_sub = (self.selected_edge[1], self.selected_edge[2]) if (self.selected_edge and self.selected_edge[0] == "sub") else None
                for idx in self._visible_sub_slice(dirty_s_ms, dirty_e_ms):
                    start_ms, end_ms = self.sub_blocks[idx]
                    if end_ms < dirty_s_ms or start_ms > dirty_e_ms:
                        continue
                    x1 = ((start_ms - v_start) / v_dur) * float(w)
                    x2 = ((end_ms - v_start) / v_dur) * float(w)
                    block_w = max(3.0, x2 - x1)
                    is_blk_disabled = self._is_block_disabled(idx)
                    if is_blk_disabled:
                        painter.setOpacity(0.35)
                    painter.fillRect(int(x1), cap_y, int(block_w), cap_h, self._sub_fill_color)
                    if self._is_block_locked(idx):
                        painter.fillRect(int(x1), cap_y, int(block_w), cap_h, self._locked_sub_brush)
                    painter.setPen(self._sub_border_pen)
                    painter.drawRect(int(x1), cap_y, int(block_w), cap_h)
                    if idx in self.selected_blocks:
                        painter.fillRect(int(x1), cap_y, int(block_w), cap_h, self._highlight_fill_color)
                        painter.setPen(self._selected_pen)
                        painter.drawRect(int(x1) + 1, cap_y + 1, int(block_w) - 2, cap_h - 2)

                    text = self.sub_texts[idx] if idx < len(self.sub_texts) else ""
                    elided: str | None = None
                    if text and block_w >= 24.0:
                        avail_w = int(block_w - 10)
                        avail_bucket = (avail_w >> 2) << 2
                        c_key = (idx, text, avail_bucket)
                        elided = self._elided_text_cache.get(c_key)
                        if elided is None:
                            if len(self._elided_text_cache) > 1024:
                                self._elided_text_cache.clear()
                            elided = fm.elidedText(text, Qt.ElideRight, avail_bucket)
                            self._elided_text_cache[c_key] = elided
                        if is_blk_disabled:
                            painter.setFont(self._font_cap_strike)
                        painter.setPen(self._sub_text_pen)
                        # Giữ chữ cố định tại x1+5, tuyệt đối không dời/đảo vị trí khi kéo playhead
                        painter.drawText(QRectF(x1 + 5, cap_y, avail_w, cap_h), Qt.AlignLeft | Qt.AlignVCenter, elided)
                        if is_blk_disabled:
                            painter.setFont(self._font_cap)

                    # Ghi nhận toạ độ playhead ảo chia chữ trên khối tại cut_ms để vẽ nổi sau kim chính (không bị che trên khối hẹp)
                    if (
                        text
                        and block_w >= 6.0
                        and self._cut_preview is not None
                        and not is_blk_disabled
                        and not self._is_block_locked(idx)
                        and not getattr(active_cap, "hidden", False)
                        and (start_ms <= self._cut_preview[2] <= end_ms)
                    ):
                        div_x = self._cut_preview_divider_x(float(x1), float(x2), text, elided, fm)
                        if div_x is not None:
                            cut_divider_draw = (div_x, block_w)

                    if is_blk_disabled:
                        painter.setOpacity(1.0)

            # Vẽ ngoặc hướng [ / ] cho mép clip V/A đang hover hoặc đang chọn (W)
            sel_clip_edge = (self.selected_edge[1], self.selected_edge[2]) if (self.selected_edge and self.selected_edge[0] == "clip") else None
            for c_edge_src, pen_w in ((self._hovered_clip_edge, 2.0), (sel_clip_edge, 2.5)):
                if c_edge_src is None:
                    continue
                c_obj, c_side = c_edge_src
                cx1 = ((float(c_obj["start_ms"]) - v_start) / v_dur) * float(w)
                cx2 = ((float(c_obj["end_ms"]) - v_start) / v_dur) * float(w)
                cw = max(3.0, cx2 - cx1)
                ex = cx1 if c_side == "in" else cx2
                bracket_len = min(6.0, max(2.0, cw * 0.35))
                dx = bracket_len if c_side == "in" else -bracket_len
                for r_top, r_bot in self._clip_rows(c_obj):
                    painter.fillRect(QRectF(min(ex, ex + dx), r_top + 1, abs(dx), r_bot - r_top - 2), theme.qcolor("primary", 55))
                    painter.setPen(QPen(theme.qcolor("primary"), pen_w))
                    painter.drawLine(QPointF(ex, r_top + 1), QPointF(ex, r_bot - 1))
                    painter.drawLine(QPointF(ex, r_top + 1), QPointF(ex + dx, r_top + 1))
                    painter.drawLine(QPointF(ex, r_bot - 1), QPointF(ex + dx, r_bot - 1))

            # Đang Alt+kéo câu: khung nét đứt ở chỗ cũ cho thấy câu gốc sẽ ở lại (bản sao nằm chỗ thả)
            dragging = ({self._active_idx} if self._interaction_target == "sub_body" and self._active_idx != -1
                        else self._group_blocks if self._interaction_target == "group_move" and not self._group else set())
            if dragging and self._alt_held() and self._initial_sub_blocks:
                painter.setPen(QPen(self._selected_pen.color(), 1, Qt.DashLine))
                for i in dragging:
                    if i < len(self._initial_sub_blocks):
                        os_, oe = self._initial_sub_blocks[i]
                        gx1 = (os_ - v_start) / v_dur * float(w)
                        painter.drawRect(int(gx1), cap_y + 1, int(max(3.0, (oe - os_) / v_dur * float(w))), cap_h - 2)

            # Đang kéo câu kịch lên trên track phụ đề cao nhất: vẽ dải xem trước tạo track phụ đề mới
            if self._sub_drag_create_new_track and dragging and self.duration_ms > 0:
                drag_indices = sorted(i for i in dragging if 0 <= i < len(self.sub_blocks))
                if drag_indices:
                    top_caps = self.sequence.caption_tracks()
                    top_y = self._row(top_caps[0])[0] if top_caps else (self.HEADER_HEIGHT + 1.0)
                    band_h = 18.0
                    band_y = max(self.RULER_HEIGHT + 2.0, top_y - band_h)
                    accent_col = theme.qcolor("primary")
                    band_fill = QColor(accent_col)
                    band_fill.setAlpha(45)
                    painter.fillRect(0, int(band_y), w, int(band_h), band_fill)
                    painter.setPen(QPen(accent_col, 1.5, Qt.DashLine))
                    painter.drawLine(0, int(top_y), w, int(top_y))
                    next_num = int(self.sequence._counters.get("caption", 1)) + 1
                    verb_txt = "Sao chép" if self._alt_held() else "Di chuyển"
                    hint = f"+ Tạo track C{next_num} mới ({verb_txt} lên trên)"
                    painter.setFont(self._font_cap)
                    painter.setPen(accent_col)
                    painter.drawText(QRectF(8, band_y, max(40.0, w - 16.0), band_h), Qt.AlignLeft | Qt.AlignVCenter, hint)

            # Đang kéo câu sang track phụ đề khác: vẽ bóng xem trước trên track đích
            if self._sub_drag_target_track is not None and dragging and self.duration_ms > 0:
                drag_indices = sorted(i for i in dragging if 0 <= i < len(self.sub_blocks))
                if drag_indices:
                    ranges = [self.sub_blocks[i] for i in drag_indices]
                    blocked = bool(self._target_track_drop_blocked_reason(self._sub_drag_target_track, ranges))
                    ttop, tbot = self._row(self._sub_drag_target_track)
                    ty = int(ttop) + 2
                    th = int(tbot - ttop) - 4
                    accent_col = QColor("#ef4444") if blocked else theme.qcolor("primary")
                    row_tint = QColor(accent_col)
                    row_tint.setAlpha(28)
                    painter.fillRect(0, int(ttop), w, int(tbot - ttop), row_tint)
                    ghost_fill = QColor(accent_col)
                    ghost_fill.setAlpha(90)
                    ghost_pen = QPen(accent_col, 1.5, Qt.DashLine)
                    painter.setFont(self._font_cap)
                    fm_g = painter.fontMetrics()
                    for g_pos, gi in enumerate(drag_indices):
                        gs, ge = self.sub_blocks[gi]
                        gx1 = ((gs - v_start) / v_dur) * float(w)
                        gx2 = ((ge - v_start) / v_dur) * float(w)
                        gw = max(4.0, gx2 - gx1)
                        painter.fillRect(int(gx1), ty, int(gw), th, ghost_fill)
                        painter.setPen(ghost_pen)
                        painter.drawRect(int(gx1), ty, int(gw), th)
                        if g_pos == 0:
                            t_name = getattr(self._sub_drag_target_track, "name", "C?")
                            badge = (
                                "Không thể thả" if blocked
                                else f"Sao chép → {t_name}" if self._alt_held()
                                else f"Di chuyển → {t_name}"
                            )
                            if gw >= 40.0:
                                elided_b = fm_g.elidedText(badge, Qt.ElideRight, int(gw - 8))
                                painter.setPen(self._sub_text_pen)
                                painter.drawText(QRectF(gx1 + 4, ty, gw - 8, th), Qt.AlignLeft | Qt.AlignVCenter, elided_b)

            # Đang đánh dấu tạo khối phụ đề mới (phím 1 -> 3): vẽ mốc đầu và khối xem trước bám theo playhead
            if self._pending_caption_in is not None and v_dur > 0 and cap_h > 4:
                t_in = int(self._pending_caption_in)
                t_cur = int(self.current_pos_ms)
                s_p, e_p = min(t_in, t_cur), max(t_in, t_cur)
                overlaps = (e_p > s_p) and any(not (e_p <= bs or s_p >= be) for bs, be in self.sub_blocks)
                accent = QColor("#ef4444") if overlaps else theme.qcolor("primary")
                px_in = ((t_in - v_start) / v_dur) * float(w)

                if e_p > s_p:
                    gx1 = ((s_p - v_start) / v_dur) * float(w)
                    gx2 = ((e_p - v_start) / v_dur) * float(w)
                    gw = max(4.0, gx2 - gx1)
                    if gx2 >= -4 and gx1 <= w + 4:
                        g_fill = QColor(accent)
                        g_fill.setAlpha(72)
                        painter.fillRect(QRectF(gx1, float(cap_y), gw, float(cap_h)), g_fill)
                        painter.setPen(QPen(accent, 1.5, Qt.DashLine))
                        painter.setBrush(Qt.NoBrush)
                        painter.drawRect(QRectF(gx1 + 0.5, float(cap_y) + 0.5, max(2.0, gw - 1.0), float(cap_h) - 1.0))
                        if gw >= 44.0:
                            dur_lbl = "Chồng khối" if overlaps else f"+{(e_p - s_p) / 1000.0:.2f}s (3)"
                            painter.setFont(self._font_cap)
                            fm_p = painter.fontMetrics()
                            elided_p = fm_p.elidedText(dur_lbl, Qt.ElideRight, int(gw - 8))
                            painter.setPen(accent if overlaps else self._sub_text_pen)
                            painter.drawText(QRectF(gx1 + 4.0, float(cap_y), gw - 8.0, float(cap_h)), Qt.AlignLeft | Qt.AlignVCenter, elided_p)

                if -12.0 <= px_in <= w + 12.0:
                    painter.setPen(QPen(accent, 2.0))
                    painter.drawLine(QPointF(px_in, float(cap_y) - 1.0), QPointF(px_in, float(cap_y + cap_h) + 1.0))
                    # Vạch mờ kéo xuống vùng sóng âm giúp căn chuẩn điểm vào câu thoại
                    guide_col = QColor(accent)
                    guide_col.setAlpha(130)
                    painter.setPen(QPen(guide_col, 1.0, Qt.DashLine))
                    painter.drawLine(QPointF(px_in, float(cap_y + cap_h)), QPointF(px_in, float(h)))
                    if e_p == s_p:
                        tag_rect = QRectF(px_in + 3.0, float(cap_y) + 2.0, 22.0, float(cap_h) - 4.0)
                        painter.setPen(Qt.NoPen)
                        painter.setBrush(accent)
                        painter.drawRoundedRect(tag_rect, 3.0, 3.0)
                        painter.setFont(self._font_cap)
                        painter.setPen(theme.qcolor("on_primary"))
                        painter.drawText(tag_rect, Qt.AlignCenter, "IN")

            # 2. Vùng Highlight: đậm trên C1, phủ nhạt qua mọi track để thấy đoạn video/âm thanh tương ứng
            if self.highlighted_range is not None and self.duration_ms > 0:
                h_start, h_end = self.highlighted_range
                if not (h_end < v_start or h_start > (v_start + v_dur)):
                    hx1 = ((h_start - v_start) / v_dur) * float(w)
                    hx2 = ((h_end - v_start) / v_dur) * float(w)
                    hw = max(4.0, hx2 - hx1)
                    tracks_y = int(self.HEADER_HEIGHT) + 1
                    painter.fillRect(int(hx1), tracks_y, int(hw), h - tracks_y, self._highlight_track_color)
                    painter.fillRect(int(hx1), cap_y, int(hw), cap_h, self._highlight_fill_color)
                    painter.setPen(self._highlight_border_pen)
                    painter.drawRect(int(hx1), cap_y, int(hw), cap_h)

            # 3. Lớp phủ sóng âm đã phát (Played Waveform)
            if self._played_buffer_pixmap and playhead_x > 0:
                clip_w = int(min(float(w), max(0.0, playhead_x)))
                if clip_w > 0:
                    if self._played_buffer_pixmap.size() == self.size():
                        played_dirty = dirty.intersected(QRect(0, 0, clip_w, h))
                        if not played_dirty.isEmpty():
                            painter.drawPixmap(played_dirty, self._played_buffer_pixmap, played_dirty)
                    else:
                        src_w = max(1, int(round((clip_w / max(1, w)) * self._played_buffer_pixmap.width())))
                        painter.drawPixmap(
                            QRect(0, 0, clip_w, h),
                            self._played_buffer_pixmap,
                            QRect(0, 0, src_w, self._played_buffer_pixmap.height()),
                        )

            # Vùng ngôn ngữ: dải màu ở đáy track C1, kèm mã ngôn ngữ nếu đủ rộng
            if self.duration_ms > 0 and self.language_regions_provider is not None:
                cap_top, cap_bottom = self._row(self._active_caption_track())
                d_left = float(dirty.left())
                d_right = float(dirty.right())
                for g1, g2, lang in self._visible_language_regions():
                    rx1 = (g1 - v_start) / v_dur * w
                    rx2 = (g2 - v_start) / v_dur * w
                    if rx2 < d_left or rx1 > d_right:
                        continue
                    band = QRectF(rx1, cap_bottom - 6, max(2.0, rx2 - rx1), 6)
                    painter.fillRect(band, self._region_color)
                    if rx2 - rx1 > 30:
                        painter.setFont(self._font_region)
                        painter.setPen(self._region_text_pen)
                        painter.drawText(QRectF(rx1 + 3, cap_bottom - 17, rx2 - rx1 - 6, 11), Qt.AlignLeft | Qt.AlignVCenter,
                                         "ĐA NGỮ" if lang == "multi" else str(lang).upper())
            # In/Out: vùng khoanh + thẻ cờ I/O tách biệt, không trùng lặp
            self._paint_markers(painter, float(w), v_start, v_dur, h)
            self._paint_in_out(painter, float(w), v_start, v_dur, h)

            if self._marquee_rect is not None:
                painter.fillRect(self._marquee_rect, self._highlight_track_color)
                painter.setPen(QPen(self._selected_pen.color(), 1, Qt.DashLine))
                painter.drawRect(self._marquee_rect)

            # Đường gióng khi hít nam châm (Snap)
            if self._snap_guide_ms is not None and v_dur > 0 and v_start <= self._snap_guide_ms <= (v_start + v_dur):
                sx = ((self._snap_guide_ms - v_start) / v_dur) * float(w)
                snap_col = theme.qcolor("primary")
                painter.setPen(QPen(snap_col, 1.5))
                painter.drawLine(int(round(sx)), int(self.RULER_HEIGHT), int(round(sx)), h)
                painter.setRenderHint(QPainter.Antialiasing, True)
                painter.setBrush(snap_col)
                painter.drawPolygon(QPolygonF([
                    QPointF(sx, self.RULER_HEIGHT - 3),
                    QPointF(sx + 3.5, self.RULER_HEIGHT + 1),
                    QPointF(sx, self.RULER_HEIGHT + 5),
                    QPointF(sx - 3.5, self.RULER_HEIGHT + 1),
                ]))
                painter.setRenderHint(QPainter.Antialiasing, False)

            # 4. Kim Playhead chuẩn NLE: toạ độ float mượt, đầu kim gọn trong thước đo, đường kim chạy xuống hết các track
            if 0 <= px <= w:
                painter.setPen(self._needle_pen)
                painter.drawLine(QPointF(playhead_x, float(self.RULER_HEIGHT) - 4.0), QPointF(playhead_x, float(h)))
                painter.setRenderHint(QPainter.Antialiasing, True)
                painter.setBrush(self._needle_brush)
                painter.setPen(self._needle_outline_pen)
                poly = QPolygonF([
                    QPointF(playhead_x - 5.0, 1.0),
                    QPointF(playhead_x + 5.0, 1.0),
                    QPointF(playhead_x + 5.0, 10.0),
                    QPointF(playhead_x, 16.0),
                    QPointF(playhead_x - 5.0, 10.0),
                ])
                painter.drawPolygon(poly)

            # Vạch chia chữ xem trước (playhead ảo) vẽ gọn trong lòng khối caption sau kim chính để luôn nhìn thấy trên khối hẹp
            if cut_divider_draw is not None:
                div_x, div_bw = cut_divider_draw
                y_top = float(cap_y) + 2.0
                y_bot = float(cap_y + cap_h) - 2.0
                painter.setRenderHint(QPainter.Antialiasing, True)
                painter.setPen(self._cut_preview_pen)
                painter.drawLine(QPointF(div_x, y_top), QPointF(div_x, y_bot))
                if div_bw < 48.0:
                    painter.setPen(self._cut_preview_cap_pen)
                    painter.drawLine(QPointF(div_x - 2.5, y_top), QPointF(div_x + 2.5, y_top))
                    painter.drawLine(QPointF(div_x - 2.5, y_bot), QPointF(div_x + 2.5, y_bot))
                painter.setRenderHint(QPainter.Antialiasing, False)

            if self._edit_locked:
                badge_text = self._edit_lock_reason or "Đang xử lý AI — tạm khoá chỉnh sửa"
                fm = painter.fontMetrics()
                bw = fm.horizontalAdvance(badge_text) + 18
                bh = 20
                bx = max(8, w - bw - 10)
                by = int(self.HEADER_HEIGHT) + 6
                painter.setPen(Qt.NoPen)
                painter.setBrush(theme.qcolor("warning_container"))
                painter.drawRoundedRect(QRectF(bx, by, bw, bh), 10, 10)
                painter.setPen(theme.qcolor("warning"))
                painter.drawText(QRectF(bx, by, bw, bh), Qt.AlignCenter, badge_text)

        finally:
            painter.end()


    def _paint_in_out(self, painter: QPainter, w: float, v_start: float, v_dur: float, h: int):
        if v_dur <= 0 or (self.mark_in is None and self.mark_out is None):
            return
        if self.has_in_out():
            ix = (self.mark_in - v_start) / v_dur * w
            ox = (self.mark_out - v_start) / v_dur * w
            if ox >= 0 and ix <= w:
                rx1 = max(0.0, ix)
                rx2 = min(w, ox)
                rw = max(1.0, rx2 - rx1)
                painter.fillRect(QRectF(rx1, 0.0, rw, self.RULER_HEIGHT), self._inout_fill)
                painter.fillRect(QRectF(rx1, self.RULER_HEIGHT - 2.0, rw, 2.0), self._out_color)
                tracks_y = float(int(self.HEADER_HEIGHT) + 1)
                painter.fillRect(QRectF(rx1, tracks_y, rw, max(0.0, float(h) - tracks_y)), self._inout_track_fill)

        painter.setFont(self._font_inout)
        for kind, mark, color, pen, label in (
            ("in", self.mark_in, self._in_color, self._in_pen, "I"),
            ("out", self.mark_out, self._out_color, self._out_pen, "O"),
        ):
            if mark is None:
                continue
            mx = (mark - v_start) / v_dur * w
            active = (self._inout_drag == kind) or (self._hovered_inout == kind)
            if 0.0 <= mx <= w:
                painter.setPen(QPen(color, 1.8) if active else pen)
                painter.drawLine(int(round(mx)), int(self.RULER_HEIGHT), int(round(mx)), h)
                painter.fillRect(QRectF(mx - 1.0, 0.0, 2.0, self.RULER_HEIGHT), color)
            rect = self._inout_handle_rect(kind, w, v_start, v_dur)
            if rect is not None:
                painter.save()
                painter.setPen(QPen(theme.qcolor("text"), 1.2) if active else Qt.NoPen)
                painter.setBrush(color)
                painter.drawRoundedRect(rect, 3.0, 3.0)
                painter.setPen(self._inout_text_pen)
                painter.drawText(rect, Qt.AlignCenter, label)
                painter.restore()


class TimelineTrackHeader(QWidget):
    """
    Cột tên track bên trái canvas:
    - Nút pill tên track ([C1], [V1], [A1]...): bấm để bật/tắt Target (điều khiển Ctrl+1/3 và Q/E như Premiere).
    - Nút bật/tắt nhanh: Mute (A*), Ẩn/Hiện (V*, C*) và Khoá track.
    - Menu chuột phải: thêm/đổi tên/xoá track.
    """
    WIDTH = 119

    def __init__(self, canvas: VisualTimelineCanvas, parent=None):
        super().__init__(parent)
        self.canvas = canvas
        self.setFixedWidth(self.WIDTH)
        self.setMouseTracking(True)
        self._btn_rects: list[tuple[QRectF, str, Track]] = []
        self._sync_height()
        canvas.tracks_changed.connect(self._sync_height)
        canvas.track_state_changed.connect(self.update)
        theme.theme_changed.connect(lambda _mode: self.update())

    def _sync_height(self):
        self.setFixedHeight(self.canvas.height())
        self.update()

    def _hit_button(self, pos) -> tuple[str, Track] | None:
        for rect, action, track in self._btn_rects:
            if rect.contains(pos):
                return action, track
        return None

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            hit = self._hit_button(event.position())
            if hit is not None:
                action, track = hit
                self.canvas.setFocus(Qt.MouseFocusReason)
                self.canvas.edit_begin.emit()
                if action == "target":
                    self.canvas.toggle_track_targeted(track)
                elif action == "enable":
                    self.canvas.toggle_track_enabled(track)
                elif action == "lock":
                    self.canvas.toggle_track_locked(track)
                elif action == "marker_target":
                    self.canvas.toggle_markers_targeted()
                elif action == "marker_enable":
                    self.canvas.toggle_markers_enabled()
                elif action == "marker_lock":
                    self.canvas.toggle_markers_lane_locked()
                self.update()
                event.accept()
                return
            tr = self.canvas.track_at(event.position().y())
            if tr is not None and tr.kind == "caption":
                self.canvas.setFocus(Qt.MouseFocusReason)
                self.canvas.focus_caption_track(tr)
                self.update()
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        hit = self._hit_button(event.position())
        if hit is not None:
            action, track = hit
            self.setCursor(Qt.PointingHandCursor)
            if action == "target":
                state = "ĐANG BẬT" if getattr(track, "targeted", True) else "ĐANG TẮT"
                self.setToolTip(f"Target {track.name} ({state}) — Bật để nhảy Ctrl+1/3 & trim Q/E")
            elif action == "enable":
                if track.kind == "audio":
                    self.setToolTip(f"{'Bật tiếng' if track.muted else 'Tắt tiếng'} track {track.name}")
                else:
                    self.setToolTip(f"{'Hiện' if track.hidden else 'Ẩn'} track {track.name}")
            elif action == "lock":
                self.setToolTip(f"{'Mở khoá' if track.locked else 'Khoá'} track {track.name}")
            elif action == "marker_target":
                state = "ĐANG BẬT" if getattr(self.canvas.sequence, "markers_targeted", True) else "ĐANG TẮT"
                self.setToolTip(f"Target Marker ({state}) — Bật để nhảy Ctrl+1/3, thêm (M) & nhảy marker (Shift+M)")
            elif action == "marker_enable":
                mk_en = bool(getattr(self.canvas.sequence, "markers_enabled", True))
                self.setToolTip("Tắt dải Marker" if mk_en else "Bật dải Marker")
            elif action == "marker_lock":
                mk_lk = bool(getattr(self.canvas.sequence, "markers_locked", False))
                self.setToolTip("Mở khoá dải Marker" if mk_lk else "Khoá dải Marker")
        else:
            self.unsetCursor()
            self.setToolTip("")
        super().mouseMoveEvent(event)

    def contextMenuEvent(self, event):
        from PySide6.QtWidgets import QMenu
        from src.ui.icons import get_icon
        self.canvas.setFocus(Qt.MouseFocusReason)
        self.canvas.edit_begin.emit()
        y = event.pos().y()
        if 0 <= y <= VisualTimelineCanvas.RULER_HEIGHT:
            menu = QMenu(self)
            io_synced = bool(getattr(self.canvas.sequence, "in_out_synced", True))
            act_io_sync = menu.addAction(
                get_icon("link", "primary" if io_synced else "text_secondary"),
                "Đồng bộ In/Out theo clip (Sync)",
                self.canvas.toggle_in_out_synced,
            )
            act_io_sync.setCheckable(True)
            act_io_sync.setChecked(io_synced)
            menu.setActiveAction(None)
            menu.exec(event.globalPos())
            return
        if VisualTimelineCanvas.RULER_HEIGHT < y <= VisualTimelineCanvas.HEADER_HEIGHT:
            menu = QMenu(self)
            enabled = bool(getattr(self.canvas.sequence, "markers_enabled", True))
            locked = bool(getattr(self.canvas.sequence, "markers_locked", False))
            synced = bool(getattr(self.canvas.sequence, "markers_synced", True))
            menu.addAction(
                get_icon("eye" if enabled else "eye_off", "text_secondary" if enabled else "text_muted"),
                "Tắt dải Marker" if enabled else "Bật dải Marker",
                self.canvas.toggle_markers_enabled,
            )
            menu.addAction(
                get_icon("unlock" if locked else "lock", "warning" if locked else "text_secondary"),
                "Mở khoá dải Marker" if locked else "Khoá dải Marker",
                self.canvas.toggle_markers_lane_locked,
            )
            act_sync = menu.addAction(
                get_icon("link", "primary" if synced else "text_secondary"),
                "Đồng bộ Marker theo clip (Sync)",
                self.canvas.toggle_markers_synced,
            )
            act_sync.setCheckable(True)
            act_sync.setChecked(synced)
            menu.setActiveAction(None)
            menu.exec(event.globalPos())
            return
        track = self.canvas.track_at(y)
        menu = QMenu(self)
        for kind in ("video", "audio", "caption"):
            menu.addAction(f"Thêm track {TRACK_LABEL[kind]}", lambda k=kind: self.canvas.add_track(k))
        if track is not None:
            menu.addSeparator()
            from src.ui.icons import get_icon
            menu.addAction(
                get_icon("unlock" if track.locked else "lock", "warning" if track.locked else "text_secondary"),
                ("Mở khoá" if track.locked else "Khoá") + f" track {track.name}",
                lambda tr=track: self.canvas.toggle_track_locked(tr),
            )
            if track.kind == "audio":
                menu.addAction(("Bật tiếng" if track.muted else "Tắt tiếng") + f" track {track.name}",
                               lambda: self.canvas.toggle_track_enabled(track))
            elif track.kind in ("video", "caption"):
                menu.addAction(("Hiện" if track.hidden else "Ẩn") + f" track {track.name}",
                               lambda: self.canvas.toggle_track_enabled(track))
            act_rename = menu.addAction(f"Đổi tên track {track.name}…")
            act_remove = menu.addAction(f"Xoá track {track.name}")
            # Track chính giữ kịch bản/media đang nạp, track còn clip thì xoá sẽ mất clip: chặn cả hai
            act_remove.setEnabled(self.canvas.sequence.can_remove(track))
            if not act_remove.isEnabled():
                act_remove.setText(f"Xoá track {track.name} (track chính hoặc còn clip)")
            act_remove.triggered.connect(lambda: self.canvas.remove_track(track))

            act_rename.triggered.connect(lambda: self._rename_inline(track))
        menu.setActiveAction(None)
        menu.exec(event.globalPos())

    def _rename_inline(self, track):
        """Sửa tên track ngay trên cột tên (Enter lưu, Esc huỷ) thay cho hộp nhập tên."""
        from PySide6.QtWidgets import QLineEdit
        top, bottom = self.canvas._row(track)

        class _Edit(QLineEdit):
            def keyPressEvent(self, e):
                if e.key() == Qt.Key_Escape:
                    self.setText(track.name)
                    self.clearFocus()
                    return
                super().keyPressEvent(e)

        edit = _Edit(track.name, self)
        edit.setGeometry(2, int(top) + 1, self.width() - 4, min(22, int(bottom - top) - 2))
        edit.selectAll()
        done = []

        def _commit():
            if done:
                return
            done.append(True)
            self.canvas.rename_track(track, edit.text())
            edit.deleteLater()
            self.update()
        edit.editingFinished.connect(_commit)
        edit.show()
        edit.setFocus()

    def paintEvent(self, event):
        p = QPainter(self)
        try:
            w, h = self.width(), self.height()
            p.fillRect(0, 0, w, h, theme.qcolor("surface_low"))
            p.setPen(QPen(theme.qcolor("outline_variant"), 1))
            p.drawLine(0, int(VisualTimelineCanvas.RULER_HEIGHT), w, int(VisualTimelineCanvas.RULER_HEIGHT))
            p.drawLine(0, int(VisualTimelineCanvas.HEADER_HEIGHT), w, int(VisualTimelineCanvas.HEADER_HEIGHT))
            p.drawLine(w - 1, 0, w - 1, h)

            mk_enabled = bool(getattr(self.canvas.sequence, "markers_enabled", True))
            mk_targeted = bool(getattr(self.canvas.sequence, "markers_targeted", True))
            mk_locked = bool(getattr(self.canvas.sequence, "markers_locked", False))
            from src.ui.icons import get_icon
            if getattr(self.canvas.sequence, "in_out_synced", True):
                get_icon("link", "primary", 10).paint(p, int(w - 15), 6, 10, 10)
            self._btn_rects = []
            # Nút Target pill [M] bên trái dải Marker (thẳng hàng với [C1] / [V1] / [A1])
            mk_pill_rect = QRectF(5.0, VisualTimelineCanvas.RULER_HEIGHT + 2.0, 34.0, VisualTimelineCanvas.MARKER_LANE_HEIGHT - 2.0)
            self._btn_rects.append((mk_pill_rect, "marker_target", None))
            if mk_targeted:
                p.setBrush(theme.qcolor("primary"))
                p.setPen(Qt.NoPen)
            else:
                p.setBrush(theme.qcolor("surface_high"))
                p.setPen(QPen(theme.qcolor("outline_variant"), 1))
            p.drawRoundedRect(mk_pill_rect, 3.0, 3.0)
            p.setBrush(Qt.NoBrush)

            font = p.font()
            font.setPixelSize(9)
            font.setBold(True)
            font.setStrikeOut(not mk_enabled)
            p.setFont(font)
            p.setPen(QColor("#ffffff") if mk_targeted else theme.qcolor("text_muted"))
            p.drawText(mk_pill_rect, Qt.AlignCenter, "M")

            font.setBold(False)
            p.setFont(font)
            p.setPen(theme.qcolor("text_muted") if mk_enabled else theme.qcolor("text_disabled"))
            p.drawText(
                QRectF(43.0, VisualTimelineCanvas.RULER_HEIGHT + 1, max(0.0, w - 86.0), VisualTimelineCanvas.MARKER_LANE_HEIGHT),
                Qt.AlignLeft | Qt.AlignVCenter,
                "Marker",
            )
            font.setStrikeOut(False)
            mk_y = VisualTimelineCanvas.RULER_HEIGHT + 2.0
            mk_lock_rect = QRectF(w - 22.0, mk_y, 16.0, 14.0)
            mk_en_rect = QRectF(w - 41.0, mk_y, 16.0, 14.0)
            self._btn_rects.append((mk_en_rect, "marker_enable", None))
            self._btn_rects.append((mk_lock_rect, "marker_lock", None))
            get_icon(
                "eye" if mk_enabled else "eye_off",
                "text_secondary" if mk_enabled else "danger",
                11,
            ).paint(p, int(mk_en_rect.x() + 2), int(mk_en_rect.y() + 1), 11, 11)
            get_icon(
                "lock" if mk_locked else "unlock",
                "warning" if mk_locked else "text_muted",
                11,
            ).paint(p, int(mk_lock_rect.x() + 2), int(mk_lock_rect.y() + 1), 11, 11)
            active_cap = self.canvas._active_caption_track()
            for track, top, bottom in self.canvas._rows:
                if track.kind == "caption" and track is active_cap and len(self.canvas.sequence.caption_tracks()) > 1:
                    p.fillRect(QRectF(0.0, top, w - 1.0, bottom - top), theme.qcolor("primary", 24))
                    p.fillRect(QRectF(0.0, top, 3.0, bottom - top), theme.qcolor("primary"))
                p.setPen(QPen(theme.qcolor("outline_variant"), 1))
                p.drawLine(0, int(bottom), w, int(bottom))
                row_h = bottom - top
                two_lines = row_h >= 34

                # Nút Target pill [C1] / [V1] / [A1] bên trái
                targeted = bool(getattr(track, "targeted", True))
                pill_h = 18.0
                pill_w = 34.0
                pill_y = top + (3.0 if two_lines else max(2.0, (row_h - pill_h) / 2.0))
                pill_rect = QRectF(5.0, pill_y, pill_w, pill_h)
                self._btn_rects.append((pill_rect, "target", track))

                if targeted:
                    p.setBrush(theme.qcolor("primary"))
                    p.setPen(Qt.NoPen)
                else:
                    p.setBrush(theme.qcolor("surface_high"))
                    p.setPen(QPen(theme.qcolor("outline_variant"), 1))
                p.drawRoundedRect(pill_rect, 3.0, 3.0)
                p.setBrush(Qt.NoBrush)

                font.setPixelSize(10)
                font.setBold(True)
                p.setFont(font)
                p.setPen(QColor("#ffffff") if targeted else theme.qcolor("text_muted"))
                p.drawText(pill_rect, Qt.AlignCenter, p.fontMetrics().elidedText(track.name, Qt.ElideRight, int(pill_w - 4)))

                # Hai nút icon nhỏ bên phải: Enable/Mute/Hide + Lock
                btn_sz = 16.0
                btn_y = top + (4.0 if two_lines else max(2.0, (row_h - btn_sz) / 2.0))
                lock_rect = QRectF(w - 22.0, btn_y, btn_sz, btn_sz)
                enable_rect = QRectF(w - 41.0, btn_y, btn_sz, btn_sz)
                self._btn_rects.append((enable_rect, "enable", track))
                self._btn_rects.append((lock_rect, "lock", track))

                is_off = track.muted if track.kind == "audio" else track.hidden
                en_icon = ("volume_x" if is_off else "volume_2") if track.kind == "audio" else ("eye_off" if is_off else "eye")
                en_color = "warning" if is_off else "text_secondary"
                get_icon(en_icon, en_color, 12).paint(p, int(enable_rect.x() + 2), int(enable_rect.y() + 2), 12, 12)

                lk_icon = "lock" if track.locked else "unlock"
                lk_color = "warning" if track.locked else "text_muted"
                get_icon(lk_icon, lk_color, 12).paint(p, int(lock_rect.x() + 2), int(lock_rect.y() + 2), 12, 12)

                if two_lines:
                    font.setPixelSize(9)
                    font.setBold(False)
                    p.setFont(font)
                    p.setPen(theme.qcolor("text_muted"))
                    base_state = "Tắt tiếng" if track.muted else "Đã ẩn" if track.hidden else TRACK_LABEL[track.kind]
                    if track.kind == "caption" and not track.hidden:
                        cap_lang = (getattr(track, "caption_language", "") or "").strip().upper()
                        if cap_lang:
                            base_state = f"{base_state} · {cap_lang}"
                    label = f"{base_state} · Khoá" if track.locked else base_state
                    p.drawText(QRectF(6, top + 23, w - 12, 12), Qt.AlignLeft | Qt.AlignVCenter, label)
        finally:
            p.end()
