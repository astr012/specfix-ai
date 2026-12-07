"""Dashboard view displaying workspace metrics, recent projects, and activity."""

from html import escape
from pathlib import Path

import streamlit as st

from src.config import DEFAULT_DB_PATH
from src.database.repository import (
    archive_project,
    get_dashboard_metrics,
    list_archived_projects,
    list_projects,
    list_recent_activity,
    restore_project,
)
from src.ui.components import (
    open_new_project_dialog,
    render_activity_feed,
    render_metric_grid,
    render_page_header,
)


def _open_project_workspace(project_id: int) -> None:
    st.session_state["active_project_id"] = project_id
    for key in (
        "req_target_project_id",
        "amb_target_project_id",
        "tc_target_project_id",
        "cp_target_project_id",
        "rep_target_project_id",
    ):
        st.session_state[key] = project_id
    st.session_state["active_page"] = "Requirements"
    st.rerun()


def _render_project_row(project, db_path: Path) -> None:
    """Render a compact project row with Open and Archive controls."""
    tests_label = (
        f"{project.tests_passed}/{project.tests_total} passed"
        if project.tests_total > 0
        else "Not run"
    )
    sample_badge = (
        ' <span class="sf-badge sf-badge-sample">Sample</span>'
        if project.is_sample
        else ""
    )
    if project.status == "Completed":
        status_class = "sf-badge sf-badge-success"
    elif project.status == "Active":
        status_class = "sf-badge sf-badge-accent"
    else:
        status_class = "sf-badge"

    desc = " ".join((project.description or "").split())
    if len(desc) > 110:
        desc = desc[:107] + "…"

    st.markdown(
        f'<div class="sf-list-card">'
        f'<div class="sf-row-header">'
        f'<div class="sf-row-title">{escape(project.name)}{sample_badge}</div>'
        f'<div class="sf-row-badges">'
        f'<span class="{status_class}">{escape(project.status)}</span>'
        f"</div></div>"
        f'<div class="sf-row-desc">{escape(desc) if desc else "<em>No description.</em>"}</div>'
        f'<div class="sf-row-meta">'
        f"<span>Reqs: {project.requirements_count}</span>"
        f"<span>Tests: {project.test_cases_count}</span>"
        f"<span>Execution: {escape(tests_label)}</span>"
        f"<span>Created: {escape(project.created_at)}</span>"
        f"</div></div>",
        unsafe_allow_html=True,
    )

    btn_col, arch_col = st.columns([3, 1], gap="small")
    confirm_key = f"dash_confirm_archive_{project.id}"

    with btn_col:
        if st.button(
            f"Open {project.name}",
            icon=":material/arrow_forward:",
            key=f"dash_open_project_{project.id}",
            type="secondary",
        ):
            _open_project_workspace(project.id)

    with arch_col:
        if st.session_state.get(confirm_key):
            st.warning(f"Archive **{project.name}**? All data is preserved.")
            c1, c2 = st.columns(2)
            with c1:
                if st.button("Archive", type="primary", key=f"dash_arch_yes_{project.id}"):
                    archive_project(project.id, db_path=db_path)
                    st.session_state.pop(confirm_key, None)
                    st.session_state["flash_message"] = (
                        f"'{project.name}' archived. Restore it from the Archived Projects section below."
                    )
                    st.rerun()
            with c2:
                if st.button("Cancel", key=f"dash_arch_cancel_{project.id}"):
                    st.session_state.pop(confirm_key, None)
                    st.rerun()
        else:
            if st.button(
                "Archive",
                icon=":material/archive:",
                key=f"dash_archive_btn_{project.id}",
                type="secondary",
            ):
                st.session_state[confirm_key] = True
                st.rerun()


def _render_archived_section(db_path: Path) -> None:
    """Render archived projects with a Restore control."""
    archived = list_archived_projects(db_path=db_path)
    if not archived:
        return

    with st.expander(f"Archived Projects ({len(archived)})", expanded=False):
        st.caption("Archived projects are hidden from active selection. All linked data is intact.")
        for project in archived:
            confirm_key = f"dash_confirm_restore_{project.id}"
            st.markdown(
                f"**{escape(project.name)}** &nbsp; "
                f'<span class="sf-badge">{escape(project.status)}</span> &nbsp; '
                f"Reqs: {project.requirements_count} &nbsp; Created: {escape(project.created_at)}",
                unsafe_allow_html=True,
            )
            if st.session_state.get(confirm_key):
                st.info(f"Restore **{project.name}** to active projects?")
                c1, c2 = st.columns(2)
                with c1:
                    if st.button("Restore", type="primary", key=f"dash_restore_yes_{project.id}"):
                        restore_project(project.id, db_path=db_path)
                        st.session_state.pop(confirm_key, None)
                        st.session_state["flash_message"] = (
                            f"'{project.name}' restored to active projects."
                        )
                        st.rerun()
                with c2:
                    if st.button("Cancel", key=f"dash_restore_cancel_{project.id}"):
                        st.session_state.pop(confirm_key, None)
                        st.rerun()
            else:
                if st.button(
                    "Restore",
                    icon=":material/unarchive:",
                    key=f"dash_restore_btn_{project.id}",
                    type="secondary",
                ):
                    st.session_state[confirm_key] = True
                    st.rerun()


def render_dashboard(db_path: Path = DEFAULT_DB_PATH) -> None:
    """Render the Dashboard view with compact project listing and archive controls."""
    render_page_header(
        "SpecFix AI",
        "Spec → Ambiguity → Criteria → Gherkin → Playwright → Execution",
    )

    header_col, action_col = st.columns([3.5, 1.2], vertical_alignment="center")
    with action_col:
        if st.button(
            "New Project",
            icon=":material/add:",
            key="dashboard_new_project_btn",
            type="primary",
            width="stretch",
        ):
            st.session_state["new_project_open"] = True

    if st.session_state.get("new_project_open"):
        open_new_project_dialog(db_path=db_path)

    flash = st.session_state.pop("flash_message", None)
    if flash:
        st.success(flash)

    metrics = get_dashboard_metrics(db_path=db_path)
    projects = list_projects(limit=20, db_path=db_path)
    activities = list_recent_activity(limit=8, db_path=db_path)

    has_sample = any(p.is_sample for p in projects)
    if has_sample:
        st.markdown(
            '<div class="sf-notice">'
            "Records marked <strong>Sample Data</strong> illustrate baseline metrics. "
            "Projects you create with <strong>New Project</strong> are not marked Sample."
            "</div>",
            unsafe_allow_html=True,
        )

    exec_label = metrics.execution_status_label
    render_metric_grid(
        [
            ("Projects", str(metrics.total_projects), "Active workspaces"),
            ("Requirements", str(metrics.requirements_analyzed), "Analyzed across projects"),
            ("Gherkin Scenarios", str(metrics.generated_test_cases), "BDD test specs"),
            ("Execution", exec_label, "Latest browser run summary"),
            ("Approved Criteria", str(metrics.approved_criteria), f"{metrics.draft_criteria} draft · {metrics.clarification_criteria} need clarification"),
        ]
    )

    left_col, right_col = st.columns([3, 2], gap="large")

    with left_col:
        st.markdown(
            '<div class="sf-section-title">Projects</div>',
            unsafe_allow_html=True,
        )
        if not projects:
            st.markdown(
                '<div class="sf-card"><div class="sf-row-desc" style="margin:0;">'
                "No projects yet. Click <strong>New Project</strong> to create one."
                "</div></div>",
                unsafe_allow_html=True,
            )
        else:
            for project in projects:
                _render_project_row(project, db_path)

        _render_archived_section(db_path)

    with right_col:
        st.markdown(
            '<div class="sf-section-title">Recent Activity</div>',
            unsafe_allow_html=True,
        )
        render_activity_feed(activities)
