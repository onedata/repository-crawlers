from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import TypedDict, assert_never, cast, Any

from crawlers.core import Err, HttpClient, HttpFailure, JsonObject, Ok, Result
from crawlers.ui import console


@dataclass(frozen=True)
class EmpiarDatasetEntry:
    """EMPIAR dataset dictionary."""

    imageset: list[Any] = field(default_factory=list)
    cross_references: list[Any] = field(default_factory=list)
    title: str = ""


class EmpiarApiClient:
    """
    Stateless façade over `HttpClient` for the EMPIAR REST API.

    Owns no session state — pass an open `HttpClient` and reuse it
    across calls. Endpoints return `Result` so the caller decides how
    to handle failures.
    """

    def __init__(self, http: HttpClient):
        self._http = http
        
    async def get_entry(
        self,
        entry_id: str,
    ) -> Result[JsonObject, HttpFailure]:
        return await self._http.get_json_object(f"/entry/{entry_id}")