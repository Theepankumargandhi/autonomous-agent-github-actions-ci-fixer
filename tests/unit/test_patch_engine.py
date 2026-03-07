from __future__ import annotations

from pathlib import Path

import pytest

from app.config import Settings
from app.core.types import DiagnosisResult, FailureAnalysis
from app.services.patch_engine import PatchEngine


def test_patch_engine_generates_safe_assertion_fix(temp_workspace: Path) -> None:
    repo = temp_workspace / "repo"
    (repo / "src").mkdir(parents=True)
    target = repo / "src" / "calculator.py"
    target.write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")

    engine = PatchEngine(Settings())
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
    engine = PatchEngine(Settings())
    with pytest.raises(ValueError):
        engine._ensure_path_is_safe(".env")
