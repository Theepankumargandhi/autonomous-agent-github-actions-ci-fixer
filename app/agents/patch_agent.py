from __future__ import annotations

from app.core.types import DiagnosisResult, FailureAnalysis, PatchCandidate
from app.db.repository import RunRepository
from app.graph.state import WorkflowState


class PatchAgent:
    def __init__(self, context):
        self.context = context

    def __call__(self, state: WorkflowState) -> WorkflowState:
        failure = FailureAnalysis.model_validate(state["failure_analysis"])
        diagnosis = DiagnosisResult.model_validate(state["diagnosis"])
        patch = PatchCandidate.model_validate(
            self.context.patch_engine.generate_patch(state["repo_path"], failure, diagnosis, state["logs"])
        )

        with self.context.session_factory() as db:
            repository = RunRepository(db)
            run = repository.get_run(state["run_id"])
            if run is None:
                raise ValueError("Run missing during patch generation.")
            run.confidence = patch.confidence
            repository.append_timeline(
                run,
                "patched",
                "Patch candidate generated.",
                {"safe": patch.is_safe, "confidence": patch.confidence},
            )
            repository.save_patch_attempt(
                run,
                patch_diff=patch.diff,
                rationale=patch.rationale,
                confidence=patch.confidence,
                model_name=patch.model_name,
                edited_paths=[edit.path for edit in patch.edits],
                is_safe=patch.is_safe,
                metadata=patch.metadata,
            )
            repository.commit()

        return {
            **state,
            "status": "patched",
            "patch": patch.model_dump(),
            "confidence": patch.confidence,
        }
