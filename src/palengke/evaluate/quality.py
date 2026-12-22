"""Data-quality score for the DA daily price facts, per ADR-003.

Every run reads the DA facts from DuckDB and checks four things:

* **Completeness** (40 points): rows found versus the previous document's row
  count. A day that loses pages scores lower.
* **Duplicates** (20 points): rows that repeat the same category, commodity and
  specification inside one document.
* **Outliers** (20 points): prices more than 3x the 30-day median of the same
  commodity, origin, brand, specification and unit.
* **Unit conflicts** (20 points): one commodity reported in two known units on
  the same day.

The score is 0-100. Each run is stored in the DuckDB tables ``dq_runs`` and
``dq_document_scores``, and the report lists every document.

Run it after the facts build:

    python -m palengke.evaluate.quality --report reports/quality.md
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from palengke.config import Settings, get_settings
from palengke.extract.units import Unit
from palengke.warehouse.duckdb_store import DuckDbPriceStore

DATASET = "da_daily"
WEIGHT_COMPLETENESS = 40.0
WEIGHT_DUPLICATES = 20.0
WEIGHT_OUTLIERS = 20.0
WEIGHT_UNIT_CONFLICTS = 20.0
OUTLIER_FACTOR = Decimal("3")
MEDIAN_WINDOW_DAYS = 30


@dataclass(frozen=True, slots=True)
class DaFact:
    """One stored DA daily price row, as the quality checks read it."""

    doc_id: str
    doc_date: date
    category: str
    commodity: str
    specification: str
    commodity_id: str
    origin: str
    brand: str
    price_php: Decimal | None
    unit: str
    source_page: int


def series_key(row: DaFact) -> tuple[str, str, str, str, str]:
    """Identify one printed line across days: commodity, origin, brand, spec and unit.

    Local and imported garlic, for example, share a commodity id and an empty
    specification but they are two different series with very different prices.
    """
    return (row.commodity_id, row.origin, row.brand, row.specification, row.unit)


@dataclass(frozen=True, slots=True)
class OutlierRow:
    """One price more than 3x the 30-day median."""

    doc_id: str
    commodity: str
    specification: str
    price_php: Decimal
    median_php: Decimal

    def describe(self) -> str:
        spec = f", {self.specification}" if self.specification else ""
        return (
            f"`{self.doc_id}`: {self.commodity}{spec}: {self.price_php:.2f} "
            f"vs median {self.median_php:.2f}"
        )


@dataclass(frozen=True, slots=True)
class DocumentQuality:
    """The four checks and the score for one DA document."""

    doc_id: str
    doc_date: date
    rows: int
    priced_rows: int
    expected_rows: int
    duplicate_rows: int
    outlier_rows: int
    unit_conflict_commodities: int
    known_unit_commodities: int

    @property
    def completeness(self) -> float:
        """Rows found divided by the expected rows, capped at 1."""
        if self.expected_rows <= 0:
            return 1.0 if self.rows > 0 else 0.0
        return min(self.rows / self.expected_rows, 1.0)

    @property
    def duplicate_share(self) -> float:
        return self.duplicate_rows / self.rows if self.rows else 0.0

    @property
    def outlier_share(self) -> float:
        return self.outlier_rows / self.priced_rows if self.priced_rows else 0.0

    @property
    def unit_conflict_share(self) -> float:
        if not self.known_unit_commodities:
            return 0.0
        return self.unit_conflict_commodities / self.known_unit_commodities

    @property
    def score(self) -> float:
        return _score(
            self.completeness,
            self.duplicate_share,
            self.outlier_share,
            self.unit_conflict_share,
        )


@dataclass(frozen=True, slots=True)
class QualityReport:
    """One data-quality run over the whole DA daily facts table."""

    run_id: str
    run_at: datetime
    dataset: str
    documents: tuple[DocumentQuality, ...]
    rows: int
    priced_rows: int
    expected_rows: int
    duplicate_rows: int
    outlier_rows: int
    unit_conflict_commodities: int
    known_unit_commodities: int
    outliers: tuple[OutlierRow, ...] = ()
    srp_bulletins: int = 0
    srp_rows: int = 0
    srp_duplicate_rows: int = 0

    @property
    def completeness(self) -> float:
        """Total rows divided by total expected rows, capped at 1."""
        if self.expected_rows <= 0:
            return 1.0 if self.rows > 0 else 0.0
        return min(self.rows / self.expected_rows, 1.0)

    @property
    def duplicate_share(self) -> float:
        return self.duplicate_rows / self.rows if self.rows else 0.0

    @property
    def outlier_share(self) -> float:
        return self.outlier_rows / self.priced_rows if self.priced_rows else 0.0

    @property
    def unit_conflict_share(self) -> float:
        if not self.known_unit_commodities:
            return 0.0
        return self.unit_conflict_commodities / self.known_unit_commodities

    @property
    def score(self) -> float:
        return _score(
            self.completeness,
            self.duplicate_share,
            self.outlier_share,
            self.unit_conflict_share,
        )


def _score(completeness: float, duplicates: float, outliers: float, unit_conflicts: float) -> float:
    """Weighted score from 0 to 100. Each bad share is a fraction from 0 to 1."""
    points = (
        WEIGHT_COMPLETENESS * completeness
        + WEIGHT_DUPLICATES * (1.0 - duplicates)
        + WEIGHT_OUTLIERS * (1.0 - outliers)
        + WEIGHT_UNIT_CONFLICTS * (1.0 - unit_conflicts)
    )
    return round(max(0.0, min(points, 100.0)), 2)


# --------------------------------------------------------------------------- #
# Reading the facts
# --------------------------------------------------------------------------- #
def load_da_facts(settings: Settings) -> list[DaFact]:
    """Read the stored DA daily facts, grouped by document then printed order."""
    path = settings.warehouse_path
    if not path.is_file():
        msg = f"no warehouse at {path}; run python -m palengke.warehouse.facts first"
        raise ValueError(msg)
    import duckdb

    try:
        with duckdb.connect(str(path), read_only=True) as con:
            rows = con.execute(
                """
                SELECT source_document_id, doc_date, COALESCE(category, ''), commodity,
                       COALESCE(specification, ''), commodity_id, origin,
                       COALESCE(brand, ''), price_php, unit, source_page
                FROM da_price_facts
                ORDER BY source_document_id, row_index
                """
            ).fetchall()
    except duckdb.CatalogException as exc:
        msg = f"da_price_facts is missing in {path}; run python -m palengke.warehouse.facts"
        raise ValueError(msg) from exc
    return [
        DaFact(
            doc_id=row[0],
            doc_date=row[1],
            category=row[2],
            commodity=row[3],
            specification=row[4],
            commodity_id=row[5],
            origin=row[6],
            brand=row[7],
            price_php=row[8],
            unit=row[9],
            source_page=row[10],
        )
        for row in rows
    ]


def load_srp_summary(settings: Settings) -> tuple[int, int, int]:
    """Return (bulletins, rows, duplicate rows) for the DTI SRP facts."""
    path = settings.warehouse_path
    if not path.is_file():
        return 0, 0, 0
    import duckdb

    try:
        with duckdb.connect(str(path), read_only=True) as con:
            rows = con.execute(
                "SELECT bulletin_id, item_id, COALESCE(market, '') FROM dti_srp_facts"
            ).fetchall()
    except duckdb.CatalogException:
        return 0, 0, 0
    bulletins = len({row[0] for row in rows})
    counts = Counter((row[0], row[1], row[2]) for row in rows)
    duplicates = sum(count - 1 for count in counts.values() if count > 1)
    return bulletins, len(rows), duplicates


# --------------------------------------------------------------------------- #
# Checks
# --------------------------------------------------------------------------- #
def check_documents(facts: Sequence[DaFact]) -> tuple[list[DocumentQuality], list[OutlierRow]]:
    """Run the four checks on the facts, document by document."""
    grouped: dict[str, list[DaFact]] = defaultdict(list)
    for fact in facts:
        grouped[fact.doc_id].append(fact)

    scores: list[DocumentQuality] = []
    outliers: list[OutlierRow] = []
    history: dict[tuple[str, str, str, str, str], list[tuple[date, Decimal]]] = defaultdict(list)
    previous_rows = 0

    for doc_id in sorted(grouped):
        rows = grouped[doc_id]
        doc_date = rows[0].doc_date
        priced = [row for row in rows if row.price_php is not None]

        # Duplicates: same printed line (category, commodity, specification) twice.
        line_counts = Counter((row.category, row.commodity, row.specification) for row in rows)
        duplicate_rows = sum(count - 1 for count in line_counts.values() if count > 1)

        # Outliers: price > 3x the 30-day median of the same key.
        outlier_rows = 0
        window_start = doc_date - timedelta(days=MEDIAN_WINDOW_DAYS)
        for row in priced:
            if row.unit == Unit.UNKNOWN.value or row.price_php is None:
                continue
            key = series_key(row)
            prior = [price for day, price in history[key] if window_start <= day < doc_date]
            if not prior:
                continue
            median = Decimal(str(statistics.median(prior)))
            if row.price_php > OUTLIER_FACTOR * median:
                outlier_rows += 1
                outliers.append(
                    OutlierRow(
                        doc_id=doc_id,
                        commodity=row.commodity,
                        specification=row.specification,
                        price_php=row.price_php,
                        median_php=median,
                    )
                )

        # Unit conflicts: one commodity in two known units on the same day.
        units_by_commodity: dict[str, set[str]] = defaultdict(set)
        for row in rows:
            if row.unit != Unit.UNKNOWN.value:
                units_by_commodity[row.commodity_id].add(row.unit)
        known = len(units_by_commodity)
        conflicts = sum(1 for units in units_by_commodity.values() if len(units) > 1)

        expected_rows = previous_rows if previous_rows else len(rows)
        scores.append(
            DocumentQuality(
                doc_id=doc_id,
                doc_date=doc_date,
                rows=len(rows),
                priced_rows=len(priced),
                expected_rows=expected_rows,
                duplicate_rows=duplicate_rows,
                outlier_rows=outlier_rows,
                unit_conflict_commodities=conflicts,
                known_unit_commodities=known,
            )
        )
        previous_rows = len(rows)

        for row in priced:
            if row.unit == Unit.UNKNOWN.value or row.price_php is None:
                continue
            history[series_key(row)].append((doc_date, row.price_php))

    return scores, outliers


def run_quality(
    settings: Settings | None = None,
    *,
    run_id: str | None = None,
    run_at: datetime | None = None,
) -> QualityReport:
    """Score the DA daily facts in the warehouse and return the report."""
    settings = settings or get_settings()
    facts = load_da_facts(settings)
    if not facts:
        msg = "da_price_facts is empty; run python -m palengke.warehouse.facts first"
        raise ValueError(msg)

    moment = run_at or datetime.now(UTC)
    identifier = run_id or moment.strftime("%Y%m%dT%H%M%S%fZ")
    scores, outliers = check_documents(facts)
    srp_bulletins, srp_rows, srp_duplicates = load_srp_summary(settings)

    return QualityReport(
        run_id=identifier,
        run_at=moment,
        dataset=DATASET,
        documents=tuple(scores),
        rows=sum(doc.rows for doc in scores),
        priced_rows=sum(doc.priced_rows for doc in scores),
        expected_rows=sum(doc.expected_rows for doc in scores),
        duplicate_rows=sum(doc.duplicate_rows for doc in scores),
        outlier_rows=sum(doc.outlier_rows for doc in scores),
        unit_conflict_commodities=sum(doc.unit_conflict_commodities for doc in scores),
        known_unit_commodities=sum(doc.known_unit_commodities for doc in scores),
        outliers=tuple(outliers),
        srp_bulletins=srp_bulletins,
        srp_rows=srp_rows,
        srp_duplicate_rows=srp_duplicates,
    )


def save_run(settings: Settings, report: QualityReport) -> None:
    """Store one quality run in DuckDB."""
    DuckDbPriceStore(settings.warehouse_path).save_dq_run(report)


# --------------------------------------------------------------------------- #
# Markdown report
# --------------------------------------------------------------------------- #
def _percent(value: float) -> str:
    return f"{value * 100:.2f}%"


def _points(weight: float, good: float) -> str:
    return f"{weight * good:.2f}"


def render_report(report: QualityReport, *, include_run_id: bool = True) -> str:
    """Render the data-quality report as Markdown."""
    lines: list[str] = [
        "# Data-quality report",
        "",
        f"Generated: {report.run_at.date().isoformat()}",
    ]
    if include_run_id:
        lines.append(
            f"Run: `{report.run_id}` (stored in DuckDB tables `dq_runs` and `dq_document_scores`)"
        )
    lines.extend(
        [
            "",
            "Scores the DA daily price facts in the warehouse against the four checks of",
            "ADR-003. Precision of the source is not claimed here; this report measures",
            "whether the stored table looks complete, unique, plausible and unit-consistent.",
            "",
            "## Score",
            "",
            "| Check | Weight | What it measures | Result | Points |",
            "|---|---:|---|---|---:|",
            f"| Completeness | {WEIGHT_COMPLETENESS:.0f} | Rows found vs the previous "
            f"document's row count | {_percent(report.completeness)} "
            f"({report.rows} of {report.expected_rows} expected) | "
            f"{_points(WEIGHT_COMPLETENESS, report.completeness)} |",
            f"| Duplicates | {WEIGHT_DUPLICATES:.0f} | Rows repeating a category, commodity "
            f"and specification in one document | {report.duplicate_rows} "
            f"({_percent(report.duplicate_share)} of rows) | "
            f"{_points(WEIGHT_DUPLICATES, 1.0 - report.duplicate_share)} |",
            f"| Outliers | {WEIGHT_OUTLIERS:.0f} | Prices more than 3x the 30-day median of "
            f"the same commodity, specification and unit | {report.outlier_rows} "
            f"({_percent(report.outlier_share)} of priced rows) | "
            f"{_points(WEIGHT_OUTLIERS, 1.0 - report.outlier_share)} |",
            f"| Unit conflicts | {WEIGHT_UNIT_CONFLICTS:.0f} | Commodities reported in two "
            f"known units on the same day | {report.unit_conflict_commodities} of "
            f"{report.known_unit_commodities} | "
            f"{_points(WEIGHT_UNIT_CONFLICTS, 1.0 - report.unit_conflict_share)} |",
            f"| **DQ score** | 100 | Weighted sum | **{report.score:.2f} / 100** | "
            f"**{report.score:.2f}** |",
            "",
            f"- Documents scored: {len(report.documents)}",
            f"- Rows: {report.rows} ({report.priced_rows} with a price)",
            f"- Run id: `{report.run_id}` at {report.run_at.isoformat(timespec='seconds')}",
            f"- DTI SRP facts: {report.srp_rows} rows in {report.srp_bulletins} bulletins, "
            f"{report.srp_duplicate_rows} duplicate item/market rows. SRP rows are a price "
            "cap list, not a daily series, so they are checked for duplicates only.",
            "",
            "## Worst documents",
            "",
        ]
    )
    worst = sorted(report.documents, key=lambda doc: (doc.score, doc.doc_id))[:10]
    lines.extend(
        [
            "| Document | Rows | Expected | Completeness | Duplicates | Outliers | "
            "Unit conflicts | Score |",
            "|---|---:|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for doc in worst:
        lines.append(
            f"| `{doc.doc_id}` | {doc.rows} | {doc.expected_rows} | "
            f"{_percent(doc.completeness)} | {doc.duplicate_rows} | {doc.outlier_rows} | "
            f"{doc.unit_conflict_commodities} | {doc.score:.2f} |"
        )
    lines.append("")

    lines.append(f"## Outliers ({len(report.outliers)})")
    lines.append("")
    if not report.outliers:
        lines.append("No price is more than 3x the 30-day median.")
    else:
        for outlier in report.outliers:
            lines.append(f"- {outlier.describe()}")
    lines.append("")

    lines.extend(
        [
            "## By document",
            "",
            "| Document | Date | Rows | Priced | Expected | Completeness | Duplicates | "
            "Outliers | Unit conflicts | Score |",
            "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for doc in report.documents:
        lines.append(
            f"| `{doc.doc_id}` | {doc.doc_date.isoformat()} | {doc.rows} | "
            f"{doc.priced_rows} | {doc.expected_rows} | {_percent(doc.completeness)} | "
            f"{doc.duplicate_rows} | {doc.outlier_rows} | "
            f"{doc.unit_conflict_commodities} | {doc.score:.2f} |"
        )
    return "\n".join(lines).rstrip() + "\n"


# --------------------------------------------------------------------------- #
# Command line
# --------------------------------------------------------------------------- #
def main(argv: Sequence[str] | None = None) -> int:
    """Run the data-quality checks, store the run and write the report."""
    parser = argparse.ArgumentParser(
        prog="python -m palengke.evaluate.quality",
        description="Score the DA daily facts against the four ADR-003 checks.",
    )
    parser.add_argument("--report", type=Path, help="Write the Markdown report to this path.")
    parser.add_argument("--json", action="store_true", help="Print the summary as JSON.")
    parser.add_argument("--no-save", action="store_true", help="Do not store the run in DuckDB.")
    args = parser.parse_args(argv)

    settings = get_settings()
    try:
        report = run_quality(settings)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    if not args.no_save:
        save_run(settings, report)
    if args.report is not None:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(render_report(report), encoding="utf-8", newline="\n")

    if args.json:
        payload = {
            "run_id": report.run_id,
            "documents": len(report.documents),
            "rows": report.rows,
            "priced_rows": report.priced_rows,
            "completeness": round(report.completeness, 4),
            "duplicate_rows": report.duplicate_rows,
            "outlier_rows": report.outlier_rows,
            "unit_conflict_commodities": report.unit_conflict_commodities,
            "known_unit_commodities": report.known_unit_commodities,
            "score": report.score,
            "srp_bulletins": report.srp_bulletins,
            "srp_rows": report.srp_rows,
            "srp_duplicate_rows": report.srp_duplicate_rows,
        }
        print(json.dumps(payload, indent=2))
    else:
        print(f"{len(report.documents)} documents, {report.rows} rows, {report.priced_rows} priced")
        print(
            f"completeness {_percent(report.completeness)}  "
            f"duplicates {report.duplicate_rows}  outliers {report.outlier_rows}  "
            f"unit conflicts {report.unit_conflict_commodities}"
        )
        print(f"DQ score {report.score:.2f} / 100  (run {report.run_id})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
