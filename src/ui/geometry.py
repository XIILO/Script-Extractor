# -*- coding: utf-8 -*-
"""
MODERN CONCENTRIC BORDER RADIUS ENGINE & COMPACT PRO DESIGN TOKENS
================================================================================
Khuôn Mẫu Chuẩn Vàng Studio Pro (Compact High-Density Interaction Edition):
- Thu gọn tối đa margin/padding, tối ưu không gian cho Timeline & Video Preview.
- Tĩnh: Nền Surface dịu nhẹ.
- Hover: Lớp sương băng #f5f5f9 siêu êm ái.
- Active/Pressed: Sắc độ chuẩn mực #eaeaef.
================================================================================
"""

def concentric_inner(r_outer: int, padding: int) -> int:
    return max(0, int(r_outer - padding))

def concentric_outer(r_inner: int, padding: int) -> int:
    return int(r_inner + padding)


class StudioTokens:
    # 1. Compact Panel & Toolbar Dimensions
    PANEL_MARGIN = 4
    PANEL_SPACING = 4
    TOOLBAR_HEIGHT = 24
    BTN_SIZE = 24
    BTN_SPACING = 3
    ICON_SIZE = 13
    HEADER_FONT_SIZE = 10
    BODY_FONT_SIZE = 10.5
    
    # 2. Claude Desert Layered Palette
    BG_CANVAS = "#F3F1EB"
    SURFACE_PRIMARY = "#FFFFFF"
    SURFACE_SECONDARY = "#EAE6DF"
    SURFACE_INSET = "#F7F5F0"
    TEXT_COLOR = "#292524"
    MUTED_COLOR = "#78716C"

    # 3. Datagrid-Inspired Micro-Interaction Tokens (Module Hóa)
    INTERACTION_IDLE = "#FFFFFF"
    INTERACTION_HOVER = "#F7F5F0"
    INTERACTION_SELECTED = "#EAE6DF"
    INTERACTION_PRESSED = "#DFDACF"

    # 4. Golden Ratio Layout Tokens (1 : 1.618)
    GOLDEN_RATIO_LEFT = 1000
    GOLDEN_RATIO_RIGHT = 1618
    GOLDEN_SIZE_LEFT = 10000
    GOLDEN_SIZE_RIGHT = 16180
    GOLDEN_INIT_W_LEFT = 504
    GOLDEN_INIT_W_RIGHT = 816


class ConcentricTokens:
    POPOVER_OUTER_R = 10
    POPOVER_PADDING = 5
    POPOVER_INNER_R = concentric_inner(POPOVER_OUTER_R, POPOVER_PADDING)

    CARD_OUTER_R = 6
    CARD_PADDING = 3
    CARD_INNER_R = concentric_inner(CARD_OUTER_R, CARD_PADDING)

    VBLOCK_OUTER_R = 6
    VBLOCK_PADDING = 3
    VBLOCK_INNER_R = concentric_inner(VBLOCK_OUTER_R, VBLOCK_PADDING)

    DOCK_OUTER_R = 10
    DOCK_PADDING = 2
    CAPSULE_OUTER_R = concentric_inner(DOCK_OUTER_R, DOCK_PADDING)
    CAPSULE_PADDING = 2
    BUTTON_INNER_R = concentric_inner(CAPSULE_OUTER_R, CAPSULE_PADDING)

    AUDIO_BAR_OUTER_R = 6
    AUDIO_BAR_PADDING = 3
    AUDIO_CANVAS_R = concentric_inner(AUDIO_BAR_OUTER_R, AUDIO_BAR_PADDING)
    AUDIO_CONTROL_R = 5

    TAB_PANE_R = 6
    TAB_BAR_R = 5
    TAB_ITEM_R = 4

    TOAST_OUTER_R = 8
    TOAST_PADDING = 4
    TOAST_INNER_R = concentric_inner(TOAST_OUTER_R, TOAST_PADDING)
