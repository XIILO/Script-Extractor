# -*- coding: utf-8 -*-
import os
import time
import weakref
from PySide6.QtWidgets import (
    QApplication, QFrame, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QSlider,
    QSizePolicy
)
from PySide6.QtCore import Qt, Signal, QTimer, QObject, QRunnable, QThreadPool
from PySide6.QtGui import QKeySequence, QShortcut
from src.ui.icons import get_icon
from src.ui.input_focus import is_typing_in_text_input
from src.audio import media_io
from src.audio.audio_engine import AudioEngine
from src.ui.components.visual_timeline import VisualTimelineCanvas, TimelineTrackHeader
from src.ui.refresh_rate import (
    nyquist_interval_ms,
    frame_interval_ms,
    emit_period_sec,
    configure_precise_timer,
    bind_screen_refresh_listener,
)


# Màu phân loại clip trên timeline: là DỮ LIỆU (phân biệt clip), không phải màu theme nên không đổi theo Sáng/Tối
CLIP_PALETTE_HEX = ("#007aff", "#ff9500", "#af52de", "#34c759", "#ff2d55", "#5856d6", "#00c7be", "#ffcc00")


class _PlaybackWorkerSignals(QObject):
    peaks_progress = Signal(int, str, object, float)
    peaks_ready = Signal(int, dict, object)
    mixdown_ready = Signal(int, str, dict, int, bool)


class _PeaksWorker(QRunnable):
    def __init__(
        self,
        gen: int,
        jobs: list[tuple[str, int]],
        signals: _PlaybackWorkerSignals,
        is_job_cancelled=None,
        is_paused=None,
    ):
        super().__init__()
        self.gen = gen
        self.jobs = jobs
        self.signals = signals
        self._is_job_cancelled = is_job_cancelled
        self._is_paused = is_paused

    def _cancelled(self, path: str) -> bool:
        try:
            return bool(self._is_job_cancelled and self._is_job_cancelled(path))
        except Exception:
            return False

    def _paused(self) -> bool:
        try:
            return bool(self._is_paused and self._is_paused())
        except Exception:
            return False

    def run(self):
        peaks_map: dict = {}
        total_jobs = max(1, len(self.jobs))
        try:
            for idx, (p, n) in enumerate(self.jobs):
                if self._cancelled(p):
                    continue

                def _on_prog(partial_arr, ratio: float, _path: str = p, _idx: int = idx):
                    if self._cancelled(_path):
                        return
                    overall = min(1.0, (_idx + float(ratio)) / total_jobs)
                    try:
                        self.signals.peaks_progress.emit(self.gen, _path, partial_arr, overall)
                    except RuntimeError:
                        pass

                arr = media_io.extract_waveform_peaks_progressive(
                    p,
                    num_peaks=n,
                    on_progress=_on_prog,
                    is_cancelled=lambda _path=p: self._cancelled(_path),
                    is_paused=self._paused,
                )
                if arr is None or self._cancelled(p):
                    continue
                peaks_map[p] = arr
        finally:
            try:
                self.signals.peaks_ready.emit(self.gen, peaks_map, self.jobs)
            except RuntimeError:
                pass


class _MixdownWorker(QRunnable):
    def __init__(
        self,
        gen: int,
        meta: list[dict],
        seek_pos: int,
        was_playing: bool,
        signals: _PlaybackWorkerSignals,
        is_stale=None,
    ):
        super().__init__()
        self.gen = gen
        self.meta = meta
        self.seek_pos = seek_pos
        self.was_playing = was_playing
        self.signals = signals
        self._is_stale = is_stale

    def _stale(self) -> bool:
        try:
            return bool(self._is_stale and self._is_stale())
        except Exception:
            return False

    def run(self):
        if self._stale():
            return
        wav = media_io.render_timeline_clips_to_wav(self.meta)
        if self._stale():
            media_io.safe_remove(wav)
            return
        try:
            self.signals.mixdown_ready.emit(self.gen, wav, {}, self.seek_pos, self.was_playing)
        except RuntimeError:
            media_io.safe_remove(wav)


class AudioStationBar(QFrame):
    """
    Component Trạm âm thanh Studio DAW:
    - Quản lý timeline sóng âm và điều khiển phát Media.
    - Khóa cứng Single Master Preview: Trộn âm thanh nền không làm đứt quãng video surface.
    """
    playback_position_changed = Signal(int)
    playback_state_changed = Signal(bool)
    seek_requested = Signal(int)
    block_hovered = Signal(int)
    block_unhovered = Signal()
    block_selected = Signal(int)
    merge_started = Signal()
    merge_failed = Signal()
    audio_loaded = Signal(str, int)
    subtitles_batch_changed = Signal(list)
    clips_moved = Signal(object, int, object, str)  # ([(clip, start cũ)], độ dời ms, câu C1 dời cùng, "entered"/"left" A1)
    link_requested = Signal(object, object, bool)   # (clip A1, câu C1 đang chọn, liên kết?)
    clips_added = Signal(object)              # clip vừa thả từ Media Pool lên timeline
    selection_deleted = Signal(object, object)  # (clip đã gỡ, chỉ số câu C1 đã chọn)
    clip_speed_changed = Signal(object, float, int)  # (clip, tốc độ cũ, end_ms cũ)
    blocks_lock_changed = Signal(list, bool)  # (danh sách chỉ số câu, locked)
    blocks_disabled_changed = Signal(list, bool)  # (danh sách chỉ số câu, disabled)
    files_dropped_to_pool = Signal(list)          # Tự nạp file kéo từ ngoài vào Media Pool
    caption_dropped = Signal(list, object)        # (danh sách đường dẫn .srt/.vtt, track đích hoặc None)
    caption_track_focused = Signal(object)        # Track phụ đề vừa được bấm focus

    def __init__(self, parent=None):
        super().__init__(parent)
        self.audio_engine = AudioEngine()
        self.current_media_path = ""
        self._last_mixdown_wav = ""
        self.is_playing = False
        self._transport_active = False
        self._last_raw_pos = -1
        self._last_sync_perf_time = 0.0
        self._smooth_pos_ms = 0.0
        self._last_frame_perf = 0.0
        self._last_scrub_seek_perf = 0.0
        self._resume_after_scrub = False
        self._clock_locked = False
        self._play_anchor_ms = 0
        self._shuttle_rate: float = 1.0
        self._play_around_return_ms: int | None = None
        self._play_around_end_ms: int | None = None
        self._play_in_out_range: tuple[int, int] | None = None
        self.loop_enabled: bool = False
        self._playback_gen = 0
        self._wave_gen = 0
        self._wave_pause_until: float = 0.0
        self._last_video_sync_perf = 0.0
        self._bg_pool = QThreadPool(self)
        self._bg_pool.setMaxThreadCount(3)
        self._bg_signals = _PlaybackWorkerSignals(self)
        self._bg_signals.peaks_progress.connect(self._on_peaks_progress)
        self._bg_signals.peaks_ready.connect(self._on_peaks_ready)
        self._bg_signals.mixdown_ready.connect(self._on_mixdown_ready)
        self._complete_peaks: set[str] = set()
        self._inflight_peaks: set[tuple[str, int]] = set()
        self._active_media_keys: set[str] = set()

        app_inst = QApplication.instance()
        if app_inst is not None:
            self_ref = weakref.ref(self)

            def _shutdown_pool_before_quit():
                obj = self_ref()
                if obj is not None:
                    try:
                        obj._playback_gen += 1
                        obj._wave_gen += 1
                        obj._active_media_keys.clear()
                        obj._bg_pool.clear()
                        obj._bg_pool.waitForDone(500)
                    except RuntimeError:
                        pass

            self._quit_slot = _shutdown_pool_before_quit
            app_inst.aboutToQuit.connect(self._quit_slot)

        self.setObjectName("audioStationFrame")
        self.setStyleSheet("""
            QFrame#audioStationFrame {
                background-color: transparent;
                border: none;
                border-radius: 0px;
            }
            QFrame#toolboxContainer {
                background-color: #FFFFFF;
                border: none;
                border-radius: 0px;
            }
            QFrame#waveContainer {
                background-color: #FFFFFF;
                border: none;
                border-radius: 0px;
            }
        """)
        # Nhịp kim bám tần số quét màn hình (>=120Hz -> 2-4ms Nyquist, tránh ngưỡng >=8ms bị Windows gộp nhịp):
        # mỗi khung màn hình luôn có vị trí kim mới, không còn khung "đứng yên" xen kẽ gây cảm giác giật.
        self._emit_min_interval_sec = emit_period_sec(self)
        self.sync_timer = QTimer(self)
        configure_precise_timer(self.sync_timer, nyquist_interval_ms(self))
        self.sync_timer.timeout.connect(self._sync_audio_loop)
        self._last_emitted_pos: int = -1
        self._last_emit_perf = 0.0
        # Đồng hồ kim kiểu PLL (khi QMediaPlayer là nguồn giờ): hệ số tốc độ tích phân + tỉ lệ theo sai số
        self._clock_rate_i = 0.0
        self._clock_have_sample = False

        # Tăng mỗi khi người dùng tự điều khiển phát/seek: mixdown nền xong sẽ không kéo playhead về chỗ cũ
        self._transport_epoch = 0
        self._rebuild_epoch = 0

        # Timer tua ngược cho phím J (Shuttle Left -1x/-2x/-4x chuẩn Premiere) ở tần số quét màn hình >=120fps
        self._reverse_shuttle_timer = QTimer(self)
        configure_precise_timer(self._reverse_shuttle_timer, frame_interval_ms(self))
        self._reverse_shuttle_timer.timeout.connect(self._tick_reverse_shuttle)

        self._build_ui()
        self.hide()

    def _build_ui(self):
        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(6)

        # 1. TOOLBOX CARD (Điều khiển Media: Phẳng, Không padding)
        self.toolbox_card = QFrame(self)
        self.toolbox_card.setObjectName("toolboxContainer")
        self.toolbox_card.setFixedHeight(36)
        self.toolbox_card.setMinimumWidth(460)
        self.toolbox_card.setSizePolicy(QSizePolicy.MinimumExpanding, QSizePolicy.Fixed)

        ctrl_bar = QHBoxLayout(self.toolbox_card)
        ctrl_bar.setContentsMargins(4, 0, 0, 0)
        ctrl_bar.setSpacing(6)
        ctrl_bar.setAlignment(Qt.AlignVCenter)

        self.btn_play = QPushButton()
        self.btn_play.setIcon(get_icon("play", "#ffffff", 14))
        self.btn_play.setObjectName("primaryButton")
        self.btn_play.setFixedSize(28, 28)
        self.btn_play.setToolTip("Phát / Tạm dừng (Space)")
        self.btn_play.clicked.connect(self.toggle_play)

        self.btn_loop = QPushButton()
        self.btn_loop.setCheckable(True)
        self.btn_loop.setIcon(get_icon("repeat", "#48484a", 14))
        self.btn_loop.setFixedSize(28, 28)
        self.btn_loop.setToolTip("Phát lặp lại (Loop Playback)")
        self.btn_loop.clicked.connect(self.toggle_loop)

        self.lbl_time = QLabel("00:00 / 00:00")
        self.lbl_time.setObjectName("audioTimeBadge")
        self.lbl_time.setAlignment(Qt.AlignCenter)
        self.lbl_time.setFixedWidth(138)

        self.btn_zoom_out = QPushButton()
        self.btn_zoom_out.setIcon(get_icon("zoom_out", "#48484a", 14))
        self.btn_zoom_out.setFixedSize(28, 28)
        self.btn_zoom_out.setToolTip("Thu nhỏ dòng thời gian (Ctrl+-)")
        self.btn_zoom_out.clicked.connect(lambda: self.timeline_canvas.zoom_out())

        self.btn_zoom_in = QPushButton()
        self.btn_zoom_in.setIcon(get_icon("zoom_in", "#48484a", 14))
        self.btn_zoom_in.setFixedSize(28, 28)
        self.btn_zoom_in.setToolTip("Phóng to dòng thời gian (Ctrl+=)")
        self.btn_zoom_in.clicked.connect(lambda: self.timeline_canvas.zoom_in())

        self.btn_volume = QPushButton()
        self.btn_volume.setIcon(get_icon("volume_2", "#48484a", 14))
        self.btn_volume.setFixedSize(28, 28)
        self.btn_volume.setToolTip("Bật / Tắt tiếng (Alt+M)")
        self.btn_volume.clicked.connect(self._toggle_mute)

        self.slider_volume = QSlider(Qt.Horizontal)
        self.slider_volume.setObjectName("audioVolumeSlider")
        self.slider_volume.setRange(0, 100)
        self.slider_volume.setValue(100)
        self.slider_volume.setFixedWidth(75)
        self.slider_volume.setToolTip("Âm lượng: 100%")
        self.slider_volume.valueChanged.connect(self._on_volume_slider_changed)

        ctrl_bar.addWidget(self.btn_play)
        ctrl_bar.addWidget(self.btn_loop)
        ctrl_bar.addWidget(self.lbl_time)
        ctrl_bar.addSpacing(6)
        ctrl_bar.addWidget(self.btn_volume)
        ctrl_bar.addWidget(self.slider_volume)
        ctrl_bar.addSpacing(6)
        self.btn_zoom_fit = QPushButton()
        self.btn_zoom_fit.setIcon(get_icon("zoom_fit", "#48484a", 14))
        self.btn_zoom_fit.setFixedSize(28, 28)
        self.btn_zoom_fit.setToolTip("Vừa khung toàn bộ timeline / phóng 200% quanh playhead (Z)")
        self.btn_zoom_fit.clicked.connect(lambda: self.timeline_canvas.toggle_fit_zoom())

        ctrl_bar.addWidget(self.btn_zoom_out)
        ctrl_bar.addWidget(self.btn_zoom_in)
        ctrl_bar.addSpacing(4)
        self.btn_fullscreen = QPushButton()
        self.btn_fullscreen.setIcon(get_icon("fullscreen", "#48484a", 14))
        self.btn_fullscreen.setFixedSize(28, 28)
        self.btn_fullscreen.setToolTip("Toàn màn hình khung xem (F / F11)")
        ctrl_bar.addWidget(self.btn_fullscreen)
        ctrl_bar.addStretch(1)

        self.lbl_wave_status = QLabel("", self.toolbox_card)
        self.lbl_wave_status.setObjectName("waveformProgressLabel")
        self.lbl_wave_status.setStyleSheet(
            "QLabel#waveformProgressLabel { color: @{text_muted}; font-size: 11px; padding-right: 8px; }"
        )
        self.lbl_wave_status.hide()
        ctrl_bar.addWidget(self.lbl_wave_status)

        root_layout.addWidget(self.toolbox_card)
        # Tốc độ clip (Ctrl+F) mở thành thẻ ngay trên timeline thay cho hộp nhập số
        from src.ui.components.inline_card import InlineCard
        self.inline_card = InlineCard(self)
        root_layout.addWidget(self.inline_card)

        # 2. WAVE CARD (Thanh công cụ dọc kiểu Premiere ở đầu track + Track Header + Timeline Canvas)
        self.wave_card = QFrame(self)
        self.wave_card.setObjectName("waveContainer")
        wave_layout = QHBoxLayout(self.wave_card)
        wave_layout.setContentsMargins(0, 0, 0, 0)
        wave_layout.setSpacing(0)

        # Thanh 5 công cụ xếp dọc top-down ngay đầu các media track (căn thẳng hàng trục tâm với nút Play 28x28)
        self.tool_dock = QFrame(self.wave_card)
        self.tool_dock.setObjectName("timelineToolDock")
        self.tool_dock.setFixedWidth(37)
        self.tool_dock.setStyleSheet(
            "QFrame#timelineToolDock { background: @{surface_low}; border-right: 1px solid @{outline_variant}; }"
        )
        dock_lay = QVBoxLayout(self.tool_dock)
        dock_lay.setContentsMargins(4, 4, 4, 4)
        dock_lay.setSpacing(4)
        dock_lay.setAlignment(Qt.AlignTop | Qt.AlignHCenter)

        self._tool_buttons = {}
        for tool, icon, tip in (("select", "tool_select", "Công cụ chọn (V)"),
                                ("track_fwd", "tool_track_forward", "Chọn theo track về sau (A). Giữ Shift: chỉ một track"),
                                ("track_bwd", "tool_track_backward", "Chọn theo track về trước (Shift+A). Giữ Shift: chỉ một track")):
            btn = QPushButton(self.tool_dock)
            btn.setProperty("tool_icon", icon)
            btn.setCheckable(True)
            btn.setFixedSize(28, 28)
            btn.setToolTip(tip)
            btn.clicked.connect(lambda _=False, t=tool: self.timeline_canvas.set_tool(t))
            dock_lay.addWidget(btn)
            self._tool_buttons[tool] = btn
        self._on_tool_changed("select")

        self.btn_snap = QPushButton(self.tool_dock)
        self.btn_snap.setCheckable(True)
        self.btn_snap.setChecked(True)
        self.btn_snap.setFixedSize(28, 28)
        self.btn_snap.setIcon(get_icon("magnet", "primary", 14))
        self.btn_snap.setToolTip("Bật/tắt hít nam châm (S)")
        self.btn_snap.clicked.connect(lambda checked: self.timeline_canvas.set_snap_enabled(checked, notify=True))
        dock_lay.addWidget(self.btn_snap)

        self.btn_zoom_fit.setParent(self.tool_dock)
        self.btn_zoom_fit.setFixedSize(28, 28)
        dock_lay.addWidget(self.btn_zoom_fit)
        dock_lay.addStretch(1)

        wave_layout.addWidget(self.tool_dock, 0)

        self.timeline_canvas = VisualTimelineCanvas(self.wave_card)
        wave_layout.addWidget(TimelineTrackHeader(self.timeline_canvas, self.wave_card), 0, Qt.AlignTop)
        self.timeline_canvas.setObjectName("timelineCanvasWidget")
        self.timeline_canvas.position_changed.connect(self._on_timeline_seek)
        self.timeline_canvas.block_hovered.connect(self.block_hovered.emit)
        self.timeline_canvas.block_unhovered.connect(self.block_unhovered.emit)
        self.timeline_canvas.block_selected.connect(self.block_selected.emit)
        self.timeline_canvas.subtitles_batch_changed.connect(self.subtitles_batch_changed.emit)
        self.timeline_canvas.clips_moved.connect(self._on_clips_moved)
        self.timeline_canvas.selection_deleted.connect(self._on_selection_deleted)
        self.timeline_canvas.link_requested.connect(self.link_requested.emit)
        self.timeline_canvas.tool_changed.connect(self._on_tool_changed)
        self.timeline_canvas.snap_toggled.connect(self._on_snap_toggled)
        self.timeline_canvas.blocks_lock_changed.connect(self.blocks_lock_changed.emit)
        self.timeline_canvas.blocks_disabled_changed.connect(self.blocks_disabled_changed.emit)
        self.timeline_canvas.speed_editor = self._show_speed_card
        self.timeline_canvas.media_dropped.connect(self._on_media_dropped)
        self.timeline_canvas.caption_track_focused.connect(self.caption_track_focused.emit)
        self.timeline_canvas.clip_speed_requested.connect(self._on_clip_speed_requested)
        self.timeline_canvas.clips_trimmed.connect(self.rebuild_playback)
        self.timeline_canvas.track_state_changed.connect(self._on_track_state_changed)
        self._last_playback_fp = None
        wave_layout.addWidget(self.timeline_canvas, 1, Qt.AlignTop)

        root_layout.addWidget(self.wave_card)

        self._setup_shortcuts()

    def _setup_shortcuts(self):
        # Toàn bộ phím tắt điều khiển phát/zoom đi qua ShortcutDispatcher ở MainWindow
        self._sc_labels: dict[str, str] = {}
        self.apply_shortcuts()

    def apply_shortcuts(self, shortcuts: dict[str, str] | None = None):
        """Đồng bộ nhãn phím tắt và tooltip cho thanh điều khiển phát / zoom / công cụ timeline."""
        from src.core.system_settings import SystemSettingsManager, DEFAULT_SHORTCUTS
        sc = shortcuts if shortcuts is not None else SystemSettingsManager().settings.shortcuts

        def key_of(k: str) -> str:
            return sc.get(k) or DEFAULT_SHORTCUTS[k]

        for name in (
            "toggle_mute", "play_pause_k", "step_backward", "step_forward",
            "play_around", "play_in_out",
            "step_backward_fast", "step_forward_fast", "zoom_in", "zoom_out",
            "zoom_reset", "play_pause", "zoom_fit_toggle", "tool_select",
            "tool_track_forward", "tool_track_backward", "toggle_snap",
        ):
            self._sc_labels[name] = key_of(name)

        self._refresh_tooltips()

    def _refresh_tooltips(self):
        lbl = self._sc_labels
        self.btn_zoom_out.setToolTip(f"Thu nhỏ dòng thời gian ({lbl.get('zoom_out', 'Ctrl+-')})")
        self.btn_zoom_in.setToolTip(f"Phóng to dòng thời gian ({lbl.get('zoom_in', 'Ctrl+=')})")
        self.btn_zoom_fit.setToolTip(f"Vừa khung toàn bộ timeline / phóng 200% quanh playhead ({lbl.get('zoom_fit_toggle', 'Z')})")
        self._tool_buttons["select"].setToolTip(f"Công cụ chọn ({lbl.get('tool_select', 'V')})")
        self._tool_buttons["track_fwd"].setToolTip(
            f"Chọn theo track về sau ({lbl.get('tool_track_forward', 'A')}). Giữ Shift: chỉ một track"
        )
        self._tool_buttons["track_bwd"].setToolTip(
            f"Chọn theo track về trước ({lbl.get('tool_track_backward', 'Shift+A')}). Giữ Shift: chỉ một track"
        )
        self.btn_snap.setToolTip(f"Bật/tắt hít nam châm ({lbl.get('toggle_snap', 'S')})")
        self._refresh_play_tooltip()
        self._refresh_mute_tooltip(self.audio_engine.is_muted())

    def _refresh_play_tooltip(self):
        p1 = self._sc_labels.get("play_pause", "Space")
        pk = self._sc_labels.get("play_pause_k", "K")
        pj = self._sc_labels.get("step_backward", "J")
        pl = self._sc_labels.get("step_forward", "L")
        pa = self._sc_labels.get("play_around", "Shift+K")
        pio = self._sc_labels.get("play_in_out", "Ctrl+Space")
        active = self.is_playing or self._reverse_shuttle_timer.isActive()
        action = "Dừng" if active else "Phát"
        self.btn_play.setToolTip(
            f"{action} ({p1})\nShuttle: {pj}/{pk}/{pl} · Play Around: {pa} · In/Out: {pio}"
        )
        self.btn_loop.setToolTip(
            f"{'Tắt lặp phát' if self.loop_enabled else 'Bật phát lặp lại'} (Loop — {pio})"
        )

    def _format_time_label(self, pos_ms: int, dur_ms: int) -> str:
        pos_sec = max(0, int(pos_ms / 1000))
        dur_sec = max(0, int(dur_ms / 1000))
        base = f"{pos_sec // 60:02d}:{pos_sec % 60:02d} / {dur_sec // 60:02d}:{dur_sec % 60:02d}"
        if abs(self._shuttle_rate - 1.0) > 1e-3:
            r = self._shuttle_rate
            rate_str = f"{int(r)}x" if r == int(r) else f"{r:g}x"
            return f"{base} · {rate_str}"
        return base

    def _update_time_label(self, pos_ms: int):
        time_str = self._format_time_label(pos_ms, self.audio_engine.real_duration_ms)
        if self.lbl_time.text() != time_str:
            self.lbl_time.setText(time_str)

    def toggle_loop(self):
        self.loop_enabled = bool(self.btn_loop.isChecked())
        self.btn_loop.setIcon(get_icon("repeat", "primary" if self.loop_enabled else "#48484a", 14))
        self._refresh_play_tooltip()

    def _refresh_mute_tooltip(self, is_muted: bool):
        key = self._sc_labels.get("toggle_mute", "Alt+M")
        self.btn_volume.setToolTip(f"{'Bật tiếng' if is_muted else 'Tắt tiếng'} ({key})")

    def _safe_action(self, func):
        def wrapper():
            if self.isHidden() or not self.audio_engine.is_loaded:
                return
            if is_typing_in_text_input():
                return
            func()
        return wrapper

    def _step_position(self, delta_ms: int):
        if not self.audio_engine.is_loaded:
            return
        cur = self.audio_engine.get_position_ms()
        dur = self.audio_engine.real_duration_ms
        target = max(0, min(dur, cur + delta_ms))
        self.seek(target)

    def _toggle_mute(self):
        is_muted = not self.audio_engine.is_muted()
        self.audio_engine.set_muted(is_muted)
        icon_name = "volume_x" if is_muted else "volume_2"
        self.btn_volume.setIcon(get_icon(icon_name, "#48484a", 14))
        self._refresh_mute_tooltip(is_muted)

    def _on_volume_slider_changed(self, value: int):
        vol = value / 100.0
        self.audio_engine.set_volume(vol)
        self.slider_volume.setToolTip(f"Âm lượng: {value}%")
        if self.audio_engine.is_muted() and value > 0:
            self.audio_engine.set_muted(False)
        icon_name = "volume_x" if value == 0 or self.audio_engine.is_muted() else "volume_2"
        self.btn_volume.setIcon(get_icon(icon_name, "#48484a", 14))

    @property
    def is_loaded(self) -> bool:
        return self.audio_engine.is_loaded

    @property
    def has_video(self) -> bool:
        return getattr(self.audio_engine, 'has_video', False)

    def set_video_output(self, video_widget):
        self.audio_engine.set_video_output(video_widget)

    def open_sequence(self, seq):
        """Mở sequence lên timeline. Sequence trống vẫn hiện timeline (60s) để kéo clip từ Media Pool vào."""
        self.pause()
        self.timeline_canvas.set_sequence(seq)
        self.show()
        if seq.all_clips():
            self.rebuild_playback()
            return
        self._playback_gen += 1
        self._wave_gen += 1
        self.sync_timer.stop()
        self.audio_engine.close()
        if self._last_mixdown_wav:
            media_io.safe_remove(self._last_mixdown_wav)
            self._last_mixdown_wav = ""
        self.timeline_canvas.set_duration(60000)
        self.timeline_canvas.set_position(0)
        self._complete_peaks.clear()
        self._inflight_peaks.clear()
        self._active_media_keys.clear()
        self._set_wave_status("")
        self.audio_loaded.emit("", 60000)

    def _set_wave_status(self, text: str) -> None:
        lbl = getattr(self, "lbl_wave_status", None)
        if lbl is None:
            return
        if text:
            lbl.setText(text)
            if lbl.isHidden():
                lbl.show()
        else:
            lbl.setText("")
            if not lbl.isHidden():
                lbl.hide()

    def _is_wave_paused(self) -> bool:
        if time.perf_counter() < self._wave_pause_until:
            return True
        is_drag_fn = getattr(self.timeline_canvas, "is_dragging_clips", None)
        return bool(is_drag_fn and is_drag_fn())

    def _is_peak_job_cancelled(self, wave_gen: int, path: str) -> bool:
        from src.core.sequence import media_key
        return self._wave_gen != wave_gen or media_key(path) not in self._active_media_keys

    def _enqueue_peak_jobs(self, clips: list[dict]) -> None:
        jobs = self._peak_jobs_for_clips(clips)
        if not jobs:
            if not self._inflight_peaks:
                self._set_wave_status("")
            return
        from src.core.sequence import media_key
        for p, n in jobs:
            self._inflight_peaks.add((media_key(p), n))
        wgen = self._wave_gen
        self._bg_pool.start(
            _PeaksWorker(
                wgen,
                jobs,
                self._bg_signals,
                is_job_cancelled=lambda path, wg=wgen: self._is_peak_job_cancelled(wg, path),
                is_paused=self._is_wave_paused,
            )
        )

    def _peak_jobs_for_clips(self, clips: list[dict]) -> list[tuple[str, int]]:
        from src.core.sequence import media_key
        jobs: list[tuple[str, int]] = []
        seen: set[str] = set()
        for c in clips:
            p = c.get("path", "")
            mk = media_key(p)
            if not p or mk in seen or (self.timeline_canvas.has_clip_peaks(p) and mk in self._complete_peaks):
                continue
            seen.add(mk)
            # Dùng độ dài gốc của media (media_dur_ms) để trim clip không đổi num_peaks và trúng luôn cache đĩa .npy
            dur_ms = int(c.get("media_dur_ms") or c.get("src_dur_ms") or (c["end_ms"] - c["start_ms"]) or 0)
            if dur_ms <= 0:
                dur_ms = media_io.get_accurate_audio_duration_ms(p)
            n = max(400, min(24_000, dur_ms // 15))
            if (mk, n) in self._inflight_peaks:
                # Đang giải mã nền rồi -> giữ nguyên tiến trình hiện tại, tuyệt đối không huỷ và nạp lại từ 0%!
                continue
            # Trúng RAM/disk cache (.npy): nạp ngay trong <2ms không cần dựng worker nền
            instant = media_io.get_cached_waveform_peaks(p, n)
            if instant is not None and len(instant) > 0:
                self._complete_peaks.add(mk)
                self.timeline_canvas.set_clip_peaks(p, instant)
                continue
            jobs.append((p, n))
        return jobs

    def _on_peaks_progress(self, gen: int, path: str, partial_peaks, overall_ratio: float):
        from src.core.sequence import media_key
        mk = media_key(path)
        if gen != self._wave_gen or mk not in self._active_media_keys:
            return
        if partial_peaks is not None and len(partial_peaks) > 0:
            if overall_ratio >= 1.0:
                self._complete_peaks.add(mk)
            is_drag_fn = getattr(self.timeline_canvas, "is_dragging_clips", None)
            if is_drag_fn and is_drag_fn():
                # Đang giữ chuột kéo clip: chỉ cất mảng sóng mới vào bộ nhớ, không huỷ overlay kéo
                self.timeline_canvas.clip_peaks[mk] = partial_peaks
            else:
                self.timeline_canvas.set_clip_peaks(path, partial_peaks)
                self.timeline_canvas.update()
        if overall_ratio < 1.0:
            pct = max(1, min(99, int(round(overall_ratio * 100))))
            self._set_wave_status(f"Đang dựng sóng âm {pct}%...")
        elif not self._inflight_peaks:
            self._set_wave_status("")

    def _on_peaks_ready(self, gen: int, peaks_map: dict, finished_jobs=None):
        from src.core.sequence import media_key
        for p, n in (finished_jobs or ()):
            self._inflight_peaks.discard((media_key(p), n))
        if gen != self._wave_gen:
            return
        changed = False
        is_drag_fn = getattr(self.timeline_canvas, "is_dragging_clips", None)
        dragging = bool(is_drag_fn and is_drag_fn())
        for p, peaks in peaks_map.items():
            mk = media_key(p)
            if mk not in self._active_media_keys:
                continue
            if peaks is not None and len(peaks) > 0:
                self._complete_peaks.add(mk)
                if dragging:
                    self.timeline_canvas.clip_peaks[mk] = peaks
                else:
                    self.timeline_canvas.set_clip_peaks(p, peaks)
                    changed = True
        if changed and not dragging:
            self.timeline_canvas.refresh_layout()
        if not self._inflight_peaks:
            self._set_wave_status("")

    def _on_mixdown_ready(self, gen: int, wav: str, peaks_map: dict, seek_pos: int, was_playing: bool):
        from src.core.event_bus import event_bus
        from src.core.sequence import media_key
        if gen != self._playback_gen:
            media_io.safe_remove(wav)
            return
        seq = self.timeline_canvas.sequence
        clips = seq.all_clips()
        if not clips:
            media_io.safe_remove(wav)
            return
        if not wav or not self.audio_engine.load(wav, source_clips=self._engine_segments(seq), keep_video=True):
            media_io.safe_remove(wav)
            event_bus.notify.emit("error", "Không dựng lại được âm thanh timeline.", 3000)
            return
        if self._last_mixdown_wav and self._last_mixdown_wav != wav:
            media_io.safe_remove(self._last_mixdown_wav)
        self._last_mixdown_wav = wav
        self.current_media_path = wav
        total = max(1000, seq.end_ms())
        for p, peaks in peaks_map.items():
            if peaks is not None and len(peaks) > 0:
                self._complete_peaks.add(media_key(p))
                self.timeline_canvas.set_clip_peaks(p, peaks)
        self.timeline_canvas.refresh_layout()
        if not self._inflight_peaks:
            self._set_wave_status("")
        self.audio_loaded.emit(clips[0]["path"], total)
        user_moved = self._transport_epoch != self._rebuild_epoch
        if user_moved:
            # Trong lúc dựng mixdown người dùng đã kéo kim / bấm phát: giữ đúng chỗ họ đang đứng
            resume = self.is_playing
            seek_pos = int(round(getattr(self.timeline_canvas, "current_pos_ms", seek_pos) or 0))
            if resume:
                self.pause(sync_canvas=False)
        else:
            resume = was_playing
        self.seek(min(seek_pos, total))
        if resume:
            self.toggle_play()

    @staticmethod
    def _make_segment(path: str, idx: int, start_ms: int) -> dict:
        """Clip trên timeline, màu xoay vòng theo bảng màu NLE."""
        from PySide6.QtGui import QColor
        dur = media_io.get_accurate_audio_duration_ms(path)
        return {
            "path": path,
            "name": os.path.basename(path),
            "start_ms": start_ms,
            "end_ms": start_ms + dur,
            "color": QColor(CLIP_PALETTE_HEX[idx % len(CLIP_PALETTE_HEX)]),
            "has_video": os.path.splitext(path)[1].lower() in media_io.VIDEO_EXTENSIONS,
            "speed": 1.0,
            "src_dur_ms": dur,
            "in_ms": 0,
            "media_dur_ms": dur,
            "disabled": False,
        }

    @classmethod
    def _build_clip_segments(cls, paths: list[str]) -> list[dict]:
        """Xếp các clip nối đuôi nhau trên timeline."""
        segments = []
        start_ms = 0
        for idx, p in enumerate(paths):
            segments.append(cls._make_segment(p, idx, start_ms))
            start_ms = segments[-1]["end_ms"]
        return segments

    @staticmethod
    def playback_fingerprint(seq) -> tuple:
        """Dấu vân tay phần phát: đổi khi vị trí, trim, tốc độ, tắt/bật clip hoặc mute/hide track thay đổi."""
        items = []
        for c in seq.all_clips():
            at = seq.track_of(c, "audio")
            vt = seq.track_of(c, "video")
            items.append((
                c.get("path", ""),
                int(c.get("start_ms", 0)),
                int(c.get("end_ms", 0)),
                int(c.get("in_ms", 0) or 0),
                round(float(c.get("speed", 1.0) or 1.0), 4),
                bool(c.get("disabled", False)),
                bool(at.muted) if at else False,
                bool(vt.hidden) if vt else False,
            ))
        return tuple(items)

    def _on_track_state_changed(self):
        seq = self.timeline_canvas.sequence
        fp = self.playback_fingerprint(seq)
        if fp != getattr(self, "_last_playback_fp", None):
            self.rebuild_playback()

    def rebuild_playback(self):
        """
        Dựng lại mixdown + segment video theo vị trí clip hiện tại trên sequence.
        Cập nhật timeline UI tức thì; giải mã sóng âm / mixdown WAV chạy bất đồng bộ để không đơ UI khi mở file lớn.
        """
        seq = self.timeline_canvas.sequence
        self._last_playback_fp = self.playback_fingerprint(seq)
        clips = seq.all_clips()
        if not clips:
            return
        self._playback_gen += 1
        gen = self._playback_gen
        canvas_pos = int(getattr(self.timeline_canvas, "current_pos_ms", 0) or 0)
        eng_pos = self.audio_engine.get_position_ms()
        pos = canvas_pos if (canvas_pos > 0 or eng_pos <= 0) else eng_pos
        was_playing = self.is_playing
        self.pause()
        self._rebuild_epoch = self._transport_epoch

        from src.core.sequence import media_key
        self._active_media_keys = {media_key(c.get("path", "")) for c in clips if c.get("path")}
        # Nhường I/O ngắn (120ms) khi vừa thả/di chuyển clip để audio/video seek phản hồi tức thì rồi tiếp tục dựng sóng âm
        self._wave_pause_until = time.perf_counter() + 0.12

        total = max(1000, seq.end_ms())
        self.timeline_canvas.set_duration(total, keep_view=True)
        self.timeline_canvas.clip_segments = clips
        self.timeline_canvas.refresh_layout()
        self._enqueue_peak_jobs(clips)

        # Nhánh nhanh chuẩn NLE: 1 clip tốc độ 1x, không bị tắt/mute -> nạp thẳng file gốc (0ms chờ mixdown),
        # hỗ trợ luôn cả trim in_ms/out lẫn đặt lệch start_ms > 0!
        c0 = clips[0]
        tr0 = seq.track_of(c0, "audio")
        is_direct = (
            len(clips) == 1
            and abs(float(c0.get("speed", 1.0) or 1.0) - 1.0) < 1e-3
            and not c0.get("disabled", False)
            and (tr0 is None or not tr0.muted)
            and os.path.exists(c0.get("path", ""))
        )
        if is_direct and self.audio_engine.load(
            c0["path"],
            source_clips=self._engine_segments(seq),
            keep_video=True,
        ):
            if self._last_mixdown_wav:
                media_io.safe_remove(self._last_mixdown_wav)
                self._last_mixdown_wav = ""
            self.current_media_path = c0["path"]
            self.audio_loaded.emit(c0["path"], total)
            self.seek(min(pos, total))
            if was_playing:
                self.toggle_play()
            return

        # Nhánh bất đồng bộ chỉ chạy khi nhiều clip / đổi tốc độ / clip tắt tiếng
        self.audio_engine.has_video = any(bool(c.get("has_video")) for c in clips)
        self.audio_loaded.emit(c0["path"], total)
        if not self._inflight_peaks:
            self._set_wave_status("Đang dựng âm thanh timeline...")
        meta = [{"mediaPath": c["path"], "startSec": c["start_ms"] / 1000.0,
                 "inSec": int(c.get("in_ms", 0) or 0) / 1000.0,
                 "durationSec": int(c.get("src_dur_ms", c["end_ms"] - c["start_ms"])) / 1000.0,
                 "speed": c.get("speed", 1.0),
                 "gain": 0.0 if (seq.track_of(c, "audio").muted or c.get("disabled", False)) else 1.0} for c in clips]
        self._bg_pool.start(_MixdownWorker(gen, meta, min(pos, total), was_playing, self._bg_signals,
                                           is_stale=lambda g=gen: self._playback_gen != g))

    @staticmethod
    def _engine_segments(seq) -> list[dict]:
        """
        Thứ tự = ưu tiên lấy hình khi clip chồng nhau: clip của track video đang hiện (và không bị tắt), track trên cùng trước;
        sau đó mới tới clip chỉ có tiếng / nằm trên track video bị ẩn hoặc bị tắt (không lấy hình).
        """
        visible = [c for t in seq.tracks if t.kind == "video" and not t.hidden
                   for c in t.clips if not c.get("disabled", False)]
        ids = {id(c) for c in visible}
        return ([dict(c, has_video=True) for c in visible]
                + [dict(c, has_video=False) for c in seq.all_clips() if id(c) not in ids])

    def _show_speed_card(self, clips: list):
        from src.ui.components.inline_card import SpeedForm
        from src.core.sequence import clip_speed
        form = SpeedForm(len(clips), clip_speed(clips[0]))
        self.inline_card.present(form, on_accept=lambda f: self.timeline_canvas.clip_speed_requested.emit(clips, f.value()))

    def _on_tool_changed(self, tool: str):
        # Công cụ đang dùng: icon màu nhấn để nhận ra ngay, như thanh công cụ của Premiere
        for name, btn in self._tool_buttons.items():
            btn.setChecked(name == tool)
            btn.setIcon(get_icon(btn.property("tool_icon"), "primary" if name == tool else "#48484a", 15))

    def _on_clips_moved(self, moved: list, delta_ms: int, block_indices: list, dialogue_change: str):
        if moved:
            self.rebuild_playback()
        self.clips_moved.emit(moved, delta_ms, block_indices, dialogue_change)

    def _on_selection_deleted(self, clips: list, blocks: list):
        if clips:
            seq = self.timeline_canvas.sequence
            # Gỡ hết clip: rebuild_playback bỏ qua sequence rỗng, phải mở lại như sequence trống (timeline 60s)
            self.rebuild_playback() if seq.all_clips() else self.open_sequence(seq)
        self.selection_deleted.emit(clips, blocks)

    def _on_snap_toggled(self, enabled: bool):
        self.btn_snap.setChecked(enabled)
        self.btn_snap.setIcon(get_icon("magnet", "primary" if enabled else "text_secondary", 14))

    def _on_clip_speed_requested(self, clips: list, speed: float):
        """Đổi tốc độ mọi clip đang chọn, dựng lại phần phát một lần cho cả nhóm."""
        from src.core.event_bus import event_bus
        from src.core.sequence import clip_speed
        active_clips = [c for c in clips if not self.timeline_canvas._is_clip_disabled(c)]
        if len(active_clips) < len(clips):
            event_bus.notify.emit("warning", "Clip hoặc track đang bị tắt (Disable) — bỏ qua khi đổi tốc độ.", 2000)
        if not active_clips:
            return
        unlocked = [c for c in active_clips if not self.timeline_canvas._is_clip_locked(c)]
        if len(unlocked) < len(active_clips):
            event_bus.notify.emit("warning", "Clip hoặc track đang bị khoá — không thể đổi tốc độ.", 2000)
        if not unlocked:
            return
        clips = unlocked
        seq = self.timeline_canvas.sequence
        changed, blocked = [], []
        for clip in clips:
            old_speed, old_end = clip_speed(clip), clip["end_ms"]
            if abs(speed - old_speed) < 1e-6:
                continue
            if seq.set_clip_speed(clip, speed):
                changed.append((clip, old_speed, old_end))
            else:
                blocked.append(clip["name"])
        if blocked:
            event_bus.notify.emit("warning", f"Chậm {speed:g}x làm {', '.join(blocked)} dài ra đè clip kế tiếp: dời clip sau ra trước.", 4000)
        if not changed:
            return
        seq.edited = True
        event_bus.notify.emit("info", f"Đang kéo giãn âm thanh {len(changed)} clip về {speed:g}x...", 1500)
        self.rebuild_playback()
        for clip, old_speed, old_end in changed:
            self.timeline_canvas.sync_markers_for_clip_speed(clip, old_speed, old_end)
            self.timeline_canvas.sync_in_out_for_clip_speed(clip, old_speed, old_end)
            self.clip_speed_changed.emit(clip, old_speed, old_end)

    def _on_media_dropped(self, paths: list, at_ms: int, track, import_to_pool: bool = True):
        """Thả tài nguyên (từ Media Pool hoặc Explorer) lên Timeline: media vào V/A, phụ đề (.srt/.vtt) vào track C."""
        from src.core.event_bus import event_bus
        from src.core.queue_manager import SUPPORTED_AUDIO_EXTENSIONS
        from src.ui.components.asset_tree_widget import CAPTION_EXTS
        # Đảm bảo file kéo từ ngoài cũng được đăng ký vào Media Pool của dự án (Premiere Pro style)
        if import_to_pool and paths:
            self.files_dropped_to_pool.emit(list(paths))

        media_paths = []
        caption_paths = []
        seen: set[str] = set()

        def _classify(fp: str):
            norm = os.path.normcase(os.path.normpath(fp))
            if norm in seen:
                return
            seen.add(norm)
            low = fp.lower()
            if os.path.splitext(low)[1] in CAPTION_EXTS:
                caption_paths.append(fp)
            elif low.endswith(SUPPORTED_AUDIO_EXTENSIONS):
                media_paths.append(fp)

        for raw in paths:
            if not raw or not os.path.exists(raw):
                continue
            if os.path.isdir(raw):
                for root, _dirs, files in os.walk(raw):
                    for fn in sorted(files):
                        _classify(os.path.join(root, fn))
            elif os.path.isfile(raw):
                _classify(raw)

        if caption_paths:
            self.caption_dropped.emit(caption_paths, track)

        if not media_paths:
            return

        seq = self.timeline_canvas.sequence
        # Khi timeline đang hoàn toàn trống (dự án mới), đặt clip đầu tiên sát 00:00 để nạp thẳng tức thì
        # (tránh lệch vài giây theo tọa độ thả chuột khiến hệ thống phải mixdown toàn bộ file dài)
        if not seq.all_clips():
            at_ms = 0
        # Như Premiere: thả lên V2 thì tiếng vào A2 (B-roll không chen vào A1 lời thoại), thả lên A2 thì hình vào V2
        a_track = seq.paired_track(track, "audio")
        added = []
        for p in media_paths:
            name = os.path.basename(p)
            if not os.path.exists(p):
                continue
            if seq.contains_media(p):
                # Phụ đề lưu theo từng file media: một media đặt hai lần thì không biết lưu câu thoại về bản nào
                event_bus.notify.emit("warning", f"'{name}' đã có trên timeline (mỗi media chỉ đặt một lần).", 3000)
                continue
            seg = self._make_segment(p, len(seq.all_clips()), 0)
            # Chỉ dựng track video ghép cặp khi clip có hình: file chỉ có tiếng không được đẻ ra track V trống
            v_track = seq.paired_track(track, "video") if seg["has_video"] else None
            if not seq.place_new_clip(seg, at_ms, v_track, a_track):
                event_bus.notify.emit("warning", f"Không đủ khoảng trống để đặt '{name}' tại vị trí thả.", 3000)
                continue
            at_ms = seg["end_ms"]
            added.append(seg)
        if added:
            seq.edited = True
            self.show()
            self.rebuild_playback()
            self.clips_added.emit(added)

    def _start_playback(self, start_pos: int, rate: float = 1.0, force_seek: bool = False):
        """Khởi động phát tiến tại start_pos với tốc độ rate (1x/2x/4x chuẩn Premiere)."""
        import time
        self._reverse_shuttle_timer.stop()
        dur = max(0, int(self.audio_engine.real_duration_ms))
        start_pos = max(0, min(dur, int(start_pos)))
        self._shuttle_rate = float(rate)
        self.audio_engine.set_playback_rate(self._shuttle_rate)
        eng_pos = self.audio_engine.get_position_ms()
        use_pcm = bool(getattr(self.audio_engine, "using_pcm", False))
        now = time.perf_counter()
        self._play_anchor_ms = start_pos
        self._last_raw_pos = eng_pos
        self._last_sync_perf_time = now
        self._smooth_pos_ms = float(start_pos)
        self._last_frame_perf = now
        self._clock_locked = use_pcm
        self._clock_rate_i = 0.0
        self._clock_have_sample = False
        self._transport_epoch += 1
        self.timeline_canvas.set_position(start_pos)
        # Luôn truyền vị trí kim: trước đây chỉ truyền khi vị trí "đọc được" lệch >20ms, mà số đọc đó bị seek-guard
        # che (trả về đích trong 1.2s) nên player phát từ chỗ cũ rồi kim giật về khi guard hết hạn.
        self.audio_engine.play(start_pos)
        self.is_playing = True
        self.btn_play.setIcon(get_icon("pause", "#ffffff", 14))
        self.btn_play.setObjectName("primaryButton")
        self._apply_refresh_interval()
        self.sync_timer.start()
        self._emit_playback_state(True)
        self._update_time_label(start_pos)
        self._refresh_play_tooltip()

    def _emit_playback_state(self, active: bool):
        active = bool(active)
        if self._transport_active != active:
            self._transport_active = active
            self.playback_state_changed.emit(active)

    def toggle_play(self):
        if not self.audio_engine.is_loaded:
            return
        self._transport_epoch += 1
        if self.is_playing or self._reverse_shuttle_timer.isActive():
            self.pause()
            return
        dur = max(0, int(self.audio_engine.real_duration_ms))
        canvas_pos = max(0, min(dur, int(round(getattr(self.timeline_canvas, "current_pos_ms", 0) or 0))))
        if dur > 0 and (canvas_pos >= dur - 250 or self.audio_engine.reached_end):
            canvas_pos = 0
        self._play_around_return_ms = None
        self._play_around_end_ms = None
        self._play_in_out_range = None
        self._start_playback(canvas_pos, rate=1.0)

    def shuttle_stop(self):
        """Phím K (Shuttle Stop): luôn dừng tại vị trí hiện tại, không bật phát lại khi nhấn thêm."""
        if not self.audio_engine.is_loaded:
            return
        if self.is_playing or self._reverse_shuttle_timer.isActive() or abs(self._shuttle_rate - 1.0) > 1e-3:
            self.pause()

    def shuttle_forward(self):
        """Phím L (Shuttle Right): phát tiến và tăng dần tốc độ 1x -> 2x -> 4x chuẩn Premiere Pro."""
        if not self.audio_engine.is_loaded:
            return
        self._play_around_return_ms = None
        self._play_around_end_ms = None
        self._play_in_out_range = None
        if not self.is_playing or self._reverse_shuttle_timer.isActive() or self._shuttle_rate < 0:
            dur = max(0, int(self.audio_engine.real_duration_ms))
            canvas_pos = max(0, min(dur, int(round(getattr(self.timeline_canvas, "current_pos_ms", 0) or 0))))
            if dur > 0 and (canvas_pos >= dur - 250 or self.audio_engine.reached_end):
                canvas_pos = 0
            self._start_playback(canvas_pos, rate=1.0)
            return
        steps = (1.0, 2.0, 4.0)
        cur = self._shuttle_rate
        next_rate = next((s for s in steps if s > cur + 1e-3), steps[-1])
        self._shuttle_rate = next_rate
        self.audio_engine.set_playback_rate(next_rate)
        self._update_time_label(int(round(self._smooth_pos_ms)))

    def shuttle_backward(self):
        """Phím J (Shuttle Left): tua ngược -1x -> -2x -> -4x chuẩn Premiere Pro."""
        if not self.audio_engine.is_loaded:
            return
        import time
        self._play_around_return_ms = None
        self._play_around_end_ms = None
        self._play_in_out_range = None
        if self._reverse_shuttle_timer.isActive():
            steps = (-1.0, -2.0, -4.0)
            cur = self._shuttle_rate
            next_rate = next((s for s in steps if s < cur - 1e-3), steps[-1])
            self._shuttle_rate = next_rate
            self._update_time_label(int(round(self._smooth_pos_ms)))
            return
        cur_pos = int(round(self._smooth_pos_ms)) if self.is_playing and self._clock_locked else int(round(getattr(self.timeline_canvas, "current_pos_ms", 0) or 0))
        if self.is_playing:
            self.pause(sync_canvas=False)
        cur_pos = max(0, min(int(self.audio_engine.real_duration_ms), cur_pos))
        if cur_pos <= 0:
            return
        self._shuttle_rate = -1.0
        self._smooth_pos_ms = float(cur_pos)
        self._last_frame_perf = time.perf_counter()
        self.btn_play.setIcon(get_icon("pause", "#ffffff", 14))
        self.btn_play.setObjectName("primaryButton")
        self._reverse_shuttle_timer.start()
        self._emit_playback_state(True)
        self._update_time_label(cur_pos)
        self._refresh_play_tooltip()

    def _tick_reverse_shuttle(self):
        if not self.audio_engine.is_loaded or not self._reverse_shuttle_timer.isActive():
            return
        import time
        now = time.perf_counter()
        dt_ms = max(0.0, min(250.0, (now - self._last_frame_perf) * 1000.0)) * abs(self._shuttle_rate)
        self._last_frame_perf = now
        next_pos_f = max(0.0, self._smooth_pos_ms - dt_ms)
        self._smooth_pos_ms = next_pos_f
        pos = int(round(next_pos_f))
        self.timeline_canvas.set_position(next_pos_f)
        self.audio_engine.seek(pos, sync_video=False)
        self.audio_engine.scrub_video(pos)
        self._update_time_label(pos)
        if pos != self._last_emitted_pos and (now - self._last_emit_perf) >= self._emit_min_interval_sec:
            self._last_emit_perf = now
            self._last_emitted_pos = pos
            self.playback_position_changed.emit(pos)
        if pos <= 0:
            if pos != self._last_emitted_pos:
                self._last_emitted_pos = pos
                self.playback_position_changed.emit(pos)
            self.pause(sync_canvas=False)

    def play_around(self, preroll_ms: int = 1500, postroll_ms: int = 1500):
        """Shift+K (Play Around): phát thử quanh playhead rồi tự trả kim về đúng vị trí xuất phát."""
        if not self.audio_engine.is_loaded:
            return
        dur = max(0, int(self.audio_engine.real_duration_ms))
        if dur <= 0:
            return
        if self._play_around_return_ms is not None and self.is_playing:
            origin = self._play_around_return_ms
        else:
            origin = max(0, min(dur, int(round(getattr(self.timeline_canvas, "current_pos_ms", 0) or 0))))
        if self.is_playing or self._reverse_shuttle_timer.isActive():
            self.pause(sync_canvas=False)
        start_ms = max(0, origin - int(preroll_ms))
        end_ms = min(dur, origin + int(postroll_ms))
        if start_ms >= end_ms:
            return
        self._play_in_out_range = None
        self._play_around_return_ms = origin
        self._play_around_end_ms = end_ms
        self._start_playback(start_ms, rate=1.0, force_seek=True)

    def play_in_to_out(self):
        """Ctrl+Space (Play In to Out): phát vùng In/Out (lặp lại nếu Loop đang bật)."""
        if not self.audio_engine.is_loaded:
            return
        dur = max(0, int(self.audio_engine.real_duration_ms))
        if dur <= 0:
            return
        canvas = self.timeline_canvas
        if canvas.has_in_out():
            start_ms = max(0, min(dur, int(canvas.mark_in)))
            end_ms = max(start_ms + 1, min(dur, int(canvas.mark_out)))
        elif canvas.mark_in is not None:
            start_ms = max(0, min(dur - 1, int(canvas.mark_in)))
            end_ms = dur
        else:
            start_ms, end_ms = 0, dur
        if self.is_playing or self._reverse_shuttle_timer.isActive():
            self.pause(sync_canvas=False)
        self._play_around_return_ms = None
        self._play_around_end_ms = None
        self._play_in_out_range = (start_ms, end_ms)
        self._start_playback(start_ms, rate=1.0, force_seek=True)

    def pause(self, sync_canvas: bool = True):
        self._resume_after_scrub = False
        was_clock_locked = self._clock_locked
        self._clock_locked = False
        self.audio_engine.end_scrub()
        was_rev = self._reverse_shuttle_timer.isActive()
        self._reverse_shuttle_timer.stop()
        self._play_around_return_ms = None
        self._play_around_end_ms = None
        self._play_in_out_range = None
        self._shuttle_rate = 1.0
        self.audio_engine.set_playback_rate(1.0)
        if not self.audio_engine.is_loaded:
            self.is_playing = False
            self._emit_playback_state(False)
            return
        if not self.is_playing and not was_rev:
            self._emit_playback_state(False)
            self._update_time_label(int(round(getattr(self.timeline_canvas, "current_pos_ms", 0) or 0)))
            return
        if self.is_playing:
            paused_pos = int(round(self._smooth_pos_ms)) if was_clock_locked else int(round(getattr(self.timeline_canvas, "current_pos_ms", 0) or 0))
            if self.audio_engine.reached_end:
                paused_pos = int(self.audio_engine.real_duration_ms)
            self.audio_engine.pause()
            if getattr(self.audio_engine, "using_pcm", False):
                paused_pos = self.audio_engine.get_position_ms()
            if sync_canvas:
                self.timeline_canvas.set_position(paused_pos)
        self.btn_play.setIcon(get_icon("play", "#ffffff", 14))
        self.btn_play.setObjectName("primaryButton")
        self.sync_timer.stop()
        self.is_playing = False
        self._emit_playback_state(False)
        self._update_time_label(int(round(getattr(self.timeline_canvas, "current_pos_ms", 0) or 0)))
        self._refresh_play_tooltip()

    def seek(self, ms: int):
        if not self.audio_engine.is_loaded:
            return
        import time
        self._reverse_shuttle_timer.stop()
        if not self.is_playing:
            self._emit_playback_state(False)
        self._play_around_return_ms = None
        self._play_around_end_ms = None
        self._play_in_out_range = None
        if not self.is_playing:
            self._shuttle_rate = 1.0
            self.audio_engine.set_playback_rate(1.0)
        now = time.perf_counter()
        self._play_anchor_ms = ms
        self._last_raw_pos = ms
        self._last_sync_perf_time = now
        self._smooth_pos_ms = float(ms)
        self._last_frame_perf = now
        self._clock_locked = False
        self._last_emitted_pos = ms
        self._transport_epoch += 1
        self.audio_engine.end_scrub()
        self.audio_engine.seek(ms)
        self.timeline_canvas.set_position(ms)
        self._update_time_label(ms)
        self.playback_position_changed.emit(ms)
        self.seek_requested.emit(ms)

    def _on_timeline_seek(self, ms: int):
        if not self.audio_engine.is_loaded:
            return
        import time
        now = time.perf_counter()
        scrubbing = getattr(self.timeline_canvas, "_is_scrubbing_playhead", False)
        if self.is_playing or self._reverse_shuttle_timer.isActive():
            self.pause(sync_canvas=False)
        else:
            self._play_around_return_ms = None
            self._play_around_end_ms = None
            self._play_in_out_range = None
            self._shuttle_rate = 1.0
            self.audio_engine.set_playback_rate(1.0)
        self._play_anchor_ms = ms
        self._last_raw_pos = ms
        self._last_sync_perf_time = now
        self._smooth_pos_ms = float(ms)
        self._last_frame_perf = now
        self._clock_locked = False
        self._last_emitted_pos = ms

        self._update_time_label(ms)

        self._transport_epoch += 1
        if scrubbing:
            self.audio_engine.seek(ms, sync_video=False)
            self.audio_engine.scrub_video(ms)
            self.playback_position_changed.emit(ms)
            return

        self.audio_engine.end_scrub()
        self._last_scrub_seek_perf = now
        self.audio_engine.seek(ms, sync_video=True)
        self.seek_requested.emit(ms)
        self.playback_position_changed.emit(ms)

    def showEvent(self, event):
        super().showEvent(event)
        self._apply_refresh_interval()

    def _apply_refresh_interval(self):
        """Đồng bộ nhịp kim, tua ngược và tần số phát tín hiệu (>=120Hz) theo màn hình đang hiển thị."""
        bind_screen_refresh_listener(self, self._apply_refresh_interval)
        configure_precise_timer(self.sync_timer, nyquist_interval_ms(self))
        configure_precise_timer(self._reverse_shuttle_timer, frame_interval_ms(self))
        self._emit_min_interval_sec = emit_period_sec(self)

    def _sync_audio_loop(self):
        if not self.audio_engine.is_loaded:
            return
        if getattr(self.timeline_canvas, "_is_scrubbing_playhead", False):
            return
        import time
        raw_pos_f = self.audio_engine.get_position_ms_f()
        raw_pos = int(round(raw_pos_f))
        dur = self.audio_engine.real_duration_ms
        now = time.perf_counter()

        if self.is_playing:
            speed_scale = max(1.0, abs(self._shuttle_rate))
            dt_ms = max(0.0, min(250.0, (now - self._last_frame_perf) * 1000.0)) * speed_scale
            self._last_frame_perf = now
            if getattr(self.audio_engine, "_use_pcm", False):
                # PcmAudioPlayer.position_ms_f() đã tự khoá pha đơn điệu theo đồng hồ WASAPI
                self._smooth_pos_ms = raw_pos_f
                self._last_raw_pos = raw_pos
                self._last_sync_perf_time = now
                pos_f = min(float(dur), max(0.0, raw_pos_f))
                pos = int(round(pos_f))
            else:
                # Đồng hồ kim kiểu PLL: kim tiến liên tục theo perf_counter nhân hệ số tốc độ, hệ số này tự hiệu chỉnh
                # theo mốc QMediaPlayer. Đo thực tế: sau mỗi lần tua Qt phát chỉ ~0.85-0.9x trong 4-5s rồi mới về 1.0x;
                # kiểu cũ (chạy cứng 1.0x rồi kéo về/đứng chờ) làm kim đứng-chạy giật cục. Giờ kim đổi tốc độ mượt
                # theo trình phát, không nhảy, không lùi; chỉ bắt thẳng khi lệch quá lớn (tua, kẹt bộ giải mã).
                self._clock_locked = True
                rate = min(1.3, max(0.7, 1.0 + self._clock_rate_i))
                pred = self._smooth_pos_ms + dt_ms * rate
                if raw_pos != self._last_raw_pos:
                    first = not self._clock_have_sample
                    self._last_raw_pos = raw_pos
                    self._last_sync_perf_time = now
                    self._clock_have_sample = True
                    err = (raw_pos_f - pred) / speed_scale
                    if abs(err) > 250.0:
                        pred = raw_pos_f
                        self._clock_rate_i = 0.0
                    elif first and err > 0:
                        # Mốc đầu sau Play mà trình phát đã đi trước: khớp pha luôn (bước nhỏ, ngay lúc khởi động)
                        pred = raw_pos_f
                    else:
                        self._clock_rate_i = min(0.25, max(-0.25, self._clock_rate_i + err / 6000.0))
                        rate = min(1.3, max(0.7, 1.0 + self._clock_rate_i + err / 350.0))
                        pred = self._smooth_pos_ms + dt_ms * rate
                elif (now - self._last_sync_perf_time) > 0.12:
                    # Trình phát không trả mốc mới >120ms (khởi động/kẹt giải mã): kim dừng dần, không vượt quá 180ms
                    pred = max(self._smooth_pos_ms, min(pred, float(self._last_raw_pos) + 180.0 * speed_scale))
                self._smooth_pos_ms = min(float(dur), max(0.0, pred))
                pos_f = self._smooth_pos_ms
                pos = int(round(pos_f))
        else:
            self._smooth_pos_ms = raw_pos_f
            self._last_frame_perf = now
            pos_f = raw_pos_f
            pos = raw_pos

        if self.is_playing and self._play_around_end_ms is not None and (
            pos >= self._play_around_end_ms or self.audio_engine.reached_end
        ):
            ret_ms = self._play_around_return_ms
            self.pause(sync_canvas=False)
            if ret_ms is not None:
                self.seek(ret_ms)
            return

        if self.is_playing and self._play_in_out_range is not None:
            io_start, io_end = self._play_in_out_range
            if pos >= io_end or self.audio_engine.reached_end:
                if self.loop_enabled and io_end > io_start:
                    self._start_playback(io_start, rate=self._shuttle_rate, force_seek=True)
                    return
                self.pause(sync_canvas=False)
                self.seek(io_end)
                return

        if self.is_playing and dur > 0 and (pos >= dur or self.audio_engine.reached_end):
            if self.loop_enabled:
                self._start_playback(0, rate=self._shuttle_rate, force_seek=True)
                return
            self.pause(sync_canvas=False)
            pos = dur
            pos_f = float(dur)

        # Kim và toàn bộ tín hiệu đồng bộ (giờ, phụ đề, kịch bản) cập nhật ở nhịp >= 120Hz của màn hình
        light = self.is_playing and (now - self._last_emit_perf) < self._emit_min_interval_sec
        if self.is_playing:
            if (now - self._last_video_sync_perf) >= 0.20:
                self._last_video_sync_perf = now
                self.audio_engine.sync_video_frame(pos, True)
        elif pos != self._last_emitted_pos:
            self.audio_engine.sync_video_frame(pos, False)
        self.timeline_canvas.set_position(pos_f)
        if light:
            return
        self._last_emit_perf = now
        self._update_time_label(pos)
        if pos != self._last_emitted_pos:
            self._last_emitted_pos = pos
            self.playback_position_changed.emit(pos)

    def set_subtitle_blocks(self, blocks_data: list):
        self.timeline_canvas.set_subtitle_blocks(blocks_data)

    def set_cut_preview(self, preview: tuple[str, str, int] | None):
        self.timeline_canvas.set_cut_preview(preview)

    def set_highlight_range(self, start_ms: int, end_ms: int, auto_pan: bool = False):
        self.timeline_canvas.set_highlight_range(start_ms, end_ms, auto_pan=auto_pan)

    def clear_highlight_range(self):
        self.timeline_canvas.clear_highlight_range()

    def close_station(self):
        self.sync_timer.stop()
        self._reverse_shuttle_timer.stop()
        self._shuttle_rate = 1.0
        self._play_around_return_ms = None
        self._play_around_end_ms = None
        self._play_in_out_range = None
        self.audio_engine.close()
        if self._last_mixdown_wav:
            media_io.safe_remove(self._last_mixdown_wav)
            self._last_mixdown_wav = ""
        self.is_playing = False
        self._emit_playback_state(False)
        self._last_emitted_pos = -1
        self._wave_gen += 1
        self._complete_peaks.clear()
        self._inflight_peaks.clear()
        self._active_media_keys.clear()
        self._set_wave_status("")
        self.btn_play.setIcon(get_icon("play", "#ffffff", 14))
        self.btn_play.setObjectName("primaryButton")
        self.hide()
