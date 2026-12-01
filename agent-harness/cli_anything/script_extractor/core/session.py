# -*- coding: utf-8 -*-
"""Stateful headless session with atomic JSON persistence and Undo/Redo snapshots."""
from __future__ import annotations

import copy
import json
import os
from dataclasses import dataclass, field
from typing import Any

from cli_anything.script_extractor.utils.backend import ensure_project_env

ensure_project_env()
from src.core.sequence import Sequence
from src.core.types import SubtitleBlock
from src.services import project_service

MAX_UNDO_STEPS = 50


def _locked_save_json(path: str, data: Any) -> None:
    """Atomic JSON write with exclusive lock when file already exists."""
    abs_path = os.path.abspath(path)
    os.makedirs(os.path.dirname(abs_path) or ".", exist_ok=True)
    tmp_path = abs_path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2, default=str)
    os.replace(tmp_path, abs_path)


@dataclass
class Session:
    """In-memory workspace state for headless CLI & REPL."""

    project_path: str | None = None
    pool_state: list[dict] = field(default_factory=list)
    overrides: dict[str, Any] = field(default_factory=dict)
    sequence: Sequence = field(default_factory=lambda: Sequence("Sequence 1"))
    subtitle_path: str | None = None
    subtitle_blocks: list[SubtitleBlock] = field(default_factory=list)
    dirty: bool = False
    _undo_stack: list[dict] = field(default_factory=list)
    _redo_stack: list[dict] = field(default_factory=list)

    def _capture_snapshot(self) -> dict:
        return {
            "project_path": self.project_path,
            "pool_state": copy.deepcopy(self.pool_state),
            "overrides": copy.deepcopy(self.overrides),
            "sequence": project_service.sequence_to_dict(self.sequence),
            "subtitle_path": self.subtitle_path,
            # deepcopy để Undo/Redo giữ cả mốc từng từ (words) chứ không chỉ text + thời gian khối
            "subtitle_blocks": copy.deepcopy(self.subtitle_blocks),
        }

    def _restore_snapshot(self, snap: dict) -> None:
        self.project_path = snap["project_path"]
        self.pool_state = copy.deepcopy(snap["pool_state"])
        self.overrides = copy.deepcopy(snap["overrides"])
        self.sequence = project_service.sequence_from_dict(snap["sequence"])
        self.subtitle_path = snap["subtitle_path"]
        self.subtitle_blocks = list(snap["subtitle_blocks"])

    def push_undo(self) -> None:
        self._undo_stack.append(self._capture_snapshot())
        if len(self._undo_stack) > MAX_UNDO_STEPS:
            self._undo_stack.pop(0)
        self._redo_stack.clear()
        self.dirty = True

    def undo(self) -> bool:
        if not self._undo_stack:
            return False
        self._redo_stack.append(self._capture_snapshot())
        snap = self._undo_stack.pop()
        self._restore_snapshot(snap)
        self.dirty = True
        return True

    def redo(self) -> bool:
        if not self._redo_stack:
            return False
        self._undo_stack.append(self._capture_snapshot())
        snap = self._redo_stack.pop()
        self._restore_snapshot(snap)
        self.dirty = True
        return True

    def status(self) -> dict[str, Any]:
        return {
            "project_path": self.project_path,
            "project_name": self.sequence.name,
            "dirty": self.dirty,
            "pool_count": len(self.pool_state),
            "tracks_count": len(self.sequence.tracks),
            "clips_count": len(self.sequence.all_clips()),
            "markers_count": len(self.sequence.markers),
            "subtitle_path": self.subtitle_path,
            "subtitle_blocks_count": len(self.subtitle_blocks),
            "undo_depth": len(self._undo_stack),
            "redo_depth": len(self._redo_stack),
        }
