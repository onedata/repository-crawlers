"""Interpret linked EMDB records used by the EMPIAR crawler."""

__author__ = "Mateusz Zajac"
__copyright__ = "Copyright (C) 2026 Onedata (onedata.org)"
__license__ = "This software is released under the MIT license cited in LICENSE.txt"

from crawlers.core import JsonObject
from crawlers.plugins.empiar.models import EmdbMicroscopyMetadata, MicroscopyParams

_DEFAULT_SPHERICAL_ABERRATION = 2.7
_DEFAULT_DOSE_PER_FRAME = 1.0


def parse_emdb_microscopy(data: JsonObject) -> EmdbMicroscopyMetadata | None:
    """
    Extract spherical aberration, total image dose, and frame count from EMDB.

    EMDB publishes the accumulated electron dose per image/movie, not the
    dose per frame. This function preserves that total; `resolve_microscopy_params`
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
        value = (
            cross_reference.get("name")
            if isinstance(cross_reference, dict)
            else cross_reference
        )
        if not isinstance(value, str):
            continue

        normalized = value.strip().upper()
        if normalized.startswith("EMD-") and normalized not in results:
            results.append(normalized)

    return results


def find_emdb_cross_reference(entry: JsonObject) -> str | None:
    """Return the first EMD reference, matching the reference workflow behavior."""
    references = find_emdb_cross_references(entry)
    return references[0] if references else None


def resolve_microscopy_params(
    imageset: JsonObject,
    emdb_metadata: EmdbMicroscopyMetadata | None,
) -> MicroscopyParams:
    """
    Resolve Scipion spherical aberration and per-frame dose.

    Start with the CryoEM Spain workflow defaults of 2.7 mm and 1.0 e/A^2 per
    frame. Prefer EMDB spherical aberration when present. For dose, divide
    EMDB's total accumulated image dose by the EMPIAR imageset frame count,
    falling back to the EMDB frame count, and round the result to four decimal
    places.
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


def parse_emdb_subjects(data: JsonObject) -> list[str]:
    """Extract descriptive keywords and methods from one EMDB entry."""
    subjects: list[str] = []

    admin = data.get("admin")
    if isinstance(admin, dict):
        keywords = admin.get("keywords")
        if isinstance(keywords, str):
            subjects.extend(keyword.strip() for keyword in keywords.split(",") if keyword.strip())

    for determination in _get_nested_object_list(
        data,
        "structure_determination_list",
        "structure_determination",
    ):
        method = determination.get("method")
        if isinstance(method, str) and method.strip():
            subjects.append(method.strip())

    return list(dict.fromkeys(subjects))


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
    """Parse an EMDB frame count, including range-like values such as `1-40`."""
    if value is None:
        return None

    try:
        return int(str(value).split("-")[-1])
    except ValueError:
        return None
