from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import httpx
import pytest

from palengke.config import Settings
from palengke.ingest.da_prices import (
    DA_UPLOADS_BASE,
    DaPriceFetcher,
    Manifest,
    ManifestEntry,
    RateLimiter,
    date_pattern_urls,
    gold_da_dates,
    parse_index_html,
)

PDF_BYTES = b"%PDF-1.7\n% small fake pdf for tests\n"


def make_settings(tmp_path: Path) -> Settings:
    """Build settings with a temp data folder and no waiting."""
    return Settings(
        data_dir=tmp_path,
        crawl_min_delay_seconds=0.0,
        crawl_backoff_seconds=0.0,
        crawl_max_retries=3,
    )


def make_client(handler: httpx.MockTransport) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=handler)


# --------------------------------------------------------------------------- #
# URL patterns
# --------------------------------------------------------------------------- #
def test_date_pattern_urls_use_the_document_month_first() -> None:
    urls = date_pattern_urls(date(2026, 11, 30))

    assert urls[0] == f"{DA_UPLOADS_BASE}/2026/11/Daily-Price-Index-November-30-2026.pdf"
    assert len(urls) == len(set(urls))


def test_date_pattern_urls_include_the_month_after() -> None:
    urls = date_pattern_urls(date(2026, 11, 30))

    assert f"{DA_UPLOADS_BASE}/2026/12/Daily-Price-Index-November-30-2026.pdf" in urls


def test_date_pattern_urls_cross_the_year_boundary() -> None:
    urls = date_pattern_urls(date(2025, 12, 31))

    assert f"{DA_UPLOADS_BASE}/2026/01/Daily-Price-Index-December-31-2025.pdf" in urls


def test_date_pattern_urls_try_older_file_names() -> None:
    urls = date_pattern_urls(date(2020, 8, 13))

    assert f"{DA_UPLOADS_BASE}/2020/08/Price-Monitoring-Report-August-13-2020.pdf" in urls


def test_date_pattern_urls_try_the_new_dpi_name() -> None:
    urls = date_pattern_urls(date(2026, 12, 12))

    assert f"{DA_UPLOADS_BASE}/2026/12/December-12-2026-DPI-AFC.pdf" in urls


# --------------------------------------------------------------------------- #
# Index page
# --------------------------------------------------------------------------- #
INDEX_HTML = "\n".join(
    [
        "<table>",
        '<tr><td><a href="https://www.da.gov.ph/wp-content/uploads/2026/12/'
        'Daily-Price-Index-November-30-2026.pdf">November 30, 2026</a></td></tr>',
        '<tr><td><a href="https://www.da.gov.ph/wp-content/uploads/2025/12/'
        'Revised-Daily-Price-Index-December-1-2025.pdf">December 1, 2025</a></td></tr>',
        '<tr><td><a href="https://www.da.gov.ph/wp-content/uploads/2026/12/'
        'Daily-Price-Index-November-29-2026.pdf">November 29, 2026</a></td></tr>',
        '<tr><td><a href="https://www.da.gov.ph/price-monitoring/page/2/">'
        "Older posts</a></td></tr>",
        '<tr><td><a href="https://www.da.gov.ph/wp-content/uploads/2026/12/'
        'notes.pdf">Read this</a></td></tr>',
        '<tr><td><a href="https://www.da.gov.ph/wp-content/uploads/2026/12/'
        'Noche-Buena-Price-Guide-December-11-2026.pdf">December 11, 2026</a></td></tr>',
        '<tr><td><a href="https://www.da.gov.ph/wp-content/uploads/2026/12/'
        'December-12-2026-DPI-AFC.pdf">December 12, 2026</a></td></tr>',
        "</table>",
    ]
)


def test_parse_index_html_returns_dated_pdfs_newest_first() -> None:
    documents = parse_index_html(INDEX_HTML)

    assert [document.doc_date for document in documents] == [
        date(2026, 12, 12),
        date(2026, 11, 30),
        date(2026, 11, 29),
        date(2025, 12, 1),
    ]
    assert documents[0].url.endswith("December-12-2026-DPI-AFC.pdf")
    assert documents[1].url.endswith("Daily-Price-Index-November-30-2026.pdf")


def test_parse_index_html_ignores_links_without_a_date() -> None:
    documents = parse_index_html(INDEX_HTML)

    assert all(document.url.endswith(".pdf") for document in documents)
    assert len(documents) == 4


def test_parse_index_html_keeps_price_files_only() -> None:
    documents = parse_index_html(INDEX_HTML)

    urls = [document.url for document in documents]
    assert not any("Noche-Buena" in url for url in urls)
    assert any(url.endswith("December-12-2026-DPI-AFC.pdf") for url in urls)


def test_parse_index_html_handles_empty_text() -> None:
    assert parse_index_html('<a href="https://www.da.gov.ph/x.pdf"></a>') == []


# --------------------------------------------------------------------------- #
# Fetching
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_fetch_writes_pdf_and_manifest_entry(tmp_path: Path) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=PDF_BYTES, headers={"content-type": "application/pdf"})

    fetcher = DaPriceFetcher(
        make_settings(tmp_path), client=make_client(httpx.MockTransport(handler))
    )

    results = await fetcher.fetch([date(2026, 11, 30)])

    assert [result.status for result in results] == ["fetched"]
    cached_file = tmp_path / "raw" / "da" / "2026-11-30.pdf"
    assert cached_file.read_bytes() == PDF_BYTES
    payload = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    entry = payload["documents"]["2026-11-30"]
    assert entry["path"] == "raw/da/2026-11-30.pdf"
    assert entry["size_bytes"] == len(PDF_BYTES)
    assert entry["url"].endswith("Daily-Price-Index-November-30-2026.pdf")


@pytest.mark.asyncio
async def test_second_run_makes_no_requests(tmp_path: Path) -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(200, content=PDF_BYTES)

    settings = make_settings(tmp_path)
    client = make_client(httpx.MockTransport(handler))
    first = DaPriceFetcher(settings, client=client)
    await first.fetch([date(2026, 11, 30)])
    calls_after_first_run = len(calls)

    second = DaPriceFetcher(settings, client=client)
    results = await second.fetch([date(2026, 11, 30)])

    assert [result.status for result in results] == ["cached"]
    assert len(calls) == calls_after_first_run
    assert second.requests_made == 0
    assert len(second.manifest) == 1


@pytest.mark.asyncio
async def test_missing_date_falls_through_to_the_next_url(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "/2026/12/" in request.url.path:
            return httpx.Response(200, content=PDF_BYTES)
        return httpx.Response(404)

    fetcher = DaPriceFetcher(
        make_settings(tmp_path), client=make_client(httpx.MockTransport(handler))
    )

    results = await fetcher.fetch([date(2026, 11, 30)])

    assert results[0].status == "fetched"
    assert results[0].url.startswith(f"{DA_UPLOADS_BASE}/2026/12/")


@pytest.mark.asyncio
async def test_missing_everywhere_is_reported_and_not_cached(tmp_path: Path) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(404)

    fetcher = DaPriceFetcher(
        make_settings(tmp_path), client=make_client(httpx.MockTransport(handler))
    )

    results = await fetcher.fetch([date(2026, 11, 30)])

    assert results[0].status == "missing"
    assert len(fetcher.manifest) == 0
    assert not (tmp_path / "raw").exists()


@pytest.mark.asyncio
async def test_server_error_is_retried(tmp_path: Path) -> None:
    attempts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        attempts.append(str(request.url))
        if len(attempts) == 1:
            return httpx.Response(503)
        return httpx.Response(200, content=PDF_BYTES)

    fetcher = DaPriceFetcher(
        make_settings(tmp_path), client=make_client(httpx.MockTransport(handler))
    )

    results = await fetcher.fetch([date(2026, 11, 30)])

    assert results[0].status == "fetched"
    assert len(attempts) == 2


@pytest.mark.asyncio
async def test_html_answer_is_not_saved(tmp_path: Path) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"<html>not a pdf</html>")

    fetcher = DaPriceFetcher(
        make_settings(tmp_path), client=make_client(httpx.MockTransport(handler))
    )

    results = await fetcher.fetch([date(2026, 11, 30)])

    assert results[0].status == "failed"
    assert len(fetcher.manifest) == 0


@pytest.mark.asyncio
async def test_sync_from_index_downloads_only_new_files(tmp_path: Path) -> None:
    pdf_calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/price-monitoring/"):
            return httpx.Response(200, text=INDEX_HTML)
        pdf_calls.append(str(request.url))
        return httpx.Response(200, content=PDF_BYTES)

    settings = make_settings(tmp_path)
    client = make_client(httpx.MockTransport(handler))
    fetcher = DaPriceFetcher(settings, client=client)

    first = await fetcher.sync_from_index(limit=2)
    second = await fetcher.sync_from_index(limit=2)

    assert [result.status for result in first] == ["fetched", "fetched"]
    first_dates = [result.doc_date for result in first]
    assert first_dates == [date(2026, 12, 12), date(2026, 11, 30)]
    assert [result.status for result in second] == ["cached", "cached"]
    assert len(pdf_calls) == 2
    assert len(fetcher.manifest) == 2


@pytest.mark.asyncio
async def test_default_client_sends_the_project_user_agent(tmp_path: Path) -> None:
    fetcher = DaPriceFetcher(make_settings(tmp_path))

    async with fetcher.session() as client:
        assert client.headers["user-agent"] == fetcher.settings.user_agent
        assert str(client.base_url) == ""


# --------------------------------------------------------------------------- #
# Manifest and rate limit
# --------------------------------------------------------------------------- #
def test_manifest_survives_a_broken_file(tmp_path: Path) -> None:
    path = tmp_path / "manifest.json"
    path.write_text("{not json", encoding="utf-8")

    manifest = Manifest(path, data_dir=tmp_path)

    assert len(manifest) == 0


def test_manifest_round_trips_entries(tmp_path: Path) -> None:
    path = tmp_path / "manifest.json"
    manifest = Manifest(path, data_dir=tmp_path)
    manifest.record(
        ManifestEntry(
            doc_date=date(2026, 11, 30),
            url=f"{DA_UPLOADS_BASE}/2026/12/Daily-Price-Index-November-30-2026.pdf",
            path="raw/da/2026-11-30.pdf",
            sha256="0" * 64,
            size_bytes=100,
            content_type="application/pdf",
            fetched_at="2026-12-12T00:00:00+00:00",
        )
    )

    reloaded = Manifest(path, data_dir=tmp_path)

    entry = reloaded.get(date(2026, 11, 30))
    assert entry is not None
    assert reloaded.absolute_path(entry) == tmp_path / "raw" / "da" / "2026-11-30.pdf"
    assert len(reloaded) == 1


@pytest.mark.asyncio
async def test_rate_limiter_waits_between_requests() -> None:
    now = [0.0]
    slept: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        slept.append(seconds)
        now[0] += seconds

    limiter = RateLimiter(2.0, clock=lambda: now[0], sleep=fake_sleep)
    await limiter.wait()
    now[0] += 0.5
    await limiter.wait()

    assert slept == [1.5]

    now[0] += 5.0
    await limiter.wait()
    assert slept == [1.5]


def test_gold_da_dates_reads_the_committed_gold_list() -> None:
    days = gold_da_dates(Path("data"))

    assert len(days) == 27
    assert days == sorted(set(days))
    assert days[0] == date(2026, 11, 18)
    assert days[-1] == date(2026, 12, 19)


def test_gold_da_dates_without_a_gold_file(tmp_path: Path) -> None:
    assert gold_da_dates(tmp_path) == []


@pytest.mark.asyncio
async def test_sync_from_index_fetches_only_the_given_dates(tmp_path: Path) -> None:
    pdf_calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/price-monitoring/"):
            return httpx.Response(200, text=INDEX_HTML)
        pdf_calls.append(str(request.url))
        return httpx.Response(200, content=PDF_BYTES)

    settings = make_settings(tmp_path)
    fetcher = DaPriceFetcher(settings, client=make_client(httpx.MockTransport(handler)))

    results = await fetcher.sync_from_index(only=[date(2025, 12, 1)])

    assert [result.doc_date for result in results] == [date(2025, 12, 1)]
    assert results[0].status == "fetched"
    assert len(pdf_calls) == 1
