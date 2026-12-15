"""HTTP access to EMPIAR, EMDB, EBI Search, and public file listings."""

__author__ = "Mateusz Zajac"
__copyright__ = "Copyright (C) 2026 Onedata (onedata.org)"
__license__ = "This software is released under the MIT license cited in LICENSE.txt"

import re
from dataclasses import dataclass, replace
from http import HTTPStatus
from pathlib import PurePosixPath
from urllib.parse import unquote, urlencode, urljoin, urlparse

from crawlers.core import (
    Err,
    HttpClient,
    HttpFailure,
    JsonObject,
    Ok,
    ResponseFailure,
    Result,
)
from crawlers.plugins.cryoem.models import ListedFile

_DIRECTORY_ENTRY_HREF_PATTERN = re.compile(r'href="([^"?][^"]*)"')


@dataclass(frozen=True)
class _ParsedSearchPage:
    """Normalized values extracted from one EBI Search response page."""

    entry_ids: list[int]
    received_count: int
    hit_count: int


class EmpiarApiClient:
    """Thin HTTP facade for EMPIAR, EMDB, EBI Search, and directory listings."""

    def __init__(self, http: HttpClient, *, emdb_entry_url: str, search_base_url: str) -> None:
        self._http = http
        self._emdb_entry_url = emdb_entry_url.rstrip("/")
        self._search_base_url = search_base_url

    async def get_entry(self, entry_id: int) -> Result[JsonObject, HttpFailure]:
        """Fetch and unwrap one accession-keyed EMPIAR metadata record."""
        result = await self._http.get_json_object(f"/entry/{entry_id}/")
        if isinstance(result, Err):
            return result

        entry = result.value.get(f"EMPIAR-{entry_id}")
        if not isinstance(entry, dict):
            return Err(
                ResponseFailure(
                    status=HTTPStatus.OK,
                    method="GET",
                    url=f"/entry/{entry_id}/",
                    body=f"expected object under key 'EMPIAR-{entry_id}'",
                )
            )

        return Ok(entry)

    async def dir_exists(self, url: str) -> Result[bool, HttpFailure]:
        """
        Check a directory URL with HEAD.

        A 404 response becomes `Ok(False)`. Other HTTP and transport
        failures remain `Err` so discovery does not mistake an outage for
        a missing directory.
        """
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
        """
        Return immediate children parsed from an Apache/nginx listing.

        Parent and absolute links are excluded because they are navigation
        entries rather than children of the requested directory.
        """
        result = await self._http.get_text(url)
        return result.map(lambda html: _parse_directory_listing(url, html))

    async def get_entry_ids(
        self, *, from_id: int | None = None, to_id: int | None = None, page_size: int = 100
    ) -> Result[list[int], HttpFailure]:
        """
        Fetch every EBI Search page and return matching EMPIAR IDs in ascending order.

        EBI does not guarantee accession order, so all IDs are collected
        before sorting. A page must contain both an `entries` list and an
        integer `hitCount`; malformed pages are returned as an HTTP-shaped
        `Err` rather than being mistaken for the end of pagination.
        """

        entry_ids: list[int] = []
        query = _build_search_query(from_id, to_id)
        start = 0

        while True:
            params: dict[str, str | int] = {
                "query": query,
                "size": page_size,
                "start": start,
                "format": "json",
            }
            request_url = _with_query_params(self._search_base_url, params)

            result = await self._http.get_json_object(self._search_base_url, params=params)

            if isinstance(result, Err):
                return Err(replace(result.value, url=request_url))

            page = _parse_search_page(result.value)
            if page is None:
                return Err(
                    ResponseFailure(
                        status=HTTPStatus.OK,
                        method="GET",
                        url=request_url,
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
        """Fetch a raw EMDB entry; scientific field extraction happens in `emdb.py`."""
        return await self._http.get_json_object(f"{self._emdb_entry_url}/{cross_reference}")


def _with_query_params(url: str, params: dict[str, str | int]) -> str:
    """Append query parameters to a URL."""
    parsed_url = urlparse(url)
    encoded_params = urlencode(params)
    return parsed_url._replace(
        query="&".join(part for part in (parsed_url.query, encoded_params) if part),
    ).geturl()


def _decoded_filename_from_url(url: str) -> str:
    """Extract and URL-decode the final path component of a file URL."""
    path = unquote(urlparse(url).path)
    return PurePosixPath(path).name


def _parse_directory_listing(url: str, html: str) -> list[ListedFile]:
    """Parse relative child links from an Apache/nginx directory listing."""
    entries: list[ListedFile] = []
    for href in _DIRECTORY_ENTRY_HREF_PATTERN.findall(html):
        if href in ("../", "/") or href.startswith("/"):
            continue
        entry_url = urljoin(url, href)
        entries.append(
            ListedFile(
                name=_decoded_filename_from_url(entry_url),
                url=entry_url,
                is_dir=href.endswith("/"),
            )
        )
    return entries


def _parse_search_page(page: JsonObject) -> _ParsedSearchPage | None:
    """Normalize one EBI Search page, or return None when its shape is invalid."""
    entries = page.get("entries")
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
    """Build the EBI Search accession-range query for optional inclusive bounds."""
    if from_id is not None and to_id is not None:
        return f"id:[EMPIAR-{from_id} TO EMPIAR-{to_id}]"

    if from_id is not None:
        return f"id:[EMPIAR-{from_id} TO *]"

    if to_id is not None:
        return f"id:[* TO EMPIAR-{to_id}]"

    return "*:*"
