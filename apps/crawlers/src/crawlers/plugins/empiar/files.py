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

    async def find_gain_file(  # noqa: PLR0911, PLR0912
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
            file_names = [entry.name for entry in entries if not entry.is_dir]

            for entry in entries:
                if not entry.is_dir and _is_gain_file(entry.name):
                    return Ok(urljoin(url, entry.name))

            by_extension = _find_gain_by_extension(file_names)
            if by_extension:
                return Ok(urljoin(url, by_extension))

            for entry in entries:
                if entry.is_dir and _is_gain_file(entry.name):
                    found = await self._search_gain_in_subdir(
                        urljoin(url, entry.name),
                        max_subdir_depth,
                    )
                    if isinstance(found, Err):
                        return Err(found.value)
                    if found.value:
                        return Ok(found.value)

            if url == root:
                break
            parent = _parent_url(url)
            if not parent.startswith(root):
                break
            url = parent

        return Ok(None)

    async def _search_gain_in_subdir(  # noqa: PLR0911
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
        files = [entry for entry in entries if not entry.is_dir]
        directories = [entry for entry in entries if entry.is_dir]

        for entry in files:
            if _is_gain_file(entry.name):
                return Ok(urljoin(directory_url, entry.name))

        by_extension = _find_gain_by_extension([entry.name for entry in files])
        if by_extension:
            return Ok(urljoin(directory_url, by_extension))

        if len(files) == 1 and not directories:
            return Ok(urljoin(directory_url, files[0].name))

        for entry in directories:
            found = await self._search_gain_in_subdir(
                urljoin(directory_url, entry.name),
                max_depth - 1,
            )
            if isinstance(found, Err):
                return Err(found.value)
            if found.value:
                return Ok(found.value)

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
