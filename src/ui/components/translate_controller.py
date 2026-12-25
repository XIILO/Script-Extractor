# -*- coding: utf-8 -*-
"""Lệnh dịch phụ đề: chạy thẳng theo Cài đặt -> Cấu hình AI -> LLM, dịch nền rồi thay trong kịch bản hoặc ghi SRT mới."""
from __future__ import annotations

import os
import threading

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QFileDialog

from src.core.event_bus import event_bus
from src.core.system_settings import SystemSettingsManager
from src.processors.subtitle_translator import (
    resolve_translation_style,
    spellcheck_texts,
    target_language,
    translate_texts,
)
from src.services import local_llm
from src.services.llm_api_service import BUILTIN_BASE_URL, BUILTIN_PROVIDER_ID, LLMAPIService
from src.ui.background import run_in_background
from src.ui.components.themed_confirm_dialog import ThemedConfirmDialog, ThemedProgressDialog

REQUEST_TIMEOUT_SEC = 120.0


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

    def start(self, target_indices: set[int] | None = None, mode: str = "translate") -> None:
        """target_indices: chỉ số khối trong kịch bản; None = toàn bộ. mode: 'translate' | 'spellcheck'."""
        is_spellcheck = (mode == "spellcheck")
        if self.is_busy:
            return
        settings = SystemSettingsManager().settings
        if is_spellcheck and not getattr(settings, "enable_spellcheck", True):
            event_bus.notify.emit("info", "Tính năng Sửa chính tả đang tắt trong Cài đặt ▸ Cấu hình AI.", 3500)
            return
        panel = self._win.script_editor_panel
        vm = panel.vm
        panel.commit_pending_edits()
        rows = {i: b for i, b in enumerate(vm.blocks)
                if (target_indices is None or i in target_indices)
                and (b.text or "").strip() and not b.is_metadata and not b.is_header_metadata}
        if not rows:
            event_bus.notify.emit(
                "info",
                "Không có câu nào để sửa chính tả." if is_spellcheck else "Không có câu nào để dịch.",
                2500,
            )
            return
        code, language = target_language(settings.translate_language)
        _, _, style_instruction = resolve_translation_style(
            getattr(settings, "translate_style", "natural"),
            getattr(settings, "custom_translation_styles", []),
        )
        config = LLMAPIService.load_llm_config()
        builtin = settings.translate_engine != "provider" or config["provider"] == BUILTIN_PROVIDER_ID
        model_id = local_llm.resolve_model_id(getattr(settings, "translate_builtin_model", None))
        spec = local_llm.get_model_spec(model_id)
        output_mode = "replace" if is_spellcheck else str(getattr(settings, "translate_output", "replace") or "replace")
        if output_mode == "replace":
            rows = {i: b for i, b in rows.items() if not b.locked and not b.disabled}
            if not rows:
                event_bus.notify.emit("warning", "Các câu này đang khoá hoặc đang tắt nên không thay được.", 3500)
                return
        if builtin and local_llm.is_downloading():
            event_bus.notify.emit(
                "warning",
                f"{spec['label']} đang được tải, xong rồi hãy {'sửa chính tả' if is_spellcheck else 'dịch'}.",
                4000,
            )
            return
        if builtin and not self._confirm_download(model_id, is_spellcheck=is_spellcheck):
            return
        if builtin:
            config = {"base_url": BUILTIN_BASE_URL, "model_name": spec["label"], "api_key": ""}

        items = [(b.start, b.end, b.text) for b in rows.values()]
        if output_mode in ("replace", "new_track"):
            if output_mode == "new_track":
                on_done = lambda result: self._create_new_caption_track(list(rows), items, result, code, language)
            else:
                on_done = lambda result: self._replace_in_script(list(rows), items, result, is_spellcheck=is_spellcheck)
            if model_id == local_llm.DEFAULT_MODEL_ID and not is_spellcheck:
                self._run(items, language, config, builtin, None, on_done)
            else:
                self._run(items, language, config, builtin, None, on_done, model_id=model_id, mode=mode)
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
        if model_id == local_llm.DEFAULT_MODEL_ID:
            self._run(items, language, config, builtin, dst, lambda result: self._report(
                result, list(rows), f"Đã dịch {len(items)} câu -> {os.path.basename(dst)}"))
        else:
            self._run(items, language, config, builtin, dst, lambda result: self._report(
                result, list(rows), f"Đã dịch {len(items)} câu -> {os.path.basename(dst)}"), model_id=model_id)

    def _create_new_caption_track(
        self,
        indices: list[int],
        items: list[tuple[str, str, str]],
        result,
        lang_code: str,
        language: str,
    ) -> None:
        from src.core.types import SubtitleBlock

        panel = self._win.script_editor_panel
        blocks = panel.vm.blocks
        media_studio = getattr(self._win, "media_studio", None)
        audio_station = getattr(media_studio, "audio_station", None) if media_studio else None
        canvas = getattr(audio_station, "timeline_canvas", None) if audio_station else None
        seq = getattr(canvas, "sequence", None) if canvas else None
        if canvas is None or seq is None:
            self._replace_in_script(indices, items, result, is_spellcheck=False)
            return

        active_track = getattr(seq, "active_caption_track", None)
        if callable(active_track):
            active_track = active_track()
        if active_track is not None:
            active_track.subtitle_blocks = list(blocks)

        new_blocks: list[SubtitleBlock] = []
        for idx, (_s, _e, _old), translated in zip(indices, items, result.texts):
            if not (0 <= idx < len(blocks)):
                continue
            src_b = blocks[idx]
            new_blocks.append(SubtitleBlock(
                start=src_b.start,
                end=src_b.end,
                text=translated,
                is_metadata=False,
                words=list(src_b.words) if getattr(src_b, "words", None) else None,
                source=f"translate:{lang_code}",
                words_source=getattr(src_b, "words_source", ""),
            ))

        track = canvas.add_track("caption")
        track.subtitle_blocks = new_blocks
        seq.set_active_caption_track(track)
        if hasattr(self._win, "_on_caption_track_focused"):
            self._win._on_caption_track_focused(track)
        canvas.refresh_layout()
        canvas.track_state_changed.emit()
        canvas.update()
        self._report(result, indices, f"Đã tạo track {track.name} ({len(new_blocks)} câu dịch sang {language})")

    def _replace_in_script(self, indices: list[int], items: list[tuple[str, str, str]], result,
                           *, is_spellcheck: bool = False) -> None:
        panel = self._win.script_editor_panel
        blocks = panel.vm.blocks
        # Chỉ thay câu vẫn còn đúng chữ đã gửi đi: kịch bản đổi trong lúc chờ thì không ghi nhầm khối
        changes = {i: text for i, (_, _, old), text in zip(indices, items, result.texts)
                   if text != old and i < len(blocks) and blocks[i].text == old}
        if panel.apply_block_texts(changes):
            self.script_changed.emit()
        if is_spellcheck:
            msg = (f"Đã sửa chính tả {len(changes)} câu (Ctrl+Z để hoàn tác)"
                   if changes else "Chính tả các câu đã chuẩn, không cần sửa")
        else:
            msg = f"Đã dịch {len(changes)} câu (Ctrl+Z để hoàn tác)"
        self._report(result, indices, msg, is_spellcheck=is_spellcheck)

    @staticmethod
    def _report(result, indices: list[int], message: str, *, is_spellcheck: bool = False) -> None:
        if not result.failed:
            event_bus.notify.emit("success", f"{message}.", 5000)
            return
        shown = ", ".join(str(indices[k] + 1) for k in result.failed[:8]) + ("..." if len(result.failed) > 8 else "")
        verb = "chưa sửa chính tả được" if is_spellcheck else "chưa dịch được"
        event_bus.notify.emit("warning", f"{message}. {len(result.failed)} câu {verb} (câu {shown}).", 7000)

    def _confirm_download(self, model_id: str | None = None, *, is_spellcheck: bool = False) -> bool:
        spec = local_llm.get_model_spec(model_id)
        size = (
            local_llm.missing_bytes()
            if (model_id is None or model_id == local_llm.DEFAULT_MODEL_ID)
            else local_llm.missing_bytes(model_id)
        )
        action_verb = "sửa chính tả" if is_spellcheck else "dịch"
        return not size or ThemedConfirmDialog.ask_confirm(
            self._win, title="Tải model AI" if is_spellcheck else "Tải model dịch",
            message=f"Cần tải {spec['label']} ({size / 1e9:.1f} GB) một lần duy nhất. Sau đó {action_verb} được cả khi không có mạng.",
            icon_name="refresh", tone="info", primary_text="Tải và chạy" if is_spellcheck else "Tải và dịch", cancel_text="Hủy")

    def _run(self, rows: list[tuple[str, str, str]], language: str, config: dict, builtin: bool,
             dst: str | None, on_result, model_id: str | None = None, mode: str = "translate") -> None:
        """Chạy LLM nền (dịch hoặc sửa chính tả); có `dst` thì ghi luôn ra SRT ở luồng nền."""
        is_spellcheck = (mode == "spellcheck")
        cancel = self._cancel = threading.Event()
        dlg = self._dlg = ThemedProgressDialog(
            self._win,
            title="Sửa chính tả phụ đề" if is_spellcheck else "Dịch phụ đề",
            message="Đang chuẩn bị...",
        )

        dlg.canceled.connect(self.cancel)

        def _worker():
            from src.services.subtitle_service import SubtitleService

            if builtin:
                active_mid = model_id or local_llm.DEFAULT_MODEL_ID
                spec = local_llm.get_model_spec(active_mid)
                need = local_llm.missing_bytes() if active_mid == local_llm.DEFAULT_MODEL_ID else local_llm.missing_bytes(active_mid)
                if need:
                    self._progress.emit(0, f"Đang tải {spec['label']}...")
                    if active_mid == local_llm.DEFAULT_MODEL_ID:
                        local_llm.download(lambda p: self._progress.emit(int(p * 100), ""), cancel)
                    else:
                        local_llm.download(lambda p: self._progress.emit(int(p * 100), ""), cancel, model_id=active_mid)
                self._progress.emit(0, f"Đang khởi động {spec['label']}...")
                if active_mid == local_llm.DEFAULT_MODEL_ID:
                    local_llm.ensure_running()
                else:
                    local_llm.ensure_running(active_mid)
            self._progress.emit(
                0,
                f"Đang sửa chính tả {len(rows)} câu..." if is_spellcheck else f"Đang dịch {len(rows)} câu sang {language}...",
            )

            sys_prompt = (
                "Bạn là biên tập viên sửa chính tả phụ đề chuyên nghiệp."
                if is_spellcheck
                else "Bạn là người dịch phụ đề chuyên nghiệp."
            )

            def _ask(prompt: str) -> str:
                return LLMAPIService.fetch_ai_sync(
                    config["base_url"], config["api_key"], config["model_name"],
                    sys_prompt, prompt, timeout_sec=REQUEST_TIMEOUT_SEC)

            if is_spellcheck:
                result = spellcheck_texts([r[2] for r in rows], _ask,
                                          lambda done, total: self._progress.emit(done * 100 // total, ""), cancel)
            else:
                cur_settings = SystemSettingsManager().settings
                _, _, cur_style_instr = resolve_translation_style(
                    getattr(cur_settings, "translate_style", "natural"),
                    getattr(cur_settings, "custom_translation_styles", []),
                )
                result = translate_texts([r[2] for r in rows], language, _ask,
                                         lambda done, total: self._progress.emit(done * 100 // total, ""), cancel,
                                         style_instruction=cur_style_instr)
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
                msg = "Đã dừng sửa chính tả, không có gì thay đổi." if is_spellcheck else "Đã dừng dịch, không có gì thay đổi."
                event_bus.notify.emit("info", msg, 3000)
            else:
                prefix = "Không sửa chính tả được" if is_spellcheck else "Không dịch được"
                event_bus.notify.emit("error", f"{prefix}: {err}", 6000)

        run_in_background(_worker, _done, _failed)
        dlg.show()
