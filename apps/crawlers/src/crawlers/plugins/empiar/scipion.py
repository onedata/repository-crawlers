"""Build Scipion workflow parameters from resolved EMPIAR inputs."""

__author__ = "Mateusz Zajac"
__copyright__ = "Copyright (C) 2026 Onedata (onedata.org)"
__license__ = "This software is released under the MIT license cited in LICENSE.txt"

import re
from dataclasses import dataclass

from crawlers.core import JsonObject
from crawlers.plugins.empiar.files import filename_from_url
from crawlers.plugins.empiar.models import EmpiarDatasetFiles, MicroscopyParams, ScipionParams
from crawlers.ui import console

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


def parse_scipion_params(
    entry_id: int,
    imageset: JsonObject,
    discovered: EmpiarDatasetFiles,
    microscopy: MicroscopyParams,
) -> ScipionParams | None:
    """
    Build parameters for the Scipion `2D Xmipp` workflow.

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
    dataset_path = f"./{destination_dir}"

    moviespath = f"{dataset_path}/movies/"

    gain_filename = filename_from_url(discovered.gain.url)
    gain = f"{dataset_path}/gain/{gain_filename}"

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
    details = imageset.get("details")
    if not isinstance(details, str) or not details.strip():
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


def _get_optional_float(value: object) -> float | None:
    """Convert an optional API value to a float."""
    try:
        return float(str(value))
    except (TypeError, ValueError):
        return None
