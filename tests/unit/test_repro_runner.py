from __future__ import annotations

from app.config import Settings
from app.services.repro_runner import ReproRunner


def test_internal_lint_fails_on_trailing_whitespace(temp_workspace) -> None:
    file_path = temp_workspace / "bad.py"
    file_path.write_text("value = 1  \n", encoding="utf-8")

    runner = ReproRunner(Settings(), prefer_docker=False)
    result = runner._run_internal_lint(temp_workspace)

    assert result["exit_code"] == 1
    assert "trailing whitespace" in result["output"]
