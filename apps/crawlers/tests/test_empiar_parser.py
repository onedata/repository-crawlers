"""Tests for the EMPIAR dataset parser."""

from crawlers.plugins.empiar.models import EmpiarDatasetFiles, ListedFile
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
                    "author_orcid": "0000-0002-8137-3532",
                    "organization": "Example Institute",
                }
            }
        ],
        "principal_investigator": [
            {
                "first_name": "Ada",
                "last_name": "Lovelace",
                "author_orcid": "0000-0000-0000-0001",
                "organization": "Example Laboratory",
            }
        ],
        "corresponding_author": {
            "author": {
                "first_name": "Grace",
                "last_name": "Hopper",
            }
        },
        "citation": [{"language": "english"}],
        "grant_references": [{"funding_body": "Example Funder", "code": "ABC-123"}],
    }
    imageset = {
        "name": "Raw movies of the TMV in water sample",
        "category": "micrographs - multiframe",
        "details": "Raw TIFF frames without gain correction (r/f 0).",
        "header_format": "TIFF",
        "data_format": "MRC",
    }
    discovered = EmpiarDatasetFiles(
        movies=[
            ListedFile(
                name="movie%2001.tif",
                url="https://example.org/data/movie%2001.tif",
                is_dir=False,
            )
        ],
        gain=ListedFile(
            name="gain.dm4",
            url="https://example.org/data/gain.dm4",
            is_dir=False,
        ),
        pattern="*.tif",
    )

    parsed = parse_empiar_entry(
        10305,
        entry,
        imageset,
        discovered,
        {},
    )

    assert parsed is not None
    assert parsed.name == "EMPIAR-10305 - Cryo-EM structure of TMV in water"
    assert parsed.files[0].url == "https://example.org/data/movie%2001.tif"
    assert parsed.files[0].path == "movies/movie 01.tif"
    assert parsed.metadata_xml is not None
    assert 'identifierType="DOI">10.6019/EMPIAR-10305<' in parsed.metadata_xml
    assert "Weis F" in parsed.metadata_xml
    assert "publicationYear>2019<" in parsed.metadata_xml
    assert 'schemeURI="https://orcid.org"' in parsed.metadata_xml
    assert "Example Institute" in parsed.metadata_xml
    assert 'contributorType="ProjectLeader"' in parsed.metadata_xml
    assert 'contributorType="ContactPerson"' in parsed.metadata_xml
    assert "<language>en</language>" in parsed.metadata_xml
    assert "<format>MRC</format>" in parsed.metadata_xml
    assert "<format>TIFF</format>" in parsed.metadata_xml
    assert 'rightsIdentifier="CC0-1.0"' in parsed.metadata_xml
    assert "<funderName>Example Funder</funderName>" in parsed.metadata_xml
    assert "<awardNumber>ABC-123</awardNumber>" in parsed.metadata_xml


def test_parse_empiar_entry_skips_record_without_gain_orientation() -> None:
    parsed = parse_empiar_entry(
        10001,
        {"title": "Entry without orientation", "release_date": "2018-01-02"},
        {"details": "Raw frames without gain correction."},
        EmpiarDatasetFiles(
            movies=[
                ListedFile(
                    name="movie.mrc",
                    url="https://example.org/movie.mrc",
                    is_dir=False,
                )
            ],
            gain=ListedFile(
                name="gain.dm4",
                url="https://example.org/gain.dm4",
                is_dir=False,
            ),
            pattern="*.mrc",
        ),
        {},
    )

    assert parsed is None
