"""T5: Requirement Explorer search, filters, legacy records, and related-record navigation."""

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

import src.config as config
import src.database.connection as connection
import src.database.repository as repository
import src.database.seed as seed
from src.models.schemas import (
    AcceptanceCriterionRecord,
    AmbiguityIssueCreate,
    GeneratedAcceptanceCriterion,
    ProjectCreate,
    RequirementIntelligenceItem,
    SavedRequirement,
    SavedRequirementCreate,
)
from src.pages.requirement_explorer import (
    compute_completeness,
    filter_requirements,
    group_related_records,
    matches_search,
)
import src.ui.components as components


def _patch_db_path(monkeypatch, db_path: Path) -> None:
    for module in (
        config,
        connection,
        repository,
        seed,
        components,
    ):
        if hasattr(module, "DEFAULT_DB_PATH"):
            monkeypatch.setattr(module, "DEFAULT_DB_PATH", db_path)


def _rich_saved_requirement(req_id: str = "REQ-101") -> SavedRequirement:
    return SavedRequirement(
        id=1,
        project_id=1,
        project_name="Auth Portal",
        requirement_id=req_id,
        title="Password Reset via Email",
        requirement_description="A registered user can request a password reset link by email.",
        requirement_category="Functional",
        user_story="As a user, I want to reset my password via email.",
        functional_requirements=["Send reset link"],
        acceptance_conditions=["Reset link expires after 15 minutes"],
        business_rules=["One active reset token per user"],
        edge_cases=["Unknown email address"],
        analysis_status="Approved",
        created_at="2026-12-06 10:00 UTC",
        keywords=[RequirementIntelligenceItem(value="password reset"),
                  RequirementIntelligenceItem(value="email token")],
        actors=[RequirementIntelligenceItem(value="Registered User"),
                RequirementIntelligenceItem(value="Administrator")],
        entities=[RequirementIntelligenceItem(value="Session Token"),
                  RequirementIntelligenceItem(value="Email Address")],
        actions=[RequirementIntelligenceItem(value="request reset link")],
        outcomes=[RequirementIntelligenceItem(value="reset email sent")],
    )


def _legacy_saved_requirement(req_id: str = "REQ-102") -> SavedRequirement:
    return SavedRequirement(
        id=2,
        project_id=1,
        project_name="Auth Portal",
        requirement_id=req_id,
        title="Legacy SSO Requirement",
        requirement_description="The system supports single sign-on for internal tools.",
        requirement_category="Security",
        analysis_status="Pending",
        created_at="2026-11-01 09:00 UTC",
    )


def _issue(issue_id: str, req_id: str, severity: str, status: str) -> AmbiguityIssueCreate:
    return AmbiguityIssueCreate(
        project_id=1,
        issue_id=issue_id,
        requirement_id=req_id,
        original_requirement=f"Original text of {req_id}",
        issue_category="Ambiguous Threshold",
        severity=severity,
        explanation="The threshold for this behavior is not numerically defined.",
        why_clarification_needed="A testable boundary cannot be derived without a number.",
        suggested_clarification_question="What exact threshold should apply?",
        improved_requirement_example="The system must respond within 500 ms.",
        status=status,
    )


def _criterion(crit_id: str, req_id: str) -> GeneratedAcceptanceCriterion:
    return GeneratedAcceptanceCriterion(
        criterion_id=crit_id,
        requirement_id=req_id,
        title="Reset link delivered",
        description="Reset link email is delivered for a known address.",
        preconditions=["User exists"],
        expected_behavior="System sends the reset email.",
        expected_outcome="Reset email is received.",
        priority="High",
        scenario_type="Positive",
    )


# ---------------------------------------------------------------------------
# Pure helper tests: search, filters, completeness, grouping
# ---------------------------------------------------------------------------


def test_search_by_id_keyword_actor_entity() -> None:
    rich = _rich_saved_requirement()
    legacy = _legacy_saved_requirement()

    assert matches_search(rich, "req-101", "Requirement ID")
    assert not matches_search(legacy, "req-101", "Requirement ID")

    assert matches_search(rich, "reset link", "Keyword")
    assert matches_search(rich, "sso", "Keyword") is False
    assert matches_search(legacy, "single sign-on", "Keyword")

    assert matches_search(rich, "administrator", "Actor")
    assert not matches_search(legacy, "administrator", "Actor")
    assert matches_search(legacy, "admin", "Actor") is False

    assert matches_search(rich, "session token", "Entity")
    assert not matches_search(legacy, "session token", "Entity")

    # All-fields mode matches id, keyword corpus, actors, or entities
    assert matches_search(rich, "REQ-101", "All Fields")
    assert matches_search(rich, "password", "All Fields")
    assert matches_search(rich, "registered user", "All Fields")
    assert matches_search(legacy, "internal tools", "All Fields")

    # Blank search matches everything
    assert matches_search(legacy, "   ", "All Fields")


def test_filters_analysis_status_severity_and_review_status() -> None:
    rich = _rich_saved_requirement()  # Approved
    legacy = _legacy_saved_requirement()  # Pending

    issues_records = [
        _issue("AMB-1", "REQ-101", "High", "Open"),
        _issue("AMB-2", "REQ-102", "Low", "Resolved"),
    ]
    # Build minimal records carrying severity/status for filtering
    issue_records = [
        iss.model_copy(update={"id": 1, "project_id": 1, "improvement_approved": False,
                                "created_at": "2026-12-06 10:00 UTC", "updated_at": "2026-12-06 10:00 UTC",
                                "user_review_status": "Pending", "user_review_notes": ""})
        for iss in issues_records
    ]

    reqs = [rich, legacy]

    assert filter_requirements(reqs, issue_records, analysis_status="Approved") == [rich]
    assert filter_requirements(reqs, issue_records, analysis_status="Pending") == [legacy]
    assert len(filter_requirements(reqs, issue_records, analysis_status="All")) == 2

    assert filter_requirements(reqs, issue_records, severity="High") == [rich]
    assert filter_requirements(reqs, issue_records, severity="Low") == [legacy]

    assert filter_requirements(reqs, issue_records, review_status="Open") == [rich]
    assert filter_requirements(reqs, issue_records, review_status="Resolved") == [legacy]

    # No matching finding -> empty result
    assert filter_requirements(reqs, issue_records, severity="Medium") == []

    # Search combined with a filter
    assert filter_requirements(
        reqs, issue_records, search_term="sso", analysis_status="Pending"
    ) == [legacy]


def test_completeness_populated_and_missing_fields() -> None:
    rich = _rich_saved_requirement()
    info = compute_completeness(rich)
    assert info["total"] == 13
    assert info["populated_count"] == 8  # keywords, actors, entities, actions, outcomes, ACs, edge cases, rules
    assert set(info["missing"]) == {"Conditions", "Constraints", "Dependencies",
                                     "Missing Information", "Contradictions"}

    legacy = _legacy_saved_requirement()
    legacy_info = compute_completeness(legacy)
    assert legacy_info["populated_count"] == 0
    assert len(legacy_info["missing"]) == 13


def test_group_related_records_by_requirement() -> None:
    issue = _issue("AMB-1", "REQ-101", "High", "Open").model_copy(
        update={"id": 1, "improvement_approved": False,
                "created_at": "2026-12-06 10:00 UTC", "updated_at": "2026-12-06 10:00 UTC",
                "user_review_status": "Pending", "user_review_notes": ""}
    )
    crit = AcceptanceCriterionRecord(
        id=1,
        project_id=1,
        requirement_id="REQ-101",
        criterion_id="AC-101",
        title="Reset link delivered",
        description="delivered",
        expected_behavior="sent",
        expected_outcome="received",
        priority="High",
        scenario_type="Positive",
        status="Approved",
        created_at="2026-12-06 10:00 UTC",
        updated_at="2026-12-06 10:00 UTC",
    )
    grouped = group_related_records([issue], [crit])
    assert set(grouped.keys()) == {"req-101"}
    assert [i.issue_id for i in grouped["req-101"]["issues"]] == ["AMB-1"]
    assert [c.criterion_id for c in grouped["req-101"]["criteria"]] == ["AC-101"]

    assert group_related_records([], []) == {}


# ---------------------------------------------------------------------------
# Persistence: intelligence loaded, legacy safe, related records retrievable
# ---------------------------------------------------------------------------


@pytest.fixture()
def explorer_db(tmp_path: Path) -> tuple[Path, int]:
    db_path = tmp_path / "t5_explorer.db"
    connection.init_db(db_path)
    project = repository.create_project(
        ProjectCreate(name="Auth Portal", description="T5 explorer project"),
        db_path=db_path,
    )
    repository.save_requirements(
        [
            SavedRequirementCreate(
                project_id=project.id,
                requirement_id="REQ-101",
                title="Password Reset via Email",
                requirement_description="A registered user can request a password reset link by email.",
                requirement_category="Functional",
                analysis_status="Approved",
                keywords=[RequirementIntelligenceItem(value="password reset")],
                actors=[RequirementIntelligenceItem(value="Registered User")],
                entities=[RequirementIntelligenceItem(value="Email Address")],
            ),
            SavedRequirementCreate(
                project_id=project.id,
                requirement_id="REQ-102",
                title="Legacy SSO Requirement",
                requirement_description="The system supports single sign-on for internal tools.",
                requirement_category="Security",
                analysis_status="Pending",
            ),
        ],
        db_path=db_path,
    )
    repository.save_ambiguity_issues(
        [_issue("AMB-901", "REQ-101", "High", "Open")],
        db_path=db_path,
    )
    repository.save_acceptance_criteria(
        project.id,
        [_criterion("AC-901", "REQ-101")],
        db_path=db_path,
    )
    return db_path, project.id


def test_saved_intelligence_and_related_records_retrieval(explorer_db) -> None:
    db_path, project_id = explorer_db

    reqs = repository.list_requirements(project_id=project_id, db_path=db_path)
    assert len(reqs) == 2
    rich = next(r for r in reqs if r.requirement_id == "REQ-101")
    legacy = next(r for r in reqs if r.requirement_id == "REQ-102")

    assert [a.value for a in rich.actors] == ["Registered User"]
    assert [e.value for e in rich.entities] == ["Email Address"]
    assert legacy.actors == [] and legacy.entities == []  # legacy record safe
    assert legacy.original_text == legacy.requirement_description

    issues = repository.list_ambiguity_issues(project_id=project_id, db_path=db_path)
    criteria = repository.list_acceptance_criteria(project_id=project_id, db_path=db_path)
    grouped = group_related_records(issues, criteria)
    assert [i.issue_id for i in grouped["req-101"]["issues"]] == ["AMB-901"]
    assert [c.criterion_id for c in grouped["req-101"]["criteria"]] == ["AC-901"]

    # End-to-end helper run over DB data
    filtered = filter_requirements(reqs, issues, search_term="registered", search_mode="Actor")
    assert [r.requirement_id for r in filtered] == ["REQ-101"]
    filtered_sev = filter_requirements(reqs, issues, severity="High")
    assert [r.requirement_id for r in filtered_sev] == ["REQ-101"]


# ---------------------------------------------------------------------------
# UI: navigation, rendering, search, and related-record links
# ---------------------------------------------------------------------------


def test_explorer_page_navigation_search_and_related_links(
    monkeypatch, explorer_db
) -> None:
    db_path, project_id = explorer_db
    _patch_db_path(monkeypatch, db_path)

    at = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"))
    at.run(timeout=20)
    assert not at.exception

    nav_btn = next(b for b in at.sidebar.button if b.key == "nav_Requirement Explorer")
    nav_btn.click().run(timeout=20)
    assert not at.exception
    assert at.session_state["active_page"] == "Requirement Explorer"

    # A sample project has no requirements -> empty state, no crash
    at.session_state["active_project_id"] = project_id
    at.run(timeout=20)
    assert not at.exception

    # Both requirements render as expanders with their IDs
    exp_labels = [e.label for e in at.expander]
    assert any("REQ-101" in lbl for lbl in exp_labels)
    assert any("REQ-102" in lbl for lbl in exp_labels)

    # Search narrows results
    search_input = next(t for t in at.text_input if t.key == "exp_search_term")
    search_input.input("sso").run(timeout=20)
    assert not at.exception
    exp_labels = [e.label for e in at.expander]
    assert any("REQ-102" in lbl for lbl in exp_labels)
    assert not any("REQ-101" in lbl for lbl in exp_labels)

    # Search with no hits renders the empty-state card
    search_input.input("nonexistent-token").run(timeout=20)
    assert not at.exception
    assert any(
        "No requirements match the current search and filters" in (md.value or "")
        for md in at.markdown
    )

    # Clear search, open related-record navigation to Test Cases
    search_input.input("").run(timeout=20)
    assert not at.exception
    tc_btn = next(
        (b for b in at.button if b.key.startswith("exp_nav_tc_")), None
    )
    assert tc_btn is not None
    tc_btn.click().run(timeout=20)
    assert not at.exception
    assert at.session_state["active_page"] == "Test Cases"
    assert at.session_state["active_project_id"] == project_id


def test_explorer_page_renders_without_projects(monkeypatch, tmp_path: Path) -> None:
    db_path = tmp_path / "t5_empty.db"
    _patch_db_path(monkeypatch, db_path)

    at = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"))
    at.run(timeout=20)
    assert not at.exception

    nav_btn = next(b for b in at.sidebar.button if b.key == "nav_Requirement Explorer")
    nav_btn.click().run(timeout=20)
    assert not at.exception
    # Sample projects exist after seeding, but page renders without exception
    assert at.session_state["active_page"] == "Requirement Explorer"
