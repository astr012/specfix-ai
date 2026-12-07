"""Reusable UI presentation components, project selector, and creation dialog."""

from html import escape
from pathlib import Path

from pydantic import ValidationError
import streamlit as st

from src.config import DEFAULT_DB_PATH
from src.database.repository import create_project
from src.models.schemas import ActivityLog, Project, ProjectCreate


def _truncate(text: str, limit: int = 180) -> str:
    cleaned = " ".join((text or "").split())
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 3].rstrip() + "..."


def render_page_header(title: str, subtitle: str) -> None:
    """Render a consistent top-of-page heading and subtitle."""
    st.markdown(
        f'<h1 class="sf-page-title">{escape(title)}</h1>'
        f'<p class="sf-page-subtitle">{escape(subtitle)}</p>',
        unsafe_allow_html=True,
    )


def render_chip_row(label: str, values: list[str]) -> None:
    """Render a compact row of badge chips for extracted intelligence values."""
    st.markdown(f"**{label}**")
    if not values:
        st.caption("None extracted.")
        return
    chips = "".join(
        f'<span class="sf-badge" style="margin:0 0.25rem 0.25rem 0; display:inline-block;">'
        f"{escape(value)}</span>"
        for value in values
        if value.strip()
    )
    if not chips:
        st.caption("None extracted.")
        return
    st.markdown(f'<div style="margin-bottom:0.35rem;">{chips}</div>', unsafe_allow_html=True)


def render_empty_card(message: str) -> None:
    """Render a clean empty-state card with escaped text."""
    st.markdown(
        f'<div class="sf-card"><div class="sf-row-desc" style="margin:0;">{escape(message)}</div></div>',
        unsafe_allow_html=True,
    )


def render_bullet_list(label: str, items: list[str]) -> None:
    """Render a bold heading followed by bulleted items or an empty-state caption."""
    st.markdown(f"**{label}**")
    if not items:
        st.caption("None specified.")
        return
    for entry in items:
        st.markdown(f"- {entry}")


def render_ai_status_banner(
    is_configured: bool,
    model_name: str,
    configured_text: str,
    missing_text: str,
) -> None:
    """Render a consistent status strip for Gemini-powered modules."""
    if is_configured:
        html = (
            f'<div class="sf-notice">'
            f'{escape(configured_text)} Model: <strong>{escape(model_name)}</strong>.'
            f"</div>"
        )
        st.markdown(html, unsafe_allow_html=True)
        return

    html = (
        '<div class="sf-notice">'
        "<strong>Gemini API Key Required:</strong> Copy <code>.env.example</code> to "
        "<code>.env</code> and set <code>GEMINI_API_KEY</code> to "
        f"{escape(missing_text)}"
        "</div>"
    )
    st.markdown(html, unsafe_allow_html=True)


def _metric_card_html(label: str, value: str, caption: str) -> str:
    return (
        '<div class="sf-metric-card">'
        f'<div class="sf-metric-label">{escape(label)}</div>'
        f'<div class="sf-metric-value">{escape(value)}</div>'
        f'<div class="sf-metric-caption">{escape(caption)}</div>'
        "</div>"
    )


def render_metric_grid(cards: list[tuple[str, str, str]]) -> None:
    """Render equal-height KPI cards inside a responsive CSS grid."""
    inner = "".join(_metric_card_html(lbl, val, cap) for lbl, val, cap in cards)
    st.markdown(f'<div class="sf-kpi-grid">{inner}</div>', unsafe_allow_html=True)


def _sync_active_project(widget_key: str) -> None:
    """Keep active_project_id synchronized whenever a page-level project dropdown changes."""
    chosen = st.session_state.get(widget_key)
    if chosen is not None:
        st.session_state["active_project_id"] = chosen


def select_workspace_project(
    projects: list[Project],
    widget_key: str,
    label: str = "Target Project",
) -> Project:
    """Render a project selector synchronized with active_project_id in session state."""
    project_ids = [p.id for p in projects]
    active_id = st.session_state.get("active_project_id")
    target_id = active_id if active_id in project_ids else project_ids[0]
    if st.session_state.get(widget_key) != target_id:
        st.session_state[widget_key] = target_id

    project_labels = {p.id: f"{p.name} ({p.status})" for p in projects}
    selected_id = st.selectbox(
        label,
        options=project_ids,
        format_func=lambda pid: project_labels[pid],
        key=widget_key,
        on_change=_sync_active_project,
        args=(widget_key,),
    )
    st.session_state["active_project_id"] = selected_id
    return next(p for p in projects if p.id == selected_id)


def render_project_card(project: Project) -> None:
    """Render a single project summary card."""
    sample_badge = (
        '<span class="sf-badge sf-badge-sample">Sample Data</span>'
        if project.is_sample
        else ""
    )
    if project.status == "Completed":
        status_class = "sf-badge sf-badge-success"
    elif project.status == "Active":
        status_class = "sf-badge sf-badge-accent"
    else:
        status_class = "sf-badge"

    description = _truncate(project.description, 160) if project.description else "No description provided."
    tests_label = (
        f"{project.tests_passed}/{project.tests_total} Passed"
        if project.tests_total > 0
        else "Not Run"
    )
    empty_hint = (
        '<div class="sf-empty-inline">No requirements or tests yet. Open project to start.</div>'
        if project.requirements_count == 0
        and project.test_cases_count == 0
        else ""
    )

    html = (
        '<div class="sf-list-card">'
        '<div class="sf-row-header">'
        f'<div class="sf-row-title">{escape(project.name)}</div>'
        '<div class="sf-row-badges">'
        f"{sample_badge}"
        f'<span class="{status_class}">{escape(project.status)}</span>'
        "</div>"
        "</div>"
        f'<div class="sf-row-desc">{escape(description)}</div>'
        '<div class="sf-row-meta">'
        f"<span>Requirements: {project.requirements_count}</span>"
        f"<span>Test Cases: {project.test_cases_count}</span>"
        f"<span>Execution: {escape(tests_label)}</span>"
        f'<span style="color:#86868B; font-size:0.73rem;">{escape(project.created_at)}</span>'
        "</div>"
        f"{empty_hint}"
        "</div>"
    )
    st.markdown(html, unsafe_allow_html=True)


def render_activity_feed(activities: list[ActivityLog]) -> None:
    """Render the recent workspace activity feed."""
    if not activities:
        st.markdown(
            '<div class="sf-card"><div class="sf-row-desc" style="margin:0;">No activity recorded yet.</div></div>',
            unsafe_allow_html=True,
        )
        return

    items_html: list[str] = []
    for item in activities:
        sample_tag = (
            ' <span class="sf-badge sf-badge-sample">Sample</span>'
            if item.is_sample
            else ""
        )
        detail_text = _truncate(item.details, 160) if item.details else "Action recorded."
        items_html.append(
            '<div class="sf-activity-item">'
            '<div class="sf-activity-top">'
            f'<div class="sf-activity-action">{escape(item.action)} &middot; {escape(item.project_name)}{sample_tag}</div>'
            f'<div class="sf-activity-time">{escape(item.created_at)}</div>'
            "</div>"
            f'<div class="sf-activity-detail">{escape(detail_text)}</div>'
            "</div>"
        )

    st.markdown(
        f'<div class="sf-card">{"".join(items_html)}</div>',
        unsafe_allow_html=True,
    )


def _close_new_project_dialog() -> None:
    st.session_state["new_project_open"] = False


@st.dialog("Create New Project", on_dismiss=_close_new_project_dialog)
def open_new_project_dialog(db_path: Path = DEFAULT_DB_PATH) -> None:
    """Modal dialog for creating and persisting a new project in SQLite."""
    st.caption("Initialize a workspace project. All entries are saved locally in SQLite.")

    with st.form("new_project_form", clear_on_submit=False):
        name = st.text_input(
            "Project Name *",
            placeholder="e.g., Payments API Specification",
        )
        spec_source = st.selectbox(
            "Specification Source",
            options=[
                "Product Spec Document",
                "Markdown / PRD",
                "OpenAPI Specification",
                "User Stories",
            ],
        )
        description = st.text_area(
            "Description",
            placeholder="Brief summary of the product specification and target scope.",
            height=90,
        )
        repository_url = st.text_input(
            "Repository URL (Optional)",
            placeholder="https://github.com/org/repository",
        )

        btn_col1, btn_col2 = st.columns(2)
        with btn_col1:
            cancelled = st.form_submit_button(
                "Cancel",
                type="secondary",
                width="stretch",
            )
        with btn_col2:
            submitted = st.form_submit_button(
                "Create Project",
                type="primary",
                width="stretch",
            )

    if cancelled:
        _close_new_project_dialog()
        st.rerun()

    if submitted:
        try:
            payload = ProjectCreate(
                name=name,
                description=description,
                repository_url=repository_url,
                spec_source=spec_source,
            )
            created = create_project(payload, db_path=db_path)
            st.session_state["active_project_id"] = created.id
            st.session_state["flash_message"] = (
                f"Project '{created.name}' created and saved to SQLite."
            )
            _close_new_project_dialog()
            st.rerun()
        except ValidationError as exc:
            first_error = exc.errors()[0]["msg"]
            st.error(first_error)
