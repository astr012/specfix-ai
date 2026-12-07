"""AI Ambiguity Detection Engine built on top of the shared Gemini service."""

from services.gemini_service import BaseGeminiService
from src.models.schemas import AmbiguityAnalysisResponse, SavedRequirement

AMBIGUITY_CATEGORIES: tuple[str, ...] = (
    "Vague Terminology",
    "Missing Conditions",
    "Missing Numerical Thresholds",
    "Missing Preconditions",
    "Missing Error Handling",
    "Missing Boundary Conditions",
    "Contradictory Requirements",
    "Incomplete Acceptance Criteria",
    "Unclear Business Rules",
    "Missing Negative Test Scenarios",
)

AMBIGUITY_SYSTEM_INSTRUCTION = """
You are a senior software QA architect and requirements auditor for SpecFix AI.
Inspect the supplied product requirements for ambiguity, gaps, contradictions, and missing testability details across these 10 categories:
1. Vague Terminology (e.g., fast, secure, easy, quickly, user-friendly, reliable without measurable criteria)
2. Missing Conditions
3. Missing Numerical Thresholds
4. Missing Preconditions
5. Missing Error Handling
6. Missing Boundary Conditions
7. Contradictory Requirements (including conflicts between two or more requirements)
8. Incomplete Acceptance Criteria
9. Unclear Business Rules
10. Missing Negative Test Scenarios

Strict Evaluation Rules:
- Do NOT assume every requirement without a numerical value is defective. Qualitative deterministic requirements (e.g., exact status codes, exact state transitions, explicit role checks) are valid as written when testable.
- Distinguish genuine ambiguity that blocks deterministic implementation or end-to-end test synthesis from minor optional improvements.
- If a requirement is already unambiguous, deterministic, and testable, do NOT emit unnecessary warnings. Return an empty issues list if all requirements are clear.
- Assign severity strictly as High, Medium, or Low:
  - High: Contradictory rules, untestable vague claims on critical flows, or missing core error/security conditions.
  - Medium: Missing boundaries, preconditions, thresholds, or incomplete acceptance criteria.
  - Low: Minor clarification or optional precision improvement.

For every detected issue, populate ALL of the following fields:
- issue_id (e.g., AMB-001)
- requirement_id (matching the supplied requirement ID, or primary conflicting ID)
- original_requirement (exact text from the requirement)
- issue_category (one of the 10 categories above)
- severity (High, Medium, or Low)
- explanation: What the ambiguity or defect is and why it matters
- why_clarification_needed: Why this blocks deterministic implementation or test synthesis
- suggested_clarification_question: A specific, actionable question for the product owner
- improved_requirement_example: A concrete rewritten version of the requirement

Additionally populate these explainability fields:
- source_evidence: The exact phrase or sentence from the requirement text that is the source of the issue
  (quote directly from the original; use empty string if the issue is structural/missing rather than textual)
- confidence_estimate: How confident you are this is a genuine blocking issue (High, Medium, or Low)
  - High: Clearly blocks implementation or testing with no ambiguity
  - Medium: Likely blocks, but interpretation-dependent
  - Low: Minor, with reasonable default assumptions available
- potential_impact: What goes wrong downstream if this issue is not resolved
  (e.g., test automation failures, implementation divergence, security gap, production defect)
- recommended_action: What the reviewer should do next to resolve this finding
  (e.g., "Ask product owner for SLA threshold", "Add error code to acceptance criteria",
  "Confirm with legal whether guest checkout is in scope")

Return valid JSON conforming strictly to the response schema.
""".strip()


def format_requirements_for_ambiguity_audit(requirements: list[SavedRequirement]) -> str:
    """Serialize saved requirements into a structured audit prompt."""
    blocks: list[str] = []
    for req in requirements:
        acceptance = "; ".join(req.acceptance_conditions) if req.acceptance_conditions else "None"
        functional = "; ".join(req.functional_requirements) if req.functional_requirements else "None"
        non_functional = (
            "; ".join(req.non_functional_requirements)
            if req.non_functional_requirements
            else "None"
        )
        rules = "; ".join(req.business_rules) if req.business_rules else "None"
        edges = "; ".join(req.edge_cases) if req.edge_cases else "None"
        blocks.append(
            f"### {req.requirement_id}: {req.title}\n"
            f"- Category: {req.requirement_category}\n"
            f"- Description: {req.requirement_description}\n"
            f"- User Story: {req.user_story or 'None'}\n"
            f"- Functional Requirements: {functional}\n"
            f"- Non-Functional Requirements: {non_functional}\n"
            f"- Acceptance Conditions: {acceptance}\n"
            f"- Business Rules: {rules}\n"
            f"- Edge Cases: {edges}"
        )
    return "\n\n".join(blocks)


class AmbiguityDetectionEngine(BaseGeminiService):
    """Detects ambiguity and specification defects across saved requirements."""

    def analyze_saved_requirements(
        self,
        requirements: list[SavedRequirement],
    ) -> AmbiguityAnalysisResponse:
        """Audit saved requirements for ambiguity, contradictions, and missing testability."""
        if not requirements:
            raise ValueError(
                "No saved requirements selected. Save requirements first before running ambiguity analysis."
            )

        formatted = format_requirements_for_ambiguity_audit(requirements)
        if len(formatted.strip()) < 15:
            raise ValueError("Selected requirements do not contain enough detail to analyze.")

        prompt = (
            "Audit the following saved product requirements for genuine ambiguity, "
            "contradictions, and missing testability conditions:\n\n"
            f"{formatted}"
        )
        return self.generate_structured(
            prompt=prompt,
            system_instruction=AMBIGUITY_SYSTEM_INSTRUCTION,
            response_schema=AmbiguityAnalysisResponse,
        )
