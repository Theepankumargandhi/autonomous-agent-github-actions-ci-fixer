from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx

from app.config import Settings
from app.core.types import DiagnosisResult, FailureAnalysis, PatchCandidate, PatchEdit


SYSTEM_PROMPT = """You are a production CI remediation agent.

Return JSON only.
Generate the smallest safe patch that fixes the failing CI signal.
Only edit files explicitly listed as editable.
Do not change tests unless they are explicitly editable.
Do not add comments, refactors, or unrelated cleanup.
If you cannot produce a safe fix, return an empty edits array and explain why."""


class OpenAIPatchClient:
    def __init__(self, settings: Settings, http_client: httpx.Client | None = None):
        self.settings = settings
        self.http = http_client or httpx.Client(
            base_url=settings.openai_api_base.rstrip("/"),
            headers={
                "Authorization": f"Bearer {settings.openai_api_key}",
                "Content-Type": "application/json",
            },
            timeout=settings.openai_timeout_seconds,
        )

    @property
    def enabled(self) -> bool:
        return bool(self.settings.openai_api_key)

    def generate_patch(
        self,
        repo_path: str,
        failure_analysis: FailureAnalysis,
        diagnosis: DiagnosisResult,
        logs: str,
    ) -> PatchCandidate:
        if not self.enabled:
            raise ValueError("OPENAI_API_KEY is required for OpenAI-backed patch generation.")

        repository = Path(repo_path)
        editable_paths = self._editable_paths(repository, failure_analysis, diagnosis)
        if not editable_paths:
            raise ValueError("No editable files were identified for the LLM patch request.")

        editable_files = {
            path: (repository / path).read_text(encoding="utf-8")
            for path in editable_paths
            if (repository / path).exists()
        }
        if len(editable_files) != len(editable_paths):
            missing = sorted(set(editable_paths) - set(editable_files))
            raise ValueError(f"Editable files are missing from the repository checkout: {missing}")

        context_files = self._context_files(repository, failure_analysis, diagnosis, editable_paths)
        response = self.http.post(
            "/responses",
            headers={
                "Authorization": f"Bearer {self.settings.openai_api_key}",
                "Content-Type": "application/json",
            },
            json=self._build_request_payload(
                failure_analysis,
                diagnosis,
                logs,
                editable_files,
                context_files,
                editable_paths,
            ),
        )
        response.raise_for_status()
        output_text = self._extract_output_text(response.json())
        structured = json.loads(output_text)
        return self._build_candidate_from_response(editable_files, context_files, structured)

    def _build_request_payload(
        self,
        failure_analysis: FailureAnalysis,
        diagnosis: DiagnosisResult,
        logs: str,
        editable_files: dict[str, str],
        context_files: dict[str, str],
        editable_paths: list[str],
    ) -> dict[str, Any]:
        return {
            "model": self.settings.openai_model,
            "instructions": SYSTEM_PROMPT,
            "input": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "input_text",
                            "text": self._build_prompt(
                                failure_analysis,
                                diagnosis,
                                logs,
                                editable_files,
                                context_files,
                            ),
                        }
                    ],
                }
            ],
            "max_output_tokens": self.settings.openai_max_output_tokens,
            "store": False,
            "text": {
                "format": {
                    "type": "json_schema",
                    "name": "patch_candidate",
                    "strict": True,
                    "schema": self._response_schema(editable_paths),
                }
            },
        }

    def _editable_paths(
        self,
        repository: Path,
        failure_analysis: FailureAnalysis,
        diagnosis: DiagnosisResult,
    ) -> list[str]:
        candidates: list[str] = []

        for key in ("suspect_file", "target_file", "workflow_file"):
            value = diagnosis.metadata.get(key)
            if value:
                candidates.append(str(value))

        if failure_analysis.failure_class == "missing_dependency_or_import_error":
            for path in ("requirements.txt", "pyproject.toml", "setup.py"):
                if (repository / path).exists():
                    candidates.append(path)

        normalized = []
        for path in candidates:
            path_str = str(path).replace("\\", "/").lstrip("./")
            if path_str not in normalized:
                normalized.append(path_str)
        return normalized

    def _context_files(
        self,
        repository: Path,
        failure_analysis: FailureAnalysis,
        diagnosis: DiagnosisResult,
        editable_paths: list[str],
    ) -> dict[str, str]:
        candidate_paths: list[str] = []
        test_file = failure_analysis.metadata.get("test_file") or diagnosis.metadata.get("test_file")
        if test_file:
            candidate_paths.append(str(test_file))

        for path in ("requirements.txt", "pyproject.toml", "pytest.ini", ".github/workflows/ci.yml"):
            if path not in editable_paths and (repository / path).exists():
                candidate_paths.append(path)

        selected: dict[str, str] = {}
        for path in candidate_paths:
            normalized = str(path).replace("\\", "/").lstrip("./")
            target = repository / normalized
            if not target.exists() or normalized in selected:
                continue
            selected[normalized] = target.read_text(encoding="utf-8")
            if len(selected) >= 3:
                break
        return selected

    def _build_prompt(
        self,
        failure_analysis: FailureAnalysis,
        diagnosis: DiagnosisResult,
        logs: str,
        editable_files: dict[str, str],
        context_files: dict[str, str],
    ) -> str:
        payload = {
            "task": "Produce a minimal safe code fix for the failed CI run. Return JSON only.",
            "failure_analysis": failure_analysis.model_dump(),
            "diagnosis": diagnosis.model_dump(),
            "logs_excerpt": logs[-6000:],
            "editable_files": editable_files,
            "read_only_context_files": context_files,
        }
        return json.dumps(payload, indent=2)

    @staticmethod
    def _response_schema(editable_paths: list[str]) -> dict[str, Any]:
        return {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "rationale": {"type": "string"},
                "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                "edits": {
                    "type": "array",
                    "maxItems": 3,
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {
                            "path": {"type": "string", "enum": editable_paths},
                            "new_content": {"type": "string"},
                        },
                        "required": ["path", "new_content"],
                    },
                },
            },
            "required": ["rationale", "confidence", "edits"],
        }

    @staticmethod
    def _extract_output_text(payload: dict[str, Any]) -> str:
        if isinstance(payload.get("output_text"), str) and payload["output_text"].strip():
            return payload["output_text"]

        texts: list[str] = []
        for item in payload.get("output", []):
            for content in item.get("content", []):
                if content.get("type") == "output_text" and content.get("text"):
                    texts.append(content["text"])
                if content.get("type") == "refusal" and content.get("refusal"):
                    raise ValueError(f"OpenAI refused patch generation: {content['refusal']}")
        if not texts:
            raise ValueError("OpenAI response did not contain structured output text.")
        return "\n".join(texts)

    def _build_candidate_from_response(
        self,
        original_files: dict[str, str],
        context_files: dict[str, str],
        payload: dict[str, Any],
    ) -> PatchCandidate:
        edits: list[PatchEdit] = []
        for edit_payload in payload.get("edits", []):
            path = edit_payload["path"]
            original_content = original_files[path]
            new_content = edit_payload["new_content"]
            edits.append(
                PatchEdit(
                    path=path,
                    original_content=original_content,
                    new_content=new_content,
                )
            )

        return PatchCandidate(
            diff="",
            rationale=payload.get("rationale", ""),
            confidence=float(payload.get("confidence", 0.0)),
            model_name=self.settings.openai_model,
            edits=edits,
            is_safe=False,
            metadata={
                "provider": "openai",
                "editable_paths": list(original_files.keys()),
                "context_paths": list(context_files.keys()),
                "generation_mode": "openai",
            },
        )
