"""Tests for crawl run workspace artifacts."""

import json
from pathlib import Path

from crawlers.core.workspace import RunContext


async def test_config_snapshot_serializes_paths(tmp_path: Path) -> None:
    run_dir = tmp_path / "run"
    ctx = RunContext(run_dir, config=object())

    await ctx.open(
        config_snapshot={
            "plugin": "empiar",
            "config": {"ids_file": tmp_path / "empiar-ids.txt"},
        }
    )
    await ctx.close()

    snapshot = json.loads((run_dir / "config.json").read_text())
    assert snapshot["config"]["ids_file"] == str(tmp_path / "empiar-ids.txt")
