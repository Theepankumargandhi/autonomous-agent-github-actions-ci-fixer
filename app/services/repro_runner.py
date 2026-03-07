from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any
from uuid import uuid4

from app.config import Settings
from app.core.types import PatchCandidate, ReproductionResult, ValidationReport


class ReproRunner:
    def __init__(self, settings: Settings, prefer_docker: bool = True, python_bin: str | None = None):
        self.settings = settings
        self.prefer_docker = prefer_docker
        self.python_bin = python_bin or sys.executable

    def reproduce(
        self, repo_path: str, commands: list[str], env: dict[str, str] | None = None
    ) -> ReproductionResult:
        started = time.perf_counter()
        output_lines = []
        exit_code = 0
        runner_mode = "docker" if self.prefer_docker else "local"

        for command in commands:
            completed = self._execute(Path(repo_path), command, env or {})
            output_lines.append(f"$ {command}\n{completed['output']}")
            exit_code = completed["exit_code"]
            runner_mode = completed["runner_mode"]
            if exit_code != 0:
                break

        duration = time.perf_counter() - started
        return ReproductionResult(
            reproduced=exit_code != 0,
            exit_code=exit_code,
            output="\n".join(output_lines),
            duration_seconds=duration,
            commands=commands,
            runner_mode=runner_mode,
        )

    def validate(
        self,
        repo_path: str,
        commands: list[str],
        patch: PatchCandidate,
        env: dict[str, str] | None = None,
    ) -> ValidationReport:
        started = time.perf_counter()
        lint_passed = False
        tests_passed = False
        output_lines: list[str] = []
        exit_code = 0
        runner_mode = "docker" if self.prefer_docker else "local"

        workspace_root = Path(".runner_workspaces")
        workspace_root.mkdir(parents=True, exist_ok=True)
        workspace = workspace_root / f"autonomous-ci-{uuid4().hex}"
        workspace.mkdir(parents=True, exist_ok=False)
        try:
            shutil.copytree(repo_path, workspace, dirs_exist_ok=True)
            self._apply_patch(workspace, patch)

            for index, command in enumerate(commands):
                completed = self._execute(workspace, command, env or {})
                output_lines.append(f"$ {command}\n{completed['output']}")
                exit_code = completed["exit_code"]
                runner_mode = completed["runner_mode"]
                if index == 0:
                    lint_passed = exit_code == 0
                elif index == 1:
                    tests_passed = exit_code == 0
                if exit_code != 0:
                    break

            if len(commands) == 1:
                tests_passed = exit_code == 0
            elif len(commands) > 1 and exit_code == 0:
                tests_passed = True
        finally:
            shutil.rmtree(workspace, ignore_errors=True)

        duration = time.perf_counter() - started
        return ValidationReport(
            lint_passed=lint_passed if commands else True,
            tests_passed=tests_passed,
            exit_code=exit_code,
            output="\n".join(output_lines),
            duration_seconds=duration,
            commands=commands,
            runner_mode=runner_mode,
        )

    def _apply_patch(self, workspace: Path, patch: PatchCandidate) -> None:
        for edit in patch.edits:
            target = workspace / edit.path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(edit.new_content, encoding="utf-8")

    def _execute(self, repo_path: Path, command: str, env: dict[str, str]) -> dict[str, Any]:
        if command == "internal:lint":
            return self._run_internal_lint(repo_path)

        if self.prefer_docker:
            try:
                return self._run_docker(repo_path, command, env)
            except Exception as exc:
                local = self._run_local(repo_path, command, env)
                local["output"] = f"Docker runner fallback: {exc}\n{local['output']}"
                return local

        return self._run_local(repo_path, command, env)

    def _run_docker(self, repo_path: Path, command: str, env: dict[str, str]) -> dict[str, Any]:
        docker_command = [
            "docker",
            "run",
            "--rm",
            "-v",
            f"{repo_path}:/workspace",
            "-w",
            "/workspace",
        ]
        for key, value in env.items():
            docker_command.extend(["-e", f"{key}={value}"])
        docker_command.extend([self.settings.runner_image, "sh", "-lc", command])
        completed = subprocess.run(
            docker_command,
            capture_output=True,
            text=True,
            check=False,
        )
        return {
            "exit_code": completed.returncode,
            "output": f"{completed.stdout}{completed.stderr}",
            "runner_mode": "docker",
        }

    def _run_local(self, repo_path: Path, command: str, env: dict[str, str]) -> dict[str, Any]:
        merged_env = os.environ.copy()
        merged_env.update(env)
        normalized_command = command
        if command.startswith("python "):
            normalized_command = command.replace("python", f'"{self.python_bin}"', 1)
        completed = subprocess.run(
            normalized_command,
            cwd=repo_path,
            env=merged_env,
            capture_output=True,
            text=True,
            shell=True,
            check=False,
        )
        return {
            "exit_code": completed.returncode,
            "output": f"{completed.stdout}{completed.stderr}",
            "runner_mode": "local",
        }

    def _run_internal_lint(self, repo_path: Path) -> dict[str, Any]:
        issues: list[str] = []
        for file_path in repo_path.rglob("*.py"):
            if any(part in {".git", "__pycache__", ".venv"} for part in file_path.parts):
                continue
            source = file_path.read_text(encoding="utf-8")
            for line_number, line in enumerate(source.splitlines(), start=1):
                if line.rstrip() != line:
                    issues.append(f"{file_path.relative_to(repo_path)}:{line_number}: trailing whitespace")
                if "\t" in line:
                    issues.append(f"{file_path.relative_to(repo_path)}:{line_number}: tab indentation")
            try:
                compile(source, str(file_path), "exec")
            except SyntaxError as exc:
                issues.append(
                    f"{file_path.relative_to(repo_path)}:{exc.lineno}: syntax error: {exc.msg}"
                )

        if issues:
            return {"exit_code": 1, "output": "\n".join(issues), "runner_mode": "internal"}
        return {"exit_code": 0, "output": "Internal lint checks passed.", "runner_mode": "internal"}
