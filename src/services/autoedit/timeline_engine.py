# -*- coding: utf-8 -*-
import os
import json
from typing import Optional, Dict, Any, List, Tuple
from src.core.logger import logger
from src.services.autoedit import config
from src.services.autoedit.media_utils import (
    scan_folder,
    resolve_asset_path,
    get_video_info,
    get_audio_frames
)
from src.services.autoedit.prompt_engine import parse_srt_string_to_simple_blocks


def allocate_tracks(items: List[dict]) -> List[List[dict]]:
    """Phân bổ track tự động tránh đè chồng clip (Interval Scheduling)."""
    valid_items = [it for it in items if it.get('end', 0) > it.get('start', 0)]
    sorted_items = sorted(valid_items, key=lambda x: x['start'])
    tracks: List[List[dict]] = []
    for item in sorted_items:
        placed = False
        for track in tracks:
            if track[-1]['end'] <= item['start']:
                track.append(item)
                placed = True
                break
        if not placed:
            tracks.append([item])
    return tracks


def _find_asset_fuzzy(category: str, requested_name: Optional[str], available_list: List[str]) -> Optional[str]:
    """Tìm kiếm asset an toàn với trim khoảng trắng và case-insensitive."""
    if not requested_name:
        return None
    clean_req = requested_name.strip().lower()
    for actual in available_list:
        if actual.strip().lower() == clean_req:
            return actual
    return None


_OVERLAY_KEYS = ("sticker", "meme", "broll", "overlay", "asset")


def _auto_broll_events(events: List[dict], broll_files: List[str], srt_mapping: Dict[int, dict]) -> List[dict]:
    """
    Người dùng chỉ cần chọn thư mục B-roll: nếu chưa có sự kiện nào chỉ định lớp phủ (AI không được hỏi
    hoặc bỏ qua) thì tự rải tệp trong thư mục lên các câu thoại. Giữ thứ tự tên tệp vì các bộ sticker
    thường đánh số theo diễn biến kịch bản (01_..., 02_...); ít tệp hơn số câu thì giãn đều.
    """
    if not broll_files or any(ev.get(k) for ev in events for k in _OVERLAY_KEYS):
        return []
    sub_ids = [s_id for s_id, _ in sorted(srt_mapping.items(), key=lambda x: x[1]["start"])]
    count = min(len(broll_files), len(sub_ids))
    return [
        {"srt_id": sub_ids[i * len(sub_ids) // count], "broll": broll_files[i]}
        for i in range(count)
    ]


class LocalCutProcessor:
    """Động cơ Dựng phim Điện ảnh Tự thích ứng (Adaptive Cinematic Pacing Engine)."""

    @staticmethod
    def calculate_segments(
        valid_subs: List[dict],
        total_src_frames: int,
        master_fps: int,
        cut_mode: str = "silence_only",
        enable_cut: bool = True,
        cut_source: str = "caption",
        **kwargs
    ) -> Tuple[List[dict], Dict[int, dict], dict]:
        """
        [ENTERPRISE SMART TRIM ENGINE]
        Động cơ cắt ghép thông minh bảo toàn nhịp điệu (Pacing).
        Nguyên lý cốt lõi:
        1. Gom các câu thoại đứng sát nhau thành một "Speech Block" (Vùng An Toàn).
        2. Chẻ (Razor Cut) bên TRONG Vùng An Toàn tại các điểm nối để dội hiệu ứng Zoom.
        3. Gọt bỏ (Remove) mọi thứ nằm NGOÀI Vùng An Toàn nếu User bật Xóa Khoảng Lặng.
        """
        cut_segments: List[dict] = []
        srt_mapping: Dict[int, dict] = {}
        num_subs = len(valid_subs)

        # Trả về video nguyên bản nếu tính năng cắt bị tắt hoặc kịch bản rỗng
        if not enable_cut or num_subs == 0:
            cut_segments.append({
                'in_f': 0, 'out_f': max(total_src_frames, 30),
                'sub_id': None, 'sub_start': 0, 'sub_end': max(total_src_frames, 30)
            })
            for sub in valid_subs:
                srt_mapping[sub['id']] = {'start': sub['start'], 'end': sub['end'], 'text': sub.get('text', '')}
            return cut_segments, srt_mapping, {
                "cuts_count": 1, "saved_frames": 0, "saved_sec": 0.0, "saved_pct": 0.0,
                "total_src_frames": total_src_frames, "total_kept_frames": total_src_frames
            }

        remove_silence = bool(kwargs.get("remove_silence", False))
        apply_cut_merged = bool(kwargs.get("apply_cut_merged_point", True))
        
        user_pad_in = float(kwargs.get("pad_in_sec", 0.0))
        user_pad_out = float(kwargs.get("pad_out_sec", 0.0))
        pad_in_f = max(0, round(master_fps * user_pad_in))
        pad_out_f = max(0, round(master_fps * user_pad_out))

        # =========================================================================
        # BƯỚC 1: XỬ LÝ TOẠ ĐỘ VÀ BẢO VỆ TRƯỜNG HỢP BIÊN (CORNER CASES)
        # =========================================================================
        blocks = []
        for sub in valid_subs:
            s_in = max(0, min(sub['start'] - pad_in_f, total_src_frames - 1))
            s_out = max(s_in + 1, min(sub['end'] + pad_out_f, total_src_frames))
            if s_in >= total_src_frames: continue
            blocks.append({'id': sub['id'], 'in_f': s_in, 'out_f': s_out, 'orig': sub})

        if not blocks:
            return LocalCutProcessor.calculate_segments([], total_src_frames, master_fps, enable_cut=False)

        # =========================================================================
        # BƯỚC 2: NHÓM KHỐI (CHUNKING) THEO NHỊP ĐỘ (PACING SETTINGS)
        # =========================================================================
        cut_pacing_mode = kwargs.get("cut_pacing_mode", "always")
        cut_pacing_exact = int(kwargs.get("cut_pacing_exact", 3))
        cut_pacing_min = int(kwargs.get("cut_pacing_min", 3))
        cut_pacing_max = int(kwargs.get("cut_pacing_max", 5))
        
        import random
        def get_target():
            if cut_pacing_mode == "fixed": return cut_pacing_exact
            elif cut_pacing_mode == "random": return random.randint(cut_pacing_min, cut_pacing_max)
            elif cut_pacing_mode == "always": return 1
            else: return 999999

        chunks = []
        current_chunk = []
        sentences_count = 0
        target = get_target()

        for b in blocks:
            if not current_chunk:
                current_chunk.append(b)
                sentences_count = 1
            else:
                last_b = current_chunk[-1]
                has_gap = b['in_f'] > last_b['out_f']
                
                if has_gap and remove_silence:
                    chunks.append(current_chunk)
                    current_chunk = [b]
                    sentences_count = 1
                    target = get_target()
                elif sentences_count >= target:
                    if last_b['out_f'] >= b['in_f']:
                        mid_f = (last_b['out_f'] + b['in_f']) // 2
                        last_b['out_f'] = mid_f
                        b['in_f'] = mid_f
                    chunks.append(current_chunk)
                    current_chunk = [b]
                    sentences_count = 1
                    target = get_target()
                else:
                    if last_b['out_f'] >= b['in_f']:
                        mid_f = (last_b['out_f'] + b['in_f']) // 2
                        last_b['out_f'] = mid_f
                        b['in_f'] = mid_f
                    current_chunk.append(b)
                    sentences_count += 1
                    
        if current_chunk:
            chunks.append(current_chunk)

        current_timeline_offset = 0
        last_out_f = 0

        # =========================================================================
        # BƯỚC 3: DỌN DẸP KHOẢNG LẶNG (REMOVE SILENCE) VÀ GHI TIMELINE CHUNKED
        # =========================================================================
        for chunk in chunks:
            c_in = chunk[0]['in_f']
            c_out = chunk[-1]['out_f']
            
            if c_in > last_out_f:
                if not remove_silence:
                    gap_dur = c_in - last_out_f
                    cut_segments.append({
                        'in_f': last_out_f, 'out_f': c_in,
                        'sub_id': None, 'sub_start': last_out_f, 'sub_end': c_in
                    })
                    current_timeline_offset += gap_dur

            if c_out > c_in:
                seg_dur = c_out - c_in
                for b in chunk:
                    block_offset_in_chunk = b['in_f'] - c_in
                    block_dur = b['out_f'] - b['in_f']
                    srt_mapping[b['id']] = {
                        'start': current_timeline_offset + block_offset_in_chunk,
                        'end': current_timeline_offset + block_offset_in_chunk + block_dur,
                        'text': b['orig'].get('text', '')
                    }
                
                cut_segments.append({
                    'in_f': c_in, 'out_f': c_out,
                    'sub_id': chunk[0]['id'],
                    'sub_start': chunk[0]['orig']['start'], 'sub_end': chunk[-1]['orig']['end']
                })
                current_timeline_offset += seg_dur
            
            last_out_f = max(last_out_f, c_out)

        if last_out_f < total_src_frames and not remove_silence:
            gap_dur = total_src_frames - last_out_f
            cut_segments.append({
                'in_f': last_out_f, 'out_f': total_src_frames,
                'sub_id': None, 'sub_start': last_out_f, 'sub_end': total_src_frames
            })

        # =========================================================================
        # BƯỚC 4: FALLBACK & ĐO LƯỜNG METRICS
        # =========================================================================
        for sub in valid_subs:
            if sub['id'] not in srt_mapping:
                srt_mapping[sub['id']] = {'start': sub['start'], 'end': sub['end'], 'text': sub.get('text', '')}

        total_kept_frames = sum(s['out_f'] - s['in_f'] for s in cut_segments)
        saved_frames = max(0, total_src_frames - total_kept_frames) if enable_cut else 0
        saved_sec = round(saved_frames / max(master_fps, 1), 2)
        saved_pct = round((saved_frames / max(total_src_frames, 1)) * 100.0, 1) if total_src_frames > 0 else 0.0

        metrics = {
            "cuts_count": len(cut_segments),
            "saved_frames": saved_frames,
            "saved_sec": saved_sec,
            "saved_pct": saved_pct,
            "total_src_frames": total_src_frames,
            "total_kept_frames": total_kept_frames
        }
        return cut_segments, srt_mapping, metrics


def compute_initial_timeline(
    selected_bg_file: Optional[str] = None,
    runtime_settings: Optional[dict] = None,
    source_video_override: Optional[Any] = None,
    srt_override: Optional[str] = None,
    events_json_override: Optional[str] = None
) -> Tuple[dict, str]:
    settings = runtime_settings or {}
    profile = config.load_profile()

    enable_cut = bool(settings.get("enable_cut", False))
    enable_zoom = bool(settings.get("enable_zoom", False))
    enable_bg = bool(settings.get("enable_bg", False))
    enable_music = bool(settings.get("enable_music", False))
    enable_stickers = bool(settings.get("enable_stickers", False))
    enable_sfx = bool(settings.get("enable_sfx", False))
    enable_framing = bool(settings.get("enable_framing", False))

    project_format = settings.get("project_format", profile.get("project_format", "vertical"))
    project_fps = int(settings.get("project_fps", 0))
    rot_setting = int(settings.get("source_video_rotation", profile.get("source_video_rotation", -90))) if enable_framing else 0
    cut_mode = settings.get("cut_mode", profile.get("cut_mode", "silence_only"))
    scale_default = float(settings.get("video_default_scale", profile.get("video_default_scale", 100)))
    scale_zoom_min = float(settings.get("video_zoom_min", settings.get("video_zoom_scale", profile.get("video_zoom_min", profile.get("video_zoom_scale", 110)))))
    scale_zoom_max = float(settings.get("video_zoom_max", settings.get("video_zoom_scale", profile.get("video_zoom_max", profile.get("video_zoom_scale", 125)))))
    if scale_zoom_max < scale_zoom_min:
        scale_zoom_max = scale_zoom_min

    zoom_freq_mode = settings.get("zoom_freq_mode", profile.get("zoom_freq_mode", "always"))
    zoom_interval_exact = max(1, int(settings.get("zoom_interval_exact", profile.get("zoom_interval_exact", 2))))
    zoom_interval_min = max(1, int(settings.get("zoom_interval_min", profile.get("zoom_interval_min", 2))))
    zoom_interval_max = max(zoom_interval_min, int(settings.get("zoom_interval_max", profile.get("zoom_interval_max", 4))))
    
    zoom_dur_mode = settings.get("zoom_dur_mode", profile.get("zoom_dur_mode", "fixed"))
    zoom_duration_exact = max(1, int(settings.get("zoom_duration_exact", profile.get("zoom_duration_exact", 1))))
    zoom_duration_min = max(1, int(settings.get("zoom_duration_min", profile.get("zoom_duration_min", 1))))
    zoom_duration_max = max(zoom_duration_min, int(settings.get("zoom_duration_max", profile.get("zoom_duration_max", 1))))
    
    scale_sticker = int(settings.get("sticker_default_scale", profile.get("sticker_default_scale", 50)))
    sfx_min_gap_sec = float(settings.get("sfx_min_gap_sec", profile.get("sfx_min_gap_sec", 0.15)))

    if project_format == "vertical":
        master_width, master_height = 1080, 1920
    elif project_format == "square":
        master_width, master_height = 1080, 1080
    else:
        master_width, master_height = 1920, 1080

    framing = settings.get("camera_framing", profile.get("camera_framing", {}))
    pos_x_px = float(framing.get("pos_x_px", 560))
    pos_y_px = float(framing.get("pos_y_px", 20))

    if enable_framing:
        norm_pos_x = round(-0.5 + ((pos_x_px - 540.0) / master_width), 4)
        norm_pos_y = round(-0.4917 + ((pos_y_px - 20.0) / master_height), 4)
        norm_ax = 0.5
        norm_ay = 0.0
    else:
        norm_pos_x = 0.0
        norm_pos_y = 0.0
        norm_ax = 0.5
        norm_ay = 0.0

    source_files: List[str] = []
    if isinstance(source_video_override, (list, tuple)):
        source_files = [f for f in source_video_override if f and os.path.exists(f)]
    elif isinstance(source_video_override, str) and source_video_override and os.path.exists(source_video_override):
        source_files = [source_video_override]

    srt_text = ""
    if srt_override and srt_override.strip():
        srt_text = srt_override
    elif os.path.exists(config.SRT_PATH):
        try:
            with open(config.SRT_PATH, "r", encoding="utf-8") as f:
                srt_text = f.read()
        except Exception as e:
            logger.error(f"Lỗi nạp SRT: {e}")

    if not source_files or not srt_text.strip():
        default_state = {
            "fps": 30,
            "total_duration": 300,
            "master_width": master_width,
            "master_height": master_height,
            "tracks": []
        }
        return default_state, json.dumps(default_state)

    video_info_map = {f: get_video_info(f) for f in source_files}
    master_info = video_info_map.get(source_files[0]) if source_files else None
    
    # [CORNER CASE]: Bảo vệ hệ thống khỏi các tệp Video bị lỗi Metadata (0 FPS)
    master_fps = project_fps if project_fps > 0 else max(1, master_info.get('fps', 30) if master_info else 30)

    parsed_blocks = parse_srt_string_to_simple_blocks(srt_text)
    valid_subs: List[dict] = []
    for b in parsed_blocks:
        s_f = round((b["start_ms"] / 1000.0) * master_fps)
        e_f = round((b["end_ms"] / 1000.0) * master_fps)
        if e_f > s_f:
            valid_subs.append({'id': b["id"], 'start': s_f, 'end': e_f, 'text': b.get("text", "")})

    # [CORNER CASE]: Đảm bảo tổng số Frame luôn > 0 để tránh lỗi ZeroDivisionError về sau
    total_src_frames = max(1, sum((video_info_map.get(f) or {}).get('duration', 30) for f in source_files))
    cut_source = "caption"

    cut_segments, srt_timeline_mapping, cut_metrics = LocalCutProcessor.calculate_segments(
        valid_subs=valid_subs,
        total_src_frames=total_src_frames,
        master_fps=master_fps,
        cut_mode=cut_mode,
        enable_cut=enable_cut,
        cut_source=cut_source,
        cut_pacing_mode=settings.get("cut_pacing_mode", "always"),
        cut_pacing_exact=settings.get("cut_pacing_exact", 3),
        cut_pacing_min=settings.get("cut_pacing_min", 3),
        cut_pacing_max=settings.get("cut_pacing_max", 5),
        remove_silence=settings.get("remove_silence", False),
        pad_in_sec=settings.get("pad_in_sec", 0.0),
        pad_out_sec=settings.get("pad_out_sec", 0.0)
    )

    source_videos_data: List[dict] = []
    current_timeline_frame = 0
    global_src_frame = 0
    footage_count = 0

    zoom_countdown = 0 if zoom_freq_mode == "always" else (zoom_interval_exact if zoom_freq_mode == "fixed" else zoom_interval_min)
    zoom_duration_left = 0

    for idx, file_path in enumerate(source_files):
        file_name = os.path.basename(file_path)
        v_info = video_info_map.get(file_path)
        if not v_info:
            continue

        dur_frames = v_info['duration']
        vid_global_start = global_src_frame
        vid_global_end = vid_global_start + dur_frames
        cut_count = 0

        for seg in cut_segments:
            seg_start = max(seg['in_f'], vid_global_start)
            seg_end = min(seg['out_f'], vid_global_end)
            if seg_start < seg_end:
                clip_in = max(0, seg_start - vid_global_start)
                clip_out = min(dur_frames, seg_end - vid_global_start)
                clip_dur = clip_out - clip_in
                if clip_dur <= 0:
                    continue

                footage_count += 1
                is_zoomed = False

                if enable_zoom:
                    if zoom_freq_mode == "always":
                        is_zoomed = True
                    else:
                        if zoom_duration_left > 0:
                            is_zoomed = True
                            zoom_duration_left -= 1
                            if zoom_duration_left <= 0:
                                if zoom_freq_mode == "fixed":
                                    zoom_countdown = zoom_interval_exact
                                else:
                                    zoom_countdown = zoom_interval_max if (footage_count % 2 == 0) else zoom_interval_min
                        else:
                            zoom_countdown -= 1
                            if zoom_countdown <= 0:
                                is_zoomed = True
                                if zoom_dur_mode == "fixed":
                                    zoom_duration_left = zoom_duration_exact
                                else:
                                    zoom_duration_left = zoom_duration_max if (footage_count % 3 == 0) else zoom_duration_min
                                zoom_duration_left -= 1
                                if zoom_duration_left <= 0:
                                    if zoom_freq_mode == "fixed":
                                        zoom_countdown = zoom_interval_exact
                                    else:
                                        zoom_countdown = zoom_interval_max if (footage_count % 2 == 0) else zoom_interval_min

                editor_scale = scale_zoom_max if is_zoomed else scale_zoom_min if enable_zoom else scale_default
                scale_val = round(editor_scale, 2)
                src_abs_path = os.path.abspath(file_path)

                clip_filters = [{
                    "type": "motion",
                    "scale": scale_val,
                    "x": norm_pos_x if enable_framing else 0.0,
                    "y": norm_pos_y if enable_framing else 0.0,
                    "rotation": rot_setting if enable_framing else 0,
                    "anchor_x": norm_ax if enable_framing else 0.0,
                    "anchor_y": norm_ay if enable_framing else 0.0
                }]

                source_videos_data.append({
                    "id": f"src_{idx}_{cut_count}",
                    "name": f"{file_name}_cut{cut_count+1}",
                    "start": current_timeline_frame,
                    "end": current_timeline_frame + clip_dur,
                    "duration": clip_dur,
                    "in_point": clip_in,
                    "out_point": clip_out,
                    "is_zoom": is_zoomed,
                    "is_first_occurrence": (cut_count == 0),
                    "has_audio": True,
                    "has_video": v_info.get("has_video", True),
                    "linked_audio_id": f"src_{idx}_{cut_count}",
                    "file": {
                        "id": f"f_src_{idx}",
                        "name": file_name,
                        "path": src_abs_path,
                        "width": v_info['width'],
                        "height": v_info['height'],
                        "duration": dur_frames
                    },
                    "filters": clip_filters
                })
                current_timeline_frame += clip_dur
                cut_count += 1
        global_src_frame += dur_frames

    total_sequence_duration = max(current_timeline_frame, 30)

    background_clips: List[dict] = []
    if enable_bg:
        bg_files = scan_folder("background")
        req_bg = settings.get("selected_bg_file")
        actual_bg_file = req_bg if (req_bg and req_bg not in ("None", "Tự động") and req_bg in bg_files) else (bg_files[0] if bg_files else None)
        if actual_bg_file:
            bg_path, bg_uri = resolve_asset_path("background", actual_bg_file)
            if bg_path:
                bg_info = get_video_info(bg_path)
                raw_dur = bg_info['duration'] if bg_info else total_sequence_duration
                bg_eff_dur = profile.get("image_buffer_duration_frames", 864000) if raw_dur <= 1 else max(raw_dur, total_sequence_duration)
                background_clips.append({
                    "id": "bg_layer_0",
                    "name": f"BG: {actual_bg_file}",
                    "start": 0,
                    "end": total_sequence_duration,
                    "duration": total_sequence_duration,
                    "in_point": 0,
                    "out_point": total_sequence_duration,
                    "is_first_occurrence": True,
                    "file": {
                        "id": "f_bg_0",
                        "name": actual_bg_file,
                        "path": bg_path,
                        "duration": bg_eff_dur,
                        "width": bg_info['width'] if bg_info else master_width,
                        "height": bg_info['height'] if bg_info else master_height
                    },
                    "filters": [{"type": "motion", "scale": 100, "x": 0, "y": 0, "rotation": 0, "anchor_x": 0.0, "anchor_y": 0.0}]
                })

    music_clips: List[dict] = []
    if enable_music:
        music_list = scan_folder("music")
        req_music = settings.get("selected_music")
        bgm_name = req_music if (req_music and req_music not in ("None", "Tự động") and req_music in music_list) else (music_list[0] if music_list else None)
        if bgm_name:
            bgm_local, bgm_uri = resolve_asset_path("music", bgm_name)
            if bgm_local:
                bgm_len = get_audio_frames(bgm_local, master_fps)
                if bgm_len > 0:
                    cur_start = 0
                    loop_idx = 0
                    while cur_start < total_sequence_duration:
                        clip_end = min(cur_start + bgm_len, total_sequence_duration)
                        music_clips.append({
                            "id": f"bgm_{loop_idx}",
                            "name": bgm_name,
                            "start": cur_start,
                            "end": clip_end,
                            "path": bgm_local
                        })
                        cur_start += bgm_len
                        loop_idx += 1

    events: List[dict] = []
    if enable_stickers or enable_sfx:
        if events_json_override:
            try:
                events = json.loads(events_json_override)
            except Exception:
                events = []
        elif os.path.exists(config.JSON_INPUT_PATH):
            try:
                with open(config.JSON_INPUT_PATH, 'r', encoding='utf-8') as f:
                    events = json.loads(f.read())
            except Exception:
                events = []

    stickers_data: List[dict] = []
    all_sfx_events: List[dict] = []
    if enable_stickers or enable_sfx:
        sfx_list = scan_folder("sfx") if enable_sfx else []
        selected_stk_folder = settings.get("sticker_folder", "Tất cả (Mặc định)")
        if selected_stk_folder in ("Tất cả (Mặc định)", "Tất cả", "None", ""):
            selected_stk_folder = None

        stickers_list = []
        memes_list = []
        broll_list = []
        all_broll_candidates = []
        if enable_stickers:
            broll_list = scan_folder("broll", subfolder=selected_stk_folder)
            stickers_list = scan_folder("stickers")
            memes_list = scan_folder("memes")
            all_broll_candidates = sorted(list(set(broll_list + stickers_list + memes_list)))
            events = events + _auto_broll_events(events, broll_list, srt_timeline_mapping)

        sfx_min_gap_frames = round(master_fps * sfx_min_gap_sec)

        for idx, event in enumerate(events):
            target_id = event.get('srt_id')
            if target_id not in srt_timeline_mapping:
                continue
            sub_start_f = srt_timeline_mapping[target_id]['start']
            sub_end_f = srt_timeline_mapping[target_id]['end']
            sub_duration_f = max(1, sub_end_f - sub_start_f)
            
            target_stk_dur = sub_duration_f
            actual_stk_end_f = sub_end_f

            if enable_stickers:
                raw_sticker = next((event[k] for k in _OVERLAY_KEYS if event.get(k)), None)
                resolved_stk = (
                    _find_asset_fuzzy("broll", raw_sticker, all_broll_candidates)
                    or _find_asset_fuzzy("stickers", raw_sticker, stickers_list)
                    or _find_asset_fuzzy("memes", raw_sticker, memes_list)
                    or raw_sticker
                )
                if resolved_stk:
                    stk_path, stk_uri = resolve_asset_path("broll", resolved_stk, subfolder=selected_stk_folder)
                    if not stk_path:
                        stk_path, stk_uri = resolve_asset_path("stickers", resolved_stk)
                    if not stk_path:
                        stk_path, stk_uri = resolve_asset_path("memes", resolved_stk)
                    if stk_path:
                        allowed_positions = settings.get("sticker_positions") or ["center"]
                        req_pos = event.get('position')
                        if not req_pos or req_pos not in allowed_positions:
                            req_pos = allowed_positions[len(stickers_data) % len(allowed_positions)]
                        coords = profile["position_map"].get(req_pos, profile["position_map"]["center"])
                        stk_info = get_video_info(stk_path)
                        fps_val = stk_info.get('fps', 30) if stk_info else 30
                        is_animated = bool(stk_info) and stk_info.get('duration', 1) > 1 and fps_val > 0
                        
                        if is_animated:
                            raw_cycle = max(1, round(stk_info['duration'] * master_fps / max(fps_val, 1)))
                            needed = max(1, (target_stk_dur + raw_cycle - 1) // raw_cycle)
                            
                            if needed > 1:
                                nested_sub_clips = []
                                cur_nested_s = 0
                                for loop_i in range(needed):
                                    c_nested_end = min(cur_nested_s + raw_cycle, target_stk_dur)
                                    if c_nested_end <= cur_nested_s:
                                        break
                                    sub_dur = c_nested_end - cur_nested_s
                                    nested_sub_clips.append({
                                        "id": f"stk_sub_{idx}_{loop_i}",
                                        "name": resolved_stk,
                                        "start": cur_nested_s,
                                        "end": c_nested_end,
                                        "duration": sub_dur,
                                        "in_point": 0,
                                        "out_point": sub_dur,
                                        "is_overlay": True,
                                        "is_first_occurrence": (loop_i == 0),
                                        "file": {
                                            "id": f"f_stk_{idx}",
                                            "name": resolved_stk,
                                            "path": stk_path,
                                            "duration": raw_cycle,
                                            "width": stk_info['width'],
                                            "height": stk_info['height']
                                        },
                                        "filters": []
                                    })
                                    cur_nested_s += raw_cycle

                                stickers_data.append({
                                    "id": f"stk_nest_{idx}",
                                    "name": f"Nest_{resolved_stk}",
                                    "start": sub_start_f,
                                    "end": actual_stk_end_f,
                                    "duration": target_stk_dur,
                                    "in_point": 0,
                                    "out_point": target_stk_dur,
                                    "is_overlay": True,
                                    "is_nested": True,
                                    "is_first_occurrence": True,
                                    "nested_sequence": {
                                        "id": f"seq_nest_stk_{idx}",
                                        "name": f"Nest_{resolved_stk}_{idx}",
                                        "duration": target_stk_dur,
                                        "clips": nested_sub_clips
                                    },
                                    "filters": [{"type": "motion", "scale": scale_sticker, "x": coords["x"], "y": coords["y"], "rotation": 0, "anchor_x": 0.0, "anchor_y": 0.0}]
                                })
                            else:
                                stickers_data.append({
                                    "id": f"stk_{idx}",
                                    "name": resolved_stk,
                                    "start": sub_start_f,
                                    "end": actual_stk_end_f,
                                    "duration": target_stk_dur,
                                    "in_point": 0,
                                    "out_point": target_stk_dur,
                                    "is_overlay": True,
                                    "is_nested": False,
                                    "is_first_occurrence": True,
                                    "file": {
                                        "id": f"f_stk_{idx}",
                                        "name": resolved_stk,
                                        "path": stk_path,
                                        "duration": raw_cycle,
                                        "width": stk_info['width'],
                                        "height": stk_info['height']
                                    },
                                    "filters": [{"type": "motion", "scale": scale_sticker, "x": coords["x"], "y": coords["y"], "rotation": 0, "anchor_x": 0.0, "anchor_y": 0.0}]
                                })
                        else:
                            stickers_data.append({
                                "id": f"stk_{idx}",
                                "name": resolved_stk,
                                "start": sub_start_f,
                                "end": actual_stk_end_f,
                                "duration": target_stk_dur,
                                "in_point": 0,
                                "out_point": target_stk_dur,
                                "is_overlay": True,
                                "is_nested": False,
                                "is_first_occurrence": True,
                                "file": {
                                    "id": f"f_stk_{idx}",
                                    "name": resolved_stk,
                                    "path": stk_path,
                                    "duration": profile.get("image_buffer_duration_frames", 864000),
                                    "width": stk_info['width'] if stk_info else master_width,
                                    "height": stk_info['height'] if stk_info else master_height
                                },
                                "filters": [{"type": "motion", "scale": scale_sticker, "x": coords["x"], "y": coords["y"], "rotation": 0, "anchor_x": 0.0, "anchor_y": 0.0}]
                            })

            if enable_sfx:
                req_sfx_in = event.get('sfx_in', event.get('sfx')) if settings.get("enable_sfx_in", True) else None
                req_sfx_center = (event.get('sfx_center') or event.get('sfx_emotion')) if settings.get("enable_sfx_center", True) else None
                req_sfx_out = event.get('sfx_out') if settings.get("enable_sfx_out", True) else None
                s_in_match = _find_asset_fuzzy("sfx", req_sfx_in, sfx_list)
                s_center_match = _find_asset_fuzzy("sfx", req_sfx_center, sfx_list)
                s_out_match = _find_asset_fuzzy("sfx", req_sfx_out, sfx_list)
                last_sound_end = sub_start_f

                if s_in_match:
                    lp, up = resolve_asset_path("sfx", s_in_match)
                    if lp:
                        df = get_audio_frames(lp, master_fps)
                        if df > 0:
                            all_sfx_events.append({"id": f"sfx_{idx}_in", "name": s_in_match, "start": sub_start_f, "end": sub_start_f + df, "path": lp})
                            last_sound_end = sub_start_f + df

                if s_center_match:
                    lp, up = resolve_asset_path("sfx", s_center_match)
                    if lp:
                        df = get_audio_frames(lp, master_fps)
                        if df > 0:
                            c_off = round(sub_duration_f * 0.3) if s_in_match else 0
                            c_s = max(sub_start_f + c_off, last_sound_end + sfx_min_gap_frames if s_in_match else sub_start_f)
                            all_sfx_events.append({"id": f"sfx_{idx}_center", "name": s_center_match, "start": c_s, "end": c_s + df, "path": lp})
                            last_sound_end = max(last_sound_end, c_s + df)

                if s_out_match:
                    lp, up = resolve_asset_path("sfx", s_out_match)
                    if lp:
                        df = get_audio_frames(lp, master_fps)
                        if df > 0:
                            o_s = max(last_sound_end + sfx_min_gap_frames, actual_stk_end_f - round(master_fps * 0.2))
                            all_sfx_events.append({"id": f"sfx_{idx}_out", "name": s_out_match, "start": o_s, "end": o_s + df, "path": lp})

    sticker_tracks_allocated = allocate_tracks(stickers_data) if enable_stickers and stickers_data else []
    sfx_compacted_tracks = allocate_tracks(all_sfx_events) if enable_sfx and all_sfx_events else []

    tracks: List[dict] = []
    for i, stk_t in enumerate(reversed(sticker_tracks_allocated)):
        v_num = len(sticker_tracks_allocated) - i + 2
        tracks.append({"id": f"V{v_num}", "name": f"V{v_num} (Stickers)", "type": "video", "clips": stk_t})
    if not sticker_tracks_allocated:
        tracks.append({"id": "V3", "name": "V3 (Stickers)", "type": "video", "clips": []})

    tracks.append({"id": "V2", "name": "V2 (Main Video)", "type": "video", "clips": source_videos_data})
    tracks.append({"id": "V1", "name": "V1 (Background)", "type": "video", "clips": background_clips})

    tracks.append({"id": "A1", "name": "A1 (Voice Audio)", "type": "audio", "clips": source_videos_data})
    tracks.append({"id": "A2", "name": "A2 (Music BGM)", "type": "audio", "clips": music_clips})

    current_audio_idx = 3
    for trk in sfx_compacted_tracks:
        tracks.append({"id": f"A{current_audio_idx}", "name": f"A{current_audio_idx} (SFX)", "type": "audio", "clips": trk})
        current_audio_idx += 1
    if current_audio_idx == 3:
        tracks.append({"id": "A3", "name": "A3 (SFX)", "type": "audio", "clips": []})

    retimed_subs_list = [
        {"id": s_id, "start": m_data["start"], "end": m_data["end"], "text": m_data.get("text", "")}
        for s_id, m_data in sorted(srt_timeline_mapping.items(), key=lambda x: x[1]["start"])
    ]

    state = {
        "fps": master_fps,
        "total_duration": total_sequence_duration,
        "master_width": master_width,
        "master_height": master_height,
        "cut_source": cut_source,
        "cut_metrics": cut_metrics,
        "retimed_subtitles": retimed_subs_list,
        "tracks": tracks
    }
    return state, json.dumps(state, ensure_ascii=False)


def convert_state_to_xml_context(state_json_str: Any) -> dict:
    state = json.loads(state_json_str) if isinstance(state_json_str, str) else state_json_str
    source_videos = []
    background_track = []
    sticker_tracks = []
    custom_video_tracks = []
    music_track = []
    sfx_tracks = []

    for tr in state.get("tracks", []):
        if tr["type"] == "video":
            if tr["id"] == "V1" or "Background" in tr["name"]:
                background_track = tr["clips"]
            elif tr["id"] == "V2" or "Main Video" in tr["name"]:
                source_videos = tr["clips"]
            elif "Sticker" in tr["name"] or tr["id"].startswith("V"):
                if tr["clips"]:
                    sticker_tracks.append(tr["clips"])
            else:
                if tr["clips"]:
                    custom_video_tracks.append(tr["clips"])
        elif tr["type"] == "audio":
            if tr["id"] == "A2" or "Music" in tr["name"]:
                music_track = tr["clips"]
            elif tr["id"] != "A1":
                if tr["clips"]:
                    sfx_tracks.append(tr["clips"])

    return {
        "fps": state.get("fps", 30),
        "total_duration": state.get("total_duration", 600),
        "master_width": state.get("master_width", 1080),
        "master_height": state.get("master_height", 1920),
        "background_track": background_track,
        "source_videos": source_videos,
        "sticker_tracks": sticker_tracks,
        "custom_video_tracks": custom_video_tracks,
        "music_track": music_track,
        "sfx_tracks": sfx_tracks
    }
