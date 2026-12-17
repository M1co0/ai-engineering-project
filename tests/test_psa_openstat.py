"""Tests for the PSA OpenSTAT client and the DuckDB price store."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

import httpx
import pytest

from palengke.config import Settings
from palengke.ingest import psa_openstat as psa
from palengke.ingest.psa_openstat import (
    GEOLOCATIONS,
    SERIES,
    PsaOpenStatClient,
    PsaPriceRow,
    build_query,
    monthly_period_codes,
    parse_json_stat,
    parse_metadata,
    series_for_table,
    tables,
    year_codes,
)
from palengke.warehouse.duckdb_store import DuckDbPriceStore

META = {
    "title": "Test table",
    "variables": [
        {
            "code": "Geolocation",
            "text": "Geolocation",
            "values": ["00", "13", "04"],
            "valueTexts": ["PHILIPPINES", "..NATIONAL CAPITAL REGION (NCR)", "..REGION IV-A"],
        },
        {
            "code": "Commodity",
            "text": "Commodity",
            "values": ["2", "3"],
            "valueTexts": ["Well Milled Rice (WMR)", "Regular Milled Rice (RMR)"],
        },
        {
            "code": "Year",
            "text": "Year",
            "values": ["0", "1"],
            "valueTexts": ["2020", "2021"],
        },
        {
            "code": "Period",
            "text": "Period",
            "values": ["0", "1", "11", "12"],
            "valueTexts": ["January", "February", "December", "Annual"],
        },
    ],
}


def dataset(values: list[object], *, years: list[str] | None = None) -> dict[str, object]:
    """Build a small JSON-stat2 answer with the same dimensions as META."""
    year_codes_ = years or ["0", "1"]
    year_labels = {"0": "2020", "1": "2021"}
    periods = ["January", "February", "December", "Annual"]
    return {
        "dataset": {
            # The live server nests id and size inside dimension.
            "dimension": {
                "id": ["Geolocation", "Commodity", "Year", "Period"],
                "size": [3, 2, len(year_codes_), len(periods)],
                "Geolocation": {
                    "category": {
                        "index": {"00": 0, "13": 1, "04": 2},
                        "label": {
                            "00": "PHILIPPINES",
                            "13": "..NATIONAL CAPITAL REGION (NCR)",
                            "04": "..REGION IV-A",
                        },
                    }
                },
                "Commodity": {
                    "category": {
                        "index": {"3": 0, "2": 1},
                        "label": {"3": "Regular Milled Rice (RMR)", "2": "Well Milled Rice (WMR)"},
                    }
                },
                "Year": {
                    "category": {
                        "index": dict(zip(year_codes_, range(len(year_codes_)), strict=True)),
                        "label": {code: year_labels[code] for code in year_codes_},
                    }
                },
                "Period": {
                    "category": {
                        "index": {"0": 0, "1": 1, "11": 2, "12": 3},
                        "label": {
                            "0": "January",
                            "1": "February",
                            "11": "December",
                            "12": "Annual",
                        },
                    }
                },
            },
            "value": values,
        }
    }


def make_settings(tmp_path: Path) -> Settings:
    return Settings(
        data_dir=tmp_path,
        crawl_min_delay_seconds=0.0,
        crawl_backoff_seconds=0.0,
    )


def make_client(handler: httpx.MockTransport) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=handler)


# --------------------------------------------------------------------------- #
# Series selection
# --------------------------------------------------------------------------- #
def test_eight_commodities_across_five_tables() -> None:
    assert len(SERIES) == 8
    assert len({series.commodity_id for series in SERIES}) == 8
    assert tables() == [
        "0042M4ARP01",
        "0042M4ARP02",
        "0042M4ARP04",
        "0042M4ARP05",
        "0042M4ARP06",
    ]
    assert [series.commodity_id for series in series_for_table("0042M4ARP05")] == [
        "ampalaya",
        "eggplant",
    ]


def test_every_commodity_code_exists_in_its_live_table_shape() -> None:
    # The codes come from the metadata read on 2026-12-17. This guards against a
    # typo in the curated table even without network access.
    expected = {
        "0042M4ARP01": {"3", "2", "4"},
        "0042M4ARP02": {"0"},
        "0042M4ARP04": {"0"},
        "0042M4ARP05": {"0", "2"},
        "0042M4ARP06": {"0"},
    }
    for table_id, codes in expected.items():
        assert {series.commodity_code for series in series_for_table(table_id)} == codes


# --------------------------------------------------------------------------- #
# Metadata and query
# --------------------------------------------------------------------------- #
def test_parse_metadata_reads_codes_and_labels() -> None:
    variables = parse_metadata(META)

    assert variables["Commodity"].label("3") == "Regular Milled Rice (RMR)"
    assert variables["Commodity"].label("99") is None
    assert variables["Year"].values == ("0", "1")


def test_monthly_period_codes_skip_annual() -> None:
    variables = parse_metadata(META)

    assert monthly_period_codes(variables["Period"]) == ["0", "1", "11"]


def test_year_codes_honour_since() -> None:
    variables = parse_metadata(META)

    assert year_codes(variables["Year"]) == ["0", "1"]
    assert year_codes(variables["Year"], since=2021) == ["1"]
    assert year_codes(variables["Year"], since=2025) == []


def test_build_query_asks_for_json_stat() -> None:
    query = build_query(
        commodity_codes=["3"],
        geolocation_codes=["00"],
        year_codes=["1"],
        period_codes=["0", "1"],
    )

    # json-stat2 returns a dummy [1.0] on the live server, so we ask for json-stat.
    assert query["response"] == {"format": "json-stat"}
    codes = [item["code"] for item in query["query"]]
    assert codes == ["Geolocation", "Commodity", "Year", "Period"]
    assert query["query"][1]["selection"] == {"filter": "item", "values": ["3"]}


# --------------------------------------------------------------------------- #
# JSON-stat2 parsing
# --------------------------------------------------------------------------- #
def _rice_series() -> psa.PsaSeries:
    return SERIES[0]


def test_parse_json_stat_maps_flat_values_to_months() -> None:
    # 3 geolocations x 2 commodities x 2 years x 4 periods = 48 cells.
    # Fill with a unique value per cell so a wrong index shows at once.
    values: list[object] = []
    for geo in range(3):
        for _commodity in range(2):
            for year in range(2):
                for period in range(4):
                    if period == 3:  # Annual, skipped
                        values.append(None)
                    else:
                        values.append(10 * geo + year + period / 100)

    rows = parse_json_stat(
        dataset(values),
        table_id="0042M4ARP01",
        commodity_by_code={_rice_series().commodity_code: _rice_series()},
    )

    # Only commodity code "3" is tracked; 3 geos x 2 years x 3 months.
    assert len(rows) == 18
    first = rows[0]
    assert first.commodity_id == "rice_regular_milled"
    assert first.geolocation_code == "00"
    assert first.geolocation == "PHILIPPINES"
    assert first.period == date(2020, 1, 1)
    assert first.year == 2020 and first.month == 1
    assert first.price_php == Decimal("0.00")
    assert first.price_status == "observed"
    assert first.source_url.endswith("0042M4ARP01.px")

    ncr = next(
        row for row in rows if row.geolocation_code == "13" and row.period == date(2020, 1, 1)
    )
    assert ncr.geolocation == "NATIONAL CAPITAL REGION (NCR)"
    assert ncr.price_php == Decimal("10.00")


def test_parse_json_stat_keeps_a_missing_month() -> None:
    values: list[object] = [None] * (3 * 2 * 2 * 4)
    values[2] = 42.5  # geo 00, commodity 3, year 2020, period 2 = December
    rows = parse_json_stat(
        dataset(values),
        table_id="0042M4ARP01",
        commodity_by_code={_rice_series().commodity_code: _rice_series()},
    )

    assert len(rows) == 18
    observed = [row for row in rows if row.price_status == "observed"]
    assert len(observed) == 1
    assert observed[0].period == date(2020, 12, 1)
    assert observed[0].price_php == Decimal("42.50")
    missing = next(row for row in rows if row.period == date(2020, 1, 1))
    assert missing.price_php is None
    assert missing.price_status == "missing"


def test_parse_json_stat_ignores_untracked_geolocations() -> None:
    values: list[object] = [1.0] * (3 * 2 * 2 * 4)
    rows = parse_json_stat(
        dataset(values),
        table_id="0042M4ARP01",
        commodity_by_code={_rice_series().commodity_code: _rice_series()},
        geolocations=("00",),
    )
    assert {row.geolocation_code for row in rows} == {"00"}
    assert len(rows) == 6


def test_parse_json_stat_rejects_a_non_dataset_answer() -> None:
    assert parse_json_stat({"class": "error"}, table_id="x", commodity_by_code={}) == []
    assert parse_json_stat({"dataset": {"value": [1.0]}}, table_id="x", commodity_by_code={}) == []


# --------------------------------------------------------------------------- #
# Client
# --------------------------------------------------------------------------- #
def _router(meta: dict[str, object], answer: dict[str, object]) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json=meta)
        return httpx.Response(200, json=answer)

    return httpx.MockTransport(handler)


@pytest.mark.asyncio
async def test_fetch_table_posts_one_query_and_caches_it(tmp_path: Path) -> None:
    values: list[object] = [None] * (3 * 2 * 2 * 4)
    for index in range(len(values)):
        values[index] = 50.0
    transport = _router(META, dataset(values))

    settings = make_settings(tmp_path)
    client = PsaOpenStatClient(
        settings,
        client=make_client(transport),
        api_base="https://openstat.psa.gov.ph/PXWeb/api/v1/en/DB/2M/RP",
    )
    async with client.session() as http:
        first = await client.fetch_table(http, "0042M4ARP01")

    assert first.error is None
    assert not first.from_cache
    assert len(first.rows) == 36  # 2 commodities x 3 geos x 2 years x 3 months
    assert client.requests_made == 2  # one metadata GET, one query POST
    assert (tmp_path / "raw" / "psa" / "0042M4ARP01.meta.json").is_file()

    second_client = PsaOpenStatClient(
        settings, client=make_client(transport), api_base=client.api_base
    )
    async with second_client.session() as http:
        second = await second_client.fetch_table(http, "0042M4ARP01")

    assert second.from_cache
    assert second_client.requests_made == 0
    assert second.rows == first.rows


@pytest.mark.asyncio
async def test_fetch_table_uses_the_since_filter(tmp_path: Path) -> None:
    queries: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json=META)
        queries.append(json.loads(request.content))
        values: list[object] = [1.0] * (3 * 2 * 1 * 4)  # 1 year, 4 periods
        return httpx.Response(200, json=dataset(values, years=["1"]))

    transport = httpx.MockTransport(handler)
    client = PsaOpenStatClient(make_settings(tmp_path), client=make_client(transport))
    async with client.session() as http:
        result = await client.fetch_table(http, "0042M4ARP01", since=2021)

    assert result.error is None
    query = cast(dict[str, Any], queries[0])["query"]
    assert isinstance(query, list)
    items = cast(list[dict[str, Any]], query)
    year_item = next(item for item in items if item["code"] == "Year")
    period_item = next(item for item in items if item["code"] == "Period")
    assert year_item["selection"]["values"] == ["1"]
    assert period_item["selection"]["values"] == ["0", "1", "11"]


@pytest.mark.asyncio
async def test_bad_metadata_is_reported_as_an_error(tmp_path: Path) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"variables": []})

    client = PsaOpenStatClient(
        make_settings(tmp_path), client=make_client(httpx.MockTransport(handler))
    )
    async with client.session() as http:
        result = await client.fetch_table(http, "0042M4ARP01")

    assert result.error is not None
    assert "metadata missing" in result.error
    assert result.rows == ()


@pytest.mark.asyncio
async def test_query_failure_is_reported(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json=META)
        return httpx.Response(500)

    client = PsaOpenStatClient(
        make_settings(tmp_path), client=make_client(httpx.MockTransport(handler))
    )
    async with client.session() as http:
        result = await client.fetch_table(http, "0042M4ARP01")

    assert result.error == "query failed"
    assert result.rows == ()


@pytest.mark.asyncio
async def test_fetch_all_goes_through_every_table(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json=META)
        return httpx.Response(200, json=dataset([1.0] * (3 * 2 * 2 * 4)))

    client = PsaOpenStatClient(
        make_settings(tmp_path), client=make_client(httpx.MockTransport(handler))
    )
    results = await client.fetch_all()

    assert [result.table_id for result in results] == tables()
    assert all(result.error is None for result in results)
    assert client.requests_made == len(tables()) * 2


# --------------------------------------------------------------------------- #
# DuckDB store
# --------------------------------------------------------------------------- #
def _row(period: date, price: Decimal | None, *, commodity_id: str = "rice_regular_milled"):
    return PsaPriceRow(
        table_id="0042M4ARP01",
        category="cereals",
        commodity_id=commodity_id,
        commodity="Regular Milled Rice (RMR)",
        geolocation_code="00",
        geolocation="PHILIPPINES",
        year=period.year,
        month=period.month,
        period=period,
        price_php=price,
        price_status="observed" if price is not None else "missing",
        source_url="https://openstat.psa.gov.ph/PXWeb/pxweb/en/DB/DB__2M__RP/0042M4ARP01.px",
    )


def test_store_upserts_without_duplicates(tmp_path: Path) -> None:
    store = DuckDbPriceStore(tmp_path / "palengke.duckdb")
    rows = [_row(date(2026, 1, 1), Decimal("50.00")), _row(date(2026, 2, 1), None)]

    assert store.upsert_psa_rows(rows) == 2
    assert store.count_psa_rows() == 2

    # Same key, a new price: replace, do not duplicate.
    store.upsert_psa_rows([_row(date(2026, 1, 1), Decimal("55.25"))])

    assert store.count_psa_rows() == 2
    series = store.monthly_series("rice_regular_milled")
    assert series == [
        (date(2026, 1, 1), Decimal("55.25")),
        (date(2026, 2, 1), None),
    ]


def test_store_summary_is_per_geolocation(tmp_path: Path) -> None:
    store = DuckDbPriceStore(tmp_path / "palengke.duckdb")
    store.upsert_psa_rows([_row(date(2026, 1, 1), Decimal("50.00"))])

    assert store.monthly_series("rice_regular_milled", "13") == []
    assert store.count_psa_rows() == 1


def test_store_keeps_source_and_geolocation_columns(tmp_path: Path) -> None:
    import duckdb

    path = tmp_path / "palengke.duckdb"
    store = DuckDbPriceStore(path)
    store.upsert_psa_rows([_row(date(2026, 1, 1), Decimal("50.00"))])

    with duckdb.connect(str(path)) as con:
        result = con.execute(
            "SELECT geolocation, source_url, price_status FROM psa_monthly_prices"
        ).fetchone()

    assert result is not None
    assert result[0] == "PHILIPPINES"
    assert result[1].endswith("0042M4ARP01.px")
    assert result[2] == "observed"


# --------------------------------------------------------------------------- #
# End to end with the live API (skipped without network or when disabled)
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_fetches_one_psa_series_when_enabled(tmp_path: Path, monkeypatch) -> None:
    import os

    if not os.environ.get("PALENGKE_LIVE_PSA"):
        pytest.skip("set PALENGKE_LIVE_PSA=1 to query the live PSA OpenSTAT API")
    monkeypatch.setattr(psa, "PSA_API_BASE", psa.PSA_API_BASE)
    client = PsaOpenStatClient(make_settings(tmp_path))
    rows = await client.fetch_rows(since=2020)
    assert len(rows) > 8 * 12
    assert any(row.price_php is not None for row in rows)
    assert {row.commodity_id for row in rows} == {series.commodity_id for series in SERIES}
    assert {row.geolocation_code for row in rows} == set(GEOLOCATIONS)
