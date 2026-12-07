"""Subsection C: Playwright test synthesis, script editing, approval, and execution."""

from pathlib import Path

import streamlit as st

from services.gemini_service import (
    GeminiAPIError,
    GeminiConfigError,
    GeminiRateLimitError,
    GeminiResponseError,
)
from services.playwright_service import (
    PlaywrightGeneratorService,
    PlaywrightTestRunner,
)
from services.playwright_validator import (
    PlaywrightValidationError,
    validate_playwright_script,
)
from src.database.repository import (
    delete_playwright_test,
    list_approved_gherkin_scenarios,
    list_playwright_tests,
    save_playwright_tests,
    update_playwright_test,
)
from src.models.schemas import PlaywrightTestRecord, Project
from src.ui.components import render_empty_card


def _render_playwright_test_card(test: PlaywrightTestRecord, db_path: Path) -> None:
    header = (
        f"{test.test_id} | Req: {test.requirement_id} | Scn: {test.scenario_id} "
        f"— {test.test_description[:70]} · {test.status}"
    )
    with st.expander(header, expanded=(test.status == "Draft")):
        st.markdown(
            f"**Test ID:** `{test.test_id}` &nbsp;|&nbsp; "
            f"**Requirement ID:** `{test.requirement_id}` &nbsp;|&nbsp; "
            f"**Criterion ID:** `{test.criterion_id}` &nbsp;|&nbsp; "
            f"**Scenario ID:** `{test.scenario_id}` &nbsp;|&nbsp; "
            f"**Updated:** {test.updated_at}"
        )

        st.markdown("**Assertions**")
        for assertion in test.assertions:
            st.markdown(f"- {assertion}")

        st.code(test.script_code, language="python")

        edited_desc = st.text_input(
            "Test Description",
            value=test.test_description,
            key=f"pw_desc_{test.id}",
        )
        edited_script = st.text_area(
            "Edit Playwright Script",
            value=test.script_code,
            height=210,
            key=f"pw_script_{test.id}",
        )

        c1, c2, c3, c4 = st.columns([1.3, 1.3, 1.4, 1.0], vertical_alignment="bottom")
        status_opts = ["Draft", "Approved", "Rejected"]
        s_idx = status_opts.index(test.status) if test.status in status_opts else 0

        with c1:
            chosen_status = st.selectbox(
                "Test Status",
                options=status_opts,
                index=s_idx,
                key=f"pw_status_{test.id}",
            )
        with c2:
            if st.button(
                "Save Script",
                type="secondary",
                key=f"pw_save_btn_{test.id}",
                width="stretch",
            ):
                violations = validate_playwright_script(edited_script)
                if len(edited_desc.strip()) < 5:
                    st.error("Test description must be at least 5 characters.")
                elif violations:
                    st.error(f"Script validation failed: {'; '.join(violations)}")
                else:
                    updated = update_playwright_test(
                        record_id=test.id,
                        test_description=edited_desc,
                        script_code=edited_script,
                        status=chosen_status,
                        db_path=db_path,
                    )
                    st.session_state["tc_flash_message"] = (
                        f"Saved Playwright test {test.test_id} ({updated.status if updated else chosen_status})."
                    )
                    st.rerun()
        with c3:
            if test.status == "Approved":
                st.button(
                    "Approved",
                    disabled=True,
                    key=f"pw_approved_badge_{test.id}",
                    width="stretch",
                )
            elif st.button(
                "Approve Test",
                icon=":material/check:",
                type="primary",
                key=f"pw_approve_btn_{test.id}",
                width="stretch",
            ):
                violations = validate_playwright_script(edited_script)
                if len(edited_desc.strip()) < 5:
                    st.error("Test description must be at least 5 characters.")
                elif violations:
                    st.error(f"Script validation failed: {'; '.join(violations)}")
                else:
                    update_playwright_test(
                        record_id=test.id,
                        test_description=edited_desc,
                        script_code=edited_script,
                        status="Approved",
                        db_path=db_path,
                        reconfirm_approval=True,
                    )
                    st.session_state["tc_flash_message"] = (
                        f"Approved Playwright test {test.test_id}."
                    )
                    st.rerun()
        with c4:
            pw_confirm_key = f"confirm_delete_pw_{test.id}"
            if st.session_state.get(pw_confirm_key):
                st.warning(f"Delete **{test.test_id}**? Execution history for this test will also be removed.")
                cp1, cp2 = st.columns(2)
                with cp1:
                    if st.button("Yes, Delete", type="primary", key=f"pw_del_yes_{test.id}"):
                        delete_playwright_test(test.id, db_path=db_path)
                        st.session_state.pop(pw_confirm_key, None)
                        st.session_state["tc_flash_message"] = (
                            f"Deleted Playwright test {test.test_id} and execution history."
                        )
                        st.rerun()
                with cp2:
                    if st.button("Cancel", key=f"pw_del_cancel_{test.id}"):
                        st.session_state.pop(pw_confirm_key, None)
                        st.rerun()
            else:
                if st.button(
                    "Delete",
                    icon=":material/delete:",
                    type="secondary",
                    key=f"pw_delete_btn_{test.id}",
                    width="stretch",
                ):
                    st.session_state[pw_confirm_key] = True
                    st.rerun()


def render_playwright_tests_tab(
    selected_project: Project,
    pw_service: PlaywrightGeneratorService,
    runner: PlaywrightTestRunner,
    db_path: Path,
) -> None:
    """Render Playwright generation, script review, approval, and execution controls."""
    st.markdown(
        '<div class="sf-section-title">Generated Playwright Tests</div>',
        unsafe_allow_html=True,
    )

    approved_scenarios = list_approved_gherkin_scenarios(
        project_id=selected_project.id,
        db_path=db_path,
    )

    if not approved_scenarios:
        render_empty_card(
            "No approved Gherkin scenarios found for this project. Approve at least one scenario in Gherkin Scenarios first."
        )
    else:
        scn_map = {scn.id: scn for scn in approved_scenarios}
        selected_scn_ids = st.multiselect(
            "Approved Gherkin Scenarios for Playwright Synthesis",
            options=list(scn_map.keys()),
            default=list(scn_map.keys()),
            format_func=lambda sid: (
                f"{scn_map[sid].scenario_id} ({scn_map[sid].requirement_id}) — {scn_map[sid].scenario_title}"
            ),
            key="tc_selected_scn_ids",
        )

        if st.button(
            "Generate Playwright Tests",
            icon=":material/smart_toy:",
            type="primary",
            key="tc_generate_pw_btn",
        ):
            chosen_scenarios = [scn_map[sid] for sid in selected_scn_ids if sid in scn_map]
            try:
                with st.spinner("Generating Playwright tests with Gemini..."):
                    response = pw_service.generate_tests(chosen_scenarios)
                saved = save_playwright_tests(
                    selected_project.id,
                    response.tests,
                    db_path=db_path,
                )
                st.session_state["tc_flash_message"] = (
                    f"Generated {len(response.tests)} Playwright test(s) "
                    f"({len(saved)} new record(s) saved to SQLite)."
                )
                st.rerun()
            except (
                PlaywrightValidationError,
                GeminiConfigError,
                GeminiRateLimitError,
                GeminiAPIError,
                GeminiResponseError,
                ValueError,
            ) as exc:
                st.error(str(exc))

    pw_filter_col, pw_clear_col = st.columns([3, 1], gap="small")
    with pw_filter_col:
        pw_status_filter = st.selectbox(
            "Filter by Status",
            options=["All", "Draft", "Approved", "Rejected"],
            key="tc_pw_status_filter",
        )
    with pw_clear_col:
        if st.button("Clear", icon=":material/filter_alt_off:", key="tc_pw_clear_filter"):
            st.session_state.pop("tc_pw_status_filter", None)
            st.rerun()

    all_tests = list_playwright_tests(
        project_id=selected_project.id,
        status=pw_status_filter,
        db_path=db_path,
    )

    if not all_tests:
        render_empty_card("No Playwright tests match the selected filter.")
        return

    table_rows = [
        {
            "Test ID": item.test_id,
            "Requirement ID": item.requirement_id,
            "Criterion ID": item.criterion_id,
            "Scenario ID": item.scenario_id,
            "Description": item.test_description,
            "Status": item.status,
            "Updated": item.updated_at,
        }
        for item in all_tests
    ]
    st.dataframe(table_rows, width="stretch", hide_index=True)

    approved_tests = list_playwright_tests(
        project_id=selected_project.id,
        status="Approved",
        db_path=db_path,
    )
    if approved_tests:
        exec_map = {t.id: t for t in approved_tests}
        selected_exec_ids = st.multiselect(
            "Select Approved Tests to Execute Against Sample Auth App",
            options=list(exec_map.keys()),
            default=list(exec_map.keys()),
            format_func=lambda tid: (
                f"{exec_map[tid].test_id} ({exec_map[tid].scenario_id}) — {exec_map[tid].test_description[:55]}"
            ),
            key="tc_selected_exec_test_ids",
        )
        if st.button(
            "Execute Approved Playwright Tests",
            icon=":material/play_arrow:",
            type="primary",
            key="tc_execute_pw_btn",
        ):
            chosen_tests = [exec_map[tid] for tid in selected_exec_ids if tid in exec_map]
            try:
                with st.spinner("Running isolated Playwright Chromium tests against sample auth app..."):
                    outcomes = runner.run_approved_tests(chosen_tests, db_path=db_path)
                passed_cnt = sum(1 for r in outcomes if r.execution_status == "Passed")
                failed_cnt = len(outcomes) - passed_cnt
                st.session_state["tc_flash_message"] = (
                    f"Executed {len(outcomes)} approved test(s): "
                    f"{passed_cnt} Passed, {failed_cnt} Failed/Error."
                )
                st.rerun()
            except PlaywrightValidationError as exc:
                st.error(str(exc))

    for item in all_tests:
        _render_playwright_test_card(item, db_path=db_path)
