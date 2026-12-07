"""Subsection D: Playwright test execution history and explainable failure diagnostics."""

from pathlib import Path

import streamlit as st

from services.execution_diagnosis_service import label_ai_diagnosis
from src.database.repository import list_test_execution_results
from src.models.schemas import Project, TestExecutionRecord
from src.ui.components import render_empty_card, render_metric_grid


def _render_failure_diagnostics(record: TestExecutionRecord) -> None:
    """Render one failed/error execution with progressive disclosure.

    Level 1: category, failed step, expected vs actual, suspected root cause.
    Level 2 (collapsed): full stack trace and raw runner output.
    """
    if record.execution_status == "Passed":
        if record.stdout_summary:
            with st.expander("Runner Output", expanded=False):
                st.code(record.stdout_summary, language="text")
        return

    if record.execution_status == "Skipped":
        st.info(
            "This test was skipped by the pytest runner (unmet precondition or nothing "
            "was collected). Nothing failed, but coverage for this scenario is missing."
        )
        if record.recommended_action:
            st.caption(f"Recommended action: {record.recommended_action}")
        return

    # --- Level 1: quick diagnostic summary ---
    if record.failure_category:
        st.markdown(f"**Failure Category:** `{record.failure_category}`")
    if record.failed_step:
        st.markdown("**Failed Step / Assertion**")
        st.code(record.failed_step, language="python")
    if record.expected_result or record.actual_result:
        ev_col, av_col = st.columns(2, gap="medium")
        with ev_col:
            st.markdown("**Expected**")
            st.code(record.expected_result or "(not captured)", language="text")
        with av_col:
            st.markdown("**Received / Actual**")
            st.code(record.actual_result or "(not captured)", language="text")
    if record.likely_root_cause:
        st.info(
            f"{record.likely_root_cause}\n\n"
            f"**Recommended action:** {record.recommended_action}"
        )
        st.caption(
            "The root cause above is a deterministic, rule-based hypothesis derived from the "
            "runner output — it is not a confirmed fact. Observed evidence is shown below."
        )

    # --- AI-generated diagnosis, clearly separated and labelled ---
    if record.ai_diagnosis:
        st.warning(label_ai_diagnosis(record.ai_diagnosis))

    # --- Level 2: raw evidence, collapsed by default ---
    if record.error_message:
        with st.expander("Error Message (observed)", expanded=False):
            st.code(record.error_message, language="text")
    if record.stack_trace:
        with st.expander("Stack Trace (observed)", expanded=False):
            st.code(record.stack_trace, language="text")
    if record.stdout_summary:
        with st.expander("Runner Output (observed)", expanded=False):
            st.code(record.stdout_summary, language="text")


def render_execution_results_tab(selected_project: Project, db_path: Path) -> None:
    """Render execution KPIs, history table, and explainable failure diagnostics."""
    st.markdown(
        '<div class="sf-section-title">Test Execution Results</div>',
        unsafe_allow_html=True,
    )

    history: list[TestExecutionRecord] = list_test_execution_results(
        project_id=selected_project.id,
        db_path=db_path,
    )

    if not history:
        render_empty_card(
            "No browser test executions recorded yet. Approve generated Playwright tests in Generated Playwright Tests and click Execute Approved Playwright Tests."
        )
        return

    passed_runs = sum(1 for h in history if h.execution_status == "Passed")
    failed_runs = sum(1 for h in history if h.execution_status == "Failed")
    error_runs = sum(
        1 for h in history if h.execution_status in ("Error", "Timeout")
    )
    skipped_runs = sum(1 for h in history if h.execution_status == "Skipped")
    avg_duration = round(sum(h.duration_ms for h in history) / len(history))

    render_metric_grid(
        [
            ("Total Runs", str(len(history)), "Execution history"),
            ("Passed", str(passed_runs), "Verified assertions"),
            ("Failed", str(failed_runs), "Requires inspection"),
            ("Error / Timeout", str(error_runs), "Runner or environment"),
            ("Skipped", str(skipped_runs), "Precondition unmet"),
            ("Avg Duration", f"{avg_duration} ms", "Per test execution"),
        ]
    )

    st.markdown("<div style='height: 0.75rem;'></div>", unsafe_allow_html=True)

    history_rows = [
        {
            "Test ID": h.test_id,
            "Requirement ID": h.requirement_id,
            "Scenario ID": h.scenario_id,
            "Status": h.execution_status,
            "Failure Category": h.failure_category if h.execution_status != "Passed" else "",
            "Duration (ms)": h.duration_ms,
            "Target": h.target_url,
            "Executed At": h.executed_at,
        }
        for h in history
    ]
    st.dataframe(history_rows, width="stretch", hide_index=True)

    for h in history:
        category_suffix = f" · {h.failure_category}" if h.failure_category else ""
        header = (
            f"{h.test_id} | Scn: {h.scenario_id} — {h.execution_status}{category_suffix} "
            f"({h.duration_ms} ms) · {h.executed_at}"
        )
        with st.expander(header, expanded=(h.execution_status not in ("Passed", "Skipped"))):
            st.markdown(
                f"**Requirement ID:** `{h.requirement_id}` &nbsp;|&nbsp; "
                f"**Scenario ID:** `{h.scenario_id}` &nbsp;|&nbsp; "
                f"**Status:** {h.execution_status} &nbsp;|&nbsp; "
                f"**Target URL:** `{h.target_url}`"
            )
            _render_failure_diagnostics(h)
