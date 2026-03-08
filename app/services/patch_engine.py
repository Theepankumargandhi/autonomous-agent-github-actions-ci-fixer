from __future__ import annotations

import difflib
from pathlib import Path

from app.config import Settings
from app.core.types import DiagnosisResult, FailureAnalysis, PatchCandidate, PatchEdit
from app.services.openai_patch_client import OpenAIPatchClient


class PatchEngine:
    def __init__(self, settings: Settings, openai_client: OpenAIPatchClient | None = None):
        self.settings = settings
        self.heuristic_model_name = "heuristic-llm-v1"
        self.openai_client = openai_client or OpenAIPatchClient(settings)

    def generate_patch(
        self,
        repo_path: str,
        failure_analysis: FailureAnalysis,
        diagnosis: DiagnosisResult,
        logs: str,
    ) -> PatchCandidate:
        try:
            candidate = self._draft_candidate(repo_path, failure_analysis, diagnosis, logs)
            return self._finalize_candidate(candidate)
        except Exception as exc:
            return PatchCandidate(
                diff="",
                rationale=f"Patch generation blocked: {exc}",
                confidence=0.0,
                model_name=self._failure_model_name(),
                edits=[],
                is_safe=False,
                metadata={
                    "error": str(exc),
                    "generation_mode": self.settings.patch_generation_mode,
                },
            )

    def _draft_candidate(
        self,
        repo_path: str,
        failure_analysis: FailureAnalysis,
        diagnosis: DiagnosisResult,
        logs: str,
    ) -> PatchCandidate:
        mode = self.settings.patch_generation_mode
        if mode == "heuristic":
            return self._draft_with_heuristics(repo_path, failure_analysis, diagnosis, logs)
        if mode == "openai":
            return self._draft_with_openai(repo_path, failure_analysis, diagnosis, logs)
        if mode == "openai_with_fallback":
            return self._draft_with_openai_fallback(repo_path, failure_analysis, diagnosis, logs)
        raise ValueError(f"Unsupported patch generation mode: {mode}")

    def _draft_with_openai(
        self,
        repo_path: str,
        failure_analysis: FailureAnalysis,
        diagnosis: DiagnosisResult,
        logs: str,
    ) -> PatchCandidate:
        candidate = self.openai_client.generate_patch(repo_path, failure_analysis, diagnosis, logs)
        if not candidate.model_name:
            candidate.model_name = self.settings.openai_model
        candidate.metadata = {
            **candidate.metadata,
            "generation_mode": "openai",
        }
        return candidate

    def _draft_with_openai_fallback(
        self,
        repo_path: str,
        failure_analysis: FailureAnalysis,
        diagnosis: DiagnosisResult,
        logs: str,
    ) -> PatchCandidate:
        try:
            return self._draft_with_openai(repo_path, failure_analysis, diagnosis, logs)
        except Exception as exc:
            candidate = self._draft_with_heuristics(repo_path, failure_analysis, diagnosis, logs)
            candidate.metadata = {
                **candidate.metadata,
                "generation_mode": "heuristic_fallback",
                "llm_error": str(exc),
            }
            return candidate

    def _draft_with_heuristics(
        self,
        repo_path: str,
        failure_analysis: FailureAnalysis,
        diagnosis: DiagnosisResult,
        logs: str,
    ) -> PatchCandidate:
        repository = Path(repo_path)
        handler = getattr(self, f"_handle_{failure_analysis.failure_class}", None)
        if handler is None:
            raise ValueError(
                f"Unsupported failure class for auto patching: {failure_analysis.failure_class}"
            )
        candidate = handler(repository, failure_analysis, diagnosis, logs)
        candidate.model_name = self.heuristic_model_name
        candidate.metadata = {
            **candidate.metadata,
            "generation_mode": "heuristic",
        }
        return candidate

    def _finalize_candidate(self, candidate: PatchCandidate) -> PatchCandidate:
        candidate.diff = candidate.diff or self._compose_diff(candidate.edits)
        candidate.metadata = {
            **candidate.metadata,
            "edited_paths": [edit.path for edit in candidate.edits],
        }
        if not candidate.diff.strip():
            raise ValueError("Patch candidate produced no diff.")
        self._enforce_guardrails(candidate)
        candidate.is_safe = True
        return candidate

    @staticmethod
    def _compose_diff(edits: list[PatchEdit]) -> str:
        segments = []
        for edit in edits:
            segment = "\n".join(
                difflib.unified_diff(
                    edit.original_content.splitlines(),
                    edit.new_content.splitlines(),
                    fromfile=edit.path,
                    tofile=edit.path,
                    lineterm="",
                )
            )
            if segment:
                segments.append(segment)
        return "\n\n".join(segments)

    def _failure_model_name(self) -> str:
        if self.settings.patch_generation_mode.startswith("openai"):
            return self.settings.openai_model
        return self.heuristic_model_name

    def _handle_test_assertion_failure(
        self,
        repository: Path,
        failure_analysis: FailureAnalysis,
        diagnosis: DiagnosisResult,
        logs: str,
    ) -> PatchCandidate:
        target_file = diagnosis.metadata.get("suspect_file")
        target_line = diagnosis.metadata.get("suspect_line")
        if not target_file:
            raise ValueError("No suspect source file identified for assertion failure.")

        file_path = repository / target_file
        original = file_path.read_text(encoding="utf-8")
        lines = original.splitlines()
        line_index = max(int(target_line or 1) - 1, 0)
        if line_index >= len(lines):
            raise ValueError("Suggested line is outside the target file.")

        line = lines[line_index]
        if "return" in line and "-" in line:
            lines[line_index] = line.replace("-", "+", 1)
        elif "return" in line and "*" in line and diagnosis.metadata.get("function_name") == "add":
            lines[line_index] = line.replace("*", "+", 1)
        else:
            raise ValueError("Heuristic patcher could not derive a safe arithmetic fix.")

        new_content = "\n".join(lines) + ("\n" if original.endswith("\n") else "")
        return self._build_candidate(
            target_file,
            original,
            new_content,
            rationale=diagnosis.summary,
            confidence=min(0.97, diagnosis.confidence),
        )

    def _handle_missing_dependency_or_import_error(
        self,
        repository: Path,
        failure_analysis: FailureAnalysis,
        diagnosis: DiagnosisResult,
        logs: str,
    ) -> PatchCandidate:
        module = failure_analysis.metadata.get("module")
        if not module:
            raise ValueError("Missing dependency module was not captured from logs.")

        requirements = repository / "requirements.txt"
        pyproject = repository / "pyproject.toml"
        if requirements.exists():
            original = requirements.read_text(encoding="utf-8")
            if module in original:
                raise ValueError("Dependency is already declared; import fix is ambiguous.")
            new_content = original.rstrip() + f"\n{module}\n"
            return self._build_candidate(
                "requirements.txt",
                original,
                new_content,
                rationale=diagnosis.summary,
                confidence=0.9,
            )

        if pyproject.exists():
            original = pyproject.read_text(encoding="utf-8")
            marker = "dependencies = ["
            if marker not in original:
                raise ValueError("pyproject dependencies block was not found.")
            new_content = original.replace(marker, f'{marker}\n  "{module}",', 1)
            return self._build_candidate(
                "pyproject.toml",
                original,
                new_content,
                rationale=diagnosis.summary,
                confidence=0.88,
            )

        raise ValueError("No dependency manifest found for the missing import.")

    def _handle_syntax_error(
        self,
        repository: Path,
        failure_analysis: FailureAnalysis,
        diagnosis: DiagnosisResult,
        logs: str,
    ) -> PatchCandidate:
        target_file = diagnosis.metadata.get("target_file")
        target_line = diagnosis.metadata.get("target_line")
        if not target_file or not target_line:
            raise ValueError("No syntax error location found.")

        file_path = repository / target_file
        original = file_path.read_text(encoding="utf-8")
        lines = original.splitlines()
        line_index = int(target_line) - 1
        line = lines[line_index].rstrip()
        starters = ("def ", "class ", "if ", "elif ", "else", "for ", "while ", "with ", "try", "except ")
        if any(line.startswith(prefix) for prefix in starters) and not line.endswith(":"):
            lines[line_index] = f"{line}:"
        else:
            raise ValueError("Syntax patch rule could not safely amend the target line.")

        new_content = "\n".join(lines) + ("\n" if original.endswith("\n") else "")
        return self._build_candidate(
            target_file,
            original,
            new_content,
            rationale=diagnosis.summary,
            confidence=0.91,
        )

    def _handle_lint_failure(
        self,
        repository: Path,
        failure_analysis: FailureAnalysis,
        diagnosis: DiagnosisResult,
        logs: str,
    ) -> PatchCandidate:
        target_file = diagnosis.metadata.get("target_file")
        target_line = diagnosis.metadata.get("target_line")
        code = diagnosis.metadata.get("lint_code")
        if not target_file or not target_line or not code:
            raise ValueError("Incomplete lint diagnosis metadata.")

        file_path = repository / target_file
        original = file_path.read_text(encoding="utf-8")
        lines = original.splitlines()
        index = int(target_line) - 1

        if code == "F401":
            lines.pop(index)
        elif code in {"W291", "W293"}:
            lines[index] = lines[index].rstrip()
        elif code == "E231":
            lines[index] = lines[index].replace(",", ", ")
        else:
            raise ValueError(f"Unsupported lint rule for auto-fix: {code}")

        new_content = "\n".join(lines) + ("\n" if original.endswith("\n") else "")
        return self._build_candidate(
            target_file,
            original,
            new_content,
            rationale=diagnosis.summary,
            confidence=0.86,
        )

    def _handle_missing_env_var(
        self,
        repository: Path,
        failure_analysis: FailureAnalysis,
        diagnosis: DiagnosisResult,
        logs: str,
    ) -> PatchCandidate:
        variable = diagnosis.metadata.get("variable")
        workflow_file = diagnosis.metadata.get("workflow_file")
        if not variable or not workflow_file:
            raise ValueError("Missing env-var diagnosis was incomplete.")

        file_path = repository / workflow_file
        original = file_path.read_text(encoding="utf-8")
        if f"{variable}:" in original:
            raise ValueError("Workflow already declares the missing variable.")

        insertion = f"env:\n  {variable}: ${{{{ secrets.{variable} }}}}\n"
        if "name:" in original:
            new_content = original.replace("name:", f"{insertion}name:", 1)
        else:
            new_content = insertion + original

        return self._build_candidate(
            workflow_file,
            original,
            new_content,
            rationale=diagnosis.summary,
            confidence=0.84,
        )

    def _build_candidate(
        self, relative_path: str, original: str, new_content: str, rationale: str, confidence: float
    ) -> PatchCandidate:
        diff = "\n".join(
            difflib.unified_diff(
                original.splitlines(),
                new_content.splitlines(),
                fromfile=relative_path,
                tofile=relative_path,
                lineterm="",
            )
        )
        edit = PatchEdit(path=relative_path, original_content=original, new_content=new_content)
        return PatchCandidate(
            diff=diff,
            rationale=rationale,
            confidence=confidence,
            model_name=self.heuristic_model_name,
            edits=[edit],
            is_safe=False,
            metadata={"edited_paths": [relative_path]},
        )

    def _enforce_guardrails(self, patch: PatchCandidate) -> None:
        if not patch.edits:
            raise ValueError("Patch candidate contains no edits.")
        if len(patch.edits) > 3:
            raise ValueError("Patch candidate touches too many files.")

        changed_lines = 0
        for edit in patch.edits:
            self._ensure_path_is_safe(edit.path)
            changed_lines += sum(
                1
                for line in difflib.unified_diff(
                    edit.original_content.splitlines(),
                    edit.new_content.splitlines(),
                    lineterm="",
                )
                if line.startswith(("+", "-")) and not line.startswith(("+++", "---"))
            )

        if changed_lines > 40:
            raise ValueError("Patch candidate is too large for a safe minimal diff.")

    def _ensure_path_is_safe(self, relative_path: str) -> None:
        normalized = relative_path.replace("\\", "/").lstrip("./")
        if any(fragment in normalized for fragment in self.settings.blocked_path_fragments):
            raise ValueError(f"Path is blocked by safety policy: {relative_path}")
        if not any(
            normalized == allowed.rstrip("/") or normalized.startswith(allowed.rstrip("/") + "/")
            for allowed in self.settings.allowlisted_paths
        ):
            raise ValueError(f"Path is outside the allowlist: {relative_path}")
