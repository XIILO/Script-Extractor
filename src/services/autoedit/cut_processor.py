# -*- coding: utf-8 -*-
"""
Động cơ cắt ghép thông minh (Smart Trim), tách khỏi timeline_engine để dễ đọc và có snapshot hồi quy riêng.

Thuần dữ liệu: chỉ nhận danh sách phụ đề + thông số, không đọc/ghi tệp, không Qt.
Toạ độ tính bằng FRAME (không phải ms/giây).
"""
from __future__ import annotations

from typing import Dict, List, Tuple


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
