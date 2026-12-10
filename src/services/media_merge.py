# -*- coding: utf-8 -*-
"""
Xuất media GỘP theo vùng In/Out: nhiều clip video / nhiều file âm thanh trong vùng -> MỘT tệp đúng giờ timeline.

Không phụ thuộc Qt (chạy trong worker thread, dùng được từ CLI). Hai đường:
  - NHANH + KHÔNG MẤT CHẤT LƯỢNG (copy_plan / _copy_concat): các clip xếp khít, cùng codec/độ phân giải/fps, dùng nguyên
    clip (hoặc cắt đúng keyframe) -> chỉ nối gói tin, không giải mã lại: vài giây cho cả giờ phim, đúng từng bit.
  - CHÍNH XÁC MỌI TRƯỜNG HỢP (dựng lại): khi có chồng lớp, khe trống, đổi tốc độ, khác thông số hoặc mép vùng cắt giữa GOP:
  - Âm thanh: mọi clip nghe được (track không tắt tiếng) được cộng vào một bộ đệm 48kHz stereo đặt đúng vị trí timeline,
    chỗ trống là im lặng, clip đổi tốc độ được co giãn giữ cao độ (WSOLA). Bộ đệm nằm trên đĩa (memmap) nên vùng dài
    hàng giờ vẫn không tốn RAM.
  - Video: mỗi khung hình lấy từ clip nằm TRÊN CÙNG ở thời điểm đó (V2 đè V1; cùng track thì clip bắt đầu muộn hơn),
    chỗ không có clip là màn đen, giữ tỷ lệ hình bằng viền đen. Đầu ra H.264 + AAC (MP4/MOV) .
Job là dict của timeline_mapping.media_export_jobs(): path, s, e (giờ media, ms), g1, g2 (giờ timeline, ms), speed, probe.
"""
from __future__ import annotations

import os
import tempfile
import wave
from fractions import Fraction
from typing import Callable, Optional

import numpy as np

from src.core.logger import logger

try:
    import av  # pyright: ignore[reportMissingImports]
except Exception:  # pragma: no cover
    av = None

SR = 48000                 # Tần số mẫu đầu ra
CH = 2                     # Stereo
BLOCK = SR * 5             # Số mẫu mỗi khối khi ghi
_SEEK_SLACK_MS = 300

JobFn = Callable[[dict], object]
Progress = Callable[[float, str], None]


# ======================================================================
# Biên vùng
# ======================================================================
def merged_bounds(jobs: list[dict], in_ms: Optional[int], out_ms: Optional[int]) -> tuple[int, int]:
    """Gốc 0 của tệp gộp: điểm In nếu có vùng In/Out, ngược lại là đầu clip sớm nhất."""
    if in_ms is not None and out_ms is not None:
        return int(in_ms), int(out_ms)
    return min(int(j["g1"]) for j in jobs), max(int(j["g2"]) for j in jobs)


# ======================================================================
# Âm thanh
# ======================================================================
class _MixBuffer:
    """Bộ đệm float32 stereo trên đĩa; cộng chồng các clip vào đúng vị trí mẫu."""

    def __init__(self, n_samples: int):
        self.n = max(1, int(n_samples))
        fd, self.path = tempfile.mkstemp(prefix="merge_mix_", suffix=".f32")
        os.close(fd)
        self.arr = np.memmap(self.path, dtype=np.float32, mode="w+", shape=(self.n, CH))

    def add(self, start: int, data: np.ndarray) -> None:
        if start < 0:
            data = data[-start:]
            start = 0
        end = min(self.n, start + len(data))
        if end > start:
            self.arr[start:end] += data[: end - start]

    def blocks(self):
        for a in range(0, self.n, BLOCK):
            yield np.clip(self.arr[a:a + BLOCK], -1.0, 1.0)

    def close(self) -> None:
        try:
            del self.arr
        except Exception:
            pass
        try:
            os.remove(self.path)
        except OSError:
            pass


def _iter_audio(path: str, s_ms: int, e_ms: int):
    """Giải mã [s_ms, e_ms) của file thành các khối (offset mẫu từ s_ms, float32 (n,2)) ở 48kHz stereo."""
    want0, want1 = int(round(s_ms * SR / 1000)), int(round(e_ms * SR / 1000))
    with av.open(path) as ct:
        st = next((x for x in ct.streams if x.type == "audio"), None)
        if st is None:
            return
        try:
            ct.seek(max(0, int((s_ms - _SEEK_SLACK_MS) * 1000)), backward=True)
        except Exception:
            pass
        res = av.AudioResampler(format="fltp", layout="stereo", rate=SR)
        cur = None

        def _emit(rf):
            nonlocal cur
            arr = rf.to_ndarray().T
            a, b = cur, cur + len(arr)
            cur = b
            if b <= want0:
                return None
            if a >= want1:
                return False
            lo, hi = max(a, want0) - a, min(b, want1) - a
            return max(a, want0) - want0, np.ascontiguousarray(arr[lo:hi], dtype=np.float32)

        for frame in ct.decode(st):
            if cur is None:
                cur = int(round((frame.time if frame.time is not None else s_ms / 1000.0) * SR))
            for rf in res.resample(frame):
                out = _emit(rf)
                if out is False:
                    return
                if out is not None:
                    yield out
        if cur is not None:
            for rf in res.resample(None):
                out = _emit(rf)
                if out is False:
                    return
                if out is not None:
                    yield out


def _stretch_stereo(seg: np.ndarray, speed: float) -> np.ndarray:
    from src.audio.time_stretch import wsola_stretch
    chans = []
    for c in range(CH):
        pcm = (np.clip(seg[:, c], -1.0, 1.0) * 32767.0).astype(np.int16)
        chans.append(wsola_stretch(pcm, speed, SR).astype(np.float32) / 32767.0)
    n = min(len(c) for c in chans)
    return np.stack([c[:n] for c in chans], axis=1)


def mix_audio(jobs: list[dict], t0: int, t1: int, audible: Optional[JobFn] = None,
              progress: Optional[Progress] = None) -> _MixBuffer:
    buf = _MixBuffer(int(round((t1 - t0) * SR / 1000)))
    todo = [j for j in jobs if (j.get("probe") or {}).get("has_audio") and (audible is None or audible(j))]
    for i, j in enumerate(todo):
        off = int(round((int(j["g1"]) - t0) * SR / 1000))
        speed = float(j.get("speed", 1.0) or 1.0)
        try:
            if abs(speed - 1.0) < 1e-3:
                for rel, data in _iter_audio(j["path"], int(j["s"]), int(j["e"])):
                    buf.add(off + rel, data)
            else:
                parts = list(_iter_audio(j["path"], int(j["s"]), int(j["e"])))
                if parts:
                    seg = np.zeros((int(round((int(j["e"]) - int(j["s"])) * SR / 1000)), CH), dtype=np.float32)
                    for rel, data in parts:
                        seg[rel:rel + len(data)] = data[: max(0, len(seg) - rel)]
                    buf.add(off, _stretch_stereo(seg, speed))
        except Exception as ex:
            logger.warning(f"[MergeExport] Bỏ qua audio '{os.path.basename(j['path'])}': {ex}")
        if progress:
            progress(0.05 + 0.35 * (i + 1) / max(1, len(todo)), "Đang trộn âm thanh...")
    return buf


class _AudioEncoder:
    def __init__(self, container, codec: str, bitrate: int = 192_000):
        self.ct = container
        self.st = container.add_stream(codec, rate=SR)
        self.st.layout = "stereo"
        self.st.bit_rate = bitrate
        self.pts = 0

    def feed(self, blk: np.ndarray) -> None:
        frame = av.AudioFrame.from_ndarray(np.ascontiguousarray(blk.T, dtype=np.float32), format="fltp", layout="stereo")
        frame.sample_rate = SR
        frame.pts = self.pts
        self.pts += blk.shape[0]
        for pkt in self.st.encode(frame):
            self.ct.mux(pkt)

    def flush(self) -> None:
        for pkt in self.st.encode(None):
            self.ct.mux(pkt)


def _write_wav(buf: _MixBuffer, dst: str, progress: Optional[Progress]) -> None:
    done = 0
    with wave.open(dst, "wb") as w:
        w.setnchannels(CH)
        w.setsampwidth(2)
        w.setframerate(SR)
        for blk in buf.blocks():
            w.writeframes((blk * 32767.0).astype("<i2").tobytes())
            done += len(blk)
            if progress:
                progress(0.4 + 0.6 * done / buf.n, "Đang ghi WAV...")


def _write_encoded_audio(buf: _MixBuffer, dst: str, codec: str, progress: Optional[Progress]) -> None:
    with av.open(dst, "w") as ct:
        enc = _AudioEncoder(ct, codec)
        done = 0
        for blk in buf.blocks():
            enc.feed(blk)
            done += len(blk)
            if progress:
                progress(0.4 + 0.6 * done / buf.n, "Đang mã hoá âm thanh...")
        enc.flush()


# ======================================================================
# Video
# ======================================================================
class _VideoReader:
    """Đọc tuần tự: frame_at(t) trả khung hình mới nhất có thời gian <= t (t chỉ tăng; nhảy xa thì seek lại)."""

    def __init__(self, path: str, start_s: float):
        self.path = path
        self.ct = av.open(path)
        self.st = next(x for x in self.ct.streams if x.type == "video")
        self.st.thread_type = "AUTO"
        self.cur = self.nxt = None
        self.last_t = None
        self._seek(start_s)

    def _seek(self, t_s: float) -> None:
        try:
            self.ct.seek(int(max(0.0, t_s) / self.st.time_base), stream=self.st, backward=True)
        except Exception:
            pass
        self.it = self.ct.decode(self.st)
        self.cur = self.nxt = None

    def frame_at(self, t_s: float):
        if self.last_t is not None and t_s - self.last_t > 5.0:
            self._seek(t_s)
        self.last_t = t_s
        while True:
            if self.nxt is None:
                try:
                    self.nxt = next(self.it)
                except StopIteration:
                    break
            if (self.nxt.time or 0.0) <= t_s + 1e-4:
                self.cur, self.nxt = self.nxt, None
            else:
                break
        return self.cur if self.cur is not None else self.nxt

    def close(self) -> None:
        try:
            self.ct.close()
        except Exception:
            pass


_ENCODER_CACHE: dict = {}


def pick_h264_encoder() -> str:
    """Encoder H.264 nhanh nhất mở được trên máy này: NVENC > QSV > AMF > libx264 (thử mở thật, cache kết quả)."""
    if "name" not in _ENCODER_CACHE:
        chosen = "libx264"
        for name in ("h264_nvenc", "h264_qsv", "h264_amf", "libx264"):
            try:
                c = av.CodecContext.create(name, "w")
                c.width, c.height, c.pix_fmt = 1280, 720, "yuv420p"
                c.time_base, c.framerate, c.bit_rate = Fraction(1, 30), Fraction(30, 1), 8_000_000
                c.open()
                chosen = name
                break
            except Exception:
                continue
        _ENCODER_CACHE["name"] = chosen
    return _ENCODER_CACHE["name"]


def _encoder_options(name: str, W: int, H: int) -> dict:
    if name == "h264_nvenc":
        return {"preset": "p4", "rc": "vbr", "cq": "19", "b": "0"}
    if name == "libx264":
        return {"crf": "18", "preset": "veryfast"}
    return {}


def _to_yuv(frame, W: int, H: int):
    """Khung hình -> yuv420p đúng WxH. Cùng tỷ lệ thì chỉ scale (không qua RGB, nhanh nhiều lần); khác tỷ lệ thì viền đen."""
    if abs(frame.width * H - frame.height * W) <= max(frame.width, frame.height):
        return frame.reformat(width=W, height=H, format="yuv420p")
    return av.VideoFrame.from_ndarray(_canvas(frame, W, H), format="rgb24").reformat(format="yuv420p")


def _canvas(frame, W: int, H: int) -> np.ndarray:
    scale = min(W / frame.width, H / frame.height)
    w, h = max(2, int(frame.width * scale) // 2 * 2), max(2, int(frame.height * scale) // 2 * 2)
    img = frame.to_ndarray(width=w, height=h, format="rgb24")
    if (w, h) == (W, H):
        return img
    out = np.zeros((H, W, 3), dtype=np.uint8)
    y, x = (H - h) // 2, (W - w) // 2
    out[y:y + h, x:x + w] = img
    return out


def _video_segments(vjobs: list[dict], t0: int, t1: int, layer_of: JobFn) -> list[tuple[int, int, Optional[dict]]]:
    cuts = sorted({t0, t1, *[min(max(int(j[k]), t0), t1) for j in vjobs for k in ("g1", "g2")]})
    segs: list[tuple[int, int, Optional[dict]]] = []
    for a, b in zip(cuts, cuts[1:]):
        if b <= a:
            continue
        cand = [j for j in vjobs if int(j["g1"]) <= a < int(j["g2"])]
        top = max(cand, key=lambda j: (layer_of(j), int(j["g1"]))) if cand else None
        if segs and segs[-1][2] is top:
            segs[-1] = (segs[-1][0], b, top)
        else:
            segs.append((a, b, top))
    return segs


def _source_video_info(path: str) -> tuple[int, int, float]:
    with av.open(path) as ct:
        st = next(x for x in ct.streams if x.type == "video")
        fps = float(st.average_rate or st.guessed_rate or 30)
        return st.codec_context.width, st.codec_context.height, fps


def _render_video(vjobs: list[dict], buf: Optional[_MixBuffer], dst: str, t0: int, t1: int,
                  layer_of: JobFn, progress: Optional[Progress]) -> None:
    first = max(vjobs, key=lambda j: (layer_of(j), -int(j["g1"])))
    W, H, fps = _source_video_info(first["path"])
    W, H = max(2, W // 2 * 2), max(2, H // 2 * 2)
    fps = min(60.0, max(12.0, fps))
    rate = Fraction(round(fps * 1000), 1000).limit_denominator(1001)
    segs = _video_segments(vjobs, t0, t1, layer_of)
    n_frames = max(1, int((t1 - t0) / 1000.0 * float(rate)))

    ext = os.path.splitext(dst)[1].lower()
    with av.open(dst, "w", options={"movflags": "+faststart"} if ext in (".mp4", ".mov", ".m4v") else {}) as ct:
        enc_name = pick_h264_encoder()
        try:
            vs = ct.add_stream(enc_name, rate=rate)
            vs.options = _encoder_options(enc_name, W, H)
            if enc_name != "libx264":
                vs.bit_rate = int(max(4e6, 14e6 * W * H / (1920 * 1080)))
        except Exception:
            vs = ct.add_stream("mpeg4", rate=rate)
        vs.width, vs.height, vs.pix_fmt = W, H, "yuv420p"
        vs.thread_type = "AUTO"
        aenc = _AudioEncoder(ct, "aac") if buf is not None else None

        readers: dict[int, _VideoReader] = {}
        black = av.VideoFrame.from_ndarray(np.zeros((H, W, 3), dtype=np.uint8), format="rgb24").reformat(format="yuv420p")
        seg_i = 0
        audio_iter = buf.blocks() if buf is not None else None
        fps_i = max(1, int(round(float(rate))))
        try:
            for i in range(n_frames):
                t = t0 + i * 1000.0 / float(rate)
                while seg_i < len(segs) - 1 and t >= segs[seg_i][1]:
                    seg_i += 1
                job = segs[seg_i][2] if segs and segs[seg_i][0] <= t < segs[seg_i][1] else None
                vf = black
                if job is not None:
                    rd = readers.get(id(job))
                    if rd is None:
                        rd = readers[id(job)] = _VideoReader(job["path"], int(job["s"]) / 1000.0)
                    m_s = (int(job["s"]) + (t - int(job["g1"])) * float(job.get("speed", 1.0) or 1.0)) / 1000.0
                    fr = rd.frame_at(m_s)
                    if fr is not None:
                        vf = _to_yuv(fr, W, H)
                vf.pts = i
                vf.time_base = 1 / rate
                for pkt in vs.encode(vf):
                    ct.mux(pkt)
                if aenc is not None and (i + 1) % fps_i == 0:   # xen kẽ ~1 giây âm thanh mỗi giây hình
                    for blk in _take_audio(audio_iter, SR):
                        aenc.feed(blk)
                if progress and i % 30 == 0:
                    progress(0.4 + 0.6 * i / n_frames, "Đang dựng video...")
            for pkt in vs.encode(None):
                ct.mux(pkt)
            if aenc is not None:
                for blk in _take_audio(audio_iter, None):
                    aenc.feed(blk)
                aenc.flush()
        finally:
            for rd in readers.values():
                rd.close()


def _take_audio(it, n: Optional[int]):
    """Lấy ~n mẫu kế tiếp từ iterator khối (None = hết)."""
    got = 0
    while n is None or got < n:
        try:
            blk = next(it)
        except StopIteration:
            return
        got += len(blk)
        yield blk


# ======================================================================
# Đường NHANH: nối gói tin (không giải mã / mã hoá lại)
# ======================================================================
_COPY_TOL_MS = 60                       # Sai số cho "xếp khít" / "đúng mép clip" (~1.5 khung hình)
_MP4_VIDEO = {"h264", "hevc", "mpeg4", "av1"}
_MP4_AUDIO = {"aac", "mp3", "ac3", "alac"}
_TS = Fraction(1, 90000)


def _stream_signature(path: str) -> Optional[tuple]:
    """(video, audio): các thông số bắt buộc giống nhau thì mới nối gói tin được."""
    try:
        with av.open(path) as ct:
            v = next((x for x in ct.streams if x.type == "video"), None)
            a = next((x for x in ct.streams if x.type == "audio"), None)
            vsig = (v.codec_context.name, v.codec_context.width, v.codec_context.height,
                    v.codec_context.pix_fmt, round(float(v.average_rate or 0), 2)) if v else None
            asig = (a.codec_context.name, a.codec_context.sample_rate, a.codec_context.layout.name) if a else None
            return vsig, asig
    except Exception:
        return None


def _keyframe_start(path: str, s_ms: int) -> Optional[float]:
    """Giờ (giây) của keyframe mà việc cắt tại s_ms sẽ bắt đầu; None nếu s_ms không nằm đúng keyframe."""
    if s_ms <= _COPY_TOL_MS:
        return 0.0
    try:
        with av.open(path) as ct:
            v = next(x for x in ct.streams if x.type == "video")
            ct.seek(int(s_ms / 1000.0 / v.time_base), stream=v, backward=True)
            for pkt in ct.demux(v):
                if pkt.dts is None or pkt.pts is None:
                    continue
                if pkt.is_keyframe:
                    kt = float(pkt.pts * v.time_base)
                    return kt if abs(s_ms / 1000.0 - kt) * 1000.0 <= _COPY_TOL_MS else None
    except Exception:
        return None
    return None


def copy_plan(jobs: list[dict], mode: str, dst: str, t0: int, t1: int,
              audible: Optional[JobFn] = None, layer_of: Optional[JobFn] = None) -> Optional[list[dict]]:
    """
    Danh sách job (đã xếp theo thời gian, kèm "kt" = giờ keyframe bắt đầu) nếu có thể NỐI GÓI TIN mà vẫn chính xác;
    None nếu phải dựng lại. Điều kiện: chỉ video(+audio) xếp khít không chồng/khe, tốc độ 1, cùng codec & thông số,
    mỗi clip dùng trọn đến cuối và mép đầu rơi đúng keyframe (hoặc đầu clip), codec hợp với đuôi tệp.
    """
    if mode not in ("media_copy", "video_only") or not jobs:
        return None
    layer_fn = layer_of or (lambda j: 0)
    plan = sorted(jobs, key=lambda j: int(j["g1"]))
    keep_audio = mode == "media_copy"
    ext = os.path.splitext(dst)[1].lower()
    mp4_like = ext in (".mp4", ".mov", ".m4v")
    if ext not in (".mp4", ".mov", ".m4v", ".mkv"):
        return None
    sig0 = None
    for j in plan:
        probe = j.get("probe") or {}
        if not probe.get("has_video") or layer_fn(j) is None or abs(float(j.get("speed", 1.0) or 1.0) - 1.0) > 1e-3:
            return None
        if keep_audio and (not probe.get("has_audio") or (audible is not None and not audible(j))):
            return None
        sig = _stream_signature(j["path"])
        if sig is None or sig[0] is None or (keep_audio and sig[1] is None):
            return None
        sig = (sig[0], sig[1] if keep_audio else None)
        if sig0 is None:
            sig0 = sig
            if mp4_like and (sig[0][0] not in _MP4_VIDEO or (keep_audio and sig[1][0] not in _MP4_AUDIO)):
                return None
        elif sig != sig0:
            return None
    if abs(int(plan[0]["g1"]) - t0) > _COPY_TOL_MS or abs(int(plan[-1]["g2"]) - t1) > _COPY_TOL_MS:
        return None
    for a, b in zip(plan, plan[1:]):
        if abs(int(b["g1"]) - int(a["g2"])) > _COPY_TOL_MS:
            return None
    out: list[dict] = []
    for j in plan:
        dur = int((j.get("probe") or {}).get("duration_ms", 0) or 0)
        if dur <= 0 or int(j["e"]) < dur - _COPY_TOL_MS:
            return None                       # mép cuối cắt giữa clip: gói tin B/P phía sau không cắt sạch được
        kt = _keyframe_start(j["path"], int(j["s"]))
        if kt is None:
            return None                       # mép đầu không rơi đúng keyframe: muốn chính xác phải dựng lại
        out.append({**j, "kt": kt})
    return out


def _copy_concat(plan: list[dict], mode: str, dst: str, progress: Optional[Progress]) -> None:
    keep_audio = mode == "media_copy"
    ext = os.path.splitext(dst)[1].lower()
    with av.open(dst, "w", options={"movflags": "+faststart"} if ext in (".mp4", ".mov", ".m4v") else {}) as out:
        with av.open(plan[0]["path"]) as first:
            v0 = next(x for x in first.streams if x.type == "video")
            a0 = next((x for x in first.streams if x.type == "audio"), None) if keep_audio else None
            vout = out.add_stream_from_template(v0)
            aout = out.add_stream_from_template(a0) if a0 is not None else None
        offset = 0.0
        for n, j in enumerate(plan):
            start_s = float(j["kt"])
            vend = aend = 0.0
            with av.open(j["path"]) as ct:
                v = next(x for x in ct.streams if x.type == "video")
                a = next((x for x in ct.streams if x.type == "audio"), None) if aout is not None else None
                if start_s > 0:
                    ct.seek(int(start_s / v.time_base), stream=v, backward=True)
                for pkt in ct.demux(*([v] + ([a] if a is not None else []))):
                    if pkt.dts is None:
                        continue
                    st = pkt.stream
                    tb = st.time_base
                    pts_s = float((pkt.pts if pkt.pts is not None else pkt.dts) * tb)
                    if pts_s < start_s - 1e-4:
                        continue              # gói audio / B-frame mở GOP nằm trước điểm bắt đầu
                    dts_s = float(pkt.dts * tb)
                    dur_s = float(pkt.duration * tb) if pkt.duration else 0.0
                    if st.type == "video":
                        vend = max(vend, pts_s - start_s + dur_s)
                        pkt.stream = vout
                    else:
                        aend = max(aend, pts_s - start_s + dur_s)
                        pkt.stream = aout
                    pkt.time_base = _TS
                    pkt.pts = int(round((pts_s - start_s + offset) * 90000))
                    pkt.dts = int(round((dts_s - start_s + offset) * 90000))
                    pkt.duration = int(round(dur_s * 90000))
                    out.mux(pkt)
            offset += max(vend, aend)         # cả hai luồng dời cùng một mốc nên hình/tiếng không trôi lệch qua chỗ nối
            if progress:
                progress((n + 1) / len(plan), "Đang nối clip (không dựng lại)...")


# ======================================================================
# Cổng vào
# ======================================================================
def export_merged(
    jobs: list[dict],
    mode: str,
    dst: str,
    in_ms: Optional[int] = None,
    out_ms: Optional[int] = None,
    audible: Optional[JobFn] = None,
    layer_of: Optional[JobFn] = None,
    progress: Optional[Progress] = None,
) -> tuple[bool, str, dict]:
    """
    Gộp `jobs` thành MỘT tệp `dst`. mode: media_copy (hình + tiếng) | video_only | audio_wav | audio_mp3 | audio_copy
    (audio_copy khi gộp không thể sao chép gói tin nên ghi WAV; đuôi .wav do bên gọi đặt). layer_of(job) -> thứ tự
    lớp video (lớn = nằm trên) hoặc None nếu clip không đóng góp hình (track bị ẩn / không có video).
    Trả về (ok, dst | lỗi, info{t0, t1, duration_ms}).
    """
    if av is None:
        return False, "Thiếu thư viện PyAV để xuất bản gộp.", {}
    if not jobs:
        return False, "Không có clip nào để gộp.", {}
    t0, t1 = merged_bounds(jobs, in_ms, out_ms)
    if t1 <= t0:
        return False, "Khoảng In/Out không hợp lệ (Out phải lớn hơn In).", {}
    layer_fn = layer_of or (lambda j: 0)
    info = {"t0": t0, "t1": t1, "duration_ms": t1 - t0}
    for j in jobs:
        if os.path.normcase(os.path.abspath(j["path"])) == os.path.normcase(os.path.abspath(dst)):
            return False, "Không thể ghi đè lên tệp media nguồn. Hãy chọn tên khác.", info
    os.makedirs(os.path.dirname(os.path.abspath(dst)) or ".", exist_ok=True)

    want_video = mode in ("media_copy", "video_only")
    vjobs = [j for j in jobs if want_video and (j.get("probe") or {}).get("has_video") and layer_fn(j) is not None]
    if want_video and not vjobs:
        return False, "Không có clip video hiển thị trong vùng đã chọn.", info

    # Đường nhanh: nối gói tin khi đủ điều kiện chính xác; lỗi bất kỳ thì rơi xuống dựng lại.
    try:
        plan = copy_plan(jobs, mode, dst, t0, t1, audible, layer_fn)
        if plan:
            _copy_concat(plan, mode, dst, progress)
            info["method"] = "copy"
            if progress:
                progress(1.0, "Hoàn tất")
            return True, dst, info
    except Exception as ex:
        logger.warning(f"[MergeExport] Nối gói tin không được ({ex}), chuyển sang dựng lại.")
        try:
            os.remove(dst)
        except OSError:
            pass
    info["method"] = "reencode"

    buf: Optional[_MixBuffer] = None
    try:
        if progress:
            progress(0.02, "Đang chuẩn bị...")
        if mode != "video_only":
            buf = mix_audio(jobs, t0, t1, audible, progress)
        if want_video:
            _render_video(vjobs, buf, dst, t0, t1, layer_fn, progress)
        elif mode == "audio_mp3":
            _write_encoded_audio(buf, dst, "libmp3lame", progress)
        else:
            _write_wav(buf, dst, progress)
        if progress:
            progress(1.0, "Hoàn tất")
        return True, dst, info
    except Exception as ex:
        logger.error(f"[MergeExport] Lỗi xuất gộp: {ex}", exc_info=True)
        try:
            os.remove(dst)
        except OSError:
            pass
        return False, f"Lỗi xuất gộp: {ex}", info
    finally:
        if buf is not None:
            buf.close()
