"""Data contracts shared by the EMPIAR API and file discovery layers."""

__author__ = "Mateusz Zajac"
__copyright__ = "Copyright (C) 2026 Onedata (onedata.org)"
__license__ = "This software is released under the MIT license cited in LICENSE.txt"

from dataclasses import dataclass
from typing import TypedDict


@dataclass(frozen=True)
class ParsedSearchPage:
    """Normalized values extracted from one EBI Search response page."""

    entry_ids: list[int]
    received_count: int
    hit_count: int


@dataclass(frozen=True)
class EmpiarDatasetFiles:
    """Movie and gain files selected for one EMPIAR entry."""

    movies: list[str]
    gain: str
    pattern: str


@dataclass(frozen=True)
class ListedFile:
    """One immediate child from an HTTP directory listing."""

    name: str
    is_dir: bool


@dataclass(frozen=True)
class GainParams:
    """Metadata related to the gain file."""

    rotation: int
    flip: int


@dataclass(frozen=True)
class EmdbMicroscopyMetadata:
    """Microscopy metadata returned by EMDB API."""

    spherical_aberration: float | None
    total_dose: float | None
    frame_count: int | None


@dataclass(frozen=True)
class MicroscopyParams:
    """Microscopy parameters used by the Scipion workflow."""

    spherical_aberration: float
    dose_per_frame: float


class ScipionParams(TypedDict):
    """Params used by '2D Xmipp' Scipion workflow."""

    moviespath: str
    filepatern: str
    sa: float
    ac: float
    sr: float
    dose: float
    gain: str
    gainRot: int
    gainFlip: int
