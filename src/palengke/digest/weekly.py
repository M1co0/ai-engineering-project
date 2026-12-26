"""Weekly digest in English, Tagalog and SMS, with grounded claims (Day 14).

The digest reads the DA daily price facts in the warehouse and covers the last
7 DA price editions (not calendar weeks: the DA does not print on every day).
It compares the average price of each commodity and unit in that week with the
average of the 7 editions before it, and lists the 3 largest rises, the 3
largest falls and every price-spike event that starts in the week.

Every sentence in the digest is a *claim*. A claim carries the source rows it
was computed from (document id, date, page, commodity, price). The glossary:

* **grounded claim**: a claim with at least one source row. The groundedness
  gate (ADR-003, ADR-006) requires 0 claims without a source row.
* **resolvable source row**: a row with a document id, a page of 1 or more and
  a price above 0. For a price claim the checker also recomputes both weekly
  averages and the change from the attached rows and requires them to match
  the claim. For a spike claim it requires the attached row to repeat the
  flagged price for that commodity.

No language model writes the digest. English and Tagalog come from fixed
templates. The Tagalog text is a template translation and is not yet reviewed
by a bilingual speaker (see the limits in the report).

    python -m palengke.digest.weekly --report reports/digest.md \
        --write-digest data/digest/digest.json
    python -m palengke.digest.weekly --check
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

from palengke.config import Settings, get_settings
from palengke.evaluate.alerts import SpikeEvent, detect_spikes
from palengke.evaluate.quality import DaFact, load_da_facts
from palengke.extract.units import Unit

WEEK_DAYS = 7
TOP_MOVERS = 3
MIN_DAYS_PER_WEEK = 3
SMS_LIMIT = 160
KNOWN_UNITS = frozenset({Unit.KILOGRAM.value, Unit.PIECE.value})
CLAIM_PRICE_UP = "price_up"
CLAIM_PRICE_DOWN = "price_down"
CLAIM_SPIKE = "spike"
_DA_PRICE_MONITORING_URL = "https://www.da.gov.ph/price-monitoring/"
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_CENT = Decimal("0.01")


# --------------------------------------------------------------------------- #
# Data model
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class Evidence:
    """One source row behind a claim: where the printed price is."""

    doc_id: str
    doc_date: date
    source_page: int
    commodity: str
    specification: str
    unit: str
    price_php: Decimal

    def to_dict(self) -> dict[str, object]:
        """JSON-ready record. The price stays a string, so no rounding is lost."""
        return {
            "doc_id": self.doc_id,
            "doc_date": self.doc_date.isoformat(),
            "source_page": self.source_page,
            "commodity": self.commodity,
            "specification": self.specification,
            "unit": self.unit,
            "price_php": f"{self.price_php:.2f}",
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Evidence:
        """Rebuild one source row from its JSON record."""
        return cls(
            doc_id=str(data["doc_id"]),
            doc_date=date.fromisoformat(str(data["doc_date"])),
            source_page=int(data["source_page"]),
            commodity=str(data["commodity"]),
            specification=str(data.get("specification", "")),
            unit=str(data["unit"]),
            price_php=Decimal(str(data["price_php"])),
        )


@dataclass(frozen=True, slots=True)
class Claim:
    """One sentence of the digest in English and Tagalog, with its evidence."""

    claim_id: str
    kind: str
    commodity_id: str
    text_en: str
    text_tl: str
    value: dict[str, str]
    evidence: tuple[Evidence, ...]

    def to_dict(self) -> dict[str, object]:
        """JSON-ready record."""
        return {
            "claim_id": self.claim_id,
            "kind": self.kind,
            "commodity_id": self.commodity_id,
            "text_en": self.text_en,
            "text_tl": self.text_tl,
            "value": dict(self.value),
            "evidence": [row.to_dict() for row in self.evidence],
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Claim:
        """Rebuild one claim from its JSON record."""
        raw_value: Mapping[str, Any] = data.get("value") or {}
        raw_evidence: Sequence[Mapping[str, Any]] = data.get("evidence") or []
        return cls(
            claim_id=str(data["claim_id"]),
            kind=str(data["kind"]),
            commodity_id=str(data["commodity_id"]),
            text_en=str(data["text_en"]),
            text_tl=str(data["text_tl"]),
            value={str(key): str(value) for key, value in raw_value.items()},
            evidence=tuple(Evidence.from_dict(row) for row in raw_evidence),
        )


@dataclass(frozen=True, slots=True)
class WeeklyDigest:
    """One weekly digest: the window, the claims and the short SMS text."""

    week_days: tuple[date, ...]
    previous_days: tuple[date, ...]
    generated_at: datetime
    documents_in_week: int
    claims: tuple[Claim, ...]
    sms: str

    @property
    def week_start(self) -> date:
        """First DA edition date of the digest week."""
        return self.week_days[0]

    @property
    def week_end(self) -> date:
        """Last DA edition date of the digest week."""
        return self.week_days[-1]

    @property
    def previous_start(self) -> date:
        """First DA edition date of the previous week."""
        return self.previous_days[0]

    @property
    def previous_end(self) -> date:
        """Last DA edition date of the previous week."""
        return self.previous_days[-1]

    @property
    def claims_with_source(self) -> int:
        """Claims that carry at least one source row."""
        return sum(1 for claim in self.claims if claim.evidence)

    @property
    def grounded(self) -> bool:
        """True when every claim has a source row."""
        return self.claims_with_source == len(self.claims)

    @property
    def grounded_share(self) -> float:
        """Share of claims with a source row, from 0 to 1."""
        if not self.claims:
            return 1.0
        return self.claims_with_source / len(self.claims)

    def to_dict(self) -> dict[str, object]:
        """JSON-ready record."""
        return {
            "day": 14,
            "week_start": self.week_start.isoformat(),
            "week_end": self.week_end.isoformat(),
            "week_days": [day.isoformat() for day in self.week_days],
            "previous_days": [day.isoformat() for day in self.previous_days],
            "generated_at": self.generated_at.isoformat(timespec="seconds"),
            "documents_in_week": self.documents_in_week,
            "claims": [claim.to_dict() for claim in self.claims],
            "sms": self.sms,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> WeeklyDigest:
        """Rebuild a digest from its JSON record."""
        week_days: Sequence[str] = data["week_days"]
        previous_days: Sequence[str] = data["previous_days"]
        raw_claims: Sequence[Mapping[str, Any]] = data["claims"]
        return cls(
            week_days=tuple(date.fromisoformat(day) for day in week_days),
            previous_days=tuple(date.fromisoformat(day) for day in previous_days),
            generated_at=datetime.fromisoformat(str(data["generated_at"])),
            documents_in_week=int(data.get("documents_in_week", len(week_days))),
            claims=tuple(Claim.from_dict(claim) for claim in raw_claims),
            sms=str(data["sms"]),
        )


@dataclass(frozen=True, slots=True)
class Mover:
    """One commodity and unit whose weekly average price changed."""

    commodity_id: str
    commodity: str
    unit: str
    week_avg: Decimal
    prev_avg: Decimal
    change_pct: Decimal
    evidence: tuple[Evidence, ...]


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def _money(value: Decimal) -> Decimal:
    return value.quantize(_CENT, rounding=ROUND_HALF_UP)


def _mean(values: Sequence[Decimal]) -> Decimal:
    return sum(values, Decimal("0")) / len(values)


def _day_means(rows: Sequence[Evidence]) -> dict[date, Decimal]:
    """Average price per document date, so a day with more rows does not count more."""
    grouped: dict[date, list[Decimal]] = defaultdict(list)
    for row in rows:
        grouped[row.doc_date].append(row.price_php)
    return {day: _mean(prices) for day, prices in grouped.items()}


def _percent_change(old: Decimal, new: Decimal) -> Decimal:
    if old <= 0:
        return Decimal("0")
    return ((new - old) / old * 100).quantize(_CENT, rounding=ROUND_HALF_UP)


def _short_name(commodity: str) -> str:
    return commodity.split(",")[0].strip()[:20].rstrip(" (,")


def _short_date(day: date) -> str:
    return f"{_MONTHS[day.month - 1]} {day.day}"


def _sms_window(start: date, end: date) -> str:
    if start.month == end.month:
        return f"{_MONTHS[start.month - 1]} {start.day}-{end.day}"
    return f"{_short_date(start)}-{_short_date(end)}"


def freshness_hours(digest: WeeklyDigest) -> float:
    """Hours between the publication of the latest DA edition and the digest update.

    Publication is the printed date of the newest DA price document in the digest
    (the data is not published with a time, so midnight UTC of that date is used).
    The dashboard update time is ``generated_at``. A late digest shows a high
    value; this is the freshness gauge of the proposal.
    """
    published = datetime.combine(digest.week_end, datetime.min.time(), tzinfo=UTC)
    seconds = (digest.generated_at - published).total_seconds()
    return round(seconds / 3600, 2)


def week_windows(days: Sequence[date]) -> tuple[tuple[date, ...], tuple[date, ...]]:
    """Split the distinct edition dates into the latest 7 days and the 7 before."""
    ordered = sorted(set(days))
    if len(ordered) < WEEK_DAYS * 2:
        msg = f"need at least {WEEK_DAYS * 2} DA edition dates, found {len(ordered)}"
        raise ValueError(msg)
    return (
        tuple(ordered[-WEEK_DAYS:]),
        tuple(ordered[-WEEK_DAYS * 2 : -WEEK_DAYS]),
    )


def _evidence_of(fact: DaFact) -> Evidence | None:
    if fact.price_php is None:
        return None
    return Evidence(
        doc_id=fact.doc_id,
        doc_date=fact.doc_date,
        source_page=fact.source_page,
        commodity=fact.commodity,
        specification=fact.specification,
        unit=fact.unit,
        price_php=fact.price_php,
    )


# --------------------------------------------------------------------------- #
# Movers and claims
# --------------------------------------------------------------------------- #
def find_movers(
    facts: Sequence[DaFact],
    week_days: Sequence[date],
    previous_days: Sequence[date],
    *,
    top: int = TOP_MOVERS,
) -> tuple[list[Mover], list[Mover]]:
    """Return the largest rises and the largest falls by average price per unit."""
    week_set = frozenset(week_days)
    previous_set = frozenset(previous_days)
    grouped: dict[tuple[str, str], list[Evidence]] = defaultdict(list)
    for fact in facts:
        if fact.unit not in KNOWN_UNITS:
            continue
        if fact.doc_date not in week_set and fact.doc_date not in previous_set:
            continue
        row = _evidence_of(fact)
        if row is not None:
            grouped[(fact.commodity_id, fact.unit)].append(row)

    movers: list[Mover] = []
    for (commodity_id, unit), rows in sorted(grouped.items()):
        week_rows = [row for row in rows if row.doc_date in week_set]
        previous_rows = [row for row in rows if row.doc_date in previous_set]
        week_means = _day_means(week_rows)
        previous_means = _day_means(previous_rows)
        if len(week_means) < MIN_DAYS_PER_WEEK or len(previous_means) < MIN_DAYS_PER_WEEK:
            continue
        week_avg = _money(_mean(list(week_means.values())))
        previous_avg = _money(_mean(list(previous_means.values())))
        if previous_avg <= 0 or week_avg == previous_avg:
            continue
        change = _percent_change(previous_avg, week_avg)
        if change == 0:
            continue
        names = Counter(row.commodity for row in week_rows)
        commodity = names.most_common(1)[0][0]
        movers.append(
            Mover(
                commodity_id=commodity_id,
                commodity=commodity,
                unit=unit,
                week_avg=week_avg,
                prev_avg=previous_avg,
                change_pct=change,
                evidence=tuple(week_rows + previous_rows),
            )
        )

    rises = sorted(
        (mover for mover in movers if mover.change_pct > 0),
        key=lambda mover: (-mover.change_pct, mover.commodity_id),
    )[:top]
    falls = sorted(
        (mover for mover in movers if mover.change_pct < 0),
        key=lambda mover: (mover.change_pct, mover.commodity_id),
    )[:top]
    return rises, falls


def _price_claim(claim_id: str, kind: str, mover: Mover) -> Claim:
    magnitude = abs(mover.change_pct)
    if kind == CLAIM_PRICE_UP:
        text_en = (
            f"{mover.commodity} ({mover.unit}) rose {magnitude:.1f}% week on week, "
            f"from P{mover.prev_avg:.2f} to P{mover.week_avg:.2f} on average "
            f"across DA daily prices."
        )
        text_tl = (
            f"Umakyat ng {magnitude:.1f}% ang presyo ng {mover.commodity} ({mover.unit}) "
            f"kumpara sa nakaraang linggo: P{mover.prev_avg:.2f} naging "
            f"P{mover.week_avg:.2f} (average ng araw-araw na presyo ng DA)."
        )
    else:
        text_en = (
            f"{mover.commodity} ({mover.unit}) fell {magnitude:.1f}% week on week, "
            f"from P{mover.prev_avg:.2f} to P{mover.week_avg:.2f} on average "
            f"across DA daily prices."
        )
        text_tl = (
            f"Bumaba ng {magnitude:.1f}% ang presyo ng {mover.commodity} ({mover.unit}) "
            f"kumpara sa nakaraang linggo: P{mover.prev_avg:.2f} naging "
            f"P{mover.week_avg:.2f} (average ng araw-araw na presyo ng DA)."
        )
    return Claim(
        claim_id=claim_id,
        kind=kind,
        commodity_id=mover.commodity_id,
        text_en=text_en,
        text_tl=text_tl,
        value={
            "week_avg": f"{mover.week_avg:.2f}",
            "prev_avg": f"{mover.prev_avg:.2f}",
            "change_pct": f"{mover.change_pct:.2f}",
            "unit": mover.unit,
        },
        evidence=mover.evidence,
    )


def _spike_claim(claim_id: str, event: SpikeEvent, facts: Sequence[DaFact]) -> Claim:
    display = (
        f"{event.commodity}, {event.specification}" if event.specification else event.commodity
    )
    key = (event.commodity_id, event.origin, event.brand, event.specification, event.unit)
    rows: list[Evidence] = []
    for fact in facts:
        if fact.price_php is None:
            continue
        if fact.doc_date < date.fromisoformat(event.start_doc_id):
            continue
        if fact.doc_date > date.fromisoformat(event.end_doc_id):
            continue
        if (fact.commodity_id, fact.origin, fact.brand, fact.specification, fact.unit) != key:
            continue
        row = _evidence_of(fact)
        if row is not None:
            rows.append(row)
    text_en = (
        f"DA flagged {display} ({event.unit}) at P{event.first_price:.2f} on "
        f"{event.start_doc_id}, {event.ratio:.2f}x the 14-day median of "
        f"P{event.baseline_median:.2f}."
    )
    text_tl = (
        f"May mataas na presyo ang DA para sa {display} ({event.unit}) sa "
        f"{event.start_doc_id}: P{event.first_price:.2f}, {event.ratio:.2f}x ng "
        f"median ng nakaraang 14 araw."
    )
    return Claim(
        claim_id=claim_id,
        kind=CLAIM_SPIKE,
        commodity_id=event.commodity_id,
        text_en=text_en,
        text_tl=text_tl,
        value={
            "doc_id": event.start_doc_id,
            "commodity": event.commodity,
            "unit": event.unit,
            "first_price": f"{event.first_price:.2f}",
            "ratio": f"{event.ratio:.2f}",
        },
        evidence=tuple(rows),
    )


def build_sms(
    week_days: Sequence[date],
    rises: Sequence[Mover],
    falls: Sequence[Mover],
    spike_count: int,
) -> str:
    """Build the short message. It never exceeds 160 characters."""
    window = _sms_window(week_days[0], week_days[-1])
    parts: list[str] = []
    if rises:
        parts.append(f"{_short_name(rises[0].commodity)} +{rises[0].change_pct:.1f}%")
    if falls:
        parts.append(f"{_short_name(falls[0].commodity)} {falls[0].change_pct:.1f}%")
    if spike_count:
        parts.append(f"{spike_count} spike alert{'s' if spike_count != 1 else ''}")
    body = f"Palengke {window}: " + (", ".join(parts) if parts else "no large moves")
    body += ". DA data, not official."
    if len(body) > SMS_LIMIT:
        body = (
            f"Palengke {window}: {len(rises)} up, {len(falls)} down, "
            f"{spike_count} spike alerts. DA data, not official."
        )
    return body[:SMS_LIMIT]


def build_digest(settings: Settings, *, generated_at: datetime | None = None) -> WeeklyDigest:
    """Build the weekly digest from the DA daily facts in the warehouse."""
    facts = load_da_facts(settings)
    if not facts:
        msg = "da_price_facts is empty; run python -m palengke.warehouse.facts first"
        raise ValueError(msg)
    week_days, previous_days = week_windows([fact.doc_date for fact in facts])
    rises, falls = find_movers(facts, week_days, previous_days)
    week_ids = frozenset(day.isoformat() for day in week_days)
    spikes = [event for event in detect_spikes(facts) if event.start_doc_id in week_ids]

    claims: list[Claim] = []
    for kind, movers in ((CLAIM_PRICE_UP, rises), (CLAIM_PRICE_DOWN, falls)):
        for mover in movers:
            claims.append(_price_claim(f"c{len(claims) + 1:02d}", kind, mover))
    for event in spikes:
        claims.append(_spike_claim(f"c{len(claims) + 1:02d}", event, facts))

    return WeeklyDigest(
        week_days=week_days,
        previous_days=previous_days,
        generated_at=generated_at or datetime.now(UTC),
        documents_in_week=len(week_days),
        claims=tuple(claims),
        sms=build_sms(week_days, rises, falls, len(spikes)),
    )


# --------------------------------------------------------------------------- #
# Groundedness gate
# --------------------------------------------------------------------------- #
def _recompute_price(
    claim: Claim, week_set: frozenset[date], previous_set: frozenset[date]
) -> tuple[Decimal, Decimal, Decimal] | None:
    week_rows = [row for row in claim.evidence if row.doc_date in week_set]
    previous_rows = [row for row in claim.evidence if row.doc_date in previous_set]
    if not week_rows or not previous_rows:
        return None
    week_avg = _money(_mean(list(_day_means(week_rows).values())))
    previous_avg = _money(_mean(list(_day_means(previous_rows).values())))
    if previous_avg <= 0:
        return None
    return week_avg, previous_avg, _percent_change(previous_avg, week_avg)


def grounding_failures(digest: WeeklyDigest) -> list[str]:
    """Return one message per claim that has no resolvable source row.

    This is the CI gate of ADR-003: percent of digest claims without a source
    row must stay at 0. An empty list means every claim passes.
    """
    failures: list[str] = []
    week_set = frozenset(digest.week_days)
    previous_set = frozenset(digest.previous_days)
    for claim in digest.claims:
        if not claim.evidence:
            failures.append(f"{claim.claim_id}: no source row")
            continue
        bad_rows = [
            row
            for row in claim.evidence
            if not row.doc_id or row.source_page < 1 or row.price_php <= 0
        ]
        if bad_rows:
            failures.append(f"{claim.claim_id}: {len(bad_rows)} source row(s) are not resolvable")
            continue
        if claim.kind in {CLAIM_PRICE_UP, CLAIM_PRICE_DOWN}:
            outside = [
                row
                for row in claim.evidence
                if row.doc_date not in week_set and row.doc_date not in previous_set
            ]
            if outside:
                failures.append(
                    f"{claim.claim_id}: {len(outside)} source row(s) are outside the week"
                )
                continue
            recomputed = _recompute_price(claim, week_set, previous_set)
            if recomputed is None:
                failures.append(f"{claim.claim_id}: cannot recompute the averages from the rows")
                continue
            week_avg, previous_avg, change = recomputed
            expected = (
                claim.value.get("week_avg"),
                claim.value.get("prev_avg"),
                claim.value.get("change_pct"),
            )
            actual = (f"{week_avg:.2f}", f"{previous_avg:.2f}", f"{change:.2f}")
            if expected != actual:
                failures.append(
                    f"{claim.claim_id}: claim says {expected} but the rows give {actual}"
                )
        elif claim.kind == CLAIM_SPIKE:
            matched = any(
                row.doc_id == claim.value.get("doc_id")
                and row.commodity == claim.value.get("commodity")
                and f"{row.price_php:.2f}" == claim.value.get("first_price")
                for row in claim.evidence
            )
            if not matched:
                failures.append(f"{claim.claim_id}: no source row repeats the flagged price")
        else:
            failures.append(f"{claim.claim_id}: unknown claim kind {claim.kind}")
    return failures


# --------------------------------------------------------------------------- #
# File I/O
# --------------------------------------------------------------------------- #
def digest_path(settings: Settings) -> Path:
    """Committed digest JSON used by the CI gate and the dashboard."""
    return settings.digest_path


def write_digest(digest: WeeklyDigest, path: Path) -> None:
    """Write the digest JSON."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(digest.to_dict(), indent=2, ensure_ascii=False)
    path.write_text(payload + "\n", encoding="utf-8", newline="\n")


def load_digest(path: Path) -> WeeklyDigest:
    """Read the digest JSON."""
    if not path.is_file():
        msg = f"no digest file at {path}"
        raise ValueError(msg)
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return WeeklyDigest.from_dict(data)


# --------------------------------------------------------------------------- #
# Text and Markdown report
# --------------------------------------------------------------------------- #
def english_text(digest: WeeklyDigest) -> str:
    """The English digest as plain lines, one claim per line with its id."""
    lines = [
        f"Palengke weekly digest, {digest.week_start.isoformat()} to "
        f"{digest.week_end.isoformat()} (DA daily prices, {digest.documents_in_week} editions)",
        "",
    ]
    if not digest.claims:
        lines.append("No large price move and no spike alert this week.")
    for claim in digest.claims:
        lines.append(f"- {claim.text_en} [{claim.claim_id}]")
    lines.extend(
        ["", "Source: Department of Agriculture daily price data. Not an official service."]
    )
    return "\n".join(lines)


def tagalog_text(digest: WeeklyDigest) -> str:
    """The Tagalog digest as plain lines, one claim per line with its id."""
    lines = [
        f"Lingguhang ulat ng Palengke, {digest.week_start.isoformat()} hanggang "
        f"{digest.week_end.isoformat()} (araw-araw na presyo ng DA, "
        f"{digest.documents_in_week} edisyon)",
        "",
    ]
    if not digest.claims:
        lines.append("Walang malaking pagbabago sa presyo at walang alert sa linggong ito.")
    for claim in digest.claims:
        lines.append(f"- {claim.text_tl} [{claim.claim_id}]")
    lines.extend(["", "Pinagmulan: Kagawaran ng Agrikultura. Hindi ito opisyal na serbisyo."])
    return "\n".join(lines)


def _claim_sources(claim: Claim) -> str:
    pages = sorted({(row.doc_id, row.source_page) for row in claim.evidence})
    return ", ".join(f"`{doc_id}` p.{page}" for doc_id, page in pages)


def render_report(digest: WeeklyDigest, *, include_generated: bool = True) -> str:
    """Render the digest report as Markdown."""
    failures = grounding_failures(digest)
    share = digest.grounded_share * 100
    lines: list[str] = ["# Weekly digest report: English, Tagalog and SMS"]
    if include_generated:
        lines.extend(["", f"Generated: {digest.generated_at.date().isoformat()}"])
    lines.extend(
        [
            "",
            "Covers the last 7 DA daily price editions and compares them with the 7",
            "editions before. Every claim carries its source rows; the groundedness gate",
            "fails when any claim has no resolvable source row (ADR-003, ADR-006).",
            "",
            "## Summary",
            "",
            "| Item | Value |",
            "|---|---|",
            f"| Week | {digest.week_start.isoformat()} to {digest.week_end.isoformat()} "
            f"({digest.documents_in_week} DA editions) |",
            f"| Previous week | {digest.previous_start.isoformat()} to "
            f"{digest.previous_end.isoformat()} |",
            f"| Claims | {len(digest.claims)} |",
            f"| Claims with a source row | {digest.claims_with_source} of "
            f"{len(digest.claims)} ({share:.2f}%) |",
            f"| Claims without a source row | {len(failures)} |",
            f"| Groundedness gate | {'pass' if not failures else 'FAIL'} |",
            f"| SMS length | {len(digest.sms)} of {SMS_LIMIT} characters |",
            f"| Freshness | {freshness_hours(digest):.2f} hours from the latest DA edition "
            "to this digest |",
            "",
            "## English digest",
            "",
            "```text",
            english_text(digest),
            "```",
            "",
            "## Tagalog digest",
            "",
            "```text",
            tagalog_text(digest),
            "```",
            "",
            "## SMS form",
            "",
            "```text",
            digest.sms,
            "```",
            "",
            f"Length: {len(digest.sms)} of {SMS_LIMIT} characters.",
            "",
            "## Claims and sources",
            "",
            "| Claim | Kind | Commodity | Source rows |",
            "|---|---|---|---|",
        ]
    )
    for claim in digest.claims:
        lines.append(
            f"| `{claim.claim_id}` | {claim.kind} | {claim.commodity_id} | "
            f"{_claim_sources(claim)} |"
        )
    lines.extend(
        [
            "",
            "## Groundedness check",
            "",
            "- A claim passes when it has at least one source row with a document id, a",
            "  page of 1 or more and a price above 0.",
            "- A price claim is also recomputed from its source rows: the average of the",
            "  daily averages for both weeks and the percent change must match the claim.",
            "- A spike claim must have a source row that repeats the flagged price for the",
            "  commodity on the first flagged date.",
            "- The full evidence rows are in `data/digest/digest.json`.",
            "",
            "## Limits",
            "",
            "- A week here is the last 7 DA price editions, not 7 calendar days: the DA does",
            "  not print a PDF on every day.",
            "- Averages group by commodity id and unit, across origin, brand and",
            "  specification. Two different goods in one commodity id can share an average.",
            "- The Tagalog text comes from fixed templates. It is not yet reviewed by a",
            "  bilingual speaker, so treat it as a draft translation.",
            "- The digest does not forecast. The PSA monthly forecast backtest ends at",
            "  2021-01 and is not part of the weekly text.",
            "- Prices are DA market observations. They can be delayed, incomplete or wrong;",
            "  check the source PDF before a purchase or policy decision.",
            "",
            f"Source: Department of Agriculture daily price data, {_DA_PRICE_MONITORING_URL}.",
            "Palengke is not an official service of DA, DTI or PSA.",
        ]
    )
    return "\n".join(lines).rstrip() + "\n"


# --------------------------------------------------------------------------- #
# Command line
# --------------------------------------------------------------------------- #
def main(argv: Sequence[str] | None = None) -> int:
    """Build the weekly digest, write the report and apply the groundedness gate."""
    parser = argparse.ArgumentParser(
        prog="python -m palengke.digest.weekly",
        description="Build the weekly digest in English, Tagalog and SMS.",
    )
    parser.add_argument("--report", type=Path, help="Write the Markdown report to this path.")
    parser.add_argument("--digest", type=Path, help="Read the digest JSON from this path.")
    parser.add_argument("--write-digest", type=Path, help="Write the digest JSON to this path.")
    parser.add_argument("--json", action="store_true", help="Print the summary as JSON.")
    parser.add_argument(
        "--check",
        action="store_true",
        help="Apply the groundedness gate to the digest JSON (default: data/digest/digest.json).",
    )
    args = parser.parse_args(argv)
    settings = get_settings()

    if args.check:
        path = args.digest or digest_path(settings)
        try:
            digest = load_digest(path)
        except ValueError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1
        failures = grounding_failures(digest)
        if failures:
            for failure in failures:
                print(f"GATE FAILED: {failure}", file=sys.stderr)
            return 1
        print(
            f"groundedness gate passed: {digest.claims_with_source} of {len(digest.claims)} "
            "claims have a resolvable source row"
        )
        return 0

    try:
        digest = build_digest(settings)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    if args.write_digest is not None:
        write_digest(digest, args.write_digest)
    if args.report is not None:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(render_report(digest), encoding="utf-8", newline="\n")

    if args.json:
        payload = {
            "week_start": digest.week_start.isoformat(),
            "week_end": digest.week_end.isoformat(),
            "documents_in_week": digest.documents_in_week,
            "claims": len(digest.claims),
            "claims_with_source": digest.claims_with_source,
            "sms_length": len(digest.sms),
            "freshness_hours": freshness_hours(digest),
        }
        print(json.dumps(payload, indent=2))
    else:
        print(
            f"week {digest.week_start} to {digest.week_end}: {len(digest.claims)} claims, "
            f"{digest.claims_with_source} with a source row"
        )
        print(digest.sms)
    return 0


if __name__ == "__main__":
    sys.exit(main())
