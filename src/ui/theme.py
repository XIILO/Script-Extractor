# -*- coding: utf-8 -*-
"""
Claude-Inspired Desert Theme (Warm Sandstone & Terracotta Engine)
================================================================================
- Tone chủ đạo: F3F1EB (Beige ấm), trắng giấy (FFFFFF), chữ than (292524).
- Accent: D97757 (Đất nung / Terracotta đặc trưng).
- Viền mềm: E5E1D8 tạo cảm giác như giấy, không gắt mắt.
================================================================================
"""

APP_QSS = """
/* --- 1. SÀN NỀN TỔNG THỂ (CANVAS LAYER - COMPACT DENSITY) --- */
QMainWindow, QDialog {
    background-color: #F3F1EB;
    color: #292524;
}

QWidget {
    color: #292524;
    font-family: -apple-system, BlinkMacSystemFont, "SF Pro Text", "SF Pro Display", "Segoe UI Variable Text", "Segoe UI", Inter, sans-serif;
    font-size: 12px;
    font-weight: 400;
}

QWidget#centralWidget,
QSplitter,
QScrollArea,
QScrollArea > QWidget {
    background-color: #F3F1EB;
}

QSplitter::handle {
    background-color: transparent;
}

/* --- 1.1 TYPOGRAPHY HIERARCHY (COMPACT SCALE) --- */
QLabel#h1, QLabel#heading1, QLabel[role="h1"] {
    font-size: 15px;
    font-weight: 700;
    color: #292524;
    letter-spacing: -0.2px;
    padding: 1px 0px;
}

QLabel#h2, QLabel#heading2, QLabel[role="h2"] {
    font-size: 13px;
    font-weight: 600;
    color: #292524;
    letter-spacing: -0.1px;
    padding: 1px 0px;
}

QLabel#h3, QLabel#heading3, QLabel[role="h3"] {
    font-size: 12px;
    font-weight: 600;
    color: #292524;
}

QLabel#body, QLabel[role="body"] {
    font-size: 12px;
    font-weight: 400;
    color: #292524;
}

QLabel#muted, QLabel#caption, QLabel[role="muted"] {
    font-size: 11px;
    font-weight: 400;
    color: #78716C;
}

QLabel#accentText, QLabel[role="accent"] {
    font-size: 12px;
    font-weight: 600;
    color: #D97757;
}

/* --- 2. CARD SECTIONS & CONTAINER PANELS (SURFACE LAYER) --- */
QFrame#cardFrame,
QFrame#mediaStudioContainer,
QFrame#toolboxCard,
QFrame#waveCard {
    background-color: #FFFFFF;
    border: 1px solid #E5E1D8;
    border-radius: 12px;
}

/* Panels & ScrollAreas: Nền trắng sạch, không viền thừa, chống lòi màu nền (Bleeding) */
WhisperPanel,
ScriptEditorPanel,
AutoEditStudioPanel,
AudioPanel,
QFrame#datagridSection {
    background-color: #FFFFFF;
    border: none;
    border-radius: 0px;
}

QScrollArea,
QScrollArea > QWidget,
QScrollArea::viewport,
QWidget#scrollContent {
    background-color: transparent;
    border: none;
}

/* Toolbars (Dynamic Class): Kẻ viền đáy phân tách với nội dung */
*[class="studio-toolbar"] {
    background-color: transparent;
    border: none;
    border-bottom: 1px solid #E5E1D8;
    border-top-left-radius: 12px;
    border-top-right-radius: 12px;
    border-bottom-left-radius: 0px;
    border-bottom-right-radius: 0px;
}

QFrame#datagridSection QPushButton#accordionHeader {
    background-color: transparent;
    border: none;
    border-bottom: 1px solid #E5E1D8;
    border-radius: 0px;
}

QFrame#datagridSection QPushButton#accordionHeader:hover {
    background-color: #F7F5F0;
}

QFrame#videoPreviewFrame {
    background-color: #1C1917;
    border: none;
    border-radius: 8px;
}

QWidget#videoSurface {
    background-color: #1C1917;
    border: none;
    border-radius: 8px;
}

QWidget#videoPlaceholder {
    background-color: #1C1917;
    border: none;
    border-radius: 8px;
}

QLabel#videoPlaceholderText {
    color: #78716C;
    font-size: 12px;
    font-weight: 500;
    line-height: 1.4;
}

QLabel#videoSubtitleOverlay {
    background-color: rgba(28, 25, 23, 0.88);
    color: #FFFFFF;
    font-size: 15px;
    font-weight: 600;
    line-height: 1.4;
    padding: 6px 14px;
    border: none;
    border-radius: 6px;
}

QLabel#audioTimeBadge {
    color: #292524;
    background-color: #F7F5F0;
    border: 1px solid #E5E1D8;
    border-radius: 6px;
    padding: 2px 8px;
    font-family: -apple-system, SF Pro Text, Consolas, monospace;
    font-size: 12px;
    font-weight: 600;
}

QLabel#cardHeaderTitle {
    color: #292524;
    font-size: 13px;
    font-weight: 600;
    padding: 2px 0px;
}

QGroupBox {
    /* Nhóm cài đặt = thẻ (level 1); tiêu đề là chữ section nằm phía trên thẻ */
    background-color: @{surface};
    border: 1px solid @{outline_variant};
    border-radius: 8px;
    margin-top: 24px;
    margin-bottom: 0px;
    padding: 12px 12px 8px 12px;
}

QGroupBox::title {
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 2px;
    top: 0px;
    padding: 0px 0px 6px 0px;
    color: @{text};
    font-size: 13px;
    font-weight: 600;
    background-color: transparent;
    border: none;
}

QPushButton#accordionHeader {
    background-color: transparent;
    color: #292524;
    border: none;
    border-bottom: 1px solid #E5E1D8; /* Nối dài line chạy kịch viền ngang */
    border-radius: 0px; /* Hủy bo góc header để sát mép Card */
    padding: 8px 10px; /* Thêm không gian thở */
    font-weight: 600;
    font-size: 12px;
    text-align: left;
}

QPushButton#accordionHeader[expanded="true"] {
    border-bottom: 1px solid #F7F5F0; /* Mờ line khi thẻ mở rộng */
    border-radius: 0px;
}

QPushButton#accordionHeader:hover {
    background-color: #F7F5F0;
}

QPushButton#accordionHeader:pressed {
    background-color: #EAE6DF;
}

/* --- 3. FORM LABELS (COMPACT) --- */
QFormLayout QLabel {
    color: #57534E;
    font-size: 11px;
    font-weight: 500;
}

QFormLayout QLabel:disabled {
    color: #A8A296;
}

/* --- 4. CHECKBOX (COMPACT) --- */
QCheckBox {
    color: #292524;
    spacing: 5px;
    min-height: 16px;
    font-weight: 450;
    font-size: 11px;
}

QCheckBox:disabled {
    color: #A8A296;
}

QCheckBox::indicator, QTreeView::indicator, QTreeWidget::indicator, QListView::indicator, QTableView::indicator {
    width: 14px;
    height: 14px;
    border: 1px solid @{outline};
    border-radius: 3px;
    background-color: @{surface};
}

QCheckBox::indicator:hover, QTreeView::indicator:hover, QTreeWidget::indicator:hover {
    border-color: @{primary};
}

QCheckBox::indicator:checked, QTreeView::indicator:checked, QTreeWidget::indicator:checked,
QListView::indicator:checked, QTableView::indicator:checked {
    border-color: @{primary};
    background-color: @{primary};
    image: url(@{check_icon});
}

QCheckBox::indicator:disabled, QTreeView::indicator:disabled {
    border-color: @{outline_variant};
    background-color: @{surface_low};
}

/* --- 5. HỆ THỐNG NÚT BẤM (COMPACT) --- */
QPushButton, QToolButton {
    background-color: #EAE6DF;
    border: 1px solid #DFDACF;
    border-radius: 6px;
    color: #292524;
    padding: 3px 10px;
    font-weight: 600;
    font-size: 12px;
    min-height: 20px;
    outline: none;
}

QPushButton:hover, QToolButton:hover {
    background-color: #DFDACF;
    border-color: #D6D0C4;
    color: #292524;
}

QPushButton:pressed, QToolButton:pressed {
    background-color: #D4CEBF;
    color: #292524;
}

QPushButton:focus, QToolButton:focus {
    outline: none;
}

QPushButton:checked, QToolButton:checked {
    background-color: #DFDACF;
    color: #292524;
    font-weight: 600;
    border-color: #D6D0C4;
}

QPushButton:checked:focus, QToolButton:checked:focus {
    outline: none;
}

QPushButton:checked:hover, QToolButton:checked:hover {
    background-color: #D4CEBF;
}

QPushButton:disabled, QToolButton:disabled {
    background-color: #F3F1EB;
    color: #A8A296;
    border-color: #E5E1D8;
}

QPushButton#actionBtn {
    padding: 4px;
    min-width: 20px;
    border-radius: 6px;
    background-color: #F7F5F0; /* Tăng nhận diện viền nút trên nền trắng */
    border: 1px solid #E5E1D8;
}
QPushButton#actionBtn:hover {
    background-color: #EAE6DF;
    border-color: #DFDACF;
}
QPushButton#actionBtn:pressed {
    background-color: #D4CEBF;
}
QPushButton#actionBtn:disabled {
    background-color: transparent;
    border-color: transparent;
    color: #A8A296;
}

/* Primary Accent Button: Terracotta / Desert Clay (Compact) */
QPushButton#primaryButton, QToolButton#primaryButton {
    background-color: #D97757;
    border: none;
    border-radius: 6px;
    color: #FFFFFF;
    font-weight: 600;
    font-size: 12px;
    padding: 3px 10px;
    outline: none;
}

QPushButton#primaryButton:hover, QToolButton#primaryButton:hover {
    background-color: #C46446;
    color: #FFFFFF;
}

QPushButton#primaryButton:pressed, QToolButton#primaryButton:pressed {
    background-color: #A65237;
    color: #FFFFFF;
}

QPushButton#primaryButton:focus, QToolButton#primaryButton:focus {
    background-color: #D97757;
    color: #FFFFFF;
    outline: none;
}

QPushButton#primaryButton:disabled, QToolButton#primaryButton:disabled {
    background-color: #EAE6DF;
    color: #A8A296;
}

/* --- 6. VÙNG NHẬP LIỆU & CONTROLS (COMPACT) --- */
/* Nổi bật sắc nét trên nền trắng: Viền xám ấm #D6D0C4, nền kem cát #F7F5F0, bo góc 5px */
QLineEdit, QTextEdit, QPlainTextEdit, QComboBox, QSpinBox, QDoubleSpinBox {
    background-color: #F7F5F0;
    border: 1px solid #D6D0C4;
    border-radius: 6px;
    color: #292524;
    min-height: 22px;
    padding: 2px 5px;
    selection-background-color: #EAE6DF;
    selection-color: #292524;
    font-size: 11px;
    outline: none;
}

QLineEdit:hover, QTextEdit:hover, QPlainTextEdit:hover, QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover {
    background-color: #FFFFFF;
    border-color: #C4BEB2;
}

QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {
    background-color: #FFFFFF;
    border: 1.5px solid #D97757;
    outline: none;
}

QLineEdit:disabled, QTextEdit:disabled, QPlainTextEdit:disabled,
QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {
    background-color: #F3F1EB;
    color: #A8A296;
    border-color: #E5E1D8;
}

QComboBox {
    padding-right: 8px;
}

QComboBox::drop-down {
    width: 0px;
    height: 0px;
    border: none;
    background: transparent;
}

QComboBox::down-arrow {
    image: none;
    width: 0px;
    height: 0px;
}

QComboBox QAbstractItemView {
    background-color: #FFFFFF;
    border: 1px solid #D6D0C4;
    border-radius: 8px;
    selection-background-color: #F7F5F0;
    selection-color: #292524;
    padding: 3px;
    font-size: 12px;
    outline: none;
}

QSpinBox, QDoubleSpinBox {
    padding-right: 8px;
}

QSpinBox::up-button, QDoubleSpinBox::up-button,
QSpinBox::down-button, QDoubleSpinBox::down-button {
    width: 0px;
    height: 0px;
    border: none;
    background: transparent;
}

QSpinBox::up-arrow, QDoubleSpinBox::up-arrow,
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {
    image: none;
    width: 0px;
    height: 0px;
}

/* Volume Sliders */
QSlider::groove:horizontal {
    height: 4px;
    background: #E5E1D8;
    border-radius: 2px;
}

QSlider::sub-page:horizontal {
    background: #D97757;
    border-radius: 2px;
}

QSlider::handle:horizontal {
    /* Núm màu nhấn + viền màu bề mặt: thấy rõ trên cả theme sáng lẫn tối (núm trắng biến mất trên nền tối) */
    background: @{primary};
    border: 2px solid @{surface};
    width: 12px;
    margin-top: -5px;
    margin-bottom: -5px;
    border-radius: 7px;
}

QSlider::handle:horizontal:hover {
    background: @{primary_hover};
}

/* --- 7. BẢNG HÀNG ĐỢI & DANH SÁCH --- */
QTreeWidget, QListWidget, QTableWidget {
    background-color: transparent;
    border: none; /* Triệt tiêu cái vệt ngang của Table */
    border-radius: 12px; /* Đồng tâm */
    outline: none;
    font-size: 12px;
}

QTreeWidget::viewport, QListWidget::viewport, QTableWidget::viewport {
    border-radius: 12px;
    background-color: transparent;
}

QHeaderView::section {
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #F7F5F0, stop:1 #FFFFFF);
    color: #57534E;
    padding: 3px 6px;
    border: none;
    font-weight: 600;
    font-size: 11px;
    text-transform: uppercase;
    letter-spacing: 0.3px;
    text-align: left;
}

QTreeWidget::item, QListWidget::item, QTableWidget::item {
    padding: 3px 6px;
    border: none;
    color: #292524;
    border-radius: 0px;
}

QTreeWidget::item:hover, QListWidget::item:hover, QTableWidget::item:hover {
    background-color: #F7F5F0;
    color: #292524;
}

QTreeWidget::item:selected, QListWidget::item:selected, QTableWidget::item:selected,
QTreeWidget::item:selected:active, QListWidget::item:selected:active, QTableWidget::item:selected:active,
QTreeWidget::item:selected:!active, QListWidget::item:selected:!active, QTableWidget::item:selected:!active {
    background-color: #EAE6DF;
    color: #292524;
    font-weight: 600;
}

/* --- 8. THANH CUỘN SIÊU MẢNH --- */
QScrollBar:vertical {
    background: transparent;
    width: 5px;
    margin: 0px;
    border: none;
}

VirtualListManager QScrollBar:vertical {
    width: 0px;
    background: transparent;
}

QScrollBar::handle:vertical {
    background: rgba(41, 37, 36, 0.20);
    min-height: 24px;
    border-radius: 2.5px;
}

QScrollBar::horizontal {
    background: transparent;
    height: 5px;
}

QScrollBar::handle:horizontal {
    background: rgba(41, 37, 36, 0.20);
    min-width: 24px;
    border-radius: 2.5px;
}

/* --- 9. TAB CONTAINER --- */
QTabWidget::pane {
    border: none;
    background-color: #FFFFFF; /* Khôi phục nền trắng làm Card nổi */
    border-radius: 12px; /* Bo góc đồng tâm hoàn hảo với lề 8px */
    margin-top: 0px;
    top: 0px;
}

QTabBar {
    background-color: transparent;
    border: none;
    padding: 0px;
    margin-bottom: 4px;
}

QTabBar::tab {
    background-color: #EAE6DF;
    color: #57534E;
    padding: 3px 10px;
    border: 1px solid #DFDACF;
    font-weight: 600;
    font-size: 12px;
}

QTabBar::tab:first {
    border-top-left-radius: 6px;
    border-bottom-left-radius: 6px;
    border-top-right-radius: 0px;
    border-bottom-right-radius: 0px;
}

QTabBar::tab:middle {
    border-radius: 0px;
    margin-left: -1px; 
}

QTabBar::tab:last {
    border-top-left-radius: 0px;
    border-bottom-left-radius: 0px;
    border-top-right-radius: 6px;
    border-bottom-right-radius: 6px;
    margin-left: -1px;
}

QTabBar::tab:only-one {
    border-radius: 6px;
    margin: 0px;
}

QTabBar::tab:hover:!selected {
    background-color: #DFDACF;
    color: #292524;
}

QTabBar::tab:selected {
    background-color: #FFFFFF;
    color: #D97757;
    border: 1px solid #D6D0C4;
}

/* --- 10. TIẾN ĐỘ XỬ LÝ --- */
QProgressBar {
    border: none;
    border-radius: 4px;
    background-color: #E5E1D8;
    text-align: center;
}

QProgressBar::chunk {
    background-color: #D97757;
    border-radius: 4px;
}

/* --- 11. THANH MENU HỆ THỐNG & POPUP MENU --- */
QMenuBar {
    /* Cùng tông "khung" với sidebar: tách khỏi vùng làm việc bằng chênh nền, không cần đường kẻ */
    background-color: @{background};
    color: #292524;
    border: none;
    font-size: 13px;
    font-weight: 450;
    padding: 3px 6px;
}

QMenuBar::item {
    background: transparent;
    padding: 4px 10px;
    border-radius: 6px;
    margin: 1px;
}

QMenuBar::item:selected, QMenuBar::item:hover {
    background-color: @{surface_high};
    color: #292524;
}

/* QMenu là con trực tiếp của QScrollArea (VD menu khối phụ đề của VirtualListManager) khớp luật
   "QScrollArea > QWidget { transparent }" ở trên, cụ thể hơn "QMenu" -> popup trong suốt, Windows vẽ thành nền đen */
QMenu,
QScrollArea > QMenu {
    background-color: #FFFFFF;
    border: 1px solid #E5E1D8;
    border-radius: 8px;
    padding: 4px;
    font-size: 12px;
}

QMenu::icon {
    width: 16px;
    height: 16px;
    margin-left: 10px;
}

QMenu::item {
    padding: 6px 36px 6px 32px; /* Định dạng 3 cột: Dành khoảng trống cho Icon trái và Shortcut phải */
    border-radius: 6px;
    color: @{text};
    font-weight: 450;
    background: transparent;
}

/* Mục thường: tô nền nhẹ khi rê chuột/chọn để có phản hồi rõ ràng */
QMenu::item:hover,
QMenu::item:selected {
    background-color: @{surface_high};
    color: @{text};
}

/* Mục dạng công tắc (checkable: Khoá / Liên kết / Snap / Enable / tốc độ...): nổi bật khi đang bật */
QMenu::item:checked,
QMenu::item:hover:checked,
QMenu::item:selected:checked {
    background-color: @{primary_container};
    color: @{on_primary_container};
}

QMenu::item:disabled,
QMenu::item:disabled:hover,
QMenu::item:disabled:selected {
    color: @{text_muted};
    background-color: transparent;
}

QMenu::separator {
    height: 1px;
    background: #E5E1D8;
    margin: 3px 4px;
}

/* Nhãn nhỏ đầu nhóm trong menu chuột phải: cho biết các lệnh bên dưới thuộc đối tượng nào */
QMenu QLabel#MenuSectionLabel {
    color: @{text_muted};
    font-size: 10px;
    font-weight: 700;
    padding: 4px 10px 3px 12px;
    background: transparent;
}

/* --- 11.0 TOOLTIP ĐƠN SẮC --- */
QToolTip {
    background-color: @{surface};
    color: @{text};
    border: 1px solid @{outline_variant};
    border-radius: 6px;
    padding: 5px 9px;
    font-size: 12px;
}

/* --- 11.1 MÀN HÌNH BẮT ĐẦU --- */
QWidget#dashboardMain {
    background-color: @{background};
}

QFrame#dashboardTopBar {
    background-color: @{surface};
    border: none;
    border-bottom: 1px solid @{outline_variant};
}

QWidget#dashboardCanvas, QWidget#dashboardCardsHost {
    background-color: @{background};
}

QScrollArea#dashboardScroll {
    background-color: @{background};
    border: none;
}

QLabel#dashboardBrandIcon {
    background-color: @{primary_container};
    border-radius: 8px;
}

QLabel#dashboardTitle {
    font-size: 15px;
    font-weight: 700;
    color: @{text};
}

QFrame#dashboardTopDivider {
    background-color: @{outline_variant};
    border: none;
}

QLabel#dashboardTelemetryOk, QLabel#dashboardTelemetryWarn {
    border-radius: 9px;
    padding: 2px 8px;
    font-size: 10px;
    font-weight: 600;
}

QLabel#dashboardTelemetryOk {
    background-color: @{success_container};
    color: @{success};
}

QLabel#dashboardTelemetryWarn {
    background-color: @{warning_container};
    color: @{warning};
}

QPushButton#dashboardSecondaryBtn {
    background-color: @{surface};
    border: 1px solid @{outline_variant};
    border-radius: 7px;
    color: @{text};
    font-size: 12px;
    font-weight: 600;
    padding: 4px 12px;
}

QPushButton#dashboardSecondaryBtn:hover {
    background-color: @{surface_low};
    border-color: @{outline};
}

QPushButton#dashboardResumeBtn {
    background-color: @{primary_container};
    border: 1px solid transparent;
    border-radius: 7px;
    color: @{on_primary_container};
    font-size: 12px;
    font-weight: 600;
    padding: 4px 12px;
}

QPushButton#dashboardResumeBtn:hover {
    border-color: @{primary};
}

QToolButton#dashboardUtilityBtn {
    background-color: transparent;
    border: none;
    border-radius: 7px;
    padding: 0px;
    color: @{text_secondary};
}

QToolButton#dashboardUtilityBtn:hover {
    background-color: @{surface_low};
    color: @{text};
}

QLabel#dashboardSectionTitle {
    font-size: 17px;
    font-weight: 600;
    color: @{text};
}

QLabel#dashboardCountBadge {
    background-color: @{surface};
    color: @{text_secondary};
    border: 1px solid @{outline_variant};
    border-radius: 9px;
    padding: 1px 8px;
    font-size: 11px;
    font-weight: 600;
}

QLineEdit#dashboardSearch {
    background-color: @{surface};
    border: 1px solid @{outline_variant};
    border-radius: 7px;
    padding: 4px 10px;
    min-height: 26px;
    font-size: 12px;
    color: @{text};
}

QLineEdit#dashboardSearch:focus {
    background-color: @{surface};
    border: 1.5px solid @{primary};
}

QFrame#dashboardViewToggle {
    background-color: @{surface};
    border: 1px solid @{outline_variant};
    border-radius: 8px;
}

QToolButton#dashboardViewBtn {
    background-color: transparent;
    border: none;
    border-radius: 6px;
    padding: 0px 8px;
    color: @{text_secondary};
    font-size: 11px;
    font-weight: 500;
}

QToolButton#dashboardViewBtn:hover {
    color: @{text};
}

QToolButton#dashboardViewBtn[active="true"] {
    background-color: @{primary_container};
    border: none;
    color: @{on_primary_container};
    font-weight: 600;
}

QFrame#dashboardProjectRow, QFrame#dashboardProjectBlock {
    background-color: @{surface};
    border: 1px solid @{outline_variant};
    border-radius: 12px;
}

QFrame#dashboardProjectRow:hover, QFrame#dashboardProjectBlock:hover {
    background-color: @{surface};
    border-color: @{primary};
}

QFrame#dashboardProjectRow[editing="true"], QFrame#dashboardProjectBlock[editing="true"] {
    background-color: @{surface};
    border: 1.5px solid @{primary};
}

QFrame#dashboardProjectRow[done="true"], QFrame#dashboardProjectBlock[done="true"] {
    background-color: @{surface_low};
    border-color: @{outline_variant};
}

QFrame#dashboardProjectRow[done="true"]:hover, QFrame#dashboardProjectBlock[done="true"]:hover {
    background-color: @{surface_low};
    border-color: @{outline};
}

QFrame#dashboardProjectRow[done="true"] QLabel#dashboardRowTitle,
QFrame#dashboardProjectBlock[done="true"] QLabel#dashboardRowTitle {
    color: @{text_muted};
}

QFrame#dashboardCreateTile {
    background-color: transparent;
    border: 1.5px dashed @{outline};
    border-radius: 12px;
}

QFrame#dashboardCreateTile:hover {
    background-color: @{surface};
    border-color: @{primary};
}

QLabel#dashboardCreateTitle {
    font-size: 13px;
    font-weight: 600;
    color: @{text};
    background: transparent;
}

QLabel#dashboardCreateHint {
    font-size: 11px;
    color: @{text_muted};
    background: transparent;
}

QLabel#dashboardFooterHint {
    font-size: 11px;
    color: @{text_muted};
    background: transparent;
}

QFrame#dashboardNewProjectCard {
    background-color: @{surface};
    border: 1px solid @{outline};
    border-radius: 12px;
}

QLineEdit#dashboardNewProjectInput {
    background-color: @{surface_low};
    border: 1px solid @{outline_variant};
    border-radius: 8px;
    padding: 4px 12px;
    font-size: 13px;
    font-weight: 500;
    color: @{text};
}

QLineEdit#dashboardNewProjectInput:focus {
    background-color: @{surface};
    border: 1.5px solid @{primary};
}

QLineEdit#dashboardInlineRenameInput {
    background-color: @{surface_low};
    border: 1.5px solid @{primary};
    border-radius: 6px;
    padding: 0px 8px;
    min-height: 23px;
    max-height: 23px;
    font-size: 13px;
    font-weight: 600;
    color: @{text};
}

QToolButton#dashboardInlineSaveBtn {
    background-color: @{primary};
    border: none;
    border-radius: 6px;
    padding: 0px;
    min-height: 26px;
    max-height: 26px;
    min-width: 26px;
    max-width: 26px;
}

QToolButton#dashboardInlineSaveBtn:hover {
    background-color: @{primary_hover};
}

QToolButton#dashboardInlineCancelBtn {
    background-color: @{surface_low};
    border: 1px solid @{outline_variant};
    border-radius: 6px;
    padding: 0px;
    min-height: 24px;
    max-height: 24px;
    min-width: 24px;
    max-width: 24px;
}

QToolButton#dashboardInlineCancelBtn:hover {
    border-color: @{outline};
}

QLabel#dashboardIconTile {
    background-color: @{primary_container};
    border-radius: 8px;
}

QLabel#dashboardRowTitle {
    font-size: 13px;
    font-weight: 600;
    color: @{text};
    background: transparent;
}

QLabel#dashboardRowMeta {
    font-size: 11px;
    color: @{text_muted};
    background: transparent;
}

QLabel#dashboardActiveBadge {
    background-color: @{primary_container};
    color: @{on_primary_container};
    border-radius: 8px;
    padding: 1px 7px;
    font-size: 10px;
    font-weight: 600;
}

QLabel#dashboardDoneBadge {
    background-color: @{surface_high};
    color: @{text_muted};
    border-radius: 8px;
    padding: 1px 7px;
    font-size: 10px;
    font-weight: 600;
}

/* Badge "AI · N": dự án có thao tác do AI chạy qua CLI (đọc từ ai_activity.jsonl) */
QLabel#dashboardAiBadge {
    background-color: @{primary_container};
    color: @{on_primary_container};
    border: 1px solid @{outline_variant};
    border-radius: 8px;
    padding: 1px 7px;
    font-size: 10px;
    font-weight: 600;
}

QToolButton#dashboardStatusBtn, QToolButton#dashboardStatusBtnDone {
    background-color: transparent;
    border: 1px solid @{outline_variant};
    border-radius: 6px;
    padding: 0px 6px;
    min-height: 0px;
    font-size: 10px;
    font-weight: 600;
    color: @{text_secondary};
}

QToolButton#dashboardStatusBtn:hover {
    background-color: @{surface_low};
    border-color: @{primary};
    color: @{primary};
}

QToolButton#dashboardStatusBtnDone {
    background-color: @{surface_high};
    border-color: @{outline};
    color: @{text_muted};
}

QToolButton#dashboardStatusBtnDone:hover {
    background-color: @{primary_container};
    border-color: @{primary};
    color: @{on_primary_container};
}

QToolButton#dashboardRowAction {
    background-color: transparent;
    border: none;
    border-radius: 6px;
    padding: 0px;
    min-height: 0px;
}

QToolButton#dashboardRowAction:hover {
    background-color: @{surface_low};
}

QToolButton#dashboardRowDangerAction {
    background-color: transparent;
    border: none;
    border-radius: 6px;
    padding: 0px;
    min-height: 0px;
}

QToolButton#dashboardRowDangerAction:hover {
    background-color: @{danger_container};
}

QFrame#dashboardEmpty {
    background-color: @{surface_low};
    border: 1px dashed @{outline_variant};
    border-radius: 12px;
}

QLabel#dashboardEmptyIcon {
    background-color: @{surface_high};
    border-radius: 24px;
}

QLabel#dashboardCardTitle {
    font-size: 15px;
    font-weight: 600;
    color: @{text};
}

QLabel#dashboardCardDesc {
    font-size: 12px;
    color: @{text_secondary};
}

/* --- 11.3 TRẠNG THÁI RỖNG --- */
QFrame#emptyState {
    /* Cùng mặt phẳng với panel: không tạo khối nền riêng */
    background-color: @{surface};
    border: none;
}

QLabel#emptyStateIcon {
    background-color: @{surface_high};
    border-radius: 24px;
}

QLabel#emptyStateTitle {
    font-size: 15px;
    font-weight: 600;
    color: @{text};
}

QLabel#emptyStateHint {
    font-size: 12px;
    color: @{text_muted};
}

/* --- 11.2 KHUNG APP: SIDEBAR (pyqt6-ui-designer: sidebar pattern) --- */
QFrame#sidebar {
    background-color: @{background};
    border: none;
}

QLabel#sidebarBrand {
    font-size: 15px;
    font-weight: 600;
    color: @{text};
    padding: 0px 8px;
}

QLabel#sidebarSection {
    font-size: 11px;
    font-weight: 600;
    color: @{text_muted};
    padding: 4px 8px 4px 8px;
    letter-spacing: 0.5px;
}

QToolButton#sidebarNavItem, QToolButton#sidebarCollapse {
    background-color: transparent;
    border: none;
    border-left: 3px solid transparent;
    border-radius: 4px;
    padding: 0px 8px;
    color: @{text_secondary};
    font-size: 13px;
    font-weight: 500;
    text-align: left;
    /* Rule chung QToolButton có min-height: 20px; phải khóa ở đây vì QSS thắng setFixedHeight() */
    min-height: 36px;
    max-height: 36px;
}

QToolButton#sidebarNavItem[collapsed="true"], QToolButton#sidebarCollapse[collapsed="true"] {
    /* Icon thu gọn được căn giữa vùng nội dung (40 - viền 3 - đệm 4 - đệm 3 = 30 = 6 + icon 18 + 6), rơi đúng
       x = 3 + 4 + 6 = 13: trùng chỗ icon khi mở rộng (viền 3 + đệm 8 + 2px Qt tự chèn trước icon ở TextBesideIcon).
       Đo bằng pixel; lệch là icon xê dịch ngang mỗi lần thu gọn */
    padding: 0px 3px 0px 4px;
}

QToolButton#sidebarNavItem:hover, QToolButton#sidebarCollapse:hover {
    background-color: @{surface_high};
    color: @{text};
}

QToolButton#sidebarNavItem:pressed, QToolButton#sidebarCollapse:pressed {
    background-color: @{surface_high};
}

QToolButton#sidebarNavItem:focus, QToolButton#sidebarCollapse:focus {
    outline: none;
}

QToolButton#sidebarNavItem[active="true"] {
    background-color: @{primary_container};
    color: @{on_primary_container};
    /* Chỉ đổi nền + màu chữ, không vạch nhấn; giữ viền 3px trong suốt để icon không xê dịch so với nút thường */
    border-left: 3px solid transparent;
    font-weight: 600;
}

QToolButton#sidebarCollapse {
    color: @{text_muted};
}

QLabel#statusChip {
    min-height: 20px;
    max-height: 20px;
    font-size: 11px;
    font-weight: 600;
    padding: 2px 8px;
    border-radius: 9px;
    background-color: @{surface_high};
    color: @{text_secondary};
}

QLabel#statusChip[status="success"] {
    background-color: @{success_container};
    color: @{success};
}

QLabel#statusChip[status="warning"] {
    background-color: @{warning_container};
    color: @{warning};
}

/* --- 12. KHỐI PHỤ ĐỀ: khối nền bo góc, không viền (cùng kiểu section/cụm toolbar).
   Trạng thái thể hiện bằng nền đậm dần: thường < chọn (surface_high) < đang phát (primary_container) --- */
VirtualBlock {
    background-color: @{surface_low};
    border: none;
    border-radius: 10px;
    margin: 3px 10px;
}

VirtualBlock:hover {
    background-color: @{surface_high};
}

VirtualBlock[blockState="selected"] {
    background-color: @{surface_high};
}

VirtualBlock[blockState="highlighted"] {
    background-color: @{primary_container};
}

/* Ô mốc thời gian nổi sáng trên nền khối, như ô nhập trong section */
VirtualBlock QLineEdit {
    background-color: @{surface};
    border: 1px solid @{outline_variant};
}

VirtualBlock QPlainTextEdit {
    background-color: transparent;
    border: none;
    border-radius: 6px;
    color: @{text};
    padding: 2px 4px;
    font-size: 12px;
}

VirtualBlock QPlainTextEdit:focus {
    background-color: @{surface};
    border: 1px solid @{outline};
}

VirtualBlock[blockState="selected"] QPlainTextEdit {
    font-weight: 600;
}

VirtualBlock[blockState="highlighted"] QPlainTextEdit {
    color: @{on_primary_container};
    font-weight: 600;
}

/* ==========================================================================
   HỆ THỐNG PANEL (pyqt6-ui-designer): panel = 1 mặt phẳng liền khối, ngăn bằng đường kẻ 1px.
   Đặt CUỐI file để thắng các rule kiểu "thẻ nổi" cũ phía trên (cùng độ đặc hiệu thì rule sau thắng).
   ========================================================================== */
QWidget#sidePanel, QWidget#sidePanel QSplitter {
    background-color: @{surface};
}

/* Danh sách trong panel nằm trên cùng mặt phẳng surface (rule cũ để transparent làm lộ canvas) */
QWidget#sidePanel QTreeWidget, QWidget#sidePanel QListWidget {
    background-color: @{surface};
}

QSplitter::handle {
    background-color: @{outline_variant};
}

QFrame#mediaStudioContainer {
    background-color: @{surface};
    border: none;
    border-radius: 0px;
}

/* --- Tab đầu panel: gạch chân thay cho "viên thuốc" nổi --- */
QTabWidget {
    background-color: @{surface};
}

QTabWidget::tab-bar {
    left: 8px;
}

QTabWidget::pane {
    background-color: @{surface};
    border: none;
    border-radius: 0px;
}

QTabBar {
    background-color: transparent;
    border: none;
    margin: 0px;
}

QTabBar::tab, QTabBar::tab:first, QTabBar::tab:middle, QTabBar::tab:last, QTabBar::tab:only-one {
    background-color: transparent;
    color: @{text_secondary};
    border: none;
    border-bottom: 2px solid transparent;
    border-radius: 0px;
    margin: 0px 4px 0px 0px;
    padding: 0px 10px;
    min-height: 38px;
    font-size: 13px;
    font-weight: 600;
}

QTabBar::tab:hover:!selected {
    background-color: transparent;
    color: @{text};
    border-bottom: 2px solid @{outline};
}

QTabBar::tab:selected {
    background-color: transparent;
    color: @{text};
    border: none;
    border-bottom: 2px solid @{primary};
}

/* --- Toolbar trong panel: dải 40px, không kẻ đáy (tách bằng khoảng trống) --- */
*[class="studio-toolbar"] {
    background-color: @{surface};
    border: none;
    border-radius: 0px;
    min-height: 40px;
    max-height: 40px;
}

QPushButton#actionBtn {
    background-color: transparent;
    border: none;
    border-radius: 4px;
    padding: 4px;
    min-height: 0px;
}

QPushButton#actionBtn:hover {
    background-color: @{surface_low};
}

QPushButton#actionBtn:pressed, QPushButton#actionBtn:checked {
    background-color: @{surface_high};
}

QPushButton#actionBtn:disabled {
    background-color: transparent;
}

/* --- Section trong panel: khối nền bo góc, không viền (cùng ngôn ngữ "vùng chung" với cụm nút toolbar).
   margin tạo khe giữa các khối và lề với mép panel; nền surface_low nhạt hơn cụm toolbar vì khối lớn --- */
QFrame#datagridSection {
    background-color: @{surface_low};
    border: none;
    border-radius: 10px;
    margin: 4px 10px;
}

QFrame#datagridSection QPushButton#accordionHeader,
QFrame#datagridSection QPushButton#accordionHeader[expanded="true"] {
    background-color: transparent;
    border: none;
    border-radius: 10px;
    min-height: 40px;
    max-height: 40px;
}

QFrame#datagridSection QPushButton#accordionHeader:hover {
    background-color: @{surface_high};
}

/* Ô nhập trong khối: nền surface sáng hơn nền khối, giống ô đang chọn nổi trên segmented */
QFrame#datagridSection QLineEdit, QFrame#datagridSection QComboBox,
QFrame#datagridSection QSpinBox, QFrame#datagridSection QDoubleSpinBox,
QFrame#datagridSection QPlainTextEdit, QFrame#datagridSection QTextEdit {
    background-color: @{surface};
    border-color: @{outline_variant};
}

/* Nội dung trong panel nằm trên cùng mặt phẳng: không tô nền riêng */
WhisperPanel, ScriptEditorPanel, AutoEditStudioPanel, AudioPanel, FileQueuePanel {
    background-color: @{surface};
}

/* --- Dòng trạng thái trong section (thay cho hộp viền lồng) --- */
QFrame#statusRow {
    background-color: transparent;
    border: none;
    padding: 0px;
}

QLabel#statusHint {
    color: @{text_muted};
    font-size: 11px;
    background: transparent;
}

QPushButton#dangerGhostBtn {
    background-color: transparent;
    color: @{danger};
    border: none;
    border-radius: 4px;
    font-size: 11px;
    font-weight: 600;
    padding: 2px 8px;
    min-height: 0px;
}

QPushButton#dangerGhostBtn:hover {
    background-color: @{danger_container};
}

/* --- Nút chính: trạng thái hủy (cùng vị trí, cùng hành động trích xuất) --- */
QPushButton#primaryButton[variant="danger"] {
    background-color: @{danger};
    color: @{on_primary};
}

QPushButton#primaryButton[variant="danger"]:hover, QPushButton#primaryButton[variant="danger"]:focus {
    background-color: @{danger};
    color: @{on_primary};
}

/* --- Hộp thoại Cài đặt: điều hướng dọc trên nền "khung" (như sidebar app), nội dung trên surface --- */
QDialog#settingsDialog {
    background-color: @{background};
}

QFrame#settingsNavPane {
    background-color: @{background};
    border: none;
    border-left: 1px solid @{outline_variant};
    border-right: 1px solid @{outline_variant};
}

QLabel#settingsNavHeader {
    font-size: 14px;
    font-weight: 700;
    color: @{text};
    background: transparent;
    padding: 16px 16px 6px 16px;
}

QListWidget#settingsNav {
    background-color: transparent;
    border: none;
    outline: none;
    padding: 4px 10px 16px 10px;
    font-size: 13px;
}

QFrame#settingsFooter {
    background-color: @{surface};
    border: none;
    border-top: 1px solid @{outline_variant};
}

QListWidget#settingsNav::item {
    color: @{text_secondary};
    border: none;
    border-radius: 7px;
    padding: 0px 10px;
    margin: 2px 0px;
}

QListWidget#settingsNav::item:hover {
    background-color: @{surface_high};
    color: @{text};
}

QListWidget#settingsNav::item:selected {
    background-color: @{primary_container};
    color: @{on_primary_container};
    font-weight: 600;
}

QWidget#settingsContent, QWidget#settingsPageBody, QScrollArea#settingsScroll {
    background-color: @{surface};
    border: none;
}

QLabel#settingsPageTitle {
    font-size: 18px;
    font-weight: 700;
    color: @{text};
    background: transparent;
}

QLabel#settingsGroupTitle {
    font-size: 11px;
    font-weight: 700;
    color: @{text_secondary};
    background: transparent;
    padding: 6px 0px 2px 2px;
}

QFrame#settingsCard {
    background-color: @{surface_low};
    border: 1px solid @{outline_variant};
    border-radius: 10px;
}

QFrame#settingsRowDivider {
    background-color: @{outline_variant};
    border: none;
    max-height: 1px;
    min-height: 1px;
}

QLabel#settingsRowTitle {
    font-size: 13px;
    color: @{text};
    background: transparent;
}

QLabel#settingsHint {
    font-size: 11px;
    color: @{text_muted};
    background: transparent;
}

/* Ô nhập trong khối: nền surface sáng hơn nền khối, như ô nhập trong section */
QFrame#settingsCard QLineEdit, QFrame#settingsCard QComboBox, QFrame#settingsCard QSpinBox,
QFrame#settingsCard QKeySequenceEdit QLineEdit {
    background-color: @{surface};
    border-color: @{outline_variant};
}

QPushButton#settingsGhostButton {
    background-color: transparent;
    border: none;
    color: @{text_secondary};
    padding: 0px 8px;
}

QPushButton#settingsGhostButton:hover {
    background-color: @{surface_high};
    color: @{text};
}

/* --- Cụm nút toolbar: cùng khối với nút phân đoạn; hover sáng lên như ô đang chọn của segmented --- */
QFrame#toolGroup {
    background-color: @{surface_high};
    border: none;
    border-radius: 8px;
}

QFrame#toolGroup QPushButton#actionBtn {
    border-radius: 6px;
}

QFrame#toolGroup QPushButton#actionBtn:hover {
    background-color: @{surface};
}

/* --- Nút phân đoạn (chọn 1 trong vài lựa chọn, VD chủ đề màu) --- */
QFrame#segmentedControl {
    background-color: @{surface_high};
    border: none;
    border-radius: 8px;
}

QPushButton#segmentButton {
    background-color: transparent;
    color: @{text_secondary};
    border: none;
    border-radius: 6px;
    /* Chiều cao do SegmentedControl đặt bằng setFixedHeight: min-height/padding dọc ở đây sẽ ép nút cao hơn
       khung, làm viên nút trắng (checked) lệch xuống dưới */
    padding: 0px 16px;
    font-size: 12px;
    font-weight: 600;
    min-height: 0px;
}

QPushButton#segmentButton:hover {
    color: @{text};
}

QPushButton#segmentButton:checked {
    background-color: @{surface};
    color: @{text};
    font-weight: 600;
}

/* --- Đầu panel: tên trang + điều khiển riêng; tách với toolbar bên dưới bằng cỡ chữ, không kẻ --- */
/* Header = 1 khối: kẻ 1 đường đáy (mẫu Top App Bar của skill) - đường kẻ duy nhất phân cấp header/nội dung */
QFrame#panelHeader {
    background-color: @{surface};
    border: none;
    border-bottom: 1px solid @{outline_variant};
}

QLabel#panelHeaderDot {
    background-color: @{primary};
    border-radius: 3px;
}

QLabel#panelHeaderTitle {
    font-size: 16px;
    font-weight: 600;
    color: @{text};
    background: transparent;
}

/* --- Chân panel: hành động chính của riêng trang, luôn hiện dưới nội dung cuộn --- */
QFrame#panelFooter {
    background-color: @{surface};
    border: none;
}

QFrame#panelFooter QPushButton#primaryButton {
    font-size: 13px;
}

QLabel#panelFooterStatus {
    font-size: 11px;
    color: @{text_muted};
    background: transparent;
}

QProgressBar#panelFooterProgress {
    background-color: @{surface_high};
    border: none;
    border-radius: 2px;
}

QProgressBar#panelFooterProgress::chunk {
    background-color: @{primary};
    border-radius: 2px;
}

/* --- InlineCard: Khối nền phẳng không viền đồng bộ VirtualBlock / #datagridSection --- */
QFrame#inlineCard {
    background-color: transparent;
    border: none;
}

QFrame#inlineCardSurface {
    background-color: @{surface_low};
    border: none;
    border-radius: 10px;
}

QFrame#inlineCardHeader {
    background-color: transparent;
    border: none;
}

QLabel#inlineCardTitle {
    font-size: 13px;
    font-weight: 600;
    color: @{text};
    background: transparent;
}

QScrollArea#inlineCardScroll,
QWidget#inlineCardBody,
QFrame#inlineCard QDialog,
QFrame#inlineSubCard {
    background-color: transparent;
    border: none;
}

QFrame#inlineCardSurface QLineEdit,
QFrame#inlineCardSurface QComboBox,
QFrame#inlineCardSurface QSpinBox,
QFrame#inlineCardSurface QDoubleSpinBox,
QFrame#inlineCardSurface QPlainTextEdit,
QFrame#inlineCardSurface QTextEdit {
    background-color: @{surface};
    border: 1px solid @{outline_variant};
}

QLabel#inlineSectionLabel {
    font-size: 10px;
    font-weight: 700;
    color: @{text_muted};
    letter-spacing: 0.6px;
    background: transparent;
}

QToolButton#inlineCardCloseBtn {
    background-color: transparent;
    border: none;
    border-radius: 6px;
    padding: 0px;
    min-height: 0px;
}

QToolButton#inlineCardCloseBtn:hover {
    background-color: @{surface_high};
}

QFrame#exportInfoBox {
    background-color: @{surface};
    border: 1px solid @{outline_variant};
    border-radius: 8px;
}

QFrame#exportInfoBox:disabled {
    background-color: @{surface_low};
    border-color: @{outline_variant};
}

QFrame#exportDivider {
    background-color: @{outline_variant};
    border: none;
    max-height: 1px;
    min-height: 1px;
}

QLabel#exportScopeCount {
    font-size: 11px;
    font-weight: 600;
    color: @{text_muted};
    background: transparent;
}

QLabel#exportSyncHint {
    font-size: 12px;
    color: @{text_secondary};
    background: transparent;
}

QPushButton#speedPresetBtn {
    background-color: @{surface_low};
    border: 1px solid @{outline_variant};
    border-radius: 14px;
    color: @{text_secondary};
    font-size: 11px;
    font-weight: 600;
    padding: 0px 6px;
    min-height: 0px;
}

QPushButton#speedPresetBtn:hover {
    background-color: @{surface_high};
    color: @{text};
}

QPushButton#speedPresetBtn:checked {
    background-color: @{primary_container};
    border-color: @{primary};
    color: @{on_primary_container};
}

/* --- Media Pool: cây tài nguyên phẳng, thoáng, không dải màu lạc quẻ --- */
QLineEdit#mediaPoolSearch {
    background-color: @{surface_low};
    border: 1px solid @{outline_variant};
    border-radius: 7px;
    padding: 0px 10px;
    font-size: 12px;
    color: @{text};
}

QLineEdit#mediaPoolSearch:focus {
    background-color: @{surface};
    border: 1.5px solid @{primary};
}

QTreeWidget#mediaPoolTree {
    background-color: @{surface};
    border: none;
    border-radius: 0px;
    font-size: 12px;
    outline: none;
}

QTreeWidget#mediaPoolTree::viewport {
    background-color: @{surface};
    border-radius: 0px;
}

QTreeWidget#mediaPoolTree QHeaderView::section {
    background-color: @{surface};
    color: @{text_muted};
    border: none;
    border-bottom: 1px solid @{outline_variant};
    /* Lề trái 12px = indentation 8 + padding item 4: chữ header thẳng trục với icon dòng */
    padding: 5px 8px 5px 12px;
    font-size: 10px;
    font-weight: 600;
    letter-spacing: 0.4px;
    text-transform: uppercase;
}

QTreeWidget#mediaPoolTree::item {
    /* padding trái 5px để icon bắt đầu cùng mốc với #exportHistoryTree (cùng header 12px):
       indentation 8 + 5 = 13 hộp icon, mực icon ~16 = tab Lịch sử */
    padding: 2px 4px 2px 5px;
    border: none;
    border-radius: 0px;
    color: @{text};
    min-height: 28px;
}

QTreeWidget#mediaPoolTree::item:hover {
    background-color: @{surface_low};
    color: @{text};
}

QTreeWidget#mediaPoolTree::item:selected,
QTreeWidget#mediaPoolTree::item:selected:active,
QTreeWidget#mediaPoolTree::item:selected:!active {
    background-color: @{surface_high};
    color: @{text};
    font-weight: 600;
}

/* --- Lịch sử xuất: cùng chuẩn lưới với tab Media (#mediaPoolTree) --- */
QTreeWidget#exportHistoryTree {
    background-color: @{surface};
    border: none;
    border-radius: 0px;
    font-size: 12px;
    outline: none;
}

QTreeWidget#exportHistoryTree::viewport {
    background-color: @{surface};
    border-radius: 0px;
}

QTreeWidget#exportHistoryTree QHeaderView::section {
    background-color: @{surface};
    color: @{text_muted};
    border: none;
    border-bottom: 1px solid @{outline_variant};
    /* Cùng mốc 12px với #mediaPoolTree: header thẳng trục với icon/nội dung dòng */
    padding: 5px 8px 5px 12px;
    font-size: 10px;
    font-weight: 600;
    letter-spacing: 0.4px;
    text-transform: uppercase;
}

QTreeWidget#exportHistoryTree::item {
    /* rootIsDecorated=false nên QTreeView không cộng indentation: bù 8px để icon
       bắt đầu cùng mốc với #mediaPoolTree (indentation 8 + padding 4) */
    padding: 2px 4px 2px 8px;
    border: none;
    border-radius: 0px;
    color: @{text};
    min-height: 28px;
}

QTreeWidget#exportHistoryTree::item:hover {
    background-color: @{surface_low};
    color: @{text};
}

QTreeWidget#exportHistoryTree::item:selected,
QTreeWidget#exportHistoryTree::item:selected:active,
QTreeWidget#exportHistoryTree::item:selected:!active {
    background-color: @{surface_high};
    color: @{text};
    font-weight: 600;
}

/* Tổng kết 1 dòng nằm giữa toolbar của trang */
QLabel#panelToolbarHint {
    color: @{text_muted};
    background: transparent;
    font-size: 11px;
}

/* --- TOAST NOTIFICATION CARD (THEMED ELEVATED SURFACE) --- */
QFrame#toastCard {
    background-color: @{surface};
    border: 1px solid @{outline_variant};
    border-radius: 12px;
}

QFrame#toastIconBadge {
    border: none;
    border-radius: 8px;
}

QFrame#toastIconBadge[toastLevel="success"] {
    background-color: @{success_container};
}

QFrame#toastIconBadge[toastLevel="info"] {
    background-color: @{info_container};
}

QFrame#toastIconBadge[toastLevel="warning"] {
    background-color: @{warning_container};
}

QFrame#toastIconBadge[toastLevel="error"] {
    background-color: @{danger_container};
}

QLabel#toastMessage {
    border: none;
    background: transparent;
    color: @{text};
    font-size: 12px;
    font-weight: 500;
}

QPushButton#toastCloseBtn {
    border: none;
    background: transparent;
    border-radius: 6px;
    padding: 0px;
    min-height: 0px;
}

QPushButton#toastCloseBtn:hover {
    background-color: @{surface_high};
}

QPushButton#toastCloseBtn:pressed {
    background-color: @{surface_highest};
}
"""
