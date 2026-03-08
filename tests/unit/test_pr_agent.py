from __future__ import annotations

from app.agents.pr_agent import PRAgent


def test_pr_agent_builds_unique_branch_name_from_run_context() -> None:
    branch_name = PRAgent._build_branch_name(
        {
            "run_id": "4294370c-c551-4cc4-b484-7c397a09af75",
            "workflow_run_id": "22810391966",
            "retry_count": 0,
        }
    )

    assert branch_name == "autofix/22810391966-0-4294370c"
