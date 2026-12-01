# -*- coding: utf-8 -*-
from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class QueueUIState:
    """
    Data Transfer Object (DTO) bất biến đại diện cho trạng thái trực quan
    của thanh công cụ Hàng đợi và Nút hành động chính (Primary CTA).
    Tuân thủ tuyệt đối triết lý Poka-Yoke: Chưa thỏa mãn điều kiện tiên quyết -> Gray out toàn diện.
    """
    can_add: bool
    can_delete: bool
    delete_tooltip: str
    can_group: bool
    group_tooltip: str
    can_sort: bool
    sort_tooltip: str
    can_config: bool
    can_ai_sort: bool
    ai_sort_tooltip: str
    can_copy_prompt: bool
    copy_prompt_tooltip: str
    subtitled_count: int
    # Trạng thái Nút hành động chính (Primary CTA)
    primary_action_text: str
    primary_action_icon: str
    primary_action_mode: str  # 'disabled' | 'run' | 'cancel'
    primary_action_enabled: bool
    primary_action_tooltip: str


class QueueStatePolicy:
    """
    State Policy Engine (Single Source of Truth):
    Tập trung hóa 100% quy tắc nghiệp vụ điều khiển trạng thái các nút bấm.
    Hoàn toàn độc lập khỏi Qt Widgets, hỗ trợ Unit Test tức thời.
    """

    @staticmethod
    def evaluate(
        total_files: int,
        selected_file_count: int,
        is_running: bool,
        subtitled_count: int = 0,
        renderable_files: Optional[int] = None
    ) -> QueueUIState:
        # Trường hợp 1: Tiến trình AI đang chạy -> Khóa cứng và chỉ cho phép Hủy
        if is_running:
            return QueueUIState(
                can_add=False,
                can_delete=False,
                delete_tooltip="Đang chạy tiến trình trích xuất...",
                can_group=False,
                group_tooltip="Đang chạy tiến trình trích xuất...",
                can_sort=False,
                sort_tooltip="Đang chạy tiến trình trích xuất...",
                can_config=False,
                can_ai_sort=False,
                ai_sort_tooltip="Đang chạy tiến trình trích xuất...",
                can_copy_prompt=False,
                copy_prompt_tooltip="Đang chạy tiến trình trích xuất...",
                subtitled_count=subtitled_count,
                primary_action_text="Hủy tiến trình",
                primary_action_icon="stop",
                primary_action_mode="cancel",
                primary_action_enabled=True,
                primary_action_tooltip="Dừng tiến trình trích xuất âm thanh AI hiện tại"
            )

        # Trường hợp 2: Hệ thống sẵn sàng -> Tính toán theo luật dữ liệu Poka-Yoke
        has_files = total_files > 0
        can_group = selected_file_count >= 2
        can_sort = total_files >= 2

        # Defensive Fallback: Nếu renderable_files là None, mặc định toàn bộ tệp trong hàng đợi đều hợp lệ
        effective_renderable = total_files if renderable_files is None else renderable_files

        # 1. Ràng buộc nút Nhóm (Group)
        if can_group:
            group_tip = f"Gom {selected_file_count} tệp đang chọn thành Nhóm / Tập (Ctrl+G)"
        else:
            group_tip = "Chọn ít nhất 2 tệp để gom thành Nhóm / Tập (Ctrl+G)"

        # 2. Ràng buộc nút Xóa (Delete)
        if not has_files:
            can_delete = False
            delete_tip = "Hàng đợi đang trống [Delete]"
        elif selected_file_count > 0:
            can_delete = True
            delete_tip = f"Xóa {selected_file_count} mục đang chọn [Delete]"
        else:
            can_delete = True
            delete_tip = "Xóa toàn bộ hàng đợi [Delete]"

        # 3. Ràng buộc sắp xếp (Sort)
        sort_tip = "Sắp xếp danh sách tệp" if can_sort else "Cần ít nhất 2 tệp để sắp xếp"

        # 4. Ràng buộc Trợ lý AI Phân tích (Tư duy Quả trứng & Con gà: Phải có phụ đề mới cho dùng AI)
        has_subtitles = (subtitled_count > 0)
        can_ai_sort = has_files and has_subtitles
        if not has_files:
            ai_sort_tip = "Hàng đợi đang trống. Vui lòng nạp tệp âm thanh hoặc video."
            copy_prompt_tip = "Hàng đợi đang trống."
        elif not has_subtitles:
            ai_sort_tip = "Chưa có tệp nào có kịch bản. Vui lòng bấm 'Bắt đầu trích xuất' để tạo phụ đề trước khi dùng Trợ lý AI."
            copy_prompt_tip = "Cần trích xuất phụ đề trước khi sao chép prompt AI."
        else:
            ai_sort_tip = f"Trợ lý AI: Phục dựng kịch bản & phân chia tập ({subtitled_count}/{total_files} tệp sẵn sàng)"
            copy_prompt_tip = f"Sao chép System Prompt kèm phụ đề của {subtitled_count}/{total_files} tệp để gửi cho AI phân tích."

        # 5. Ràng buộc Hành động chính (Bắt đầu trích xuất)
        if not has_files:
            primary_text = "Bắt đầu trích xuất"
            primary_icon = "sparkles"
            primary_mode = "disabled"
            primary_enabled = False
            primary_tip = "Hàng đợi đang trống. Vui lòng thêm tệp âm thanh hoặc video (Ctrl+O)"
        elif effective_renderable == 0:
            primary_text = "Bắt đầu trích xuất"
            primary_icon = "sparkles"
            primary_mode = "disabled"
            primary_enabled = False
            primary_tip = "Tất cả các tệp đều đã bị bỏ chọn xuất (Out of rendering). Vui lòng chọn ít nhất 1 tệp."
        else:
            plural_suffix = f" ({effective_renderable} tệp)" if effective_renderable > 1 else " (1 tệp)"
            primary_text = f"Bắt đầu trích xuất{plural_suffix}"
            primary_icon = "sparkles"
            primary_mode = "run"
            primary_enabled = True
            primary_tip = f"Khởi chạy trích xuất phụ đề AI cho {effective_renderable} tệp (Ctrl+Enter hoặc F5)"

        return QueueUIState(
            can_add=True,
            can_delete=can_delete,
            delete_tooltip=delete_tip,
            can_group=can_group,
            group_tooltip=group_tip,
            can_sort=can_sort,
            sort_tooltip=sort_tip,
            can_config=True,
            can_ai_sort=can_ai_sort,
            ai_sort_tooltip=ai_sort_tip,
            can_copy_prompt=can_ai_sort,
            copy_prompt_tooltip=copy_prompt_tip,
            subtitled_count=subtitled_count,
            primary_action_text=primary_text,
            primary_action_icon=primary_icon,
            primary_action_mode=primary_mode,
            primary_action_enabled=primary_enabled,
            primary_action_tooltip=primary_tip
        )
