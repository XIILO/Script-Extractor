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
    build_spellcheck_system_prompt,
    build_translation_system_prompt,
    resolve_translation_style,
    spellcheck_texts,
    target_language,
    translate_sentence_blocks,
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

    def start(self, target_indices: set[int] | None = None, mode: str = "translate",
              language_code: str | None = None, *, silent_unready: bool = False) -> None:
        """target_indices: chỉ số khối trong kịch bản; None = toàn bộ. mode: 'translate' | 'spellcheck'."""
        is_spellcheck = (mode == "spellcheck")
        if self.is_busy:
            return
        settings = SystemSettingsManager().settings
        if is_spellcheck and not silent_unready and not getattr(settings, "enable_spellcheck", True):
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
        code, language = target_language(language_code or settings.translate_language)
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
        elif output_mode == "new_track":
            rows = {i: b for i, b in rows.items() if not b.disabled}
            if not rows:
                event_bus.notify.emit("warning", "Các câu này đang tắt nên không dịch sang track mới được.", 3500)
                return
        if builtin and local_llm.is_downloading():
            event_bus.notify.emit(
                "warning",
                f"{spec['label']} đang được tải, xong rồi hãy {'sửa chính tả' if is_spellcheck else 'dịch'}.",
                4000,
            )
            return
        if builtin and silent_unready:
            need = (
                local_llm.missing_bytes()
                if (model_id is None or model_id == local_llm.DEFAULT_MODEL_ID)
                else local_llm.missing_bytes(model_id)
            )
            if need > 0:
                event_bus.notify.emit(
                    "info",
                    f"Chưa tải {spec['label']} nên bỏ qua tự kiểm tra chính tả sau tạo phụ đề.",
                    3500,
                )
                return
        elif builtin and not self._confirm_download(model_id, is_spellcheck=is_spellcheck):
            return
        if builtin:
            config = {"base_url": BUILTIN_BASE_URL, "model_name": spec["label"], "api_key": ""}

        items = [(b.start, b.end, b.text) for b in rows.values()]
        cues_ms = [(b.start_ms, b.end_ms, b.text) for b in rows.values()]
        whole_script_unlocked = (
            target_indices is None
            and not is_spellcheck
            and hasattr(vm, "replace_blocks_in_ranges")
            and not any(
                (getattr(b, "locked", False) or getattr(b, "disabled", False))
                for b in vm.blocks
                if not getattr(b, "is_metadata", False) and not getattr(b, "is_header_metadata", False)
            )
        )
        use_sentence_mode = (
            not is_spellcheck
            and getattr(settings, "translate_mode", "smart_balanced") != "line_by_line"
            and (output_mode in ("new_track", "srt") or whole_script_unlocked)
        )
        if output_mode in ("replace", "new_track"):
            if output_mode == "new_track":
                media_studio = getattr(self._win, "media_studio", None)
                audio_st = getattr(media_studio, "audio_station", None) if media_studio else None
                canvas = getattr(audio_st, "timeline_canvas", None) if audio_st else None
                seq = getattr(canvas, "sequence", None) if canvas else None
                src_track = getattr(seq, "active_caption_track", None) if seq else None
                if callable(src_track):
                    src_track = src_track()
                snapshot = [
                    (
                        i,
                        b.start,
                        b.end,
                        b.start_ms,
                        b.end_ms,
                        list(b.words) if getattr(b, "words", None) else None,
                        getattr(b, "words_source", ""),
                    )
                    for i, b in rows.items()
                ]
                on_done = lambda result: self._create_new_caption_track(
                    list(rows), items, result, code, language, src_track=src_track, snapshot=snapshot
                )
            else:
                replace_ranges = [(int(b.start_ms), max(int(b.start_ms) + 1, int(b.end_ms))) for b in rows.values()]
                on_done = lambda result: self._replace_in_script(
                    list(rows),
                    items,
                    result,
                    is_spellcheck=is_spellcheck,
                    lang_code=code,
                    replace_ranges=replace_ranges,
                )
            kw: dict = {}
            if model_id != local_llm.DEFAULT_MODEL_ID or is_spellcheck:
                kw["model_id"] = model_id
            if is_spellcheck:
                kw["mode"] = mode
            if use_sentence_mode:
                kw["sentence_cues"] = cues_ms
                kw["lang_code"] = code
            self._run(items, language, config, builtin, None, on_done, **kw)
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
        kw_srt: dict = {}
        if model_id != local_llm.DEFAULT_MODEL_ID:
            kw_srt["model_id"] = model_id
        if use_sentence_mode:
            kw_srt["sentence_cues"] = cues_ms
            kw_srt["lang_code"] = code
        self._run(
            items, language, config, builtin, dst,
            lambda result: self._report(
                result, list(rows), f"Đã dịch {len(getattr(result, 'cues', items))} câu -> {os.path.basename(dst)}"
            ),
            **kw_srt,
        )

    def _create_new_caption_track(
        self,
        indices: list[int],
        items: list[tuple[str, str, str]],
        result,
        lang_code: str,
        language: str,
        *,
        src_track=None,
        snapshot: list | None = None,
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
        if active_track is not None and active_track in getattr(seq, "tracks", []):
            active_track.subtitle_blocks = list(blocks)

        src_track_alive = src_track if (src_track is not None and src_track in getattr(seq, "tracks", [])) else active_track

        new_blocks: list[SubtitleBlock] = []
        new_intervals: list[tuple[int, int]] = []
        if hasattr(result, "cues"):
            for cue in result.cues:
                blk = SubtitleBlock(
                    start=cue["start"],
                    end=cue["end"],
                    text=cue["text"],
                    is_metadata=False,
                    words=None,
                    source=f"translate:{lang_code}",
                    words_source="",
                )
                new_blocks.append(blk)
                s_i = int(cue.get("start_ms", blk.start_ms))
                e_i = max(s_i + 1, int(cue.get("end_ms", blk.end_ms)))
                new_intervals.append((s_i, e_i))
        else:
            snap_rows = snapshot or [
                (
                    idx,
                    blocks[idx].start if 0 <= idx < len(blocks) else s_txt,
                    blocks[idx].end if 0 <= idx < len(blocks) else e_txt,
                    blocks[idx].start_ms if 0 <= idx < len(blocks) else 0,
                    blocks[idx].end_ms if 0 <= idx < len(blocks) else 0,
                    list(blocks[idx].words) if (0 <= idx < len(blocks) and getattr(blocks[idx], "words", None)) else None,
                    getattr(blocks[idx], "words_source", "") if 0 <= idx < len(blocks) else "",
                )
                for idx, (s_txt, e_txt, _old) in zip(indices, items)
            ]

            for row, translated in zip(snap_rows, result.texts):
                idx, start_str, end_str, start_ms, end_ms, words, w_src = row
                # Nếu vẫn đang đứng ở track nguồn và câu chưa bị xoá/đổi chỗ, lấy mốc mới nhất nếu user vừa chỉnh tay nhẹ
                if src_track_alive is active_track and 0 <= idx < len(blocks):
                    cur_b = blocks[idx]
                    start_str, end_str = cur_b.start, cur_b.end
                    start_ms, end_ms = cur_b.start_ms, cur_b.end_ms
                    words = list(cur_b.words) if getattr(cur_b, "words", None) else words
                    w_src = getattr(cur_b, "words_source", "") or w_src
                blk = SubtitleBlock(
                    start=start_str,
                    end=end_str,
                    text=translated,
                    is_metadata=False,
                    words=words,
                    source=f"translate:{lang_code}",
                    words_source=w_src,
                )
                new_blocks.append(blk)
                s_i = int(getattr(blk, "start_ms", start_ms))
                e_i = max(s_i + 1, int(getattr(blk, "end_ms", end_ms)))
                new_intervals.append((s_i, e_i))

        if not new_blocks:
            event_bus.notify.emit("warning", "Không có câu dịch hợp lệ để đưa lên track phụ đề.", 3500)
            return

        if hasattr(seq, "resolve_translation_track"):
            track, created_new = seq.resolve_translation_track(src_track_alive, lang_code, new_intervals)
        else:
            track = canvas.add_track("caption")
            created_new = True

        existing = list(getattr(track, "subtitle_blocks", None) or [])
        meta_head = [b for b in existing if getattr(b, "is_metadata", False) or getattr(b, "is_header_metadata", False)]
        non_meta = [b for b in existing if not (getattr(b, "is_metadata", False) or getattr(b, "is_header_metadata", False))]
        non_meta.extend(new_blocks)
        non_meta.sort(key=lambda b: (int(b.start_ms), int(b.end_ms)))
        track.subtitle_blocks = meta_head + non_meta
        if hasattr(track, "caption_language"):
            track.caption_language = lang_code

        max_end = max((int(b.end_ms) for b in non_meta), default=0)
        cur_dur = int(getattr(canvas, "duration_ms", 0) or 0)
        if max_end + 1000 > cur_dur and hasattr(canvas, "set_duration"):
            canvas.set_duration(max(60000, max_end + 1000), keep_view=True)

        if hasattr(canvas, "_other_cap_cache"):
            canvas._other_cap_cache.clear()
        seq.set_active_caption_track(track)
        canvas.refresh_layout()
        if hasattr(self._win, "_on_caption_track_focused"):
            self._win._on_caption_track_focused(track)
        canvas.track_state_changed.emit()
        canvas.update()
        verb = "Đã tạo track" if created_new else "Đã ghi bản dịch vào track"
        self._report(result, indices, f"{verb} {track.name} ({len(new_blocks)} câu sang {language})")

    def _replace_in_script(self, indices: list[int], items: list[tuple[str, str, str]], result,
                           *, is_spellcheck: bool = False, lang_code: str = "",
                           replace_ranges: list[tuple[int, int]] | None = None) -> None:
        from src.core.types import SubtitleBlock

        panel = self._win.script_editor_panel
        blocks = panel.vm.blocks
        if hasattr(result, "cues") and hasattr(panel.vm, "replace_blocks_in_ranges"):
            new_blocks = [
                SubtitleBlock(
                    start=cue["start"],
                    end=cue["end"],
                    text=cue["text"],
                    is_metadata=False,
                    words=None,
                    source=f"translate:{lang_code}" if lang_code else "",
                    words_source="",
                )
                for cue in result.cues
            ]
            if new_blocks:
                ranges = replace_ranges or [
                    (
                        min(int(blocks[i].start_ms) for i in indices),
                        max(int(blocks[i].end_ms) for i in indices),
                    )
                ]
                panel.vm.replace_blocks_in_ranges(ranges, new_blocks)
                self.script_changed.emit()
                self._report(result, indices, f"Đã dịch {len(new_blocks)} câu (Ctrl+Z để hoàn tác)", is_spellcheck=False)
                return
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
        if hasattr(result, "failed_spans"):
            if not result.failed_spans:
                event_bus.notify.emit("success", f"{message}.", 5000)
            else:
                event_bus.notify.emit("warning", f"{message}. Có {len(result.failed_spans)} đoạn chưa dịch trọn vẹn.", 7000)
            return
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
             dst: str | None, on_result, model_id: str | None = None, mode: str = "translate",
             sentence_cues: list[tuple[int, int, str]] | None = None, lang_code: str = "") -> None:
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

            cur_settings = SystemSettingsManager().settings
            _, _, cur_style_instr = resolve_translation_style(
                getattr(cur_settings, "translate_style", "natural"),
                getattr(cur_settings, "custom_translation_styles", []),
            )
            if is_spellcheck:
                sys_prompt = build_spellcheck_system_prompt()
            else:
                sys_prompt = build_translation_system_prompt(language, style_instruction=cur_style_instr)

            def _ask(prompt: str) -> str:
                return LLMAPIService.fetch_ai_sync(
                    config["base_url"], config["api_key"], config["model_name"],
                    sys_prompt, prompt, timeout_sec=REQUEST_TIMEOUT_SEC)

            def _ask_group(group_sys: str, group_user: str) -> str:
                return LLMAPIService.fetch_ai_sync(
                    config["base_url"], config["api_key"], config["model_name"],
                    group_sys, group_user, timeout_sec=REQUEST_TIMEOUT_SEC)

            if is_spellcheck:
                result = spellcheck_texts([r[2] for r in rows], _ask,
                                          lambda done, total: self._progress.emit(done * 100 // total, ""), cancel,
                                          include_rules=False)
            elif sentence_cues is not None:
                tr_mode = str(getattr(cur_settings, "translate_mode", "smart_balanced") or "smart_balanced")
                rechunk_cfg = SystemSettingsManager().get_rechunk_config()
                result = translate_sentence_blocks(
                    sentence_cues, language, lang_code, _ask,
                    lambda done, total: self._progress.emit(done * 100 // total, ""), cancel,
                    style_instruction=cur_style_instr, include_rules=False, ask_group=_ask_group,
                    balance_mode=("smart_sentence" if tr_mode == "smart_sentence" else "smart_balanced"),
                    source_rechunk_config=rechunk_cfg,
                )
            else:
                result = translate_texts([r[2] for r in rows], language, _ask,
                                         lambda done, total: self._progress.emit(done * 100 // total, ""), cancel,
                                         style_instruction=cur_style_instr, include_rules=False, lang_code=lang_code)
            if dst:
                if hasattr(result, "cues"):
                    out_rows = [{"start": c["start"], "end": c["end"], "text": c["text"]} for c in result.cues]
                else:
                    out_rows = [{"start": s, "end": e, "text": t} for (s, e, _), t in zip(rows, result.texts)]
                SubtitleService(None, None).write_output(dst, out_rows, "srt")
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
