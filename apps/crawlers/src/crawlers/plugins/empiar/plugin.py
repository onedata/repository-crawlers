from collections.abc import AsyncIterator
from contextlib import AsyncExitStack
from pathlib import Path, PurePosixPath
from typing import Annotated, Any
from urllib.parse import unquote, urlparse

from confline import MutuallyExclusiveGroup, opt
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


class EmpiarSelection(MutuallyExclusiveGroup, required=True):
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


class EmpiarCrawlConfig(EmpiarSelection, EmpiarApiConfig, CrawlConfig, kw_only=True):
    """Full crawl config."""

    pass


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
            http,
            emdb_base_url=ctx.config.emdb_base_url,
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

        return "all"

    async def iterate_datasets(
        self,
        ctx: RunContext[EmpiarCrawlConfig],
    ) -> AsyncIterator[int]:
        for entry_id in ctx.config.entries:
            yield entry_id

    async def process(
        self,
        entry_id: int,
        /,
    ) -> Result[OnedataDataset, Any] | None:
        entry = await self._api.get_entry(entry_id)
        imageset = _pick_movie_imageset(entry.get("imagesets", []))
        if not imageset:
            return None
        directory_hint = imageset.get("directory")
        if not directory_hint:
            return None

        discovered = await self._files.get_movies(entry_id, directory_hint)
        if discovered is None:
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
