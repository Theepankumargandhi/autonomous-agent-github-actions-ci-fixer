from __future__ import annotations

import re
from pathlib import Path

from app.core.types import DiagnosisResult, FailureAnalysis
from app.db.repository import RunRepository
from app.graph.state import WorkflowState


class DiagnoseAgent:
    def __init__(self, context):
        self.context = context

    def __call__(self, state: WorkflowState) -> WorkflowState:
        source_event = state["source_event"]
        repo_path = source_event.get("repository", {}).get("local_path")
        failure = FailureAnalysis.model_validate(state["failure_analysis"])

        diagnosis = self._diagnose(Path(repo_path) if repo_path else None, failure)

        with self.context.session_factory() as db:
            repository = RunRepository(db)
            run = repository.get_run(state["run_id"])
            if run is None:
                raise ValueError("Run missing during diagnosis.")
            run.confidence = diagnosis.confidence
            repository.append_timeline(
                run,
                "triaged",
                "Diagnosis complete.",
                {"summary": diagnosis.summary, "confidence": diagnosis.confidence},
            )
            repository.update_latest_failure(run, diagnosis=diagnosis.summary)
            repository.commit()

        return {
            **state,
            "repo_path": repo_path,
            "diagnosis": diagnosis.model_dump(),
            "confidence": diagnosis.confidence,
        }

    def _diagnose(self, repo_path: Path | None, failure: FailureAnalysis) -> DiagnosisResult:
        if failure.failure_class == "missing_dependency_or_import_error":
            module = failure.metadata.get("module", "unknown")
            return DiagnosisResult(
                summary=f"Add missing dependency `{module}` to the project's dependency manifest.",
                confidence=0.9,
                metadata={"module": module},
            )

        if failure.failure_class == "syntax_error":
            return DiagnosisResult(
                summary="Patch the syntax error at the traceback location.",
                confidence=0.89,
                metadata={
                    "target_file": failure.metadata.get("file"),
                    "target_line": failure.metadata.get("line"),
                },
            )

        if failure.failure_class == "lint_failure":
            return DiagnosisResult(
                summary="Apply the minimal lint fix on the reported line.",
                confidence=0.87,
                metadata={
                    "target_file": failure.metadata.get("file"),
                    "target_line": failure.metadata.get("line"),
                    "lint_code": failure.metadata.get("code"),
                },
            )

        if failure.failure_class == "missing_env_var":
            workflow_file = self._find_workflow_file(repo_path)
            return DiagnosisResult(
                summary="Inject the missing secret-backed environment variable into the workflow.",
                confidence=0.84 if workflow_file else 0.4,
                metadata={
                    "variable": failure.metadata.get("variable"),
                    "workflow_file": workflow_file,
                },
            )

        if failure.failure_class == "test_assertion_failure":
            if repo_path is None:
                return DiagnosisResult(
                    summary="Target repository checkout is unavailable for diagnosis.",
                    confidence=0.15,
                    metadata={},
                )

            assertion = failure.metadata.get("assertion", "")
            function_name = self._extract_function_name(assertion)
            suspect_file, suspect_line = self._find_source_location(repo_path, function_name)
            confidence = 0.93 if suspect_file else 0.4
            return DiagnosisResult(
                summary="The implementation likely uses the wrong arithmetic operator for the failing function.",
                confidence=confidence,
                metadata={
                    "function_name": function_name,
                    "suspect_file": suspect_file,
                    "suspect_line": suspect_line,
                    "test_file": failure.metadata.get("test_file"),
                },
            )

        return DiagnosisResult(
            summary="Failure type is unsupported for autonomous remediation.",
            confidence=0.2,
            metadata={},
        )

    @staticmethod
    def _extract_function_name(assertion: str) -> str | None:
        if not assertion:
            return None
        match = re.search(r"(?P<name>[a-zA-Z_][a-zA-Z0-9_]*)\(", assertion)
        return match.group("name") if match else None

    @staticmethod
    def _find_workflow_file(repo_path: Path | None) -> str | None:
        if repo_path is None:
            return None
        workflow_root = repo_path / ".github" / "workflows"
        if not workflow_root.exists():
            return None
        for file_path in workflow_root.glob("*.y*ml"):
            return str(file_path.relative_to(repo_path)).replace("\\", "/")
        return None

    @staticmethod
    def _find_source_location(repo_path: Path, function_name: str | None) -> tuple[str | None, int | None]:
        if not function_name:
            return None, None
        for root in ("src", "app"):
            source_root = repo_path / root
            if not source_root.exists():
                continue
            for file_path in source_root.rglob("*.py"):
                lines = file_path.read_text(encoding="utf-8").splitlines()
                for index, line in enumerate(lines, start=1):
                    if line.strip().startswith(f"def {function_name}("):
                        for body_index in range(index, min(index + 10, len(lines) + 1)):
                            if lines[body_index - 1].strip().startswith("return"):
                                relative = str(file_path.relative_to(repo_path)).replace("\\", "/")
                                return relative, body_index
                        relative = str(file_path.relative_to(repo_path)).replace("\\", "/")
                        return relative, index
        return None, None
