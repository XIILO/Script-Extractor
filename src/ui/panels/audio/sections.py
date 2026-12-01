# -*- coding: utf-8 -*-
import html
import os
from PySide6.QtCore import Qt, QObject
from PySide6.QtWidgets import QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QCheckBox
from src.ui.icons import get_icon
from src.ui.theme_manager import theme
from src.core.utils import open_directory
from src.services.autoedit import config
from src.services.autoedit.media_utils import scan_folder, prepare_clean_sfx
from src.ui.components.collapsible_section import CollapsibleSection


class ClipAnalysisSection(QObject):
    """Section Phân tích clip: đo độ to, ồn nền, méo, lệch kênh của clip đã chọn và gợi ý xử lý trước khi tạo script."""
    def __init__(self, parent_widget=None):
        super().__init__(parent_widget)
        self.card = CollapsibleSection("Phân tích clip", card_style="datagrid")
        self._reports = []
        self._build_ui()
        # Kết quả là rich text tô màu theo theme: đổi theme thì vẽ lại cho đúng màu
        theme.theme_changed.connect(lambda *_: self._render())

    def _build_ui(self):
        root_lay = QVBoxLayout()
        root_lay.setContentsMargins(0, 0, 0, 0)
        root_lay.setSpacing(8)

        hint = QLabel("Đo các vấn đề hay làm Whisper nghe sai (ồn nền, méo, lệch kênh, âm lượng) "
                      "của các clip đang chọn trong Media Pool.")
        hint.setObjectName("settingsHint")
        hint.setWordWrap(True)
        root_lay.addWidget(hint)

        self.btn_analyze = QPushButton("Phân tích clip đã chọn")
        self.btn_analyze.setIcon(get_icon("waveform", "text_secondary", 13))
        self.btn_analyze.setFixedHeight(28)
        root_lay.addWidget(self.btn_analyze)

        self.lbl_result = QLabel()
        self.lbl_result.setWordWrap(True)
        self.lbl_result.setTextFormat(Qt.RichText)
        self.lbl_result.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.lbl_result.setVisible(False)
        root_lay.addWidget(self.lbl_result)

        self.card.set_settings_layout(root_lay)

    def set_running(self, running: bool):
        self.btn_analyze.setEnabled(not running)
        self.btn_analyze.setText("Đang phân tích..." if running else "Phân tích clip đã chọn")

    def show_reports(self, reports: list):
        self._reports = reports
        self._render()

    def _render(self):
        if not self._reports:
            self.lbl_result.setVisible(False)
            return
        muted, text = theme.color("text_muted"), theme.color("text")
        tone = {"warning": theme.color("warning"), "info": theme.color("primary"), "ok": theme.color("success")}
        parts = []
        for r in self._reports:
            chan = "mono" if r.channel_diff_db is None else f"{abs(r.channel_diff_db):.0f} dB"
            peak = "-" if r.true_peak_db is None else f"{r.true_peak_db:.1f} dBTP"
            cells = [("Độ to", f"{r.lufs:.1f} LUFS" if r.lufs is not None else "-"), ("Đỉnh", peak),
                     ("Ồn nền", f"{r.noise_floor_db:.0f} dB"), ("Giọng/nền", f"{r.snr_db:.0f} dB"),
                     ("Méo", f"{r.clipping_pct:.2f}%"), ("Lệch kênh", chan)]
            # Chỉ số nối thành 1 đoạn tự xuống dòng: panel hẹp, bảng nhiều cột bị bẻ chữ trong từng ô
            metrics = " &nbsp;·&nbsp; ".join(f"<span style='color:{muted}'>{k}</span>&nbsp;{v.replace(' ', '&nbsp;')}"
                                            for k, v in cells)
            tips = "".join(f"<div style='color:{tone[lvl]}; margin-top:2px'>&#9679; "
                           f"<span style='color:{text}'>{html.escape(msg)}</span></div>" for lvl, msg in r.advice)
            parts.append(f"<div style='margin-bottom:10px'><b style='color:{text}'>"
                         f"{html.escape(os.path.basename(r.path))}</b>"
                         f"<div style='color:{text}; margin-top:4px'>{metrics}</div>{tips}</div>")
        self.lbl_result.setText("".join(parts))
        self.lbl_result.setVisible(True)


class AsrPreprocessSection(QObject):
    """Section Tiền xử lý cho AI: lọc âm thanh trong RAM trước khi Whisper nghe, không sửa tệp media gốc.
    Lưu ngay vào cài đặt hệ thống khi bật/tắt; áp dụng cho cả trích xuất trong app lẫn Premiere gọi qua Local API."""
    # (thuộc tính SystemSettings, nhãn, mô tả)
    OPTIONS = (
        ("preprocess_loudnorm", "Cân bằng độ to",
         "Chỉ nên bật với clip thu quá nhỏ hoặc quá to/méo. Âm thanh chuẩn nên tắt để giữ nguyên chất lượng gốc cho AI."),
        ("preprocess_highpass", "Lọc tiếng ù trầm", "Bỏ âm dưới 80 Hz: tiếng điều hoà, gió, tay chạm mic."),
        ("preprocess_denoise", "Khử ồn nền", "Giảm tiếng xì đều phía sau giọng nói. Có thể làm méo giọng nếu ồn ít."),
    )

    def __init__(self, parent_widget=None):
        super().__init__(parent_widget)
        self.card = CollapsibleSection("Tiền xử lý cho AI", card_style="datagrid")
        self.checks: dict[str, QCheckBox] = {}
        self._build_ui()

    def _build_ui(self):
        from src.core.system_settings import SystemSettingsManager
        settings = SystemSettingsManager().settings
        root_lay = QVBoxLayout()
        root_lay.setContentsMargins(0, 0, 0, 0)
        root_lay.setSpacing(8)

        hint = QLabel("Lọc âm thanh trước khi AI nghe để tạo script chính xác hơn. Tệp media gốc và mốc thời gian "
                      "giữ nguyên.")
        hint.setObjectName("settingsHint")
        hint.setWordWrap(True)
        root_lay.addWidget(hint)

        for key, label, desc in self.OPTIONS:
            chk = QCheckBox(label)
            chk.setChecked(bool(getattr(settings, key)))
            chk.toggled.connect(lambda on, key=key: self._save(key, on))
            note = QLabel(desc)
            note.setObjectName("settingsHint")
            note.setWordWrap(True)
            note.setContentsMargins(24, 0, 0, 0)   # thẳng hàng với chữ của checkbox
            root_lay.addWidget(chk)
            root_lay.addWidget(note)
            self.checks[key] = chk

        self.card.set_settings_layout(root_lay)

    @staticmethod
    def _save(key: str, on: bool):
        from src.core.system_settings import SystemSettingsManager
        manager = SystemSettingsManager()
        setattr(manager.settings, key, on)
        manager.save()


class LoudnessNormSection(QObject):
    """Section Chuẩn hóa âm lượng: đưa độ to các clip đang chọn về cùng mức (EBU R128, xem audio/normalizer)."""
    def __init__(self, setup_ctrl_fn, create_form_fn, parent_widget=None):
        super().__init__(parent_widget)
        self._setup_ctrl = setup_ctrl_fn
        self._create_form = create_form_fn
        self.card = CollapsibleSection("Chuẩn hóa âm lượng", card_style="datagrid")
        self._build_ui()

    def _build_ui(self):
        root_lay = QVBoxLayout()
        root_lay.setContentsMargins(0, 0, 0, 0)
        root_lay.setSpacing(8)

        desc = QLabel("Đưa độ to các clip đang chọn về -16 LUFS, đỉnh không vượt -1,5 dB. Chỉ chỉnh âm lượng: "
                      "giữ nguyên độ dài, số kênh và chất âm để ghép lại khớp hình. "
                      "Xuất <tên>_norm.wav cạnh media gốc.")
        desc.setObjectName("settingsHint")
        desc.setWordWrap(True)
        root_lay.addWidget(desc)

        self.btn_norm_media = QPushButton()
        self.btn_norm_media.setFixedHeight(28)
        root_lay.addWidget(self.btn_norm_media)

        self.card.set_settings_layout(root_lay)
        self.set_running(False)

    def set_running(self, running: bool):
        self.btn_norm_media.setText("Hủy chuẩn hóa" if running else "Chuẩn hóa clip đã chọn")
        self.btn_norm_media.setIcon(get_icon("stop" if running else "sparkles", "text_secondary", 13))


class VocalSeparationSection(QObject):
    """Section Tách giọng: tách lời nói khỏi nhạc nền cho các clip đang chọn (model MDX-Net chạy CPU)."""
    def __init__(self, setup_ctrl_fn, create_form_fn, parent_widget=None):
        super().__init__(parent_widget)
        self.card = CollapsibleSection("Tách giọng", card_style="datagrid")
        self._build_ui()

    def _build_ui(self):
        root_lay = QVBoxLayout()
        root_lay.setContentsMargins(0, 0, 0, 0)
        root_lay.setSpacing(8)

        hint = QLabel("Tách lời nói khỏi nhạc nền cho các clip đang chọn trong Media Pool. "
                      "Xuất 2 tệp cạnh media gốc: <tên>_vocals.wav và <tên>_music.wav.")
        hint.setObjectName("settingsHint")
        hint.setWordWrap(True)
        root_lay.addWidget(hint)

        self.btn_separate = QPushButton()
        self.btn_separate.setFixedHeight(28)
        root_lay.addWidget(self.btn_separate)

        self.chk_high_quality = QCheckBox("Chất lượng cao (chậm gấp đôi)")
        self.chk_high_quality.setToolTip("Chạy model thêm 1 lượt rồi lấy trung bình để giảm tiếng rè của model")
        root_lay.addWidget(self.chk_high_quality)

        self.lbl_model = QLabel()
        self.lbl_model.setObjectName("settingsHint")
        root_lay.addWidget(self.lbl_model)

        self.card.set_settings_layout(root_lay)
        self.set_running(False)
        self.refresh_model_status()

    def set_running(self, running: bool):
        self.btn_separate.setText("Hủy tách giọng" if running else "Tách giọng clip đã chọn")
        self.btn_separate.setIcon(get_icon("stop" if running else "waveform", "text_secondary", 13))
        self.chk_high_quality.setEnabled(not running)

    def refresh_model_status(self):
        from src.services import uvr_model_store
        self.lbl_model.setText("Model: đã sẵn sàng" if uvr_model_store.is_available()
                               else "Model: chưa tải (66,8 MB, tải khi dùng lần đầu)")


class SfxEngineSection(QObject):
    """Section Xử lý & Quản lý Thư viện SFX."""
    def __init__(self, setup_ctrl_fn, create_form_fn, parent_widget=None):
        super().__init__(parent_widget)
        self._setup_ctrl = setup_ctrl_fn
        self._create_form = create_form_fn
        self.card = CollapsibleSection("Kho SFX", has_switch=True, is_enabled=False, card_style="datagrid")
        self._build_ui()

    def _build_ui(self):
        root_lay = QVBoxLayout()
        root_lay.setContentsMargins(0, 0, 0, 0)
        root_lay.setSpacing(8)

        self.lbl_sfx_count = QLabel("Đang quét thư mục SFX...")
        self.lbl_sfx_count.setStyleSheet("color: #292524; font-weight: 600; font-size: 12px;")
        root_lay.addWidget(self.lbl_sfx_count)

        hint = QLabel("Tự động gọt khoảng lặng đầu/cuối (Transient alignment) và đưa mức đỉnh về -1.0 dBFS để nổ hiệu ứng đúng nhịp kịch bản.")
        hint.setStyleSheet("color: #78716C; font-size: 11px;")
        hint.setWordWrap(True)
        root_lay.addWidget(hint)

        btn_box = QHBoxLayout()
        btn_box.setSpacing(8)

        self.btn_batch_norm = QPushButton("Chuẩn hóa toàn bộ SFX")
        self.btn_batch_norm.setIcon(get_icon("zap", "text_secondary", 13))
        self.btn_batch_norm.setFixedHeight(28)
        self.btn_batch_norm.setToolTip("Quét và dọn sạch toàn bộ tệp trong assets/sfx")
        btn_box.addWidget(self.btn_batch_norm, 1)

        self.btn_open_folder = QPushButton()
        self.btn_open_folder.setIcon(get_icon("folder_open", "#48484a", 13))
        self.btn_open_folder.setFixedSize(28, 28)
        self.btn_open_folder.setToolTip("Mở thư mục SFX trên máy")
        self.btn_open_folder.setCursor(Qt.PointingHandCursor)
        self.btn_open_folder.clicked.connect(lambda: open_directory(os.path.join(config.ASSETS_DIR, "sfx")))
        btn_box.addWidget(self.btn_open_folder)

        root_lay.addLayout(btn_box)
        self.card.set_settings_layout(root_lay)
        self.refresh_stats()

    def refresh_stats(self):
        sfx_files = scan_folder("sfx", include_temp=False)
        self.lbl_sfx_count.setText(f"Thư viện hiện tại: {len(sfx_files)} tệp âm thanh")
