from __future__ import annotations

from app.core.types import FailureAnalysis
from app.db.repository import RunRepository
from app.graph.state import WorkflowState


class TriageAgent:
    def __init__(self, context):
        self.context = context

    def __call__(self, state: WorkflowState) -> WorkflowState:
        logs = self.context.github_client.fetch_workflow_logs(state["source_event"])
        analysis = FailureAnalysis.model_validate(self.context.failure_classifier.classify(logs))
        logs_url = state["source_event"].get("workflow_run", {}).get("logs_url")

        with self.context.session_factory() as db:
            repository = RunRepository(db)
            run = repository.get_run(state["run_id"])
            if run is None:
                raise ValueError("Run missing during triage.")

            run.confidence = analysis.confidence
            repository.append_timeline(
                run,
                "triaged",
                f"Triage classified failure as {analysis.failure_class}.",
                {"summary": analysis.summary},
            )
            repository.save_failure(
                run,
                failure_class=analysis.failure_class,
                summary=analysis.summary,
                logs_excerpt=analysis.metadata.get("excerpt", ""),
                logs_url=logs_url,
                diagnosis=None,
                metadata=analysis.metadata,
                reproduced=False,
            )
            repository.commit()

        return {
            **state,
            "status": "triaged",
            "logs": logs,
            "logs_excerpt": analysis.metadata.get("excerpt", ""),
            "failure_analysis": analysis.model_dump(),
            "confidence": analysis.confidence,
        }
