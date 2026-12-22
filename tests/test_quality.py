"""Tests for the Day 9 data-quality checks, score, store and report."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from palengke.config import Settings, get_settings
from palengke.evaluate.quality import (
    DocumentQuality,
    QualityReport,
    check_documents,
    load_da_facts,
    render_report,
    run_quality,
    save_run,
)
from palengke.extract.aliases import Origin
from palengke.extract.models import (
    NormalizedPriceDocument,
    NormalizedPriceRow,
    PriceStatus,
)
from palengke.extract.units import Unit, UnitBasis
from palengke.warehouse.duckdb_store import DuckDbPriceStore

REPORT_PATH = Path(__file__).parent.parent / "reports" / "quality.md"
DAY_ONE = date(2026, 12, 10)


def da_row(
    *,
    day: date = DAY_ONE,
    commodity_id: str = "mungbean",
    commodity: str = "Mungbean",
    specification: str = "Dried, Green",
    category: str = "LEGUMES",
    price: str | None = "145.04",
    unit: Unit = Unit.KILOGRAM,
) -> NormalizedPriceRow:
    return NormalizedPriceRow(
        doc_date=day,
        region="National Capital Region (NCR)",
        category=category,
        commodity=commodity,
        specification=specification,
        commodity_id=commodity_id,
        canonical_name=commodity,
        origin=Origin.UNSPECIFIED,
        alias_matched=True,
        price_php=Decimal(price) if price is not None else None,
        price_status=PriceStatus.OBSERVED if price is not None else PriceStatus.MISSING,
        unit=unit,
        unit_basis=UnitBasis.CATEGORY,
        source_document_id=day.isoformat(),
        source_page=1,
    )


def write_day(settings: Settings, day: date, rows: tuple[NormalizedPriceRow, ...]) -> None:
    store = DuckDbPriceStore(settings.warehouse_path)
    store.replace_da_document(
        NormalizedPriceDocument(
            source_document_id=day.isoformat(),
            doc_date=day,
            region="National Capital Region (NCR)",
            rows=rows,
        )
    )


def base_rows() -> tuple[NormalizedPriceRow, ...]:
    return (
        da_row(),
        da_row(commodity_id="peanut", commodity="Peanut", price="123.11"),
        da_row(commodity_id="egg", commodity="Egg", specification="Medium", unit=Unit.PIECE),
    )


# --------------------------------------------------------------------------- #
# Checks
# --------------------------------------------------------------------------- #
def test_a_clean_table_scores_100(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path)
    write_day(settings, DAY_ONE, base_rows())
    write_day(settings, DAY_ONE + timedelta(days=1), base_rows())

    report = run_quality(settings, run_at=datetime(2026, 12, 21, tzinfo=UTC))

    assert report.rows == 6
    assert report.priced_rows == 6
    assert report.completeness == 1.0
    assert report.duplicate_rows == 0
    assert report.outlier_rows == 0
    assert report.unit_conflict_commodities == 0
    assert report.score == 100.0


def test_a_short_document_loses_completeness_points(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path)
    write_day(settings, DAY_ONE, base_rows())
    write_day(settings, DAY_ONE + timedelta(days=1), base_rows()[:1])

    report = run_quality(settings)

    second = report.documents[-1]
    assert second.expected_rows == 3
    assert second.rows == 1
    assert second.completeness == 1 / 3
    assert second.score == 73.33
    assert report.score < 100.0


def test_duplicate_line_lowers_the_duplicate_check(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path)
    write_day(settings, DAY_ONE, base_rows())
    duplicated = (base_rows()[0], base_rows()[0], *base_rows()[1:])
    write_day(settings, DAY_ONE + timedelta(days=1), duplicated)

    report = run_quality(settings)

    assert report.duplicate_rows == 1
    assert report.duplicate_share == 1 / 7
    assert report.score == 97.14
    document = report.documents[-1]
    assert document.duplicate_rows == 1
    assert document.duplicate_share == 0.25
    assert document.score == 95.0


def test_same_commodity_in_two_categories_is_not_a_duplicate(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path)
    rows = (
        da_row(category="IMPORTED COMMERCIAL RICE", commodity="Glutinous"),
        da_row(category="LOCAL COMMERCIAL RICE", commodity="Glutinous"),
    )
    write_day(settings, DAY_ONE, rows)
    write_day(settings, DAY_ONE + timedelta(days=1), rows)

    report = run_quality(settings)

    assert report.duplicate_rows == 0
    assert report.score == 100.0


def test_local_and_imported_rows_of_one_commodity_do_not_share_a_median(
    tmp_path: Path,
) -> None:
    settings = Settings(data_dir=tmp_path)

    def garlic(day: date, origin: Origin, price: str) -> NormalizedPriceRow:
        name = "Garlic, Native/Local" if origin is Origin.LOCAL else "Garlic, Imported"
        return NormalizedPriceRow(
            doc_date=day,
            region="National Capital Region (NCR)",
            category="SPICES",
            commodity=name,
            commodity_id="bawang",
            canonical_name="Garlic",
            origin=origin,
            alias_matched=True,
            price_php=Decimal(price),
            price_status=PriceStatus.OBSERVED,
            unit=Unit.KILOGRAM,
            unit_basis=UnitBasis.CATEGORY,
            source_document_id=day.isoformat(),
            source_page=7,
        )

    write_day(
        settings,
        DAY_ONE,
        (garlic(DAY_ONE, Origin.LOCAL, "100.00"), garlic(DAY_ONE, Origin.IMPORTED, "1000.00")),
    )
    next_day = DAY_ONE + timedelta(days=1)
    write_day(
        settings,
        next_day,
        (garlic(next_day, Origin.LOCAL, "500.00"), garlic(next_day, Origin.IMPORTED, "1000.00")),
    )

    report = run_quality(settings)

    assert report.outlier_rows == 1
    assert report.outliers[0].commodity == "Garlic, Native/Local"
    assert report.outliers[0].median_php == Decimal("100.00")


def test_price_above_three_times_the_30_day_median_is_an_outlier(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path)
    write_day(settings, DAY_ONE, base_rows())
    write_day(settings, DAY_ONE + timedelta(days=1), base_rows())
    spike = (da_row(day=DAY_ONE + timedelta(days=2), price="500.00"), *base_rows()[1:])
    write_day(settings, DAY_ONE + timedelta(days=2), spike)

    report = run_quality(settings)

    assert report.outlier_rows == 1
    assert len(report.outliers) == 1
    outlier = report.outliers[0]
    assert outlier.commodity == "Mungbean"
    assert outlier.price_php == Decimal("500.00")
    assert outlier.median_php == Decimal("145.04")
    assert "vs median 145.04" in outlier.describe()
    assert report.documents[-1].score == 93.33
    assert report.score == 97.78


def test_a_price_over_30_days_old_is_not_a_median_reference(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path)
    write_day(settings, DAY_ONE, base_rows())
    spike = (da_row(day=DAY_ONE + timedelta(days=40), price="500.00"), *base_rows()[1:])
    write_day(settings, DAY_ONE + timedelta(days=40), spike)

    report = run_quality(settings)

    assert report.outlier_rows == 0
    assert report.score == 100.0


def test_missing_price_is_not_an_outlier(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path)
    write_day(settings, DAY_ONE, base_rows())
    missing = (da_row(day=DAY_ONE + timedelta(days=1), price=None), *base_rows()[1:])
    write_day(settings, DAY_ONE + timedelta(days=1), missing)

    report = run_quality(settings)

    assert report.outlier_rows == 0
    assert report.priced_rows == 5
    assert report.score == 100.0


def test_unit_conflict_is_counted_per_commodity(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path)
    rows = (
        da_row(),
        da_row(commodity_id="peanut", commodity="Peanut", price="123.11"),
        da_row(commodity_id="peanut", commodity="Peanut", specification="Piece", unit=Unit.PIECE),
    )
    write_day(settings, DAY_ONE, rows)
    write_day(settings, DAY_ONE + timedelta(days=1), rows)

    report = run_quality(settings)

    assert report.unit_conflict_commodities == 2
    assert report.known_unit_commodities == 4
    assert report.unit_conflict_share == 0.5
    document = report.documents[-1]
    assert document.unit_conflict_commodities == 1
    assert document.known_unit_commodities == 2
    assert document.unit_conflict_share == 0.5
    assert document.score == 90.0


def test_unknown_unit_is_not_a_unit_conflict(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path)
    rows = (
        da_row(),
        da_row(commodity_id="peanut", commodity="Peanut", specification="Bunch", unit=Unit.UNKNOWN),
    )
    write_day(settings, DAY_ONE, rows)
    write_day(settings, DAY_ONE + timedelta(days=1), rows)

    report = run_quality(settings)

    assert report.unit_conflict_commodities == 0
    assert report.score == 100.0


def test_check_documents_is_empty_without_facts() -> None:
    scores, outliers = check_documents([])
    assert scores == []
    assert outliers == []


# --------------------------------------------------------------------------- #
# Store and report
# --------------------------------------------------------------------------- #
def test_save_run_stores_the_run_and_document_scores(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path)
    write_day(settings, DAY_ONE, base_rows())
    write_day(settings, DAY_ONE + timedelta(days=1), base_rows())
    report = run_quality(settings, run_id="run-1", run_at=datetime(2026, 12, 21, tzinfo=UTC))

    save_run(settings, report)

    store = DuckDbPriceStore(settings.warehouse_path)
    assert store.count_dq_runs() == 1
    latest = store.latest_dq_run()
    assert latest is not None
    assert latest["run_id"] == "run-1"
    assert latest["dataset"] == "da_daily"
    assert latest["documents"] == 2
    assert latest["score"] == 100.0


def test_run_quality_requires_facts(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path)
    try:
        run_quality(settings)
    except ValueError as exc:
        assert "da_price_facts" in str(exc) or "run python -m" in str(exc)
    else:
        raise AssertionError("an empty warehouse must not produce a score")


def test_load_da_facts_requires_the_table(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path)
    write_day(settings, DAY_ONE, base_rows())
    assert len(load_da_facts(settings)) == 3


def test_render_report_lists_the_checks_and_score() -> None:
    document = DocumentQuality(
        doc_id="2026-12-10",
        doc_date=DAY_ONE,
        rows=3,
        priced_rows=3,
        expected_rows=3,
        duplicate_rows=0,
        outlier_rows=0,
        unit_conflict_commodities=0,
        known_unit_commodities=2,
    )
    report = QualityReport(
        run_id="run-1",
        run_at=datetime(2026, 12, 21, tzinfo=UTC),
        dataset="da_daily",
        documents=(document,),
        rows=3,
        priced_rows=3,
        expected_rows=3,
        duplicate_rows=0,
        outlier_rows=0,
        unit_conflict_commodities=0,
        known_unit_commodities=2,
        srp_bulletins=3,
        srp_rows=533,
    )

    text = render_report(report)

    assert "# Data-quality report" in text
    assert "Generated: 2026-12-21" in text
    assert "Run: `run-1`" in text
    assert "**100.00 / 100**" in text
    assert "| `2026-12-10` | 2026-12-10 | 3 | 3 | 3 | 100.00% | 0 | 0 | 0 | 100.00 |" in text
    assert "DTI SRP facts: 533 rows in 3 bulletins" in text
    assert render_report(report, include_run_id=False) == render_report(
        report, include_run_id=False
    )


# --------------------------------------------------------------------------- #
# Committed report
# --------------------------------------------------------------------------- #
def test_committed_report_matches_the_current_warehouse() -> None:
    settings = get_settings()
    try:
        report = run_quality(settings, run_id="run-1", run_at=datetime(2026, 12, 21, tzinfo=UTC))
    except ValueError:
        pytest.skip("warehouse has no DA facts; run python -m palengke.warehouse.facts")
    rendered = render_report(report, include_run_id=False)
    committed = REPORT_PATH.read_text(encoding="utf-8")

    def without_volatile(text: str) -> list[str]:
        return [
            line.rstrip()
            for line in text.splitlines()
            if not line.startswith(("Generated:", "Run:", "- Run id:")) and line.strip()
        ]

    assert without_volatile(committed) == without_volatile(rendered)
