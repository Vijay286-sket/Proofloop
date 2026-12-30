"""Store a recording as a test run, then judge it like any other."""

import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import status
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.agents.events import EventCollector
from app.agents.redaction import sanitize_error_message, sanitize_trace_payload
from app.core.config import Settings
from app.core.exceptions import AppError
from app.database.project_scope import current_project_id
from app.ingest import parsers
from app.intelligence.llm import build_provider
from app.models.agent import AgentVersion
from app.models.execution import ExecutionEvent, TestRun
from app.models.intelligence import OtlpSpan
from app.models.scenario import ScenarioVersion
from app.services import aggregation_service, evaluation_service, impact_service

RECORDED = "recorded_trace"
MAX_PENDING_SPANS = 2000


def _unreadable(message: str) -> AppError:
    return AppError(
        code="TRACE_UNREADABLE",
        message=message,
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
    )


def _not_found(what: str) -> AppError:
    return AppError(
        code="NOT_FOUND",
        message=f"{what} was not found.",
        status_code=status.HTTP_404_NOT_FOUND,
    )


def _versions(
    db: Session, agent_version_id: uuid.UUID, scenario_version_id: uuid.UUID
) -> tuple[AgentVersion, ScenarioVersion]:
    agent_version = db.scalar(select(AgentVersion).where(AgentVersion.id == agent_version_id))
    scenario_version = db.scalar(
        select(ScenarioVersion).where(ScenarioVersion.id == scenario_version_id)
    )
    if agent_version is None:
        raise _not_found("The agent version")
    if scenario_version is None:
        raise _not_found("The test version")
    if agent_version.adapter_type != "trace":
        raise AppError(
            code="AGENT_IS_NOT_RECORDED",
            message="Recordings belong to agent versions of the 'trace' connection type.",
            status_code=status.HTTP_409_CONFLICT,
        )
    return agent_version, scenario_version


def import_trace(
    db: Session,
    *,
    agent_version_id: uuid.UUID,
    scenario_version_id: uuid.UUID,
    trace_format: str,
    content: str,
    triggered_by: uuid.UUID,
    settings: Settings,
) -> tuple[TestRun, int, int, uuid.UUID]:
    """Return the run, the number of steps and skipped spans, and the evaluation id."""
    try:
        recording = parsers.parse(trace_format, content)
    except parsers.UnreadableTraceError as exc:
        raise _unreadable(str(exc)) from exc
    return store(
        db,
        recording=recording,
        agent_version_id=agent_version_id,
        scenario_version_id=scenario_version_id,
        trace_format=trace_format,
        triggered_by=triggered_by,
        settings=settings,
    )


def _events(
    recording: parsers.Recording, *, trace_format: str, max_bytes: int
) -> list[dict[str, Any]]:
    collector = EventCollector(source_framework=trace_format, max_payload_bytes=max_bytes)
    times: list[datetime | None] = []

    def record(kind: str, payload: dict[str, Any], step: parsers.Step | None = None) -> None:
        collector.record(kind, payload, actor=step.actor if step else None)
        times.append(step.at if step else None)

    def fit(name: str, value: Any) -> Any:
        bounded = sanitize_trace_payload({name: value}, max_bytes=max_bytes // 3)
        return bounded.get(name, bounded)

    record("agent_started", {"recorded": True, "trace_format": trace_format})
    for number, step in enumerate(recording.steps, start=1):
        if step.kind == "model_response":
            record("model_response", {"text": fit("text", step.text)}, step)
            continue
        about = {"tool_name": step.tool, "call_id": f"recorded-{number}"}
        record("tool_selected", {**about, "arguments": fit("arguments", step.arguments)}, step)
        if step.error is None:
            record("tool_result", {**about, "result": fit("result", step.result)}, step)
        else:
            failure = {
                "code": "TOOL_EXECUTION_ERROR",
                "message": sanitize_error_message(step.error),
            }
            record("execution_error", {**about, **failure}, step)
    if recording.output is not None:
        record("agent_output", {"output_payload": recording.output})
    if recording.error is None:
        record("agent_completed", {"status": "completed"})
    else:
        message = sanitize_error_message(recording.error)
        record("execution_error", {"code": "AGENT_EXECUTION_ERROR", "message": message})
    events, _ = collector.finalize()
    stored = []
    for event, at in zip(events, times, strict=True):
        row = event.model_dump()
        row["observed_at"] = at or row["observed_at"]
        stored.append(row)
    return stored


def store(
    db: Session,
    *,
    recording: parsers.Recording,
    agent_version_id: uuid.UUID,
    scenario_version_id: uuid.UUID,
    trace_format: str,
    triggered_by: uuid.UUID,
    settings: Settings,
) -> tuple[TestRun, int, int, uuid.UUID]:
    agent_version, scenario_version = _versions(db, agent_version_id, scenario_version_id)
    events = _events(
        recording, trace_format=trace_format, max_bytes=settings.max_trace_payload_bytes
    )
    output = recording.output
    if output is not None:
        output = sanitize_trace_payload(output, max_bytes=settings.max_trace_payload_bytes)
    now = datetime.now(UTC)
    run = TestRun(
        agent_version_id=agent_version.id,
        scenario_version_id=scenario_version.id,
        triggered_by=triggered_by,
        status="failed" if recording.error else "completed",
        output_payload=output,
        error_summary=(
            {"code": "AGENT_EXECUTION_ERROR", "message": sanitize_error_message(recording.error)}
            if recording.error
            else None
        ),
        execution_metadata={
            "agent_version_id": str(agent_version.id),
            "agent_version_label": agent_version.version_label,
            "scenario_version_id": str(scenario_version.id),
            "scenario_version_number": scenario_version.version_number,
            "adapter_type": agent_version.adapter_type,
            "evidence_source": RECORDED,
            "trace_format": trace_format,
            "spans_skipped": recording.skipped,
        },
        started_at=now,
        completed_at=now,
    )
    db.add(run)
    db.flush()
    for event in events:
        db.add(ExecutionEvent(test_run_id=run.id, **event))
    db.commit()
    evaluation_id = judge(db, run, actor_id=triggered_by, settings=settings)
    return (
        run,
        sum(s.kind == "tool_call" for s in recording.steps),
        recording.skipped,
        evaluation_id,
    )


def judge(db: Session, run: TestRun, *, actor_id: uuid.UUID, settings: Settings) -> uuid.UUID:
    """Evaluate a run and work out its impacts, so that it can be assessed."""
    evaluation_id = evaluation_service.create_evaluation(
        db, test_run_id=run.id, llm_provider=build_provider(settings)
    ).id
    impact_service.calculate_impacts_for_evaluation(db, evaluation_id=evaluation_id)
    aggregation_service.build_evaluation_summary(db, evaluation_id=evaluation_id, actor_id=actor_id)
    return evaluation_id


def receive_spans(
    db: Session,
    *,
    spans: list[dict[str, Any]],
    agent_version_id: uuid.UUID,
    scenario_version_id: uuid.UUID,
    triggered_by: uuid.UUID,
    settings: Settings,
) -> list[uuid.UUID]:
    """Keep spans until their trace's root arrives, then store that trace as one run."""
    _versions(db, agent_version_id, scenario_version_id)
    project_id = current_project_id(db)
    finished: list[str] = []
    seen: set[tuple[str, str]] = set()
    for span in spans:
        trace_id, span_id = span["trace_id"][:64], span["span_id"][:32]
        if not trace_id or not span_id:
            raise _unreadable("Every span needs a trace id and a span id.")
        if not span["parent_id"]:
            finished.append(trace_id)
        known = select(OtlpSpan.id).where(
            OtlpSpan.trace_id == trace_id, OtlpSpan.span_id == span_id
        )
        # An exporter may send the same span again after a lost answer.
        if (trace_id, span_id) in seen or db.scalar(known) is not None:
            continue
        seen.add((trace_id, span_id))
        db.add(OtlpSpan(project_id=project_id, trace_id=trace_id, span_id=span_id, span=span))
    db.flush()
    waiting = len(list(db.scalars(select(OtlpSpan.id).limit(MAX_PENDING_SPANS + 1))))
    if waiting > MAX_PENDING_SPANS:
        db.rollback()
        raise _unreadable("Too many spans are waiting for a root span.")
    db.commit()

    runs = []
    for trace_id in dict.fromkeys(finished):
        held = [
            row.span for row in db.scalars(select(OtlpSpan).where(OtlpSpan.trace_id == trace_id))
        ]
        if not held:
            continue
        db.execute(
            delete(OtlpSpan).where(OtlpSpan.trace_id == trace_id, OtlpSpan.project_id == project_id)
        )
        try:
            recording = parsers.from_spans(held)
        except parsers.UnreadableTraceError as exc:
            db.rollback()
            raise _unreadable(str(exc)) from exc
        run, *_ = store(
            db,
            recording=recording,
            agent_version_id=agent_version_id,
            scenario_version_id=scenario_version_id,
            trace_format="otlp",
            triggered_by=triggered_by,
            settings=settings,
        )
        runs.append(run.id)
    return runs
