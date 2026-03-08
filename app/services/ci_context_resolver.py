from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

from app.config import Settings


class CIContextResolver:
    def __init__(self, settings: Settings):
        self.settings = settings

    def resolve(self, event: dict[str, Any], repo_path: str | None) -> dict[str, Any]:
        explicit = dict(event.get("ci_context") or {})
        base_branch = (
            explicit.get("base_branch")
            or event.get("repository", {}).get("default_branch")
            or event.get("workflow_run", {}).get("head_branch")
            or "main"
        )

        if explicit.get("repro_commands") and explicit.get("validation_commands"):
            return {
                "setup_commands": explicit.get("setup_commands") or [],
                "repro_commands": explicit["repro_commands"],
                "validation_commands": explicit["validation_commands"],
                "env": explicit.get("env") or {},
                "base_branch": base_branch,
                "mode": "explicit",
            }

        inferred = self._infer_from_repository(Path(repo_path) if repo_path else None)
        return {
            "setup_commands": explicit.get("setup_commands") or inferred["setup_commands"],
            "repro_commands": explicit.get("repro_commands") or inferred["repro_commands"],
            "validation_commands": explicit.get("validation_commands") or inferred["validation_commands"],
            "env": explicit.get("env") or {},
            "base_branch": base_branch,
            "mode": "inferred",
        }

    def _infer_from_repository(self, repo_path: Path | None) -> dict[str, list[str]]:
        if repo_path is None or not repo_path.exists():
            return {
                "setup_commands": [],
                "repro_commands": list(self.settings.default_repro_commands),
                "validation_commands": list(self.settings.default_validation_commands),
            }

        pyproject = self._load_pyproject(repo_path)
        setup_commands = self._infer_setup_commands(repo_path, pyproject)
        test_command = self._infer_test_command(repo_path, pyproject)
        lint_command = self._infer_lint_command(repo_path, pyproject)
        validation_commands = [lint_command, test_command] if lint_command else [test_command]
        return {
            "setup_commands": setup_commands,
            "repro_commands": [test_command],
            "validation_commands": validation_commands,
        }

    @staticmethod
    def _load_pyproject(repo_path: Path) -> dict[str, Any]:
        pyproject_path = repo_path / "pyproject.toml"
        if not pyproject_path.exists():
            return {}
        try:
            return tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
        except (OSError, tomllib.TOMLDecodeError):
            return {}

    @staticmethod
    def _infer_setup_commands(repo_path: Path, pyproject: dict[str, Any]) -> list[str]:
        commands: list[str] = []
        requirements = repo_path / "requirements.txt"
        requirements_dev = repo_path / "requirements-dev.txt"
        if requirements.exists():
            commands.append("python -m pip install -r requirements.txt")
        if requirements_dev.exists():
            commands.append("python -m pip install -r requirements-dev.txt")
        if (repo_path / "pyproject.toml").exists() or (repo_path / "setup.py").exists():
            commands.append("python -m pip install -e .")
        if not commands and (repo_path / "Pipfile").exists():
            commands.append("python -m pip install pipenv && pipenv install --dev")
        return commands

    def _infer_test_command(self, repo_path: Path, pyproject: dict[str, Any]) -> str:
        dependencies = self._dependency_text(pyproject)
        if (
            (repo_path / "pytest.ini").exists()
            or "pytest" in dependencies
            or "pytest" in pyproject.get("tool", {})
            or (repo_path / "tests").exists()
        ):
            return "python -m pytest -q"
        return "python -m unittest discover"

    def _infer_lint_command(self, repo_path: Path, pyproject: dict[str, Any]) -> str:
        dependencies = self._dependency_text(pyproject)
        if (repo_path / "ruff.toml").exists() or (repo_path / ".ruff.toml").exists() or "ruff" in dependencies:
            return "python -m ruff check ."
        if (repo_path / ".flake8").exists() or "flake8" in dependencies:
            return "python -m flake8 ."
        return "internal:lint"

    @staticmethod
    def _dependency_text(pyproject: dict[str, Any]) -> str:
        project = pyproject.get("project") or {}
        dependencies = project.get("dependencies") or []
        optional = project.get("optional-dependencies") or {}
        flattened = list(dependencies)
        for group in optional.values():
            flattened.extend(group)
        return " ".join(str(item).lower() for item in flattened)
