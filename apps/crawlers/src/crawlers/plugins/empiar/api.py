"""HTTP access to EMPIAR and its public file listings."""

import re

from crawlers.core import Err, HttpClient, JsonObject, Ok
from crawlers.plugins.empiar.models import ListedFile

_DIRECTORY_ENTRY_HREF_PATTERN = re.compile(r'href="([^"?][^"]*)"')


class EmpiarApiClient:
    """Thin HTTP facade for EMPIAR metadata and directory listings."""

    def __init__(self, http: HttpClient, *, emdb_base_url: str, search_base_url: str) -> None:
        self._http = http
        self._emdb_base_url = emdb_base_url.rstrip("/")
        self._search_base_url = search_base_url

    async def get_entry(self, entry_id: int) -> JsonObject:
        """Fetch one EMPIAR entry's JSON metadata."""
        result = await self._http.get_json_object(f"/entry/{entry_id}")
        if isinstance(result, Err):
            return {}
        entry = result.value.get(f"EMPIAR-{entry_id}")
        return entry if isinstance(entry, dict) else {}

    async def dir_exists(self, url: str) -> bool:
        """Return whether `url` responds successfully to a HEAD request."""
        result = await self._http.head(url)
        return isinstance(result, Ok)

    async def list_dir(self, url: str) -> list[ListedFile]:
        """Return immediate children parsed from an Apache/nginx listing."""
        result = await self._http.get_text(url)
        if isinstance(result, Err):
            return []

        entries: list[ListedFile] = []
        for href in _DIRECTORY_ENTRY_HREF_PATTERN.findall(result.value):
            if href in ("../", "/") or href.startswith("/"):
                continue
            entries.append(ListedFile(name=href, is_dir=href.endswith("/")))
        return entries

    async def get_entry_ids(
        self, *, from_id: int | None = None, to_id: int | None = None, page_size: int = 100
    ) -> list[int]:
        """Find all EMPIAR dataset ids"""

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
                raise RuntimeError(f"Failed to search EMPIAR: {result.value}")

            page = result.value
            entries = page.get("entries", [])
            hit_count = page.get("hitCount", 0)

            if not isinstance(entries, list) or not entries:
                return sorted(entry_ids)

            for entry in entries:
                if not isinstance(entry, dict):
                    continue

                accession = entry.get("id")
                if not isinstance(accession, str):
                    continue

                numeric_id = accession.removeprefix("EMPIAR-")
                if numeric_id.isdigit():
                    entry_ids.append(int(numeric_id))

            start += len(entries)

            if isinstance(hit_count, int) and start >= hit_count:
                return sorted(entry_ids)

    async def get_emdb_entry(self, cross_reference: str) -> JsonObject | None:
        """Fetch the raw EMDB entry for a cross-reference."""
        result = await self._http.get_json_object(f"{self._emdb_base_url}/{cross_reference}")
        if isinstance(result, Err):
            return None
        return result.value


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
