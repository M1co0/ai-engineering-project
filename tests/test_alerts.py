"""Tests for the Day 10 SRP check, spike alerts, hand-check file and report."""

from __future__ import annotations

import csv
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from palengke.config import Settings, get_settings
from palengke.evaluate.alerts import (
    HANDCHECK_COLUMNS,
    VERDICT_CONFIRMED,
    VERDICT_REJECTED,
    AlertsReport,
    HandCheck,
    SrpItem,
    detect_spikes,
    load_handcheck,
    pack_size_in_kg,
    render_report,
    run_alerts,
    srp_check,
)
from palengke.evaluate.quality import DaFact
from palengke.extract.aliases import Origin
from palengke.extract.models import (
    NormalizedPriceDocument,
    NormalizedPriceRow,
    NormalizedSrpDocument,
    NormalizedSrpRow,
    PriceStatus,
    SrpSection,
)
from palengke.extract.units import Unit, UnitBasis
from palengke.warehouse.duckdb_store import DuckDbPriceStore

REPORT_PATH = Path(__file__).parent.parent / "reports" / "alerts.md"
HANDCHECK_PATH = Path(__file__).parent.parent / "data" / "alerts" / "handcheck.csv"
DAY_ONE = date(2026, 6, 1)


def fact(
    day: date,
    price: str | None,
    *,
    commodity_id: str = "kamatis",
    commodity: str = "Tomato",
    specification: str = "15-18 pcs/kg",
    unit: str = "kg",
    origin: str = "unspecified",
    brand: str = "",
    page: int = 6,
) -> DaFact:
    return DaFact(
        doc_id=day.isoformat(),
        doc_date=day,
        category="VEGETABLES",
        commodity=commodity,
        specification=specification,
        commodity_id=commodity_id,
        origin=origin,
        brand=brand,
        price_php=Decimal(price) if price is not None else None,
        unit=unit,
        source_page=page,
    )


def series(prices: Sequence[str | None], **kwargs: object) -> list[DaFact]:
    return [
        fact(DAY_ONE + timedelta(days=offset), price, **kwargs)  # type: ignore[arg-type]
        for offset, price in enumerate(prices)
    ]


def srp_item(
    item: str = "Lasap Iodized Salt",
    unit: str = "1kg",
    srp: str = "31.50",
    *,
    effective_from: date = date(2026, 5, 11),
    effective_until: date | None = None,
) -> SrpItem:
    srp_php = Decimal(srp)
    kilos = pack_size_in_kg(unit)
    assert kilos is not None
    return SrpItem(
        bulletin_id="dti-srp-2026-05-11",
        commodity_id="salt_iodized",
        item=item,
        unit=unit,
        srp_php=srp_php,
        srp_per_kg=srp_php / kilos,
        effective_from=effective_from,
        effective_until=effective_until,
    )


# --------------------------------------------------------------------------- #
# SRP check
# --------------------------------------------------------------------------- #
def test_pack_size_in_kg_reads_grams_and_kilos() -> None:
    assert pack_size_in_kg("250g") == Decimal("0.25")
    assert pack_size_in_kg("1kg") == Decimal("1")
    assert pack_size_in_kg("100G") == Decimal("0.1")
    assert pack_size_in_kg("1L") is None
    assert pack_size_in_kg("#03") is None
    assert pack_size_in_kg("0g") is None


def test_salt_price_above_the_highest_srp_per_kg_is_flagged() -> None:
    items = [srp_item(), srp_item("Fidel Free Flowing", "250g", "12.00")]
    facts = [
        fact(DAY_ONE, "40.00", commodity_id="salt_iodized", commodity="Salt (Iodized)", unit="kg"),
        fact(
            DAY_ONE + timedelta(days=1),
            "50.00",
            commodity_id="salt_iodized",
            commodity="Salt (Iodized)",
            unit="kg",
        ),
    ]

    comparisons, flags = srp_check(facts, items)

    assert len(comparisons) == 1
    comparison = comparisons[0]
    assert comparison.srp_min_per_kg == Decimal("31.50")
    assert comparison.srp_max_per_kg == Decimal("48.00")
    assert comparison.above_lowest_rows == 2
    assert comparison.above_highest_rows == 1
    assert len(flags) == 1
    assert flags[0].price_php == Decimal("50.00")
    assert flags[0].srp_max_per_kg == Decimal("48.00")


def test_salt_price_below_cheapest_srp_is_not_flagged() -> None:
    facts = [fact(DAY_ONE, "20.00", commodity_id="salt_iodized", unit="kg")]

    comparisons, flags = srp_check(facts, [srp_item()])

    assert flags == []
    assert comparisons[0].above_lowest_rows == 0
    assert comparisons[0].above_highest_rows == 0


def test_srp_bulletin_not_yet_effective_or_expired_is_ignored() -> None:
    future = srp_item(effective_from=date(2026, 7, 1))
    expired = srp_item(effective_from=date(2026, 2, 2), effective_until=date(2026, 4, 16))
    facts = [fact(DAY_ONE, "99.00", commodity_id="salt_iodized", unit="kg")]

    assert srp_check(facts, [future]) == ([], [])
    assert srp_check(facts, [expired]) == ([], [])


def test_rows_without_a_shared_commodity_or_known_unit_are_not_compared() -> None:
    items = [srp_item()]
    other = fact(DAY_ONE, "99.00", commodity_id="canned_sardines", unit="kg")
    unknown_unit = fact(DAY_ONE, "99.00", commodity_id="salt_iodized", unit="unknown")
    piece = fact(DAY_ONE, "99.00", commodity_id="salt_iodized", unit="pc")

    assert srp_check([other, unknown_unit, piece], items) == ([], [])


# --------------------------------------------------------------------------- #
# Spike detection
# --------------------------------------------------------------------------- #
def test_a_flat_series_has_no_spike() -> None:
    assert detect_spikes(series(["100.00"] * 10)) == []


def test_a_jump_of_1_3x_the_median_and_a_new_high_is_one_event() -> None:
    prices = ["100.00"] * 8 + ["140.00"]
    events = detect_spikes(series(prices))

    assert len(events) == 1
    event = events[0]
    assert event.start_doc_id == (DAY_ONE + timedelta(days=8)).isoformat()
    assert event.end_doc_id == event.start_doc_id
    assert event.days == 1
    assert event.first_price == Decimal("140.00")
    assert event.baseline_median == Decimal("100.00")
    assert event.ratio == 1.4
    assert event.commodity == "Tomato"
    assert event.source_page == 6
    assert event.event_id == (f"{event.start_doc_id}|kamatis|unspecified||15-18 pcs/kg|kg")


def test_a_jump_below_the_factor_is_not_a_spike() -> None:
    assert detect_spikes(series(["100.00"] * 8 + ["125.00"])) == []


def test_a_price_equal_to_the_14_day_high_is_not_a_new_high() -> None:
    prices = ["100.00", "200.00"] * 3 + ["200.00"]
    assert detect_spikes(series(prices)) == []


def test_a_price_above_the_14_day_high_is_flagged() -> None:
    prices = ["100.00", "200.00"] * 3 + ["260.00"]
    events = detect_spikes(series(prices))

    assert len(events) == 1
    assert events[0].first_price == Decimal("260.00")
    assert events[0].baseline_median == Decimal("150.00")


def test_fewer_than_five_prior_days_is_not_enough_history() -> None:
    assert detect_spikes(series(["100.00"] * 4 + ["500.00"])) == []


def test_only_the_previous_14_days_count() -> None:
    prices = ["100.00"] * 5 + ["500.00"] + ["500.00"] * 14 + ["540.00"]
    events = detect_spikes(series(prices))

    # The jump on day 6 is flagged. The 540 on day 21 compares with the previous
    # 14 days at 500, so the old 100s no longer pull the median down.
    assert [event.start_doc_id for event in events] == [(DAY_ONE + timedelta(days=5)).isoformat()]
    assert events[0].first_price == Decimal("500.00")


def test_nearby_flagged_days_form_one_event_with_the_peak() -> None:
    prices = ["100.00"] * 8 + ["140.00", "160.00", "180.00"]
    events = detect_spikes(series(prices))

    assert len(events) == 1
    event = events[0]
    assert event.days == 3
    assert event.end_doc_id == (DAY_ONE + timedelta(days=10)).isoformat()
    assert event.first_price == Decimal("140.00")
    assert event.peak_price == Decimal("180.00")
    assert event.peak_doc_id == (DAY_ONE + timedelta(days=10)).isoformat()


def test_a_day_apart_starts_a_new_event() -> None:
    prices = ["100.00"] * 8 + ["140.00", "120.00", "150.00"]
    events = detect_spikes(series(prices))

    assert len(events) == 2
    assert events[0].start_doc_id == (DAY_ONE + timedelta(days=8)).isoformat()
    assert events[1].start_doc_id == (DAY_ONE + timedelta(days=10)).isoformat()


def test_local_and_imported_rows_of_one_commodity_are_separate_series() -> None:
    facts: list[DaFact] = []
    for offset in range(5):
        day = DAY_ONE + timedelta(days=offset)
        facts.append(
            fact(
                day,
                "100.00",
                commodity_id="bawang",
                commodity="Garlic, Native/Local",
                specification="",
                origin="local",
            )
        )
        facts.append(
            fact(
                day,
                "1000.00",
                commodity_id="bawang",
                commodity="Garlic, Imported",
                specification="",
                origin="imported",
            )
        )
    facts.append(
        fact(
            DAY_ONE + timedelta(days=5),
            "400.00",
            commodity_id="bawang",
            commodity="Garlic, Native/Local",
            specification="",
            origin="local",
        )
    )
    facts.append(
        fact(
            DAY_ONE + timedelta(days=5),
            "1000.00",
            commodity_id="bawang",
            commodity="Garlic, Imported",
            specification="",
            origin="imported",
        )
    )

    events = detect_spikes(facts)

    assert len(events) == 1
    assert events[0].commodity == "Garlic, Native/Local"
    assert events[0].origin == "local"
    assert events[0].baseline_median == Decimal("100.00")


def test_missing_prices_and_unknown_units_are_skipped() -> None:
    assert detect_spikes(series(["100.00"] * 8 + [None, "100.00"])) == []
    unknown = series(["100.00"] * 8 + ["500.00"], unit="unknown")
    assert detect_spikes(unknown) == []


# --------------------------------------------------------------------------- #
# Hand-check file
# --------------------------------------------------------------------------- #
def write_handcheck(path: Path, rows: list[dict[str, str]]) -> Path:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(HANDCHECK_COLUMNS), lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({column: row.get(column, "") for column in HANDCHECK_COLUMNS})
    return path


def handcheck_row(event_id: str, verdict: str = VERDICT_CONFIRMED) -> dict[str, str]:
    return {
        "event_id": event_id,
        "start_doc_id": "2026-06-10",
        "commodity": "Tomato",
        "unit": "kg",
        "first_price": "140.00",
        "baseline_median": "100.00",
        "ratio": "1.40",
        "source_page": "6",
        "verdict": verdict,
        "reason": "printed on page 6",
    }


def test_load_handcheck_reads_verdicts(tmp_path: Path) -> None:
    path = write_handcheck(
        tmp_path / "handcheck.csv",
        [
            handcheck_row("event-1"),
            handcheck_row("event-2", VERDICT_REJECTED),
        ],
    )

    checks = load_handcheck(path)

    assert checks["event-1"] == HandCheck("event-1", VERDICT_CONFIRMED, "printed on page 6")
    assert checks["event-2"].verdict == VERDICT_REJECTED


def test_load_handcheck_rejects_a_bad_verdict(tmp_path: Path) -> None:
    path = write_handcheck(tmp_path / "handcheck.csv", [handcheck_row("event-1", "maybe")])

    with pytest.raises(ValueError, match="verdict"):
        load_handcheck(path)


def test_load_handcheck_rejects_a_duplicate_event(tmp_path: Path) -> None:
    path = write_handcheck(
        tmp_path / "handcheck.csv", [handcheck_row("event-1"), handcheck_row("event-1")]
    )

    with pytest.raises(ValueError, match="duplicate"):
        load_handcheck(path)


def test_load_handcheck_requires_the_columns(tmp_path: Path) -> None:
    path = tmp_path / "handcheck.csv"
    path.write_text("event_id,verdict\nx,confirmed\n", encoding="utf-8")

    with pytest.raises(ValueError, match="columns"):
        load_handcheck(path)


def test_load_handcheck_requires_the_file(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="no hand-check file"):
        load_handcheck(tmp_path / "missing.csv")


# --------------------------------------------------------------------------- #
# Report and warehouse run
# --------------------------------------------------------------------------- #
def test_precision_is_confirmed_over_checked() -> None:
    event_facts = series(["100.00"] * 8 + ["140.00"])
    events = detect_spikes(event_facts)
    report = AlertsReport(
        run_at=datetime(2026, 12, 22, tzinfo=UTC),
        srp=(),
        srp_flags=(),
        spikes=tuple(events),
        handchecks={
            events[0].event_id: HandCheck(events[0].event_id, VERDICT_CONFIRMED, "ok"),
        },
    )

    assert report.checked == 1
    assert report.confirmed == 1
    assert report.precision == 1.0

    rejected = AlertsReport(
        run_at=report.run_at,
        srp=(),
        srp_flags=(),
        spikes=tuple(events),
        handchecks={
            events[0].event_id: HandCheck(events[0].event_id, VERDICT_REJECTED, "source error"),
        },
    )
    assert rejected.precision == 0.0


def test_render_report_shows_the_summary_and_precision() -> None:
    events = detect_spikes(series(["100.00"] * 8 + ["140.00"]))
    report = AlertsReport(
        run_at=datetime(2026, 12, 22, tzinfo=UTC),
        srp=(),
        srp_flags=(),
        spikes=tuple(events),
        handchecks={
            events[0].event_id: HandCheck(
                events[0].event_id, VERDICT_CONFIRMED, "printed on page 6"
            ),
        },
    )

    text = render_report(report)

    assert "# Alerts report: SRP flags and price spikes" in text
    assert "Generated: 2026-12-22" in text
    assert "| Price spike |" in text
    assert "| 1 | `2026-06-09` | `2026-06-09` | Tomato | 15-18 pcs/kg | kg |" in text
    assert "Checked: 1 of 1 events (1 confirmed, 0 rejected)." in text
    assert "Precision: 1 of 1 = 100.00%." in text
    assert render_report(report, include_generated=False) == render_report(
        report, include_generated=False
    )


def da_row(day: date, price: str) -> NormalizedPriceRow:
    return NormalizedPriceRow(
        doc_date=day,
        region="National Capital Region (NCR)",
        category="SPICES",
        commodity="Salt (Iodized)",
        specification=None,
        commodity_id="salt_iodized",
        canonical_name="Salt (Iodized)",
        origin=Origin.UNSPECIFIED,
        alias_matched=True,
        price_php=Decimal(price),
        price_status=PriceStatus.OBSERVED,
        unit=Unit.KILOGRAM,
        unit_basis=UnitBasis.CATEGORY,
        source_document_id=day.isoformat(),
        source_page=1,
    )


def srp_row(item: str, unit: str, srp: str) -> NormalizedSrpRow:
    return NormalizedSrpRow(
        bulletin_id="dti-srp-2026-05-11",
        section=SrpSection.BASIC_NECESSITIES,
        category="IODIZED SALT",
        item=item,
        unit=unit,
        srp_php=Decimal(srp),
        category_id="iodized_salt",
        canonical_category="Iodized Salt",
        commodity_id="salt_iodized",
        item_id=f"iodized_salt__{item.lower().replace(' ', '_')}__{unit}",
        product=item,
        alias_matched=True,
        brand_matched=False,
        source_url="https://example.invalid/bulletin.pdf",
        source_page=1,
    )


def test_run_alerts_joins_the_handcheck_and_counts_a_breach(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path)
    store = DuckDbPriceStore(settings.warehouse_path)
    for offset, price in enumerate(["20.00", "50.00"]):
        day = DAY_ONE + timedelta(days=offset)
        store.replace_da_document(
            NormalizedPriceDocument(
                source_document_id=day.isoformat(),
                doc_date=day,
                region="National Capital Region (NCR)",
                rows=(da_row(day, price),),
            )
        )
    store.replace_srp_bulletin(
        NormalizedSrpDocument(
            bulletin_id="dti-srp-2026-05-11",
            effective_from=date(2026, 5, 11),
            rows=(srp_row("Lasap Iodized Salt", "1kg", "31.50"),),
        )
    )
    handcheck = write_handcheck(tmp_path / "handcheck.csv", [])

    report = run_alerts(
        settings, handcheck_path=handcheck, run_at=datetime(2026, 12, 22, tzinfo=UTC)
    )

    assert len(report.srp_flags) == 1
    assert report.srp_flags[0].price_php == Decimal("50.00")
    assert report.srp[0].above_lowest_rows == 1
    assert report.srp[0].above_highest_rows == 1
    assert report.spikes == ()
    assert report.checked == 0
    assert report.precision is None
    assert "SRP breach flags (1)" in render_report(report)


def test_run_alerts_requires_the_da_facts(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path)
    with pytest.raises(ValueError, match="run python -m"):
        run_alerts(settings)


# --------------------------------------------------------------------------- #
# Committed files
# --------------------------------------------------------------------------- #
def test_committed_handcheck_has_at_least_30_events_with_valid_verdicts() -> None:
    checks = load_handcheck(HANDCHECK_PATH)
    assert len(checks) >= 30
    verdicts = {check.verdict for check in checks.values()}
    assert verdicts <= {VERDICT_CONFIRMED, VERDICT_REJECTED}


def test_committed_handcheck_matches_the_current_spike_events() -> None:
    settings = get_settings()
    try:
        report = run_alerts(settings)
    except ValueError:
        pytest.skip("warehouse has no DA facts; run python -m palengke.warehouse.facts")
    if not report.spikes:
        pytest.skip("warehouse has no spike events")
    event_ids = {event.event_id for event in report.spikes}
    assert set(report.handchecks) == event_ids


def test_committed_report_matches_the_current_warehouse() -> None:
    settings = get_settings()
    try:
        report = run_alerts(settings)
    except ValueError:
        pytest.skip("warehouse has no DA facts; run python -m palengke.warehouse.facts")
    rendered = render_report(report, include_generated=False)
    committed = REPORT_PATH.read_text(encoding="utf-8")

    def without_volatile(text: str) -> list[str]:
        return [
            line.rstrip()
            for line in text.splitlines()
            if not line.startswith("Generated:") and line.strip()
        ]

    assert without_volatile(committed) == without_volatile(rendered)
