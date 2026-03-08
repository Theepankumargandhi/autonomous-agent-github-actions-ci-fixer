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
            else:
                run = repository.create_run(state["source_event"], self.context.settings.max_retries)
                self.context.metrics.record_run_started()

            workspace = {
                "repo_path": None,
                "workspace_root": None,
                "workspace_mode": None,
                "clone_url": None,
            }
            workspace_error = None
            try:
                workspace = self.context.workspace_service.prepare_workspace(
                    run.id,
                    state.get("retry_count", run.retry_count),
                    state["source_event"],
                )
            except Exception as exc:
                workspace_error = str(exc)

            resolved_ci_context = self.context.ci_context_resolver.resolve(
                state["source_event"], workspace.get("repo_path")
            )

            if state.get("run_id"):
                repository.append_timeline(
                    run,
                    run.status,
                    "Workflow retry requested.",
                    {
                        "retry_count": run.retry_count,
                        "is_retry": True,
                        "workspace_mode": workspace.get("workspace_mode"),
                    },
                )
            else:
                repository.append_timeline(
                    run,
                    "pending",
                    "GitHub workflow failure event ingested.",
                    {"workspace_mode": workspace.get("workspace_mode")},
                )

            if workspace_error:
                repository.append_timeline(
                    run,
                    run.status,
                    "Repository workspace preparation failed.",
                    {"error": workspace_error},
                )
            else:
                repository.append_timeline(
                    run,
                    run.status,
                    "Repository workspace prepared.",
                    {
                        "workspace_mode": workspace.get("workspace_mode"),
                        "repo_path": workspace.get("repo_path"),
                    },
                )
            repository.append_timeline(
                run,
                run.status,
                "CI execution plan resolved.",
                {
                    "mode": resolved_ci_context.get("mode"),
                    "setup_commands": resolved_ci_context.get("setup_commands"),
                    "repro_commands": resolved_ci_context.get("repro_commands"),
                    "validation_commands": resolved_ci_context.get("validation_commands"),
                },
            )
            repository.commit()
            return {
                **state,
                "run_id": run.id,
                "status": run.status,
                "retry_count": run.retry_count,
                "max_retries": run.max_retries,
                "repository_full_name": run.repository_full_name,
                "repo_path": workspace.get("repo_path"),
                "workspace_root": workspace.get("workspace_root"),
                "workspace_mode": workspace.get("workspace_mode"),
                "workspace_error": workspace_error,
                "resolved_ci_context": resolved_ci_context,
                "workflow_run_id": run.workflow_run_id,
                "head_sha": run.head_sha,
                "branch": run.branch,
                "confidence": run.confidence,
            }
