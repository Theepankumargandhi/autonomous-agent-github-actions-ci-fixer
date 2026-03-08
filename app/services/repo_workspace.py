from __future__ import annotations

import base64
import shutil
import subprocess
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from app.config import Settings
from app.core.types import PatchCandidate


class RepositoryWorkspaceService:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.workspace_root = Path(settings.runner_workspace_root)

    def prepare_workspace(
        self, run_id: str, retry_count: int, event: dict[str, Any]
    ) -> dict[str, Any]:
        attempt_root = self.workspace_root / run_id / f"retry-{retry_count}"
        if attempt_root.exists():
            shutil.rmtree(attempt_root, ignore_errors=True)
        repo_path = attempt_root / "repo"

        repository = event.get("repository", {})
        local_path = repository.get("local_path")
        if local_path:
            source_path = Path(local_path).resolve()
            if not source_path.exists():
                raise ValueError(f"Repository local_path does not exist: {source_path}")
            repo_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(source_path, repo_path)
            return {
                "repo_path": str(repo_path.resolve()),
                "workspace_root": str(attempt_root.resolve()),
                "workspace_mode": "local_copy",
                "clone_url": None,
            }

        clone_url = self._resolve_clone_url(event)
        if not clone_url:
            raise ValueError("No repository clone URL was available in the webhook payload.")

        repo_path.parent.mkdir(parents=True, exist_ok=True)

        self._run_git(
            [
                "clone",
                "--depth",
                "50",
                clone_url,
                str(repo_path),
            ],
            cwd=None,
            clone_url=clone_url,
        )

        workflow_run = event.get("workflow_run", {})
        head_sha = workflow_run.get("head_sha")
        head_branch = workflow_run.get("head_branch")
        if head_sha:
            self._run_git(["checkout", "--detach", str(head_sha)], cwd=repo_path, clone_url=clone_url)
        elif head_branch:
            self._run_git(["checkout", str(head_branch)], cwd=repo_path, clone_url=clone_url)

        return {
            "repo_path": str(repo_path.resolve()),
            "workspace_root": str(attempt_root.resolve()),
            "workspace_mode": "cloned",
            "clone_url": clone_url,
        }

    def cleanup_workspace(self, run_id: str) -> None:
        run_root = self.workspace_root / run_id
        if run_root.exists():
            shutil.rmtree(run_root, ignore_errors=True)

    def apply_patch(self, repo_path: str, patch: PatchCandidate) -> None:
        root = Path(repo_path)
        for edit in patch.edits:
            target = root / edit.path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(edit.new_content, encoding="utf-8")

    def _resolve_clone_url(self, event: dict[str, Any]) -> str | None:
        repository = event.get("repository", {})
        clone_url = repository.get("clone_url")
        if clone_url:
            return str(clone_url)
        if html_url := repository.get("html_url"):
            return f"{str(html_url).rstrip('/')}.git"
        if full_name := repository.get("full_name"):
            return f"https://github.com/{full_name}.git"
        return None

    def build_http_extra_header(self, clone_url: str | None) -> str | None:
        if not self.settings.github_token or not clone_url:
            return None
        parsed = urlparse(clone_url)
        if parsed.scheme not in {"http", "https"}:
            return None
        credentials = base64.b64encode(f"x-access-token:{self.settings.github_token}".encode("utf-8"))
        return f"AUTHORIZATION: basic {credentials.decode('utf-8')}"

    def _run_git(
        self,
        args: list[str],
        *,
        cwd: Path | None,
        clone_url: str | None,
    ) -> None:
        command = ["git"]
        if header := self.build_http_extra_header(clone_url):
            command.extend(["-c", f"http.extraHeader={header}"])
        command.extend(args)
        completed = subprocess.run(
            command,
            cwd=cwd,
            capture_output=True,
            text=True,
            check=False,
            timeout=self.settings.git_operation_timeout_seconds,
        )
        if completed.returncode != 0:
            raise RuntimeError(
                f"git {' '.join(args)} failed with code {completed.returncode}: {completed.stderr or completed.stdout}"
            )
