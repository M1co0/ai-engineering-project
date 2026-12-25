"""LangGraph pipeline with a resumable run.

The graph is one straight line of steps:

    ingest_da -> ingest_dti -> ingest_psa -> build_facts -> check_quality
              -> run_alerts -> run_forecast -> explain

Every step calls the same code as its own command line tool. Each finished step
is saved to a SQLite checkpoint file (ADR-004). When a step raises, the run stops
at that step and the checkpoint keeps the steps before it. Running the same
``--run-id`` again resumes at the failed step and does not repeat the steps that
already finished. A new run id runs every step again; the underlying commands
are idempotent, so a rerun does not duplicate rows.

    python -m palengke.pipeline run [--run-id ID] [--skip-fetch]
    python -m palengke.pipeline status --run-id ID
"""

from __future__ import annotations

import argparse
import json
import logging
import sqlite3
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TypedDict, cast

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph

from palengke.config import Settings, get_settings
from palengke.evaluate import alerts, forecast, quality
from palengke.explain import rag
from palengke.ingest import da_prices, dti_srp, psa_openstat
from palengke.warehouse.facts import build_price_facts

LOGGER = logging.getLogger("palengke.pipeline")

StepResult = dict[str, object]

STEP_ORDER: tuple[str, ...] = (
    "ingest_da",
    "ingest_dti",
    "ingest_psa",
    "build_facts",
    "check_quality",
    "run_alerts",
    "run_forecast",
    "explain",
)
"""The steps of the graph, in order."""

FETCH_STEPS: frozenset[str] = frozenset({"ingest_da", "ingest_dti", "ingest_psa"})
"""Steps that reach the network. ``--skip-fetch`` marks them as skipped."""


class PipelineState(TypedDict, total=False):
    """State carried between steps and saved in the checkpoint."""

    run_id: str
    steps: dict[str, StepResult]
    completed: bool


@dataclass(frozen=True, slots=True)
class PipelineOptions:
    """Flags that change what a run does."""

    skip_fetch: bool = False
    da_limit: int = 7
    psa_since: int = 2015


@dataclass(frozen=True, slots=True)
class PipelineSteps:
    """The callables behind the graph nodes. Tests pass their own fakes."""

    ingest_da: Callable[[], StepResult]
    ingest_dti: Callable[[], StepResult]
    ingest_psa: Callable[[], StepResult]
    build_facts: Callable[[], StepResult]
    check_quality: Callable[[], StepResult]
    run_alerts: Callable[[], StepResult]
    run_forecast: Callable[[], StepResult]
    explain: Callable[[], StepResult]


class PipelineStepError(RuntimeError):
    """A step raised; the message names the step so the run can be resumed."""

    def __init__(self, step: str, message: str) -> None:
        super().__init__(f"{step}: {message}")
        self.step = step
        self.message = message


def step_functions(steps: PipelineSteps) -> dict[str, Callable[[], StepResult]]:
    """Map each step name to its callable, in graph order."""
    return {
        "ingest_da": steps.ingest_da,
        "ingest_dti": steps.ingest_dti,
        "ingest_psa": steps.ingest_psa,
        "build_facts": steps.build_facts,
        "check_quality": steps.check_quality,
        "run_alerts": steps.run_alerts,
        "run_forecast": steps.run_forecast,
        "explain": steps.explain,
    }


def checkpoints_path(settings: Settings) -> Path:
    """SQLite file that holds the LangGraph checkpoints."""
    return settings.data_dir / "checkpoints" / "pipeline.sqlite"


def new_run_id(moment: datetime | None = None) -> str:
    """Build a run id from the UTC time, for example ``20261224T101500Z``."""
    return (moment or datetime.now(UTC)).strftime("%Y%m%dT%H%M%SZ")


# --------------------------------------------------------------------------- #
# Default steps: thin wrappers around the existing commands
# --------------------------------------------------------------------------- #
def _run_cli(step: str, entry: Callable[[list[str]], int], argv: list[str]) -> StepResult:
    code = entry(argv)
    if code != 0:
        msg = f"{step} exited with code {code}"
        raise RuntimeError(msg)
    return {"exit_code": code}


def default_steps(settings: Settings, options: PipelineOptions) -> PipelineSteps:
    """Build the real steps from the existing fetch, warehouse and evaluation code."""

    def ingest_da() -> StepResult:
        return _run_cli("ingest_da", da_prices.main, ["--limit", str(options.da_limit)])

    def ingest_dti() -> StepResult:
        return _run_cli("ingest_dti", dti_srp.main, [])

    def ingest_psa() -> StepResult:
        return _run_cli("ingest_psa", psa_openstat.main, ["--since", str(options.psa_since)])

    def build_facts() -> StepResult:
        return build_price_facts(settings).to_dict()

    def check_quality() -> StepResult:
        report = quality.run_quality(settings)
        quality.save_run(settings, report)
        return {
            "dq_run_id": report.run_id,
            "documents": len(report.documents),
            "rows": report.rows,
            "score": round(report.score, 2),
        }

    def run_alerts() -> StepResult:
        report = alerts.run_alerts(settings)
        precision = report.precision
        return {
            "srp_flags": len(report.srp_flags),
            "spike_events": len(report.spikes),
            "checked": report.checked,
            "confirmed": report.confirmed,
            "precision": round(precision * 100, 2) if precision is not None else None,
        }

    def run_forecast() -> StepResult:
        series = forecast.load_monthly_series(settings)
        result = forecast.run_backtest(series)
        return {
            "shipped": result.shipped,
            "shipped_wape": round(result.shipped_wape * 100, 2),
            "baseline_wape": round(result.baseline_wape * 100, 2),
            "origins": result.origins,
            "forecasts": result.forecast_count,
        }

    def explain() -> StepResult:
        _, results = rag.answer_samples(settings)
        summary = rag.sample_summary(results)
        return {
            "questions": summary["questions"],
            "answered": summary["answered"],
            "grounded": summary["grounded"],
        }

    return PipelineSteps(
        ingest_da=ingest_da,
        ingest_dti=ingest_dti,
        ingest_psa=ingest_psa,
        build_facts=build_facts,
        check_quality=check_quality,
        run_alerts=run_alerts,
        run_forecast=run_forecast,
        explain=explain,
    )


# --------------------------------------------------------------------------- #
# Graph
# --------------------------------------------------------------------------- #
def _node(
    name: str,
    func: Callable[[], StepResult],
    options: PipelineOptions,
) -> Any:
    def run(state: PipelineState) -> PipelineState:
        steps = dict(state.get("steps") or {})
        if options.skip_fetch and name in FETCH_STEPS:
            steps[name] = {"status": "skipped", "detail": "fetch skipped"}
            return {"steps": steps}
        try:
            result = func()
        except Exception as exc:  # noqa: BLE001 - keep the step name for resume
            raise PipelineStepError(name, str(exc)) from exc
        steps[name] = {**result, "status": "done"}
        update: PipelineState = {"steps": steps}
        if name == STEP_ORDER[-1]:
            update["completed"] = True
        return update

    return run


def build_graph(
    steps: PipelineSteps,
    options: PipelineOptions | None = None,
    *,
    checkpointer: Any = None,
) -> Any:
    """Build and compile the pipeline graph. The checkpointer makes it resumable."""
    active = options or PipelineOptions()
    builder = StateGraph(PipelineState)
    for name, func in step_functions(steps).items():
        builder.add_node(name, _node(name, func, active))
    builder.add_edge(START, STEP_ORDER[0])
    for current, following in zip(STEP_ORDER[:-1], STEP_ORDER[1:], strict=True):
        builder.add_edge(current, following)
    builder.add_edge(STEP_ORDER[-1], END)
    return builder.compile(checkpointer=checkpointer)


def _open_saver(path: Path) -> tuple[sqlite3.Connection, SqliteSaver]:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), check_same_thread=False)
    return conn, SqliteSaver(conn)


# --------------------------------------------------------------------------- #
# Run, resume and status
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class PipelineRun:
    """The result of one ``run`` call."""

    run_id: str
    resumed: bool
    already_complete: bool
    state: dict[str, Any]


def run_pipeline(
    settings: Settings | None = None,
    *,
    run_id: str | None = None,
    steps: PipelineSteps | None = None,
    options: PipelineOptions | None = None,
) -> PipelineRun:
    """Run the graph. A known ``run_id`` resumes from its checkpoint."""
    active = settings or get_settings()
    chosen = options or PipelineOptions()
    identifier = run_id or new_run_id()
    step_set = steps or default_steps(active, chosen)
    conn, saver = _open_saver(checkpoints_path(active))
    try:
        app = build_graph(step_set, chosen, checkpointer=saver)
        config: Any = {"configurable": {"thread_id": identifier}}
        existing = saver.get_tuple(config)
        if existing is None:
            initial: PipelineState = {
                "run_id": identifier,
                "steps": {},
                "completed": False,
            }
            state = app.invoke(initial, config, durability="sync")
            return PipelineRun(
                run_id=identifier,
                resumed=False,
                already_complete=False,
                state=cast(dict[str, Any], state),
            )
        saved = cast(dict[str, Any], existing.checkpoint["channel_values"])
        if saved.get("completed"):
            return PipelineRun(
                run_id=identifier,
                resumed=True,
                already_complete=True,
                state=saved,
            )
        state = app.invoke(None, config, durability="sync")
        return PipelineRun(
            run_id=identifier,
            resumed=True,
            already_complete=False,
            state=cast(dict[str, Any], state),
        )
    finally:
        conn.close()


def load_run(settings: Settings, run_id: str) -> dict[str, Any] | None:
    """Read the newest checkpoint of a run, or None when the run does not exist."""
    path = checkpoints_path(settings)
    if not path.is_file():
        return None
    conn, saver = _open_saver(path)
    try:
        existing = saver.get_tuple({"configurable": {"thread_id": run_id}})
    finally:
        conn.close()
    if existing is None:
        return None
    return cast(dict[str, Any], existing.checkpoint["channel_values"])


def status(settings: Settings | None = None, run_id: str | None = None) -> dict[str, Any] | None:
    """Look up one run's saved state."""
    if run_id is None:
        return None
    return load_run(settings or get_settings(), run_id)


def render_state(run_id: str, state: Mapping[str, Any]) -> str:
    """Short text view of a run: one line per step."""
    done = bool(state.get("completed"))
    lines = [f"run {run_id}: {'complete' if done else 'incomplete'}"]
    steps = state.get("steps") or {}
    for name in STEP_ORDER:
        record = steps.get(name)
        if record is None:
            lines.append(f"  {name:<14} pending")
            continue
        status_text = str(record.get("status", "done"))
        detail = ", ".join(
            f"{key}={value}" for key, value in record.items() if key not in {"status", "dq_run_id"}
        )
        lines.append(f"  {name:<14} {status_text:<8} {detail}".rstrip())
    return "\n".join(lines)


def _run_output(run: PipelineRun) -> dict[str, object]:
    return {
        "run_id": run.run_id,
        "resumed": run.resumed,
        "already_complete": run.already_complete,
        "completed": bool(run.state.get("completed")),
        "steps": run.state.get("steps") or {},
    }


def main(argv: Sequence[str] | None = None) -> int:
    """Command line entry point."""
    parser = argparse.ArgumentParser(
        prog="python -m palengke.pipeline",
        description="Run the palengke pipeline, or resume a stopped run.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    run_parser = sub.add_parser("run", help="Run every step, or resume a run id.")
    run_parser.add_argument(
        "--run-id",
        default=None,
        help="Run id to start or resume. Default: a new UTC timestamp.",
    )
    run_parser.add_argument(
        "--skip-fetch",
        action="store_true",
        help="Skip the three fetch steps and use the local cache.",
    )
    run_parser.add_argument(
        "--da-limit",
        type=int,
        default=7,
        help="How many newest DA PDFs to fetch (default: 7).",
    )
    run_parser.add_argument(
        "--psa-since",
        type=int,
        default=2015,
        help="First PSA year to fetch (default: 2015).",
    )
    run_parser.add_argument("--json", action="store_true", help="Print the result as JSON.")

    status_parser = sub.add_parser("status", help="Show the saved state of one run.")
    status_parser.add_argument("--run-id", required=True, help="Run id to look up.")
    status_parser.add_argument("--json", action="store_true", help="Print the state as JSON.")

    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    settings = get_settings()

    if args.command == "status":
        saved = load_run(settings, args.run_id)
        if saved is None:
            print(f"no checkpoint for run {args.run_id}")
            return 1
        if args.json:
            print(json.dumps(dict(saved), indent=2, default=str))
        else:
            print(render_state(args.run_id, saved))
        return 0

    run_id = args.run_id or new_run_id()
    options = PipelineOptions(
        skip_fetch=args.skip_fetch,
        da_limit=args.da_limit,
        psa_since=args.psa_since,
    )
    try:
        run = run_pipeline(settings, run_id=run_id, options=options)
    except PipelineStepError as exc:
        print(f"pipeline stopped at step {exc.step}: {exc.message}", file=sys.stderr)
        print(
            f"fix the cause, then resume with: palengke.pipeline run --run-id {run_id}",
            file=sys.stderr,
        )
        return 1
    if args.json:
        print(json.dumps(_run_output(run), indent=2, default=str))
    else:
        if run.already_complete:
            print("this run is already complete; nothing to do")
        elif run.resumed:
            print("resumed from the last checkpoint")
        print(render_state(run.run_id, run.state))
    return 0


if __name__ == "__main__":
    sys.exit(main())
