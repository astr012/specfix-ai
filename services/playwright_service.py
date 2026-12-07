"""Playwright E2E test synthesis (Gemini) and isolated Pytest execution runner."""

from dataclasses import dataclass
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlparse

from sample_app.auth_app import SampleAuthServer
from services.execution_diagnosis_service import (
    classify_execution_status,
    diagnose_failure,
)
from services.gemini_service import BaseGeminiService
from services.playwright_validator import (
    ALLOWED_HOSTS,
    PlaywrightValidationError,
    ensure_approved_scenarios,
    validate_generated_playwright_tests,
    validate_playwright_script,
)
from src.config import DEFAULT_DB_PATH, DEFAULT_PLAYWRIGHT_TIMEOUT_SECONDS
from src.database.repository import save_test_execution_result
from src.models.schemas import (
    GherkinScenarioRecord,
    PlaywrightGenerationResponse,
    PlaywrightTestRecord,
    TestExecutionRecord,
    TestExecutionStatus,
)

PLAYWRIGHT_SYSTEM_INSTRUCTION = """
You are a senior QA automation engineer specializing in Playwright Python and Pytest for SpecFix AI.
Convert the approved Gherkin BDD scenarios into executable Playwright Pytest scripts targeting the SpecFix Sample Authentication Web App.

Sample Application Contract (available at pytest fixture `base_url`):
- GET {base_url}/login:
  - Email input: `#email`
  - Password input: `#password`
  - Submit button: `#login-button` ("Sign In")
  - Validation/auth error banner: `#error-message`
  - Logout info banner: `#info-message`
- Deterministic valid accounts:
  - `alice@specfix.dev` / `SpecFix@2026` (redirects to `{base_url}/dashboard` with `#welcome-heading` = "Welcome, Alice")
  - `admin@specfix.dev` / `Admin@2026` (redirects to `{base_url}/dashboard` with `#welcome-heading` = "Welcome, Admin")
- Validation & error messages on `/login`:
  - Empty email -> "Email is required."
  - Invalid email format -> "Enter a valid email address."
  - Empty password -> "Password is required."
  - Short password (<6 chars) -> "Password must be at least 6 characters."
  - Wrong credentials -> "Invalid email or password."
- GET {base_url}/dashboard:
  - `#welcome-heading`, `#user-email`, and `#logout-button` ("Log Out") which redirects back to `/login?logged_out=1` showing "You have been logged out." in `#info-message`.

Script Rules:
1. Only import from `re`, `pytest`, or `playwright.sync_api` (e.g., `from playwright.sync_api import Page, expect`).
2. Define test functions using signature `def test_<name>(page: Page, base_url: str) -> None:`.
3. Use `page.goto(f"{base_url}/login")` and Python Playwright snake_case assertions ONLY:
   - `expect(page).to_have_url(...)` (NEVER `toHaveURL`)
   - `expect(locator).to_have_text(...)` (NEVER `toHaveText`)
   - `expect(locator).to_contain_text(...)` (NEVER `toContainText`)
   - `expect(locator).to_be_visible()` (NEVER `toBeVisible`)
4. Never use JavaScript/TypeScript camelCase Playwright methods, `os`, `subprocess`, `open()`, `eval()`, `exec()`, or external URLs.
5. Link every test verbatim to its `requirement_id`, `criterion_id`, and `scenario_id`, and give it a unique `test_id` (e.g., `E2E-001`).

Return valid JSON conforming strictly to the response schema.
""".strip()

_SENSITIVE_ENV_KEYS = frozenset(
    {
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
    }
)


def _format_scenarios_for_playwright(scenarios: list[GherkinScenarioRecord]) -> str:
    blocks: list[str] = []
    for scn in scenarios:
        blocks.append(
            f"### {scn.scenario_id} [Requirement: {scn.requirement_id} | Criterion: {scn.criterion_id}]\n"
            f"- Feature: {scn.feature_title}\n"
            f"- Title: {scn.scenario_title}\n"
            f"- Category: {scn.test_category} ({scn.scenario_type})\n"
            f"```gherkin\n{scn.gherkin_text}\n```"
        )
    return "\n\n".join(blocks)


@dataclass(frozen=True)
class ExecutionOutcome:
    """Raw outcome returned by running one Playwright script in isolation."""

    status: TestExecutionStatus
    duration_ms: int
    error_message: str
    stdout_summary: str
    target_url: str


class PlaywrightGeneratorService(BaseGeminiService):
    """Generates validated Playwright Python tests from approved Gherkin scenarios."""

    def generate_tests(
        self,
        approved_scenarios: list[GherkinScenarioRecord],
    ) -> PlaywrightGenerationResponse:
        checked = ensure_approved_scenarios(approved_scenarios)
        formatted = _format_scenarios_for_playwright(checked)
        prompt = (
            "Generate executable Playwright Python pytest tests for these approved Gherkin scenarios:\n\n"
            f"{formatted}"
        )

        raw = self.generate_structured(
            prompt=prompt,
            system_instruction=PLAYWRIGHT_SYSTEM_INSTRUCTION,
            response_schema=PlaywrightGenerationResponse,
        )

        valid_req_ids = {s.requirement_id for s in checked}
        valid_crit_ids = {s.criterion_id for s in checked}
        valid_scn_ids = {s.scenario_id for s in checked}
        validated_tests = validate_generated_playwright_tests(
            raw.tests,
            valid_requirement_ids=valid_req_ids,
            valid_criterion_ids=valid_crit_ids,
            valid_scenario_ids=valid_scn_ids,
        )
        return PlaywrightGenerationResponse(
            summary=raw.summary,
            tests=validated_tests,
        )


def _build_sanitized_env() -> dict[str, str]:
    """Copy environment variables while stripping API keys and secrets."""
    return {
        key: val
        for key, val in os.environ.items()
        if key.upper() not in _SENSITIVE_ENV_KEYS
    }


def _validate_target_url(target_url: str) -> str:
    parsed = urlparse(target_url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or host not in ALLOWED_HOSTS:
        raise PlaywrightValidationError(
            f"Target URL '{target_url}' is not permitted. Only localhost or 127.0.0.1 is allowed."
        )
    return target_url.rstrip("/")


class PlaywrightTestRunner:
    """Executes validated Playwright Python scripts in an isolated temporary workspace."""

    def __init__(self, timeout_seconds: int = DEFAULT_PLAYWRIGHT_TIMEOUT_SECONDS) -> None:
        self.timeout_seconds = max(1, int(timeout_seconds))

    def execute_script_isolated(
        self,
        script_code: str,
        target_url: str,
    ) -> ExecutionOutcome:
        """Validate and execute a single Playwright pytest script against an approved local URL."""
        clean_url = _validate_target_url(target_url)
        violations = validate_playwright_script(script_code)
        if violations:
            return ExecutionOutcome(
                status="Error",
                duration_ms=0,
                error_message="; ".join(violations),
                stdout_summary="Blocked before execution by AST security/syntax validator.",
                target_url=clean_url,
            )

        start = time.monotonic()
        with tempfile.TemporaryDirectory(
            prefix="specfix_pw_",
            ignore_cleanup_errors=True,
        ) as tmp_dir:
            test_file = Path(tmp_dir) / "test_e2e_generated.py"
            test_file.write_text(script_code, encoding="utf-8")

            cmd = [
                sys.executable,
                "-m",
                "pytest",
                str(test_file),
                f"--base-url={clean_url}",
                "--browser=chromium",
                "-q",
                "--tb=short",
                "--no-header",
            ]

            try:
                completed = subprocess.run(
                    cmd,
                    cwd=tmp_dir,
                    env=_build_sanitized_env(),
                    capture_output=True,
                    text=True,
                    timeout=self.timeout_seconds,
                    check=False,
                )
            except subprocess.TimeoutExpired as exc:
                duration_ms = int((time.monotonic() - start) * 1000)
                partial_out = ((exc.stdout or "") + "\n" + (exc.stderr or "")).strip()
                return ExecutionOutcome(
                    status="Timeout",
                    duration_ms=duration_ms,
                    error_message=f"Execution timed out after {self.timeout_seconds}s.",
                    stdout_summary=partial_out[:1500],
                    target_url=clean_url,
                )

        duration_ms = int((time.monotonic() - start) * 1000)
        combined_output = "\n".join(
            part for part in (completed.stdout.strip(), completed.stderr.strip()) if part
        ).strip()

        status = classify_execution_status(
            completed.returncode,
            combined_output,
        )
        if status == "Passed":
            return ExecutionOutcome(
                status="Passed",
                duration_ms=duration_ms,
                error_message="",
                stdout_summary=combined_output[:2000],
                target_url=clean_url,
            )

        error_text = (
            combined_output[-1500:]
            if combined_output
            else f"Pytest exited with code {completed.returncode}."
        )
        if status == "Skipped":
            error_text = (
                "Test was skipped or no tests were collected by the pytest runner."
                if "no tests ran" in combined_output.lower()
                else "Test skipped by the pytest runner."
            )
        return ExecutionOutcome(
            status=status,
            duration_ms=duration_ms,
            error_message=error_text,
            stdout_summary=combined_output[:2000],
            target_url=clean_url,
        )

    @staticmethod
    def _persist_execution(
        test: PlaywrightTestRecord,
        outcome: ExecutionOutcome,
        db_path: Path,
    ) -> TestExecutionRecord:
        """Persist one execution outcome with T8 deterministic failure enrichment."""
        diagnosis = diagnose_failure(
            outcome.status,
            outcome.error_message,
            outcome.stdout_summary,
        )
        return save_test_execution_result(
            project_id=test.project_id,
            playwright_test_db_id=test.id,
            test_id=test.test_id,
            requirement_id=test.requirement_id,
            scenario_id=test.scenario_id,
            execution_status=outcome.status,
            duration_ms=outcome.duration_ms,
            error_message=outcome.error_message,
            stdout_summary=outcome.stdout_summary,
            target_url=outcome.target_url,
            expected_result=diagnosis.expected_result,
            actual_result=diagnosis.actual_result,
            relevant_assertion=diagnosis.failed_step,
            failure_category=diagnosis.failure_category,
            stack_trace=diagnosis.stack_trace,
            failed_step=diagnosis.failed_step,
            likely_root_cause=diagnosis.likely_root_cause,
            recommended_action=diagnosis.recommended_action,
            db_path=db_path,
        )

    def run_approved_tests(
        self,
        tests: list[PlaywrightTestRecord],
        db_path: Path = DEFAULT_DB_PATH,
        target_url: str | None = None,
    ) -> list[TestExecutionRecord]:
        """Run approved Playwright tests against the sample auth server and persist results."""
        if not tests:
            raise PlaywrightValidationError("Select at least one approved Playwright test to execute.")

        unapproved = [t.test_id for t in tests if t.status != "Approved"]
        if unapproved:
            raise PlaywrightValidationError(
                f"Only Approved tests can be executed. Unapproved: {', '.join(unapproved)}."
            )

        results: list[TestExecutionRecord] = []

        if target_url:
            clean_url = _validate_target_url(target_url)
            for test in tests:
                outcome = self.execute_script_isolated(test.script_code, clean_url)
                results.append(self._persist_execution(test, outcome, db_path))
            return results

        with SampleAuthServer() as server:
            for test in tests:
                outcome = self.execute_script_isolated(test.script_code, server.base_url)
                results.append(self._persist_execution(test, outcome, db_path))

        return results
