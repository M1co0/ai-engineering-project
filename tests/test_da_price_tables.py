"""Tests for the DA price table parser.

The 5-column layout appears on pages 1 and 3 of 7 gold-set PDFs.
"""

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

FIVE_COLUMN_TABLE = [
    ["COMMODITY", None, None, "SPECIFICATION", "PREVAILING RETAIL PRICE PER\nUNIT (P/UNIT)"],
    ["", "IMPORTED COMMERCIAL", "", "", ""],
    [None, "RICE", None, None, None],
    ["Basmati", None, None, "", "196.00"],
    ["Other Special Rice", None, None, "White Rice", "61.73"],
    ["LOCAL COMMERCIAL RICE", "", "", "", ""],
    ["Glutinous", None, None, None, "80.60"],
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


# --------------------------------------------------------------------------- #
# Five-column layout (pages 1 and 3 of 7 gold-set PDFs)
# --------------------------------------------------------------------------- #
def test_five_column_table_reads_spec_and_price_and_joins_wrapped_header():
    warnings: list[str] = []
    rows = rows_from_tables(
        [FIVE_COLUMN_TABLE],
        source_document_id="2026-11-23",
        doc_date=DOC_DATE,
        region="NCR",
        warnings=warnings,
    )

    assert [row.commodity for row in rows] == ["Basmati", "Other Special Rice", "Glutinous"]
    assert [row.specification for row in rows] == [None, "White Rice", None]
    assert [row.price_php for row in rows] == [
        Decimal("196.00"),
        Decimal("61.73"),
        Decimal("80.60"),
    ]
    assert rows[0].category == "IMPORTED COMMERCIAL RICE"
    assert rows[1].category == "IMPORTED COMMERCIAL RICE"
    assert rows[2].category == "LOCAL COMMERCIAL RICE"
    assert warnings == []


def test_five_column_table_header_in_cell_one_starts_a_new_category():
    table = [
        ["COMMODITY", "", "", "SPECIFICATION", "PREVAILING RETAIL PRICE PER UNIT (P/UNIT)"],
        ["Tilapia", "", "", "Fresh", "156.64"],
        ["", "LIVESTOCK & POULTRY", "", "", ""],
        ["", "PRODUCTS", "", "", ""],
        ["BEEF", "", "", "", ""],
        ["Brisket (Punta y Pecho), Local", "", "", "Fresh", "448.99"],
    ]
    rows = rows_from_tables(
        [table],
        source_document_id="2026-11-23",
        doc_date=DOC_DATE,
        region="NCR",
        initial_category="FISHERIES AND SEAFOOD",
    )

    assert [row.commodity for row in rows] == ["Tilapia", "Brisket (Punta y Pecho), Local"]
    assert rows[0].category == "FISHERIES AND SEAFOOD"
    assert rows[1].category == "BEEF"
    assert rows[1].price_php == Decimal("448.99")


def test_five_column_table_keeps_a_missing_price():
    table = [
        ["COMMODITY", "", "", "SPECIFICATION", "PRICE"],
        ["Yellow-Fin Tuna (Tambakol), Imported", "", "", "Frozen", "n/a"],
    ]
    rows = rows_from_tables(
        [table],
        source_document_id="x",
        doc_date=DOC_DATE,
        region="NCR",
    )
    assert rows[0].price_status is PriceStatus.MISSING
    assert rows[0].price_php is None
    assert rows[0].specification == "Frozen"


def test_five_column_real_pdfs_parse_308_rows_when_cached():
    cache_dir: Path = get_settings().price_cache_dir
    paths = [cache_dir / f"{day}.pdf" for day in ("2026-11-23", "2026-11-24", "2026-11-25")]
    if not all(path.is_file() for path in paths):
        pytest.skip("5-column gold PDFs are not cached; run the DA fetcher first")
    for path in paths:
        doc = parse_pdf(path)
        assert len(doc.rows) == 308, path.name
        assert doc.warnings == (), path.name


# --------------------------------------------------------------------------- #
# Older 8-page layout: 7- and 9-column tables
# --------------------------------------------------------------------------- #
SEVEN_COLUMN_TABLE = [
    ["COMMODITY", "", "", "SPECIFICATION", "", "", "PREVAILING RETAIL PRICE PER UNIT (P/UNIT)"],
    ["Pork Loin, Local", "", "", "", "", "", "395.91"],
    ["", "OTHER LIVESTOCK MEAT", "", "", "", "", ""],
    ["", "PRODUCTS", "", "", "", "", ""],
    ["Carabeef Forequarter, Local", "", "", "", "", "", "326.67"],
    ["", "POULTRY PRODUCTS", "", "", "", "", ""],
    ["Chicken Breast, Local", "", "", "Magnolia", "", "", "213.75"],
]

NINE_COLUMN_TABLE = [
    [
        "COMMODITY",
        "",
        "",
        "SPECIFICATION",
        "",
        "",
        "PREVAILING RETAIL PRICE PER UNIT (P/UNIT)",
        "",
        "",
    ],
    ["", "IMPORTED COMMERCIAL RICE", "", "", "", "", "", "", ""],
    ["Basmati Rice", "", "", "", "", "", "n/a", "", ""],
    ["Other Special Rice", "", "", "White Rice", "", "", "59.67", "", ""],
    ["LOCAL COMMERCIAL RICE", "", "", "", "", "", "", "", ""],
    ["Glutinous Rice", "", "", "", "", "", "70.00", "", ""],
]


def test_seven_column_table_reads_spec_and_price_from_the_header():
    warnings: list[str] = []
    rows = rows_from_tables(
        [SEVEN_COLUMN_TABLE],
        source_document_id="2026-06-14",
        doc_date=DOC_DATE,
        region="NCR",
        warnings=warnings,
    )

    assert [row.commodity for row in rows] == [
        "Pork Loin, Local",
        "Carabeef Forequarter, Local",
        "Chicken Breast, Local",
    ]
    assert [row.price_php for row in rows] == [
        Decimal("395.91"),
        Decimal("326.67"),
        Decimal("213.75"),
    ]
    assert rows[0].category is None
    assert rows[1].category == "OTHER LIVESTOCK MEAT PRODUCTS"
    assert rows[2].category == "POULTRY PRODUCTS"
    assert rows[2].specification == "Magnolia"
    assert warnings == []


def test_nine_column_table_reads_the_price_before_the_trailing_empty_cells():
    rows = rows_from_tables(
        [NINE_COLUMN_TABLE],
        source_document_id="2026-06-14",
        doc_date=DOC_DATE,
        region="NCR",
    )

    assert [row.commodity for row in rows] == [
        "Basmati Rice",
        "Other Special Rice",
        "Glutinous Rice",
    ]
    assert [row.category for row in rows] == [
        "IMPORTED COMMERCIAL RICE",
        "IMPORTED COMMERCIAL RICE",
        "LOCAL COMMERCIAL RICE",
    ]
    assert rows[0].price_status is PriceStatus.MISSING
    assert rows[0].price_php is None
    assert rows[1].specification == "White Rice"
    assert rows[1].price_php == Decimal("59.67")
    assert rows[2].price_php == Decimal("70.00")


def test_old_eight_page_pdf_parses_wide_pages_when_cached():
    cache_dir: Path = get_settings().price_cache_dir
    path = cache_dir / "2026-06-14.pdf"
    if not path.is_file():
        pytest.skip("old 8-page gold PDF is not cached; run the DA fetcher first")

    doc = parse_pdf(path)
    assert len(doc.rows) > 200
    assert doc.warnings == ()
    basmati = next(row for row in doc.rows if row.commodity == "Basmati Rice")
    assert basmati.source_page == 1
    assert basmati.category == "IMPORTED COMMERCIAL RICE"
    chicken = next(
        row for row in doc.rows if row.commodity == "Chicken Breast, Local" and row.source_page == 4
    )
    assert chicken.category == "POULTRY PRODUCTS"
    assert chicken.specification == "Magnolia"
