"""Load the normalised DA daily rows and DTI SRP rows into DuckDB.

The warehouse now holds one fact table per source:

* ``da_price_facts``: every normalised DA Daily Price Index row, with its
  commodity id, unit and provenance (document id and page).
* ``dti_srp_facts``: every normalised DTI SRP bulletin row, with its item id,
  market and the effective dates of the bulletin.

Re-running the command replaces each document's rows, so there are no
duplicates and a parse fix cannot leave old rows behind.

Run it on the cached PDFs:

    python -m palengke.warehouse.facts
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from collections.abc import Sequence
from dataclasses import asdict, dataclass

from palengke.config import Settings, get_settings
from palengke.extract import dti_srp as srp_extract
from palengke.extract.da_price_tables import parse_pdf
from palengke.extract.models import NormalizedPriceDocument, NormalizedSrpDocument
from palengke.extract.normalize import normalize_document
from palengke.ingest.dti_srp import SRP_BULLETINS
from palengke.warehouse.duckdb_store import DuckDbPriceStore

logger = logging.getLogger("palengke.warehouse")


@dataclass(frozen=True, slots=True)
class FactSummary:
    """What one build wrote to the warehouse."""

    da_documents: int
    da_rows: int
    da_warnings: int
    srp_bulletins: int
    srp_rows: int
    srp_warnings: int
    warehouse: str

    def to_dict(self) -> dict[str, object]:
        """Return a JSON-ready copy."""
        return asdict(self)


def load_da_documents(
    settings: Settings, *, limit: int | None = None
) -> list[NormalizedPriceDocument]:
    """Parse and normalise the cached DA PDFs, oldest first."""
    cache_dir = settings.price_cache_dir
    paths = sorted(cache_dir.glob("*.pdf")) if cache_dir.is_dir() else []
    if limit is not None:
        paths = paths[-limit:]
    documents: list[NormalizedPriceDocument] = []
    for path in paths:
        try:
            documents.append(normalize_document(parse_pdf(path)))
        except ValueError as exc:
            logger.warning("DA document skipped, %s: %s", path.name, exc)
    return documents


def load_srp_documents(
    settings: Settings, *, limit: int | None = None
) -> list[NormalizedSrpDocument]:
    """Parse and normalise the cached DTI SRP bulletins, in catalog order."""
    documents: list[NormalizedSrpDocument] = []
    for spec in reversed(SRP_BULLETINS):
        path = settings.dti_cache_dir / spec.filename
        if not path.is_file():
            logger.warning("bulletin not cached, skipped: %s", spec.bulletin_id)
            continue
        try:
            parsed = srp_extract.parse_srp_pdf(
                path, bulletin_id=spec.bulletin_id, source_url=spec.url
            )
        except ValueError as exc:
            logger.warning("SRP bulletin skipped, %s: %s", spec.bulletin_id, exc)
            continue
        documents.append(srp_extract.normalize_srp_document(parsed))
    if limit is not None:
        documents = documents[-limit:]
    return documents


def build_price_facts(
    settings: Settings | None = None,
    *,
    limit_da: int | None = None,
    limit_srp: int | None = None,
) -> FactSummary:
    """Write every cached DA document and DTI bulletin into the warehouse."""
    settings = settings or get_settings()
    store = DuckDbPriceStore(settings.warehouse_path)
    store.ensure_schema()

    da_documents = load_da_documents(settings, limit=limit_da)
    da_rows = 0
    da_warnings = 0
    for document in da_documents:
        da_rows += store.replace_da_document(document)
        da_warnings += len(document.warnings)

    srp_documents = load_srp_documents(settings, limit=limit_srp)
    srp_rows = 0
    srp_warnings = 0
    for srp_document in srp_documents:
        srp_rows += store.replace_srp_bulletin(srp_document)
        srp_warnings += len(srp_document.warnings)

    return FactSummary(
        da_documents=len(da_documents),
        da_rows=da_rows,
        da_warnings=da_warnings,
        srp_bulletins=len(srp_documents),
        srp_rows=srp_rows,
        srp_warnings=srp_warnings,
        warehouse=str(settings.warehouse_path),
    )


def render_summary(summary: FactSummary) -> str:
    """Short text summary of one build."""
    return "\n".join(
        [
            f"warehouse: {summary.warehouse}",
            f"da_price_facts: {summary.da_rows} rows from {summary.da_documents} documents"
            f" ({summary.da_warnings} warnings)",
            f"dti_srp_facts: {summary.srp_rows} rows from {summary.srp_bulletins} bulletins"
            f" ({summary.srp_warnings} warnings)",
        ]
    )


def _run(args: argparse.Namespace) -> int:
    settings = get_settings()
    has_da = settings.price_cache_dir.is_dir() and any(settings.price_cache_dir.glob("*.pdf"))
    has_srp = settings.dti_cache_dir.is_dir() and any(settings.dti_cache_dir.glob("*.pdf"))
    if not has_da and not has_srp:
        logger.error(
            "no cached PDFs in %s or %s; run the fetchers first",
            settings.price_cache_dir,
            settings.dti_cache_dir,
        )
        return 1

    summary = build_price_facts(settings, limit_da=args.limit_da, limit_srp=args.limit_srp)
    if args.json:
        print(json.dumps(summary.to_dict(), indent=2))
    else:
        print(render_summary(summary))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Command line entry point."""
    parser = argparse.ArgumentParser(
        prog="python -m palengke.warehouse.facts",
        description="Load the normalised DA and DTI rows into DuckDB.",
    )
    parser.add_argument(
        "--limit-da", type=int, default=None, help="Only load this many of the newest DA PDFs."
    )
    parser.add_argument(
        "--limit-srp", type=int, default=None, help="Only load this many SRP bulletins."
    )
    parser.add_argument("--json", action="store_true", help="Print the summary as JSON.")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    return _run(args)


if __name__ == "__main__":
    sys.exit(main())
