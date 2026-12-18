"""Fetch the DTI Suggested Retail Price (SRP) bulletin PDFs, politely.

The DTI posts SRP bulletins as large A3 posters on its public S3 bucket under
``e-Presyo/SRP Basic Necessities and Prime Commodities/``. There is no stable
index page, so this module keeps a short catalog of the three newest bulletins
with their exact public PDF links.

Downloaded files go to ``data/raw/dti/<filename>.pdf``. A second run makes no
request for a file that is already cached.

The source is a public government publication. Send a real User-Agent, keep the
delay between requests, and attribute the Department of Trade and Industry.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import httpx

from palengke.config import Settings, get_settings
from palengke.ingest.da_prices import RateLimiter

LOGGER = logging.getLogger(__name__)

DTI_SRP_LISTING_URL = "https://dtiwebfiles.s3-ap-southeast-1.amazonaws.com/"
"""Public S3 bucket that holds the e-Presyo SRP bulletins."""

FetchStatus = Literal["fetched", "cached", "failed"]


@dataclass(frozen=True, slots=True)
class SrpBulletinSpec:
    """One DTI SRP bulletin: its stable id, public link and cache file name."""

    bulletin_id: str
    url: str
    filename: str


SRP_BULLETINS: tuple[SrpBulletinSpec, ...] = (
    SrpBulletinSpec(
        bulletin_id="dti-srp-2026-05-11",
        url=(
            "https://dtiwebfiles.s3-ap-southeast-1.amazonaws.com/e-Presyo/"
            "SRP%20Basic%20Necessities%20and%20Prime%20Commodities/2026/"
            "BNPC%20SRP%20BULLETIN.11%20MAY%202026.0010.PSU%20%5BCLEAN%20A3-final%5D.pdf"
        ),
        filename="BNPC SRP BULLETIN.11 MAY 2026.0010.PSU [CLEAN A3-final].pdf",
    ),
    SrpBulletinSpec(
        bulletin_id="dti-srp-2026-02-02-extended",
        # The file is named "01 FEBRUARY 2025" but its text says effective
        # 02 February 2026 until 10 May 2026. Its rows equal the 02 February
        # 2026 bulletin, so this copy only extends the end date.
        url=(
            "https://dtiwebfiles.s3-ap-southeast-1.amazonaws.com/e-Presyo/"
            "SRP%20Basic%20Necessities%20and%20Prime%20Commodities/2025/"
            "BNPC%20SRP%20BULLETIN%2001%20FEBRUARY%202025.002.pdf"
        ),
        filename="BNPC SRP BULLETIN 01 FEBRUARY 2025.002.pdf",
    ),
    SrpBulletinSpec(
        bulletin_id="dti-srp-2026-02-02",
        url=(
            "https://dtiwebfiles.s3-ap-southeast-1.amazonaws.com/e-Presyo/"
            "SRP%20Basic%20Necessities%20and%20Prime%20Commodities/2025/"
            "BNPC%20SRP%20BULLETIN.FEBRUARY%202026.FINAL_FINAL%202.pdf"
        ),
        filename="BNPC SRP BULLETIN.FEBRUARY 2026.FINAL_FINAL 2.pdf",
    ),
)


def spec_for_filename(filename: str) -> SrpBulletinSpec | None:
    """Return the catalog entry for a cache file name, if it is one we track."""
    for spec in SRP_BULLETINS:
        if spec.filename == filename:
            return spec
    return None


@dataclass(frozen=True, slots=True)
class SrpFetchResult:
    """What happened to one bulletin."""

    bulletin_id: str
    url: str
    status: FetchStatus
    path: Path | None = None
    size_bytes: int = 0


class DtiSrpFetcher:
    """Download the catalog SRP bulletins into the local cache, one at a time."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        client: httpx.AsyncClient | None = None,
        limiter: RateLimiter | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.settings = settings or get_settings()
        self.cache_dir = self.settings.dti_cache_dir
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

    def cache_path(self, spec: SrpBulletinSpec) -> Path:
        """Cache file for one bulletin."""
        return self.cache_dir / spec.filename

    def cached(self, spec: SrpBulletinSpec) -> SrpFetchResult | None:
        """Return a result for a bulletin already cached, else None."""
        path = self.cache_path(spec)
        if not path.is_file():
            return None
        return SrpFetchResult(
            spec.bulletin_id, spec.url, "cached", path=path, size_bytes=path.stat().st_size
        )

    async def fetch_all(
        self, bulletins: Sequence[SrpBulletinSpec] = SRP_BULLETINS
    ) -> list[SrpFetchResult]:
        """Fetch every catalog bulletin that is not cached yet."""
        async with self.session() as client:
            results: list[SrpFetchResult] = []
            for spec in bulletins:
                hit = self.cached(spec)
                results.append(hit or await self._attempt(client, spec))
            return results

    async def _attempt(self, client: httpx.AsyncClient, spec: SrpBulletinSpec) -> SrpFetchResult:
        await self._limiter.wait()
        self._requests += 1
        try:
            response = await client.get(spec.url, headers=self.headers)
        except httpx.HTTPError as exc:
            LOGGER.warning("request failed for %s: %s", spec.url, exc)
            return SrpFetchResult(spec.bulletin_id, spec.url, "failed")
        if response.status_code != httpx.codes.OK:
            LOGGER.warning("HTTP %d for %s", response.status_code, spec.url)
            return SrpFetchResult(spec.bulletin_id, spec.url, "failed")
        payload = response.content
        if not payload.startswith(b"%PDF"):
            LOGGER.warning("not a PDF, so ignored: %s", spec.url)
            return SrpFetchResult(spec.bulletin_id, spec.url, "failed")
        path = self._write(spec, payload)
        LOGGER.info("saved %s (%d bytes)", path.name, len(payload))
        return SrpFetchResult(
            spec.bulletin_id, spec.url, "fetched", path=path, size_bytes=len(payload)
        )

    def _write(self, spec: SrpBulletinSpec, payload: bytes) -> Path:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        path = self.cache_path(spec)
        temporary = path.with_name(f"{path.name}.tmp")
        temporary.write_bytes(payload)
        temporary.replace(path)
        return path


def main(argv: Sequence[str] | None = None) -> int:
    """Run the fetcher from the command line."""
    parser = argparse.ArgumentParser(
        prog="python -m palengke.ingest.dti_srp",
        description="Download the catalog DTI SRP bulletin PDFs into the local cache.",
    )
    parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        return asyncio.run(_run())
    except KeyboardInterrupt:
        return 130


async def _run() -> int:
    fetcher = DtiSrpFetcher(get_settings())
    results = await fetcher.fetch_all()

    for result in results:
        size = f"{result.size_bytes / 1024:.0f} KB" if result.size_bytes else "-"
        print(f"{result.bulletin_id:<32} {result.status:<8} {size:>7}  {result.url}")

    failed = [result for result in results if result.status == "failed"]
    print(
        f"\n{len(results)} bulletins: "
        f"{sum(r.status == 'fetched' for r in results)} fetched, "
        f"{sum(r.status == 'cached' for r in results)} cached, "
        f"{len(failed)} failed. "
        f"{fetcher.requests_made} requests."
    )
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
