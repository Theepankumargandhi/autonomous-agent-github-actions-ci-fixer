from __future__ import annotations

from app.core.types import PatchCandidate, ValidationReport
from app.db.repository import RunRepository
from app.graph.state import WorkflowState


class ValidateAgent:
    def __init__(self, context):
        self.context = context

    def __call__(self, state: WorkflowState) -> WorkflowState:
        patch = PatchCandidate.model_validate(state["patch"])
        ci_context = state.get("resolved_ci_context") or {}
        commands = ci_context.get("validation_commands") or self.context.settings.default_validation_commands
        validation = ValidationReport.model_validate(
            self.context.repro_runner.validate(
                state["repo_path"],
                setup_commands=ci_context.get("setup_commands") or [],
                commands=commands,
                patch=patch,
                env=ci_context.get("env") or {},
            )
        )
        self.context.metrics.record_validation_duration(validation.duration_seconds)

        with self.context.session_factory() as db:
            repository = RunRepository(db)
            run = repository.get_run(state["run_id"])
            if run is None:
                raise ValueError("Run missing during validation.")
            patch_attempt = repository.latest_patch_attempt(run)
            repository.append_timeline(
                run,
                "validated",
                "Validation pipeline completed.",
                {
                    "lint_passed": validation.lint_passed,
                    "tests_passed": validation.tests_passed,
                    "exit_code": validation.exit_code,
                },
            )
            repository.save_validation_result(
                run,
                patch_attempt_id=patch_attempt.id if patch_attempt else None,
                lint_passed=validation.lint_passed,
                tests_passed=validation.tests_passed,
                exit_code=validation.exit_code,
                output=validation.output,
                duration_seconds=validation.duration_seconds,
            )
            repository.commit()

        return {
            **state,
            "status": "validated",
            "validation": validation.model_dump(),
        }
