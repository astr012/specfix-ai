"""Requirements intake, Gemini analysis, review workflow, and SQLite persistence."""

from html import escape
from pathlib import Path
from uuid import uuid4

from pydantic import ValidationError
import streamlit as st

from services.document_parser import DocumentParseError, extract_text_from_upload
from services.gemini_service import (
    GeminiAPIError,
    GeminiConfigError,
    GeminiRateLimitError,
    GeminiRequirementAnalyzer,
    GeminiResponseError,
)
from services.settings_service import get_effective_model_config
from src.config import DEFAULT_DB_PATH, SUPPORTED_SPEC_EXTENSIONS
from src.database.repository import (
    delete_requirement,
    list_projects,
    list_requirements,
    save_requirements,
)
from src.models.schemas import (
    AnalyzedRequirement,
    Project,
    RequirementAnalysisResponse,
    RequirementSubmission,
    SavedRequirement,
    SavedRequirementCreate,
)


from src.ui.components import (
    render_ai_status_banner,
    render_bullet_list,
    render_empty_card,
    render_page_header,
    select_workspace_project,
)


def _render_input_section(
    projects: list[Project],
    analyzer: GeminiRequirementAnalyzer,
) -> None:
    st.markdown('<div class="sf-section-title">Submit Specification for Analysis</div>', unsafe_allow_html=True)

    if not projects:
        st.warning("Create a project on the Dashboard before analyzing requirements.")
        return

    selected_project = select_workspace_project(projects, widget_key="req_target_project_id")
    selected_project_id = selected_project.id
    if (
        st.session_state.get("analysis_draft")
        and st.session_state.get("analysis_project_id") != selected_project_id
    ):
        st.session_state.pop("analysis_draft", None)
        st.session_state.pop("analysis_project_id", None)

    col_left, col_right = st.columns(2, gap="medium")
    with col_left:
        requirements_text = st.text_area(
            "Product Requirements",
            placeholder="Paste functional requirements, feature specs, or acceptance rules...",
            height=180,
            key="req_pasted_text",
        )
    with col_right:
        user_stories_text = st.text_area(
            "User Stories (Optional)",
            placeholder="As a user, I want to reset my password via email, so that...",
            height=180,
            key="req_user_stories_text",
        )

    uploaded_file = st.file_uploader(
        "Upload Specification Document (TXT, PDF, DOCX)",
        type=list(SUPPORTED_SPEC_EXTENSIONS),
        key="req_spec_uploader",
    )

    uploaded_text = ""
    source_filename = ""
    if uploaded_file is not None:
        source_filename = uploaded_file.name
        try:
            uploaded_text = extract_text_from_upload(
                uploaded_file.name,
                uploaded_file.getvalue(),
            )
            st.caption(
                f"Extracted {len(uploaded_text):,} characters from `{uploaded_file.name}`."
            )
            with st.expander("Preview Extracted Document Text", expanded=False):
                st.text(uploaded_text[:3000])
        except DocumentParseError as exc:
            st.error(str(exc))
            return

    analyze_clicked = st.button(
        "Analyze Requirements",
        icon=":material/auto_awesome:",
        type="primary",
        key="req_analyze_btn",
    )

    if not analyze_clicked:
        return

    try:
        submission = RequirementSubmission(
            project_id=selected_project_id,
            requirements_text=requirements_text,
            user_stories_text=user_stories_text,
            uploaded_text=uploaded_text,
            source_filename=source_filename,
        )
    except ValidationError as exc:
        st.error(exc.errors()[0]["msg"])
        return

    combined_text = submission.build_combined_text()
    try:
        with st.spinner("Analyzing specification with Gemini..."):
            result = analyzer.analyze_requirements(combined_text)
    except (
        GeminiConfigError,
        GeminiRateLimitError,
        GeminiAPIError,
        GeminiResponseError,
        ValueError,
    ) as exc:
        st.error(str(exc))
        return

    st.session_state["analysis_draft"] = result.model_dump()
    st.session_state["analysis_project_id"] = selected_project_id
    st.session_state["analysis_project_name"] = next(
        (p.name for p in projects if p.id == selected_project_id),
        "Selected Project",
    )
    st.session_state["analysis_run_id"] = str(uuid4())[:8]
    st.success(f"Extracted {len(result.requirements)} structured requirement(s).")


def _render_analysis_review_section(db_path: Path) -> None:
    draft_raw = st.session_state.get("analysis_draft")
    if not draft_raw:
        return

    analysis = RequirementAnalysisResponse.model_validate(draft_raw)
    run_id = st.session_state.get("analysis_run_id", "default")
    project_id = st.session_state.get("analysis_project_id")
    project_name = st.session_state.get("analysis_project_name", "Project")

    st.markdown(
        f'<div class="sf-section-title">Review Extracted Requirements ({escape(project_name)})</div>',
        unsafe_allow_html=True,
    )

    if analysis.summary:
        st.markdown(
            f"""
            <div class="sf-card" style="margin-bottom:1rem;">
                <div class="sf-metric-label">Analysis Summary</div>
                <div class="sf-row-desc" style="margin:0;">{escape(analysis.summary)}</div>
            </div>
            """,
            unsafe_allow_html=True,
        )

    summary_rows = [
        {
            "Requirement ID": req.requirement_id,
            "Title": req.title,
            "Category": req.category,
            "Functional Items": len(req.functional_requirements),
            "Non-Functional Items": len(req.non_functional_requirements),
            "Acceptance Conditions": len(req.acceptance_conditions),
            "Edge Cases": len(req.edge_cases),
        }
        for req in analysis.requirements
    ]
    st.dataframe(summary_rows, width="stretch", hide_index=True)

    for idx, req in enumerate(analysis.requirements):
        _render_editable_requirement_card(req, idx, run_id)

    action_col1, action_col2 = st.columns([2, 1])
    with action_col1:
        save_clicked = st.button(
            "Save Approved Requirements",
            icon=":material/check_circle:",
            type="primary",
            key="req_save_approved_btn",
            width="stretch",
        )
    with action_col2:
        discard_clicked = st.button(
            "Discard Draft",
            type="secondary",
            key="req_discard_draft_btn",
            width="stretch",
        )

    if discard_clicked:
        st.session_state.pop("analysis_draft", None)
        st.rerun()

    if not save_clicked:
        return

    approved_items: list[SavedRequirementCreate] = []
    for idx, req in enumerate(analysis.requirements):
        is_approved = st.session_state.get(f"req_approve_{run_id}_{idx}", True)
        if not is_approved:
            continue

        edited_desc = st.session_state.get(
            f"req_desc_{run_id}_{idx}",
            req.description,
        )
        edited_cat = st.session_state.get(
            f"req_cat_{run_id}_{idx}",
            req.category,
        )
        try:
            approved_items.append(
                SavedRequirementCreate(
                    project_id=int(project_id),
                    requirement_id=req.requirement_id,
                    title=req.title,
                    requirement_description=edited_desc,
                    requirement_category=edited_cat or "Functional",
                    user_story=req.user_story,
                    functional_requirements=req.functional_requirements,
                    non_functional_requirements=req.non_functional_requirements,
                    acceptance_conditions=req.acceptance_conditions,
                    business_rules=req.business_rules,
                    edge_cases=req.edge_cases,
                    analysis_status="Approved",
                    # T2: pass Gemini-extracted intelligence fields through to persistence
                    keywords=req.keywords,
                    actors=req.actors,
                    entities=req.entities,
                    actions=req.actions,
                    conditions=req.conditions,
                    constraints=req.constraints,
                    outcomes=req.outcomes,
                    dependencies=req.dependencies,
                    missing_information=req.missing_information,
                    contradictions=req.contradictions,
                )
            )
        except ValidationError as exc:
            st.error(f"{req.requirement_id}: {exc.errors()[0]['msg']}")
            return

    if not approved_items:
        st.warning("Select at least one requirement to save.")
        return

    saved = save_requirements(approved_items, db_path=db_path)
    st.session_state.pop("analysis_draft", None)
    st.session_state["req_flash_message"] = (
        f"Saved {len(saved)} approved requirement(s) to SQLite for '{project_name}'."
    )
    st.rerun()


def _render_editable_requirement_card(
    req: AnalyzedRequirement,
    idx: int,
    run_id: str,
) -> None:
    header = f"{req.requirement_id} — {req.title} ({req.category})"
    with st.expander(header, expanded=(idx == 0)):
        ctrl_col1, ctrl_col2 = st.columns([1, 2])
        with ctrl_col1:
            st.checkbox(
                "Approve for Save",
                value=True,
                key=f"req_approve_{run_id}_{idx}",
            )
        with ctrl_col2:
            st.text_input(
                "Category",
                value=req.category,
                key=f"req_cat_{run_id}_{idx}",
            )

        st.text_area(
            "Requirement Description (Editable)",
            value=req.description,
            height=100,
            key=f"req_desc_{run_id}_{idx}",
        )

        st.markdown("**User Story**")
        st.write(req.user_story or "Not specified.")

        detail_col1, detail_col2 = st.columns(2, gap="medium")
        with detail_col1:
            render_bullet_list("Functional Requirements", req.functional_requirements)
            render_bullet_list("Acceptance Conditions", req.acceptance_conditions)
            render_bullet_list("Business Rules", req.business_rules)
        with detail_col2:
            render_bullet_list("Non-Functional Requirements", req.non_functional_requirements)
            render_bullet_list("Potential Edge Cases", req.edge_cases)


def _render_saved_requirements_section(
    projects: list[Project],
    db_path: Path,
) -> None:
    st.markdown(
        '<div class="sf-section-title">Previously Analyzed &amp; Saved Requirements</div>',
        unsafe_allow_html=True,
    )

    filter_options: dict[int | None, str] = {None: "All Projects"}
    for project in projects:
        filter_options[project.id] = project.name

    selected_filter = st.selectbox(
        "Filter by Project",
        options=list(filter_options.keys()),
        format_func=lambda pid: filter_options[pid],
        key="req_saved_filter_project_id",
    )
    if st.button("Show All", icon=":material/clear:", key="req_clear_project_filter"):
        st.session_state.pop("req_saved_filter_project_id", None)
        st.rerun()

    saved_rows: list[SavedRequirement] = list_requirements(
        project_id=selected_filter,
        db_path=db_path,
    )

    if not saved_rows:
        render_empty_card(
            "No saved requirements yet. Submit a specification above and approve extracted items to persist them in SQLite."
        )
        return

    table_data = [
        {
            "Requirement ID": row.requirement_id,
            "Project": row.project_name,
            "Title": row.title,
            "Category": row.requirement_category,
            "Status": row.analysis_status,
            "Acceptance Conditions": len(row.acceptance_conditions),
            "Created": row.created_at,
        }
        for row in saved_rows
    ]
    st.dataframe(table_data, width="stretch", hide_index=True)

    for row in saved_rows:
        with st.expander(
            f"{row.requirement_id} — {row.title} [{row.project_name}]",
            expanded=False,
        ):
            st.markdown(
                f"**Category:** {row.requirement_category} &nbsp;|&nbsp; "
                f"**Status:** {row.analysis_status} &nbsp;|&nbsp; "
                f"**Created:** {row.created_at}"
            )
            st.markdown("**Description**")
            st.write(row.requirement_description)
            if row.user_story:
                st.markdown("**User Story**")
                st.write(row.user_story)

            c1, c2 = st.columns(2, gap="medium")
            with c1:
                render_bullet_list("Functional Requirements", row.functional_requirements)
                render_bullet_list("Acceptance Conditions", row.acceptance_conditions)
                render_bullet_list("Business Rules", row.business_rules)
            with c2:
                render_bullet_list("Non-Functional Requirements", row.non_functional_requirements)
                render_bullet_list("Potential Edge Cases", row.edge_cases)

            req_confirm_key = f"confirm_delete_req_{row.id}"
            if st.session_state.get(req_confirm_key):
                st.warning(
                    f"Delete requirement '{row.requirement_id}'? This removes all linked "
                    "criteria, scenarios, tests, and execution history."
                )
                req_yes_col, req_cancel_col = st.columns(2)
                with req_yes_col:
                    if st.button(
                        "Yes, Delete",
                        type="primary",
                        key=f"confirm_yes_req_{row.id}",
                    ):
                        delete_requirement(row.id, db_path=db_path)
                        st.session_state.pop(req_confirm_key, None)
                        st.session_state["req_flash_message"] = (
                            f"Deleted requirement {row.requirement_id} and cascade-cleaned dependent artifacts."
                        )
                        st.rerun()
                with req_cancel_col:
                    if st.button("Cancel", key=f"confirm_cancel_req_{row.id}"):
                        st.session_state.pop(req_confirm_key, None)
                        st.rerun()
            else:
                if st.button(
                    f"Delete {row.requirement_id}",
                    icon=":material/delete:",
                    type="secondary",
                    key=f"req_delete_btn_{row.id}",
                ):
                    st.session_state[req_confirm_key] = True
                    st.rerun()


def render_requirements(
    db_path: Path = DEFAULT_DB_PATH,
    analyzer: GeminiRequirementAnalyzer | None = None,
) -> None:
    """Render the Requirements intake, AI analysis, review, and persistence view."""
    render_page_header(
        "Requirements",
        "Ingest product specifications, analyze with Gemini, and persist structured requirements",
    )

    flash = st.session_state.pop("req_flash_message", None)
    if flash:
        st.success(flash)

    active_analyzer = (
        analyzer
        or st.session_state.get("requirements_analyzer")
        or GeminiRequirementAnalyzer(config=get_effective_model_config(db_path))
    )
    render_ai_status_banner(
        is_configured=active_analyzer.is_configured(),
        model_name=active_analyzer.config.model_name,
        configured_text="Gemini Requirement Analyzer is configured.",
        missing_text="enable live AI requirement analysis. Existing saved requirements remain viewable below.",
    )

    projects = list_projects(limit=100, db_path=db_path)
    _render_input_section(projects, active_analyzer)
    _render_analysis_review_section(db_path=db_path)
    _render_saved_requirements_section(projects, db_path=db_path)
