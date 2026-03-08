from __future__ import annotations

from pathlib import Path

import pytest

from app.config import Settings
from app.core.types import DiagnosisResult, FailureAnalysis, PatchCandidate, PatchEdit
from app.services.patch_engine import PatchEngine


def test_patch_engine_generates_safe_assertion_fix(temp_workspace: Path) -> None:
    repo = temp_workspace / "repo"
    (repo / "src").mkdir(parents=True)
    target = repo / "src" / "calculator.py"
    target.write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")

    engine = PatchEngine(Settings(patch_generation_mode="heuristic"))
    patch = engine.generate_patch(
        str(repo),
        FailureAnalysis(
            failure_class="test_assertion_failure",
            summary="Test failure",
            confidence=0.9,
            metadata={"assertion": "add(2, 3) == 5"},
        ),
        DiagnosisResult(
            summary="Replace the wrong arithmetic operator.",
            confidence=0.93,
            metadata={"suspect_file": "src/calculator.py", "suspect_line": 2, "function_name": "add"},
        ),
        logs="assert add(2, 3) == 5",
    )

    assert patch.is_safe is True
    assert "return a + b" in patch.edits[0].new_content
    assert patch.edits[0].path == "src/calculator.py"


def test_patch_engine_blocks_secret_paths() -> None:
    engine = PatchEngine(Settings(patch_generation_mode="heuristic"))
    with pytest.raises(ValueError):
        engine._ensure_path_is_safe(".env")


def test_patch_engine_uses_openai_patch_when_configured(temp_workspace: Path) -> None:
    repo = temp_workspace / "repo"
    (repo / "src").mkdir(parents=True)
    target = repo / "src" / "calculator.py"
    original = "def add(a, b):\n    return a - b\n"
    target.write_text(original, encoding="utf-8")

    class FakeOpenAIClient:
        def generate_patch(self, repo_path, failure_analysis, diagnosis, logs):
            return PatchCandidate(
                rationale="Use the correct arithmetic operator.",
                confidence=0.96,
                model_name="gpt-test",
                edits=[
                    PatchEdit(
                        path="src/calculator.py",
                        original_content=original,
                        new_content="def add(a, b):\n    return a + b\n",
                    )
                ],
                is_safe=False,
                metadata={"provider": "openai"},
            )

    engine = PatchEngine(
        Settings(
            patch_generation_mode="openai",
            openai_api_key="test-key",
            openai_model="gpt-test",
        ),
        openai_client=FakeOpenAIClient(),
    )

    patch = engine.generate_patch(
        str(repo),
        FailureAnalysis(
            failure_class="test_assertion_failure",
            summary="Test failure",
            confidence=0.9,
            metadata={"assertion": "add(2, 3) == 5"},
        ),
        DiagnosisResult(
            summary="The implementation likely uses the wrong arithmetic operator.",
            confidence=0.93,
            metadata={"suspect_file": "src/calculator.py", "suspect_line": 2, "function_name": "add"},
        ),
        logs="assert add(2, 3) == 5",
    )

    assert patch.is_safe is True
    assert patch.model_name == "gpt-test"
    assert patch.metadata["provider"] == "openai"
    assert patch.metadata["generation_mode"] == "openai"
    assert "return a + b" in patch.diff


def test_patch_engine_falls_back_to_heuristics_when_openai_fails(temp_workspace: Path) -> None:
    repo = temp_workspace / "repo"
    (repo / "src").mkdir(parents=True)
    target = repo / "src" / "calculator.py"
    target.write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")

    class BrokenOpenAIClient:
        def generate_patch(self, repo_path, failure_analysis, diagnosis, logs):
            raise ValueError("synthetic llm outage")

    engine = PatchEngine(
        Settings(
            patch_generation_mode="openai_with_fallback",
            openai_api_key="test-key",
            openai_model="gpt-test",
        ),
        openai_client=BrokenOpenAIClient(),
    )

    patch = engine.generate_patch(
        str(repo),
        FailureAnalysis(
            failure_class="test_assertion_failure",
            summary="Test failure",
            confidence=0.9,
            metadata={"assertion": "add(2, 3) == 5"},
        ),
        DiagnosisResult(
            summary="Replace the wrong arithmetic operator.",
            confidence=0.93,
            metadata={"suspect_file": "src/calculator.py", "suspect_line": 2, "function_name": "add"},
        ),
        logs="assert add(2, 3) == 5",
    )

    assert patch.is_safe is True
    assert patch.model_name == "heuristic-llm-v1"
    assert patch.metadata["generation_mode"] == "heuristic_fallback"
    assert patch.metadata["llm_error"] == "synthetic llm outage"
    assert "return a + b" in patch.edits[0].new_content
