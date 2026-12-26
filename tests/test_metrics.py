"""Tests for the Day 14 Prometheus metrics and the /metrics endpoint."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from palengke.config import Settings, get_settings
from palengke.digest.weekly import WeeklyDigest, write_digest
from palengke.main import create_app
from palengke.metrics import Metric, collect_metrics, render_prometheus

WEEK_START = date(2026, 12, 14)
WEEK_END = date(2026, 12, 20)


def small_digest() -> WeeklyDigest:
    return WeeklyDigest(
        week_days=tuple(WEEK_START + timedelta(days=offset) for offset in range(7)),
        previous_days=tuple(WEEK_START - timedelta(days=offset) for offset in range(1, 8))[::-1],
        generated_at=datetime(2026, 12, 21, 0, 0, tzinfo=UTC),
        documents_in_week=7,
        claims=(),
        sms="Palengke test.",
    )


def test_collect_metrics_reads_the_digest_and_forecast_files(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path)
    write_digest(small_digest(), settings.digest_path)
    baseline = tmp_path / "forecast" / "baseline.json"
    baseline.parent.mkdir(parents=True, exist_ok=True)
    baseline.write_text(json.dumps({"shipped_wape": 0.0619}), encoding="utf-8")

    values = {metric.name: metric.value for metric in collect_metrics(settings)}

    assert values["palengke_digest_freshness_hours"] == 24.0
    assert values["palengke_digest_claims_total"] == 0.0
    assert values["palengke_digest_claims_with_source"] == 0.0
    assert values["palengke_digest_grounded"] == 1.0
    assert values["palengke_forecast_shipped_wape"] == 0.0619
    assert "palengke_data_quality_score" not in values


def test_collect_metrics_is_empty_without_files(tmp_path: Path) -> None:
    assert collect_metrics(Settings(data_dir=tmp_path)) == []


def test_render_prometheus_uses_the_text_format() -> None:
    text = render_prometheus([Metric("palengke_test_gauge", "A test gauge.", 156.7)])

    assert "# HELP palengke_test_gauge A test gauge." in text
    assert "# TYPE palengke_test_gauge gauge" in text
    assert "palengke_test_gauge 156.7" in text
    assert text.endswith("\n")
    assert render_prometheus([]) == ""


def test_metrics_endpoint_serves_the_committed_digest() -> None:
    client = TestClient(create_app(get_settings()))
    digest_file = get_settings().digest_path
    if not digest_file.is_file():
        from pytest import skip

        skip("no committed digest")

    response = client.get("/metrics")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert "palengke_digest_freshness_hours" in response.text
    assert "palengke_digest_grounded 1" in response.text
    assert "palengke_forecast_shipped_wape 0.0619" in response.text
    assert "# TYPE palengke_digest_grounded gauge" in response.text


def test_metrics_endpoint_is_empty_on_a_fresh_checkout(tmp_path: Path) -> None:
    client = TestClient(create_app(Settings(data_dir=tmp_path)))

    response = client.get("/metrics")

    assert response.status_code == 200
    assert response.text == ""
