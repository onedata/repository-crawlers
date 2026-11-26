"""Pure EMPIAR entry-to-dataset mapping with DataCite metadata."""

__author__ = "Mateusz Zajac"
__copyright__ = "Copyright (C) 2026 Onedata (onedata.org)"
__license__ = "This software is released under the MIT license cited in LICENSE.txt"

import json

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
from crawlers.plugins.empiar.emdb import (
    find_emdb_cross_reference,
    find_emdb_cross_references,
    parse_emdb_microscopy,
    parse_emdb_subjects,
    resolve_microscopy_params,
)
from crawlers.plugins.empiar.files import filename_from_url
from crawlers.plugins.empiar.models import EmpiarDatasetFiles, ScipionParams
from crawlers.plugins.empiar.scipion import parse_scipion_params

_MOVIE_CATEGORY_PRIORITY = (
    "micrographs - multiframe",
    "micrographs - multi-frame",
)
_PUBLISHER = "Electron Microscopy Public Image Archive (EMPIAR)"
_RESOURCE_TYPE_GENERAL = "Dataset"
_RESOURCE_TYPE_VALUE = "Cryo-electron microscopy image dataset"
_DEFAULT_SUBJECT = "Cryogenic electron microscopy"
_YEAR_LENGTH = 4
_UNKNOWN_PUBLICATION_YEAR = 9999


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

    files = [OnedataFile(path=filename_from_url(url), url=url) for url in discovered.movies]
    files.append(
        OnedataFile(
            path=filename_from_url(discovered.gain),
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


def _as_text(value: object) -> str:
    """Return a stripped string value, treating other values as empty."""
    return value.strip() if isinstance(value, str) else ""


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
