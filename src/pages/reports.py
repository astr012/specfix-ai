"""Reports page: end-to-end requirement traceability metrics, diagnostics, and CSV export."""

from pathlib import Path
import re

import streamlit as st

from services.reporting_service import (
    build_project_report,
    build_traceability_csv,
    filter_traceability_rows,
)
from src.config import DEFAULT_DB_PATH
from src.database.repository import list_projects
from src.models.schemas import RequirementTraceabilityRow
from src.ui.components import (
    render_empty_card,
    render_metric_grid,
    render_page_header,
    select_workspace_project,
)

REPORT_STATUS_FILTERS = [
    "All",
    "Complete",
    "Incomplete / Untested",
    "Passed Execution",
    "Failed Execution",
    "Not Executed",
    "IMPLEMENTATION_EVIDENCE_FOUND",
    "PARTIAL_IMPLEMENTATION_EVIDENCE",
    "NO_IMPLEMENTATION_EVIDENCE_FOUND",
    "REQUIRES_MANUAL_REVIEW",
    "Not Analyzed",
]


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", value.lower()).strip("_")
    return slug or "specfix_report"


def _render_evidence_card(row: RequirementTraceabilityRow) -> None:
    header = (
        f"{row.requirement_id} — {row.title} | "
        f"Exec: {row.latest_execution_status} | Parity: {row.parity_status}"
    )
    with st.expander(header, expanded=(row.completeness_status != "Complete")):
        st.markdown(
            f"**Category:** {row.requirement_category} &nbsp;|&nbsp; "
            f"**Req Status:** {row.analysis_status} &nbsp;|&nbsp; "
            f"**Completeness:** {row.completeness_status}"
        )
        # Compact description — full text in an expandable panel
        desc = row.requirement_description or ""
        short_desc = desc if len(desc) <= 160 else desc[:157] + "…"
        st.caption(short_desc)

        c1, c2 = st.columns(2, gap="medium")
        with c1:
            with st.expander("Coverage Detail", expanded=False):
                st.markdown(
                    f"- Acceptance Criteria: {row.criteria_count} "
                    f"({row.approved_criteria_count} approved, {row.clarification_criteria_count} clarification, "
                    f"{row.rejected_criteria_count} rejected)\n"
                    f"- Unresolved Ambiguities: {row.open_ambiguity_count}\n"
                    f"- Gherkin Scenarios: {row.gherkin_count} ({row.approved_gherkin_count} approved)\n"
                    f"- Playwright Tests: {row.playwright_count} ({row.approved_playwright_count} approved)\n"
                    f"- Browser Executions: {row.passed_runs} passed / {row.failed_runs} failed "
                    f"(Latest: {row.latest_execution_status})"
                )
                if row.gap_reasons and row.gap_reasons != "None":
                    st.markdown(f"**Gaps:** {row.gap_reasons}")

        with c2:
            st.markdown("**Code Parity**")
            if row.parity_status == "Not Analyzed":
                st.caption("Not yet run.")
            else:
                st.markdown(
                    f"`{row.parity_status}` · Confidence: {row.parity_confidence}"
                )
                if row.parity_evidence:
                    st.caption(row.parity_evidence[:200])


def render_reports(db_path: Path = DEFAULT_DB_PATH) -> None:
    """Render project metrics, unified traceability table, evidence cards, and CSV export."""
    render_page_header(
        "Reports",
        "Unified requirement traceability across criteria, BDD scenarios, Playwright runs, and code parity",
    )

    projects = list_projects(limit=100, db_path=db_path)
    if not projects:
        st.warning("Create a project on the Dashboard to generate traceability reports.")
        return

    selected_project = select_workspace_project(projects, widget_key="rep_target_project_id")
    selected_project_id = selected_project.id

    summary, all_rows = build_project_report(selected_project_id, db_path=db_path)

    if summary.total_requirements == 0:
        st.markdown(
            '<div class="sf-notice">'
            "No saved requirements exist in SQLite for this project yet. Analyze and save "
            "requirements on the <strong>Requirements</strong> page to populate traceability metrics."
            "</div>",
            unsafe_allow_html=True,
        )
    elif summary.executed_runs_total == 0 or not summary.has_parity_run:
        missing_parts: list[str] = []
        if summary.executed_runs_total == 0:
            missing_parts.append("Playwright browser execution has not been run yet")
        if not summary.has_parity_run:
            missing_parts.append("Code Parity analysis has not been run yet")
        st.markdown(
            f"""
            <div class="sf-notice">
                <strong>Partial Telemetry:</strong> {'; '.join(missing_parts)}.
                Unavailable stages are labelled <code>Not Executed</code> or <code>Not Analyzed</code>.
            </div>
            """,
            unsafe_allow_html=True,
        )

    render_metric_grid(
        [
            ("Total Requirements", str(summary.total_requirements), f"{summary.approved_requirements} approved"),
            (
                "Acceptance Criteria",
                str(summary.total_acceptance_criteria),
                f"{summary.approved_acceptance_criteria} approved · {summary.clarification_acceptance_criteria} clarification",
            ),
            ("Unresolved Ambiguities", str(summary.unresolved_ambiguity_count), f"{summary.requirements_with_criteria} reqs with criteria"),
            ("Gherkin Scenarios", str(summary.total_gherkin_scenarios), "BDD specifications"),
            ("Playwright Tests", str(summary.total_playwright_tests), "Generated scripts"),
        ]
    )

    exec_value = (
        f"{summary.passed_executions} / {summary.failed_executions}"
        if summary.executed_runs_total > 0
        else "Not Executed"
    )
    exec_caption = (
        f"{summary.executed_runs_total} total run(s)"
        if summary.executed_runs_total > 0
        else "No browser runs recorded"
    )
    coverage_value = (
        f"{summary.traceability_coverage_pct}%"
        if summary.traceability_coverage_pct is not None
        else "N/A"
    )
    parity_value = (
        f"{summary.parity_evidence_found} Found"
        if summary.has_parity_run
        else "Not Analyzed"
    )
    parity_caption = (
        f"{summary.parity_partial_evidence} partial · {summary.parity_missing_evidence} missing evidence"
        if summary.has_parity_run
        else "Run Code Parity to populate"
    )

    render_metric_grid(
        [
            ("Executions (Pass / Fail)", exec_value, exec_caption),
            ("Traceability Coverage", coverage_value, "Criteria + Gherkin + Playwright"),
            ("Incomplete / Untested", str(summary.incomplete_or_untested_count), "Requirements with gaps"),
            ("Code Parity Evidence", parity_value, parity_caption),
        ]
    )

    st.markdown(
        '<div class="sf-section-title">Unified Requirement Traceability Matrix</div>',
        unsafe_allow_html=True,
    )

    if not all_rows:
        render_empty_card("No requirement traceability rows available for this project.")
        return

    f1, f2 = st.columns(2, gap="medium")
    with f1:
        req_options = ["All", *[r.requirement_id for r in all_rows]]
        selected_req = st.selectbox(
            "Filter by Requirement",
            options=req_options,
            key="rep_filter_req",
        )
    with f2:
        selected_status = st.selectbox(
            "Filter by Status",
            options=REPORT_STATUS_FILTERS,
            key="rep_filter_status",
        )

    filtered_rows = filter_traceability_rows(
        all_rows,
        requirement_filter=selected_req,
        status_filter=selected_status,
    )

    if not filtered_rows:
        st.info("No traceability records match the selected filters.")
        return

    table_data = [
        {
            "Requirement ID": r.requirement_id,
            "Title": r.title,
            "Req Status": r.analysis_status,
            "Criteria": r.criteria_count,
            "Gherkin": r.gherkin_count,
            "Playwright": r.playwright_count,
            "Latest Execution": r.latest_execution_status,
            "Code Parity": r.parity_status,
            "Source File": r.parity_source_file,
            "Completeness": r.completeness_status,
        }
        for r in filtered_rows
    ]
    st.dataframe(table_data, width="stretch", hide_index=True)

    csv_payload = build_traceability_csv(summary, filtered_rows)
    st.download_button(
        label="Export Traceability Report (CSV)",
        data=csv_payload,
        file_name=f"{_slugify(summary.project_name)}_traceability_report.csv",
        mime="text/csv",
        icon=":material/download:",
        key="rep_download_csv_btn",
    )

    st.markdown(
        '<div class="sf-section-title">Requirement-to-Test-to-Code Evidence</div>',
        unsafe_allow_html=True,
    )
    for row in filtered_rows:
        _render_evidence_card(row)
