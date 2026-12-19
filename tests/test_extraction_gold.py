"""Tests for the Day 8 extraction gold set, accuracy scoring and report."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from palengke.config import get_settings
from palengke.evaluate.extraction import (
    DocumentScore,
    ExtractionReport,
    GoldRow,
    baseline_failures,
    baseline_path,
    documents_path,
    evaluate_gold,
    gold_path,
    load_baseline,
    load_documents,
    load_gold,
    render_report,
    score_document,
)
from palengke.extract.models import PriceStatus

REPORT_PATH = Path(__file__).parent.parent / "reports" / "extraction.md"


def make_gold(
    *,
    doc_id: str = "doc",
    source: str = "da",
    page: int = 1,
    commodity: str = "Rice",
    specification: str = "",
    unit: str = "",
    price: str | None = "50.00",
) -> GoldRow:
    return GoldRow(
        doc_id=doc_id,
        source=source,
        page=page,
        commodity=commodity,
        specification=specification,
        unit=unit,
        price=Decimal(price) if price is not None else None,
        price_status=PriceStatus.OBSERVED if price is not None else PriceStatus.MISSING,
    )


# --------------------------------------------------------------------------- #
# Committed gold files
# --------------------------------------------------------------------------- #
def test_gold_set_has_30_documents_and_valid_labels() -> None:
    settings = get_settings()
    documents = load_documents(documents_path(settings))
    gold = load_gold(gold_path(settings))

    assert len(documents) == 30
    assert sum(doc.source == "da" for doc in documents) == 27
    assert sum(doc.source == "dti" for doc in documents) == 3
    assert len({doc.doc_id for doc in documents}) == 30
    assert all(len(doc.sha256) == 64 for doc in documents)
    assert all(doc.page_count >= 1 for doc in documents)
    assert all(doc.gold_rows >= 1 for doc in documents)

    by_doc: dict[str, list[GoldRow]] = {doc.doc_id: [] for doc in documents}
    for row in gold:
        assert row.doc_id in by_doc, f"gold row for an unknown document {row.doc_id}"
        by_doc[row.doc_id].append(row)
    for doc in documents:
        assert len(by_doc[doc.doc_id]) == doc.gold_rows, doc.doc_id
        assert all(row.source == doc.source for row in by_doc[doc.doc_id])
        assert all(1 <= row.page <= doc.page_count for row in by_doc[doc.doc_id])

    # The two unusual files are labelled and noted.
    notes = {doc.doc_id: doc.notes for doc in documents}
    assert "pages 1 and 3" in notes["2026-11-23"]
    assert "November 13, 2026" in notes["2026-11-25"]


def test_gold_labels_follow_the_schema() -> None:
    gold = load_gold(gold_path(get_settings()))
    for row in gold:
        assert row.commodity
        if row.source == "da":
            assert row.unit == ""
        else:
            assert row.unit
            assert row.specification == ""
            assert row.price_status is PriceStatus.OBSERVED
        if row.price_status is PriceStatus.OBSERVED:
            assert row.price is not None and row.price > 0
        else:
            assert row.price is None
    assert any(row.price_status is PriceStatus.MISSING for row in gold)


# --------------------------------------------------------------------------- #
# Scoring
# --------------------------------------------------------------------------- #
def test_score_document_separates_missing_rows_from_wrong_prices() -> None:
    gold = [
        make_gold(commodity="Rice", price="50.00"),
        make_gold(commodity="Corn", price="20.00"),
        make_gold(commodity="Salt", price=None),
    ]
    parsed = [
        (1, "Rice", "", Decimal("50.00")),
        (1, "Corn", "", Decimal("25.00")),
    ]
    score, mismatches = score_document("doc", "da", gold, parsed)

    assert score.gold_rows == 3
    assert score.rows_found == 2
    assert score.prices_correct == 1
    assert score.exact_accuracy == pytest.approx(1 / 3)
    assert score.price_accuracy == 0.5
    assert score.row_recall == pytest.approx(2 / 3)
    assert [item.kind for item in mismatches] == ["wrong_price", "missing_row"]
    assert "gold 20.00, parsed 25.00" in mismatches[0].describe()
    assert "row not found" in mismatches[1].describe()
    assert "gold price missing" in mismatches[1].describe()


def test_score_document_matches_dti_rows_on_item_and_unit() -> None:
    gold = [
        make_gold(source="dti", commodity="Atami", unit="155g", price="22.50"),
        make_gold(source="dti", commodity="Atami", unit="200g", price="30.00"),
    ]
    parsed = [
        (1, "Atami", "155g", Decimal("22.50")),
        (1, "Atami", "200g", Decimal("31.00")),
    ]
    score, mismatches = score_document("dti-srp-test", "dti", gold, parsed)

    assert score.prices_correct == 1
    assert len(mismatches) == 1
    assert mismatches[0].kind == "wrong_price"


def test_render_report_lists_the_summary_and_mismatches() -> None:
    gold = [make_gold(commodity="Rice", price="50.00"), make_gold(commodity="Corn")]
    score, mismatches = score_document("doc-1", "da", gold, [])
    report = ExtractionReport(documents=(score,), mismatches=tuple(mismatches))

    text = render_report(report, generated_on=date(2026, 12, 19))
    assert "Generated: 2026-12-19" in text
    assert "| Gold rows | Labels across 1 documents | 2 |" in text
    assert "0.00% (0 of 2)" in text
    assert "## Mismatches (2)" in text
    assert "### `doc-1`" in text
    assert "row not found" in text


def test_baseline_gate_fails_only_on_a_real_drop() -> None:
    score = DocumentScore(
        doc_id="doc-1",
        source="da",
        gold_rows=100,
        rows_found=90,
        prices_correct=90,
        parsed_rows=100,
    )
    report = ExtractionReport(documents=(score,), mismatches=())
    baseline = {"row_recall": 0.90, "price_accuracy": 1.0, "exact_accuracy": 0.90}

    assert baseline_failures(report, baseline) == []
    assert baseline_failures(report, baseline, tolerance=0.0) == []

    stricter = {"row_recall": 0.92, "price_accuracy": 1.0, "exact_accuracy": 0.92}
    failures = baseline_failures(report, stricter, tolerance=0.01)
    assert len(failures) == 2
    assert all("below the baseline floor" in message for message in failures)


# --------------------------------------------------------------------------- #
# Gate on the cached PDFs
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="module")
def cached_report() -> ExtractionReport:
    """Score the cached gold PDFs once, and skip when some are not cached."""
    settings = get_settings()
    report = evaluate_gold(settings)
    if report.missing_documents:
        pytest.skip(
            f"{len(report.missing_documents)} gold PDFs are not cached; "
            "run the DA and DTI fetchers first"
        )
    return report


def test_extraction_accuracy_meets_committed_baseline(cached_report: ExtractionReport) -> None:
    settings = get_settings()
    report = cached_report
    assert len(report.documents) == 30
    assert report.total_gold_rows == 1353
    failures = baseline_failures(report, load_baseline(baseline_path(settings)))
    assert failures == []


def test_committed_report_matches_the_current_parse(cached_report: ExtractionReport) -> None:
    rendered = render_report(cached_report, generated_on=date(2026, 12, 19))
    committed = REPORT_PATH.read_text(encoding="utf-8")

    def without_date(text: str) -> list[str]:
        return [
            line.rstrip()
            for line in text.splitlines()
            if not line.startswith("Generated:") and line.strip()
        ]

    assert without_date(committed) == without_date(rendered)
