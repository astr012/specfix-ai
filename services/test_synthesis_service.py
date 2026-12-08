"""Acceptance Criteria and Gherkin BDD generation services built on Gemini."""

from services.bdd_validator import (
    ensure_approved_criteria,
    ensure_approved_requirements,
    validate_acceptance_criteria,
    validate_gherkin_scenarios,
)
from services.gemini_service import BaseGeminiService
from src.models.schemas import (
    AcceptanceCriteriaGenerationResponse,
    AcceptanceCriterionRecord,
    AmbiguityIssueRecord,
    GherkinGenerationResponse,
    SavedRequirement,
    GeneratedAcceptanceCriterion,
)

ACCEPTANCE_CRITERIA_SYSTEM_INSTRUCTION = """
You are a senior QA engineer specializing in requirements-to-test-design traceability for SpecFix AI.
Generate specific, measurable, and testable acceptance criteria for EVERY approved requirement provided.

COVERAGE & Grounding Rules:
- Test Categories: use exactly one of these nine scenario_type values: Positive, Negative, Boundary, Validation, Error Handling, Security, Session, Performance, Regression.
- Include Positive, Negative, Boundary, Validation, and Error Handling scenarios for every requirement where supported; additionally include Security, Session, Performance, and Regression scenarios only where the requirement explicitly describes security, session lifecycle, performance, or regression-prevention behavior.
- Performance criteria are permitted ONLY when the parent requirement states an explicit measurable threshold with a unit (e.g. "within 500 ms", "at least 100 concurrent users", "95% of requests"). If no measurable threshold and unit exists, do NOT invent one; instead rely on the clarification workflow.
- Cover each explicitly listed Edge Case distinctly (do not merge separate edge cases such as email-only empty vs password-only empty, and do not emit duplicate criteria for the same behavior).
- Strict Scope Grounding: NEVER invent unstated business rules, hidden normalization behavior (e.g., email trimming or lowercasing unless explicitly stated), or concurrency/load guarantees not present in the requirement.
- Deterministic Assertions: Use observable UI/API/session assertions (redirect target, error message, blocked submission, session termination). Never write subjective words like 'quickly', 'swiftly', 'gracefully', or 'remains secure'.
- Ambiguity Awareness: If unresolved ambiguities are flagged on a requirement, explicitly avoid guessing unconfirmed thresholds or unconfirmed behaviors.

For every criterion, output:
- criterion_id: Unique ID (e.g., AC-001, AC-002).
- requirement_id: Must match one of the provided Requirement IDs verbatim.
- title: Concise criterion title.
- description: Specific testable expectation.
- preconditions: List of concrete preconditions.
- expected_behavior: Observable system behavior.
- expected_outcome: Verifiable pass/fail outcome (for Performance criteria: the measurable threshold and unit to assert).
- priority: High, Medium, or Low.
- scenario_type: One of the nine categories listed above.
- test_objective: One sentence stating what this test proves (e.g. "Verify that invalid credentials are rejected with HTTP 401").
- source_requirement_ref: The parent Requirement ID this criterion traces to (copy requirement_id verbatim).

Do not invent unrelated requirement IDs and do not emit duplicate criteria.
Return valid JSON conforming strictly to the response schema.
""".strip()

GHERKIN_SYSTEM_INSTRUCTION = """
You are a senior Behavior-Driven Development (BDD) engineer for SpecFix AI.
Convert the provided approved acceptance criteria into valid, deterministic Gherkin BDD scenarios.

Supported Gherkin Keywords:
- Feature, Background, Scenario, Scenario Outline, Given, When, Then, And, But, Examples

Rules:
1. Give every scenario a unique scenario_id (e.g., SCN-001, SCN-002).
2. Link every scenario verbatim to its requirement_id and criterion_id.
3. Cover positive, negative, and edge-case behaviors without generating duplicates. Use a test_category matching the criterion's scenario_type where applicable: Positive, Negative, Edge Case (for Boundary criteria), Validation, Security, Session, Performance, or Regression.
4. Every scenario MUST contain at least one Given, one When, and one Then step.
5. Use Scenario Outline + Examples table with | pipes when parameterized boundary values apply.
6. Write gherkin_text as clean Gherkin starting with Scenario: or Scenario Outline: (optionally preceded by Background: if shared setup helps). Do not use non-Gherkin keywords.
7. For Performance criteria, the Then step must assert the measurable threshold and unit stated in the criterion's expected outcome.

Return valid JSON conforming strictly to the response schema.
""".strip()


def _format_requirements_for_criteria(
    requirements: list[SavedRequirement],
    open_issues: list[AmbiguityIssueRecord] | None = None,
) -> str:
    issues_by_req: dict[str, list[AmbiguityIssueRecord]] = {}
    for iss in open_issues or []:
        if iss.status != "Resolved":
            issues_by_req.setdefault(iss.requirement_id.strip().lower(), []).append(iss)

    blocks: list[str] = []
    for req in requirements:
        acceptance = "; ".join(req.acceptance_conditions) if req.acceptance_conditions else "None"
        functional = "; ".join(req.functional_requirements) if req.functional_requirements else "None"
        non_functional = "; ".join(req.non_functional_requirements) if req.non_functional_requirements else "None"
        rules = "; ".join(req.business_rules) if req.business_rules else "None"
        edges = "; ".join(req.edge_cases) if req.edge_cases else "None"
        unresolved = issues_by_req.get(req.requirement_id.strip().lower(), [])
        amb_text = (
            "; ".join(f"[{u.issue_id}] {u.suggested_clarification_question}" for u in unresolved)
            if unresolved
            else "None"
        )
        blocks.append(
            f"### {req.requirement_id}: {req.title}\n"
            f"- Category: {req.requirement_category}\n"
            f"- Description: {req.requirement_description}\n"
            f"- User Story: {req.user_story or 'None'}\n"
            f"- Functional Requirements: {functional}\n"
            f"- Non-Functional Requirements (incl. measurable thresholds and units): {non_functional}\n"
            f"- Existing Acceptance Hints: {acceptance}\n"
            f"- Business Rules: {rules}\n"
            f"- Edge Cases: {edges}\n"
            f"- Unresolved Ambiguities: {amb_text}"
        )
    return "\n\n".join(blocks)


def _derive_test_objective(item: AcceptanceCriterionRecord | GeneratedAcceptanceCriterion) -> str:
    """Build a deterministic, meaningful test objective from the criterion's outcome."""
    outcome = item.expected_outcome.strip().rstrip(".")
    if outcome:
        objective = f"Verify that {outcome[0].lower()}{outcome[1:]}"
    else:
        objective = f"Verify {item.title.strip().rstrip('.')}"
    return objective[:500]


def ensure_traceable_criteria(
    criteria: list[GeneratedAcceptanceCriterion],
) -> list[GeneratedAcceptanceCriterion]:
    """Guarantee every criterion carries a test objective and a source requirement reference."""
    finalized: list[GeneratedAcceptanceCriterion] = []
    for item in criteria:
        updates: dict[str, str] = {}
        if not item.test_objective.strip():
            updates["test_objective"] = _derive_test_objective(item)
        if not item.source_requirement_ref.strip():
            updates["source_requirement_ref"] = item.requirement_id.strip()
        finalized.append(item.model_copy(update=updates) if updates else item)
    return finalized


def _format_criteria_for_gherkin(
    criteria: list[AcceptanceCriterionRecord],
    requirements_by_id: dict[str, SavedRequirement],
) -> str:
    blocks: list[str] = []
    for item in criteria:
        req = requirements_by_id.get(item.requirement_id.lower())
        req_context = f" ({req.title})" if req else ""
        preconditions = "; ".join(item.preconditions) if item.preconditions else "None"
        blocks.append(
            f"### {item.criterion_id} [Requirement: {item.requirement_id}{req_context}]\n"
            f"- Title: {item.title}\n"
            f"- Type: {item.scenario_type} | Priority: {item.priority}\n"
            f"- Description: {item.description}\n"
            f"- Preconditions: {preconditions}\n"
            f"- Expected Behavior: {item.expected_behavior}\n"
            f"- Expected Outcome: {item.expected_outcome}\n"
            f"- Test Objective: {item.test_objective or 'Verify ' + item.title}"
        )
    return "\n\n".join(blocks)


class AcceptanceCriteriaService(BaseGeminiService):
    """Generates and validates structured acceptance criteria from approved requirements."""

    def generate_criteria(
        self,
        approved_requirements: list[SavedRequirement],
        open_issues: list[AmbiguityIssueRecord] | None = None,
    ) -> AcceptanceCriteriaGenerationResponse:
        checked = ensure_approved_requirements(approved_requirements)
        formatted = _format_requirements_for_criteria(checked, open_issues=open_issues)
        prompt = (
            "Generate structured, testable acceptance criteria covering positive, negative, "
            "boundary, validation, and error-handling scenarios for these approved requirements:\n\n"
            f"{formatted}"
        )

        raw_response = self.generate_structured(
            prompt=prompt,
            system_instruction=ACCEPTANCE_CRITERIA_SYSTEM_INSTRUCTION,
            response_schema=AcceptanceCriteriaGenerationResponse,
        )
        valid_req_ids = {req.requirement_id for req in checked}
        validated_criteria = validate_acceptance_criteria(raw_response.criteria, valid_req_ids)
        traceable_criteria = ensure_traceable_criteria(validated_criteria)
        return AcceptanceCriteriaGenerationResponse(
            summary=raw_response.summary,
            criteria=traceable_criteria,
        )


class GherkinGeneratorService(BaseGeminiService):
    """Generates and validates Gherkin BDD scenarios from approved acceptance criteria."""

    def generate_scenarios(
        self,
        approved_criteria: list[AcceptanceCriterionRecord],
        approved_requirements: list[SavedRequirement],
    ) -> GherkinGenerationResponse:
        checked_reqs = ensure_approved_requirements(approved_requirements)
        checked_criteria = ensure_approved_criteria(approved_criteria)

        req_lookup = {req.requirement_id.lower(): req for req in checked_reqs}
        formatted = _format_criteria_for_gherkin(checked_criteria, req_lookup)
        prompt = (
            "Convert the following approved acceptance criteria into standard Gherkin BDD scenarios:\n\n"
            f"{formatted}"
        )

        raw_response = self.generate_structured(
            prompt=prompt,
            system_instruction=GHERKIN_SYSTEM_INSTRUCTION,
            response_schema=GherkinGenerationResponse,
        )

        valid_req_ids = {req.requirement_id for req in checked_reqs}
        valid_crit_ids = {item.criterion_id for item in checked_criteria}
        validated_scenarios = validate_gherkin_scenarios(
            raw_response.scenarios,
            valid_requirement_ids=valid_req_ids,
            valid_criterion_ids=valid_crit_ids,
        )
        return GherkinGenerationResponse(
            feature_name=raw_response.feature_name,
            scenarios=validated_scenarios,
        )
