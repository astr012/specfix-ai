"""Tests for Step 5 Playwright generator, AST security validation, browser execution, and UI."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from streamlit.testing.v1 import AppTest

from sample_app.auth_app import SampleAuthServer
from services.playwright_service import (
    PlaywrightGeneratorService,
    PlaywrightTestRunner,
)
from services.playwright_validator import (
    PlaywrightValidationError,
    validate_playwright_script,
)
import src.config as config
import src.database.connection as connection
import src.database.repository as repository
import src.database.seed as seed
from src.models.schemas import (
    GeneratedAcceptanceCriterion,
    GeneratedGherkinScenario,
    GeneratedPlaywrightTest,
    GherkinScenarioRecord,
    ProjectCreate,
    SavedRequirementCreate,
)
import src.pages.ai_analysis as ai_analysis_page
import src.pages.dashboard as dashboard_page
import src.pages.reports as reports_page
import src.pages.requirements as requirements_page
import src.pages.settings as settings_page
import src.pages.test_cases as test_cases_page
import src.ui.components as components


def _patch_db_path(monkeypatch, db_path: Path) -> None:
    for module in (
        config,
        connection,
        repository,
        seed,
        ai_analysis_page,
        dashboard_page,
        reports_page,
        requirements_page,
        settings_page,
        test_cases_page,
        components,
    ):
        if hasattr(module, "DEFAULT_DB_PATH"):
            monkeypatch.setattr(module, "DEFAULT_DB_PATH", db_path)


class _FakeModels:
    def __init__(self, payload: dict) -> None:
        self._payload = payload

    def generate_content(self, **kwargs):
        return SimpleNamespace(text=json.dumps(self._payload), parsed=None)


class _FakeClient:
    def __init__(self, payload: dict) -> None:
        self.models = _FakeModels(payload)


def _approved_scenario(scn_id: str = "SCN-901") -> GherkinScenarioRecord:
    return GherkinScenarioRecord(
        id=1,
        project_id=1,
        scenario_id=scn_id,
        requirement_id="REQ-901",
        criterion_id="AC-901",
        feature_title="Authentication",
        scenario_title="Valid user signs in and logs out",
        scenario_type="Scenario",
        test_category="Positive",
        gherkin_text=(
            "Scenario: Valid user signs in and logs out\n"
            "  Given the user is on the login page\n"
            "  When the user enters valid credentials and clicks Sign In\n"
            "  Then the dashboard displays Welcome, Alice"
        ),
        status="Approved",
        created_at="2026-12-06 12:00 UTC",
        updated_at="2026-12-06 12:00 UTC",
    )


def test_playwright_ast_security_and_invalid_script_rejection() -> None:
    assert validate_playwright_script("") != []
    assert validate_playwright_script("def broken(") != []
    assert any(
        "Disallowed import" in v
        for v in validate_playwright_script(
            "import os\ndef test_x(page):\n  assert True"
        )
    )
    assert any(
        "Disallowed function call" in v
        for v in validate_playwright_script(
            "def test_x(page):\n  eval('1+1')\n  assert True"
        )
    )
    assert any(
        "Disallowed external target URL" in v
        for v in validate_playwright_script(
            "def test_x(page):\n  page.goto('https://example.com')\n  assert True"
        )
    )
    assert any(
        "assert" in v.lower()
        for v in validate_playwright_script(
            "from playwright.sync_api import Page\ndef test_x(page: Page, base_url: str):\n  page.goto(base_url)"
        )
    )
    assert any(
        "to_have_text" in v
        for v in validate_playwright_script(
            "from playwright.sync_api import Page, expect\ndef test_x(page: Page, base_url: str):\n  expect(page.locator('#h')).toHaveText('Hi')"
        )
    )

    # Unapproved scenario rejected
    unapproved = _approved_scenario().model_copy(update={"status": "Draft"})
    svc = PlaywrightGeneratorService(client=_FakeClient({"summary": "", "tests": []}))
    with pytest.raises(PlaywrightValidationError, match="Unapproved"):
        svc.generate_tests([unapproved])


def test_playwright_generation_from_approved_scenario() -> None:
    valid_script = (
        "from playwright.sync_api import Page, expect\n\n"
        "def test_valid_login(page: Page, base_url: str) -> None:\n"
        "    page.goto(f'{base_url}/login')\n"
        "    page.fill('#email', 'alice@specfix.dev')\n"
        "    page.fill('#password', 'SpecFix@2026')\n"
        "    page.click('#login-button')\n"
        "    expect(page.locator('#welcome-heading')).to_contain_text('Welcome, Alice')\n"
    )
    payload = {
        "summary": "Generated 1 Playwright test.",
        "tests": [
            {
                "test_id": "E2E-901",
                "requirement_id": "REQ-901",
                "criterion_id": "AC-901",
                "scenario_id": "SCN-901",
                "test_description": "Positive login redirects to dashboard",
                "assertions": ["Welcome heading contains Welcome, Alice"],
                "script_code": valid_script,
            }
        ],
    }

    svc = PlaywrightGeneratorService(client=_FakeClient(payload))
    res = svc.generate_tests([_approved_scenario()])
    assert len(res.tests) == 1
    assert res.tests[0].test_id == "E2E-901"


def test_real_browser_execution_pass_fail_validation_and_timeout(tmp_path: Path) -> None:
    db_path = tmp_path / "pw_exec.db"
    connection.init_db(db_path)
    project = repository.create_project(
        ProjectCreate(name="Auth E2E Suite", description="Sample auth tests"),
        db_path=db_path,
    )

    positive_login_script = (
        "from playwright.sync_api import Page, expect\n\n"
        "def test_positive_login_and_logout(page: Page, base_url: str) -> None:\n"
        "    page.goto(f'{base_url}/login')\n"
        "    page.fill('#email', 'alice@specfix.dev')\n"
        "    page.fill('#password', 'SpecFix@2026')\n"
        "    page.click('#login-button')\n"
        "    expect(page.locator('#welcome-heading')).to_have_text('Welcome, Alice')\n"
        "    page.click('#logout-button')\n"
        "    expect(page.locator('#info-message')).to_contain_text('You have been logged out.')\n"
    )

    negative_and_form_validation_script = (
        "from playwright.sync_api import Page, expect\n\n"
        "def test_invalid_form_and_wrong_password(page: Page, base_url: str) -> None:\n"
        "    page.goto(f'{base_url}/login')\n"
        "    page.click('#login-button')\n"
        "    expect(page.locator('#error-message')).to_have_text('Email is required.')\n"
        "    page.fill('#email', 'not-an-email')\n"
        "    page.click('#login-button')\n"
        "    expect(page.locator('#error-message')).to_have_text('Enter a valid email address.')\n"
        "    page.fill('#email', 'alice@specfix.dev')\n"
        "    page.fill('#password', 'WrongPass123')\n"
        "    page.click('#login-button')\n"
        "    expect(page.locator('#error-message')).to_have_text('Invalid email or password.')\n"
    )

    intentional_fail_script = (
        "from playwright.sync_api import Page, expect\n\n"
        "def test_deliberate_failure(page: Page, base_url: str) -> None:\n"
        "    page.goto(f'{base_url}/login')\n"
        "    expect(page.locator('#login-heading')).to_have_text('Nonexistent Heading')\n"
    )

    saved = repository.save_playwright_tests(
        project.id,
        [
            GeneratedPlaywrightTest(
                test_id="E2E-001",
                requirement_id="REQ-1",
                criterion_id="AC-1",
                scenario_id="SCN-1",
                test_description="Positive login and logout flow",
                assertions=["Dashboard shows Welcome, Alice", "Logout message shown"],
                script_code=positive_login_script,
            ),
            GeneratedPlaywrightTest(
                test_id="E2E-002",
                requirement_id="REQ-1",
                criterion_id="AC-2",
                scenario_id="SCN-2",
                test_description="Form validation and invalid credentials error",
                assertions=["Email required error", "Invalid credentials error"],
                script_code=negative_and_form_validation_script,
            ),
            GeneratedPlaywrightTest(
                test_id="E2E-003",
                requirement_id="REQ-1",
                criterion_id="AC-3",
                scenario_id="SCN-3",
                test_description="Intentional assertion mismatch check",
                assertions=["Heading assertion"],
                script_code=intentional_fail_script,
            ),
        ],
        db_path=db_path,
    )

    approved = [
        repository.update_playwright_test(
            item.id,
            item.test_description,
            item.script_code,
            "Approved",
            db_path=db_path,
        )
        for item in saved
    ]
    approved = [item for item in approved if item is not None]

    runner = PlaywrightTestRunner(timeout_seconds=25)
    results = runner.run_approved_tests(approved, db_path=db_path)

    status_by_id = {r.test_id: r for r in results}
    assert status_by_id["E2E-001"].execution_status == "Passed"
    assert status_by_id["E2E-001"].duration_ms > 0
    assert status_by_id["E2E-002"].execution_status == "Passed"
    assert status_by_id["E2E-003"].execution_status == "Failed"
    assert status_by_id["E2E-003"].error_message != ""

    history = repository.list_test_execution_results(project_id=project.id, db_path=db_path)
    assert len(history) == 3

    # Test execution timeout handling
    slow_script = (
        "from playwright.sync_api import Page\n\n"
        "def test_slow_timeout(page: Page, base_url: str) -> None:\n"
        "    page.goto(f'{base_url}/login')\n"
        "    page.wait_for_timeout(5000)\n"
        "    assert True\n"
    )
    timeout_runner = PlaywrightTestRunner(timeout_seconds=1)
    with SampleAuthServer() as server:
        timeout_outcome = timeout_runner.execute_script_isolated(slow_script, server.base_url)
    assert timeout_outcome.status == "Timeout"
    assert "timed out" in timeout_outcome.error_message.lower()

    # Test invalid unsafe script blocked before subprocess execution
    unsafe_outcome = runner.execute_script_isolated("import os\ndef test_x(page):\n  assert True", "http://127.0.0.1:8600")
    assert unsafe_outcome.status == "Error"
    assert "Disallowed import" in unsafe_outcome.error_message


def test_playwright_ui_workflow_and_sqlite_persistence(monkeypatch, tmp_path: Path) -> None:
    db_path = tmp_path / "pw_ui.db"
    _patch_db_path(monkeypatch, db_path)
    connection.init_db(db_path)

    project = repository.create_project(
        ProjectCreate(name="Auth UI Suite", description="Sample auth E2E"),
        db_path=db_path,
    )
    repository.save_requirements(
        [
            SavedRequirementCreate(
                project_id=project.id,
                requirement_id="REQ-1",
                title="User Login",
                requirement_description="Users can log in with email and password.",
                requirement_category="Security",
                analysis_status="Approved",
            )
        ],
        db_path=db_path,
    )
    ac_saved = repository.save_acceptance_criteria(
        project.id,
        [
            GeneratedAcceptanceCriterion(
                criterion_id="AC-1",
                requirement_id="REQ-1",
                title="Valid Sign In",
                description="Valid credentials open dashboard.",
                preconditions=["User exists"],
                expected_behavior="Redirect to /dashboard",
                expected_outcome="Welcome, Alice visible",
                priority="High",
                scenario_type="Positive",
            )
        ],
        db_path=db_path,
    )
    repository.update_acceptance_criterion(
        ac_saved[0].id,
        ac_saved[0].title,
        ac_saved[0].description,
        ac_saved[0].expected_behavior,
        ac_saved[0].expected_outcome,
        ac_saved[0].priority,
        "Approved",
        db_path=db_path,
    )
    scn_saved = repository.save_gherkin_scenarios(
        project.id,
        [
            GeneratedGherkinScenario(
                scenario_id="SCN-1",
                requirement_id="REQ-1",
                criterion_id="AC-1",
                feature_title="Authentication",
                scenario_title="Valid user login",
                scenario_type="Scenario",
                test_category="Positive",
                gherkin_text=(
                    "Scenario: Valid user login\n"
                    "  Given user is on /login\n"
                    "  When user enters valid credentials\n"
                    "  Then dashboard displays Welcome, Alice"
                ),
            )
        ],
        db_path=db_path,
    )
    repository.update_gherkin_scenario(
        scn_saved[0].id,
        scn_saved[0].scenario_title,
        scn_saved[0].gherkin_text,
        "Approved",
        db_path=db_path,
    )

    pw_payload = {
        "summary": "Generated 1 Playwright test.",
        "tests": [
            {
                "test_id": "E2E-1",
                "requirement_id": "REQ-1",
                "criterion_id": "AC-1",
                "scenario_id": "SCN-1",
                "test_description": "Verify Alice login on sample auth app",
                "assertions": ["Dashboard displays Welcome, Alice"],
                "script_code": (
                    "from playwright.sync_api import Page, expect\n\n"
                    "def test_alice_login(page: Page, base_url: str) -> None:\n"
                    "    page.goto(f'{base_url}/login')\n"
                    "    page.fill('#email', 'alice@specfix.dev')\n"
                    "    page.fill('#password', 'SpecFix@2026')\n"
                    "    page.click('#login-button')\n"
                    "    expect(page.locator('#welcome-heading')).to_have_text('Welcome, Alice')\n"
                ),
            }
        ],
    }

    at = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"))
    at.session_state["playwright_generator_service"] = PlaywrightGeneratorService(
        client=_FakeClient(pw_payload)
    )
    at.run(timeout=15)
    assert not at.exception

    tc_nav = next(b for b in at.sidebar.button if b.key == "nav_Test Cases")
    tc_nav.click().run(timeout=15)
    assert not at.exception

    gen_pw_btn = next(b for b in at.button if b.key == "tc_generate_pw_btn")
    gen_pw_btn.click().run(timeout=15)
    assert not at.exception

    saved_pw = repository.list_playwright_tests(project_id=project.id, db_path=db_path)
    assert len(saved_pw) == 1

    approve_btn = next(b for b in at.button if b.key == f"pw_approve_btn_{saved_pw[0].id}")
    approve_btn.click().run(timeout=15)
    assert not at.exception

    exec_btn = next(b for b in at.button if b.key == "tc_execute_pw_btn")
    exec_btn.click().run(timeout=30)
    assert not at.exception

    results = repository.list_test_execution_results(project_id=project.id, db_path=db_path)
    assert len(results) == 1
    assert results[0].execution_status == "Passed"

    # Restart verification
    restarted = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"))
    restarted.run(timeout=15)
    assert not restarted.exception
    tc_nav_2 = next(b for b in restarted.sidebar.button if b.key == "nav_Test Cases")
    tc_nav_2.click().run(timeout=15)
    assert not restarted.exception


def test_dashboard_cache_control_header_prevents_back_button_bypass() -> None:
    """Regression test: /dashboard must set Cache-Control: no-store so back-navigation
    after logout re-requests the server instead of serving a cached authenticated page.
    This verifies the fix applied to sample_app/auth_app.py."""
    import http.cookiejar, urllib.request, urllib.parse

    with SampleAuthServer() as srv:
        base = srv.base_url
        cj = http.cookiejar.CookieJar()
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))

        # Authenticate
        login_data = urllib.parse.urlencode(
            {"email": "alice@specfix.dev", "password": "SpecFix@2026"}
        ).encode()
        opener.open(urllib.request.Request(f"{base}/login", data=login_data, method="POST"))

        # Fetch /dashboard and check Cache-Control header
        resp = opener.open(f"{base}/dashboard")
        body = resp.read().decode()
        assert "Welcome, Alice" in body, "/dashboard should return authenticated content"
        cc = resp.headers.get("Cache-Control", "")
        assert "no-store" in cc, (
            f"/dashboard Cache-Control must include 'no-store' to prevent browser caching "
            f"of authenticated pages. Got: {cc!r}"
        )

        # Verify unauthenticated request still redirects correctly
        cj.clear()
        resp2 = opener.open(f"{base}/dashboard")
        body2 = resp2.read().decode()
        assert "Welcome, Alice" not in body2, (
            "Unauthenticated /dashboard request must not serve protected content"
        )
        assert "login-button" in body2, (
            "Unauthenticated /dashboard request must redirect to the login page"
        )
