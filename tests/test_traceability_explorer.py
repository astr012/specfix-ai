"""T9: Visual Traceability Explorer — graph mapping, coverage, gaps, and legacy handling.

Covers:
- Relationship mapping across the persisted five-stage chain.
- Missing links at each stage (criteria / gherkin / playwright / execution).
- Execution status handling incl. Failed, Error, Timeout, Skipped, and latest-run logic.
- Coverage calculations: spec readiness kept separate from test coverage;
  unresolved ambiguities counted independently.
- Unlinked (orphan) records surfaced, never silently attached.
- Legacy/partial data: requirements with no children build graphs safely.
- Gap filters and the explorer UI rendering.
"""

from pathlib import Path
import sqlite3

from streamlit.testing.v1 import AppTest

from services.traceability_service import (
    build_traceability_graphs,
    compute_stage_coverage,
    executions_for_test,
    filter_graphs,
    linked_scenario_for_test,
    scenario_links_to_criterion,
)
import src.config as config
import src.database.connection as connection
import src.database.repository as repository
import src.database.seed as seed
from src.models.schemas import (
    AmbiguityIssueCreate,
    GeneratedAcceptanceCriterion,
    GeneratedGherkinScenario,
    GeneratedPlaywrightTest,
    ProjectCreate,
    SavedRequirementCreate,
)
import src.pages.dashboard as dashboard_page
import src.pages.reports as reports_page
import src.pages.requirements as requirements_page
import src.pages.settings as settings_page
import src.pages.test_cases as test_cases_page
import src.pages.traceability_explorer as traceability_page
import src.pages.ai_analysis as ai_analysis_page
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
        traceability_page,
        components,
    ):
        if hasattr(module, "DEFAULT_DB_PATH"):
            monkeypatch.setattr(module, "DEFAULT_DB_PATH", db_path)


def _requirement(project_id: int, rid: str, status: str = "Approved") -> SavedRequirementCreate:
    return SavedRequirementCreate(
        project_id=project_id,
        requirement_id=rid,
        title=f"Requirement {rid}",
        requirement_description=f"Behaviour described by {rid} with measurable outcome.",
        requirement_category="Functional",
        analysis_status=status,
    )


def _criterion(rid: str, cid: str) -> GeneratedAcceptanceCriterion:
    return GeneratedAcceptanceCriterion(
        criterion_id=cid,
        requirement_id=rid,
        title=f"Criterion {cid}",
        description=f"Verifiable behaviour for {cid}.",
        preconditions=["User on /login"],
        expected_behavior="The system performs the documented behaviour.",
        expected_outcome="The documented outcome is observed.",
        priority="High",
        scenario_type="Positive",
    )


def _scenario(rid: str, cid: str, sid: str) -> GeneratedGherkinScenario:
    return GeneratedGherkinScenario(
        scenario_id=sid,
        requirement_id=rid,
        criterion_id=cid,
        feature_title=f"Feature {rid}",
        scenario_title=f"Scenario {sid}",
        scenario_type="Scenario",
        test_category="Positive",
        gherkin_text=(
            f"Scenario: {sid}\n  Given the user is ready\n"
            "  When the documented action runs\n"
            "  Then the documented outcome holds"
        ),
    )


def _test(tid: str, rid: str, cid: str, sid: str) -> GeneratedPlaywrightTest:
    return GeneratedPlaywrightTest(
        test_id=tid,
        requirement_id=rid,
        criterion_id=cid,
        scenario_id=sid,
        test_description=f"Browser test {tid}",
        assertions=["The documented outcome is visible."],
        script_code=(
            "from playwright.sync_api import Page, expect\n\n"
            f"def test_{tid.lower().replace('-', '_')}(page: Page, base_url: str) -> None:\n"
            "    page.goto(f'{base_url}/login')\n"
            "    expect(page.locator('#login-button')).to_be_visible()\n"
        ),
    )


def _build_project(db_path: Path) -> int:
    """Seed a project with four requirements covering full, partial, pending, and ambiguous chains."""
    project = repository.create_project(
        ProjectCreate(name="T9 Trace Project", description="T9"),
        db_path=db_path,
    )
    pid = project.id

    repository.save_requirements(
        [
            _requirement(pid, "REQ-T9-1"),
            _requirement(pid, "REQ-T9-2"),
            _requirement(pid, "REQ-T9-3", status="Pending"),
            _requirement(pid, "REQ-T9-4"),
        ],
        db_path=db_path,
    )

    criteria = repository.save_acceptance_criteria(
        pid,
        [
            _criterion("REQ-T9-1", "AC-T9-1"),
            _criterion("REQ-T9-2", "AC-T9-2"),
            _criterion("REQ-T9-4", "AC-T9-4"),
        ],
        db_path=db_path,
    )
    for crit in criteria:
        repository.update_acceptance_criterion(
            crit.id,
            crit.title,
            crit.description,
            crit.expected_behavior,
            crit.expected_outcome,
            crit.priority,
            "Approved",
            db_path=db_path,
        )

    scenarios = repository.save_gherkin_scenarios(
        pid,
        [
            _scenario("REQ-T9-1", "AC-T9-1", "SCN-T9-1"),
            _scenario("REQ-T9-2", "AC-T9-2", "SCN-T9-2"),
        ],
        db_path=db_path,
    )
    for scn in scenarios:
        repository.update_gherkin_scenario(
            scn.id, scn.scenario_title, scn.gherkin_text, "Approved", db_path=db_path
        )

    tests = repository.save_playwright_tests(
        pid,
        [
            _test("E2E-T9-1", "REQ-T9-1", "AC-T9-1", "SCN-T9-1"),
        ],
        db_path=db_path,
    )
    for test in tests:
        repository.update_playwright_test(
            test.id, test.test_description, test.script_code, "Approved", db_path=db_path
        )

    # REQ-T9-4: unresolved ambiguity (open), criterion approved
    repository.save_ambiguity_issues(
        [
            AmbiguityIssueCreate(
                project_id=pid,
                requirement_id="REQ-T9-4",
                issue_id="AMB-T9-01",
                original_requirement="Ambiguous text.",
                issue_category="Vague Terminology",
                severity="Medium",
                explanation="Outcome threshold is undefined.",
                why_clarification_needed="Cannot assert deterministically.",
                suggested_clarification_question="Which threshold applies?",
                improved_requirement_example="Outcome completes within 2 seconds at p95.",
            )
        ],
        db_path=db_path,
    )

    # Executions for REQ-T9-1's test: Failed, Skipped, Error, then Passed last
    # (executed_at has minute resolution; ties break by insertion id, so the
    # most recently inserted run is the "latest").
    repository.save_test_execution_result(
        project_id=pid,
        playwright_test_db_id=tests[0].id,
        test_id="E2E-T9-1",
        requirement_id="REQ-T9-1",
        scenario_id="SCN-T9-1",
        execution_status="Failed",
        duration_ms=900,
        error_message="assertion failed",
        failure_category="Assertion Mismatch",
        db_path=db_path,
    )
    repository.save_test_execution_result(
        project_id=pid,
        playwright_test_db_id=tests[0].id,
        test_id="E2E-T9-1",
        requirement_id="REQ-T9-1",
        scenario_id="SCN-T9-1",
        execution_status="Skipped",
        duration_ms=0,
        db_path=db_path,
    )
    repository.save_test_execution_result(
        project_id=pid,
        playwright_test_db_id=tests[0].id,
        test_id="E2E-T9-1",
        requirement_id="REQ-T9-1",
        scenario_id="SCN-T9-1",
        execution_status="Error",
        duration_ms=10,
        db_path=db_path,
    )
    repository.save_test_execution_result(
        project_id=pid,
        playwright_test_db_id=tests[0].id,
        test_id="E2E-T9-1",
        requirement_id="REQ-T9-1",
        scenario_id="SCN-T9-1",
        execution_status="Passed",
        duration_ms=400,
        db_path=db_path,
    )
    return pid


# ---------------------------------------------------------------------------
# 1. Relationship mapping
# ---------------------------------------------------------------------------

def test_relationship_mapping_full_chain(tmp_path: Path) -> None:
    db_path = tmp_path / "t9_map.db"
    connection.init_db(db_path)
    pid = _build_project(db_path)

    graphs = {g.requirement.requirement_id: g for g in build_traceability_graphs(pid, db_path)}
    g1 = graphs["REQ-T9-1"]

    assert len(g1.criteria) == 1
    assert len(g1.scenarios) == 1
    assert len(g1.tests) == 1
    assert len(g1.executions) == 4

    # Persisted links resolve through the helpers.
    assert scenario_links_to_criterion(g1.scenarios[0], g1) is not None
    assert linked_scenario_for_test(g1.tests[0], g1) is not None
    assert len(executions_for_test(g1.tests[0], g1)) == 4

    # Orphan sets empty: all parents resolve.
    assert g1.orphan_scenarios == []
    assert g1.orphan_tests == []
    assert g1.orphan_executions == []


def test_executions_attributed_only_via_test_link(tmp_path: Path) -> None:
    """An execution whose test_id matches none of the requirement's tests is an orphan,
    not a silently attached record."""
    db_path = tmp_path / "t9_orphan_exec.db"
    connection.init_db(db_path)
    pid = _build_project(db_path)

    # Attach a stray execution to REQ-T9-2 (which has no Playwright tests).
    repository.save_test_execution_result(
        project_id=pid,
        playwright_test_db_id=None,
        test_id="E2E-GHOST",
        requirement_id="REQ-T9-2",
        scenario_id="SCN-T9-2",
        execution_status="Passed",
        duration_ms=100,
        db_path=db_path,
    )

    graphs = {g.requirement.requirement_id: g for g in build_traceability_graphs(pid, db_path)}
    g2 = graphs["REQ-T9-2"]
    assert len(g2.orphan_executions) == 1
    # The orphan execution does not count as coverage for the requirement.
    assert g2.executions == []
    assert "Not Executed" in g2.missing_links


# ---------------------------------------------------------------------------
# 2. Missing links
# ---------------------------------------------------------------------------

def test_missing_links_per_stage(tmp_path: Path) -> None:
    db_path = tmp_path / "t9_gaps.db"
    connection.init_db(db_path)
    pid = _build_project(db_path)

    graphs = {g.requirement.requirement_id: g for g in build_traceability_graphs(pid, db_path)}

    assert "Missing Playwright Tests" in graphs["REQ-T9-2"].missing_links
    assert "Not Executed" in graphs["REQ-T9-2"].missing_links
    assert "Missing Acceptance Criteria" in graphs["REQ-T9-3"].missing_links
    assert "Missing Gherkin Scenarios" in graphs["REQ-T9-3"].missing_links
    assert "Unresolved Ambiguity (1)" in graphs["REQ-T9-4"].missing_links
    # REQ-T9-1 has a complete chain and its latest execution is Passed.
    assert "Not Executed" not in graphs["REQ-T9-1"].missing_links
    assert graphs["REQ-T9-1"].latest_execution_status == "Passed"
    assert graphs["REQ-T9-1"].fully_traced


def test_unlinked_scenario_surfaced_not_inferred(tmp_path: Path) -> None:
    """A scenario whose criterion key no longer resolves is flagged, not attached."""
    db_path = tmp_path / "t9_orphan_scn.db"
    connection.init_db(db_path)
    pid = _build_project(db_path)

    conn = sqlite3.connect(db_path)
    conn.execute(
        "UPDATE gherkin_scenarios SET criterion_id = 'AC-GHOST' WHERE scenario_id = 'SCN-T9-1'"
    )
    conn.commit()
    conn.close()

    graphs = {g.requirement.requirement_id: g for g in build_traceability_graphs(pid, db_path)}
    g1 = graphs["REQ-T9-1"]
    assert len(g1.orphan_scenarios) == 1
    assert "Unlinked Scenarios (1)" in g1.missing_links
    assert scenario_links_to_criterion(g1.scenarios[0], g1) is None


# ---------------------------------------------------------------------------
# 3. Status handling and latest-run logic
# ---------------------------------------------------------------------------

def test_latest_execution_status_uses_most_recent(tmp_path: Path) -> None:
    db_path = tmp_path / "t9_latest.db"
    connection.init_db(db_path)
    pid = _build_project(db_path)

    graphs = {g.requirement.requirement_id: g for g in build_traceability_graphs(pid, db_path)}
    # Most recently inserted run for REQ-T9-1 is Passed.
    assert graphs["REQ-T9-1"].latest_execution_status == "Passed"
    assert graphs["REQ-T9-1"].fully_traced

    # Append an Error run: the latest status flips, and the chain is no longer
    # considered fully traced even though earlier runs passed.
    repository.save_test_execution_result(
        project_id=pid,
        playwright_test_db_id=None,
        test_id="E2E-T9-1",
        requirement_id="REQ-T9-1",
        scenario_id="SCN-T9-1",
        execution_status="Error",
        duration_ms=5,
        db_path=db_path,
    )
    graphs = {g.requirement.requirement_id: g for g in build_traceability_graphs(pid, db_path)}
    assert graphs["REQ-T9-1"].latest_execution_status == "Error"
    assert "Latest Execution Error" in graphs["REQ-T9-1"].missing_links
    assert not graphs["REQ-T9-1"].fully_traced


def test_execution_outcome_distribution(tmp_path: Path) -> None:
    db_path = tmp_path / "t9_outcomes.db"
    connection.init_db(db_path)
    pid = _build_project(db_path)

    coverage = compute_stage_coverage(build_traceability_graphs(pid, db_path))
    outcomes = coverage.execution_outcomes
    assert outcomes["Failed"] == 1
    assert outcomes["Passed"] == 1
    assert outcomes["Skipped"] == 1
    assert outcomes["Error"] == 1
    assert outcomes["Timeout"] == 0


# ---------------------------------------------------------------------------
# 4. Coverage calculations (spec readiness separate from test coverage)
# ---------------------------------------------------------------------------

def test_coverage_summary_counts(tmp_path: Path) -> None:
    db_path = tmp_path / "t9_coverage.db"
    connection.init_db(db_path)
    pid = _build_project(db_path)

    graphs = build_traceability_graphs(pid, db_path)
    coverage = compute_stage_coverage(graphs)

    assert coverage.total_requirements == 4
    assert coverage.with_criteria == 3
    assert coverage.with_approved_criteria == 3
    assert coverage.with_gherkin == 2
    assert coverage.with_playwright == 1
    assert coverage.with_execution == 1
    assert coverage.fully_traced == 1  # REQ-T9-1: criteria → gherkin → playwright → Passed
    assert coverage.unresolved_ambiguity_requirements == 1
    assert coverage.unresolved_ambiguity_total == 1


def test_spec_readiness_independent_of_test_coverage(tmp_path: Path) -> None:
    """Unresolved ambiguity blocks spec readiness without affecting test-stage counts."""
    db_path = tmp_path / "t9_spec_ready.db"
    connection.init_db(db_path)
    pid = _build_project(db_path)

    graphs = {g.requirement.requirement_id: g for g in build_traceability_graphs(pid, db_path)}

    # REQ-T9-4 is Approved and has an approved criterion, but an open ambiguity.
    assert graphs["REQ-T9-4"].spec_ready is False
    assert graphs["REQ-T9-1"].spec_ready is True  # approved, no ambiguity
    assert graphs["REQ-T9-3"].spec_ready is False  # pending

    coverage = compute_stage_coverage(list(graphs.values()))
    # REQ-T9-1 and REQ-T9-2 are approved with no ambiguity; REQ-T9-3 pending,
    # REQ-T9-4 blocked by the open ambiguity.
    assert coverage.spec_ready_requirements == 2


def test_coverage_percentages_guard_zero_division() -> None:
    coverage = compute_stage_coverage([])
    assert coverage.total_requirements == 0
    assert coverage.pct(0) == 0


# ---------------------------------------------------------------------------
# 5. Legacy / partial data
# ---------------------------------------------------------------------------

def test_requirements_without_children_build_safely(tmp_path: Path) -> None:
    db_path = tmp_path / "t9_legacy.db"
    connection.init_db(db_path)
    project = repository.create_project(
        ProjectCreate(name="T9 Legacy", description=""), db_path=db_path
    )
    repository.save_requirements(
        [_requirement(project.id, "REQ-L-1")],
        db_path=db_path,
    )

    graphs = build_traceability_graphs(project.id, db_path=db_path)
    assert len(graphs) == 1
    g = graphs[0]
    assert g.criteria == []
    assert g.executions == []
    assert g.latest_execution_status == "Not Executed"
    assert "Missing Acceptance Criteria" in g.missing_links

    coverage = compute_stage_coverage(graphs)
    assert coverage.with_criteria == 0
    assert coverage.execution_outcomes == {
        "Passed": 0, "Failed": 0, "Error": 0, "Timeout": 0, "Skipped": 0,
    }


# ---------------------------------------------------------------------------
# 6. Filters
# ---------------------------------------------------------------------------

def test_gap_and_search_filters(tmp_path: Path) -> None:
    db_path = tmp_path / "t9_filters.db"
    connection.init_db(db_path)
    pid = _build_project(db_path)

    # Make REQ-T9-1's latest run an Error so the "not passed" filter has a member.
    repository.save_test_execution_result(
        project_id=pid,
        playwright_test_db_id=None,
        test_id="E2E-T9-1",
        requirement_id="REQ-T9-1",
        scenario_id="SCN-T9-1",
        execution_status="Error",
        duration_ms=5,
        db_path=db_path,
    )
    graphs = build_traceability_graphs(pid, db_path)

    def _ids(gap: str, search: str = "") -> set[str]:
        return {
            g.requirement.requirement_id
            for g in filter_graphs(graphs, gap, search)
        }

    assert _ids("Missing Playwright Tests") == {
        "REQ-T9-2", "REQ-T9-3", "REQ-T9-4",
    }
    assert _ids("Missing Acceptance Criteria") == {"REQ-T9-3"}
    assert _ids("Has Unresolved Ambiguity") == {"REQ-T9-4"}
    assert _ids("Latest Execution Not Passed") == {"REQ-T9-1"}
    assert _ids("All", "t9-3") == {"REQ-T9-3"}
    assert _ids("Fully Traced") == set()


# ---------------------------------------------------------------------------
# 7. UI render
# ---------------------------------------------------------------------------

def test_traceability_explorer_page_renders(monkeypatch, tmp_path: Path) -> None:
    db_path = tmp_path / "t9_ui.db"
    _patch_db_path(monkeypatch, db_path)
    connection.init_db(db_path)
    _build_project(db_path)

    at = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"))
    at.run(timeout=30)
    assert not at.exception

    nav_btn = next(b for b in at.sidebar.button if b.key == "nav_Traceability Explorer")
    nav_btn.click().run(timeout=30)
    assert not at.exception
    assert at.session_state["active_page"] == "Traceability Explorer"

    # Page header and requirement chains rendered
    page_text = " ".join(md.value for md in at.markdown)
    assert "Traceability Explorer" in page_text
    assert "REQ-T9-1" in page_text or any(
        "REQ-T9-1" in exp.label for exp in at.expander
    )
