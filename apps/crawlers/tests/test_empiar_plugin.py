"""Tests for EMPIAR plugin input handling."""

from pathlib import Path

import pytest

from crawlers.plugins.empiar.plugin import _read_entry_ids


def test_read_entry_ids_accepts_numeric_ids_and_ignores_comments(tmp_path: Path) -> None:
    ids_file = tmp_path / "ids.txt"
    ids_file.write_text("# selected entries\n10305\n\n  10100  \n", encoding="utf-8")

    assert _read_entry_ids(ids_file) == [10305, 10100]


def test_read_entry_ids_rejects_prefixed_id_with_line_number(tmp_path: Path) -> None:
    ids_file = tmp_path / "ids.txt"
    ids_file.write_text("10305\nEMPIAR-10100\n", encoding="utf-8")

    with pytest.raises(ValueError, match=r"ids\.txt:2: invalid EMPIAR ID"):
        _read_entry_ids(ids_file)
