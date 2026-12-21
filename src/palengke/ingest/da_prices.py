"""Fetch the Department of Agriculture daily price PDFs, politely.

Two ways to find a PDF:

* ``date_pattern_urls`` builds likely links from a date, because the file name
  carries the date. The upload folder is the month the file was posted, which is
  sometimes the month after the document date.
* ``parse_index_html`` reads the real links from the public index page. This is
  the reliable path, so the CLI uses it by default.

Downloaded files go to ``data/raw/da/<YYYY-MM-DD>.pdf`` and are recorded in
``data/manifest.json``. A second run skips files already in the manifest, so it
makes one request per missing date and no duplicate downloads.

The source is a public government page. Keep the delay between requests, send a
real User-Agent, and attribute the Department of Agriculture.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import hashlib
import json
import logging
import re
import sys
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Collection, Sequence
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

import httpx

from palengke.config import Settings, get_settings

LOGGER = logging.getLogger(__name__)

DA_PRICE_INDEX_URL = "https://www.da.gov.ph/price-monitoring/"
"""Public index page that lists every daily price PDF."""

DA_UPLOADS_BASE = "https://www.da.gov.ph/wp-content/uploads"
"""Folder that holds the PDFs, split by upload year and month."""

# The index page also lists price guides and posters. Only these names are the
# daily price tables this project tracks.
_PRICE_FILE_HINTS = ("daily-price-index", "price-index", "price-monitoring", "dpi")

_LINK_RE = re.compile(r'<a[^>]*href="(?P<href>[^"]+\.pdf)"[^>]*>(?P<text>[^<]*)</a>', re.IGNORECASE)
_DATE_RE = re.compile(r"(?P<month>[A-Za-z]+)\s+(?P<day>\d{1,2}),\s*(?P<year>\d{4})")

FetchStatus = Literal["fetched", "cached", "missing", "failed"]


# --------------------------------------------------------------------------- #
# URL patterns
# --------------------------------------------------------------------------- #
def upload_months(day: date) -> list[tuple[int, int]]:
    """Return the upload folders (year, month) that can hold this day's file."""
    next_month = (day.replace(day=28) + timedelta(days=4)).replace(day=1)
    return [(day.year, day.month), (next_month.year, next_month.month)]


def is_price_file(url: str) -> bool:
    """Say whether a link name looks like a daily price table, not a price guide."""
    name = url.rsplit("/", 1)[-1].lower()
    return any(hint in name for hint in _PRICE_FILE_HINTS)


def filename_candidates(day: date) -> list[str]:
    """Return the file names the DA has used for one date, most likely first."""
    stamp = f"{day.strftime('%B')}-{day.day}-{day.year}"
    return [
        f"Daily-Price-Index-{stamp}.pdf",
        f"{stamp}-DPI-AFC.pdf",
        f"Revised-Daily-Price-Index-{stamp}.pdf",
        f"Price-Monitoring-{stamp}.pdf",
        f"Price-Monitoring-Report-{stamp}.pdf",
    ]


def date_pattern_urls(day: date, *, uploads_base: str = DA_UPLOADS_BASE) -> list[str]:
    """Build every likely PDF URL for a date, in the order to try them."""
    return [
        f"{uploads_base}/{year:04d}/{month:02d}/{name}"
        for year, month in upload_months(day)
        for name in filename_candidates(day)
    ]


@dataclass(frozen=True, slots=True)
class DaPriceDocument:
    """A daily price PDF listed on the index page."""

    doc_date: date
    url: str
    title: str = ""


def parse_index_html(html: str) -> list[DaPriceDocument]:
    """Read the dated PDF links from the index page, newest date first.

    When a date is listed twice (for example a revised file), the first link
    wins, because that is the order the DA page lists them in.
    """
    found: dict[date, DaPriceDocument] = {}
    for href, text in _LINK_RE.findall(html):
        if not is_price_file(href):
            continue
        match = _DATE_RE.search(text)
        if match is None:
            continue
        try:
            doc_date = datetime.strptime(
                f"{match.group('month')} {match.group('day')} {match.group('year')}",
                "%B %d %Y",
            ).date()
        except ValueError:
            continue
        if doc_date in found:
            continue
        found[doc_date] = DaPriceDocument(doc_date=doc_date, url=href, title=text.strip())
    return [found[day] for day in sorted(found, reverse=True)]


# --------------------------------------------------------------------------- #
# Manifest
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class ManifestEntry:
    """One downloaded PDF, as written to the manifest."""

    doc_date: date
    url: str
    path: str
    sha256: str
    size_bytes: int
    content_type: str
    fetched_at: str

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-ready copy, with the date as text."""
        data = asdict(self)
        data["doc_date"] = self.doc_date.isoformat()
        return data

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> ManifestEntry | None:
        """Rebuild an entry, or return None when a field is missing or broken."""
        try:
            return cls(
                doc_date=date.fromisoformat(raw["doc_date"]),
                url=str(raw["url"]),
                path=str(raw["path"]),
                sha256=str(raw["sha256"]),
                size_bytes=int(raw["size_bytes"]),
                content_type=str(raw.get("content_type", "")),
                fetched_at=str(raw["fetched_at"]),
            )
        except (KeyError, TypeError, ValueError):
            return None


class Manifest:
    """JSON record of the downloaded PDFs, keyed by document date."""

    VERSION = 1

    def __init__(self, path: Path, *, data_dir: Path) -> None:
        self.path = path
        self.data_dir = data_dir
        self._entries: dict[date, ManifestEntry] = {}
        self.load()

    def load(self) -> None:
        """Read the manifest from disk. A missing or broken file starts empty."""
        self._entries.clear()
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            LOGGER.warning("cannot read manifest %s: %s", self.path, exc)
            return
        documents = raw.get("documents", {}) if isinstance(raw, dict) else {}
        for item in documents.values():
            entry = ManifestEntry.from_dict(item) if isinstance(item, dict) else None
            if entry is not None:
                self._entries[entry.doc_date] = entry

    def save(self) -> None:
        """Write the manifest to disk in one step, so a crash cannot truncate it."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": self.VERSION,
            "source": DA_PRICE_INDEX_URL,
            "updated_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "documents": {
                day.isoformat(): entry.to_dict() for day, entry in sorted(self._entries.items())
            },
        }
        temporary = self.path.with_name(f"{self.path.name}.tmp")
        temporary.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        temporary.replace(self.path)

    def __len__(self) -> int:
        return len(self._entries)

    def __contains__(self, day: date) -> bool:
        return day in self._entries

    def get(self, day: date) -> ManifestEntry | None:
        """Return the entry for a date, if the file was downloaded before."""
        return self._entries.get(day)

    def entries(self) -> tuple[ManifestEntry, ...]:
        """Return every entry, oldest date first."""
        return tuple(self._entries[day] for day in sorted(self._entries))

    def absolute_path(self, entry: ManifestEntry) -> Path:
        """Resolve an entry path, which is stored relative to the data folder."""
        return self.data_dir / entry.path

    def relative_path(self, path: Path) -> str:
        """Store a path relative to the data folder when possible."""
        try:
            return path.resolve().relative_to(self.data_dir.resolve()).as_posix()
        except ValueError:
            return path.resolve().as_posix()

    def has_file(self, day: date) -> bool:
        """Say whether the manifest has a usable file for this date."""
        entry = self.get(day)
        return entry is not None and self.absolute_path(entry).is_file()

    def record(self, entry: ManifestEntry) -> None:
        """Add or replace one entry, then save."""
        self._entries[entry.doc_date] = entry
        self.save()


# --------------------------------------------------------------------------- #
# Polite client
# --------------------------------------------------------------------------- #
class RateLimiter:
    """Keep at least ``min_delay`` seconds between two requests."""

    def __init__(
        self,
        min_delay: float,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.min_delay = max(min_delay, 0.0)
        self._clock = clock
        self._sleep = sleep
        self._last: float | None = None

    async def wait(self) -> None:
        """Return at once on the first call, then wait out the remaining delay."""
        now = self._clock()
        if self._last is not None and self.min_delay > 0:
            remaining = self.min_delay - (now - self._last)
            if remaining > 0:
                await self._sleep(remaining)
                now = self._clock()
        self._last = now


@dataclass(frozen=True, slots=True)
class FetchResult:
    """What happened to one date."""

    doc_date: date
    url: str
    status: FetchStatus
    path: Path | None = None
    size_bytes: int = 0


class DaPriceFetcher:
    """Download daily price PDFs into the local cache, one request at a time."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        client: httpx.AsyncClient | None = None,
        manifest: Manifest | None = None,
        limiter: RateLimiter | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.settings = settings or get_settings()
        self.cache_dir = self.settings.price_cache_dir
        self.manifest = manifest or Manifest(
            self.settings.manifest_path, data_dir=self.settings.data_dir
        )
        self._sleep = sleep
        self._limiter = limiter or RateLimiter(self.settings.crawl_min_delay_seconds, sleep=sleep)
        self._client = client
        self._requests = 0

    @property
    def headers(self) -> dict[str, str]:
        """Headers sent on every request. The User-Agent names this project."""
        return {"User-Agent": self.settings.user_agent, "Accept": "application/pdf"}

    @property
    def requests_made(self) -> int:
        """Count of HTTP requests this fetcher sent."""
        return self._requests

    @asynccontextmanager
    async def session(self) -> AsyncIterator[httpx.AsyncClient]:
        """Yield the injected client, or one built with polite timeouts and headers."""
        if self._client is not None:
            yield self._client
            return
        async with httpx.AsyncClient(
            timeout=self.settings.crawl_timeout_seconds,
            headers={"User-Agent": self.settings.user_agent},
            follow_redirects=True,
        ) as client:
            yield client

    # -- public API --------------------------------------------------------- #
    def cached(self, day: date) -> FetchResult | None:
        """Return a result for a date already in the cache, else None."""
        entry = self.manifest.get(day)
        if entry is None:
            return None
        path = self.manifest.absolute_path(entry)
        if not path.is_file():
            return None
        return FetchResult(day, entry.url, "cached", path=path, size_bytes=entry.size_bytes)

    async def discover(self) -> list[DaPriceDocument]:
        """Read the index page and return the dated PDFs, newest first."""
        async with self.session() as client:
            return await self._discover(client)

    async def fetch(self, days: Sequence[date]) -> list[FetchResult]:
        """Fetch each date by trying the date-pattern URLs in turn."""
        async with self.session() as client:
            results: list[FetchResult] = []
            for day in days:
                hit = self.cached(day)
                if hit is not None:
                    results.append(hit)
                    continue
                results.append(await self._fetch_day(client, day))
            return results

    async def fetch_documents(self, documents: Sequence[DaPriceDocument]) -> list[FetchResult]:
        """Fetch documents at known URLs, skipping dates already cached."""
        async with self.session() as client:
            results: list[FetchResult] = []
            for document in documents:
                hit = self.cached(document.doc_date)
                if hit is not None:
                    results.append(hit)
                    continue
                results.append(await self._attempt(client, document.doc_date, document.url))
            return results

    async def sync_from_index(
        self, *, limit: int | None = None, only: Collection[date] | None = None
    ) -> list[FetchResult]:
        """Fetch the newest PDFs listed on the index page, up to ``limit``.

        With ``only`` the fetcher downloads just those dates, at the URLs the
        index page lists. The CLI uses it to fetch the gold set for the gate.
        """
        async with self.session() as client:
            documents = await self._discover(client)
            if limit is not None:
                documents = documents[:limit]
            if only is not None:
                wanted = set(only)
                documents = [document for document in documents if document.doc_date in wanted]
            results: list[FetchResult] = []
            for document in documents:
                hit = self.cached(document.doc_date)
                results.append(hit or await self._attempt(client, document.doc_date, document.url))
            return results

    # -- internals ---------------------------------------------------------- #
    async def _discover(self, client: httpx.AsyncClient) -> list[DaPriceDocument]:
        response = await self._get(client, DA_PRICE_INDEX_URL)
        if response is None or response.status_code != httpx.codes.OK:
            LOGGER.error("cannot read the index page %s", DA_PRICE_INDEX_URL)
            return []
        return parse_index_html(response.text)

    async def _fetch_day(self, client: httpx.AsyncClient, day: date) -> FetchResult:
        last = FetchResult(day, "", "missing")
        for url in date_pattern_urls(day):
            result = await self._attempt(client, day, url)
            if result.status in {"fetched", "failed"}:
                return result
            last = result
        return last

    async def _attempt(self, client: httpx.AsyncClient, day: date, url: str) -> FetchResult:
        """Download one URL, retrying server errors. A 404 means "not this name"."""
        error = ""
        tries = self.settings.crawl_max_retries
        for attempt in range(1, tries + 1):
            response = await self._get(client, url)
            if response is None:
                error = "transport error"
            elif response.status_code == httpx.codes.NOT_FOUND:
                return FetchResult(day, url, "missing")
            elif response.status_code in {
                httpx.codes.TOO_MANY_REQUESTS,
                httpx.codes.INTERNAL_SERVER_ERROR,
                httpx.codes.BAD_GATEWAY,
                httpx.codes.SERVICE_UNAVAILABLE,
                httpx.codes.GATEWAY_TIMEOUT,
            }:
                error = f"HTTP {response.status_code}"
            elif response.status_code != httpx.codes.OK:
                LOGGER.warning("HTTP %d for %s", response.status_code, url)
                return FetchResult(day, url, "failed")
            else:
                return self._store(day, url, response)
            if attempt < self.settings.crawl_max_retries:
                pause = self.settings.crawl_backoff_seconds * attempt
                LOGGER.info("%s for %s, retrying in %.1fs", error, url, pause)
                await self._sleep(pause)
        LOGGER.error("giving up on %s after %d tries: %s", url, tries, error)
        return FetchResult(day, url, "failed")

    async def _get(self, client: httpx.AsyncClient, url: str) -> httpx.Response | None:
        """Send one rate-limited GET. Return None when the request fails."""
        await self._limiter.wait()
        self._requests += 1
        try:
            return await client.get(url)
        except httpx.HTTPError as exc:
            LOGGER.warning("request failed for %s: %s", url, exc)
            return None

    def _store(self, day: date, url: str, response: httpx.Response) -> FetchResult:
        """Write the PDF to the cache and add it to the manifest."""
        payload = response.content
        if not payload.startswith(b"%PDF"):
            LOGGER.warning("not a PDF, so ignored: %s", url)
            return FetchResult(day, url, "failed")
        path = self._write(day, payload)
        entry = ManifestEntry(
            doc_date=day,
            url=url,
            path=self.manifest.relative_path(path),
            sha256=hashlib.sha256(payload).hexdigest(),
            size_bytes=len(payload),
            content_type=response.headers.get("content-type", ""),
            fetched_at=datetime.now(UTC).isoformat(timespec="seconds"),
        )
        self.manifest.record(entry)
        LOGGER.info("saved %s (%d bytes)", path.name, len(payload))
        return FetchResult(day, url, "fetched", path=path, size_bytes=len(payload))

    def _cache_path(self, day: date) -> Path:
        return self.cache_dir / f"{day.isoformat()}.pdf"

    def _write(self, day: date, payload: bytes) -> Path:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        path = self._cache_path(day)
        temporary = path.with_name(f"{path.name}.tmp")
        temporary.write_bytes(payload)
        temporary.replace(path)
        return path


# --------------------------------------------------------------------------- #
# Command line
# --------------------------------------------------------------------------- #
def _recent_days(count: int, *, today: date | None = None) -> list[date]:
    """Return the last ``count`` dates, newest first, ending yesterday."""
    end = (today or date.today()) - timedelta(days=1)
    return [end - timedelta(days=offset) for offset in range(count)]


def gold_da_dates(data_dir: Path) -> list[date]:
    """Return the DA document dates listed in the committed gold set, oldest first."""
    path = data_dir / "gold" / "documents.csv"
    if not path.is_file():
        return []
    with path.open(encoding="utf-8", newline="") as handle:
        days = [
            date.fromisoformat(raw["doc_id"].strip())
            for raw in csv.DictReader(handle)
            if raw["source"].strip() == "da"
        ]
    return sorted(set(days))


def main(argv: Sequence[str] | None = None) -> int:
    """Run the fetcher from the command line."""
    parser = argparse.ArgumentParser(
        prog="python -m palengke.ingest.da_prices",
        description="Download DA daily price PDFs into the local cache.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=7,
        help="How many of the newest PDFs to sync from the index page (default: 7).",
    )
    parser.add_argument(
        "--days",
        type=int,
        help="Try date-pattern URLs for this many recent days, instead of the index page.",
    )
    parser.add_argument("--date", help="Fetch one date, for example 2026-11-30.")
    parser.add_argument(
        "--gold",
        action="store_true",
        help="Fetch only the DA PDFs named in the committed gold set (data/gold/documents.csv).",
    )
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        return asyncio.run(_run(args))
    except KeyboardInterrupt:
        return 130


async def _run(args: argparse.Namespace) -> int:
    settings = get_settings()
    fetcher = DaPriceFetcher(settings)
    if args.date:
        results = await fetcher.fetch([date.fromisoformat(args.date)])
    elif args.days:
        results = await fetcher.fetch(_recent_days(args.days))
    elif args.gold:
        days = gold_da_dates(settings.data_dir)
        if not days:
            print("no gold documents found in data/gold/documents.csv")
            return 1
        results = await fetcher.sync_from_index(only=days)
        missing = sorted(set(days) - {result.doc_date for result in results})
        if missing:
            print(f"not listed on the index page: {', '.join(d.isoformat() for d in missing)}")
    else:
        results = await fetcher.sync_from_index(limit=args.limit)

    for result in results:
        size = f"{result.size_bytes / 1024:.0f} KB" if result.size_bytes else "-"
        print(f"{result.doc_date} {result.status:<8} {size:>7}  {result.url}")

    failed = [result for result in results if result.status == "failed"]
    print(
        f"\n{len(results)} dates: "
        f"{sum(r.status == 'fetched' for r in results)} fetched, "
        f"{sum(r.status == 'cached' for r in results)} cached, "
        f"{sum(r.status == 'missing' for r in results)} missing, "
        f"{len(failed)} failed. "
        f"Manifest has {len(fetcher.manifest)} entries. "
        f"{fetcher.requests_made} requests."
    )
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
