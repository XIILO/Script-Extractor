# -*- coding: utf-8 -*-
import os
import shutil
import wave
from typing import Optional, Tuple, List
import numpy as np
from PIL import Image
import av
from src.core.logger import logger
from src.services.autoedit.config import (
    ASSETS_DIR,
    TEMP_ASSETS_DIR,
    INPUT_DIR,
    ASSET_CATEGORIES
)

_VIDEO_INFO_CACHE: dict[tuple[str, float, int], dict] = {}
_AUDIO_FRAMES_CACHE: dict[tuple[str, int, float, int], int] = {}
_CLEAN_SFX_CACHE: dict[tuple[str, int, int], str] = {}

def cleanup_workspace() -> None:
    """Dọn sạch an toàn thư mục input và assets/temp (Tuyệt đối không đụng vào dữ liệu nguồn)."""
    target_dirs = [INPUT_DIR]
    for cat in ASSET_CATEGORIES:
        target_dirs.append(os.path.join(TEMP_ASSETS_DIR, cat))

    cleaned_count = 0
    for folder in target_dirs:
        os.makedirs(folder, exist_ok=True)
        for item in os.listdir(folder):
            item_path = os.path.join(folder, item)
            try:
                if os.path.isfile(item_path) or os.path.islink(item_path):
                    os.remove(item_path)
                    cleaned_count += 1
                elif os.path.isdir(item_path):
                    shutil.rmtree(item_path)
                    cleaned_count += 1
            except Exception as e:
                logger.error(f"Không thể dọn dẹp {item_path}: {e}")
    logger.info(f"Đã làm sạch Workspace AutoEdit ({cleaned_count} tệp tin cũ được xóa).")

def scan_folder(category: str, include_temp: bool = True, subfolder: Optional[str] = None) -> List[str]:
    """Quét danh sách tên file trong thư mục category (hỗ trợ đọc đệ quy thư mục con và subfolder tùy chọn)."""
    results = set()
    def _scan_recursive(base_path):
        if not os.path.exists(base_path): return
        for root, _, files in os.walk(base_path):
            for f in files:
                if f.startswith('.'): continue
                results.add(f)
                
    cat_dir = os.path.join(ASSETS_DIR, category)
    if subfolder and subfolder not in ("Tất cả (Mặc định)", "Tất cả", "None", ""):
        cat_dir = os.path.join(cat_dir, subfolder)
    _scan_recursive(cat_dir)

    if include_temp:
        temp_dir = os.path.join(TEMP_ASSETS_DIR, category)
        if subfolder and subfolder not in ("Tất cả (Mặc định)", "Tất cả", "None", ""):
            temp_dir = os.path.join(temp_dir, subfolder)
        _scan_recursive(temp_dir)

    return sorted(list(results))

def prepare_clean_sfx(file_path: str) -> str:
    """
    Bộ xử lý âm học SFX Chuẩn Enterprise (Transient Alignment & Peak Normalization):
    - Khử 100% khoảng lặng vô nghĩa ở đầu (Leading Silence) để âm thanh nổ ra ngay lập tức khi xuất hiện.
    - Cắt gọn đuôi thừa (Trailing Silence) chống chiếm dụng rãnh âm thanh.
    - Micro Fade-in (5ms) và Fade-out (25ms) triệt tiêu tiếng click/pop DC-offset.
    - Peak Normalize lên -1.0 dBFS (0.89) để âm lượng đồng đều trên toàn bộ dự án.
    - Bộ nhớ đệm Memory & Disk Cache O(1) chống xử lý lặp lại.
    """
    if not file_path or not os.path.isfile(file_path):
        return file_path

    try:
        stat = os.stat(file_path)
        cache_key = (os.path.abspath(file_path), stat.st_mtime, stat.st_size)
        if cache_key in _CLEAN_SFX_CACHE and os.path.isfile(_CLEAN_SFX_CACHE[cache_key]):
            return _CLEAN_SFX_CACHE[cache_key]
    except Exception:
        cache_key = None

    base_name = os.path.splitext(os.path.basename(file_path))[0]
    sfx_temp_dir = os.path.join(TEMP_ASSETS_DIR, "sfx")
    os.makedirs(sfx_temp_dir, exist_ok=True)
    clean_wav_path = os.path.join(sfx_temp_dir, f"{base_name}_tight.wav")

    # Nếu file cache trên đĩa còn mới hơn file nguồn thì tái sử dụng tức thì 0ms
    if os.path.isfile(clean_wav_path):
        try:
            if os.path.getmtime(clean_wav_path) >= os.path.getmtime(file_path):
                if cache_key:
                    _CLEAN_SFX_CACHE[cache_key] = clean_wav_path
                return clean_wav_path
        except Exception:
            pass

    try:
        container = None
        # Giải mã toàn bộ âm thanh thành mảng Mono Float32 ở 44.1kHz chuẩn NLE
        try:
            container = av.open(file_path)
            a_stream = next((s for s in container.streams if s.type == "audio"), None)
            if not a_stream:
                return file_path

            target_sr = 44100
            resampler = av.AudioResampler(format="flt", layout="mono", rate=target_sr)
            sample_buffers = []

            for frame in container.decode(a_stream):
                for r_frame in resampler.resample(frame):
                    arr = r_frame.to_ndarray().flatten()
                    if arr.size > 0:
                        sample_buffers.append(arr)

            flushed = resampler.resample(None)
            if flushed:
                for r_frame in flushed:
                    arr = r_frame.to_ndarray().flatten()
                    if arr.size > 0:
                        sample_buffers.append(arr)
        finally:
            if container is not None:
                container.close()

        if not sample_buffers:
            return file_path

        samples = np.concatenate(sample_buffers)
        total_samples = len(samples)
        if total_samples == 0:
            return file_path

        # Ngưỡng phát hiện âm thực tế (-38 dBFS xấp xỉ 0.0125 biên độ tuyến tính)
        SILENCE_THRESHOLD = 0.0125
        win_size = int(target_sr * 0.01)  # Khung trượt phân tích 10ms
        if win_size < 1:
            win_size = 1

        num_windows = total_samples // win_size
        if num_windows == 0:
            return file_path

        reshaped = samples[:num_windows * win_size].reshape(num_windows, win_size)
        window_peaks = np.max(np.abs(reshaped), axis=1)

        active_indices = np.where(window_peaks >= SILENCE_THRESHOLD)[0]
        if len(active_indices) == 0:
            # File toàn khoảng lặng, giữ nguyên file gốc để tránh tạo file rỗng
            return file_path

        first_active_win = active_indices[0]
        last_active_win = active_indices[-1]

        # Đệm trước 15ms để bảo toàn trọn vẹn transient attack đầu tiên
        pad_head_samples = int(target_sr * 0.015)
        onset_sample = max(0, (first_active_win * win_size) - pad_head_samples)

        # Đệm sau 30ms để đuôi âm thanh tan tự nhiên
        pad_tail_samples = int(target_sr * 0.030)
        offset_sample = min(total_samples, ((last_active_win + 1) * win_size) + pad_tail_samples)

        clean_samples = samples[onset_sample:offset_sample].copy()
        if len(clean_samples) == 0:
            return file_path

        # Micro Fade-in (5ms) chống tiếng click do lệch điểm zero-crossing
        fade_in_len = min(int(target_sr * 0.005), len(clean_samples))
        if fade_in_len > 1:
            clean_samples[:fade_in_len] *= np.linspace(0.0, 1.0, fade_in_len, dtype=np.float32)

        # Micro Fade-out (25ms) cho phần kết thúc mượt mà
        fade_out_len = min(int(target_sr * 0.025), len(clean_samples))
        if fade_out_len > 1:
            clean_samples[-fade_out_len:] *= np.linspace(1.0, 0.0, fade_out_len, dtype=np.float32)

        # Peak Normalization đưa mức lớn nhất về chuẩn -1.0 dBFS (0.891)
        max_val = float(np.max(np.abs(clean_samples)))
        if max_val > 1e-4:
            norm_multiplier = 0.891 / max_val
            clean_samples *= norm_multiplier

        # Ghi ra tệp WAV chuẩn PCM 16-bit Mono
        clean_int16 = (clean_samples * 32767.0).clip(-32768, 32767).astype(np.int16)
        with wave.open(clean_wav_path, "wb") as wav_out:
            wav_out.setnchannels(1)
            wav_out.setsampwidth(2)
            wav_out.setframerate(target_sr)
            wav_out.writeframes(clean_int16.tobytes())

        if cache_key:
            _CLEAN_SFX_CACHE[cache_key] = clean_wav_path
        return clean_wav_path

    except Exception as err:
        logger.warning(f"Lỗi xử lý SFX '{file_path}', fallback file gốc: {err}")
        return file_path

def resolve_asset_path(category: str, filename: str, subfolder: Optional[str] = None) -> Tuple[Optional[str], Optional[str]]:
    """
    Tìm kiếm đường dẫn vật lý cục bộ của tài nguyên (Hỗ trợ đệ quy thư mục con và subfolder tùy chọn).
    Riêng danh mục 'sfx', tự động bọc qua bộ chuẩn hóa Transient Alignment & Normalization.
    Trả về: (đường_dẫn_tuyệt_đối, đường_dẫn_tuyệt_đối)
    """
    if not filename:
        return None, None

    resolved_raw = None
    
    def _find_in_tree(base_path):
        if not os.path.exists(base_path): return None
        for root, _, files in os.walk(base_path):
            if filename in files:
                return os.path.abspath(os.path.join(root, filename))
        return None

    # 1. Thử tìm trong subfolder chỉ định nếu có
    if subfolder and subfolder not in ("Tất cả (Mặc định)", "Tất cả", "None", ""):
        resolved_raw = _find_in_tree(os.path.join(TEMP_ASSETS_DIR, category, subfolder))
        if not resolved_raw:
            resolved_raw = _find_in_tree(os.path.join(ASSETS_DIR, category, subfolder))

    # 2. Thử tìm trong thư mục category chính
    if not resolved_raw:
        resolved_raw = _find_in_tree(os.path.join(TEMP_ASSETS_DIR, category))
    if not resolved_raw:
        resolved_raw = _find_in_tree(os.path.join(ASSETS_DIR, category))

    # 3. Fallback mở rộng giữa các danh mục B-roll liên quan (broll <-> stickers <-> memes)
    if not resolved_raw and category in ("broll", "stickers", "memes"):
        fallback_cats = [c for c in ("broll", "stickers", "memes") if c != category]
        for f_cat in fallback_cats:
            resolved_raw = _find_in_tree(os.path.join(TEMP_ASSETS_DIR, f_cat))
            if not resolved_raw:
                resolved_raw = _find_in_tree(os.path.join(ASSETS_DIR, f_cat))
            if resolved_raw:
                break

    if not resolved_raw:
        return None, None

    # Đối với SFX: Tự động chuyển đổi sang bản sạch đã loại bỏ triệt để khoảng lặng
    if category == "sfx":
        clean_path = prepare_clean_sfx(resolved_raw)
        abs_clean = os.path.abspath(clean_path)
        return abs_clean, abs_clean

    return resolved_raw, resolved_raw

def get_video_info(video_path: str) -> Optional[dict]:
    """Trích xuất metadata với bộ nhớ đệm O(1) chống nghẽn đĩa và lag giao diện."""
    if not video_path or not os.path.exists(video_path) or os.path.getsize(video_path) == 0:
        return None

    try:
        stat = os.stat(video_path)
        cache_key = (video_path, stat.st_mtime, stat.st_size)
        if cache_key in _VIDEO_INFO_CACHE:
            return _VIDEO_INFO_CACHE[cache_key]
    except Exception:
        cache_key = None

    ext = video_path.lower().split('.')[-1]
    if ext in ['gif', 'png', 'jpg', 'jpeg', 'webp']:
        try:
            with Image.open(video_path) as img:
                width, height = img.size
                try:
                    total_frames = img.n_frames
                    dur_ms = img.info.get('duration', 100) or 100
                    fps = round(1000.0 / dur_ms)
                except Exception:
                    total_frames = 1
                    fps = 30
                res = {
                    "fps": max(fps, 1),
                    "width": width,
                    "height": height,
                    "duration": max(total_frames, 1),
                    "has_video": True,
                    "has_audio": False
                }
                if cache_key:
                    _VIDEO_INFO_CACHE[cache_key] = res
                return res
        except Exception as e:
            logger.warning(f"Lỗi đọc ảnh Pillow {video_path}: {e}")
            return None

    try:
        container = None
        try:
            container = av.open(video_path)
            v_stream = next((s for s in container.streams if s.type == "video"), None)
            a_stream = next((s for s in container.streams if s.type == "audio"), None)

            if not v_stream and not a_stream:
                return None

            if v_stream:
                rate = v_stream.average_rate or v_stream.base_rate or 30
                fps = round(float(rate)) if rate and float(rate) > 0 else 30
                width = v_stream.codec_context.width
                height = v_stream.codec_context.height
                total_frames = v_stream.frames
                if not total_frames or total_frames <= 0:
                    if container.duration:
                        total_frames = int(round((container.duration / 1000000.0) * fps))
                    elif v_stream.duration and v_stream.time_base:
                        total_frames = int(round(float(v_stream.duration * v_stream.time_base) * fps))
                    else:
                        total_frames = 30
                res = {
                    "fps": fps,
                    "width": width,
                    "height": height,
                    "duration": max(total_frames, 1),
                    "has_video": True,
                    "has_audio": a_stream is not None
                }
            else:
                fps = 30
                if container.duration:
                    dur_sec = container.duration / 1000000.0
                elif a_stream and a_stream.duration and a_stream.time_base:
                    dur_sec = float(a_stream.duration * a_stream.time_base)
                else:
                    dur_sec = 10.0
                total_frames = max(1, round(dur_sec * fps))
                res = {
                    "fps": fps,
                    "width": 1080,
                    "height": 1920,
                    "duration": total_frames,
                    "has_video": False,
                    "has_audio": True
                }

            if cache_key:
                _VIDEO_INFO_CACHE[cache_key] = res
            return res
        finally:
            if container is not None:
                container.close()
    except Exception as e:
        logger.error(f"Lỗi PyAV bóc tách metadata media '{video_path}': {e}")
        return None

def get_audio_frames(file_path: str, fps: int) -> int:
    """Tính số frames âm thanh qua PyAV kèm Cache O(1)."""
    try:
        stat = os.stat(file_path)
        cache_key = (file_path, fps, stat.st_mtime, stat.st_size)
        if cache_key in _AUDIO_FRAMES_CACHE:
            return _AUDIO_FRAMES_CACHE[cache_key]
    except Exception:
        cache_key = None

    try:
        container = None
        try:
            container = av.open(file_path)
            if container.duration:
                dur_sec = container.duration / 1000000.0
            else:
                a_stream = next((s for s in container.streams if s.type == "audio"), None)
                if a_stream and a_stream.duration and a_stream.time_base:
                    dur_sec = float(a_stream.duration * a_stream.time_base)
                else:
                    dur_sec = 2.0
            frames = max(1, round(dur_sec * fps))
            if cache_key:
                _AUDIO_FRAMES_CACHE[cache_key] = frames
            return frames
        finally:
            if container is not None:
                container.close()
    except Exception as e:
        logger.warning(f"Lỗi PyAV đọc audio {file_path}, mặc định 2s: {e}")
        return round(2.0 * fps)
