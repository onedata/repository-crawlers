"""Cryo-EM crawler plugin backed by EMPIAR datasets."""

__author__ = "Mateusz Zajac"
__copyright__ = "Copyright (C) 2026 Onedata (onedata.org)"
__license__ = "This software is released under the MIT license cited in LICENSE.txt"

from collections.abc import AsyncIterator
from contextlib import AsyncExitStack
from dataclasses import dataclass
from http import HTTPStatus
from pathlib import Path
from typing import Annotated, Any, assert_never

from crawlers.core import (
    CliAlias,
    CliPositional,
    ConfigBase,
    CrawlConfig,
    CrawlerPlugin,
    Err,
    HttpClient,
    HttpConfig,
    HttpFailure,
    JsonObject,
    Ok,
    ResponseFailure,
    Result,
    RunContext,
    model_validator,
    opt,
)
from crawlers.core.dataset import OnedataDataset
from crawlers.plugins.cryoem.api import EmpiarApiClient
from crawlers.plugins.cryoem.emdb import find_emdb_cross_references
from crawlers.plugins.cryoem.files import CryoemFileDiscovery
from crawlers.plugins.cryoem.models import CryoemFileDiscoveryLimits
from crawlers.plugins.cryoem.parser import parse_empiar_entry, pick_movie_imageset
from crawlers.plugins.cryoem.scipion import parse_gain_orientation
from crawlers.ui import console

_MIN_EMPIAR_ID = 10_000
_MAX_EMPIAR_ID = 99_999


@dataclass(frozen=True)
class _SelectedMovieImageset:
    """Movie imageset metadata and its validated directory hint."""

    metadata: JsonObject
    directory_hint: str


class EmpiarApiConfig(HttpConfig):
    """HTTP endpoints and retry settings used by the EMPIAR crawler."""

    base_url: str = opt("https://www.ebi.ac.uk/empiar/api", description="EMPIAR API base URL")

    emdb_entry_url: str = opt(
        "https://www.ebi.ac.uk/emdb/api/entry/",
        description="EMDB API base URL",
    )

    files_base_url: str = opt(
        "https://ftp.ebi.ac.uk/empiar/world_availability/",
        description="EMPIAR public file-listing base URL",
    )

    search_base_url: str = opt(
        "https://www.ebi.ac.uk/ebisearch/ws/rest/empiar",
        description="EBI Search endpoint for discovering EMPIAR entries",
    )


@dataclass(frozen=True)
class _EntryIds:
    ids: tuple[int, ...]


@dataclass(frozen=True)
class _IdsFile:
    path: Path


@dataclass(frozen=True)
class _AccessionRange:
    from_id: int | None
    to_id: int | None


type _EmpiarSelection = _EntryIds | _IdsFile | _AccessionRange


class EmpiarSelectionConfig(ConfigBase):
    """Choose exactly one way to select EMPIAR entries."""

    entries: Annotated[tuple[int, ...], CliPositional] = opt(
        default_factory=tuple,
        metavar="EMPIAR_ID",
        description="Specific EMPIAR entry IDs",
    )

    ids_file: Path | None = opt(
        None,
        description="File containing EMPIAR entry IDs",
    )

    all_entries: Annotated[bool, CliAlias("--all")] = opt(
        False,
        description="Crawl every available EMPIAR entry",
    )

    from_id: Annotated[int | None, CliAlias("--from")] = opt(
        None, description="Crawl EMPIAR entries starting from id"
    )

    to_id: Annotated[int | None, CliAlias("--to")] = opt(
        None, description="Crawl EMPIAR entries until id"
    )

    @property
    def selection(self) -> _EmpiarSelection:
        selections: list[_EmpiarSelection] = []
        if self.entries:
            selections.append(_EntryIds(self.entries))

        if self.ids_file is not None:
            selections.append(_IdsFile(self.ids_file))

        if self.all_entries:
            selections.append(_AccessionRange(None, None))

        if self.from_id is not None or self.to_id is not None:
            selections.append(_AccessionRange(self.from_id, self.to_id))

        if len(selections) != 1:
            raise ValueError(
                "Choose exactly one entry selection method: positional IDs, --ids-file, "
                "--all, or the --from/--to range"
            )

        return selections[0]

    @model_validator
    def _validate_selection(self) -> None:
        selection = self.selection

        match selection:
            case _EntryIds(ids=entry_ids):
                for entry_id in entry_ids:
                    _validate_entry_id(entry_id)

            case _IdsFile():
                pass

            case _AccessionRange(from_id=from_id, to_id=to_id):
                if from_id is not None:
                    _validate_entry_id(from_id)

                if to_id is not None:
                    _validate_entry_id(to_id)

                if from_id is not None and to_id is not None and from_id > to_id:
                    raise ValueError("--from must not be greater than --to")

            case _:
                assert_never(selection)


class CryoemFileDiscoveryConfig(ConfigBase):
    """Limits for Cryo-EM movie and gain discovery in the EMPIAR file tree."""

    gain_max_levels_up: int = opt(
        2,
        description="Maximum number of parent directories searched for gain files",
    )
    gain_subdir_max_depth: int = opt(
        2,
        description="Maximum depth searched inside gain-related directories",
    )
    movies_dir_bfs_max_nodes: int = opt(
        200,
        description="Maximum number of directories listed while locating the movie directory",
    )
    movies_dir_bfs_max_depth: int = opt(
        5,
        description="Maximum directory depth searched while locating the movie directory",
    )
    movies_dir_refine_max_depth: int = opt(
        3,
        description="Maximum single-child descent depth used to refine the movie directory",
    )

    def to_file_discovery_limits(self) -> CryoemFileDiscoveryLimits:
        """Build the limits used by EMPIAR file discovery."""
        return CryoemFileDiscoveryLimits(
            gain_max_levels_up=self.gain_max_levels_up,
            gain_subdir_max_depth=self.gain_subdir_max_depth,
            movies_dir_bfs_max_nodes=self.movies_dir_bfs_max_nodes,
            movies_dir_bfs_max_depth=self.movies_dir_bfs_max_depth,
            movies_dir_refine_max_depth=self.movies_dir_refine_max_depth,
        )

    @model_validator
    def _validate_limits(self) -> None:
        if self.gain_max_levels_up < 0:
            raise ValueError("--gain-max-levels-up must not be negative")
        if self.gain_subdir_max_depth < 0:
            raise ValueError("--gain-subdir-max-depth must not be negative")
        if self.movies_dir_bfs_max_nodes <= 0:
            raise ValueError("--movies-dir-bfs-max-nodes must be greater than zero")
        if self.movies_dir_bfs_max_depth < 0:
            raise ValueError("--movies-dir-bfs-max-depth must not be negative")
        if self.movies_dir_refine_max_depth < 0:
            raise ValueError("--movies-dir-refine-max-depth must not be negative")


class CryoemCrawlConfig(
    EmpiarSelectionConfig,
    EmpiarApiConfig,
    CryoemFileDiscoveryConfig,
    CrawlConfig,
    kw_only=True,
):
    """Full crawl config.

    URL validation defaults to disabled because file URLs come directly from
    EBI directory listings. Probing every listed movie again with HEAD adds
    substantial load and can reject large deposits when probes queue behind
    the HTTP connection-pool limit and time out. Concurrency defaults to 64
    because 128 workers caused EMPIAR API timeouts in repeated crawl tests.
    """

    no_url_validation: bool = opt(
        True,
        description="Disable HEAD-probe URL validation before persistence",
    )

    concurrency: int = opt(64, description="Number of concurrent workers")

    page_size: int = opt(100, description="Items per API page")

    @model_validator
    def _validate_page_size(self) -> None:
        if self.page_size <= 0:
            raise ValueError("--page-size must be greater than zero")


class CryoemPlugin(CrawlerPlugin[int, CryoemCrawlConfig]):
    """Crawler for Cryo-EM datasets sourced from EMPIAR."""

    name = "cryoem"
    description = "Crawler for Cryo-EM datasets sourced from EMPIAR"
    config_class = CryoemCrawlConfig

    _api_client: EmpiarApiClient
    _file_discovery: CryoemFileDiscovery

    async def setup(self, ctx: RunContext[CryoemCrawlConfig], stack: AsyncExitStack) -> None:
        """Open the shared HTTP client and initialize EMPIAR services."""
        http = await stack.enter_async_context(HttpClient.from_config(ctx.config))
        self._api_client = EmpiarApiClient(
            http,
            emdb_entry_url=ctx.config.emdb_entry_url,
            search_base_url=ctx.config.search_base_url,
        )
        self._file_discovery = CryoemFileDiscovery(
            self._api_client,
            files_base_url=ctx.config.files_base_url,
            limits=ctx.config.to_file_discovery_limits(),
        )

    def run_context_name(self, config: CryoemCrawlConfig) -> str:
        selection = config.selection

        match selection:
            case _EntryIds(ids=(entry_id,)):
                name = str(entry_id)

            case _EntryIds(ids=entry_ids):
                name = f"selected-{len(entry_ids)}"

            case _IdsFile(path=path):
                name = path.stem

            case _AccessionRange(from_id=from_id, to_id=to_id):
                if from_id is not None and to_id is not None:
                    name = f"from-{from_id}-to-{to_id}"
                elif from_id is not None:
                    name = f"from-{from_id}"
                elif to_id is not None:
                    name = f"to-{to_id}"
                else:
                    name = "all"

            case _:
                assert_never(selection)

        return name

    async def iterate_datasets(
        self,
        ctx: RunContext[CryoemCrawlConfig],
    ) -> AsyncIterator[int]:
        """
        Yield EMPIAR IDs selected positionally, from a file, or by search range.

        EBI range-search results are sorted by the API facade because EBI
        Search does not return accession order. Explicit positional and file
        selections retain the order supplied by the user.
        """
        iterator: AsyncIterator[int]
        selection = ctx.config.selection

        match selection:
            case _EntryIds(ids=entry_ids):
                iterator = self._iterate_from_entries(entry_ids)

            case _IdsFile(path=path):
                iterator = self._iterate_from_file(path)

            case _AccessionRange():
                iterator = self._iterate_from_range(selection, page_size=ctx.config.page_size)

            case _:
                assert_never(selection)

        max_records = ctx.config.max_records
        yielded = 0

        async for entry_id in iterator:
            if max_records is not None and yielded >= max_records:
                return

            yield entry_id
            yielded += 1

    async def process(  # noqa: PLR0911
        self,
        entry_id: int,
        /,
    ) -> Result[OnedataDataset, Any] | None:
        """
        Fetch, discover, enrich, and map one EMPIAR entry.

        Required EMPIAR metadata, file-listing failures, and non-404 failures
        of the first EMDB reference are propagated as `Err`. Entries with no
        metadata, marked obsolete, or without a usable movie imageset, gain,
        movie pattern, or gain orientation are skipped. A missing first EMDB
        reference falls back to the reference workflow's microscopy defaults;
        failures of later references are ignored.
        """
        entry_result = await self._api_client.get_entry(entry_id)
        if isinstance(entry_result, Err):
            return entry_result

        entry = entry_result.value
        if not entry or entry.get("obsolete_date"):
            reason = "no metadata returned" if not entry else "entry is obsolete"
            console.debug(f"Skipping EMPIAR-{entry_id}: {reason}")
            return None

        selected_imageset = _select_movie_imageset(entry_id, entry)
        if selected_imageset is None:
            return None

        gain_params = parse_gain_orientation(selected_imageset.metadata)
        if gain_params is None:
            console.debug(f"Skipping EMPIAR-{entry_id}: gain orientation not recognized")
            return None

        discovered_result = await self._file_discovery.discover_dataset_files(
            entry_id,
            selected_imageset.directory_hint,
        )
        if isinstance(discovered_result, Err):
            return discovered_result

        discovered = discovered_result.value
        if discovered is None:
            return None

        emdb_result = await self._fetch_emdb_entries(entry_id, entry)
        if isinstance(emdb_result, Err):
            return emdb_result

        emdb_entries = emdb_result.value
        dataset = parse_empiar_entry(
            entry_id,
            entry,
            gain_params,
            selected_imageset.metadata,
            discovered,
            emdb_entries,
        )
        return Ok(dataset)

    async def _iterate_from_entries(self, entry_ids: tuple[int, ...]) -> AsyncIterator[int]:
        for entry_id in entry_ids:
            yield entry_id

    async def _iterate_from_file(self, path: Path) -> AsyncIterator[int]:
        for entry_id in _read_entry_ids(path):
            yield entry_id

    async def _iterate_from_range(
        self,
        selection: _AccessionRange,
        *,
        page_size: int,
    ) -> AsyncIterator[int]:
        result = await self._api_client.get_entry_ids(
            from_id=selection.from_id,
            to_id=selection.to_id,
            page_size=page_size,
        )
        if isinstance(result, Err):
            raise RuntimeError(f"Failed to search EMPIAR: {result.value.to_json()}")

        for entry_id in result.value:
            yield entry_id

    async def _fetch_emdb_entries(
        self,
        entry_id: int,
        entry: JsonObject,
    ) -> Result[dict[str, JsonObject], HttpFailure]:
        """
        Fetch linked EMDB entries, requiring the first unless it returns 404.

        Failures of later references are logged and ignored because those
        entries contribute only optional subjects.
        """
        entries: dict[str, JsonObject] = {}
        cross_references = find_emdb_cross_references(entry)
        for index, reference in enumerate(cross_references):
            result = await self._api_client.get_emdb_entry(reference)

            match result:
                case Ok(value=data):
                    entries[reference] = data
                case Err(value=ResponseFailure(status=HTTPStatus.NOT_FOUND)):
                    continue
                case Err(value=failure) if index == 0:
                    # A non-404 failure of the technical reference must be retried.
                    return Err(failure)
                case Err(value=failure):
                    console.warning(
                        f"EMPIAR-{entry_id}: failed to fetch optional "
                        f"{reference} metadata: {failure}"
                    )

        return Ok(entries)


def _select_movie_imageset(
    entry_id: int,
    entry: JsonObject,
) -> _SelectedMovieImageset | None:
    """Select a movie imageset and require a non-empty string directory hint."""
    imageset = pick_movie_imageset(entry.get("imagesets", []))
    if not imageset:
        console.debug(f"Skipping EMPIAR-{entry_id}: no movie imageset found")
        return None

    directory_hint = imageset.get("directory")
    if not isinstance(directory_hint, str) or not directory_hint.strip():
        console.debug(f"Skipping EMPIAR-{entry_id}: selected imageset has no directory")
        return None

    return _SelectedMovieImageset(
        metadata=imageset,
        directory_hint=directory_hint,
    )


def _read_entry_ids(path: Path) -> list[int]:
    """Read numeric EMPIAR IDs, ignoring blank lines and comments."""
    entry_ids: list[int] = []
    for line_number, raw_line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        value = raw_line.strip()
        if not value or value.startswith("#"):
            continue

        if not value.isdigit():
            raise ValueError(f"{path}:{line_number}: invalid EMPIAR ID {value!r}")

        entry_id = int(value)
        try:
            _validate_entry_id(entry_id)
        except ValueError as error:
            raise ValueError(f"{path}:{line_number}: {error}") from error

        entry_ids.append(entry_id)

    return entry_ids


def _validate_entry_id(entry_id: int) -> None:
    if not _MIN_EMPIAR_ID <= entry_id <= _MAX_EMPIAR_ID:
        raise ValueError(
            f"EMPIAR ID {entry_id} must be between {_MIN_EMPIAR_ID} and {_MAX_EMPIAR_ID}"
        )
