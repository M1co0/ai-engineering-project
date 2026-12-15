"""Tests for the DA price table parser."""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from palengke.config import get_settings
from palengke.extract.da_price_tables import (
    is_section_header,
    normalize_cell,
    parse_pdf,
    parse_price,
    read_document_header,
    rows_from_tables,
    sample_table,
    summarize,
)
from palengke.extract.models import PriceStatus

DOC_DATE = date(2026, 12, 13)
PAGE_ONE_TEXT = """Department of Agriculture
DAILY PRICE INDEX
National Capital Region (NCR)
(Sunday, December 13, 2026)
Prevailing Retail Price of Agri-fishery Commodities in Selected Wet Markets
PREVAILING RETAIL
COMMODITY SPECIFICATION PRICE PER UNIT
(P/UNIT)
"""

TABLE = [
    ["COMMODITY", "SPECIFICATION", "PREVAILING RETAIL\nPRICE PER UNIT\n(P/UNIT)"],
    ["IMPORTED COMMERCIAL RICE", "", ""],
    ["Basmati", "", "133.33"],
    ["Glutinous", "", "n/a"],
    ["Other Special Rice", "White Rice", "61.31"],
    ["LEGUMES", "", ""],
    ["Mungbean", "Dried,\nGreen", "1,145.04"],
]


def _rows(table=TABLE, **kwargs):
    defaults = {
        "source_document_id": "2026-12-13",
        "doc_date": DOC_DATE,
        "region": "National Capital Region (NCR)",
        "unit_label": "UNIT",
    }
    defaults.update(kwargs)
    return rows_from_tables([table], **defaults)


def test_normalize_cell_collapses_whitespace():
    assert normalize_cell("Dried,\n  Green ") == "Dried, Green"
    assert normalize_cell(None) == ""


@pytest.mark.parametrize(
    ("raw", "price", "status"),
    [
        ("133.33", Decimal("133.33"), PriceStatus.OBSERVED),
        ("1,145.04", Decimal("1145.04"), PriceStatus.OBSERVED),
        ("₱60.30", Decimal("60.30"), PriceStatus.OBSERVED),
        ("n/a", None, PriceStatus.MISSING),
        ("N/A", None, PriceStatus.MISSING),
        ("-", None, PriceStatus.MISSING),
        ("", None, PriceStatus.MISSING),
        ("abc", None, PriceStatus.MISSING),
        ("0", None, PriceStatus.MISSING),
    ],
)
def test_parse_price(raw, price, status):
    assert parse_price(raw) == (price, status)


def test_section_header_detection():
    assert is_section_header("LEGUMES", "", "")
    assert is_section_header("FISHERIES AND SEAFOOD", "", "")
    assert not is_section_header("Mungbean", "Dried, Green", "")
    assert not is_section_header("LEGUMES", "", "10.00")
    assert not is_section_header("", "", "")


def test_read_document_header():
    doc_date, region, unit = read_document_header(PAGE_ONE_TEXT)
    assert doc_date == DOC_DATE
    assert region == "National Capital Region (NCR)"
    assert unit == "UNIT"


def test_read_document_header_without_date():
    doc_date, region, _ = read_document_header("no header here")
    assert doc_date is None
    assert region is None


def test_rows_skip_header_and_track_category():
    rows = _rows()
    assert [row.commodity for row in rows] == [
        "Basmati",
        "Glutinous",
        "Other Special Rice",
        "Mungbean",
    ]
    assert rows[0].category == "IMPORTED COMMERCIAL RICE"
    assert rows[2].category == "IMPORTED COMMERCIAL RICE"
    assert rows[3].category == "LEGUMES"


def test_rows_carry_provenance_and_status():
    rows = _rows()
    assert all(row.doc_date == DOC_DATE for row in rows)
    assert all(row.source_document_id == "2026-12-13" for row in rows)
    assert all(row.source_page == 1 for row in rows)
    assert all(row.region == "National Capital Region (NCR)" for row in rows)
    assert rows[1].price_status is PriceStatus.MISSING
    assert rows[1].price_php is None
    assert rows[0].price_php == Decimal("133.33")


def test_rows_handle_second_page_offset():
    rows = rows_from_tables(
        [TABLE],
        source_document_id="2026-12-13",
        doc_date=DOC_DATE,
        region="NCR",
        page_offset=2,
    )
    assert all(row.source_page == 2 for row in rows)


def test_rows_skip_wrong_column_count_and_warn():
    warnings: list[str] = []
    rows = rows_from_tables(
        [[["NOTES ON THIS REPORT"]]],
        source_document_id="x",
        doc_date=DOC_DATE,
        region="NCR",
        warnings=warnings,
    )
    assert rows == []
    assert any("columns" in warning for warning in warnings)


def test_repeated_page_header_is_skipped_silently():
    warnings: list[str] = []
    rows = rows_from_tables(
        [[["PREVAILING RETAIL"]]],
        source_document_id="x",
        doc_date=DOC_DATE,
        region="NCR",
        warnings=warnings,
    )
    assert rows == []
    assert warnings == []


def test_unreadable_price_produces_warning():
    warnings: list[str] = []
    table = [["COMMODITY", "SPECIFICATION", "PRICE"], ["Rice", "", "N/C"]]
    rows = rows_from_tables(
        [table],
        source_document_id="x",
        doc_date=DOC_DATE,
        region="NCR",
        warnings=warnings,
    )
    assert rows[0].price_status is PriceStatus.MISSING
    assert any("unreadable" in warning for warning in warnings)


def test_rows_carry_section_over_a_page_break():
    rows = rows_from_tables(
        [[["COMMODITY", "SPECIFICATION", "PRICE"], ["Okra", "", "40.00"]]],
        source_document_id="x",
        doc_date=DOC_DATE,
        region="NCR",
        initial_category="LOWLAND VEGETABLES",
    )
    assert rows[0].category == "LOWLAND VEGETABLES"


def test_sample_table_and_summary_render():
    rows = _rows()
    table = sample_table(rows, limit=2)
    assert "2026-12-13" in table
    assert "Basmati" in table
    assert "missing" in table
    assert table.count("\n") == 3  # header, rule, two rows

    from palengke.extract.models import ParsedPriceDocument

    doc = ParsedPriceDocument(
        source_document_id="2026-12-13",
        doc_date=DOC_DATE,
        region="National Capital Region (NCR)",
        page_count=12,
        rows=tuple(rows),
    )
    summary = summarize([doc])
    assert "rows=4" in summary
    assert "priced=3" in summary
    assert "1 documents" in summary


def test_parses_real_cached_pdf_when_available():
    cache_dir: Path = get_settings().price_cache_dir
    pdfs = sorted(cache_dir.glob("*.pdf"))
    if not pdfs:
        pytest.skip("no cached PDFs; run the fetcher first")

    doc = parse_pdf(pdfs[-1])
    assert doc.page_count >= 1
    assert doc.doc_date == date.fromisoformat(pdfs[-1].stem)
    assert len(doc.rows) > 200
    assert doc.observed_count > 100
    assert all(row.price_php is None or row.price_php > 0 for row in doc.rows)
    assert "Milkfish" in " ".join(row.commodity for row in doc.rows)
