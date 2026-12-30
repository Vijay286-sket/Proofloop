"""Endpoints under /api/v1/agent-link, for agents on other machines. They use API keys."""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.api.dependencies.auth import require_api_key
from app.database.session import get_db
from app.models.project import ApiKey
from app.schemas.link import ClaimRequest, ClaimResponse, CompleteRequest, ToolCallRequest
from app.services import link_service

router = APIRouter(prefix="/agent-link", tags=["agent-link"])

DbSession = Annotated[Session, Depends(get_db)]
Key = Annotated[ApiKey, Depends(require_api_key)]


@router.post("/claim", response_model=ClaimResponse, summary="Take the next waiting trial")
def claim(payload: ClaimRequest, request: Request, db: DbSession, _key: Key) -> ClaimResponse:
    """Return a trial to carry out, or none if nothing is waiting."""
    run = link_service.claim(
        db, agent_version_id=payload.agent_version_id, settings=request.app.state.settings
    )
    return ClaimResponse(run=run)


@router.post("/runs/{run_id}/tools/{tool}", summary="Use a tool in the practice world")
def use_tool(
    run_id: uuid.UUID, tool: str, payload: ToolCallRequest, db: DbSession, _key: Key
) -> dict[str, Any]:
    """Return {"ok": true, "result": ...} or {"ok": false, "error": "..."}."""
    return link_service.call_tool(db, run_id=run_id, tool=tool, arguments=payload.arguments)


@router.post("/runs/{run_id}/complete", summary="Finish a trial")
def complete(
    run_id: uuid.UUID, payload: CompleteRequest, db: DbSession, _key: Key
) -> dict[str, str]:
    """Record the final output or the failure."""
    run = link_service.complete(db, run_id=run_id, output=payload.output, error=payload.error)
    return {"run_id": str(run.id), "status": run.status}
