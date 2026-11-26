"""Pure EMPIAR entry-to-dataset mapping with DataCite metadata."""

__author__ = "Mateusz Zajac"
__copyright__ = "Copyright (C) 2026 Onedata (onedata.org)"
__license__ = "This software is released under the MIT license cited in LICENSE.txt"

import json
import re
from dataclasses import dataclass
from pathlib import PurePosixPath
from urllib.parse import unquote, urlparse

from crawlers.core import JsonObject
from crawlers.core.dataset import OnedataDataset, OnedataFile
from crawlers.metadata.datacite import (
    Creator,
    DataCiteRecord,
    Date,
    DateType,
    Description,
    IdentifierType,
    NameIdentifier,
    NameType,
    RelatedIdentifier,
    RelatedIdentifierType,
    RelationType,
)
from crawlers.plugins.empiar.models import (
    EmdbMicroscopyMetadata,
    EmpiarDatasetFiles,
    MicroscopyParams,
    ScipionParams,
)
from crawlers.ui import console

_MOVIE_CATEGORY_PRIORITY = (
    "micrographs - multiframe",
    "micrographs - multi-frame",
)
_PUBLISHER = "Electron Microscopy Public Image Archive (EMPIAR)"
_RESOURCE_TYPE_GENERAL = "Dataset"
_RESOURCE_TYPE_VALUE = "Cryo-electron microscopy image dataset"
_DEFAULT_SUBJECT = "Cryogenic electron microscopy"
_DEFAULT_SPHERICAL_ABERRATION = 2.7
_DEFAULT_DOSE_PER_FRAME = 1.0
_YEAR_LENGTH = 4
_UNKNOWN_PUBLICATION_YEAR = 9999

_DEGREES_TO_ROTATION_CODE = {0: 0, 90: 1, 180: 2, 270: 3}

# MotionCor2/3 gain rotation code: 0/1/2/3 = 0/90/180/270 degrees.
_GAIN_ROTATION_PATTERN = re.compile(
    r"r\s*/\s*f\s*(?P<rot>[0-3])(?:\s*/\s*(?P<flip>[0-2]))?", re.IGNORECASE
)
_GAIN_DEGREES_PATTERN = re.compile(r"(?P<deg>\d{1,3})\s*(?:°|degrees?)\s*rotation", re.IGNORECASE)
_GAIN_FLIP_UPSIDE_PATTERN = re.compile(r"flip\s+upside\s+down", re.IGNORECASE)
_GAIN_FLIP_LEFTRIGHT_PATTERN = re.compile(r"flip\s+left\s*-?\s*right", re.IGNORECASE)


@dataclass(frozen=True)
class _GainParams:
    """MotionCor2/3 orientation codes for a gain file."""

    rotation: int
    flip: int


def pick_movie_imageset(imagesets: object) -> JsonObject | None:
    """
    Select the imageset most likely to contain raw movie frames.

    Prefer the known multiframe category spellings, then any category
    containing ``multiframe``. If no category matches, preserve the legacy
    behavior of returning the first valid imageset.
    """
    if not isinstance(imagesets, list):
        return None

    candidates = [item for item in imagesets if isinstance(item, dict)]
    for wanted in _MOVIE_CATEGORY_PRIORITY:
        for imageset in candidates:
            if _as_text(imageset.get("category")).lower() == wanted:
                return imageset

    for imageset in candidates:
        if "multiframe" in _as_text(imageset.get("category")).lower():
            return imageset

    return candidates[0] if candidates else None


def parse_emdb_microscopy(data: JsonObject) -> EmdbMicroscopyMetadata | None:
    """
    Extract spherical aberration, total image dose, and frame count from EMDB.

    EMDB publishes the accumulated electron dose per image/movie, not the
    dose per frame. This function preserves that total; ``resolve_microscopy_params``
    divides it by the best available frame count later. Return None when the
    response contains none of the three usable values.
    """
    spherical_aberration = None
    total_dose = None
    frame_count = None

    structure_determinations = _get_nested_object_list(
        data,
        "structure_determination_list",
        "structure_determination",
    )
    for structure_determination in structure_determinations:
        microscopies = _get_nested_object_list(
            structure_determination,
            "microscopy_list",
            "microscopy",
        )
        for microscopy in microscopies:
            if spherical_aberration is None:
                spherical_aberration = _get_optional_float(
                    _get_nested_value(microscopy, "nominal_cs", "valueOf_")
                )

            image_recordings = _get_nested_object_list(
                microscopy,
                "image_recording_list",
                "image_recording",
            )
            for image_recording in image_recordings:
                if total_dose is None:
                    total_dose = _get_optional_float(
                        _get_nested_value(
                            image_recording,
                            "average_electron_dose_per_image",
                            "valueOf_",
                        )
                    )

                if frame_count is None:
                    frame_count = _get_optional_frame_count(
                        _get_nested_value(
                            image_recording,
                            "digitization_details",
                            "frames_per_image",
                        )
                    )

    if spherical_aberration is None and total_dose is None and frame_count is None:
        return None

    return EmdbMicroscopyMetadata(
        spherical_aberration=spherical_aberration,
        total_dose=total_dose,
        frame_count=frame_count,
    )


def find_emdb_cross_references(entry: JsonObject) -> list[str]:
    """Return ordered, duplicate-free EMD cross-references."""
    cross_references = entry.get("cross_references", [])
    if not isinstance(cross_references, list):
        return []

    results: list[str] = []

    for cross_reference in cross_references:
        if not isinstance(cross_reference, str):
            continue

        normalized = cross_reference.strip().upper()
        if normalized.startswith("EMD-") and normalized not in results:
            results.append(normalized)

    return results


def find_emdb_cross_reference(entry: JsonObject) -> str | None:
    """Return the first EMD reference, matching the original harvester."""
    references = find_emdb_cross_references(entry)
    return references[0] if references else None


def resolve_microscopy_params(
    imageset: JsonObject,
    emdb_metadata: EmdbMicroscopyMetadata | None,
) -> MicroscopyParams:
    """
    Resolve Scipion spherical aberration and per-frame dose.

    Start with the legacy defaults of 2.7 mm and 1.0 e/A^2 per frame. Prefer
    EMDB spherical aberration when present. For dose, divide EMDB's total
    accumulated image dose by the EMPIAR imageset frame count, falling back
    to the EMDB frame count, and round the result to four decimal places.
    """
    spherical_aberration = _DEFAULT_SPHERICAL_ABERRATION
    dose_per_frame = _DEFAULT_DOSE_PER_FRAME

    if emdb_metadata is None:
        return MicroscopyParams(spherical_aberration, dose_per_frame)

    if emdb_metadata.spherical_aberration is not None:
        spherical_aberration = emdb_metadata.spherical_aberration

    frame_count = (
        _get_optional_frame_count(imageset.get("frames_per_image")) or emdb_metadata.frame_count
    )
    if emdb_metadata.total_dose is not None and frame_count:
        dose_per_frame = round(emdb_metadata.total_dose / frame_count, 4)

    return MicroscopyParams(spherical_aberration, dose_per_frame)


def parse_scipion_params(
    entry_id: int,
    imageset: JsonObject,
    discovered: EmpiarDatasetFiles,
    microscopy: MicroscopyParams,
) -> ScipionParams | None:
    """
    Build parameters for the Scipion ``2D Xmipp`` workflow.

    Unlike the legacy script, the crawler requires an orientation clue for a
    discovered gain file. Return None when rotation and flip cannot be parsed,
    allowing the plugin to skip an input that would otherwise fail silently
    during MotionCor2/3 correction.
    """
    gain_params = _parse_gain_orientation(imageset)

    if gain_params is None:
        console.debug(f"Skipping EMPIAR-{entry_id}: gain orientation not found")
        return None

    sampling_rate = _parse_sampling_rate(imageset)

    destination_dir = f"EMPIAR-{entry_id}"
    moviespath = f"./{destination_dir}/"
    gain_filename = _get_filename_from_url(discovered.gain)
    gain = f"{moviespath}{gain_filename}"
    return ScipionParams(
        moviespath=moviespath,
        filepatern=discovered.pattern,
        sa=microscopy.spherical_aberration,
        ac=0.1,
        sr=sampling_rate,
        dose=microscopy.dose_per_frame,
        gain=gain,
        gainRot=gain_params.rotation,
        gainFlip=gain_params.flip,
    )


def parse_emdb_subjects(data: JsonObject) -> list[str]:
    """Extract descriptive keywords and methods from one EMDB entry."""
    subjects: list[str] = []

    admin = data.get("admin")
    if isinstance(admin, dict):
        keywords = _as_text(admin.get("keywords"))
        subjects.extend(keyword.strip() for keyword in keywords.split(",") if keyword.strip())

    for determination in _get_nested_object_list(
        data,
        "structure_determination_list",
        "structure_determination",
    ):
        method = _as_text(determination.get("method"))
        if method:
            subjects.append(method)

    return list(dict.fromkeys(subjects))


def parse_empiar_entry(
    entry_id: int,
    entry: JsonObject,
    imageset: JsonObject,
    discovered: EmpiarDatasetFiles,
    emdb_entries: dict[str, JsonObject],
) -> OnedataDataset | None:
    """
    Map a resolved EMPIAR entry and its discovered files into an Onedata dataset.

    The DataCite technical descriptions include the selected imageset details
    and serialized Scipion workflow parameters. Return None when those workflow
    parameters cannot be constructed safely.
    """
    technical_reference = find_emdb_cross_reference(entry)
    technical_emdb_entry = (
        emdb_entries.get(technical_reference) if technical_reference is not None else None
    )
    emdb_microscopy = (
        parse_emdb_microscopy(technical_emdb_entry) if technical_emdb_entry is not None else None
    )
    microscopy = resolve_microscopy_params(imageset, emdb_microscopy)
    emdb_subjects = list(
        dict.fromkeys(
            subject
            for emdb_entry in emdb_entries.values()
            for subject in parse_emdb_subjects(emdb_entry)
        )
    )

    scipion_params = parse_scipion_params(entry_id, imageset, discovered, microscopy)
    if scipion_params is None:
        return None

    accession = f"EMPIAR-{entry_id}"
    title = _as_text(entry.get("title"))
    dataset_name = f"{accession} - {title}" if title else accession

    files = [OnedataFile(path=_get_filename_from_url(url), url=url) for url in discovered.movies]
    files.append(
        OnedataFile(
            path=_get_filename_from_url(discovered.gain),
            url=discovered.gain,
        )
    )

    metadata = _build_datacite_record(entry_id, entry, imageset, scipion_params, emdb_subjects)
    return OnedataDataset(
        name=dataset_name,
        target_dir=accession,
        pid=None,
        metadata_xml=metadata.to_xml(),
        files=tuple(files),
    )


def _parse_sampling_rate(imageset: JsonObject) -> float:
    """Read pixel width or height as A/px, falling back to the legacy value 1.0."""
    for field_name in ("pixel_width", "pixel_height"):
        sampling_rate = _get_optional_float(imageset.get(field_name))
        if sampling_rate is not None:
            return sampling_rate
    return 1.0


def _parse_gain_orientation(imageset: JsonObject) -> _GainParams | None:
    """
    Many EMPIAR depositors indicate in 'details' how to rotate or flip the
    gain to match the movies' orientation (e.g. EMPIAR-10305: "TIFF files
    have a 270° rotation with the gain reference (r/f 3)"; EMPIAR-10352:
    "use gain.mrc with 90 degree rotation and flip upside down"). If this is
    not corrected, MotionCor2/3 detects the dimension mismatch and skips
    motion correction for ALL movies without raising any error visible in
    the Scipion log (only in run.stderr), and the protocol ends in 'failed'
    despite displaying "DONE N/N".

    Return rotation and flip as MotionCor2/3 codes (0-3 and 0-2), defaulting
    a missing component to zero. Return None if no orientation clue is found.
    """
    details = _as_text(imageset.get("details"))

    if not details:
        return None

    orientation_match = _GAIN_ROTATION_PATTERN.search(details)
    if orientation_match:
        rotation_code = int(orientation_match.group("rot"))
        flip_code = 0
        if orientation_match.group("flip") is not None:
            flip_code = int(orientation_match.group("flip"))
        return _GainParams(rotation_code, flip_code)

    rotation: int | None = None
    degrees_match = _GAIN_DEGREES_PATTERN.search(details)
    if degrees_match:
        rotation = _DEGREES_TO_ROTATION_CODE.get(int(degrees_match.group("deg")))

    flip: int | None = None
    if _GAIN_FLIP_UPSIDE_PATTERN.search(details):
        flip = 1
    elif _GAIN_FLIP_LEFTRIGHT_PATTERN.search(details):
        flip = 2

    if rotation is None and flip is None:
        return None

    return _GainParams(rotation or 0, flip or 0)


def _build_datacite_record(
    entry_id: int,
    entry: JsonObject,
    imageset: JsonObject,
    scipion_params: ScipionParams,
    emdb_subjects: list[str],
) -> DataCiteRecord:
    """Map EMPIAR metadata fields into a DataCite record."""
    accession = f"EMPIAR-{entry_id}"
    entry_doi = _normalize_doi(entry.get("entry_doi"))
    identifier = entry_doi or f"https://www.ebi.ac.uk/empiar/{accession}"
    identifier_type = IdentifierType.DOI if entry_doi else IdentifierType.URL

    return DataCiteRecord(
        identifier=identifier,
        identifier_type=identifier_type,
        creators=_build_creators(entry),
        title=_as_text(entry.get("title")) or accession,
        publisher=_PUBLISHER,
        publication_year=_parse_publication_year(entry),
        resource_type_general=_RESOURCE_TYPE_GENERAL,
        resource_type_value=_RESOURCE_TYPE_VALUE,
        subjects=_build_subjects(entry, imageset, emdb_subjects),
        dates=_build_dates(entry),
        descriptions=_build_descriptions(entry_id, imageset, scipion_params),
        related_identifiers=_build_related_identifiers(entry),
    )


def _build_citation_authors(entry: JsonObject) -> list[Creator]:
    """Build creators from the first citation containing usable authors."""
    citations = entry.get("citation", [])
    if not isinstance(citations, list):
        return []

    for citation in citations:
        if not isinstance(citation, dict):
            continue

        authors = citation.get("authors", [])
        if not isinstance(authors, list):
            continue

        creators: list[Creator] = []

        for author in authors:
            if not isinstance(author, dict):
                continue

            name = _as_text(author.get("name"))
            if not name:
                continue

            identifiers: list[NameIdentifier] = []
            orcid = _normalize_orcid(author.get("author_orcid"))
            if orcid:
                identifiers.append(
                    NameIdentifier(
                        value=orcid,
                        scheme="ORCID",
                    )
                )

            creators.append(
                Creator(
                    name=name,
                    name_type=NameType.PERSONAL,
                    identifiers=identifiers,
                )
            )

        if creators:
            return creators

    return []


def _build_creators(entry: JsonObject) -> list[Creator]:
    """Build creators using authors, investigators, citations, then EMPIAR."""
    creators = _build_authors(entry)
    if creators:
        return creators

    creators = _build_investigators(entry)
    if creators:
        return creators

    creators = _build_citation_authors(entry)
    if creators:
        return creators

    return [
        Creator(
            name="EMPIAR",
            name_type=NameType.ORGANIZATIONAL,
        )
    ]


def _build_authors(entry: JsonObject) -> list[Creator]:
    """Convert EMPIAR authors and their optional ORCIDs into creators."""
    creators: list[Creator] = []
    authors = entry.get("authors", [])
    if not isinstance(authors, list):
        return creators

    for wrapper in authors:
        if not isinstance(wrapper, dict):
            continue
        author = wrapper.get("author")
        if not isinstance(author, dict):
            continue
        name = _as_text(author.get("name"))
        if not name:
            continue

        orcid = _normalize_orcid(author.get("author_orcid"))
        identifiers = []
        if orcid:
            identifiers.append(NameIdentifier(value=orcid, scheme="ORCID"))

        creators.append(
            Creator(
                name=name,
                name_type=NameType.PERSONAL,
                identifiers=identifiers,
            )
        )

    return creators


def _build_investigators(entry: JsonObject) -> list[Creator]:
    """Convert principal investigators into personal-name creators."""
    results: list[Creator] = []
    investigators = entry.get("principal_investigator", [])
    if not isinstance(investigators, list):
        return results

    for investigator in investigators:
        if not isinstance(investigator, dict):
            continue

        name = _build_investigator_name(investigator)
        if name:
            results.append(Creator(name=name, name_type=NameType.PERSONAL))

    return results


def _build_investigator_name(investigator: JsonObject) -> str:
    """Join the available investigator name components in display order."""
    first_name = _as_text(investigator.get("first_name"))
    middle_name = _as_text(investigator.get("middle_name"))
    last_name = _as_text(investigator.get("last_name"))

    name_parts: list[str] = []
    if first_name:
        name_parts.append(first_name)
    if middle_name:
        name_parts.append(middle_name)
    if last_name:
        name_parts.append(last_name)

    return " ".join(name_parts)


def _build_subjects(entry: JsonObject, imageset: JsonObject, emdb_subjects: list[str]) -> list[str]:
    """Build an ordered, duplicate-free list of DataCite subjects."""
    subjects = [
        _DEFAULT_SUBJECT,
    ]
    experiment_type = _as_text(entry.get("experiment_type"))
    if experiment_type:
        subjects.append(experiment_type)
    category = _as_text(imageset.get("category"))
    if category:
        subjects.append(category)
    subjects.extend(emdb_subjects)
    # remove duplicates while preserving original order
    return list(dict.fromkeys(subjects))


def _build_dates(entry: JsonObject) -> list[Date]:
    """Map EMPIAR deposition, release, and update dates to DataCite dates."""
    dates: list[Date] = []
    for key, date_type in (
        ("deposition_date", DateType.SUBMITTED),
        ("release_date", DateType.AVAILABLE),
        ("update_date", DateType.UPDATED),
    ):
        value = _as_text(entry.get(key))
        if value:
            dates.append(Date(value=value, date_type=date_type))
    return dates


def _build_descriptions(
    entry_id: int, imageset: JsonObject, scipion_params: ScipionParams
) -> list[Description]:
    """Build abstract and technical descriptions from the selected imageset."""
    descriptions: list[Description] = []
    name = _as_text(imageset.get("name"))
    if name:
        descriptions.append(Description(value=name))

    details = _as_text(imageset.get("details"))
    if details:
        descriptions.append(Description(value=details, description_type="TechnicalInfo"))

    scipion = Description(
        value=json.dumps(
            scipion_params,
            indent=2,
            ensure_ascii=False,
            sort_keys=True,
        ),
        description_type="TechnicalInfo",
    )
    descriptions.append(scipion)

    return descriptions or [Description(value=f"EMPIAR-{entry_id} image dataset")]


def _build_related_identifiers(
    entry: JsonObject,
) -> list[RelatedIdentifier]:
    """Build relationships to EMDB entries and documenting publications."""
    related = [
        RelatedIdentifier(
            value=f"https://www.ebi.ac.uk/emdb/{emdb_id}",
            identifier_type=RelatedIdentifierType.URL,
            relation_type=RelationType.IS_SOURCE_OF,
        )
        for emdb_id in find_emdb_cross_references(entry)
    ]

    citations = entry.get("citation", [])
    if not isinstance(citations, list):
        return related

    for citation in citations:
        if not isinstance(citation, dict):
            continue

        doi = _normalize_doi(citation.get("doi"))
        if doi:
            related.append(
                RelatedIdentifier(
                    value=doi,
                    identifier_type=RelatedIdentifierType.DOI,
                    relation_type=RelationType.IS_DOCUMENTED_BY,
                )
            )

        pubmed_id = _as_text(citation.get("pubmedid"))
        if pubmed_id:
            related.append(
                RelatedIdentifier(
                    value=f"https://pubmed.ncbi.nlm.nih.gov/{pubmed_id}/",
                    identifier_type=RelatedIdentifierType.URL,
                    relation_type=RelationType.IS_DOCUMENTED_BY,
                )
            )

    return related


def _get_filename_from_url(url: str) -> str:
    """Extract and URL-decode the final path component of a file URL."""
    path = unquote(urlparse(url).path)
    return PurePosixPath(path).name


def _as_text(value: object) -> str:
    """Return a stripped string value, treating other values as empty."""
    return value.strip() if isinstance(value, str) else ""


def _get_nested_object_list(
    data: JsonObject,
    container_key: str,
    list_key: str,
) -> list[JsonObject]:
    """Return dictionaries stored in a nested API list, or an empty list."""
    container = data.get(container_key)
    if not isinstance(container, dict):
        return []

    value = container.get(list_key)
    if not isinstance(value, list):
        return []

    return [item for item in value if isinstance(item, dict)]


def _get_nested_value(data: JsonObject, container_key: str, value_key: str) -> object:
    """Return a value from a nested API object, or None if it is absent."""
    container = data.get(container_key)
    return container.get(value_key) if isinstance(container, dict) else None


def _get_optional_float(value: object) -> float | None:
    """Convert an optional API value to a float."""
    try:
        return float(str(value))
    except (TypeError, ValueError):
        return None


def _get_optional_frame_count(value: object) -> int | None:
    """Parse an EMDB frame count, including range-like values such as ``1-40``."""
    if value is None:
        return None

    try:
        return int(str(value).split("-")[-1])
    except ValueError:
        return None


def _normalize_doi(value: object) -> str:
    doi = _as_text(value)
    lowered = doi.lower()

    for prefix in ("doi:", "https://doi.org/", "http://doi.org/"):
        if lowered.startswith(prefix):
            return doi[len(prefix) :].strip()

    return doi


def _normalize_orcid(value: object) -> str:
    orcid = _as_text(value)
    if not orcid:
        return ""

    if orcid.startswith(("https://", "http://")):
        return orcid

    return f"https://orcid.org/{orcid}"


def _parse_publication_year(entry: JsonObject) -> int:
    for key in ("release_date", "deposition_date", "update_date"):
        value = _as_text(entry.get(key))
        year = value[:_YEAR_LENGTH]
        if len(year) == _YEAR_LENGTH and year.isdigit():
            return int(year)

    return _UNKNOWN_PUBLICATION_YEAR
