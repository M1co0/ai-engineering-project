"""SRP flags and price-spike alerts for the DA daily facts (Day 10).

Two alert types:

* **SRP check** (``srp_check``). A DA daily price row joins a DTI SRP row when
  both share a ``commodity_id``. The SRP is printed per pack size (for example
  ``250g``), so it is converted to PHP per kilo first. A DA row is flagged when
  its price per kilo is above the highest SRP per kilo among the bulletins that
  are effective on the document's date. That is the strict test: above every
  published SRP item for the commodity. The report also counts rows above the
  cheapest SRP per kilo, as a watch figure only, because the DA price is for a
  loose generic product and the SRP is for a named brand and pack size.
* **Price spikes** (``detect_spikes``). A day is flagged when the price is at
  least 1.3x the median of the previous 14 days of the same series and above
  every price of those 14 days (a new 14-day high). Nearby flagged days form one
  event. A series is one printed line: commodity id, origin, brand,
  specification and unit, so local and imported garlic stay apart.

The hand check lives in ``data/alerts/handcheck.csv``. Each checked event has a
verdict (``confirmed`` or ``rejected``) and a reason. The report prints the
precision: confirmed events divided by checked events.

Run it after the facts build:

    python -m palengke.evaluate.alerts --report reports/alerts.md
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import statistics
import sys
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

from palengke.config import Settings, get_settings
from palengke.evaluate.quality import DaFact, load_da_facts, series_key
from palengke.extract.units import Unit

SPIKE_FACTOR = Decimal("1.3")
SPIKE_WINDOW_DAYS = 14
SPIKE_MIN_PRIOR_DAYS = 5
VERDICT_CONFIRMED = "confirmed"
VERDICT_REJECTED = "rejected"
HANDCHECK_COLUMNS = (
    "event_id",
    "start_doc_id",
    "commodity",
    "specification",
    "unit",
    "first_price",
    "baseline_median",
    "ratio",
    "source_page",
    "verdict",
    "reason",
)

_PACK_SIZE = re.compile(r"\s*(\d+(?:\.\d+)?)\s*(kg|g)\s*", re.IGNORECASE)


# --------------------------------------------------------------------------- #
# SRP facts
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class SrpItem:
    """One DTI SRP row converted to a price per kilo."""

    bulletin_id: str
    commodity_id: str
    item: str
    unit: str
    srp_php: Decimal
    srp_per_kg: Decimal
    effective_from: date
    effective_until: date | None

    def covers(self, day: date) -> bool:
        """True when the bulletin is in force on the given date."""
        if day < self.effective_from:
            return False
        return self.effective_until is None or day <= self.effective_until


@dataclass(frozen=True, slots=True)
class SrpComparison:
    """How the DA daily prices of one commodity compare with its SRP per kilo."""

    commodity_id: str
    commodity: str
    da_rows: int
    da_days: int
    da_min_php: Decimal
    da_max_php: Decimal
    srp_min_per_kg: Decimal
    srp_min_item: str
    srp_max_per_kg: Decimal
    srp_max_item: str
    above_lowest_rows: int
    above_highest_rows: int


@dataclass(frozen=True, slots=True)
class SrpFlag:
    """One DA price above the highest SRP per kilo of every effective bulletin."""

    doc_id: str
    doc_date: date
    commodity: str
    specification: str
    price_php: Decimal
    srp_max_per_kg: Decimal
    srp_max_item: str
    source_page: int


def pack_size_in_kg(unit: str) -> Decimal | None:
    """Convert a printed pack size (``250g``, ``1kg``) to kilos. None if unknown."""
    match = _PACK_SIZE.fullmatch(unit)
    if match is None:
        return None
    value = Decimal(match.group(1))
    if value <= 0:
        return None
    return value if match.group(2).lower() == "kg" else value / Decimal(1000)


def load_srp_items(settings: Settings) -> list[SrpItem]:
    """Read the stored DTI SRP rows that link to a DA commodity, as PHP per kilo."""
    path = settings.warehouse_path
    if not path.is_file():
        msg = f"no warehouse at {path}; run python -m palengke.warehouse.facts first"
        raise ValueError(msg)
    import duckdb

    try:
        with duckdb.connect(str(path), read_only=True) as con:
            rows = con.execute(
                """
                SELECT bulletin_id, commodity_id, item, unit, srp_php,
                       effective_from, effective_until
                FROM dti_srp_facts
                WHERE commodity_id IS NOT NULL
                ORDER BY commodity_id, effective_from, item, unit
                """
            ).fetchall()
    except duckdb.CatalogException as exc:
        msg = f"dti_srp_facts is missing in {path}; run python -m palengke.warehouse.facts"
        raise ValueError(msg) from exc

    items: list[SrpItem] = []
    for bulletin_id, commodity_id, item, unit, srp_php, effective_from, effective_until in rows:
        kilos = pack_size_in_kg(unit)
        if kilos is None:
            continue
        items.append(
            SrpItem(
                bulletin_id=bulletin_id,
                commodity_id=commodity_id,
                item=item,
                unit=unit,
                srp_php=srp_php,
                srp_per_kg=srp_php / kilos,
                effective_from=effective_from,
                effective_until=effective_until,
            )
        )
    return items


def srp_check(
    facts: Sequence[DaFact], srp_items: Sequence[SrpItem]
) -> tuple[list[SrpComparison], list[SrpFlag]]:
    """Compare DA prices per kilo against the SRP per kilo of the same commodity."""
    by_commodity: dict[str, list[SrpItem]] = defaultdict(list)
    for item in srp_items:
        by_commodity[item.commodity_id].append(item)

    joined: dict[str, list[DaFact]] = defaultdict(list)
    flags: list[SrpFlag] = []
    above_lowest: dict[str, int] = defaultdict(int)
    above_highest: dict[str, int] = defaultdict(int)

    for row in facts:
        if row.price_php is None or row.unit != Unit.KILOGRAM.value:
            continue
        candidates = by_commodity.get(row.commodity_id)
        if not candidates:
            continue
        active = [item for item in candidates if item.covers(row.doc_date)]
        if not active:
            continue
        joined[row.commodity_id].append(row)
        cheapest = min(active, key=lambda item: (item.srp_per_kg, item.item, item.unit))
        dearest = max(active, key=lambda item: (item.srp_per_kg, item.item, item.unit))
        if row.price_php > cheapest.srp_per_kg:
            above_lowest[row.commodity_id] += 1
        if row.price_php > dearest.srp_per_kg:
            above_highest[row.commodity_id] += 1
            flags.append(
                SrpFlag(
                    doc_id=row.doc_id,
                    doc_date=row.doc_date,
                    commodity=row.commodity,
                    specification=row.specification,
                    price_php=row.price_php,
                    srp_max_per_kg=dearest.srp_per_kg,
                    srp_max_item=f"{dearest.item} {dearest.unit}",
                    source_page=row.source_page,
                )
            )

    comparisons: list[SrpComparison] = []
    for commodity_id in sorted(joined):
        rows = joined[commodity_id]
        items = by_commodity[commodity_id]
        cheapest = min(items, key=lambda item: (item.srp_per_kg, item.item, item.unit))
        dearest = max(items, key=lambda item: (item.srp_per_kg, item.item, item.unit))
        prices = [row.price_php for row in rows if row.price_php is not None]
        comparisons.append(
            SrpComparison(
                commodity_id=commodity_id,
                commodity=rows[0].commodity,
                da_rows=len(rows),
                da_days=len({row.doc_id for row in rows}),
                da_min_php=min(prices),
                da_max_php=max(prices),
                srp_min_per_kg=cheapest.srp_per_kg,
                srp_min_item=f"{cheapest.item} {cheapest.unit}",
                srp_max_per_kg=dearest.srp_per_kg,
                srp_max_item=f"{dearest.item} {dearest.unit}",
                above_lowest_rows=above_lowest[commodity_id],
                above_highest_rows=above_highest[commodity_id],
            )
        )
    flags.sort(key=lambda flag: (flag.doc_id, flag.commodity, flag.specification))
    return comparisons, flags


# --------------------------------------------------------------------------- #
# Price spikes
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class SpikeEvent:
    """One price-spike event: one or more nearby days above the rule."""

    event_id: str
    commodity_id: str
    commodity: str
    origin: str
    brand: str
    specification: str
    unit: str
    start_doc_id: str
    end_doc_id: str
    source_page: int
    days: int
    first_price: Decimal
    peak_price: Decimal
    peak_doc_id: str
    baseline_median: Decimal
    ratio: float

    def describe(self) -> str:
        spec = f", {self.specification}" if self.specification else ""
        return (
            f"`{self.start_doc_id}`: {self.commodity}{spec} ({self.unit}): "
            f"{self.first_price:.2f} vs median {self.baseline_median:.2f} "
            f"(x{self.ratio:.2f}, {self.days} day{'s' if self.days != 1 else ''})"
        )


def _event_id(key: tuple[str, str, str, str, str], start_doc_id: str) -> str:
    commodity_id, origin, brand, specification, unit = key
    return f"{start_doc_id}|{commodity_id}|{origin}|{brand}|{specification}|{unit}"


def detect_spikes(facts: Sequence[DaFact]) -> list[SpikeEvent]:
    """Find the spike events in the DA daily facts, oldest first."""
    grouped: dict[tuple[str, str, str, str, str], list[DaFact]] = defaultdict(list)
    for row in facts:
        if row.price_php is None or row.unit == Unit.UNKNOWN.value:
            continue
        grouped[series_key(row)].append(row)

    events: list[SpikeEvent] = []
    for key in sorted(grouped):
        rows = sorted(grouped[key], key=lambda row: row.doc_id)
        flagged: list[tuple[int, Decimal, Decimal]] = []
        for index, row in enumerate(rows):
            prior = [
                earlier.price_php
                for earlier in rows[max(0, index - SPIKE_WINDOW_DAYS) : index]
                if earlier.price_php is not None
            ]
            if len(prior) < SPIKE_MIN_PRIOR_DAYS or row.price_php is None:
                continue
            median = Decimal(str(statistics.median(prior)))
            if median <= 0:
                continue
            if row.price_php >= median * SPIKE_FACTOR and row.price_php > max(prior):
                flagged.append((index, row.price_php, median))

        groups: list[list[tuple[int, Decimal, Decimal]]] = []
        for item in flagged:
            if groups and item[0] == groups[-1][-1][0] + 1:
                groups[-1].append(item)
            else:
                groups.append([item])

        for group in groups:
            first_index, first_price, median = group[0]
            first_row = rows[first_index]
            peak_index, peak_price, _ = max(group, key=lambda item: (item[1], -item[0]))
            events.append(
                SpikeEvent(
                    event_id=_event_id(key, first_row.doc_id),
                    commodity_id=key[0],
                    commodity=first_row.commodity,
                    origin=first_row.origin,
                    brand=first_row.brand,
                    specification=first_row.specification,
                    unit=first_row.unit,
                    start_doc_id=first_row.doc_id,
                    end_doc_id=rows[group[-1][0]].doc_id,
                    source_page=first_row.source_page,
                    days=len(group),
                    first_price=first_price,
                    peak_price=peak_price,
                    peak_doc_id=rows[peak_index].doc_id,
                    baseline_median=median,
                    ratio=round(float(first_price / median), 2),
                )
            )
    events.sort(key=lambda event: (event.start_doc_id, event.commodity_id, event.event_id))
    return events


# --------------------------------------------------------------------------- #
# Hand check
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class HandCheck:
    """The verdict of one hand-checked event."""

    event_id: str
    verdict: str
    reason: str


def load_handcheck(path: Path) -> dict[str, HandCheck]:
    """Read the hand-check CSV. Return a dict keyed by event id."""
    if not path.is_file():
        msg = f"no hand-check file at {path}"
        raise ValueError(msg)
    checks: dict[str, HandCheck] = {}
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None or tuple(reader.fieldnames) != HANDCHECK_COLUMNS:
            msg = f"{path} must have the columns {', '.join(HANDCHECK_COLUMNS)}"
            raise ValueError(msg)
        for line_number, raw in enumerate(reader, start=2):
            event_id = (raw["event_id"] or "").strip()
            verdict = (raw["verdict"] or "").strip()
            reason = (raw["reason"] or "").strip()
            if verdict not in {VERDICT_CONFIRMED, VERDICT_REJECTED}:
                msg = f"{path}:{line_number}: verdict must be confirmed or rejected"
                raise ValueError(msg)
            if not event_id or not reason:
                msg = f"{path}:{line_number}: event_id and reason are required"
                raise ValueError(msg)
            if event_id in checks:
                msg = f"{path}:{line_number}: duplicate event_id {event_id}"
                raise ValueError(msg)
            checks[event_id] = HandCheck(event_id=event_id, verdict=verdict, reason=reason)
    return checks


# --------------------------------------------------------------------------- #
# Report
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class AlertsReport:
    """One alerts run: SRP comparison, spike events and the hand-check verdicts."""

    run_at: datetime
    srp: tuple[SrpComparison, ...]
    srp_flags: tuple[SrpFlag, ...]
    spikes: tuple[SpikeEvent, ...]
    handchecks: dict[str, HandCheck]

    @property
    def checked(self) -> int:
        """Checked spike events."""
        return sum(1 for event in self.spikes if event.event_id in self.handchecks)

    @property
    def confirmed(self) -> int:
        """Checked spike events with a confirmed verdict."""
        return sum(
            1
            for event in self.spikes
            if self.handchecks.get(event.event_id) is not None
            and self.handchecks[event.event_id].verdict == VERDICT_CONFIRMED
        )

    @property
    def precision(self) -> float | None:
        """Share of checked spike events that were confirmed."""
        checked = self.checked
        if not checked:
            return None
        return self.confirmed / checked


def run_alerts(
    settings: Settings | None = None,
    *,
    handcheck_path: Path | None = None,
    run_at: datetime | None = None,
) -> AlertsReport:
    """Run the SRP check and the spike detector, and join the hand-check file."""
    settings = settings or get_settings()
    facts = load_da_facts(settings)
    if not facts:
        msg = "da_price_facts is empty; run python -m palengke.warehouse.facts first"
        raise ValueError(msg)
    comparisons, flags = srp_check(facts, load_srp_items(settings))
    spikes = detect_spikes(facts)
    path = handcheck_path or default_handcheck_path(settings)
    handchecks = load_handcheck(path) if path.is_file() else {}
    return AlertsReport(
        run_at=run_at or datetime.now(UTC),
        srp=tuple(comparisons),
        srp_flags=tuple(flags),
        spikes=tuple(spikes),
        handchecks=handchecks,
    )


def default_handcheck_path(settings: Settings) -> Path:
    """The hand-check CSV for the local warehouse (``<data_dir>/alerts/handcheck.csv``)."""
    return settings.data_dir / "alerts" / "handcheck.csv"


# --------------------------------------------------------------------------- #
# Markdown report
# --------------------------------------------------------------------------- #
def _peso(value: Decimal) -> str:
    return f"P{value:.2f}"


def _percent(value: float) -> str:
    return f"{value * 100:.2f}%"


def render_report(report: AlertsReport, *, include_generated: bool = True) -> str:
    """Render the alerts report as Markdown."""
    lines: list[str] = ["# Alerts report: SRP flags and price spikes"]
    if include_generated:
        lines.extend(["", f"Generated: {report.run_at.date().isoformat()}"])
    lines.extend(
        [
            "",
            "Two alert types run on the DA daily price facts in the warehouse. Both",
            "point back to the source page of the DA PDF. The SRP reference is the",
            "latest DTI SRP bulletin that is in force on the document's date.",
            "",
            "## Summary",
            "",
            "| Alert | Rule | Events | Hand-checked | Confirmed | Precision |",
            "|---|---|---:|---:|---:|---:|",
            f"| SRP breach | DA price per kilo above the highest SRP per kilo of the "
            f"same commodity | {len(report.srp_flags)} | n/a | n/a | n/a |",
            f"| Price spike | Price at least {SPIKE_FACTOR}x the median of the previous "
            f"{SPIKE_WINDOW_DAYS} days and a new {SPIKE_WINDOW_DAYS}-day high | "
            f"{len(report.spikes)} | {report.checked} | {report.confirmed} | "
            f"{_percent(report.precision) if report.precision is not None else 'n/a'} |",
            "",
            "- Spike rule: a series is one printed line (commodity id, origin, brand,",
            f"  specification, unit). It needs at least {SPIKE_MIN_PRIOR_DAYS} priced days",
            f"  in the previous {SPIKE_WINDOW_DAYS} days before it can alert. Nearby",
            "  flagged days form one event.",
            "- Hand check: each spike event is checked against its source PDF page and",
            "  the daily series. A verdict of `confirmed` means the price is printed on",
            "  the page, on the same table row as the commodity, and is a plausible",
            "  market price. `rejected` means the source prints the price but the value",
            "  is a clear source error, or the parser read the wrong row. The verdicts",
            "  are in `data/alerts/handcheck.csv`.",
            "- SRP alerts are not hand-checked as events: no DA salt price is above the",
            "  highest SRP per kilo. See the SRP watch table below.",
            "",
            "## SRP watch",
            "",
            "A DA row joins an SRP item when both share a `commodity_id`. Only the two",
            "salt commodities join: the DA reports loose salt per kilo, while the DTI",
            "SRP lists branded packs (for example 250g and 1kg). The SRP is converted",
            "to PHP per kilo with the printed pack size before the comparison.",
            "",
            "| Commodity | DA rows | DA days | DA price/kg | SRP per kg | Cheapest SRP item "
            "| Dearest SRP item | Days above cheapest | Days above dearest |",
            "|---|---:|---:|---|---|---|---|---:|---:|",
        ]
    )
    for comparison in report.srp:
        lines.append(
            f"| {comparison.commodity} (`{comparison.commodity_id}`) | "
            f"{comparison.da_rows} | {comparison.da_days} | "
            f"{_peso(comparison.da_min_php)} to {_peso(comparison.da_max_php)} | "
            f"{_peso(comparison.srp_min_per_kg)} to {_peso(comparison.srp_max_per_kg)} | "
            f"{comparison.srp_min_item} | {comparison.srp_max_item} | "
            f"{comparison.above_lowest_rows} of {comparison.da_rows} | "
            f"{comparison.above_highest_rows} of {comparison.da_rows} |"
        )
    lines.extend(["", f"### SRP breach flags ({len(report.srp_flags)})", ""])
    if not report.srp_flags:
        lines.append(
            "No DA daily price is above the highest SRP per kilo of its commodity. "
            "Loose market salt and a branded SRP pack are not like-for-like goods, "
            "so a price above the cheapest branded pack is shown as a watch figure "
            "only and is not flagged as a breach."
        )
    else:
        for flag in report.srp_flags:
            lines.append(
                f"- `{flag.doc_id}` page {flag.source_page}: {flag.commodity} "
                f"{flag.specification}: {_peso(flag.price_php)} per kilo vs highest SRP "
                f"{_peso(flag.srp_max_per_kg)} ({flag.srp_max_item})"
            )
    lines.extend(
        [
            "",
            f"## Price spike events ({len(report.spikes)})",
            "",
            "| # | Start | End | Commodity | Specification | Unit | First price "
            "| 14-day median | Ratio | Days | Page | Verdict |",
            "|---:|---|---|---|---|---|---:|---:|---:|---:|---:|---|",
        ]
    )
    for number, event in enumerate(report.spikes, start=1):
        check = report.handchecks.get(event.event_id)
        verdict = check.verdict if check is not None else "not checked"
        spec = event.specification or "-"
        lines.append(
            f"| {number} | `{event.start_doc_id}` | `{event.end_doc_id}` | "
            f"{event.commodity} | {spec} | {event.unit} | "
            f"{_peso(event.first_price)} | {_peso(event.baseline_median)} | "
            f"x{event.ratio:.2f} | {event.days} | {event.source_page} | {verdict} |"
        )
    lines.extend(["", "### Hand-check notes", ""])
    rejected = [
        event
        for event in report.spikes
        if (check := report.handchecks.get(event.event_id)) is not None
        and check.verdict == VERDICT_REJECTED
    ]
    confirmed = [
        event
        for event in report.spikes
        if (check := report.handchecks.get(event.event_id)) is not None
        and check.verdict == VERDICT_CONFIRMED
    ]
    if not report.checked:
        lines.append("No event has a hand-check verdict yet.")
    else:
        lines.append(
            f"- Checked: {report.checked} of {len(report.spikes)} events "
            f"({report.confirmed} confirmed, {len(rejected)} rejected)."
        )
        if report.precision is not None:
            lines.append(
                f"- Precision: {report.confirmed} of {report.checked} = "
                f"{_percent(report.precision)}."
            )
        if rejected:
            lines.append("- Rejected events:")
            for event in rejected:
                check = report.handchecks[event.event_id]
                lines.append(f"  - {event.describe()}. Reason: {check.reason}")
        if confirmed:
            lines.append(
                "- Confirmed events: the price is printed on the source page on the "
                "same table row as the commodity, and the level is a plausible market "
                "price. Reasons are in `data/alerts/handcheck.csv`."
            )
    return "\n".join(lines).rstrip() + "\n"


# --------------------------------------------------------------------------- #
# Command line
# --------------------------------------------------------------------------- #
def main(argv: Sequence[str] | None = None) -> int:
    """Run the alerts, store nothing, and write the report."""
    parser = argparse.ArgumentParser(
        prog="python -m palengke.evaluate.alerts",
        description="Run the SRP check and the price-spike alerts, then write the report.",
    )
    parser.add_argument("--report", type=Path, help="Write the Markdown report to this path.")
    parser.add_argument("--handcheck", type=Path, help="Hand-check CSV to use.")
    parser.add_argument("--json", action="store_true", help="Print the summary as JSON.")
    args = parser.parse_args(argv)

    settings = get_settings()
    events_file = args.handcheck or default_handcheck_path(settings)
    try:
        report = run_alerts(settings, handcheck_path=events_file)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    if args.report is not None:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(render_report(report), encoding="utf-8", newline="\n")

    if args.json:
        payload = {
            "srp_flags": len(report.srp_flags),
            "spike_events": len(report.spikes),
            "checked": report.checked,
            "confirmed": report.confirmed,
            "precision": None if report.precision is None else round(report.precision, 4),
        }
        print(json.dumps(payload, indent=2))
    else:
        print(f"SRP breach flags: {len(report.srp_flags)}")
        print(f"Spike events: {len(report.spikes)}")
        if report.precision is not None:
            print(
                f"Hand-checked: {report.checked}  confirmed: {report.confirmed}  "
                f"precision: {_percent(report.precision)}"
            )
        else:
            print("Hand-checked: 0")
    return 0


if __name__ == "__main__":
    sys.exit(main())
