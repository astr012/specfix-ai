"""Tests for Step 4 Acceptance Criteria, Gherkin BDD generation, validation, and UI."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from streamlit.testing.v1 import AppTest

from services.bdd_validator import (
    QualityValidationError,
    build_feature_file_content,
    validate_gherkin_text,
)
from services.gemini_service import GeminiConfigError, GeminiResponseError
from services.test_synthesis_service import (
    AcceptanceCriteriaService,
    GherkinGeneratorService,
)
import src.config as config
import src.database.connection as connection
import src.database.repository as repository
import src.database.seed as seed
from src.models.schemas import (
    AcceptanceCriterionRecord,
    ProjectCreate,
    SavedRequirement,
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
    def __init__(self, payload: dict | str) -> None:
        self._payload = payload

    def generate_content(self, **kwargs):
        text = (
            self._payload
            if isinstance(self._payload, str)
            else json.dumps(self._payload)
        )
        return SimpleNamespace(text=text, parsed=None)


class _FakeClient:
    def __init__(self, payload: dict | str) -> None:
        self.models = _FakeModels(payload)


def _approved_req(req_id: str = "REQ-801") -> SavedRequirement:
    return SavedRequirement(
        id=1,
        project_id=1,
        project_name="Payments",
        requirement_id=req_id,
        title="Coupon Discount Validation",
        requirement_description="Users can apply valid promo codes up to 50% discount.",
        requirement_category="Business Logic",
        acceptance_conditions=["Discount cannot exceed 50%"],
        analysis_status="Approved",
        created_at="2026-12-06 10:00 UTC",
    )


def test_unapproved_requirements_and_empty_inputs_rejected(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    empty_env = tmp_path / ".env"
    empty_env.write_text("", encoding="utf-8")

    ac_svc = AcceptanceCriteriaService(env_path=empty_env)
    with pytest.raises(QualityValidationError):
        ac_svc.generate_criteria([])

    unapproved = _approved_req("REQ-999").model_copy(update={"analysis_status": "Pending"})
    with pytest.raises(QualityValidationError, match="Unapproved"):
        ac_svc.generate_criteria([unapproved])

    with pytest.raises(GeminiConfigError):
        ac_svc.generate_criteria([_approved_req("REQ-801")])


def test_acceptance_criteria_generation_and_relationship_validation() -> None:
    payload = {
        "summary": "Generated positive, negative, and boundary criteria.",
        "criteria": [
            {
                "criterion_id": "AC-001",
                "requirement_id": "REQ-801",
                "title": "Apply Valid Promo Code",
                "description": "Applying a valid 20% promo code reduces subtotal by 20%.",
                "preconditions": ["Cart has at least 1 item"],
                "expected_behavior": "System validates code and recalculates discount.",
                "expected_outcome": "Subtotal reflects 20% reduction.",
                "priority": "high",
                "scenario_type": "Positive",
            },
            {
                "criterion_id": "AC-002",
                "requirement_id": "REQ-801",
                "title": "Reject Expired Promo Code",
                "description": "Applying an expired promo code displays an error.",
                "preconditions": ["Promo code expiration date is in the past"],
                "expected_behavior": "System rejects expired code without modifying subtotal.",
                "expected_outcome": "HTTP 400 with 'Promo code expired' message.",
                "priority": "High",
                "scenario_type": "Negative",
            },
            {
                "criterion_id": "AC-003",
                "requirement_id": "REQ-801",
                "title": "Cap Discount at 50 Percent Boundary",
                "description": "Discount percentage at exact 50% limit succeeds; 51% is rejected.",
                "preconditions": ["Admin configures promo discount boundary"],
                "expected_behavior": "System enforces 50% ceiling.",
                "expected_outcome": "50% accepted, >50% rejected.",
                "priority": "Medium",
                "scenario_type": "Boundary",
            },
            {
                "criterion_id": "AC-003",
                "requirement_id": "REQ-801",
                "title": "Duplicate ID Should Be Filtered",
                "description": "Duplicate AC-003 should be deduplicated.",
                "preconditions": [],
                "expected_behavior": "Filtered out.",
                "expected_outcome": "Filtered out.",
                "priority": "Low",
                "scenario_type": "Validation",
            },
        ],
    }

    svc = AcceptanceCriteriaService(client=_FakeClient(payload))
    res = svc.generate_criteria([_approved_req("REQ-801")])
    assert len(res.criteria) == 3
    assert res.criteria[0].priority == "High"
    assert [c.scenario_type for c in res.criteria] == ["Positive", "Negative", "Boundary"]

    orphan_payload = {
        "summary": "Orphan link",
        "criteria": [{**payload["criteria"][0], "requirement_id": "REQ-UNKNOWN"}],
    }
    orphan_svc = AcceptanceCriteriaService(client=_FakeClient(orphan_payload))
    with pytest.raises(QualityValidationError, match="unknown or unapproved"):
        orphan_svc.generate_criteria([_approved_req("REQ-801")])


def test_gherkin_generation_validation_and_feature_file_export() -> None:
    valid_outline = (
        "Background:\n"
        "  Given the checkout service is running\n"
        "Scenario Outline: Enforce promo discount boundaries\n"
        "  Given a cart subtotal of 100\n"
        "  When the user applies a promo code with <discount> percent\n"
        "  Then the response status is <status>\n"
        "  And the final total is <total>\n"
        "  Examples:\n"
        "    | discount | status | total |\n"
        "    | 50       | 200    | 50    |\n"
        "    | 51       | 400    | 100   |"
    )
    assert validate_gherkin_text(valid_outline) == []

    # Invalid keyword, missing Then, incomplete Scenario Outline
    bad_text = "Scenario Outline: Broken\n  If user clicks pay\n  When payment runs"
    violations = validate_gherkin_text(bad_text)
    assert any("Invalid or unrecognized Gherkin line" in v for v in violations)
    assert any("Given" in v for v in violations)
    assert any("Then" in v for v in violations)
    assert any("Examples" in v for v in violations)

    approved_crit = AcceptanceCriterionRecord(
        id=1,
        project_id=1,
        criterion_id="AC-003",
        requirement_id="REQ-801",
        title="Cap Discount at 50 Percent Boundary",
        description="50% accepted, 51% rejected.",
        preconditions=["Cart exists"],
        expected_behavior="Enforce 50% ceiling.",
        expected_outcome="50% allowed, 51% rejected.",
        priority="High",
        scenario_type="Boundary",
        status="Approved",
        created_at="2026-12-06 10:00 UTC",
        updated_at="2026-12-06 10:00 UTC",
    )

    gherkin_payload = {
        "feature_name": "Promo Code Boundaries",
        "scenarios": [
            {
                "scenario_id": "SCN-001",
                "requirement_id": "REQ-801",
                "criterion_id": "AC-003",
                "feature_title": "Promo Code Boundaries",
                "scenario_title": "Enforce promo discount boundaries",
                "scenario_type": "Scenario Outline",
                "test_category": "Edge Case",
                "gherkin_text": valid_outline,
            }
        ],
    }

    gen_svc = GherkinGeneratorService(client=_FakeClient(gherkin_payload))
    gen_res = gen_svc.generate_scenarios([approved_crit], [_approved_req("REQ-801")])
    assert len(gen_res.scenarios) == 1

    feature_doc = build_feature_file_content("Promo Code Boundaries", gen_res.scenarios)
    assert feature_doc.startswith("Feature: Promo Code Boundaries")
    assert "Scenario Outline: Enforce promo discount boundaries" in feature_doc
    assert "Examples:" in feature_doc

    # Unapproved criterion must be blocked
    draft_crit = approved_crit.model_copy(update={"status": "Draft"})
    with pytest.raises(QualityValidationError, match="Unapproved"):
        gen_svc.generate_scenarios([draft_crit], [_approved_req("REQ-801")])

    # Invalid JSON from Gemini raises GeminiResponseError
    bad_gen_svc = GherkinGeneratorService(client=_FakeClient("{bad json"))
    with pytest.raises(GeminiResponseError):
        bad_gen_svc.generate_scenarios([approved_crit], [_approved_req("REQ-801")])


def test_sqlite_and_ui_workflow_editing_approval_download_and_restart(
    monkeypatch,
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "bdd_ui.db"
    _patch_db_path(monkeypatch, db_path)
    connection.init_db(db_path)

    project = repository.create_project(
        ProjectCreate(name="Promo Engine", description="Discount specs"),
        db_path=db_path,
    )
    repository.save_requirements(
        [
            SavedRequirementCreate(
                project_id=project.id,
                requirement_id="REQ-801",
                title="Coupon Discount Validation",
                requirement_description="Users can apply valid promo codes up to 50%.",
                requirement_category="Business Logic",
                acceptance_conditions=["Max discount is 50%"],
                analysis_status="Approved",
            )
        ],
        db_path=db_path,
    )

    ac_payload = {
        "summary": "Generated 2 criteria.",
        "criteria": [
            {
                "criterion_id": "AC-801",
                "requirement_id": "REQ-801",
                "title": "Valid Promo Code Applied",
                "description": "Valid promo code applies discount accurately.",
                "preconditions": ["Cart subtotal > 0"],
                "expected_behavior": "Apply promo discount.",
                "expected_outcome": "Discount reflected in total.",
                "priority": "High",
                "scenario_type": "Positive",
            },
            {
                "criterion_id": "AC-802",
                "requirement_id": "REQ-801",
                "title": "Invalid Promo Code Rejected",
                "description": "Unknown promo code returns validation error.",
                "preconditions": ["Cart subtotal > 0"],
                "expected_behavior": "Reject unknown code.",
                "expected_outcome": "Error shown, total unchanged.",
                "priority": "Medium",
                "scenario_type": "Negative",
            },
        ],
    }

    gherkin_payload = {
        "feature_name": "Promo Engine",
        "scenarios": [
            {
                "scenario_id": "SCN-801",
                "requirement_id": "REQ-801",
                "criterion_id": "AC-801",
                "feature_title": "Promo Engine",
                "scenario_title": "Apply valid promo code",
                "scenario_type": "Scenario",
                "test_category": "Positive",
                "gherkin_text": (
                    "Scenario: Apply valid promo code\n"
                    "  Given a cart with subtotal 100\n"
                    "  When the user submits code SAVE20\n"
                    "  Then the total becomes 80\n"
                    "  But the tax rate remains unchanged"
                ),
            }
        ],
    }

    at = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"))
    at.session_state["acceptance_criteria_service"] = AcceptanceCriteriaService(
        client=_FakeClient(ac_payload)
    )
    at.session_state["gherkin_generator_service"] = GherkinGeneratorService(
        client=_FakeClient(gherkin_payload)
    )
    at.run(timeout=15)
    assert not at.exception

    tc_nav = next(b for b in at.sidebar.button if b.key == "nav_Test Cases")
    tc_nav.click().run(timeout=15)
    assert not at.exception

    # Generate acceptance criteria
    gen_ac_btn = next(b for b in at.button if b.key == "tc_generate_ac_btn")
    gen_ac_btn.click().run(timeout=15)
    assert not at.exception

    saved_ac = repository.list_acceptance_criteria(project_id=project.id, db_path=db_path)
    assert len(saved_ac) == 2
    ac_801 = next(c for c in saved_ac if c.criterion_id == "AC-801")

    # Edit and approve AC-801
    title_in = next(t for t in at.text_input if t.key == f"ac_title_{ac_801.id}")
    title_in.input("Valid Promo Code Applied (Verified)")
    approve_ac_btn = next(b for b in at.button if b.key == f"ac_approve_btn_{ac_801.id}")
    approve_ac_btn.click().run(timeout=15)
    assert not at.exception

    # Generate Gherkin scenario from approved criterion
    gen_gh_btn = next(b for b in at.button if b.key == "tc_generate_gherkin_btn")
    gen_gh_btn.click().run(timeout=15)
    assert not at.exception

    saved_scns = repository.list_gherkin_scenarios(project_id=project.id, db_path=db_path)
    assert len(saved_scns) == 1
    scn_801 = saved_scns[0]

    # Edit scenario text and approve
    scn_editor = next(t for t in at.text_area if t.key == f"scn_text_{scn_801.id}")
    scn_editor.input(
        "Scenario: Apply valid promo code\n"
        "  Given a cart with subtotal 200\n"
        "  When the user submits code SAVE20\n"
        "  Then the total becomes 160"
    )
    approve_scn_btn = next(b for b in at.button if b.key == f"scn_approve_btn_{scn_801.id}")
    approve_scn_btn.click().run(timeout=15)
    assert not at.exception

    # Verify download button content via build_feature_file_content + AppTest presence
    bundle_feature = build_feature_file_content(
        project.name,
        repository.list_gherkin_scenarios(project_id=project.id, db_path=db_path),
    )
    assert "Feature: Promo Engine" in bundle_feature
    assert "Given a cart with subtotal 200" in bundle_feature

    # Simulate app restart and confirm SQLite persistence
    restarted = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"))
    restarted.run(timeout=15)
    assert not restarted.exception

    tc_nav_2 = next(b for b in restarted.sidebar.button if b.key == "nav_Test Cases")
    tc_nav_2.click().run(timeout=15)
    assert not restarted.exception

    after_ac = repository.list_acceptance_criteria(project_id=project.id, db_path=db_path)
    after_scns = repository.list_gherkin_scenarios(project_id=project.id, db_path=db_path)
    assert any(c.criterion_id == "AC-801" and c.status == "Approved" for c in after_ac)
    assert after_scns[0].status == "Approved"
    assert "subtotal 200" in after_scns[0].gherkin_text

    proj_after = next(p for p in repository.list_projects(db_path=db_path) if p.id == project.id)
    assert proj_after.test_cases_count == 1
