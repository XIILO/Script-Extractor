# -*- coding: utf-8 -*-
"""
Phát hiện chuyển cảnh video (Scene-Cut Detection) và căn lề phụ đề tránh vắt ngang cú cắt cảnh.
Dùng PyAV (`av`) sẵn có, lấy mẫu khung hình thu nhỏ 64x36 grayscale nên rất nhẹ và nhanh.
"""
from __future__ import annotations

import os
import time
from typing import Dict, List, Tuple

import numpy as np

from src.core.logger import logger
from src.core.types import SubtitleBlock

_SCENE_CACHE: Dict[Tuple[str, float], List[float]] = {}


def detect_scene_cuts(
    media_path: str,
    threshold: float = 0.40,
    min_scene_sec: float = 0.60,
    sample_fps: float = 5.0,
    start_sec: float = 0.0,
    end_sec: float | None = None,
    max_wall_sec: float = 4.0,
) -> List[float]:
    """Trả về danh sách mốc thời gian (giây) có chuyển cảnh đột ngột trong video; audio-only trả []."""
    if not media_path or not os.path.isfile(media_path):
        return []
    try:
        mtime = os.path.getmtime(media_path)
    except OSError:
        return []

    cache_key = (os.path.normcase(os.path.abspath(media_path)), mtime)
    if cache_key in _SCENE_CACHE:
        cached = _SCENE_CACHE[cache_key]
        if start_sec <= 0.0 and end_sec is None:
            return list(cached)
        return [c for c in cached if c >= start_sec and (end_sec is None or c <= end_sec)]

    try:
        import av
    except Exception:
        return []

    is_full_scan = start_sec <= 0.0 and end_sec is None
    cuts: List[float] = []
    container = None
    try:
        container = av.open(media_path)
        video_streams = [s for s in container.streams if s.type == "video"]
        if not video_streams:
            if is_full_scan:
                _SCENE_CACHE[cache_key] = []
            return []
        stream = video_streams[0]
        # Tuyệt đối KHÔNG bật thread_type = "AUTO" (FF_THREAD_FRAME): khi break sớm giữa GOP và đóng container
        # trong tiến trình Qt đa luồng, ff_frame_thread_free có thể deadlock chờ worker pthreads.
        try:
            stream.codec_context.skip_frame = "NONKEY"
        except Exception:
            pass
        time_base = float(stream.time_base) if stream.time_base else 1.0 / 30.0
        if start_sec > 1.0:
            try:
                container.seek(max(0, int((start_sec - 1.0) / time_base)), stream=stream, any_frame=False, backward=True)
            except Exception:
                container.seek(max(0, int((start_sec - 1.0) * av.time_base)))
        sample_step = max(1.0 / max(1.0, float(sample_fps)), 0.35)
        next_sample_t = max(0.0, float(start_sec))
        prev_gray: np.ndarray | None = None
        prev_hist: np.ndarray | None = None
        t_wall_start = time.perf_counter()

        for packet in container.demux(stream):
            if (time.perf_counter() - t_wall_start) > max_wall_sec:
                logger.warning(
                    f"[SceneDetector] Quét chuyển cảnh quá {max_wall_sec:.0f}s trên "
                    f"'{os.path.basename(media_path)}', dừng sớm với {len(cuts)} điểm."
                )
                break
            if packet.pts is None:
                continue
            t_sec = float(packet.pts) * time_base
            if end_sec is not None and t_sec > end_sec + 0.5:
                break
            if not packet.is_keyframe or t_sec < next_sample_t:
                continue

            for frame in packet.decode():
                gray = frame.reformat(width=64, height=36, format="gray").to_ndarray().astype(np.float32)
                hist, _ = np.histogram(gray, bins=16, range=(0.0, 256.0))
                hist = hist.astype(np.float32)
                hist /= max(1.0, float(hist.sum()))

                if prev_gray is not None and prev_hist is not None:
                    mad = float(np.mean(np.abs(gray - prev_gray))) / 255.0
                    hist_diff = 0.5 * float(np.sum(np.abs(hist - prev_hist)))
                    score = 0.65 * mad + 0.35 * hist_diff
                    if score >= threshold and (not cuts or (t_sec - cuts[-1]) >= min_scene_sec):
                        cuts.append(round(t_sec, 3))

                prev_gray = gray
                prev_hist = hist
                next_sample_t = t_sec + sample_step
                del frame
            del packet
    except Exception as ex:
        logger.warning(f"[SceneDetector] Không quét được chuyển cảnh '{os.path.basename(media_path)}': {ex}")
        return []
    finally:
        if container is not None:
            try:
                container.close()
            except Exception:
                pass

    if is_full_scan:
        _SCENE_CACHE[cache_key] = cuts
    return list(cuts)


def snap_blocks_to_scene_cuts(
    blocks: List[SubtitleBlock],
    cuts: List[float],
    snap_window_sec: float = 0.20,
    min_gap_sec: float = 0.04,
    min_dur_sec: float = 0.25,
) -> List[SubtitleBlock]:
    """Căn mốc đầu/cuối của khối phụ đề sát cú cắt cảnh để không nháy 1-2 frame trước khi đổi cảnh."""
    if not blocks or not cuts:
        return blocks

    sorted_cuts = sorted(cuts)
    out: List[SubtitleBlock] = []
    for idx, b in enumerate(blocks):
        if getattr(b, "is_metadata", False) or getattr(b, "is_header_metadata", False) or getattr(b, "locked", False):
            out.append(b)
            continue

        s_sec = b.start_ms / 1000.0
        e_sec = b.end_ms / 1000.0
        prev_end = out[-1].end_ms / 1000.0 if out else 0.0
        next_start = (blocks[idx + 1].start_ms / 1000.0) if (idx + 1 < len(blocks)) else float("inf")

        for c in sorted_cuts:
            if (c - snap_window_sec) <= e_sec <= (c + snap_window_sec):
                cand_end = c - min_gap_sec
                if cand_end - s_sec >= min_dur_sec and cand_end < next_start - 0.005:
                    e_sec = cand_end
                    break

        for c in sorted_cuts:
            if (c - 0.18) <= s_sec < c:
                cand_start = c + min_gap_sec
                if e_sec - cand_start >= min_dur_sec and cand_start > prev_end + 0.005:
                    s_sec = cand_start
                    break

        if round(s_sec * 1000) != b.start_ms or round(e_sec * 1000) != b.end_ms:
            nb = SubtitleBlock.from_seconds(
                s_sec, e_sec, b.text,
                words=b.words,
                source=getattr(b, "source", ""),
                words_source=getattr(b, "words_source", "") if b.words else "",
            )
            nb.locked = b.locked
            nb.disabled = b.disabled
            out.append(nb)
        else:
            out.append(b)
    return out
