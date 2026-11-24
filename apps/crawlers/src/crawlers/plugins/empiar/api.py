"""HTTP access to EMPIAR and its public file listings."""

import re

from crawlers.core import Err, HttpClient, JsonObject, Ok
from crawlers.plugins.empiar.models import ListedFile

_HREF_RE = re.compile(r'href="([^"?][^"]*)"')


class EmpiarApiClient:
    """Thin HTTP facade for EMPIAR metadata and directory listings."""

    def __init__(
        self,
        http: HttpClient,
        *,
        emdb_base_url: str,
    ) -> None:
        self._http = http
        self._emdb_base_url = emdb_base_url.rstrip("/")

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
        for href in _HREF_RE.findall(result.value):
            if href in ("../", "/") or href.startswith("/"):
                continue
            entries.append(ListedFile(name=href, is_dir=href.endswith("/")))
        return entries
