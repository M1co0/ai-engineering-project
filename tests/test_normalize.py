"""Tests for the normalised rows."""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from palengke.config import get_settings
from palengke.extract.aliases import Origin
from palengke.extract.da_price_tables import parse_pdf
from palengke.extract.models import (
    NormalizedPriceDocument,
    ParsedPriceDocument,
    PriceRow,
    PriceStatus,
)
from palengke.extract.normalize import (
    normalize_document,
    normalize_row,
    sample_table,
    summarize,
    unmatched_names,
)
from palengke.extract.units import Unit, UnitBasis

DOC_DATE = date(2026, 12, 13)
REGION = "National Capital Region (NCR)"


def _price_row(**overrides) -> PriceRow:
    values = {
        "doc_date": DOC_DATE,
        "region": REGION,
        "category": "FISHERIES AND SEAFOOD",
        "commodity": "Roundscad (Galunggong), Local",
        "specification": "Male, Medium (12-14 pcs/kg), Fresh or Chilled",
        "price_php": Decimal("242.00"),
        "price_status": PriceStatus.OBSERVED,
        "unit_label": "UNIT",
        "source_document_id": "2026-12-13",
        "source_page": 2,
    }
    values.update(overrides)
    return PriceRow(**values)


def test_normalize_row_adds_id_origin_and_unit():
    row = normalize_row(_price_row())

    assert row.commodity_id == "galunggong"
    assert row.canonical_name == "Roundscad (Galunggong)"
    assert row.origin is Origin.LOCAL
    assert row.alias_matched
    assert row.unit is Unit.KILOGRAM
    assert row.unit_basis is UnitBasis.CATEGORY


def test_normalize_row_keeps_the_printed_name_and_provenance():
    row = normalize_row(_price_row())
    assert row.commodity == "Roundscad (Galunggong), Local"
    assert row.source_document_id == "2026-12-13"
    assert row.source_page == 2
    assert row.price_php == Decimal("242.00")
    assert row.price_status is PriceStatus.OBSERVED


def test_normalize_row_keeps_a_missing_price():
    row = normalize_row(_price_row(price_php=None, price_status=PriceStatus.MISSING))
    assert row.price_php is None
    assert row.price_status is PriceStatus.MISSING
    assert row.unit is Unit.KILOGRAM


def test_normalize_row_marks_an_unknown_name():
    row = normalize_row(_price_row(category="FRUITS", commodity="Guyabano", specification=None))
    assert row.alias_matched is False
    assert row.commodity_id == "fruits_guyabano"


def test_normalize_document_counts_units_and_warns():
    document = ParsedPriceDocument(
        source_document_id="2026-12-13",
        doc_date=DOC_DATE,
        region=REGION,
        page_count=12,
        rows=(
            _price_row(),
            _price_row(
                category="EGG",
                commodity="Chicken Egg (White, Medium)",
                specification="56-60 grams/pc",
                price_php=Decimal("9.50"),
            ),
        ),
    )
    normalised = normalize_document(document)

    assert len(normalised.rows) == 2
    assert normalised.observed_count == 2
    assert normalised.unit_counts == {"kg": 1, "pc": 1, "liter": 0, "unknown": 0}
    assert normalised.alias_coverage == 1.0
    assert normalised.warnings == ()


def test_normalize_document_warns_about_unknown_units():
    document = ParsedPriceDocument(
        source_document_id="2026-12-13",
        doc_date=DOC_DATE,
        region=REGION,
        page_count=12,
        rows=(
            _price_row(
                category="LOWLAND VEGETABLES",
                commodity="Eggplant",
                specification="3-4 Small Bundles",
            ),
        ),
    )
    normalised = normalize_document(document)

    assert normalised.unit_counts["unknown"] == 1
    assert any("no clear unit" in warning for warning in normalised.warnings)


def test_summarize_and_sample_table_render():
    document = ParsedPriceDocument(
        source_document_id="2026-12-13",
        doc_date=DOC_DATE,
        region=REGION,
        page_count=12,
        rows=(_price_row(),),
    )
    normalised = [normalize_document(document)]

    summary = summarize(normalised)
    assert "kg=1" in summary
    assert "1 documents" in summary

    table = sample_table(normalised[0].rows, limit=5)
    assert "commodity_id" in table
    assert "galunggong" in table
    assert "242.00" in table


def test_unmatched_names_are_counted_and_sorted():
    rows = [
        normalize_row(_price_row(category="FRUITS", commodity="Guyabano", specification=None)),
        normalize_row(_price_row(category="FRUITS", commodity="Guyabano", specification=None)),
        normalize_row(_price_row()),
        normalize_row(_price_row(category="FRUITS", commodity="Kiat-Kiat", specification=None)),
    ]
    assert unmatched_names(rows) == [("Guyabano", 2), ("Kiat-Kiat", 1)]


def test_parses_and_normalizes_a_real_cached_pdf_when_available():
    cache_dir: Path = get_settings().price_cache_dir
    pdfs = sorted(cache_dir.glob("*.pdf"))
    if not pdfs:
        pytest.skip("no cached PDFs; run the fetcher first")

    document = normalize_document(parse_pdf(pdfs[-1]))

    assert isinstance(document, NormalizedPriceDocument)
    assert len(document.rows) > 200
    assert all(row.commodity_id for row in document.rows)
    assert all(row.source_page >= 1 for row in document.rows)
    # The curated table covers about a third of the printed names today; the rest
    # get a stable id from the section and the name. The share grows with the gold set.
    assert document.alias_coverage > 0.3
    assert document.unit_counts["kg"] > 150
    assert document.unit_counts["unknown"] < 40
