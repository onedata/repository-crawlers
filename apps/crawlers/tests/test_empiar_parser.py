"""Tests for the EMPIAR dataset and DataCite parser."""

from crawlers.plugins.empiar.models import (
    EmdbMicroscopyMetadata,
    EmpiarDatasetFiles,
    MicroscopyParams,
)
from crawlers.plugins.empiar.parser import (
    find_emdb_cross_reference,
    parse_emdb_microscopy,
    parse_empiar_entry,
    pick_movie_imageset,
    resolve_microscopy_params,
)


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
    assert "Raw TIFF frames without gain correction" in parsed.metadata_xml
    assert "10.15252/embr.201948451" in parsed.metadata_xml


def test_parse_empiar_entry_falls_back_when_doi_and_authors_are_missing() -> None:
    parsed = parse_empiar_entry(
        10001,
        {"title": "Fallback entry", "release_date": "2018-01-02"},
        {"details": "Gain reference orientation: r/f 0"},
        EmpiarDatasetFiles(
            movies=["https://example.org/movie.mrc"],
            gain="https://example.org/gain.dm4",
            pattern="*.mrc",
        ),
        MicroscopyParams(spherical_aberration=2.7, dose_per_frame=1.0),
    )

    assert parsed is not None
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


def test_find_emdb_cross_reference_returns_first_normalized_match() -> None:
    cross_reference = find_emdb_cross_reference(
        {"cross_references": ["PDB-6SAG", "emd-10134", "EMD-99999"]}
    )

    assert cross_reference == "EMD-10134"


def test_parse_emdb_microscopy_extracts_acquisition_values() -> None:
    parsed = parse_emdb_microscopy(
        {
            "structure_determination_list": {
                "structure_determination": [
                    {
                        "microscopy_list": {
                            "microscopy": [
                                {
                                    "nominal_cs": {"valueOf_": "2.7"},
                                    "image_recording_list": {
                                        "image_recording": [
                                            {
                                                "average_electron_dose_per_image": {
                                                    "valueOf_": "40.0"
                                                },
                                                "digitization_details": {
                                                    "frames_per_image": "1-40"
                                                },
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
    )

    assert parsed == EmdbMicroscopyMetadata(
        spherical_aberration=2.7,
        total_dose=40.0,
        frame_count=40,
    )


def test_resolve_microscopy_params_prefers_imageset_frame_count() -> None:
    resolved = resolve_microscopy_params(
        {"frames_per_image": 20},
        EmdbMicroscopyMetadata(
            spherical_aberration=2.0,
            total_dose=50.0,
            frame_count=40,
        ),
    )

    assert resolved == MicroscopyParams(
        spherical_aberration=2.0,
        dose_per_frame=2.5,
    )


def test_resolve_microscopy_params_uses_defaults_without_emdb_metadata() -> None:
    assert resolve_microscopy_params({}, None) == MicroscopyParams(
        spherical_aberration=2.7,
        dose_per_frame=1.0,
    )
