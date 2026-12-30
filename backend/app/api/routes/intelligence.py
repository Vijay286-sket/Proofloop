"""Knowledge, model-assisted help and release decisions."""

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.dependencies.auth import require_roles
from app.core.exceptions import AppError
from app.database.project_scope import current_project_id
from app.database.session import get_db
from app.intelligence import knowledge
from app.models.intelligence import KnowledgeDocument
from app.models.user import User
from app.services import intelligence_service, trial_service

router = APIRouter(tags=["intelligence"])

DbSession = Annotated[Session, Depends(get_db)]
Reader = Annotated[User, Depends(require_roles("admin", "engineer", "stakeholder", "viewer"))]
Writer = Annotated[User, Depends(require_roles("admin", "engineer"))]
Decider = Annotated[User, Depends(require_roles("admin", "stakeholder"))]


class DocumentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=200)
    kind: Literal["policy", "procedure", "regulation", "technical"]
    content: str = Field(min_length=1, max_length=200_000)


class DocumentUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    is_active: bool


class DocumentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    kind: str
    content: str
    is_active: bool
    created_at: datetime


class PassageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    document_id: uuid.UUID
    title: str
    kind: str
    text: str


class ReportResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True, protected_namespaces=())

    id: uuid.UUID
    kind: str
    subject_id: uuid.UUID
    content: dict[str, Any]
    model_name: str
    created_at: datetime


class DraftRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    environment_version_id: uuid.UUID
    instructions: str = Field(min_length=3, max_length=2000)
    count: int = Field(default=3, ge=1, le=10)
    from_run_id: uuid.UUID | None = None


class DecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["approved", "rejected"]
    note: str | None = Field(default=None, max_length=2000)


class DecisionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    release_assessment_id: uuid.UUID
    decision: str
    note: str | None
    decided_by: uuid.UUID
    created_at: datetime


class BatchReportResponse(BaseModel):
    markdown: str


@router.get("/intelligence/status", summary="Is a model configured?")
def model_status(request: Request, _user: Reader) -> dict[str, Any]:
    provider = request.app.state.llm
    return {
        "configured": provider is not None,
        "model": provider.model if provider else None,
        "embedding_model": provider.embedding_model if provider else None,
    }


@router.post(
    "/knowledge",
    response_model=DocumentResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Add a document",
)
def add_document(
    payload: DocumentCreate, request: Request, db: DbSession, user: Writer
) -> KnowledgeDocument:
    return knowledge.add_document(
        db, **payload.model_dump(), user_id=user.id, provider=request.app.state.llm
    )


@router.get("/knowledge", response_model=list[DocumentResponse], summary="List documents")
def list_documents(db: DbSession, _user: Reader) -> list[KnowledgeDocument]:
    return list(db.scalars(select(KnowledgeDocument).order_by(KnowledgeDocument.created_at.desc())))


@router.get(
    "/knowledge/search", response_model=list[PassageResponse], summary="Search the documents"
)
def search_documents(
    request: Request,
    db: DbSession,
    _user: Reader,
    q: Annotated[str, Query(min_length=2, max_length=500)],
) -> list[knowledge.Passage]:
    return knowledge.search(
        db, project_id=current_project_id(db), query=q, provider=request.app.state.llm
    )


@router.patch(
    "/knowledge/{document_id}",
    response_model=DocumentResponse,
    summary="Retire or restore a document",
)
def update_document(
    document_id: uuid.UUID, payload: DocumentUpdate, db: DbSession, _user: Writer
) -> KnowledgeDocument:
    document = db.scalar(select(KnowledgeDocument).where(KnowledgeDocument.id == document_id))
    if document is None:
        raise AppError(
            code="NOT_FOUND",
            message="The document was not found.",
            status_code=status.HTTP_404_NOT_FOUND,
        )
    document.is_active = payload.is_active
    db.commit()
    return document


@router.post(
    "/runs/{run_id}/analysis",
    response_model=ReportResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Explain why a run failed",
)
def analyse_run(run_id: uuid.UUID, request: Request, db: DbSession, user: Writer) -> Any:
    return intelligence_service.explain_run(
        db, run_id=run_id, user_id=user.id, provider=request.app.state.llm
    )


@router.get(
    "/runs/{run_id}/analysis", response_model=ReportResponse, summary="Read the last explanation"
)
def read_analysis(run_id: uuid.UUID, db: DbSession, _user: Reader) -> Any:
    return intelligence_service.latest_report(db, kind="root_cause", subject_id=run_id)


@router.post(
    "/test-drafts",
    response_model=ReportResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Suggest new tests",
)
def suggest_tests(payload: DraftRequest, request: Request, db: DbSession, user: Writer) -> Any:
    return intelligence_service.draft_tests(
        db,
        **payload.model_dump(),
        user_id=user.id,
        provider=request.app.state.llm,
        settings=request.app.state.settings,
    )


@router.get(
    "/trial-batches/{batch_id}/report",
    response_model=BatchReportResponse,
    summary="Business and engineering report",
)
def batch_report(batch_id: uuid.UUID, db: DbSession, _user: Reader) -> BatchReportResponse:
    batch = trial_service.get_batch(db, batch_id=batch_id)
    return BatchReportResponse(markdown=intelligence_service.render_report(batch))


@router.post(
    "/trial-batches/{batch_id}/report/narrative",
    response_model=ReportResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Have a model summarize the report",
)
def batch_narrative(batch_id: uuid.UUID, request: Request, db: DbSession, user: Writer) -> Any:
    batch = trial_service.get_batch(db, batch_id=batch_id)
    return intelligence_service.narrate(
        db, batch=batch, user_id=user.id, provider=request.app.state.llm
    )


@router.post(
    "/release-assessments/{assessment_id}/decisions",
    response_model=DecisionResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Approve or reject a release",
)
def add_decision(
    assessment_id: uuid.UUID, payload: DecisionRequest, db: DbSession, user: Decider
) -> Any:
    return intelligence_service.decide(
        db, assessment_id=assessment_id, user_id=user.id, **payload.model_dump()
    )


@router.get(
    "/release-assessments/{assessment_id}/decisions",
    response_model=list[DecisionResponse],
    summary="List decisions",
)
def list_decisions(assessment_id: uuid.UUID, db: DbSession, _user: Reader) -> Any:
    return intelligence_service.decisions(db, assessment_id=assessment_id)
