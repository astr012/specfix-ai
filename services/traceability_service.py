"""T9: Visual Traceability Explorer graph builder.

Builds the persisted relationship chain
    Requirement → Acceptance Criteria → Gherkin Scenario → Playwright Test → Execution Result
using ONLY relationships that exist in SQLite (requirement_id / criterion_id /
scenario_id / test_id keys). No link is invented: a record that references an
unknown parent is surfaced as an orphan instead of being silently attached.

Coverage is split into:
- Specification readiness (approved requirement, no unresolved ambiguity) —
  never treated as test coverage.
- Test coverage (per pipeline stage: criteria, gherkin, playwright, executed,
  passed).
- Unresolved ambiguities, reported independently of both.
"""

from dataclasses import dataclass, field
from pathlib import Path

from src.config import DEFAULT_DB_PATH
from src.database.repository import (
    list_acceptance_criteria,
    list_ambiguity_issues,
    list_gherkin_scenarios,
    list_playwright_tests,
    list_requirements,
    list_test_execution_results,
)
from src.models.schemas import (
    AcceptanceCriterionRecord,
    AmbiguityIssueRecord,
    GherkinScenarioRecord,
    PlaywrightTestRecord,
    SavedRequirement,
    TestExecutionRecord,
)

ExecutionOutcomeCounts = dict[str, int]


@dataclass
class RequirementTraceGraph:
    """One requirement and every record persisted beneath it."""

    requirement: SavedRequirement
    criteria: list[AcceptanceCriterionRecord] = field(default_factory=list)
    scenarios: list[GherkinScenarioRecord] = field(default_factory=list)
    tests: list[PlaywrightTestRecord] = field(default_factory=list)
    executions: list[TestExecutionRecord] = field(default_factory=list)
    open_ambiguities: list[AmbiguityIssueRecord] = field(default_factory=list)

    # Scenarios/tests whose persisted parent key does not resolve to a record.
    orphan_scenarios: list[GherkinScenarioRecord] = field(default_factory=list)
    orphan_tests: list[PlaywrightTestRecord] = field(default_factory=list)

    # Executions whose test_id matches no persisted Playwright test.
    orphan_executions: list[TestExecutionRecord] = field(default_factory=list)

    missing_links: list[str] = field(default_factory=list)
    latest_execution_status: str = "Not Executed"

    @property
    def key(self) -> str:
        return self.requirement.requirement_id.strip().lower()

    @property
    def has_approved_criteria(self) -> bool:
        return any(c.status == "Approved" for c in self.criteria)

    @property
    def spec_ready(self) -> bool:
        """Specification readiness only — never counts as test coverage."""
        return (
            self.requirement.analysis_status == "Approved"
            and not self.open_ambiguities
        )

    @property
    def fully_traced(self) -> bool:
        """Approved criterion → gherkin → playwright → passed execution, all linked."""
        return (
            self.has_approved_criteria
            and bool(self.scenarios)
            and bool(self.tests)
            and self.latest_execution_status == "Passed"
        )


@dataclass(frozen=True)
class StageCoverage:
    """Project-level coverage per pipeline stage, plus execution outcome counts."""

    total_requirements: int = 0
    spec_ready_requirements: int = 0
    with_criteria: int = 0
    with_approved_criteria: int = 0
    with_gherkin: int = 0
    with_playwright: int = 0
    with_execution: int = 0
    with_passed_execution: int = 0
    fully_traced: int = 0
    unresolved_ambiguity_requirements: int = 0
    unresolved_ambiguity_total: int = 0
    execution_outcomes: ExecutionOutcomeCounts = field(default_factory=dict)

    def pct(self, part: int) -> int:
        if self.total_requirements == 0:
            return 0
        return round((part / self.total_requirements) * 100)


def build_traceability_graphs(
    project_id: int,
    db_path: Path = DEFAULT_DB_PATH,
) -> list[RequirementTraceGraph]:
    """Load every requirement of a project and attach only genuinely linked records."""
    reqs = list_requirements(project_id=project_id, limit=500, db_path=db_path)
    criteria = list_acceptance_criteria(project_id=project_id, limit=500, db_path=db_path)
    ambiguities = list_ambiguity_issues(project_id=project_id, limit=500, db_path=db_path)
    scenarios = list_gherkin_scenarios(project_id=project_id, limit=500, db_path=db_path)
    tests = list_playwright_tests(project_id=project_id, limit=500, db_path=db_path)
    executions = list_test_execution_results(
        project_id=project_id, limit=500, db_path=db_path
    )

    # Project-wide key indexes are not needed here; linking is resolved per
    # requirement graph using its own persisted children only.

    graphs: list[RequirementTraceGraph] = []
    for req in reqs:
        graph = RequirementTraceGraph(requirement=req)
        key = graph.key

        graph.criteria = [
            c for c in criteria if c.requirement_id.strip().lower() == key
        ]
        graph.open_ambiguities = [
            a
            for a in ambiguities
            if a.requirement_id.strip().lower() == key and a.status != "Resolved"
        ]
        graph.scenarios = [
            s for s in scenarios if s.requirement_id.strip().lower() == key
        ]
        graph.tests = [
            t for t in tests if t.requirement_id.strip().lower() == key
        ]
        graph.executions = [
            e for e in executions if e.requirement_id.strip().lower() == key
        ]

        own_criterion_keys = {
            c.criterion_id.strip().lower() for c in graph.criteria
        }
        own_scenario_keys = {s.scenario_id.strip().lower() for s in graph.scenarios}
        own_test_keys = {t.test_id.strip().lower() for t in graph.tests}

        graph.orphan_scenarios = [
            s
            for s in graph.scenarios
            if s.criterion_id.strip().lower() not in own_criterion_keys
        ]
        graph.orphan_tests = [
            t for t in graph.tests if t.scenario_id.strip().lower() not in own_scenario_keys
        ]
        graph.orphan_executions = [
            e for e in graph.executions if e.test_id.strip().lower() not in own_test_keys
        ]

        # Executions are attributed to the requirement via the test they ran;
        # executions of other requirements' tests are dropped.
        graph.executions = [
            e for e in graph.executions if e.test_id.strip().lower() in own_test_keys
        ]

        missing: list[str] = []
        if not graph.criteria:
            missing.append("Missing Acceptance Criteria")
        elif not graph.has_approved_criteria:
            missing.append("No Approved Acceptance Criteria")
        if not graph.scenarios:
            missing.append("Missing Gherkin Scenarios")
        if not graph.tests:
            missing.append("Missing Playwright Tests")
        if not graph.executions:
            missing.append("Not Executed")
        else:
            graph.latest_execution_status = _latest_execution_status(graph.executions)
            if graph.latest_execution_status != "Passed":
                missing.append(f"Latest Execution {graph.latest_execution_status}")
        if graph.open_ambiguities:
            missing.append(f"Unresolved Ambiguity ({len(graph.open_ambiguities)})")
        if graph.orphan_scenarios:
            missing.append(f"Unlinked Scenarios ({len(graph.orphan_scenarios)})")
        if graph.orphan_tests:
            missing.append(f"Unlinked Tests ({len(graph.orphan_tests)})")
        graph.missing_links = missing

        graphs.append(graph)

    return graphs


def _latest_execution_status(executions: list[TestExecutionRecord]) -> str:
    """Return the status of the most recent execution (by executed_at, then id)."""
    ordered = sorted(executions, key=lambda e: (e.executed_at, e.id))
    return ordered[-1].execution_status if ordered else "Not Executed"


def compute_stage_coverage(graphs: list[RequirementTraceGraph]) -> StageCoverage:
    """Aggregate project-level coverage: spec readiness, per-stage test coverage,
    execution outcome distribution, and unresolved ambiguity totals."""
    outcomes: ExecutionOutcomeCounts = {
        "Passed": 0,
        "Failed": 0,
        "Error": 0,
        "Timeout": 0,
        "Skipped": 0,
    }
    for graph in graphs:
        for execution in graph.executions:
            outcomes[execution.execution_status] = (
                outcomes.get(execution.execution_status, 0) + 1
            )

    return StageCoverage(
        total_requirements=len(graphs),
        spec_ready_requirements=sum(1 for g in graphs if g.spec_ready),
        with_criteria=sum(1 for g in graphs if g.criteria),
        with_approved_criteria=sum(1 for g in graphs if g.has_approved_criteria),
        with_gherkin=sum(1 for g in graphs if g.scenarios),
        with_playwright=sum(1 for g in graphs if g.tests),
        with_execution=sum(1 for g in graphs if g.executions),
        with_passed_execution=sum(
            1 for g in graphs if g.latest_execution_status == "Passed"
        ),
        fully_traced=sum(1 for g in graphs if g.fully_traced),
        unresolved_ambiguity_requirements=sum(1 for g in graphs if g.open_ambiguities),
        unresolved_ambiguity_total=sum(len(g.open_ambiguities) for g in graphs),
        execution_outcomes=outcomes,
    )


GAP_FILTERS: tuple[str, ...] = (
    "All",
    "Missing Acceptance Criteria",
    "No Approved Acceptance Criteria",
    "Missing Gherkin Scenarios",
    "Missing Playwright Tests",
    "Not Executed",
    "Latest Execution Not Passed",
    "Has Unresolved Ambiguity",
    "Fully Traced",
)


def filter_graphs(
    graphs: list[RequirementTraceGraph],
    gap_filter: str = "All",
    search_term: str = "",
) -> list[RequirementTraceGraph]:
    """Filter requirement graphs by stage gap and free-text requirement search."""
    filtered = graphs
    if gap_filter == "Fully Traced":
        filtered = [g for g in filtered if g.fully_traced]
    elif gap_filter == "Latest Execution Not Passed":
        filtered = [
            g
            for g in filtered
            if "Latest Execution" in " ".join(g.missing_links)
        ]
    elif gap_filter == "Has Unresolved Ambiguity":
        filtered = [g for g in filtered if g.open_ambiguities]
    elif gap_filter != "All":
        filtered = [g for g in filtered if gap_filter in g.missing_links]

    term = search_term.strip().lower()
    if term:
        filtered = [
            g
            for g in filtered
            if term in g.requirement.requirement_id.lower()
            or term in g.requirement.title.lower()
        ]
    return filtered


def scenario_links_to_criterion(
    scenario: GherkinScenarioRecord,
    graph: RequirementTraceGraph,
) -> AcceptanceCriterionRecord | None:
    """Return the persisted criterion a scenario references, or None if unlinked."""
    for criterion in graph.criteria:
        if criterion.criterion_id.strip().lower() == scenario.criterion_id.strip().lower():
            return criterion
    return None


def linked_scenario_for_test(
    test: PlaywrightTestRecord,
    graph: RequirementTraceGraph,
) -> GherkinScenarioRecord | None:
    """Return the persisted scenario a Playwright test references, or None if unlinked."""
    for scenario in graph.scenarios:
        if scenario.scenario_id.strip().lower() == test.scenario_id.strip().lower():
            return scenario
    return None


def executions_for_test(
    test: PlaywrightTestRecord,
    graph: RequirementTraceGraph,
) -> list[TestExecutionRecord]:
    """Return all executions whose persisted test_id matches the given test."""
    key = test.test_id.strip().lower()
    return [e for e in graph.executions if e.test_id.strip().lower() == key]
