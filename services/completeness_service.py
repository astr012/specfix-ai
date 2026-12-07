"""T6: deterministic requirement completeness scoring — no Gemini involvement.

Formula (codified from the approved T6 plan):

    overall_score = 100 - SUM(deductions), floored at 0, capped at 100

Deduction groups (each capped, so no single group can zero the score alone):

  A. Spec structure (cap 18)
     - No acceptance conditions  : 8
     - No edge cases             : 6
     - No business rules         : 4

  B. Intelligence extraction (cap 15)
     - Legacy record (zero of the 10 intelligence sections populated):
       flat legacy deduction of 15 (replaces per-section deductions)
     - Otherwise: 1.5 per missing intelligence section (of 10)

  C. Unresolved ambiguities (cap 20): High 8, Medium 4, Low 2 per open issue

  D. Acceptance criteria (cap 12)
     - None linked                        : 10
     - Fewer than 3 linked                 : 4
     - Each 'Requires Clarification'       : 2 (cap 4)

  E. Gherkin scenarios (cap 5): none linked 5

  F. Playwright tests (cap 4): none linked 4

  G. Execution status (cap 5): no runs 3; latest run Failed/Error/Timeout 5

Status thresholds: Green 80-100, Amber 50-79, Red 0-49.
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

GREEN_MIN = 80
AMBER_MIN = 50

# The 10 intelligence sections from T5 extraction
INTELLIGENCE_FIELD_NAMES: tuple[tuple[str, str], ...] = (
    ("Keywords", "keywords"),
    ("Actors", "actors"),
    ("Entities", "entities"),
    ("Actions", "actions"),
    ("Conditions", "conditions"),
    ("Constraints", "constraints"),
    ("Outcomes", "outcomes"),
    ("Dependencies", "dependencies"),
    ("Missing Information", "missing_information"),
    ("Contradictions", "contradictions"),
)
LEGACY_INTELLIGENCE_DEDUCTION = 15.0
PER_MISSING_INTELLIGENCE_DEDUCTION = 1.5

AMBIGUITY_SEVERITY_DEDUCTION = {"High": 8.0, "Medium": 4.0, "Low": 2.0}
AMBIGUITY_GROUP_CAP = 20.0

NO_ACCEPTANCE_CONDITIONS_DEDUCTION = 8.0
NO_EDGE_CASES_DEDUCTION = 6.0
NO_BUSINESS_RULES_DEDUCTION = 4.0

NO_CRITERIA_DEDUCTION = 10.0
THIN_CRITERIA_DEDUCTION = 4.0
THIN_CRITERIA_THRESHOLD = 3
CLARIFICATION_CRITERION_DEDUCTION = 2.0
CLARIFICATION_CRITERIA_CAP = 4.0

NO_SCENARIOS_DEDUCTION = 5.0
NO_PLAYWRIGHT_TESTS_DEDUCTION = 4.0
NO_EXECUTIONS_DEDUCTION = 3.0
FAILED_EXECUTION_DEDUCTION = 5.0


@dataclass(frozen=True)
class CompletenessDeduction:
    """A single deduction with its point value and a clear reason."""

    points: float
    reason: str


@dataclass(frozen=True)
class RequirementCompletenessScore:
    """Deterministic completeness score for a single requirement."""

    requirement_id: str
    overall_score: int
    status: str  # Green | Amber | Red
    legacy_record: bool
    deductions: list[CompletenessDeduction] = field(default_factory=list)
    missing_information: list[str] = field(default_factory=list)
    improvement_suggestions: list[str] = field(default_factory=list)


def _status_for(score: int) -> str:
    if score >= GREEN_MIN:
        return "Green"
    if score >= AMBER_MIN:
        return "Amber"
    return "Red"


def _intelligence_values(requirement: SavedRequirement, attr: str) -> list:
    items = getattr(requirement, attr, None) or []
    return [i for i in items if str(getattr(i, "value", i)).strip()]


def _populate_intelligence_flags(
    requirement: SavedRequirement,
) -> tuple[list[str], list[str]]:
    populated: list[str] = []
    missing: list[str] = []
    for label, attr in INTELLIGENCE_FIELD_NAMES:
        if _intelligence_values(requirement, attr):
            populated.append(label)
        else:
            missing.append(label)
    return populated, missing


def _ambiguity_deductions(
    issues: list[AmbiguityIssueRecord],
) -> tuple[list[CompletenessDeduction], list[str], list[str]]:
    unresolved = [i for i in issues if i.status != "Resolved"]
    if not unresolved:
        return [], [], []

    deductions: list[CompletenessDeduction] = []
    missing: list[str] = []
    suggestions: list[str] = []
    applied = 0.0
    severity_groups: dict[str, list[AmbiguityIssueRecord]] = {}
    for issue in unresolved:
        severity_groups.setdefault(issue.severity, []).append(issue)

    # Deterministic order: highest severity first, capped per group
    for severity in ("High", "Medium", "Low"):
        group = severity_groups.get(severity)
        if not group:
            continue
        per_issue = AMBIGUITY_SEVERITY_DEDUCTION.get(severity, 2.0)
        group_total = per_issue * len(group)
        applied_in_group = min(group_total, AMBIGUITY_GROUP_CAP - applied)
        if applied_in_group <= 0:
            missing.append(
                f"{len(group)} unresolved {severity.lower()} ambiguity issue(s) not "
                "additionally deducted (group cap reached)."
            )
            continue
        applied += applied_in_group
        issue_ids = ", ".join(i.issue_id for i in group)
        deductions.append(
            CompletenessDeduction(
                points=applied_in_group,
                reason=(
                    f"Unresolved {severity.lower()} ambiguity: {issue_ids} "
                    f"({len(group)} issue(s) at {per_issue:g} pts each, capped at "
                    f"{AMBIGUITY_GROUP_CAP:g} per group)."
                ),
            )
        )
        for issue in group:
            missing.append(
                f"Clarification for {issue.issue_id}: {issue.suggested_clarification_question}"
            )
        suggestions.append(
            f"Resolve {severity.lower()} ambiguity findings ({issue_ids}) with the stakeholder, "
            "then re-run ambiguity analysis."
        )
    return deductions, missing, suggestions


def _structure_deductions(
    requirement: SavedRequirement,
) -> tuple[list[CompletenessDeduction], list[str], list[str]]:
    deductions: list[CompletenessDeduction] = []
    missing: list[str] = []
    suggestions: list[str] = []

    if not requirement.acceptance_conditions:
        deductions.append(
            CompletenessDeduction(
                points=NO_ACCEPTANCE_CONDITIONS_DEDUCTION,
                reason="Requirement has no acceptance conditions.",
            )
        )
        missing.append("Acceptance conditions")
        suggestions.append(
            "Add explicit acceptance conditions describing pass/fail behavior."
        )
    if not requirement.edge_cases:
        deductions.append(
            CompletenessDeduction(
                points=NO_EDGE_CASES_DEDUCTION,
                reason="Requirement has no edge cases.",
            )
        )
        missing.append("Edge cases")
        suggestions.append(
            "Document edge cases (empty input, boundary values, invalid data)."
        )
    if not requirement.business_rules:
        deductions.append(
            CompletenessDeduction(
                points=NO_BUSINESS_RULES_DEDUCTION,
                reason="Requirement has no business rules.",
            )
        )
        missing.append("Business rules")
        suggestions.append("Capture governing business rules for this requirement.")
    return deductions, missing, suggestions


def _intelligence_deductions(
    requirement: SavedRequirement,
) -> tuple[list[CompletenessDeduction], list[str], list[str], bool]:
    populated, missing_sections = _populate_intelligence_flags(requirement)
    legacy = not populated

    if legacy:
        deduction = CompletenessDeduction(
            points=LEGACY_INTELLIGENCE_DEDUCTION,
            reason=(
                "Legacy record: no AI-extracted intelligence sections are populated "
                "(record predates intelligence extraction)."
            ),
        )
        missing = ["All 10 intelligence sections (legacy record)"]
        suggestion = (
            "Re-analyze this requirement with Gemini to populate actors, entities, "
            "actions, and other intelligence sections."
        )
        return [deduction], missing, [suggestion], True

    deductions: list[CompletenessDeduction] = []
    missing: list[str] = []
    suggestions: list[str] = []
    for label in missing_sections:
        deductions.append(
            CompletenessDeduction(
                points=PER_MISSING_INTELLIGENCE_DEDUCTION,
                reason=f"Intelligence section '{label}' is not populated.",
            )
        )
        missing.append(label)
        suggestions.append(f"Extract {label.lower()} for this requirement.")
    return deductions, missing, suggestions, False


def _criteria_deductions(
    criteria: list[AcceptanceCriterionRecord],
) -> tuple[list[CompletenessDeduction], list[str], list[str]]:
    if not criteria:
        return (
            [
                CompletenessDeduction(
                    points=NO_CRITERIA_DEDUCTION,
                    reason="No acceptance criteria are linked to this requirement.",
                )
            ],
            ["Acceptance criteria"],
            [
                "Generate and approve acceptance criteria for this requirement on the Test Cases page."
            ],
        )

    deductions: list[CompletenessDeduction] = []
    missing: list[str] = []
    suggestions: list[str] = []

    if len(criteria) < THIN_CRITERIA_THRESHOLD:
        deductions.append(
            CompletenessDeduction(
                points=THIN_CRITERIA_DEDUCTION,
                reason=(
                    f"Only {len(criteria)} acceptance criteria linked "
                    f"(fewer than {THIN_CRITERIA_THRESHOLD})."
                ),
            )
        )
        suggestions.append(
            "Add criteria for additional categories (negative, boundary, validation) to broaden coverage."
        )

    clarification = [c for c in criteria if c.status == "Requires Clarification"]
    if clarification:
        capped = min(
            len(clarification) * CLARIFICATION_CRITERION_DEDUCTION,
            CLARIFICATION_CRITERIA_CAP,
        )
        deductions.append(
            CompletenessDeduction(
                points=capped,
                reason=(
                    f"{len(clarification)} acceptance criteria in 'Requires Clarification' "
                    f"(capped at {CLARIFICATION_CRITERIA_CAP:g} points)."
                ),
            )
        )
        for c in clarification:
            missing.append(f"Clarify acceptance criterion {c.criterion_id}")
        suggestions.append(
            "Resolve clarification flags on the linked criteria (or approve with a documented override)."
        )
    return deductions, missing, suggestions


def _pipeline_deductions(
    scenarios: list[GherkinScenarioRecord],
    tests: list[PlaywrightTestRecord],
    executions: list[TestExecutionRecord],
) -> tuple[list[CompletenessDeduction], list[str], list[str]]:
    deductions: list[CompletenessDeduction] = []
    missing: list[str] = []
    suggestions: list[str] = []

    if not scenarios:
        deductions.append(
            CompletenessDeduction(
                points=NO_SCENARIOS_DEDUCTION,
                reason="No Gherkin scenarios are linked to this requirement.",
            )
        )
        missing.append("Gherkin BDD scenarios")
        suggestions.append(
            "Generate Gherkin scenarios from the approved acceptance criteria."
        )

    if not tests:
        deductions.append(
            CompletenessDeduction(
                points=NO_PLAYWRIGHT_TESTS_DEDUCTION,
                reason="No Playwright tests are linked to this requirement.",
            )
        )
        missing.append("Executable Playwright tests")
        suggestions.append("Generate Playwright scripts from the approved Gherkin scenarios.")

    if not executions:
        deductions.append(
            CompletenessDeduction(
                points=NO_EXECUTIONS_DEDUCTION,
                reason="No test execution results recorded for this requirement.",
            )
        )
        missing.append("Test execution evidence")
        suggestions.append("Run the linked Playwright tests and record results.")
    else:
        latest = max(executions, key=lambda e: e.id)
        if latest.execution_status != "Passed":
            deductions.append(
                CompletenessDeduction(
                    points=FAILED_EXECUTION_DEDUCTION,
                    reason=(
                        f"Latest execution for this requirement is '{latest.execution_status}'."
                    ),
                )
            )
            missing.append(f"Passing execution (latest: {latest.execution_status})")
            suggestions.append(
                "Fix the failing check and re-run until the latest execution passes."
            )
    return deductions, missing, suggestions


def score_requirement(
    requirement: SavedRequirement,
    ambiguity_issues: list[AmbiguityIssueRecord] | None = None,
    criteria: list[AcceptanceCriterionRecord] | None = None,
    scenarios: list[GherkinScenarioRecord] | None = None,
    playwright_tests: list[PlaywrightTestRecord] | None = None,
    executions: list[TestExecutionRecord] | None = None,
) -> RequirementCompletenessScore:
    """Score one requirement deterministically between 0 and 100 (no Gemini)."""
    req_key = requirement.requirement_id.strip().lower()

    related_issues = [
        i
        for i in (ambiguity_issues or [])
        if i.requirement_id.strip().lower() == req_key
    ]
    related_criteria = [
        c
        for c in (criteria or [])
        if c.requirement_id.strip().lower() == req_key
    ]
    related_scenarios = [
        s
        for s in (scenarios or [])
        if s.requirement_id.strip().lower() == req_key
    ]
    related_tests = [
        t
        for t in (playwright_tests or [])
        if t.requirement_id.strip().lower() == req_key
    ]
    related_executions = [
        e
        for e in (executions or [])
        if e.requirement_id.strip().lower() == req_key
    ]

    all_deductions: list[CompletenessDeduction] = []
    missing_info: list[str] = []
    suggestions: list[str] = []

    # Structure
    d, m, s = _structure_deductions(requirement)
    all_deductions.extend(d)
    missing_info.extend(m)
    suggestions.extend(s)

    # Intelligence (legacy-aware)
    d, m, s, legacy = _intelligence_deductions(requirement)
    all_deductions.extend(d)
    missing_info.extend(m)
    suggestions.extend(s)

    # Ambiguities
    d, m, s = _ambiguity_deductions(related_issues)
    all_deductions.extend(d)
    missing_info.extend(m)
    suggestions.extend(s)

    # Criteria
    d, m, s = _criteria_deductions(related_criteria)
    all_deductions.extend(d)
    missing_info.extend(m)
    suggestions.extend(s)

    # Gherkin / Playwright / execution
    d, m, s = _pipeline_deductions(related_scenarios, related_tests, related_executions)
    all_deductions.extend(d)
    missing_info.extend(m)
    suggestions.extend(s)

    total_deduction = sum(item.points for item in all_deductions)
    score = int(round(max(0.0, min(100.0, 100.0 - total_deduction))))

    # Deduplicate while preserving order (deterministic)
    missing_info = list(dict.fromkeys(missing_info))
    suggestions = list(dict.fromkeys(suggestions))

    return RequirementCompletenessScore(
        requirement_id=requirement.requirement_id,
        overall_score=score,
        status=_status_for(score),
        legacy_record=legacy,
        deductions=sorted(all_deductions, key=lambda x: (-x.points, x.reason)),
        missing_information=missing_info,
        improvement_suggestions=suggestions,
    )


def score_requirements_for_project(
    project_id: int,
    db_path: Path = DEFAULT_DB_PATH,
) -> list[RequirementCompletenessScore]:
    """Load project records from SQLite and score every requirement deterministically."""
    requirements = list_requirements(project_id=project_id, limit=500, db_path=db_path)
    issues = list_ambiguity_issues(project_id=project_id, limit=500, db_path=db_path)
    criteria = list_acceptance_criteria(
        project_id=project_id, limit=500, db_path=db_path
    )
    scenarios = list_gherkin_scenarios(project_id=project_id, limit=500, db_path=db_path)
    tests = list_playwright_tests(project_id=project_id, limit=500, db_path=db_path)
    executions = list_test_execution_results(
        project_id=project_id, limit=500, db_path=db_path
    )

    return [
        score_requirement(
            req,
            ambiguity_issues=issues,
            criteria=criteria,
            scenarios=scenarios,
            playwright_tests=tests,
            executions=executions,
        )
        for req in requirements
    ]
