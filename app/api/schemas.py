from __future__ import annotations

from typing import Any

from pydantic import Field

from app.core.compat import BaseModel


class CiContextPayload(BaseModel):
    setup_commands: list[str] = Field(default_factory=list)
    repro_commands: list[str] = Field(default_factory=list)
    validation_commands: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)
    base_branch: str | None = "main"

    class Config:
        extra = "allow"


class RepositoryPayload(BaseModel):
    full_name: str
    clone_url: str | None = None
    html_url: str | None = None
    default_branch: str | None = None
    local_path: str | None = None

    class Config:
        extra = "allow"


class WorkflowRunPayload(BaseModel):
    id: int | str
    name: str | None = None
    conclusion: str | None = None
    head_branch: str | None = None
    head_sha: str | None = None
    html_url: str | None = None
    logs_url: str | None = None
    logs_path: str | None = None
    mock_logs: str | None = None

    class Config:
        extra = "allow"


class GitHubWorkflowRunEvent(BaseModel):
    action: str
    repository: RepositoryPayload
    workflow_run: WorkflowRunPayload
    ci_context: CiContextPayload = Field(default_factory=CiContextPayload)
    mock_logs: str | None = None

    class Config:
        extra = "allow"


class RunAcceptedResponse(BaseModel):
    accepted: bool = True
    run_id: str | None = None
    status: str
    terminal_reason: str | None = None
    ignored_reason: str | None = None


class RunSummaryResponse(BaseModel):
    id: str
    repository_full_name: str
    workflow_run_id: str
    status: str
    retry_count: int
    max_retries: int
    confidence: float
    terminal_reason: str | None = None
    branch: str | None = None
    head_sha: str | None = None
    failure_class: str | None = None
    patch_attempt_count: int
    validation_count: int
    pr_count: int
    escalation_count: int
    created_at: str
    updated_at: str
    completed_at: str | None = None


class GitHubWorkflowRunSummaryResponse(BaseModel):
    id: int | str
    name: str | None = None
    status: str | None = None
    conclusion: str | None = None
    event: str | None = None
    head_branch: str | None = None
    head_sha: str | None = None
    html_url: str | None = None
    logs_url: str | None = None
    created_at: str | None = None
    updated_at: str | None = None


class ManualGitHubFixRequest(BaseModel):
    repository: str
    workflow_run_id: int | str
    ci_context: CiContextPayload = Field(default_factory=CiContextPayload)
