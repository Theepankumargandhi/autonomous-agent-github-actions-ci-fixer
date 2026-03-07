from __future__ import annotations

from app.core.types import EscalationDecision
from app.db.repository import RunRepository
from app.graph.state import WorkflowState


class EscalateAgent:
    def __init__(self, context):
        self.context = context

    def __call__(self, state: WorkflowState) -> WorkflowState:
        escalation = EscalationDecision.model_validate(
            state.get("escalation")
            or {
                "reason": state.get("terminal_decision", "unsupported_failure"),
                "details": "Escalated because the workflow could not autonomously resolve the failure.",
            }
        )
        self.context.metrics.record_escalation()

        with self.context.session_factory() as db:
            repository = RunRepository(db)
            run = repository.get_run(state["run_id"])
            if run is None:
                raise ValueError("Run missing during escalation.")
            repository.append_timeline(
                run,
                "escalated",
                "Run escalated to human review.",
                {"reason": escalation.reason},
            )
            repository.save_escalation(run, escalation.reason, escalation.details)
            repository.commit()

        return {
            **state,
            "status": "escalated",
            "escalation": escalation.model_dump(),
        }
