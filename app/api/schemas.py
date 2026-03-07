from __future__ import annotations

from typing import Any

from pydantic import Field

from app.core.compat import BaseModel


class CiContextPayload(BaseModel):
    repro_commands: list[str] = Field(default_factory=list)
    validation_commands: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)
    base_branch: str | None = "main"

    class Config:
        extra = "allow"


class RepositoryPayload(BaseModel):
    full_name: str
    clone_url: str | None = None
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
    run_id: str
    status: str
    terminal_reason: str | None = None
