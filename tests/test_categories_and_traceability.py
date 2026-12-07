"""T4: nine test categories, traceable criteria, performance thresholds, and persistence."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from services.criteria_audit import (
    audit_criterion_against_requirement,
)
from services.test_synthesis_service import (
    ACCEPTANCE_CRITERIA_SYSTEM_INSTRUCTION,
    AcceptanceCriteriaService,
    ensure_traceable_criteria,
)
import src.database.connection as connection
import src.database.repository as repository
from src.database.test_cases_repo import reconcile_project_criteria
from src.models.schemas import (
    GeneratedAcceptanceCriterion,
    GeneratedGherkinScenario,
    ProjectCreate,
    SavedRequirement,
    SavedRequirementCreate,
)

NINE_CATEGORIES = (
    "Positive",
    "Negative",
    "Boundary",
    "Validation",
    "Error Handling",
    "Security",
    "Session",
    "Performance",
    "Regression",
)

# T4: gherkin test_category values that pass through the normalizer unchanged.
# "Boundary" is intentionally normalized to "Edge Case" (preserved T1 behavior).
GHERKIN_CATEGORIES = (
    "Positive",
    "Negative",
    "Edge Case",
    "Validation",
    "Security",
    "Session",
    "Performance",
    "Regression",
)


class _FakeModels:
    def __init__(self, payload: dict) -> None:
        self._payload = payload

    def generate_content(self, **kwargs):
        return SimpleNamespace(text=json.dumps(self._payload), parsed=None)


class _FakeClient:
    def __init__(self, payload: dict) -> None:
        self.models = _FakeModels(payload)


def _requirement(
    req_id: str = "REQ-901",
    with_threshold: bool = True,
) -> SavedRequirement:
    non_functional = (
        ["Login responds within 500 ms at 100 concurrent users"]
        if with_threshold
        else ["Login performs well under load"]
    )
    return SavedRequirement(
        id=1,
        project_id=1,
        project_name="Auth Portal",
        requirement_id=req_id,
        title="Secure Login and Session Lifecycle",
        requirement_description=(
            "Users authenticate with email and password; sessions expire after 30 minutes "
            "of inactivity and 5 failed attempts lock the account."
        ),
        requirement_category="Security",
        functional_requirements=["Support login form", "Expire idle sessions"],
        non_functional_requirements=non_functional,
        acceptance_conditions=["Redirect authenticated users to the dashboard"],
        business_rules=["Lock account after 5 failed attempts"],
        edge_cases=["Email-only empty submission"],
        analysis_status="Approved",
        created_at="2026-12-06 10:00 UTC",
    )


def _criterion_payloads(req_id: str = "REQ-901") -> list[dict]:
    specs = [
        ("AC-901", "Positive", "Valid credentials reach dashboard", "Authenticated user is redirected to the dashboard with HTTP 200."),
        ("AC-902", "Negative", "Invalid credentials rejected", "Invalid credentials show 'Invalid email or password' and no session is created."),
        ("AC-903", "Boundary", "Fifth failed attempt triggers lockout", "The 5th failed attempt returns HTTP 423; the 4th does not."),
        ("AC-904", "Validation", "Malformed email blocked", "A non-email string in the email field shows 'Enter a valid email address'."),
        ("AC-905", "Error Handling", "Backend outage shows error page", "When the auth service is down, HTTP 503 renders the error page with retry option."),
        ("AC-906", "Security", "Plain-text password never echoed", "The password field never echoes its value and responses never contain it."),
        ("AC-907", "Session", "Idle session expires after 30 minutes", "After 30 minutes idle, the session cookie is invalidated and re-login is required."),
        ("AC-908", "Performance", "Login completes within 500 ms at 100 users", "Login completes within 500 ms at 100 concurrent users."),
        ("AC-909", "Regression", "Remember-me flag still works", "The pre-existing remember-me flag keeps the user signed in across restarts."),
    ]
    return [
        {
            "criterion_id": cid,
            "requirement_id": req_id,
            "title": title,
            "description": f"Deterministic check for {title.lower()}.",
            "preconditions": ["Auth portal is reachable"],
            "expected_behavior": desc,
            "expected_outcome": desc,
            "priority": "High",
            "scenario_type": category,
        }
        for cid, category, title, desc in specs
    ]


def test_generation_prompt_covers_all_nine_categories() -> None:
    for category in NINE_CATEGORIES:
        assert category in ACCEPTANCE_CRITERIA_SYSTEM_INSTRUCTION
    assert "measurable threshold and unit" in ACCEPTANCE_CRITERIA_SYSTEM_INSTRUCTION
    assert "test_objective" in ACCEPTANCE_CRITERIA_SYSTEM_INSTRUCTION
    assert "source_requirement_ref" in ACCEPTANCE_CRITERIA_SYSTEM_INSTRUCTION


def test_all_nine_categories_generated_with_traceability() -> None:
    payload = {"summary": "Nine category coverage.", "criteria": _criterion_payloads()}
    svc = AcceptanceCriteriaService(client=_FakeClient(payload))
    res = svc.generate_criteria([_requirement()])

    assert [c.scenario_type for c in res.criteria] == list(NINE_CATEGORIES)
    for crit in res.criteria:
        assert crit.test_objective.strip(), f"{crit.criterion_id} missing test objective"
        assert crit.test_objective.startswith("Verify")
        assert crit.source_requirement_ref == "REQ-901"
        assert crit.expected_outcome and len(crit.expected_outcome) >= 5


def test_alias_normalization_and_invalid_category_rejected() -> None:
    crit = GeneratedAcceptanceCriterion(
        criterion_id="AC-950",
        requirement_id="REQ-901",
        title="Security alias criterion",
        description="Alias normalization maps synonyms to canonical categories.",
        preconditions=[],
        expected_behavior="Alias is normalized to Security.",
        expected_outcome="scenario_type equals Security.",
        priority="High",
        scenario_type="authentication",
    )
    assert crit.scenario_type == "Security"

    with pytest.raises(ValidationError):
        GeneratedAcceptanceCriterion(
            criterion_id="AC-951",
            requirement_id="REQ-901",
            title="Bogus category",
            description="Unknown categories must fail schema validation.",
            preconditions=[],
            expected_behavior="Schema rejects unknown categories.",
            expected_outcome="ValidationError raised.",
            priority="High",
            scenario_type="Smoke",
        )


def test_gherkin_test_category_values_all_supported() -> None:
    for category in GHERKIN_CATEGORIES:
        scn = GeneratedGherkinScenario(
            scenario_id=f"SCN-{category.replace(' ', '-')}",
            requirement_id="REQ-901",
            criterion_id="AC-901",
            feature_title="Login",
            scenario_title=f"Scenario for {category}",
            scenario_type="Scenario",
            test_category=category,
            gherkin_text=(
                "Scenario: login\n  Given the portal is reachable\n"
                "  When the user logs in\n  Then the dashboard is shown"
            ),
        )
        assert scn.test_category == category

    boundary = GeneratedGherkinScenario(
        scenario_id="SCN-B",
        requirement_id="REQ-901",
        criterion_id="AC-903",
        feature_title="Login",
        scenario_title="Boundary maps to Edge Case",
        scenario_type="Scenario",
        test_category="boundary",
        gherkin_text=(
            "Scenario: boundary\n  Given the portal is reachable\n"
            "  When the user logs in\n  Then the dashboard is shown"
        ),
    )
    assert boundary.test_category == "Edge Case"


def test_performance_requires_threshold_in_parent_requirement() -> None:
    crit = GeneratedAcceptanceCriterion(
        criterion_id="AC-908",
        requirement_id="REQ-901",
        title="Login completes within 500 ms at 100 users",
        description="Login latency stays within the stated threshold.",
        preconditions=["Auth portal is reachable"],
        expected_behavior="Login completes within 500 ms at 100 concurrent users.",
        expected_outcome="Login completes within 500 ms at 100 concurrent users.",
        priority="High",
        scenario_type="Performance",
    )

    ok = audit_criterion_against_requirement(crit, _requirement(with_threshold=True), open_issues=[])
    assert not ok.requires_clarification
    assert not any("measurable threshold" in f.lower() for f in ok.quality_flags)

    flagged = audit_criterion_against_requirement(
        crit, _requirement(with_threshold=False), open_issues=[]
    )
    assert flagged.requires_clarification
    assert any(
        "explicit measurable threshold and unit" in r for r in flagged.clarification_reasons
    )


def test_performance_without_restate_of_threshold_flagged() -> None:
    crit = GeneratedAcceptanceCriterion(
        criterion_id="AC-908",
        requirement_id="REQ-901",
        title="Login performs quickly",
        description="Login latency is acceptable.",
        preconditions=[],
        expected_behavior="Login completes fast.",
        expected_outcome="Login completes fast.",
        priority="Medium",
        scenario_type="Performance",
    )
    result = audit_criterion_against_requirement(
        crit, _requirement(with_threshold=True), open_issues=[]
    )
    assert result.requires_clarification
    assert any("does not restate" in r for r in result.clarification_reasons)


def test_ensure_traceable_criteria_defaults_objective_and_reference() -> None:
    payload = _criterion_payloads()
    raw = [
        GeneratedAcceptanceCriterion(**{**p, "test_objective": "", "source_requirement_ref": ""})
        for p in payload
    ]
    finalized = ensure_traceable_criteria(raw)
    assert len(finalized) == 9
    for crit in finalized:
        assert crit.test_objective.startswith("Verify that")
        assert crit.source_requirement_ref == "REQ-901"

    # Explicit values are preserved, not overwritten
    explicit = GeneratedAcceptanceCriterion(
        **{**payload[0], "test_objective": "Explicit objective", "source_requirement_ref": "REQ-901"}
    )
    kept = ensure_traceable_criteria([explicit])
    assert kept[0].test_objective == "Explicit objective"


@pytest.fixture()
def seeded_db(tmp_path: Path) -> tuple[Path, int]:
    db_path = tmp_path / "t4_trace.db"
    connection.init_db(db_path)
    project = repository.create_project(
        ProjectCreate(name="Auth Portal", description="T4 traceability project"),
        db_path=db_path,
    )
    repository.save_requirements(
        [
            SavedRequirementCreate(
                project_id=project.id,
                requirement_id="REQ-901",
                title="Secure Login and Session Lifecycle",
                requirement_description="Login, lockout, and session expiry behavior.",
                requirement_category="Security",
                non_functional_requirements=[
                    "Login responds within 500 ms at 100 concurrent users"
                ],
                analysis_status="Approved",
            ),
            SavedRequirementCreate(
                project_id=project.id,
                requirement_id="REQ-902",
                title="Password Recovery Performance",
                requirement_description="Password recovery emails are sent quickly.",
                requirement_category="Performance",
                analysis_status="Approved",
            ),
        ],
        db_path=db_path,
    )
    return db_path, project.id


def test_persistence_and_traceability_roundtrip(seeded_db) -> None:
    db_path, project_id = seeded_db

    items = [
        GeneratedAcceptanceCriterion(
            **{**p, "requirement_id": "REQ-901", "test_objective": "", "source_requirement_ref": ""}
        )
        for p in _criterion_payloads()
    ]
    items.append(
        GeneratedAcceptanceCriterion(
            criterion_id="AC-910",
            requirement_id="REQ-902",
            title="Recovery email arrives quickly",
            description="Recovery email is sent promptly after request.",
            preconditions=[],
            expected_behavior="Recovery email is sent promptly.",
            expected_outcome="Recovery email is sent promptly.",
            priority="High",
            scenario_type="Performance",
        )
    )

    saved = repository.save_acceptance_criteria(project_id, items, db_path=db_path)
    assert len(saved) == 10

    reloaded = repository.list_acceptance_criteria(project_id=project_id, db_path=db_path)
    assert len(reloaded) == 10

    by_cat = {c.scenario_type: c for c in reloaded}
    for category in NINE_CATEGORIES:
        assert category in by_cat, f"Missing persisted category {category}"
        crit = by_cat[category]
        assert crit.test_objective.strip(), f"{category} criterion lost its test objective"
        assert crit.source_requirement_ref == crit.requirement_id
        assert crit.requirement_id == "REQ-901"

    perf_orphan = next(c for c in reloaded if c.criterion_id == "AC-910")
    assert perf_orphan.status == "Requires Clarification"
    assert "measurable threshold" in perf_orphan.clarification_reason.lower()
    for crit in reloaded:
        if crit.criterion_id != "AC-910":
            assert crit.status != "Requires Clarification"

    # Scenario-type filter returns only the requested category
    only_security = repository.list_acceptance_criteria(
        project_id=project_id, scenario_type="Security", db_path=db_path
    )
    assert [c.scenario_type for c in only_security] == ["Security"]

    # Reconciliation preserves objectives and references (backward compatibility)
    reconcile_project_criteria(project_id, db_path=db_path)
    after = repository.list_acceptance_criteria(project_id=project_id, db_path=db_path)
    assert len(after) == 10
    for crit in after:
        if crit.criterion_id != "AC-910":
            assert crit.test_objective.strip()
            assert crit.source_requirement_ref == crit.requirement_id
