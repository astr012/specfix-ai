"""Integration tests for requirement persistence, UI flows, and restart durability."""

import json
from pathlib import Path
from types import SimpleNamespace

from pydantic import ValidationError
import pytest
from streamlit.testing.v1 import AppTest

from services.gemini_service import GeminiRequirementAnalyzer
import src.config as config
import src.database.connection as connection
import src.database.repository as repository
import src.database.seed as seed
from src.models.schemas import RequirementSubmission, SavedRequirementCreate
import src.pages.dashboard as dashboard_page
import src.pages.reports as reports_page
import src.pages.requirements as requirements_page
import src.pages.settings as settings_page
import src.ui.components as components


def _patch_db_path(monkeypatch, db_path: Path) -> None:
    for module in (
        config,
        connection,
        repository,
        seed,
        dashboard_page,
        reports_page,
        requirements_page,
        settings_page,
        components,
    ):
        if hasattr(module, "DEFAULT_DB_PATH"):
            monkeypatch.setattr(module, "DEFAULT_DB_PATH", db_path)


def _make_fake_analyzer() -> GeminiRequirementAnalyzer:
    payload = {
        "summary": "Parsed 1 requirement from specification.",
        "requirements": [
            {
                "requirement_id": "REQ-201",
                "title": "Two-Factor Authentication",
                "description": "Users must verify identity with a 6-digit TOTP code.",
                "category": "Security",
                "user_story": "As a user, I want 2FA enabled, so that my account stays protected.",
                "functional_requirements": ["Verify 6-digit TOTP code on login"],
                "non_functional_requirements": ["Validation completes within 300ms"],
                "acceptance_conditions": ["Valid code grants access; invalid code locks after 5 tries"],
                "business_rules": ["2FA is mandatory for admin accounts"],
                "edge_cases": ["Expired TOTP window of 30 seconds"],
            }
        ],
    }

    class _FakeClient:
        class models:
            @staticmethod
            def generate_content(**kwargs):
                return SimpleNamespace(text=json.dumps(payload), parsed=None)

    return GeminiRequirementAnalyzer(client=_FakeClient())


def test_requirement_submission_validation() -> None:
    with pytest.raises(ValidationError):
        RequirementSubmission(project_id=1, requirements_text="   ", user_stories_text="short")

    valid = RequirementSubmission(
        project_id=1,
        requirements_text="Users must authenticate using email and password.",
    )
    assert "Product Requirements" in valid.build_combined_text()


def test_save_and_list_requirements_in_sqlite(tmp_path: Path) -> None:
    db_path = tmp_path / "req_db.db"
    connection.init_db(db_path)
    seed.seed_sample_data(db_path)

    projects = repository.list_projects(db_path=db_path)
    target = projects[0]
    before_count = target.requirements_count

    saved = repository.save_requirements(
        [
            SavedRequirementCreate(
                project_id=target.id,
                requirement_id="REQ-301",
                title="Audit Logging",
                requirement_description="Log every login attempt with timestamp and status.",
                requirement_category="Security",
                acceptance_conditions=["Failed logins record reason code"],
                analysis_status="Approved",
            )
        ],
        db_path=db_path,
    )

    assert len(saved) == 1
    assert saved[0].requirement_id == "REQ-301"
    assert saved[0].project_name == target.name

    fetched = repository.list_requirements(project_id=target.id, db_path=db_path)
    assert len(fetched) == 1
    assert fetched[0].requirement_description == "Log every login attempt with timestamp and status."

    updated_project = next(p for p in repository.list_projects(db_path=db_path) if p.id == target.id)
    assert updated_project.requirements_count == before_count + 1


def test_requirements_ui_empty_input_and_restart_persistence(
    monkeypatch,
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "req_ui.db"
    _patch_db_path(monkeypatch, db_path)

    at = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"))
    at.session_state["requirements_analyzer"] = _make_fake_analyzer()
    at.run()
    assert not at.exception

    # Navigate to Requirements page
    req_nav = next(b for b in at.sidebar.button if b.key == "nav_Requirements")
    req_nav.click().run()
    assert not at.exception

    # Verify empty submission shows validation error without crashing
    analyze_btn = next(b for b in at.button if b.key == "req_analyze_btn")
    analyze_btn.click().run()
    assert not at.exception
    assert len(at.error) >= 1

    # Submit valid requirement text
    req_text = next(t for t in at.text_area if t.key == "req_pasted_text")
    req_text.input("Admin users must complete 2FA TOTP verification before entering the console.")
    analyze_btn = next(b for b in at.button if b.key == "req_analyze_btn")
    analyze_btn.click().run(timeout=15)
    assert not at.exception

    # Edit extracted description and save approved requirement
    run_id = at.session_state["analysis_run_id"]
    desc_editor = next(t for t in at.text_area if t.key == f"req_desc_{run_id}_0")
    desc_editor.input("Edited: Admins must verify a 6-digit TOTP code on every new session.")

    save_btn = next(b for b in at.button if b.key == "req_save_approved_btn")
    save_btn.click().run(timeout=15)
    assert not at.exception

    # Simulate full app restart by instantiating a brand-new AppTest against same SQLite DB
    restarted = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"))
    restarted.run(timeout=15)
    assert not restarted.exception

    req_nav_2 = next(b for b in restarted.sidebar.button if b.key == "nav_Requirements")
    req_nav_2.click().run(timeout=15)
    assert not restarted.exception

    saved_rows = repository.list_requirements(db_path=db_path)
    assert len(saved_rows) == 1
    assert saved_rows[0].requirement_id == "REQ-201"
    assert saved_rows[0].requirement_description == (
        "Edited: Admins must verify a 6-digit TOTP code on every new session."
    )
