"""Tests for EMPIAR movie and gain-file discovery."""

from unittest.mock import AsyncMock

from crawlers.core import Err, Ok, TimeoutFailure
from crawlers.plugins.empiar.api import EmpiarApiClient
from crawlers.plugins.empiar.files import EmpiarFileDiscovery
from crawlers.plugins.empiar.models import EmpiarDatasetFiles, ListedFile


async def test_get_movies_builds_discovered_file_set() -> None:
    api_client = AsyncMock(spec=EmpiarApiClient)
    api_client.list_dir.return_value = Ok(
        [
            ListedFile("movie_001.tif", False),
            ListedFile("movie_002.tif", False),
            ListedFile("notes.txt", False),
        ]
    )
    discovery = EmpiarFileDiscovery(
        api_client,
        files_base_url="https://example.org/files/",
    )
    discovery.find_movies_directory = AsyncMock(
        return_value=Ok("https://example.org/files/10305/movies/")
    )
    discovery.find_gain_file = AsyncMock(
        return_value=Ok("https://example.org/files/10305/gain.dm4")
    )

    result = await discovery.get_movies(10305, "movies")

    assert result == Ok(
        EmpiarDatasetFiles(
            movies=[
                "https://example.org/files/10305/movies/movie_001.tif",
                "https://example.org/files/10305/movies/movie_002.tif",
            ],
            gain="https://example.org/files/10305/gain.dm4",
            pattern="*.tif",
        )
    )


async def test_get_movies_preserves_discovery_failure() -> None:
    failure = TimeoutFailure("HEAD", "https://example.org/files/10305", 3, "timeout")
    api_client = AsyncMock(spec=EmpiarApiClient)
    discovery = EmpiarFileDiscovery(
        api_client,
        files_base_url="https://example.org/files/",
    )
    discovery.find_movies_directory = AsyncMock(return_value=Err(failure))

    result = await discovery.get_movies(10305, "movies")

    assert result == Err(failure)


async def test_find_gain_file_selects_direct_candidate() -> None:
    api_client = AsyncMock(spec=EmpiarApiClient)
    api_client.list_dir.return_value = Ok(
        [
            ListedFile("movie_001.tif", False),
            ListedFile("gain.dm4", False),
        ]
    )
    discovery = EmpiarFileDiscovery(
        api_client,
        files_base_url="https://example.org/files/",
    )

    result = await discovery.find_gain_file(
        10305,
        "https://example.org/files/10305/movies/",
    )

    assert result == Ok("https://example.org/files/10305/movies/gain.dm4")


async def test_find_gain_file_searches_gain_directory() -> None:
    api_client = AsyncMock(spec=EmpiarApiClient)
    api_client.list_dir.side_effect = [
        Ok([ListedFile("gain/", True)]),
        Ok([ListedFile("reference.dm4", False)]),
    ]
    discovery = EmpiarFileDiscovery(
        api_client,
        files_base_url="https://example.org/files/",
    )

    result = await discovery.find_gain_file(
        10305,
        "https://example.org/files/10305/movies/",
    )

    assert result == Ok("https://example.org/files/10305/movies/gain/reference.dm4")
