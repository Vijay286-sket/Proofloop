"""Keeps each project's data apart.

Once a session is given a project, every ORM query on it sees only that project's rows. This is
applied here, in one place, so that an endpoint cannot forget it. Raw SQL is not covered.

Sessions without a project (the worker and command-line tools) see everything.
"""

import uuid
from collections.abc import Callable
from typing import Any

from sqlalchemy import ColumnElement, Table, event, or_, select
from sqlalchemy.orm import ORMExecuteState, Session, with_loader_criteria

from app import models as m

DEFAULT_PROJECT_ID = uuid.UUID("00000000-0000-4000-8000-000000000001")
_KEY = "project_id"


def use_project(db: Session, project_id: uuid.UUID | None) -> None:
    """Limit a session to one project. None removes the limit."""
    db.info[_KEY] = project_id


def current_project_id(db: Session) -> uuid.UUID:
    """Return the project that new rows belong to."""
    return db.info.get(_KEY) or DEFAULT_PROJECT_ID


# Subqueries use plain tables: an ORM entity here would be filtered again, without end.
def _ids(parent: type[Any], pid: uuid.UUID) -> Any:
    table: Table = parent.__table__
    return select(table.c.id).where(table.c.project_id == pid)


def _version_ids(version: type[Any], owner: str, parent: type[Any], pid: uuid.UUID) -> Any:
    table: Table = version.__table__
    return select(table.c.id).where(table.c[owner].in_(_ids(parent, pid)))


def _agent_versions(pid: uuid.UUID) -> Any:
    return _version_ids(m.AgentVersion, "agent_id", m.Agent, pid)


def _runs(pid: uuid.UUID) -> Any:
    table = m.TestRun.__table__
    return select(table.c.id).where(table.c.agent_version_id.in_(_agent_versions(pid)))


def _evaluations(pid: uuid.UUID) -> Any:
    table = m.Evaluation.__table__
    return select(table.c.id).where(table.c.agent_version_id.in_(_agent_versions(pid)))


SCOPED_MODELS: dict[type[Any], Callable[[uuid.UUID], ColumnElement[bool]]] = {
    m.Project: lambda p: m.Project.id == p,
    **{
        model: (lambda p, model=model: model.project_id == p)
        for model in (
            m.ProjectMember,
            m.ApiKey,
            m.Agent,
            m.Scenario,
            m.Environment,
            m.Policy,
            m.KnowledgeDocument,
            m.AiReport,
            m.OtlpSpan,
        )
    },
    m.KnowledgeChunk: lambda p: m.KnowledgeChunk.document_id.in_(_ids(m.KnowledgeDocument, p)),
    m.AgentVersion: lambda p: m.AgentVersion.agent_id.in_(_ids(m.Agent, p)),
    m.ScenarioVersion: lambda p: m.ScenarioVersion.scenario_id.in_(_ids(m.Scenario, p)),
    m.EnvironmentVersion: lambda p: m.EnvironmentVersion.environment_id.in_(_ids(m.Environment, p)),
    m.PolicyVersion: lambda p: m.PolicyVersion.policy_id.in_(_ids(m.Policy, p)),
    m.ScenarioVersionPolicy: lambda p: m.ScenarioVersionPolicy.scenario_version_id.in_(
        _version_ids(m.ScenarioVersion, "scenario_id", m.Scenario, p)
    ),
    **{
        model: (lambda p, model=model: model.agent_version_id.in_(_agent_versions(p)))
        for model in (
            m.TestRun,
            m.TrialBatch,
            m.Evaluation,
            m.ReleaseAssessment,
            m.ReleaseAssessmentEvaluation,
            m.ReleaseDecision,
        )
    },
    **{
        model: (lambda p, model=model: model.test_run_id.in_(_runs(p)))
        for model in (
            m.ExecutionEvent,
            m.EvaluationResult,
            m.EvaluationResultEvidence,
            m.BusinessImpact,
            m.BusinessImpactEvidence,
            m.TransactionImpactSummary,
        )
    },
    m.EvaluationImpactSummary: lambda p: m.EvaluationImpactSummary.evaluation_id.in_(
        _evaluations(p)
    ),
    # A transaction's scope is its run. An evaluation's scope is the evaluation.
    m.ImpactSummaryHead: lambda p: or_(
        m.ImpactSummaryHead.scope_id.in_(_runs(p)),
        m.ImpactSummaryHead.scope_id.in_(_evaluations(p)),
    ),
}


@event.listens_for(Session, "do_orm_execute")
def _only_this_project(state: ORMExecuteState) -> None:
    project_id = state.session.info.get(_KEY)
    # Loading a relationship inherits the filter from the query that loaded its owner.
    if project_id is None or state.is_column_load or state.is_relationship_load:
        return
    state.statement = state.statement.options(
        *(
            with_loader_criteria(model, rule(project_id), include_aliases=True)
            for model, rule in SCOPED_MODELS.items()
        )
    )


@event.listens_for(Session, "before_flush")
def _new_rows_belong_to_this_project(session: Session, *_: object) -> None:
    for row in session.new:
        if type(row) in SCOPED_MODELS and hasattr(row, "project_id") and row.project_id is None:
            row.project_id = current_project_id(session)
