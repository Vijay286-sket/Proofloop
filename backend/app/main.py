"""FastAPI application factory and entrypoint."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes.admin_users import router as admin_users_router
from app.api.routes.agent_link import router as agent_link_router
from app.api.routes.agents import router as agents_router
from app.api.routes.auth import router as auth_router
from app.api.routes.environments import router as environments_router
from app.api.routes.evaluations import router as evaluations_router
from app.api.routes.health import liveness_router, readiness_router
from app.api.routes.impacts import router as impacts_router
from app.api.routes.intelligence import router as intelligence_router
from app.api.routes.projects import router as projects_router
from app.api.routes.release_assessments import router as release_assessments_router
from app.api.routes.runs import router as runs_router
from app.api.routes.scenarios import router as scenarios_router
from app.api.routes.traces import router as traces_router
from app.api.routes.trial_batches import router as trial_batches_router
from app.core.config import Settings, enable_agent_code_paths, get_settings
from app.core.exceptions import register_exception_handlers
from app.core.logging import configure_logging
from app.core.middleware import RequestContextMiddleware
from app.database.session import create_db_engine, create_session_factory
from app.intelligence.llm import build_provider
from app.services import live_runs

logger = logging.getLogger("proofloop.app")


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Manage startup initialization and graceful shutdown resource cleanup."""
    settings: Settings = app.state.settings
    engine = create_db_engine(settings)
    app.state.db_engine = engine
    app.state.db_session_factory = create_session_factory(engine) if engine is not None else None

    if settings.app_env != "test" and not settings.get_jwt_secret_key():
        raise RuntimeError("JWT_SECRET_KEY must be configured (minimum 32 characters).")

    logger.info(
        "ProofLoop backend started",
        extra={
            "service": settings.app_name,
            "version": settings.app_version,
            "environment": settings.app_env,
            "database_configured": settings.get_database_url() is not None,
            "jwt_configured": settings.get_jwt_secret_key() is not None,
        },
    )
    try:
        yield
    finally:
        live_runs.close_all()
        if engine is not None:
            engine.dispose()
        logger.info("ProofLoop backend stopped")


def create_app(settings: Settings | None = None) -> FastAPI:
    """Construct and configure a FastAPI application instance."""
    app_settings = settings or get_settings()
    configure_logging(app_settings.log_level)
    enable_agent_code_paths(app_settings)

    app = FastAPI(
        title=f"{app_settings.app_name} API",
        version=app_settings.app_version,
        description="AI Agent Decision Assurance Platform — Backend API",
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
        lifespan=_lifespan,
    )
    app.state.settings = app_settings
    app.state.db_engine = None
    app.state.db_session_factory = None
    app.state.llm = build_provider(app_settings)

    if app_settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=app_settings.cors_origins,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )

    app.add_middleware(RequestContextMiddleware)
    register_exception_handlers(app)

    app.include_router(liveness_router)
    app.include_router(readiness_router, prefix=app_settings.api_v1_prefix)
    app.include_router(auth_router, prefix=app_settings.api_v1_prefix)
    app.include_router(admin_users_router, prefix=app_settings.api_v1_prefix)
    app.include_router(projects_router, prefix=app_settings.api_v1_prefix)
    app.include_router(agents_router, prefix=app_settings.api_v1_prefix)
    app.include_router(agent_link_router, prefix=app_settings.api_v1_prefix)
    app.include_router(environments_router, prefix=app_settings.api_v1_prefix)
    app.include_router(scenarios_router, prefix=app_settings.api_v1_prefix)
    app.include_router(trial_batches_router, prefix=app_settings.api_v1_prefix)
    app.include_router(runs_router, prefix=app_settings.api_v1_prefix)
    app.include_router(traces_router, prefix=app_settings.api_v1_prefix)
    app.include_router(intelligence_router, prefix=app_settings.api_v1_prefix)
    app.include_router(evaluations_router, prefix=app_settings.api_v1_prefix)
    app.include_router(impacts_router, prefix=app_settings.api_v1_prefix)
    app.include_router(release_assessments_router, prefix=app_settings.api_v1_prefix)

    return app


app = create_app()
