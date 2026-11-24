"""Tests for the EMPIAR dataset and DataCite parser."""

from crawlers.plugins.empiar.models import EmpiarDatasetFiles
from crawlers.plugins.empiar.parser import parse_empiar_entry, pick_movie_imageset


def test_parse_empiar_entry_builds_dataset_and_datacite_metadata() -> None:
    entry = {
        "title": "Cryo-EM structure of TMV in water",
        "entry_doi": "10.6019/EMPIAR-10305",
        "deposition_date": "2019-08-13",
        "release_date": "2019-09-27",
        "update_date": "2019-09-28",
        "experiment_type": "EMDB",
        "authors": [
            {
                "author": {
                    "name": "Weis F",
                    "author_orcid": "0000-0002-8137-3532",
                }
            }
        ],
        "citation": [{"doi": "10.15252/embr.201948451"}],
    }
    imageset = {
        "name": "Raw movies of the TMV in water sample",
        "category": "micrographs - multiframe",
        "details": "Raw TIFF frames without gain correction.",
    }
    discovered = EmpiarDatasetFiles(
        movies=["https://example.org/data/movie%2001.tif"],
        gain="https://example.org/data/gain.dm4",
        pattern="*.tif",
    )

    parsed = parse_empiar_entry(10305, entry, imageset, discovered)

    assert parsed.name == "EMPIAR-10305 - Cryo-EM structure of TMV in water"
    assert parsed.target_dir == "EMPIAR-10305"
    assert [file.path for file in parsed.files] == ["movie 01.tif", "gain.dm4"]
    assert parsed.metadata_xml is not None
    assert 'identifierType="DOI">10.6019/EMPIAR-10305<' in parsed.metadata_xml
    assert "Weis F" in parsed.metadata_xml
    assert "https://orcid.org/0000-0002-8137-3532" in parsed.metadata_xml
    assert "publicationYear>2019<" in parsed.metadata_xml
    assert 'dateType="Submitted">2019-08-13<' in parsed.metadata_xml
    assert 'dateType="Issued">2019-09-27<' in parsed.metadata_xml
    assert 'dateType="Updated">2019-09-28<' in parsed.metadata_xml
    assert "Raw TIFF frames without gain correction." in parsed.metadata_xml
    assert "10.15252/embr.201948451" in parsed.metadata_xml


def test_parse_empiar_entry_falls_back_when_doi_and_authors_are_missing() -> None:
    parsed = parse_empiar_entry(
        10001,
        {"title": "Fallback entry", "release_date": "2018-01-02"},
        {},
        EmpiarDatasetFiles(
            movies=["https://example.org/movie.mrc"],
            gain="https://example.org/gain.dm4",
        ),
    )

    assert parsed.metadata_xml is not None
    assert 'identifierType="URL">https://www.ebi.ac.uk/empiar/EMPIAR-10001<' in (
        parsed.metadata_xml
    )
    assert "EMPIAR" in parsed.metadata_xml


def test_pick_movie_imageset_prefers_multiframe_category() -> None:
    picked = pick_movie_imageset(
        [
            {"category": "other", "directory": "other"},
            {"category": "micrographs - multiframe", "directory": "movies"},
        ]
    )

    assert picked is not None
    assert picked["directory"] == "movies"
