"""Comprehensive regression & corrective-audit tests for SpecFix AI workflow integrity."""

from pathlib import Path
from types import SimpleNamespace

import pytest
from streamlit.testing.v1 import AppTest

from services.bdd_validator import QualityValidationError, ensure_approved_criteria, validate_acceptance_criteria
from services.criteria_audit import audit_criterion_against_requirement, audit_requirement_coverage, is_semantic_duplicate
from services.gemini_service import BaseGeminiService, GeminiResponseError
from services.reporting_service import build_project_report
from src.config import GeminiModelConfig
from src.database import connection, repository, seed
from src.models.schemas import (
    AcceptanceCriteriaGenerationResponse,
    AmbiguityIssueCreate,
    GeneratedAcceptanceCriterion,
    GeneratedGherkinScenario,
    GeneratedPlaywrightTest,
    ProjectCreate,
    SavedRequirementCreate,
)


def _patch_db_path(monkeypatch, db_path: Path) -> None:
    import app as app_module
    import services.reporting_service as reporting_svc
    import services.settings_service as settings_svc
    import src.config as config_mod
    import src.database.ambiguity_repo as amb_repo
    import src.database.parity_repo as parity_repo
    import src.database.projects_repo as proj_repo
    import src.database.repository as repo_module
    import src.database.requirements_repo as req_repo
    import src.database.seed as seed_mod
    import src.database.settings_repo as settings_repo
    import src.database.test_cases_repo as tc_repo
    import src.pages.ai_analysis as ai_page
    import src.pages.code_parity as parity_page
    import src.pages.dashboard as dash_page
    import src.pages.reports as reports_page
    import src.pages.requirements as req_page
    import src.pages.settings as settings_page
    import src.pages.test_cases as tc_page
    import src.ui.components as components_mod

    for mod in (
        app_module,
        config_mod,
        connection,
        seed_mod,
        repo_module,
        proj_repo,
        req_repo,
        amb_repo,
        tc_repo,
        parity_repo,
        settings_repo,
        reporting_svc,
        settings_svc,
        dash_page,
        req_page,
        ai_page,
        tc_page,
        parity_page,
        reports_page,
        settings_page,
        components_mod,
    ):
        if hasattr(mod, "DEFAULT_DB_PATH"):
            monkeypatch.setattr(mod, "DEFAULT_DB_PATH", db_path)


def _seed_auth_project(db_path: Path) -> int:
    connection.init_db(db_path)
    proj = repository.create_project(
        ProjectCreate(name="Login Auth Audit", description="Auth spec audit"),
        db_path=db_path,
    )
    reqs = repository.save_requirements(
        [
            SavedRequirementCreate(
                project_id=proj.id,
                requirement_id="REQ-001",
                title="Successful Login",
                requirement_description="Users log in with registered email and password.",
                requirement_category="Functional",
                functional_requirements=["Validate credentials against database."],
                edge_cases=["User inputs an email with trailing whitespaces"],
                analysis_status="Approved",
            ),
            SavedRequirementCreate(
                project_id=proj.id,
                requirement_id="REQ-003",
                title="Empty Input Validation",
                requirement_description="Show field validation errors when required fields are blank.",
                requirement_category="Validation",
                edge_cases=[
                    "Both fields are empty",
                    "Only email field is empty",
                    "Only password field is empty",
                    "Fields contain only whitespace characters",
                ],
                analysis_status="Approved",
            ),
            SavedRequirementCreate(
                project_id=proj.id,
                requirement_id="REQ-004",
                title="Post-Login Redirection",
                requirement_description="Redirect user to dashboard URL upon authentication.",
                requirement_category="Functional",
                functional_requirements=["Establish session and redirect to dashboard."],
                analysis_status="Approved",
            ),
            SavedRequirementCreate(
                project_id=proj.id,
                requirement_id="REQ-006",
                title="Login Response Time",
                requirement_description="The login request should respond quickly.",
                requirement_category="Performance",
                functional_requirements=["Process login authentication request."],
                analysis_status="Approved",
            ),
        ],
        db_path=db_path,
    )
    req_map = {r.requirement_id: r.id for r in reqs}
    repository.save_ambiguity_issues(
        [
            AmbiguityIssueCreate(
                project_id=proj.id,
                requirement_db_id=req_map["REQ-001"],
                issue_id="BND-001",
                requirement_id="REQ-001",
                original_requirement="Users log in with registered email and password.",
                issue_category="Input Normalization",
                severity="Low",
                explanation="Email whitespace trimming and lowercasing are not explicitly stated.",
                why_clarification_needed="Avoid guessing normalization behavior.",
                suggested_clarification_question="Should email whitespace be trimmed and lowercased?",
                improved_requirement_example="System trims leading/trailing whitespace and lowercases email before matching.",
                status="Open",
            ),
            AmbiguityIssueCreate(
                project_id=proj.id,
                requirement_db_id=req_map["REQ-006"],
                issue_id="AMB-006",
                requirement_id="REQ-006",
                original_requirement="The login request should respond quickly.",
                issue_category="Subjective Term",
                severity="Medium",
                explanation="No response time latency threshold is defined.",
                why_clarification_needed="Cannot assert pass/fail without numeric bounds.",
                suggested_clarification_question="What exact maximum latency in ms defines acceptable response time?",
                improved_requirement_example="The login API responds within 500 ms at the 95th percentile under normal load.",
                status="Open",
            ),
        ],
        db_path=db_path,
    )
    return proj.id


def test_criteria_breakdown_metrics_ambiguity_gating_and_overrides(tmp_path: Path) -> None:
    db_path = tmp_path / "audit_metrics.db"
    pid = _seed_auth_project(db_path)

    saved = repository.save_acceptance_criteria(
        pid,
        [
            GeneratedAcceptanceCriterion(
                criterion_id="AC-001-01",
                requirement_id="REQ-001",
                title="Valid Credentials Login",
                description="Verify valid registered user can log in.",
                preconditions=["Registered user exists"],
                expected_behavior="System authenticates credentials.",
                expected_outcome="User is redirected to dashboard.",
                priority="High",
                scenario_type="Positive",
            ),
            GeneratedAcceptanceCriterion(
                criterion_id="AC-001-02",
                requirement_id="REQ-001",
                title="Login with Trailing Whitespaces in Email",
                description="Verify whitespace in email is trimmed.",
                preconditions=["Registered user exists"],
                expected_behavior="The system trims whitespace from the email input.",
                expected_outcome="User is authenticated cleanly.",
                priority="Low",
                scenario_type="Boundary",
            ),
            GeneratedAcceptanceCriterion(
                criterion_id="AC-006-01",
                requirement_id="REQ-006",
                title="Login Response Time Under Normal Load",
                description="Verify login request completes within acceptable performance threshold.",
                preconditions=["System operational"],
                expected_behavior="System responds swiftly within acceptable threshold.",
                expected_outcome="Login finishes without noticeable delay.",
                priority="Medium",
                scenario_type="Boundary",
            ),
            GeneratedAcceptanceCriterion(
                criterion_id="AC-004-02",
                requirement_id="REQ-004",
                title="Back Button Restriction Post-Login",
                description="Verify pressing Back does not allow unauthorized bypass.",
                preconditions=["Authenticated user on dashboard"],
                expected_behavior="The session remains secure and protected.",
                expected_outcome="Unauthorized access loops or bypasses are prevented.",
                priority="Medium",
                scenario_type="Negative",
            ),
            GeneratedAcceptanceCriterion(
                criterion_id="AC-003-01",
                requirement_id="REQ-003",
                title="Empty Email and Password",
                description="Both fields empty trigger validation.",
                preconditions=["On login page"],
                expected_behavior="Validation errors shown for both missing fields.",
                expected_outcome="Submission is blocked.",
                priority="High",
                scenario_type="Validation",
            ),
        ],
        db_path=db_path,
    )

    by_code = {c.criterion_id: c for c in saved}
    assert by_code["AC-001-01"].status == "Draft"
    assert by_code["AC-001-02"].status == "Requires Clarification"
    assert "BND-001" in by_code["AC-001-02"].clarification_reason
    assert by_code["AC-006-01"].status == "Requires Clarification"
    assert "AMB-006" in by_code["AC-006-01"].clarification_reason
    assert by_code["AC-004-02"].status == "Requires Clarification"
    assert any("non-observable" in f.lower() for f in by_code["AC-004-02"].quality_flags)

    # Approve clean AC-001-01, reject AC-004-02
    repository.update_acceptance_criterion(
        by_code["AC-001-01"].id,
        by_code["AC-001-01"].title,
        by_code["AC-001-01"].description,
        by_code["AC-001-01"].expected_behavior,
        by_code["AC-001-01"].expected_outcome,
        "High",
        "Approved",
        db_path=db_path,
    )
    repository.update_acceptance_criterion(
        by_code["AC-004-02"].id,
        by_code["AC-004-02"].title,
        by_code["AC-004-02"].description,
        by_code["AC-004-02"].expected_behavior,
        by_code["AC-004-02"].expected_outcome,
        "Medium",
        "Rejected",
        db_path=db_path,
    )

    # Attempting to approve AC-006-01 without override justification must fail
    with pytest.raises(ValueError, match="documented override reason"):
        repository.update_acceptance_criterion(
            by_code["AC-006-01"].id,
            by_code["AC-006-01"].title,
            by_code["AC-006-01"].description,
            by_code["AC-006-01"].expected_behavior,
            by_code["AC-006-01"].expected_outcome,
            "Medium",
            "Approved",
            db_path=db_path,
        )

    # Documented override succeeds and records audit trail
    overridden = repository.update_acceptance_criterion(
        by_code["AC-001-02"].id,
        by_code["AC-001-02"].title,
        by_code["AC-001-02"].description,
        by_code["AC-001-02"].expected_behavior,
        by_code["AC-001-02"].expected_outcome,
        "Low",
        "Approved",
        db_path=db_path,
        manual_override_reason="Product owner confirmed whitespace trimming in sprint triage.",
    )
    assert overridden is not None
    assert overridden.status == "Approved"
    assert "sprint triage" in overridden.manual_override_reason

    events = repository.list_audit_events(project_id=pid, db_path=db_path)
    assert any(ev.action == "Manual Override Approved" and ev.entity_id == "AC-001-02" for ev in events)

    # Verify live DashboardMetrics breakdown matches SQLite counts (total=5: 1 Draft, 2 Approved, 1 Rejected, 1 Clarif)
    metrics = repository.get_dashboard_metrics(db_path=db_path)
    assert metrics.total_criteria == 5
    assert metrics.draft_criteria == 1
    assert metrics.approved_criteria == 2
    assert metrics.rejected_criteria == 1
    assert metrics.clarification_criteria == 1


def test_semantic_duplicate_detection_and_missing_edge_case_coverage(tmp_path: Path) -> None:
    db_path = tmp_path / "dup_and_gaps.db"
    pid = _seed_auth_project(db_path)

    batch = [
        GeneratedAcceptanceCriterion(
            criterion_id="AC-003-01",
            requirement_id="REQ-003",
            title="Validation for Empty Email and Password Fields",
            description="Submitting form with both fields empty blocks submission.",
            preconditions=["On login page"],
            expected_behavior="Form submission is blocked and errors shown for both missing fields.",
            expected_outcome="User stays on login page with validation errors.",
            priority="High",
            scenario_type="Validation",
        ),
        GeneratedAcceptanceCriterion(
            criterion_id="AC-003-02",
            requirement_id="REQ-003",
            title="Validation for Whitespace-Only Fields",
            description="Entering only whitespace characters into email or password triggers validation.",
            preconditions=["On login page"],
            expected_behavior="System treats whitespace-only inputs as empty and blocks submission.",
            expected_outcome="Validation error messages are displayed.",
            priority="Medium",
            scenario_type="Validation",
        ),
        GeneratedAcceptanceCriterion(
            criterion_id="AC-003-03",
            requirement_id="REQ-003",
            title="Validation Error for Empty Password Field",
            description="Leaving only password empty blocks submission.",
            preconditions=["On login page"],
            expected_behavior="Form submission is blocked and validation error shown for password field.",
            expected_outcome="Validation message shown for missing password.",
            priority="High",
            scenario_type="Validation",
        ),
        GeneratedAcceptanceCriterion(
            criterion_id="AC-003-04",
            requirement_id="REQ-003",
            title="Validation Error for Whitespace-Only Inputs",
            description="Inputting only whitespace characters into email or password fields triggers validation.",
            preconditions=["On login page"],
            expected_behavior="System treats whitespace-only inputs as empty fields and blocks submission.",
            expected_outcome="Validation messages displayed for incomplete fields.",
            priority="Medium",
            scenario_type="Validation",
        ),
    ]

    assert is_semantic_duplicate(batch[1], batch[3]) is True
    assert is_semantic_duplicate(batch[0], batch[2]) is False

    validated = validate_acceptance_criteria(batch, {"REQ-003"})
    assert [c.criterion_id for c in validated] == ["AC-003-01", "AC-003-02", "AC-003-03"]

    saved = repository.save_acceptance_criteria(pid, validated, db_path=db_path)
    assert len(saved) == 3

    reqs = repository.list_approved_requirements(project_id=pid, db_path=db_path)
    gaps = audit_requirement_coverage(reqs, saved)
    assert any("REQ-003" in g and "Only email field is empty" in g for g in gaps)

    # Duplicate requirement_id prevention
    dup_reqs = repository.save_requirements(
        [
            SavedRequirementCreate(
                project_id=pid,
                requirement_id="REQ-003",
                title="Duplicate Attempt",
                requirement_description="Should be ignored.",
                analysis_status="Approved",
            )
        ],
        db_path=db_path,
    )
    assert dup_reqs == []


def test_material_edit_parent_change_and_cascading_deletion_no_orphans(tmp_path: Path) -> None:
    db_path = tmp_path / "cascade.db"
    pid = _seed_auth_project(db_path)

    crits = repository.save_acceptance_criteria(
        pid,
        [
            GeneratedAcceptanceCriterion(
                criterion_id="AC-001-01",
                requirement_id="REQ-001",
                title="Valid Login",
                description="Registered user logs in.",
                preconditions=["User exists"],
                expected_behavior="Credentials authenticated.",
                expected_outcome="Redirected to dashboard.",
                priority="High",
                scenario_type="Positive",
            )
        ],
        db_path=db_path,
    )
    ac = crits[0]

    # Unapproved criterion cannot pass Gherkin gate or DB save gate
    with pytest.raises(QualityValidationError, match="Unapproved"):
        ensure_approved_criteria([ac])

    with pytest.raises(ValueError, match="Draft"):
        repository.save_gherkin_scenarios(
            pid,
            [
                GeneratedGherkinScenario(
                    scenario_id="SCN-001",
                    requirement_id="REQ-001",
                    criterion_id="AC-001-01",
                    feature_title="Auth",
                    scenario_title="Valid login",
                    scenario_type="Scenario",
                    test_category="Positive",
                    gherkin_text="Scenario: Valid login\n  Given user exists\n  When user logs in\n  Then user sees dashboard",
                )
            ],
            db_path=db_path,
        )

    approved_ac = repository.update_acceptance_criterion(
        ac.id, ac.title, ac.description, ac.expected_behavior, ac.expected_outcome,
        "High", "Approved", db_path=db_path,
    )
    assert approved_ac is not None and approved_ac.status == "Approved"

    scns = repository.save_gherkin_scenarios(
        pid,
        [
            GeneratedGherkinScenario(
                scenario_id="SCN-001",
                requirement_id="REQ-001",
                criterion_id="AC-001-01",
                feature_title="Auth",
                scenario_title="Valid login",
                scenario_type="Scenario",
                test_category="Positive",
                gherkin_text="Scenario: Valid login\n  Given user exists\n  When user logs in\n  Then user sees dashboard",
            )
        ],
        db_path=db_path,
    )
    approved_scn = repository.update_gherkin_scenario(
        scns[0].id, scns[0].scenario_title, scns[0].gherkin_text, "Approved", db_path=db_path
    )
    assert approved_scn is not None and approved_scn.status == "Approved"

    pws = repository.save_playwright_tests(
        pid,
        [
            GeneratedPlaywrightTest(
                test_id="PW-001",
                requirement_id="REQ-001",
                criterion_id="AC-001-01",
                scenario_id="SCN-001",
                test_description="Login navigates to dashboard",
                assertions=["Dashboard heading visible"],
                script_code="def test_login(page):\n    assert page is not None\n",
            )
        ],
        db_path=db_path,
    )
    repository.update_playwright_test(
        pws[0].id, pws[0].test_description, pws[0].script_code, "Approved", db_path=db_path
    )

    # Material edit on AC invalidates its Approved status and linked Approved scenario
    edited_ac = repository.update_acceptance_criterion(
        ac.id,
        ac.title,
        "Updated login validation rule with new lock condition.",
        ac.expected_behavior,
        ac.expected_outcome,
        "High",
        "Approved",
        db_path=db_path,
    )
    assert edited_ac is not None
    assert edited_ac.status == "Draft"
    refetched_scn = repository.list_gherkin_scenarios(project_id=pid, db_path=db_path)[0]
    assert refetched_scn.status == "Draft"

    # Parent requirement improvement propagation resets downstream approvals & flags AC
    issues = repository.list_ambiguity_issues(project_id=pid, db_path=db_path)
    bnd = next(i for i in issues if i.issue_id == "BND-001")
    repository.approve_requirement_improvement(bnd.id, db_path=db_path)

    after_imp_ac = repository.list_acceptance_criteria(project_id=pid, db_path=db_path)[0]
    assert after_imp_ac.status == "Requires Clarification"
    after_imp_pw = repository.list_playwright_tests(project_id=pid, db_path=db_path)[0]
    assert after_imp_pw.status == "Draft"

    # Deleting requirement REQ-001 cascade-deletes all child criteria, scenarios, tests without orphans
    req1 = next(r for r in repository.list_requirements(project_id=pid, db_path=db_path) if r.requirement_id == "REQ-001")
    assert repository.delete_requirement(req1.id, db_path=db_path) is True
    assert repository.list_acceptance_criteria(project_id=pid, db_path=db_path) == []
    assert repository.list_gherkin_scenarios(project_id=pid, db_path=db_path) == []
    assert repository.list_playwright_tests(project_id=pid, db_path=db_path) == []
    summary, rows = build_project_report(pid, db_path=db_path)
    assert summary.total_acceptance_criteria == 0
    assert all(r.requirement_id != "REQ-001" for r in rows)


def test_invalid_ai_response_raises_without_mutating_db(tmp_path: Path) -> None:
    db_path = tmp_path / "bad_ai.db"
    pid = _seed_auth_project(db_path)

    fake_client = SimpleNamespace(
        models=SimpleNamespace(
            generate_content=lambda **kwargs: SimpleNamespace(text="{invalid json")
        )
    )
    svc = BaseGeminiService(
        config=GeminiModelConfig(model_name="gemini-2.5-flash"),
        api_key="test-key",
        client=fake_client,
    )

    with pytest.raises(GeminiResponseError):
        svc.generate_structured(
            prompt="Generate criteria",
            system_instruction="sys",
            response_schema=AcceptanceCriteriaGenerationResponse,
        )
    assert repository.list_acceptance_criteria(project_id=pid, db_path=db_path) == []


def test_ui_project_sync_and_criteria_breakdown_persistence(monkeypatch, tmp_path: Path) -> None:
    db_path = tmp_path / "ui_sync.db"
    _patch_db_path(monkeypatch, db_path)
    connection.init_db(db_path)
    seed.seed_sample_data(db_path)
    pid = _seed_auth_project(db_path)
    repository.save_acceptance_criteria(
        pid,
        [
            GeneratedAcceptanceCriterion(
                criterion_id="AC-006-01",
                requirement_id="REQ-006",
                title="Fast Login",
                description="Login finishes within acceptable performance threshold.",
                preconditions=["Ready"],
                expected_behavior="Responds swiftly.",
                expected_outcome="User logs in fast.",
                priority="Medium",
                scenario_type="Boundary",
            )
        ],
        db_path=db_path,
    )

    at = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"))
    at.run()
    assert not at.exception

    # Open the newly created project on Dashboard (not sample index 0!)
    at.button(key=f"dash_open_project_{pid}").click().run()
    assert not at.exception
    assert at.session_state["active_project_id"] == pid

    # Navigate to Test Cases and verify synchronized project selection & metrics
    at.button(key="nav_Test Cases").click().run()
    assert not at.exception
    tc_proj_sel = next(s for s in at.selectbox if s.key == "tc_target_project_id")
    assert tc_proj_sel.value == pid

    status_filter = next(s for s in at.selectbox if s.key == "tc_ac_status_filter")
    assert "Requires Clarification" in status_filter.options
    all_markdown = " ".join(m.value for m in at.markdown)
    assert "Requires Clarification" in all_markdown
    assert "Unresolved Ambiguities" in all_markdown

    # Navigate to Reports and confirm project sync holds across pages too
    at.button(key="nav_Reports").click().run()
    assert not at.exception
    rep_proj_sel = next(s for s in at.selectbox if s.key == "rep_target_project_id")
    assert rep_proj_sel.value == pid
