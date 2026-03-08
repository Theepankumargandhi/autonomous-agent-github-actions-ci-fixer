from __future__ import annotations

from pathlib import Path


def test_demo_buggy_repo_remains_intentionally_broken() -> None:
    calculator = Path("demo/buggy_repo/src/calculator.py")

    content = calculator.read_text(encoding="utf-8")

    assert "return a - b" in content
    assert "return a + b" not in content
