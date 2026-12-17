"""Fetch monthly retail prices from the PSA OpenSTAT PXWeb API.

The Philippine Statistics Authority publishes the Retail Price Survey in
OpenSTAT, a PXWeb database. Each table covers one commodity group (cereals,
rootcrops, condiments, vegetables) for every region and province, every year
since 1990, and every month.

This module:

* fetches the table metadata (GET ``<table>.px``) and takes the real codes for
  the commodity, the geolocation, the year and the period;
* posts one JSON-stat query per table for the 8 commodities in ``SERIES``;
* turns the flat JSON-stat answer into typed monthly rows;
* caches every response under ``data/raw/psa`` so a second run makes no request.

The data belongs to PSA. Keep the delay between requests and attribute the
Philippine Statistics Authority.

Run it from the command line:

    python -m palengke.ingest.psa_openstat --since 2015
"""

from __future__ import annotations

import argparse
import asyncio
import calendar
import hashlib
import json
import logging
import sys
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import httpx

from palengke.config import Settings, get_settings
from palengke.ingest.da_prices import RateLimiter
from palengke.warehouse.duckdb_store import DuckDbPriceStore

LOGGER = logging.getLogger(__name__)

PSA_API_BASE = "https://openstat.psa.gov.ph/PXWeb/api/v1/en/DB/2M/RP"
"""PXWeb API root for the Retail Price Survey tables."""

PSA_TABLE_PAGE_BASE = "https://openstat.psa.gov.ph/PXWeb/pxweb/en/DB/DB__2M__RP"
"""Public table page, kept as the source link on every row."""

MONTHS: dict[str, int] = {
    name.lower(): number for number, name in enumerate(calendar.month_name) if name
}
"""Month name to number, for example ``january`` to ``1``."""


# --------------------------------------------------------------------------- #
# What we fetch
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class PsaSeries:
    """One commodity we follow, and where it lives in OpenSTAT."""

    table_id: str
    category: str
    commodity_id: str
    commodity_code: str
    commodity_name: str


SERIES: tuple[PsaSeries, ...] = (
    PsaSeries("0042M4ARP01", "cereals", "rice_regular_milled", "3", "Regular Milled Rice (RMR)"),
    PsaSeries("0042M4ARP01", "cereals", "rice_well_milled", "2", "Well Milled Rice (WMR)"),
    PsaSeries("0042M4ARP01", "cereals", "corn_yellow", "4", "Corngrain Yellow"),
    PsaSeries("0042M4ARP02", "rootcrops", "carrots", "0", "Carrots"),
    PsaSeries("0042M4ARP04", "condiments", "garlic", "0", "Garlic"),
    PsaSeries("0042M4ARP05", "fruit_vegetables", "ampalaya", "0", "Ampalaya [Bitter gourd]"),
    PsaSeries("0042M4ARP05", "fruit_vegetables", "eggplant", "2", "Eggplant long, purple"),
    PsaSeries("0042M4ARP06", "leafy_vegetables", "cabbage", "0", "Cabbage"),
)
"""The 8 commodities for the v1 warehouse, across 5 OpenSTAT tables."""

GEOLOCATIONS: tuple[str, ...] = ("00", "13", "04")
"""Philippines, National Capital Region, Region IV-A (CALABARZON)."""


def table_page_url(table_id: str) -> str:
    """Return the public PXWeb page for a table, used as the source link."""
    return f"{PSA_TABLE_PAGE_BASE}/{table_id}.px"


def series_for_table(table_id: str) -> tuple[PsaSeries, ...]:
    """Return every commodity we follow in one table, in SERIES order."""
    return tuple(series for series in SERIES if series.table_id == table_id)


def tables() -> list[str]:
    """Return the distinct table ids we query, in first-seen order."""
    seen: list[str] = []
    for series in SERIES:
        if series.table_id not in seen:
            seen.append(series.table_id)
    return seen


# --------------------------------------------------------------------------- #
# Rows
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class PsaPriceRow:
    """One monthly retail price for one commodity and one geolocation."""

    table_id: str
    category: str
    commodity_id: str
    commodity: str
    geolocation_code: str
    geolocation: str
    year: int
    month: int
    period: date
    price_php: Decimal | None
    price_status: str
    source_url: str


# --------------------------------------------------------------------------- #
# Metadata and query payloads
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class PsaVariable:
    """One dimension of a PXWeb table, with codes and their printed labels."""

    code: str
    text: str
    values: tuple[str, ...]
    labels: tuple[str, ...]

    def label(self, value: str) -> str | None:
        """Return the printed label for a code, or None when unknown."""
        try:
            return self.labels[self.values.index(value)]
        except ValueError:
            return None


def parse_metadata(payload: dict[str, Any]) -> dict[str, PsaVariable]:
    """Read the variable list from a PXWeb table metadata answer."""
    variables: dict[str, PsaVariable] = {}
    for raw in payload.get("variables", []):
        if not isinstance(raw, dict):
            continue
        code = str(raw.get("code", ""))
        if not code:
            continue
        variables[code] = PsaVariable(
            code=code,
            text=str(raw.get("text", code)),
            values=tuple(str(value) for value in raw.get("values", [])),
            labels=tuple(str(label) for label in raw.get("valueTexts", [])),
        )
    return variables


def monthly_period_codes(period: PsaVariable) -> list[str]:
    """Return the period codes for January to December, not Annual."""
    codes: list[str] = []
    for code, label in zip(period.values, period.labels, strict=False):
        if label.strip().lower() in MONTHS:
            codes.append(code)
    return codes


def year_codes(year: PsaVariable, *, since: int | None = None) -> list[str]:
    """Return the year codes to ask for, optionally from ``since`` onwards."""
    codes: list[str] = []
    for code, label in zip(year.values, year.labels, strict=False):
        try:
            value = int(label.strip())
        except ValueError:
            continue
        if since is None or value >= since:
            codes.append(code)
    return codes


def build_query(
    *,
    commodity_codes: Sequence[str],
    geolocation_codes: Sequence[str],
    year_codes: Sequence[str],
    period_codes: Sequence[str],
) -> dict[str, Any]:
    """Build the PXWeb POST body that asks for a JSON-stat table.

    The format is the older ``json-stat`` answer, wrapped in ``dataset``. The
    live server answers ``json-stat2`` with a single dummy value (``[1.0]``)
    for these tables on 2026-12-17, so we ask for the format that works.
    """
    return {
        "query": [
            {
                "code": "Geolocation",
                "selection": {"filter": "item", "values": list(geolocation_codes)},
            },
            {
                "code": "Commodity",
                "selection": {"filter": "item", "values": list(commodity_codes)},
            },
            {"code": "Year", "selection": {"filter": "item", "values": list(year_codes)}},
            {"code": "Period", "selection": {"filter": "item", "values": list(period_codes)}},
        ],
        "response": {"format": "json-stat"},
    }


# --------------------------------------------------------------------------- #
# JSON-stat2 answer
# --------------------------------------------------------------------------- #
def _category_index(dimension: dict[str, Any]) -> list[str]:
    """Return the dimension codes in their row order."""
    index = dimension.get("category", {}).get("index", {})
    if isinstance(index, dict):
        return [str(code) for code, _ in sorted(index.items(), key=lambda item: item[1])]
    return [str(code) for code in index]


def _category_labels(dimension: dict[str, Any]) -> dict[str, str]:
    labels = dimension.get("category", {}).get("label", {})
    if not isinstance(labels, dict):
        return {}
    return {str(code): str(text) for code, text in labels.items()}


def _parse_price(raw: Any) -> Decimal | None:
    if raw is None or isinstance(raw, bool) or raw == "":
        return None
    try:
        return Decimal(str(raw)).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return None


def _clean_geolocation(label: str) -> str:
    """Strip the PXWeb tree dots and keep the printed region name."""
    return label.lstrip(".").strip()


def parse_json_stat(
    payload: dict[str, Any],
    *,
    table_id: str,
    commodity_by_code: dict[str, PsaSeries],
    geolocations: Sequence[str] = GEOLOCATIONS,
) -> list[PsaPriceRow]:
    """Turn a flat JSON-stat answer into monthly rows.

    Accepts the ``json-stat`` shape (inside ``dataset``) and the ``json-stat2``
    shape. ``value`` is a flat list in row-major order over ``size``. Monthly
    periods become rows; the Annual period is skipped, because it is not a month.
    """
    dataset = payload.get("dataset")
    if not isinstance(dataset, dict):
        dataset = payload
    dimensions = dataset.get("dimension")
    values = dataset.get("value")
    if not isinstance(dimensions, dict) or not isinstance(values, list):
        return []
    # The live json-stat answer nests id and size inside ``dimension``; the
    # json-stat2 shape puts them beside it. Read either place.
    raw_ids = dataset.get("id") or dimensions.get("id")
    if isinstance(raw_ids, list) and raw_ids:
        ids = [str(dim) for dim in raw_ids]
    else:
        ids = [str(key) for key, value in dimensions.items() if isinstance(value, dict)]
    raw_sizes = dataset.get("size") or dimensions.get("size")
    if isinstance(raw_sizes, list) and raw_sizes:
        sizes = [int(size) for size in raw_sizes]
    else:
        sizes = [
            len(_category_index(dimension))
            for dimension in (dimensions.get(code, {}) for code in ids)
            if isinstance(dimension, dict)
        ]
    if len(ids) != len(sizes) or len(sizes) == 0:
        return []

    axes: list[list[str]] = []
    label_maps: list[dict[str, str]] = []
    for code in ids:
        dimension = dimensions.get(code, {})
        axes.append(_category_index(dimension))
        label_maps.append(_category_labels(dimension))
    position = {code: offset for offset, code in enumerate(ids)}
    if not {"Geolocation", "Commodity", "Year", "Period"} <= set(position):
        return []

    rows: list[PsaPriceRow] = []
    # Strides for a row-major flat list.
    strides = [1] * len(sizes)
    for offset in range(len(sizes) - 2, -1, -1):
        strides[offset] = strides[offset + 1] * sizes[offset + 1]
    total = 1
    for size in sizes:
        total *= size

    for flat_index in range(min(total, len(values))):
        coords: list[str] = []
        remainder = flat_index
        for offset, stride in enumerate(strides):
            size = sizes[offset]
            coords.append(axes[offset][(remainder // stride) % size])

        geo_code = coords[position["Geolocation"]]
        if geo_code not in geolocations:
            continue
        commodity_code = coords[position["Commodity"]]
        series = commodity_by_code.get(commodity_code)
        if series is None:
            continue
        year_label = label_maps[position["Year"]].get(coords[position["Year"]], "")
        period_label = label_maps[position["Period"]].get(coords[position["Period"]], "")
        month = MONTHS.get(period_label.strip().lower())
        if month is None:
            continue
        try:
            year = int(year_label)
        except ValueError:
            continue

        price = _parse_price(values[flat_index])
        rows.append(
            PsaPriceRow(
                table_id=table_id,
                category=series.category,
                commodity_id=series.commodity_id,
                commodity=series.commodity_name,
                geolocation_code=geo_code,
                geolocation=_clean_geolocation(
                    label_maps[position["Geolocation"]].get(geo_code, geo_code)
                ),
                year=year,
                month=month,
                period=date(year, month, 1),
                price_php=price,
                price_status="observed" if price is not None else "missing",
                source_url=table_page_url(table_id),
            )
        )
    return rows


# --------------------------------------------------------------------------- #
# Polite client
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class PsaFetchResult:
    """What one table fetch gave back."""

    table_id: str
    rows: tuple[PsaPriceRow, ...]
    from_cache: bool = False
    error: str | None = None


class PsaOpenStatClient:
    """Fetch monthly PSA retail prices into the local cache, one request at a time."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        client: httpx.AsyncClient | None = None,
        limiter: RateLimiter | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        api_base: str = PSA_API_BASE,
    ) -> None:
        self.settings = settings or get_settings()
        self.cache_dir = self.settings.psa_cache_dir
        self.api_base = api_base.rstrip("/")
        self._sleep = sleep
        self._limiter = limiter or RateLimiter(self.settings.crawl_min_delay_seconds, sleep=sleep)
        self._client = client
        self._requests = 0

    @property
    def headers(self) -> dict[str, str]:
        return {"User-Agent": self.settings.user_agent, "Accept": "application/json"}

    @property
    def requests_made(self) -> int:
        """Count of HTTP requests this client sent. Cache hits do not count."""
        return self._requests

    @asynccontextmanager
    async def session(self) -> AsyncIterator[httpx.AsyncClient]:
        if self._client is not None:
            yield self._client
            return
        async with httpx.AsyncClient(
            timeout=self.settings.crawl_timeout_seconds,
            headers={"User-Agent": self.settings.user_agent},
            follow_redirects=True,
        ) as client:
            yield client

    # -- cache -------------------------------------------------------------- #
    def _cache_file(self, name: str) -> Path:
        return self.cache_dir / name

    def _read_cache(self, name: str) -> dict[str, Any] | None:
        path = self._cache_file(name)
        if not path.is_file():
            return None
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        return raw if isinstance(raw, dict) else None

    def _write_cache(self, name: str, payload: dict[str, Any]) -> None:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        path = self._cache_file(name)
        temporary = path.with_name(f"{path.name}.tmp")
        temporary.write_text(json.dumps(payload), encoding="utf-8")
        temporary.replace(path)

    # -- requests ----------------------------------------------------------- #
    async def _post_json(
        self, client: httpx.AsyncClient, url: str, payload: dict[str, Any]
    ) -> dict[str, Any] | None:
        await self._limiter.wait()
        self._requests += 1
        try:
            response = await client.post(url, json=payload, headers=self.headers)
        except httpx.HTTPError as exc:
            LOGGER.warning("request failed for %s: %s", url, exc)
            return None
        if response.status_code != httpx.codes.OK:
            LOGGER.warning("HTTP %d for %s", response.status_code, url)
            return None
        try:
            data = response.json()
        except ValueError:
            LOGGER.warning("response is not JSON: %s", url)
            return None
        return data if isinstance(data, dict) else None

    async def _get_json(self, client: httpx.AsyncClient, url: str) -> dict[str, Any] | None:
        await self._limiter.wait()
        self._requests += 1
        try:
            response = await client.get(url, headers=self.headers)
        except httpx.HTTPError as exc:
            LOGGER.warning("request failed for %s: %s", url, exc)
            return None
        if response.status_code != httpx.codes.OK:
            LOGGER.warning("HTTP %d for %s", response.status_code, url)
            return None
        try:
            data = response.json()
        except ValueError:
            LOGGER.warning("response is not JSON: %s", url)
            return None
        return data if isinstance(data, dict) else None

    # -- public API --------------------------------------------------------- #
    async def metadata(self, client: httpx.AsyncClient, table_id: str) -> dict[str, PsaVariable]:
        """Load table metadata, from cache when it was fetched before."""
        name = f"{table_id}.meta.json"
        cached = self._read_cache(name)
        if cached is not None:
            return parse_metadata(cached)
        payload = await self._get_json(client, f"{self.api_base}/{table_id}.px")
        if payload is None:
            return {}
        self._write_cache(name, payload)
        return parse_metadata(payload)

    async def fetch_table(
        self, client: httpx.AsyncClient, table_id: str, *, since: int | None = None
    ) -> PsaFetchResult:
        """Fetch the monthly series of every tracked commodity in one table."""
        variables = await self.metadata(client, table_id)
        missing = [
            code for code in ("Geolocation", "Commodity", "Year", "Period") if code not in variables
        ]
        if missing:
            return PsaFetchResult(table_id, (), error=f"metadata missing {', '.join(missing)}")

        members = series_for_table(table_id)
        by_code = {series.commodity_code: series for series in members}
        commodity_codes = [series.commodity_code for series in members]
        period_codes = monthly_period_codes(variables["Period"])
        years = year_codes(variables["Year"], since=since)
        if not commodity_codes or not period_codes or not years:
            return PsaFetchResult(table_id, (), error="no matching codes")

        query = build_query(
            commodity_codes=commodity_codes,
            geolocation_codes=GEOLOCATIONS,
            year_codes=years,
            period_codes=period_codes,
        )
        digest = hashlib.sha256(json.dumps(query, sort_keys=True).encode("utf-8")).hexdigest()[:12]
        name = f"{table_id}.query-{digest}.json"
        payload = self._read_cache(name)
        from_cache = payload is not None
        if payload is None:
            payload = await self._post_json(client, f"{self.api_base}/{table_id}.px", query)
            if payload is None:
                return PsaFetchResult(table_id, (), error="query failed")
            self._write_cache(name, payload)

        rows = parse_json_stat(payload, table_id=table_id, commodity_by_code=by_code)
        rows.sort(key=lambda row: (row.commodity_id, row.geolocation_code, row.period))
        return PsaFetchResult(table_id, tuple(rows), from_cache=from_cache)

    async def fetch_all(self, *, since: int | None = None) -> list[PsaFetchResult]:
        """Fetch every tracked table, keeping one request in flight at a time."""
        async with self.session() as client:
            results: list[PsaFetchResult] = []
            for table_id in tables():
                results.append(await self.fetch_table(client, table_id, since=since))
            return results

    async def fetch_rows(self, *, since: int | None = None) -> list[PsaPriceRow]:
        """Fetch every tracked table and return one flat list of rows."""
        results = await self.fetch_all(since=since)
        return [row for result in results for row in result.rows]


# --------------------------------------------------------------------------- #
# Command line
# --------------------------------------------------------------------------- #
def _summarize_rows(rows: Sequence[PsaPriceRow]) -> str:
    """One block per commodity, for the Philippines only, so a human can check."""
    lines: list[str] = []
    by_key: dict[tuple[str, str], list[PsaPriceRow]] = {}
    for row in rows:
        by_key.setdefault((row.table_id, row.commodity_id), []).append(row)
    for (table_id, commodity_id), items in sorted(by_key.items()):
        national = [row for row in items if row.geolocation_code == "00"]
        observed = [row for row in national if row.price_status == "observed"]
        if observed:
            latest = observed[-1]
            latest_text = f"{latest.period.isoformat()} = {latest.price_php}"
        else:
            latest_text = "no observed price"
        lines.append(
            f"{table_id}  {commodity_id:<20} rows={len(items):<5} "
            f"national={len(national):<4} ({len(observed)} with a price)  latest {latest_text}"
        )
    return "\n".join(lines)


def _run_sync(results: Sequence[PsaFetchResult], *, since: int | None) -> int:
    """Store the fetched rows in DuckDB and print a short report."""
    settings = get_settings()
    rows = [row for result in results for row in result.rows]
    failures = [result for result in results if result.error]

    store = DuckDbPriceStore(settings.warehouse_path)
    store.ensure_schema()
    written = store.upsert_psa_rows(rows)

    print(f"tables: {len(results)}, rows: {len(rows)}, written: {written}, since: {since or 'all'}")
    print(_summarize_rows(rows))
    for result in failures:
        print(f"FAILED {result.table_id}: {result.error}")
    return 1 if failures or not rows else 0


async def _run(args: argparse.Namespace) -> int:
    client = PsaOpenStatClient(get_settings())
    results = await client.fetch_all(since=args.since)
    rows = [row for result in results for row in result.rows]
    print(f"{len(rows)} rows from {len(results)} tables, {client.requests_made} requests")
    return _run_sync(results, since=args.since)


def main(argv: Sequence[str] | None = None) -> int:
    """Command line entry point."""
    parser = argparse.ArgumentParser(
        prog="python -m palengke.ingest.psa_openstat",
        description="Fetch PSA OpenSTAT monthly retail prices into DuckDB.",
    )
    parser.add_argument(
        "--since",
        type=int,
        default=None,
        help="First year to fetch, for example 2015. Default: every year in the table.",
    )
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        return asyncio.run(_run(args))
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
