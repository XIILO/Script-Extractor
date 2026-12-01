# -*- coding: utf-8 -*-
import os
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QPushButton,
    QFrame, QScrollArea, QSizePolicy
)
from src.ui.icons import get_icon
from src.ui.components.tool_group import ToolGroup
from src.ui.panels.base_panel import BaseConfigPanel
from src.core.event_bus import event_bus
from src.core.logger import logger
from src.core.utils import open_directory
from src.services.autoedit import config
from src.services.autoedit.media_utils import scan_folder, prepare_clean_sfx
import threading
from PySide6.QtWidgets import QMessageBox
from src.ui.background import run_in_background
from src.ui.panels.audio.sections import (AsrPreprocessSection, ClipAnalysisSection, LoudnessNormSection,
                                         SfxEngineSection, VocalSeparationSection)


class AudioPanel(BaseConfigPanel):
    """Phân hệ Quản lý & Xử lý Âm thanh Studio đạt chuẩn Apple HIG / Studio NLE."""

    def __init__(self, media_studio=None, queue_manager=None, queue_panel=None, parent=None):
        super().__init__(parent)
        self.media_studio = media_studio
        self.queue_manager = queue_manager
        self.queue_panel = queue_panel
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self._build_ui()

    def _setup_control(self, widget):
        return self.setup_control(widget)

    def _create_form_layout(self):
        lay = self.create_form_layout()
        # Triệt tiêu margin của Form để giao toàn quyền cho Card cha
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setVerticalSpacing(12)
        lay.setHorizontalSpacing(12)
        return lay

    def _build_ui(self):
        # Nút icon dùng style chung QPushButton#actionBtn trong theme.py

        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        # 1. TOP TOOLBAR
        self.top_bar = QFrame(self)
        self.top_bar.setProperty("class", "studio-toolbar")
        self.top_bar.setFixedHeight(42)
        top_lay = QHBoxLayout(self.top_bar)
        top_lay.setContentsMargins(16, 0, 16, 0)
        top_lay.setSpacing(8)

        # LEFT TOOLBOX
        self.btn_open_folder = QPushButton(self.top_bar)
        self.btn_open_folder.setObjectName("actionBtn")
        self.btn_open_folder.setIcon(get_icon("folder_open", "#48484a", 16))
        self.btn_open_folder.setFixedSize(32, 32)
        self.btn_open_folder.setCursor(Qt.PointingHandCursor)
        self.btn_open_folder.setToolTip("Mở thư mục SFX trên máy")
        self.btn_open_folder.clicked.connect(lambda: open_directory(os.path.join(config.ASSETS_DIR, "sfx")))

        self.btn_norm_media = QPushButton(self.top_bar)
        self.btn_norm_media.setObjectName("actionBtn")
        self.btn_norm_media.setIcon(get_icon("sparkles", "text_secondary", 16))
        self.btn_norm_media.setFixedSize(32, 32)
        self.btn_norm_media.setCursor(Qt.PointingHandCursor)
        self.btn_norm_media.setToolTip("Chuẩn hóa độ to -16 LUFS cho các clip đang chọn")
        self.btn_norm_media.clicked.connect(self._action_normalize_selected_clips)

        self.btn_batch_norm = QPushButton(self.top_bar)
        self.btn_batch_norm.setObjectName("actionBtn")
        self.btn_batch_norm.setIcon(get_icon("zap", "#48484a", 16))
        self.btn_batch_norm.setFixedSize(32, 32)
        self.btn_batch_norm.setCursor(Qt.PointingHandCursor)
        self.btn_batch_norm.setToolTip("Cắt khoảng lặng & chuẩn hóa mức đỉnh cho toàn bộ thư viện SFX")
        self.btn_batch_norm.clicked.connect(self._batch_normalize_all_sfx)

        top_lay.addWidget(ToolGroup(self.btn_open_folder, self.btn_norm_media, self.btn_batch_norm, parent=self.top_bar))
        top_lay.addStretch(1)

        # RIGHT TOOLBOX
        right_lay = QHBoxLayout()
        right_lay.setSpacing(8)

        self.btn_reset_all = QPushButton(self.top_bar)
        self.btn_reset_all.setObjectName("actionBtn")
        self.btn_reset_all.setIcon(get_icon("refresh_cw", "#48484a", 16))
        self.btn_reset_all.setFixedSize(32, 32)
        self.btn_reset_all.setCursor(Qt.PointingHandCursor)
        self.btn_reset_all.setToolTip("Quét lại thư viện SFX")
        self.btn_reset_all.clicked.connect(self._action_refresh_sfx)
        right_lay.addWidget(ToolGroup(self.btn_reset_all, parent=self.top_bar))

        top_lay.addLayout(right_lay)
        main_layout.addWidget(self.top_bar)

        # Toolbar divider
        self.toolbar_divider = QFrame(self)
        self.toolbar_divider.setFixedHeight(1)
        self.toolbar_divider.setStyleSheet("background-color: rgba(0, 0, 0, 0.08); border: none; margin: 0px;")
        self.toolbar_divider.hide()  # toolbar đã có viền đáy trong QSS; thêm vạch này thành 2 đường kẻ

        # 2. SCROLL AREA
        self.scroll_area = QScrollArea(self)
        self.scroll_area.setObjectName("audioScrollArea")
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.NoFrame)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll_area.setStyleSheet("QWidget#qt_scrollarea_viewport { border-bottom-left-radius: 8px; border-bottom-right-radius: 8px; }")

        self.content_widget = QWidget()
        self.content_widget.setObjectName("scrollContent")
        # Dọc Minimum: QScrollArea (widgetResizable) không được ép nội dung thấp hơn sizeHint, nếu không các nhãn
        # tự xuống dòng bị cắt chữ khi trang dài hơn khung nhìn (phải cuộn thay vì nén)
        self.content_widget.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Minimum)
        self.layout_content = QVBoxLayout(self.content_widget)
        # Section nối liền nhau (ngăn bằng đường kẻ đáy), giống panel Dựng phim: không khe hở giữa các thẻ
        self.layout_content.setContentsMargins(0, 0, 0, 16)
        self.layout_content.setSpacing(0)

        # VAD đã chuyển sang Cấu hình AI (tham số của model); trang này chỉ còn xử lý âm thanh cho đầu ra
        # Section 0: Phân tích clip (đứng đầu: đo trước rồi mới quyết định xử lý gì)
        self.sec_analysis = ClipAnalysisSection(self)
        self.sec_analysis.btn_analyze.clicked.connect(self._action_analyze_clips)
        self.layout_content.addWidget(self.sec_analysis.card)

        # Section 0b: Tiền xử lý cho AI (ngay sau phân tích: đọc gợi ý xong bật lọc tương ứng)
        self.sec_preprocess = AsrPreprocessSection(self)
        self.layout_content.addWidget(self.sec_preprocess.card)

        # Section 1: Loudness Normalization
        self.sec_norm = LoudnessNormSection(self._setup_control, self._create_form_layout, self)
        self.sec_norm.btn_norm_media.clicked.connect(self._action_normalize_selected_clips)
        self.layout_content.addWidget(self.sec_norm.card)
        self._norm_cancel: threading.Event | None = None

        # Section 2: Tách giọng
        self.sec_vocal = VocalSeparationSection(self._setup_control, self._create_form_layout, self)
        self.sec_vocal.btn_separate.clicked.connect(self._action_vocal_separation)
        self.layout_content.addWidget(self.sec_vocal.card)
        self._vocal_cancel: threading.Event | None = None

        # Section 3: SFX Library
        self.sec_sfx = SfxEngineSection(self._setup_control, self._create_form_layout, self)
        self.sec_sfx.btn_batch_norm.clicked.connect(self._batch_normalize_all_sfx)
        self.layout_content.addWidget(self.sec_sfx.card)

        self.layout_content.addStretch(1)
        self.scroll_area.setWidget(self.content_widget)
        main_layout.addWidget(self.scroll_area, 1)

        self.normalize_form_label_widths(self.content_widget)

    def _action_refresh_sfx(self):
        self.sec_sfx.refresh_stats()
        event_bus.notify.emit("info", "Đã quét lại thư viện SFX.", 2000)

    def _target_paths(self) -> list:
        """Đường dẫn các clip đang chọn trong Media Pool còn tồn tại; báo nhắc nếu chưa chọn clip nào."""
        paths = []
        if self.queue_panel:
            paths = [it.data(0, Qt.UserRole) for it in self.queue_panel.tree_widget.get_target_action_items()
                     if it.data(0, Qt.UserRole)]
            paths = [p for p in paths if os.path.isfile(p)]
        if not paths:
            event_bus.notify.emit("warning", "Vui lòng chọn ít nhất 1 clip trong Media Pool!", 2500)
        return paths

    # ------------------------------------------------------------------ Phân tích clip
    def _action_analyze_clips(self):
        paths = self._target_paths()
        if not paths:
            return
        from src.audio import clip_analyzer
        self.sec_analysis.set_running(True)

        def job():
            reports = []
            for k, src in enumerate(paths, 1):
                name = os.path.basename(src)
                reports.append(clip_analyzer.analyze(
                    src, on_progress=lambda f, k=k, name=name: event_bus.activity.emit(
                        f"Phân tích {k}/{len(paths)}: {name}", int(f * 100))))
            return reports

        def finish():
            self.sec_analysis.set_running(False)
            event_bus.activity.emit("", 0)

        def on_done(reports):
            finish()
            self.sec_analysis.show_reports(reports)

        def on_error(err):
            finish()
            event_bus.notify.emit("error", f"Phân tích clip thất bại: {err}", 5000)

        event_bus.activity.emit("Đang phân tích clip...", -1)
        run_in_background(job, on_done, on_error)

    # ------------------------------------------------------------------ Tách giọng
    def _action_vocal_separation(self):
        if self._vocal_cancel is not None:
            # Đang chạy: nút đóng vai trò Hủy (dừng sau đoạn đang xử lý, không để lại tệp dở)
            self._vocal_cancel.set()
            return
        paths = self._target_paths()
        if not paths:
            return

        from src.services import uvr_model_store
        from src.audio import vocal_separator
        need_download = not uvr_model_store.is_available()
        if need_download and QMessageBox.question(
                self, "Tải model tách giọng",
                "Cần tải model tách giọng Kim_Vocal_2 (66,8 MB) từ kho chính thức của Ultimate Vocal Remover "
                "trên GitHub. Chỉ tải 1 lần.\n\nTải ngay?") != QMessageBox.Yes:
            return
        existing = [o for p in paths for o in vocal_separator.output_paths(p) if os.path.exists(o)]
        if existing and QMessageBox.question(
                self, "Ghi đè tệp", f"Đã có {len(existing)} tệp kết quả từ lần tách trước. Ghi đè?") != QMessageBox.Yes:
            return

        high_quality = self.sec_vocal.chk_high_quality.isChecked()
        cancel = self._vocal_cancel = threading.Event()
        self.sec_vocal.set_running(True)

        def job():
            # Chạy nền: chỉ IO/tính toán, báo tiến trình qua event_bus (tự chuyển về GUI thread)
            if need_download:
                uvr_model_store.download(
                    lambda f: event_bus.activity.emit(f"Đang tải model tách giọng... {f * 100:.0f}%", int(f * 100)),
                    cancel)
            done = []
            for k, src in enumerate(paths, 1):
                name = os.path.basename(src)
                vocals, music = vocal_separator.output_paths(src)
                vocal_separator.separate_file(
                    uvr_model_store.model_path(), src, vocals, music, high_quality,
                    lambda f, k=k, name=name: event_bus.activity.emit(
                        f"Tách giọng {k}/{len(paths)}: {name}", int(f * 100)),
                    cancel)
                done.append(vocals)
            return done

        def finish():
            self._vocal_cancel = None
            self.sec_vocal.set_running(False)
            self.sec_vocal.refresh_model_status()
            event_bus.activity.emit("", 0)

        def on_done(done):
            finish()
            event_bus.notify.emit("success", f"Đã tách giọng {len(done)} clip. Tệp nằm cạnh media gốc.", 4000)
            open_directory(done[0])

        def on_error(err):
            finish()
            if isinstance(err, (vocal_separator.SeparationCancelled, uvr_model_store.DownloadCancelled)):
                event_bus.notify.emit("info", "Đã hủy tách giọng.", 2500)
            else:
                event_bus.notify.emit("error", f"Tách giọng thất bại: {err}", 5000)

        event_bus.activity.emit("Đang chuẩn bị tách giọng...", -1)
        run_in_background(job, on_done, on_error)

    # ------------------------------------------------------------------ Chuẩn hóa âm lượng
    def _action_normalize_selected_clips(self):
        if self._norm_cancel is not None:
            # Đang chạy: nút đóng vai trò Hủy (không để lại tệp dở)
            self._norm_cancel.set()
            return
        paths = self._target_paths()
        if not paths:
            return

        from src.audio import normalizer
        existing = [normalizer.output_path(p) for p in paths if os.path.exists(normalizer.output_path(p))]
        if existing and QMessageBox.question(
                self, "Ghi đè tệp", f"Đã có {len(existing)} tệp _norm.wav từ lần trước. Ghi đè?") != QMessageBox.Yes:
            return

        cancel = self._norm_cancel = threading.Event()
        self.sec_norm.set_running(True)

        def job():
            done = []
            for k, src in enumerate(paths, 1):
                name = os.path.basename(src)
                dst = normalizer.output_path(src)
                gain = normalizer.normalize_file(
                    src, dst, lambda f, k=k, name=name: event_bus.activity.emit(
                        f"Chuẩn hóa {k}/{len(paths)}: {name}", int(f * 100)), cancel)
                logger.info(f"[NORMALIZE] {name}: chỉnh {gain:+.1f} dB -> {dst}")
                done.append(dst)
            return done

        def finish():
            self._norm_cancel = None
            self.sec_norm.set_running(False)
            event_bus.activity.emit("", 0)

        def on_done(done):
            finish()
            event_bus.notify.emit("success", f"Đã chuẩn hóa {len(done)} clip. Tệp nằm cạnh media gốc.", 4000)
            open_directory(done[0])

        def on_error(err):
            finish()
            if isinstance(err, normalizer.NormalizeCancelled):
                event_bus.notify.emit("info", "Đã hủy chuẩn hóa.", 2500)
            else:
                event_bus.notify.emit("error", f"Chuẩn hóa thất bại: {err}", 5000)

        event_bus.activity.emit("Đang đo độ to clip...", -1)
        run_in_background(job, on_done, on_error)

    def _batch_normalize_all_sfx(self):
        sfx_files = scan_folder("sfx", include_temp=False)
        if not sfx_files:
            event_bus.notify.emit("warning", "Thư mục assets/sfx chưa có tệp âm thanh nào!", 2500)
            return
        success_count = 0
        for f in sfx_files:
            raw_p = os.path.join(config.ASSETS_DIR, "sfx", f)
            clean_p = prepare_clean_sfx(raw_p)
            if clean_p and os.path.isfile(clean_p):
                success_count += 1
        self.sec_sfx.refresh_stats()
        event_bus.notify.emit("success", f"Đã chuẩn hóa hoàn tất {success_count}/{len(sfx_files)} tệp SFX sạch!", 3500)
