from __future__ import annotations

from app.core.types import ReproductionResult
from app.db.repository import RunRepository
from app.graph.state import WorkflowState


class ReproduceAgent:
    def __init__(self, context):
        self.context = context

    def __call__(self, state: WorkflowState) -> WorkflowState:
        repo_path = state.get("repo_path")
        if not repo_path:
            reproduction = ReproductionResult(
                reproduced=False,
                exit_code=1,
                output="Repository checkout path was not supplied in the event payload.",
                duration_seconds=0.0,
                commands=[],
                runner_mode="none",
            )
        else:
            ci_context = state.get("resolved_ci_context") or {}
            commands = ci_context.get("repro_commands") or self.context.settings.default_repro_commands
            reproduction = self.context.repro_runner.reproduce(
                repo_path,
                setup_commands=ci_context.get("setup_commands") or [],
                commands=commands,
                env=ci_context.get("env") or {},
            )

        with self.context.session_factory() as db:
            repository = RunRepository(db)
            run = repository.get_run(state["run_id"])
            if run is None:
                raise ValueError("Run missing during reproduction.")
            repository.append_timeline(
                run,
                "reproduced",
                "Failure reproduction attempt finished.",
                {"reproduced": reproduction.reproduced, "runner_mode": reproduction.runner_mode},
            )
            repository.update_latest_failure(run, reproduced=reproduction.reproduced)
            repository.commit()

        return {
            **state,
            "status": "reproduced",
            "reproduction": reproduction.model_dump(),
        }
