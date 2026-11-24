from collections.abc import AsyncIterator
from contextlib import AsyncExitStack
from pathlib import Path, PurePosixPath
from typing import Annotated, Any
from urllib.parse import unquote, urlparse

from confline import opt
from confline.config.base import ConfigBase
from confline.config.validators import model_validator
from crawlers.core import (
    CliAlias,
    CliPositional,
    CrawlConfig,
    CrawlerPlugin,
    HttpClient,
    HttpConfig,
    Ok,
    Result,
    RunContext,
)
from crawlers.core.dataset import OnedataDataset, OnedataFile
from crawlers.core.result import JsonObject
from crawlers.plugins.empiar.api import EmpiarApiClient
from crawlers.plugins.empiar.files import EmpiarFileDiscovery
from crawlers.ui import console

MOVIE_CATEGORY_PRIORITY = [
    "micrographs - multiframe",
    "micrographs - multi-frame",
]


class EmpiarApiConfig(HttpConfig):
    """Base HTTP config — also used by non-crawl commands."""

    base_url: str = opt("https://www.ebi.ac.uk/empiar/api", description="EMPIAR API base URL")

    emdb_base_url: str = opt(
        "https://www.ebi.ac.uk/emdb/api/entry/",
        description="EMDB API base URL",
    )

    files_base_url: str = opt(
        "https://ftp.ebi.ac.uk/empiar/world_availability/",
        description="EMPIAR API FTP base URL",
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
                raise ValueError("--from must not be greater that --to")

        if selected_modes != 1:
            raise ValueError(
                "Choose exactly one type of giving ids: positional IDs, --ids-file, --all, "
                "or the --from/--to range"
            )


class EmpiarCrawlConfig(EmpiarSelection, EmpiarApiConfig, CrawlConfig, kw_only=True):
    """Full crawl config."""

    page_size: int = opt(100, description="Items per API page")


class EmpiarPlugin(CrawlerPlugin[int, EmpiarCrawlConfig]):
    """Crawler for EMPIAR Cryo-EM datasets."""

    name = "empiar"
    description = "Crawler for EMPIAR Cryo-EM datasets"
    config_class = EmpiarCrawlConfig

    _api: EmpiarApiClient
    _files: EmpiarFileDiscovery

    async def setup(self, ctx: RunContext[EmpiarCrawlConfig], stack: AsyncExitStack) -> None:
        http = await stack.enter_async_context(HttpClient.from_config(ctx.config))
        self._api = EmpiarApiClient(
            http, emdb_base_url=ctx.config.emdb_base_url, search_base_url=ctx.config.search_base_url
        )
        self._files = EmpiarFileDiscovery(
            self._api,
            files_base_url=ctx.config.files_base_url,
        )

    def run_context_name(self, config: EmpiarCrawlConfig) -> str:
        if config.entries:
            if len(config.entries) == 1:
                return str(config.entries[0])
            return f"selected-{len(config.entries)}"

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

        for line in ids_file.read_text().splitlines():
            yield int(line)

    async def _iterate_from_range(self, ctx: RunContext[EmpiarCrawlConfig]) -> AsyncIterator[int]:
        entries = await self._api.get_entry_ids(
            from_id=ctx.config.from_id, to_id=ctx.config.to_id, page_size=ctx.config.page_size
        )
        for entry_id in entries:
            yield entry_id

    async def iterate_datasets(
        self,
        ctx: RunContext[EmpiarCrawlConfig],
    ) -> AsyncIterator[int]:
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
        entry = await self._api.get_entry(entry_id)
        if not entry:
            console.debug(f"Skipping EMPIAR-{entry_id}: no metadata returned")
            return None

        imageset = _pick_movie_imageset(entry.get("imagesets", []))
        if not imageset:
            console.debug(f"Skipping EMPIAR-{entry_id}: no movie imageset found")
            return None
        directory_hint = imageset.get("directory")
        if not directory_hint:
            console.debug(f"Skipping EMPIAR-{entry_id}: selected imageset has no directory")
            return None

        discovered = await self._files.get_movies(entry_id, directory_hint)
        if discovered is None:
            console.debug(f"Skipping EMPIAR-{entry_id}: movie and gain discovery failed")
            return None

        title = entry.get("title", "")
        root_dir = f"EMPIAR-{entry_id}"
        dataset_name = f"{root_dir} - {title}" if title else root_dir

        files = [
            OnedataFile(
                path=_filename_from_url(url),
                url=url,
            )
            for url in discovered.movies
        ]
        files.append(OnedataFile(path=_filename_from_url(discovered.gain), url=discovered.gain))

        dataset = OnedataDataset(
            name=dataset_name,
            target_dir=f"EMPIAR-{entry_id}",
            pid=None,
            metadata_xml=None,
            files=tuple(files),
        )

        return Ok(dataset)


def _filename_from_url(url: str) -> str:
    path = unquote(urlparse(url).path)
    return PurePosixPath(path).name


def _pick_movie_imageset(imagesets: list[JsonObject]) -> JsonObject | None:
    if not imagesets:
        return None
    for wanted in MOVIE_CATEGORY_PRIORITY:
        for im in imagesets:
            if (im.get("category") or "").lower() == wanted:
                return im
    for im in imagesets:
        if "multiframe" in (im.get("category") or "").lower():
            return im
    return imagesets[0]
