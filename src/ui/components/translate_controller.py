# -*- coding: utf-8 -*-
"""Lệnh 'Dịch phụ đề...': chọn ngôn ngữ, tải model tích hợp nếu thiếu, dịch nền rồi thay trong kịch bản hoặc ghi SRT mới."""
from __future__ import annotations

import os
import threading

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QComboBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from src.core.event_bus import event_bus
from src.processors.subtitle_translator import TARGET_LANGUAGES, translate_texts
from src.services import local_llm
from src.services.llm_api_service import BUILTIN_BASE_URL, BUILTIN_PROVIDER_ID, LLMAPIService
from src.ui import design_tokens as T
from src.ui.background import run_in_background
from src.ui.components.themed_confirm_dialog import ThemedConfirmDialog, ThemedProgressDialog

REQUEST_TIMEOUT_SEC = 120.0


class TranslateDialog(QDialog):
    """Chọn ngôn ngữ đích, nơi dịch (model tích hợp hoặc nhà cung cấp trong Cài đặt) và nơi đặt kết quả."""

    def __init__(self, count: int, config: dict, in_place: bool, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Dịch phụ đề")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.setSpacing(T.SPACING_MD)
        form = QFormLayout()
        form.setSpacing(T.SPACING_MD)
        self.cmb_language = QComboBox(self)
        for code, label in TARGET_LANGUAGES:
            self.cmb_language.addItem(label, code)
        self.cmb_engine = QComboBox(self)
        self.cmb_engine.addItem(f"Trên máy này ({local_llm.MODEL_LABEL})", BUILTIN_PROVIDER_ID)
        if config["provider"] != BUILTIN_PROVIDER_ID:
            preset = LLMAPIService.get_llm_provider(config["provider"])
            self.cmb_engine.addItem(f"{preset['label']}: {config['model_name']}", config["provider"])
        self.cmb_output = QComboBox(self)
        self.cmb_output.addItem("Thay ngay trong kịch bản", True)
        self.cmb_output.addItem("Lưu thành tệp SRT mới", False)
        self.cmb_output.setCurrentIndex(0 if in_place else 1)
        for combo in (self.cmb_language, self.cmb_engine, self.cmb_output):
            combo.setFixedSize(T.SETTINGS_CONTROL_W, T.SETTINGS_CONTROL_H)
        form.addRow("Dịch sang", self.cmb_language)
        form.addRow("Dịch bằng", self.cmb_engine)
        form.addRow("Kết quả", self.cmb_output)
        lay.addLayout(form)
        hint = QLabel(f"{count} câu, giữ nguyên mốc thời gian. Thay trong kịch bản thì hoàn tác được bằng Ctrl+Z. Nên đọc lại trước khi dùng.", self)
        hint.setObjectName("settingsHint")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        row = QHBoxLayout()
        row.addStretch(1)
        btn_cancel = QPushButton("Hủy", self)
        btn_cancel.clicked.connect(self.reject)
        btn_ok = QPushButton("Dịch", self)
        btn_ok.setObjectName("primaryButton")
        btn_ok.setDefault(True)
        btn_ok.clicked.connect(self.accept)
        for btn in (btn_cancel, btn_ok):
            btn.setFixedHeight(T.CONTROL_HEIGHT + 4)
            row.addWidget(btn)
        lay.addLayout(row)


class TranslateController(QObject):
    script_changed = Signal()     # đã thay chữ trong kịch bản
    _progress = Signal(int, str)  # (phần trăm, chữ; rỗng = giữ chữ cũ): phát từ luồng nền

    def __init__(self, window):
        super().__init__(window)
        self._win = window
        self._cancel: threading.Event | None = None
        self._dlg: ThemedProgressDialog | None = None
        # Nối với method của QObject này (không phải hàm lồng) để Qt chuyển tín hiệu từ luồng nền về luồng giao diện
        self._progress.connect(self._on_progress)

    @property
    def is_busy(self) -> bool:
        return self._cancel is not None

    def cancel(self) -> None:
        if self._cancel is not None:
            self._cancel.set()
            local_llm.stop()  # cắt ngay lượt đang nạp/đang trả lời thay vì bắt người dùng chờ nó xong

    def _on_progress(self, percent: int, message: str) -> None:
        if self._dlg is None:
            return
        self._dlg.setValue(percent)
        if message:
            self._dlg.lbl_msg.setText(message)

    def start(self, target_indices: set[int] | None = None) -> None:
        """target_indices: chỉ số khối trong kịch bản; None = toàn bộ."""
        if self.is_busy:
            return
        panel = self._win.script_editor_panel
        vm = panel.vm
        panel.commit_pending_edits()
        rows = {i: b for i, b in enumerate(vm.blocks)
                if (target_indices is None or i in target_indices)
                and (b.text or "").strip() and not b.is_metadata and not b.is_header_metadata}
        if not rows:
            event_bus.notify.emit("info", "Không có câu nào để dịch.", 2500)
            return
        config = LLMAPIService.load_llm_config()
        dlg = TranslateDialog(len(rows), config, target_indices is not None, self._win)
        if dlg.exec() != QDialog.Accepted:
            return
        code, language = dlg.cmb_language.currentData(), dlg.cmb_language.currentText()
        builtin = dlg.cmb_engine.currentData() == BUILTIN_PROVIDER_ID
        in_place = dlg.cmb_output.currentData()
        if in_place:
            rows = {i: b for i, b in rows.items() if not b.locked and not b.disabled}
            if not rows:
                event_bus.notify.emit("warning", "Các câu này đang khoá hoặc đang tắt nên không thay được.", 3500)
                return
        if builtin and not self._confirm_download():
            return
        if builtin:
            config = {"base_url": BUILTIN_BASE_URL, "model_name": local_llm.MODEL_LABEL, "api_key": ""}

        items = [(b.start, b.end, b.text) for b in rows.values()]
        if in_place:
            self._run(items, language, config, builtin, None,
                      lambda result: self._replace_in_script(list(rows), items, result))
            return
        source = vm.current_file_path or ""
        stem = os.path.splitext(os.path.basename(source))[0] or "phu_de"
        dst, _ = QFileDialog.getSaveFileName(
            self._win, "Lưu bản dịch", os.path.join(os.path.dirname(source), f"{stem}.{code}.srt"), "Phụ đề SRT (*.srt)")
        if not dst:
            return
        if source and os.path.normcase(os.path.abspath(dst)) == os.path.normcase(os.path.abspath(source)):
            event_bus.notify.emit("warning", "Hãy chọn tên khác: bản dịch không ghi đè lên phụ đề gốc.", 4000)
            return
        self._run(items, language, config, builtin, dst, lambda result: self._report(
            result, list(rows), f"Đã dịch {len(items)} câu -> {os.path.basename(dst)}"))

    def _replace_in_script(self, indices: list[int], items: list[tuple[str, str, str]], result) -> None:
        panel = self._win.script_editor_panel
        blocks = panel.vm.blocks
        # Chỉ thay câu vẫn còn đúng chữ đã gửi đi dịch: kịch bản đổi trong lúc chờ thì không ghi nhầm khối
        changes = {i: text for i, (_, _, old), text in zip(indices, items, result.texts)
                   if text != old and i < len(blocks) and blocks[i].text == old}
        if panel.apply_block_texts(changes):
            self.script_changed.emit()
        self._report(result, indices, f"Đã dịch {len(changes)} câu (Ctrl+Z để hoàn tác)")

    @staticmethod
    def _report(result, indices: list[int], message: str) -> None:
        if not result.failed:
            event_bus.notify.emit("success", f"{message}.", 5000)
            return
        shown = ", ".join(str(indices[k] + 1) for k in result.failed[:8]) + ("..." if len(result.failed) > 8 else "")
        event_bus.notify.emit("warning", f"{message}. {len(result.failed)} câu chưa dịch được (câu {shown}).", 7000)

    def _confirm_download(self) -> bool:
        size = local_llm.missing_bytes()
        return not size or ThemedConfirmDialog.ask_confirm(
            self._win, title="Tải model dịch",
            message=f"Cần tải {local_llm.MODEL_LABEL} ({size / 1e9:.1f} GB) một lần duy nhất. Sau đó dịch được cả khi không có mạng.",
            icon_name="refresh", tone="info", primary_text="Tải và dịch", cancel_text="Hủy")

    def _run(self, rows: list[tuple[str, str, str]], language: str, config: dict, builtin: bool,
             dst: str | None, on_result) -> None:
        """Dịch nền; có `dst` thì ghi luôn ra SRT ở luồng nền, rồi gọi on_result(kết quả) trên luồng giao diện."""
        cancel = self._cancel = threading.Event()
        dlg = self._dlg = ThemedProgressDialog(self._win, title="Dịch phụ đề", message="Đang chuẩn bị...")

        dlg.canceled.connect(self.cancel)

        def _worker():
            from src.services.subtitle_service import SubtitleService

            if builtin:
                if local_llm.missing_bytes():
                    self._progress.emit(0, f"Đang tải {local_llm.MODEL_LABEL}...")
                    local_llm.download(lambda p: self._progress.emit(int(p * 100), ""), cancel)
                self._progress.emit(0, f"Đang khởi động {local_llm.MODEL_LABEL}...")
                local_llm.ensure_running()
            self._progress.emit(0, f"Đang dịch {len(rows)} câu sang {language}...")

            def _ask(prompt: str) -> str:
                return LLMAPIService.fetch_ai_sync(
                    config["base_url"], config["api_key"], config["model_name"],
                    "Bạn là người dịch phụ đề chuyên nghiệp.", prompt, timeout_sec=REQUEST_TIMEOUT_SEC)

            result = translate_texts([r[2] for r in rows], language, _ask,
                                     lambda done, total: self._progress.emit(done * 100 // total, ""), cancel)
            if dst:
                SubtitleService(None, None).write_output(
                    dst, [{"start": s, "end": e, "text": t} for (s, e, _), t in zip(rows, result.texts)], "srt")
            return result

        def _cleanup() -> None:
            self._cancel = self._dlg = None
            dlg.close()
            dlg.deleteLater()

        def _done(result) -> None:
            _cleanup()
            on_result(result)

        def _failed(err: Exception) -> None:
            _cleanup()
            if getattr(err, "is_cancellation", False):
                event_bus.notify.emit("info", "Đã dừng dịch, không có gì thay đổi.", 3000)
            else:
                event_bus.notify.emit("error", f"Không dịch được: {err}", 6000)

        run_in_background(_worker, _done, _failed)
        dlg.show()
