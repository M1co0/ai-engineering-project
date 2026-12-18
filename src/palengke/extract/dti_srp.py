"""Parse the DTI SRP bulletin PDFs into typed rows and normalised rows.

Each bulletin is one A3 poster. The page is laid out as up to four vertical
columns of ``item | unit | SRP`` tables, headed ``BASIC NECESSITIES`` or
``PRIME COMMODITIES``:

* One table can hold more than one column group (6 or 12 columns).
* A column is read top to bottom. A category header, like ``CANNED SARDINES IN
  TOMATO SAUCE``, covers the rows below it. When a column fills up, the category
  carries over to the top of the next column.
* A ``PRIME COMMODITIES`` line inside a column switches the section.
* A row with only a name is a category header. A row with name, unit and price
  is an SRP item.

Read the cached bulletins and print sample rows:

    python -m palengke.extract.dti_srp --sample 12
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import sys
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import pdfplumber

from palengke.config import get_settings
from palengke.extract.aliases import slug
from palengke.extract.da_price_tables import normalize_cell
from palengke.extract.models import (
    NormalizedSrpDocument,
    NormalizedSrpRow,
    ParsedSrpDocument,
    SrpRow,
    SrpSection,
)
from palengke.extract.srp_aliases import resolve_srp_category, resolve_srp_item
from palengke.ingest.dti_srp import spec_for_filename

logger = logging.getLogger("palengke.extract")

EFFECTIVE_RE = re.compile(
    r"effective\s+(?P<start_day>\d{1,2})\s+(?P<start_month>[A-Za-z]+)(?:\s+(?P<start_year>\d{4}))?"
    r"(?:\s+until\s+(?P<end_day>\d{1,2})\s+(?P<end_month>[A-Za-z]+)(?:\s+(?P<end_year>\d{4}))?)?",
    re.IGNORECASE,
)
PRICE_CLEAN_RE = re.compile(r"[\s,P₱]")

SECTIONS: dict[str, SrpSection] = {
    "BASIC NECESSITIES": SrpSection.BASIC_NECESSITIES,
    "PRIME COMMODITIES": SrpSection.PRIME_COMMODITIES,
}


def _month_date(day: str, month: str, year: int) -> date | None:
    try:
        return datetime.strptime(f"{int(day)} {month.title()} {year}", "%d %B %Y").date()
    except ValueError:
        return None


def parse_effective_dates(page_text: str) -> tuple[date | None, date | None]:
    """Read the printed validity line, like ``effective 02 February until 10 May 2026``.

    The start date sometimes has no year (``effective 02 February until 10 May
    2026``). In that case the year comes from the end date. Returns
    ``(effective_from, effective_until)``. The end date is None when the bulletin
    is open-ended, as in ``effective 11 May 2026``.
    """
    match = EFFECTIVE_RE.search(page_text)
    if match is None:
        return None, None

    end_year = int(match.group("end_year")) if match.group("end_year") else None
    end = (
        _month_date(match.group("end_day"), match.group("end_month"), end_year)
        if match.group("end_day") and end_year is not None
        else None
    )

    start_year = int(match.group("start_year")) if match.group("start_year") else end_year
    if start_year is None:
        return None, end
    start = _month_date(match.group("start_day"), match.group("start_month"), start_year)
    if start is None:
        return None, end
    if end is not None and start > end:
        # The start month is later in the year than the end month, so the start
        # fell in the previous year.
        start = _month_date(match.group("start_day"), match.group("start_month"), start_year - 1)
    return start, end


def parse_srp_price(raw: str) -> Decimal | None:
    """Turn an SRP cell into a positive Decimal, or None when it is not a price."""
    text = normalize_cell(raw)
    if not text:
        return None
    try:
        value = Decimal(PRICE_CLEAN_RE.sub("", text))
    except InvalidOperation:
        return None
    if value <= 0:
        return None
    return value


@dataclass
class SrpTableState:
    """Section and category carried from one column to the next."""

    section: SrpSection | None = None
    category: str | None = None


def _is_group_header(cells: list[str], start: int) -> bool:
    return (
        len(cells) > start + 2
        and cells[start + 1].upper() == "UNIT"
        and cells[start + 2].upper() == "SRP"
    )


def rows_from_srp_tables(
    tables: Sequence[Sequence[Sequence[Any]]],
    *,
    bulletin_id: str,
    source_url: str = "",
    source_page: int = 1,
    warnings: list[str] | None = None,
    state: SrpTableState | None = None,
) -> list[SrpRow]:
    """Convert pdfplumber tables from one page into SRP rows.

    Pure function: it takes already-extracted tables, so it is easy to test
    without a PDF. ``state`` carries the section and category across column
    breaks and pages; pass the same state object to chain calls.
    """
    state = state or SrpTableState()
    collected: list[SrpRow] = []

    for table_index, table in enumerate(tables, start=1):
        if not table:
            continue
        header = [normalize_cell(cell) for cell in table[0]]
        if len(header) < 3 or len(header) % 3 != 0:
            if warnings is not None:
                warnings.append(
                    f"page {source_page}: table {table_index} has {len(header)} columns, skipped"
                )
            continue
        for group in range(len(header) // 3):
            start = group * 3
            if _is_group_header(header, start):
                named = SECTIONS.get(header[start].upper())
                if named is not None:
                    state.section = named
            elif warnings is not None:
                warnings.append(
                    f"page {source_page}: table {table_index} column {group + 1} "
                    "has no UNIT/SRP header"
                )

            for raw_row in table[1:]:
                cells = [normalize_cell(cell) for cell in raw_row]
                if len(cells) < start + 3:
                    cells += [""] * (start + 3 - len(cells))
                name, unit, price_text = cells[start], cells[start + 1], cells[start + 2]
                if not (name or unit or price_text):
                    continue

                if not unit and not price_text and name.upper() in SECTIONS:
                    state.section = SECTIONS[name.upper()]
                    state.category = None
                    continue
                if name and not unit and not price_text:
                    state.category = name
                    continue
                if not (name and unit and price_text):
                    if warnings is not None:
                        warnings.append(
                            f"page {source_page}: incomplete SRP row "
                            f"({name!r}, {unit!r}, {price_text!r})"
                        )
                    continue
                price = parse_srp_price(price_text)
                if price is None:
                    if warnings is not None:
                        warnings.append(
                            f"page {source_page}: unreadable SRP {price_text!r} for {name!r}"
                        )
                    continue
                if state.section is None:
                    if warnings is not None:
                        warnings.append(
                            f"page {source_page}: SRP row for {name!r} is before any section header"
                        )
                    continue

                collected.append(
                    SrpRow(
                        bulletin_id=bulletin_id,
                        section=state.section,
                        category=state.category,
                        item=name,
                        unit=unit,
                        srp_php=price,
                        source_url=source_url,
                        source_page=source_page,
                    )
                )
    return collected


def parse_srp_pdf(
    path: Path,
    *,
    bulletin_id: str | None = None,
    source_url: str = "",
) -> ParsedSrpDocument:
    """Parse one cached DTI SRP bulletin PDF from disk."""
    doc_id = bulletin_id or slug(path.stem) or "dti_srp"
    warnings: list[str] = []
    with pdfplumber.open(path) as pdf:
        page_count = len(pdf.pages)
        if page_count == 0:
            raise ValueError(f"{path} has no pages")
        first_text = pdf.pages[0].extract_text() or ""
        effective_from, effective_until = parse_effective_dates(first_text)
        if effective_from is None:
            msg = f"{path}: no effective date found on page 1"
            raise ValueError(msg)

        state = SrpTableState()
        rows: list[SrpRow] = []
        for page_index, page in enumerate(pdf.pages, start=1):
            rows.extend(
                rows_from_srp_tables(
                    page.extract_tables(),
                    bulletin_id=doc_id,
                    source_url=source_url,
                    source_page=page_index,
                    warnings=warnings,
                    state=state,
                )
            )

    if effective_until is not None and effective_until <= effective_from:
        warnings.append(
            f"effective end date {effective_until.isoformat()} is not after "
            f"start date {effective_from.isoformat()}"
        )
    if not rows:
        warnings.append("no SRP rows found in this document")

    return ParsedSrpDocument(
        bulletin_id=doc_id,
        effective_from=effective_from,
        effective_until=effective_until,
        source_url=source_url,
        page_count=page_count,
        rows=tuple(rows),
        warnings=tuple(warnings),
    )


def normalize_srp_row(row: SrpRow) -> NormalizedSrpRow:
    """Add the category id, the item id and the market split to one SRP row."""
    category_match = resolve_srp_category(row.category)
    item_match = resolve_srp_item(row.item, row.unit, row.category)
    return NormalizedSrpRow(
        bulletin_id=row.bulletin_id,
        section=row.section,
        category=row.category,
        item=row.item,
        unit=row.unit,
        srp_php=row.srp_php,
        category_id=category_match.category_id,
        canonical_category=category_match.canonical_name,
        commodity_id=category_match.commodity_id,
        item_id=item_match.item_id,
        product=item_match.product,
        market=item_match.market,
        alias_matched=category_match.alias_matched,
        brand_matched=item_match.brand_matched,
        source_url=row.source_url,
        source_page=row.source_page,
    )


def normalize_srp_document(document: ParsedSrpDocument) -> NormalizedSrpDocument:
    """Normalise every row of one parsed SRP bulletin."""
    rows = tuple(normalize_srp_row(row) for row in document.rows)

    warnings = list(document.warnings)
    if not rows:
        warnings.append("no rows to normalise")
    unknown = sum(1 for row in rows if not row.alias_matched)
    if rows and unknown:
        warnings.append(f"{unknown} of {len(rows)} rows have an unknown category")

    seen: set[tuple[str, str | None]] = set()
    for row in rows:
        key = (row.item_id, row.market)
        if key in seen:
            warnings.append(f"duplicate item id for the same market: {row.item_id} / {row.market}")
        seen.add(key)

    return NormalizedSrpDocument(
        bulletin_id=document.bulletin_id,
        effective_from=document.effective_from,
        effective_until=document.effective_until,
        source_url=document.source_url,
        rows=rows,
        warnings=tuple(warnings),
    )


def summarize(documents: Sequence[NormalizedSrpDocument]) -> str:
    """One line per bulletin, then the totals."""
    lines: list[str] = []
    total_rows = 0
    all_items: set[str] = set()
    for doc in documents:
        total_rows += doc.row_count
        all_items.update(row.item_id for row in doc.rows)
        until = doc.effective_until.isoformat() if doc.effective_until else "open"
        categories = len({row.category_id for row in doc.rows})
        lines.append(
            f"{doc.bulletin_id}  effective={doc.effective_from.isoformat()}  until={until}  "
            f"rows={doc.row_count}  items={doc.unique_item_count}  categories={categories}  "
            f"alias={doc.alias_coverage:.0%}  brand={doc.brand_coverage:.0%}"
        )
    lines.append(
        f"{len(documents)} bulletins, {total_rows} rows, {len(all_items)} distinct item ids"
    )
    return "\n".join(lines)


def sample_table(rows: Sequence[NormalizedSrpRow], limit: int = 12) -> str:
    """Render a small fixed-width table so a human can check the new columns."""
    header = f"{'bulletin':<26} {'item':<40} {'unit':<7} {'srp':>8}  {'item_id':<46} {'market':<9}"
    lines = [header, "-" * len(header)]
    for row in rows[:limit]:
        lines.append(
            f"{row.bulletin_id:<26} {row.item[:40]:<40} {row.unit:<7} "
            f"{row.srp_php:>8,.2f}  {row.item_id[:46]:<46} {row.market or '-':<9}"
        )
    return "\n".join(lines)


def _run(args: argparse.Namespace) -> int:
    settings = get_settings()
    cache_dir: Path = Path(args.cache_dir) if args.cache_dir else settings.dti_cache_dir
    paths = sorted(cache_dir.glob("*.pdf")) if cache_dir.is_dir() else []
    if not paths:
        logger.error("no cached SRP PDFs in %s; run the DTI fetcher first", cache_dir)
        return 1

    documents: list[NormalizedSrpDocument] = []
    for path in paths:
        spec = spec_for_filename(path.name)
        try:
            parsed = parse_srp_pdf(
                path,
                bulletin_id=spec.bulletin_id if spec else None,
                source_url=spec.url if spec else "",
            )
        except ValueError as exc:
            logger.error("%s", exc)
            return 1
        documents.append(normalize_srp_document(parsed))

    print(summarize(documents))
    print()

    if args.json:
        payload: list[dict[str, Any]] = [doc.model_dump(mode="json") for doc in documents]
        print(json.dumps(payload, indent=2))
        return 0

    all_rows = [row for doc in documents for row in doc.rows]
    print(f"sample rows ({len(all_rows)} total):")
    print(sample_table(all_rows, limit=args.sample))

    brand_names = Counter(row.product for row in all_rows if row.brand_matched)
    if brand_names:
        print(f"\nbrand alias matches ({sum(brand_names.values())} rows):")
        for name, count in brand_names.most_common(10):
            print(f"  - {name} ({count} rows)")

    warnings = [f"{doc.bulletin_id}: {w}" for doc in documents for w in doc.warnings]
    if warnings:
        print(f"\nwarnings ({len(warnings)}, first 10):")
        for warning in warnings[:10]:
            print(f"  - {warning}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Command line entry point."""
    parser = argparse.ArgumentParser(description="Parse cached DTI SRP bulletin PDFs into rows.")
    parser.add_argument("--cache-dir", default=None, help="Folder with the cached SRP PDFs.")
    parser.add_argument("--sample", type=int, default=12, help="How many sample rows to print.")
    parser.add_argument("--json", action="store_true", help="Print every row as JSON.")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    return _run(args)


if __name__ == "__main__":
    sys.exit(main())
