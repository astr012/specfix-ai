"""T10: Duplicate-safe re-analysis — idempotency, change handling, reviewer preservation, and rollback.

Covers:
- Identical re-analysis is idempotent: running the same analysis twice produces zero duplicates.
- Changed findings: new items insert, missing items are marked Superseded/stale, matched items skip.
- Reviewer decisions and edited_finding_json preserved on ambiguities.
- Audit trail preserved.
- Traceability links retained after re-analysis.
- Partial failure rollback: an exception in one requirement's pass does not corrupt the database.
"""

from pathlib import Path

import src.database.connection as connection
import src.database.repository as repository
from services.reanalysis_service import reanalyze_requirement
from src.models.schemas import (
    AmbiguityIssueCreate,
    GeneratedAcceptanceCriterion,
    GeneratedGherkinScenario,
    GeneratedPlaywrightTest,
    ProjectCreate,
    SavedRequirementCreate,
)


def _build_project(db_path: Path) -> tuple[int, str]:
    """Return (project_id, requirement_id)."""
    project = repository.create_project(
        ProjectCreate(name="T10 Re-analysis", description="T10"), db_path=db_path
    )
    repository.save_requirements(
        [
            SavedRequirementCreate(
                project_id=project.id,
                requirement_id="REQ-T10-01",
                title="User Login",
                requirement_description="Users log in with email and password.",
                requirement_category="Security",
                analysis_status="Approved",
            )
        ],
        db_path=db_path,
    )
    return project.id, "REQ-T10-01"


def _ambiguity(project_id: int, severity: str = "Medium") -> AmbiguityIssueCreate:
    return AmbiguityIssueCreate(
        project_id=project_id,
        issue_id="AMB-T10-01",
        requirement_id="REQ-T10-01",
        original_requirement="Users log in with email and password.",
        issue_category="Vague Terminology",
        severity=severity,
        explanation="'log in' lacks a defined latency threshold.",
        why_clarification_needed="Cannot write a deterministic latency test.",
        suggested_clarification_question="What is the p95 login latency target?",
        improved_requirement_example="Login completes within 1.5s at p95.",
    )


def _criterion(cid: str = "AC-T10-01") -> GeneratedAcceptanceCriterion:
    return GeneratedAcceptanceCriterion(
        criterion_id=cid,
        requirement_id="REQ-T10-01",
        title="Valid Credentials Redirect to Dashboard",
        description="User enters valid credentials and is redirected.",
        preconditions=["User on /login"],
        expected_behavior="Redirect to /dashboard",
        expected_outcome="Welcome message visible",
        priority="High",
        scenario_type="Positive",
    )


def _scenario(sid: str = "SCN-T10-01", cid: str = "AC-T10-01") -> GeneratedGherkinScenario:
    return GeneratedGherkinScenario(
        scenario_id=sid,
        requirement_id="REQ-T10-01",
        criterion_id=cid,
        feature_title="Authentication",
        scenario_title="Valid Login",
        scenario_type="Scenario",
        test_category="Positive",
        gherkin_text="Scenario: Valid Login\n  Given user on /login\n  When valid credentials\n  Then dashboard",
    )


def _test(tid: str = "E2E-T10-01", sid: str = "SCN-T10-01") -> GeneratedPlaywrightTest:
    return GeneratedPlaywrightTest(
        test_id=tid,
        requirement_id="REQ-T10-01",
        criterion_id="AC-T10-01",
        scenario_id=sid,
        test_description="Browser test for valid login",
        assertions=["Welcome message visible"],
        script_code=(
            "from playwright.sync_api import Page, expect\n\n"
            "def test_valid_login(page: Page, base_url: str) -> None:\n"
            "    page.goto(f'{base_url}/login')\n"
            "    expect(page.locator('#welcome')).to_be_visible()\n"
        ),
    )


# ---------------------------------------------------------------------------
# 1. Identical re-analysis is idempotent
# ---------------------------------------------------------------------------

def test_identical_reanalysis_is_idempotent(tmp_path: Path) -> None:
    db_path = tmp_path / "t10_idempotent.db"
    connection.init_db(db_path)
    pid, rid = _build_project(db_path)

    ambig = _ambiguity(pid)
    crit = _criterion()
    scn = _scenario()
    tst = _test()

    result1 = reanalyze_requirement(pid, rid, [ambig], [crit], [scn], [tst], db_path)
    assert result1.errors == []
    assert result1.ambiguity_new == 1
    assert result1.criteria_new == 1
    assert result1.scenario_new == 1
    assert result1.test_new == 1

    result2 = reanalyze_requirement(pid, rid, [ambig], [crit], [scn], [tst], db_path)
    assert result2.errors == []
    assert result2.ambiguity_matched == 1
    assert result2.ambiguity_new == 0
    assert result2.criteria_matched == 1
    assert result2.criteria_new == 0
    assert result2.scenario_matched == 1
    assert result2.scenario_new == 0
    assert result2.test_matched == 1
    assert result2.test_new == 0

    # Database counts confirm no duplicates.
    issues = repository.list_ambiguity_issues(project_id=pid, db_path=db_path)
    criteria = repository.list_acceptance_criteria(project_id=pid, db_path=db_path)
    scenarios = repository.list_gherkin_scenarios(project_id=pid, db_path=db_path)
    tests = repository.list_playwright_tests(project_id=pid, db_path=db_path)
    assert len(issues) == 1
    assert len(criteria) == 1
    assert len(scenarios) == 1
    assert len(tests) == 1


# ---------------------------------------------------------------------------
# 2. Changed findings: new, matched, superseded/stale
# ---------------------------------------------------------------------------

def test_new_findings_insert_matched_skip(tmp_path: Path) -> None:
    db_path = tmp_path / "t10_new.db"
    connection.init_db(db_path)
    pid, rid = _build_project(db_path)

    ambig = _ambiguity(pid)
    result1 = reanalyze_requirement(pid, rid, [ambig], [], [], [], db_path)
    assert result1.ambiguity_new == 1

    # Second analysis adds a new ambiguity with a different explanation (new fingerprint).
    ambig2 = _ambiguity(pid, severity="High")
    ambig2.issue_id = "AMB-T10-02"
    ambig2.explanation = "Session timeout is undefined."
    result2 = reanalyze_requirement(pid, rid, [ambig, ambig2], [], [], [], db_path)
    assert result2.ambiguity_matched == 1  # first ambiguity
    assert result2.ambiguity_new == 1  # second ambiguity

    issues = repository.list_ambiguity_issues(project_id=pid, db_path=db_path)
    assert len(issues) == 2


def test_missing_findings_marked_superseded_or_stale(tmp_path: Path) -> None:
    db_path = tmp_path / "t10_missing.db"
    connection.init_db(db_path)
    pid, rid = _build_project(db_path)

    ambig = _ambiguity(pid)
    crit = _criterion()
    scn = _scenario()
    tst = _test()

    result1 = reanalyze_requirement(pid, rid, [ambig], [crit], [scn], [tst], db_path)
    assert result1.ambiguity_new == 1

    # Re-analysis omits the ambiguity, criterion, scenario, and test.
    result2 = reanalyze_requirement(pid, rid, [], [], [], [], db_path)
    assert result2.ambiguity_superseded == 1
    assert result2.criteria_stale_noted == 1
    assert result2.scenario_stale_noted == 1
    assert result2.test_stale_noted == 1

    # Ambiguity status flipped to Superseded.
    issues = repository.list_ambiguity_issues(project_id=pid, db_path=db_path)
    assert issues[0].status == "Superseded"

    # Criterion / scenario / test have reanalysis_note (or clarification_reason for criteria).
    criteria = repository.list_acceptance_criteria(project_id=pid, db_path=db_path)
    scenarios = repository.list_gherkin_scenarios(project_id=pid, db_path=db_path)
    tests = repository.list_playwright_tests(project_id=pid, db_path=db_path)
    assert "re-analysis" in criteria[0].clarification_reason.lower()
    assert "re-analysis" in scenarios[0].reanalysis_note.lower()
    assert "re-analysis" in tests[0].reanalysis_note.lower()


# ---------------------------------------------------------------------------
# 3. Reviewer decisions and edits preserved
# ---------------------------------------------------------------------------

def test_reviewer_decisions_preserved(tmp_path: Path) -> None:
    db_path = tmp_path / "t10_reviewer.db"
    connection.init_db(db_path)
    pid, rid = _build_project(db_path)

    ambig = _ambiguity(pid)
    result1 = reanalyze_requirement(pid, rid, [ambig], [], [], [], db_path)
    assert result1.ambiguity_new == 1

    issues = repository.list_ambiguity_issues(project_id=pid, db_path=db_path)
    issue_id = issues[0].id

    # Reviewer accepts the finding with a note.
    repository.submit_finding_review(
        issue_id, "Accepted", "Confirmed with product owner.", db_path=db_path
    )
    # Reviewer edits the explanation.
    repository.edit_ambiguity_finding(
        issue_id,
        {"explanation": "Edited: 'log in' needs p95 latency < 1.5s."},
        review_notes="Reworded for clarity.",
        db_path=db_path,
    )

    # Re-run analysis with the same finding (matched).
    result2 = reanalyze_requirement(pid, rid, [ambig], [], [], [], db_path)
    assert result2.ambiguity_matched == 1
    assert result2.ambiguity_new == 0

    # Reviewer decision and edit survived.
    issues_after = repository.list_ambiguity_issues(project_id=pid, db_path=db_path)
    assert len(issues_after) == 1
    reloaded = issues_after[0]
    # edit_ambiguity_finding sets user_review_status = 'Edited'; the original
    # 'Accepted' decision is preserved in the audit trail, not overwritten.
    assert reloaded.user_review_status == "Edited"
    # Notes were overwritten by the edit call with "Reworded for clarity."
    assert "reworded" in reloaded.user_review_notes.lower()
    assert reloaded.edited_finding["explanation"] == "Edited: 'log in' needs p95 latency < 1.5s."
    # Original AI-generated explanation unchanged.
    assert reloaded.explanation == "'log in' lacks a defined latency threshold."
    # Audit trail still records the original Accepted decision.
    events = repository.list_audit_events(project_id=pid, db_path=db_path)
    accept_events = [e for e in events if e.new_status == "Accepted"]
    assert len(accept_events) >= 1


# ---------------------------------------------------------------------------
# 4. Audit trail preserved
# ---------------------------------------------------------------------------

def test_audit_trail_preserved(tmp_path: Path) -> None:
    db_path = tmp_path / "t10_audit.db"
    connection.init_db(db_path)
    pid, rid = _build_project(db_path)

    ambig = _ambiguity(pid)
    result1 = reanalyze_requirement(pid, rid, [ambig], [], [], [], db_path)
    assert result1.ambiguity_new == 1

    issues = repository.list_ambiguity_issues(project_id=pid, db_path=db_path)
    repository.submit_finding_review(
        issues[0].id, "Accepted", "Reviewed.", db_path=db_path
    )

    # Re-run with the same finding.
    result2 = reanalyze_requirement(pid, rid, [ambig], [], [], [], db_path)
    assert result2.ambiguity_matched == 1

    # Audit events retained.
    events = repository.list_audit_events(project_id=pid, db_path=db_path)
    review_events = [e for e in events if e.action == "Finding Review Decision"]
    assert len(review_events) >= 1
    assert review_events[0].new_status == "Accepted"


# ---------------------------------------------------------------------------
# 5. Traceability links retained
# ---------------------------------------------------------------------------

def test_traceability_links_retained(tmp_path: Path) -> None:
    db_path = tmp_path / "t10_trace.db"
    connection.init_db(db_path)
    pid, rid = _build_project(db_path)

    crit = _criterion()
    scn = _scenario()
    tst = _test()

    result1 = reanalyze_requirement(pid, rid, [], [crit], [scn], [tst], db_path)
    assert result1.criteria_new == 1
    assert result1.scenario_new == 1
    assert result1.test_new == 1

    # Re-run identical analysis.
    result2 = reanalyze_requirement(pid, rid, [], [crit], [scn], [tst], db_path)
    assert result2.criteria_matched == 1
    assert result2.scenario_matched == 1
    assert result2.test_matched == 1

    # Links preserved.
    criteria = repository.list_acceptance_criteria(project_id=pid, db_path=db_path)
    scenarios = repository.list_gherkin_scenarios(project_id=pid, db_path=db_path)
    tests = repository.list_playwright_tests(project_id=pid, db_path=db_path)
    assert criteria[0].requirement_id == "REQ-T10-01"
    assert scenarios[0].criterion_id == "AC-T10-01"
    assert scenarios[0].requirement_id == "REQ-T10-01"
    assert tests[0].scenario_id == "SCN-T10-01"
    assert tests[0].requirement_id == "REQ-T10-01"


# ---------------------------------------------------------------------------
# 6. Partial failure rollback
# ---------------------------------------------------------------------------

def test_partial_failure_does_not_corrupt_database(tmp_path: Path) -> None:
    """An exception during re-analysis rolls back that requirement's transaction."""
    db_path = tmp_path / "t10_rollback.db"
    connection.init_db(db_path)
    pid, rid = _build_project(db_path)

    # Seed an initial finding.
    ambig = _ambiguity(pid)
    result1 = reanalyze_requirement(pid, rid, [ambig], [], [], [], db_path)
    assert result1.ambiguity_new == 1

    # Simulate a corrupted item (project_id = 9999 → FK violation on INSERT).
    # Give it a distinct explanation so its fingerprint doesn't match the existing row.
    bad_ambig = _ambiguity(9999, severity="High")
    bad_ambig.issue_id = "AMB-BAD"
    bad_ambig.explanation = "Session timeout is completely undefined and untestable."
    result_bad = reanalyze_requirement(pid, rid, [bad_ambig], [], [], [], db_path)
    assert len(result_bad.errors) > 0

    # Original finding still present, bad one not inserted.
    issues = repository.list_ambiguity_issues(project_id=pid, db_path=db_path)
    assert len(issues) == 1
    assert issues[0].issue_id == "AMB-T10-01"
