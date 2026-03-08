from __future__ import annotations

import hashlib
import hmac
import json
import os
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Header, HTTPException, Query, Request, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.api.schemas import (
    GitHubWorkflowRunEvent,
    GitHubWorkflowRunSummaryResponse,
    ManualGitHubFixRequest,
    RunAcceptedResponse,
    RunSummaryResponse,
)
from app.config import get_settings
from app.db.models import Base
from app.db.repository import RunRepository
from app.db import session as db_session
from app.graph.workflow import WorkflowContext, WorkflowOrchestrator
from app.metrics.metrics import MetricsService
from app.services.ci_context_resolver import CIContextResolver
from app.services.failure_classifier import FailureClassifier
from app.services.github_client import build_github_client, normalize_repo_full_name
from app.services.patch_engine import PatchEngine
from app.services.repo_workspace import RepositoryWorkspaceService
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
        ci_context_resolver=CIContextResolver(settings),
        workspace_service=RepositoryWorkspaceService(settings),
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
        if ignored_reason := _ignored_workflow_run_reason(event):
            return JSONResponse(
                status_code=status.HTTP_202_ACCEPTED,
                content=RunAcceptedResponse(
                    accepted=False,
                    status="ignored",
                    ignored_reason=ignored_reason,
                ).model_dump(),
            )

        final_state = orchestrator.process_event(event.model_dump(mode="python"))
        return RunAcceptedResponse(
            accepted=True,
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

    @app.get("/github/failed-runs", response_model=list[GitHubWorkflowRunSummaryResponse])
    def list_failed_workflow_runs(
        repository: str = Query(..., min_length=3),
        limit: int = Query(default=20, ge=1, le=50),
    ) -> list[dict[str, object]]:
        try:
            repo_full_name = normalize_repo_full_name(repository)
            runs = github_client.list_failed_workflow_runs(repo_full_name, limit=limit)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
        return runs

    @app.post("/runs/manual", response_model=RunAcceptedResponse)
    def trigger_manual_fix(request_payload: ManualGitHubFixRequest) -> RunAcceptedResponse:
        try:
            repo_full_name = normalize_repo_full_name(request_payload.repository)
            repository_payload = github_client.get_repository(repo_full_name)
            workflow_run_payload = github_client.get_workflow_run(
                repo_full_name,
                request_payload.workflow_run_id,
            )
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        except httpx.HTTPStatusError as exc:
            status_code = exc.response.status_code if exc.response is not None else status.HTTP_502_BAD_GATEWAY
            raise HTTPException(status_code=status_code, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

        event_payload = _build_manual_workflow_run_event(
            repo_full_name,
            repository_payload,
            workflow_run_payload,
            request_payload.ci_context.model_dump(mode="python"),
        )
        event = GitHubWorkflowRunEvent.model_validate(event_payload)

        if ignored_reason := _ignored_workflow_run_reason(event):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=ignored_reason)

        final_state = orchestrator.process_event(event.model_dump(mode="python"))
        return RunAcceptedResponse(
            accepted=True,
            run_id=final_state["run_id"],
            status=final_state["status"],
            terminal_reason=final_state.get("terminal_decision"),
        )

    @app.get("/runs", response_model=list[RunSummaryResponse])
    def list_runs(
        limit: int = Query(default=20, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
    ) -> list[dict[str, object]]:
        with db_session.SessionLocal() as db:
            repository = RunRepository(db)
            runs = repository.list_runs(limit=limit, offset=offset)
            return [repository.serialize_run_summary(run) for run in runs]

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


def _ignored_workflow_run_reason(event: GitHubWorkflowRunEvent) -> str | None:
    if event.action != "completed":
        return "Only completed workflow_run events are processed."
    if event.workflow_run.conclusion != "failure":
        return "Only failed workflow_run events are processed."
    branch_name = (event.workflow_run.head_branch or "").lower()
    if branch_name.startswith("autofix/"):
        return "Autofix branch workflow runs are ignored."
    return None


def _build_manual_workflow_run_event(
    repo_full_name: str,
    repository_payload: dict[str, object],
    workflow_run_payload: dict[str, object],
    ci_context: dict[str, object],
) -> dict[str, object]:
    return {
        "action": "completed",
        "repository": {
            "full_name": repo_full_name,
            "clone_url": repository_payload.get("clone_url"),
            "html_url": repository_payload.get("html_url"),
            "default_branch": repository_payload.get("default_branch"),
        },
        "workflow_run": {
            "id": workflow_run_payload.get("id"),
            "name": workflow_run_payload.get("name"),
            "conclusion": workflow_run_payload.get("conclusion"),
            "head_branch": workflow_run_payload.get("head_branch"),
            "head_sha": workflow_run_payload.get("head_sha"),
            "html_url": workflow_run_payload.get("html_url"),
            "logs_url": workflow_run_payload.get("logs_url"),
            "mock_logs": workflow_run_payload.get("mock_logs"),
        },
        "ci_context": ci_context,
    }


app = create_app()
