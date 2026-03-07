from __future__ import annotations

from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, Counter, Gauge, Histogram, generate_latest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import CiRun, PrEvent, ValidationResult


class MetricsService:
    def __init__(self) -> None:
        self.registry = CollectorRegistry()
        self.runs_total = Counter(
            "autonomous_ci_runs_total",
            "Total GitHub Actions failure runs processed.",
            registry=self.registry,
        )
        self.retry_total = Counter(
            "autonomous_ci_retry_total",
            "Total patch retries requested by the workflow.",
            registry=self.registry,
        )
        self.escalation_total = Counter(
            "autonomous_ci_escalation_total",
            "Total escalations raised to humans.",
            registry=self.registry,
        )
        self.pr_total = Counter(
            "autonomous_ci_pr_total",
            "Total pull requests opened by the agent.",
            registry=self.registry,
        )
        self.bad_pr_total = Counter(
            "autonomous_ci_bad_pr_total",
            "Total pull requests later marked as bad.",
            registry=self.registry,
        )
        self.validation_duration = Histogram(
            "autonomous_ci_validation_duration_seconds",
            "Validation pipeline duration in seconds.",
            buckets=(0.1, 0.5, 1, 2, 5, 10, 30, 60, 120),
            registry=self.registry,
        )
        self.auto_fix_success_rate = Gauge(
            "autonomous_ci_auto_fix_success_rate",
            "Fraction of runs ending in a successful PR.",
            registry=self.registry,
        )
        self.first_patch_pass_rate = Gauge(
            "autonomous_ci_first_patch_pass_rate",
            "Fraction of runs whose first validation passed lint and tests.",
            registry=self.registry,
        )
        self.mean_time_to_recovery_minutes = Gauge(
            "autonomous_ci_mean_time_to_recovery_minutes",
            "Average minutes from run ingest to successful PR.",
            registry=self.registry,
        )
        self.escalation_rate = Gauge(
            "autonomous_ci_escalation_rate",
            "Fraction of runs escalated to a human.",
            registry=self.registry,
        )
        self.false_positive_pr_rate = Gauge(
            "autonomous_ci_false_positive_pr_rate",
            "Fraction of PRs marked as false positives or bad fixes.",
            registry=self.registry,
        )

    def record_run_started(self) -> None:
        self.runs_total.inc()

    def record_retry(self) -> None:
        self.retry_total.inc()

    def record_escalation(self) -> None:
        self.escalation_total.inc()

    def record_pr_opened(self) -> None:
        self.pr_total.inc()

    def record_bad_pr(self) -> None:
        self.bad_pr_total.inc()

    def record_validation_duration(self, seconds: float) -> None:
        self.validation_duration.observe(seconds)

    def refresh_from_db(self, db: Session) -> None:
        total_runs = db.scalar(select(func.count()).select_from(CiRun)) or 0
        successful_runs = (
            db.scalar(select(func.count()).select_from(CiRun).where(CiRun.terminal_reason == "pr_opened"))
            or 0
        )
        escalated_runs = (
            db.scalar(select(func.count()).select_from(CiRun).where(CiRun.terminal_reason == "escalated"))
            or 0
        )

        validations = db.execute(
            select(
                ValidationResult.run_id,
                ValidationResult.lint_passed,
                ValidationResult.tests_passed,
                ValidationResult.created_at,
            ).order_by(ValidationResult.run_id, ValidationResult.created_at)
        ).all()
        first_results: dict[str, tuple[bool, bool]] = {}
        for run_id, lint_passed, tests_passed, _ in validations:
            first_results.setdefault(run_id, (lint_passed, tests_passed))

        successful_durations = []
        for run in db.scalars(
            select(CiRun).where(CiRun.terminal_reason == "pr_opened", CiRun.completed_at.is_not(None))
        ):
            successful_durations.append((run.completed_at - run.created_at).total_seconds() / 60.0)

        total_prs = db.scalar(select(func.count()).select_from(PrEvent)) or 0
        bad_prs = db.scalar(select(func.count()).select_from(PrEvent).where(PrEvent.bad_pr.is_(True))) or 0

        self.auto_fix_success_rate.set(successful_runs / total_runs if total_runs else 0.0)
        self.first_patch_pass_rate.set(
            sum(1 for lint_ok, tests_ok in first_results.values() if lint_ok and tests_ok)
            / len(first_results)
            if first_results
            else 0.0
        )
        self.mean_time_to_recovery_minutes.set(
            sum(successful_durations) / len(successful_durations) if successful_durations else 0.0
        )
        self.escalation_rate.set(escalated_runs / total_runs if total_runs else 0.0)
        self.false_positive_pr_rate.set(bad_prs / total_prs if total_prs else 0.0)

    def render_latest(self) -> tuple[bytes, str]:
        return generate_latest(self.registry), CONTENT_TYPE_LATEST
