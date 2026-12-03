# -*- coding: utf-8 -*-
from collections import deque
from src.core.types import SubtitleBlock
from src.services.project_service import sequence_to_dict, sequence_from_dict


def _history_limit() -> int:
    from src.core.system_settings import SystemSettingsManager
    val = int(getattr(SystemSettingsManager().settings, "max_history_steps", 30))
    return max(5, min(50, val))


class TimelineHistory:
    """
    Hoàn tác/làm lại thao tác trên timeline: dời/thả clip, tốc độ, liên kết, track, kéo câu trên C1.
    Mỗi bước lưu (sequence, khối phụ đề) TRƯỚC và SAU thao tác: thao tác timeline kéo phụ đề theo (dời/co giãn câu),
    chỉ hoàn tác clip thì phụ đề lệch khỏi tiếng.
    begin() gọi khi bắt đầu tương tác (bấm chuột, mở menu, thả clip), commit() sau khi mọi xử lý của thao tác chạy xong.
    """
    LIMIT = 50

    def __init__(self, studio, vm):
        self.studio = studio
        self.vm = vm
        limit = _history_limit()
        self._undo: deque[tuple] = deque(maxlen=limit)
        self._redo: deque[tuple] = deque(maxlen=limit)
        self._base = None
        self._cached_blocks_ver: int = -1
        self._cached_blocks_snap: list | None = None
        self.on_committed = None
        self.on_restored = None

    def _capture_blocks(self) -> list:
        ver = getattr(self.vm, "blocks_version", None)
        if ver is not None and ver == self._cached_blocks_ver and self._cached_blocks_snap is not None:
            return self._cached_blocks_snap
        snap = [b.to_dict() for b in self.vm.blocks]
        if ver is not None:
            self._cached_blocks_ver = ver
            self._cached_blocks_snap = snap
        return snap

    def _capture(self) -> tuple:
        cap_tracks_snap = {
            t.name: [b.to_dict() for b in (getattr(t, "subtitle_blocks", None) or [])]
            for t in self.studio.timeline_sequence.caption_tracks()
        }
        return (
            sequence_to_dict(self.studio.timeline_sequence),
            self._capture_blocks(),
            list(getattr(self.vm, "active_audio_files", []) or []),
            bool(getattr(self.vm, "is_dirty", False)),
            cap_tracks_snap,
        )

    def sync_base(self):
        """Cập nhật mốc nền hiện tại sau khi nạp/sửa kịch bản từ ngoài timeline mà không xóa stack Undo/Redo."""
        self._cached_blocks_ver = -1
        self._cached_blocks_snap = None
        self._base = self._capture()

    def reset(self):
        """Đổi sequence / mở dự án: lịch sử cũ thuộc sequence khác, không được hoàn tác chéo."""
        self._undo.clear()
        self._redo.clear()
        self._cached_blocks_ver = -1
        self._cached_blocks_snap = None
        self._base = self._capture()

    def begin(self):
        self._base = self._capture()

    def commit(self):
        now = self._capture()
        if self._base is not None:
            base_seq, base_blocks, base_sources, _, base_caps = self._base
            now_seq, now_blocks, now_sources, _, now_caps = now
            same_blocks = (base_blocks is now_blocks) or (base_blocks == now_blocks)
            if not same_blocks or base_seq != now_seq or base_sources != now_sources or base_caps != now_caps:
                self._undo.append((self._base, now))
                self._redo.clear()
                if self.on_committed is not None:
                    self.on_committed(not same_blocks or base_caps != now_caps)
        self._base = now

    @property
    def can_undo(self) -> bool:
        return bool(self._undo)

    @property
    def can_redo(self) -> bool:
        return bool(self._redo)

    def undo(self) -> bool:
        if not self._undo:
            return False
        before, after = self._undo.pop()
        self._restore(before, after)
        self._redo.append((before, after))
        self._base = self._capture()
        return True

    def redo(self) -> bool:
        if not self._redo:
            return False
        before, after = self._redo.pop()
        self._restore(after, before)
        self._undo.append((before, after))
        self._base = self._capture()
        return True

    def _restore(self, target: tuple, expected: tuple):
        """Đưa timeline về target. expected: trạng thái mà bước này để lại (để biết kịch bản có bị sửa tiếp không)."""
        seq_target, blocks_target, sources_target, dirty_target = target[:4]
        cap_tracks_target = target[4] if len(target) > 4 else None
        seq_expected, blocks_expected = expected[:2]
        self.studio.restore_sequence_state(sequence_from_dict(seq_target))
        if isinstance(cap_tracks_target, dict):
            for t in self.studio.timeline_sequence.caption_tracks():
                if t.name in cap_tracks_target:
                    t.subtitle_blocks = [SubtitleBlock.from_dict(d) for d in cap_tracks_target[t.name]]
        self.vm.active_audio_files = list(sources_target)
        cur_blocks = self._capture_blocks()
        if (cur_blocks is blocks_expected) or (cur_blocks == blocks_expected):
            if (blocks_target is not blocks_expected) and (blocks_target != blocks_expected):
                self.vm._apply_blocks([SubtitleBlock.from_dict(d) for d in blocks_target])
            self.vm._set_dirty(bool(dirty_target))
        else:
            # Kịch bản đã được sửa tiếp sau thao tác này: giữ chữ người dùng vừa sửa, chỉ kéo câu của clip đã liên kết
            # theo vị trí/tốc độ clip được hoàn tác
            cur = {c["path"]: c for c in seq_expected["clips"]}
            for c in seq_target["clips"]:
                old = cur.get(c["path"])
                if not old or c.get("captions_linked") is False:
                    continue
                if (old["start_ms"], old.get("speed", 1.0)) == (c["start_ms"], c.get("speed", 1.0)):
                    continue
                factor = old.get("speed", 1.0) / c.get("speed", 1.0)
                self.vm._retime_blocks([(old["start_ms"], old["end_ms"], c["path"])], factor,
                                       c["start_ms"] - old["start_ms"] * factor)
        self._cached_blocks_ver = -1
        self._cached_blocks_snap = None
        if self.on_restored is not None:
            self.on_restored()
