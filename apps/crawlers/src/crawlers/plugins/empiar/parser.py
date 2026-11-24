"""Pure EMPIAR entry-to-dataset mapping with DataCite metadata."""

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
from crawlers.plugins.empiar.models import EmpiarDatasetFiles
from crawlers.plugins.utils.datetime import year_from_iso

_MOVIE_CATEGORY_PRIORITY = (
    "micrographs - multiframe",
    "micrographs - multi-frame",
)
_PUBLISHER = "Electron Microscopy Public Image Archive (EMPIAR)"
_RESOURCE_TYPE_GENERAL = "Dataset"
_RESOURCE_TYPE_VALUE = "Cryo-electron microscopy image dataset"
_DEFAULT_SUBJECT = "Cryogenic electron microscopy"


def pick_movie_imageset(imagesets: object) -> JsonObject | None:
    """Select the imageset most likely to contain raw movie frames."""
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
) -> OnedataDataset:
    """Map one resolved EMPIAR entry into an Onedata dataset."""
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

    metadata = _build_datacite_record(entry_id, entry, imageset)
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
) -> DataCiteRecord:
    """Map EMPIAR metadata fields into a DataCite record."""
    accession = f"EMPIAR-{entry_id}"
    entry_doi = _as_text(entry.get("entry_doi"))
    identifier = entry_doi or f"https://www.ebi.ac.uk/empiar/{accession}"
    identifier_type = IdentifierType.DOI if entry_doi else IdentifierType.URL

    publication_date = _get_first_text(
        entry.get("release_date"),
        entry.get("deposition_date"),
        entry.get("update_date"),
    )

    return DataCiteRecord(
        identifier=identifier,
        identifier_type=identifier_type,
        creators=_build_creators(entry),
        title=_as_text(entry.get("title")) or accession,
        publisher=_PUBLISHER,
        publication_year=year_from_iso(publication_date),
        resource_type_general=_RESOURCE_TYPE_GENERAL,
        resource_type_value=_RESOURCE_TYPE_VALUE,
        subjects=_build_subjects(entry, imageset),
        dates=_build_dates(entry),
        descriptions=_build_descriptions(entry_id, imageset),
        related_identifiers=_build_related_identifiers(entry),
    )


def _build_creators(entry: JsonObject) -> list[Creator]:
    """Build creators using authors, investigators, then EMPIAR as fallbacks."""
    creators = _build_authors(entry)
    if creators:
        return creators

    investigators = _build_investigators(entry)
    if investigators:
        return investigators

    return [Creator(name="EMPIAR", name_type=NameType.ORGANIZATIONAL)]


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

        orcid = _as_text(author.get("author_orcid"))
        identifiers = (
            [
                NameIdentifier(
                    value=f"https://orcid.org/{orcid}",
                    scheme="ORCID",
                )
            ]
            if orcid
            else []
        )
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


def _build_subjects(entry: JsonObject, imageset: JsonObject) -> list[str]:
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
    # remove duplicates while preserving original order
    return list(dict.fromkeys(subjects))


def _build_dates(entry: JsonObject) -> list[Date]:
    """Map EMPIAR deposition, release, and update dates to DataCite dates."""
    dates: list[Date] = []
    for key, date_type in (
        ("deposition_date", DateType.SUBMITTED),
        ("release_date", DateType.ISSUED),
        ("update_date", DateType.UPDATED),
    ):
        value = _as_text(entry.get(key))
        if value:
            dates.append(Date(value=value, date_type=date_type))
    return dates


def _build_descriptions(entry_id: int, imageset: JsonObject) -> list[Description]:
    """Build abstract and technical descriptions from the selected imageset."""
    descriptions: list[Description] = []
    name = _as_text(imageset.get("name"))
    if name:
        descriptions.append(Description(value=name))

    details = _as_text(imageset.get("details"))
    if details:
        descriptions.append(Description(value=details, description_type="TechnicalInfo"))

    return descriptions or [Description(value=f"EMPIAR-{entry_id} image dataset")]


def _build_related_identifiers(entry: JsonObject) -> list[RelatedIdentifier]:
    """Map citation DOIs to DataCite supplement relationships."""
    related: list[RelatedIdentifier] = []
    citations = entry.get("citation", [])
    if not isinstance(citations, list):
        return related

    for citation in citations:
        if not isinstance(citation, dict):
            continue
        doi = _as_text(citation.get("doi"))
        if doi:
            related.append(
                RelatedIdentifier(
                    value=doi,
                    identifier_type=RelatedIdentifierType.DOI,
                    relation_type=RelationType.IS_SUPPLEMENT_TO,
                )
            )
    return related


def _get_filename_from_url(url: str) -> str:
    """Extract and URL-decode the final path component of a file URL."""
    path = unquote(urlparse(url).path)
    return PurePosixPath(path).name


def _get_first_text(*values: object) -> str | None:
    """Return the first non-empty normalized string, or None if absent."""
    for value in values:
        text = _as_text(value)
        if text:
            return text

    return None


def _as_text(value: object) -> str:
    """Return a stripped string value, treating other values as empty."""
    return value.strip() if isinstance(value, str) else ""
