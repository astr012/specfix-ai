"""Tests for the Step 3 AI Ambiguity Detection Engine, persistence, and UI flows."""

import json
from pathlib import Path
from types import SimpleNamespace

from pydantic import ValidationError
import pytest
from streamlit.testing.v1 import AppTest

from services.ambiguity_service import (
    AmbiguityDetectionEngine,
    format_requirements_for_ambiguity_audit,
)
from services.gemini_service import GeminiConfigError, GeminiResponseError
import src.config as config
import src.database.connection as connection
import src.database.repository as repository
import src.database.seed as seed
from src.models.schemas import (
    AmbiguityAnalysisResponse,
    AmbiguityIssueCreate,
    ProjectCreate,
    SavedRequirement,
    SavedRequirementCreate,
)
import src.pages.ai_analysis as ai_analysis_page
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
        ai_analysis_page,
        dashboard_page,
        reports_page,
        requirements_page,
        settings_page,
        components,
    ):
        if hasattr(module, "DEFAULT_DB_PATH"):
            monkeypatch.setattr(module, "DEFAULT_DB_PATH", db_path)


class _FakeModels:
    def __init__(self, payload: dict | str) -> None:
        self._payload = payload
        self.last_contents = ""

    def generate_content(self, **kwargs):
        self.last_contents = kwargs.get("contents", "")
        text = (
            self._payload
            if isinstance(self._payload, str)
            else json.dumps(self._payload)
        )
        return SimpleNamespace(text=text, parsed=None)


class _FakeClient:
    def __init__(self, payload: dict | str) -> None:
        self.models = _FakeModels(payload)


def _sample_saved_req(
    req_id: str,
    title: str,
    description: str,
    acceptance: list[str] | None = None,
) -> SavedRequirement:
    return SavedRequirement(
        id=1,
        project_id=1,
        project_name="Demo",
        requirement_id=req_id,
        title=title,
        requirement_description=description,
        requirement_category="Functional",
        acceptance_conditions=acceptance or [],
        analysis_status="Approved",
        created_at="2026-12-06 10:00 UTC",
    )


def test_pydantic_severity_dedup_and_invalid_responses() -> None:
    raw = {
        "summary": "Detected vague and duplicate issues.",
        "issues": [
            {
                "issue_id": "AMB-001",
                "requirement_id": "REQ-1",
                "original_requirement": "The dashboard must load fast.",
                "issue_category": "Vague Terminology",
                "severity": "high",
                "explanation": "'fast' is subjective and has no measurable latency threshold.",
                "why_clarification_needed": "Cannot write an automated pass/fail performance assertion.",
                "suggested_clarification_question": "What is the maximum p95 page load latency in milliseconds?",
                "improved_requirement_example": "The dashboard must render initial metrics within 1500ms at p95.",
            },
            {
                "issue_id": "AMB-002",
                "requirement_id": "req-1",
                "original_requirement": "The dashboard must load fast.",
                "issue_category": "vague terminology",
                "severity": "Medium",
                "explanation": "'fast' is subjective and has no measurable latency threshold.",
                "why_clarification_needed": "Duplicate finding should be filtered.",
                "suggested_clarification_question": "What is the target latency?",
                "improved_requirement_example": "Load in <= 1500ms at p95.",
            },
        ],
    }

    validated = AmbiguityAnalysisResponse.model_validate(raw)
    assert len(validated.issues) == 1
    assert validated.issues[0].severity == "High"

    with pytest.raises(ValidationError):
        AmbiguityAnalysisResponse.model_validate(
            {
                "summary": "Bad severity",
                "issues": [{**raw["issues"][0], "severity": "Critical"}],
            }
        )

    bad_engine = AmbiguityDetectionEngine(client=_FakeClient("{invalid json"))
    with pytest.raises(GeminiResponseError):
        bad_engine.analyze_saved_requirements(
            [_sample_saved_req("REQ-1", "Speed", "System must be fast and user-friendly.")]
        )


def test_empty_input_and_missing_api_key_handling(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    empty_env = tmp_path / ".env"
    empty_env.write_text("", encoding="utf-8")

    engine = AmbiguityDetectionEngine(env_path=empty_env)
    with pytest.raises(ValueError):
        engine.analyze_saved_requirements([])

    with pytest.raises(GeminiConfigError):
        engine.analyze_saved_requirements(
            [_sample_saved_req("REQ-1", "Login", "Login must be secure and easy.")]
        )


def test_vague_missing_contradictory_and_clear_requirement_scenarios() -> None:
    vague_req = _sample_saved_req("REQ-10", "Search Speed", "Search should be fast and user-friendly.")
    missing_cond_req = _sample_saved_req("REQ-11", "Session Timeout", "Expire inactive sessions.")
    contradict_a = _sample_saved_req("REQ-12", "Guest Checkout", "Users may check out without an account.")
    contradict_b = _sample_saved_req("REQ-13", "Mandatory Sign-In", "All checkout requests require verified login.")

    prompt_text = format_requirements_for_ambiguity_audit(
        [vague_req, missing_cond_req, contradict_a, contradict_b]
    )
    assert "REQ-10" in prompt_text
    assert "REQ-11" in prompt_text
    assert "REQ-12" in prompt_text
    assert "REQ-13" in prompt_text

    mock_payload = {
        "summary": "Found vague wording, missing timeout threshold, and checkout contradiction.",
        "issues": [
            {
                "issue_id": "AMB-001",
                "requirement_id": "REQ-10",
                "original_requirement": "Search should be fast and user-friendly.",
                "issue_category": "Vague Terminology",
                "severity": "Medium",
                "explanation": "Terms 'fast' and 'user-friendly' lack objective acceptance criteria.",
                "why_clarification_needed": "Test automation cannot verify subjective usability.",
                "suggested_clarification_question": "What response time SLA applies to search queries?",
                "improved_requirement_example": "Search queries return matching results within 500ms for 10,000 records.",
            },
            {
                "issue_id": "AMB-002",
                "requirement_id": "REQ-11",
                "original_requirement": "Expire inactive sessions.",
                "issue_category": "Missing Conditions",
                "severity": "Medium",
                "explanation": "Inactivity duration and post-expiry redirect behavior are unspecified.",
                "why_clarification_needed": "Session expiry tests require deterministic timeout values.",
                "suggested_clarification_question": "After how many minutes of inactivity should sessions expire?",
                "improved_requirement_example": "Expire sessions after 30 minutes of inactivity and return HTTP 401.",
            },
            {
                "issue_id": "AMB-003",
                "requirement_id": "REQ-12",
                "original_requirement": "Users may check out without an account.",
                "issue_category": "Contradictory Requirements",
                "severity": "High",
                "explanation": "REQ-12 allows guest checkout while REQ-13 mandates verified login for all checkouts.",
                "why_clarification_needed": "Implementation and E2E tests cannot satisfy both rules simultaneously.",
                "suggested_clarification_question": "Should guest checkout be supported or disallowed?",
                "improved_requirement_example": "Authenticated users and guest sessions with verified email may check out.",
            },
        ],
    }

    engine = AmbiguityDetectionEngine(client=_FakeClient(mock_payload))
    res = engine.analyze_saved_requirements([vague_req, missing_cond_req, contradict_a, contradict_b])
    assert [i.issue_category for i in res.issues] == [
        "Vague Terminology",
        "Missing Conditions",
        "Contradictory Requirements",
    ]

    # Clear requirement returning zero issues must pass cleanly without unnecessary warnings
    clear_req = _sample_saved_req(
        "REQ-14",
        "Health Endpoint",
        "GET /health returns HTTP 200 with JSON status 'ok'.",
        acceptance=["GET /health returns status code 200 and body {'status': 'ok'}"],
    )
    clear_engine = AmbiguityDetectionEngine(client=_FakeClient({"summary": "All clear.", "issues": []}))
    clear_res = clear_engine.analyze_saved_requirements([clear_req])
    assert clear_res.issues == []


def test_sqlite_filtering_status_updates_and_manual_improvement_approval(tmp_path: Path) -> None:
    db_path = tmp_path / "amb_db.db"
    connection.init_db(db_path)

    project = repository.create_project(
        ProjectCreate(name="Auth Parity Project", description="Auth flows"),
        db_path=db_path,
    )
    saved_reqs = repository.save_requirements(
        [
            SavedRequirementCreate(
                project_id=project.id,
                requirement_id="REQ-501",
                title="Secure Password Policy",
                requirement_description="Passwords must be secure.",
                requirement_category="Security",
                acceptance_conditions=["Weak passwords rejected"],
            )
        ],
        db_path=db_path,
    )

    created_issues = repository.save_ambiguity_issues(
        [
            AmbiguityIssueCreate(
                project_id=project.id,
                requirement_db_id=saved_reqs[0].id,
                issue_id="AMB-501",
                requirement_id="REQ-501",
                original_requirement="Passwords must be secure.",
                issue_category="Vague Terminology",
                severity="High",
                explanation="'Secure' lacks complexity and length criteria.",
                why_clarification_needed="Validation rules cannot be tested deterministically.",
                suggested_clarification_question="What minimum length and character classes are required?",
                improved_requirement_example="Passwords must be 12+ characters with upper, lower, digit, and symbol.",
            ),
            AmbiguityIssueCreate(
                project_id=project.id,
                requirement_db_id=saved_reqs[0].id,
                issue_id="AMB-502",
                requirement_id="REQ-501",
                original_requirement="Passwords must be secure.",
                issue_category="Missing Error Handling",
                severity="Low",
                explanation="Validation error message format is not defined.",
                why_clarification_needed="Minor clarity for UI error assertions.",
                suggested_clarification_question="What error message should be shown for invalid passwords?",
                improved_requirement_example="Return HTTP 422 with field-level password policy error text.",
            ),
        ],
        db_path=db_path,
    )
    assert len(created_issues) == 2

    summary = repository.get_ambiguity_summary(project_id=project.id, db_path=db_path)
    assert summary == {"total": 2, "high": 1, "medium": 0, "low": 1}

    high_only = repository.list_ambiguity_issues(project_id=project.id, severity="High", db_path=db_path)
    assert len(high_only) == 1
    assert high_only[0].issue_id == "AMB-501"

    cat_only = repository.list_ambiguity_issues(
        project_id=project.id,
        category="Missing Error Handling",
        db_path=db_path,
    )
    assert len(cat_only) == 1
    assert cat_only[0].issue_id == "AMB-502"

    issue_501 = next(i for i in created_issues if i.issue_id == "AMB-501")
    issue_502 = next(i for i in created_issues if i.issue_id == "AMB-502")

    reviewed = repository.update_ambiguity_issue_status(issue_502.id, "Reviewed", db_path=db_path)
    assert reviewed is not None and reviewed.status == "Reviewed"

    resolved = repository.update_ambiguity_issue_status(issue_502.id, "Resolved", db_path=db_path)
    assert resolved is not None and resolved.status == "Resolved"

    approved = repository.approve_requirement_improvement(issue_501.id, db_path=db_path)
    assert approved is not None
    assert approved.improvement_approved is True
    assert approved.status == "Resolved"

    updated_reqs = repository.list_requirements(project_id=project.id, db_path=db_path)
    assert updated_reqs[0].requirement_description == (
        "Passwords must be 12+ characters with upper, lower, digit, and symbol."
    )


def test_ai_analysis_ui_workflow_and_restart_persistence(monkeypatch, tmp_path: Path) -> None:
    db_path = tmp_path / "amb_ui.db"
    _patch_db_path(monkeypatch, db_path)
    connection.init_db(db_path)

    project = repository.create_project(
        ProjectCreate(name="Checkout Parity", description="Checkout spec"),
        db_path=db_path,
    )
    repository.save_requirements(
        [
            SavedRequirementCreate(
                project_id=project.id,
                requirement_id="REQ-701",
                title="Fast Checkout",
                requirement_description="Checkout must be fast and reliable.",
                requirement_category="Performance",
            )
        ],
        db_path=db_path,
    )

    mock_payload = {
        "summary": "1 ambiguity detected.",
        "issues": [
            {
                "issue_id": "AMB-701",
                "requirement_id": "REQ-701",
                "original_requirement": "Checkout must be fast and reliable.",
                "issue_category": "Vague Terminology",
                "severity": "High",
                "explanation": "'fast' and 'reliable' are unmeasurable.",
                "why_clarification_needed": "Blocks deterministic latency tests.",
                "suggested_clarification_question": "What p95 latency and uptime target is required?",
                "improved_requirement_example": "Checkout submission must complete within 1200ms at p95.",
            }
        ],
    }

    at = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"))
    at.session_state["ambiguity_engine"] = AmbiguityDetectionEngine(client=_FakeClient(mock_payload))
    at.run(timeout=15)
    assert not at.exception

    nav_btn = next(b for b in at.sidebar.button if b.key == "nav_AI Analysis")
    nav_btn.click().run(timeout=15)
    assert not at.exception

    run_btn = next(b for b in at.button if b.key == "amb_run_analysis_btn")
    run_btn.click().run(timeout=15)
    assert not at.exception

    persisted = repository.list_ambiguity_issues(project_id=project.id, db_path=db_path)
    assert len(persisted) == 1
    issue_db_id = persisted[0].id

    # Update status to Reviewed in UI
    status_sel = next(s for s in at.selectbox if s.key == f"amb_status_select_{issue_db_id}")
    status_sel.set_value("Reviewed")
    status_btn = next(b for b in at.button if b.key == f"amb_status_btn_{issue_db_id}")
    status_btn.click().run(timeout=15)
    assert not at.exception

    # Approve suggested improvement in UI
    approve_btn = next(b for b in at.button if b.key == f"amb_approve_btn_{issue_db_id}")
    approve_btn.click().run(timeout=15)
    assert not at.exception

    # Simulate application restart
    restarted = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"))
    restarted.run(timeout=15)
    assert not restarted.exception

    nav_btn_2 = next(b for b in restarted.sidebar.button if b.key == "nav_AI Analysis")
    nav_btn_2.click().run(timeout=15)
    assert not restarted.exception

    after_restart = repository.list_ambiguity_issues(project_id=project.id, db_path=db_path)
    assert len(after_restart) == 1
    assert after_restart[0].status == "Resolved"
    assert after_restart[0].improvement_approved is True

    reqs_after = repository.list_requirements(project_id=project.id, db_path=db_path)
    assert reqs_after[0].requirement_description == (
        "Checkout submission must complete within 1200ms at p95."
    )
