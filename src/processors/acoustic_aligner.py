# -*- coding: utf-8 -*-
"""
Căn chỉnh mốc từ và chia khối phụ đề theo sóng âm.
Mọi phép đo dùng AcousticEnvelope tính sẵn 1 lần (src.audio.envelope) nên mỗi truy vấn là O(độ dài khoảng).
"""
from typing import Any, List, Tuple, Optional
import numpy as np

from src.core.types import Word, SubtitleBlock
from src.audio.envelope import AcousticEnvelope, compute_energy_envelope, create_envelope
from src.processors.lexicon import (  # noqa: F401  (tên cũ vẫn import được từ module này)
    FORWARD_CONNECTORS, NO_BREAK_WORDS, POST_DEPENDENT_WORDS, VIETNAMESE_COMMON_COMPOUNDS,
)
from src.processors.punctuation import (
    is_sentence_end_token as _uni_is_sentence_end,
    is_clause_break_token as _uni_is_clause_break,
    is_boundary_token as _uni_is_boundary,
)

SENTENCE_END_CHARS = (".", "?", "!", "…", "。", "？", "！")
CLAUSE_BREAK_CHARS = (",", ";", ":", "—", "–", "，", "；")

MIN_WORD_DURATION = 0.080  # Giới hạn vật lý của một âm tiết
EDGE_PAD_FRAMES = 2        # ~20ms đệm giữ phụ âm bật/xát khi gọt mốc từ
MIN_SUB_BLOCK_SEC = 0.100
# Rechunk nhịp thở gộp các khối cách nhau không quá khoảng này rồi mới chẻ lại; khoảng im dài hơn luôn là ranh giới
# (cùng ngưỡng với rechunk theo số từ và tools/diagnostics/eval_segmentation.py)
MERGE_GAP_SEC = 1.2
# Bán kính tìm đáy năng lượng quanh ranh giới 2 từ. Mốc từ của Whisper thường dính liền (khe = 0) và lệch
# 40-130ms so với chỗ thật sự lặng (đo trên audio thật), nên không thể chỉ đo trong khe giữa 2 mốc
BOUNDARY_SEARCH_SEC = 0.150
ALIGNED_BOUNDARY_PAD_SEC = 0.045
# Ngưỡng cho luồng tối ưu riêng mốc từ chuẩn MMS-300M (Start MMS + End theo sườn đi xuống + Gần gộp / Xa tách)
MMS_TAIL_MAX_SEC = 0.220
MMS_FRICATIVE_LEAD_MAX_SEC = 0.040  # Tối đa lùi 40ms để bắt trọn phụ âm xát vô thanh mở đầu (s, x, th, kh, ph, ch, tr, f, sh, h)
MMS_SHORT_MERGE_MIN_SEC = 0.220
MMS_HARD_GAP_MIN_SEC = 0.350
MMS_LONG_SPAN_WORDS = 14
MMS_LONG_SPAN_SEC = 3.50
_VOICELESS_FRICATIVE_PREFIXES = ("sh", "th", "kh", "ph", "ch", "tr", "s", "x", "f", "h")


def _voice_channel(envelope: AcousticEnvelope) -> Tuple[np.ndarray, float]:
    """Ưu tiên đường bao dải giọng nói 250-3400Hz (loại tiếng bass nhạc nền/ù quạt); fallback về RMS toàn dải."""
    v_rms = getattr(envelope, "voice_rms", None)
    if v_rms is not None and len(v_rms) == len(envelope.rms):
        return v_rms, float(getattr(envelope, "voice_noise_floor", envelope.noise_floor))
    return envelope.rms, float(envelope.noise_floor)

# Trọng số chấm điểm chế độ Nhịp thở thông minh: gom 1 chỗ để dò tự động bằng tools/diagnostics/eval_segmentation.py
# (so với SRT do người dùng ngắt tay) thay vì chỉnh tay từng con số rải trong code.
SMART_PACING_WEIGHTS = {
    "threshold": 60.0,            # Điểm tối thiểu để cắt
    "gap_long": 0.400, "gap_long_pts": 35.0,
    "gap_mid": 0.200, "gap_mid_pts": 15.0,
    "z_mult": 12.0,               # Khoảng lặng dài bất thường so với nhịp nói của chính người này
    "u_pts": 35.0,                # Đáy lặng đủ dài (>= ngưỡng người dùng chọn)
    "drop_hi_pts": 25.0, "drop_mid_pts": 10.0,
    "sent_end_pts": 60.0, "clause_pts": 30.0,
    "connector_pts": -500.0, "no_break_pts": -35.0, "compound_pts": -40.0, "post_dep_pts": -30.0,
    "len_dur_start": 2.5, "len_dur_k": 6.0,      # Khối dài hơn len_dur_start giây: càng dài càng dễ bị cắt
    "len_words_start": 12, "len_words_k": 4.0,
    "short_dur": 1.5, "short_words": 5, "short_pts": -25.0,
    "min_words": 3,               # Khúc tối thiểu khi ranh giới yếu
    "strong_dwell": 0.250,        # Ranh giới mạnh (dấu câu / lặng >= mức này) được phép tạo khúc 1-2 chữ
}

def _clean_token(token: str) -> str:
    return "".join(ch for ch in token if ch.isalnum()).lower()


def _is_sentence_end_token(token: str) -> bool:
    return _uni_is_sentence_end(token)


def _is_clause_token(token: str) -> bool:
    return _uni_is_clause_break(token)


def _has_envelope(envelope: Optional[AcousticEnvelope]) -> bool:
    return envelope is not None and len(envelope.rms) > 0 and envelope.hop_sec > 0


def _is_metadata_block(block: SubtitleBlock) -> bool:
    return block.is_metadata or getattr(block, "is_header_metadata", False)


def looks_like_cjk_text(text: str) -> bool:
    if not text:
        return False
    cjk_count = sum(1 for ch in text if (0x4E00 <= ord(ch) <= 0x9FFF) or (0x3040 <= ord(ch) <= 0x30FF) or (0xAC00 <= ord(ch) <= 0xD7AF))
    return cjk_count >= (len(text) * 0.3)


def block_tokens(text: str, words: Optional[List[Word]] = None) -> Tuple[List[str], str]:
    """
    (token, chuỗi nối) của 1 khối. Chữ Latin/Việt tách theo dấu cách. CJK không có dấu cách: tách theo word của
    Whisper nếu ghép lại khớp đúng văn bản, không thì theo từng ký tự (dấu câu bám ký tự trước, chữ Latin xen giữa
    giữ nguyên cụm). Trước đây luôn split() nên câu CJK thành 1 token và không bao giờ được chẻ.
    """
    text = text.strip()
    if not looks_like_cjk_text(text):
        return text.split(), " "
    compact = "".join(text.split())
    if words:
        w_tokens = [w.word.strip() for w in words]
        if all(w_tokens) and "".join(w_tokens) == compact:
            return w_tokens, ""
    tokens: List[str] = []
    for ch in compact:
        prev = tokens[-1][-1] if tokens else ""
        if tokens and (not ch.isalnum() or (ch.isascii() and prev.isascii() and prev.isalnum())):
            tokens[-1] += ch
        else:
            tokens.append(ch)
    return tokens, ""


class AcousticAligner:
    """Bộ công cụ tĩnh: gọt mốc từ, dò điểm ngắt âm học và chia khối phụ đề theo nhịp nói."""

    # Giữ tên cũ để code ngoài (services, tools) không phải đổi
    NO_BREAK_WORDS = NO_BREAK_WORDS
    FORWARD_CONNECTORS = FORWARD_CONNECTORS
    POST_DEPENDENT_WORDS = POST_DEPENDENT_WORDS
    VIETNAMESE_COMMON_COMPOUNDS = VIETNAMESE_COMMON_COMPOUNDS
    create_envelope = staticmethod(create_envelope)
    compute_energy_envelope = staticmethod(compute_energy_envelope)

    @staticmethod
    def load_audio_samples(audio_source: Any, target_sr: int = 16000) -> Optional[np.ndarray]:
        """Mảng float32 mono 16kHz [-1, 1] từ mảng NumPy có sẵn hoặc đường dẫn file (qua cache PCM của media_io)."""
        if audio_source is None:
            return None
        if isinstance(audio_source, np.ndarray):
            samples = audio_source.astype(np.float32, copy=False)
            return samples.mean(axis=1) if samples.ndim > 1 else samples
        if isinstance(audio_source, str):
            from src.audio import media_io
            return media_io.get_audio_samples_float32(audio_source)
        return None

    @staticmethod
    def attach_vad_probs(
        envelope: Optional[AcousticEnvelope],
        samples_f32: Optional[np.ndarray],
        download_if_missing: bool = False,
    ) -> Optional[AcousticEnvelope]:
        """Gắn đường xác suất giọng nói FireRedVAD (10ms/frame) lên envelope để tách nhịp thở xuyên nhạc nền."""
        if envelope is None or samples_f32 is None or len(samples_f32) == 0:
            return envelope
        if getattr(envelope, "vad_probs", None) is not None:
            return envelope
        try:
            from src.engines.firered_vad import FireRedVadEngine
            eng = FireRedVadEngine.instance()
            if not download_if_missing and not eng.is_downloaded():
                return envelope
            with eng._lock:
                eng._ensure_loaded()
                feat = eng.extract_fbank(samples_f32)
                probs = eng.predict_probs(feat)
            if probs is not None and len(probs) > 0:
                envelope.vad_probs = probs
                envelope.vad_hop_sec = 0.010
        except Exception as ex:
            from src.core.logger import logger
            logger.warning(f"[AcousticAligner] Bỏ qua VAD pacing (dùng RMS thuần): {ex}")
        return envelope

    @staticmethod
    def _vad_dip_info(t1: float, t2: float, envelope: AcousticEnvelope) -> Tuple[Optional[float], float]:
        """Trả về (xác suất VAD trung bình trong [t1, t2], thời lượng đoạn dưới 0.35), hoặc (None, 0.0)."""
        vad_probs = getattr(envelope, "vad_probs", None)
        if vad_probs is None or len(vad_probs) == 0:
            return None, 0.0
        vhop = float(getattr(envelope, "vad_hop_sec", 0.010) or 0.010)
        s = max(0, int(t1 / vhop))
        e = min(len(vad_probs), max(s + 1, int(t2 / vhop) + 1))
        if s >= len(vad_probs):
            return None, 0.0
        seg = vad_probs[s:e]
        return float(np.min(seg)), float(np.sum(seg < 0.35)) * vhop

    # ------------------------------------------------------------------
    # Thống kê nhịp nói
    # ------------------------------------------------------------------
    @staticmethod
    def gap_statistics(words: List[Word]) -> Tuple[float, float]:
        """(median, std) khoảng nghỉ giữa các từ: nhịp riêng của người nói, dùng cho z-score. std >= 40ms tránh chia ~0."""
        if len(words) <= 2:
            return 0.100, 0.050
        gaps = [max(0.0, words[j + 1].start - words[j].end) for j in range(len(words) - 1)]
        return float(np.median(gaps)), max(0.040, float(np.std(gaps)))

    @classmethod
    def compute_adaptive_speech_cadence(cls, words: List[Word], user_pause_sec: float = 0.0) -> float:
        """Ngưỡng khoảng nghỉ tự thích ứng = median + 1.15·std, kẹp trong [90ms, 400ms]."""
        fallback = user_pause_sec if user_pause_sec > 0 else 0.200
        if len(words) < 3:
            return fallback

        gaps = [max(0.0, words[i + 1].start - words[i].end) for i in range(len(words) - 1)]
        valid_gaps = [g for g in gaps if g <= 2.0]
        if not valid_gaps:
            return fallback

        bounded = max(0.090, min(0.400, float(np.median(valid_gaps)) + 1.15 * float(np.std(valid_gaps))))
        # Người dùng chủ động chỉnh khoảng lặng: ưu tiên độ nhạy họ muốn để bắt các câu chào ngắn
        if user_pause_sec > 0.0:
            return min(bounded, max(0.080, user_pause_sec * 1.2))
        return bounded

    # ------------------------------------------------------------------
    # Đo đạc trên envelope
    # ------------------------------------------------------------------
    @classmethod
    def snap_words_to_valleys(cls, words: List[Word], envelope: Optional[AcousticEnvelope],
                              search_window_sec: float = 0.150) -> List[Word]:
        """
        Co mốc đầu/cuối từ của Whisper về vùng thực sự có năng lượng (Whisper hay kéo dài mốc - attention drift),
        để lộ các micro-pause giữa từ cho bước dò điểm ngắt.
        """
        if not words or not _has_envelope(envelope):
            return words

        rms, hop_sec, noise_floor = envelope.rms, envelope.hop_sec, envelope.noise_floor
        snapped: List[Word] = []

        for w in words:
            s_idx = max(0, int(w.start / hop_sec))
            e_idx = min(len(rms) - 1, int(w.end / hop_sec))

            # Mốc Whisper hỏng (start >= end) hoặc từ quá ngắn: ép độ dài tối thiểu, không gọt
            if e_idx <= s_idx or w.end - w.start < MIN_WORD_DURATION:
                new_start, new_end = w.start, max(w.start + MIN_WORD_DURATION, w.end)
                if snapped and new_start < snapped[-1].end:
                    new_start = snapped[-1].end + 0.010
                    new_end = new_start + max(MIN_WORD_DURATION, w.end - w.start)
                snapped.append(Word(start=new_start, end=new_end, word=w.word))
                continue

            local_peak = float(np.max(rms[s_idx:e_idx + 1]))
            active_thresh = max(0.005, noise_floor + 0.15 * (local_peak - noise_floor))

            # Gọt đuôi: frame cuối còn năng lượng
            active = np.nonzero(rms[s_idx + 1:e_idx + 1] >= active_thresh)[0]
            actual_e_idx = min(e_idx, s_idx + 1 + int(active[-1]) + EDGE_PAD_FRAMES) if len(active) else e_idx
            # Gọt đầu: frame đầu có năng lượng
            active = np.nonzero(rms[s_idx:actual_e_idx] >= active_thresh)[0]
            actual_s_idx = max(s_idx, s_idx + int(active[0]) - EDGE_PAD_FRAMES) if len(active) else s_idx

            new_start, new_end = actual_s_idx * hop_sec, actual_e_idx * hop_sec
            if new_end - new_start < MIN_WORD_DURATION:
                new_end = new_start + MIN_WORD_DURATION
                # Không kéo vượt mốc cuối gốc (đè sang sóng của từ sau)
                if new_end > w.end and w.end - w.start >= MIN_WORD_DURATION:
                    new_end, new_start = w.end, w.end - MIN_WORD_DURATION

            if snapped and new_start < snapped[-1].end:
                new_start = snapped[-1].end + 0.010
                if new_end - new_start < MIN_WORD_DURATION:
                    new_end = new_start + MIN_WORD_DURATION

            snapped.append(Word(start=new_start, end=new_end, word=w.word))
        return snapped

    @classmethod
    def get_valley_depth_ratio(cls, end_sec: float, start_sec: float, envelope: Optional[AcousticEnvelope],
                               lookback_sec: float = 0.350) -> float:
        """
        Độ sụt năng lượng [0, 1] tại khoảng ngắt so với đỉnh của từ ngay trước: 1 - valley/peak.
        >= 0.70 nghĩa là âm lượng đã tụt 70%: thung lũng sâu.
        """
        if not _has_envelope(envelope):
            return 1.0
        hop_sec, rms = envelope.hop_sec, envelope.rms

        peak_s = max(0, int((end_sec - lookback_sec) / hop_sec))
        peak_e = max(peak_s + 1, int(end_sec / hop_sec) + 1)
        prev_peak = float(np.max(rms[peak_s:peak_e])) if peak_e > peak_s else envelope.noise_floor
        prev_peak = max(prev_peak, envelope.noise_floor * 1.5)

        if start_sec <= end_sec:
            val_energy = float(rms[min(len(rms) - 1, max(0, int(end_sec / hop_sec)))])
        else:
            v_s = max(0, int(end_sec / hop_sec))
            v_e = min(len(rms), int(start_sec / hop_sec) + 1)
            val_energy = float(np.min(rms[v_s:v_e])) if v_e > v_s else prev_peak

        return float(np.clip(1.0 - val_energy / max(1e-5, prev_peak), 0.0, 1.0))

    @classmethod
    def detect_acoustic_pause_indices(cls, words: List[Word], envelope: Optional[AcousticEnvelope],
                                      adaptive_pause_duration: float, energy_drop_ratio: float = 0.65) -> set[int]:
        """Chỉ số i mà giữa từ i và i+1 là điểm ngắt: đủ dài theo thời gian, hoặc ngắn nhưng năng lượng tụt rất sâu."""
        break_indices: set[int] = set()
        for i in range(len(words) - 1):
            gap = words[i + 1].start - words[i].end

            if gap >= adaptive_pause_duration:
                if envelope is None or cls.get_valley_depth_ratio(words[i].end, words[i + 1].start, envelope) >= energy_drop_ratio * 0.70:
                    break_indices.add(i)

            elif gap >= 0.100 and envelope is not None:
                drop = cls.get_valley_depth_ratio(words[i].end, words[i + 1].start, envelope)
                if drop < energy_drop_ratio:
                    continue
                hop = envelope.hop_sec
                s_idx = max(0, int(words[i].end / hop))
                e_idx = min(len(envelope.rms), int(words[i + 1].start / hop) + 1)
                if e_idx - s_idx < 3:
                    break_indices.add(i)
                    continue
                # Đáy phẳng (đạo hàm ~0, độ cong >= 0) phân biệt khoảng nghỉ thật với hơi thở/nhiễu thoáng qua
                d1 = np.gradient(envelope.rms[s_idx:e_idx])
                d2 = np.gradient(d1)
                flat = np.abs(d1) < (np.max(np.abs(d1)) * 0.15 + 1e-6)
                if np.any(flat & (d2 >= 0)) or drop >= energy_drop_ratio * 1.15:
                    break_indices.add(i)
        return break_indices

    @classmethod
    def get_valley_energy_ratio(cls, end_sec: float, start_sec: float, envelope: Optional[AcousticEnvelope]) -> float:
        """Năng lượng thấp nhất trong khoảng ngắt so với sàn nhiễu (1.0 nếu không đo được)."""
        if not _has_envelope(envelope) or start_sec <= end_sec:
            return 1.0
        idx_s = max(0, int(end_sec / envelope.hop_sec))
        idx_e = min(len(envelope.rms), int(start_sec / envelope.hop_sec) + 1)
        if idx_e <= idx_s:
            return 1.0
        return float(np.min(envelope.rms[idx_s:idx_e])) / max(1e-5, envelope.noise_floor)

    @staticmethod
    def _runs_below(values: np.ndarray, threshold: float) -> List[Tuple[int, int]]:
        """Các đoạn liên tiếp [start, end) có values <= threshold."""
        below = np.concatenate(([False], values <= threshold, [False]))
        edges = np.flatnonzero(below[1:] != below[:-1])
        return list(zip(edges[0::2].tolist(), edges[1::2].tolist()))

    # ------------------------------------------------------------------
    # Dựng khối con từ vết cắt
    # ------------------------------------------------------------------
    @classmethod
    def _find_word_tail_end(
        cls,
        w_curr: Word,
        limit_sec: float,
        envelope: Optional[AcousticEnvelope],
    ) -> float:
        """
        Dò mốc kết thúc tự nhiên của 1 từ MMS: trượt từ `w_curr.end` dọc theo sườn năng lượng RMS đi xuống
        cho tới khi chạm đáy lặng (hoặc VAD rớt < 0.35), nhưng tuyệt đối không vượt quá `limit_sec` (start từ sau).
        Khắc phục việc xung CTC của MMS đôi khi kết thúc ở đỉnh nguyên âm sớm hơn đuôi âm thật 40-120ms.
        """
        base_end = float(w_curr.end)
        cap = min(float(limit_sec), base_end + MMS_TAIL_MAX_SEC)
        if not _has_envelope(envelope) or cap <= base_end:
            return min(float(limit_sec), base_end)

        hop = envelope.hop_sec
        rms, noise = _voice_channel(envelope)
        if cap - base_end < hop:
            return cap

        s_idx = max(0, int(round(base_end / hop)))
        e_idx = min(len(rms), int(round(cap / hop)) + 1)
        if s_idx >= len(rms) or e_idx <= s_idx + 1:
            return min(cap, base_end)

        p_s = max(0, int(float(w_curr.start) / hop))
        p_e = min(len(rms), max(p_s + 1, min(e_idx, s_idx + int(0.04 / hop) + 1)))
        peak = max(float(np.max(rms[p_s:p_e])), noise * 1.5)
        floor_thresh = noise + 0.28 * (peak - noise)

        vad_probs = getattr(envelope, "vad_probs", None)
        vhop = float(getattr(envelope, "vad_hop_sec", 0.010) or 0.010)
        has_vad = vad_probs is not None and len(vad_probs) > 0 and vhop > 0

        min_rms = float(rms[s_idx])
        min_idx = s_idx
        for idx in range(s_idx, e_idx):
            val = float(rms[idx])
            if val < min_rms:
                min_rms = val
                min_idx = idx
            if val <= floor_thresh:
                return max(base_end, min(cap, idx * hop))
            if has_vad:
                vi = int((idx * hop) / vhop)
                if 0 <= vi < len(vad_probs) and float(vad_probs[vi]) < 0.35:
                    return max(base_end, min(cap, idx * hop))
            # Năng lượng đã tụt xuống rõ rồi bật tăng lại -> âm tiết của từ kế tiếp bắt đầu
            if idx > s_idx + 1 and min_rms <= peak * 0.65 and val > (min_rms * 1.35 + noise * 0.5):
                return max(base_end, min(cap, min_idx * hop))

        # Có nhạc nền dày hoặc nói liền không chạm đáy: chỉ nới nhẹ 40ms release để không cụt đuôi
        return min(cap, base_end + 0.040)

    @classmethod
    def _refine_fricative_onset(
        cls,
        w_first: Word,
        floor_limit_sec: float,
        envelope: Optional[AcousticEnvelope],
    ) -> float:
        """
        Tinh chỉnh mốc bắt đầu cho từ mở đầu bằng phụ âm xát vô thanh (s, x, th, kh, ph, ch, tr, f, sh, h):
        xung CTC đôi khi nổ chậm 20-35ms ở nguyên âm sau; kiểm tra năng lượng dải cao (2000-6500Hz) liền trước
        `w_first.start` (lùi tối đa 40ms, không bao giờ đè qua `floor_limit_sec`) để bắt trọn hơi bật đầu.
        """
        base_start = float(w_first.start)
        if not _has_envelope(envelope):
            return max(float(floor_limit_sec), base_start)
        hi_rms = getattr(envelope, "high_rms", None)
        if hi_rms is None or len(hi_rms) == 0:
            return max(float(floor_limit_sec), base_start)

        clean = _clean_token(w_first.word)
        if not clean or not clean.startswith(_VOICELESS_FRICATIVE_PREFIXES):
            return max(float(floor_limit_sec), base_start)

        hop = envelope.hop_sec
        low_cap = max(float(floor_limit_sec), base_start - MMS_FRICATIVE_LEAD_MAX_SEC)
        if base_start - low_cap < hop:
            return max(float(floor_limit_sec), base_start)

        hi_noise = float(getattr(envelope, "high_noise_floor", 0.002))
        hi_thresh = max(hi_noise * 2.4, 0.008)

        idx0 = min(len(hi_rms) - 1, max(0, int(round(base_start / hop))))
        idx_min = max(0, int(round(low_cap / hop)))
        best_idx = idx0
        for idx in range(idx0 - 1, idx_min - 1, -1):
            if float(hi_rms[idx]) >= hi_thresh:
                best_idx = idx
            else:
                break
        if best_idx < idx0:
            return max(low_cap, best_idx * hop)
        return max(float(floor_limit_sec), base_start)

    @classmethod
    def _slice_block(cls, start_sec: float, end_sec: float, tokens: List[str], words: Optional[List[Word]],
                     cut_indices: List[int], cut_times: List[float], joiner: str = " ",
                     words_source: str = "", envelope: Optional[AcousticEnvelope] = None,
                     mms_tail_follow: bool = True) -> List[SubtitleBlock]:
        """
        Cắt khối tại cut_indices (token cuối của mỗi khúc).
        Khi có `words` khớp 1-1:
        - Start luôn neo đúng mốc `words[lo].start` (không kéo lùi vào khoảng lặng).
        - Nếu `words_source == 'mms'`, `mms_tail_follow=True` và có envelope: End trượt theo sườn RMS đi xuống
          tới đáy lặng (chặn `<= words[hi].start`) để ôm trọn đuôi âm tiết tự nhiên.
        """
        bounds_idx = [-1] + cut_indices + [len(tokens) - 1]
        bounds_t = [start_sec] + cut_times + [end_sec]
        has_words = bool(words) and len(words) == len(tokens)
        use_mms_tail = has_words and words_source == "mms" and mms_tail_follow and _has_envelope(envelope)
        result: List[SubtitleBlock] = []
        for k in range(len(bounds_idx) - 1):
            lo, hi = bounds_idx[k] + 1, bounds_idx[k + 1] + 1
            sub_text = joiner.join(tokens[lo:hi]).strip()
            if not sub_text:
                continue
            if has_words:
                sub_words = words[lo:hi]
                prev_limit = max(start_sec, result[-1].end_ms / 1000.0) if result else start_sec
                if use_mms_tail:
                    s_t = cls._refine_fricative_onset(sub_words[0], prev_limit, envelope)
                else:
                    s_t = max(prev_limit, float(sub_words[0].start))
                if use_mms_tail:
                    next_limit = min(end_sec, float(words[hi].start)) if hi < len(words) else end_sec
                    if next_limit < float(sub_words[-1].end):
                        next_limit = min(end_sec, max(float(sub_words[-1].end), s_t + MIN_SUB_BLOCK_SEC))
                    e_t = min(end_sec, cls._find_word_tail_end(sub_words[-1], next_limit, envelope))
                else:
                    e_t = min(end_sec, float(sub_words[-1].end))
                if hi < len(words):
                    next_s = float(words[hi].start)
                    if next_s > s_t + MIN_SUB_BLOCK_SEC:
                        e_t = min(e_t, next_s)
            else:
                s_t, e_t = bounds_t[k], bounds_t[k + 1]
            if e_t <= s_t:
                e_t = s_t + MIN_SUB_BLOCK_SEC
            result.append(SubtitleBlock.from_seconds(
                s_t, e_t, sub_text, words=words[lo:hi] if words else None,
                words_source=words_source if words else "",
            ))
        return result

    @staticmethod
    def _heal_orphans(blocks: List[SubtitleBlock], min_words: int, joiner: str = " ") -> List[SubtitleBlock]:
        """Gộp khúc ít hơn min_words từ vào khúc trước (chống phân mảnh sau khi cắt)."""
        healed: List[SubtitleBlock] = []
        for rb in blocks:
            if healed and (len(block_tokens(rb.text)[0]) < min_words
                           or len(block_tokens(healed[-1].text)[0]) < min_words):
                prev = healed[-1]
                merged_words = prev.words + rb.words if (prev.words and rb.words) else None
                w_src = prev.words_source if (merged_words and prev.words_source == rb.words_source) else ""
                healed[-1] = SubtitleBlock.from_seconds(prev.start_ms / 1000.0, rb.end_ms / 1000.0,
                                                        prev.text + joiner + rb.text, words=merged_words,
                                                        words_source=w_src)
            else:
                healed.append(rb)
        return healed

    @classmethod
    def _finalize_split(cls, block: SubtitleBlock, tokens: List[str], words: Optional[List[Word]],
                        cut_indices: List[int], cut_times: List[float], min_words: int,
                        joiner: str = " ", envelope: Optional[AcousticEnvelope] = None,
                        mms_tail_follow: bool = True) -> List[SubtitleBlock]:
        if not cut_indices:
            return [block]
        pieces = cls._slice_block(block.start_ms / 1000.0, block.end_ms / 1000.0, tokens, words,
                                  cut_indices, cut_times, joiner,
                                  words_source=getattr(block, "words_source", ""),
                                  envelope=envelope,
                                  mms_tail_follow=mms_tail_follow)
        if len(pieces) > 1:
            pieces = cls._heal_orphans(pieces, min_words, joiner)
        return pieces if len(pieces) > 1 else [block]

    @staticmethod
    def words_matching_tokens(block: SubtitleBlock) -> Optional[List[Word]]:
        """Chỉ dùng word timestamps khi khớp 1-1 với token text (text đã sửa tay thì không còn khớp)."""
        if not block.words:
            return None
        return block.words if len(block_tokens(block.text, block.words)[0]) == len(block.words) else None

    # ------------------------------------------------------------------
    # Nhịp thở thông minh (đáy chữ U + ranh giới từ vựng)
    # ------------------------------------------------------------------
    @classmethod
    def _measure_boundary(cls, w_curr: Word, w_next: Word, envelope: AcousticEnvelope,
                          min_dwell_sec: float, drop_ratio_thresh: float) -> Tuple[float, float, bool, float]:
        """
        Đo đáy năng lượng quanh ranh giới 2 từ. Trả về (độ dài đáy, độ sụt, là_đáy_chữ_U, thời điểm tâm đáy).

        Cửa sổ tìm: từ giữa từ trước tới giữa từ sau (tối đa BOUNDARY_SEARCH_SEC mỗi phía) để không lấn vào lõi
        âm tiết. Độ dài đáy = đoạn liền mạch quanh điểm thấp nhất nằm dưới ngưỡng sàn. Đáy "U" (nghỉ thật) phải dài
        >= min_dwell_sec; đáy ngắn chỉ là ranh giới âm vị giữa 2 chữ, có ở gần như mọi cặp chữ.
        """
        hop, rms, noise = envelope.hop_sec, envelope.rms, envelope.noise_floor
        word_gap = max(0.0, float(w_next.start) - float(w_curr.end))
        has_word_gap = word_gap >= 0.040
        search_pad = ALIGNED_BOUNDARY_PAD_SEC if has_word_gap else BOUNDARY_SEARCH_SEC
        lo = max((w_curr.start + w_curr.end) / 2.0, w_curr.end - search_pad)
        hi = min((w_next.start + w_next.end) / 2.0, w_next.start + search_pad)
        s_idx = max(0, int(lo / hop))
        e_idx = min(len(rms), max(s_idx + 1, int(hi / hop) + 1))

        def _finalize(dwell: float, drop: float, is_u: bool, cut_t: float) -> Tuple[float, float, bool, float]:
            if has_word_gap:
                dwell = max(dwell, word_gap)
                if word_gap >= min_dwell_sec and not is_u:
                    is_u = True
                    drop = max(drop, drop_ratio_thresh)
                if cut_t < w_curr.end or cut_t > w_next.start:
                    cut_t = (w_curr.end + w_next.start) / 2.0
            return dwell, drop, is_u, cut_t

        if s_idx >= len(rms):
            return _finalize(0.0, 0.0, False, (w_curr.end + w_next.start) / 2.0)

        win = rms[s_idx:e_idx]
        k = int(np.argmin(win))
        dip_idx = s_idx + k
        p_s = max(0, dip_idx - int(0.25 / hop))
        peak_energy = max(float(np.max(rms[p_s:dip_idx + 1])), noise * 1.5)
        drop_ratio = 1.0 - float(win[k]) / max(1e-5, peak_energy)

        floor_thresh = noise + 0.35 * (peak_energy - noise)
        if win[k] > floor_thresh:
            # Có nhạc nền khiến RMS không tụt sát sàn: kiểm tra xác suất giọng nói FireRedVAD
            vad_min, vad_dwell = cls._vad_dip_info(lo, hi, envelope)
            if vad_min is not None and vad_min < 0.35 and vad_dwell >= min_dwell_sec:
                return _finalize(vad_dwell, max(drop_ratio, drop_ratio_thresh), True, (lo + hi) / 2.0)
            return _finalize(0.0, drop_ratio, False, (s_idx + k) * hop)
        l, r = k, k
        levels = win.tolist()  # đọc từng phần tử của mảng NumPy trong vòng lặp chậm hơn list nhiều lần
        while l > 0 and levels[l - 1] <= floor_thresh:
            l -= 1
        while r < len(levels) - 1 and levels[r + 1] <= floor_thresh:
            r += 1
        dwell_sec = (r - l + 1) * hop
        # Chỉ xét độ dài đáy, không bù bằng "hình chữ U" theo đạo hàm: bù kiểu đó làm đáy 70ms vẫn qua ngưỡng 120ms,
        # ngưỡng người dùng chọn mất tác dụng (đo thực tế: 40/80/120ms cho kết quả y hệt)
        is_u_shaped = drop_ratio >= drop_ratio_thresh and dwell_sec >= min_dwell_sec
        if not is_u_shaped:
            vad_min, vad_dwell = cls._vad_dip_info(lo, hi, envelope)
            if vad_min is not None and vad_min < 0.35 and vad_dwell >= min_dwell_sec:
                return _finalize(max(dwell_sec, vad_dwell), max(drop_ratio, drop_ratio_thresh), True, (lo + hi) / 2.0)
        return _finalize(dwell_sec, drop_ratio, is_u_shaped, (s_idx + (l + r) / 2.0) * hop)

    @classmethod
    def _smart_split_score(cls, words: List[Word], i: int, measure: Tuple[float, float, bool, float],
                           gap_median: float, gap_std: float, chunk_start: float, word_count: int,
                           protect_connectors: bool) -> Tuple[float, bool, float]:
        """
        Điểm quyết định cắt giữa từ i và i+1 (cắt khi >= 60). Trả về (điểm, là_kết_câu, độ dài đáy).
        measure lấy từ _measure_boundary: khe được tính bằng độ dài đáy lặng thật thay vì khe giữa 2 mốc Whisper.
        """
        w_curr, w_next = words[i], words[i + 1]
        gap, drop_ratio, is_u_shaped, _ = measure
        curr_clean, next_clean = _clean_token(w_curr.word.strip()), _clean_token(w_next.word.strip())
        is_sent_end = _is_sentence_end_token(w_curr.word)
        is_clause = _is_clause_token(w_curr.word)

        W = SMART_PACING_WEIGHTS
        score = 0.0
        # 1. Âm học: độ dài lặng tuyệt đối + mức bất thường so với nhịp của người nói (z-score) + hình thái đáy
        if gap >= W["gap_long"]:
            score += W["gap_long_pts"]
        elif gap >= W["gap_mid"]:
            score += W["gap_mid_pts"]
        z_score = (gap - gap_median) / gap_std
        if z_score > 0.5:
            score += z_score * W["z_mult"]
        if is_u_shaped:
            score += W["u_pts"]
        if drop_ratio >= 0.70:
            score += W["drop_hi_pts"]
        elif drop_ratio >= 0.50:
            score += W["drop_mid_pts"]

        # 2. Ngôn ngữ: dấu câu
        if is_sent_end:
            score += W["sent_end_pts"]
        elif is_clause:
            score += W["clause_pts"]

        # 3. Liên kết cú pháp: không cắt sau từ nối, giữa từ ghép, trước từ tình thái (trừ khi có dấu câu ngắt vế/câu)
        if protect_connectors and not is_sent_end and not is_clause:
            if curr_clean in FORWARD_CONNECTORS:
                score += W["connector_pts"]
            if curr_clean in NO_BREAK_WORDS:
                score += W["no_break_pts"]
            if f"{curr_clean} {next_clean}" in VIETNAMESE_COMMON_COMPOUNDS:
                score += W["compound_pts"]
            if next_clean in POST_DEPENDENT_WORDS:
                score += W["post_dep_pts"]

        # 4. Áp lực độ dài phi tuyến: khối càng dài càng dễ bị cắt; khối quá ngắn thì giữ lại
        chunk_dur = w_curr.end - chunk_start
        if chunk_dur > W["len_dur_start"]:
            score += ((chunk_dur - W["len_dur_start"]) ** 2.0) * W["len_dur_k"]
        if word_count > W["len_words_start"]:
            score += (word_count - W["len_words_start"]) * W["len_words_k"]
        if chunk_dur < W["short_dur"] and word_count < W["short_words"] and not is_sent_end and not (is_clause and word_count >= 3):
            score += W["short_pts"]
        return score, is_sent_end, gap

    @classmethod
    def _dp_span_cuts(
        cls,
        words: List[Word],
        measures: List[Tuple[float, float, bool, float]],
        span_s: int,
        span_e: int,
        gap_median: float,
        gap_std: float,
        protect_connectors: bool,
        max_words: int = 0,
    ) -> List[int]:
        """Quy hoạch động toàn cục (Global DP) trên 1 câu [span_s..span_e) để chọn điểm ngắt tối ưu nhất."""
        m = span_e - span_s
        if m <= 2:
            return []

        soft_cap = max_words if max_words > 0 else 14
        max_w = max(max_words + 1, 24) if max_words > 0 else min(m, 30)
        span_ends_with_sent = _is_sentence_end_token(words[span_e - 1].word)
        inf = float("inf")
        dp = [inf] * (m + 1)
        parent = [-1] * (m + 1)
        dp[0] = 0.0

        for b in range(1, m + 1):
            a_min = max(0, b - max_w)
            g_b = span_s + b
            end_i = g_b - 1
            is_internal = (b < m)
            rem = m - b

            # Chi phí ranh giới phải (chỉ tính khi b < m, tức là điểm cắt nội bộ)
            edge_cost = 0.0
            is_clause = False
            is_bound = _uni_is_boundary(words[end_i].word)
            gap, drop_ratio, is_u_shaped, _ = measures[end_i] if is_internal else (0.0, 0.0, False, 0.0)

            if is_internal:
                edge_cost += 65.0
                is_clause = _is_clause_token(words[end_i].word)

                # Âm học
                if gap >= 0.400:
                    edge_cost -= 55.0
                elif gap >= 0.200:
                    edge_cost -= 25.0
                z = (gap - gap_median) / gap_std
                if z > 0.5:
                    edge_cost -= min(45.0, z * 14.0)
                if is_u_shaped:
                    edge_cost -= 35.0
                if drop_ratio >= 0.70:
                    edge_cost -= 20.0
                elif drop_ratio >= 0.50:
                    edge_cost -= 10.0
                if gap < 0.030 and not is_u_shaped and not is_clause:
                    edge_cost += 30.0

                # Ngăn lệch ±1 từ quanh dấu câu
                if not is_bound:
                    if end_i + 1 < span_e and _uni_is_boundary(words[end_i + 1].word):
                        edge_cost += 5000.0
                    if end_i > span_s and _uni_is_boundary(words[end_i - 1].word):
                        edge_cost += 5000.0

                # Liên kết cú pháp (tie-breaker khi không phải dấu câu)
                if protect_connectors and not is_clause:
                    curr_clean = _clean_token(words[end_i].word)
                    next_clean = _clean_token(words[end_i + 1].word)
                    if curr_clean in FORWARD_CONNECTORS:
                        edge_cost += 120.0
                    if curr_clean in NO_BREAK_WORDS:
                        edge_cost += 40.0
                    if f"{curr_clean} {next_clean}" in VIETNAMESE_COMMON_COMPOUNDS:
                        edge_cost += 45.0
                    if next_clean in POST_DEPENDENT_WORDS:
                        edge_cost += 35.0

            for a in range(b - 1, a_min - 1, -1):
                if dp[a] == inf:
                    continue
                L = b - a
                g_a = span_s + a

                if max_words > 0:
                    if L > max_words + 1 or (L == max_words + 1 and not is_bound):
                        continue

                # Ngăn cắt ngay sau dấu câu của từ trước khi b < m (1 từ đầu vế B bị cắt rời)
                if is_internal and not is_bound and end_i > g_a and _uni_is_boundary(words[end_i - 1].word):
                    # Đã cộng +5000 ở edge_cost trừ khi L==1 ở đây
                    pass

                dur = words[end_i].end - words[g_a].start
                chunk_cost = edge_cost

                # Áp lực độ dài mềm
                if L > soft_cap:
                    chunk_cost += 18.0 * ((L - soft_cap) ** 1.5)
                if dur > 3.2:
                    chunk_cost += 15.0 * ((dur - 3.2) ** 2)

                # Bảo vệ khối quá ngắn
                if L == 1 and m > 1:
                    prev_bound = (a == 0) or _uni_is_boundary(words[g_a - 1].word)
                    if not (is_bound and prev_bound):
                        chunk_cost += 300.0
                elif L == 2 and m > 2 and not is_bound and (not is_internal or gap < 0.250):
                    chunk_cost += 45.0

                # Thưởng cắt tại dấu phẩy khi vế hợp lý (không chém liệt kê nhanh 1-2 từ)
                if is_internal and is_clause:
                    if (L >= 3 and (rem >= 2 or span_ends_with_sent)) or (dur >= 1.0 and rem >= 2) or (gap >= 0.080 and L >= 2):
                        chunk_cost -= 80.0
                    else:
                        chunk_cost -= 15.0

                cand = dp[a] + chunk_cost
                if cand < dp[b]:
                    dp[b] = cand
                    parent[b] = a

        cuts_global: List[int] = []
        curr = m
        while curr > 0:
            prev = parent[curr]
            if prev < 0:
                break
            if prev > 0:
                cuts_global.append(span_s + prev - 1)
            curr = prev
        cuts_global.reverse()
        return cuts_global

    @classmethod
    def _smart_cuts_with_words(cls, words: List[Word], envelope: AcousticEnvelope, min_dwell_sec: float,
                               drop_ratio_thresh: float, protect_connectors: bool,
                               min_words_per_slice: int, max_words: int = 0) -> Tuple[List[int], List[float]]:
        if len(words) < 2:
            return [], []
        measures = [cls._measure_boundary(words[i], words[i + 1], envelope, min_dwell_sec, drop_ratio_thresh)
                    for i in range(len(words) - 1)]
        dwells = [m[0] for m in measures]
        gap_median = float(np.median(dwells)) if len(dwells) > 2 else 0.100
        gap_std = max(0.040, float(np.std(dwells))) if len(dwells) > 2 else 0.050

        # Tách thành từng câu/khoảng độc lập tại dấu kết câu hoặc khoảng lặng >= MERGE_GAP_SEC
        n = len(words)
        hard_cuts: List[int] = [
            i for i in range(n - 1)
            if _is_sentence_end_token(words[i].word) or measures[i][0] >= MERGE_GAP_SEC
        ]
        bounds = [-1] + hard_cuts + [n - 1]
        all_cut_indices: List[int] = []
        for k in range(len(bounds) - 1):
            s_idx = bounds[k] + 1
            e_idx = bounds[k + 1] + 1
            if e_idx > s_idx:
                all_cut_indices.extend(
                    cls._dp_span_cuts(
                        words, measures, s_idx, e_idx,
                        gap_median, gap_std, protect_connectors, max_words=max_words,
                    )
                )
            if k < len(hard_cuts):
                all_cut_indices.append(hard_cuts[k])

        cut_indices: List[int] = []
        cut_times: List[float] = []
        for i in sorted(set(all_cut_indices)):
            c_time = round(max(words[i].start + 0.02, min(words[i + 1].end - 0.02, measures[i][3])), 3)
            if not cut_times or c_time - cut_times[-1] >= 0.200 or _is_sentence_end_token(words[i].word):
                cut_indices.append(i)
                cut_times.append(c_time)

        cut_indices, cut_times = cls._snap_cuts_to_punctuation(words, cut_indices, cut_times, measures)
        return cls._resolve_orphan_cuts(words, cut_indices, cut_times, measures)

    @staticmethod
    def _snap_cuts_to_punctuation(words: List[Word], cut_indices: List[int], cut_times: List[float],
                                  measures: List[Tuple[float, float, bool, float]]) -> Tuple[List[int], List[float]]:
        """Hút hai chiều (±1 từ) vết cắt về đúng sau dấu câu (, . ? !): không để chữ cuối A nhảy sang B và ngược lại."""
        if not cut_indices:
            return cut_indices, cut_times

        def ends_unit(idx: int) -> bool:
            return _is_sentence_end_token(words[idx].word) or _is_clause_token(words[idx].word)

        out_indices: List[int] = []
        out_times: List[float] = []
        last_idx = len(words) - 1
        for c_idx, c_time in zip(cut_indices, cut_times):
            if ends_unit(c_idx):
                new_idx, new_time = c_idx, c_time
            elif c_idx + 1 <= last_idx and ends_unit(c_idx + 1):
                if c_idx + 1 >= last_idx:
                    continue
                new_idx = c_idx + 1
                new_time = round(max(words[new_idx].start + 0.02, min(words[new_idx + 1].end - 0.02, measures[new_idx][3])), 3)
            elif c_idx - 1 >= 0 and ends_unit(c_idx - 1):
                new_idx = c_idx - 1
                new_time = round(max(words[new_idx].start + 0.02, min(words[new_idx + 1].end - 0.02, measures[new_idx][3])), 3)
            else:
                new_idx, new_time = c_idx, c_time

            if not out_indices or new_idx > out_indices[-1]:
                out_indices.append(new_idx)
                out_times.append(new_time)
        return out_indices, out_times

    @staticmethod
    def _resolve_orphan_cuts(words: List[Word], cut_indices: List[int], cut_times: List[float],
                             measures: List[Tuple[float, float, bool, float]]) -> Tuple[List[int], List[float]]:
        """
        Bỏ bớt 1 trong 2 vết cắt kẹp 1 chữ đứng riêng (chữ mồ côi), trừ khi chữ đó là 1 câu trọn vẹn.

        Vì sao: quyết định cắt chạy tham lam từ trái sang phải. Người nói ngập ngừng giữa cụm từ ("chỉnh ... sửa",
        "soft ... skin", "rất là ... ảo") tạo đáy lặng >= strong_dwell nên được cắt dù chỉ còn 1 chữ, rồi ranh giới
        thật ngay sau lại cắt tiếp -> "sửa" đứng một mình (IMG_3733, 2026-11-29).
        Chữ được đứng riêng khi nó kết câu/vế VÀ chữ trước cũng đã kết (vd "Five?" / "Why?" / "Explain.").
        Còn lại: chữ mang dấu câu thì về câu trước (dấu đóng vế câu nó thuộc về); không dấu thì về phía khoảng
        lặng ngắn hơn, vì khoảng lặng dài hơn mới là ranh giới thật.
        """
        if not cut_indices:
            return cut_indices, cut_times

        def ends_unit(idx: int) -> bool:
            return _is_sentence_end_token(words[idx].word) or _is_clause_token(words[idx].word)

        cuts = list(zip(cut_indices, cut_times))
        changed = True
        while changed:
            changed = False
            bounds = [-1] + [c for c, _ in cuts] + [len(words) - 1]
            for k in range(len(bounds) - 1):
                lo, hi = bounds[k] + 1, bounds[k + 1]
                if hi != lo:
                    continue  # khúc không phải 1 chữ
                w_idx = lo
                if ends_unit(w_idx) and (w_idx == 0 or ends_unit(w_idx - 1)):
                    continue  # câu 1 chữ trọn vẹn
                left_cut = k - 1 if k >= 1 else None          # vết cắt trước chữ (vị trí trong cuts)
                right_cut = k if k < len(cuts) else None       # vết cắt sau chữ
                if left_cut is None and right_cut is None:
                    continue
                if left_cut is None:
                    drop = right_cut
                elif right_cut is None:
                    drop = left_cut
                elif ends_unit(w_idx):
                    drop = left_cut
                elif w_idx > 0 and ends_unit(w_idx - 1):
                    drop = right_cut
                else:
                    dwell_before = measures[w_idx - 1][0]
                    dwell_after = measures[w_idx][0]
                    drop = left_cut if dwell_before <= dwell_after else right_cut
                cuts.pop(drop)
                changed = True
                break
        return [c for c, _ in cuts], [t for _, t in cuts]

    @classmethod
    def _smart_cuts_without_words(cls, tokens: List[str], envelope: AcousticEnvelope, start_sec: float,
                                  end_sec: float, min_dwell_sec: float,
                                  protect_connectors: bool) -> Tuple[List[int], List[float]]:
        """
        Không có word timestamps: neo vết cắt tại các thung lũng sâu, rồi chia token cho từng "đảo" âm thanh
        theo trọng số (thời lượng x số đỉnh phát âm) bằng phương pháp phần dư lớn nhất.
        """
        hop = envelope.hop_sec
        idx_s = max(0, int(start_sec / hop))
        idx_e = min(len(envelope.rms), int(end_sec / hop) + 1)
        sub_rms = envelope.rms[idx_s:idx_e]
        num_tokens = len(tokens)
        if len(sub_rms) < 15:
            return [], []

        win = max(15, int(0.180 / hop))
        smoothed = np.convolve(sub_rms, np.ones(win) / win, mode='same')
        baseline = float(envelope.noise_floor)
        major_floor_thresh = baseline + max(0.015, (float(np.max(smoothed)) - baseline) * 0.22)

        # 1. Thung lũng dứt câu: rơi sát sàn, đủ lâu, không sát mép đầu (< 0.35s) / cuối (< 0.30s)
        valley_cuts = []
        for v_s, v_e in cls._runs_below(smoothed, major_floor_thresh):
            if v_e >= len(smoothed):
                continue  # Thung lũng chạm mép phải chưa "đóng" lại: bỏ, giống logic quét tuần tự cũ
            if (v_e - v_s) * hop < min_dwell_sec:
                continue
            t_min = (idx_s + v_s + int(np.argmin(sub_rms[v_s:v_e]))) * hop
            if start_sec + 0.350 <= t_min <= end_sec - 0.300:
                t_v_s, t_v_e = (idx_s + v_s) * hop, (idx_s + v_e) * hop
                valley_cuts.append(round((t_v_s + t_v_e) / 2.0 if t_v_e - t_v_s >= 0.200 else t_min, 3))

        # Bổ sung thung lũng từ FireRedVAD nếu có (bắt nhịp thở ngay cả khi có nhạc nền dày)
        vad_probs = getattr(envelope, "vad_probs", None)
        if vad_probs is not None and len(vad_probs) > 0:
            vhop = float(getattr(envelope, "vad_hop_sec", 0.010) or 0.010)
            vs = max(0, int(start_sec / vhop))
            ve = min(len(vad_probs), int(end_sec / vhop) + 1)
            sub_vad = vad_probs[vs:ve]
            for v_s, v_e in cls._runs_below(sub_vad, 0.35):
                if v_e >= len(sub_vad) or (v_e - v_s) * vhop < min_dwell_sec:
                    continue
                t_mid = (vs + (v_s + v_e) / 2.0) * vhop
                if start_sec + 0.350 <= t_mid <= end_sec - 0.300:
                    valley_cuts.append(round(t_mid, 3))
            valley_cuts.sort()

        # Hai vết cắt cách nhau >= 0.6s (chuẩn thị giác)
        pruned_cuts: List[float] = []
        for c in valley_cuts:
            if not pruned_cuts or c - pruned_cuts[-1] >= 0.600:
                pruned_cuts.append(c)
        if not pruned_cuts:
            return [], []

        # 2. Trọng số từng đảo = thời lượng x (1 + 0.4 x số đỉnh trên envelope đã làm mịn)
        island_bounds = [start_sec] + pruned_cuts + [end_sec]
        p_thresh = baseline * 1.30
        weights = []
        for b_s, b_e in zip(island_bounds[:-1], island_bounds[1:]):
            s_k = max(0, int((b_s - start_sec) / hop))
            e_k = min(len(smoothed), int((b_e - start_sec) / hop) + 1)
            isl = smoothed[s_k:e_k]
            count_p = 1
            if len(isl) >= 3:
                count_p = max(1, int(np.sum((isl[1:-1] > isl[:-2]) & (isl[1:-1] >= isl[2:]) & (isl[1:-1] > p_thresh))))
            weights.append((b_e - b_s) * (1.0 + 0.40 * count_p))

        # 3. Phân bổ token theo trọng số (largest remainder)
        total_w = sum(weights)
        raw_alloc = [w / total_w * num_tokens for w in weights]
        alloc = [max(1, int(np.floor(x))) for x in raw_alloc]
        diff = num_tokens - sum(alloc)
        if diff > 0:
            for o_i in np.argsort([x - np.floor(x) for x in raw_alloc])[::-1][:diff]:
                alloc[o_i] += 1
        elif diff < 0:
            for _ in range(-diff):
                m_i = int(np.argmax(alloc))
                if alloc[m_i] > 1:
                    alloc[m_i] -= 1

        # 4. Dời vết cắt khỏi từ nối / giữa từ ghép
        cut_indices, cut_times = [], []
        accum = 0
        for w_cnt, cut_t in zip(alloc[:-1], pruned_cuts):
            accum += w_cnt
            f_idx = accum - 1
            if protect_connectors and 0 <= f_idx < num_tokens - 1:
                t_curr, t_next = _clean_token(tokens[f_idx]), _clean_token(tokens[f_idx + 1])
                if (t_curr in FORWARD_CONNECTORS or t_curr in NO_BREAK_WORDS
                        or f"{t_curr} {t_next}" in VIETNAMESE_COMMON_COMPOUNDS) and f_idx + 1 < num_tokens - 1:
                    f_idx += 1
            if 0 <= f_idx < num_tokens - 1:
                curr_ends = _is_sentence_end_token(tokens[f_idx]) or _is_clause_token(tokens[f_idx])
                next_ends = _is_sentence_end_token(tokens[f_idx + 1]) or _is_clause_token(tokens[f_idx + 1])
                if next_ends and not curr_ends and f_idx + 1 < num_tokens - 1:
                    f_idx += 1
                elif not curr_ends and f_idx > 0:
                    prev_ends = _is_sentence_end_token(tokens[f_idx - 1]) or _is_clause_token(tokens[f_idx - 1])
                    if prev_ends and (not cut_indices or f_idx - 1 > cut_indices[-1]):
                        f_idx -= 1
            # Nhiều đảo hơn số token: vết cắt phải trước token cuối, nếu không khúc sau rỗng và mất 1 đoạn thời gian
            if f_idx >= num_tokens - 1:
                break
            if not cut_indices or f_idx > cut_indices[-1]:
                cut_indices.append(f_idx)
                cut_times.append(cut_t)
        return cut_indices, cut_times

    @classmethod
    def _measure_mms_boundary(
        cls,
        w_curr: Word,
        w_next: Word,
        envelope: AcousticEnvelope,
        min_dwell_sec: float,
        drop_ratio_thresh: float,
    ) -> Tuple[float, float, bool, float, float]:
        """
        Đo khoảng lặng thật giữa 2 từ MMS-300M:
        1. Trượt từ `w_curr.end` dọc sườn năng lượng đi xuống để tìm `tail_end` (hết đuôi nguyên âm của từ trước).
        2. `true_silence = max(0, w_next.start - tail_end)` (kết hợp đáy RMS + FireRedVAD xuyên nhạc nền).
        Trả về `(eff_silence, drop_ratio, is_valley, tail_end, cut_time)`.
        """
        next_start = float(w_next.start)
        tail_end = cls._find_word_tail_end(w_curr, next_start, envelope)
        raw_gap = max(0.0, next_start - float(w_curr.end))
        true_silence = max(0.0, next_start - tail_end)

        hop = envelope.hop_sec
        rms, noise = _voice_channel(envelope)
        lo = max((float(w_curr.start) + float(w_curr.end)) * 0.5, float(w_curr.end) - 0.020)
        hi = min((next_start + float(w_next.end)) * 0.5, next_start + 0.020)
        s_idx = max(0, int(lo / hop))
        e_idx = min(len(rms), max(s_idx + 1, int(hi / hop) + 1))

        drop_ratio = 0.0
        rms_dwell = 0.0
        if s_idx < len(rms) and e_idx > s_idx:
            win = rms[s_idx:e_idx]
            k = int(np.argmin(win))
            dip_idx = s_idx + k
            p_s = max(0, dip_idx - int(0.25 / hop))
            peak_energy = max(float(np.max(rms[p_s:dip_idx + 1])), noise * 1.5)
            drop_ratio = 1.0 - float(win[k]) / max(1e-5, peak_energy)
            floor_thresh = noise + 0.35 * (peak_energy - noise)
            if float(win[k]) <= floor_thresh:
                l_i, r_i = k, k
                while l_i > 0 and float(win[l_i - 1]) <= floor_thresh:
                    l_i -= 1
                while r_i < len(win) - 1 and float(win[r_i + 1]) <= floor_thresh:
                    r_i += 1
                rms_dwell = (r_i - l_i + 1) * hop

        eff_silence = true_silence
        if drop_ratio >= drop_ratio_thresh * 0.85:
            eff_silence = max(eff_silence, rms_dwell)

        vad_min, vad_dwell = cls._vad_dip_info(float(w_curr.end), next_start, envelope)
        has_vad_dip = vad_min is not None and vad_min < 0.35
        if has_vad_dip:
            eff_silence = max(eff_silence, vad_dwell)
            drop_ratio = max(drop_ratio, drop_ratio_thresh)

        is_valley = eff_silence >= min_dwell_sec and (
            drop_ratio >= drop_ratio_thresh * 0.80
            or true_silence >= min_dwell_sec
            or has_vad_dip
        )
        cut_time = round(max(tail_end, min(next_start, (tail_end + next_start) * 0.5)), 3)
        return eff_silence, drop_ratio, is_valley, tail_end, cut_time

    @classmethod
    def _mms_smart_cuts_with_words(
        cls,
        words: List[Word],
        envelope: AcousticEnvelope,
        min_dwell_sec: float,
        drop_ratio_thresh: float,
        protect_connectors: bool,
        max_words: int = 0,
        short_merge_gap_sec: Optional[float] = None,
        hard_gap_sec: Optional[float] = None,
    ) -> Tuple[List[int], List[float]]:
        """
        Ngắt nhịp tối ưu riêng cho mốc từ chính xác MMS-300M (3 bước theo vật lý âm thanh):
        1. Dò sườn đi xuống + khoảng lặng thật (`true_silence`) giữa mỗi cặp từ:
           - Dấu kết câu hoặc lặng >= `hard_gap_sec` (~0.35s) -> tách cứng.
           - Đáy đi xuống đạt `min_dwell_sec` (hoặc dấu phẩy + nghỉ nhẹ) -> tách tự nhiên (tôn trọng từ nối khi khe ngắn).
        2. Gần thì gộp, Xa thì giữ: các mảnh ngắn 1-2 từ (vd cảm thán "đó", "thấy chưa", "Ồ") chỉ gộp về phía
           có khoảng lặng nhỏ hơn nếu khoảng lặng đó < `short_merge_gap` (~0.22s); nếu xa thì giữ độc lập.
        3. Chỉ chạy DP chẻ mềm bổ sung trên những đoạn nói liền 1 hơi quá dài (>14 từ hoặc >3.5s, hoặc >max_words).
        """
        n = len(words)
        if n < 2:
            return [], []

        mms_measures = [
            cls._measure_mms_boundary(words[i], words[i + 1], envelope, min_dwell_sec, drop_ratio_thresh)
            for i in range(n - 1)
        ]
        short_merge_gap = (
            max(0.0, float(short_merge_gap_sec))
            if short_merge_gap_sec is not None
            else max(MMS_SHORT_MERGE_MIN_SEC, min_dwell_sec * 2.5)
        )
        eff_hard_gap = (
            max(min_dwell_sec, float(hard_gap_sec))
            if hard_gap_sec is not None
            else max(MMS_HARD_GAP_MIN_SEC, min_dwell_sec * 3.5)
        )

        # Bước 1: Chọn điểm ngắt theo khoảng lặng thật + dấu câu
        cut_set: set[int] = set()
        hard_set: set[int] = set()
        for i in range(n - 1):
            eff_sil, _drop, is_valley, _tail, _ct = mms_measures[i]
            is_sent = _is_sentence_end_token(words[i].word)
            is_clause = _is_clause_token(words[i].word)
            if is_sent or eff_sil >= eff_hard_gap:
                cut_set.add(i)
                hard_set.add(i)
                continue
            if not (is_valley or (is_clause and eff_sil >= min_dwell_sec * 0.5)):
                continue
            if protect_connectors and not is_clause:
                curr_clean = _clean_token(words[i].word)
                next_clean = _clean_token(words[i + 1].word)
                is_linked = (
                    curr_clean in FORWARD_CONNECTORS
                    or curr_clean in NO_BREAK_WORDS
                    or f"{curr_clean} {next_clean}" in VIETNAMESE_COMMON_COMPOUNDS
                    or next_clean in POST_DEPENDENT_WORDS
                )
                conn_guard_gap = max(short_merge_gap, min_dwell_sec * 2.0)
                if is_linked and eff_sil < conn_guard_gap:
                    continue
            cut_set.add(i)

        # Bước 2: Gần thì gộp, Xa thì giữ (xử lý cảm thán / mảnh ngắn 1-2 từ theo khoảng cách 2 phía)
        cuts = sorted(cut_set)
        changed = short_merge_gap > 0.0
        while changed and cuts:
            changed = False
            bounds = [-1] + cuts + [n - 1]
            for k in range(len(bounds) - 1):
                lo, hi = bounds[k] + 1, bounds[k + 1]
                piece_len = hi - lo + 1
                piece_end = mms_measures[hi][3] if hi < n - 1 else float(words[hi].end)
                piece_dur = max(0.0, piece_end - float(words[lo].start))
                prev_is_sent = lo > 0 and _is_sentence_end_token(words[lo - 1].word)
                is_short = (
                    piece_len == 1
                    or (piece_len == 2 and piece_dur < 0.55 and not prev_is_sent)
                )
                if not is_short:
                    continue

                left_pos = k - 1 if k >= 1 else None
                right_pos = k if k < len(cuts) else None
                s_left = mms_measures[lo - 1][0] if left_pos is not None else float("inf")
                s_right = mms_measures[hi][0] if right_pos is not None else float("inf")

                can_left = left_pos is not None and (lo - 1) not in hard_set and s_left < short_merge_gap
                can_right = right_pos is not None and hi not in hard_set and s_right < short_merge_gap
                if not can_left and not can_right:
                    continue

                if can_left and can_right:
                    if _is_sentence_end_token(words[hi].word) or _is_clause_token(words[hi].word):
                        drop_pos = left_pos
                    else:
                        drop_pos = left_pos if s_left <= s_right else right_pos
                elif can_left:
                    drop_pos = left_pos
                else:
                    drop_pos = right_pos

                cuts.pop(drop_pos)
                changed = True
                break

        # Bước 3: Chỉ dùng DP chẻ mềm cho các đoạn nói liền 1 hơi quá dài
        soft_cap = max_words if max_words > 0 else MMS_LONG_SPAN_WORDS
        legacy_measures = [(m[0], m[1], m[2], m[4]) for m in mms_measures]
        dwells = [m[0] for m in mms_measures]
        gap_median = float(np.median(dwells)) if len(dwells) > 2 else 0.080
        gap_std = max(0.040, float(np.std(dwells))) if len(dwells) > 2 else 0.050

        final_cut_set = set(cuts)
        bounds = [-1] + cuts + [n - 1]
        for k in range(len(bounds) - 1):
            s_idx = bounds[k] + 1
            e_idx = bounds[k + 1] + 1
            span_len = e_idx - s_idx
            span_dur = float(words[e_idx - 1].end) - float(words[s_idx].start)
            if span_len > soft_cap or span_dur > MMS_LONG_SPAN_SEC:
                extra = cls._dp_span_cuts(
                    words,
                    legacy_measures,
                    s_idx,
                    e_idx,
                    gap_median,
                    gap_std,
                    protect_connectors,
                    max_words=max_words,
                )
                final_cut_set.update(extra)

        cut_indices = sorted(final_cut_set)
        cut_times = [mms_measures[i][4] for i in cut_indices]
        return cut_indices, cut_times

    @classmethod
    def split_block_by_smart_pacing(cls, block: SubtitleBlock, envelope: Optional[AcousticEnvelope],
                                    min_dwell_sec: float = 0.080, drop_ratio_thresh: float = 0.50,
                                    protect_connectors: bool = True, min_words_per_slice: Optional[int] = None,
                                    max_words: int = 0,
                                    short_merge_gap_sec: Optional[float] = None,
                                    hard_gap_sec: Optional[float] = None,
                                    mms_tail_follow: bool = True) -> List[SubtitleBlock]:
        """Tách khối theo đáy chữ U + ranh giới từ vựng; ưu tiên luồng tối ưu MMS khi có mốc từ chuẩn MMS."""
        if min_words_per_slice is None:
            min_words_per_slice = int(SMART_PACING_WEIGHTS["min_words"])
        if envelope is None or _is_metadata_block(block):
            return [block]
        start_sec, end_sec = block.start_ms / 1000.0, block.end_ms / 1000.0
        tokens, joiner = block_tokens(block.text, block.words)
        if end_sec - start_sec < 0.350 or len(tokens) < 2:
            return [block]

        words = block.words if (block.words and len(block.words) == len(tokens)) else None
        if words:
            if getattr(block, "words_source", "") == "mms":
                cut_indices, cut_times = cls._mms_smart_cuts_with_words(
                    words, envelope, min_dwell_sec, drop_ratio_thresh, protect_connectors,
                    max_words=max_words,
                    short_merge_gap_sec=short_merge_gap_sec,
                    hard_gap_sec=hard_gap_sec,
                )
                return cls._finalize_split(
                    block, tokens, words, cut_indices, cut_times,
                    min_words=1, joiner=joiner, envelope=envelope,
                    mms_tail_follow=mms_tail_follow,
                )
            cut_indices, cut_times = cls._smart_cuts_with_words(
                words, envelope, min_dwell_sec, drop_ratio_thresh, protect_connectors,
                min_words_per_slice, max_words=max_words)
            # Luật khúc ngắn đã xét khi chọn vết cắt (cho phép khúc ngắn ở ranh giới mạnh): không gộp lại ở đây
            return cls._finalize_split(block, tokens, words, cut_indices, cut_times, min_words=1, joiner=joiner)
        cut_indices, cut_times = cls._smart_cuts_without_words(
            tokens, envelope, start_sec, end_sec, min_dwell_sec, protect_connectors)
        return cls._finalize_split(block, tokens, None, cut_indices, cut_times,
                                   min_words=min_words_per_slice, joiner=joiner)

    @classmethod
    def rechunk_by_smart_pacing(cls, blocks: List[SubtitleBlock], envelope: AcousticEnvelope,
                                min_dwell_sec: float = 0.080, drop_ratio_thresh: float = 0.50,
                                protect_connectors: bool = True, min_words_per_slice: Optional[int] = None,
                                merge_runs: bool = False, max_words: int = 0,
                                short_merge_gap_sec: Optional[float] = None,
                                hard_gap_sec: Optional[float] = None,
                                mms_tail_follow: bool = True) -> List[SubtitleBlock]:
        """
        Chẻ các khối theo nhịp thở. Mặc định chỉ chẻ thêm bên trong từng khối: ranh giới khối hiện có là ý đồ biên
        tập của người dùng nên được giữ nguyên.
        merge_runs: gộp các khối liền mạch (khe < MERGE_GAP_SEC, đều có mốc từng từ) thành 1 đoạn rồi ngắt lại từ đầu,
        dành cho kịch bản đã vụn (SRT ngoài, cắt tay quá nhỏ). Khối không có mốc từ vẫn chẻ riêng: chia chữ theo sóng
        âm trên đoạn gộp dài sẽ lệch chữ nhiều hơn.
        """
        if not blocks or envelope is None:
            return blocks

        def split(b: SubtitleBlock) -> List[SubtitleBlock]:
            return cls.split_block_by_smart_pacing(
                b, envelope, min_dwell_sec, drop_ratio_thresh,
                protect_connectors, min_words_per_slice,
                max_words=max_words,
                short_merge_gap_sec=short_merge_gap_sec,
                hard_gap_sec=hard_gap_sec,
                mms_tail_follow=mms_tail_follow,
            )

        result: List[SubtitleBlock] = []
        run: List[SubtitleBlock] = []

        def flush():
            if run:
                result.extend(split(cls._merge_blocks(run) if len(run) > 1 else run[0]))
                run.clear()

        for b in blocks:
            if _is_metadata_block(b):
                flush()
                result.append(b)
            elif not merge_runs or cls.words_matching_tokens(b) is None:
                flush()
                result.extend(split(b))
            else:
                if run and (b.start_ms - run[-1].end_ms) / 1000.0 > MERGE_GAP_SEC:
                    flush()
                run.append(b)
        flush()
        return result or blocks

    @staticmethod
    def _merge_blocks(run: List[SubtitleBlock]) -> SubtitleBlock:
        """Gộp các khối (đều có mốc từ khớp chữ) thành 1 khối từ start khối đầu tới end khối cuối."""
        joiner = block_tokens(run[0].text, run[0].words)[1]
        tokens = [t for b in run for t in block_tokens(b.text, b.words)[0]]
        words = [w for b in run for w in b.words]
        srcs = {getattr(b, "words_source", "") for b in run}
        w_src = srcs.pop() if len(srcs) == 1 else ""
        return SubtitleBlock.from_seconds(run[0].start_ms / 1000.0, run[-1].end_ms / 1000.0,
                                          joiner.join(tokens), words=words, words_source=w_src)
