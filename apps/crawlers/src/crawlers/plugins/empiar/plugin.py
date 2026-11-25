"""Crawler plugin for EMPIAR cryo-electron microscopy datasets."""

__author__ = "Mateusz Zajac"
__copyright__ = "Copyright (C) 2026 Onedata (onedata.org)"
__license__ = "This software is released under the MIT license cited in LICENSE.txt"

from collections.abc import AsyncIterator
from contextlib import AsyncExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any

from crawlers.core import (
    CliAlias,
    CliPositional,
    ConfigBase,
    CrawlConfig,
    CrawlerPlugin,
    Err,
    HttpClient,
    HttpConfig,
    JsonObject,
    Ok,
    Result,
    RunContext,
    model_validator,
    opt,
)
from crawlers.core.dataset import OnedataDataset
from crawlers.plugins.empiar.api import EmpiarApiClient
from crawlers.plugins.empiar.files import EmpiarFileDiscovery
from crawlers.plugins.empiar.models import EmdbMicroscopyMetadata
from crawlers.plugins.empiar.parser import (
    find_emdb_cross_reference,
    parse_emdb_microscopy,
    parse_empiar_entry,
    pick_movie_imageset,
    resolve_microscopy_params,
)
from crawlers.ui import console


@dataclass(frozen=True)
class _SelectedMovieImageset:
    """Movie imageset metadata and its validated directory hint."""

    metadata: JsonObject
    directory_hint: str


class EmpiarApiConfig(HttpConfig):
    """HTTP endpoints and retry settings used by the EMPIAR crawler."""

    base_url: str = opt("https://www.ebi.ac.uk/empiar/api", description="EMPIAR API base URL")

    emdb_base_url: str = opt(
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


class EmpiarSelection(ConfigBase):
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

    @model_validator
    def _validate_selection(self) -> None:
        selected_modes = 0

        if self.entries:
            selected_modes += 1

        if self.ids_file is not None:
            selected_modes += 1

        if self.all_entries:
            selected_modes += 1

        from_id = self.from_id
        to_id = self.to_id
        is_from_selected = from_id is not None
        is_to_selected = to_id is not None
        if is_from_selected or is_to_selected:
            selected_modes += 1
            if from_id is not None and to_id is not None and from_id > to_id:
                raise ValueError("--from must not be greater than --to")

        if selected_modes != 1:
            raise ValueError(
                "Choose exactly one entry selection method: positional IDs, --ids-file, "
                "--all, or the --from/--to range"
            )


class EmpiarCrawlConfig(EmpiarSelection, EmpiarApiConfig, CrawlConfig, kw_only=True):
    """Full crawl config."""

    page_size: int = opt(100, description="Items per API page")


class EmpiarPlugin(CrawlerPlugin[int, EmpiarCrawlConfig]):
    """Crawler for EMPIAR Cryo-EM datasets."""

    name = "empiar"
    description = "Crawler for EMPIAR Cryo-EM datasets"
    config_class = EmpiarCrawlConfig

    _api_client: EmpiarApiClient
    _file_discovery: EmpiarFileDiscovery

    async def setup(self, ctx: RunContext[EmpiarCrawlConfig], stack: AsyncExitStack) -> None:
        """Open the shared HTTP client and initialize EMPIAR services."""
        http = await stack.enter_async_context(HttpClient.from_config(ctx.config))
        self._api_client = EmpiarApiClient(
            http, emdb_base_url=ctx.config.emdb_base_url, search_base_url=ctx.config.search_base_url
        )
        self._file_discovery = EmpiarFileDiscovery(
            self._api_client,
            files_base_url=ctx.config.files_base_url,
        )

    def run_context_name(self, config: EmpiarCrawlConfig) -> str:
        if config.entries:
            return (
                str(config.entries[0])
                if len(config.entries) == 1
                else f"selected-{len(config.entries)}"
            )

        if config.ids_file:
            return config.ids_file.stem

        if config.from_id is not None and config.to_id is not None:
            return f"from-{config.from_id}-to-{config.to_id}"

        if config.from_id is not None:
            return f"from-{config.from_id}"

        if config.to_id is not None:
            return f"to-{config.to_id}"

        return "all"

    async def _iterate_from_entries(self, ctx: RunContext[EmpiarCrawlConfig]) -> AsyncIterator[int]:
        for entry_id in ctx.config.entries:
            yield entry_id

    async def _iterate_from_file(self, ctx: RunContext[EmpiarCrawlConfig]) -> AsyncIterator[int]:
        ids_file = ctx.config.ids_file
        if ids_file is None:
            return

        for entry_id in _read_entry_ids(ids_file):
            yield entry_id

    async def _iterate_from_range(self, ctx: RunContext[EmpiarCrawlConfig]) -> AsyncIterator[int]:
        result = await self._api_client.get_entry_ids(
            from_id=ctx.config.from_id, to_id=ctx.config.to_id, page_size=ctx.config.page_size
        )
        if isinstance(result, Err):
            raise RuntimeError(f"Failed to search EMPIAR: {result.value}")

        for entry_id in result.value:
            yield entry_id

    async def iterate_datasets(
        self,
        ctx: RunContext[EmpiarCrawlConfig],
    ) -> AsyncIterator[int]:
        """
        Yield EMPIAR IDs selected positionally, from a file, or by search range.

        EBI range-search results are sorted by the API facade because their
        upstream order is not stable. Explicit positional and file selections
        retain the order supplied by the user.
        """
        iterator: AsyncIterator[int]

        if ctx.config.entries:
            iterator = self._iterate_from_entries(ctx)
        elif ctx.config.ids_file is not None:
            iterator = self._iterate_from_file(ctx)
        elif (
            ctx.config.all_entries or ctx.config.from_id is not None or ctx.config.to_id is not None
        ):
            iterator = self._iterate_from_range(ctx)
        else:
            return

        max_records = ctx.config.max_records
        yielded = 0

        async for entry_id in iterator:
            if max_records is not None and yielded >= max_records:
                return

            yield entry_id
            yielded += 1

    async def process(
        self,
        entry_id: int,
        /,
    ) -> Result[OnedataDataset, Any] | None:
        """
        Fetch, discover, enrich, and map one EMPIAR entry.

        Required EMPIAR metadata and file-listing failures are propagated as
        ``Err``. Entries without a usable movie imageset, gain, movie pattern,
        or gain orientation are skipped. EMDB enrichment is optional and falls
        back to legacy microscopy defaults when unavailable.
        """
        entry_result = await self._api_client.get_entry(entry_id)
        if isinstance(entry_result, Err):
            return entry_result

        entry = entry_result.value
        if not entry:
            console.debug(f"Skipping EMPIAR-{entry_id}: no metadata returned")
            return None

        selected_imageset = _select_movie_imageset(entry_id, entry)
        if selected_imageset is None:
            return None

        discovered_result = await self._file_discovery.get_movies(
            entry_id,
            selected_imageset.directory_hint,
        )
        if isinstance(discovered_result, Err):
            return discovered_result

        discovered = discovered_result.value
        if discovered is None:
            console.debug(f"Skipping EMPIAR-{entry_id}: movie and gain discovery failed")
            return None

        emdb_metadata = await self._fetch_optional_emdb_metadata(entry_id, entry)

        microscopy_params = resolve_microscopy_params(
            selected_imageset.metadata,
            emdb_metadata,
        )
        dataset = parse_empiar_entry(
            entry_id,
            entry,
            selected_imageset.metadata,
            discovered,
            microscopy_params,
        )
        return Ok(dataset) if dataset is not None else None

    async def _fetch_optional_emdb_metadata(
        self,
        entry_id: int,
        entry: JsonObject,
    ) -> EmdbMicroscopyMetadata | None:
        """
        Fetch and parse optional EMDB microscopy metadata.

        EMDB transport failures are logged at debug level and intentionally
        return None so downstream resolution uses the legacy defaults.
        """
        cross_reference = find_emdb_cross_reference(entry)
        if cross_reference is None:
            return None

        result = await self._api_client.get_emdb_entry(cross_reference)
        if isinstance(result, Err):
            console.debug(
                f"EMPIAR-{entry_id}: failed to fetch optional {cross_reference} "
                f"metadata: {result.value}"
            )
            return None

        return parse_emdb_microscopy(result.value)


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
        entry_ids.append(int(value))

    return entry_ids
