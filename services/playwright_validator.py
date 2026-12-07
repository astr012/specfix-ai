"""AST security and structure validator for generated Playwright Python tests."""

import ast
import re
from urllib.parse import urlparse

from src.models.schemas import GeneratedPlaywrightTest, GherkinScenarioRecord

ALLOWED_IMPORT_PREFIXES = (
    "playwright",
    "pytest",
    "re",
)

FORBIDDEN_CALL_NAMES = frozenset(
    {
        "eval",
        "exec",
        "compile",
        "__import__",
        "open",
        "input",
        "breakpoint",
    }
)

FORBIDDEN_ATTRIBUTES = frozenset(
    {
        "system",
        "popen",
        "spawn",
        "execv",
        "execl",
        "rmtree",
        "unlink",
        "remove",
    }
)

CAMELCASE_PLAYWRIGHT_SUGGESTIONS: dict[str, str] = {
    "toHaveText": "to_have_text",
    "toContainText": "to_contain_text",
    "toHaveURL": "to_have_url",
    "toHaveTitle": "to_have_title",
    "toBeVisible": "to_be_visible",
    "toBeHidden": "to_be_hidden",
    "toHaveValue": "to_have_value",
    "toBeEnabled": "to_be_enabled",
    "toBeDisabled": "to_be_disabled",
}

URL_REGEX = re.compile(r"https?://[^\s'\"`]+", re.IGNORECASE)
ALLOWED_HOSTS = frozenset({"127.0.0.1", "localhost"})


class PlaywrightValidationError(ValueError):
    """Raised when a generated or edited Playwright script fails safety or structure checks."""


def ensure_approved_scenarios(
    scenarios: list[GherkinScenarioRecord],
) -> list[GherkinScenarioRecord]:
    """Ensure only non-empty Approved Gherkin scenarios are converted into Playwright scripts."""
    if not scenarios:
        raise PlaywrightValidationError(
            "Select at least one approved Gherkin scenario before generating Playwright tests."
        )
    unapproved = [scn.scenario_id for scn in scenarios if scn.status != "Approved"]
    if unapproved:
        raise PlaywrightValidationError(
            f"Unapproved Gherkin scenario(s) cannot be processed: {', '.join(unapproved)}."
        )
    return scenarios


def validate_playwright_script(script_code: str) -> list[str]:
    """Validate syntax, allowed imports, assertions, and target host safety."""
    cleaned = (script_code or "").strip()
    if not cleaned:
        return ["Playwright script cannot be empty."]

    try:
        tree = ast.parse(cleaned)
    except SyntaxError as exc:
        return [f"Python syntax error at line {exc.lineno}: {exc.msg}"]

    violations: list[str] = []
    has_test_func = False
    has_assertion = False

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root_pkg = alias.name.split(".")[0]
                if root_pkg not in ALLOWED_IMPORT_PREFIXES:
                    violations.append(f"Disallowed import '{alias.name}'.")

        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            root_pkg = module.split(".")[0]
            if root_pkg not in ALLOWED_IMPORT_PREFIXES:
                violations.append(f"Disallowed import from '{module}'.")

        elif isinstance(node, ast.FunctionDef) and node.name.startswith("test_"):
            has_test_func = True

        elif isinstance(node, ast.Assert):
            has_assertion = True

        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                if node.func.id in FORBIDDEN_CALL_NAMES:
                    violations.append(f"Disallowed function call '{node.func.id}()'.")
                if node.func.id == "expect":
                    has_assertion = True
            elif isinstance(node.func, ast.Attribute):
                if node.func.attr in FORBIDDEN_ATTRIBUTES:
                    violations.append(f"Disallowed attribute call '.{node.func.attr}()'.")
                elif node.func.attr in CAMELCASE_PLAYWRIGHT_SUGGESTIONS:
                    snake = CAMELCASE_PLAYWRIGHT_SUGGESTIONS[node.func.attr]
                    violations.append(
                        f"Invalid Python Playwright assertion '.{node.func.attr}()'. Use snake_case '.{snake}()'."
                    )

        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            for match in URL_REGEX.findall(node.value):
                parsed = urlparse(match)
                host = (parsed.hostname or "").lower()
                if host not in ALLOWED_HOSTS:
                    violations.append(
                        f"Disallowed external target URL '{match}'. Only localhost/127.0.0.1 is allowed."
                    )

    if not has_test_func:
        violations.append("Script must define at least one 'def test_...(page, base_url):' function.")
    if not has_assertion:
        violations.append("Script must include at least one 'assert' or 'expect(...)' assertion.")

    return violations


def validate_generated_playwright_tests(
    tests: list[GeneratedPlaywrightTest],
    valid_requirement_ids: set[str],
    valid_criterion_ids: set[str],
    valid_scenario_ids: set[str],
) -> list[GeneratedPlaywrightTest]:
    """Validate traceability IDs and static safety for all generated Playwright tests."""
    if not tests:
        raise PlaywrightValidationError("No Playwright tests were generated.")

    req_lower = {rid.strip().lower() for rid in valid_requirement_ids if rid.strip()}
    crit_lower = {cid.strip().lower() for cid in valid_criterion_ids if cid.strip()}
    scn_lower = {sid.strip().lower() for sid in valid_scenario_ids if sid.strip()}

    validated: list[GeneratedPlaywrightTest] = []
    seen_ids: set[str] = set()

    for test in tests:
        if test.requirement_id.strip().lower() not in req_lower:
            raise PlaywrightValidationError(
                f"Test '{test.test_id}' references unknown Requirement ID '{test.requirement_id}'."
            )
        if test.criterion_id.strip().lower() not in crit_lower:
            raise PlaywrightValidationError(
                f"Test '{test.test_id}' references unknown Criterion ID '{test.criterion_id}'."
            )
        if test.scenario_id.strip().lower() not in scn_lower:
            raise PlaywrightValidationError(
                f"Test '{test.test_id}' references unknown Scenario ID '{test.scenario_id}'."
            )

        script_errors = validate_playwright_script(test.script_code)
        if script_errors:
            raise PlaywrightValidationError(
                f"Test '{test.test_id}' failed security/syntax validation: {'; '.join(script_errors)}"
            )

        tid_key = test.test_id.strip().lower()
        if tid_key in seen_ids:
            continue
        seen_ids.add(tid_key)
        validated.append(test)

    if not validated:
        raise PlaywrightValidationError("All generated Playwright tests were duplicates or invalid.")
    return validated
