from __future__ import annotations

import re

from app.core.types import FailureAnalysis


class FailureClassifier:
    def classify(self, logs: str) -> FailureAnalysis:
        excerpt = "\n".join(logs.splitlines()[-40:])[:4000]

        if match := re.search(
            r"ModuleNotFoundError: No module named ['\"](?P<module>[^'\"]+)['\"]", logs
        ):
            module = match.group("module")
            return FailureAnalysis(
                failure_class="missing_dependency_or_import_error",
                summary=f"Missing dependency or import: {module}",
                confidence=0.94,
                metadata={"module": module, "excerpt": excerpt},
            )

        if match := re.search(r"SyntaxError: (?P<message>.+)", logs):
            location = self._extract_file_line(logs)
            return FailureAnalysis(
                failure_class="syntax_error",
                summary=f"Syntax error: {match.group('message').strip()}",
                confidence=0.9,
                metadata={**location, "excerpt": excerpt},
            )

        if match := re.search(
            r"(?P<file>[^\s:]+\.py):(?P<line>\d+):(?:(?P<col>\d+):)? (?P<code>[A-Z]\d{3}) (?P<msg>.+)",
            logs,
        ):
            return FailureAnalysis(
                failure_class="lint_failure",
                summary=f"Lint failure {match.group('code')}: {match.group('msg').strip()}",
                confidence=0.88,
                metadata={
                    "file": match.group("file"),
                    "line": int(match.group("line")),
                    "code": match.group("code"),
                    "message": match.group("msg").strip(),
                    "excerpt": excerpt,
                },
            )

        if match := re.search(
            r"(?:Environment variable|environment variable)\s+(?P<var>[A-Z0-9_]+)\s+(?:is required|is not set)",
            logs,
        ):
            variable = match.group("var")
            return FailureAnalysis(
                failure_class="missing_env_var",
                summary=f"Missing CI environment variable: {variable}",
                confidence=0.86,
                metadata={"variable": variable, "excerpt": excerpt},
            )

        if match := re.search(r"KeyError: ['\"](?P<var>[A-Z0-9_]+)['\"]", logs):
            variable = match.group("var")
            return FailureAnalysis(
                failure_class="missing_env_var",
                summary=f"Missing CI environment variable: {variable}",
                confidence=0.82,
                metadata={"variable": variable, "excerpt": excerpt},
            )

        if "AssertionError" in logs or "FAILED" in logs:
            metadata = {"excerpt": excerpt}
            if location := re.search(r"FAILED (?P<test>[^\s:]+\.py)::(?P<case>[^\s]+)", logs):
                metadata["test_file"] = location.group("test")
                metadata["test_case"] = location.group("case")
            if assertion := re.search(r"assert (?P<expr>.+)", logs):
                metadata["assertion"] = assertion.group("expr").strip()
            return FailureAnalysis(
                failure_class="test_assertion_failure",
                summary="Deterministic test assertion failure detected.",
                confidence=0.84,
                metadata=metadata,
            )

        return FailureAnalysis(
            failure_class="unknown",
            summary="Unsupported failure type.",
            confidence=0.2,
            metadata={"excerpt": excerpt},
        )

    @staticmethod
    def _extract_file_line(logs: str) -> dict[str, object]:
        match = re.search(r"File ['\"](?P<file>[^'\"]+)['\"], line (?P<line>\d+)", logs)
        if not match:
            return {}
        return {"file": match.group("file"), "line": int(match.group("line"))}
