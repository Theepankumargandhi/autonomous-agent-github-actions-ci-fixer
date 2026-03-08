from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import httpx
import streamlit as st

from app.dashboard.utils import (
    KEY_METRICS,
    build_github_webhook_headers,
    build_run_option_label,
    build_workflow_run_option_label,
    encode_json_body,
    latest_item,
    parse_prometheus_metrics,
)


API_BASE_URL = os.environ.get("AUTONOMOUS_CI_API_BASE_URL", "http://localhost:8000")
PROMETHEUS_URL = os.environ.get("AUTONOMOUS_CI_PROMETHEUS_URL", "http://localhost:9090")
GRAFANA_URL = os.environ.get("AUTONOMOUS_CI_GRAFANA_URL", "http://localhost:3000")
WEBHOOK_SECRET = os.environ.get("AUTONOMOUS_CI_GITHUB_WEBHOOK_SECRET") or os.environ.get(
    "GITHUB_WEBHOOK_SECRET",
    "",
)
REQUEST_TIMEOUT_SECONDS = 15.0
DEMO_PAYLOAD_PATH = Path(__file__).parent / "demo" / "workflow_run_failed.json"


st.set_page_config(
    page_title="Autonomous CI Failure Fixer",
    page_icon="CI",
    layout="wide",
    initial_sidebar_state="expanded",
)


def inject_styles() -> None:
    st.markdown(
        """
        <style>
        .stApp {
            background:
                radial-gradient(circle at top left, rgba(255, 160, 84, 0.25), transparent 32%),
                radial-gradient(circle at top right, rgba(89, 122, 135, 0.18), transparent 24%),
                linear-gradient(180deg, #fbf8f2 0%, #f1ece1 100%);
        }
        [data-testid="stHeader"] {
            background: rgba(0, 0, 0, 0);
        }
        .hero-shell {
            padding: 1.4rem 1.6rem;
            border-radius: 18px;
            background: linear-gradient(135deg, #12212b 0%, #27404a 55%, #ab5e2c 100%);
            color: #f9f4ec;
            border: 1px solid rgba(255, 255, 255, 0.08);
            box-shadow: 0 24px 60px rgba(18, 33, 43, 0.22);
            margin-bottom: 1rem;
        }
        .hero-shell p {
            font-family: "Courier New", monospace;
            letter-spacing: 0.18em;
            text-transform: uppercase;
            font-size: 0.78rem;
            margin-bottom: 0.3rem;
            color: #ffd9b0;
        }
        .hero-shell h1 {
            font-family: Georgia, serif;
            font-size: 2.4rem;
            margin: 0;
            line-height: 1.05;
        }
        .hero-shell span {
            display: block;
            font-size: 1rem;
            margin-top: 0.5rem;
            color: #efe2d2;
        }
        div[data-testid="stMetric"] {
            background: rgba(255, 255, 255, 0.74);
            border: 1px solid rgba(18, 33, 43, 0.08);
            border-radius: 16px;
            padding: 0.9rem 1rem;
            box-shadow: 0 10px 22px rgba(18, 33, 43, 0.08);
        }
        .section-label {
            font-family: "Courier New", monospace;
            letter-spacing: 0.12em;
            text-transform: uppercase;
            color: #7f4a24;
            font-size: 0.72rem;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def api_url(base_url: str, path: str) -> str:
    return f"{base_url.rstrip('/')}{path}"


def get_json(
    base_url: str,
    path: str,
    *,
    params: dict[str, Any] | None = None,
) -> tuple[Any | None, str | None]:
    try:
        with httpx.Client(timeout=REQUEST_TIMEOUT_SECONDS) as client:
            response = client.get(api_url(base_url, path), params=params)
        response.raise_for_status()
        return response.json(), None
    except (httpx.HTTPError, ValueError) as exc:
        return None, str(exc)


def get_text(base_url: str, path: str) -> tuple[str | None, str | None]:
    try:
        with httpx.Client(timeout=REQUEST_TIMEOUT_SECONDS) as client:
            response = client.get(api_url(base_url, path))
        response.raise_for_status()
        return response.text, None
    except httpx.HTTPError as exc:
        return None, str(exc)


def post_json(
    base_url: str,
    path: str,
    *,
    json_payload: dict[str, Any] | None = None,
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[dict[str, Any] | None, str | None]:
    try:
        request_kwargs: dict[str, Any] = {"headers": headers}
        if body is not None:
            request_kwargs["content"] = body
        elif json_payload is not None:
            request_kwargs["json"] = json_payload
        with httpx.Client(timeout=REQUEST_TIMEOUT_SECONDS) as client:
            response = client.post(api_url(base_url, path), **request_kwargs)
        response.raise_for_status()
        return response.json(), None
    except (httpx.HTTPError, ValueError) as exc:
        return None, str(exc)


def load_demo_payload() -> dict[str, Any]:
    if DEMO_PAYLOAD_PATH.exists():
        return json.loads(DEMO_PAYLOAD_PATH.read_text(encoding="utf-8"))
    return {
        "action": "completed",
        "repository": {"full_name": "demo/calculator", "local_path": "demo/buggy_repo"},
        "workflow_run": {
            "id": 101,
            "name": "CI",
            "conclusion": "failure",
            "head_branch": "main",
            "head_sha": "abc123",
            "mock_logs": "FAILED tests/test_calculator.py::test_add - assert -1 == 5",
        },
        "ci_context": {
            "repro_commands": ["python -m pytest -q"],
            "validation_commands": ["internal:lint", "python -m pytest -q"],
            "base_branch": "main",
        },
    }


def trigger_demo_run(base_url: str) -> None:
    demo_payload = load_demo_payload()
    demo_body = encode_json_body(demo_payload)
    payload, error = post_json(
        base_url,
        "/webhook/github",
        body=demo_body,
        headers=build_github_webhook_headers("workflow_run", demo_body, WEBHOOK_SECRET),
    )
    if error:
        st.error(f"Demo workflow failed: {error}")
        return
    st.session_state["selected_run_id"] = payload["run_id"]
    st.success(
        "Demo workflow processed. "
        f"Run `{payload['run_id']}` ended as `{payload['terminal_reason']}`."
    )


def load_failed_runs(base_url: str, repository: str) -> None:
    repo_reference = repository.strip()
    if not repo_reference:
        st.error("Enter a GitHub repository URL or owner/repo before loading runs.")
        return

    payload, error = get_json(
        base_url,
        "/github/failed-runs",
        params={"repository": repo_reference, "limit": 15},
    )
    if error:
        st.error(f"Unable to load failed workflow runs: {error}")
        return

    st.session_state["manual_repo_reference"] = repo_reference
    st.session_state["manual_failed_runs"] = payload or []
    if payload:
        st.session_state["manual_selected_workflow_run_id"] = str(payload[0]["id"])
        st.success(f"Loaded {len(payload)} failed workflow runs for `{repo_reference}`.")
    else:
        st.info(f"No failed workflow runs were found for `{repo_reference}`.")


def trigger_manual_fix(base_url: str, repository: str, workflow_run_id: str) -> None:
    repo_reference = repository.strip()
    if not repo_reference or not workflow_run_id:
        st.error("Choose a repository and workflow run before attempting a fix.")
        return

    payload, error = post_json(
        base_url,
        "/runs/manual",
        json_payload={
            "repository": repo_reference,
            "workflow_run_id": workflow_run_id,
        },
    )
    if error:
        st.error(f"Manual fix attempt failed: {error}")
        return

    st.session_state["selected_run_id"] = payload["run_id"]
    st.success(
        "Manual fix run started. "
        f"Run `{payload['run_id']}` ended as `{payload['terminal_reason']}`."
    )


def retry_run(base_url: str, run_id: str) -> None:
    payload, error = post_json(base_url, f"/runs/{run_id}/retry")
    if error:
        st.error(f"Retry failed: {error}")
        return
    st.session_state["selected_run_id"] = payload["run_id"]
    st.success(
        "Retry submitted. "
        f"Run `{payload['run_id']}` is now `{payload['status']}`."
    )


def render_sidebar(base_url: str) -> str:
    st.sidebar.markdown("## Console Controls")
    selected_base_url = st.sidebar.text_input("API base URL", value=base_url)
    st.sidebar.markdown(
        f"[Prometheus]({PROMETHEUS_URL})  \n[Grafana]({GRAFANA_URL})",
        unsafe_allow_html=False,
    )
    st.sidebar.caption("Use the demo trigger to create a full mocked CI failure flow.")
    if st.sidebar.button("Trigger Demo Failure", use_container_width=True):
        trigger_demo_run(selected_base_url)
    st.sidebar.divider()
    st.sidebar.markdown("### Live GitHub Manual Fix")
    manual_repo = st.sidebar.text_input(
        "Repo URL or owner/repo",
        value=st.session_state.get("manual_repo_reference", ""),
        key="manual_repo_reference_input",
    )
    if manual_repo != st.session_state.get("manual_repo_reference", ""):
        st.session_state["manual_failed_runs"] = []
        st.session_state["manual_selected_workflow_run_id"] = ""
    if st.sidebar.button("Load Failed Runs", use_container_width=True):
        load_failed_runs(selected_base_url, manual_repo)

    manual_failed_runs = st.session_state.get("manual_failed_runs", [])
    if manual_failed_runs:
        workflow_run_ids = [str(run["id"]) for run in manual_failed_runs]
        selected_workflow_run_id = st.sidebar.selectbox(
            "Failed workflow run",
            options=workflow_run_ids,
            index=workflow_run_ids.index(
                st.session_state.get("manual_selected_workflow_run_id", workflow_run_ids[0])
            )
            if st.session_state.get("manual_selected_workflow_run_id") in workflow_run_ids
            else 0,
            key="manual_selected_workflow_run_id",
            format_func=lambda run_id: build_workflow_run_option_label(
                next(run for run in manual_failed_runs if str(run["id"]) == str(run_id))
            ),
        )
        selected_run = next(
            run for run in manual_failed_runs if str(run["id"]) == str(selected_workflow_run_id)
        )
        if selected_run.get("html_url"):
            st.sidebar.caption(f"Selected run: {selected_run['html_url']}")
        if st.sidebar.button("Attempt Fix", use_container_width=True):
            trigger_manual_fix(selected_base_url, manual_repo, selected_workflow_run_id)
    if st.sidebar.button("Refresh Dashboard", use_container_width=True):
        st.rerun()
    return selected_base_url


def render_status_row(base_url: str, metrics_text: str | None) -> None:
    health_payload, health_error = get_json(base_url, "/healthz")
    ready_payload, ready_error = get_json(base_url, "/readyz")
    parsed_metrics = parse_prometheus_metrics(metrics_text or "", KEY_METRICS)

    health_state = health_payload["status"] if health_payload else f"down ({health_error})"
    ready_state = ready_payload["status"] if ready_payload else f"down ({ready_error})"

    columns = st.columns(6)
    columns[0].metric("Health", health_state)
    columns[1].metric("Readiness", ready_state)
    columns[2].metric(
        "Auto-Fix Success",
        f"{parsed_metrics.get('autonomous_ci_auto_fix_success_rate', 0.0):.2%}",
    )
    columns[3].metric(
        "First Patch Pass",
        f"{parsed_metrics.get('autonomous_ci_first_patch_pass_rate', 0.0):.2%}",
    )
    columns[4].metric(
        "MTTR",
        f"{parsed_metrics.get('autonomous_ci_mean_time_to_recovery_minutes', 0.0):.2f} min",
    )
    columns[5].metric(
        "Escalation Rate",
        f"{parsed_metrics.get('autonomous_ci_escalation_rate', 0.0):.2%}",
    )

    secondary_columns = st.columns(2)
    secondary_columns[0].metric(
        "Bad PR Rate",
        f"{parsed_metrics.get('autonomous_ci_false_positive_pr_rate', 0.0):.2%}",
    )
    secondary_columns[1].metric(
        "Retries",
        f"{parsed_metrics.get('autonomous_ci_retry_total', 0.0):.0f}",
    )


def render_run_selector(run_summaries: list[dict[str, Any]]) -> str | None:
    if not run_summaries:
        st.info("No runs recorded yet. Trigger the demo flow from the sidebar to populate the console.")
        return None

    selected_run_id = st.session_state.get("selected_run_id")
    run_ids = [run["id"] for run in run_summaries]
    if selected_run_id not in run_ids:
        selected_run_id = run_ids[0]
        st.session_state["selected_run_id"] = selected_run_id

    selected_run_id = st.selectbox(
        "Recent runs",
        options=run_ids,
        index=run_ids.index(selected_run_id),
        key="selected_run_id_selector",
        format_func=lambda run_id: build_run_option_label(
            next(run for run in run_summaries if run["id"] == run_id)
        ),
    )
    st.session_state["selected_run_id"] = selected_run_id

    st.dataframe(
        [
            {
                "run_id": run["id"][:8],
                "repo": run["repository_full_name"],
                "status": run["status"],
                "terminal_reason": run["terminal_reason"] or "",
                "failure_class": run["failure_class"] or "",
                "confidence": f"{run['confidence']:.2f}",
                "retry_count": run["retry_count"],
                "patches": run["patch_attempt_count"],
                "validations": run["validation_count"],
                "prs": run["pr_count"],
                "escalations": run["escalation_count"],
                "updated_at": run["updated_at"],
            }
            for run in run_summaries
        ],
        hide_index=True,
        use_container_width=True,
    )
    return selected_run_id


def render_overview(run_payload: dict[str, Any], base_url: str) -> None:
    latest_patch = latest_item(run_payload["patch_attempts"])
    latest_validation = latest_item(run_payload["validation_results"])
    latest_pr = latest_item(run_payload["pr_events"])
    latest_escalation = latest_item(run_payload["escalations"])

    columns = st.columns(6)
    columns[0].metric("Run Status", run_payload["status"])
    columns[1].metric("Terminal Reason", run_payload["terminal_reason"] or "active")
    columns[2].metric("Confidence", f"{run_payload['confidence']:.2f}")
    columns[3].metric("Retries", f"{run_payload['retry_count']} / {run_payload['max_retries']}")
    columns[4].metric("Branch", run_payload["branch"] or "unknown")
    columns[5].metric("Workflow Run", str(run_payload["workflow_run_id"]))

    st.markdown('<p class="section-label">Manual Actions</p>', unsafe_allow_html=True)
    if st.button("Retry Selected Run", use_container_width=True):
        retry_run(base_url, run_payload["id"])

    highlight_columns = st.columns(4)
    highlight_columns[0].metric(
        "Latest Patch Confidence",
        f"{latest_patch['confidence']:.2f}" if latest_patch else "n/a",
    )
    highlight_columns[1].metric(
        "Latest Validation",
        (
            "lint + tests passed"
            if latest_validation and latest_validation["lint_passed"] and latest_validation["tests_passed"]
            else "not passed"
        ),
    )
    highlight_columns[2].metric("PR Events", str(len(run_payload["pr_events"])))
    highlight_columns[3].metric("Escalations", str(len(run_payload["escalations"])))

    if latest_pr and latest_pr.get("pr_url"):
        st.link_button("Open Latest PR", latest_pr["pr_url"], use_container_width=True)
    if latest_escalation:
        st.warning(f"Latest escalation: {latest_escalation['reason']}")

    st.json(
        {
            "repository": run_payload["repository_full_name"],
            "head_sha": run_payload["head_sha"],
            "created_at": run_payload["created_at"],
            "updated_at": run_payload["updated_at"],
            "completed_at": run_payload["completed_at"],
        },
        expanded=False,
    )


def render_failures(run_payload: dict[str, Any]) -> None:
    if not run_payload["failures"]:
        st.info("No failures recorded for this run.")
        return
    for failure in run_payload["failures"]:
        with st.expander(
            f"{failure['failure_class']} | reproduced={failure['reproduced']} | {failure['created_at']}",
            expanded=True,
        ):
            st.write(failure["summary"])
            if failure["diagnosis"]:
                st.caption(f"Diagnosis: {failure['diagnosis']}")
            st.code(failure["logs_excerpt"], language="text")
            if failure["metadata"]:
                st.json(failure["metadata"], expanded=False)


def render_patches(run_payload: dict[str, Any]) -> None:
    if not run_payload["patch_attempts"]:
        st.info("No patch attempts recorded for this run.")
        return
    for attempt in run_payload["patch_attempts"]:
        title = (
            f"patch #{attempt['id']} | confidence={attempt['confidence']:.2f} "
            f"| safe={attempt['is_safe']} | {attempt['created_at']}"
        )
        with st.expander(title, expanded=attempt == run_payload["patch_attempts"][-1]):
            st.write(attempt["rationale"])
            st.caption(f"Model: {attempt['model_name']}")
            st.write(f"Edited paths: {', '.join(attempt['edited_paths']) or 'none'}")
            st.code(attempt["patch_diff"], language="diff")
            if attempt["metadata"]:
                st.json(attempt["metadata"], expanded=False)


def render_validations(run_payload: dict[str, Any]) -> None:
    if not run_payload["validation_results"]:
        st.info("No validation results recorded for this run.")
        return
    for result in run_payload["validation_results"]:
        summary = (
            f"validation #{result['id']} | lint={result['lint_passed']} "
            f"| tests={result['tests_passed']} | exit={result['exit_code']}"
        )
        with st.expander(summary, expanded=result == run_payload["validation_results"][-1]):
            st.write(f"Duration: {result['duration_seconds']:.2f}s")
            st.code(result["output"], language="text")


def render_pr_events(run_payload: dict[str, Any]) -> None:
    if not run_payload["pr_events"]:
        st.info("No PR events recorded for this run.")
        return
    for event in run_payload["pr_events"]:
        with st.expander(
            f"pr #{event['pr_number'] or 'n/a'} | {event['status']} | {event['created_at']}",
            expanded=True,
        ):
            if event["pr_url"]:
                st.link_button("Open PR", event["pr_url"])
            st.write(f"Bad PR: {event['bad_pr']}")
            st.json(event["payload"], expanded=False)


def render_escalations(run_payload: dict[str, Any]) -> None:
    if not run_payload["escalations"]:
        st.info("No escalations recorded for this run.")
        return
    for escalation in run_payload["escalations"]:
        with st.expander(f"{escalation['reason']} | {escalation['created_at']}", expanded=True):
            st.write(escalation["details"])


def main() -> None:
    inject_styles()
    st.markdown(
        """
        <div class="hero-shell">
            <p>Operations Console</p>
            <h1>Autonomous CI Failure Fixer</h1>
            <span>Inspect every state transition from failed GitHub Actions webhook to patch,
            validation, PR, or escalation.</span>
        </div>
        """,
        unsafe_allow_html=True,
    )

    base_url = render_sidebar(API_BASE_URL)

    metrics_text, metrics_error = get_text(base_url, "/metrics")
    if metrics_error:
        st.warning(f"Metrics are temporarily unavailable: {metrics_error}")
    render_status_row(base_url, metrics_text)

    st.markdown('<p class="section-label">Run Index</p>', unsafe_allow_html=True)
    run_summaries, runs_error = get_json(base_url, "/runs?limit=25")
    if runs_error:
        st.error(f"Unable to fetch run summaries: {runs_error}")
        return

    selected_run_id = render_run_selector(run_summaries)
    if not selected_run_id:
        return

    run_payload, run_error = get_json(base_url, f"/runs/{selected_run_id}")
    if run_error:
        st.error(f"Unable to fetch run details: {run_error}")
        return

    overview_tab, timeline_tab, failure_tab, patch_tab, validation_tab, pr_tab, escalation_tab, raw_tab = (
        st.tabs(
            [
                "Overview",
                "Timeline",
                "Failures",
                "Patches",
                "Validation",
                "PRs",
                "Escalations",
                "Raw JSON",
            ]
        )
    )

    with overview_tab:
        render_overview(run_payload, base_url)
    with timeline_tab:
        st.dataframe(run_payload["timeline"], hide_index=True, use_container_width=True)
    with failure_tab:
        render_failures(run_payload)
    with patch_tab:
        render_patches(run_payload)
    with validation_tab:
        render_validations(run_payload)
    with pr_tab:
        render_pr_events(run_payload)
    with escalation_tab:
        render_escalations(run_payload)
    with raw_tab:
        st.json(run_payload, expanded=False)


if __name__ == "__main__":
    main()
