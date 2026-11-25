"""Tests for the EMPIAR HTTP facade and response-shape parsing."""

from unittest.mock import AsyncMock

from crawlers.core import Err, HttpClient, Ok, ResponseFailure, TimeoutFailure
from crawlers.plugins.empiar.api import EmpiarApiClient
from crawlers.plugins.empiar.models import ListedFile


def _client(http: AsyncMock) -> EmpiarApiClient:
    return EmpiarApiClient(
        http,
        emdb_base_url="https://example.org/emdb/",
        search_base_url="https://example.org/search",
    )


async def test_get_entry_extracts_accession_wrapper() -> None:
    http = AsyncMock(spec=HttpClient)
    http.get_json_object.return_value = Ok({"EMPIAR-10305": {"title": "Example"}})

    result = await _client(http).get_entry(10305)

    assert result == Ok({"title": "Example"})


async def test_get_entry_preserves_http_failure() -> None:
    failure = TimeoutFailure("GET", "https://example.org/entry/10305", 3, "timeout")
    http = AsyncMock(spec=HttpClient)
    http.get_json_object.return_value = Err(failure)

    result = await _client(http).get_entry(10305)

    assert result == Err(failure)


async def test_dir_exists_treats_only_not_found_as_absent() -> None:
    http = AsyncMock(spec=HttpClient)
    client = _client(http)
    http.head.return_value = Err(ResponseFailure(404, "HEAD", "https://example.org/missing"))

    assert await client.dir_exists("https://example.org/missing") == Ok(False)

    failure = TimeoutFailure("HEAD", "https://example.org/movies", 3, "timeout")
    http.head.return_value = Err(failure)
    assert await client.dir_exists("https://example.org/movies") == Err(failure)


async def test_list_dir_parses_relative_entries() -> None:
    http = AsyncMock(spec=HttpClient)
    http.get_text.return_value = Ok(
        '<a href="../">Parent</a><a href="movies/">Movies</a>'
        '<a href="movie_001.tif">Movie</a><a href="?C=N;O=D">Sort</a>'
    )

    result = await _client(http).list_dir("https://example.org/data/")

    assert result == Ok(
        [
            ListedFile(name="movies/", is_dir=True),
            ListedFile(name="movie_001.tif", is_dir=False),
        ]
    )


async def test_get_entry_ids_sorts_ids_across_pages() -> None:
    http = AsyncMock(spec=HttpClient)
    http.get_json_object.side_effect = [
        Ok(
            {
                "entries": [{"id": "EMPIAR-10305"}, {"id": "EMPIAR-10001"}],
                "hitCount": 3,
            }
        ),
        Ok({"entries": [{"id": "EMPIAR-10100"}], "hitCount": 3}),
    ]

    result = await _client(http).get_entry_ids(page_size=2)

    assert result == Ok([10001, 10100, 10305])


async def test_get_entry_ids_rejects_page_without_hit_count() -> None:
    http = AsyncMock(spec=HttpClient)
    http.get_json_object.return_value = Ok({"entries": []})

    result = await _client(http).get_entry_ids()

    assert isinstance(result, Err)
    assert isinstance(result.value, ResponseFailure)
    assert result.value.status == 200
    assert "hitCount" in result.value.body
