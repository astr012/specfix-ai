"""T6: deterministic completeness scoring — every deduction, boundaries, legacy, determinism."""

from pathlib import Path

import pytest

import services.completeness_service as cs
import src.database.connection as connection
import src.database.repository as repository
from services.completeness_service import (
    RequirementCompletenessScore,
    score_requirement,
    score_requirements_for_project,
)
from src.models.schemas import (
    AmbiguityIssueCreate,
    GeneratedAcceptanceCriterion,
    ProjectCreate,
    RequirementIntelligenceItem,
    SavedRequirement,
    SavedRequirementCreate,
)
import src.config as config


# ---------------------------------------------------------------------------
# Builders
# ---------------------------------------------------------------------------


def _intelligence_item(value: str) -> RequirementIntelligenceItem:
    return RequirementIntelligenceItem(value=value)


def _full_requirement(req_id: str = "REQ-601") -> SavedRequirement:
    return SavedRequirement(
        id=1,
        project_id=1,
        project_name="Scoring Fixture",
        requirement_id=req_id,
        title="Complete Requirement",
        requirement_description="Fully specified behavior.",
        requirement_category="Functional",
        user_story="As a user, I want complete behavior.",
        functional_requirements=["Behavior"],
        acceptance_conditions=["Condition A", "Condition B"],
        business_rules=["Rule A"],
        edge_cases=["Empty input"],
        analysis_status="Approved",
        created_at="2026-12-06 10:00 UTC",
        keywords=[_intelligence_item("reset")],
        actors=[_intelligence_item("User")],
        entities=[_intelligence_item("Token")],
        actions=[_intelligence_item("request")],
        conditions=[_intelligence_item("when active")],
        constraints=[_intelligence_item("TLS required")],
        outcomes=[_intelligence_item("email sent")],
        dependencies=[_intelligence_item("Email service")],
        missing_information=[_intelligence_item("retry policy")],
        contradictions=[_intelligence_item("none")],
    )


def _ambiguity(issue_id: str, severity: str, req_id: str = "REQ-601",
               status: str = "Open"):
    from src.models.schemas import AmbiguityIssueRecord

    return AmbiguityIssueRecord(
        id=1,
        project_id=1,
        issue_id=issue_id,
        requirement_id=req_id,
        original_requirement="Original",
        issue_category="Ambiguous Threshold",
        severity=severity,
        explanation="Not numerically defined.",
        why_clarification_needed="No testable boundary.",
        suggested_clarification_question="What exact threshold applies?",
        improved_requirement_example="Within 500 ms.",
        status=status,
        created_at="2026-12-06 10:00 UTC",
        updated_at="2026-12-06 10:00 UTC",
    )


def _criterion_record(status: str = "Approved", req_id: str = "REQ-601"):
    from src.models.schemas import AcceptanceCriterionRecord

    return AcceptanceCriterionRecord(
        id=1,
        project_id=1,
        requirement_id=req_id,
        criterion_id="AC-601",
        title="Covered",
        description="covered",
        expected_behavior="behaves",
        expected_outcome="passes",
        priority="High",
        scenario_type="Positive",
        status=status,
        created_at="2026-12-06 10:00 UTC",
        updated_at="2026-12-06 10:00 UTC",
    )


def _scenario_record(req_id: str = "REQ-601"):
    from src.models.schemas import GherkinScenarioRecord

    return GherkinScenarioRecord(
        id=1,
        project_id=1,
        requirement_id=req_id,
        criterion_id="AC-601",
        scenario_id="SCN-601",
        feature_title="Feature",
        scenario_title="Scenario",
        scenario_type="Scenario",
        test_category="Positive",
        gherkin_text="Scenario: x\n  Given a\n  When b\n  Then c",
        status="Approved",
        created_at="2026-12-06 10:00 UTC",
        updated_at="2026-12-06 10:00 UTC",
    )


def _test_record(req_id: str = "REQ-601"):
    from src.models.schemas import PlaywrightTestRecord

    return PlaywrightTestRecord(
        id=1,
        project_id=1,
        requirement_id=req_id,
        criterion_id="AC-601",
        scenario_id="SCN-601",
        test_id="PW-601",
        test_description="covers",
        assertions=["asserts"],
        script_code="# script",
        status="Approved",
        created_at="2026-12-06 10:00 UTC",
        updated_at="2026-12-06 10:00 UTC",
    )


def _execution_record(status: str = "Passed", req_id: str = "REQ-601",
                      record_id: int = 1):
    from src.models.schemas import TestExecutionRecord

    return TestExecutionRecord(
        id=record_id,
        project_id=1,
        test_id="PW-601",
        requirement_id=req_id,
        scenario_id="SCN-601",
        execution_status=status,
        duration_ms=100,
        executed_at="2026-12-06 10:00 UTC",
    )


def _score(req=None, **kwargs):
    req = req or _full_requirement()
    return score_requirement(
        req,
        ambiguity_issues=kwargs.pop("issues", []),
        criteria=kwargs.pop("criteria", []),
        scenarios=kwargs.pop("scenarios", []),
        playwright_tests=kwargs.pop("tests", []),
        executions=kwargs.pop("executions", []),
    )


# ---------------------------------------------------------------------------
# Full coverage and overall contract
# ---------------------------------------------------------------------------


def test_fully_covered_requirement_scores_100_green() -> None:
    score = _score(
        criteria=[_criterion_record() for _ in range(3)],
        scenarios=[_scenario_record()],
        tests=[_test_record()],
        executions=[_execution_record()],
    )
    assert score.overall_score == 100
    assert score.status == "Green"
    assert score.deductions == []
    assert score.missing_information == []
    assert score.improvement_suggestions == []
    assert score.legacy_record is False
    assert 0 <= score.overall_score <= 100


def test_status_thresholds() -> None:
    assert cs._status_for(100) == "Green"
    assert cs._status_for(80) == "Green"
    assert cs._status_for(79) == "Amber"
    assert cs._status_for(50) == "Amber"
    assert cs._status_for(49) == "Red"
    assert cs._status_for(0) == "Red"


# ---------------------------------------------------------------------------
# Individual deduction groups
# ---------------------------------------------------------------------------


def test_structure_deductions() -> None:
    req = _full_requirement().model_copy(
        update={
            "acceptance_conditions": [],
            "edge_cases": [],
            "business_rules": [],
        }
    )
    score = _score(
        req=req,
        criteria=[_criterion_record() for _ in range(3)],
        scenarios=[_scenario_record()],
        tests=[_test_record()],
        executions=[_execution_record()],
    )
    reasons = " | ".join(d.reason for d in score.deductions)
    assert "no acceptance conditions" in reasons
    assert "no edge cases" in reasons
    assert "no business rules" in reasons
    assert score.overall_score == 100 - (8 + 6 + 4)
    assert "Acceptance conditions" in score.missing_information
    assert any("edge cases" in m.lower() for m in score.missing_information)
    assert score.improvement_suggestions


def test_missing_intelligence_sections_deduct_1_5_each() -> None:
    req = _full_requirement().model_copy(update={"constraints": [], "outcomes": []})
    score = _score(
        req=req,
        criteria=[_criterion_record() for _ in range(3)],
        scenarios=[_scenario_record()],
        tests=[_test_record()],
        executions=[_execution_record()],
    )
    assert score.legacy_record is False
    intel = [d for d in score.deductions if "Intelligence section" in d.reason]
    assert len(intel) == 2
    assert all(d.points == 1.5 for d in intel)
    assert score.overall_score == 100 - 3
    assert "Constraints" in score.missing_information
    assert "Outcomes" in score.missing_information


def test_legacy_requirement_flat_15_deduction() -> None:
    legacy = SavedRequirement(
        id=2,
        project_id=1,
        project_name="Scoring Fixture",
        requirement_id="REQ-602",
        title="Legacy",
        requirement_description="Pre-T2 record with no intelligence.",
        requirement_category="Functional",
        acceptance_conditions=["Condition"],
        business_rules=["Rule"],
        edge_cases=["Edge"],
        analysis_status="Approved",
        created_at="2026-11-01 09:00 UTC",
    )
    score = _score(
        req=legacy,
        criteria=[_criterion_record(req_id="REQ-602") for _ in range(3)],
        scenarios=[_scenario_record(req_id="REQ-602")],
        tests=[_test_record(req_id="REQ-602")],
        executions=[_execution_record(req_id="REQ-602")],
    )
    assert score.legacy_record is True
    legacy_deductions = [d for d in score.deductions if "Legacy record" in d.reason]
    assert len(legacy_deductions) == 1
    assert legacy_deductions[0].points == 15.0
    assert score.overall_score == 85
    assert "legacy" in " ".join(score.missing_information).lower()
    assert any("re-analyze" in s.lower() for s in score.improvement_suggestions)


def test_ambiguity_deductions_by_severity() -> None:
    score = _score(
        issues=[_ambiguity("AMB-1", "High")],
        criteria=[_criterion_record() for _ in range(3)],
        scenarios=[_scenario_record()],
        tests=[_test_record()],
        executions=[_execution_record()],
    )
    assert score.overall_score == 92  # 100 - 8
    assert any("high" in d.reason.lower() for d in score.deductions)

    score_m = _score(
        issues=[_ambiguity("AMB-1", "Medium")],
        criteria=[_criterion_record() for _ in range(3)],
        scenarios=[_scenario_record()],
        tests=[_test_record()],
        executions=[_execution_record()],
    )
    assert score_m.overall_score == 96  # 100 - 4

    score_l = _score(
        issues=[_ambiguity("AMB-1", "Low")],
        criteria=[_criterion_record() for _ in range(3)],
        scenarios=[_scenario_record()],
        tests=[_test_record()],
        executions=[_execution_record()],
    )
    assert score_l.overall_score == 98  # 100 - 2


def test_ambiguity_group_cap_at_20() -> None:
    issues = [_ambiguity(f"AMB-{i}", "High") for i in range(5)]  # 40 raw
    score = _score(
        issues=issues,
        criteria=[_criterion_record() for _ in range(3)],
        scenarios=[_scenario_record()],
        tests=[_test_record()],
        executions=[_execution_record()],
    )
    ambiguity_points = sum(
        d.points for d in score.deductions if "ambiguity" in d.reason
    )
    assert ambiguity_points == 20.0
    assert score.overall_score == 80


def test_resolved_ambiguities_not_deducted() -> None:
    score = _score(
        issues=[_ambiguity("AMB-1", "High", status="Resolved")],
        criteria=[_criterion_record() for _ in range(3)],
        scenarios=[_scenario_record()],
        tests=[_test_record()],
        executions=[_execution_record()],
    )
    assert score.overall_score == 100
    assert score.deductions == []


def test_no_criteria_deducts_10() -> None:
    score = _score(scenarios=[_scenario_record()], tests=[_test_record()],
                   executions=[_execution_record()])
    assert any("No acceptance criteria" in d.reason for d in score.deductions)
    assert next(d.points for d in score.deductions if "No acceptance criteria" in d.reason) == 10.0
    assert score.overall_score == 90
    assert "Acceptance criteria" in score.missing_information


def test_thin_criteria_deducts_4() -> None:
    score = _score(
        criteria=[_criterion_record(), _criterion_record()],  # 2 < 3
        scenarios=[_scenario_record()],
        tests=[_test_record()],
        executions=[_execution_record()],
    )
    assert any("fewer than 3" in d.reason.lower() for d in score.deductions)
    assert score.overall_score == 96


def test_clarification_criteria_deduct_2_each_capped_4() -> None:
    score = _score(
        criteria=[
            _criterion_record(status="Requires Clarification"),
            _criterion_record(status="Requires Clarification"),
            _criterion_record(status="Requires Clarification"),
        ],
        scenarios=[_scenario_record()],
        tests=[_test_record()],
        executions=[_execution_record()],
    )
    clar = next(d for d in score.deductions if "Requires Clarification" in d.reason)
    assert clar.points == 4.0  # 3 x 2 capped at 4
    assert score.overall_score == 96
    assert any("AC-601" in m for m in score.missing_information)


def test_no_scenarios_no_tests_no_executions_deductions() -> None:
    score = _score(
        criteria=[_criterion_record() for _ in range(3)],
        tests=[_test_record()],
        executions=[_execution_record()],
    )
    # no scenarios: -5
    assert any("No Gherkin scenarios" in d.reason for d in score.deductions)
    assert score.overall_score == 95

    score = _score(
        criteria=[_criterion_record() for _ in range(3)],
        scenarios=[_scenario_record()],
        executions=[_execution_record()],
    )
    # no tests: -4
    assert any("No Playwright tests" in d.reason for d in score.deductions)
    assert score.overall_score == 96

    score = _score(
        criteria=[_criterion_record() for _ in range(3)],
        scenarios=[_scenario_record()],
        tests=[_test_record()],
    )
    # no executions: -3
    assert any("No test execution results" in d.reason for d in score.deductions)
    assert score.overall_score == 97


def test_failed_latest_execution_deducts_5() -> None:
    score = _score(
        criteria=[_criterion_record() for _ in range(3)],
        scenarios=[_scenario_record()],
        tests=[_test_record()],
        executions=[
            _execution_record("Passed", record_id=1),
            _execution_record("Failed", record_id=2),
        ],
    )
    assert any("is 'Failed'" in d.reason for d in score.deductions)
    assert score.overall_score == 95

    # A later passing run removes the deduction
    score = _score(
        criteria=[_criterion_record() for _ in range(3)],
        scenarios=[_scenario_record()],
        tests=[_test_record()],
        executions=[
            _execution_record("Failed", record_id=1),
            _execution_record("Passed", record_id=2),
        ],
    )
    assert score.overall_score == 100


# ---------------------------------------------------------------------------
# Boundary scores
# ---------------------------------------------------------------------------


def test_score_boundaries_green_amber_red() -> None:
    # 20 deduction -> 80 (Green)
    score = _score(
        issues=[_ambiguity("AMB-1", "High"), _ambiguity("AMB-2", "High"),
                _ambiguity("AMB-3", "Medium")],
        criteria=[_criterion_record() for _ in range(3)],
        scenarios=[_scenario_record()],
        tests=[_test_record()],
        executions=[_execution_record()],
    )
    assert score.overall_score == 80
    assert score.status == "Green"

    # 21 deduction -> 79 (Amber)
    score = _score(
        issues=[_ambiguity("AMB-1", "High"), _ambiguity("AMB-2", "High"),
                _ambiguity("AMB-3", "Low")],
        criteria=[_criterion_record() for _ in range(3)],
        scenarios=[_scenario_record()],
        tests=[_test_record()],
    )
    assert score.overall_score == 79
    assert score.status == "Amber"

    # 50 deduction -> 50 (Amber)
    req = _full_requirement().model_copy(
        update={"acceptance_conditions": [], "edge_cases": [], "business_rules": []}
    )
    score = _score(
        req=req,
        issues=[_ambiguity("AMB-1", "High"), _ambiguity("AMB-2", "Low")],
        # no criteria (-10), no scenarios (-5), no tests (-4), no executions (-3)
    )
    assert score.overall_score == 50
    assert score.status == "Amber"

    # 51 deduction -> 49 (Red)
    score = _score(
        req=req,
        issues=[_ambiguity(f"AMB-{i}", "High") for i in range(3)],
        # ambiguity 20 (capped) + structure 18 + no criteria 10 + no executions 3 = 51
        scenarios=[_scenario_record()],
        tests=[_test_record()],
    )
    assert score.overall_score == 49
    assert score.status == "Red"


def test_score_floored_at_zero(monkeypatch) -> None:
    # Raise the ambiguity cap so raw deductions exceed 100 and verify the floor
    monkeypatch.setattr(cs, "AMBIGUITY_GROUP_CAP", 500.0)
    score = _score(
        issues=[_ambiguity(f"AMB-{i}", "High") for i in range(20)],  # 160 raw
        criteria=[_criterion_record() for _ in range(3)],
        scenarios=[_scenario_record()],
        tests=[_test_record()],
        executions=[_execution_record()],
    )
    assert score.overall_score == 0
    assert score.status == "Red"


# ---------------------------------------------------------------------------
# Determinism
# ---------------------------------------------------------------------------


def test_scoring_is_deterministic_and_order_independent() -> None:
    kwargs = dict(
        issues=[_ambiguity(f"AMB-{i}", s) for i, s in enumerate(["High", "Low", "Medium"])],
        criteria=[
            _criterion_record(status="Requires Clarification"),
            _criterion_record(),
            _criterion_record(),
        ],
        scenarios=[_scenario_record()],
        tests=[_test_record()],
        executions=[_execution_record("Failed", record_id=1), _execution_record("Passed", record_id=2)],
    )
    first = _score(**{k: list(v) for k, v in kwargs.items()})

    # Repeated with identical inputs -> identical result
    second = _score(**{k: list(v) for k, v in kwargs.items()})
    assert first == second
    assert first.overall_score == second.overall_score

    # Reversed input order -> same score and status
    reversed_inputs = {
        "issues": list(reversed(kwargs["issues"])),
        "criteria": list(reversed(kwargs["criteria"])),
        "scenarios": kwargs["scenarios"],
        "tests": kwargs["tests"],
        "executions": list(reversed(kwargs["executions"])),
    }
    third = _score(**reversed_inputs)
    assert third.overall_score == first.overall_score
    assert third.status == first.status
    assert third.deductions == first.deductions


# ---------------------------------------------------------------------------
# DB integration
# ---------------------------------------------------------------------------


def test_score_requirements_for_project_from_sqlite(tmp_path: Path) -> None:
    db_path = tmp_path / "t6_scoring.db"
    connection.init_db(db_path)
    project = repository.create_project(
        ProjectCreate(name="Scoring Project", description="T6"),
        db_path=db_path,
    )
    repository.save_requirements(
        [
            SavedRequirementCreate(
                project_id=project.id,
                requirement_id="REQ-701",
                title="Rich",
                requirement_description="Fully specified.",
                requirement_category="Functional",
                acceptance_conditions=["Cond"],
                business_rules=["Rule"],
                edge_cases=["Edge"],
                analysis_status="Approved",
                keywords=[_intelligence_item("reset")],
                actors=[_intelligence_item("User")],
                entities=[_intelligence_item("Token")],
                actions=[_intelligence_item("request")],
                conditions=[_intelligence_item("active")],
                constraints=[_intelligence_item("tls")],
                outcomes=[_intelligence_item("sent")],
                dependencies=[_intelligence_item("email")],
                missing_information=[_intelligence_item("retry")],
                contradictions=[_intelligence_item("none")],
            ),
            SavedRequirementCreate(
                project_id=project.id,
                requirement_id="REQ-702",
                title="Legacy",
                requirement_description="No intelligence.",
                requirement_category="Functional",
                analysis_status="Approved",
            ),
        ],
        db_path=db_path,
    )
    repository.save_ambiguity_issues(
        [
            AmbiguityIssueCreate(
                project_id=project.id,
                issue_id="AMB-701",
                requirement_id="REQ-701",
                original_requirement="Original",
                issue_category="Ambiguous Timing",
                severity="Medium",
                explanation="Timing not defined.",
                why_clarification_needed="No threshold.",
                suggested_clarification_question="What response time?",
                improved_requirement_example="Within 300 ms.",
                status="Open",
            )
        ],
        db_path=db_path,
    )
    distinct_titles = [
        "Valid credentials reach dashboard",
        "Invalid credentials rejected with message",
        "Fifth failed attempt locks the account",
    ]
    distinct_descriptions = [
        "Correct email and password redirect to the dashboard.",
        "Wrong password shows an error and no session is created.",
        "The fifth consecutive failed attempt returns HTTP 423.",
    ]
    distinct_behaviors = [
        "System authenticates and redirects to the dashboard.",
        "System rejects the login and shows 'Invalid email or password'.",
        "System locks the account after five failures.",
    ]
    distinct_outcomes = [
        "Dashboard URL is reached with HTTP 200.",
        "Error message shown; no session cookie is set.",
        "HTTP 423 and lockout notice displayed.",
    ]
    repository.save_acceptance_criteria(
        project.id,
        [
            GeneratedAcceptanceCriterion(
                criterion_id=f"AC-70{i}",
                requirement_id="REQ-701",
                title=distinct_titles[i],
                description=distinct_descriptions[i],
                preconditions=[],
                expected_behavior=distinct_behaviors[i],
                expected_outcome=distinct_outcomes[i],
                priority="High",
                scenario_type="Positive",
            )
            for i in range(3)
        ],
        db_path=db_path,
    )

    scores = score_requirements_for_project(project.id, db_path=db_path)
    assert len(scores) == 2

    by_req = {s.requirement_id: s for s in scores}
    rich = by_req["REQ-701"]
    legacy = by_req["REQ-702"]

    # Rich: -4 (medium ambiguity) - 5 (no scenarios) - 4 (no tests) - 3 (no executions) = 84
    assert rich.overall_score == 84
    assert rich.status == "Green"
    assert rich.legacy_record is False
    assert any("AMB-701" in d.reason for d in rich.deductions)

    # Legacy: -15 legacy - 18 structure - 10 criteria - 5 - 4 - 3 = 45
    assert legacy.legacy_record is True
    assert legacy.overall_score == 45
    assert legacy.status == "Red"

    # Deterministic repeated run over the same DB state
    again = score_requirements_for_project(project.id, db_path=db_path)
    assert again == scores
