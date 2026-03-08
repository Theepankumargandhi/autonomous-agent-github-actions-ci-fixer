from __future__ import annotations

from dataclasses import dataclass

from langgraph.graph import END, START, StateGraph

from app.agents.diagnose_agent import DiagnoseAgent
from app.agents.escalate_agent import EscalateAgent
from app.agents.evaluation_agent import EvaluationAgent
from app.agents.ingest_agent import IngestAgent
from app.agents.patch_agent import PatchAgent
from app.agents.pr_agent import PRAgent
from app.agents.reproduce_agent import ReproduceAgent
from app.agents.triage_agent import TriageAgent
from app.agents.validate_agent import ValidateAgent
from app.db.repository import RunRepository
from app.graph.state import WorkflowState


@dataclass
class WorkflowContext:
    session_factory: object
    settings: object
    metrics: object
    github_client: object
    failure_classifier: object
    patch_engine: object
    repro_runner: object
    ci_context_resolver: object
    workspace_service: object


class WorkflowOrchestrator:
    def __init__(self, context: WorkflowContext):
        self.context = context
        self.graph = build_workflow(context)

    def process_event(self, payload: dict, run_id: str | None = None) -> WorkflowState:
        initial_state: WorkflowState = {
            "source_event": payload,
            "retry_count": 0,
            "max_retries": self.context.settings.max_retries,
            "confidence": 0.0,
            "status": "pending",
        }
        if run_id:
            initial_state["run_id"] = run_id
            with self.context.session_factory() as db:
                repository = RunRepository(db)
                run = repository.get_run(run_id)
                if run is None:
                    raise ValueError(f"Run {run_id} not found.")
                initial_state["retry_count"] = run.retry_count
                initial_state["max_retries"] = run.max_retries
                initial_state["status"] = run.status
        return self.graph.invoke(initial_state)

    def retry_run(self, run_id: str) -> WorkflowState:
        with self.context.session_factory() as db:
            repository = RunRepository(db)
            run = repository.get_run(run_id)
            if run is None:
                raise ValueError(f"Run {run_id} not found.")
            if run.retry_count >= run.max_retries:
                raise ValueError("Retry budget exhausted for this run.")
            payload = run.source_event
        return self.process_event(payload, run_id=run_id)


def build_workflow(context: WorkflowContext):
    workflow = StateGraph(WorkflowState)
    workflow.add_node("ingest_agent", IngestAgent(context))
    workflow.add_node("triage_agent", TriageAgent(context))
    workflow.add_node("diagnose_agent", DiagnoseAgent(context))
    workflow.add_node("reproduce_agent", ReproduceAgent(context))
    workflow.add_node("patch_agent", PatchAgent(context))
    workflow.add_node("validate_agent", ValidateAgent(context))
    workflow.add_node("evaluation_agent", EvaluationAgent(context))
    workflow.add_node("pr_agent", PRAgent(context))
    workflow.add_node("escalate_agent", EscalateAgent(context))
    workflow.add_node("close_run", _close_run(context))

    workflow.add_edge(START, "ingest_agent")
    workflow.add_edge("ingest_agent", "triage_agent")
    workflow.add_edge("triage_agent", "diagnose_agent")
    workflow.add_edge("diagnose_agent", "reproduce_agent")
    workflow.add_conditional_edges(
        "reproduce_agent",
        _route_after_reproduce,
        {"patch": "patch_agent", "escalate": "escalate_agent"},
    )
    workflow.add_conditional_edges(
        "patch_agent",
        _route_after_patch,
        {"validate": "validate_agent", "escalate": "escalate_agent"},
    )
    workflow.add_edge("validate_agent", "evaluation_agent")
    workflow.add_conditional_edges(
        "evaluation_agent",
        _route_after_evaluation,
        {"pr": "pr_agent", "retry": "diagnose_agent", "escalate": "escalate_agent"},
    )
    workflow.add_edge("pr_agent", "close_run")
    workflow.add_edge("escalate_agent", "close_run")
    workflow.add_edge("close_run", END)
    return workflow.compile()


def _route_after_reproduce(state: WorkflowState) -> str:
    reproduction = state.get("reproduction") or {}
    diagnosis = state.get("diagnosis") or {}
    if state.get("workspace_error"):
        state["escalation"] = {
            "reason": "workspace_checkout_failed",
            "details": state["workspace_error"],
        }
        return "escalate"
    if reproduction.get("reproduced"):
        return "patch"
    if diagnosis.get("confidence", 0.0) >= 0.9:
        return "patch"
    state["escalation"] = {
        "reason": "reproduction_failed",
        "details": "The failure could not be reproduced in the isolated runner.",
    }
    return "escalate"


def _route_after_patch(state: WorkflowState) -> str:
    patch = state.get("patch") or {}
    if patch.get("is_safe") and patch.get("diff"):
        return "validate"
    state["escalation"] = {
        "reason": "unsafe_patch",
        "details": "Patch generation failed guardrails or produced no diff.",
    }
    return "escalate"


def _route_after_evaluation(state: WorkflowState) -> str:
    return state.get("next_step", "escalate")


def _close_run(context: WorkflowContext):
    def close_run(state: WorkflowState) -> WorkflowState:
        terminal_reason = "pr_opened" if state.get("status") == "pr_opened" else "escalated"
        with context.session_factory() as db:
            repository = RunRepository(db)
            run = repository.get_run(state["run_id"])
            if run is None:
                raise ValueError("Run missing during close.")
            repository.close_run(run, terminal_reason)
            repository.commit()
        context.workspace_service.cleanup_workspace(state["run_id"])
        return {
            **state,
            "status": "closed",
            "terminal_decision": terminal_reason,
        }

    return close_run
