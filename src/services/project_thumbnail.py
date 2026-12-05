# -*- coding: utf-8 -*-
"""
Trích xuất và cache bất đồng bộ ảnh thu nhỏ (thumbnail) cho thẻ dự án trên WelcomeDashboard.
- Lưu cache `.jpg` trên đĩa và QPixmap trong RAM theo (đường dẫn, mtime) để mở lại trang chủ không giật lag.
- Chạy giải mã PyAV trong QThreadPool nền (0ms chặn luồng UI 120Hz).
"""
from __future__ import annotations

import hashlib
import os
import tempfile
import threading
import av

from PySide6.QtCore import QObject, QRunnable, QStandardPaths, QThreadPool, Qt, Signal
from PySide6.QtGui import QImage, QPixmap

THUMB_W = 320
THUMB_H = 180


def _cache_dir() -> str:
    base = QStandardPaths.writableLocation(QStandardPaths.CacheLocation)
    if not base:
        base = os.path.join(tempfile.gettempdir(), "ScriptExtractorStudio")
    path = os.path.join(base, "project_thumbs")
    os.makedirs(path, exist_ok=True)
    return path


def _cache_key(media_path: str) -> tuple[str, int] | None:
    try:
        abs_p = os.path.abspath(media_path)
        st = os.stat(abs_p)
        mtime_ns = int(getattr(st, "st_mtime_ns", int(st.st_mtime * 1e9)))
        return os.path.normcase(abs_p), mtime_ns
    except OSError:
        return None


def _disk_cache_path(norm_path: str, mtime_ns: int, w: int = THUMB_W, h: int = THUMB_H) -> str:
    digest = hashlib.sha1(f"{norm_path}|{mtime_ns}|{w}x{h}".encode("utf-8", errors="ignore")).hexdigest()
    return os.path.join(_cache_dir(), f"{digest}.jpg")


def _crop_center_16_9(img: QImage, w: int = THUMB_W, h: int = THUMB_H) -> QImage:
    scaled = img.scaled(w, h, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
    x = max(0, (scaled.width() - w) // 2)
    y = max(0, (scaled.height() - h) // 2)
    return scaled.copy(x, y, min(w, scaled.width()), min(h, scaled.height()))


def extract_video_thumbnail_image(media_path: str, target_w: int = THUMB_W, target_h: int = THUMB_H) -> QImage | None:
    """Giải mã đúng 1 khung hình đại diện từ tệp video bằng PyAV, tỷ lệ 16:9."""
    if not media_path or not os.path.isfile(media_path):
        return None
    try:
        with av.open(media_path) as container:
            v_streams = [s for s in container.streams if s.type == "video"]
            if not v_streams:
                return None
            stream = v_streams[0]
            # Chỉ giải mã 1 khung nên giữ single-thread: thread_type="AUTO" với HEVC dễ treo deadlock FFmpeg khi đóng sớm

            # Nhảy vào khoảng 12% clip (tối đa 3.5s) để tránh khung đen đầu video; nếu lỗi thì đọc từ đầu
            dur_sec = 0.0
            if stream.duration and stream.time_base:
                dur_sec = float(stream.duration * stream.time_base)
            elif container.duration:
                dur_sec = float(container.duration) / 1_000_000.0
            if dur_sec >= 1.2 and stream.time_base:
                seek_sec = min(3.5, max(0.4, dur_sec * 0.12))
                try:
                    pts = int(seek_sec / float(stream.time_base))
                    container.seek(pts, stream=stream, any_frame=False, backward=True)
                except Exception:
                    pass

            frame = None
            for pkt_frame in container.decode(stream):
                frame = pkt_frame
                break

            if frame is None:
                try:
                    container.seek(0)
                    for pkt_frame in container.decode(stream):
                        frame = pkt_frame
                        break
                except Exception:
                    return None

            if frame is None:
                return None

            rgb = frame.to_rgb()
            arr = rgb.to_ndarray()
            fh, fw, _ch = arr.shape
            raw_img = QImage(arr.data, fw, fh, int(arr.strides[0]), QImage.Format_RGB888).copy()
            return _crop_center_16_9(raw_img, target_w, target_h)
    except Exception:
        return None


class _ThumbSignals(QObject):
    ready = Signal(str, str, str)  # (media_path, str(mtime_ns), jpg_path)


class _ThumbTask(QRunnable):
    def __init__(self, media_path: str, mtime_ns: int, jpg_path: str, signals: _ThumbSignals):
        super().__init__()
        self.media_path = media_path
        self.mtime_ns = mtime_ns
        self.jpg_path = jpg_path
        self.signals = signals

    def run(self):
        img = extract_video_thumbnail_image(self.media_path)
        mtime_str = str(self.mtime_ns)
        if img is None or img.isNull():
            self.signals.ready.emit(self.media_path, mtime_str, "")
            return
        tmp = f"{self.jpg_path}.{os.getpid()}.{threading.get_ident()}.tmp.jpg"
        try:
            if img.save(tmp, "JPG", 88):
                os.replace(tmp, self.jpg_path)
                self.signals.ready.emit(self.media_path, mtime_str, self.jpg_path)
                return
        except OSError:
            pass
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        self.signals.ready.emit(self.media_path, mtime_str, "")


class ProjectThumbnailLoader(QObject):
    """Quản lý nạp thumbnail 16:9 không chặn UI cho thẻ dự án."""
    thumbnail_ready = Signal(str, QPixmap)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._mem_cache: dict[tuple[str, int], QPixmap] = {}
        self._inflight: set[tuple[str, int]] = set()
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(2)
        self._signals = _ThumbSignals(self)
        self._signals.ready.connect(self._on_task_done)

    def get_cached(self, media_path: str) -> QPixmap | None:
        ck = _cache_key(media_path)
        if ck is None:
            return None
        if ck in self._mem_cache:
            return self._mem_cache[ck]
        jpg = _disk_cache_path(ck[0], ck[1])
        if os.path.isfile(jpg):
            pix = QPixmap(jpg)
            if not pix.isNull():
                self._store(ck, pix)
                return pix
        return None

    def request(self, media_path: str) -> QPixmap | None:
        pix = self.get_cached(media_path)
        if pix is not None:
            return pix
        ck = _cache_key(media_path)
        if ck is None or ck in self._inflight:
            return None
        self._inflight.add(ck)
        jpg = _disk_cache_path(ck[0], ck[1])
        self._pool.start(_ThumbTask(media_path, ck[1], jpg, self._signals))
        return None

    def _store(self, ck: tuple[str, int], pix: QPixmap):
        if len(self._mem_cache) > 96:
            self._mem_cache.clear()
        self._mem_cache[ck] = pix

    def _on_task_done(self, media_path: str, mtime_ns_str: str, jpg_path: str):
        norm = os.path.normcase(os.path.abspath(media_path))
        ck = (norm, int(mtime_ns_str))
        self._inflight.discard(ck)
        if not jpg_path or not os.path.isfile(jpg_path):
            return
        pix = QPixmap(jpg_path)
        if not pix.isNull():
            self._store(ck, pix)
            self.thumbnail_ready.emit(media_path, pix)
