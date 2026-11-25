"""Discover movie and gain files in EMPIAR's public file tree."""

__author__ = "Mateusz Zajac"
__copyright__ = "Copyright (C) 2026 Onedata (onedata.org)"
__license__ = "This software is released under the MIT license cited in LICENSE.txt"

from collections import Counter, deque
from dataclasses import dataclass
from fnmatch import fnmatchcase
from urllib.parse import urljoin

from crawlers.core import Err, HttpFailure, Ok, Result
from crawlers.plugins.empiar.api import EmpiarApiClient
from crawlers.plugins.empiar.models import EmpiarDatasetFiles, ListedFile
from crawlers.ui import console

_GAIN_KEYWORDS = (
    "gain",
    "dark",
    "norm",
    "superref",
    "super_ref",
    "super-ref",
    "countref",
    "count_ref",
    "count-ref",
)
_GAIN_EXTENSIONS = (".dm3", ".dm4")
_MOVIE_EXTENSIONS = (".tif", ".tiff", ".mrc", ".mrcs", ".eer")


@dataclass(frozen=True)
class _UrlNode:
    url: str
    depth: int


class EmpiarFileDiscovery:
    """Locate movie and gain files using EMPIAR directory listings."""

    def __init__(
        self,
        api_client: EmpiarApiClient,
        *,
        files_base_url: str,
    ) -> None:
        self._api_client = api_client
        self._files_base_url = files_base_url.rstrip("/")

    async def get_movies(  # noqa: PLR0911
        self,
        entry_id: int,
        directory_hint: str,
    ) -> Result[EmpiarDatasetFiles | None, HttpFailure]:
        """Discover the movie set, gain file, and movie glob for one entry."""
        movies_directory_result = await self.find_movies_directory(entry_id, directory_hint)
        if isinstance(movies_directory_result, Err):
            return Err(movies_directory_result.value)

        movies_directory = movies_directory_result.value
        if not movies_directory:
            console.debug(
                f"EMPIAR-{entry_id}: movie directory not found for hint {directory_hint!r}"
            )
            return Ok(None)

        gain_file_result = await self.find_gain_file(entry_id, movies_directory)
        if isinstance(gain_file_result, Err):
            return Err(gain_file_result.value)

        gain_file = gain_file_result.value
        if not gain_file:
            console.debug(f"EMPIAR-{entry_id}: gain file not found near {movies_directory}")
            return Ok(None)

        entries_result = await self._api_client.list_dir(movies_directory)
        if isinstance(entries_result, Err):
            return Err(entries_result.value)

        entries = entries_result.value
        file_names = [entry.name for entry in entries if not entry.is_dir]
        file_pattern = _guess_filepattern(file_names)
        if not file_pattern:
            console.debug(
                f"EMPIAR-{entry_id}: no supported movie files found in {movies_directory}"
            )
            return Ok(None)

        movies = _file_urls_by_pattern(movies_directory, entries, file_pattern)
        return Ok(
            EmpiarDatasetFiles(
                movies=movies,
                gain=gain_file,
                pattern=file_pattern,
            )
        )

    async def find_movies_directory(
        self,
        entry_id: int,
        directory_hint: str,
    ) -> Result[str | None, HttpFailure]:
        """Locate the file-tree directory containing an entry's movies."""
        if not directory_hint:
            return Ok(None)

        root = f"{self._files_base_url}/{entry_id}"
        directory_hint = directory_hint.strip("/")
        candidates = (
            f"{root}/{directory_hint}/",
            f"{root}/data/{directory_hint}/",
        )

        for candidate in candidates:
            exists_result = await self._api_client.dir_exists(candidate)
            if isinstance(exists_result, Err):
                return Err(exists_result.value)
            if exists_result.value:
                return await self._refine_to_files_dir(candidate)

        leaf = directory_hint.rsplit("/", maxsplit=1)[-1]
        found_result = await self._bfs_find_movies_dir(root, leaf)
        if isinstance(found_result, Err):
            return Err(found_result.value)
        return (
            await self._refine_to_files_dir(found_result.value) if found_result.value else Ok(None)
        )

    async def _bfs_find_movies_dir(
        self,
        root_url: str,
        leaf_name: str,
        *,
        max_nodes: int = 200,
        max_depth: int = 5,
    ) -> Result[str | None, HttpFailure]:
        """Search the entry file tree for a directory named `leaf_name`."""
        queue = deque([_UrlNode(root_url.rstrip("/") + "/", 0)])
        visited: set[str] = set()
        nodes = 0

        while queue and nodes < max_nodes:
            node = queue.popleft()
            if node.url in visited or node.depth > max_depth:
                continue
            visited.add(node.url)
            nodes += 1

            entries_result = await self._api_client.list_dir(node.url)
            if isinstance(entries_result, Err):
                return Err(entries_result.value)

            for entry in entries_result.value:
                if not entry.is_dir:
                    continue
                child_url = urljoin(node.url, entry.name)
                if entry.name.rstrip("/").lower() == leaf_name.lower():
                    return Ok(child_url)
                queue.append(_UrlNode(child_url, node.depth + 1))

        return Ok(None)

    async def _refine_to_files_dir(self, url: str, max_depth: int = 3) -> Result[str, HttpFailure]:
        """Descend through sole child directories until files are found."""
        for _ in range(max_depth):
            entries_result = await self._api_client.list_dir(url)
            if isinstance(entries_result, Err):
                return Err(entries_result.value)

            entries = entries_result.value
            files = [entry for entry in entries if not entry.is_dir]
            directories = [entry for entry in entries if entry.is_dir]

            if files or len(directories) != 1:
                return Ok(url)

            url = urljoin(url.rstrip("/") + "/", directories[0].name)

        return Ok(url)

    async def find_gain_file(
        self,
        entry_id: int,
        movies_dir_url: str,
        *,
        max_levels_up: int = 2,
        max_subdir_depth: int = 2,
    ) -> Result[str | None, HttpFailure]:
        """Find a gain file near the selected movie directory."""
        if not movies_dir_url:
            return Ok(None)

        root = f"{self._files_base_url}/{entry_id}/"
        url = movies_dir_url.rstrip("/") + "/"
        visited: set[str] = set()

        for _ in range(max_levels_up + 1):
            if url in visited:
                break
            visited.add(url)

            entries_result = await self._api_client.list_dir(url)
            if isinstance(entries_result, Err):
                return Err(entries_result.value)

            entries = entries_result.value
            candidate = _find_gain_candidate(url, entries)
            if candidate:
                return Ok(candidate)

            gain_directories = [
                entry for entry in entries if entry.is_dir and _is_gain_file(entry.name)
            ]
            nested_result = await self._search_gain_directories(
                url,
                gain_directories,
                max_subdir_depth,
            )
            if isinstance(nested_result, Err):
                return Err(nested_result.value)
            if nested_result.value:
                return Ok(nested_result.value)

            if url == root:
                break
            parent = _parent_url(url)
            if not parent.startswith(root):
                break
            url = parent

        return Ok(None)

    async def _search_gain_in_subdir(
        self,
        directory_url: str,
        max_depth: int,
    ) -> Result[str | None, HttpFailure]:
        """Search recursively inside a directory identified as gain-related."""
        if max_depth <= 0:
            return Ok(None)

        directory_url = directory_url.rstrip("/") + "/"
        entries_result = await self._api_client.list_dir(directory_url)
        if isinstance(entries_result, Err):
            return Err(entries_result.value)

        entries = entries_result.value
        directories = [entry for entry in entries if entry.is_dir]

        candidate = _find_gain_candidate(directory_url, entries, allow_single_file=True)
        if candidate:
            return Ok(candidate)

        return await self._search_gain_directories(
            directory_url,
            directories,
            max_depth - 1,
        )

    async def _search_gain_directories(
        self,
        parent_url: str,
        directories: list[ListedFile],
        max_depth: int,
    ) -> Result[str | None, HttpFailure]:
        """Search the supplied child directories for the first gain file."""
        for directory in directories:
            result = await self._search_gain_in_subdir(
                urljoin(parent_url, directory.name),
                max_depth,
            )
            if isinstance(result, Err):
                return Err(result.value)
            if result.value:
                return Ok(result.value)

        return Ok(None)


def _file_urls_by_pattern(
    directory_url: str,
    entries: list[ListedFile],
    pattern: str,
) -> list[str]:
    """Return URLs for immediate child files matching a glob pattern."""
    base_url = directory_url.rstrip("/") + "/"
    return [
        urljoin(base_url, entry.name)
        for entry in entries
        if not entry.is_dir and fnmatchcase(entry.name.lower(), pattern.lower())
    ]


def _find_gain_candidate(
    directory_url: str,
    entries: list[ListedFile],
    *,
    allow_single_file: bool = False,
) -> str | None:
    """Select a gain file from one directory without traversing children."""
    files = [entry for entry in entries if not entry.is_dir]
    directories = [entry for entry in entries if entry.is_dir]

    keyword_match = next((entry for entry in files if _is_gain_file(entry.name)), None)
    if keyword_match:
        return urljoin(directory_url, keyword_match.name)

    extension_match = _find_gain_by_extension([entry.name for entry in files])
    if extension_match:
        return urljoin(directory_url, extension_match)

    if allow_single_file and len(files) == 1 and not directories:
        return urljoin(directory_url, files[0].name)

    return None


def _parent_url(url: str) -> str:
    trimmed = url.rstrip("/")
    return trimmed[: trimmed.rfind("/") + 1]


def _is_gain_file(name: str) -> bool:
    lowered = name.lower()
    return any(keyword in lowered for keyword in _GAIN_KEYWORDS) or lowered.endswith(".gain")


def _extension(name: str) -> str:
    index = name.rfind(".")
    return name[index:].lower() if index != -1 else ""


def _find_gain_by_extension(file_names: list[str]) -> str | None:
    movie_like = [name for name in file_names if _extension(name) in _MOVIE_EXTENSIONS]
    if not movie_like:
        return None

    candidates = [name for name in file_names if _extension(name) in _GAIN_EXTENSIONS]
    return candidates[0] if len(candidates) == 1 else None


def _guess_filepattern(file_names: list[str]) -> str | None:
    counts: Counter[str] = Counter()
    for name in file_names:
        extension = _extension(name)
        if extension in _MOVIE_EXTENSIONS:
            counts[name[-len(extension) :]] += 1

    if not counts:
        return None

    best_extension, _ = counts.most_common(1)[0]
    return f"*{best_extension}"
