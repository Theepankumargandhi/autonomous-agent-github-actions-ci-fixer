from __future__ import annotations

from typing import Any

from typing_extensions import TypedDict


class WorkflowState(TypedDict, total=False):
    run_id: str
    source_event: dict[str, Any]
    status: str
    repository_full_name: str
    repo_path: str | None
    workspace_root: str | None
    workspace_mode: str | None
    workspace_error: str | None
    resolved_ci_context: dict[str, Any]
    workflow_run_id: str
    head_sha: str | None
    branch: str | None
    logs: str
    logs_excerpt: str
    failure_analysis: dict[str, Any]
    diagnosis: dict[str, Any]
    reproduction: dict[str, Any]
    patch: dict[str, Any]
    validation: dict[str, Any]
    pr: dict[str, Any]
    escalation: dict[str, Any]
    retry_count: int
    max_retries: int
    confidence: float
    next_step: str
    terminal_decision: str
