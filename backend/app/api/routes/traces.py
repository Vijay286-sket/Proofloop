"""Bring in recordings: by upload, or from an OpenTelemetry exporter."""

import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header, Request, Response, status
from google.protobuf.json_format import MessageToDict
from google.protobuf.message import DecodeError
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest,
    ExportTraceServiceResponse,
)
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.api.dependencies.auth import require_api_key, require_roles
from app.core.exceptions import AppError
from app.database.session import get_db
from app.ingest import parsers
from app.models.project import ApiKey
from app.models.user import User
from app.services import ingest_service

router = APIRouter(tags=["traces"])

MAX_BYTES = 2_000_000
_PROTOBUF = "application/x-protobuf"

DbSession = Annotated[Session, Depends(get_db)]
Writer = Annotated[User, Depends(require_roles("admin", "engineer"))]
Key = Annotated[ApiKey, Depends(require_api_key)]


class TraceImportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agent_version_id: uuid.UUID
    scenario_version_id: uuid.UUID
    format: Literal["proofloop", "jsonl", "otlp", "openinference"]
    content: str = Field(min_length=1, max_length=MAX_BYTES)


class TraceImportResponse(BaseModel):
    run_id: uuid.UUID
    steps_imported: int
    spans_skipped: int
    evaluation_id: uuid.UUID | None


def _import(
    payload: TraceImportRequest, request: Request, db: Session, user_id: uuid.UUID
) -> TraceImportResponse:
    run, steps, skipped, evaluation_id = ingest_service.import_trace(
        db,
        agent_version_id=payload.agent_version_id,
        scenario_version_id=payload.scenario_version_id,
        trace_format=payload.format,
        content=payload.content,
        triggered_by=user_id,
        settings=request.app.state.settings,
    )
    return TraceImportResponse(
        run_id=run.id, steps_imported=steps, spans_skipped=skipped, evaluation_id=evaluation_id
    )


@router.post(
    "/traces",
    response_model=TraceImportResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Upload a recording",
)
def upload_trace(
    payload: TraceImportRequest, request: Request, db: DbSession, user: Writer
) -> TraceImportResponse:
    """Store and judge a recording uploaded by a person."""
    return _import(payload, request, db, user.id)


@router.post(
    "/ingest/traces",
    response_model=TraceImportResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Send a recording with an API key",
)
def send_trace(
    payload: TraceImportRequest, request: Request, db: DbSession, key: Key
) -> TraceImportResponse:
    """Store and judge a recording sent by a company's own system."""
    return _import(payload, request, db, key.created_by)


async def _raw_body(request: Request) -> bytes:
    body = await request.body()
    if len(body) > MAX_BYTES:
        raise AppError(
            code="TRACE_TOO_LARGE",
            message="The export is too large. Lower the exporter's batch size.",
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
        )
    return body


@router.post("/ingest/otlp/v1/traces", summary="Receive an OTLP/HTTP trace export")
def receive_otlp(
    request: Request,
    body: Annotated[bytes, Depends(_raw_body)],
    db: DbSession,
    key: Key,
    x_proofloop_agent_version: Annotated[uuid.UUID, Header()],
    x_proofloop_scenario_version: Annotated[uuid.UUID, Header()],
) -> Response:
    """Accept protobuf or JSON, as OpenTelemetry exporters send it."""
    protobuf = request.headers.get("content-type", "").startswith(_PROTOBUF)
    try:
        data: Any
        if protobuf:
            data = MessageToDict(ExportTraceServiceRequest.FromString(body))
            data.setdefault("resourceSpans", [])
        else:
            data = parsers._json(body.decode())
        spans = parsers.otlp_spans(data)
    except (DecodeError, UnicodeDecodeError, parsers.UnreadableTraceError) as exc:
        raise AppError(
            code="TRACE_UNREADABLE",
            message="The export could not be read.",
            status_code=status.HTTP_400_BAD_REQUEST,
        ) from exc
    ingest_service.receive_spans(
        db,
        spans=spans,
        agent_version_id=x_proofloop_agent_version,
        scenario_version_id=x_proofloop_scenario_version,
        triggered_by=key.created_by,
        settings=request.app.state.settings,
    )
    if protobuf:
        return Response(ExportTraceServiceResponse().SerializeToString(), media_type=_PROTOBUF)
    return Response(b"{}", media_type="application/json")
