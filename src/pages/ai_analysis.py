"""AI Analysis page for detecting, reviewing, and resolving requirement ambiguities."""

from pathlib import Path

import streamlit as st

from services.ambiguity_service import AMBIGUITY_CATEGORIES, AmbiguityDetectionEngine
from services.gemini_service import (
    GeminiAPIError,
    GeminiConfigError,
    GeminiRateLimitError,
    GeminiResponseError,
)
from services.settings_service import get_effective_model_config
from src.config import DEFAULT_DB_PATH
from src.database.repository import (
    approve_requirement_improvement,
    edit_ambiguity_finding,
    get_ambiguity_summary,
    list_ambiguity_issues,
    list_projects,
    list_requirements,
    submit_finding_review,
    update_ambiguity_issue_status,
)
from services.reanalysis_service import reanalyze_requirement
from src.models.schemas import (
    AmbiguityIssueCreate,
    AmbiguityIssueRecord,
    Project,
    SavedRequirement,
)
from src.ui.components import (
    render_ai_status_banner,
    render_empty_card,
    render_metric_grid,
    render_page_header,
    select_workspace_project,
)


def _render_audit_trigger_section(
    projects: list[Project],
    engine: AmbiguityDetectionEngine,
    db_path: Path,
) -> int | None:
    st.markdown(
        '<div class="sf-section-title">Run Ambiguity Audit</div>',
        unsafe_allow_html=True,
    )

    if not projects:
        st.warning("Create a project on the Dashboard and save requirements first.")
        return None

    selected_project = select_workspace_project(projects, widget_key="amb_target_project_id")
    selected_project_id = selected_project.id

    saved_reqs = list_requirements(project_id=selected_project_id, db_path=db_path)
    if not saved_reqs:
        st.markdown(
            '<div class="sf-card"><div class="sf-row-desc" style="margin:0;">'
            "This project has no saved requirements yet. Analyze and approve "
            "requirements on the <strong>Requirements</strong> page first."
            "</div></div>",
            unsafe_allow_html=True,
        )
        return selected_project_id

    req_map = {r.id: r for r in saved_reqs}
    selected_req_ids = st.multiselect(
        "Saved Requirements to Audit",
        options=list(req_map.keys()),
        default=list(req_map.keys()),
        format_func=lambda rid: f"{req_map[rid].requirement_id} — {req_map[rid].title}",
        key="amb_selected_req_ids",
    )

    run_clicked = st.button(
        "Run Ambiguity Analysis",
        icon=":material/policy:",
        type="primary",
        key="amb_run_analysis_btn",
    )

    if not run_clicked:
        return selected_project_id

    chosen_reqs: list[SavedRequirement] = [
        req_map[rid] for rid in selected_req_ids if rid in req_map
    ]
    if not chosen_reqs:
        st.error("Select at least one saved requirement to run ambiguity analysis.")
        return selected_project_id

    try:
        with st.spinner("Auditing requirements for ambiguity with Gemini..."):
            result = engine.analyze_saved_requirements(chosen_reqs)
    except (
        GeminiConfigError,
        GeminiRateLimitError,
        GeminiAPIError,
        GeminiResponseError,
        ValueError,
    ) as exc:
        st.error(str(exc))
        return selected_project_id

    if not result.issues:
        # Still run reanalysis with empty lists so any previously-open findings
        # for these requirements get marked Superseded.
        total_superseded = 0
        for req in chosen_reqs:
            r = reanalyze_requirement(
                project_id=selected_project_id,
                requirement_id=req.requirement_id,
                new_ambiguity_issues=[],
                new_criteria=[],
                new_scenarios=[],
                new_tests=[],
                db_path=db_path,
            )
            total_superseded += r.ambiguity_superseded
        superseded_note = f" ({total_superseded} prior finding(s) marked Superseded)" if total_superseded else ""
        st.session_state["amb_flash_message"] = (
            f"Ambiguity audit completed: 0 ambiguity issues detected.{superseded_note}"
        )
        st.rerun()

    req_id_lookup = {r.requirement_id.lower(): r.id for r in chosen_reqs}
    # Build AmbiguityIssueCreate records grouped by requirement_id.
    issues_by_req: dict[str, list[AmbiguityIssueCreate]] = {}
    for issue in result.issues:
        req_key = issue.requirement_id.lower()
        issues_by_req.setdefault(req_key, []).append(
            AmbiguityIssueCreate(
                project_id=selected_project_id,
                requirement_db_id=req_id_lookup.get(req_key),
                issue_id=issue.issue_id,
                requirement_id=issue.requirement_id,
                original_requirement=issue.original_requirement,
                issue_category=issue.issue_category,
                severity=issue.severity,
                explanation=issue.explanation,
                why_clarification_needed=issue.why_clarification_needed,
                suggested_clarification_question=issue.suggested_clarification_question,
                improved_requirement_example=issue.improved_requirement_example,
                status="Open",
                source_evidence=issue.source_evidence,
                confidence_estimate=issue.confidence_estimate,
                potential_impact=issue.potential_impact,
                recommended_action=issue.recommended_action,
            )
        )

    # For requirements with no new findings, pass an empty list so disappeared
    # findings from prior runs are marked Superseded.
    total_new = 0
    total_superseded = 0
    reanalysis_errors: list[str] = []
    for req in chosen_reqs:
        req_key = req.requirement_id.lower()
        req_issues = issues_by_req.get(req_key, [])
        reanalysis_result = reanalyze_requirement(
            project_id=selected_project_id,
            requirement_id=req.requirement_id,
            new_ambiguity_issues=req_issues,
            new_criteria=[],
            new_scenarios=[],
            new_tests=[],
            db_path=db_path,
        )
        total_new += reanalysis_result.ambiguity_new
        total_superseded += reanalysis_result.ambiguity_superseded
        reanalysis_errors.extend(reanalysis_result.errors)

    superseded_note = f", {total_superseded} superseded" if total_superseded else ""
    error_note = f" ({len(reanalysis_errors)} error(s))" if reanalysis_errors else ""
    st.session_state["amb_flash_message"] = (
        f"Ambiguity audit completed: {len(result.issues)} issue(s) identified "
        f"({total_new} new{superseded_note}{error_note})."
    )
    st.rerun()


def _render_issue_card(issue: AmbiguityIssueRecord, db_path: Path) -> None:
    header = (
        f"{issue.issue_id} | {issue.requirement_id} — {issue.issue_category} "
        f"[{issue.severity}] · {issue.status}"
    )

    with st.expander(header, expanded=(issue.severity == "High" and issue.status == "Open")):
        st.markdown(
            f"**Project:** {issue.project_name} &nbsp;|&nbsp; "
            f"**Severity:** {issue.severity} &nbsp;|&nbsp; "
            f"**Confidence:** {issue.confidence_estimate} &nbsp;|&nbsp; "
            f"**Status:** {issue.status} &nbsp;|&nbsp; "
            f"**Updated:** {issue.updated_at}"
        )

        st.markdown("**Original Requirement**")
        st.write(issue.original_requirement)

        if issue.source_evidence:
            st.markdown("**Source Evidence**")
            st.info(f'"{issue.source_evidence}"')

        col1, col2 = st.columns(2, gap="medium")
        with col1:
            st.markdown("**Explanation**")
            st.write(issue.explanation)
            st.markdown("**Why Clarification Is Needed**")
            st.write(issue.why_clarification_needed)
            if issue.potential_impact:
                st.markdown("**Potential Impact**")
                st.write(issue.potential_impact)
        with col2:
            st.markdown("**Suggested Clarification Question**")
            st.write(issue.suggested_clarification_question)
            st.markdown("**Improved Requirement Example**")
            st.write(issue.improved_requirement_example)
            if issue.recommended_action:
                st.markdown("**Recommended Action**")
                st.write(issue.recommended_action)

        if issue.edited_finding:
            st.markdown("---")
            st.markdown("**Edited Content (Reviewer)**")
            st.caption(
                "The original AI-generated content above is preserved unchanged. "
                "These values were supplied by the reviewer and stored separately."
            )
            for field, value in issue.edited_finding.items():
                st.markdown(f"**{field.replace('_', ' ').title()}** (edited)")
                st.write(value)

        # --- Edit Finding (T7: reviewer content edits) ---
        st.markdown("---")
        with st.expander("Edit Finding", expanded=False):
            st.caption(
                "Edits are stored separately; the original AI-generated finding is never modified. "
                "Saving an edit marks the finding as Edited and moves its status to Reviewed."
            )
            _EDIT_LABELS = {
                "issue_category": "Issue Category",
                "severity": "Severity",
                "explanation": "Explanation",
                "why_clarification_needed": "Why Clarification Is Needed",
                "suggested_clarification_question": "Suggested Clarification Question",
                "improved_requirement_example": "Improved Requirement Example",
                "source_evidence": "Source Evidence",
                "confidence_estimate": "Confidence",
                "potential_impact": "Potential Impact",
                "recommended_action": "Recommended Action",
            }

            def _current_value(field: str) -> str:
                if field in issue.edited_finding:
                    return issue.edited_finding[field]
                return str(getattr(issue, field) or "")

            with st.form(key=f"amb_edit_form_{issue.id}"):
                edit_a, edit_b = st.columns(2, gap="medium")
                with edit_a:
                    edit_severity = st.selectbox(
                        _EDIT_LABELS["severity"],
                        options=["High", "Medium", "Low"],
                        index=["High", "Medium", "Low"].index(_current_value("severity"))
                        if _current_value("severity") in ("High", "Medium", "Low")
                        else 0,
                        key=f"amb_edit_severity_{issue.id}",
                    )
                    edit_confidence = st.selectbox(
                        _EDIT_LABELS["confidence_estimate"],
                        options=["High", "Medium", "Low"],
                        index=["High", "Medium", "Low"].index(_current_value("confidence_estimate"))
                        if _current_value("confidence_estimate") in ("High", "Medium", "Low")
                        else 1,
                        key=f"amb_edit_confidence_{issue.id}",
                    )
                    edit_category = st.text_input(
                        _EDIT_LABELS["issue_category"],
                        value=_current_value("issue_category"),
                        key=f"amb_edit_category_{issue.id}",
                    )
                    edit_source_evidence = st.text_area(
                        _EDIT_LABELS["source_evidence"],
                        value=_current_value("source_evidence"),
                        height=80,
                        key=f"amb_edit_source_evidence_{issue.id}",
                    )
                    edit_potential_impact = st.text_area(
                        _EDIT_LABELS["potential_impact"],
                        value=_current_value("potential_impact"),
                        height=100,
                        key=f"amb_edit_impact_{issue.id}",
                    )
                with edit_b:
                    edit_explanation = st.text_area(
                        _EDIT_LABELS["explanation"],
                        value=_current_value("explanation"),
                        height=100,
                        key=f"amb_edit_explanation_{issue.id}",
                    )
                    edit_why_needed = st.text_area(
                        _EDIT_LABELS["why_clarification_needed"],
                        value=_current_value("why_clarification_needed"),
                        height=100,
                        key=f"amb_edit_why_{issue.id}",
                    )
                    edit_question = st.text_area(
                        _EDIT_LABELS["suggested_clarification_question"],
                        value=_current_value("suggested_clarification_question"),
                        height=100,
                        key=f"amb_edit_question_{issue.id}",
                    )
                    edit_improved = st.text_area(
                        _EDIT_LABELS["improved_requirement_example"],
                        value=_current_value("improved_requirement_example"),
                        height=100,
                        key=f"amb_edit_improved_{issue.id}",
                    )
                    edit_recommended = st.text_area(
                        _EDIT_LABELS["recommended_action"],
                        value=_current_value("recommended_action"),
                        height=100,
                        key=f"amb_edit_recommended_{issue.id}",
                    )
                edit_notes = st.text_input(
                    "Edit Notes (optional)",
                    value=issue.user_review_notes if issue.user_review_status == "Edited" else "",
                    key=f"amb_edit_notes_{issue.id}",
                    placeholder="Why the finding was edited…",
                )
                submitted = st.form_submit_button(
                    "Save Edits",
                    type="secondary",
                    use_container_width=True,
                )

            if submitted:
                candidate_edits = {
                    "issue_category": edit_category,
                    "severity": edit_severity,
                    "explanation": edit_explanation,
                    "why_clarification_needed": edit_why_needed,
                    "suggested_clarification_question": edit_question,
                    "improved_requirement_example": edit_improved,
                    "source_evidence": edit_source_evidence,
                    "confidence_estimate": edit_confidence,
                    "potential_impact": edit_potential_impact,
                    "recommended_action": edit_recommended,
                }
                # Only fields changed by the reviewer are submitted for persistence.
                changed_edits = {
                    field: value
                    for field, value in candidate_edits.items()
                    if value.strip() and value.strip() != str(getattr(issue, field) or "").strip()
                }
                if not changed_edits:
                    st.session_state["amb_flash_message"] = (
                        f"No changed fields to save for {issue.issue_id}."
                    )
                    st.rerun()
                else:
                    try:
                        edit_ambiguity_finding(
                            issue.id,
                            changed_edits,
                            review_notes=edit_notes,
                            db_path=db_path,
                        )
                        st.session_state["amb_flash_message"] = (
                            f"Edits saved for {issue.issue_id} "
                            f"(field(s): {', '.join(sorted(changed_edits))})."
                        )
                        st.rerun()
                    except ValueError as exc:
                        st.error(f"Could not save edits: {exc}")

        # --- Review Decision ---
        st.markdown("---")
        st.markdown("**Review Decision**")
        review_col1, review_col2, review_col3 = st.columns([2, 2, 1], vertical_alignment="bottom")
        review_options = ["Pending", "Accepted", "Rejected", "Requires Clarification"]
        current_review_idx = (
            review_options.index(issue.user_review_status)
            if issue.user_review_status in review_options
            else 0
        )
        with review_col1:
            chosen_review = st.selectbox(
                "Decision",
                options=review_options,
                index=current_review_idx,
                key=f"amb_review_decision_{issue.id}",
            )
        with review_col2:
            review_notes = st.text_input(
                "Review Notes (optional)",
                value=issue.user_review_notes,
                key=f"amb_review_notes_{issue.id}",
                placeholder="Reason, context, or follow-up action…",
            )
        with review_col3:
            if st.button(
                "Submit Review",
                type="primary",
                key=f"amb_review_submit_{issue.id}",
                width="stretch",
            ):
                submit_finding_review(
                    issue.id,
                    chosen_review,
                    review_notes,
                    db_path=db_path,
                )
                st.session_state["amb_flash_message"] = (
                    f"Review decision '{chosen_review}' recorded for {issue.issue_id}."
                )
                st.rerun()

        if issue.user_review_notes:
            st.caption(f"Last review note: {issue.user_review_notes}")

        # --- Issue Status + Improvement ---
        st.markdown("---")
        ctrl_col1, ctrl_col2, ctrl_col3 = st.columns([2, 1.5, 2], vertical_alignment="bottom")
        status_options = ["Open", "Reviewed", "Resolved"]
        current_idx = status_options.index(issue.status) if issue.status in status_options else 0

        with ctrl_col1:
            chosen_status = st.selectbox(
                "Issue Status",
                options=status_options,
                index=current_idx,
                key=f"amb_status_select_{issue.id}",
            )
        with ctrl_col2:
            if st.button(
                "Update Status",
                type="secondary",
                key=f"amb_status_btn_{issue.id}",
                width="stretch",
            ):
                update_ambiguity_issue_status(
                    issue.id,
                    chosen_status,
                    db_path=db_path,
                )
                st.session_state["amb_flash_message"] = (
                    f"Updated {issue.issue_id} status to '{chosen_status}'."
                )
                st.rerun()

        with ctrl_col3:
            if issue.improvement_approved:
                st.button(
                    "Improvement Approved",
                    disabled=True,
                    key=f"amb_approved_done_{issue.id}",
                    width="stretch",
                )
            elif st.button(
                "Approve Improvement",
                icon=":material/check:",
                type="primary",
                key=f"amb_approve_btn_{issue.id}",
                width="stretch",
            ):
                approve_requirement_improvement(issue.id, db_path=db_path)
                st.session_state["amb_flash_message"] = (
                    f"Approved suggested improvement for {issue.requirement_id} ({issue.issue_id})."
                )
                st.rerun()


def render_ai_analysis(
    db_path: Path = DEFAULT_DB_PATH,
    engine: AmbiguityDetectionEngine | None = None,
) -> None:
    """Render the AI Ambiguity Detection Engine workspace."""
    render_page_header(
        "AI Analysis",
        "Detect vague specifications, missing conditions, contradictions, and testability gaps",
    )

    flash = st.session_state.pop("amb_flash_message", None)
    if flash:
        st.success(flash)

    active_engine = (
        engine
        or st.session_state.get("ambiguity_engine")
        or AmbiguityDetectionEngine(config=get_effective_model_config(db_path))
    )
    render_ai_status_banner(
        is_configured=active_engine.is_configured(),
        model_name=active_engine.config.model_name,
        configured_text="Ambiguity Detection Engine is ready.",
        missing_text="run live ambiguity audits. Previously saved ambiguity findings remain available below.",
    )

    projects = list_projects(limit=100, db_path=db_path)
    _render_audit_trigger_section(projects, active_engine, db_path)

    st.markdown(
        '<div class="sf-section-title">Ambiguity Overview &amp; Findings</div>',
        unsafe_allow_html=True,
    )

    project_filter_options: dict[int | None, str] = {None: "All Projects"}
    for project in projects:
        project_filter_options[project.id] = project.name

    f_col1, f_col2, f_col3, f_col4 = st.columns(4, gap="medium")
    with f_col1:
        filter_project = st.selectbox(
            "Filter Project",
            options=list(project_filter_options.keys()),
            format_func=lambda pid: project_filter_options[pid],
            key="amb_filter_project",
        )
    with f_col2:
        filter_severity = st.selectbox(
            "Filter Severity",
            options=["All", "High", "Medium", "Low"],
            key="amb_filter_severity",
        )
    with f_col3:
        existing_all = list_ambiguity_issues(project_id=filter_project, db_path=db_path)
        dynamic_categories = sorted(
            {item.issue_category for item in existing_all} | set(AMBIGUITY_CATEGORIES)
        )
        filter_category = st.selectbox(
            "Filter Category",
            options=["All", *dynamic_categories],
            key="amb_filter_category",
        )
    with f_col4:
        filter_status = st.selectbox(
            "Filter Status",
            options=["All", "Open", "Reviewed", "Resolved"],
            key="amb_filter_status",
        )

    if st.button("Clear Filters", icon=":material/filter_alt_off:", key="amb_clear_filters"):
        for k in ("amb_filter_project", "amb_filter_severity", "amb_filter_category", "amb_filter_status"):
            st.session_state.pop(k, None)
        st.rerun()

    summary = get_ambiguity_summary(project_id=filter_project, db_path=db_path)
    render_metric_grid(
        [
            ("Total Issues Detected", str(summary["total"]), "Stored in SQLite"),
            ("High-Severity Issues", str(summary["high"]), "Blocks deterministic testing"),
            ("Medium-Severity Issues", str(summary["medium"]), "Missing rules or boundaries"),
            ("Low-Severity Issues", str(summary["low"]), "Minor clarifications"),
        ]
    )

    filtered_issues = list_ambiguity_issues(
        project_id=filter_project,
        severity=filter_severity,
        category=filter_category,
        status=filter_status,
        db_path=db_path,
    )

    st.markdown("<div style='height: 1rem;'></div>", unsafe_allow_html=True)

    if not filtered_issues:
        render_empty_card(
            "No ambiguity issues match the current filters. Run an ambiguity audit above or adjust the severity/category filters."
        )
        return

    table_rows = [
        {
            "Issue ID": item.issue_id,
            "Requirement ID": item.requirement_id,
            "Project": item.project_name,
            "Category": item.issue_category,
            "Severity": item.severity,
            "Status": item.status,
            "Improved": "Yes" if item.improvement_approved else "No",
            "Updated": item.updated_at,
        }
        for item in filtered_issues
    ]
    st.dataframe(table_rows, width="stretch", hide_index=True)

    st.markdown(
        '<div class="sf-section-title">Requirement-Specific Findings &amp; Clarifications</div>',
        unsafe_allow_html=True,
    )
    for issue in filtered_issues:
        _render_issue_card(issue, db_path=db_path)
