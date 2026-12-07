"""Subsection A: Acceptance Criteria generation, filtering, quality audit, editing, and approval."""

from pathlib import Path

import streamlit as st

from services.bdd_validator import QualityValidationError
from services.criteria_audit import audit_requirement_coverage
from services.gemini_service import (
    GeminiAPIError,
    GeminiConfigError,
    GeminiRateLimitError,
    GeminiResponseError,
)
from services.test_synthesis_service import AcceptanceCriteriaService
from src.database.repository import (
    delete_acceptance_criterion,
    list_acceptance_criteria,
    list_ambiguity_issues,
    list_audit_events,
    save_acceptance_criteria,
    update_acceptance_criterion,
)
from src.models.schemas import (
    AcceptanceCriterionRecord,
    Project,
    SavedRequirement,
)
from src.ui.components import render_empty_card


def _render_criterion_card(item: AcceptanceCriterionRecord, db_path: Path) -> None:
    overlap_badge = f" · Overlap: {item.overlap_with}" if item.overlap_with else ""
    header = (
        f"{item.criterion_id} | Req: {item.requirement_id} — {item.title} "
        f"[{item.priority}] · {item.status}{overlap_badge}"
    )
    should_expand = item.status in ("Draft", "Requires Clarification") or bool(item.overlap_with)
    with st.expander(header, expanded=should_expand):
        st.markdown(
            f"**Linked Requirement:** `{item.requirement_id}` &nbsp;|&nbsp; "
            f"**Type:** {item.scenario_type} &nbsp;|&nbsp; "
            f"**Created:** {item.created_at} &nbsp;|&nbsp; "
            f"**Updated:** {item.updated_at}"
        )

        if item.test_objective:
            st.markdown(f"**Test Objective:** {item.test_objective}")
        if item.source_requirement_ref:
            st.caption(f"Source Requirement Reference: `{item.source_requirement_ref}`")

        if item.overlap_with:
            st.warning(
                f"Duplicate / Overlap detected with `{item.overlap_with}` on `{item.requirement_id}`. "
                "Review and either reject or delete the redundant criterion."
            )
        if item.clarification_reason:
            st.warning(f"Clarification Required: {item.clarification_reason}")
        if item.quality_flags:
            st.caption("Quality Audit Flags: " + " | ".join(item.quality_flags))
        if item.manual_override_reason:
            st.info(f"Documented Manual Override: {item.manual_override_reason}")

        if item.preconditions:
            st.markdown("**Preconditions**")
            for pre in item.preconditions:
                st.markdown(f"- {pre}")

        c1, c2 = st.columns([2, 1], gap="medium")
        with c1:
            edited_title = st.text_input(
                "Criterion Title",
                value=item.title,
                key=f"ac_title_{item.id}",
            )
        with c2:
            priority_opts = ["High", "Medium", "Low"]
            p_idx = priority_opts.index(item.priority) if item.priority in priority_opts else 1
            edited_priority = st.selectbox(
                "Priority",
                options=priority_opts,
                index=p_idx,
                key=f"ac_priority_{item.id}",
            )

        edited_desc = st.text_area(
            "Description",
            value=item.description,
            height=80,
            key=f"ac_desc_{item.id}",
        )
        b1, b2 = st.columns(2, gap="medium")
        with b1:
            edited_behavior = st.text_area(
                "Expected Behavior",
                value=item.expected_behavior,
                height=80,
                key=f"ac_behavior_{item.id}",
            )
        with b2:
            edited_outcome = st.text_area(
                "Expected Outcome",
                value=item.expected_outcome,
                height=80,
                key=f"ac_outcome_{item.id}",
            )

        override_reason = ""
        if item.clarification_reason or item.manual_override_reason:
            override_reason = st.text_input(
                "Manual Override Justification (required to approve unresolved clarification, >= 10 chars)",
                value=item.manual_override_reason,
                placeholder="Document explicit stakeholder confirmation before approving...",
                key=f"ac_override_{item.id}",
            )

        btn_col1, btn_col2, btn_col3, btn_col4 = st.columns(
            [1.4, 1.3, 1.4, 1.1],
            vertical_alignment="bottom",
        )
        status_opts = ["Draft", "Approved", "Rejected", "Requires Clarification"]
        s_idx = status_opts.index(item.status) if item.status in status_opts else 0

        with btn_col1:
            chosen_status = st.selectbox(
                "Criterion Status",
                options=status_opts,
                index=s_idx,
                key=f"ac_status_{item.id}",
            )
        with btn_col2:
            if st.button(
                "Save Changes",
                type="secondary",
                key=f"ac_save_btn_{item.id}",
                width="stretch",
            ):
                if (
                    len(edited_title.strip()) < 2
                    or len(edited_desc.strip()) < 5
                    or len(edited_behavior.strip()) < 5
                    or len(edited_outcome.strip()) < 5
                ):
                    st.error("Title, description, expected behavior, and outcome cannot be blank.")
                else:
                    try:
                        updated = update_acceptance_criterion(
                            record_id=item.id,
                            title=edited_title,
                            description=edited_desc,
                            expected_behavior=edited_behavior,
                            expected_outcome=edited_outcome,
                            priority=edited_priority,
                            status=chosen_status,
                            db_path=db_path,
                            manual_override_reason=override_reason,
                        )
                        st.session_state["tc_flash_message"] = (
                            f"Updated {item.criterion_id} ({updated.status if updated else chosen_status})."
                        )
                        st.rerun()
                    except ValueError as exc:
                        st.error(str(exc))
        with btn_col3:
            if item.status == "Approved":
                st.button(
                    "Approved",
                    disabled=True,
                    key=f"ac_approved_badge_{item.id}",
                    width="stretch",
                )
            elif st.button(
                "Approve Criterion",
                icon=":material/check:",
                type="primary",
                key=f"ac_approve_btn_{item.id}",
                width="stretch",
            ):
                if (
                    len(edited_title.strip()) < 2
                    or len(edited_desc.strip()) < 5
                    or len(edited_behavior.strip()) < 5
                    or len(edited_outcome.strip()) < 5
                ):
                    st.error("Complete all required criterion fields before approving.")
                else:
                    try:
                        update_acceptance_criterion(
                            record_id=item.id,
                            title=edited_title,
                            description=edited_desc,
                            expected_behavior=edited_behavior,
                            expected_outcome=edited_outcome,
                            priority=edited_priority,
                            status="Approved",
                            db_path=db_path,
                            manual_override_reason=override_reason,
                            reconfirm_approval=True,
                        )
                        st.session_state["tc_flash_message"] = (
                            f"Approved acceptance criterion {item.criterion_id}."
                        )
                        st.rerun()
                    except ValueError as exc:
                        st.error(str(exc))
        with btn_col4:
            ac_confirm_key = f"confirm_delete_ac_{item.id}"
            if st.session_state.get(ac_confirm_key):
                st.warning(f"Delete criterion '{item.criterion_id}'?")
                ac_yes_col, ac_cancel_col = st.columns(2)
                with ac_yes_col:
                    if st.button(
                        "Yes, Delete",
                        type="primary",
                        key=f"confirm_yes_ac_{item.id}",
                    ):
                        delete_acceptance_criterion(item.id, db_path=db_path)
                        st.session_state.pop(ac_confirm_key, None)
                        st.session_state["tc_flash_message"] = (
                            f"Deleted acceptance criterion {item.criterion_id} and linked children."
                        )
                        st.rerun()
                with ac_cancel_col:
                    if st.button("Cancel", key=f"confirm_cancel_ac_{item.id}"):
                        st.session_state.pop(ac_confirm_key, None)
                        st.rerun()
            else:
                if st.button(
                    "Delete",
                    icon=":material/delete:",
                    type="secondary",
                    key=f"ac_delete_btn_{item.id}",
                    width="stretch",
                ):
                    st.session_state[ac_confirm_key] = True
                    st.rerun()


def render_acceptance_criteria_tab(
    selected_project: Project,
    approved_reqs: list[SavedRequirement],
    ac_service: AcceptanceCriteriaService,
    db_path: Path,
) -> None:
    """Render Acceptance Criteria generation, filters, quality audit, summary table, and review cards."""
    st.markdown(
        '<div class="sf-section-title">Acceptance Criteria</div>',
        unsafe_allow_html=True,
    )

    project_issues = list_ambiguity_issues(project_id=selected_project.id, db_path=db_path)

    if not approved_reqs:
        render_empty_card(
            "No approved requirements found for this project. Analyze and save approved requirements on the Requirements page first."
        )
    else:
        req_map = {req.id: req for req in approved_reqs}
        selected_req_ids = st.multiselect(
            "Approved Requirements for Criteria Synthesis",
            options=list(req_map.keys()),
            default=list(req_map.keys()),
            format_func=lambda rid: f"{req_map[rid].requirement_id} — {req_map[rid].title}",
            key="tc_selected_req_ids",
        )

        if st.button(
            "Generate Acceptance Criteria",
            icon=":material/checklist:",
            type="primary",
            key="tc_generate_ac_btn",
        ):
            chosen = [req_map[rid] for rid in selected_req_ids if rid in req_map]
            try:
                with st.spinner("Generating acceptance criteria with Gemini..."):
                    response = ac_service.generate_criteria(
                        chosen,
                        open_issues=[iss for iss in project_issues if iss.status != "Resolved"],
                    )
                saved = save_acceptance_criteria(
                    selected_project.id,
                    response.criteria,
                    db_path=db_path,
                )
                st.session_state["tc_flash_message"] = (
                    f"Generated {len(response.criteria)} criterion(s) "
                    f"({len(saved)} new record(s) saved to SQLite)."
                )
                st.rerun()
            except (
                QualityValidationError,
                GeminiConfigError,
                GeminiRateLimitError,
                GeminiAPIError,
                GeminiResponseError,
                ValueError,
            ) as exc:
                st.error(str(exc))

    all_project_criteria = list_acceptance_criteria(project_id=selected_project.id, db_path=db_path)
    coverage_gaps = audit_requirement_coverage(approved_reqs, all_project_criteria)
    if coverage_gaps:
        with st.expander(f"Coverage Gaps Detected ({len(coverage_gaps)})", expanded=True):
            for gap in coverage_gaps:
                st.markdown(f"- {gap}")

    f1, f2, f3 = st.columns(3, gap="medium")
    with f1:
        priority_filter = st.selectbox(
            "Filter by Priority",
            options=["All", "High", "Medium", "Low"],
            key="tc_ac_priority_filter",
        )
    with f2:
        status_filter = st.selectbox(
            "Filter by Status",
            options=["All", "Draft", "Approved", "Rejected", "Requires Clarification"],
            key="tc_ac_status_filter",
        )
    with f3:
        scenario_type_filter = st.selectbox(
            "Filter by Scenario Type",
            options=[
                "All",
                "Positive",
                "Negative",
                "Boundary",
                "Validation",
                "Error Handling",
                "Security",
                "Session",
                "Performance",
                "Regression",
            ],
            key="tc_ac_scenario_type_filter",
        )

    if st.button("Clear Filters", icon=":material/filter_alt_off:", key="tc_ac_clear_filters"):
        for k in ("tc_ac_priority_filter", "tc_ac_status_filter", "tc_ac_scenario_type_filter"):
            st.session_state.pop(k, None)
        st.rerun()

    criteria_list = list_acceptance_criteria(
        project_id=selected_project.id,
        priority=priority_filter,
        status=status_filter,
        scenario_type=scenario_type_filter,
        db_path=db_path,
    )

    if not criteria_list:
        render_empty_card("No acceptance criteria match the selected filters.")
    else:
        table_rows = [
            {
                "Criterion ID": item.criterion_id,
                "Requirement ID": item.requirement_id,
                "Source Ref": item.source_requirement_ref or item.requirement_id,
                "Title": item.title,
                "Scenario Type": item.scenario_type,
                "Test Objective": item.test_objective,
                "Priority": item.priority,
                "Status": item.status,
                "Quality / Overlap": (
                    f"Overlap: {item.overlap_with}"
                    if item.overlap_with
                    else ("; ".join(item.quality_flags[:2]) if item.quality_flags else "Clean")
                ),
                "Updated": item.updated_at,
            }
            for item in criteria_list
        ]
        st.dataframe(table_rows, width="stretch", hide_index=True)

        for item in criteria_list:
            _render_criterion_card(item, db_path=db_path)

    audit_events = list_audit_events(project_id=selected_project.id, limit=30, db_path=db_path)
    if audit_events:
        with st.expander(f"Decision & Override Audit Trail ({len(audit_events)})", expanded=False):
            audit_rows = [
                {
                    "Time": ev.created_at,
                    "Entity": f"{ev.entity_type} {ev.entity_id}",
                    "Action": ev.action,
                    "Transition": f"{ev.previous_status or '-'} -> {ev.new_status or '-'}",
                    "Reason / Notes": ev.reason or ev.details,
                }
                for ev in audit_events
            ]
            st.dataframe(audit_rows, width="stretch", hide_index=True)
