# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import time
import threading
from typing import TYPE_CHECKING, Any, Callable, Iterable
import numpy as np
from src.core.logger import logger
from src.core.utils import physical_cpu_cores
from src.audio import media_io

from src.core.types import (
    PUNCTUATION_PROMPT_MAP,
    ProcessingOptions,
    TranscriptionSegment,
    TranscriptionInfo,
    Word
)
from .base_engine import (
    MODEL_MARKER_FILE,
    BaseCTranslate2Engine,
    BaseVadEngine,
    EngineCapabilities,
    TranscriptionCancelled,
)

if TYPE_CHECKING:
    from faster_whisper import WhisperModel

DEFAULT_SUPPRESS_BLANK = True
DEFAULT_SUPPRESS_TOKENS = [-1]
PROGRESS_INTERVAL_SEC = 0.20

# Peak normalization: chỉ khuếch đại tín hiệu nhỏ; dưới ngưỡng im lặng thì không kéo lên vì chỉ khuếch đại nhiễu
NORMALIZE_TARGET_PEAK = 0.85
NORMALIZE_UPPER_PEAK = 0.80
NORMALIZE_SILENCE_PEAK = 0.01

# Chỉ các lỗi đặc thù GPU mới được phép hạ cấp sang cấu hình khác.
# Không dùng từ chung chung như "FAILED": lỗi đọc file cũng chứa chữ đó và sẽ tắt nhầm CUDA cả phiên.
GPU_FAILURE_KEYWORDS = ("CUBLAS", "CUDNN", "CUDA", "OUT OF MEMORY", "ALLOCATOR", "NOT_SUPPORTED", "FLOAT16", "BFLOAT16")

# Dò nhanh ngôn ngữ cho chế độ "Tự động": số cửa sổ và độ dài mỗi cửa sổ (detect_language đệm đủ 30s mỗi lần,
# trên CPU large-turbo-v3 ~11s/lần đo trên IMG_3733, nên giới hạn số lần thay vì dò từng câu)
# Dải nhiệt độ thử lại khi cửa sổ 30s bị lặp (tỷ lệ nén cao) hoặc log-prob thấp: mặc định của faster-whisper/OpenAI.
# Chỉ cửa sổ hỏng mới giải mã lại; cửa sổ bình thường vẫn 1 lần ở 0.0. Bản cũ dừng ở 0.4 thì cửa sổ lặp không thoát
# được và prompt không bao giờ reset (xem _build_whisper_kwargs).
FALLBACK_TEMPERATURES = (0.0, 0.2, 0.4, 0.6, 0.8, 1.0)

# Hậu kiểm VAD: chữ ngoài vùng VAD chỉ bị xóa khi có thêm 1 trong các bằng chứng này (xem _hallucination_evidence_fn).
# Ngưỡng no_speech/logprob theo mặc định của chính faster-whisper (no_speech_threshold 0.6, log_prob_threshold -1.0);
# năng lượng 1.5x sàn nhiễu: chữ thật bị VAD sót ở IMG_3733 có năng lượng 2x, đoạn im lặng IMG_3736 phút 14-18 ~1.0x.
VAD_EVIDENCE_NO_SPEECH = 0.60
VAD_EVIDENCE_LOGPROB = -1.0
VAD_EVIDENCE_ENERGY = 1.5
# Cắt bỏ audio theo VAD trước khi giải mã (clip_timestamps). Tắt: làm mất lời và sinh ảo giác ở mép vùng (xem chỗ dùng).
VAD_CLIP_AUDIO = False

PROBE_MAX_WINDOWS = 6
PROBE_WINDOW_SEC = 25.0
# Dò nhanh bằng model nhỏ nằm cạnh model chính (cùng thư mục cha). Đo trên IMG_3733 + clip 30s (CPU, int8):
# small 2.5s/cửa sổ so với large-turbo-v3 10.5s, quyết định ngôn ngữ giống hệt trên cả 2 tệp; chỗ lệch chỉ ở cửa sổ
# lẫn 2 ngôn ngữ / đoạn ngắn, đều < PROBE_MIN_PROB nên bị bỏ. Chỉ dùng cho dò nhanh, không cho chia vùng chi tiết.
PROBE_MODEL_NAMES = ("small",)


def _opt(value: Any, default: Any) -> Any:
    """Lấy giá trị option, chỉ dùng mặc định khi chưa đặt (None). 0 là giá trị hợp lệ (VD: no_repeat_ngram_size=0 = tắt)."""
    return default if value is None else value


def merge_language_segments(
    segments: list[tuple[float, float, str | None, float]],
    total_duration_sec: float,
    min_prob: float = 0.60,
    min_switch_sec: float = 1.5,
) -> list[tuple[int, int, str]]:
    """
    Gom các đoạn thoại (start_sec, end_sec, lang, prob) thành các vùng ngôn ngữ liên tiếp [start_ms, end_ms, lang].
    Đoạn quá ngắn (< min_switch_sec) hoặc xác suất thấp (< min_prob) sẽ kế thừa ngôn ngữ đoạn liền kề để tránh nhảy ngôn ngữ oan.
    """
    total_ms = int(round(max(0.0, total_duration_sec) * 1000))
    if not segments or total_ms <= 0:
        return []

    ordered = sorted(segments, key=lambda x: (x[0], x[1]))
    resolved: list[str | None] = []
    for s, e, lang, prob in ordered:
        if lang and prob >= min_prob and (e - s) >= min_switch_sec:
            resolved.append(lang)
        else:
            resolved.append(None)

    # Kế thừa xuôi (từ đoạn chắc chắn trước đó)
    last_confident: str | None = None
    for i in range(len(resolved)):
        if resolved[i] is not None:
            last_confident = resolved[i]
        elif last_confident is not None:
            resolved[i] = last_confident

    # Kế thừa ngược cho các đoạn mở đầu chưa có ngữ cảnh trước
    next_confident: str | None = None
    for i in range(len(resolved) - 1, -1, -1):
        if resolved[i] is not None:
            next_confident = resolved[i]
        elif next_confident is not None:
            resolved[i] = next_confident

    # Nếu không có đoạn nào đạt ngưỡng, lấy ngôn ngữ có xác suất cao nhất toàn file
    if all(r is None for r in resolved):
        best = max((seg for seg in ordered if seg[2]), key=lambda seg: seg[3], default=None)
        if best is None or not best[2]:
            return []
        return [(0, total_ms, best[2])]

    # Gom các đoạn liên tiếp cùng ngôn ngữ
    runs: list[tuple[float, float, str]] = []
    for (s, e, _, _), lang in zip(ordered, resolved):
        if not lang:
            continue
        if runs and runs[-1][2] == lang:
            prev_s, prev_e, _ = runs[-1]
            runs[-1] = (prev_s, max(prev_e, e), lang)
        else:
            runs.append((s, e, lang))

    if not runs:
        return []
    if len(runs) == 1:
        return [(0, total_ms, runs[0][2])]

    # Phủ kín [0, total_ms] bằng điểm giữa khoảng lặng giữa hai vùng khác ngôn ngữ
    boundaries: list[int] = [0]
    for i in range(len(runs) - 1):
        mid_ms = int(round(((runs[i][1] + runs[i + 1][0]) / 2.0) * 1000))
        prev_b = boundaries[-1]
        max_b = max(prev_b + 1, total_ms - (len(runs) - 1 - i))
        boundaries.append(min(max_b, max(prev_b + 1, mid_ms)))
    boundaries.append(total_ms)

    return [
        (boundaries[i], boundaries[i + 1], runs[i][2])
        for i in range(len(runs))
        if boundaries[i + 1] > boundaries[i]
    ]


class WhisperEngine(BaseCTranslate2Engine):
    """
    Faster-Whisper trên CTranslate2:
    - Nhận thẳng mảng float32 từ RAM cache, không ghi đĩa trung gian.
    - Giữ model trong VRAM suốt hàng đợi, chỉ nạp lại khi cấu hình đổi.
    - Hủy hợp tác giữa các segment.
    - Tự hạ cấp GPU -> GPU int8 -> CPU khi gặp lỗi phần cứng.
    """

    capabilities: EngineCapabilities = EngineCapabilities(
        provides_word_timestamps=True,
        supports_language_probe=True,
        supports_language_regions=True,
        needs_vad_chunking=False,
        supports_non_latin_words=True,
        supports_compute_type=True,
        supports_beam_decoding=True,
        supports_initial_prompt=True,
        supports_gpu_acceleration=True,
        always_uses_cpu_threads=False,
        runtime_label="CTranslate2 (GPU CUDA / CPU)",
    )

    def __init__(self, vad_engine: BaseVadEngine | None = None):
        super().__init__()
        self._cuda_disabled_for_session: bool = False
        # UI worker và Local API dùng chung 1 engine: get_model() có thể nạp lại model giữa chừng,
        # nên mỗi lượt suy luận phải độc quyền model (cũng tránh 2 bản model chiếm VRAM cùng lúc)
        self._inference_lock = threading.RLock()
        self._probe_model: WhisperModel | None = None
        self._probe_config: tuple | None = None
        self._vad_engine: BaseVadEngine | None = vad_engine
        self._vad_manager: Any = None
        self._tinylid_scanner: Any = None
        self._tinylid_dir: str | None = None
        self._tinylid_checked: bool = False

    def _get_tinylid_scanner(self) -> tuple[Any, str] | tuple[None, None]:
        """Khởi tạo lười TinyLID (~3.7 MB CPU, chỉ chạy ở luồng nền STT) nếu máy có `tinyasr.dll` + `tinylid.bin.gz`."""
        with self._inference_lock:
            if self._tinylid_checked:
                return self._tinylid_scanner, self._tinylid_dir
            self._tinylid_checked = True
            try:
                from src.engines.tinyasr_engine import TinyASREngine, find_default_tinylid_dir
                lid_dir = find_default_tinylid_dir()
                if lid_dir:
                    self._tinylid_scanner = TinyASREngine()
                    self._tinylid_dir = lid_dir
                    logger.info(f"[Whisper] Dùng TinyLID tại '{lid_dir}' để quét nhanh phân vùng đa ngôn ngữ.")
                    return self._tinylid_scanner, self._tinylid_dir
            except Exception as ex:
                logger.debug(f"[Whisper] TinyLID không khả dụng ({ex}), dùng detect_language mặc định.")
            return None, None

    def get_model(
        self,
        model_path: str,
        device: str = "auto",
        compute_type: str = "auto",
        cpu_threads: int = 0
    ) -> WhisperModel:
        valid_path = self.validate_model_path(model_path)
        safe_device, safe_compute = self.configure_hardware_runtime(device, compute_type)
        config = (valid_path, safe_device, safe_compute, cpu_threads)

        if self._model is not None and self._last_config == config:
            return self._model

        # Import trễ: faster_whisper chỉ cần khi thật sự nạp model, không làm chậm lúc mở app.
        # Đặt trước release(): import lỗi thì model đang dùng vẫn còn nguyên
        from faster_whisper import WhisperModel

        # Chỉ thay model chính; giữ model dò ngôn ngữ (release() của lớp này giải phóng cả hai)
        BaseCTranslate2Engine.release(self)
        active_threads = cpu_threads if cpu_threads > 0 else physical_cpu_cores()
        model_name_tag = os.path.basename(valid_path)
        logger.info(f"Đang khởi tạo Model [{model_name_tag}] | Thiết bị=[{safe_device}], ComputeType=[{safe_compute}], Luồng=[{active_threads}]...")

        self._model = WhisperModel(
            model_size_or_path=valid_path,
            device=safe_device,
            compute_type=safe_compute,
            device_index=0,
            local_files_only=True,
            cpu_threads=active_threads,
        )
        self._last_config = config
        logger.info(f"Nạp thành công mô hình [{model_name_tag}] vào bộ nhớ!")
        return self._model

    @staticmethod
    def find_probe_model(main_model_path: str) -> str | None:
        """Model nhỏ (PROBE_MODEL_NAMES) cùng thư mục cha với model chính; None nếu không có hoặc chính là model đó."""
        if not main_model_path:
            return None
        main = os.path.normpath(main_model_path)
        for name in PROBE_MODEL_NAMES:
            cand = os.path.join(os.path.dirname(main), name)
            if os.path.normcase(cand) != os.path.normcase(main) and os.path.isfile(os.path.join(cand, MODEL_MARKER_FILE)):
                return cand
        return None

    def _get_probe_model(self, model_path: str, device: str, compute_type: str, cpu_threads: int) -> WhisperModel:
        """Giữ model dò riêng bên cạnh model chính: dùng chung 1 khe thì mỗi lần dò lại phải nạp lại model lớn (~7s)."""
        safe_device, safe_compute = self.configure_hardware_runtime(device, compute_type)
        config = (model_path, safe_device, safe_compute, cpu_threads)
        if self._probe_model is not None and self._probe_config == config:
            return self._probe_model
        from faster_whisper import WhisperModel  # import trễ, xem get_model()
        self._probe_model = None
        active_threads = cpu_threads if cpu_threads > 0 else physical_cpu_cores()
        logger.info(f"Đang khởi tạo Model dò ngôn ngữ [{os.path.basename(model_path)}] | Thiết bị=[{safe_device}], "
                    f"ComputeType=[{safe_compute}], Luồng=[{active_threads}]...")
        self._probe_model = WhisperModel(
            model_size_or_path=model_path,
            device=safe_device,
            compute_type=safe_compute,
            device_index=0,
            local_files_only=True,
            cpu_threads=active_threads,
        )
        self._probe_config = config
        return self._probe_model

    def release(self) -> None:
        super().release()
        self._probe_model = None
        self._probe_config = None
        with self._inference_lock:
            if self._tinylid_scanner is not None:
                try:
                    self._tinylid_scanner.release()
                except Exception:
                    pass
                self._tinylid_scanner = None
                self._tinylid_dir = None
                self._tinylid_checked = False
            if self._vad_manager is not None:
                self._vad_manager.release()

    @staticmethod
    def _peak_normalize(samples: np.ndarray, label: str) -> np.ndarray:
        max_amp = float(np.max(np.abs(samples))) if samples.size > 0 else 0.0
        if NORMALIZE_SILENCE_PEAK < max_amp < NORMALIZE_UPPER_PEAK:
            gain = NORMALIZE_TARGET_PEAK / max_amp
            logger.info(f"  [AUDIO NORMALIZATION] '{label}': Peak={max_amp:.4f}, khuếch đại x{gain:.2f}")
            return samples * gain
        if max_amp <= NORMALIZE_SILENCE_PEAK:
            logger.warning(f"  [AUDIO NORMALIZATION] '{label}': tín hiệu quá nhỏ (Peak={max_amp:.4f}), VAD có thể lọc nhầm thành im lặng.")
        return samples

    @classmethod
    def _load_and_normalize_audio(cls, audio_source: Any, label: str, apply_normalization: bool) -> Any:
        """Trả về mảng float32 [-1, 1] 16kHz nguyên bản (không xử lý/chuẩn hóa âm thanh)."""
        if isinstance(audio_source, np.ndarray):
            return audio_source.astype(np.float32, copy=False)
        if isinstance(audio_source, str) and os.path.exists(audio_source):
            samples = media_io.get_audio_samples_float32(audio_source)
            if samples is not None and len(samples) > 0:
                return samples
        return audio_source

    @staticmethod
    def _sanitize_suppress_tokens(suppress_tokens: Any) -> list[int]:
        if isinstance(suppress_tokens, str):
            suppress_tokens = [tok for tok in suppress_tokens.split(",") if tok.strip()]
        if isinstance(suppress_tokens, (list, tuple)) and suppress_tokens:
            try:
                return [int(tok) for tok in suppress_tokens]
            except (TypeError, ValueError):
                pass
        return list(DEFAULT_SUPPRESS_TOKENS)

    def _build_candidates(self, req_dev: str, req_comp: str) -> list[tuple[str, str]]:
        """Thứ tự thử cấu hình: đúng yêu cầu -> GPU int8_float16 -> GPU int8 -> CPU."""
        candidates: list[tuple[str, str]] = []
        wants_gpu = req_dev in ("cuda", "gpu", "auto")
        if wants_gpu and not self._cuda_disabled_for_session and self.is_cuda_available():
            candidates += [("cuda", req_comp), ("cuda", "int8_float16"), ("cuda", "int8")]
        if req_dev == "cpu":
            candidates.append(("cpu", req_comp))
        candidates.append(("cpu", "int8"))
        return list(dict.fromkeys(candidates))

    @staticmethod
    def _build_initial_prompt(options: ProcessingOptions) -> str | None:
        prompt = options.custom_initial_prompt.strip()
        # Chỉ ghép câu dẫn dấu câu khi chỉ định rõ ngôn ngữ đơn lẻ VÀ đang bật word_timestamps (DTW có
        # hallucination_silence_threshold bảo vệ). Khi tắt DTW (mặc định với MMS-300M), Whisper v3 tự sinh dấu câu
        # đầy đủ và không bơm câu dẫn mẫu để tránh model nhại lại prompt ở đoạn lặng / khác ngôn ngữ.
        if (
            options.whisper.punctuation_enhanced
            and options.word_timestamps
            and options.language_code
            and not options.multilingual
            and not options.auto_vad_language
        ):
            p_prompt = PUNCTUATION_PROMPT_MAP.get(options.language_code.lower())
            if p_prompt:
                prompt = f"{p_prompt} {prompt}".strip()
        return prompt if prompt else None

    @staticmethod
    def _build_whisper_kwargs(options: ProcessingOptions) -> dict:
        # Không dùng Silero VAD nội bộ của faster-whisper; VAD chạy hoàn toàn qua FireRedVAD (clip_timestamps)
        vad_params = None
        whisper = options.whisper

        without_ts = bool(whisper.without_timestamps)
        temperatures = FALLBACK_TEMPERATURES if whisper.temperature_fallback else whisper.temperature
        max_temp = max(temperatures) if isinstance(temperatures, (tuple, list)) else float(temperatures)
        # faster-whisper chỉ reset prompt khi nhiệt độ thử lại > ngưỡng này. Trước đây thử tới 0.4 với ngưỡng 0.5 nên
        # không bao giờ reset: 1 cửa sổ lặp vòng thành prompt cho cửa sổ sau và lặp tới hết file (file 34 phút chỉ
        # đúng 10 phút đầu). Ngưỡng phải nhỏ hơn nhiệt độ cao nhất thì reset mới xảy ra được.
        reset_temp = float(_opt(whisper.prompt_reset_on_temperature, 0.5))
        if max_temp > 0 and reset_temp >= max_temp:
            reset_temp = max_temp / 2.0
        condition_prev = bool(whisper.condition_on_previous_text)
        if condition_prev and not (isinstance(temperatures, (tuple, list)) and max_temp > reset_temp):
            # Không có nhiệt độ thử lại nào vượt ngưỡng reset -> ngữ cảnh lặp không bao giờ bị xóa và lan tới hết file.
            # Chặn ở engine để CLI / preset cũ cũng an toàn (GUI đã khóa công tắc này khi tắt dự phòng).
            logger.warning("[Whisper] Tắt 'Nhớ ngữ cảnh câu trước' vì đang tắt dự phòng nhiệt độ (tránh ảo giác lặp lan tới hết file).")
            condition_prev = False
        use_word_ts = not without_ts and bool(options.word_timestamps)
        kwargs = {
            "beam_size": max(1, int(_opt(whisper.beam_size, 5))),
            "best_of": max(1, int(_opt(whisper.best_of, 5))),
            "temperature": temperatures,
            "condition_on_previous_text": condition_prev,
            "prompt_reset_on_temperature": reset_temp,
            "repetition_penalty": float(_opt(whisper.repetition_penalty, 1.0)),
            "no_repeat_ngram_size": max(0, int(_opt(whisper.no_repeat_ngram_size, 3))),
            "compression_ratio_threshold": whisper.compression_ratio_threshold,
            "log_prob_threshold": whisper.log_prob_threshold,
            "no_speech_threshold": whisper.no_speech_threshold,
            "without_timestamps": without_ts,
            "word_timestamps": use_word_ts,
            "vad_filter": False,
            # faster-whisper chỉ áp dụng hallucination_silence_threshold khi word_timestamps=True
            "hallucination_silence_threshold": (
                float(_opt(whisper.hallucination_silence_threshold, 2.0)) if use_word_ts else None
            ),
            "vad_parameters": vad_params,
            "suppress_blank": bool(_opt(whisper.suppress_blank, DEFAULT_SUPPRESS_BLANK)),
            "suppress_tokens": WhisperEngine._sanitize_suppress_tokens(whisper.suppress_tokens),
        }
        if options.multilingual:
            kwargs["multilingual"] = True
        elif options.language_code is not None:
            kwargs["language"] = options.language_code
        initial_prompt = WhisperEngine._build_initial_prompt(options)
        if initial_prompt is not None:
            kwargs["initial_prompt"] = initial_prompt
        return kwargs

    def transcribe(
        self,
        audio_path: Any,
        options: ProcessingOptions,
        on_progress: Callable[[str, float | None], None] | None = None,
        cancel_event: Any = None,
    ) -> tuple[Iterable[TranscriptionSegment], TranscriptionInfo]:
        """Raise TranscriptionCancelled nếu cancel_event được bật giữa chừng."""
        with self._inference_lock:
            return self._transcribe_locked(audio_path, options, on_progress, cancel_event)

    @staticmethod
    def _build_macro_vad_windows(
        fine_intervals: list[tuple[float, float]],
        total_dur_sec: float,
        merge_gap_sec: float = 6.0,
        min_window_sec: float = 4.5,
        pad_sec: float = 0.5,
    ) -> list[tuple[float, float]]:
        """
        Gom các đoạn thoại VAD chi tiết thành các cửa sổ ngữ cảnh lớn (macro windows) cho bộ giải mã 30s của Whisper.
        - Tránh truyền trực tiếp hàng chục đoạn cắt vụn 1-3s vào clip_timestamps (khiến faster-whisper đệm 27-29s
          im lặng vào từng mẩu ngắn, làm tăng no_speech_prob, kích hoạt hallucination_silence_threshold xóa trắng
          câu thoại hoặc sinh câu bịa "Hãy subscribe...").
        - Giữ nguyên nhịp nghỉ tự nhiên (< 6s) giữa các câu để Whisper có đủ ngữ cảnh âm học liên tục, chỉ bỏ qua
          các khoảng trống không lời thoại thực sự dài (> 6s).
        """
        if not fine_intervals or total_dur_sec <= 0:
            return []

        padded = [
            (max(0.0, float(s) - pad_sec), min(total_dur_sec, float(e) + pad_sec))
            for s, e in fine_intervals
            if e > s
        ]
        if not padded:
            return []

        merged: list[list[float]] = [[padded[0][0], padded[0][1]]]
        for s, e in padded[1:]:
            if s - merged[-1][1] <= merge_gap_sec:
                merged[-1][1] = max(merged[-1][1], e)
            else:
                merged.append([s, e])

        macro: list[list[float]] = []
        for s, e in merged:
            if (e - s) < min_window_sec:
                half_need = (min_window_sec - (e - s)) / 2.0
                s = max(0.0, s - half_need)
                e = min(total_dur_sec, e + half_need)
            if macro and s <= macro[-1][1] + 0.5:
                macro[-1][1] = max(macro[-1][1], e)
            else:
                macro.append([round(s, 3), round(e, 3)])

        return [(s, e) for s, e in macro if e > s]

    @staticmethod
    def _filter_segments_by_vad(
        segments: list[TranscriptionSegment],
        fine_intervals: list[tuple[float, float]],
        language: str | None = None,
        margin_sec: float = 0.40,
        envelope: Any = None,
    ) -> list[TranscriptionSegment]:
        """
        Hậu kiểm các segment/word do Whisper sinh ra theo danh sách khoảng thoại chi tiết của FireRedVAD:
        - Loại bỏ các từ/câu ảo giác nằm hoàn toàn trong vùng im lặng / nhạc nền giữa các khoảng thoại.
        - Giữ nguyên các câu thoại thật có giao cắt với vùng có tiếng người của FireRedVAD.

        VAD chỉ là 1 bằng chứng: chữ nằm ngoài vùng VAD chỉ bị xóa khi có thêm bằng chứng khác (_is_hallucination_evidence).
        Trước đây VAD tự quyết nên VAD sót tiếng nói nhỏ là xóa luôn chữ Whisper đã nghe chắc chắn (vd "Được,"
        no_speech=0.00, năng lượng gấp 2 lần nhiễu, IMG_3733 phút 1). Không có audio/độ tự tin thì giữ hành vi cũ.
        """
        if not segments or not fine_intervals:
            return segments
        evidence = WhisperEngine._hallucination_evidence_fn(envelope)

        def _has_vad_overlap(s_t: float, e_t: float) -> bool:
            mid = (s_t + e_t) / 2.0
            for vs, ve in fine_intervals:
                lo, hi = vs - margin_sec, ve + margin_sec
                if lo <= mid <= hi:
                    return True
                if min(e_t, hi) - max(s_t, lo) >= 0.12:
                    return True
            return False

        joiner = "" if (language or "") in ("zh", "ja", "yue", "th", "lo", "my", "km") else " "
        filtered: list[TranscriptionSegment] = []
        for seg in segments:
            if not seg.text or not seg.text.strip():
                continue
            if seg.words:
                kept_words = [w for w in seg.words
                              if _has_vad_overlap(w.start, w.end) or not evidence(seg, w.start, w.end)]
                if not kept_words:
                    if not _has_vad_overlap(seg.start, seg.end):
                        continue
                    kept_words = list(seg.words)
                if len(kept_words) == len(seg.words):
                    filtered.append(seg)
                else:
                    rebuilt_text = joiner.join(w.word.strip() for w in kept_words if w.word.strip()).strip()
                    if rebuilt_text:
                        filtered.append(
                            TranscriptionSegment(
                                start=kept_words[0].start,
                                end=kept_words[-1].end,
                                text=rebuilt_text,
                                words=kept_words,
                                no_speech_prob=seg.no_speech_prob,
                                avg_logprob=seg.avg_logprob,
                            )
                        )
            else:
                if _has_vad_overlap(seg.start, seg.end) or not evidence(seg, seg.start, seg.end):
                    filtered.append(seg)
        return filtered

    @staticmethod
    def _hallucination_evidence_fn(env: Any) -> Callable[[TranscriptionSegment, float, float], bool]:
        """
        Trả về hàm (segment, t1, t2) -> có bằng chứng NGOÀI VAD rằng chữ ở [t1, t2] là ảo giác hay không.

        Bằng chứng: (1) nội dung là ảo giác quen thuộc / lặp vòng (TextSanitizer); (2) chính Whisper không tự tin
        (no_speech_prob >= VAD_EVIDENCE_NO_SPEECH hoặc avg_logprob < VAD_EVIDENCE_LOGPROB); (3) năng lượng âm thanh ở
        chữ đó sát sàn nhiễu (<= VAD_EVIDENCE_ENERGY lần), tức im lặng thật về mặt vật lý.
        Segment không có độ tự tin (dựng lại) và không có envelope thì coi như có bằng chứng: giữ nguyên hành vi cũ.
        """
        from src.processors.text_sanitizer import TextSanitizer

        cache: dict[int, bool] = {}

        def text_bad(seg: TranscriptionSegment) -> bool:
            key = id(seg)
            if key not in cache:
                cache[key] = TextSanitizer.is_hallucination(seg.text.strip())
            return cache[key]

        def quiet(t1: float, t2: float) -> bool | None:
            if env is None or env.hop_sec <= 0 or len(env.rms) == 0:
                return None
            a, b = max(0, int(t1 / env.hop_sec)), min(len(env.rms), int(t2 / env.hop_sec) + 1)
            if b <= a:
                return None
            return float(np.max(env.rms[a:b])) <= VAD_EVIDENCE_ENERGY * max(1e-6, float(env.noise_floor))

        def evidence(seg: TranscriptionSegment, t1: float, t2: float) -> bool:
            if text_bad(seg):
                return True
            if seg.no_speech_prob is not None and seg.no_speech_prob >= VAD_EVIDENCE_NO_SPEECH:
                return True
            if seg.avg_logprob is not None and seg.avg_logprob < VAD_EVIDENCE_LOGPROB:
                return True
            is_quiet = quiet(t1, t2)
            if is_quiet:
                return True
            # Không có thông tin gì để đối chứng: giữ hành vi cũ (VAD quyết)
            return seg.no_speech_prob is None and seg.avg_logprob is None and is_quiet is None

        return evidence

    def _transcribe_locked(
        self,
        audio_path: Any,
        options: ProcessingOptions,
        on_progress: Callable[[str, float | None], None] | None,
        cancel_event: Any,
    ) -> tuple[list[TranscriptionSegment], TranscriptionInfo]:
        notify = on_progress or (lambda msg, val=None: None)
        audio_filename = os.path.basename(audio_path) if isinstance(audio_path, str) else "đoạn âm thanh"
        notify(f"Đang chuẩn bị nhận dạng giọng nói cho: {audio_filename}")

        audio_input = self._load_and_normalize_audio(audio_path, audio_filename, options.audio_normalization)
        req_dev = options.device or "auto"
        req_comp = options.compute_type or "auto"
        whisper_kwargs = self._build_whisper_kwargs(options)
        total_dur_sec = float(len(audio_input)) / 16000.0 if isinstance(audio_input, np.ndarray) else 0.0
        fine_vad_intervals: list[tuple[float, float]] = []
        energy_env = None

        if options.vad_filter and isinstance(audio_input, np.ndarray) and len(audio_input) > 0:
            # Năng lượng âm thanh thật: bằng chứng thứ 2 bên cạnh VAD (bỏ khoảng lặng, hậu kiểm chữ)
            try:
                from src.processors.acoustic_aligner import AcousticAligner
                energy_env = AcousticAligner.create_envelope(audio_input)
            except Exception as ex:
                logger.warning(f"[VAD-Check] Không tính được năng lượng âm thanh ({ex}), chỉ dựa vào VAD.")
            try:
                from src.engines.firered_vad import FireRedVadEngine
                notify("Đang lọc tạp âm và phân tách đoạn thoại...")
                fine_vad_intervals = FireRedVadEngine.instance().detect_speech_timestamps(
                    audio_input,
                    threshold=float(_opt(options.vad_threshold, 0.50)),
                    min_silence_duration_ms=int(_opt(options.min_silence_duration_ms, 120)),
                    speech_pad_ms=int(_opt(options.speech_pad_ms, 300)),
                    on_progress=notify,
                )
                whisper_kwargs["vad_filter"] = False
                whisper_kwargs["vad_parameters"] = None
                if not fine_vad_intervals:
                    logger.warning(
                        f"[FireRedVAD] Không phát hiện đoạn thoại vượt ngưỡng trong '{audio_filename}' — "
                        "chuyển sang giải mã trực tiếp bằng Whisper để tránh mất kịch bản."
                    )
                else:
                    macro_windows = self._build_macro_vad_windows(fine_vad_intervals, total_dur_sec)
                    covered_sec = sum(e - s for s, e in macro_windows)
                    # Không cắt audio theo VAD (clip_timestamps): Whisper luôn giải mã liền mạch, VAD chỉ còn dùng để hậu
                    # kiểm 2 bằng chứng. Đo trên IMG_3736 phút 12-22 (khoảng lặng 14-18): cắt theo VAD mất trọn phút 20
                    # (84 chữ -> 0) và sinh "Hãy subscribe..." ở chỗ lặng; giải mã liền mạch giữ đủ lời.
                    if VAD_CLIP_AUDIO and macro_windows and total_dur_sec > 0 and covered_sec < total_dur_sec * 0.85:
                        whisper_kwargs["clip_timestamps"] = [t for s, e in macro_windows for t in (s, e)]
                    logger.info(
                        f"[FireRedVAD] Phát hiện {len(fine_vad_intervals)} đoạn thoại chi tiết "
                        f"({len(macro_windows)} vùng ngữ cảnh, phủ {covered_sec:.1f}s/{total_dur_sec:.1f}s) cho '{audio_filename}'."
                    )
            except Exception as ex:
                logger.warning(f"[FireRedVAD] Không khả dụng ({ex}), chạy Whisper trực tiếp không qua VAD.")
                notify("Bộ lọc giọng nói chưa sẵn sàng — chạy nhận dạng trực tiếp...")
                whisper_kwargs["vad_filter"] = False
                whisper_kwargs["vad_parameters"] = None
                fine_vad_intervals = []

        last_exception = None
        for dev, comp in self._build_candidates(req_dev, req_comp):
            try:
                if dev == "cpu" and req_dev != "cpu":
                    notify("Tự động chuyển sang xử lý bằng CPU...")
                elif comp != req_comp:
                    notify(f"Tự động hạ kiểu tính toán về '{comp}'...")

                model = self.get_model(model_path=options.model_size, device=dev, compute_type=comp, cpu_threads=options.cpu_threads)
                notify("Đang nhận dạng giọng nói sang văn bản...")
                start_time = time.time()
                segments, info = self._run_inference_auto(
                    model, audio_input, whisper_kwargs, notify, cancel_event,
                    device=dev, total_dur_sec=total_dur_sec,
                )

                if fine_vad_intervals:
                    filtered = self._filter_segments_by_vad(segments, fine_vad_intervals, language=info.language,
                                                           envelope=energy_env)
                    # Fallback an toàn: nếu clip_timestamps hoặc bộ lọc làm rỗng hoàn toàn kết quả, giải mã lại liền mạch
                    if not filtered and ("clip_timestamps" in whisper_kwargs or segments):
                        if "clip_timestamps" in whisper_kwargs:
                            logger.warning(
                                f"[FireRedVAD] Giải mã theo clip_timestamps trả về 0 đoạn trên '{audio_filename}', "
                                "tự động thử lại chế độ liền mạch..."
                            )
                            fallback_kwargs = dict(whisper_kwargs)
                            fallback_kwargs.pop("clip_timestamps", None)
                            segments, info = self._run_inference(model, audio_input, fallback_kwargs, notify, cancel_event)
                            filtered = self._filter_segments_by_vad(segments, fine_vad_intervals, language=info.language,
                                                           envelope=energy_env)
                        if not filtered and segments:
                            filtered = segments
                    segments = filtered

                logger.info(
                    f"[WHISPER STATS] Media='{audio_filename}' | Dur={info.duration:.2f}s | InferTime={time.time() - start_time:.2f}s | "
                    f"Dev=[{dev}], Comp=[{comp}] | Segments={len(segments)}"
                )
                return segments, info

            except TranscriptionCancelled:
                raise
            except Exception as ex:
                if dev == "cpu" or not any(k in str(ex).upper() for k in GPU_FAILURE_KEYWORDS):
                    raise
                logger.warning(f"Cấu hình [{dev} - {comp}] gặp sự cố phần cứng: {ex}. Đang chuyển cấu hình an toàn...")
                last_exception = ex
                # Chỉ tắt GPU cả phiên khi cả cấu hình tương thích nhất (int8) cũng hỏng;
                # lỗi chỉ do compute type (VD: float16 không hỗ trợ) thì file sau vẫn được thử lại GPU
                if comp == "int8":
                    self._cuda_disabled_for_session = True
                self.release()

        raise last_exception or RuntimeError("Không có cấu hình phần cứng nào khả dụng để chạy Whisper.")

    @classmethod
    def _run_inference_auto(
        cls,
        model: WhisperModel,
        audio_input: Any,
        whisper_kwargs: dict,
        notify: Callable,
        cancel_event: Any,
        *,
        device: str,
        total_dur_sec: float,
    ) -> tuple[list[TranscriptionSegment], TranscriptionInfo]:
        """Trên CUDA với audio dài (>= 60s), thử BatchedInferencePipeline (batch_size=8) để tăng tốc 3-4x; fallback tuần tự nếu lỗi."""
        if device == "cuda" and total_dur_sec >= 60.0 and not whisper_kwargs.get("condition_on_previous_text", False):
            try:
                from faster_whisper import BatchedInferencePipeline
                batched_kwargs = dict(whisper_kwargs)
                batched_kwargs["batch_size"] = 8
                ct = batched_kwargs.get("clip_timestamps")
                if isinstance(ct, (list, tuple)) and ct and not isinstance(ct[0], dict):
                    pairs = [{"start": float(ct[i]), "end": float(ct[i + 1])}
                             for i in range(0, len(ct) - 1, 2) if float(ct[i + 1]) > float(ct[i])]
                    if pairs:
                        batched_kwargs["clip_timestamps"] = pairs
                    else:
                        batched_kwargs.pop("clip_timestamps", None)
                pipeline = BatchedInferencePipeline(model=model)
                return cls._run_inference(pipeline, audio_input, batched_kwargs, notify, cancel_event)
            except TranscriptionCancelled:
                raise
            except Exception as ex:
                logger.warning(f"[CUDA Batched] Không dùng được BatchedInferencePipeline ({ex}), chuyển về luồng tuần tự.")
        return cls._run_inference(model, audio_input, whisper_kwargs, notify, cancel_event)

    @staticmethod
    def _run_inference(model: Any, audio_input: Any, whisper_kwargs: dict,
                       notify: Callable, cancel_event: Any) -> tuple[list[TranscriptionSegment], TranscriptionInfo]:
        start_time = time.time()
        raw_segments, info = model.transcribe(audio_input, **whisper_kwargs)
        duration = info.duration
        last_update = 0.0
        collected: list[TranscriptionSegment] = []
        try:
            # faster-whisper giải mã lười (generator): vòng lặp này mới là lúc GPU thực sự chạy
            for segment in raw_segments:
                if cancel_event is not None and cancel_event.is_set():
                    logger.info("Đã ngắt vòng lặp trích xuất theo lệnh người dùng.")
                    raise TranscriptionCancelled()

                now = time.time()
                if duration > 0 and now - last_update >= PROGRESS_INTERVAL_SEC:
                    last_update = now
                    percent = min(100.0, segment.end / duration * 100.0)
                    elapsed = now - start_time
                    eta = elapsed / (percent / 100.0) - elapsed if percent > 0 else 0
                    eta_str = f"{int(eta // 60)}m {int(eta % 60)}s" if eta >= 60 else f"{int(eta)}s"
                    notify(f"Đang trích xuất: {percent:.1f}% ({eta_str})", percent)

                words = [Word(start=w.start, end=w.end, word=w.word.strip()) for w in segment.words] if segment.words else []
                collected.append(TranscriptionSegment(
                    start=segment.start, end=segment.end, text=segment.text.strip(), words=words,
                    no_speech_prob=getattr(segment, "no_speech_prob", None),
                    avg_logprob=getattr(segment, "avg_logprob", None)))
        finally:
            close = getattr(raw_segments, "close", None)
            if close:
                try:
                    close()
                except Exception:
                    pass

        return collected, TranscriptionInfo(language=info.language, duration=info.duration)

    def _resolve_vad_engine(self, options: ProcessingOptions) -> BaseVadEngine:
        if self._vad_engine is not None:
            return self._vad_engine
        with self._inference_lock:
            if self._vad_manager is None:
                from src.engines.model_manager import VadManager
                self._vad_manager = VadManager()
            prefer_gpu = str(getattr(options, "device", "auto") or "auto").lower() != "cpu"
            vad_id = getattr(options, "vad_model", None)
            return self._vad_manager.get_vad(vad_id=vad_id, prefer_gpu=prefer_gpu)

    def _detect_vad_intervals(
        self,
        audio_input: np.ndarray,
        options: ProcessingOptions,
        notify: Callable,
    ) -> list[tuple[float, float]]:
        """Tách các đoạn có tiếng người nói (giây) qua module VAD phục vụ nhận diện vùng ngôn ngữ."""
        threshold = min(0.99, max(0.01, float(_opt(options.vad_threshold, 0.50))))
        # Với dò ngôn ngữ tự động, dùng khoảng lặng gộp >= 600ms để không băm câu thành các mảnh 1-2s khó đoán ngôn ngữ
        min_silence_ms = max(600, int(_opt(options.min_silence_duration_ms, 600)))
        speech_pad_ms = max(300, int(_opt(options.speech_pad_ms, 300)))
        dur = float(len(audio_input)) / 16000.0 if hasattr(audio_input, "__len__") and len(audio_input) > 0 else 0.0

        try:
            vad_engine = self._resolve_vad_engine(options)
            notify("Đang phân tách đoạn thoại để nhận diện ngôn ngữ...")
            intervals = vad_engine.detect_speech_timestamps(
                audio_input,
                threshold=threshold,
                min_silence_duration_ms=min_silence_ms,
                speech_pad_ms=speech_pad_ms,
                on_progress=notify,
            )
            valid = [(float(s), float(e)) for s, e in intervals if e > s]
            if valid:
                return valid
        except Exception as ex:
            logger.warning(f"[AutoVAD-Lang] Module VAD không khả dụng ({ex}), dùng toàn bộ độ dài audio.")
        return [(0.0, dur)] if dur > 0 else []

    @staticmethod
    def _split_long_intervals(intervals: list[tuple[float, float]], max_window_sec: float = 25.0) -> list[tuple[float, float]]:
        """Chia nhỏ các đoạn thoại quá dài (> max_window_sec) để vẫn bắt được đổi ngôn ngữ khi nói liền không nghỉ."""
        result: list[tuple[float, float]] = []
        for s, e in intervals:
            if e - s <= max_window_sec:
                result.append((s, e))
                continue
            cur = s
            while cur < e:
                nxt = min(e, cur + max_window_sec)
                if nxt - cur >= 0.5 or not result:
                    result.append((cur, nxt))
                cur = nxt
        return result

    def detect_language_regions(
        self,
        audio_samples: Any,
        options: ProcessingOptions,
        on_progress: Callable[[str, float | None], None] | None = None,
        cancel_event: Any = None,
    ) -> list[tuple[int, int, str]]:
        """
        Tách các vùng ngôn ngữ trên luồng nền bằng TinyLID (nếu có) để bắt chính xác các câu xen 2-4s,
        rồi fallback sang VAD + Whisper `detect_language()` từng đoạn <=8s nếu TinyLID chưa cài.
        """
        if cancel_event is not None and cancel_event.is_set():
            raise TranscriptionCancelled()
        notify = on_progress or (lambda msg, val=None: None)
        audio_input = self._load_and_normalize_audio(audio_samples, "AutoVAD-Lang", options.audio_normalization)
        if not isinstance(audio_input, np.ndarray) or len(audio_input) == 0:
            return []

        scanner, lid_dir = self._get_tinylid_scanner()
        if scanner is not None and lid_dir:
            lid_opts = ProcessingOptions(model_size=lid_dir, cpu_threads=options.cpu_threads)
            regions = scanner.detect_language_regions(
                audio_input, lid_opts, on_progress=on_progress, cancel_event=cancel_event, allow_all_lid_langs=True,
            )
            if regions:
                return regions

        raw_intervals = self._detect_vad_intervals(audio_input, options, notify)
        intervals = self._split_long_intervals(raw_intervals, max_window_sec=8.0)
        if not intervals:
            return []

        total_sec = len(audio_input) / 16000.0
        detected = self._detect_on_windows(audio_input, intervals, options, notify, cancel_event, "AutoVAD-Lang")
        regions = merge_language_segments(detected, total_duration_sec=total_sec)
        summary = ", ".join(f"{lg}({s_ms/1000:.1f}-{e_ms/1000:.1f}s)" for s_ms, e_ms, lg in regions)
        logger.info(f"[AutoVAD-Lang] {len(intervals)} đoạn thoại -> {len(regions)} vùng ngôn ngữ: [{summary}]")
        return regions

    def probe_languages(
        self,
        audio_samples: Any,
        options: ProcessingOptions,
        on_progress: Callable[[str, float | None], None] | None = None,
        cancel_event: Any = None,
        span_sec: tuple[float, float] | None = None,
        max_windows: int = PROBE_MAX_WINDOWS,
        should_stop: Callable[[list], bool] | None = None,
    ) -> list[tuple[float, float, str | None, float]]:
        """
        Dò nhanh ngôn ngữ trên luồng nền cho toàn file: ưu tiên TinyLID (quét dày mọi câu ngắn 2-4s kể cả file dài),
        rơi về detect_language của Whisper nếu TinyLID chưa cài.
        """
        if cancel_event is not None and cancel_event.is_set():
            raise TranscriptionCancelled()
        notify = on_progress or (lambda msg, val=None: None)
        audio_input = self._load_and_normalize_audio(audio_samples, "Probe-Lang", options.audio_normalization)
        if not isinstance(audio_input, np.ndarray) or len(audio_input) == 0:
            return []

        scanner, lid_dir = self._get_tinylid_scanner()
        if scanner is not None and lid_dir:
            lid_opts = ProcessingOptions(model_size=lid_dir, cpu_threads=options.cpu_threads)
            lid_detected = scanner.probe_languages(
                audio_input, lid_opts, on_progress=on_progress, cancel_event=cancel_event,
                span_sec=span_sec, allow_all_lid_langs=True,
            )
            if lid_detected:
                return lid_detected

        intervals = self._detect_vad_intervals(audio_input, options, notify)
        if span_sec is not None:
            k1, k2 = span_sec
            intervals = [(max(s, k1), min(e, k2)) for s, e in intervals if e > k1 and s < k2]
        windows = self._pack_windows(intervals, PROBE_WINDOW_SEC)
        span_len = (span_sec[1] - span_sec[0]) if span_sec else (len(audio_input) / 16000.0)
        eff_max = max(max_windows, 18) if span_len > 60.0 else max(1, max_windows)
        if len(windows) > eff_max:
            # Rải đều trên cả file thay vì lấy các cửa sổ đầu: đoạn đổi ngôn ngữ thường nằm giữa/cuối
            if eff_max <= 1:
                windows = [windows[len(windows) // 2]]
            else:
                step = (len(windows) - 1) / float(eff_max - 1)
                windows = [windows[round(i * step)] for i in range(eff_max)]
        windows = self._spread_order(windows)
        detected = self._detect_on_windows(audio_input, windows, options, notify, cancel_event, "Probe-Lang",
                                           should_stop=should_stop, use_probe_model=True)
        logger.info(f"[Probe-Lang] {len(detected)}/{len(windows)} cửa sổ: " + ", ".join(
            f"{lg or '?'}:{p:.2f}({s:.0f}-{e:.0f}s)" for s, e, lg, p in detected))
        return sorted(detected, key=lambda d: d[0])

    @staticmethod
    def _spread_order(windows: list) -> list:
        """Giữa, đầu, cuối rồi phần còn lại: 2-3 cửa sổ đầu tiên đã phủ cả file, đủ cho dừng sớm khi chỉ 1 ngôn ngữ."""
        if len(windows) <= 2:
            return list(windows)
        mid = len(windows) // 2
        head = [mid, 0, len(windows) - 1]
        return [windows[i] for i in head] + [w for i, w in enumerate(windows) if i not in head]

    @staticmethod
    def _pack_windows(intervals: list[tuple[float, float]], window_sec: float) -> list[tuple[float, float]]:
        """Gom các đoạn thoại liền nhau thành cửa sổ <= window_sec (đoạn dài hơn thì cắt)."""
        windows: list[tuple[float, float]] = []
        for s, e in WhisperEngine._split_long_intervals(intervals, max_window_sec=window_sec):
            if windows and e - windows[-1][0] <= window_sec:
                windows[-1] = (windows[-1][0], e)
            else:
                windows.append((s, e))
        return windows

    def _detect_on_windows(
        self,
        audio_input: np.ndarray,
        windows: list[tuple[float, float]],
        options: ProcessingOptions,
        notify: Callable,
        cancel_event: Any,
        label: str,
        should_stop: Callable[[list], bool] | None = None,
        use_probe_model: bool = False,
    ) -> list[tuple[float, float, str | None, float]]:
        """detect_language trên từng cửa sổ (giây); cửa sổ < 1.2s quá ngắn để đoán nên trả lang=None.

        use_probe_model: dùng model nhỏ cạnh model chính (find_probe_model) nếu có, không thì model chính.
        """
        if not windows:
            return []
        req_dev = options.device or "auto"
        req_comp = options.compute_type or "auto"
        probe_path = self.find_probe_model(options.model_size) if use_probe_model else None
        with self._inference_lock:
            last_exception = None
            for dev, comp in self._build_candidates(req_dev, req_comp):
                try:
                    if (
                        dev == "cuda"
                        and self._model is not None
                        and self._last_config is not None
                        and self._last_config[1] == "cuda"
                        and os.path.normcase(self._last_config[0]) == os.path.normcase(self.validate_model_path(options.model_size))
                    ):
                        model = self._model
                    elif probe_path:
                        model = self._get_probe_model(probe_path, dev, comp, options.cpu_threads)
                    else:
                        model = self.get_model(
                            model_path=options.model_size,
                            device=dev,
                            compute_type=comp,
                            cpu_threads=options.cpu_threads,
                        )
                    detected: list[tuple[float, float, str | None, float]] = []
                    total_iv = len(windows)
                    for idx, (s, e) in enumerate(windows, 1):
                        if cancel_event is not None and cancel_event.is_set():
                            raise TranscriptionCancelled()
                        if (e - s) < 1.2:
                            detected.append((s, e, None, 0.0))
                            continue
                        s_idx = max(0, int(s * 16000))
                        e_idx = min(len(audio_input), int(e * 16000))
                        if e_idx <= s_idx:
                            continue
                        lang, prob, _ = model.detect_language(
                            audio=audio_input[s_idx:e_idx],
                            vad_filter=False,
                            language_detection_segments=1,
                        )
                        detected.append((s, e, lang, float(prob)))
                        notify(f"Đang nhận diện ngôn ngữ đoạn {idx}/{total_iv}...", (idx / total_iv) * 100.0)
                        if should_stop is not None and should_stop(detected):
                            break
                    return detected
                except TranscriptionCancelled:
                    raise
                except Exception as ex:
                    if dev == "cpu" or not any(k in str(ex).upper() for k in GPU_FAILURE_KEYWORDS):
                        raise
                    logger.warning(f"[{label}] Cấu hình [{dev} - {comp}] lỗi phần cứng: {ex}. Thử cấu hình khác...")
                    last_exception = ex
                    if comp == "int8":
                        self._cuda_disabled_for_session = True
                    self.release()
            raise last_exception or RuntimeError("Không có cấu hình phần cứng nào khả dụng để nhận diện ngôn ngữ.")

    def align_text_to_audio(
        self,
        audio_path: Any,
        text: str,
        model_path: str = "",
        language: str | None = None
    ) -> list[Word]:
        """
        Lấy mốc thời gian từng từ bằng cách transcribe lại với `text` làm initial_prompt (word_timestamps).
        Đây KHÔNG phải forced alignment thật: từ trả về là từ Whisper nghe được, chỉ được "lái" bởi prompt.
        Dùng bởi tools/diagnostics/debug_audio_pacing.py.
        """
        if not text or not text.strip():
            return []

        target_model_path = model_path
        if not target_model_path or not os.path.exists(target_model_path):
            from src.core.types import RuntimePaths
            from src.engines.model_manager import ModelManager
            available = ModelManager(RuntimePaths.detect().model_dir).scan_available_models()
            if available:
                target_model_path = next(iter(available.values()))["path"]

        if not target_model_path or not os.path.exists(target_model_path):
            logger.warning("Không tìm thấy mô hình Whisper hợp lệ để căn thời gian từ.")
            return []

        use_cuda = not self._cuda_disabled_for_session and self.is_cuda_available()
        with self._inference_lock:
            model = self.get_model(
                model_path=target_model_path,
                device="cuda" if use_cuda else "cpu",
                compute_type="float16" if use_cuda else "int8",
            )
            audio_input = self._load_and_normalize_audio(audio_path, "align", apply_normalization=True)
            raw_segments, _ = model.transcribe(
                audio_input,
                beam_size=1,
                temperature=0.0,
                word_timestamps=True,
                initial_prompt=text,
                language=language,
                vad_filter=False,
                without_timestamps=False
            )
            return [
                Word(start=round(w.start, 3), end=round(w.end, 3), word=w.word.strip())
                for seg in raw_segments if seg.words
                for w in seg.words if w.word.strip()
            ]
