from __future__ import annotations

from app.db.repository import RunRepository
from app.graph.state import WorkflowState


class IngestAgent:
    def __init__(self, context):
        self.context = context

    def __call__(self, state: WorkflowState) -> WorkflowState:
        with self.context.session_factory() as db:
            repository = RunRepository(db)
            if state.get("run_id"):
                run = repository.get_run(state["run_id"])
                if run is None:
                    raise ValueError(f"Run {state['run_id']} not found for retry.")
                repository.append_timeline(
                    run,
                    run.status,
                    "Workflow retry requested.",
                    {"retry_count": run.retry_count, "is_retry": True},
                )
            else:
                run = repository.create_run(state["source_event"], self.context.settings.max_retries)
                repository.append_timeline(run, "pending", "GitHub workflow failure event ingested.")
                self.context.metrics.record_run_started()

            repository.commit()
            return {
                **state,
                "run_id": run.id,
                "status": run.status,
                "retry_count": run.retry_count,
                "max_retries": run.max_retries,
                "repository_full_name": run.repository_full_name,
                "workflow_run_id": run.workflow_run_id,
                "head_sha": run.head_sha,
                "branch": run.branch,
                "confidence": run.confidence,
            }
