"""T5: Requirement Explorer — searchable, filterable requirement browsing with traceability links."""

from pathlib import Path

import streamlit as st

from services.completeness_service import (
    RequirementCompletenessScore,
    score_requirement,
)
from src.config import DEFAULT_DB_PATH
from src.database.repository import (
    list_acceptance_criteria,
    list_ambiguity_issues,
    list_gherkin_scenarios,
    list_playwright_tests,
    list_projects,
    list_requirements,
    list_test_execution_results,
)
from src.models.schemas import (
    AcceptanceCriterionRecord,
    AmbiguityIssueRecord,
    Project,
    SavedRequirement,
)
from src.ui.components import (
    render_chip_row,
    render_empty_card,
    render_page_header,
    select_workspace_project,
)

SEARCH_MODES = (
    "All Fields",
    "Requirement ID",
    "Keyword",
    "Actor",
    "Entity",
)

ANALYSIS_STATUS_FILTERS = ("All", "Approved", "Pending", "Reviewed")
SEVERITY_FILTERS = ("All", "High", "Medium", "Low")
REVIEW_STATUS_FILTERS = ("All", "Open", "Reviewed", "Resolved")

# T5: sections counted for completeness (10 intelligence groups + 3 structured spec groups)
INTELLIGENCE_SECTIONS: tuple[tuple[str, str], ...] = (
    ("Keywords", "keywords"),
    ("Actors", "actors"),
    ("Entities", "entities"),
    ("Actions", "actions"),
    ("Conditions", "conditions"),
    ("Constraints", "constraints"),
    ("Outcomes", "outcomes"),
    ("Dependencies", "dependencies"),
    ("Missing Information", "missing_information"),
    ("Contradictions", "contradictions"),
)
SPEC_STRUCTURE_FIELDS: tuple[tuple[str, str], ...] = (
    ("Acceptance Conditions", "acceptance_conditions"),
    ("Edge Cases", "edge_cases"),
    ("Business Rules", "business_rules"),
)


def _haystack(req: SavedRequirement) -> str:
    parts: list[str] = [
        req.requirement_id,
        req.title,
        req.requirement_description,
        req.user_story or "",
        req.requirement_category,
        *req.functional_requirements,
        *req.non_functional_requirements,
        *req.acceptance_conditions,
        *req.business_rules,
        *req.edge_cases,
    ]
    return " ".join(parts).lower()


def _intelligence_values(req: SavedRequirement, field: str) -> list[str]:
    items = getattr(req, field, None) or []
    return [getattr(i, "value", str(i)) for i in items if getattr(i, "value", str(i)).strip()]


def _all_intelligence_values(req: SavedRequirement) -> list[str]:
    values: list[str] = []
    for _, field in INTELLIGENCE_SECTIONS:
        values.extend(_intelligence_values(req, field))
    return values


def matches_search(
    req: SavedRequirement,
    term: str,
    mode: str = "All Fields",
) -> bool:
    """Deterministic search matcher supporting ID, keyword, actor, and entity modes."""
    cleaned = (term or "").strip().lower()
    if not cleaned:
        return True

    if mode == "Requirement ID":
        return cleaned in req.requirement_id.lower()
    if mode == "Actor":
        return any(cleaned in v.lower() for v in _intelligence_values(req, "actors"))
    if mode == "Entity":
        return any(cleaned in v.lower() for v in _intelligence_values(req, "entities"))
    if mode == "Keyword":
        return cleaned in _haystack(req) or any(
            cleaned in v.lower() for v in _intelligence_values(req, "keywords")
        )
    # All Fields: ID + keyword corpus + actors + entities
    return (
        cleaned in req.requirement_id.lower()
        or cleaned in _haystack(req)
        or any(
            cleaned in v.lower()
            for v in _intelligence_values(req, "actors") + _intelligence_values(req, "entities")
        )
    )


def compute_completeness(req: SavedRequirement) -> dict[str, object]:
    """Report populated vs missing fields without scoring (T6 will add the scoring service)."""
    populated: list[str] = []
    missing: list[str] = []
    for label, field in INTELLIGENCE_SECTIONS:
        (populated if _intelligence_values(req, field) else missing).append(label)
    for label, field in SPEC_STRUCTURE_FIELDS:
        values = getattr(req, field, None) or []
        (populated if values else missing).append(label)
    total = len(INTELLIGENCE_SECTIONS) + len(SPEC_STRUCTURE_FIELDS)
    return {
        "populated": populated,
        "missing": missing,
        "populated_count": len(populated),
        "total": total,
    }


def group_related_records(
    issues: list[AmbiguityIssueRecord],
    criteria: list[AcceptanceCriterionRecord],
) -> dict[str, dict[str, list]]:
    """Index ambiguity findings and acceptance criteria by lowercased requirement ID."""
    grouped: dict[str, dict[str, list]] = {}
    for iss in issues:
        grouped.setdefault(iss.requirement_id.strip().lower(), {"issues": [], "criteria": []})[
            "issues"
        ].append(iss)
    for crit in criteria:
        grouped.setdefault(crit.requirement_id.strip().lower(), {"issues": [], "criteria": []})[
            "criteria"
        ].append(crit)
    return grouped


def filter_requirements(
    requirements: list[SavedRequirement],
    issues: list[AmbiguityIssueRecord],
    search_term: str = "",
    search_mode: str = "All Fields",
    analysis_status: str = "All",
    severity: str = "All",
    review_status: str = "All",
) -> list[SavedRequirement]:
    """Apply search, analysis-status, severity, and review-status filters."""
    grouped = group_related_records(issues, [])

    result: list[SavedRequirement] = []
    for req in requirements:
        if not matches_search(req, search_term, search_mode):
            continue
        if analysis_status != "All" and req.analysis_status != analysis_status:
            continue
        if severity != "All" or review_status != "All":
            req_issues = grouped.get(req.requirement_id.strip().lower(), {}).get("issues", [])
            if severity != "All" and not any(i.severity == severity for i in req_issues):
                continue
            if review_status != "All" and not any(i.status == review_status for i in req_issues):
                continue
        result.append(req)
    return result


def _render_original_text_block(req: SavedRequirement) -> None:
    original = (req.original_text or "").strip() or req.requirement_description
    st.markdown("**Original Requirement Text (Source Document)**")
    st.markdown(
        f'<div class="sf-notice" style="white-space:pre-wrap;">{original}</div>',
        unsafe_allow_html=True,
    )
    st.caption("Text as captured from the submitted specification — not modified by AI extraction.")


def _render_intelligence_section(req: SavedRequirement) -> None:
    st.markdown("**AI-Extracted Intelligence** (Gemini — verify before use)")
    any_present = False
    c1, c2 = st.columns(2, gap="medium")
    chip_fields = ("keywords", "entities", "actors", "actions")
    with c1:
        for label, field in INTELLIGENCE_SECTIONS:
            if field in chip_fields:
                values = _intelligence_values(req, field)
                if values:
                    any_present = True
                render_chip_row(label, values)
    with c2:
        for label, field in INTELLIGENCE_SECTIONS:
            if field not in chip_fields:
                values = _intelligence_values(req, field)
                if values:
                    any_present = True
                    st.markdown(f"**{label}**")
                    for v in values:
                        st.markdown(f"- {v}")
    if not any_present:
        st.caption(
            "No AI-extracted intelligence available for this requirement (legacy or pre-T2 record)."
        )


def _render_completeness(
    req: SavedRequirement,
    score: RequirementCompletenessScore,
) -> None:
    badge_class = {
        "Green": "sf-badge sf-badge-success",
        "Amber": "sf-badge sf-badge-accent",
        "Red": "sf-badge",
    }.get(score.status, "sf-badge")

    st.markdown(
        f'**Completeness Score:** {score.overall_score}/100 '
        f'&nbsp; <span class="{badge_class}">{score.status}</span>',
        unsafe_allow_html=True,
    )

    info = compute_completeness(req)
    st.caption(
        f"{info['populated_count']}/{info['total']} structured fields populated"
    )

    if score.deductions:
        with st.expander(f"Score Deductions ({len(score.deductions)})", expanded=False):
            for deduction in score.deductions:
                st.markdown(f"- **-{deduction.points:g} pts** — {deduction.reason}")
    else:
        st.caption("No completeness deductions: this requirement is fully covered.")

    if score.missing_information:
        st.markdown("**Missing Information**")
        for item in score.missing_information:
            st.markdown(f"- {item}")

    if score.improvement_suggestions:
        st.markdown("**Improvement Suggestions**")
        for item in score.improvement_suggestions:
            st.markdown(f"- {item}")


def _render_related_records(
    req: SavedRequirement,
    related: dict[str, list],
    selected_project: Project,
) -> None:
    issues = related.get("issues", [])
    criteria = related.get("criteria", [])

    st.markdown(
        f"**Related Records** — {len(issues)} ambiguity finding(s), "
        f"{len(criteria)} acceptance criteria linked to this requirement."
    )
    if not issues and not criteria:
        st.caption("No ambiguity findings or acceptance criteria reference this requirement yet.")
        return

    rel_c1, rel_c2 = st.columns(2, gap="medium")
    with rel_c1:
        st.markdown("**Ambiguity Findings**")
        if issues:
            for iss in issues:
                st.markdown(
                    f"- `{iss.issue_id}` — {iss.issue_category} · "
                    f"Severity: {iss.severity} · Status: {iss.status}"
                )
            if st.button(
                "Open in AI Analysis",
                icon=":material/hub:",
                key=f"exp_nav_ai_{req.id}",
            ):
                st.session_state["active_page"] = "AI Analysis"
                st.session_state["active_project_id"] = selected_project.id
                st.rerun()
        else:
            st.caption("None.")
    with rel_c2:
        st.markdown("**Acceptance Criteria**")
        if criteria:
            for crit in criteria:
                st.markdown(
                    f"- `{crit.criterion_id}` — {crit.scenario_type} · "
                    f"Priority: {crit.priority} · Status: {crit.status}"
                )
            if st.button(
                "Open in Test Cases",
                icon=":material/checklist:",
                key=f"exp_nav_tc_{req.id}",
            ):
                st.session_state["active_page"] = "Test Cases"
                st.session_state["active_project_id"] = selected_project.id
                st.rerun()
        else:
            st.caption("None.")


def _render_requirement_card(
    req: SavedRequirement,
    related: dict[str, list],
    selected_project: Project,
    score: RequirementCompletenessScore,
) -> None:
    header = (
        f"{req.requirement_id} — {req.title} [{req.requirement_category}] "
        f"({req.analysis_status})"
    )
    with st.expander(header, expanded=False):
        st.markdown(
            f"**Project:** {req.project_name or selected_project.name} &nbsp;|&nbsp; "
            f"**Status:** {req.analysis_status} &nbsp;|&nbsp; "
            f"**Created:** {req.created_at}"
        )
        _render_original_text_block(req)
        _render_intelligence_section(req)
        _render_completeness(req, score)
        _render_related_records(req, related, selected_project)


def render_requirement_explorer(db_path: Path = DEFAULT_DB_PATH) -> None:
    """Render the searchable, filterable Requirement Explorer view."""
    render_page_header(
        "Requirement Explorer",
        "Search saved requirements by ID, keyword, actor, or entity and trace linked records",
    )

    projects = list_projects(limit=100, db_path=db_path)
    if not projects:
        render_empty_card(
            "No projects exist yet. Create a project on the Dashboard to start saving requirements."
        )
        return

    selected_project = select_workspace_project(
        projects,
        widget_key="explorer_project_id",
        label="Explorer Project",
    )

    requirements = list_requirements(project_id=selected_project.id, limit=500, db_path=db_path)
    if not requirements:
        render_empty_card(
            "This project has no saved requirements. Analyze a specification on the Requirements page first."
        )
        return

    issues = list_ambiguity_issues(project_id=selected_project.id, limit=500, db_path=db_path)
    criteria = list_acceptance_criteria(
        project_id=selected_project.id, limit=500, db_path=db_path
    )
    scenarios = list_gherkin_scenarios(
        project_id=selected_project.id, limit=500, db_path=db_path
    )
    playwright_tests = list_playwright_tests(
        project_id=selected_project.id, limit=500, db_path=db_path
    )
    executions = list_test_execution_results(
        project_id=selected_project.id, limit=500, db_path=db_path
    )
    related_by_req = group_related_records(issues, criteria)

    scores_by_req: dict[str, RequirementCompletenessScore] = {
        r.requirement_id.strip().lower(): score_requirement(
            r,
            ambiguity_issues=issues,
            criteria=criteria,
            scenarios=scenarios,
            playwright_tests=playwright_tests,
            executions=executions,
        )
        for r in requirements
    }

    s_col, m_col = st.columns([3, 1], gap="medium")
    with s_col:
        search_term = st.text_input(
            "Search",
            placeholder="e.g. REQ-101, password, Administrator, session token...",
            key="exp_search_term",
        )
    with m_col:
        search_mode = st.selectbox(
            "Search Field",
            options=SEARCH_MODES,
            key="exp_search_mode",
        )

    f1, f2, f3 = st.columns(3, gap="medium")
    with f1:
        analysis_status = st.selectbox(
            "Analysis Status",
            options=ANALYSIS_STATUS_FILTERS,
            key="exp_analysis_status_filter",
        )
    with f2:
        severity = st.selectbox(
            "Finding Severity",
            options=SEVERITY_FILTERS,
            key="exp_severity_filter",
        )
    with f3:
        review_status = st.selectbox(
            "Finding Review Status",
            options=REVIEW_STATUS_FILTERS,
            key="exp_review_status_filter",
        )

    if st.button("Clear Filters", icon=":material/filter_alt_off:", key="exp_clear_filters"):
        for k in ("exp_search_term", "exp_search_mode", "exp_analysis_status_filter", "exp_severity_filter", "exp_review_status_filter"):
            st.session_state.pop(k, None)
        st.rerun()

    filtered = filter_requirements(
        requirements,
        issues,
        search_term=search_term,
        search_mode=search_mode,
        analysis_status=analysis_status,
        severity=severity,
        review_status=review_status,
    )

    st.caption(
        f"{len(filtered)} of {len(requirements)} requirement(s) match the current search and filters "
        f"({len(issues)} ambiguity finding(s), {len(criteria)} acceptance criteria in project)."
    )

    if not filtered:
        render_empty_card("No requirements match the current search and filters.")
        return

    table_rows = [
        {
            "Requirement ID": r.requirement_id,
            "Title": r.title,
            "Category": r.requirement_category,
            "Status": r.analysis_status,
            "Intelligence Fields": compute_completeness(r)["populated_count"],
            "Score": scores_by_req[r.requirement_id.strip().lower()].overall_score,
            "Score Status": scores_by_req[r.requirement_id.strip().lower()].status,
            "Findings": len(related_by_req.get(r.requirement_id.strip().lower(), {}).get("issues", [])),
            "Criteria": len(related_by_req.get(r.requirement_id.strip().lower(), {}).get("criteria", [])),
            "Created": r.created_at,
        }
        for r in filtered
    ]
    st.dataframe(table_rows, width="stretch", hide_index=True)

    for req in filtered:
        related = related_by_req.get(req.requirement_id.strip().lower(), {"issues": [], "criteria": []})
        _render_requirement_card(
            req,
            related,
            selected_project,
            scores_by_req[req.requirement_id.strip().lower()],
        )
