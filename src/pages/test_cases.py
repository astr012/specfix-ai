"""Test Cases page coordinator: Acceptance Criteria, Gherkin BDD, Playwright, and Results."""

from html import escape
from pathlib import Path

import streamlit as st

from services.playwright_service import (
    PlaywrightGeneratorService,
    PlaywrightTestRunner,
)
from services.settings_service import (
    get_effective_model_config,
    get_effective_playwright_timeout,
)
from services.test_synthesis_service import (
    AcceptanceCriteriaService,
    GherkinGeneratorService,
)
from src.config import DEFAULT_DB_PATH
from src.database.repository import (
    list_acceptance_criteria,
    list_ambiguity_issues,
    list_approved_requirements,
    list_gherkin_scenarios,
    list_playwright_tests,
    list_projects,
    reconcile_project_criteria,
)
from src.pages.test_cases_tabs.acceptance_criteria_tab import (
    render_acceptance_criteria_tab,
)
from src.pages.test_cases_tabs.execution_tab import render_execution_results_tab
from src.pages.test_cases_tabs.gherkin_tab import render_gherkin_scenarios_tab
from src.pages.test_cases_tabs.playwright_tab import render_playwright_tests_tab
from src.ui.components import (
    render_ai_status_banner,
    render_metric_grid,
    render_page_header,
    select_workspace_project,
)


def render_test_cases(
    db_path: Path = DEFAULT_DB_PATH,
    ac_service: AcceptanceCriteriaService | None = None,
    gherkin_service: GherkinGeneratorService | None = None,
    pw_service: PlaywrightGeneratorService | None = None,
    pw_runner: PlaywrightTestRunner | None = None,
) -> None:
    """Render Acceptance Criteria, Gherkin BDD, Playwright Tests, and Execution Results."""
    render_page_header(
        "Test Cases",
        "Synthesize acceptance criteria, Gherkin BDD specs, and executable Playwright E2E tests",
    )

    flash = st.session_state.pop("tc_flash_message", None)
    if flash:
        st.success(flash)

    effective_cfg = get_effective_model_config(db_path)
    effective_timeout = get_effective_playwright_timeout(db_path)

    active_ac_service = (
        ac_service
        or st.session_state.get("acceptance_criteria_service")
        or AcceptanceCriteriaService(config=effective_cfg)
    )
    active_gherkin_service = (
        gherkin_service
        or st.session_state.get("gherkin_generator_service")
        or GherkinGeneratorService(config=effective_cfg)
    )
    active_pw_service = (
        pw_service
        or st.session_state.get("playwright_generator_service")
        or PlaywrightGeneratorService(config=effective_cfg)
    )
    active_runner = (
        pw_runner
        or st.session_state.get("playwright_runner")
        or PlaywrightTestRunner(timeout_seconds=effective_timeout)
    )

    render_ai_status_banner(
        is_configured=active_ac_service.is_configured(),
        model_name=active_ac_service.config.model_name,
        configured_text="Test Synthesis Engine is ready. Only Approved requirements are eligible.",
        missing_text="generate acceptance criteria, Gherkin, and Playwright tests. Existing records remain editable below.",
    )

    projects = list_projects(limit=100, db_path=db_path)
    if not projects:
        st.warning("Create a project on the Dashboard before generating test cases.")
        return

    selected_project = select_workspace_project(projects, widget_key="tc_target_project_id")
    selected_project_id = selected_project.id

    reconcile_project_criteria(selected_project_id, db_path=db_path)

    approved_reqs = list_approved_requirements(
        project_id=selected_project_id,
        db_path=db_path,
    )
    project_issues = list_ambiguity_issues(
        project_id=selected_project_id,
        db_path=db_path,
    )
    unresolved_issues = [iss for iss in project_issues if iss.status != "Resolved"]

    all_criteria = list_acceptance_criteria(project_id=selected_project_id, db_path=db_path)
    draft_criteria = [c for c in all_criteria if c.status == "Draft"]
    approved_criteria = [c for c in all_criteria if c.status == "Approved"]
    rejected_criteria = [c for c in all_criteria if c.status == "Rejected"]
    clarification_criteria = [c for c in all_criteria if c.status == "Requires Clarification"]

    all_scenarios = list_gherkin_scenarios(project_id=selected_project_id, db_path=db_path)
    approved_scenarios = [s for s in all_scenarios if s.status == "Approved"]
    all_pw_tests = list_playwright_tests(project_id=selected_project_id, db_path=db_path)
    approved_pw_tests = [t for t in all_pw_tests if t.status == "Approved"]

    if unresolved_issues:
        issue_summary = ", ".join(
            f"{iss.issue_id} ({iss.requirement_id}, {iss.severity}/{iss.status})"
            for iss in unresolved_issues[:6]
        )
        st.markdown(
            '<div class="sf-notice">'
            f"<strong>Unresolved Ambiguities ({len(unresolved_issues)}):</strong> "
            f"{escape(issue_summary)}. Criteria touching unconfirmed behavior require "
            "ambiguity resolution on <strong>AI Analysis</strong> or a documented manual override."
            "</div>",
            unsafe_allow_html=True,
        )

    render_metric_grid(
        [
            ("Approved Requirements", str(len(approved_reqs)), "Eligible for synthesis"),
            ("Gherkin Scenarios", str(len(all_scenarios)), f"{len(approved_scenarios)} approved"),
            ("Playwright Tests", str(len(all_pw_tests)), f"{len(approved_pw_tests)} approved"),
            ("Unresolved Ambiguities", str(len(unresolved_issues)), "Open / Reviewed findings"),
        ]
    )
    render_metric_grid(
        [
            ("Total Criteria", str(len(all_criteria)), "All generated records"),
            ("Draft Criteria", str(len(draft_criteria)), "Pending review"),
            ("Approved Criteria", str(len(approved_criteria)), "Ready for Gherkin BDD"),
            ("Rejected Criteria", str(len(rejected_criteria)), "Excluded from Gherkin"),
            ("Requires Clarification", str(len(clarification_criteria)), "Blocked until resolved"),
        ]
    )

    st.markdown("<div style='height: 1rem;'></div>", unsafe_allow_html=True)

    tab_ac, tab_gherkin, tab_pw, tab_exec = st.tabs(
        [
            "Acceptance Criteria",
            "Gherkin Scenarios",
            "Generated Playwright Tests",
            "Test Execution Results",
        ]
    )
    with tab_ac:
        render_acceptance_criteria_tab(
            selected_project=selected_project,
            approved_reqs=approved_reqs,
            ac_service=active_ac_service,
            db_path=db_path,
        )
    with tab_gherkin:
        render_gherkin_scenarios_tab(
            selected_project=selected_project,
            approved_reqs=approved_reqs,
            gherkin_service=active_gherkin_service,
            db_path=db_path,
        )
    with tab_pw:
        render_playwright_tests_tab(
            selected_project=selected_project,
            pw_service=active_pw_service,
            runner=active_runner,
            db_path=db_path,
        )
    with tab_exec:
        render_execution_results_tab(
            selected_project=selected_project,
            db_path=db_path,
        )
