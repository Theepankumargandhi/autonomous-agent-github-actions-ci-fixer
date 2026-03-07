from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class CiRun(Base):
    __tablename__ = "ci_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    repository_full_name: Mapped[str] = mapped_column(String(255), index=True)
    workflow_run_id: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(32), default="pending", index=True)
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    max_retries: Mapped[int] = mapped_column(Integer, default=2)
    head_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    branch: Mapped[str | None] = mapped_column(String(255), nullable=True)
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    terminal_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_event: Mapped[dict] = mapped_column(JSON, default=dict)
    timeline: Mapped[list[dict]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    failures: Mapped[list["CiFailure"]] = relationship(back_populates="run", cascade="all, delete-orphan")
    patch_attempts: Mapped[list["PatchAttempt"]] = relationship(
        back_populates="run", cascade="all, delete-orphan"
    )
    validation_results: Mapped[list["ValidationResult"]] = relationship(
        back_populates="run", cascade="all, delete-orphan"
    )
    pr_events: Mapped[list["PrEvent"]] = relationship(back_populates="run", cascade="all, delete-orphan")
    escalations: Mapped[list["Escalation"]] = relationship(
        back_populates="run", cascade="all, delete-orphan"
    )


class CiFailure(Base):
    __tablename__ = "ci_failures"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("ci_runs.id", ondelete="CASCADE"), index=True)
    failure_class: Mapped[str] = mapped_column(String(64), index=True)
    summary: Mapped[str] = mapped_column(Text)
    logs_excerpt: Mapped[str] = mapped_column(Text)
    logs_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    diagnosis: Mapped[str | None] = mapped_column(Text, nullable=True)
    reproduced: Mapped[bool] = mapped_column(Boolean, default=False)
    metadata_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    run: Mapped[CiRun] = relationship(back_populates="failures")


class PatchAttempt(Base):
    __tablename__ = "patch_attempts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("ci_runs.id", ondelete="CASCADE"), index=True)
    patch_diff: Mapped[str] = mapped_column(Text)
    rationale: Mapped[str] = mapped_column(Text)
    confidence: Mapped[float] = mapped_column(Float)
    model_name: Mapped[str] = mapped_column(String(128))
    edited_paths: Mapped[list[str]] = mapped_column(JSON, default=list)
    is_safe: Mapped[bool] = mapped_column(Boolean, default=False)
    metadata_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    run: Mapped[CiRun] = relationship(back_populates="patch_attempts")


class ValidationResult(Base):
    __tablename__ = "validation_results"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("ci_runs.id", ondelete="CASCADE"), index=True)
    patch_attempt_id: Mapped[int | None] = mapped_column(
        ForeignKey("patch_attempts.id", ondelete="SET NULL"), nullable=True
    )
    lint_passed: Mapped[bool] = mapped_column(Boolean, default=False)
    tests_passed: Mapped[bool] = mapped_column(Boolean, default=False)
    exit_code: Mapped[int] = mapped_column(Integer, default=1)
    output: Mapped[str] = mapped_column(Text)
    duration_seconds: Mapped[float] = mapped_column(Float, default=0.0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    run: Mapped[CiRun] = relationship(back_populates="validation_results")


class PrEvent(Base):
    __tablename__ = "pr_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("ci_runs.id", ondelete="CASCADE"), index=True)
    patch_attempt_id: Mapped[int | None] = mapped_column(
        ForeignKey("patch_attempts.id", ondelete="SET NULL"), nullable=True
    )
    pr_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    pr_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="opened")
    bad_pr: Mapped[bool] = mapped_column(Boolean, default=False)
    payload_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    run: Mapped[CiRun] = relationship(back_populates="pr_events")


class Escalation(Base):
    __tablename__ = "escalations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("ci_runs.id", ondelete="CASCADE"), index=True)
    reason: Mapped[str] = mapped_column(Text)
    details: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    run: Mapped[CiRun] = relationship(back_populates="escalations")
