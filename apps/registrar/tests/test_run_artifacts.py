"""Tests for the files that a registration run writes into its directory."""

__author__ = "Bartosz Walkowicz"
__copyright__ = "Copyright (C) 2026 Onedata (onedata.org)"
__license__ = "This software is released under the MIT license cited in LICENSE.txt"

from pathlib import Path

import yaml

from confline import SECRET_PLACEHOLDER
from registrar.config import RegisterConfig, Tokens
from registrar.run_artifacts import dump_config


def test_dump_config_masks_the_tokens(tmp_path: Path) -> None:
    config = RegisterConfig(
        datasets_file=Path("datasets.jsonl"),
        tokens=Tokens(admin_token="admin-secret", space_owner_token="owner-secret"),
    )

    dump_config(tmp_path, config)

    text = (tmp_path / "config.yaml").read_text()
    assert "admin-secret" not in text
    assert "owner-secret" not in text
    dumped = yaml.safe_load(text)
    assert dumped["tokens"] == {
        "admin_token": SECRET_PLACEHOLDER,
        "space_owner_token": SECRET_PLACEHOLDER,
    }
    assert dumped["datasets_file"] == "datasets.jsonl"
