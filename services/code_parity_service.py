"""Evidence-based Code Parity Engine mapping requirements to Python AST findings."""

from services.bdd_validator import ensure_approved_requirements
from services.gemini_service import BaseGeminiService
from src.models.schemas import (
    AcceptanceCriterionRecord,
    CodeParityResponse,
    ParityMappingItem,
    ParsedSourceFile,
    SavedRequirement,
)

CODE_PARITY_SYSTEM_INSTRUCTION = """
You are a senior static code analysis engineer and software architect for SpecFix AI.
Map approved product requirements and acceptance criteria against ONLY the provided Python AST metadata and numbered source code excerpts.

Strict Evidence Rules:
1. NEVER invent file paths, class names, function names, or line numbers. Cite ONLY symbols and line numbers present in the supplied AST evidence.
2. AST inspection identifies code structure and control flow, not complete business correctness. Do not claim complete code correctness based solely on static analysis.
3. Do NOT assume a requirement is unimplemented just because a function does not share the requirement's exact name. Inspect route handlers, conditionals, loops, returns, and exception handlers.
4. Distinguish missing evidence (`NO_IMPLEMENTATION_EVIDENCE_FOUND`) from confirmed missing functionality.
5. Produce one mapping entry for EVERY supplied requirement using one of these exact statuses:
   - IMPLEMENTATION_EVIDENCE_FOUND: Concrete code paths, validations, or handlers directly implement the requirement and criteria.
   - PARTIAL_IMPLEMENTATION_EVIDENCE: Some related logic exists, but conditions, edge cases, or acceptance criteria appear incomplete or unverified.
   - NO_IMPLEMENTATION_EVIDENCE_FOUND: No matching implementation evidence was observed in the submitted Python files.
   - REQUIRES_MANUAL_REVIEW: Ambiguous or indirect control flow requires human inspection.
6. When `parity_status` is `NO_IMPLEMENTATION_EVIDENCE_FOUND`, set `related_source_file` to `"None"`, `related_symbol` to `"None"`, and `relevant_line_numbers` to `"N/A"`.
7. Assign `confidence_level` (`High`, `Medium`, or `Low`) and explain reasoning strictly in terms of observed AST structures and line numbers.

Return valid JSON conforming strictly to the response schema.
""".strip()


class CodeParityValidationError(ValueError):
    """Raised when parity inputs or grounded evidence validation fail."""


def build_ast_summary_payload(parsed_files: list[ParsedSourceFile]) -> list[dict[str, object]]:
    """Produce compact serializable AST statistics per analyzed file."""
    return [
        {
            "file_path": f.file_path,
            "line_count": f.line_count,
            "classes": len(f.classes),
            "functions": len(f.functions),
            "methods": len(f.methods),
            "imports": len(f.imports),
            "conditionals": len(f.conditionals),
            "loops": len(f.loops),
            "returns": len(f.returns),
            "exception_handlers": len(f.exception_handlers),
        }
        for f in parsed_files
    ]


def format_parity_prompt(
    requirements: list[SavedRequirement],
    criteria: list[AcceptanceCriterionRecord],
    parsed_files: list[ParsedSourceFile],
) -> str:
    """Assemble requirements, acceptance criteria, and grounded AST evidence for Gemini."""
    crit_by_req: dict[str, list[AcceptanceCriterionRecord]] = {}
    for item in criteria:
        crit_by_req.setdefault(item.requirement_id.lower(), []).append(item)

    req_blocks: list[str] = []
    for req in requirements:
        linked_crits = crit_by_req.get(req.requirement_id.lower(), [])
        crit_lines = (
            "\n".join(
                f"  * {c.criterion_id} ({c.scenario_type}, {c.priority}): {c.title} -> {c.expected_outcome}"
                for c in linked_crits
            )
            if linked_crits
            else "  * No saved acceptance criteria linked yet."
        )
        req_blocks.append(
            f"### {req.requirement_id}: {req.title}\n"
            f"- Description: {req.requirement_description}\n"
            f"- Category: {req.requirement_category}\n"
            f"- Acceptance Criteria:\n{crit_lines}"
        )

    code_blocks: list[str] = []
    for pf in parsed_files:
        cls_str = ", ".join(f"{c.name} (L{c.start_line}-L{c.end_line})" for c in pf.classes) or "None"
        fn_str = (
            ", ".join(
                f"{fn.name}({', '.join(fn.arguments)}) L{fn.start_line}-L{fn.end_line}"
                for fn in pf.functions
            )
            or "None"
        )
        method_str = (
            ", ".join(
                f"{m.qualified_name}({', '.join(m.arguments)}) L{m.start_line}-L{m.end_line}"
                for m in pf.methods
            )
            or "None"
        )
        all_lines = pf.source_code.splitlines()
        excerpt_limit = 400
        numbered_lines = "\n".join(
            f"{idx}: {line}"
            for idx, line in enumerate(all_lines[:excerpt_limit], start=1)
        )
        if len(all_lines) > excerpt_limit:
            numbered_lines += (
                f"\n# [TRUNCATED: showing lines 1-{excerpt_limit} of {len(all_lines)}; "
                "check AST metadata above or mark REQUIRES_MANUAL_REVIEW if needed]"
            )
        code_blocks.append(
            f"### File: {pf.file_path} ({pf.line_count} lines)\n"
            f"- Imports: {', '.join(pf.imports[:15]) or 'None'}\n"
            f"- Classes: {cls_str}\n"
            f"- Functions: {fn_str}\n"
            f"- Methods: {method_str}\n"
            f"- Conditionals (sample): {'; '.join(pf.conditionals[:15]) or 'None'}\n"
            f"- Loops (sample): {'; '.join(pf.loops[:10]) or 'None'}\n"
            f"- Exception Handlers (sample): {'; '.join(pf.exception_handlers[:10]) or 'None'}\n"
            f"- Numbered Source Excerpt:\n```python\n{numbered_lines}\n```"
        )

    return (
        "## Approved Requirements & Acceptance Criteria\n\n"
        + "\n\n".join(req_blocks)
        + "\n\n## Extracted Python AST & Source Evidence\n\n"
        + "\n\n".join(code_blocks)
    )


def validate_parity_mappings(
    mappings: list[ParityMappingItem],
    valid_requirement_ids: set[str],
    valid_file_paths: set[str],
) -> list[ParityMappingItem]:
    """Ensure every mapping references valid requirements and grounded source files."""
    if not mappings:
        raise CodeParityValidationError("No parity mapping findings were returned.")

    req_lower = {rid.strip().lower() for rid in valid_requirement_ids if rid.strip()}
    file_set = {fp.strip() for fp in valid_file_paths if fp.strip()}
    seen_reqs: set[str] = set()
    validated: list[ParityMappingItem] = []

    for item in mappings:
        req_key = item.requirement_id.strip().lower()
        if req_key not in req_lower:
            raise CodeParityValidationError(
                f"Parity finding references unknown or unapproved Requirement ID '{item.requirement_id}'."
            )

        file_ref = item.related_source_file.strip()
        if file_ref and file_ref.lower() not in ("none", "n/a") and file_ref not in file_set:
            raise CodeParityValidationError(
                f"Parity finding for '{item.requirement_id}' cites ungrounded file '{file_ref}' "
                "not present in the analyzed source files."
            )

        if req_key in seen_reqs:
            continue
        seen_reqs.add(req_key)
        validated.append(item)

    return validated


class CodeParityService(BaseGeminiService):
    """Maps approved requirements & criteria to static Python AST evidence via Gemini."""

    def analyze_code_parity(
        self,
        approved_requirements: list[SavedRequirement],
        approved_criteria: list[AcceptanceCriterionRecord],
        parsed_files: list[ParsedSourceFile],
    ) -> CodeParityResponse:
        checked_reqs = ensure_approved_requirements(approved_requirements)
        if not parsed_files:
            raise CodeParityValidationError("No parsed Python files provided for parity analysis.")

        prompt = format_parity_prompt(checked_reqs, approved_criteria, parsed_files)
        raw = self.generate_structured(
            prompt=prompt,
            system_instruction=CODE_PARITY_SYSTEM_INSTRUCTION,
            response_schema=CodeParityResponse,
        )

        validated = validate_parity_mappings(
            raw.mappings,
            valid_requirement_ids={r.requirement_id for r in checked_reqs},
            valid_file_paths={f.file_path for f in parsed_files},
        )
        return CodeParityResponse(summary=raw.summary, mappings=validated)
