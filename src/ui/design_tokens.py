# -*- coding: utf-8 -*-
"""
Design tokens (nguồn sự thật duy nhất cho màu, chữ, khoảng cách, bo góc).
Theo hệ "Modern Enterprise" của skill pyqt6-ui-designer, giữ màu nhận diện đất nung của app.

Quy ước dùng:
- Code mới viết màu bằng placeholder `@{role}` trong QSS, hoặc `theme.qcolor("role")` khi vẽ bằng QPainter.
- Mã hex cũ trong code (LEGACY_HEX_ROLES) vẫn chạy: ThemeManager dịch chúng sang palette hiện tại.
"""
from dataclasses import dataclass, asdict


# ======================================================================
# Màu theo vai trò
# ======================================================================
@dataclass(frozen=True)
class Palette:
    # Bề mặt (tối -> sáng theo độ "nổi")
    background: str           # Canvas cửa sổ
    surface: str              # Thẻ, panel, ô nhập (level 1)
    surface_low: str          # Nền lõm, hover nhẹ, hàng xen kẽ
    surface_high: str         # Mục đang chọn, nút phụ
    surface_highest: str      # Trạng thái nhấn
    # Viền
    outline_variant: str      # Viền mảnh mặc định (ưu tiên dùng)
    outline: str              # Viền đậm hơn khi hover
    # Chữ
    text: str
    text_secondary: str
    text_muted: str           # Chú thích, placeholder (vẫn đạt AA trên surface)
    # Màu nhấn
    primary: str
    primary_hover: str
    primary_pressed: str
    on_primary: str           # Chữ/icon đặt trên nền primary
    primary_container: str    # Nền tô nhẹ cho mục active (nav, tab)
    on_primary_container: str
    # Ngữ nghĩa
    success: str
    success_container: str
    warning: str
    warning_container: str
    danger: str
    danger_container: str
    info: str
    info_container: str
    # Vùng media (video/waveform luôn tối để hình ảnh nổi bật, giống mọi NLE)
    video_bg: str
    on_video: str
    waveform: str
    waveform_played: str
    # Tooltip / bề mặt đảo
    inverse_surface: str
    inverse_on_surface: str

    def as_dict(self) -> dict:
        return asdict(self)


LIGHT = Palette(
    background="#F3F1EB",
    surface="#FFFFFF",
    surface_low="#F7F5F0",
    surface_high="#EAE6DF",
    surface_highest="#DFDACF",
    outline_variant="#E5E1D8",
    outline="#D0C9BC",
    text="#292524",
    text_secondary="#57534E",
    text_muted="#78716C",          # 4.9:1 trên #FFFFFF
    primary="#B5532F",             # 4.9:1 với chữ trắng (đạt WCAG AA cho chữ nhỏ)
    primary_hover="#C2603F",
    primary_pressed="#9E4527",
    on_primary="#FFFFFF",
    primary_container="#FBEDE7",
    on_primary_container="#8A3A1E",
    success="#1E7D4A",
    success_container="#DCF2E5",
    warning="#B45309",
    warning_container="#FEF3C7",
    danger="#BA1A1A",
    danger_container="#FFDAD6",
    info="#0B5CAD",
    info_container="#DBE9F8",
    video_bg="#121214",
    on_video="#FFFFFF",
    waveform="#8A847B",
    waveform_played="#B5532F",
    inverse_surface="#292524",
    inverse_on_surface="#F3F1EB",
)

DARK = Palette(
    background="#171513",
    surface="#1F1C1A",
    surface_low="#262320",
    surface_high="#2F2B28",
    surface_highest="#3A3531",
    outline_variant="#36312D",
    outline="#4F4842",
    text="#EDE9E4",
    text_secondary="#C9C2BA",
    text_muted="#9C948B",          # 5.6:1 trên #1F1C1A
    primary="#E08A6C",             # Sáng hơn trên nền tối; chữ đặt trên nó là màu tối
    primary_hover="#E89B80",
    primary_pressed="#C9714F",
    on_primary="#1F1C1A",
    primary_container="#3D2A22",
    on_primary_container="#F2C1AE",
    success="#5BC48A",
    success_container="#1E3A2A",
    warning="#E3A34A",
    warning_container="#3D2E14",
    danger="#F2726B",
    danger_container="#4A1E1C",
    info="#6CA6F0",
    info_container="#1C2E45",
    video_bg="#0E0D0C",
    on_video="#FFFFFF",
    waveform="#7D766E",
    waveform_played="#E08A6C",
    inverse_surface="#EDE9E4",
    inverse_on_surface="#1F1C1A",
)

PALETTES = {"light": LIGHT, "dark": DARK}


# ======================================================================
# Bảng dịch mã hex cũ -> vai trò (code cũ trộn palette "Desert" với màu hệ thống Apple)
# Màu phân loại clip trên timeline (#AF52DE, #5856D6, #00C7BE...) cố ý KHÔNG có ở đây: đó là dữ liệu, không phải theme.
# ======================================================================
LEGACY_HEX_ROLES = {
    # Chữ
    "#292524": "text", "#1D1D1F": "text", "#1C1917": "text", "#1C1C1E": "text", "#000000": "text",
    "#2C2C2E": "text",
    "#48484A": "text_secondary", "#57534E": "text_secondary", "#3A3A3C": "text_secondary", "#636366": "text_secondary",
    "#8E8E93": "text_muted", "#86868B": "text_muted", "#78716C": "text_muted", "#A8A296": "text_muted",
    "#64748B": "text_muted", "#B0B0B5": "text_muted",
    # Bề mặt
    "#FFFFFF": "surface",
    "#F7F5F0": "surface_low", "#FDFCF9": "surface_low", "#FAFAFC": "surface_low", "#FAFAFA": "surface_low",
    "#F5F5F7": "surface_low", "#F5F5F9": "surface_low", "#F5F3ED": "surface_low", "#F2F2F7": "surface_low",
    "#F0F0F2": "surface_low",
    "#F3F1EB": "background",
    "#EAE6DF": "surface_high", "#E5E5EA": "surface_high", "#EAEAEF": "surface_high", "#EAEAEA": "surface_high",
    "#E8E8ED": "surface_high",
    "#DFDACF": "surface_highest", "#DCDCE0": "surface_highest",
    # Viền
    "#E5E1D8": "outline_variant", "#D1D1D6": "outline_variant", "#D2D2D7": "outline_variant",
    "#D6D0C4": "outline", "#D4CEBF": "outline", "#CFC9BD": "outline", "#C4C0B5": "outline", "#C4BEB2": "outline",
    # Màu nhấn
    "#D97757": "primary",
    "#C46446": "primary_pressed", "#A65237": "primary_pressed",
    "#FFF0EB": "primary_container",
    # Ngữ nghĩa
    "#34C759": "success", "#059669": "success", "#1B5E20": "success",
    "#007AFF": "info", "#0284C7": "info", "#004FB8": "info", "#64D2FF": "info", "#006CE6": "info",
    "#FF3B30": "danger", "#D65C5C": "danger", "#BD4242": "danger", "#FF2D55": "danger", "#C44545": "danger",
    "#EF4444": "danger", "#C0392B": "danger",
    "#3B1818": "danger_container",
    "#FF9500": "warning", "#FFCC00": "warning", "#F59E0B": "warning", "#B45309": "warning",
    # Media
    "#121214": "video_bg",
}

# Thuộc tính QSS mà #FFFFFF là CHỮ (trên nền màu nhấn) chứ không phải nền thẻ
TEXT_COLOR_PROPERTIES = ("color", "selection-color")


# ======================================================================
# Chữ (size_px, weight). Thang của skill hạ 1 bậc cho mật độ NLE: app hiển thị timeline + panel dày đặc
# ======================================================================
FONT_FAMILY_UI = '"Segoe UI Variable Text", "Segoe UI", Inter, -apple-system, sans-serif'
FONT_FAMILY_HEADING = '"Segoe UI Variable Display", "Segoe UI", "Hanken Grotesk", -apple-system, sans-serif'
FONT_FAMILY_MONO = '"Cascadia Mono", Consolas, "SF Mono", monospace'

TYPO_HEADLINE_LG = (24, 600)   # Tiêu đề màn hình chào
TYPO_HEADLINE_MD = (18, 600)   # Tiêu đề dialog / thẻ lớn
TYPO_HEADLINE_SM = (15, 600)   # Tiêu đề section, nhóm điều khiển
TYPO_BODY_LG = (14, 400)
TYPO_BODY_MD = (13, 400)       # Chữ UI mặc định
TYPO_BODY_SM = (12, 400)       # Bảng, nội dung phụ
TYPO_LABEL_MD = (12, 600)      # Nút, header cột
TYPO_LABEL_SM = (11, 500)      # Chip trạng thái, mốc thời gian, chú thích

# Codemod chuẩn hóa: các cỡ chữ lẻ cũ (10.5px, 11.5px...) gom về thang trên
LEGACY_FONT_SIZE_MAP = {
    "10px": "11px", "10.5px": "11px", "11px": "12px", "11.5px": "12px", "12px": "13px", "12.5px": "13px",
    "13px": "14px", "13.5px": "15px", "14px": "15px", "28px": "24px",
}


# ======================================================================
# Khoảng cách (lưới 4px) và bo góc
# ======================================================================
SPACING_XS = 4
SPACING_SM = 8
SPACING_MD = 16
SPACING_LG = 24
SPACING_XL = 32

RADIUS_SM = 2      # Input, chip nhỏ
RADIUS_DEFAULT = 4 # Nút
RADIUS_MD = 6
RADIUS_LG = 8      # Thẻ, dialog
RADIUS_XL = 12
LEGACY_RADIUS_MAP = {"3px": "4px", "5px": "6px", "7px": "8px", "10px": "12px"}

# Khung app
SIDEBAR_WIDTH = 200
SIDEBAR_WIDTH_COLLAPSED = 56
CONTROL_HEIGHT = 28    # Nút/ô nhập mặc định (mật độ desktop)
# Mốc ngang chung cho MỌI bảng trong panel bên (Media Pool, Lịch sử xuất):
# chữ header bắt đầu 12px; icon dòng bắt đầu ~16px.
# - Bảng có nhánh (Media Pool): indentation TABLE_ROW_INDENT(8) + padding item 5.
# - Bảng phẳng (Lịch sử, rootIsDecorated=False): Qt không cộng indentation nên bù padding item 8.
# Đổi số này thì sửa cả 2 rule QSS (#mediaPoolTree / #exportHistoryTree) cho khớp.
TABLE_ROW_INDENT = 8
