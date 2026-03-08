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
        self,
        repo_path: str,
        commands: list[str],
        env: dict[str, str] | None = None,
        setup_commands: list[str] | None = None,
    ) -> ReproductionResult:
        started = time.perf_counter()
        completed_steps = self._execute_sequence(
            Path(repo_path),
            setup_commands or [],
            commands,
            env or {},
        )
        output_lines = [f"$ {step['command']}\n{step['output']}" for step in completed_steps]
        exit_code = completed_steps[-1]["exit_code"] if completed_steps else 0
        runner_mode = completed_steps[-1]["runner_mode"] if completed_steps else "unknown"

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
        setup_commands: list[str] | None = None,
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

            validation_steps = self._execute_sequence(
                workspace,
                setup_commands or [],
                commands,
                env or {},
            )
            output_lines.extend(f"$ {step['command']}\n{step['output']}" for step in validation_steps)
            exit_code = validation_steps[-1]["exit_code"] if validation_steps else 0
            runner_mode = validation_steps[-1]["runner_mode"] if validation_steps else "unknown"

            completed_validation_steps = [
                step for step in validation_steps if step.get("phase") == "command"
            ]
            if completed_validation_steps:
                lint_passed = completed_validation_steps[0]["exit_code"] == 0
            if len(completed_validation_steps) > 1:
                tests_passed = completed_validation_steps[1]["exit_code"] == 0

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

    def _execute_sequence(
        self,
        repo_path: Path,
        setup_commands: list[str],
        commands: list[str],
        env: dict[str, str],
    ) -> list[dict[str, Any]]:
        command_plan = [("command", command) for command in commands]
        local_plan = [("setup", command) for command in setup_commands] + command_plan
        if not local_plan:
            return []
        if not self.prefer_docker:
            return self._execute_sequence_local(repo_path, local_plan, env)
        try:
            return self._execute_sequence_docker(repo_path, setup_commands, command_plan, env)
        except Exception as exc:
            local_steps = self._execute_sequence_local(repo_path, local_plan, env)
            if local_steps:
                local_steps[0]["output"] = f"Docker runner fallback: {exc}\n{local_steps[0]['output']}"
            return local_steps

    def _execute_sequence_local(
        self,
        repo_path: Path,
        plan: list[tuple[str, str]],
        env: dict[str, str],
    ) -> list[dict[str, Any]]:
        steps: list[dict[str, Any]] = []
        for phase, command in plan:
            completed = self._execute(repo_path, command, env)
            steps.append({**completed, "command": command, "phase": phase})
            if completed["exit_code"] != 0:
                break
        return steps

    def _execute_sequence_docker(
        self,
        repo_path: Path,
        setup_commands: list[str],
        plan: list[tuple[str, str]],
        env: dict[str, str],
    ) -> list[dict[str, Any]]:
        steps: list[dict[str, Any]] = []
        shell_block: list[tuple[str, str]] = []

        for phase, command in plan:
            if command == "internal:lint":
                if shell_block:
                    block = [("setup", setup_command) for setup_command in setup_commands] + shell_block
                    steps.extend(self._run_docker_block(repo_path, block, env))
                    if steps and steps[-1]["exit_code"] != 0:
                        return steps
                    shell_block = []
                completed = self._run_internal_lint(repo_path)
                steps.append({**completed, "command": command, "phase": phase})
                if completed["exit_code"] != 0:
                    return steps
            else:
                shell_block.append((phase, command))

        if shell_block:
            block = [("setup", setup_command) for setup_command in setup_commands] + shell_block
            steps.extend(self._run_docker_block(repo_path, block, env))
        return steps

    def _run_docker_block(
        self,
        repo_path: Path,
        commands: list[tuple[str, str]],
        env: dict[str, str],
    ) -> list[dict[str, Any]]:
        rendered_commands = []
        for _, command in commands:
            escaped = command.replace("'", "'\"'\"'")
            rendered_commands.append(f"printf '$ {escaped}\\n'")
            rendered_commands.append(command)
        script = "set -e\n" + "\n".join(rendered_commands)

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
        docker_command.extend([self.settings.runner_image, "sh", "-lc", script])
        completed = subprocess.run(
            docker_command,
            capture_output=True,
            text=True,
            check=False,
        )

        output = f"{completed.stdout}{completed.stderr}"
        step_outputs = self._split_block_output(output, [command for _, command in commands])
        results: list[dict[str, Any]] = []
        for index, (phase, command) in enumerate(commands):
            step_exit_code = 0
            if completed.returncode != 0 and index == len(step_outputs) - 1:
                step_exit_code = completed.returncode
            results.append(
                {
                    "command": command,
                    "phase": phase,
                    "exit_code": step_exit_code,
                    "output": step_outputs[index],
                    "runner_mode": "docker",
                }
            )
            if step_exit_code != 0:
                break
        return results

    @staticmethod
    def _split_block_output(output: str, commands: list[str]) -> list[str]:
        if not commands:
            return []
        markers = [f"$ {command}" for command in commands]
        positions: list[int] = []
        cursor = 0
        for marker in markers:
            position = output.find(marker, cursor)
            if position == -1:
                break
            positions.append(position)
            cursor = position + len(marker)

        if len(positions) != len(commands):
            return [output if index == len(commands) - 1 else "" for index in range(len(commands))]

        chunks: list[str] = []
        for index, marker in enumerate(markers):
            start = positions[index] + len(marker)
            end = positions[index + 1] if index + 1 < len(positions) else len(output)
            chunks.append(output[start:end].strip())
        return chunks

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
