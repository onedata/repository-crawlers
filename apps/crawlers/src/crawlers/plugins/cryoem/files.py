"""Discover movie and gain files in EMPIAR's public file tree."""

__author__ = "Mateusz Zajac"
__copyright__ = "Copyright (C) 2026 Onedata (onedata.org)"
__license__ = "This software is released under the MIT license cited in LICENSE.txt"

from collections import Counter, deque
from dataclasses import dataclass
from fnmatch import fnmatchcase
from urllib.parse import quote, unquote

from crawlers.core import Err, HttpFailure, Ok, Result
from crawlers.plugins.cryoem.api import EmpiarApiClient
from crawlers.plugins.cryoem.models import (
    CryoemDatasetFiles,
    CryoemFileDiscoveryLimits,
    ListedFile,
)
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
    """One queued directory URL and its breadth-first traversal depth."""

    url: str
    depth: int


@dataclass(frozen=True)
class _ListedDirectory:
    """An HTTP directory listing paired with its URL."""

    url: str
    entries: list[ListedFile]


class CryoemFileDiscovery:
    """Locate Cryo-EM movie and gain files using EMPIAR directory listings."""

    def __init__(
        self,
        api_client: EmpiarApiClient,
        *,
        files_base_url: str,
        limits: CryoemFileDiscoveryLimits,
    ) -> None:
        self._api_client = api_client
        self._files_base_url = files_base_url.rstrip("/")
        self._limits = limits

    async def discover_dataset_files(
        self,
        entry_id: int,
        directory_hint: str,
    ) -> Result[CryoemDatasetFiles | None, HttpFailure]:
        """
        Discover the movie URLs, gain URL, and movie glob for one EMPIAR entry.

        Return `Ok(None)` when a complete workflow input set cannot be
        identified. Directory-listing failures remain `Err` so temporary
        upstream problems are not reported as missing data.
        """
        movies_directory_result = await self._find_movies_directory(entry_id, directory_hint)
        if isinstance(movies_directory_result, Err):
            return Err(movies_directory_result.value)

        movies_directory = movies_directory_result.value
        if not movies_directory:
            console.debug(
                f"EMPIAR-{entry_id}: movie directory not found for hint {directory_hint!r}"
            )
            return Ok(None)

        gain_file_result = await self._find_gain_file(entry_id, movies_directory)
        if isinstance(gain_file_result, Err):
            return Err(gain_file_result.value)

        gain_file = gain_file_result.value
        if not gain_file:
            console.debug(f"EMPIAR-{entry_id}: gain file not found near {movies_directory.url}")
            return Ok(None)

        entries = movies_directory.entries
        file_pattern = _guess_filepattern(entries, gain_file)
        if not file_pattern:
            console.debug(
                f"EMPIAR-{entry_id}: no supported movie files found in {movies_directory.url}"
            )
            return Ok(None)

        movies = _files_by_pattern(entries, file_pattern, gain_file)
        return Ok(
            CryoemDatasetFiles(
                movies=movies,
                gain=gain_file,
                pattern=file_pattern,
            )
        )

    async def _find_movies_directory(
        self,
        entry_id: int,
        directory_hint: str,
    ) -> Result[_ListedDirectory | None, HttpFailure]:
        """
        Locate and list the actual public movie directory.

        First try the two layouts observed in EMPIAR:

            <root>/<directory>/
            <root>/data/<directory>/

        The second form covers deposits whose API directory already starts
        below `data/`. If neither candidate exists, traverse the entry tree
        for the reported leaf name. Finally, refine the result because some
        deposits place the movie files one level deeper than the API reports.
        """
        if not directory_hint:
            return Ok(None)

        root = f"{self._files_base_url}/{entry_id}"
        directory_hint = directory_hint.strip("/")
        encoded_directory_hint = _encode_directory_hint(directory_hint)
        candidates = (
            f"{root}/{encoded_directory_hint}/",
            f"{root}/data/{encoded_directory_hint}/",
        )

        for candidate in candidates:
            exists_result = await self._api_client.dir_exists(candidate)
            if isinstance(exists_result, Err):
                return Err(exists_result.value)
            if exists_result.value:
                return await self._refine_to_files_dir(entry_id, candidate)

        leaf = unquote(directory_hint.rsplit("/", maxsplit=1)[-1])
        found_result = await self._bfs_find_movies_dir(entry_id, root, leaf)
        if isinstance(found_result, Err):
            return Err(found_result.value)

        if found_result.value:
            return await self._refine_to_files_dir(entry_id, found_result.value)
        return Ok(None)

    async def _find_gain_file(
        self,
        entry_id: int,
        movies_dir: _ListedDirectory,
    ) -> Result[ListedFile | None, HttpFailure]:
        """
        Find a gain file in the movie directory or its nearby parents.

        Search nearby parents without leaving the current
        EMPIAR entry. At each level, first inspect files in that directory,
        then recursively inspect sibling directories whose names suggest gain
        data, such as `gainRefer/`. Return the complete gain URL rather than
        the reference script's `(directory, filename)` pair.
        """

        root = f"{self._files_base_url}/{entry_id}/"
        url = movies_dir.url.rstrip("/") + "/"
        entries = movies_dir.entries
        visited = {
            url,
        }

        for level in range(self._limits.gain_max_levels_up + 1):
            candidate = _find_gain_candidate(entries)
            if candidate:
                return Ok(candidate)

            for entry in entries:
                if entry.is_dir and _is_gain_file(entry):
                    nested_result = await self._search_gain_in_subdir(
                        entry_id,
                        entry.url,
                        self._limits.gain_subdir_max_depth,
                    )
                    if isinstance(nested_result, Err):
                        return Err(nested_result.value)
                    if nested_result.value:
                        return Ok(nested_result.value)

            if url == root:
                break

            if level == self._limits.gain_max_levels_up:
                console.warning(
                    f"EMPIAR-{entry_id}: stopped gain search after checking "
                    f"{self._limits.gain_max_levels_up} parent levels"
                )
                break

            url = _parent_url(url)
            if not url.startswith(root):
                break

            if url in visited:
                break
            visited.add(url)

            entries_result = await self._api_client.list_dir(url)
            if isinstance(entries_result, Err):
                return Err(entries_result.value)
            entries = entries_result.value

        return Ok(None)

    async def _bfs_find_movies_dir(
        self,
        entry_id: int,
        root_url: str,
        leaf_name: str,
    ) -> Result[str | None, HttpFailure]:
        """
        Search an entry's public file tree for a directory named `leaf_name`.

        This fallback is needed because the directory path reported by the
        EMPIAR API does not always match the published file tree. Traversal is
        bounded by both node count and depth, and each exact URL is processed
        at most once.
        """
        queue = deque([_UrlNode(root_url.rstrip("/") + "/", 0)])
        visited: set[str] = set()
        nodes = 0
        depth_limit_reached = False

        while queue and nodes < self._limits.movies_dir_bfs_max_nodes:
            node = queue.popleft()
            if node.url in visited:
                continue

            if node.depth > self._limits.movies_dir_bfs_max_depth:
                depth_limit_reached = True
                continue

            visited.add(node.url)
            nodes += 1

            entries_result = await self._api_client.list_dir(node.url)
            if isinstance(entries_result, Err):
                return Err(entries_result.value)

            for entry in entries_result.value:
                if not entry.is_dir:
                    continue
                child_url = entry.url
                if entry.name.rstrip("/").lower() == leaf_name.lower():
                    return Ok(child_url)
                queue.append(_UrlNode(child_url, node.depth + 1))

        if queue:
            console.warning(
                f"EMPIAR-{entry_id}: stopped movie directory search after "
                f"{self._limits.movies_dir_bfs_max_nodes} listings "
                f"without finding {leaf_name!r}"
            )
        elif depth_limit_reached:
            console.warning(
                f"EMPIAR-{entry_id}: stopped movie directory search at depth "
                f"{self._limits.movies_dir_bfs_max_depth} "
                f"without finding {leaf_name!r}"
            )

        return Ok(None)

    async def _refine_to_files_dir(
        self, entry_id: int, url: str
    ) -> Result[_ListedDirectory, HttpFailure]:
        """
        Descend through sole child directories until files are found.

        Some deposits report a container such as `data/` while the movies
        are actually in its only child directory. Descent stops when files,
        multiple child directories, or the depth limit are encountered.
        """

        depth = 0
        while True:
            entries_result = await self._api_client.list_dir(url)
            if isinstance(entries_result, Err):
                return Err(entries_result.value)

            entries = entries_result.value
            files = [entry for entry in entries if not entry.is_dir]
            directories = [entry for entry in entries if entry.is_dir]

            if files or len(directories) != 1:
                return Ok(_ListedDirectory(url=url, entries=entries))

            if depth == self._limits.movies_dir_refine_max_depth:
                console.warning(
                    f"EMPIAR-{entry_id}: stopped refining movie directory at {url} after "
                    f"{self._limits.movies_dir_refine_max_depth} single-child descents"
                )
                return Ok(_ListedDirectory(url=url, entries=entries))

            url = directories[0].url
            depth += 1

    async def _search_gain_in_subdir(
        self,
        entry_id: int,
        directory_url: str,
        remaining_depth: int,
    ) -> Result[ListedFile | None, HttpFailure]:
        """
        Search recursively inside a directory already identified as gain-related.

        Besides normal filename and extension matching, a dedicated gain
        directory containing one file and no child directories may use that
        file even when its name has no gain keyword. Recursion is limited by
        the configured depth.
        """
        if remaining_depth <= 0:
            console.warning(
                f"EMPIAR-{entry_id}: gain search skipped {directory_url}: "
                "maximum subdirectory depth "
                f"{self._limits.gain_subdir_max_depth} reached"
            )
            return Ok(None)

        directory_url = directory_url.rstrip("/") + "/"
        entries_result = await self._api_client.list_dir(directory_url)
        if isinstance(entries_result, Err):
            return Err(entries_result.value)

        entries = entries_result.value
        directories = [entry for entry in entries if entry.is_dir]

        candidate = _find_gain_candidate(entries, allow_single_file=True)
        if candidate:
            return Ok(candidate)

        for directory in directories:
            result = await self._search_gain_in_subdir(
                entry_id,
                directory.url,
                remaining_depth - 1,
            )
            if isinstance(result, Err):
                return Err(result.value)
            if result.value:
                return Ok(result.value)

        return Ok(None)


def _files_by_pattern(
    entries: list[ListedFile], pattern: str, gain_file: ListedFile
) -> list[ListedFile]:
    """Return URLs for immediate child files matching a glob pattern."""
    results = []
    for entry in entries:
        if entry.is_dir:
            continue
        if entry == gain_file:
            continue
        if not fnmatchcase(entry.name.lower(), pattern.lower()):
            continue
        results.append(entry)
    return results


def _find_gain_candidate(
    entries: list[ListedFile],
    *,
    allow_single_file: bool = False,
) -> ListedFile | None:
    """
    Select a gain file from one directory without traversing children.

    Prefer the first gain-related filename, then one unambiguous Gatan
    `.dm3`/`.dm4` file alongside movies. When `allow_single_file` is
    true, also accept the only file in a directory with no child directories;
    callers enable that heuristic only inside an already gain-related tree.
    """
    files = [entry for entry in entries if not entry.is_dir]
    directories = [entry for entry in entries if entry.is_dir]

    for entry in files:
        if _is_gain_file(entry):
            return entry

    extension_match = _find_gain_by_extension(files)
    if extension_match:
        return extension_match

    if allow_single_file and len(files) == 1 and not directories:
        return files[0]

    return None


def _parent_url(url: str) -> str:
    """Return the URL prefix ending at the parent directory slash."""
    trimmed = url.rstrip("/")
    return trimmed[: trimmed.rfind("/") + 1]


def _encode_directory_hint(directory_hint: str) -> str:
    """Percent-encode each path segment without double-encoding API hints."""
    return "/".join(quote(unquote(segment), safe="") for segment in directory_hint.split("/"))


def _is_gain_file(file: ListedFile) -> bool:
    """Return whether a filename or directory name suggests gain data."""
    name = file.name
    lowered = name.lower()
    return any(keyword in lowered for keyword in _GAIN_KEYWORDS) or lowered.endswith(".gain")


def _extension(file: ListedFile) -> str:
    """Return a lowercase filename extension, including its leading dot."""
    name = file.name
    index = name.rfind(".")
    return name[index:].lower() if index != -1 else ""


def _find_gain_by_extension(files: list[ListedFile]) -> ListedFile | None:
    """
    Find one unambiguous Gatan-format gain file alongside movie files.

    This is a last resort when no filename contains a gain keyword. A single
    `.dm3` or `.dm4` file next to movies in another supported format is
    commonly the gain reference. Multiple Gatan candidates are ambiguous and
    therefore produce no match.
    """
    movie_like = [file for file in files if _extension(file) in _MOVIE_EXTENSIONS]
    if not movie_like:
        return None

    candidates = [file for file in files if _extension(file) in _GAIN_EXTENSIONS]
    return candidates[0] if len(candidates) == 1 else None


def _guess_filepattern(entries: list[ListedFile], gain: ListedFile) -> str | None:
    """
    Determine the Scipion movie glob from extensions present in the directory.

    EMPIAR may declare a generic format such as TIFF while the actual suffix
    is `.tif` rather than `.tiff`; detectors may also produce `.eer` or
    `.mrc` files. The most frequent supported extension is used, preserving
    its spelling from the listed filename.
    """
    files = [entry for entry in entries if not entry.is_dir]
    counts: Counter[str] = Counter()
    for file in files:
        if file == gain:
            continue
        extension = _extension(file)
        if extension in _MOVIE_EXTENSIONS:
            name = file.name
            counts[name[-len(extension) :]] += 1

    if not counts:
        return None

    best_extension, _ = counts.most_common(1)[0]
    return f"*{best_extension}"
