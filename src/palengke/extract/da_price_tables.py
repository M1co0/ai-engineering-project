"""Parse the DA Daily Price Index PDFs into typing rows.

The PDF is a Word table of COMMODITY, SPECIFICATION and PRICE PER UNIT. The
newest files use 3-column tables with a 5-column layout on two pages. The older
8-page files use 3-column tables with 7- or 9-column tables on three pages. The
wide layouts spread COMMODITY over several cells and put the price in the column
named by the header. Section headers appear as rows with an empty specification
and an empty price.

Run it on the cached PDFs:

    python -m palengke.extract.da_price_tables --limit 5
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import sys
from collections.abc import Iterable, Sequence
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import pdfplumber

from palengke.config import get_settings
from palengke.extract.models import ParsedPriceDocument, PriceRow, PriceStatus

logger = logging.getLogger("palengke.extract")

DATE_PAREN_RE = re.compile(
    r"\(\s*(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)\s*,\s*"
    r"(?P<month>[A-Z][a-z]+)\s+(?P<day>\d{1,2})\s*,\s*(?P<year>\d{4})\s*\)"
)
REGION_RE = re.compile(r"^(?P<region>.+Region.+\(.+\))\s*$")
MISSING_TOKENS = frozenset({"n/a", "na", "-", "--", "none", "no data"})
PRICE_CLEAN_RE = re.compile(r"[\s,P₱]")
UNIT_HEADER_RE = re.compile(r"\(P\s*/\s*(?P<unit>[A-Za-z]+)\)", re.IGNORECASE)


def normalize_cell(value: Any) -> str:
    """Collapse the line breaks and extra spaces that pdfplumber returns inside cells."""
    if value is None:
        return ""
    return " ".join(str(value).split())


def parse_price(raw: str) -> tuple[Decimal | None, PriceStatus]:
    """Turn a price cell into a Decimal, or mark it as missing.

    Handles thousands separators, a peso sign and the 'n/a' marker the DA uses
    when a commodity was not traded that day.
    """
    text = normalize_cell(raw)
    if not text or text.lower() in MISSING_TOKENS:
        return None, PriceStatus.MISSING
    cleaned = PRICE_CLEAN_RE.sub("", text)
    try:
        value = Decimal(cleaned)
    except InvalidOperation:
        return None, PriceStatus.MISSING
    if value <= 0:
        return None, PriceStatus.MISSING
    return value, PriceStatus.OBSERVED


def is_section_header(commodity: str, specification: str, price_cell: str) -> bool:
    """A section header is an all-caps label with no specification and no price."""
    if not commodity or specification or normalize_cell(price_cell):
        return False
    return commodity.upper() == commodity and any(ch.isalpha() for ch in commodity)


def read_document_header(page_text: str) -> tuple[date | None, str | None, str | None]:
    """Read the region, the printed date and the unit label from page 1 text."""
    region: str | None = None
    for line in page_text.splitlines():
        match = REGION_RE.match(line.strip())
        if match:
            region = match.group("region").strip()
            break

    doc_date: date | None = None
    date_match = DATE_PAREN_RE.search(page_text)
    if date_match:
        try:
            doc_date = datetime.strptime(
                f"{date_match.group('month')} {date_match.group('day')} {date_match.group('year')}",
                "%B %d %Y",
            ).date()
        except ValueError:
            doc_date = None

    unit_match = UNIT_HEADER_RE.search(page_text)
    unit_label = unit_match.group("unit") if unit_match else None
    return doc_date, region, unit_label


def rows_from_tables(
    tables: Iterable[Sequence[Sequence[Any]]],
    *,
    source_document_id: str,
    doc_date: date,
    region: str,
    unit_label: str | None = None,
    page_offset: int = 1,
    warnings: list[str] | None = None,
    initial_category: str | None = None,
) -> list[PriceRow]:
    """Convert pdfplumber tables into price rows.

    Pure function: it takes already-extracted tables, so it is easy to test
    without a PDF fixture. ``initial_category`` carries the section over a page
    break, because a new page does not repeat the section header.
    """
    collected: list[PriceRow] = []
    category: str | None = initial_category
    seen_columns = False
    saw_repeated_header = False

    for table_index, table in enumerate(tables):
        page_number = page_offset + table_index
        if not table:
            continue
        width = len(table[0])
        header = [normalize_cell(cell).upper() for cell in table[0]]
        price_col = next(
            (index for index, cell in enumerate(header) if "PREVAILING" in cell or "PRICE" in cell),
            None,
        )
        if width not in {3, 5, 7, 9} or price_col is None:
            # Pages 2 and up repeat the "PREVAILING RETAIL" header as a one-column table.
            flat = " ".join(normalize_cell(cell) for row in table for cell in row).upper()
            if "PREVAILING" in flat or "COMMODITY" in flat:
                saw_repeated_header = True
            elif warnings is not None:
                warnings.append(f"page {page_number}: table with {width} columns skipped")
            continue
        spec_col = next(
            (index for index, cell in enumerate(header) if cell.startswith("SPECIFICATION")),
            1 if width == 3 else 3,
        )
        seen_columns = True
        previous_was_header = False

        for raw_row in table:
            cells = [normalize_cell(cell) for cell in raw_row]
            if len(cells) < width:
                if warnings is not None:
                    warnings.append(f"page {page_number}: short row skipped: {raw_row!r}")
                continue
            if width == 3:
                commodity, specification, price_cell = cells[0], cells[1], cells[2]
                wrapper = ""
            else:
                # Wide layouts spread COMMODITY over several cells: the name in cell 1,
                # an optional wrapped category piece next, then SPECIFICATION and the
                # price in the column the header names. In the 9-cell layout two empty
                # cells follow the price.
                commodity = cells[0]
                wrapper = " ".join(cell for cell in cells[1:spec_col] if cell)
                specification = cells[spec_col]
                price_cell = cells[price_col]

            if commodity.upper() == "COMMODITY" or price_cell.upper().startswith("PREVAILING"):
                continue
            if wrapper and not commodity and not specification and not price_cell:
                # A category header that wraps onto a second row: "IMPORTED COMMERCIAL"
                # then "RICE". Join the pieces; a header in cell 1 starts a new category.
                category = f"{category} {wrapper}" if previous_was_header and category else wrapper
                previous_was_header = True
                continue
            if is_section_header(commodity, specification, price_cell):
                category = commodity
                previous_was_header = True
                continue
            if not commodity and not specification:
                continue
            previous_was_header = False

            price, status = parse_price(price_cell)
            unreadable = (
                status is PriceStatus.MISSING
                and price_cell
                and price_cell.lower() not in MISSING_TOKENS
            )
            if unreadable and warnings is not None:
                warnings.append(
                    f"page {page_number}: unreadable price {price_cell!r} for {commodity!r}"
                )

            collected.append(
                PriceRow(
                    doc_date=doc_date,
                    region=region,
                    category=category,
                    commodity=commodity,
                    specification=specification or None,
                    price_php=price,
                    price_status=status,
                    unit_label=unit_label,
                    source_document_id=source_document_id,
                    source_page=page_number,
                )
            )

    if not seen_columns and not saw_repeated_header and warnings is not None:
        warnings.append("no three-column tables found in this document")
    return collected


def parse_pdf(path: Path) -> ParsedPriceDocument:
    """Parse one cached DA price PDF from disk."""
    warnings: list[str] = []
    with pdfplumber.open(path) as pdf:
        page_count = len(pdf.pages)
        if page_count == 0:
            raise ValueError(f"{path} has no pages")
        first_text = pdf.pages[0].extract_text() or ""
        doc_date, region, unit_label = read_document_header(first_text)
        if doc_date is None:
            msg = f"{path}: no printed date found on page 1"
            raise ValueError(msg)

        rows: list[PriceRow] = []
        for page_index, page in enumerate(pdf.pages, start=1):
            text = page.extract_text() or ""
            if page_index > 1 and DATE_PAREN_RE.search(text):
                warnings.append(f"page {page_index} repeats a printed date; using page 1 date")
            page_rows = rows_from_tables(
                page.extract_tables(),
                source_document_id=path.stem,
                doc_date=doc_date,
                region=region or "unknown",
                unit_label=unit_label,
                page_offset=page_index,
                warnings=warnings,
                initial_category=rows[-1].category if rows else None,
            )
            rows.extend(page_rows)

    if region is None:
        warnings.append("no region line found on page 1")

    return ParsedPriceDocument(
        source_document_id=path.stem,
        doc_date=doc_date,
        region=region or "unknown",
        page_count=page_count,
        rows=tuple(rows),
        warnings=tuple(warnings),
    )


def summarize(documents: Sequence[ParsedPriceDocument]) -> str:
    """One line per document, plus the totals."""
    lines: list[str] = []
    total_rows = 0
    total_observed = 0
    for doc in documents:
        total_rows += len(doc.rows)
        total_observed += doc.observed_count
        lines.append(
            f"{doc.doc_date.isoformat()}  pages={doc.page_count}  rows={len(doc.rows)}  "
            f"priced={doc.observed_count}  warn={len(doc.warnings)}  {doc.region}"
        )
    lines.append(f"{len(documents)} documents, {total_rows} rows, {total_observed} with a price")
    return "\n".join(lines)


def sample_table(rows: Sequence[PriceRow], limit: int = 12) -> str:
    """Render a small fixed-width table so a human can check the columns."""
    header = (
        f"{'date':<10} {'page':>4}  {'category':<26} {'commodity':<38} "
        f"{'specification':<32} {'price':>9}"
    )
    lines = [header, "-" * len(header)]
    for row in rows[:limit]:
        price = f"{row.price_php:,.2f}" if row.price_php is not None else row.price_status.value
        category = (row.category or "")[:26]
        commodity = row.commodity[:38]
        specification = (row.specification or "")[:32]
        lines.append(
            f"{row.doc_date.isoformat():<10} {row.source_page:>4}  {category:<26} "
            f"{commodity:<38} {specification:<32} {price:>9}"
        )
    return "\n".join(lines)


def _run(args: argparse.Namespace) -> int:
    settings = get_settings()
    cache_dir: Path = Path(args.cache_dir) if args.cache_dir else settings.price_cache_dir
    paths = sorted(cache_dir.glob("*.pdf"))[-args.limit :] if cache_dir.is_dir() else []
    if not paths:
        logger.error("no cached PDFs in %s; run the fetcher first", cache_dir)
        return 1

    documents = [parse_pdf(path) for path in paths]
    print(summarize(documents))
    print()

    if args.json:
        payload = [doc.model_dump(mode="json") for doc in documents]
        print(json.dumps(payload, indent=2))
        return 0

    all_rows = [row for doc in documents for row in doc.rows]
    print(f"sample rows ({len(all_rows)} total):")
    print(sample_table(all_rows, limit=args.sample))

    warnings = [f"{doc.source_document_id}: {w}" for doc in documents for w in doc.warnings]
    if warnings:
        print(f"\nwarnings ({len(warnings)}, first 10):")
        for warning in warnings[:10]:
            print(f"  - {warning}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Command line entry point."""
    parser = argparse.ArgumentParser(description="Parse cached DA price PDFs into rows.")
    parser.add_argument(
        "--limit", type=int, default=5, help="How many of the newest PDFs to parse."
    )
    parser.add_argument("--cache-dir", default=None, help="Folder with the cached PDFs.")
    parser.add_argument("--sample", type=int, default=12, help="How many sample rows to print.")
    parser.add_argument("--json", action="store_true", help="Print every parsed row as JSON.")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    return _run(args)


if __name__ == "__main__":
    sys.exit(main())
