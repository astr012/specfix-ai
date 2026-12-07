"""T9: Visual Traceability Explorer — Requirement → Criteria → Gherkin → Playwright → Execution."""

from html import escape
from pathlib import Path

import streamlit as st

from services.traceability_service import (
    GAP_FILTERS,
    RequirementTraceGraph,
    StageCoverage,
    build_traceability_graphs,
    compute_stage_coverage,
    executions_for_test,
    filter_graphs,
    linked_scenario_for_test,
    scenario_links_to_criterion,
)
from src.config import DEFAULT_DB_PATH
from src.database.repository import list_projects
from src.models.schemas import Project, TestExecutionRecord
from src.ui.components import (
    render_empty_card,
    render_metric_grid,
    render_page_header,
    select_workspace_project,
)

_STAGE_BADGE_COLORS = {
    "complete": "#34A853",
    "partial": "#F9AB00",
    "missing": "#EA4335",
    "blocked": "#A142F4",
}


def _stage_chip(label: str, count: int, state: str, caption: str) -> str:
    """Render one pipeline stage chip with a state-colored dot and count."""
    color = _STAGE_BADGE_COLORS[state]
    return (
        f'<div class="sf-card" style="padding:0.6rem 0.75rem; margin:0;">'
        f'<div style="font-size:0.68rem; color:#86868B; text-transform:uppercase; '
        f'letter-spacing:0.05em;">{escape(label)}</div>'
        f'<div style="display:flex; align-items:center; gap:0.4rem; margin-top:0.2rem;">'
        f'<span style="width:0.55rem; height:0.55rem; border-radius:50%; '
        f'background:{color}; display:inline-block;"></span>'
        f'<span style="font-weight:600; font-size:1.05rem;">{count}</span>'
        f'<span style="font-size:0.72rem; color:#86868B;">{escape(caption)}</span>'
        f"</div></div>"
    )


def _arrow() -> str:
    return (
        '<div style="display:flex; align-items:center; justify-content:center; '
        'color:#C7C7CC; font-size:1.1rem; padding:0 0.15rem;">→</div>'
    )


def _render_pipeline_row(graph: RequirementTraceGraph) -> None:
    """Render the five-stage chain for one requirement with state-colored chips."""
    latest = graph.latest_execution_status
    exec_state = (
        "complete" if latest == "Passed"
        else "missing" if latest in ("Failed", "Error", "Timeout")
        else "partial" if latest == "Skipped"
        else "missing"
    )
    approved_crits = sum(1 for c in graph.criteria if c.status == "Approved")

    crit_state = (
        "complete" if approved_crits and approved_crits == len(graph.criteria)
        else "partial" if graph.criteria
        else "missing"
    )
    if graph.orphan_scenarios:
        scn_state = "partial" if graph.scenarios else "missing"
    else:
        scn_state = "complete" if graph.scenarios and all(
            s.status == "Approved" for s in graph.scenarios
        ) else "partial" if graph.scenarios else "missing"
    if graph.orphan_tests:
        test_state = "partial" if graph.tests else "missing"
    else:
        test_state = "complete" if graph.tests else "missing"

    cols = st.columns([1.1, 0.35, 1.1, 0.35, 1.1, 0.35, 1.15])
    with cols[0]:
        st.markdown(
            _stage_chip(
                "Requirement", 1,
                "complete" if graph.spec_ready else "blocked",
                graph.requirement.analysis_status,
            ),
            unsafe_allow_html=True,
        )
    with cols[1]:
        st.markdown(_arrow(), unsafe_allow_html=True)
    with cols[2]:
        st.markdown(
            _stage_chip("Acceptance Criteria", len(graph.criteria), crit_state,
                        f"{approved_crits} approved"),
            unsafe_allow_html=True,
        )
    with cols[3]:
        st.markdown(_arrow(), unsafe_allow_html=True)
    with cols[4]:
        st.markdown(
            _stage_chip("Gherkin Scenarios", len(graph.scenarios), scn_state,
                        f"{sum(1 for s in graph.scenarios if s.status == 'Approved')} approved"),
            unsafe_allow_html=True,
        )
    with cols[5]:
        st.markdown(_arrow(), unsafe_allow_html=True)
    with cols[6]:
        st.markdown(
            _stage_chip("Playwright Tests", len(graph.tests), test_state,
                        f"{sum(1 for t in graph.tests if t.status == 'Approved')} approved"),
            unsafe_allow_html=True,
        )

    exec_cols = st.columns([1.1, 0.35, 1.1, 0.35, 2.1])
    with exec_cols[0]:
        pass
    with exec_cols[1]:
        pass
    with exec_cols[2]:
        st.markdown(_arrow(), unsafe_allow_html=True)
    with exec_cols[3]:
        st.markdown(_arrow(), unsafe_allow_html=True)
    with exec_cols[4]:
        passed = sum(1 for e in graph.executions if e.execution_status == "Passed")
        st.markdown(
            _stage_chip("Executions", len(graph.executions), exec_state,
                        f"{passed} passed · latest {latest}"),
            unsafe_allow_html=True,
        )


def _render_execution_badges(executions: list[TestExecutionRecord]) -> str:
    colors = {
        "Passed": "#34A853",
        "Failed": "#EA4335",
        "Error": "#EA4335",
        "Timeout": "#F9AB00",
        "Skipped": "#A142F4",
    }
    badges = []
    for e in executions[:5]:
        color = colors.get(e.execution_status, "#86868B")
        category = f" · {e.failure_category}" if e.failure_category else ""
        badges.append(
            f'<span class="sf-badge" style="border:1px solid {color}; color:{color}; '
            f'display:inline-block; margin:0 0.25rem 0.25rem 0;">'
            f"{escape(e.execution_status)}{escape(category)} ({e.executed_at})</span>"
        )
    return "".join(badges)


def _render_node_details(graph: RequirementTraceGraph) -> None:
    """Expandable inspection of each linked record under the requirement."""
    detail_tabs = st.tabs(
        ["Ambiguities", "Criteria", "Scenarios", "Tests", "Executions"]
    )

    with detail_tabs[0]:
        if not graph.open_ambiguities:
            st.caption("No unresolved ambiguity findings — specification is clear.")
        else:
            st.warning(
                "Unresolved ambiguities are shown independently. They are never "
                "counted as successful specification or test coverage."
            )
            for amb in graph.open_ambiguities:
                with st.expander(
                    f"{amb.issue_id} — {amb.issue_category} [{amb.severity}] · {amb.status}",
                    expanded=False,
                ):
                    st.write(amb.explanation)
                    st.caption(f"Confidence: {amb.confidence_estimate} · Review: {amb.user_review_status}")
                    if amb.suggested_clarification_question:
                        st.markdown(f"**Clarification question:** {amb.suggested_clarification_question}")

    with detail_tabs[1]:
        if not graph.criteria:
            st.caption("No acceptance criteria persisted for this requirement.")
        for crit in graph.criteria:
            with st.expander(
                f"{crit.criterion_id} — {crit.title} [{crit.status}] ({crit.scenario_type})",
                expanded=False,
            ):
                st.write(crit.description)
                st.markdown(f"**Expected behavior:** {crit.expected_behavior}")
                st.markdown(f"**Expected outcome:** {crit.expected_outcome}")
                if crit.clarification_reason:
                    st.caption(f"Clarification: {crit.clarification_reason}")

    with detail_tabs[2]:
        if not graph.scenarios:
            st.caption("No Gherkin scenarios persisted for this requirement.")
        for scn in graph.scenarios:
            linked_criterion = scenario_links_to_criterion(scn, graph)
            orphan = "" if linked_criterion else " · ⚠ unlinked criterion"
            with st.expander(
                f"{scn.scenario_id} — {scn.scenario_title} [{scn.status}]{orphan}",
                expanded=False,
            ):
                if linked_criterion is not None:
                    st.caption(f"Linked criterion: {linked_criterion.criterion_id} — {linked_criterion.title}")
                else:
                    st.warning(
                        f"This scenario references criterion '{scn.criterion_id}', "
                        "which does not resolve to a persisted criterion. "
                        "The link is shown as missing rather than inferred."
                    )
                st.code(scn.gherkin_text, language="gherkin")

    with detail_tabs[3]:
        if not graph.tests:
            st.caption("No Playwright tests persisted for this requirement.")
        for test in graph.tests:
            linked_scenario = linked_scenario_for_test(test, graph)
            orphan = "" if linked_scenario else " · ⚠ unlinked scenario"
            with st.expander(
                f"{test.test_id} — {test.test_description[:60]} [{test.status}]{orphan}",
                expanded=False,
            ):
                if linked_scenario is not None:
                    st.caption(
                        f"Linked scenario: {linked_scenario.scenario_id} — {linked_scenario.scenario_title} "
                        f"(criterion {test.criterion_id})"
                    )
                else:
                    st.warning(
                        f"This test references scenario '{test.scenario_id}', which does "
                        "not resolve to a persisted Gherkin scenario for this requirement."
                    )
                test_execs = executions_for_test(test, graph)
                if test_execs:
                    st.markdown(_render_execution_badges(test_execs), unsafe_allow_html=True)
                else:
                    st.caption("Never executed.")

    with detail_tabs[4]:
        if not graph.executions:
            st.caption("No execution results recorded for this requirement.")
        else:
            st.markdown(_render_execution_badges(graph.executions), unsafe_allow_html=True)
            for e in graph.executions:
                with st.expander(
                    f"{e.test_id} — {e.execution_status} ({e.duration_ms} ms) · {e.executed_at}",
                    expanded=False,
                ):
                    st.markdown(
                        f"**Scenario:** `{e.scenario_id}` &nbsp;|&nbsp; "
                        f"**Target:** `{e.target_url}`"
                    )
                    if e.failure_category:
                        st.markdown(f"**Failure category:** `{e.failure_category}`")
                    if e.error_message:
                        with st.expander("Error message", expanded=False):
                            st.code(e.error_message, language="text")


def _render_requirement_card(graph: RequirementTraceGraph) -> None:
    header = (
        f"{graph.requirement.requirement_id} — {graph.requirement.title} "
        f"[{graph.requirement.analysis_status}]"
    )
    gap_summary = (
        " · ".join(graph.missing_links)
        if graph.missing_links
        else "Fully traced: criteria → scenario → test → passed execution"
    )
    with st.expander(header, expanded=False):
        if graph.missing_links:
            st.caption(f"⚠ Gaps: {gap_summary}")
        else:
            st.caption(f"✓ {gap_summary}")
        st.write(graph.requirement.requirement_description)
        _render_pipeline_row(graph)
        _render_node_details(graph)


def _render_project_summary(coverage: StageCoverage, project: Project) -> None:
    st.markdown(
        '<div class="sf-section-title">Pipeline Coverage — '
        'Specification Readiness vs Test Coverage</div>',
        unsafe_allow_html=True,
    )
    st.caption(
        "Specification readiness (approved, no unresolved ambiguity) is measured "
        "separately from test coverage. Unresolved ambiguities never count as coverage."
    )
    render_metric_grid(
        [
            ("Requirements", str(coverage.total_requirements), project.name),
            ("Spec Ready", f"{coverage.pct(coverage.spec_ready_requirements)}%",
             f"{coverage.spec_ready_requirements} approved & ambiguity-free"),
            ("With Criteria", f"{coverage.pct(coverage.with_criteria)}%",
             f"{coverage.with_criteria} requirements"),
            ("With Approved Criteria", f"{coverage.pct(coverage.with_approved_criteria)}%",
             f"{coverage.with_approved_criteria} requirements"),
            ("With Gherkin", f"{coverage.pct(coverage.with_gherkin)}%",
             f"{coverage.with_gherkin} requirements"),
            ("With Playwright", f"{coverage.pct(coverage.with_playwright)}%",
             f"{coverage.with_playwright} requirements"),
        ]
    )
    st.markdown("<div style='height:0.5rem;'></div>", unsafe_allow_html=True)
    render_metric_grid(
        [
            ("Executed", f"{coverage.pct(coverage.with_execution)}%",
             f"{coverage.with_execution} requirements ran in a browser"),
            ("Latest Passed", f"{coverage.pct(coverage.with_passed_execution)}%",
             f"{coverage.with_passed_execution} requirements"),
            ("Fully Traced", f"{coverage.pct(coverage.fully_traced)}%",
             "full chain incl. passed execution"),
            ("Unresolved Ambiguities", str(coverage.unresolved_ambiguity_total),
             f"across {coverage.unresolved_ambiguity_requirements} requirement(s) — independent of coverage"),
        ]
    )

    outcomes = coverage.execution_outcomes
    total_execs = sum(outcomes.values())
    st.markdown(
        f"**Execution outcomes ({total_execs} run(s)):** "
        + " · ".join(
            f"{status}: {count}" for status, count in outcomes.items() if count or total_execs == 0
        )
        if total_execs
        else "**Execution outcomes:** no runs recorded."
    )


def render_traceability_explorer(db_path: Path = DEFAULT_DB_PATH) -> None:
    """Render the visual Traceability Explorer workspace."""
    render_page_header(
        "Traceability Explorer",
        "Visual coverage of the Requirement → Criteria → Gherkin → Playwright → Execution chain",
    )

    projects = list_projects(limit=100, db_path=db_path)
    if not projects:
        render_empty_card(
            "Create a project on the Dashboard and save requirements to explore traceability."
        )
        return

    selected_project = select_workspace_project(projects, widget_key="trace_target_project_id")
    graphs = build_traceability_graphs(selected_project.id, db_path=db_path)
    coverage = compute_stage_coverage(graphs)

    if not graphs:
        render_empty_card(
            "No requirements persisted for this project yet. Save requirements first."
        )
        return

    _render_project_summary(coverage, selected_project)

    st.markdown(
        '<div class="sf-section-title">Requirement Chains</div>',
        unsafe_allow_html=True,
    )
    f_col1, f_col2, f_col3 = st.columns([1, 2, 0.6], gap="medium")
    with f_col1:
        gap_filter = st.selectbox(
            "Filter by Gap / Stage",
            options=list(GAP_FILTERS),
            key="trace_gap_filter",
        )
    with f_col2:
        search_term = st.text_input(
            "Search Requirement (ID or title)",
            value="",
            key="trace_search_term",
            placeholder="REQ-… or title fragment",
        )
    with f_col3:
        st.markdown("<div style='height:1.75rem'></div>", unsafe_allow_html=True)
        if st.button("Clear", icon=":material/filter_alt_off:", key="trace_clear_filters"):
            for k in ("trace_gap_filter", "trace_search_term"):
                st.session_state.pop(k, None)
            st.rerun()

    filtered = filter_graphs(graphs, gap_filter=gap_filter, search_term=search_term)
    st.caption(
        f"{len(filtered)} of {len(graphs)} requirement(s) shown "
        f"({coverage.unresolved_ambiguity_total} unresolved ambiguity finding(s) in project)."
    )

    if not filtered:
        render_empty_card("No requirements match the current gap filter and search.")
        return

    for graph in filtered:
        _render_requirement_card(graph)
