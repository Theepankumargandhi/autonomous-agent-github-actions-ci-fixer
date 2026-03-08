from __future__ import annotations

from app.core.types import PatchCandidate, PullRequestResult
from app.db.repository import RunRepository
from app.graph.state import WorkflowState


class PRAgent:
    def __init__(self, context):
        self.context = context

    def __call__(self, state: WorkflowState) -> WorkflowState:
        patch = PatchCandidate.model_validate(state["patch"])
        branch_name = self._build_branch_name(state)
        ci_context = state.get("resolved_ci_context") or {}
        base_branch = ci_context.get("base_branch") or "main"

        self.context.workspace_service.apply_patch(state["repo_path"], patch)

        self.context.github_client.publish_patch_branch(
            state["repo_path"],
            branch_name=branch_name,
            commit_message=f"Fix CI failure for run {state['workflow_run_id']}",
            patch=patch,
        )
        pr = PullRequestResult.model_validate(
            self.context.github_client.create_pull_request(
                repo_full_name=state["repository_full_name"],
                title=f"Autofix CI failure for run {state['workflow_run_id']}",
                body=patch.rationale,
                head=branch_name,
                base=base_branch,
            )
        )
        self.context.metrics.record_pr_opened()

        with self.context.session_factory() as db:
            repository = RunRepository(db)
            run = repository.get_run(state["run_id"])
            if run is None:
                raise ValueError("Run missing during PR creation.")
            patch_attempt = repository.latest_patch_attempt(run)
            repository.append_timeline(
                run,
                "pr_opened",
                "Pull request opened.",
                {"pr_url": pr.pr_url, "branch": pr.branch_name},
            )
            repository.save_pr_event(
                run,
                patch_attempt_id=patch_attempt.id if patch_attempt else None,
                pr_number=pr.pr_number,
                pr_url=pr.pr_url,
                status=pr.status,
                payload=pr.payload,
                bad_pr=False,
            )
            repository.commit()

        return {
            **state,
            "status": "pr_opened",
            "pr": pr.model_dump(),
        }

    @staticmethod
    def _build_branch_name(state: WorkflowState) -> str:
        run_id = str(state["run_id"]).replace("-", "")[:8]
        return f"autofix/{state['workflow_run_id']}-{state['retry_count']}-{run_id}"
