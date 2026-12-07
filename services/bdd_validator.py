"""Deterministic quality validation for acceptance criteria and Gherkin BDD specs."""

import re
from typing import Sequence

from services.criteria_audit import is_semantic_duplicate
from src.models.schemas import (
    AcceptanceCriterionRecord,
    GeneratedAcceptanceCriterion,
    GeneratedGherkinScenario,
    GherkinScenarioRecord,
    SavedRequirement,
)


class QualityValidationError(ValueError):
    """Raised when generated or edited criteria/Gherkin fail quality checks."""


_STEP_PREFIXES = ("Given ", "When ", "Then ", "And ", "But ")
_BLOCK_PREFIXES = (
    "Feature:",
    "Background:",
    "Scenario:",
    "Scenario Outline:",
    "Examples:",
)


def ensure_approved_requirements(
    requirements: list[SavedRequirement],
) -> list[SavedRequirement]:
    """Ensure only non-empty Approved requirements are processed."""
    if not requirements:
        raise QualityValidationError(
            "Select at least one approved requirement before generating acceptance criteria."
        )

    unapproved = [
        req.requirement_id
        for req in requirements
        if req.analysis_status != "Approved"
    ]
    if unapproved:
        joined = ", ".join(unapproved)
        raise QualityValidationError(
            f"Unapproved requirement(s) cannot be processed: {joined}."
        )
    return requirements


def ensure_approved_criteria(
    criteria: list[AcceptanceCriterionRecord],
) -> list[AcceptanceCriterionRecord]:
    """Ensure only non-empty Approved acceptance criteria are converted to Gherkin."""
    if not criteria:
        raise QualityValidationError(
            "Select at least one approved acceptance criterion before generating Gherkin scenarios."
        )

    unapproved = [
        f"{item.criterion_id} ({item.status})"
        for item in criteria
        if item.status != "Approved"
    ]
    if unapproved:
        joined = ", ".join(unapproved)
        raise QualityValidationError(
            f"Unapproved acceptance criterion(s) cannot be processed: {joined}."
        )
    return criteria


def validate_acceptance_criteria(
    criteria: list[GeneratedAcceptanceCriterion],
    valid_requirement_ids: set[str],
) -> list[GeneratedAcceptanceCriterion]:
    """Validate IDs, requirement links, required fields, and semantic duplicates."""
    if not criteria:
        raise QualityValidationError("No acceptance criteria were generated.")

    valid_req_lower = {rid.strip().lower() for rid in valid_requirement_ids if rid.strip()}
    seen_ids: set[str] = set()
    validated: list[GeneratedAcceptanceCriterion] = []

    for item in criteria:
        if not item.criterion_id.strip():
            raise QualityValidationError("Acceptance criterion is missing Criterion ID.")
        if not item.requirement_id.strip():
            raise QualityValidationError(
                f"Criterion '{item.criterion_id}' is missing Requirement ID."
            )
        if item.requirement_id.strip().lower() not in valid_req_lower:
            raise QualityValidationError(
                f"Criterion '{item.criterion_id}' references unknown or unapproved "
                f"Requirement ID '{item.requirement_id}'."
            )

        cid_key = item.criterion_id.strip().lower()
        if cid_key in seen_ids:
            continue
        if any(is_semantic_duplicate(prev, item) for prev in validated):
            continue
        seen_ids.add(cid_key)
        validated.append(item)

    if not validated:
        raise QualityValidationError("All generated acceptance criteria were duplicates or empty.")
    return validated


def validate_gherkin_text(gherkin_text: str) -> list[str]:
    """Return a list of Gherkin syntax/structure violations (empty if valid)."""
    cleaned = (gherkin_text or "").strip()
    if not cleaned:
        return ["Scenario Gherkin content cannot be empty."]

    errors: list[str] = []
    lines = [line.strip() for line in cleaned.splitlines() if line.strip()]

    in_feature_header = False
    has_scenario_header = False
    is_outline = False
    has_given = False
    has_when = False
    has_then = False
    has_examples = False
    example_table_rows = 0
    in_examples = False

    for line in lines:
        if line.startswith("#") or line.startswith("@"):
            continue

        if line.startswith("Feature:"):
            in_feature_header = True
            in_examples = False
            if not line.split(":", 1)[1].strip():
                errors.append("Feature header must include a title.")
            continue

        if line.startswith("Background:"):
            in_feature_header = False
            in_examples = False
            continue

        if line.startswith("Scenario Outline:"):
            in_feature_header = False
            in_examples = False
            has_scenario_header = True
            is_outline = True
            if not line.split(":", 1)[1].strip():
                errors.append("Scenario Outline header must include a title.")
            continue

        if line.startswith("Scenario:"):
            in_feature_header = False
            in_examples = False
            has_scenario_header = True
            if not line.split(":", 1)[1].strip():
                errors.append("Scenario header must include a title.")
            continue

        if line.startswith("Examples:"):
            in_feature_header = False
            has_examples = True
            in_examples = True
            continue

        if line.startswith("|"):
            in_feature_header = False
            if in_examples:
                example_table_rows += 1
            continue

        if line.startswith(_STEP_PREFIXES):
            in_feature_header = False
            in_examples = False
            step_body = line.split(" ", 1)[1].strip()
            if not step_body:
                errors.append(f"Gherkin step '{line}' cannot be empty.")
            if line.startswith("Given "):
                has_given = True
            elif line.startswith("When "):
                has_when = True
            elif line.startswith("Then "):
                has_then = True
            continue

        if in_feature_header:
            # Allow plain prose description directly below Feature: before first block.
            continue

        errors.append(f"Invalid or unrecognized Gherkin line: '{line}'.")

    if not has_scenario_header:
        errors.append("Scenario must contain a 'Scenario:' or 'Scenario Outline:' header.")
    if not has_given:
        errors.append("Scenario must include at least one 'Given' step.")
    if not has_when:
        errors.append("Scenario must include at least one 'When' step.")
    if not has_then:
        errors.append("Scenario must include at least one 'Then' step.")
    if is_outline and (not has_examples or example_table_rows < 2):
        errors.append(
            "Scenario Outline must include an 'Examples:' table with header and data rows."
        )

    return errors


def validate_gherkin_scenarios(
    scenarios: list[GeneratedGherkinScenario],
    valid_requirement_ids: set[str],
    valid_criterion_ids: set[str],
) -> list[GeneratedGherkinScenario]:
    """Validate links, Gherkin syntax, completeness, and duplicate scenarios."""
    if not scenarios:
        raise QualityValidationError("No Gherkin scenarios were generated.")

    req_lower = {rid.strip().lower() for rid in valid_requirement_ids if rid.strip()}
    crit_lower = {cid.strip().lower() for cid in valid_criterion_ids if cid.strip()}
    seen_ids: set[str] = set()
    seen_bodies: set[tuple[str, str]] = set()
    validated: list[GeneratedGherkinScenario] = []

    for scn in scenarios:
        if not scn.scenario_id.strip():
            raise QualityValidationError("Generated scenario is missing Scenario ID.")
        if scn.requirement_id.strip().lower() not in req_lower:
            raise QualityValidationError(
                f"Scenario '{scn.scenario_id}' references unknown Requirement ID '{scn.requirement_id}'."
            )
        if scn.criterion_id.strip().lower() not in crit_lower:
            raise QualityValidationError(
                f"Scenario '{scn.scenario_id}' references unknown Acceptance Criterion ID '{scn.criterion_id}'."
            )

        syntax_errors = validate_gherkin_text(scn.gherkin_text)
        if syntax_errors:
            raise QualityValidationError(
                f"Scenario '{scn.scenario_id}' failed Gherkin validation: {'; '.join(syntax_errors)}"
            )

        sid_key = scn.scenario_id.strip().lower()
        body_sig = (
            " ".join(scn.scenario_title.lower().split()),
            re.sub(r"\s+", " ", scn.gherkin_text.strip().lower()),
        )
        if sid_key in seen_ids or body_sig in seen_bodies:
            continue
        seen_ids.add(sid_key)
        seen_bodies.add(body_sig)
        validated.append(scn)

    if not validated:
        raise QualityValidationError("All generated scenarios were duplicates or invalid.")
    return validated


def _strip_feature_header(gherkin_text: str) -> str:
    """Remove redundant Feature: header lines when assembling a combined .feature file."""
    lines = gherkin_text.splitlines()
    result: list[str] = []
    skipping_feature_desc = False

    for line in lines:
        stripped = line.strip()
        if stripped.startswith("Feature:"):
            skipping_feature_desc = True
            continue
        if skipping_feature_desc:
            if stripped.startswith(_BLOCK_PREFIXES) or stripped.startswith("@") or stripped.startswith("#"):
                skipping_feature_desc = False
            elif not stripped:
                continue
            else:
                continue
        result.append(line.rstrip())

    return "\n".join(result).strip()


def build_feature_file_content(
    feature_title: str,
    scenarios: Sequence[GherkinScenarioRecord | GeneratedGherkinScenario],
) -> str:
    """Assemble and validate a downloadable .feature document."""
    if not scenarios:
        raise QualityValidationError("No Gherkin scenarios available to export.")

    clean_title = (feature_title or "SpecFix Generated Feature").strip()
    blocks: list[str] = [f"Feature: {clean_title}", ""]

    for scn in scenarios:
        body = _strip_feature_header(scn.gherkin_text)
        if not body:
            raise QualityValidationError(
                f"Scenario '{scn.scenario_id}' contains no scenario steps."
            )
        blocks.append(
            f"  # Scenario: {scn.scenario_id} | Requirement: {scn.requirement_id} | Criterion: {scn.criterion_id}"
        )
        for line in body.splitlines():
            blocks.append(f"  {line}" if line.strip() else "")
        blocks.append("")

    content = "\n".join(blocks).strip() + "\n"
    violations = validate_gherkin_text(content)
    if violations:
        raise QualityValidationError(
            f"Generated .feature file is invalid: {'; '.join(violations)}"
        )
    return content
