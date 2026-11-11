"""Tests for the TopAnat plugin's iteration over its seed list."""

__author__ = "Bartosz Walkowicz"
__copyright__ = "Copyright (C) 2026 Onedata (onedata.org)"
__license__ = "This software is released under the MIT license cited in LICENSE.txt"

import asyncio
from types import SimpleNamespace

from crawlers.plugins.topanat.models import DEFAULT_SEEDS_PATH
from crawlers.plugins.topanat.plugin import TopanatPlugin


def test_iterate_datasets_yields_at_most_max_records() -> None:
    ctx = SimpleNamespace(config=SimpleNamespace(seeds=str(DEFAULT_SEEDS_PATH), max_records=2))

    async def collect() -> list:
        # The method reads only `ctx.config`, so no plugin instance is needed.
        return [entry async for entry in TopanatPlugin.iterate_datasets(None, ctx)]

    assert len(asyncio.run(collect())) == 2
