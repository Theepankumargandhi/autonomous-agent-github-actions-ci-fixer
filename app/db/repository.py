from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.db.models import CiFailure, CiRun, Escalation, PatchAttempt, PrEvent, ValidationResult


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class RunRepository:
    def __init__(self, db: Session):
        self.db = db

    def list_runs(self, limit: int = 20, offset: int = 0) -> list[CiRun]:
        statement = (
            select(CiRun)
            .order_by(CiRun.created_at.desc())
            .offset(offset)
            .limit(limit)
            .options(
                selectinload(CiRun.failures),
                selectinload(CiRun.patch_attempts),
                selectinload(CiRun.validation_results),
                selectinload(CiRun.pr_events),
                selectinload(CiRun.escalations),
            )
        )
        return list(self.db.scalars(statement).all())

    def create_run(self, source_event: dict[str, Any], max_retries: int) -> CiRun:
        workflow_run = source_event.get("workflow_run", {})
        repository = source_event.get("repository", {})
        run = CiRun(
            repository_full_name=repository.get("full_name", "unknown/unknown"),
            workflow_run_id=str(workflow_run.get("id", "unknown")),
            status="pending",
            retry_count=0,
            max_retries=max_retries,
            head_sha=workflow_run.get("head_sha"),
            branch=workflow_run.get("head_branch"),
            confidence=0.0,
            source_event=source_event,
            timeline=[],
        )
        self.db.add(run)
        self.db.flush()
        return run

    def get_run(self, run_id: str) -> CiRun | None:
        statement = (
            select(CiRun)
            .where(CiRun.id == run_id)
            .options(
                selectinload(CiRun.failures),
                selectinload(CiRun.patch_attempts),
                selectinload(CiRun.validation_results),
                selectinload(CiRun.pr_events),
                selectinload(CiRun.escalations),
            )
        )
        return self.db.scalars(statement).first()

    def append_timeline(
        self, run: CiRun, status: str, message: str, metadata: dict[str, Any] | None = None
    ) -> None:
        timeline = list(run.timeline or [])
        timeline.append(
            {
                "status": status,
                "message": message,
                "metadata": metadata or {},
                "timestamp": utcnow_iso(),
            }
        )
        run.timeline = timeline
        run.status = status

    def save_failure(
        self,
        run: CiRun,
        failure_class: str,
        summary: str,
        logs_excerpt: str,
        logs_url: str | None,
        diagnosis: str | None,
        metadata: dict[str, Any] | None = None,
        reproduced: bool = False,
    ) -> CiFailure:
        failure = CiFailure(
            run_id=run.id,
            failure_class=failure_class,
            summary=summary,
            logs_excerpt=logs_excerpt,
            logs_url=logs_url,
            diagnosis=diagnosis,
            metadata_json=metadata or {},
            reproduced=reproduced,
        )
        self.db.add(failure)
        self.db.flush()
        return failure

    def update_latest_failure(
        self, run: CiRun, *, diagnosis: str | None = None, reproduced: bool | None = None
    ) -> None:
        if not run.failures:
            return
        failure = run.failures[-1]
        if diagnosis is not None:
            failure.diagnosis = diagnosis
        if reproduced is not None:
            failure.reproduced = reproduced

    def save_patch_attempt(
        self,
        run: CiRun,
        patch_diff: str,
        rationale: str,
        confidence: float,
        model_name: str,
        edited_paths: list[str],
        is_safe: bool,
        metadata: dict[str, Any] | None = None,
    ) -> PatchAttempt:
        patch_attempt = PatchAttempt(
            run_id=run.id,
            patch_diff=patch_diff,
            rationale=rationale,
            confidence=confidence,
            model_name=model_name,
            edited_paths=edited_paths,
            is_safe=is_safe,
            metadata_json=metadata or {},
        )
        self.db.add(patch_attempt)
        self.db.flush()
        return patch_attempt

    def latest_patch_attempt(self, run: CiRun) -> PatchAttempt | None:
        if not run.patch_attempts:
            return None
        return sorted(run.patch_attempts, key=lambda attempt: attempt.created_at)[-1]

    def save_validation_result(
        self,
        run: CiRun,
        patch_attempt_id: int | None,
        lint_passed: bool,
        tests_passed: bool,
        exit_code: int,
        output: str,
        duration_seconds: float,
    ) -> ValidationResult:
        validation = ValidationResult(
            run_id=run.id,
            patch_attempt_id=patch_attempt_id,
            lint_passed=lint_passed,
            tests_passed=tests_passed,
            exit_code=exit_code,
            output=output,
            duration_seconds=duration_seconds,
        )
        self.db.add(validation)
        self.db.flush()
        return validation

    def save_pr_event(
        self,
        run: CiRun,
        patch_attempt_id: int | None,
        pr_number: int | None,
        pr_url: str | None,
        status: str,
        payload: dict[str, Any] | None = None,
        bad_pr: bool = False,
    ) -> PrEvent:
        event = PrEvent(
            run_id=run.id,
            patch_attempt_id=patch_attempt_id,
            pr_number=pr_number,
            pr_url=pr_url,
            status=status,
            payload_json=payload or {},
            bad_pr=bad_pr,
        )
        self.db.add(event)
        self.db.flush()
        return event

    def save_escalation(self, run: CiRun, reason: str, details: str) -> Escalation:
        escalation = Escalation(run_id=run.id, reason=reason, details=details)
        self.db.add(escalation)
        self.db.flush()
        return escalation

    def increment_retry(self, run: CiRun, reason: str) -> None:
        run.retry_count += 1
        self.append_timeline(
            run,
            "triaged",
            "Retry scheduled after validation failure.",
            {"reason": reason, "retry_count": run.retry_count},
        )

    def close_run(self, run: CiRun, terminal_reason: str) -> None:
        run.terminal_reason = terminal_reason
        run.completed_at = datetime.now(timezone.utc)
        self.append_timeline(run, "closed", "Run closed.", {"terminal_reason": terminal_reason})

    def commit(self) -> None:
        self.db.commit()

    def serialize_run(self, run: CiRun) -> dict[str, Any]:
        return {
            "id": run.id,
            "repository_full_name": run.repository_full_name,
            "workflow_run_id": run.workflow_run_id,
            "status": run.status,
            "retry_count": run.retry_count,
            "max_retries": run.max_retries,
            "confidence": run.confidence,
            "terminal_reason": run.terminal_reason,
            "head_sha": run.head_sha,
            "branch": run.branch,
            "source_event": run.source_event,
            "timeline": list(run.timeline or []),
            "failures": [
                {
                    "id": failure.id,
                    "failure_class": failure.failure_class,
                    "summary": failure.summary,
                    "logs_excerpt": failure.logs_excerpt,
                    "logs_url": failure.logs_url,
                    "diagnosis": failure.diagnosis,
                    "reproduced": failure.reproduced,
                    "metadata": failure.metadata_json,
                    "created_at": failure.created_at.isoformat(),
                }
                for failure in sorted(run.failures, key=lambda item: item.created_at)
            ],
            "patch_attempts": [
                {
                    "id": attempt.id,
                    "patch_diff": attempt.patch_diff,
                    "rationale": attempt.rationale,
                    "confidence": attempt.confidence,
                    "model_name": attempt.model_name,
                    "edited_paths": attempt.edited_paths,
                    "is_safe": attempt.is_safe,
                    "metadata": attempt.metadata_json,
                    "created_at": attempt.created_at.isoformat(),
                }
                for attempt in sorted(run.patch_attempts, key=lambda item: item.created_at)
            ],
            "validation_results": [
                {
                    "id": result.id,
                    "patch_attempt_id": result.patch_attempt_id,
                    "lint_passed": result.lint_passed,
                    "tests_passed": result.tests_passed,
                    "exit_code": result.exit_code,
                    "output": result.output,
                    "duration_seconds": result.duration_seconds,
                    "created_at": result.created_at.isoformat(),
                }
                for result in sorted(run.validation_results, key=lambda item: item.created_at)
            ],
            "pr_events": [
                {
                    "id": event.id,
                    "patch_attempt_id": event.patch_attempt_id,
                    "pr_number": event.pr_number,
                    "pr_url": event.pr_url,
                    "status": event.status,
                    "bad_pr": event.bad_pr,
                    "payload": event.payload_json,
                    "created_at": event.created_at.isoformat(),
                }
                for event in sorted(run.pr_events, key=lambda item: item.created_at)
            ],
            "escalations": [
                {
                    "id": escalation.id,
                    "reason": escalation.reason,
                    "details": escalation.details,
                    "created_at": escalation.created_at.isoformat(),
                }
                for escalation in sorted(run.escalations, key=lambda item: item.created_at)
            ],
            "created_at": run.created_at.isoformat(),
            "updated_at": run.updated_at.isoformat(),
            "completed_at": run.completed_at.isoformat() if run.completed_at else None,
        }

    def serialize_run_summary(self, run: CiRun) -> dict[str, Any]:
        latest_failure = (
            sorted(run.failures, key=lambda item: item.created_at)[-1] if run.failures else None
        )
        return {
            "id": run.id,
            "repository_full_name": run.repository_full_name,
            "workflow_run_id": run.workflow_run_id,
            "status": run.status,
            "retry_count": run.retry_count,
            "max_retries": run.max_retries,
            "confidence": run.confidence,
            "terminal_reason": run.terminal_reason,
            "branch": run.branch,
            "head_sha": run.head_sha,
            "failure_class": latest_failure.failure_class if latest_failure else None,
            "patch_attempt_count": len(run.patch_attempts),
            "validation_count": len(run.validation_results),
            "pr_count": len(run.pr_events),
            "escalation_count": len(run.escalations),
            "created_at": run.created_at.isoformat(),
            "updated_at": run.updated_at.isoformat(),
            "completed_at": run.completed_at.isoformat() if run.completed_at else None,
        }
