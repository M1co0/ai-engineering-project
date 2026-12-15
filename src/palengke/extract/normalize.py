"""Turn typed price rows into normalised rows.

Day 4 gave one row per printed line, with a ``UNIT`` label that says nothing. This
step adds two things to every row:

- a ``commodity_id`` from the alias table, so the same commodity joins across days,
  local and imported origins, and brand names;
- a real ``unit`` (kg, pc, liter or unknown) with the reason for the choice.

Run it on the cached PDFs:

    python -m palengke.extract.normalize --limit 5
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from collections import Counter
from collections.abc import Sequence
from pathlib import Path

from palengke.config import get_settings
from palengke.extract.aliases import resolve_commodity
from palengke.extract.da_price_tables import parse_pdf
from palengke.extract.models import (
    NormalizedPriceDocument,
    NormalizedPriceRow,
    ParsedPriceDocument,
    PriceRow,
)
from palengke.extract.units import Unit, resolve_unit

logger = logging.getLogger("palengke.extract")


def normalize_row(row: PriceRow) -> NormalizedPriceRow:
    """Add the commodity id and the unit to one parsed row."""
    match = resolve_commodity(row.commodity, row.category)
    unit_match = resolve_unit(row.commodity, row.specification, row.category)
    return NormalizedPriceRow(
        doc_date=row.doc_date,
        region=row.region,
        category=row.category,
        commodity=row.commodity,
        specification=row.specification,
        commodity_id=match.commodity_id,
        canonical_name=match.canonical_name,
        origin=match.origin,
        brand=match.brand,
        alias_matched=match.alias_matched,
        price_php=row.price_php,
        price_status=row.price_status,
        unit=unit_match.unit,
        unit_basis=unit_match.basis,
        unit_note=unit_match.note,
        source_document_id=row.source_document_id,
        source_page=row.source_page,
    )


def normalize_document(document: ParsedPriceDocument) -> NormalizedPriceDocument:
    """Normalise every row of one parsed document."""
    rows = tuple(normalize_row(row) for row in document.rows)

    warnings = list(document.warnings)
    if not rows:
        warnings.append("no rows to normalise")
    unknown = sum(1 for row in rows if row.unit is Unit.UNKNOWN)
    if rows and unknown:
        warnings.append(f"{unknown} of {len(rows)} rows have no clear unit")

    return NormalizedPriceDocument(
        source_document_id=document.source_document_id,
        doc_date=document.doc_date,
        region=document.region,
        rows=rows,
        warnings=tuple(warnings),
    )


def summarize(documents: Sequence[NormalizedPriceDocument]) -> str:
    """One line per document, then the totals."""
    lines: list[str] = []
    total_rows = 0
    total_priced = 0
    for doc in documents:
        total_rows += len(doc.rows)
        total_priced += doc.observed_count
        counts = doc.unit_counts
        lines.append(
            f"{doc.doc_date.isoformat()}  rows={len(doc.rows)}  priced={doc.observed_count}  "
            f"kg={counts['kg']}  pc={counts['pc']}  liter={counts['liter']}  "
            f"unknown={counts['unknown']}  alias={doc.alias_coverage:.0%}"
        )
    lines.append(f"{len(documents)} documents, {total_rows} rows, {total_priced} with a price")
    return "\n".join(lines)


def unmatched_names(rows: Sequence[NormalizedPriceRow]) -> list[tuple[str, int]]:
    """Printed names the alias table does not know, most common first."""
    counter = Counter(row.commodity for row in rows if not row.alias_matched)
    return counter.most_common()


def sample_table(rows: Sequence[NormalizedPriceRow], limit: int = 12) -> str:
    """Render a small fixed-width table so a human can check the new columns."""
    header = (
        f"{'date':<10} {'commodity_id':<26} {'origin':<8} {'unit':<7} "
        f"{'commodity':<34} {'price':>9}"
    )
    lines = [header, "-" * len(header)]
    for row in rows[:limit]:
        price = f"{row.price_php:,.2f}" if row.price_php is not None else row.price_status.value
        lines.append(
            f"{row.doc_date.isoformat():<10} {row.commodity_id[:26]:<26} "
            f"{row.origin.value:<8} {row.unit.value:<7} {row.commodity[:34]:<34} {price:>9}"
        )
    return "\n".join(lines)


def _run(args: argparse.Namespace) -> int:
    settings = get_settings()
    cache_dir: Path = Path(args.cache_dir) if args.cache_dir else settings.price_cache_dir
    paths = sorted(cache_dir.glob("*.pdf"))[-args.limit :] if cache_dir.is_dir() else []
    if not paths:
        logger.error("no cached PDFs in %s; run the fetcher first", cache_dir)
        return 1

    documents = [normalize_document(parse_pdf(path)) for path in paths]
    print(summarize(documents))
    print()

    if args.json:
        payload = [doc.model_dump(mode="json") for doc in documents]
        print(json.dumps(payload, indent=2))
        return 0

    all_rows = [row for doc in documents for row in doc.rows]
    print(f"sample rows ({len(all_rows)} total):")
    print(sample_table(all_rows, limit=args.sample))

    unmatched = unmatched_names(all_rows)
    if unmatched:
        print(f"\nnames the alias table does not know ({len(unmatched)}, first 10):")
        for name, count in unmatched[:10]:
            print(f"  - {name} ({count} rows)")

    warnings = [f"{doc.source_document_id}: {w}" for doc in documents for w in doc.warnings]
    if warnings:
        print(f"\nwarnings ({len(warnings)}, first 10):")
        for warning in warnings[:10]:
            print(f"  - {warning}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Command line entry point."""
    parser = argparse.ArgumentParser(description="Normalise cached DA price rows.")
    parser.add_argument(
        "--limit", type=int, default=5, help="How many of the newest PDFs to normalise."
    )
    parser.add_argument("--cache-dir", default=None, help="Folder with the cached PDFs.")
    parser.add_argument("--sample", type=int, default=12, help="How many sample rows to print.")
    parser.add_argument("--json", action="store_true", help="Print every row as JSON.")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    return _run(args)


if __name__ == "__main__":
    sys.exit(main())
