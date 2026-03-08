from __future__ import annotations

from pathlib import Path

from app.config import Settings
from app.core.types import PatchCandidate, PatchEdit
from app.services.github_client import GitHubRestClient
from app.services.repo_workspace import RepositoryWorkspaceService


def test_workspace_service_clones_remote_repo(monkeypatch, temp_workspace) -> None:
    service = RepositoryWorkspaceService(Settings(runner_workspace_root=str(temp_workspace / "workspaces")))
    executed: list[tuple[list[str], Path | None, str | None]] = []

    def fake_run_git(args: list[str], *, cwd: Path | None, clone_url: str | None) -> None:
        executed.append((args, cwd, clone_url))
        if args[0] == "clone":
            Path(args[-1]).mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr(service, "_run_git", fake_run_git)

    prepared = service.prepare_workspace(
        "run-123",
        0,
        {
            "repository": {
                "full_name": "demo/calculator",
                "clone_url": "https://github.com/demo/calculator.git",
            },
            "workflow_run": {
                "head_sha": "abc123",
                "head_branch": "main",
            },
        },
    )

    assert executed[0][0][:3] == ["clone", "--depth", "50"]
    assert executed[0][2] == "https://github.com/demo/calculator.git"
    assert executed[1][0] == ["checkout", "--detach", "abc123"]
    assert prepared["workspace_mode"] == "cloned"
    assert prepared["repo_path"].endswith("repo")
    service.cleanup_workspace("run-123")
    assert not (temp_workspace / "workspaces" / "run-123").exists()


def test_workspace_service_copies_local_repo_path_to_disposable_workspace(temp_workspace) -> None:
    source_repo = temp_workspace / "source"
    (source_repo / "src").mkdir(parents=True)
    calculator = source_repo / "src" / "calculator.py"
    calculator.write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")

    service = RepositoryWorkspaceService(Settings(runner_workspace_root=str(temp_workspace / "workspaces")))

    prepared = service.prepare_workspace(
        "run-local",
        0,
        {
            "repository": {
                "full_name": "demo/calculator",
                "local_path": str(source_repo),
            },
            "workflow_run": {
                "head_branch": "main",
            },
        },
    )

    copied_repo = Path(prepared["repo_path"])
    copied_file = copied_repo / "src" / "calculator.py"
    copied_file.write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")

    assert prepared["workspace_mode"] == "local_copy"
    assert copied_repo != source_repo
    assert calculator.read_text(encoding="utf-8").endswith("return a - b\n")
    service.cleanup_workspace("run-local")
    assert not (temp_workspace / "workspaces" / "run-local").exists()


def test_workspace_service_applies_patch_edits(temp_workspace) -> None:
    repo_path = temp_workspace / "repo"
    repo_path.mkdir(parents=True, exist_ok=True)
    patch = PatchCandidate(
        diff="",
        rationale="Fix arithmetic operator",
        confidence=0.93,
        model_name="heuristic-llm-v1",
        edits=[
            PatchEdit(
                path="src/calculator.py",
                original_content="def add(a: int, b: int) -> int:\n    return a - b\n",
                new_content="def add(a: int, b: int) -> int:\n    return a + b\n",
            )
        ],
        is_safe=True,
        metadata={},
    )
    service = RepositoryWorkspaceService(Settings())
    service.apply_patch(str(repo_path), patch)

    assert (repo_path / "src" / "calculator.py").read_text(encoding="utf-8").endswith("return a + b\n")


def test_github_rest_client_can_push_branch_to_remote(monkeypatch, temp_workspace) -> None:
    repo_path = temp_workspace / "repo"
    repo_path.mkdir(parents=True, exist_ok=True)
    patch = PatchCandidate(
        diff="",
        rationale="Fix arithmetic operator",
        confidence=0.93,
        model_name="heuristic-llm-v1",
        edits=[
            PatchEdit(
                path="src/calculator.py",
                original_content="def add(a: int, b: int) -> int:\n    return a - b\n",
                new_content="def add(a: int, b: int) -> int:\n    return a + b\n",
            )
        ],
        is_safe=True,
        metadata={},
    )
    executed: list[tuple[list[str], str | None]] = []

    client = GitHubRestClient(
        Settings(
            github_token="test-token",
            git_author_name="Test Bot",
            git_author_email="test-bot@example.com",
        )
    )
    monkeypatch.setattr(client, "_remote_origin_url", lambda repo: "https://github.com/demo/calculator.git")
    monkeypatch.setattr(
        client,
        "_run_git",
        lambda repo, args, clone_url: executed.append((args, clone_url)),
    )
    branch_name = client.publish_patch_branch(
        str(repo_path),
        branch_name="autofix/101-0",
        commit_message="Fix CI failure for run 101",
        patch=patch,
    )

    assert branch_name == "autofix/101-0"
    assert executed == [
        (["config", "user.name", "Test Bot"], None),
        (["config", "user.email", "test-bot@example.com"], None),
        (["checkout", "-b", "autofix/101-0"], None),
        (["add", "src/calculator.py"], None),
        (["commit", "-m", "Fix CI failure for run 101"], None),
        (["push", "origin", "autofix/101-0"], "https://github.com/demo/calculator.git"),
    ]
