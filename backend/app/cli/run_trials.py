"""Run one test many times and print how often each check failed.

uv run python -m app.cli.run_trials --agent my-agent --version v1 --scenario my-test --trials 5
"""

import argparse
import sys

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import enable_agent_code_paths, get_settings
from app.core.exceptions import AppError
from app.database.project_scope import use_project
from app.database.session import create_db_engine, create_session_factory
from app.models.agent import Agent, AgentVersion
from app.models.execution import TestRun
from app.models.project import Project
from app.models.scenario import Scenario, ScenarioVersion
from app.models.user import User
from app.schemas.trial import TrialBatchSummary
from app.services import trial_service


def _trial_count(text: str) -> int:
    count = int(text)
    if not 1 <= count <= 100:
        raise argparse.ArgumentTypeError("must be between 1 and 100")
    return count


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Test an agent several times.")
    parser.add_argument("--agent", required=True, help="agent slug")
    parser.add_argument("--version", required=True, help="agent version label, such as v1")
    parser.add_argument("--scenario", required=True, help="scenario slug (uses its newest version)")
    parser.add_argument("--project", default="default", help="project slug")
    parser.add_argument("--trials", type=_trial_count, default=5)
    parser.add_argument(
        "--min-valid", type=_trial_count, help="valid trials needed (default: all of them)"
    )
    parser.add_argument("--user", help="email of the person running this (default: agent's owner)")
    return parser.parse_args(argv)


def _find(
    db: Session, args: argparse.Namespace
) -> tuple[AgentVersion, ScenarioVersion, User] | str:
    """Look up what was named, or say what is missing."""
    project = db.scalar(select(Project).where(Project.slug == args.project))
    if project is None:
        return f"No project '{args.project}'."
    use_project(db, project.id)
    version = db.scalar(
        select(AgentVersion)
        .join(Agent)
        .where(Agent.slug == args.agent, AgentVersion.version_label == args.version)
    )
    if version is None:
        return f"No agent '{args.agent}' with version '{args.version}'."
    scenario = db.scalar(
        select(ScenarioVersion)
        .join(Scenario)
        .where(Scenario.slug == args.scenario)
        .order_by(ScenarioVersion.version_number.desc())
        .limit(1)
    )
    if scenario is None:
        return f"No scenario '{args.scenario}'."
    user = (
        db.scalar(select(User).where(User.email == args.user.lower()))
        if args.user
        else db.get(User, version.created_by)
    )
    if user is None or not user.is_active or user.role not in ("admin", "engineer"):
        return "Trials need an active user who is an engineer or admin."
    return version, scenario, user


def _print_summary(summary: TrialBatchSummary) -> None:
    print(f"\n{summary.recommendation.upper().replace('_', ' ')}")
    if summary.rationale:
        print(summary.rationale)
    if summary.stop_reason:
        print(f"Stopped early: {summary.stop_reason}")
    print()
    for check in summary.checks:
        judged = check.passed + check.failed + check.errors
        score = f"{check.passed}/{judged}" if judged else "not used"
        harm = f"  <- {check.harm}" if check.failed and check.harm else ""
        print(f"  {score:>9}  {check.criterion_code}{harm}")
    print(f"\n{summary.valid_trials} valid, {summary.invalid_trials} invalid trials.")
    if summary.failure_rate_upper_bound is not None:
        print(
            "No failures seen, but the true failure rate could still be up to "
            f"{summary.failure_rate_upper_bound:.0%} (95% confidence)."
        )
    print(f"Results page: /trials (batch {summary.id})")


def main(argv: list[str] | None = None) -> int:
    """Return 0 when the trials ran, whatever they showed, and 1 when they could not."""
    args = _parse_args(argv)
    settings = get_settings()
    enable_agent_code_paths(settings)
    engine = create_db_engine(settings)
    if engine is None:
        print("DATABASE_URL is not configured.", file=sys.stderr)
        return 1

    def show(run: TestRun) -> None:
        seconds = run.execution_metadata.get("duration_ms", 0) / 1000
        note = run.invalid_reason or run.status
        print(f"  trial {run.trial_number}/{args.trials}: {note} ({seconds:.0f}s)", flush=True)

    try:
        with create_session_factory(engine)() as db:
            found = _find(db, args)
            if isinstance(found, str):
                print(found, file=sys.stderr)
                return 1
            version, scenario, user = found
            print(f"Testing {args.agent} {args.version} on {args.scenario} as {user.email}")
            batch = trial_service.run_trials(
                db,
                agent_version_id=version.id,
                scenario_version_id=scenario.id,
                planned_trials=args.trials,
                triggered_by=user.id,
                settings=settings,
                min_valid_trials=args.min_valid,
                on_trial=show,
            )
            _print_summary(trial_service.get_batch(db, batch_id=batch.id))
    except AppError as exc:
        print(f"{exc.code}: {exc.message}", file=sys.stderr)
        return 1
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
