"""Pure EMPIAR entry-to-dataset mapping with DataCite metadata."""

__author__ = "Mateusz Zajac"
__copyright__ = "Copyright (C) 2026 Onedata (onedata.org)"
__license__ = "This software is released under the MIT license cited in LICENSE.txt"

import json

from crawlers.core import JsonObject
from crawlers.core.dataset import OnedataDataset, OnedataFile
from crawlers.metadata.datacite import (
    Contributor,
    ContributorType,
    Creator,
    DataCiteRecord,
    Date,
    DateType,
    Description,
    FundingReference,
    IdentifierType,
    NameIdentifier,
    NameType,
    RelatedIdentifier,
    RelatedIdentifierType,
    RelationType,
    Rights,
)
from crawlers.plugins.cryoem.emdb import (
    find_emdb_cross_reference,
    find_emdb_cross_references,
    parse_emdb_microscopy,
    parse_emdb_subjects,
    resolve_microscopy_params,
)
from crawlers.plugins.cryoem.models import (
    CryoemDatasetFiles,
    CryoemDatasetLayout,
    GainParams,
    ScipionParams,
)
from crawlers.plugins.cryoem.scipion import parse_sampling_rate, parse_scipion_params
from crawlers.plugins.utils.language import normalize_datacite_language_code

_MOVIE_CATEGORY_PRIORITY = (
    "micrographs - multiframe",
    "micrographs - multi-frame",
)
_PUBLISHER = "Electron Microscopy Public Image Archive (EMPIAR)"
_RESOURCE_TYPE_GENERAL = "Dataset"
_RESOURCE_TYPE_VALUE = "Cryo-electron microscopy image dataset"
_DEFAULT_SUBJECT = "Cryogenic electron microscopy"
_ORCID_SCHEME_URI = "https://orcid.org"
_CC0_RIGHTS = Rights(
    text="CC0 1.0 Universal (CC0 1.0) Public Domain Dedication",
    uri="https://creativecommons.org/publicdomain/zero/1.0/",
    identifier="CC0-1.0",
)
_YEAR_LENGTH = 4
# DataCite requires publicationYear; use an explicit unknown sentinel when EMPIAR has no date.
_UNKNOWN_PUBLICATION_YEAR = 9999


def pick_movie_imageset(imagesets: object) -> JsonObject | None:
    """
    Select the imageset most likely to contain raw movie frames.

    Prefer the known multiframe category spellings, then any category
    containing `multiframe`. If no category matches, return the first valid
    imageset, matching the reference workflow behavior.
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


def parse_empiar_entry(  # noqa: PLR0913 — maps six independently resolved inputs
    entry_id: int,
    entry: JsonObject,
    gain_params: GainParams,
    imageset: JsonObject,
    discovered: CryoemDatasetFiles,
    emdb_entries: dict[str, JsonObject],
) -> OnedataDataset:
    """
    Map a resolved EMPIAR entry and its discovered files into an Onedata dataset.

    The DataCite technical descriptions include the selected imageset details
    and serialized Scipion workflow parameters.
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

    layout = CryoemDatasetLayout(
        target_dir=f"EMPIAR-{entry_id}",
        movies_dir="movies",
        gain_path=f"gain/{discovered.gain.name}",
    )
    accession = layout.target_dir

    sampling_rate = parse_sampling_rate(imageset)
    scipion_params = parse_scipion_params(
        layout=layout,
        movie_pattern=discovered.pattern,
        gain_params=gain_params,
        sampling_rate=sampling_rate,
        microscopy=microscopy,
    )

    title = _as_text(entry.get("title"))
    dataset_name = f"{accession} - {title}" if title else accession

    files = [
        OnedataFile(
            path=f"{layout.movies_dir}/{file.name}",
            url=file.url,
        )
        for file in discovered.movies
    ]
    files.append(
        OnedataFile(
            path=layout.gain_path,
            url=discovered.gain.url,
        )
    )

    metadata = _build_datacite_record(entry_id, entry, imageset, scipion_params, emdb_subjects)
    return OnedataDataset(
        name=dataset_name,
        target_dir=layout.target_dir,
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

    entry_identifier = RelatedIdentifier(
        value=identifier,
        identifier_type=RelatedIdentifierType.DOI if entry_doi else RelatedIdentifierType.URL,
        relation_type=RelationType.IS_SUPPLEMENT_TO,
    )
    related_identifiers = _build_related_identifiers(entry)
    related_identifiers.append(entry_identifier)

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
        contributors=_build_contributors(entry),
        dates=_build_dates(entry),
        language=_build_language(entry),
        descriptions=_build_descriptions(entry_id, imageset, scipion_params),
        related_identifiers=related_identifiers,
        formats=_build_formats(imageset),
        rights_list=[_CC0_RIGHTS],
        funding_references=_build_funding_references(entry),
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

            creators.append(
                Creator(
                    name=name,
                    name_type=NameType.PERSONAL,
                    identifiers=_build_name_identifiers(author),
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

        creators.append(
            Creator(
                name=name,
                name_type=NameType.PERSONAL,
                identifiers=_build_name_identifiers(author),
                affiliations=_build_affiliations(author),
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
            results.append(
                Creator(
                    name=name,
                    name_type=NameType.PERSONAL,
                    identifiers=_build_name_identifiers(investigator),
                    affiliations=_build_affiliations(investigator),
                )
            )

    return results


def _build_investigator_name(investigator: JsonObject) -> str:
    """Join the available investigator name components in display order."""
    first_name = _as_text(investigator.get("first_name"))
    middle_name = _as_text(investigator.get("middle_name"))
    last_name = _as_text(investigator.get("last_name"))

    given_names = " ".join(part for part in (first_name, middle_name) if part)

    if last_name and given_names:
        return f"{last_name}, {given_names}"

    return last_name or given_names


def _build_name_identifiers(person: JsonObject) -> list[NameIdentifier]:
    """Build the optional ORCID identifier attached to a person."""
    orcid = _normalize_orcid(person.get("author_orcid"))
    if not orcid:
        return []

    return [
        NameIdentifier(
            value=orcid,
            scheme="ORCID",
            scheme_uri=_ORCID_SCHEME_URI,
        )
    ]


def _build_affiliations(person: JsonObject) -> list[str]:
    """Return the person's organization as a DataCite affiliation."""
    organization = _as_text(person.get("organization"))
    return [organization] if organization else []


def _build_contributors(entry: JsonObject) -> list[Contributor]:
    """Build project-leader and contact-person contributors."""
    contributors: list[Contributor] = []
    seen_names: set[str] = set()

    investigators = entry.get("principal_investigator", [])
    if isinstance(investigators, list):
        for investigator in investigators:
            if not isinstance(investigator, dict):
                continue

            name = _build_investigator_name(investigator)
            if not name or name in seen_names:
                continue

            seen_names.add(name)
            contributors.append(
                Contributor(
                    name=name,
                    contributor_type=ContributorType.PROJECT_LEADER,
                    identifiers=_build_name_identifiers(investigator),
                    affiliations=_build_affiliations(investigator),
                )
            )

    corresponding_author = entry.get("corresponding_author")
    if not isinstance(corresponding_author, dict):
        return contributors

    author = corresponding_author.get("author")
    if not isinstance(author, dict):
        return contributors

    name = _build_investigator_name(author)
    if name and name not in seen_names:
        contributors.append(
            Contributor(
                name=name,
                contributor_type=ContributorType.CONTACT_PERSON,
                identifiers=_build_name_identifiers(author),
                affiliations=_build_affiliations(author),
            )
        )

    return contributors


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


def _build_language(entry: JsonObject) -> str | None:
    """Return the alphabetically first citation language as a DataCite code."""
    citations = entry.get("citation", [])
    if not isinstance(citations, list):
        return None

    languages = sorted(
        {
            language
            for citation in citations
            if isinstance(citation, dict)
            if (language := _as_text(citation.get("language")))
        }
    )
    if not languages:
        return None

    return normalize_datacite_language_code(languages[0])


def _build_descriptions(
    entry_id: int, imageset: JsonObject, scipion_params: ScipionParams
) -> list[Description]:
    """
    Build public descriptions for the selected imageset.

    The final TechnicalInfo description contains the Scipion parameter object
    produced by the CryoEM Spain reference script's JSON mode. It is published
    so workflow operators can inspect or copy the parameters; no repository
    component consumes it programmatically.
    """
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


def _build_formats(imageset: JsonObject) -> list[str]:
    """Return formats declared by the selected movie imageset."""
    formats = [
        _as_text(imageset.get("header_format")),
        _as_text(imageset.get("data_format")),
    ]
    return list(dict.fromkeys(value for value in formats if value))


def _build_funding_references(entry: JsonObject) -> list[FundingReference]:
    """Map EMPIAR grant references to DataCite funding references."""
    grants = entry.get("grant_references", [])
    if not isinstance(grants, list):
        return []

    references: list[FundingReference] = []
    for grant in grants:
        if not isinstance(grant, dict):
            continue

        funder_name = _as_text(grant.get("funding_body"))
        if not funder_name:
            continue

        references.append(
            FundingReference(
                funder_name=funder_name,
                award_number=_as_text(grant.get("code")) or None,
            )
        )

    return references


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
    """Return the first source year, or the required DataCite unknown-year sentinel."""
    for key in ("release_date", "deposition_date", "update_date"):
        value = _as_text(entry.get(key))
        year = value[:_YEAR_LENGTH]
        if len(year) == _YEAR_LENGTH and year.isdigit():
            return int(year)

    return _UNKNOWN_PUBLICATION_YEAR
