"""T8: deterministic execution-result classification and explainable failure diagnosis.

Everything in this module is rule-based and reproducible: the same input always
produces the same diagnosis. Root-cause statements are always phrased as a
hypothesis ("Suspected: ...") and are never presented as confirmed facts.
AI-assisted diagnosis (when present) is stored separately in the ai_diagnosis
column and must be labelled as an unverified AI hypothesis by the UI.
"""

from dataclasses import dataclass, field
import re

from src.models.schemas import TestExecutionStatus


# pytest exit codes: 0 ok, 1 tests failed, 2 interrupted, 3 internal error,
# 4 usage error, 5 no tests collected.
_PASSED_SUMMARY = re.compile(r"^\d+ passed", re.IGNORECASE | re.MULTILINE)
_SKIPPED_SUMMARY = re.compile(r"^\d+ skipped", re.IGNORECASE | re.MULTILINE)
_NO_TESTS_RAN = re.compile(r"no tests ran", re.IGNORECASE)

# Failure categories and the keywords that map to them (checked in order).
_CATEGORY_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("Timeout", ("timeout", "timed out", "timeouterror")),
    ("Element Not Found", ("waiting for locator", "element.handle", "not found", "no element")),
    ("Assertion Mismatch", ("assertionerror", "expected:", "received:", "assert")),
    ("Network / Navigation", ("net::err", "err_connection", "err_name_not_resolved", "navigation")),
    ("Script Error", ("syntaxerror", "importerror", "nameerror", "typeerror", "indentationerror")),
    ("Infrastructure Error", ("browser", "chromium", "playwright install", "executable doesn't exist")),
]

_FAILED_TEST_HEADER = re.compile(r"_+ (?P<name>test_\S+) _+")
_FRAME_SOURCE_LINE = re.compile(r"^\s*>\s*(?P<line>.+)$", re.MULTILINE)
_EXPECTED_LINE = re.compile(r"^\s*Expected:\s*(?P<value>.+)$", re.IGNORECASE | re.MULTILINE)
_RECEIVED_LINE = re.compile(r"^\s*Received:\s*(?P<value>.+)$", re.IGNORECASE | re.MULTILINE)
_ASSERT_LINE = re.compile(r"^\s*E\s+(?P<line>assert.+)$", re.IGNORECASE | re.MULTILINE)
_GOTO_STEP = re.compile(r"(page\.goto\([^)]*\))")
_EXPECT_STEP = re.compile(r"expect\([^)]*to_have_\w+\([^)]*\)|expect\([^)]*to_be\w+\(\)")

# Recommended corrective action per failure category.
_RECOMMENDED_ACTIONS: dict[str, str] = {
    "Assertion Mismatch": (
        "Compare the Expected and Received values, then correct either the application "
        "behaviour or the assertion's expected text before re-running the test."
    ),
    "Timeout": (
        "Check whether the element or navigation target responds at all; if it does, "
        "extend the wait condition or make the assertion target more specific."
    ),
    "Element Not Found": (
        "Verify the selector exists on the rendered page (view page source) and that the "
        "step runs after the element is actually mounted."
    ),
    "Network / Navigation": (
        "Confirm the target URL is reachable (server running, correct port) and the route exists."
    ),
    "Script Error": (
        "Fix the generated script (syntax/imports/names); re-generate the test if the defect "
        "came from synthesis."
    ),
    "Infrastructure Error": (
        "Verify Playwright browsers are installed (`playwright install chromium`) and the "
        "runner environment is healthy."
    ),
    "Skipped": (
        "Review why the test was skipped (unmet precondition or collection issue) and "
        "re-enable it once the precondition holds."
    ),
    "Unknown": (
        "Inspect the full stack trace and runner output below, then re-run the test with "
        "verbose output for a clearer signal."
    ),
}

# Root-cause hypotheses per failure category. Deterministic; always phrased as suspicion.
_ROOT_CAUSE_HYPOTHESES: dict[str, str] = {
    "Assertion Mismatch": (
        "Suspected: the implemented behaviour no longer matches the expected text/value in "
        "this assertion (regression, or the expectation itself is outdated)."
    ),
    "Timeout": (
        "Suspected: the awaited element or navigation did not complete within the time limit — "
        "either the app is slow/unresponsive or the wait targets the wrong condition."
    ),
    "Element Not Found": (
        "Suspected: the selector for the failed step does not match the rendered DOM "
        "(element missing, renamed, or rendered after the check ran)."
    ),
    "Network / Navigation": (
        "Suspected: the request to the target URL failed (server down, wrong port, or DNS)."
    ),
    "Script Error": (
        "Suspected: a defect in the test script itself (invalid syntax, missing import, or "
        "undefined name), not in the application under test."
    ),
    "Infrastructure Error": (
        "Suspected: the local browser/runtime environment is misconfigured, not an application defect."
    ),
    "Skipped": "Suspected: a test precondition was unmet or the test was never collected.",
    "Unknown": "Suspected: an unidentified failure — manual inspection of the trace is required.",
}


@dataclass(frozen=True)
class ExecutionDiagnosis:
    """Structured, deterministic failure details for one execution result."""

    failure_category: str = ""
    error_message: str = ""
    stack_trace: str = ""
    failed_step: str = ""
    expected_result: str = ""
    actual_result: str = ""
    observed_evidence: str = ""
    likely_root_cause: str = ""
    recommended_action: str = ""
    diagnosis_source: str = field(default="deterministic")


def classify_execution_status(
    returncode: int,
    combined_output: str,
    timed_out: bool = False,
) -> TestExecutionStatus:
    """Map a pytest subprocess result to Passed / Failed / Error / Timeout / Skipped.

    - returncode 0 with a "N skipped" summary line and no passed line → Skipped.
    - returncode 5 (no tests collected) → Skipped.
    - returncode 1 (test failures) → Failed.
    - any other non-zero returncode → Error.
    """
    if timed_out:
        return "Timeout"
    if returncode == 0:
        if _NO_TESTS_RAN.search(combined_output) or _SKIPPED_SUMMARY.search(combined_output):
            if not _PASSED_SUMMARY.search(combined_output):
                return "Skipped"
        return "Passed"
    if returncode == 1:
        return "Failed"
    if returncode == 5:
        return "Skipped"
    return "Error"


def _categorize(text: str) -> str:
    lowered = text.lower()
    for category, keywords in _CATEGORY_RULES:
        if any(keyword in lowered for keyword in keywords):
            return category
    return "Unknown"


def _extract_stack_trace(combined: str) -> str:
    """Return the last traceback block (pytest ``--tb=short`` style) from the output."""
    blocks = re.split(r"_{10,}", combined)
    # Keep blocks that look like tracebacks (contain a source frame ">").
    for block in reversed(blocks):
        if _FRAME_SOURCE_LINE.search(block):
            return block.strip()[:4000]
    tail = combined.strip()
    return tail[-2000:] if tail else ""


def _extract_failed_step(stack_trace: str) -> str:
    """Return the last source frame line from the traceback (the step that failed)."""
    matches = _FRAME_SOURCE_LINE.findall(stack_trace)
    for candidate in reversed(matches):
        line = candidate.strip()
        if _GOTO_STEP.search(line) or _EXPECT_STEP.search(line) or "page." in line:
            return line[:500]
    return matches[-1].strip()[:500] if matches else ""


def _extract_expected_actual(stack_trace: str, error_message: str) -> tuple[str, str]:
    """Extract Expected / Received (or assert) values from Playwright/pytest output."""
    expected = ""
    actual = ""
    for source in (stack_trace, error_message):
        m = _EXPECTED_LINE.search(source)
        if m and not expected:
            expected = m.group("value").strip()
        m = _RECEIVED_LINE.search(source)
        if m and not actual:
            actual = m.group("value").strip()
    if not expected:
        m = _ASSERT_LINE.search(stack_trace)
        if m:
            expected = m.group("line").strip()
    return expected[:1000], actual[:1000]


def diagnose_failure(
    execution_status: TestExecutionStatus,
    error_message: str,
    stdout_summary: str = "",
) -> ExecutionDiagnosis:
    """Produce a deterministic, explainable diagnosis for a non-passed execution.

    Observed evidence (status, message, extracted trace/values) is kept strictly
    separate from the root-cause hypothesis, which is always prefixed with
    "Suspected:" and is never presented as confirmed fact.
    """
    combined = "\n".join(part for part in (error_message, stdout_summary) if part).strip()
    if execution_status == "Passed":
        return ExecutionDiagnosis(diagnosis_source="none")

    if execution_status == "Skipped":
        category = "Skipped"
        stack_trace = ""
    elif execution_status == "Timeout":
        category = "Timeout"
        stack_trace = _extract_stack_trace(combined)
    else:
        category = _categorize(combined)
        stack_trace = _extract_stack_trace(combined)

    failed_step = _extract_failed_step(stack_trace)
    expected, actual = _extract_expected_actual(stack_trace, error_message)

    evidence_parts = [
        f"Status: {execution_status}",
        f"Failure category: {category} (deterministic classification from runner output)",
    ]
    if failed_step:
        evidence_parts.append(f"Failed step: {failed_step}")
    if expected or actual:
        evidence_parts.append(f"Expected: {expected or '(not captured)'}")
        evidence_parts.append(f"Received/Actual: {actual or '(not captured)'}")

    return ExecutionDiagnosis(
        failure_category=category,
        error_message=(error_message or "").strip()[:2000],
        stack_trace=stack_trace,
        failed_step=failed_step,
        expected_result=expected,
        actual_result=actual,
        observed_evidence="\n".join(evidence_parts),
        likely_root_cause=_ROOT_CAUSE_HYPOTHESES[category],
        recommended_action=_RECOMMENDED_ACTIONS[category],
        diagnosis_source="deterministic",
    )


def label_ai_diagnosis(ai_diagnosis: str) -> str:
    """Prefix AI-generated diagnosis text so it can never be mistaken for verified fact."""
    cleaned = (ai_diagnosis or "").strip()
    if not cleaned:
        return ""
    return f"AI-Generated Hypothesis (not verified): {cleaned}"
