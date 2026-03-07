from __future__ import annotations

from typing import Any

from pydantic import Field

from app.core.compat import BaseModel


class FailureAnalysis(BaseModel):
    failure_class: str
    summary: str
    confidence: float = 0.0
    metadata: dict[str, Any] = Field(default_factory=dict)


class DiagnosisResult(BaseModel):
    summary: str
    confidence: float
    metadata: dict[str, Any] = Field(default_factory=dict)


class ReproductionResult(BaseModel):
    reproduced: bool
    exit_code: int
    output: str
    duration_seconds: float
    commands: list[str] = Field(default_factory=list)
    runner_mode: str = "unknown"


class PatchEdit(BaseModel):
    path: str
    original_content: str
    new_content: str


class PatchCandidate(BaseModel):
    diff: str = ""
    rationale: str = ""
    confidence: float = 0.0
    model_name: str = "unknown"
    edits: list[PatchEdit] = Field(default_factory=list)
    is_safe: bool = False
    metadata: dict[str, Any] = Field(default_factory=dict)


class ValidationReport(BaseModel):
    lint_passed: bool
    tests_passed: bool
    exit_code: int
    output: str
    duration_seconds: float
    commands: list[str] = Field(default_factory=list)
    runner_mode: str = "unknown"


class PullRequestResult(BaseModel):
    branch_name: str
    pr_number: int | None = None
    pr_url: str | None = None
    status: str = "opened"
    payload: dict[str, Any] = Field(default_factory=dict)


class EscalationDecision(BaseModel):
    reason: str
    details: str
