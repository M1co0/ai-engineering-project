"""Tests for the DTI SRP bulletin parser, normalisation and fetcher."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest

from palengke.config import Settings, get_settings
from palengke.extract.dti_srp import (
    SrpTableState,
    normalize_srp_document,
    normalize_srp_row,
    parse_effective_dates,
    parse_srp_pdf,
    parse_srp_price,
    rows_from_srp_tables,
    sample_table,
    summarize,
)
from palengke.extract.models import (
    ParsedSrpDocument,
    SrpRow,
    SrpSection,
)
from palengke.ingest.dti_srp import (
    SRP_BULLETINS,
    DtiSrpFetcher,
    spec_for_filename,
)

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "dti_srp_bulletin_items.json"


def load_fixture() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    return data


def make_settings(tmp_path: Path) -> Settings:
    return Settings(data_dir=tmp_path, crawl_min_delay_seconds=0.0)


def fixture_rows(bulletin_id: str) -> list[SrpRow]:
    bulletin = load_fixture()["bulletins"][bulletin_id]
    return [
        SrpRow(
            bulletin_id=bulletin_id,
            section=SrpSection(section),
            category=category,
            item=item,
            unit=unit,
            srp_php=Decimal(srp),
            source_url=bulletin["url"],
            source_page=1,
        )
        for section, category, item, unit, srp in bulletin["rows"]
    ]


# --------------------------------------------------------------------------- #
# Header and price parsing
# --------------------------------------------------------------------------- #
def test_parse_effective_dates_open_ended() -> None:
    start, end = parse_effective_dates("SUGGESTED RETAIL PRICES\neffective 11 May 2026\n")
    assert start == date(2026, 5, 11)
    assert end is None


def test_parse_effective_dates_takes_the_year_from_the_end_date() -> None:
    start, end = parse_effective_dates("effective 02 February until 10 May 2026")
    assert start == date(2026, 2, 2)
    assert end == date(2026, 5, 10)

    start, end = parse_effective_dates("effective 02 February until 16 April 2026")
    assert start == date(2026, 2, 2)
    assert end == date(2026, 4, 16)


def test_parse_effective_dates_rolls_back_the_year_when_needed() -> None:
    start, end = parse_effective_dates("effective 15 December until 10 January 2027")
    assert start == date(2026, 12, 15)
    assert end == date(2027, 1, 10)


def test_parse_effective_dates_without_a_line() -> None:
    assert parse_effective_dates("no date here") == (None, None)
    assert parse_effective_dates("effective 02 February") == (None, None)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("25.00", Decimal("25.00")),
        ("1,145.04", Decimal("1145.04")),
        ("₱7.50", Decimal("7.50")),
        ("", None),
        ("n/a", None),
        ("0", None),
        ("-5.00", None),
    ],
)
def test_parse_srp_price(raw: str, expected: Decimal | None) -> None:
    assert parse_srp_price(raw) == expected


# --------------------------------------------------------------------------- #
# Table parsing
# --------------------------------------------------------------------------- #
TWO_COLUMN_TABLE = [
    ["BASIC NECESSITIES", "UNIT", "SRP", "BASIC NECESSITIES", "UNIT", "SRP"],
    ["CANNED SARDINES IN TOMATO SAUCE", None, "", "Manila Wax Votive", "#02", "71.09"],
    ["Atami Regular Lid", "155g", "20.50", "DETERGENT SOAP/LAUNDRY SOAP", "", ""],
    ["IODIZED SALT", "", "", "Safari Bar", "330g", "19.25"],
    ["Lasap Iodized Salt", "500g", "17.25", None, None, None],
    ["CANDLES", "", "", None, None, None],
]


def test_rows_are_read_column_by_column_with_category_carry_over() -> None:
    rows = rows_from_srp_tables(
        [TWO_COLUMN_TABLE], bulletin_id="test", source_url="https://example.test/x.pdf"
    )

    # Column 1 first, then column 2. The CANDLES header at the bottom of column 1
    # covers the first item of column 2.
    assert [(row.item, row.category, row.unit, str(row.srp_php)) for row in rows] == [
        ("Atami Regular Lid", "CANNED SARDINES IN TOMATO SAUCE", "155g", "20.50"),
        ("Lasap Iodized Salt", "IODIZED SALT", "500g", "17.25"),
        ("Manila Wax Votive", "CANDLES", "#02", "71.09"),
        ("Safari Bar", "DETERGENT SOAP/LAUNDRY SOAP", "330g", "19.25"),
    ]
    assert all(row.section is SrpSection.BASIC_NECESSITIES for row in rows)
    assert all(row.source_url == "https://example.test/x.pdf" for row in rows)
    assert all(row.source_page == 1 for row in rows)


def test_prime_commodities_marker_switches_section_and_resets_category() -> None:
    table = [
        ["BASIC NECESSITIES", "UNIT", "SRP"],
        ["CANNED SARDINES IN TOMATO SAUCE", "", ""],
        ["Atami Regular Lid", "155g", "20.50"],
        ["PRIME COMMODITIES", "", ""],
        ["CORNED BEEF", "", ""],
        ["Bingo", "150g", "23.00"],
    ]
    rows = rows_from_srp_tables([table], bulletin_id="test")

    assert len(rows) == 2
    assert rows[0].section is SrpSection.BASIC_NECESSITIES
    assert rows[0].category == "CANNED SARDINES IN TOMATO SAUCE"
    assert rows[1].section is SrpSection.PRIME_COMMODITIES
    assert rows[1].category == "CORNED BEEF"
    assert rows[1].srp_php == Decimal("23.00")


def test_group_header_sets_section_per_column() -> None:
    table = [
        ["BASIC NECESSITIES", "UNIT", "SRP", "PRIME COMMODITIES", "UNIT", "SRP"],
        ["CANDLES", "", "", "CORNED BEEF", "", ""],
        ["Export Candles White (20pcs./pack)", "#03", "39.00", "Bingo", "150g", "23.00"],
    ]
    rows = rows_from_srp_tables([table], bulletin_id="test")

    assert [row.section for row in rows] == [
        SrpSection.BASIC_NECESSITIES,
        SrpSection.PRIME_COMMODITIES,
    ]


def test_state_is_shared_across_tables_and_pages() -> None:
    first = [
        ["BASIC NECESSITIES", "UNIT", "SRP"],
        ["CANDLES", "", ""],
        ["Export Candles White (20pcs./pack)", "#03", "39.00"],
    ]
    second = [
        ["BASIC NECESSITIES", "UNIT", "SRP"],
        ["Liwanag Esperma Candle White (20pcs./pack)", "#03", "65.78"],
    ]
    state = SrpTableState()
    rows = rows_from_srp_tables([first], bulletin_id="test", state=state)
    rows += rows_from_srp_tables([second], bulletin_id="test", source_page=2, state=state)

    assert [row.item for row in rows] == [
        "Export Candles White (20pcs./pack)",
        "Liwanag Esperma Candle White (20pcs./pack)",
    ]
    assert all(row.category == "CANDLES" for row in rows)
    assert rows[1].source_page == 2


def test_incomplete_row_and_bad_price_produce_warnings() -> None:
    warnings: list[str] = []
    table = [
        ["BASIC NECESSITIES", "UNIT", "SRP"],
        ["CANDLES", "", ""],
        ["Export Candles White (20pcs./pack)", "#03", "39.00"],
        ["Mystery Candle", "#04", ""],
        ["Broken Candle", "#05", "abc"],
    ]
    rows = rows_from_srp_tables([table], bulletin_id="test", warnings=warnings)

    assert [row.item for row in rows] == ["Export Candles White (20pcs./pack)"]
    assert sum("incomplete SRP row" in warning for warning in warnings) == 1
    assert sum("unreadable SRP" in warning for warning in warnings) == 1


def test_table_with_a_bad_column_count_is_skipped_with_a_warning() -> None:
    warnings: list[str] = []
    rows = rows_from_srp_tables(
        [[["NOTES ON THIS BULLETIN", "page 1"]]], bulletin_id="test", warnings=warnings
    )
    assert rows == []
    assert any("columns" in warning for warning in warnings)


def test_rows_before_a_section_header_are_skipped_with_a_warning() -> None:
    warnings: list[str] = []
    table = [
        ["OTHER HEADER", "UNIT", "SRP"],
        ["CANDLES", "", ""],
        ["Export Candles White (20pcs./pack)", "#03", "39.00"],
    ]
    rows = rows_from_srp_tables([table], bulletin_id="test", warnings=warnings)

    assert rows == []
    assert any("before any section header" in warning for warning in warnings)


def test_column_group_without_unit_srp_header_produces_a_warning() -> None:
    warnings: list[str] = []
    table = [
        ["NOTES", "PAGE", "ITEM"],
        ["CANDLES", "", ""],
        ["Export Candles White (20pcs./pack)", "#03", "39.00"],
    ]
    rows = rows_from_srp_tables([table], bulletin_id="test", warnings=warnings)

    assert rows == []
    assert any("no UNIT/SRP header" in warning for warning in warnings)


# --------------------------------------------------------------------------- #
# Normalisation
# --------------------------------------------------------------------------- #
def test_normalize_row_adds_ids_market_and_commodity_link() -> None:
    row = SrpRow(
        bulletin_id="dti-srp-2026-05-11",
        section=SrpSection.BASIC_NECESSITIES,
        category="IODIZED SALT",
        item="Fidel Refined (Blue) - Luzon",
        unit="500g",
        srp_php=Decimal("23.00"),
        source_url="https://example.test/srp.pdf",
        source_page=1,
    )
    normalized = normalize_srp_row(row)

    assert normalized.category_id == "iodized_salt"
    assert normalized.commodity_id == "salt_iodized"
    assert normalized.item_id == "iodized_salt__fidel_refined_blue__500g"
    assert normalized.product == "Fidel Refined (Blue)"
    assert normalized.market == "luzon"
    assert normalized.alias_matched is True
    assert normalized.item == "Fidel Refined (Blue) - Luzon"


# --------------------------------------------------------------------------- #
# The three bulletins
# --------------------------------------------------------------------------- #
def test_three_bulletins_are_catalogued() -> None:
    fixture = load_fixture()
    assert len(SRP_BULLETINS) == 3
    assert len({spec.bulletin_id for spec in SRP_BULLETINS}) == 3
    assert len({spec.filename for spec in SRP_BULLETINS}) == 3
    assert set(fixture["bulletins"]) == {spec.bulletin_id for spec in SRP_BULLETINS}
    for spec in SRP_BULLETINS:
        assert spec_for_filename(spec.filename) is spec
        assert fixture["bulletins"][spec.bulletin_id]["filename"] == spec.filename


def test_srp_rows_match_bulletin_items_for_three_bulletins() -> None:
    """Acceptance test for Day 7: each parsed row equals an item printed in the bulletin."""
    fixture = load_fixture()
    cache_dir: Path = get_settings().dti_cache_dir
    paths = {spec.bulletin_id: cache_dir / spec.filename for spec in SRP_BULLETINS}
    missing = [bid for bid, path in paths.items() if not path.is_file()]
    if missing:
        pytest.skip(f"cached SRP PDFs not found: {', '.join(missing)}; run the DTI fetcher first")

    for bulletin_id, expected in fixture["bulletins"].items():
        parsed = parse_srp_pdf(
            paths[bulletin_id], bulletin_id=bulletin_id, source_url=expected["url"]
        )
        assert parsed.warnings == ()
        assert parsed.effective_from.isoformat() == expected["effective_from"]
        assert (parsed.effective_until.isoformat() if parsed.effective_until else None) == expected[
            "effective_until"
        ]
        actual = [
            [row.section.value, row.category, row.item, row.unit, f"{row.srp_php:.2f}"]
            for row in parsed.rows
        ]
        assert actual == expected["rows"], bulletin_id


def test_fixture_rows_match_the_bulletin_counts() -> None:
    bulletins = load_fixture()["bulletins"]
    assert len(bulletins) == 3

    counts = {bid: len(b["rows"]) for bid, b in bulletins.items()}
    assert counts == {
        "dti-srp-2026-05-11": 167,
        "dti-srp-2026-02-02": 183,
        "dti-srp-2026-02-02-extended": 183,
    }

    # Every basic necessity item comes before every prime commodity item in a
    # bulletin, and no row has an empty field.
    for bulletin in bulletins.values():
        sections = [row[0] for row in bulletin["rows"]]
        assert sections.count("basic_necessities") > sections.count("prime_commodities") > 0
        assert all(len(row) == 5 and all(part for part in row) for row in bulletin["rows"])


def test_fixture_rows_normalize_cleanly_and_match_across_bulletins() -> None:
    by_bulletin = {}
    for bulletin_id in load_fixture()["bulletins"]:
        rows = tuple(normalize_srp_row(row) for row in fixture_rows(bulletin_id))
        by_bulletin[bulletin_id] = rows

        assert all(row.alias_matched for row in rows)
        assert len({row.category_id for row in rows}) == 26
        keys = [(row.item_id, row.market) for row in rows]
        assert len(keys) == len(set(keys)), f"duplicate item id in {bulletin_id}"

    # The two February bulletins print the same items and prices.
    feb = by_bulletin["dti-srp-2026-02-02"]
    extended = by_bulletin["dti-srp-2026-02-02-extended"]
    assert [(r.item_id, r.market, r.srp_php) for r in feb] == [
        (r.item_id, r.market, r.srp_php) for r in extended
    ]

    # Between February and May, most items keep the same id even where the
    # printed name changed (noodles header, Saba brand, market separators).
    may = by_bulletin["dti-srp-2026-05-11"]
    feb_ids = {row.item_id for row in feb}
    may_ids = {row.item_id for row in may}
    assert len(feb_ids & may_ids) == 158
    assert sum(1 for row in may if row.item_id in feb_ids) == 164


def test_salt_rows_carry_the_da_commodity_link() -> None:
    rows = [normalize_srp_row(row) for row in fixture_rows("dti-srp-2026-05-11")]
    linked = {row.category_id: row.commodity_id for row in rows if row.commodity_id}
    assert linked == {"iodized_rock_salt": "salt_rock", "iodized_salt": "salt_iodized"}


def test_summarize_and_sample_table_render() -> None:
    rows = tuple(normalize_srp_row(row) for row in fixture_rows("dti-srp-2026-05-11"))
    document = ParsedSrpDocument(
        bulletin_id="dti-srp-2026-05-11",
        effective_from=date(2026, 5, 11),
        effective_until=None,
        source_url="https://example.test/srp.pdf",
        page_count=1,
        rows=tuple(fixture_rows("dti-srp-2026-05-11")),
    )
    normalized = normalize_srp_document(document)
    assert normalized.row_count == 167
    assert normalized.alias_coverage == 1.0
    assert normalized.unique_item_count < 167  # regional and store variants share ids

    summary = summarize([normalized])
    assert "dti-srp-2026-05-11" in summary
    assert "rows=167" in summary
    assert "alias=100%" in summary
    assert "1 bulletins, 167 rows" in summary

    table = sample_table(rows, limit=3)
    assert "item_id" in table
    assert "canned_sardines" in table
    assert table.count("\n") == 4  # header, rule, three rows


# --------------------------------------------------------------------------- #
# Fetcher
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_fetcher_skips_cached_files_and_downloads_missing_ones(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    settings.dti_cache_dir.mkdir(parents=True)
    first, second = SRP_BULLETINS[:2]
    (settings.dti_cache_dir / first.filename).write_bytes(b"%PDF-1.4 cached")
    requests: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        return httpx.Response(200, content=b"%PDF-1.4 new")

    fetcher = DtiSrpFetcher(
        settings, client=httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )
    results = await fetcher.fetch_all([first, second])

    assert [result.status for result in results] == ["cached", "fetched"]
    assert len(requests) == 1
    assert requests[0] == second.url
    assert (settings.dti_cache_dir / second.filename).is_file()
    assert (settings.dti_cache_dir / second.filename).read_bytes() == b"%PDF-1.4 new"
    assert fetcher.requests_made == 1


@pytest.mark.asyncio
async def test_fetcher_rejects_a_non_pdf_answer(tmp_path: Path) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"<html>not a pdf</html>")

    fetcher = DtiSrpFetcher(
        make_settings(tmp_path), client=httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )
    results = await fetcher.fetch_all([SRP_BULLETINS[0]])

    assert results[0].status == "failed"
    assert results[0].path is None
    assert not (tmp_path / "raw" / "dti").exists()


@pytest.mark.asyncio
async def test_fetcher_reports_an_http_error(tmp_path: Path) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(503)

    fetcher = DtiSrpFetcher(
        make_settings(tmp_path), client=httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )
    results = await fetcher.fetch_all([SRP_BULLETINS[0]])
    assert results[0].status == "failed"
