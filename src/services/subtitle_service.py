# -*- coding: utf-8 -*-
from __future__ import annotations
import os
import gc
import time
import dataclasses
import numpy as np
from typing import Callable, Iterable, Sequence, Any, Tuple
from src.core.logger import logger, get_log_dir
from src.core.types import ProcessingOptions, shift_words, TranscriptionSegment, LANGUAGE_MULTI, LANGUAGE_AUTO_VAD
from src.core.utils import clean_unicode_path
from src.engines.base_engine import BaseForcedAligner, BaseSpeechEngine, EngineCapabilities, TranscriptionCancelled
from src.engines.ctc_aligner import NON_LATIN_LANGS
from src.engines.model_manager import AlignerManager, VadManager
from src.processors.chunk_builder import ChunkBuilder
from src.processors.subtitle_formatter import SubtitleFormatter
from src.processors.acoustic_aligner import AcousticAligner
from src.processors.text_sanitizer import TextSanitizer
from src.audio.media_io import probe_media_file, get_accurate_audio_duration_ms
from src.services import language_probe_cache, script_source_registry, word_timing_store

KEEP_FALLBACK_MIN_SPEECH_SEC = 0.5  # Tiếng người tối thiểu trong vùng In/Out mới giải mã lại lát ngắn khi vùng ra rỗng

# Ngôn ngữ "chứa được" tiếng Anh: file nói lẫn ngôn ngữ này với tiếng Anh thì giải mã CẢ FILE bằng ngôn ngữ này.
# Whisper giải mã câu tiếng Anh bằng 'vi' vẫn ra đúng chữ tiếng Anh, còn chiều ngược lại (tiếng Việt giải mã bằng
# 'en') thì dịch/tóm tắt sang tiếng Anh và mất nội dung. Đo trên IMG_3733 (102s, Việt + Anh, 2026-11-29): chạy 'vi'
# cả file đúng cả hai ngôn ngữ, bắt thêm câu mà chia vùng bỏ sót, 65s so với ~300s khi chia vùng (CPU).
# Chỉ thêm ngôn ngữ khác vào đây sau khi đo được tương tự.
EN_TOLERANT_HOSTS = {"vi"}
# Cửa sổ dò nhanh có xác suất thấp hơn thì không tính. IMG_3733: các cửa sổ đúng đều >= 0.94, còn đoạn tiếng Anh
# ngắn cuối file bị đoán 'zh' 0.53 -> với ngưỡng 0.50 file bị coi là 3 ngôn ngữ và phải dò kỹ thêm ~3.7 phút
PROBE_MIN_PROB = 0.70
PROBE_EARLY_STOP_AGREE = 2  # Số cửa sổ cùng 1 ngôn ngữ (khác 'en') đủ để dừng dò sớm
REGION_EDGE_PAD_MS = 1500  # Đệm mỗi mép khi cắt vùng ngôn ngữ để không cụt chữ nằm sát ranh giới
_NON_LATIN_LANGS = NON_LATIN_LANGS

DEFAULT_OUTPUT_ENCODING = "utf-8"
DIAGNOSTIC_LOG_NAME = "stt_diagnostic.log"

ProgressFn = Callable[..., None]
FileStatusFn = Callable[[str, str, "str | None"], None]


def _noop(*_args, **_kwargs) -> None:
    pass


class SubtitleService:
    """Điều phối pipeline: kiểm tra media -> transcribe -> chia khối -> xuất sidecar (và bản ghép nếu bật)."""

    def __init__(
        self,
        engine: BaseSpeechEngine,
        chunk_builder: ChunkBuilder,
        vad_manager: VadManager | None = None,
        aligner_manager: AlignerManager | None = None,
    ):
        self._engine = engine
        self._chunk_builder = chunk_builder
        self._vad_manager = vad_manager or VadManager()
        self._aligner_manager = aligner_manager or AlignerManager()
        self._writers: dict[str, Callable[[Any, Iterable[dict]], None]] = {
            "srt": SubtitleFormatter.to_srt,
            "vtt": SubtitleFormatter.to_vtt,
            "txt": SubtitleFormatter.to_txt,
            "json": SubtitleFormatter.to_json,
        }

    def _engine_capabilities(self) -> EngineCapabilities:
        caps = getattr(self._engine, "capabilities", None)
        if isinstance(caps, EngineCapabilities):
            return caps
        return EngineCapabilities(
            provides_word_timestamps=True,
            supports_language_probe=True,
            supports_language_regions=True,
            needs_vad_chunking=False,
            supports_non_latin_words=True,
        )

    def _aligner_supports(self, aligner: BaseForcedAligner | None, language: str | None) -> bool:
        if aligner is not None:
            return aligner.supports_language(language)
        return self._aligner_manager.supports_language(language=language)

    # ------------------------------------------------------------------
    # Batch
    # ------------------------------------------------------------------
    def process_files(
        self,
        paths: Sequence[Any],
        options: ProcessingOptions,
        on_progress: ProgressFn,
        output_formats: list[str] | None = None,
        output_configs: dict[str, dict] | None = None,
        cancel_event: Any = None,
        on_file_status: FileStatusFn | None = None,
    ) -> list[str]:
        """Xử lý cả hàng đợi; trả về danh sách file đã ghi. File lỗi/bị hủy bị bỏ qua, không làm dừng batch."""
        on_file_status = on_file_status or _noop
        output_configs = output_configs or {}
        formats = output_formats or [options.output_format]
        merge_timestamp = int(time.time())
        outputs: list[str] = []
        merged_chunks: list[dict] = []
        merged_sources: list[str] = []  # Đúng các clip đã cộng vào timeline gộp (clip lỗi bị bỏ thì không tính)
        time_offset = 0.0
        total_files = len(paths)

        self._diag(f"\n{'=' * 60}\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] KHỞI CHẠY BATCH TRANSCRIBE: {total_files} tệp\n")

        try:
            for index, item in enumerate(paths, 1):
                if cancel_event and cancel_event.is_set():
                    logger.warning("Tiến trình xử lý tệp bị hủy ngang bởi người dùng.")
                    on_progress("⚠️ Đã dừng tiến trình theo yêu cầu của người dùng.")
                    break

                path = self._resolve_path(item)
                label = os.path.basename(path)

                is_valid, probe_err = probe_media_file(path)
                if not is_valid:
                    logger.error(f"🛑 [DROP - VALIDATION] '{label}': {probe_err}")
                    on_progress(f"❌ {probe_err}: {label}")
                    on_file_status(path, "error", probe_err)
                    continue

                logger.info(f"▶️ Bắt đầu xử lý âm thanh: '{label}' (#{index}/{total_files})")
                on_progress(f"Đang xử lý ({index}/{total_files}): {label}")
                on_file_status(path, "processing", None)

                # Clip được đánh dấu ngôn ngữ riêng trong Media Pool (Whisper chỉ nghe một ngôn ngữ mỗi lần chạy):
                # dùng ngôn ngữ đó cho riêng clip này, các clip khác vẫn theo cấu hình chung
                clip_lang = item.get("language") if isinstance(item, dict) else None
                regions = item.get("language_regions") if isinstance(item, dict) else None
                keep_ms = item.get("keep_ms") if isinstance(item, dict) else None
                item_options = self.options_for_language(options, clip_lang)
                if clip_lang:
                    logger.info(f"  [LANGUAGE] '{label}': dùng ngôn ngữ đánh dấu riêng '{clip_lang}'")
                chunks, duration, success = self._process_single_media(path, item_options, on_progress, cancel_event,
                                                                       on_file_status, regions, keep_ms)
                if not success:
                    continue
                if not chunks:
                    logger.warning(f"⚠️ '{label}' không phát hiện lời thoại; vẫn xuất sidecar rỗng để giữ đồng bộ với media.")

                saved = self._export_sidecars(path, chunks, formats, output_configs, options.add_metadata, duration)
                outputs.extend(p for p in saved if p not in outputs)
                if not saved:
                    logger.error(f"🛑 [DROP - EXPORT] '{label}' không lưu được file sidecar nào!")
                self._diag(f"  [#{index:02d}] {label} ({duration:.2f}s) -> LocalChunks={len(chunks)}\n"
                           f"       -> Đã lưu sidecar: {', '.join(os.path.basename(p) for p in saved)}\n")

                if options.connect_outputs:
                    merged_sources.append(path)
                    merged_chunks.extend(self._shift_chunks(chunks, time_offset))
                    # Dùng thời lượng container (không phải thời lượng Whisper báo) để clip sau khớp video ghép
                    clip_dur = get_accurate_audio_duration_ms(path) / 1000.0
                    time_offset += clip_dur if clip_dur > 0 else duration

                on_file_status(path, "done", None)
                gc.collect()

            if options.connect_outputs and merged_chunks:
                first_path = self._resolve_path(paths[0])
                for fmt in formats:
                    out_path = os.path.join(os.path.dirname(first_path), f"merged_script_{merge_timestamp}.{fmt}")
                    if self._safe_write(out_path, merged_chunks, fmt) and out_path not in outputs:
                        outputs.append(out_path)
                        script_source_registry.remember(out_path, merged_sources)
        finally:
            for mgr in (self._vad_manager, self._aligner_manager):
                try:
                    mgr.release()
                except Exception as ex:
                    logger.warning(f"  [CLEANUP] Lỗi giải phóng tài nguyên ({ex}).")

        return outputs

    # ------------------------------------------------------------------
    # Một file
    # ------------------------------------------------------------------
    @staticmethod
    def options_for_language(options: ProcessingOptions, lang: str | None) -> ProcessingOptions:
        """Tuỳ chọn cho clip/vùng đánh dấu ngôn ngữ riêng; LANGUAGE_MULTI = Whisper 30s, LANGUAGE_AUTO_VAD = VAD phân vùng."""
        if not lang:
            return options
        if lang == LANGUAGE_AUTO_VAD:
            return dataclasses.replace(options, language_code=None, multilingual=False, auto_vad_language=True)
        if lang == LANGUAGE_MULTI:
            return dataclasses.replace(options, language_code=None, multilingual=True, auto_vad_language=False)
        return dataclasses.replace(options, language_code=lang, multilingual=False, auto_vad_language=False)

    @staticmethod
    def pick_single_language(langs: Iterable[str | None]) -> str | None:
        """Ngôn ngữ dùng cho cả file: 1 ngôn ngữ -> nó; tiếng Anh + 1 ngôn ngữ trong EN_TOLERANT_HOSTS -> ngôn ngữ đó.

        None = nói lẫn các ngôn ngữ không "chứa" được nhau, cần chia vùng.
        """
        uniq = {lg for lg in langs if lg}
        if len(uniq) == 1:
            return next(iter(uniq))
        if len(uniq) == 2 and "en" in uniq:
            host = next(iter(uniq - {"en"}))
            if host in EN_TOLERANT_HOSTS:
                return host
        return None

    @classmethod
    def probe_should_stop(cls, detected: list) -> bool:
        """Dừng dò sớm khi đã chắc ngôn ngữ dùng cho cả file (giảm số lượt encoder ~15-20s/lượt trên CPU).

        Đủ chắc = luật chọn ra 1 ngôn ngữ KHÁC 'en' và ngôn ngữ đó đã thấy ở >= PROBE_EARLY_STOP_AGREE cửa sổ.
        Chỉ thấy 'en' thì dò hết: sót một đoạn tiếng Việt sẽ bị giải mã bằng 'en' và dịch mất.
        """
        confident = [lg for _s, _e, lg, p in detected if lg and p >= PROBE_MIN_PROB]
        single = cls.pick_single_language(confident)
        return bool(single) and single != "en" and confident.count(single) >= PROBE_EARLY_STOP_AGREE

    def _probe_language(self, asr_samples, options: ProcessingOptions, name: str, on_progress, cancel_event,
                        span_sec: tuple[float, float] | None = None,
                        path: str | None = None) -> tuple[str | None, bool]:
        """Dò nhanh trên cả file (hoặc span_sec): (ngôn ngữ dùng cho cả file | None, có nói lẫn cần chia vùng)."""
        if not self._engine_capabilities().supports_language_probe:
            return None, False
        use_cache = path is not None and span_sec is None
        detected = language_probe_cache.load(path, options.model_size) if use_cache else None
        if detected is not None:
            logger.info(f"  [Probe-Lang] '{name}': dùng kết quả dò đã lưu ({len(detected)} cửa sổ).")
        else:
            try:
                detected = self._engine.probe_languages(asr_samples, options, on_progress=on_progress,
                                                        cancel_event=cancel_event, span_sec=span_sec,
                                                        should_stop=self.probe_should_stop)
            except TranscriptionCancelled:
                raise
            except Exception as ex:
                logger.warning(f"  [Probe-Lang] '{name}' lỗi dò ngôn ngữ ({ex}), để Whisper tự nhận diện như cũ.")
                return None, False
            if use_cache:
                language_probe_cache.save(path, options.model_size, detected)
        langs = [lg for _s, _e, lg, p in detected if lg and p >= PROBE_MIN_PROB]
        if not langs:
            return None, False
        single = self.pick_single_language(langs)
        if single in EN_TOLERANT_HOSTS and self._has_sustained_language(detected, "en"):
            logger.info(f"  [Probe-Lang] '{name}': phát hiện đoạn tiếng Anh dài (>=3.5s) xen trong '{single}' -> chia vùng ngôn ngữ.")
            return None, True
        logger.info(f"  [Probe-Lang] '{name}': {sorted(set(langs))} -> "
                    f"{('cả file bằng ' + repr(single)) if single else 'nói lẫn, chia vùng ngôn ngữ'}")
        return single, single is None

    @staticmethod
    def _has_sustained_language(
        detected: list,
        target_lang: str,
        min_span_sec: float = 3.5,
        min_windows: int = 3,
    ) -> bool:
        """Kiểm tra có cụm nói liên tục `target_lang` kéo dài >= min_span_sec (loại trừ từ mượn ngắn / 1 cửa sổ)."""
        if not detected or not target_lang:
            return False
        hits = sorted(
            ((float(s), float(e)) for s, e, lg, p in detected if lg == target_lang and p >= PROBE_MIN_PROB),
            key=lambda x: x[0],
        )
        if len(hits) < min_windows:
            return False
        run_s, run_e, run_n = hits[0][0], hits[0][1], 1
        for s, e in hits[1:]:
            if s - run_e <= 1.0:
                run_e = max(run_e, e)
                run_n += 1
            else:
                if (run_e - run_s) >= min_span_sec and run_n >= min_windows:
                    return True
                run_s, run_e, run_n = s, e, 1
        return (run_e - run_s) >= min_span_sec and run_n >= min_windows

    @staticmethod
    def _language_spans(regions: list, total_ms: int) -> list[tuple[int, int, str | None]]:
        """Phủ kín [0, total_ms]: các vùng đánh dấu + khoảng xen giữa (None = ngôn ngữ của cả clip). Bỏ vùng < 0.3s."""
        spans, cursor = [], 0
        for s_ms, e_ms, lang in sorted((int(r[0]), int(r[1]), r[2]) for r in regions):
            s_ms, e_ms = max(cursor, s_ms), min(total_ms, e_ms)
            if e_ms - s_ms < 300:
                continue
            if s_ms - cursor >= 300:
                spans.append((cursor, s_ms, None))
            spans.append((s_ms, e_ms, lang))
            cursor = e_ms
        if total_ms - cursor >= 300:
            spans.append((cursor, total_ms, None))
        return spans

    def _transcribe_regions(
        self,
        asr_samples,
        regions: list,
        options: ProcessingOptions,
        on_progress,
        cancel_event,
        *,
        edge_pad_ms: int = REGION_EDGE_PAD_MS,
        suppress_punct_prompt: bool = False,
    ):
        """
        Clip nói lẫn ngôn ngữ, người dùng đánh dấu vùng: Whisper chỉ nghe được một ngôn ngữ mỗi lần chạy nên chạy
        riêng từng vùng với đúng ngôn ngữ, dời giờ về vị trí trong file rồi ghép lại theo thời gian.
        Trả về [(các segment đã dời giờ, mã ngôn ngữ của vùng)].
        """
        sr = 16000
        base_options = dataclasses.replace(options, auto_vad_language=False)
        total_ms = int(len(asr_samples) * 1000 / sr)
        spans = self._language_spans(regions, total_ms)
        result = []
        for idx, (s_ms, e_ms, lang) in enumerate(spans, 1):
            on_progress(f"Vùng ngôn ngữ {idx}/{len(spans)} ({lang or 'theo clip'}): {s_ms / 1000:.1f}s - {e_ms / 1000:.1f}s")
            # Cắt rộng vừa đủ theo edge_pad_ms; với vùng tự phân đoạn đã hít khe nghỉ chỉ đệm 250ms để tránh nhiễu ngoại ngữ kế cận
            ps, pe = max(0, s_ms - edge_pad_ms), min(total_ms, e_ms + edge_pad_ms)
            piece = asr_samples[int(ps * sr / 1000): int(pe * sr / 1000)]
            span_options = self.options_for_language(base_options, lang)
            eff_lang = (span_options.language_code or lang or "").lower()
            # Vùng phi-Latin (CJK/Thái/Nga/...) hoặc chưa xác định ngôn ngữ -> luôn giữ Whisper DTW làm nguồn mốc từ
            if not eff_lang or eff_lang in _NON_LATIN_LANGS:
                span_options = dataclasses.replace(span_options, word_timestamps=True)
            if suppress_punct_prompt and getattr(span_options, "whisper", None) is not None:
                span_options = dataclasses.replace(
                    span_options,
                    whisper=dataclasses.replace(span_options.whisper, punctuation_enhanced=False),
                )
            segs, info = self._engine.transcribe(piece, span_options, on_progress=on_progress, cancel_event=cancel_event)
            off = ps / 1000.0
            shifted = [TranscriptionSegment(start=sg.start + off, end=sg.end + off, text=sg.text,
                                            words=shift_words(sg.words, off)) for sg in segs if sg.text.strip()]
            shifted = self._segments_inside(shifted, s_ms / 1000.0, e_ms / 1000.0, info.language)
            result.append((shifted, info.language))
            logger.info(f"  [REGION] {s_ms}-{e_ms}ms '{lang or 'theo clip'}' -> {len(shifted)} segments ({info.language})")
        return result

    def _transcribe_whole(self, asr_samples, options: ProcessingOptions, lang: str, on_progress, cancel_event):
        """Giải mã cả file bằng 1 ngôn ngữ chỉ định (bật được prompt dấu câu của ngôn ngữ đó)."""
        opts = dataclasses.replace(options, language_code=lang, multilingual=False, auto_vad_language=False)
        segments, info = self._engine.transcribe(asr_samples, opts, on_progress=on_progress, cancel_event=cancel_event)
        return [([seg for seg in segments if seg.text.strip()], info.language or lang)], info.duration

    def _transcribe_auto_regions(self, asr_samples, options: ProcessingOptions, name: str, on_progress, cancel_event):
        """Phân vùng ngôn ngữ bằng VAD + detect_language rồi giải mã; vùng gom được về 1 ngôn ngữ thì chạy cả file."""
        auto_regions: list = []
        if self._engine_capabilities().supports_language_regions:
            try:
                auto_regions = self._engine.detect_language_regions(
                    asr_samples, options, on_progress=on_progress, cancel_event=cancel_event
                )
            except TranscriptionCancelled:
                raise
            except Exception as ex:
                logger.warning(f"  [AutoVAD-Lang] '{name}' lỗi phân vùng ({ex}), chuyển về chế độ mặc định.")
                auto_regions = []

        unique_langs = [lang for lang in dict.fromkeys(r[2] for r in auto_regions if r[2])]
        single = self.pick_single_language(unique_langs)
        has_sustained_en = any(lg == "en" and (int(e) - int(s)) >= 3500 for s, e, lg in auto_regions)
        if single and not (single in EN_TOLERANT_HOSTS and has_sustained_en):
            why = "chỉ phát hiện 1 ngôn ngữ" if len(unique_langs) == 1 else f"phát hiện {unique_langs} (gộp về '{single}')"
            logger.info(f"  [AutoVAD-Lang] '{name}': {why}, chạy thẳng toàn file bằng '{single}'.")
            whole_opts = (
                dataclasses.replace(options, word_timestamps=True)
                if single.lower() in _NON_LATIN_LANGS
                else options
            )
            return self._transcribe_whole(asr_samples, whole_opts, single, on_progress, cancel_event)
        if len(unique_langs) >= 2:
            logger.info(f"  [AutoVAD-Lang] '{name}': phát hiện {len(unique_langs)} ngôn ngữ {unique_langs} trong {len(auto_regions)} vùng.")
            # Vùng tự động đã hít khe nghỉ: chỉ đệm 250ms & tắt punctuation prompt để tránh Whisper nhại prompt lên ngoại ngữ kế cận
            groups = self._transcribe_regions(
                asr_samples, auto_regions, options, on_progress, cancel_event,
                edge_pad_ms=250, suppress_punct_prompt=True,
            )
            return groups, len(asr_samples) / 16000.0
        fb_opts = dataclasses.replace(options, language_code=None, multilingual=True, auto_vad_language=False, word_timestamps=True)
        segments, info = self._engine.transcribe(asr_samples, fb_opts, on_progress=on_progress, cancel_event=cancel_event)
        return [([seg for seg in segments if seg.text.strip()], info.language)], info.duration

    @staticmethod
    def _segments_inside(raw_segs, k1: float, k2: float, lang_code: str | None) -> list[TranscriptionSegment]:
        """Chỉ giữ chữ có điểm giữa nằm trong [k1, k2) giây (bỏ ảo giác); segment không có mốc từ thì xét theo độ chồng."""
        joiner = "" if (lang_code or "") in ("zh", "ja", "yue", "th", "lo", "my", "km") else " "
        out: list[TranscriptionSegment] = []
        for sg in raw_segs:
            if not sg.text or not sg.text.strip() or TextSanitizer.is_hallucination(sg.text.strip()):
                continue
            if sg.words:
                words = [w for w in sg.words if k1 <= (w.start + w.end) / 2.0 < k2]
                if not words:
                    continue
                text = sg.text if len(words) == len(sg.words) else joiner.join(w.word for w in words)
                out.append(TranscriptionSegment(start=words[0].start, end=words[-1].end, text=text, words=words))
            else:
                mid = (sg.start + sg.end) / 2.0
                if k1 <= mid < k2 or (min(sg.end, k2) - max(sg.start, k1)) >= 0.25:
                    out.append(TranscriptionSegment(start=max(k1, sg.start), end=min(k2, sg.end),
                                                    text=sg.text.strip(), words=[]))
        return out

    def _speech_seconds(self, asr_samples, k1: float, k2: float, options: ProcessingOptions) -> float:
        """Số giây có tiếng người trong [k1, k2] theo module VAD; VAD không dùng được thì 0 (không fallback)."""
        try:
            prefer_gpu = str(getattr(options, "device", "auto") or "auto").lower() != "cpu"
            vad_id = getattr(options, "vad_model", None)
            vad = self._vad_manager.get_vad(vad_id=vad_id, prefer_gpu=prefer_gpu)
            spans = vad.detect_speech_timestamps(
                asr_samples,
                threshold=float(options.vad_threshold or 0.5),
                min_silence_duration_ms=int(options.min_silence_duration_ms or 120),
                speech_pad_ms=0,
            )
        except Exception as ex:
            logger.warning(f"  [KEEP FALLBACK] Không kiểm tra được tiếng người bằng VAD ({ex}), giữ kết quả rỗng.")
            return 0.0
        return sum(max(0.0, min(e, k2) - max(s, k1)) for s, e in spans)

    def _get_forced_aligner(
        self,
        options: ProcessingOptions,
        on_progress: ProgressFn | None = None,
        cancel_event: Any = None,
    ) -> BaseForcedAligner | None:
        return self._aligner_manager.get_aligner(
            cpu_threads=options.cpu_threads,
            on_progress=(lambda msg: on_progress(msg)) if on_progress else None,
            cancel_event=cancel_event,
        )

    def _transcribe_vad_chunks(
        self,
        asr_samples: np.ndarray,
        options: ProcessingOptions,
        on_progress: ProgressFn,
        cancel_event: Any,
        max_window_sec: float = 25.0,
    ) -> Tuple[list[tuple[list[TranscriptionSegment], str | None]], float]:
        """Cắt audio thành các đoạn thoại bằng module VAD cho các engine STT ONNX không tự cắt cửa sổ dài."""
        sr = 16000
        total_dur = len(asr_samples) / float(sr)
        if cancel_event and cancel_event.is_set():
            raise TranscriptionCancelled("Đã hủy quá trình giải mã.")
        prefer_gpu = str(getattr(options, "device", "auto") or "auto").lower() != "cpu"
        vad_id = getattr(options, "vad_model", None)
        vad = self._vad_manager.get_vad(vad_id=vad_id, prefer_gpu=prefer_gpu)
        spans = vad.detect_speech_timestamps(
            asr_samples,
            threshold=float(options.vad_threshold or 0.40),
            min_silence_duration_ms=int(options.min_silence_duration_ms or 400),
            speech_pad_ms=int(options.speech_pad_ms or 250),
            on_progress=on_progress,
        )
        if cancel_event and cancel_event.is_set():
            raise TranscriptionCancelled("Đã hủy quá trình giải mã.")
        windows: list[tuple[float, float]] = []
        for s, e in spans:
            if e <= s:
                continue
            cur = float(s)
            while cur < e:
                nxt = min(float(e), cur + max_window_sec)
                if nxt - cur >= 0.1:
                    windows.append((cur, nxt))
                cur = nxt
        if not windows:
            return [], total_dur

        collected: list[TranscriptionSegment] = []
        detected_lang: str | None = options.language_code
        for s_sec, e_sec in windows:
            if cancel_event and cancel_event.is_set():
                raise TranscriptionCancelled("Đã hủy quá trình giải mã.")
            s_idx = max(0, int(round(s_sec * sr)))
            e_idx = min(len(asr_samples), int(round(e_sec * sr)))
            if e_idx <= s_idx:
                continue
            segs, info = self._engine.transcribe(
                asr_samples[s_idx:e_idx], options, on_progress=on_progress, cancel_event=cancel_event
            )
            if not detected_lang and getattr(info, "language", None):
                detected_lang = info.language
            for sg in segs:
                if sg.text and sg.text.strip():
                    collected.append(
                        TranscriptionSegment(
                            start=round(sg.start + s_sec, 3),
                            end=round(sg.end + s_sec, 3),
                            text=sg.text,
                            words=shift_words(sg.words, s_sec),
                            avg_logprob=sg.avg_logprob,
                            no_speech_prob=sg.no_speech_prob,
                        )
                    )
        return ([(collected, detected_lang)] if collected else []), total_dur

    def _transcribe_keep(self, asr_samples, keep_ms, options: ProcessingOptions, on_progress, cancel_event,
                         align_samples=None, aligner=None):
        """
        Đoạn In/Out / vùng ngôn ngữ trên timeline được cắt kèm ~10s ngữ cảnh mỗi bên: chỉ đưa vài giây cho Whisper
        thì nó thiếu ngữ cảnh và bịa câu kiểu "Hãy subscribe cho kênh..." (đo 10 đoạn PV: cắt sát 3/6 bịa câu, đệm
        hai bên 10/10 đúng; độn im lặng không đỡ). Nhận dạng cả đoạn rồi chỉ giữ chữ có điểm giữa nằm trong keep_ms.
        """
        segs, info = self._engine.transcribe(asr_samples, options, on_progress=on_progress, cancel_event=cancel_event)
        k1, k2 = keep_ms[0] / 1000.0, keep_ms[1] / 1000.0

        def _align_overlapping(raw_segs):
            if aligner is None or align_samples is None or not raw_segs:
                return raw_segs
            overlapping = [sg for sg in raw_segs if sg.text and sg.text.strip() and sg.end >= k1 - 0.5 and sg.start <= k2 + 0.5]
            if not overlapping:
                return raw_segs
            try:
                on_progress("Đang căn chỉnh mốc từng từ chính xác...")
                t_fa = time.perf_counter()
                out = aligner.align_segments(align_samples, overlapping)
                logger.info(f"  [FORCED ALIGN] Keep [{k1:.1f}s..{k2:.1f}s]: căn chỉnh {len(out)} đoạn trong {time.perf_counter() - t_fa:.2f}s")
                return out
            except Exception as ex:
                logger.warning(f"  [FORCED ALIGN] Lỗi căn chỉnh vùng In/Out ({ex}), giữ mốc Whisper.")
                return raw_segs

        segs = _align_overlapping(segs)

        def _extract_kept(raw_segs, lang_code: str | None) -> list[TranscriptionSegment]:
            return self._segments_inside(raw_segs, k1, k2, lang_code)

        kept = _extract_kept(segs, info.language)
        # Fallback: 10s ngữ cảnh chứa nhạc/tạp âm/khác ngôn ngữ có thể làm cửa sổ 30s bỏ sót đoạn [k1, k2] -> giải mã
        # lát [k1 - 1.5s, k2 + 1.5s]. Chỉ khi VAD xác nhận vùng có tiếng người: rỗng cũng là đáp án đúng của vùng im
        # lặng, giải mã lại lát ngắn thiếu ngữ cảnh thì bịa câu (PV_04 2-5s im lặng ra "Chị ơi, nếu mà bạn gửi một...")
        if not kept and isinstance(asr_samples, np.ndarray) and k2 > k1                 and self._speech_seconds(asr_samples, k1, k2, options) >= KEEP_FALLBACK_MIN_SPEECH_SEC:
            sr = 16000
            pad_sec = 1.5
            sub_s = max(0.0, k1 - pad_sec)
            sub_e = min(len(asr_samples) / float(sr), k2 + pad_sec)
            s_idx, e_idx = int(round(sub_s * sr)), int(round(sub_e * sr))
            if e_idx - s_idx > sr // 2:
                logger.info(
                    f"  [KEEP FALLBACK] Cửa sổ ngữ cảnh trả về 0 câu trong [{k1:.1f}s, {k2:.1f}s] -> "
                    f"giải mã trực tiếp lát [{sub_s:.1f}s, {sub_e:.1f}s]."
                )
                sub_opts = dataclasses.replace(options, vad_filter=False)
                sub_segs, sub_info = self._engine.transcribe(
                    asr_samples[s_idx:e_idx], sub_opts, on_progress=on_progress, cancel_event=cancel_event
                )
                shifted_segs = [
                    TranscriptionSegment(
                        start=sg.start + sub_s,
                        end=sg.end + sub_s,
                        text=sg.text,
                        words=shift_words(sg.words, sub_s),
                    )
                    for sg in sub_segs
                    if sg.text and sg.text.strip()
                ]
                shifted_segs = _align_overlapping(shifted_segs)
                kept = _extract_kept(shifted_segs, sub_info.language or info.language)
                if kept:
                    return [(kept, sub_info.language or info.language)]
        return [(kept, info.language)]

    def transcribe_to_chunks(self, path: str, options: ProcessingOptions, on_progress: ProgressFn | None = None,
                             cancel_event: Any = None, regions: list | None = None,
                             keep_ms: list | None = None) -> Tuple[list[dict], float]:
        """
        Transcribe 1 file thành danh sách chunk phụ đề (start/end giây, text, words).
        Raise TranscriptionCancelled khi bị hủy, các lỗi khác raise nguyên trạng.
        """
        on_progress = on_progress or _noop
        name = os.path.basename(path)

        # Nạp PCM gốc 1 lần: envelope âm học luôn đo trên bản gốc (như lúc rechunk sau này); Whisper nghe bản đã
        # tiền xử lý nếu có bật
        samples = AcousticAligner.load_audio_samples(path)
        if samples is None:
            logger.warning(f"  [AUDIO SOURCE] '{name}': không nạp được PCM, để faster-whisper tự đọc file.")
        asr_samples = self._preprocess_for_asr(path, samples, on_progress, cancel_event) if samples is not None else None

        from src.audio import media_io
        envelope = media_io.get_envelope(path) if samples is not None else None
        pause_sec = (options.line_break_pause_duration_ms / 1000.0 if options.line_break_pause_duration_ms > 0
                     else options.min_pause_duration)

        # "Tự động nhận diện": trước đây để faster-whisper tự dò trên 30s đầu file rồi giải mã cả file bằng ngôn ngữ đó
        auto_lang = options.language_code is None and not options.multilingual and not options.auto_vad_language

        # Nếu bật Forced Alignment: bỏ qua bước word_timestamps của STT cho cả file lẫn vùng In/Out
        use_forced_align = bool(getattr(options, "forced_alignment", False)) and samples is not None
        explicit_unsupported_lang = (
            bool(options.language_code) and not self._aligner_supports(None, options.language_code)
        )
        aligner = None
        if use_forced_align and not explicit_unsupported_lang:
            try:
                aligner = self._get_forced_aligner(options, on_progress=on_progress, cancel_event=cancel_event)
            except TranscriptionCancelled:
                raise
            except Exception as ex:
                logger.warning(f"  [FORCED ALIGN] Không nạp được module Aligner ({ex}), giữ mốc STT.")

        asr_opts = dataclasses.replace(options, word_timestamps=False) if (aligner is not None and not regions) else options
        already_aligned = False
        precomputed_group_flags: list[bool] | None = None
        caps = self._engine_capabilities()

        if caps.needs_vad_chunking and asr_samples is not None and not keep_ms and not regions:
            groups, duration = self._transcribe_vad_chunks(asr_samples, asr_opts, on_progress, cancel_event)
        elif keep_ms and asr_samples is not None:
            keep_opts = asr_opts
            keep_aligner = aligner
            k1_s, k2_s = keep_ms[0] / 1000.0, keep_ms[1] / 1000.0
            use_keep_multi_regions = False
            if asr_opts.auto_vad_language:
                # Người dùng chủ động chọn "Tự động đa ngôn ngữ (VAD phân vùng)": không gộp vùng In/Out về 1 ngôn ngữ
                use_keep_multi_regions = True
            elif auto_lang:
                # Dò trên chính vùng In/Out, không phải 30s đầu của đoạn cắt (gồm ~10s ngữ cảnh khác ngôn ngữ)
                k_lang, k_mixed = self._probe_language(
                    asr_samples, asr_opts, name, on_progress, cancel_event, span_sec=(k1_s, k2_s)
                )
                if k_lang:
                    keep_opts = self.options_for_language(asr_opts, k_lang)
                    if not self._aligner_supports(keep_aligner, k_lang):
                        keep_opts = dataclasses.replace(keep_opts, word_timestamps=True)
                        keep_aligner = None
                elif k_mixed:
                    use_keep_multi_regions = True
            elif asr_opts.multilingual:
                # Whisper 30s đa ngôn ngữ: giữ DTW dự phòng cho đoạn phi-Latin
                keep_opts = dataclasses.replace(asr_opts, word_timestamps=True)

            if use_keep_multi_regions:
                raw_groups, duration = self._transcribe_auto_regions(
                    asr_samples, asr_opts, name, on_progress, cancel_event
                )
                groups = []
                aligned_group_flags_keep: list[bool] = []
                for g_segs, g_lang in raw_groups:
                    did_align = False
                    if (
                        keep_aligner is not None
                        and samples is not None
                        and g_segs
                        and self._aligner_supports(keep_aligner, g_lang)
                    ):
                        ov = [sg for sg in g_segs if sg.text and sg.text.strip() and sg.end >= k1_s - 0.5 and sg.start <= k2_s + 0.5]
                        if ov:
                            try:
                                g_segs = keep_aligner.align_segments(samples, ov)
                                did_align = any(keep_aligner.is_alignable_text(s.text) and bool(s.words) for s in g_segs)
                            except Exception as ex:
                                logger.warning(f"  [FORCED ALIGN] Lỗi căn chỉnh vùng đa ngữ ({ex}), giữ mốc Whisper.")
                    kept_g = self._segments_inside(g_segs, k1_s, k2_s, g_lang)
                    if kept_g:
                        groups.append((kept_g, g_lang))
                        aligned_group_flags_keep.append(did_align)
                already_aligned = True
                precomputed_group_flags = aligned_group_flags_keep
            else:
                groups = self._transcribe_keep(
                    asr_samples, keep_ms, keep_opts, on_progress, cancel_event,
                    align_samples=samples, aligner=keep_aligner,
                )
                already_aligned = (keep_aligner is not None)
                precomputed_group_flags = None
                duration = len(asr_samples) / 16000.0
        elif regions and asr_samples is not None:
            groups = self._transcribe_regions(asr_samples, regions, asr_opts, on_progress, cancel_event)
            duration = len(asr_samples) / 16000.0
        elif auto_lang and asr_samples is not None:
            p_lang, mixed = self._probe_language(asr_samples, asr_opts, name, on_progress, cancel_event, path=path)
            if p_lang:
                whole_opts = asr_opts
                if not self._aligner_supports(aligner, p_lang):
                    whole_opts = dataclasses.replace(asr_opts, word_timestamps=True)
                    aligner = None
                groups, duration = self._transcribe_whole(asr_samples, whole_opts, p_lang, on_progress, cancel_event)
            elif mixed:
                groups, duration = self._transcribe_auto_regions(asr_samples, asr_opts, name, on_progress, cancel_event)
            else:
                # Chưa xác định được ngôn ngữ trước giải mã -> bật DTW dự phòng đề phòng Whisper nhận ra ngôn ngữ phi-Latin
                fb_opts = dataclasses.replace(asr_opts, word_timestamps=True)
                segments, info = self._engine.transcribe(asr_samples, fb_opts, on_progress=on_progress,
                                                         cancel_event=cancel_event)
                groups = [([seg for seg in segments if seg.text.strip()], info.language)]
                duration = info.duration
        elif asr_opts.auto_vad_language and asr_samples is not None:
            # Dò nhanh trước: đã thấy ngôn ngữ "chứa được" tiếng Anh (vd 'vi') thì chạy cả file bằng nó luôn, bỏ qua dò
            # từng câu (~11s/câu trên CPU). An toàn vì câu tiếng Anh bị sót vẫn ra đúng khi giải mã bằng 'vi'; ngược lại
            # chỉ thấy 'en' thì vẫn dò kỹ, vì sót một đoạn tiếng Việt sẽ bị dịch mất.
            p_lang, _ = self._probe_language(asr_samples, asr_opts, name, on_progress, cancel_event, path=path)
            if p_lang in EN_TOLERANT_HOSTS:
                whole_opts = asr_opts
                if not self._aligner_supports(aligner, p_lang):
                    whole_opts = dataclasses.replace(asr_opts, word_timestamps=True)
                    aligner = None
                groups, duration = self._transcribe_whole(asr_samples, whole_opts, p_lang, on_progress, cancel_event)
            else:
                groups, duration = self._transcribe_auto_regions(asr_samples, asr_opts, name, on_progress, cancel_event)
        else:
            if regions:
                logger.warning(f"  [REGION] '{name}': không nạp được PCM, bỏ qua vùng ngôn ngữ, chạy cả file.")
            # Khi multilingual=True hoặc language_code=None (không biết trước Latin hay CJK), bật DTW dự phòng cho đoạn phi-Latin
            run_opts = (
                dataclasses.replace(asr_opts, word_timestamps=True)
                if (asr_opts.multilingual or not asr_opts.language_code)
                else asr_opts
            )
            segments, info = self._engine.transcribe(asr_samples if asr_samples is not None else path, run_opts,
                                                     on_progress=on_progress, cancel_event=cancel_event)
            groups = [([seg for seg in segments if seg.text.strip()], info.language)]
            duration = info.duration

        was_forced_aligned = already_aligned
        aligned_group_flags: list[bool] = (
            list(precomputed_group_flags)
            if precomputed_group_flags is not None
            else [already_aligned] * len(groups)
        )
        if aligner is not None and not already_aligned:
            try:
                on_progress("Đang căn chỉnh mốc từng từ chính xác...")
                t_fa = time.perf_counter()
                new_groups = []
                new_flags = []
                any_aligned = False
                for segs, lang in groups:
                    if not self._aligner_supports(aligner, lang):
                        # Giữ nguyên mốc STT gốc cho ngôn ngữ ngoài phạm vi Aligner (CJK/Thái/Nga/...)
                        new_groups.append((segs, lang))
                        new_flags.append(False)
                    else:
                        al_segs = aligner.align_segments(samples, segs)
                        did_align = any(aligner.is_alignable_text(s.text) and bool(s.words) for s in al_segs)
                        new_groups.append((al_segs, lang))
                        new_flags.append(did_align)
                        if did_align:
                            any_aligned = True
                groups = new_groups
                aligned_group_flags = new_flags
                was_forced_aligned = any_aligned
                if any_aligned:
                    logger.info(f"  [FORCED ALIGN] '{name}': hoàn tất căn chỉnh từ trong {time.perf_counter() - t_fa:.2f}s")
            except Exception as ex:
                logger.warning(f"  [FORCED ALIGN] Lỗi căn chỉnh ({ex}), giữ mốc Whisper.")
        total = sum(len(g) for g, _ in groups)
        hallucinations = sum(1 for g, _ in groups for seg in g if TextSanitizer.is_hallucination(seg.text.strip()))
        logger.info(f"  [ASR SUMMARY] '{name}': {total} segments ({hallucinations} ảo giác sẽ bị loại), "
                    f"{duration:.2f}s, ngôn ngữ {sorted({lang or '?' for _, lang in groups})}")

        # Cắt câu riêng từng vùng theo đúng ngôn ngữ của vùng (khoảng trắng/dấu câu tiếng Trung, Nhật khác tiếng Việt)
        chunks = []
        for (segments, language), grp_aligned in zip(groups, aligned_group_flags):
            grp_is_mms = bool(grp_aligned and self._aligner_supports(aligner, language))
            built = list(self._build_chunks(segments, language, options, pause_sec, envelope, is_forced_aligned=grp_is_mms))
            w_src = "mms" if grp_is_mms else "whisper"
            for ch in built:
                if ch.get("words"):
                    ch["words_source"] = w_src
            chunks += built
        chunks = [ch for ch in chunks if ch.get("text", "").strip()]
        # Khi chạy đa vùng ngôn ngữ, offset đuôi (linger) của vùng trước có thể chồng sang đầu vùng kế tiếp -> kẹp không để đè giờ
        if len(groups) > 1 and len(chunks) > 1:
            chunks.sort(key=lambda c: (float(c.get("start", 0) or 0), float(c.get("end", 0) or 0)))
            for idx in range(len(chunks) - 1):
                cur_s = float(chunks[idx].get("start", 0) or 0)
                cur_e = float(chunks[idx].get("end", 0) or 0)
                nxt_s = float(chunks[idx + 1].get("start", 0) or 0)
                if cur_e > nxt_s > cur_s:
                    chunks[idx]["end"] = nxt_s
        # Offset đuôi (mặc định 2000ms / 2s) hoặc sai lệch info.duration có thể đẩy cue cuối vượt độ dài media: kẹp theo thời lượng clip thực
        media_dur_ms = get_accurate_audio_duration_ms(path)
        media_dur = (media_dur_ms / 1000.0) if media_dur_ms > 0 else 0.0
        max_cue_end = min(duration, media_dur) if (duration > 0 and media_dur > 0) else (media_dur or duration)
        if max_cue_end > 0:
            for ch in chunks:
                if ch.get("end", 0) > max_cue_end:
                    s_val = float(ch.get("start", 0) or 0)
                    ch["end"] = max_cue_end if s_val < max_cue_end else max(s_val + 0.05, max_cue_end)
        logger.info(f"  [CHUNK RESULT] '{name}': {len(chunks)} khối phụ đề.")
        return chunks, duration

    def _build_chunks(self, segments, language, options: ProcessingOptions, pause_sec: float, envelope,
                      is_forced_aligned: bool = False) -> Iterable[dict]:
        if not segments:
            return []
        return self._chunk_builder.build(
            segments=segments,
            max_words=options.max_words,
            max_lines=options.max_lines,
            language=language,
            mode=options.break_mode,
            time_offset=0.0,
            min_pause_duration=pause_sec,
            use_punctuation_break=options.natural_break_use_punctuation,
            capitalize_first_letter=options.capitalize_first_letter,
            capitalize_each_word=options.capitalize_each_word,
            uppercase_all=options.uppercase_all,
            timestamp_offset_start=options.timestamp_offset_start,
            timestamp_offset_end=options.timestamp_offset_end,
            audio_source=envelope,
            is_forced_aligned=is_forced_aligned,
        )

    @staticmethod
    def _preprocess_for_asr(path: str, samples, on_progress: ProgressFn, cancel_event: Any):
        """Giữ nguyên âm thanh gốc cho Whisper/FireRedVAD (tạm tắt toàn bộ tiền xử lý âm thanh)."""
        return samples

    def _process_single_media(self, path: str, options: ProcessingOptions, on_progress: ProgressFn,
                              cancel_event: Any, on_file_status: FileStatusFn,
                              regions: list | None = None, keep_ms: list | None = None) -> Tuple[list[dict], float, bool]:
        """transcribe_to_chunks + báo trạng thái cho hàng đợi. Trả về (chunks, duration, thành_công)."""
        name = os.path.basename(path)
        try:
            chunks, duration = self.transcribe_to_chunks(path, options, on_progress, cancel_event, regions, keep_ms)
            return chunks, duration, True
        except TranscriptionCancelled:
            # Không xuất sidecar dở dang: ghi đè sẽ làm mất phụ đề hoàn chỉnh của lần chạy trước
            logger.warning(f"⏹ Đã hủy giữa chừng '{name}', bỏ qua xuất file.")
            on_file_status(path, "cancelled", None)
        except Exception as e:
            logger.error(f"❌ Xử lý tệp thất bại '{path}': {e}", exc_info=True)
            on_progress(f"❌ Lỗi tệp '{name}': {e}")
            on_file_status(path, "error", str(e))
        return [], 0.0, False

    # ------------------------------------------------------------------
    # Xuất file
    # ------------------------------------------------------------------
    def _export_sidecars(self, path: str, chunks: list[dict], formats: list[str], configs: dict,
                         add_meta: bool, duration: float) -> list[str]:
        file_chunks = [self._make_metadata_chunk(path, duration)] + chunks if add_meta else chunks
        saved = []
        for fmt in formats:
            out_path = self._output_path_for_file(path, fmt, configs)
            if self._safe_write(out_path, file_chunks, fmt):
                logger.info(f"  💾 [EXPORT] '{out_path}' ({os.path.getsize(out_path)} bytes, {len(file_chunks)} blocks)")
                saved.append(out_path)
        if saved:
            # SRT không chứa mốc từng từ: lưu riêng vào cache (kèm nguồn 'mms'/'whisper') để mọi thao tác về sau dùng ngay
            aligned_src = "mms" if any(ch.get("words_source") == "mms" for ch in chunks) else "whisper"
            word_timing_store.save(path, chunks, source=aligned_src)
            for out_path in saved:
                script_source_registry.remember(out_path, [path])
        return saved

    def _safe_write(self, path: str, chunks: list[dict], fmt: str) -> bool:
        """Ghi 1 định dạng; lỗi chỉ làm hỏng định dạng đó chứ không làm dừng cả batch."""
        try:
            self.write_output(path, chunks, fmt)
            return True
        except Exception as err:
            logger.error(f"❌ Ghi file thất bại '{path}': {err}", exc_info=True)
            return False

    def write_output(self, path: str, chunks: Iterable[dict], fmt: str) -> None:
        """Ghi atomic (file tạm rồi thay thế): lỗi giữa chừng không phá file phụ đề cũ đang có."""
        writer = self._writers.get(fmt)
        if writer is None:
            raise ValueError(f"Unsupported output format: {fmt}")
        parent_dir = os.path.dirname(path)
        if parent_dir:
            os.makedirs(parent_dir, exist_ok=True)
        tmp_path = f"{path}.tmp"
        try:
            with open(tmp_path, "w", encoding=DEFAULT_OUTPUT_ENCODING) as handle:
                writer(handle, chunks)
            os.replace(tmp_path, path)
        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)

    @staticmethod
    def _shift_chunks(chunks: list[dict], offset: float) -> list[dict]:
        # Dời cả mốc từng từ: trước đây chỉ dời khối, từ clip thứ 2 mọi chữ "nằm trước" playhead nên cắt (phím C)
        # luôn chỉ tách được chữ cuối. Kho word_timing_store vẫn lưu giờ trong clip (ghi trước bước này)
        return [{**ch, "start": round(ch["start"] + offset, 3), "end": round(ch["end"] + offset, 3),
                 "words": shift_words(ch.get("words"), offset)} for ch in chunks]

    @staticmethod
    def _resolve_path(item: Any) -> str:
        return clean_unicode_path(item["path"] if isinstance(item, dict) else str(item))

    @staticmethod
    def _diag(text: str) -> None:
        """Log chẩn đoán batch (best-effort: không ghi được thì bỏ qua, không làm hỏng batch)."""
        try:
            with open(os.path.join(get_log_dir(), DIAGNOSTIC_LOG_NAME), "a", encoding="utf-8") as df:
                df.write(text)
        except OSError as err:
            logger.debug(f"Không ghi được diagnostic log: {err}")

    @staticmethod
    def _make_metadata_chunk(audio_path: str, duration: float) -> dict:
        stat = os.stat(audio_path)
        text = (f"Audio {os.path.basename(audio_path)}\n"
                f"Path: {audio_path}\n"
                f"Createdate: {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(stat.st_ctime))}\n"
                f"Size: {stat.st_size} bytes\n"
                f"Length: {duration:.2f}s")
        return {"metadata_block": True, "text": text}

    @staticmethod
    def _output_path_for_file(audio_path: str, fmt: str, output_configs: dict[str, dict]) -> str:
        """Override từ QueueManager: output_name (đổi tên) và/hoặc new_dir (đổi thư mục)."""
        config = output_configs.get(audio_path, {})
        base_dir = config.get("new_dir") or os.path.dirname(audio_path)
        base_name = os.path.splitext(config.get("output_name") or os.path.basename(audio_path))[0]
        return os.path.join(base_dir, f"{base_name}.{fmt}")
