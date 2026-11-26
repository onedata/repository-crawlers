"""Tests for the EMPIAR dataset parser."""

from crawlers.plugins.empiar.models import EmpiarDatasetFiles, MicroscopyParams
from crawlers.plugins.empiar.parser import parse_empiar_entry


def test_parse_empiar_entry_returns_parsed_record() -> None:
    entry = {
        "title": "Cryo-EM structure of TMV in water",
        "entry_doi": "10.6019/EMPIAR-10305",
        "release_date": "2019-09-27",
        "authors": [
            {
                "author": {
                    "name": "Weis F",
                }
            }
        ],
    }
    imageset = {
        "name": "Raw movies of the TMV in water sample",
        "category": "micrographs - multiframe",
        "details": "Raw TIFF frames without gain correction (r/f 0).",
    }
    discovered = EmpiarDatasetFiles(
        movies=["https://example.org/data/movie%2001.tif"],
        gain="https://example.org/data/gain.dm4",
        pattern="*.tif",
    )

    parsed = parse_empiar_entry(
        10305,
        entry,
        imageset,
        discovered,
        MicroscopyParams(spherical_aberration=2.7, dose_per_frame=1.0),
    )

    assert parsed is not None
    assert parsed.name == "EMPIAR-10305 - Cryo-EM structure of TMV in water"
    assert parsed.files[0].url == "https://example.org/data/movie%2001.tif"
    assert parsed.files[0].path == "movie 01.tif"
    assert parsed.metadata_xml is not None
    assert 'identifierType="DOI">10.6019/EMPIAR-10305<' in parsed.metadata_xml
    assert "Weis F" in parsed.metadata_xml
    assert "publicationYear>2019<" in parsed.metadata_xml


def test_parse_empiar_entry_skips_record_without_gain_orientation() -> None:
    parsed = parse_empiar_entry(
        10001,
        {"title": "Entry without orientation", "release_date": "2018-01-02"},
        {"details": "Raw frames without gain correction."},
        EmpiarDatasetFiles(
            movies=["https://example.org/movie.mrc"],
            gain="https://example.org/gain.dm4",
            pattern="*.mrc",
        ),
        MicroscopyParams(spherical_aberration=2.7, dose_per_frame=1.0),
    )

    assert parsed is None
