"""Score the PDF parsers against the committed gold set.

The gold set lives in ``data/gold``:

* ``documents.csv`` lists the 30 labelled PDFs with their SHA-256 hash, page
  count and a short note.
* ``extraction_gold.csv`` holds the labels: one row per printed item line with
  its page, commodity, specification or unit, price and price status.

The raw PDFs are not committed, because the sources are government documents.
When a PDF is missing from the local cache, its document is listed under
``missing_documents`` and left out of the scores.

Run it on the cached PDFs:

    python -m palengke.evaluate.extraction --report reports/extraction.md
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from palengke.config import Settings, get_settings
from palengke.extract.da_price_tables import parse_pdf
from palengke.extract.dti_srp import parse_srp_pdf
from palengke.extract.models import PriceStatus
from palengke.ingest.dti_srp import spec_for_filename

SOURCE_DA = "da"
SOURCE_DTI = "dti"

GOLD_FIELDS = (
    "doc_id",
    "source",
    "page",
    "commodity",
    "specification",
    "unit",
    "price",
    "price_status",
)
DOCUMENT_FIELDS = ("doc_id", "source", "file", "sha256", "page_count", "gold_rows", "notes")


def gold_dir(settings: Settings) -> Path:
    """Folder that holds the committed gold files."""
    return settings.data_dir / "gold"


def gold_path(settings: Settings) -> Path:
    """CSV file with every gold label."""
    return gold_dir(settings) / "extraction_gold.csv"


def documents_path(settings: Settings) -> Path:
    """CSV file that lists the labelled PDFs."""
    return gold_dir(settings) / "documents.csv"


def baseline_path(settings: Settings) -> Path:
    """JSON file with the committed accuracy baseline for the CI gate."""
    return gold_dir(settings) / "baseline.json"


# --------------------------------------------------------------------------- #
# Gold files
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class GoldRow:
    """One hand-checked item line from one page of one PDF."""

    doc_id: str
    source: str
    page: int
    commodity: str
    specification: str
    unit: str
    price: Decimal | None
    price_status: PriceStatus

    @property
    def component(self) -> str:
        """The third matching field: specification for DA, unit for DTI."""
        return self.specification if self.source == SOURCE_DA else self.unit


@dataclass(frozen=True, slots=True)
class DocumentLabel:
    """One labelled PDF in the gold set."""

    doc_id: str
    source: str
    file: str
    sha256: str
    page_count: int
    gold_rows: int
    notes: str = ""


def load_gold(path: Path) -> tuple[GoldRow, ...]:
    """Read the gold labels from CSV and check every field."""
    rows: list[GoldRow] = []
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if tuple(reader.fieldnames or ()) != GOLD_FIELDS:
            msg = f"{path}: expected columns {GOLD_FIELDS}, got {reader.fieldnames}"
            raise ValueError(msg)
        for line, raw in enumerate(reader, start=2):
            source = raw["source"].strip()
            if source not in {SOURCE_DA, SOURCE_DTI}:
                msg = f"{path}:{line}: unknown source {source!r}"
                raise ValueError(msg)
            raw_price = raw["price"].strip()
            price: Decimal | None = None
            if raw_price:
                try:
                    price = Decimal(raw_price)
                except InvalidOperation as exc:
                    msg = f"{path}:{line}: bad price {raw_price!r}"
                    raise ValueError(msg) from exc
            status = PriceStatus(raw["price_status"].strip())
            if status is PriceStatus.MISSING and price is not None:
                msg = f"{path}:{line}: missing status with a price"
                raise ValueError(msg)
            rows.append(
                GoldRow(
                    doc_id=raw["doc_id"].strip(),
                    source=source,
                    page=int(raw["page"]),
                    commodity=raw["commodity"].strip(),
                    specification=raw["specification"].strip(),
                    unit=raw["unit"].strip(),
                    price=price,
                    price_status=status,
                )
            )
    return tuple(rows)


def load_documents(path: Path) -> tuple[DocumentLabel, ...]:
    """Read the list of labelled PDFs from CSV."""
    documents: list[DocumentLabel] = []
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if tuple(reader.fieldnames or ()) != DOCUMENT_FIELDS:
            msg = f"{path}: expected columns {DOCUMENT_FIELDS}, got {reader.fieldnames}"
            raise ValueError(msg)
        for raw in reader:
            documents.append(
                DocumentLabel(
                    doc_id=raw["doc_id"].strip(),
                    source=raw["source"].strip(),
                    file=raw["file"].strip(),
                    sha256=raw["sha256"].strip(),
                    page_count=int(raw["page_count"]),
                    gold_rows=int(raw["gold_rows"]),
                    notes=raw["notes"].strip(),
                )
            )
    return tuple(documents)


# --------------------------------------------------------------------------- #
# Scoring
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class GoldMismatch:
    """One gold row the parser did not reproduce."""

    doc_id: str
    page: int
    commodity: str
    kind: str
    expected_price: Decimal | None
    parsed_prices: tuple[Decimal | None, ...]

    def describe(self) -> str:
        """Short line for the report."""
        price = "missing" if self.expected_price is None else f"{self.expected_price:.2f}"
        if self.kind == "missing_row":
            return f"page {self.page}: row not found: `{self.commodity}` (gold price {price})"
        found = ", ".join("missing" if p is None else f"{p:.2f}" for p in self.parsed_prices)
        return f"page {self.page}: wrong price for `{self.commodity}`: gold {price}, parsed {found}"


@dataclass(frozen=True, slots=True)
class DocumentScore:
    """Gold labels against parsed rows for one document."""

    doc_id: str
    source: str
    gold_rows: int
    rows_found: int
    prices_correct: int
    parsed_rows: int
    notes: str = ""

    @property
    def row_recall(self) -> float:
        """Share of gold rows whose key the parser has on the same page."""
        return self.rows_found / self.gold_rows if self.gold_rows else 0.0

    @property
    def price_accuracy(self) -> float:
        """Share of found gold rows whose price matches."""
        return self.prices_correct / self.rows_found if self.rows_found else 0.0

    @property
    def exact_accuracy(self) -> float:
        """Share of gold rows found with the correct price."""
        return self.prices_correct / self.gold_rows if self.gold_rows else 0.0


@dataclass(frozen=True, slots=True)
class ExtractionReport:
    """Scores for every document in the gold set."""

    documents: tuple[DocumentScore, ...]
    mismatches: tuple[GoldMismatch, ...]
    missing_documents: tuple[str, ...] = ()

    @property
    def total_gold_rows(self) -> int:
        return sum(doc.gold_rows for doc in self.documents)

    @property
    def total_rows_found(self) -> int:
        return sum(doc.rows_found for doc in self.documents)

    @property
    def total_prices_correct(self) -> int:
        return sum(doc.prices_correct for doc in self.documents)

    @property
    def row_recall(self) -> float:
        """Share of gold rows the parser found on the right page."""
        total = self.total_gold_rows
        return self.total_rows_found / total if total else 0.0

    @property
    def price_accuracy(self) -> float:
        """Share of found gold rows with the right price."""
        found = self.total_rows_found
        return self.total_prices_correct / found if found else 0.0

    @property
    def exact_accuracy(self) -> float:
        """Share of gold rows found with the right price."""
        total = self.total_gold_rows
        return self.total_prices_correct / total if total else 0.0


ParsedLine = tuple[int, str, str, Decimal | None]
"""One parsed row as (page, commodity, specification or unit, price)."""


def score_document(
    doc_id: str,
    source: str,
    gold: Sequence[GoldRow],
    parsed: Sequence[ParsedLine],
    *,
    notes: str = "",
) -> tuple[DocumentScore, list[GoldMismatch]]:
    """Compare gold labels with parsed rows for one document.

    A gold row matches a parsed row when the page, the commodity and the third
    field (specification for DA, unit for DTI) are equal. The price is then
    checked separately, so a wrong price is reported apart from a missing row.
    """
    index: dict[tuple[int, str, str], list[Decimal | None]] = defaultdict(list)
    for page, commodity, component, price in parsed:
        index[(page, commodity, component)].append(price)

    found = 0
    correct = 0
    mismatches: list[GoldMismatch] = []
    for row in gold:
        prices = index.get((row.page, row.commodity, row.component))
        if not prices:
            mismatches.append(
                GoldMismatch(
                    doc_id=doc_id,
                    page=row.page,
                    commodity=row.commodity,
                    kind="missing_row",
                    expected_price=row.price,
                    parsed_prices=(),
                )
            )
            continue
        found += 1
        if row.price in prices:
            correct += 1
        else:
            mismatches.append(
                GoldMismatch(
                    doc_id=doc_id,
                    page=row.page,
                    commodity=row.commodity,
                    kind="wrong_price",
                    expected_price=row.price,
                    parsed_prices=tuple(prices),
                )
            )

    score = DocumentScore(
        doc_id=doc_id,
        source=source,
        gold_rows=len(gold),
        rows_found=found,
        prices_correct=correct,
        parsed_rows=len(parsed),
        notes=notes,
    )
    return score, mismatches


def parsed_lines(label: DocumentLabel, settings: Settings) -> list[ParsedLine] | None:
    """Parse the cached PDF for one label, or return None when it is not cached."""
    if label.source == SOURCE_DA:
        path = settings.price_cache_dir / f"{label.doc_id}.pdf"
        if not path.is_file():
            return None
        document = parse_pdf(path)
        return [
            (row.source_page, row.commodity, row.specification or "", row.price_php)
            for row in document.rows
        ]

    path = settings.dti_cache_dir / Path(label.file).name
    if not path.is_file():
        return None
    spec = spec_for_filename(path.name)
    if spec is None:
        return None
    bulletin = parse_srp_pdf(path, bulletin_id=spec.bulletin_id, source_url=spec.url)
    return [(row.source_page, row.item, row.unit, row.srp_php) for row in bulletin.rows]


def evaluate_gold(settings: Settings | None = None) -> ExtractionReport:
    """Score every cached document in the gold set."""
    settings = settings or get_settings()
    gold = load_gold(gold_path(settings))
    documents = load_documents(documents_path(settings))

    by_doc: dict[str, list[GoldRow]] = defaultdict(list)
    for row in gold:
        by_doc[row.doc_id].append(row)

    scores: list[DocumentScore] = []
    mismatches: list[GoldMismatch] = []
    missing: list[str] = []
    for label in documents:
        parsed = parsed_lines(label, settings)
        if parsed is None:
            missing.append(label.doc_id)
            continue
        score, doc_mismatches = score_document(
            label.doc_id, label.source, by_doc[label.doc_id], parsed, notes=label.notes
        )
        scores.append(score)
        mismatches.extend(doc_mismatches)

    return ExtractionReport(
        documents=tuple(scores),
        mismatches=tuple(mismatches),
        missing_documents=tuple(missing),
    )


# --------------------------------------------------------------------------- #
# Baseline gate
# --------------------------------------------------------------------------- #
BASELINE_METRICS = ("row_recall", "price_accuracy", "exact_accuracy")


def load_baseline(path: Path) -> dict[str, float]:
    """Read the committed baseline numbers."""
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return {name: float(data[name]) for name in BASELINE_METRICS}


def baseline_failures(
    report: ExtractionReport, baseline: dict[str, float], *, tolerance: float = 0.01
) -> list[str]:
    """Return one message per metric that dropped more than ``tolerance``."""
    failures: list[str] = []
    for name in BASELINE_METRICS:
        current = float(getattr(report, name))
        floor = baseline[name] - tolerance
        if current < floor:
            failures.append(f"{name}: {current:.4f} is below the baseline floor {floor:.4f}")
    return failures


# --------------------------------------------------------------------------- #
# Markdown report
# --------------------------------------------------------------------------- #
def _percent(value: float) -> str:
    return f"{value * 100:.2f}%"


def render_report(report: ExtractionReport, *, generated_on: date) -> str:
    """Render the accuracy report as Markdown."""
    lines: list[str] = [
        "# Extraction accuracy report",
        "",
        f"Generated: {generated_on.isoformat()}",
        "",
        "Scores of the DA and DTI PDF parsers against the committed 30-PDF gold set",
        "(`data/gold/`). Raw PDFs are not committed; the gold files store the labels and",
        "the SHA-256 hash of each source PDF.",
        "",
        "## Summary",
        "",
        "| Metric | Definition | Value |",
        "|---|---|---|",
        f"| Gold rows | Labels across {len(report.documents)} documents | "
        f"{report.total_gold_rows} |",
        f"| Row recall | Gold rows with a parsed row on the same page | "
        f"{_percent(report.row_recall)} ({report.total_rows_found} of {report.total_gold_rows}) |",
        f"| Price accuracy | Found rows with the right price | "
        f"{_percent(report.price_accuracy)} ({report.total_prices_correct} of "
        f"{report.total_rows_found}) |",
        f"| Exact accuracy | Gold rows found with the right price | "
        f"{_percent(report.exact_accuracy)} ({report.total_prices_correct} of "
        f"{report.total_gold_rows}) |",
        "",
    ]
    if report.missing_documents:
        lines.extend(
            [
                "Not scored because the PDF is not in the local cache: "
                + ", ".join(f"`{doc_id}`" for doc_id in report.missing_documents),
                "",
            ]
        )

    lines.extend(
        [
            "## By document",
            "",
            "| Document | Source | Gold rows | Found | Price correct | Parsed rows | Note |",
            "|---|---|---:|---:|---:|---:|---|",
        ]
    )
    for doc in report.documents:
        lines.append(
            f"| `{doc.doc_id}` | {doc.source} | {doc.gold_rows} | {doc.rows_found} | "
            f"{doc.prices_correct} | {doc.parsed_rows} | {doc.notes} |"
        )
    lines.append("")

    lines.append(f"## Mismatches ({len(report.mismatches)})")
    lines.append("")
    if not report.mismatches:
        lines.append("No mismatch between the parsers and the gold set.")
        lines.append("")
    else:
        grouped: dict[str, list[GoldMismatch]] = defaultdict(list)
        for mismatch in report.mismatches:
            grouped[mismatch.doc_id].append(mismatch)
        for doc_id, items in grouped.items():
            lines.append(f"### `{doc_id}`")
            lines.append("")
            for item in items:
                lines.append(f"- {item.describe()}")
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


# --------------------------------------------------------------------------- #
# Command line
# --------------------------------------------------------------------------- #
def main(argv: Sequence[str] | None = None) -> int:
    """Score the parsers against the gold set."""
    parser = argparse.ArgumentParser(
        prog="python -m palengke.evaluate.extraction",
        description="Score the PDF parsers against the committed gold set.",
    )
    parser.add_argument("--report", type=Path, help="Write the Markdown report to this path.")
    parser.add_argument("--json", action="store_true", help="Print the summary as JSON.")
    args = parser.parse_args(argv)

    settings = get_settings()
    report = evaluate_gold(settings)

    if args.report is not None:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(
            render_report(report, generated_on=date.today()), encoding="utf-8", newline="\n"
        )

    if args.json:
        payload = {
            "documents": len(report.documents),
            "gold_rows": report.total_gold_rows,
            "rows_found": report.total_rows_found,
            "prices_correct": report.total_prices_correct,
            "row_recall": round(report.row_recall, 4),
            "price_accuracy": round(report.price_accuracy, 4),
            "exact_accuracy": round(report.exact_accuracy, 4),
            "mismatches": len(report.mismatches),
            "missing_documents": list(report.missing_documents),
        }
        print(json.dumps(payload, indent=2))
    else:
        print(f"{len(report.documents)} documents, {report.total_gold_rows} gold rows")
        print(
            f"row recall {_percent(report.row_recall)}  "
            f"price accuracy {_percent(report.price_accuracy)}  "
            f"exact accuracy {_percent(report.exact_accuracy)}"
        )
        print(f"{len(report.mismatches)} mismatches")
        if report.missing_documents:
            print(f"not scored: {', '.join(report.missing_documents)}")

    baseline_file = baseline_path(settings)
    if baseline_file.is_file() and report.documents:
        failures = baseline_failures(report, load_baseline(baseline_file))
        for failure in failures:
            print(f"GATE FAILED: {failure}", file=sys.stderr)
        if failures:
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
