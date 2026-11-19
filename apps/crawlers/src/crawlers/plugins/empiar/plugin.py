from pathlib import Path
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack
from typing import Any, Annotated

from crawlers.plugins.empiar.api import EmpiarApiClient
from crawlers.core import (
    CrawlerPlugin, HttpClient, Ok, Result, RunContext, CliPositional, CliAlias, CrawlConfig, HttpConfig
)
from confline import MutuallyExclusiveGroup, opt
from crawlers.core.dataset import OnedataDataset, OnedataFile


class EmpiarApiConfig(HttpConfig):
    """Base HTTP config — also used by non-crawl commands."""

    base_url: str = opt("https://www.ebi.ac.uk/empiar/api/entry/", description="EMPIAR API base URL")
    emdb_base_url: str = opt("https://www.ebi.ac.uk/emdb/api/entry/", description="EMDB API base URL")
    files_base_url: str = opt("https://ftp.ebi.ac.uk/empiar/world_availability/", description="EMPIAR API FTP base URL")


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


class EmpiarPlugin(CrawlerPlugin[dict, EmpiarCrawlConfig]):
    """Crawler for EMPIAR Cryo-EM datasets."""

    name = "empiar"
    description = "Crawler for EMPIAR Cryo-EM datasets"
    config_class = EmpiarCrawlConfig

    _api: EmpiarApiClient
    _http: HttpClient

    async def setup(self, ctx: RunContext[EmpiarCrawlConfig], stack: AsyncExitStack) -> None:
        http = await stack.enter_async_context(
            HttpClient.from_config(ctx.config)
        )
        self._api = EmpiarApiClient(http)

    def run_context_name(self, config: EmpiarCrawlConfig) -> str:
        return "selected"

    async def iterate_datasets(
        self,
        ctx: RunContext[EmpiarCrawlConfig],
    ) -> AsyncIterator[str]:
        for entry_id in ctx.config.entries:
            yield entry_id

    async def process(
        self,
        entry_id: str,
        /,
    ) -> Result[OnedataDataset, Any] | None:
        dataset = OnedataDataset(
            name=f"Template EMPIAR dataset {entry_id}",
            target_dir=entry_id,
            pid=None,
            metadata_xml=None,
            files=(
                OnedataFile(
                    path="metadata.json",
                    url=(
                        "https://www.ebi.ac.uk/empiar/api/entry/"
                        f"{entry_id}"
                    ),
                ),
            ),
        )

        return Ok(dataset)