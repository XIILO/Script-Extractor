# -*- coding: utf-8 -*-
"""
Mô hình timeline phi tuyến nhiều track.
Clip là dict {path, name, start_ms, end_ms, color, has_video, speed, src_dur_ms, markers} (mở rộng từ clip_segments cũ).
Marker là dict {start, end, name, color, note}; end == start là marker điểm. Marker của sequence tính theo giờ timeline;
marker của clip nằm trong chính dict clip, tính theo giờ của media nên dời / đổi tốc độ clip thì marker đi theo.
Giờ trên timeline = start_ms + giờ trong clip / speed; end_ms = start_ms + src_dur_ms / speed. Clip có hình nằm trên
một track video VÀ một track âm thanh bằng CHÍNH MỘT dict (liên kết như Premiere): dời thời gian một bên là dời cả hai.

A1 là track LỜI THOẠI: chỉ clip trên A1 có phụ đề trong kịch bản. Phụ đề toàn cục được tách ngược về file của từng
clip theo cửa sổ thời gian, nên các clip có phụ đề không được chồng nhau; ràng buộc "không chồng" chỉ áp dụng trong
cùng một track, vì vậy clip A1 luôn tách bạch. Track A2+ (nhạc nền, tiếng B-roll) chồng tự do, được trộn khi phát.
"""
import os
from dataclasses import dataclass, field

TRACK_PREFIX = {"caption": "C", "video": "V", "audio": "A"}
TRACK_LABEL = {"caption": "Phụ đề", "video": "Video", "audio": "Âm thanh"}


def media_key(path: str) -> str:
    return os.path.normcase(os.path.normpath(path or ""))


@dataclass(eq=False)  # So sánh theo danh tính: hai track trống cùng loại vẫn là hai track khác nhau
class Track:
    kind: str
    name: str
    clips: list[dict] = field(default_factory=list)
    muted: bool = False    # Track âm thanh: không trộn vào khi phát
    hidden: bool = False   # Track video / phụ đề: không lấy hình / ẩn hiển thị
    locked: bool = False   # Khoá track: chặn kéo, trim, xoá, thả clip vào track
    targeted: bool = True  # Track target (Premiere): điều khiển Ctrl+1/3 và Q/E
    caption_source: str = ""  # Track phụ đề: đường dẫn file .srt/.vtt độc lập (rỗng = gắn theo lời thoại A1)
    subtitle_blocks: list = field(default_factory=list)  # Danh sách SubtitleBlock riêng của từng track phụ đề
    caption_language: str = ""  # Mã ngôn ngữ gắn với track phụ đề (vd 'en', 'vi'...) để gom stack theo ngôn ngữ


class Sequence:
    """
    Thứ tự hiển thị như Premiere: track phụ đề trên cùng, video số lớn nằm trên (V2 trên V1),
    âm thanh số lớn nằm dưới (A1 trên A2). self.tracks luôn giữ đúng thứ tự hiển thị.
    C1/V1/A1 là track chính: C1 chứa kịch bản đang biên tập, V1/A1 nhận media nạp từ Media Pool.
    """

    def __init__(self, name: str = "Sequence"):
        self.name = name
        self.caption_main = Track("caption", "C1")
        self.video_main = Track("video", "V1")
        self.audio_main = Track("audio", "A1")
        self.active_caption_track: Track = self.caption_main
        self.tracks: list[Track] = [self.caption_main, self.video_main, self.audio_main]
        # Đếm riêng theo loại để tên track mới không trùng sau khi xoá/đổi tên
        self._counters = {"caption": 1, "video": 1, "audio": 1}
        # Đã kéo/thả clip bằng tay: chọn clip khác trong Media Pool không được tự dựng lại timeline đè lên
        self.edited = False
        self.markers: list[dict] = []
        self.markers_enabled: bool = True
        self.markers_targeted: bool = True
        self.markers_locked: bool = False
        self.markers_synced: bool = True
        self.in_out_synced: bool = True

    # ---------- Track ----------
    def set_media_clips(self, segments: list[dict]):
        """Nạp lại từ Media Pool: clip nối đuôi trên A1, clip có hình đồng thời trên V1. Track phụ bị làm trống."""
        for t in self.tracks:
            t.clips = []
        self.edited = False
        self.audio_main.clips = list(segments)
        self.video_main.clips = [s for s in segments if s.get("has_video")]

    def is_main(self, track: Track) -> bool:
        return track in (self.caption_main, self.video_main, self.audio_main)

    def add_track(self, kind: str) -> Track:
        self._counters[kind] += 1
        track = Track(kind, f"{TRACK_PREFIX[kind]}{self._counters[kind]}")
        same_kind = [i for i, t in enumerate(self.tracks) if t.kind == kind]
        # Phụ đề/video: track mới lên trên cùng nhóm; âm thanh: xuống dưới cùng nhóm
        pos = same_kind[-1] + 1 if kind == "audio" else same_kind[0]
        self.tracks.insert(pos, track)
        return track

    def caption_tracks(self) -> list[Track]:
        return [t for t in self.tracks if t.kind == "caption"]

    def set_active_caption_track(self, track: Track) -> bool:
        if track is None or track.kind != "caption" or track not in self.tracks:
            return False
        self.active_caption_track = track
        return True

    def can_remove(self, track: Track) -> bool:
        if self.is_main(track):
            return False
        if track.kind == "caption":
            return True
        return not track.clips

    def remove_track(self, track: Track) -> bool:
        if not self.can_remove(track):
            return False
        self.tracks.remove(track)
        if track is self.active_caption_track:
            self.active_caption_track = self.caption_main
        return True

    @staticmethod
    def _track_non_meta_blocks(track: Track) -> list:
        return [
            b for b in (getattr(track, "subtitle_blocks", None) or [])
            if not getattr(b, "is_metadata", False) and not getattr(b, "is_header_metadata", False)
        ]

    @classmethod
    def effective_caption_language(cls, track: Track) -> str:
        """Xác định ngôn ngữ hiệu lực của track phụ đề từ metadata và các khối hiện có.

        Trả về:
        - mã ngôn ngữ ('en', 'vi'...) nếu track thuần một ngôn ngữ đích
        - '' nếu track hoàn toàn trống (chưa gắn hoặc có thể tái sử dụng)
        - '__mixed__' nếu người dùng đã trộn nhiều ngôn ngữ dịch lên cùng track
        - '__occupied__' nếu track chứa khối gốc/thủ công chưa gắn mã ngôn ngữ
        """
        blocks = cls._track_non_meta_blocks(track)
        explicit = (getattr(track, "caption_language", "") or "").strip().lower()
        inferred_langs = {
            b.source.split(":", 1)[1].strip().lower()
            for b in blocks
            if isinstance(getattr(b, "source", None), str)
            and b.source.startswith("translate:")
            and b.source.split(":", 1)[1].strip()
        }
        if not blocks:
            return explicit
        if len(inferred_langs) > 1:
            return "__mixed__"
        if len(inferred_langs) == 1:
            only_lang = next(iter(inferred_langs))
            if explicit and explicit != only_lang:
                return "__mixed__"
            return only_lang
        return explicit or "__occupied__"

    @classmethod
    def refresh_caption_track_language(cls, track: Track | None) -> str:
        """Đồng bộ caption_language trên track sau khi user kéo/thả/xoá/trộn block giữa các track."""
        if track is None or track.kind != "caption":
            return ""
        eff = cls.effective_caption_language(track)
        if not cls._track_non_meta_blocks(track):
            track.caption_language = ""
            return ""
        if eff in ("__mixed__", "__occupied__"):
            track.caption_language = ""
            return ""
        track.caption_language = eff
        return eff

    @classmethod
    def _has_block_overlap(cls, blocks: list, intervals: list[tuple[int, int]], tolerance_ms: int = 20) -> bool:
        if not blocks or not intervals:
            return False
        norm_new = [(int(s), max(int(s) + 1, int(e))) for s, e in intervals]
        for b in blocks:
            bs = int(getattr(b, "start_ms", 0))
            be = max(bs + 1, int(getattr(b, "end_ms", bs + 1)))
            for ns, ne in norm_new:
                if min(be, ne) - max(bs, ns) > tolerance_ms:
                    return True
        return False

    def resolve_translation_track(
        self,
        src_track: Track | None,
        target_lang: str,
        new_intervals: list[tuple[int, int]],
    ) -> tuple[Track, bool]:
        """Chọn hoặc tạo track phụ đề theo cơ chế stack theo từng ngôn ngữ:
        - Mỗi ngôn ngữ nằm trên một lớp track trong stack.
        - Nếu lớp track trên cùng của ngôn ngữ đích (hoặc một track trống khả dụng) chưa có bản dịch
          chồng vào khoảng thời gian cần ghi (và không bị khoá/ẩn/không phải track nguồn), ghi thẳng vào đó.
        - Nếu track đó đã có bản dịch ở khoảng thời gian này (hoặc bị khoá/ẩn/trộn ngôn ngữ), tạo track mới bên trên.
        Trả về (track_đích, đã_tạo_mới).
        """
        lang = (target_lang or "").strip().lower()
        cap_tracks = self.caption_tracks()  # Thứ tự từ trên xuống dưới (C3, C2, C1)

        # 1. Tìm lớp trên cùng đang thuộc ngôn ngữ đích
        top_lang_track: Track | None = None
        for t in cap_tracks:
            if self.effective_caption_language(t) == lang:
                top_lang_track = t
                break

        if top_lang_track is not None:
            blocks = self._track_non_meta_blocks(top_lang_track)
            usable = (
                top_lang_track is not src_track
                and not getattr(top_lang_track, "locked", False)
                and not getattr(top_lang_track, "hidden", False)
                and not self._has_block_overlap(blocks, new_intervals)
            )
            if usable:
                top_lang_track.caption_language = lang
                return top_lang_track, False
            # Đã có bản dịch trùng vùng / đang khoá / đang ẩn / là track nguồn -> tạo lớp mới bên trên
            created = self.add_track("caption")
            created.caption_language = lang
            return created, True

        # 2. Chưa có track nào của ngôn ngữ đích: tận dụng track trống (chưa có khối) khả dụng trên stack
        empty_candidates = [
            t for t in cap_tracks
            if t is not src_track
            and not getattr(t, "locked", False)
            and not getattr(t, "hidden", False)
            and not self._track_non_meta_blocks(t)
        ]
        # Ưu tiên track phụ trống chưa gắn nhãn trước, tránh đè C1 nếu còn track phụ khác
        empty_candidates.sort(key=lambda t: (
            1 if self.is_main(t) else 0,
            1 if (getattr(t, "caption_language", "") or "").strip() else 0,
        ))
        if empty_candidates:
            chosen = empty_candidates[0]
            chosen.caption_language = lang
            return chosen, False

        # 3. Tạo track mới trên đỉnh stack phụ đề
        created = self.add_track("caption")
        created.caption_language = lang
        return created, True

    # ---------- Clip ----------
    def all_clips(self) -> list[dict]:
        """Mọi clip đều có phần tiếng nên duyệt track âm thanh là đủ, xếp theo thời gian."""
        return sorted((c for t in self.tracks if t.kind == "audio" for c in t.clips), key=lambda c: c["start_ms"])

    def media_paths(self) -> list[str]:
        return [c["path"] for c in self.all_clips()]

    def dialogue_paths(self) -> list[str]:
        """Media hoạt động trên A1 theo thời gian: nguồn của kịch bản đang biên tập (bỏ qua clip/track bị tắt)."""
        if self.audio_main.muted:
            return []
        return [
            c["path"]
            for c in sorted(self.audio_main.clips, key=lambda c: c["start_ms"])
            if not c.get("disabled", False)
        ]

    def tracks_of(self, clip: dict) -> list[Track]:
        return [t for t in self.tracks if any(c is clip for c in t.clips)]

    def paired_track(self, track: Track | None, kind: str) -> Track:
        """
        Track cùng số thứ tự ở loại kia (V2 <-> A2) như Premiere, tạo mới nếu chưa có.
        Thả B-roll lên V2 thì tiếng vào A2, không chen vào A1 (track lời thoại).
        """
        main = self.video_main if kind == "video" else self.audio_main
        if track is None or track.kind == "caption":
            return main
        if track.kind == kind:
            return track
        index = [t for t in self.tracks if t.kind == track.kind]
        rank = index.index(track) if track.kind == "audio" else len(index) - 1 - index.index(track)
        while True:
            same = [t for t in self.tracks if t.kind == kind]
            ordered = same if kind == "audio" else list(reversed(same))
            if rank < len(ordered):
                return ordered[rank]
            self.add_track(kind)

    def media_layout(self) -> dict[str, tuple[int, float]]:
        """media -> (mốc bắt đầu trên timeline, tốc độ)."""
        return {media_key(c["path"]): (c["start_ms"], clip_speed(c)) for c in self.all_clips()}

    def contains_media(self, path: str) -> bool:
        return media_key(path) in self.media_layout()

    def track_of(self, clip: dict, kind: str) -> Track | None:
        return next((t for t in self.tracks if t.kind == kind and any(c is clip for c in t.clips)), None)

    def end_ms(self) -> int:
        return max((c["end_ms"] for c in self.all_clips()), default=0)

    def _gap_around(self, at_ms: int, tracks: list[Track], exclude=None) -> tuple[int, int | None] | None:
        """
        Khoảng trống chứa at_ms trên các track cho trước (hi=None: mở tới vô cùng); None nếu trúng clip khác.
        exclude: một clip hoặc danh sách clip bỏ qua (nhóm đang được kéo cùng nhau).
        """
        skip = {id(c) for c in exclude} if isinstance(exclude, (list, tuple)) else {id(exclude)}
        lo, hi = 0, None
        for c in {id(c): c for t in tracks for c in t.clips}.values():
            if id(c) in skip:
                continue
            if c["start_ms"] <= at_ms < c["end_ms"]:
                return None
            if c["end_ms"] <= at_ms:
                lo = max(lo, c["end_ms"])
            elif hi is None or c["start_ms"] < hi:
                hi = c["start_ms"]
        return lo, hi

    def clamp_clip_start(self, clip: dict, wanted_start_ms: int) -> int:
        """Kéo clip chỉ trượt trong khoảng trống quanh vị trí hiện tại, không nhảy qua/đè clip khác."""
        dur = clip["end_ms"] - clip["start_ms"]
        lo, hi = self._gap_around(clip["start_ms"], self.tracks_of(clip), exclude=clip)
        upper = (hi - dur) if hi is not None else wanted_start_ms
        return int(max(lo, min(upper, wanted_start_ms)))

    def group_delta_bounds(self, clips: list[dict]) -> tuple[int, float]:
        """
        Độ dời (min, max) mà cả nhóm clip cùng trượt được mà không đè clip ngoài nhóm trên các track của chúng
        (dùng cho công cụ chọn theo track: kéo mọi thứ phía sau để mở/đóng khoảng trống).
        """
        lo_delta, hi_delta = -float("inf"), float("inf")
        for c in clips:
            gap = self._gap_around(c["start_ms"], self.tracks_of(c), exclude=clips)
            if gap is None:
                continue
            lo, hi = gap
            lo_delta = max(lo_delta, lo - c["start_ms"])
            if hi is not None:
                hi_delta = min(hi_delta, hi - c["end_ms"])
        return int(lo_delta) if lo_delta != -float("inf") else 0, hi_delta

    def move_clip(self, clip: dict, new_start_ms: int, kind: str | None = None, target: Track | None = None) -> int:
        """
        Dời clip (cả video lẫn tiếng liên kết) và tuỳ chọn chuyển sang track khác cùng loại. Trả về độ dời ms.
        Đổi track trước (chỉ khi chỗ đó trên track đích còn trống), rồi mới trượt thời gian trong khoảng trống.
        """
        if kind and target is not None and target.kind == kind:
            src = self.track_of(clip, kind)
            if src is not None and src is not target and self._is_free(target, clip["start_ms"], clip["end_ms"], clip):
                src.clips = [c for c in src.clips if c is not clip]
                target.clips.append(clip)
        new_start = self.clamp_clip_start(clip, new_start_ms)
        delta = new_start - clip["start_ms"]
        clip["start_ms"] += delta
        clip["end_ms"] += delta
        for t in self.tracks:
            t.clips.sort(key=lambda c: c["start_ms"])
        return delta

    @staticmethod
    def _is_free(track: Track, start_ms: int, end_ms: int, exclude: dict) -> bool:
        return all(c is exclude or c["end_ms"] <= start_ms or c["start_ms"] >= end_ms for c in track.clips)

    def set_clip_speed(self, clip: dict, speed: float) -> bool:
        """Đổi tốc độ giữ nguyên mốc đầu clip. False nếu chậm lại làm clip dài ra đè lên clip kế tiếp."""
        src_dur = clip.get("src_dur_ms", clip["end_ms"] - clip["start_ms"])
        new_end = clip["start_ms"] + int(round(src_dur / speed))
        _lo, hi = self._gap_around(clip["start_ms"], self.tracks_of(clip), exclude=clip)
        if hi is not None and new_end > hi:
            return False
        clip["speed"] = speed
        clip["src_dur_ms"] = src_dur
        clip["end_ms"] = new_end
        return True

    def trim_clip_edge(self, clip: dict, edge: str, target_ms: int, min_dur_ms: int = 80) -> bool:
        """Trim mép đầu ('in') hoặc mép cuối ('out') của clip, cập nhật in_ms/src_dur_ms theo giới hạn media gốc."""
        sp = clip_speed(clip)
        in_ms = int(clip.get("in_ms", 0) or 0)
        old_s = int(clip["start_ms"])
        old_e = int(clip["end_ms"])
        cur_src_dur = int(clip.get("src_dur_ms", round((old_e - old_s) * sp)))
        media_dur = int(clip.get("media_dur_ms", in_ms + cur_src_dur))
        gap = self._gap_around(old_s, self.tracks_of(clip), exclude=clip)
        lo, hi = gap if gap is not None else (0, None)

        if edge == "in":
            src_min_start = max(0, old_s - int(round(in_ms / sp)))
            new_s = max(lo, src_min_start, min(old_e - min_dur_ms, int(target_ms)))
            if new_s == old_s:
                return False
            clip["in_ms"] = max(0, in_ms + int(round((new_s - old_s) * sp)))
            clip["start_ms"] = new_s
            clip["src_dur_ms"] = max(1, int(round((old_e - new_s) * sp)))
            clip["media_dur_ms"] = media_dur
        elif edge == "out":
            src_max_end = old_s + int(round(max(0, media_dur - in_ms) / sp))
            upper = min(hi, src_max_end) if hi is not None else src_max_end
            new_e = max(old_s + min_dur_ms, min(upper, int(target_ms)))
            if new_e == old_e:
                return False
            clip["end_ms"] = new_e
            clip["src_dur_ms"] = max(1, int(round((new_e - old_s) * sp)))
            clip["media_dur_ms"] = media_dur
        else:
            return False

        for t in self.tracks:
            t.clips.sort(key=lambda c: c["start_ms"])
        self.edited = True
        return True

    def place_new_clip(self, clip: dict, at_ms: int, video_track: Track | None, audio_track: Track) -> bool:
        """Đặt clip mới vào khoảng trống tại at_ms (dịch vào trong nếu thò ra). False nếu không đủ chỗ."""
        dur = clip["end_ms"] - clip["start_ms"]
        targets = [audio_track] + ([video_track] if clip.get("has_video") and video_track is not None else [])
        gap = self._gap_around(max(0, at_ms), targets)
        if gap is None:
            return False
        lo, hi = gap
        if hi is not None and hi - lo < dur:
            return False
        start = max(lo, min(at_ms, hi - dur)) if hi is not None else max(lo, at_ms)
        clip["start_ms"], clip["end_ms"] = int(start), int(start + dur)
        audio_track.clips.append(clip)
        if clip.get("has_video") and video_track is not None:
            video_track.clips.append(clip)
        for t in (audio_track, video_track):
            if t is not None:
                t.clips.sort(key=lambda c: c["start_ms"])
        return True


class SequenceLibrary:
    """
    Các sequence của dự án, hiện ở bin "Sequences" trong Media Pool. Media Pool chỉ là kho tài nguyên:
    thứ tự/chọn clip trong pool không dựng lại timeline (trước đây làm lệch phụ đề, lưu ra SRT sai giờ).
    """

    def __init__(self):
        self.items: list[Sequence] = []
        self._counter = 0

    def create(self, name: str | None = None) -> Sequence:
        self._counter += 1
        seq = Sequence(name or f"Sequence {self._counter}")
        self.items.append(seq)
        return seq

    def remove(self, seq: Sequence):
        self.items = [s for s in self.items if s is not seq]


def clip_speed(clip: dict) -> float:
    return float(clip.get("speed", 1.0) or 1.0)


# Sequence đang hiện trên timeline: tầng services tra vị trí clip ở đây thay vì tự cộng dồn thời lượng
_active: Sequence | None = None


def set_active_sequence(seq: Sequence | None):
    global _active
    _active = seq


def active_sequence() -> Sequence | None:
    return _active
