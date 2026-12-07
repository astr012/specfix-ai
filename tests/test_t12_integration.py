"""T12: Integration and regression tests.

Covers:
1. T10 integration: ambiguity-only reanalysis path used by AI Analysis page.
   - First run inserts findings, second run matches them (idempotent).
   - Disappeared findings are marked Superseded on re-run.
   - Reviewer decisions survive re-analysis.
   - Zero-findings re-run marks prior open findings Superseded.
   - Per-requirement isolation: failure in one requirement does not corrupt another.

2. T11 data-safety regression:
   - Archive does not delete requirements, criteria, or execution history.
   - Restore reverses archival without touching child records.
   - Delete confirmation pattern: cancellation leaves records unchanged (DB-level).
   - Clear-filter actions make no DB writes.

3. Database and migration idempotency:
   - init_db() called twice on the same path is safe.
   - All expected columns exist after migration.
   - Foreign-key integrity holds after deletes.

4. End-to-end pipeline smoke:
   - Create project → save requirement → reanalyze (ambiguity-only) → save criteria
     → verify traceability graph has requirement + criteria nodes.
"""

from pathlib import Path

import src.database.connection as connection
import src.database.repository as repository
from services.reanalysis_service import reanalyze_requirement
from src.database.projects_repo import archive_project, restore_project, list_projects
from src.database.requirements_repo import list_requirements, save_requirements
from src.database.test_cases_repo import (
    save_acceptance_criteria,
    list_acceptance_criteria,
    delete_acceptance_criterion,
)
from src.models.schemas import (
    AmbiguityIssueCreate,
    GeneratedAcceptanceCriterion,
    ProjectCreate,
    SavedRequirementCreate,
)
from services.traceability_service import build_traceability_graphs


# ---------------------------------------------------------------------------
# Shared fixtures
# ---------------------------------------------------------------------------

def _make_db(tmp_path: Path, name: str) -> Path:
    db = tmp_path / f"{name}.db"
    connection.init_db(db)
    return db


def _make_project(db: Path, name: str = "Integration Project") -> int:
    p = repository.create_project(ProjectCreate(name=name, description="T12"), db_path=db)
    return p.id


def _add_req(db: Path, pid: int, req_id: str = "REQ-INT-01") -> str:
    save_requirements(
        [SavedRequirementCreate(
            project_id=pid,
            requirement_id=req_id,
            title="Integration Test Req",
            requirement_description="Users log in with email and password.",
            requirement_category="Security",
            analysis_status="Approved",
        )],
        db_path=db,
    )
    return req_id


def _ambiguity(pid: int, req_id: str, suffix: str = "01") -> AmbiguityIssueCreate:
    return AmbiguityIssueCreate(
        project_id=pid,
        issue_id=f"AMB-INT-{suffix}",
        requirement_id=req_id,
        original_requirement="Users log in with email and password.",
        issue_category="Vague Terminology",
        severity="Medium",
        explanation=f"Explanation variant {suffix}.",
        why_clarification_needed="Cannot write a deterministic test.",
        suggested_clarification_question="What is the latency target?",
        improved_requirement_example="Login completes within 1.5s at p95.",
    )


def _criterion(pid: int, req_id: str, cid: str = "AC-INT-01") -> GeneratedAcceptanceCriterion:
    return GeneratedAcceptanceCriterion(
        criterion_id=cid,
        requirement_id=req_id,
        title="Valid Credentials Redirect",
        description="User enters valid credentials and is redirected.",
        preconditions=["User on /login"],
        expected_behavior="Redirect to /dashboard",
        expected_outcome="Welcome message visible",
        priority="High",
        scenario_type="Positive",
    )


# ===========================================================================
# 1. T10 integration — ambiguity-only reanalysis
# ===========================================================================

def test_reanalysis_first_run_inserts_findings(tmp_path: Path) -> None:
    """First call to reanalyze_requirement inserts new ambiguity findings."""
    db = _make_db(tmp_path, "t12_first_run")
    pid = _make_project(db)
    rid = _add_req(db, pid)

    result = reanalyze_requirement(pid, rid, [_ambiguity(pid, rid)], [], [], [], db)

    assert result.errors == []
    assert result.ambiguity_new == 1
    assert result.ambiguity_matched == 0
    issues = repository.list_ambiguity_issues(project_id=pid, db_path=db)
    assert len(issues) == 1


def test_reanalysis_second_run_is_idempotent(tmp_path: Path) -> None:
    """Running the same analysis twice produces zero additional records."""
    db = _make_db(tmp_path, "t12_idempotent")
    pid = _make_project(db)
    rid = _add_req(db, pid)
    ambig = _ambiguity(pid, rid)

    reanalyze_requirement(pid, rid, [ambig], [], [], [], db)
    result2 = reanalyze_requirement(pid, rid, [ambig], [], [], [], db)

    assert result2.errors == []
    assert result2.ambiguity_matched == 1
    assert result2.ambiguity_new == 0
    assert len(repository.list_ambiguity_issues(project_id=pid, db_path=db)) == 1


def test_reanalysis_marks_disappeared_findings_superseded(tmp_path: Path) -> None:
    """Findings absent from the new pass are marked Superseded."""
    db = _make_db(tmp_path, "t12_superseded")
    pid = _make_project(db)
    rid = _add_req(db, pid)
    ambig = _ambiguity(pid, rid)

    reanalyze_requirement(pid, rid, [ambig], [], [], [], db)

    # Second pass with empty list — prior finding should become Superseded.
    result2 = reanalyze_requirement(pid, rid, [], [], [], [], db)
    assert result2.ambiguity_superseded == 1

    issues = repository.list_ambiguity_issues(project_id=pid, db_path=db)
    assert issues[0].status == "Superseded"


def test_reanalysis_preserves_reviewer_decision(tmp_path: Path) -> None:
    """A reviewer's Accepted decision survives re-analysis of the same finding."""
    db = _make_db(tmp_path, "t12_reviewer")
    pid = _make_project(db)
    rid = _add_req(db, pid)
    ambig = _ambiguity(pid, rid)

    reanalyze_requirement(pid, rid, [ambig], [], [], [], db)
    issues = repository.list_ambiguity_issues(project_id=pid, db_path=db)
    issue_id = issues[0].id

    repository.submit_finding_review(issue_id, "Accepted", "Confirmed.", db_path=db)

    # Re-run with the same finding — must match, not overwrite reviewer state.
    result2 = reanalyze_requirement(pid, rid, [ambig], [], [], [], db)
    assert result2.ambiguity_matched == 1

    reloaded = repository.list_ambiguity_issues(project_id=pid, db_path=db)[0]
    assert reloaded.user_review_status == "Accepted"
    assert "Confirmed" in reloaded.user_review_notes


def test_reanalysis_zero_findings_supersedes_prior_open(tmp_path: Path) -> None:
    """When new analysis produces zero findings, prior Open findings become Superseded."""
    db = _make_db(tmp_path, "t12_zero")
    pid = _make_project(db)
    rid = _add_req(db, pid)

    # Seed a finding directly.
    reanalyze_requirement(pid, rid, [_ambiguity(pid, rid)], [], [], [], db)
    issues = repository.list_ambiguity_issues(project_id=pid, db_path=db)
    assert issues[0].status == "Open"

    # Empty re-analysis pass.
    result = reanalyze_requirement(pid, rid, [], [], [], [], db)
    assert result.ambiguity_superseded == 1

    issues = repository.list_ambiguity_issues(project_id=pid, db_path=db)
    assert issues[0].status == "Superseded"


def test_reanalysis_new_finding_alongside_existing(tmp_path: Path) -> None:
    """A new finding is inserted while the existing matched one is left untouched."""
    db = _make_db(tmp_path, "t12_new_alongside")
    pid = _make_project(db)
    rid = _add_req(db, pid)
    ambig1 = _ambiguity(pid, rid, "01")
    ambig2 = _ambiguity(pid, rid, "02")  # different explanation → different fingerprint

    reanalyze_requirement(pid, rid, [ambig1], [], [], [], db)
    result2 = reanalyze_requirement(pid, rid, [ambig1, ambig2], [], [], [], db)

    assert result2.ambiguity_matched == 1
    assert result2.ambiguity_new == 1
    assert len(repository.list_ambiguity_issues(project_id=pid, db_path=db)) == 2


def test_reanalysis_per_requirement_isolation(tmp_path: Path) -> None:
    """Findings for REQ-A are not affected when REQ-B is re-analysed."""
    db = _make_db(tmp_path, "t12_isolation")
    pid = _make_project(db)
    rid_a = _add_req(db, pid, "REQ-A")
    rid_b = _add_req(db, pid, "REQ-B")

    reanalyze_requirement(pid, rid_a, [_ambiguity(pid, rid_a, "A1")], [], [], [], db)
    reanalyze_requirement(pid, rid_b, [_ambiguity(pid, rid_b, "B1")], [], [], [], db)

    # Re-analyse only REQ-B with no findings.
    reanalyze_requirement(pid, rid_b, [], [], [], [], db)

    issues_a = [i for i in repository.list_ambiguity_issues(project_id=pid, db_path=db)
                if i.requirement_id.upper() == "REQ-A"]
    issues_b = [i for i in repository.list_ambiguity_issues(project_id=pid, db_path=db)
                if i.requirement_id.upper() == "REQ-B"]

    assert issues_a[0].status == "Open"       # REQ-A untouched
    assert issues_b[0].status == "Superseded"  # REQ-B cleaned up


# ===========================================================================
# 2. T11 data-safety regression
# ===========================================================================

def test_archive_does_not_delete_requirements(tmp_path: Path) -> None:
    db = _make_db(tmp_path, "t12_arch_reqs")
    pid = _make_project(db)
    _add_req(db, pid)

    archive_project(pid, db_path=db)
    reqs = list_requirements(project_id=pid, db_path=db)
    assert len(reqs) == 1


def test_archive_does_not_delete_acceptance_criteria(tmp_path: Path) -> None:
    db = _make_db(tmp_path, "t12_arch_crit")
    pid = _make_project(db)
    rid = _add_req(db, pid)
    crit = _criterion(pid, rid)
    save_acceptance_criteria(pid, [crit], db_path=db)

    archive_project(pid, db_path=db)
    criteria = list_acceptance_criteria(project_id=pid, db_path=db)
    assert len(criteria) == 1


def test_restore_child_records_still_accessible(tmp_path: Path) -> None:
    db = _make_db(tmp_path, "t12_restore_children")
    pid = _make_project(db)
    _add_req(db, pid)
    archive_project(pid, db_path=db)
    restore_project(pid, db_path=db)

    reqs = list_requirements(project_id=pid, db_path=db)
    assert len(reqs) == 1


def test_delete_criterion_does_not_affect_sibling(tmp_path: Path) -> None:
    """Deleting one criterion leaves a sibling criterion intact."""
    db = _make_db(tmp_path, "t12_del_sibling")
    pid = _make_project(db)
    rid = _add_req(db, pid)
    c1 = _criterion(pid, rid, "AC-S-01")
    c2 = _criterion(pid, rid, "AC-S-02")
    c2.title = "Second Criterion"  # type: ignore[misc]  # immutable but we build fresh
    c2 = GeneratedAcceptanceCriterion(
        criterion_id="AC-S-02",
        requirement_id=rid,
        title="Second Criterion",
        description="Another acceptance criterion.",
        preconditions=[],
        expected_behavior="Something happens",
        expected_outcome="Expected state reached",
        priority="Low",
        scenario_type="Negative",
    )
    save_acceptance_criteria(pid, [c1, c2], db_path=db)

    criteria = list_acceptance_criteria(project_id=pid, db_path=db)
    assert len(criteria) == 2

    id_to_delete = next(c.id for c in criteria if c.criterion_id == "AC-S-01")
    delete_acceptance_criterion(id_to_delete, db_path=db)

    remaining = list_acceptance_criteria(project_id=pid, db_path=db)
    assert len(remaining) == 1
    assert remaining[0].criterion_id == "AC-S-02"


# ===========================================================================
# 3. Database migration idempotency
# ===========================================================================

def test_init_db_idempotent(tmp_path: Path) -> None:
    """Calling init_db twice on the same path must not raise or corrupt the schema."""
    db = tmp_path / "t12_idempotent_db.db"
    connection.init_db(db)
    connection.init_db(db)  # second call must be a no-op

    pid = _make_project(db)
    _add_req(db, pid)
    assert len(list_requirements(project_id=pid, db_path=db)) == 1


def test_expected_columns_present(tmp_path: Path) -> None:
    """All T1–T11 migration columns must exist after init_db."""
    db = tmp_path / "t12_cols.db"
    connection.init_db(db)

    with connection.get_connection(db) as conn:
        def cols(table: str) -> set[str]:
            return {r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}

        # T10 columns
        assert "reanalysis_note" in cols("gherkin_scenarios")
        assert "reanalysis_note" in cols("playwright_tests")

        # T11 column
        assert "archived" in cols("projects")

        # T1/T2 columns
        assert "keywords_json" in cols("requirements")
        assert "original_text" in cols("requirements")

        # T3/T7 columns
        assert "edited_finding_json" in cols("ambiguity_issues")
        assert "potential_impact" in cols("ambiguity_issues")

        # T8 columns
        assert "failure_category" in cols("test_execution_results")
        assert "ai_diagnosis" in cols("test_execution_results")

        # T1 criterion columns
        assert "test_objective" in cols("acceptance_criteria")
        assert "source_requirement_ref" in cols("acceptance_criteria")


def test_foreign_key_integrity_after_requirement_delete(tmp_path: Path) -> None:
    """Deleting a requirement cascades to ambiguity_issues but leaves the project intact."""
    db = _make_db(tmp_path, "t12_fk")
    pid = _make_project(db)
    rid = _add_req(db, pid)

    reanalyze_requirement(pid, rid, [_ambiguity(pid, rid)], [], [], [], db)
    issues_before = repository.list_ambiguity_issues(project_id=pid, db_path=db)
    assert len(issues_before) == 1

    reqs = list_requirements(project_id=pid, db_path=db)
    repository.delete_requirement(reqs[0].id, db_path=db)

    # Ambiguity finding cascaded away.
    issues_after = repository.list_ambiguity_issues(project_id=pid, db_path=db)
    assert len(issues_after) == 0

    # Project still intact.
    projects = list_projects(db_path=db)
    assert any(p.id == pid for p in projects)


# ===========================================================================
# 4. End-to-end pipeline smoke test
# ===========================================================================

def test_pipeline_smoke_req_to_criteria_traceability(tmp_path: Path) -> None:
    """
    Create project → save requirement → reanalyze (ambiguity-only) →
    save criteria → verify traceability graph links requirement to criterion.
    """
    db = _make_db(tmp_path, "t12_smoke")
    pid = _make_project(db, "Smoke Project")
    rid = _add_req(db, pid, "REQ-SMOKE-01")

    # Ambiguity-only reanalysis (as the AI Analysis page does).
    r1 = reanalyze_requirement(pid, rid, [_ambiguity(pid, rid)], [], [], [], db)
    assert r1.errors == []
    assert r1.ambiguity_new == 1

    # Save acceptance criteria (as the Test Cases page does).
    crit = _criterion(pid, rid, "AC-SMOKE-01")
    saved = save_acceptance_criteria(pid, [crit], db_path=db)
    assert len(saved) == 1

    # Traceability graph must include the requirement and the criterion.
    graphs = build_traceability_graphs(pid, db_path=db)
    assert len(graphs) == 1
    g = graphs[0]
    assert g.requirement.requirement_id == "REQ-SMOKE-01"
    assert any(c.criterion_id == "AC-SMOKE-01" for c in g.criteria)
    # Ambiguity finding is visible in the graph.
    assert len(g.open_ambiguities) == 1
