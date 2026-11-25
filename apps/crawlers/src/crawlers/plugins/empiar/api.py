"""HTTP access to EMPIAR and its public file listings."""

__author__ = "Mateusz Zajac"
__copyright__ = "Copyright (C) 2026 Onedata (onedata.org)"
__license__ = "This software is released under the MIT license cited in LICENSE.txt"

import re
from dataclasses import dataclass
from http import HTTPStatus

from crawlers.core import (
    Err,
    HttpClient,
    HttpFailure,
    JsonObject,
    Ok,
    ResponseFailure,
    Result,
)
from crawlers.plugins.empiar.models import ListedFile

_DIRECTORY_ENTRY_HREF_PATTERN = re.compile(r'href="([^"?][^"]*)"')


@dataclass(frozen=True)
class _ParsedSearchPage:
    """Normalized values extracted from one EBI Search response page."""

    entry_ids: list[int]
    received_count: int
    hit_count: int


class EmpiarApiClient:
    """Thin HTTP facade for EMPIAR metadata and directory listings."""

    def __init__(self, http: HttpClient, *, emdb_base_url: str, search_base_url: str) -> None:
        self._http = http
        self._emdb_base_url = emdb_base_url.rstrip("/")
        self._search_base_url = search_base_url

    async def get_entry(self, entry_id: int) -> Result[JsonObject, HttpFailure]:
        """Fetch one EMPIAR entry's JSON metadata."""
        result = await self._http.get_json_object(f"/entry/{entry_id}")
        return result.map(lambda data: _extract_entry(data, entry_id))

    async def dir_exists(self, url: str) -> Result[bool, HttpFailure]:
        """Return whether `url` responds successfully to a HEAD request."""
        result = await self._http.head(url)
        if isinstance(result, Ok):
            return Ok(True)
        if (
            isinstance(result.value, ResponseFailure)
            and result.value.status == HTTPStatus.NOT_FOUND
        ):
            return Ok(False)
        return Err(result.value)

    async def list_dir(self, url: str) -> Result[list[ListedFile], HttpFailure]:
        """Return immediate children parsed from an Apache/nginx listing."""
        result = await self._http.get_text(url)
        return result.map(_parse_directory_listing)

    async def get_entry_ids(
        self, *, from_id: int | None = None, to_id: int | None = None, page_size: int = 100
    ) -> Result[list[int], HttpFailure]:
        """Find all EMPIAR dataset IDs and return them in ascending order."""

        entry_ids: list[int] = []
        query = _build_search_query(from_id, to_id)
        start = 0

        while True:
            result = await self._http.get_json_object(
                self._search_base_url,
                params={
                    "query": query,
                    "size": page_size,
                    "start": start,
                    "format": "json",
                },
            )

            if isinstance(result, Err):
                return Err(result.value)

            page = _parse_search_page(result.value)
            if page is None:
                return Err(
                    ResponseFailure(
                        status=HTTPStatus.OK,
                        method="GET",
                        url=self._search_base_url,
                        body="expected 'entries' list and integer 'hitCount'",
                    )
                )
            if page.received_count == 0:
                return Ok(sorted(entry_ids))

            entry_ids.extend(page.entry_ids)
            start += page.received_count

            if start >= page.hit_count:
                return Ok(sorted(entry_ids))

    async def get_emdb_entry(self, cross_reference: str) -> Result[JsonObject, HttpFailure]:
        """Fetch the raw EMDB entry for a cross-reference."""
        return await self._http.get_json_object(f"{self._emdb_base_url}/{cross_reference}")


def _extract_entry(data: JsonObject, entry_id: int) -> JsonObject:
    """Extract an EMPIAR entry from the API's accession-keyed wrapper."""
    entry = data.get(f"EMPIAR-{entry_id}")
    return entry if isinstance(entry, dict) else {}


def _parse_directory_listing(html: str) -> list[ListedFile]:
    """Parse immediate relative links from an HTTP directory listing."""
    entries: list[ListedFile] = []
    for href in _DIRECTORY_ENTRY_HREF_PATTERN.findall(html):
        if href in ("../", "/") or href.startswith("/"):
            continue
        entries.append(ListedFile(name=href, is_dir=href.endswith("/")))
    return entries


def _parse_search_page(page: JsonObject) -> _ParsedSearchPage | None:
    """Extract numeric accessions, received count, and total hit count from a page."""
    entries = page.get("entries", [])
    hit_count = page.get("hitCount")
    if not isinstance(entries, list) or not isinstance(hit_count, int):
        return None

    entry_ids: list[int] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue

        accession = entry.get("id")
        if not isinstance(accession, str):
            continue

        numeric_id = accession.removeprefix("EMPIAR-")
        if numeric_id.isdigit():
            entry_ids.append(int(numeric_id))

    return _ParsedSearchPage(
        entry_ids=entry_ids,
        received_count=len(entries),
        hit_count=hit_count,
    )


def _build_search_query(
    from_id: int | None,
    to_id: int | None,
) -> str:
    if from_id is not None and to_id is not None:
        return f"id:[EMPIAR-{from_id} TO EMPIAR-{to_id}]"

    if from_id is not None:
        return f"id:[EMPIAR-{from_id} TO *]"

    if to_id is not None:
        return f"id:[* TO EMPIAR-{to_id}]"

    return "*:*"
