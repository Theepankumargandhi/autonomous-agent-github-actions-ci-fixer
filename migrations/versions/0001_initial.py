"""Initial schema."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ci_runs",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("repository_full_name", sa.String(length=255), nullable=False),
        sa.Column("workflow_run_id", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("retry_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_retries", sa.Integer(), nullable=False, server_default="2"),
        sa.Column("head_sha", sa.String(length=64), nullable=True),
        sa.Column("branch", sa.String(length=255), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=False, server_default="0"),
        sa.Column("terminal_reason", sa.Text(), nullable=True),
        sa.Column("source_event", sa.JSON(), nullable=False),
        sa.Column("timeline", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_ci_runs_repository_full_name", "ci_runs", ["repository_full_name"])
    op.create_index("ix_ci_runs_status", "ci_runs", ["status"])
    op.create_index("ix_ci_runs_workflow_run_id", "ci_runs", ["workflow_run_id"])

    op.create_table(
        "ci_failures",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("run_id", sa.String(length=36), sa.ForeignKey("ci_runs.id", ondelete="CASCADE")),
        sa.Column("failure_class", sa.String(length=64), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("logs_excerpt", sa.Text(), nullable=False),
        sa.Column("logs_url", sa.String(length=512), nullable=True),
        sa.Column("diagnosis", sa.Text(), nullable=True),
        sa.Column("reproduced", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("metadata_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_ci_failures_failure_class", "ci_failures", ["failure_class"])
    op.create_index("ix_ci_failures_run_id", "ci_failures", ["run_id"])

    op.create_table(
        "patch_attempts",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("run_id", sa.String(length=36), sa.ForeignKey("ci_runs.id", ondelete="CASCADE")),
        sa.Column("patch_diff", sa.Text(), nullable=False),
        sa.Column("rationale", sa.Text(), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("model_name", sa.String(length=128), nullable=False),
        sa.Column("edited_paths", sa.JSON(), nullable=False),
        sa.Column("is_safe", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("metadata_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_patch_attempts_run_id", "patch_attempts", ["run_id"])

    op.create_table(
        "validation_results",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("run_id", sa.String(length=36), sa.ForeignKey("ci_runs.id", ondelete="CASCADE")),
        sa.Column(
            "patch_attempt_id",
            sa.Integer(),
            sa.ForeignKey("patch_attempts.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("lint_passed", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("tests_passed", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("exit_code", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("output", sa.Text(), nullable=False),
        sa.Column("duration_seconds", sa.Float(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_validation_results_run_id", "validation_results", ["run_id"])

    op.create_table(
        "pr_events",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("run_id", sa.String(length=36), sa.ForeignKey("ci_runs.id", ondelete="CASCADE")),
        sa.Column(
            "patch_attempt_id",
            sa.Integer(),
            sa.ForeignKey("patch_attempts.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("pr_number", sa.Integer(), nullable=True),
        sa.Column("pr_url", sa.String(length=512), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("bad_pr", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("payload_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_pr_events_run_id", "pr_events", ["run_id"])

    op.create_table(
        "escalations",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("run_id", sa.String(length=36), sa.ForeignKey("ci_runs.id", ondelete="CASCADE")),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("details", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_escalations_run_id", "escalations", ["run_id"])


def downgrade() -> None:
    op.drop_index("ix_escalations_run_id", table_name="escalations")
    op.drop_table("escalations")
    op.drop_index("ix_pr_events_run_id", table_name="pr_events")
    op.drop_table("pr_events")
    op.drop_index("ix_validation_results_run_id", table_name="validation_results")
    op.drop_table("validation_results")
    op.drop_index("ix_patch_attempts_run_id", table_name="patch_attempts")
    op.drop_table("patch_attempts")
    op.drop_index("ix_ci_failures_run_id", table_name="ci_failures")
    op.drop_index("ix_ci_failures_failure_class", table_name="ci_failures")
    op.drop_table("ci_failures")
    op.drop_index("ix_ci_runs_workflow_run_id", table_name="ci_runs")
    op.drop_index("ix_ci_runs_status", table_name="ci_runs")
    op.drop_index("ix_ci_runs_repository_full_name", table_name="ci_runs")
    op.drop_table("ci_runs")
