"""Tests for the Day 12 LangGraph pipeline: resumable run and rerun."""

from __future__ import annotations

from collections import Counter
from pathlib import Path

import pytest

from palengke.config import Settings
from palengke.pipeline.graph import (
    STEP_ORDER,
    PipelineOptions,
    PipelineStepError,
    PipelineSteps,
    checkpoints_path,
    default_steps,
    load_run,
    render_state,
    run_pipeline,
    step_functions,
)


class FakeStore:
    """A tiny stand-in for the warehouse. A facts build replaces rows, it does not add."""

    def __init__(self, *, failures: dict[str, int] | None = None) -> None:
        self.calls: Counter[str] = Counter()
        self.events: list[str] = []
        self.failures: dict[str, int] = dict(failures or {})
        self.table: dict[str, int] = {}
        self.dq_runs: list[str] = []

    def step(self, name: str) -> dict[str, object]:
        self.calls[name] += 1
        self.events.append(name)
        remaining = self.failures.get(name, 0)
        if remaining > 0:
            self.failures[name] = remaining - 1
            msg = f"{name} broke on call {self.calls[name]}"
            raise RuntimeError(msg)
        if name == "build_facts":
            self.table = {f"doc-{index}": index for index in range(1, 4)}
            return {"da_documents": len(self.table), "rows": 30}
        if name == "check_quality":
            run_id = f"dq-{self.calls[name]}"
            self.dq_runs.append(run_id)
            return {"dq_run_id": run_id, "documents": 3, "rows": 30, "score": 100.0}
        if name == "run_alerts":
            return {"srp_flags": 0, "spike_events": 32, "precision": 96.88}
        if name == "run_forecast":
            return {"shipped": "model", "shipped_wape": 6.19}
        if name == "explain":
            return {"questions": 10, "answered": 10, "grounded": 100.0}
        return {"exit_code": 0}


def fake_steps(store: FakeStore) -> PipelineSteps:
    return PipelineSteps(**{name: lambda n=name: store.step(n) for name in STEP_ORDER})


def make_settings(tmp_path: Path) -> Settings:
    return Settings(data_dir=tmp_path / "data")


def test_checkpoint_path_is_under_data_dir(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    assert checkpoints_path(settings) == settings.data_dir / "checkpoints" / "pipeline.sqlite"
    assert settings.checkpoint_path == checkpoints_path(settings)


def test_every_step_has_a_default_function(tmp_path: Path) -> None:
    steps = default_steps(make_settings(tmp_path), PipelineOptions())
    assert tuple(step_functions(steps)) == STEP_ORDER


def test_run_executes_every_step_in_order(tmp_path: Path) -> None:
    store = FakeStore()
    settings = make_settings(tmp_path)
    run = run_pipeline(settings, run_id="run-1", steps=fake_steps(store))

    assert run.resumed is False
    assert run.already_complete is False
    assert run.state["completed"] is True
    assert store.events == list(STEP_ORDER)
    assert run.state["steps"]["build_facts"]["rows"] == 30
    assert checkpoints_path(settings).is_file()


def test_resume_continues_from_the_failed_step(tmp_path: Path) -> None:
    store = FakeStore(failures={"run_alerts": 1})
    settings = make_settings(tmp_path)
    steps = fake_steps(store)

    with pytest.raises(PipelineStepError) as caught:
        run_pipeline(settings, run_id="run-2", steps=steps)
    assert caught.value.step == "run_alerts"
    assert "broke on call 1" in caught.value.message

    saved = load_run(settings, "run-2")
    assert saved is not None
    assert saved.get("completed") is False
    keys = list((saved.get("steps") or {}).keys())
    assert keys == list(STEP_ORDER[: STEP_ORDER.index("run_alerts")])
    assert store.calls["ingest_da"] == 1

    resumed = run_pipeline(settings, run_id="run-2", steps=steps)
    assert resumed.resumed is True
    assert resumed.already_complete is False
    assert resumed.state["completed"] is True
    # Steps before the failure ran once. The failed step ran twice, then the rest once.
    assert store.calls["ingest_da"] == 1
    assert store.calls["build_facts"] == 1
    assert store.calls["check_quality"] == 1
    assert store.calls["run_alerts"] == 2
    assert store.calls["run_forecast"] == 1
    # Event log: steps up to the failure, then the failed step again and the rest.
    assert store.events == [
        *STEP_ORDER[:6],
        "run_alerts",
        "run_forecast",
        "explain",
    ]


def test_completed_run_is_not_executed_again(tmp_path: Path) -> None:
    store = FakeStore()
    settings = make_settings(tmp_path)
    steps = fake_steps(store)
    run_pipeline(settings, run_id="run-3", steps=steps)
    before = dict(store.calls)

    again = run_pipeline(settings, run_id="run-3", steps=steps)
    assert again.resumed is True
    assert again.already_complete is True
    assert again.state["completed"] is True
    assert dict(store.calls) == before


def test_rerun_with_a_new_run_id_repeats_every_step_without_duplicates(tmp_path: Path) -> None:
    store = FakeStore()
    settings = make_settings(tmp_path)
    steps = fake_steps(store)

    first = run_pipeline(settings, run_id="run-a", steps=steps)
    rows_after_first = dict(store.table)
    second = run_pipeline(settings, run_id="run-b", steps=steps)

    assert first.resumed is False and second.resumed is False
    assert second.state["completed"] is True
    assert all(store.calls[name] == 2 for name in STEP_ORDER)
    assert store.table == rows_after_first
    assert len(store.table) == 3
    # The two runs agree on the measured figures. Only the quality run id differs.
    for name in STEP_ORDER:
        if name == "check_quality":
            continue
        assert first.state["steps"][name] == second.state["steps"][name]


def test_skip_fetch_marks_the_fetch_steps_skipped(tmp_path: Path) -> None:
    store = FakeStore()
    settings = make_settings(tmp_path)
    options = PipelineOptions(skip_fetch=True)
    run = run_pipeline(settings, run_id="run-4", steps=fake_steps(store), options=options)

    assert run.state["completed"] is True
    for name in ("ingest_da", "ingest_dti", "ingest_psa"):
        assert run.state["steps"][name]["status"] == "skipped"
        assert store.calls[name] == 0
    assert store.events == list(STEP_ORDER[3:])


def test_unknown_run_has_no_state(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    assert load_run(settings, "missing") is None
    assert (
        render_state("run-x", {"run_id": "run-x", "steps": {}, "completed": False}).splitlines()[0]
        == "run run-x: incomplete"
    )


def test_render_state_lists_pending_and_done_steps(tmp_path: Path) -> None:
    store = FakeStore(failures={"run_forecast": 1})
    settings = make_settings(tmp_path)
    with pytest.raises(PipelineStepError):
        run_pipeline(settings, run_id="run-5", steps=fake_steps(store))
    saved = load_run(settings, "run-5")
    assert saved is not None
    text = render_state("run-5", saved)
    assert "run run-5: incomplete" in text
    assert "run_forecast" in text
    assert "pending" in text
    assert "score=100.0" in text
