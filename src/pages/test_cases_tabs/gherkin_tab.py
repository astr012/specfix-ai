"""Subsection B: Gherkin BDD generation, editing, approval, and .feature export."""

from pathlib import Path
import re

import streamlit as st

from services.bdd_validator import (
    QualityValidationError,
    build_feature_file_content,
    validate_gherkin_text,
)
from services.gemini_service import (
    GeminiAPIError,
    GeminiConfigError,
    GeminiRateLimitError,
    GeminiResponseError,
)
from services.test_synthesis_service import GherkinGeneratorService
from src.database.repository import (
    delete_gherkin_scenario,
    list_acceptance_criteria,
    list_gherkin_scenarios,
    save_gherkin_scenarios,
    update_gherkin_scenario,
)
from src.models.schemas import (
    GherkinScenarioRecord,
    Project,
    SavedRequirement,
)
from src.ui.components import render_empty_card


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", value.lower()).strip("_")
    return slug or "specfix_scenarios"


def _render_scenario_card(
    scn: GherkinScenarioRecord,
    project_name: str,
    db_path: Path,
) -> None:
    header = (
        f"{scn.scenario_id} | Req: {scn.requirement_id} | Crit: {scn.criterion_id} "
        f"— {scn.scenario_title} · {scn.status}"
    )
    with st.expander(header, expanded=(scn.status == "Draft")):
        st.markdown(
            f"**Feature:** {scn.feature_title} &nbsp;|&nbsp; "
            f"**Requirement ID:** `{scn.requirement_id}` &nbsp;|&nbsp; "
            f"**Criterion ID:** `{scn.criterion_id}` &nbsp;|&nbsp; "
            f"**Category:** {scn.test_category} &nbsp;|&nbsp; "
            f"**Updated:** {scn.updated_at}"
        )

        st.code(scn.gherkin_text, language="gherkin")

        edited_title = st.text_input(
            "Scenario Title",
            value=scn.scenario_title,
            key=f"scn_title_{scn.id}",
        )
        edited_gherkin = st.text_area(
            "Edit Gherkin Scenario",
            value=scn.gherkin_text,
            height=170,
            key=f"scn_text_{scn.id}",
        )

        c1, c2, c3, c4, c5 = st.columns([1.3, 1.2, 1.3, 1.3, 0.9], vertical_alignment="bottom")
        status_opts = ["Draft", "Approved", "Rejected"]
        s_idx = status_opts.index(scn.status) if scn.status in status_opts else 0

        with c1:
            chosen_status = st.selectbox(
                "Scenario Status",
                options=status_opts,
                index=s_idx,
                key=f"scn_status_{scn.id}",
            )
        with c2:
            if st.button(
                "Save Scenario",
                type="secondary",
                key=f"scn_save_btn_{scn.id}",
                width="stretch",
            ):
                violations = validate_gherkin_text(edited_gherkin)
                if len(edited_title.strip()) < 2:
                    st.error("Scenario title must be at least 2 characters.")
                elif violations:
                    st.error(f"Invalid Gherkin structure: {'; '.join(violations)}")
                else:
                    try:
                        updated = update_gherkin_scenario(
                            record_id=scn.id,
                            scenario_title=edited_title,
                            gherkin_text=edited_gherkin,
                            status=chosen_status,
                            db_path=db_path,
                        )
                        st.session_state["tc_flash_message"] = (
                            f"Saved scenario {scn.scenario_id} ({updated.status if updated else chosen_status})."
                        )
                        st.rerun()
                    except ValueError as exc:
                        st.error(str(exc))
        with c3:
            if scn.status == "Approved":
                st.button(
                    "Approved",
                    disabled=True,
                    key=f"scn_approved_badge_{scn.id}",
                    width="stretch",
                )
            elif st.button(
                "Approve Scenario",
                icon=":material/check:",
                type="primary",
                key=f"scn_approve_btn_{scn.id}",
                width="stretch",
            ):
                violations = validate_gherkin_text(edited_gherkin)
                if len(edited_title.strip()) < 2:
                    st.error("Scenario title must be at least 2 characters.")
                elif violations:
                    st.error(f"Invalid Gherkin structure: {'; '.join(violations)}")
                else:
                    try:
                        update_gherkin_scenario(
                            record_id=scn.id,
                            scenario_title=edited_title,
                            gherkin_text=edited_gherkin,
                            status="Approved",
                            db_path=db_path,
                            reconfirm_approval=True,
                        )
                        st.session_state["tc_flash_message"] = (
                            f"Approved Gherkin scenario {scn.scenario_id}."
                        )
                        st.rerun()
                    except ValueError as exc:
                        st.error(str(exc))
        with c4:
            try:
                single_feature = build_feature_file_content(
                    feature_title=scn.feature_title or project_name,
                    scenarios=[scn],
                )
                st.download_button(
                    label="Download .feature",
                    data=single_feature,
                    file_name=f"{_slugify(scn.scenario_id)}_{_slugify(scn.scenario_title)}.feature",
                    mime="text/plain",
                    key=f"scn_download_btn_{scn.id}",
                    width="stretch",
                )
            except QualityValidationError as exc:
                st.caption(str(exc))
        with c5:
            scn_confirm_key = f"confirm_delete_scn_{scn.id}"
            if st.session_state.get(scn_confirm_key):
                st.warning(f"Delete **{scn.scenario_id}**? Linked Playwright tests will also be removed.")
                cs1, cs2 = st.columns(2)
                with cs1:
                    if st.button("Yes, Delete", type="primary", key=f"scn_del_yes_{scn.id}"):
                        delete_gherkin_scenario(scn.id, db_path=db_path)
                        st.session_state.pop(scn_confirm_key, None)
                        st.session_state["tc_flash_message"] = (
                            f"Deleted scenario {scn.scenario_id} and linked Playwright tests."
                        )
                        st.rerun()
                with cs2:
                    if st.button("Cancel", key=f"scn_del_cancel_{scn.id}"):
                        st.session_state.pop(scn_confirm_key, None)
                        st.rerun()
            else:
                if st.button(
                    "Delete",
                    icon=":material/delete:",
                    type="secondary",
                    key=f"scn_delete_btn_{scn.id}",
                    width="stretch",
                ):
                    st.session_state[scn_confirm_key] = True
                    st.rerun()


def render_gherkin_scenarios_tab(
    selected_project: Project,
    approved_reqs: list[SavedRequirement],
    gherkin_service: GherkinGeneratorService,
    db_path: Path,
) -> None:
    """Render Gherkin synthesis, editing, approval, and .feature downloads."""
    st.markdown(
        '<div class="sf-section-title">Gherkin Scenarios</div>',
        unsafe_allow_html=True,
    )

    all_criteria = list_acceptance_criteria(project_id=selected_project.id, db_path=db_path)
    blocked_criteria = [c for c in all_criteria if c.status in ("Requires Clarification", "Rejected")]
    if blocked_criteria:
        st.caption(
            f"{len(blocked_criteria)} criterion(s) marked Requires Clarification or Rejected are "
            "excluded from Gherkin synthesis until resolved and approved."
        )

    approved_criteria = [c for c in all_criteria if c.status == "Approved"]

    if not approved_criteria:
        render_empty_card(
            "No approved acceptance criteria found for this project. Approve at least one acceptance criterion in Acceptance Criteria first."
        )
    else:
        crit_map = {item.id: item for item in approved_criteria}
        selected_crit_ids = st.multiselect(
            "Approved Acceptance Criteria for BDD Synthesis",
            options=list(crit_map.keys()),
            default=list(crit_map.keys()),
            format_func=lambda cid: (
                f"{crit_map[cid].criterion_id} ({crit_map[cid].requirement_id}) — {crit_map[cid].title}"
            ),
            key="tc_selected_crit_ids",
        )

        if st.button(
            "Generate Gherkin Scenarios",
            icon=":material/code:",
            type="primary",
            key="tc_generate_gherkin_btn",
        ):
            chosen_criteria = [crit_map[cid] for cid in selected_crit_ids if cid in crit_map]
            try:
                with st.spinner("Generating Gherkin BDD scenarios with Gemini..."):
                    response = gherkin_service.generate_scenarios(
                        approved_criteria=chosen_criteria,
                        approved_requirements=approved_reqs,
                    )
                saved = save_gherkin_scenarios(
                    selected_project.id,
                    response.scenarios,
                    db_path=db_path,
                )
                st.session_state["tc_flash_message"] = (
                    f"Generated {len(response.scenarios)} Gherkin scenario(s) "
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

    scn_status_filter = st.selectbox(
        "Filter Scenarios by Status",
        options=["All", "Draft", "Approved", "Rejected"],
        key="tc_scn_status_filter",
    )
    if st.button("Clear", icon=":material/filter_alt_off:", key="tc_scn_clear_filter"):
        st.session_state.pop("tc_scn_status_filter", None)
        st.rerun()

    scenarios = list_gherkin_scenarios(
        project_id=selected_project.id,
        status=scn_status_filter,
        db_path=db_path,
    )

    if not scenarios:
        render_empty_card("No Gherkin scenarios match the selected filter.")
        return

    table_rows = [
        {
            "Scenario ID": scn.scenario_id,
            "Requirement ID": scn.requirement_id,
            "Criterion ID": scn.criterion_id,
            "Category": scn.test_category,
            "Type": scn.scenario_type,
            "Scenario Title": scn.scenario_title,
            "Status": scn.status,
            "Updated": scn.updated_at,
        }
        for scn in scenarios
    ]
    st.dataframe(table_rows, width="stretch", hide_index=True)

    try:
        bundle_content = build_feature_file_content(
            feature_title=selected_project.name,
            scenarios=scenarios,
        )
        st.download_button(
            label="Download All as .feature File",
            data=bundle_content,
            file_name=f"{_slugify(selected_project.name)}.feature",
            mime="text/plain",
            icon=":material/download:",
            key="tc_download_all_feature_btn",
        )
    except QualityValidationError as exc:
        st.warning(str(exc))

    for scn in scenarios:
        _render_scenario_card(scn, selected_project.name, db_path=db_path)
