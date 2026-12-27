"""Define automatic run requests, accumulated stage artifacts, and final outcomes."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

ProgressCallback = Callable[[int, int, str], None]


@dataclass(frozen=True)
class AutomatedPipelineResult:
    output_folder: Path
    output_manifest: Path
    processed_videos: tuple[Path, ...]
    coordinate_csvs: tuple[Path, ...]
    labeled_videos: tuple[Path, ...]
    stickplots: tuple[Path, ...]
    analysis_outputs: tuple[Path, ...]


@dataclass(frozen=True)
class SavedAutomaticRun:
    output_folder: Path
    profile_name: str
    status: str
    stage: int
    updated_at: str
    video_count: int
    message: str = ""
    corrected_frames: int = 0
    project_label_folders: tuple[Path, ...] = ()

    @property
    def can_resume(self) -> bool:
        return self.status in {"ready", "running", "review", "paused", "failed"}
