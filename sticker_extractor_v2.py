# -*- coding: utf-8 -*-
"""
CÔNG CỤ TÁCH & ĐỔI TÊN STICKER TỰ ĐỘNG (DỰA TRÊN ẢNH TRONG SUỐT)
Xử lý ảnh: 100% Pillow + NumPy. Giao diện: PySide6, dùng chung design tokens với app chính.
Yêu cầu: Ảnh đầu vào phải là ảnh đã được xóa phông (có nền trong suốt/Alpha channel).
"""

import os
import sys
import json
from typing import Callable

import numpy as np
from PIL import Image
from PySide6.QtCore import Qt, QThread, Signal, QUrl
from PySide6.QtGui import QDesktopServices, QFont
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QSpinBox, QTabWidget, QVBoxLayout, QWidget,
)

from src.ui import design_tokens as T

LogFn = Callable[[str], None]
VALID_EXTENSIONS = (".png", ".webp")
# Bản EXE onefile giải nén vào thư mục tạm nên __file__ không dùng được; lấy thư mục chứa EXE
BASE_DIR = os.path.dirname(sys.executable if getattr(sys, "frozen", False) else os.path.abspath(__file__))
DEFAULT_STICKER_DIR = os.path.join(BASE_DIR, "assets", "stickers")
DEFAULT_JSON = '{\n  "grid_size": "4x4",\n  "order_rule": "left_to_right__top_to_bottom",\n  "names": []\n}'


# ======================================================================
# Xử lý ảnh
# ======================================================================
def find_connected_boxes(binary_mask: np.ndarray, min_size: int = 20) -> list[tuple[int, int, int, int]]:
    """
    Xác định các vùng liên thông (Bounding Box) trên mặt nạ nhị phân.
    """
    boxes = []
    step = 2
    small_mask = binary_mask[::step, ::step]
    sh, sw = small_mask.shape
    small_visited = np.zeros((sh, sw), dtype=bool)

    for y in range(sh):
        for x in range(sw):
            if small_mask[y, x] and not small_visited[y, x]:
                queue = [(y, x)]
                small_visited[y, x] = True
                min_x, max_x = x, x
                min_y, max_y = y, y

                while queue:
                    cy, cx = queue.pop()
                    if cx < min_x: min_x = cx
                    if cx > max_x: max_x = cx
                    if cy < min_y: min_y = cy
                    if cy > max_y: max_y = cy

                    for dy, dx in [(-1, 0), (1, 0), (0, -1), (0, 1)]:
                        ny, nx = cy + dy, cx + dx
                        if 0 <= ny < sh and 0 <= nx < sw:
                            if small_mask[ny, nx] and not small_visited[ny, nx]:
                                small_visited[ny, nx] = True
                                queue.append((ny, nx))

                bx = min_x * step
                by = min_y * step
                bw = (max_x - min_x + 1) * step
                bh = (max_y - min_y + 1) * step

                if bw >= min_size and bh >= min_size:
                    boxes.append((bx, by, bw, bh))

    return boxes


def resize_and_pad_sticker(pil_img: Image.Image, target_size: int = 512) -> Image.Image:
    """
    Scale giữ nguyên Aspect Ratio và đệm tâm vào khung vuông trong suốt.
    Đảm bảo sticker không méo và Anchor Point luôn nằm ở tâm canvas.
    """
    img = pil_img.convert("RGBA")
    w, h = img.size
    if w == 0 or h == 0:
        return img

    scale = target_size / max(w, h)
    new_w = max(1, int(round(w * scale)))
    new_h = max(1, int(round(h * scale)))

    # Sử dụng bộ lọc LANCZOS tốt nhất để giữ viền mượt khi thu/phóng
    resample_filter = getattr(getattr(Image, "Resampling", Image), "LANCZOS", Image.BICUBIC)
    resized_img = img.resize((new_w, new_h), resample=resample_filter)

    canvas = Image.new("RGBA", (target_size, target_size), (0, 0, 0, 0))
    offset_x = (target_size - new_w) // 2
    offset_y = (target_size - new_h) // 2

    # [FIX LỖI VIỀN ĐEN] Paste trực tiếp không dùng tham số mask
    # Việc này giữ nguyên 100% Alpha Channel của Lanczos mà không bị pha trộn với viền đen của canvas rỗng
    canvas.paste(resized_img, (offset_x, offset_y))
    return canvas


def batch_resize_folder(folder_path: str, target_size: int, overwrite: bool, log: LogFn,
                        progress: Callable[[int, int], None]) -> None:
    files = [f for f in os.listdir(folder_path) if f.lower().endswith(VALID_EXTENSIONS)]
    if not files:
        log(f"⚠️ Không tìm thấy file ảnh phù hợp trong: {folder_path}")
        return

    dest_folder = folder_path if overwrite else os.path.join(folder_path, f"resized_{target_size}")
    os.makedirs(dest_folder, exist_ok=True)
    log(f"🚀 Bắt đầu resize {len(files)} sticker sang canvas {target_size}x{target_size}...")

    success_count = 0
    for i, fname in enumerate(files, 1):
        src_path = os.path.join(folder_path, fname)
        try:
            with Image.open(src_path) as raw_img:
                padded = resize_and_pad_sticker(raw_img, target_size=target_size)
            out_name = os.path.splitext(fname)[0] + ".png"
            padded.save(os.path.join(dest_folder, out_name), "PNG")
            success_count += 1
        except Exception as err:
            log(f"❌ Lỗi xử lý {fname}: {err}")
        progress(i, len(files))

    log(f"✅ Hoàn thành resize {success_count}/{len(files)} sticker! Lưu tại: {dest_folder}")


def process_single_image(image_path: str, output_folder: str, log: LogFn, names_list: list | None = None) -> None:
    names_list = names_list or []
    filename = os.path.basename(image_path)
    filename_no_ext = os.path.splitext(filename)[0]

    try:
        pil_img = Image.open(image_path).convert("RGBA")
    except Exception as e:
        log(f"❌ Lỗi: Không thể đọc ảnh {filename}: {e}")
        return

    img_rgba = np.array(pil_img)
    alpha_channel = img_rgba[..., 3]

    if np.all(alpha_channel == 255):
        log(f"⚠️ Cảnh báo: Ảnh '{filename}' không có nền trong suốt (hoàn toàn đặc). Hãy dùng ảnh đã xóa phông!")

    mask_sticker = alpha_channel > 10
    valid_boxes = find_connected_boxes(mask_sticker, min_size=25)
    valid_boxes.sort(key=lambda b: b[1])

    sorted_boxes = []
    if valid_boxes:
        avg_h = sum(b[3] for b in valid_boxes) / len(valid_boxes)
        row_tolerance = avg_h * 0.5
        rows = []
        current_row = []
        current_y = valid_boxes[0][1]

        for box in valid_boxes:
            if abs(box[1] - current_y) <= row_tolerance:
                current_row.append(box)
            else:
                current_row.sort(key=lambda b: b[0])
                rows.append(current_row)
                current_row = [box]
                current_y = box[1]
        if current_row:
            current_row.sort(key=lambda b: b[0])
            rows.append(current_row)
        sorted_boxes = [box for row in rows for box in row]

    # [FIX LỖI CẮT LẸM VIỀN MỜ]: Thêm padding để bao lấy cả vùng bóng đổ/viền mờ mượt
    padding = 5

    for index, (x, y, w, h) in enumerate(sorted_boxes):
        # Tính toán tọa độ crop có padding (cộng thêm viền), giới hạn không để vượt quá kích thước ảnh
        y1 = max(0, y - padding)
        x1 = max(0, x - padding)
        y2 = min(img_rgba.shape[0], y + h + padding)
        x2 = min(img_rgba.shape[1], x + w + padding)
        crop_pil = Image.fromarray(img_rgba[y1:y2, x1:x2], mode="RGBA")

        if index < len(names_list):
            raw_name = str(names_list[index])
            safe_name = "".join([c for c in raw_name if c.isalnum() or c in (' ', '_', '-')]).strip()
            out_name = f"{safe_name}.png"
        else:
            out_name = f"{filename_no_ext}_sticker_{index + 1}.png"

        crop_pil.save(os.path.join(output_folder, out_name), "PNG")

    if not sorted_boxes:
        log(f"⚠️ {filename}: Không tìm thấy sticker nào (hoặc ảnh trống hoàn toàn).")
    else:
        log(f"✅ Đã xử lý {filename}: Tách {len(sorted_boxes)} stickers.")


# ======================================================================
# Luồng nền: Pillow/NumPy chạy ngoài UI thread để cửa sổ không bị đơ khi xử lý ảnh lớn
# ======================================================================
class TaskWorker(QThread):
    log = Signal(str)
    progress = Signal(int, int)

    def __init__(self, job: Callable[["TaskWorker"], None]):
        super().__init__()
        self._job = job

    def run(self):
        try:
            self._job(self)
        except Exception as err:
            self.log.emit(f"❌ Lỗi không mong muốn: {err}")


# ======================================================================
# Giao diện
# ======================================================================
def build_stylesheet(p: T.Palette) -> str:
    return f"""
    QWidget {{ font-family: {T.FONT_FAMILY_UI}; font-size: {T.TYPO_BODY_MD[0]}px; color: {p.text}; }}
    QWidget#Root {{ background: {p.background}; }}
    QLabel#Title {{ font-family: {T.FONT_FAMILY_HEADING}; font-size: {T.TYPO_HEADLINE_MD[0]}px; font-weight: 600; }}
    QLabel#Subtitle, QLabel#Hint {{ color: {p.text_muted}; font-size: {T.TYPO_BODY_SM[0]}px; }}
    QLabel#CardTitle {{ font-size: {T.TYPO_LABEL_MD[0]}px; font-weight: 600; color: {p.text_secondary}; }}
    QFrame#Card {{ background: {p.surface}; border: 1px solid {p.outline_variant}; border-radius: {T.RADIUS_LG}px; }}
    QFrame#DropZone {{
        background: {p.surface_low}; border: 1px dashed {p.outline}; border-radius: {T.RADIUS_MD}px;
    }}
    QFrame#DropZone[active="true"] {{ background: {p.primary_container}; border-color: {p.primary}; }}
    QLineEdit, QSpinBox, QPlainTextEdit, QListWidget {{
        background: {p.surface}; border: 1px solid {p.outline_variant}; border-radius: {T.RADIUS_DEFAULT}px;
        padding: 4px 6px; selection-background-color: {p.primary}; selection-color: {p.on_primary};
    }}
    QLineEdit:focus, QSpinBox:focus, QPlainTextEdit:focus {{ border-color: {p.primary}; }}
    QPlainTextEdit#Code, QPlainTextEdit#Log {{ font-family: {T.FONT_FAMILY_MONO}; font-size: {T.TYPO_BODY_SM[0]}px; }}
    QPlainTextEdit#Log {{ background: {p.surface_low}; }}
    QPushButton {{
        background: {p.surface_high}; border: 1px solid {p.outline_variant}; border-radius: {T.RADIUS_DEFAULT}px;
        padding: 0 12px; min-height: {T.CONTROL_HEIGHT}px; font-weight: 600; font-size: {T.TYPO_LABEL_MD[0]}px;
    }}
    QPushButton:hover {{ border-color: {p.outline}; }}
    QPushButton:pressed {{ background: {p.surface_highest}; }}
    QPushButton:disabled {{ color: {p.text_muted}; }}
    QPushButton#Primary {{
        background: {p.primary}; color: {p.on_primary}; border: none; min-height: 36px; font-size: {T.TYPO_BODY_MD[0]}px;
    }}
    QPushButton#Primary:hover {{ background: {p.primary_hover}; }}
    QPushButton#Primary:pressed {{ background: {p.primary_pressed}; }}
    QPushButton#Primary:disabled {{ background: {p.surface_highest}; color: {p.text_muted}; }}
    QPushButton#Ghost {{ background: transparent; border: none; color: {p.text_secondary}; }}
    QPushButton#Ghost:hover {{ color: {p.primary}; }}
    QTabWidget::pane {{ border: none; }}
    QTabBar::tab {{
        background: transparent; color: {p.text_secondary}; padding: 8px 14px; margin-right: 4px;
        border-bottom: 2px solid transparent; font-weight: 600;
    }}
    QTabBar::tab:selected {{ color: {p.primary}; border-bottom-color: {p.primary}; }}
    QTabBar::tab:hover:!selected {{ color: {p.text}; }}
    QProgressBar {{
        background: {p.surface_high}; border: none; border-radius: 3px; max-height: 6px; min-height: 6px;
    }}
    QProgressBar::chunk {{ background: {p.primary}; border-radius: 3px; }}
    """


def make_card(title: str, hint: str = "") -> tuple[QFrame, QVBoxLayout]:
    card = QFrame(objectName="Card")
    lay = QVBoxLayout(card)
    lay.setContentsMargins(T.SPACING_MD, 12, T.SPACING_MD, T.SPACING_MD)
    lay.setSpacing(T.SPACING_SM)
    head = QHBoxLayout()
    head.addWidget(QLabel(title, objectName="CardTitle"))
    head.addStretch()
    if hint:
        head.addWidget(QLabel(hint, objectName="Hint"))
    lay.addLayout(head)
    return card, lay


def folder_row(line_edit: QLineEdit, on_browse: Callable[[], None]) -> QHBoxLayout:
    row = QHBoxLayout()
    row.setSpacing(T.SPACING_SM)
    row.addWidget(line_edit, 1)
    browse = QPushButton("Chọn…")
    browse.clicked.connect(on_browse)
    open_btn = QPushButton("Mở", objectName="Ghost")
    open_btn.setToolTip("Mở thư mục trong Explorer")
    open_btn.clicked.connect(lambda: os.path.isdir(line_edit.text()) and
                             QDesktopServices.openUrl(QUrl.fromLocalFile(line_edit.text())))
    row.addWidget(browse)
    row.addWidget(open_btn)
    return row


class DropZone(QFrame):
    """Khu vực kéo-thả ảnh PNG/WebP; bấm vào để mở hộp chọn file."""
    files_dropped = Signal(list)
    clicked = Signal()

    def __init__(self):
        super().__init__(objectName="DropZone")
        self.setAcceptDrops(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(88)
        lay = QVBoxLayout(self)
        lay.setAlignment(Qt.AlignCenter)
        title = QLabel("Kéo thả ảnh đã xóa phông vào đây")
        title.setAlignment(Qt.AlignCenter)
        title.setStyleSheet("font-weight: 600; background: transparent;")
        sub = QLabel("hoặc bấm để chọn  ·  PNG / WebP có nền trong suốt", objectName="Hint")
        sub.setAlignment(Qt.AlignCenter)
        sub.setStyleSheet("background: transparent;")
        lay.addWidget(title)
        lay.addWidget(sub)

    def _set_active(self, active: bool):
        self.setProperty("active", active)
        self.style().unpolish(self)
        self.style().polish(self)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.clicked.emit()

    def dragEnterEvent(self, event):
        if any(u.toLocalFile().lower().endswith(VALID_EXTENSIONS) for u in event.mimeData().urls()):
            event.acceptProposedAction()
            self._set_active(True)

    def dragLeaveEvent(self, event):
        self._set_active(False)

    def dropEvent(self, event):
        self._set_active(False)
        paths = [u.toLocalFile() for u in event.mimeData().urls() if u.toLocalFile().lower().endswith(VALID_EXTENSIONS)]
        if paths:
            self.files_dropped.emit(paths)


class StickerExtractorApp(QWidget):
    def __init__(self):
        super().__init__(objectName="Root")
        self.setWindowTitle("Sticker Extractor")
        self.resize(1040, 720)
        self.setMinimumSize(860, 640)
        self.input_files: list[str] = []
        self.worker: TaskWorker | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(T.SPACING_LG, T.SPACING_MD, T.SPACING_LG, T.SPACING_LG)
        root.setSpacing(T.SPACING_MD)

        header = QVBoxLayout()
        header.setSpacing(2)
        header.addWidget(QLabel("Sticker Extractor", objectName="Title"))
        header.addWidget(QLabel("Tách sticker từ ảnh đã xóa phông, đặt tên theo JSON và chuẩn hóa canvas vuông.",
                                objectName="Subtitle"))
        root.addLayout(header)

        body = QHBoxLayout()
        body.setSpacing(T.SPACING_MD)
        tabs = QTabWidget()
        tabs.addTab(self._build_extract_tab(), "Tách sticker")
        tabs.addTab(self._build_resize_tab(), "Resize canvas")
        body.addWidget(tabs, 3)
        body.addWidget(self._build_log_panel(), 2)
        root.addLayout(body, 1)

        self.log("Sẵn sàng. Cần ảnh PNG/WebP đã xóa phông (nền trong suốt).")

    # ---------------- Tab tách sticker ----------------
    def _build_extract_tab(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, T.SPACING_SM, 0, 0)
        lay.setSpacing(12)

        card, c = make_card("1 · Ảnh nguồn")
        self.drop_zone = DropZone()
        self.drop_zone.clicked.connect(self.select_input)
        self.drop_zone.files_dropped.connect(self.add_input_files)
        c.addWidget(self.drop_zone)
        self.file_list = QListWidget()
        self.file_list.setFixedHeight(72)
        self.file_list.setVisible(False)
        c.addWidget(self.file_list)
        list_bar = QHBoxLayout()
        self.lbl_input = QLabel("Chưa chọn ảnh nào", objectName="Hint")
        list_bar.addWidget(self.lbl_input)
        list_bar.addStretch()
        self.btn_clear = QPushButton("Xóa danh sách", objectName="Ghost")
        self.btn_clear.clicked.connect(self.clear_input)
        self.btn_clear.setVisible(False)
        list_bar.addWidget(self.btn_clear)
        c.addLayout(list_bar)
        lay.addWidget(card)

        card, c = make_card("2 · Thư mục lưu sticker")
        self.output_edit = QLineEdit()
        self.output_edit.setPlaceholderText("Chọn nơi lưu các sticker đã tách")
        c.addLayout(folder_row(self.output_edit, self.select_output))
        lay.addWidget(card)

        card, c = make_card("3 · Danh sách tên", "Tùy chọn")
        c.addWidget(QLabel("JSON có mảng \"names\"; tên gán theo thứ tự trái → phải, trên → dưới.",
                           objectName="Hint", wordWrap=True))
        self.json_input = QPlainTextEdit(objectName="Code")
        self.json_input.setPlainText(DEFAULT_JSON)
        self.json_input.setMinimumHeight(72)
        c.addWidget(self.json_input)
        lay.addWidget(card, 1)

        self.btn_run = QPushButton("Bắt đầu tách sticker", objectName="Primary")
        self.btn_run.clicked.connect(self.run_processing)
        lay.addWidget(self.btn_run)
        return page

    # ---------------- Tab resize ----------------
    def _build_resize_tab(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, T.SPACING_SM, 0, 0)
        lay.setSpacing(12)

        card, c = make_card("Thư mục sticker cần chuẩn hóa")
        self.resize_dir_edit = QLineEdit(DEFAULT_STICKER_DIR if os.path.isdir(DEFAULT_STICKER_DIR) else "")
        self.resize_dir_edit.setPlaceholderText("Thư mục chứa PNG/WebP")
        c.addLayout(folder_row(self.resize_dir_edit, self.select_resize_dir))
        lay.addWidget(card)

        card, c = make_card("Tùy chọn")
        row = QHBoxLayout()
        row.setSpacing(T.SPACING_SM)
        row.addWidget(QLabel("Kích thước canvas"))
        self.size_spin = QSpinBox()
        self.size_spin.setRange(16, 8192)
        self.size_spin.setSingleStep(64)
        self.size_spin.setValue(512)
        self.size_spin.setSuffix(" px")
        self.size_spin.setFixedWidth(110)
        row.addWidget(self.size_spin)
        for preset in (256, 512, 1024):
            btn = QPushButton(str(preset), objectName="Ghost")
            btn.clicked.connect(lambda _=False, v=preset: self.size_spin.setValue(v))
            row.addWidget(btn)
        row.addStretch()
        c.addLayout(row)
        self.overwrite_check = QCheckBox("Ghi đè file gốc")
        self.overwrite_check.setChecked(True)
        c.addWidget(self.overwrite_check)
        c.addWidget(QLabel("Bỏ chọn để lưu sang thư mục con resized_<size>. Sticker được scale giữ tỉ lệ "
                           "và căn giữa trên nền trong suốt.", objectName="Hint", wordWrap=True))
        lay.addWidget(card)
        lay.addStretch()

        self.btn_batch_resize = QPushButton("Resize hàng loạt", objectName="Primary")
        self.btn_batch_resize.clicked.connect(self.run_batch_resize)
        lay.addWidget(self.btn_batch_resize)
        return page

    # ---------------- Nhật ký ----------------
    def _build_log_panel(self) -> QFrame:
        card, c = make_card("Nhật ký")
        card.setMinimumWidth(320)
        clear =QPushButton("Xóa", objectName="Ghost")
        clear.clicked.connect(lambda: self.log_area.clear())
        c.itemAt(0).layout().addWidget(clear)
        self.log_area = QPlainTextEdit(objectName="Log", readOnly=True)
        c.addWidget(self.log_area, 1)
        self.progress = QProgressBar(textVisible=False)
        self.progress.setValue(0)
        c.addWidget(self.progress)
        self.lbl_status = QLabel("Chờ thao tác", objectName="Hint")
        c.addWidget(self.lbl_status)
        return card

    def log(self, text: str):
        self.log_area.appendPlainText(text)

    def on_progress(self, done: int, total: int):
        self.progress.setMaximum(max(total, 1))
        self.progress.setValue(done)
        self.lbl_status.setText(f"Đang xử lý {done}/{total}")

    # ---------------- Chọn file / thư mục ----------------
    def select_input(self):
        files, _ = QFileDialog.getOpenFileNames(self, "Chọn ảnh đã xóa phông", "", "Ảnh (*.png *.webp)")
        if files:
            self.add_input_files(files)

    def add_input_files(self, files: list[str]):
        for f in files:
            if f not in self.input_files:
                self.input_files.append(f)
        self._refresh_input_list()
        if not self.output_edit.text():
            self.output_edit.setText(os.path.dirname(self.input_files[0]))

    def clear_input(self):
        self.input_files.clear()
        self._refresh_input_list()

    def _refresh_input_list(self):
        self.file_list.clear()
        self.file_list.addItems(os.path.basename(f) for f in self.input_files)
        has_files = bool(self.input_files)
        self.file_list.setVisible(has_files)
        self.btn_clear.setVisible(has_files)
        self.lbl_input.setText(f"Đã chọn {len(self.input_files)} ảnh" if has_files else "Chưa chọn ảnh nào")

    def select_output(self):
        folder = QFileDialog.getExistingDirectory(self, "Chọn thư mục lưu", self.output_edit.text())
        if folder:
            self.output_edit.setText(folder)

    def select_resize_dir(self):
        folder = QFileDialog.getExistingDirectory(self, "Chọn thư mục chứa sticker cần resize",
                                                  self.resize_dir_edit.text())
        if folder:
            self.resize_dir_edit.setText(folder)

    # ---------------- Chạy tác vụ ----------------
    def _start(self, job: Callable[[TaskWorker], None], done_message: str):
        self.log("─" * 40)
        self.progress.setValue(0)
        self.btn_run.setEnabled(False)
        self.btn_batch_resize.setEnabled(False)
        self.worker = TaskWorker(job)
        self.worker.log.connect(self.log)
        self.worker.progress.connect(self.on_progress)
        self.worker.finished.connect(lambda: self._on_finished(done_message))
        self.worker.start()

    def _on_finished(self, done_message: str):
        self.btn_run.setEnabled(True)
        self.btn_batch_resize.setEnabled(True)
        self.lbl_status.setText(done_message)
        self.worker = None

    def run_batch_resize(self):
        folder = self.resize_dir_edit.text().strip()
        if not folder or not os.path.isdir(folder):
            QMessageBox.warning(self, "Thiếu thông tin", f"Thư mục không tồn tại:\n{folder}")
            return
        size, overwrite = self.size_spin.value(), self.overwrite_check.isChecked()
        self._start(lambda w: batch_resize_folder(folder, size, overwrite, w.log.emit, w.progress.emit),
                    "Đã chuẩn hóa sticker về khung vuông trong suốt")

    def run_processing(self):
        if not self.input_files:
            QMessageBox.warning(self, "Thiếu thông tin", "Vui lòng chọn ít nhất 1 ảnh đầu vào!")
            return
        output_folder = self.output_edit.text().strip()
        if not output_folder:
            QMessageBox.warning(self, "Thiếu thông tin", "Vui lòng chọn thư mục lưu kết quả!")
            return

        names_list = []
        json_text = self.json_input.toPlainText().strip()
        if json_text:
            try:
                names_list = json.loads(json_text).get("names", [])
            except (json.JSONDecodeError, AttributeError):
                QMessageBox.critical(self, "Lỗi JSON", "Định dạng JSON không hợp lệ! Vui lòng kiểm tra lại cấu trúc.")
                return
            if not isinstance(names_list, list):
                names_list = []

        os.makedirs(output_folder, exist_ok=True)
        files = list(self.input_files)

        def job(w: TaskWorker):
            if names_list:
                w.log.emit(f"📌 Đã nhận diện {len(names_list)} tên từ JSON.")
            for i, img_path in enumerate(files, 1):
                process_single_image(img_path, output_folder, w.log.emit, names_list)
                w.progress.emit(i, len(files))
            w.log.emit("🎉 HOÀN THÀNH TẤT CẢ!")

        self._start(job, f"Đã xử lý xong {len(files)} ảnh")

    def closeEvent(self, event):
        if self.worker and self.worker.isRunning():
            QMessageBox.information(self, "Đang xử lý", "Vui lòng chờ tác vụ hiện tại hoàn tất.")
            event.ignore()
            return
        super().closeEvent(event)


if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setFont(QFont("Segoe UI", 10))
    app.setStyleSheet(build_stylesheet(T.LIGHT))
    window = StickerExtractorApp()
    window.show()
    sys.exit(app.exec())
