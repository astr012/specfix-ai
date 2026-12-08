"""Tests for Reports traceability aggregation/export and Settings persistence/security."""

import csv
import io
from pathlib import Path
from types import SimpleNamespace

from google.genai import errors as genai_errors
from pydantic import ValidationError
import pytest
from streamlit.testing.v1 import AppTest

from services.gemini_service import BaseGeminiService
from services.reporting_service import (
    build_project_report,
    build_traceability_csv,
    filter_traceability_rows,
)
from services.settings_service import (
    check_gemini_connectivity,
    get_effective_model_config,
    get_effective_playwright_timeout,
    sync_non_secret_settings_to_env,
    update_workspace_settings,
)
import src.config as config
import src.database.connection as connection
import src.database.repository as repository
import src.database.seed as seed
from src.models.schemas import (
    AppSettingsConfig,
    GeneratedAcceptanceCriterion,
    GeneratedGherkinScenario,
    GeneratedPlaywrightTest,
    ParityMappingItem,
    ProjectCreate,
    SavedRequirementCreate,
)
import src.pages.ai_analysis as ai_analysis_page
import src.pages.code_parity as code_parity_page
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
        code_parity_page,
        dashboard_page,
        reports_page,
        requirements_page,
        settings_page,
        test_cases_page,
        components,
    ):
        if hasattr(module, "DEFAULT_DB_PATH"):
            monkeypatch.setattr(module, "DEFAULT_DB_PATH", db_path)


def test_reports_empty_project_and_full_traceability_metrics(tmp_path: Path) -> None:
    db_path = tmp_path / "reports.db"
    connection.init_db(db_path)

    empty_proj = repository.create_project(
        ProjectCreate(name="Empty Project", description="No requirements yet"),
        db_path=db_path,
    )
    empty_summary, empty_rows = build_project_report(empty_proj.id, db_path=db_path)
    assert empty_summary.total_requirements == 0
    assert empty_summary.traceability_coverage_pct is None
    assert empty_summary.has_parity_run is False
    assert empty_rows == []

    # Populate project with 2 requirements: REQ-1 complete, REQ-2 incomplete
    proj = repository.create_project(
        ProjectCreate(name="Traceable App", description="Full pipeline"),
        db_path=db_path,
    )
    saved_reqs = repository.save_requirements(
        [
            SavedRequirementCreate(
                project_id=proj.id,
                requirement_id="REQ-1",
                title="Login Flow",
                requirement_description="Users log in with email and password.",
                requirement_category="Security",
                analysis_status="Approved",
            ),
            SavedRequirementCreate(
                project_id=proj.id,
                requirement_id="REQ-2",
                title="Audit Trail",
                requirement_description="Log user logins.",
                requirement_category="Security",
                analysis_status="Approved",
            ),
        ],
        db_path=db_path,
    )

    crit = repository.save_acceptance_criteria(
        proj.id,
        [
            GeneratedAcceptanceCriterion(
                criterion_id="AC-1",
                requirement_id="REQ-1",
                title="Valid Login",
                description="Valid login redirects to dashboard.",
                preconditions=["User exists"],
                expected_behavior="Authenticate and redirect",
                expected_outcome="Dashboard visible",
                priority="High",
                scenario_type="Positive",
            )
        ],
        db_path=db_path,
    )
    repository.update_acceptance_criterion(
        crit[0].id,
        crit[0].title,
        crit[0].description,
        crit[0].expected_behavior,
        crit[0].expected_outcome,
        crit[0].priority,
        "Approved",
        db_path=db_path,
    )

    scn = repository.save_gherkin_scenarios(
        proj.id,
        [
            GeneratedGherkinScenario(
                scenario_id="SCN-1",
                requirement_id="REQ-1",
                criterion_id="AC-1",
                feature_title="Auth",
                scenario_title="Valid user login",
                scenario_type="Scenario",
                test_category="Positive",
                gherkin_text="Scenario: Valid user login\n  Given /login\n  When valid login\n  Then dashboard",
            )
        ],
        db_path=db_path,
    )
    repository.update_gherkin_scenario(
        scn[0].id,
        scn[0].scenario_title,
        scn[0].gherkin_text,
        "Approved",
        db_path=db_path,
    )

    pw = repository.save_playwright_tests(
        proj.id,
        [
            GeneratedPlaywrightTest(
                test_id="E2E-1",
                requirement_id="REQ-1",
                criterion_id="AC-1",
                scenario_id="SCN-1",
                test_description="Verify login",
                assertions=["Dashboard loads"],
                script_code="from playwright.sync_api import Page\ndef test_login(page: Page, base_url: str):\n    assert True",
            )
        ],
        db_path=db_path,
    )
    repository.save_test_execution_result(
        project_id=proj.id,
        playwright_test_db_id=pw[0].id,
        test_id="E2E-1",
        requirement_id="REQ-1",
        scenario_id="SCN-1",
        execution_status="Passed",
        duration_ms=1200,
        target_url="http://127.0.0.1:8600",
        db_path=db_path,
    )

    repository.save_code_parity_run(
        project_id=proj.id,
        uploaded_project_name="sample_app",
        files_analyzed_count=1,
        ast_summary=[],
        mappings=[
            ParityMappingItem(
                requirement_id="REQ-1",
                criterion_id="AC-1",
                related_source_file="sample_app/auth_app.py",
                related_symbol="login_submit",
                relevant_line_numbers="L179-L234",
                implementation_evidence="Validated in login_submit.",
                parity_status="IMPLEMENTATION_EVIDENCE_FOUND",
                confidence_level="High",
                explanation="Direct implementation evidence.",
            ),
            ParityMappingItem(
                requirement_id="REQ-2",
                criterion_id="N/A",
                related_source_file="None",
                related_symbol="None",
                relevant_line_numbers="N/A",
                implementation_evidence="No audit handler observed.",
                parity_status="NO_IMPLEMENTATION_EVIDENCE_FOUND",
                confidence_level="Medium",
                explanation="Missing static evidence.",
            ),
        ],
        requirements_by_id={r.requirement_id.lower(): r for r in saved_reqs},
        db_path=db_path,
    )

    summary, rows = build_project_report(proj.id, db_path=db_path)
    assert summary.total_requirements == 2
    assert summary.requirements_with_criteria == 1
    assert summary.total_gherkin_scenarios == 1
    assert summary.total_playwright_tests == 1
    assert summary.passed_executions == 1
    assert summary.failed_executions == 0
    assert summary.traceability_coverage_pct == 50.0
    assert summary.incomplete_or_untested_count == 1
    assert summary.parity_evidence_found == 1
    assert summary.parity_missing_evidence == 1

    incomplete = filter_traceability_rows(rows, status_filter="Incomplete / Untested")
    assert len(incomplete) == 1
    assert incomplete[0].requirement_id == "REQ-2"
    assert incomplete[0].latest_execution_status == "Not Executed"

    csv_text = build_traceability_csv(summary, rows)
    parsed_csv = list(csv.DictReader(io.StringIO(csv_text)))
    assert len(parsed_csv) == 2
    assert parsed_csv[0]["Requirement ID"] in ("REQ-1", "REQ-2")
    assert "GEMINI_API_KEY" not in csv_text


def test_settings_validation_persistence_connectivity_and_secrecy(
    monkeypatch,
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "settings.db"
    env_path = tmp_path / ".env"
    secret_value = "AIzaSyTEST_FAKE_SECRET_DO_NOT_LEAK_9999"
    env_path.write_text(
        f"GEMINI_API_KEY={secret_value}\nGEMINI_MODEL=gemini-3.5-flash-lite\n",
        encoding="utf-8",
    )
    connection.init_db(db_path)

    # Validation checks
    with pytest.raises(ValidationError):
        AppSettingsConfig(gemini_model="bad model with space")
    with pytest.raises(ValidationError):
        AppSettingsConfig(gemini_temperature=1.5)
    with pytest.raises(ValidationError):
        AppSettingsConfig(gemini_max_output_tokens=50)
    with pytest.raises(ValidationError):
        AppSettingsConfig(playwright_timeout_seconds=2)

    # Save valid settings to SQLite and verify effective loaders
    saved = update_workspace_settings(
        gemini_model="gemini-3.5-flash-lite",
        gemini_temperature=0.35,
        gemini_max_output_tokens=2048,
        playwright_timeout_seconds=45,
        db_path=db_path,
    )
    assert saved.playwright_timeout_seconds == 45
    assert get_effective_model_config(db_path).temperature == 0.35
    assert get_effective_playwright_timeout(db_path) == 45

    # Ensure API key was NEVER stored in SQLite
    with connection.get_connection(db_path) as conn:
        dump_text = str(conn.execute("SELECT * FROM app_settings").fetchall())
        dump_logs = str(conn.execute("SELECT * FROM activity_logs").fetchall())
    assert secret_value not in dump_text
    assert secret_value not in dump_logs

    # Explicit confirmation required before .env sync; preserves GEMINI_API_KEY
    with pytest.raises(ValueError, match="confirmation"):
        sync_non_secret_settings_to_env(saved, confirmed=False, env_path=env_path)

    assert sync_non_secret_settings_to_env(saved, confirmed=True, env_path=env_path) is True
    env_after = env_path.read_text(encoding="utf-8")
    assert f"GEMINI_API_KEY={secret_value}" in env_after
    assert "GEMINI_TEMPERATURE=0.35" in env_after

    # Connectivity checks (mocked success + failure + missing key)
    class _OkClient:
        class models:
            @staticmethod
            def generate_content(**kwargs):
                return SimpleNamespace(text="OK")

    ok_res = check_gemini_connectivity(
        db_path=db_path,
        env_path=env_path,
        service=BaseGeminiService(client=_OkClient()),
    )
    assert ok_res.ok is True

    class _FailClient:
        class models:
            @staticmethod
            def generate_content(**kwargs):
                raise genai_errors.APIError(
                    401,
                    {"error": {"message": "Invalid key", "status": "UNAUTHENTICATED"}},
                )

    fail_res = check_gemini_connectivity(
        db_path=db_path,
        env_path=env_path,
        service=BaseGeminiService(client=_FailClient()),
    )
    assert fail_res.ok is False
    assert secret_value not in fail_res.message

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    missing_env = tmp_path / ".env.missing"
    missing_env.write_text("", encoding="utf-8")
    missing_res = check_gemini_connectivity(db_path=db_path, env_path=missing_env)
    assert missing_res.ok is False


def test_reports_and_settings_ui_navigation_and_persistence(
    monkeypatch,
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "ui_rep_set.db"
    env_path = tmp_path / ".env"
    secret_value = "AIzaSyUI_SECRET_SHOULD_NEVER_APPEAR_1234"
    env_path.write_text(f"GEMINI_API_KEY={secret_value}\n", encoding="utf-8")
    _patch_db_path(monkeypatch, db_path)
    monkeypatch.setattr(settings_page, "ENV_FILE_PATH", env_path)

    # Seed a requirement in DB and verify Reports renders unified traceability + CSV export
    connection.init_db(db_path)
    proj = repository.create_project(
        ProjectCreate(name="Populated Report App", description="Report UI check"),
        db_path=db_path,
    )
    repository.save_requirements(
        [
            SavedRequirementCreate(
                project_id=proj.id,
                requirement_id="REQ-REP-1",
                title="Reportable Requirement",
                requirement_description="Must appear in Reports traceability table.",
                requirement_category="Functional",
                analysis_status="Approved",
            )
        ],
        db_path=db_path,
    )

    at = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"))
    at.run(timeout=15)
    assert not at.exception

    # Navigate to Reports and select populated project
    rep_nav = next(b for b in at.sidebar.button if b.key == "nav_Reports")
    rep_nav.click().run(timeout=15)
    assert not at.exception
    proj_sel = next(s for s in at.selectbox if s.key == "rep_target_project_id")
    proj_sel.set_value(proj.id).run(timeout=15)
    assert not at.exception
    assert len(at.dataframe) >= 1
    assert any("REQ-REP-1" in str(df.value) for df in at.dataframe)

    # Navigate to Settings and verify connectivity check + secrecy
    set_nav = next(b for b in at.sidebar.button if b.key == "nav_Settings")
    set_nav.click().run(timeout=15)
    assert not at.exception

    class _OkConn:
        class models:
            @staticmethod
            def generate_content(**kwargs):
                return SimpleNamespace(text="OK")

    at.session_state["settings_connectivity_service"] = BaseGeminiService(client=_OkConn())
    verify_btn = next(b for b in at.button if b.key == "settings_verify_api_btn")
    verify_btn.click().run(timeout=15)
    assert not at.exception
    assert len(at.success) >= 1

    # Verify API key is never exposed in rendered markdown
    all_md = "\n".join(m.value for m in at.markdown)
    assert secret_value not in all_md

    # Update Playwright timeout via Settings form and verify persistence across restart
    timeout_in = next(n for n in at.number_input if n.key == "settings_timeout_input")
    timeout_in.set_value(50)
    save_btn = next(b for b in at.button if "Save Settings" in b.label)
    save_btn.click().run(timeout=15)
    assert not at.exception

    restarted = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"))
    restarted.run(timeout=15)
    assert not restarted.exception
    assert get_effective_playwright_timeout(db_path) == 50
