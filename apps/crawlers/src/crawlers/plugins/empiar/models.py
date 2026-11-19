"""Data contracts shared by the EMPIAR API and file discovery layers."""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class EmpiarDatasetFiles:
    """Movie and gain files selected for one EMPIAR entry."""

    movies: list[str] = field(default_factory=list)
    gain: str = ""
    pattern: str = ""


@dataclass(frozen=True)
class ListedFile:
    """One immediate child from an HTTP directory listing."""

    name: str
    is_dir: bool
