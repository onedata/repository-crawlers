"""Data contracts shared across the EMPIAR crawler layers."""

__author__ = "Mateusz Zajac"
__copyright__ = "Copyright (C) 2026 Onedata (onedata.org)"
__license__ = "This software is released under the MIT license cited in LICENSE.txt"

from dataclasses import dataclass
from typing import TypedDict


@dataclass(frozen=True)
class ListedFile:
    """One immediate child from an HTTP directory listing."""

    name: str
    url: str
    is_dir: bool


@dataclass(frozen=True)
class CryoemFileDiscoveryLimits:
    """Limits for Cryo-EM movie and gain discovery in the EMPIAR file tree."""

    gain_max_levels_up: int
    gain_subdir_max_depth: int
    movies_dir_bfs_max_nodes: int
    movies_dir_bfs_max_depth: int
    movies_dir_refine_max_depth: int


@dataclass(frozen=True)
class CryoemDatasetFiles:
    """Movie URLs, gain URL, and Scipion movie glob selected for one Cryo-EM dataset."""

    movies: list[ListedFile]
    gain: ListedFile
    pattern: str


@dataclass(frozen=True)
class CryoemDatasetLayout:
    """Cryo-EM dataset locations shared by persistence and Scipion metadata."""

    target_dir: str
    movies_dir: str
    gain_path: str


@dataclass(frozen=True)
class EmdbMicroscopyMetadata:
    """Optional EMDB values, with total dose still accumulated per image/movie."""

    spherical_aberration: float | None
    total_dose: float | None
    frame_count: int | None


@dataclass(frozen=True)
class MicroscopyParams:
    """Resolved spherical aberration and per-frame dose used by Scipion."""

    spherical_aberration: float
    dose_per_frame: float


@dataclass(frozen=True)
class GainParams:
    """MotionCor2/3 orientation codes for a gain file."""

    rotation: int
    flip: int


class ScipionParams(TypedDict):
    """Exact template keys expected by the Scipion `2D Xmipp` workflow."""

    moviespath: str
    filepatern: str
    sa: float
    ac: float
    sr: float
    dose: float
    gain: str
    gainRot: int
    gainFlip: int
