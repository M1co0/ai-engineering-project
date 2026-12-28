"""Tests for the Day 14 weekly digest: movers, SMS, groundedness gate and committed file."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from palengke.config import Settings, get_settings
from palengke.digest.weekly import (
    CLAIM_PRICE_DOWN,
    CLAIM_PRICE_UP,
    CLAIM_SPIKE,
    SMS_LIMIT,
    Claim,
    Evidence,
    WeeklyDigest,
    build_digest,
    build_sms,
    digest_path,
    english_text,
    find_movers,
    freshness_hours,
    grounding_failures,
    load_digest,
    render_report,
    tagalog_text,
    week_windows,
    write_digest,
)
from palengke.evaluate.quality import DaFact

REPORT_PATH = Path(__file__).parent.parent / "reports" / "digest.md"
WEEK_START = date(2026, 12, 14)
WEEK_END = date(2026, 12, 20)


def fact(day: date, commodity_id: str, price: str, commodity: str = "Tomato") -> DaFact:
    """One DA daily price row."""
    return DaFact(
        doc_id=day.isoformat(),
        doc_date=day,
        category="VEGETABLES",
        commodity=commodity,
        specification="",
        commodity_id=commodity_id,
        origin="local",
        brand="",
        price_php=Decimal(price),
        unit="kg",
        source_page=9,
    )


def two_weeks() -> tuple[list[DaFact], list[date], list[date]]:
    """Seven previous days and seven current days for two commodities."""
    days = [date(2026, 12, 7) + timedelta(days=offset) for offset in range(14)]
    previous, current = days[:7], days[7:]
    rows: list[DaFact] = []
    for day in previous:
        rows.append(fact(day, "kamatis", "100.00", "Tomato"))
        rows.append(fact(day, "sibuyas", "100.00", "Onion"))
    for day in current:
        rows.append(fact(day, "kamatis", "110.00", "Tomato"))
        rows.append(fact(day, "sibuyas", "90.00", "Onion"))
    return rows, current, previous


# --------------------------------------------------------------------------- #
# Window, movers and SMS
# --------------------------------------------------------------------------- #
def test_week_windows_takes_the_last_seven_editions_and_the_seven_before() -> None:
    days = [date(2026, 11, 1) + timedelta(days=offset) for offset in range(20)]

    current, previous = week_windows(days)

    assert len(current) == 7
    assert len(previous) == 7
    assert current[-1] == days[-1]
    assert previous[-1] == current[0] - timedelta(days=1)


def test_week_windows_needs_two_weeks_of_editions() -> None:
    days = [date(2026, 12, 1) + timedelta(days=offset) for offset in range(10)]
    with pytest.raises(ValueError, match="at least 14"):
        week_windows(days)


def test_find_movers_picks_the_largest_rise_and_fall() -> None:
    rows, current, previous = two_weeks()

    rises, falls = find_movers(rows, current, previous)

    assert [mover.commodity_id for mover in rises] == ["kamatis"]
    assert rises[0].change_pct == Decimal("10.00")
    assert rises[0].week_avg == Decimal("110.00")
    assert rises[0].prev_avg == Decimal("100.00")
    assert len(rises[0].evidence) == 14
    assert [mover.commodity_id for mover in falls] == ["sibuyas"]
    assert falls[0].change_pct == Decimal("-10.00")


def test_find_movers_needs_three_priced_days_in_both_weeks() -> None:
    rows, current, previous = two_weeks()
    short_week = set(current[:5])
    trimmed = [row for row in rows if row.doc_date not in short_week]

    rises, falls = find_movers(trimmed, current, previous)

    assert rises == []
    assert falls == []


def test_build_sms_stays_within_160_characters_with_long_names() -> None:
    rows, current, previous = two_weeks()
    long_rows = [
        fact(
            row.doc_date,
            row.commodity_id,
            str(row.price_php),
            "Honeycomb Tripe (Reticulum)/Tuwalya, Imported",
        )
        for row in rows
    ]
    rises, falls = find_movers(long_rows, current, previous)

    sms = build_sms(current, rises, falls, 3)

    assert len(sms) <= SMS_LIMIT
    assert sms.startswith("Palengke Dec 14-20: ")
    assert "1 spike" not in sms or "3 spike alerts" in sms


def test_freshness_hours_counts_from_the_latest_edition_to_the_update() -> None:
    days = [WEEK_START + timedelta(days=offset) for offset in range(7)]
    digest = WeeklyDigest(
        week_days=tuple(days),
        previous_days=tuple(WEEK_START - timedelta(days=offset) for offset in range(1, 8))[::-1],
        generated_at=datetime(2026, 12, 26, 12, 0, tzinfo=UTC),
        documents_in_week=7,
        claims=(),
        sms="short",
    )

    assert freshness_hours(digest) == 156.0


# --------------------------------------------------------------------------- #
# Groundedness gate on made-up claims
# --------------------------------------------------------------------------- #
def _committed() -> WeeklyDigest:
    return load_digest(digest_path(get_settings()))


def test_committed_digest_is_fully_grounded() -> None:
    # The daily workflow rewrites the committed digest, so this checks its
    # shape and grounding, not a fixed week or claim count.
    digest = _committed()

    assert len(digest.week_days) == 7
    assert len(digest.previous_days) == 7
    assert digest.documents_in_week == 7
    assert digest.week_start == digest.week_days[0]
    assert digest.week_end == digest.week_days[-1]
    assert digest.previous_days[-1] < digest.week_days[0]
    assert len(digest.claims) >= 1
    assert digest.claims_with_source == len(digest.claims)
    assert digest.grounded_share == 1.0
    assert grounding_failures(digest) == []
    assert len(digest.sms) <= SMS_LIMIT
    assert [claim.claim_id for claim in digest.claims] == [
        f"c{number:02d}" for number in range(1, len(digest.claims) + 1)
    ]
    assert {claim.kind for claim in digest.claims} <= {
        CLAIM_PRICE_UP,
        CLAIM_PRICE_DOWN,
        CLAIM_SPIKE,
    }
    assert {claim.kind for claim in digest.claims} & {CLAIM_PRICE_UP, CLAIM_PRICE_DOWN}


def test_a_claim_without_a_source_row_fails_the_gate() -> None:
    digest = _committed()
    orphan = Claim(
        claim_id="c99",
        kind=CLAIM_PRICE_UP,
        commodity_id="kamatis",
        text_en="Tomato rose 10.0%.",
        text_tl="Umakyat ang presyo ng kamatis.",
        value={"week_avg": "110.00", "prev_avg": "100.00", "change_pct": "10.00", "unit": "kg"},
        evidence=(),
    )
    broken = WeeklyDigest(
        week_days=digest.week_days,
        previous_days=digest.previous_days,
        generated_at=digest.generated_at,
        documents_in_week=digest.documents_in_week,
        claims=(*digest.claims, orphan),
        sms=digest.sms,
    )

    failures = grounding_failures(broken)

    assert failures == ["c99: no source row"]
    assert broken.claims_with_source == len(digest.claims)
    assert broken.grounded is False


def test_a_tampered_price_claim_fails_the_recompute() -> None:
    digest = _committed()
    first = digest.claims[0]
    tampered = Claim(
        claim_id=first.claim_id,
        kind=first.kind,
        commodity_id=first.commodity_id,
        text_en=first.text_en,
        text_tl=first.text_tl,
        value={**first.value, "week_avg": "999.00"},
        evidence=first.evidence,
    )
    broken = WeeklyDigest(
        week_days=digest.week_days,
        previous_days=digest.previous_days,
        generated_at=digest.generated_at,
        documents_in_week=digest.documents_in_week,
        claims=(tampered, *digest.claims[1:]),
        sms=digest.sms,
    )

    failures = grounding_failures(broken)

    assert len(failures) == 1
    assert "the rows give" in failures[0]


def test_a_tampered_spike_claim_fails_the_gate() -> None:
    # A week can have only price claims, so build the spike claim here instead
    # of taking one from the committed digest.
    row = Evidence(
        doc_id=WEEK_END.isoformat(),
        doc_date=WEEK_END,
        source_page=9,
        commodity="Tomato",
        specification="",
        unit="kg",
        price_php=Decimal("78.12"),
    )
    value = {
        "doc_id": WEEK_END.isoformat(),
        "commodity": "Tomato",
        "unit": "kg",
        "first_price": "78.12",
    }

    def with_first_price(first_price: str) -> WeeklyDigest:
        claim = Claim(
            claim_id="c01",
            kind=CLAIM_SPIKE,
            commodity_id="kamatis",
            text_en="DA flagged Tomato (kg) at P78.12.",
            text_tl="May mataas na presyo ang DA para sa Tomato (kg).",
            value={**value, "first_price": first_price},
            evidence=(row,),
        )
        return WeeklyDigest(
            week_days=(WEEK_START, WEEK_END),
            previous_days=(WEEK_START - timedelta(days=7),),
            generated_at=datetime(2026, 12, 26, tzinfo=UTC),
            documents_in_week=2,
            claims=(claim,),
            sms="short",
        )

    assert grounding_failures(with_first_price("78.12")) == []
    failures = grounding_failures(with_first_price("1.00"))

    assert failures == ["c01: no source row repeats the flagged price"]


def test_evidence_rejects_a_missing_page() -> None:
    row = Evidence(
        doc_id="2026-12-20",
        doc_date=WEEK_END,
        source_page=0,
        commodity="Tomato",
        specification="",
        unit="kg",
        price_php=Decimal("78.12"),
    )
    claim = Claim(
        claim_id="c01",
        kind="spike",
        commodity_id="kamatis",
        text_en="text",
        text_tl="text",
        value={"doc_id": "2026-12-20", "commodity": "Tomato", "first_price": "78.12"},
        evidence=(row,),
    )
    digest = WeeklyDigest(
        week_days=(WEEK_START, WEEK_END),
        previous_days=(WEEK_START - timedelta(days=7),),
        generated_at=datetime(2026, 12, 26, tzinfo=UTC),
        documents_in_week=2,
        claims=(claim,),
        sms="short",
    )

    assert grounding_failures(digest) == ["c01: 1 source row(s) are not resolvable"]


# --------------------------------------------------------------------------- #
# Texts, JSON and the committed files
# --------------------------------------------------------------------------- #
def test_every_claim_id_appears_in_both_texts() -> None:
    digest = _committed()
    english = english_text(digest)
    tagalog = tagalog_text(digest)

    for claim in digest.claims:
        assert f"[{claim.claim_id}]" in english
        assert f"[{claim.claim_id}]" in tagalog
    assert "Not an official service" in english
    assert "Hindi ito opisyal na serbisyo" in tagalog


def test_digest_json_round_trip(tmp_path: Path) -> None:
    digest = _committed()
    path = tmp_path / "digest.json"

    write_digest(digest, path)
    loaded = load_digest(path)

    assert loaded.to_dict() == digest.to_dict()
    assert loaded.claims[0].evidence[0] == digest.claims[0].evidence[0]


def test_committed_report_matches_the_committed_digest() -> None:
    digest = _committed()
    rendered = render_report(digest, include_generated=False)
    committed = REPORT_PATH.read_text(encoding="utf-8")

    def without_volatile(text: str) -> list[str]:
        return [
            line.rstrip()
            for line in text.splitlines()
            if not line.startswith("Generated:") and line.strip()
        ]

    assert without_volatile(committed) == without_volatile(rendered)
    assert "| Groundedness gate | pass |" in committed
    assert "| Claims without a source row | 0 |" in committed


def test_committed_digest_matches_a_fresh_build_from_the_warehouse() -> None:
    settings = get_settings()
    committed = load_digest(digest_path(settings))
    try:
        rebuilt = build_digest(settings, generated_at=committed.generated_at)
    except ValueError:
        pytest.skip("warehouse has no DA facts; run python -m palengke.warehouse.facts")
    assert rebuilt.to_dict() == committed.to_dict()


def test_load_digest_requires_a_file(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="no digest file"):
        load_digest(tmp_path / "missing.json")


def test_build_digest_requires_facts(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="run python -m"):
        build_digest(Settings(data_dir=tmp_path))
