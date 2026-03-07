from __future__ import annotations

from app.core.types import DiagnosisResult, PatchCandidate, ValidationReport
from app.db.repository import RunRepository
from app.graph.state import WorkflowState


class EvaluationAgent:
    def __init__(self, context):
        self.context = context

    def __call__(self, state: WorkflowState) -> WorkflowState:
        diagnosis = DiagnosisResult.model_validate(state["diagnosis"])
        patch = PatchCandidate.model_validate(state["patch"])
        validation = ValidationReport.model_validate(state["validation"])

        if validation.lint_passed and validation.tests_passed:
            if patch.is_safe and diagnosis.confidence >= self.context.settings.confidence_threshold:
                next_step = "pr"
                terminal_reason = "pr_opened"
                message = "Validation passed and confidence threshold met."
            else:
                next_step = "escalate"
                terminal_reason = "low_confidence"
                message = "Validation passed but confidence is below threshold."
        elif state["retry_count"] < state["max_retries"]:
            next_step = "retry"
            terminal_reason = "retry"
            message = "Validation failed; scheduling another diagnostic attempt."
        else:
            next_step = "escalate"
            terminal_reason = "retries_exhausted"
            message = "Validation failed and retries are exhausted."

        with self.context.session_factory() as db:
            repository = RunRepository(db)
            run = repository.get_run(state["run_id"])
            if run is None:
                raise ValueError("Run missing during evaluation.")

            if next_step == "retry":
                repository.increment_retry(run, terminal_reason)
                self.context.metrics.record_retry()
            repository.append_timeline(
                run,
                "validated",
                "Evaluation decision recorded.",
                {"next_step": next_step, "reason": terminal_reason},
            )
            repository.commit()

        escalation = None
        if next_step == "escalate":
            escalation = {"reason": terminal_reason, "details": message}

        retry_count = state["retry_count"] + 1 if next_step == "retry" else state["retry_count"]
        return {
            **state,
            "retry_count": retry_count,
            "next_step": next_step,
            "terminal_decision": terminal_reason,
            "escalation": escalation or state.get("escalation"),
        }
