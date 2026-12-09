"""Tests for the EMPIAR dataset parser."""

import json
import xml.etree.ElementTree as ET

from crawlers.metadata.datacite import NS_DATACITE
from crawlers.plugins.empiar.models import EmpiarDatasetFiles, ListedFile
from crawlers.plugins.empiar.parser import parse_empiar_entry
from crawlers.plugins.empiar.scipion import parse_gain_orientation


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
        "details": "TIFF files have a 270° rotation with the gain reference (r/f 3).",
        "header_format": "TIFF",
        "data_format": "MRC",
    }
    discovered = EmpiarDatasetFiles(
        movies=[
            ListedFile(
                name="movie 01.tif",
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
    gain_params = parse_gain_orientation(imageset)
    assert gain_params is not None

    parsed = parse_empiar_entry(
        10305,
        entry,
        gain_params,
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
    assert "<affiliation>Example Laboratory</affiliation>" in parsed.metadata_xml
    assert 'contributorType="ProjectLeader"' in parsed.metadata_xml
    assert 'contributorType="ContactPerson"' in parsed.metadata_xml
    assert (
        '<contributorName nameType="Personal">Lovelace, Ada</contributorName>'
        in parsed.metadata_xml
    )
    assert (
        '<contributorName nameType="Personal">Hopper, Grace</contributorName>'
        in parsed.metadata_xml
    )
    assert "<language>en</language>" in parsed.metadata_xml
    assert "<format>MRC</format>" in parsed.metadata_xml
    assert "<format>TIFF</format>" in parsed.metadata_xml
    assert 'rightsIdentifier="CC0-1.0"' in parsed.metadata_xml
    assert "<funderName>Example Funder</funderName>" in parsed.metadata_xml
    assert "<awardNumber>ABC-123</awardNumber>" in parsed.metadata_xml


def test_parse_empiar_entry_embeds_scipion_params() -> None:
    entry = {
        "title": "Cryo-EM structure of TMV in water",
        "release_date": "2019-09-27",
        "cross_references": ["EMD-10129"],
    }
    imageset = {
        "details": "TIFF files have a 270° rotation with the gain reference (r/f 3/1).",
        "pixel_width": "0.319",
        "frames_per_image": 20,
    }
    discovered = EmpiarDatasetFiles(
        movies=[
            ListedFile(
                name="movie_001.tif",
                url="https://example.org/data/movie_001.tif",
                is_dir=False,
            )
        ],
        gain=ListedFile(
            name="SuperRef_TMV_001_Sep18.dm4",
            url="https://example.org/data/SuperRef_TMV_001_Sep18.dm4",
            is_dir=False,
        ),
        pattern="*.tif",
    )
    emdb_entries = {
        "EMD-10129": {
            "structure_determination_list": {
                "structure_determination": [
                    {
                        "microscopy_list": {
                            "microscopy": [
                                {
                                    "nominal_cs": {"valueOf_": 2.7},
                                    "image_recording_list": {
                                        "image_recording": [
                                            {
                                                "average_electron_dose_per_image": {
                                                    "valueOf_": 30.8
                                                }
                                            }
                                        ]
                                    },
                                }
                            ]
                        }
                    }
                ]
            }
        }
    }
    gain_params = parse_gain_orientation(imageset)
    assert gain_params is not None

    parsed = parse_empiar_entry(
        10305,
        entry,
        gain_params,
        imageset,
        discovered,
        emdb_entries,
    )

    assert parsed is not None
    assert parsed.metadata_xml is not None
    root = ET.fromstring(parsed.metadata_xml)
    technical_descriptions = [
        description
        for description in root.findall(f".//{{{NS_DATACITE}}}description")
        if description.get("descriptionType") == "TechnicalInfo"
    ]
    scipion_params = json.loads(technical_descriptions[-1].text or "")
    assert scipion_params == {
        "ac": 0.1,
        "dose": 1.54,
        "filepatern": "*.tif",
        "gain": "./EMPIAR-10305/gain/SuperRef_TMV_001_Sep18.dm4",
        "gainFlip": 1,
        "gainRot": 3,
        "moviespath": "./EMPIAR-10305/movies/",
        "sa": 2.7,
        "sr": 0.319,
    }
    assert parsed.target_dir == "EMPIAR-10305"
    assert parsed.files[-1].path == "gain/SuperRef_TMV_001_Sep18.dm4"


def test_parse_gain_orientation_returns_none_without_orientation() -> None:
    imageset = {"details": "Raw frames without gain correction."}

    assert parse_gain_orientation(imageset) is None
