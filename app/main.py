from __future__ import annotations

import hashlib
import hmac
import json
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.api.schemas import GitHubWorkflowRunEvent, RunAcceptedResponse
from app.config import get_settings
from app.db.models import Base
from app.db.repository import RunRepository
from app.db import session as db_session
from app.graph.workflow import WorkflowContext, WorkflowOrchestrator
from app.metrics.metrics import MetricsService
from app.services.failure_classifier import FailureClassifier
from app.services.github_client import build_github_client
from app.services.patch_engine import PatchEngine
from app.services.repro_runner import ReproRunner

@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=db_session.engine)
    yield


def create_app() -> FastAPI:
    settings = get_settings()
    db_session.configure_session(settings.database_url)
    app = FastAPI(title=settings.app_name, lifespan=lifespan)

    metrics = MetricsService()
    github_client = build_github_client(settings)
    repro_runner = ReproRunner(
        settings=settings,
        prefer_docker=os.environ.get("AUTONOMOUS_CI_LOCAL_RUNNER", "false").lower() != "true",
    )
    context = WorkflowContext(
        session_factory=db_session.SessionLocal,
        settings=settings,
        metrics=metrics,
        github_client=github_client,
        failure_classifier=FailureClassifier(),
        patch_engine=PatchEngine(settings),
        repro_runner=repro_runner,
    )
    orchestrator = WorkflowOrchestrator(context)

    app.state.metrics = metrics
    app.state.orchestrator = orchestrator

    @app.post("/webhook/github", response_model=RunAcceptedResponse)
    async def github_webhook(
        request: Request,
        x_github_event: str | None = Header(default=None),
        x_hub_signature_256: str | None = Header(default=None),
    ) -> RunAcceptedResponse:
        payload_bytes = await request.body()
        _verify_signature(payload_bytes, x_hub_signature_256, settings)
        payload = json.loads(payload_bytes)
        event = GitHubWorkflowRunEvent.model_validate(payload)

        if x_github_event and x_github_event != "workflow_run":
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unsupported event type.")
        if event.workflow_run.conclusion not in {None, "failure"}:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Only failed workflow_run events are accepted.",
            )

        final_state = orchestrator.process_event(event.model_dump(mode="python"))
        return RunAcceptedResponse(
            run_id=final_state["run_id"],
            status=final_state["status"],
            terminal_reason=final_state.get("terminal_decision"),
        )

    @app.post("/runs/{run_id}/retry", response_model=RunAcceptedResponse)
    def retry_run(run_id: str) -> RunAcceptedResponse:
        try:
            final_state = orchestrator.retry_run(run_id)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        return RunAcceptedResponse(
            run_id=final_state["run_id"],
            status=final_state["status"],
            terminal_reason=final_state.get("terminal_decision"),
        )

    @app.get("/runs/{run_id}")
    def get_run(run_id: str) -> JSONResponse:
        with db_session.SessionLocal() as db:
            repository = RunRepository(db)
            run = repository.get_run(run_id)
            if run is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not found.")
            return JSONResponse(repository.serialize_run(run))

    @app.get("/metrics")
    def metrics_endpoint() -> Response:
        with db_session.SessionLocal() as db:
            metrics.refresh_from_db(db)
        body, content_type = metrics.render_latest()
        return Response(content=body, media_type=content_type)

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz")
    def readyz() -> dict[str, str]:
        with db_session.SessionLocal() as db:
            db.execute(text("SELECT 1"))
        return {"status": "ready"}

    return app


def _verify_signature(payload: bytes, signature_header: str | None, settings) -> None:
    if not settings.github_webhook_secret:
        return
    if not signature_header:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing webhook signature.")
    expected = hmac.new(
        settings.github_webhook_secret.encode("utf-8"),
        payload,
        hashlib.sha256,
    ).hexdigest()
    actual = signature_header.removeprefix("sha256=")
    if not hmac.compare_digest(expected, actual):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid webhook signature.")


app = create_app()
