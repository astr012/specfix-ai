"""T8: execution result classification, failure enrichment, diagnosis, persistence, and traceability.

Covers:
- classify_execution_status: Passed / Failed / Error / Timeout / Skipped.
- diagnose_failure: deterministic category, failed step, expected vs actual,
  root-cause hypothesis (never confirmed fact), recommended action.
- Persistence: T8 fields round-trip through save_test_execution_result.
- Legacy rows: records written before T8 default safely.
- Traceability: requirement / scenario / playwright test links preserved.
- AI diagnosis labelling: unverified AI text can never masquerade as fact.
"""

from pathlib import Path
from types import SimpleNamespace
import sqlite3

import src.database.connection as connection
import src.database.repository as repository
from src.database.test_cases_repo import _row_to_execution_result
from services.execution_diagnosis_service import (
    ExecutionDiagnosis,
    classify_execution_status,
    diagnose_failure,
    label_ai_diagnosis,
)
from services.playwright_service import ExecutionOutcome, PlaywrightTestRunner
from src.models.schemas import ProjectCreate


# ---------------------------------------------------------------------------
# 1. Result classification
# ---------------------------------------------------------------------------

def test_classification_passed_failed_error() -> None:
    assert classify_execution_status(0, "3 passed in 2.10s") == "Passed"
    assert classify_execution_status(1, "1 failed in 1.00s") == "Failed"
    assert classify_execution_status(2, "interrupted") == "Error"
    assert classify_execution_status(3, "internal error") == "Error"
    assert classify_execution_status(4, "usage error") == "Error"


def test_classification_timeout() -> None:
    assert classify_execution_status(0, "anything", timed_out=True) == "Timeout"
    assert classify_execution_status(1, "anything", timed_out=True) == "Timeout"


def test_classification_skipped() -> None:
    # rc 0, only skipped tests
    assert classify_execution_status(0, "1 skipped in 0.30s") == "Skipped"
    # rc 5: no tests collected
    assert classify_execution_status(5, "no tests ran in 0.02s") == "Skipped"
    # rc 0 with both passed and skipped counts → still Passed overall
    assert classify_execution_status(0, "2 passed, 1 skipped in 1.00s") == "Passed"


# ---------------------------------------------------------------------------
# 2. Failure enrichment and explainable diagnosis
# ---------------------------------------------------------------------------

TIMEOUT_OUTPUT = """============================= test session starts =============================
collected 1 item

test_e2e_generated.py F                                                   [100%]
================================== FAILURES ===================================
___________________________ test_login_success _______________________________

    def test_login_success(page: Page, base_url: str) -> None:
        page.goto(f"{base_url}/login")
>       expect(page.locator("#error-message")).to_have_text("Invalid email or password.")

playwright/_impl/_errors.py:66: in to_have_text
    raise AssertionError(error_message)
E       AssertionError: Timed out waiting for expect(locator).to_have_text(...)
Expected: 'Invalid email or password.'
Received: ''
=========================== short test summary info ===========================
FAILED test_e2e_generated.py::test_login_success - AssertionError: Timed out
============================== 1 failed in 3.10s ==============================
"""

ASSERTION_OUTPUT = """___________________________ test_welcome_heading ______________________________

    def test_welcome_heading(page: Page, base_url: str) -> None:
        page.goto(f"{base_url}/dashboard")
>       assert page.locator("#welcome-heading").inner_text() == "Welcome, Alice"

E       AssertionError: assert 'Welcome, Admin' == 'Welcome, Alice'
E         - Welcome, Admin
E         + Welcome, Alice
=========================== short test summary info ===========================
FAILED test_e2e_generated.py::test_welcome_heading - AssertionError
"""

SYNTAX_ERROR_OUTPUT = """E   SyntaxError: unexpected indent (test_e2e_generated.py, line 12)
!!!!!!!!!! stopping after 1 failures !!!!!!!!!!
============================== 1 error in 0.05s ===============================
"""


def test_diagnosis_timeout_category_and_expected_actual() -> None:
    diagnosis = diagnose_failure("Failed", TIMEOUT_OUTPUT[-1500:], TIMEOUT_OUTPUT[:800])

    assert diagnosis.failure_category == "Timeout"
    assert "Invalid email or password." in diagnosis.expected_result
    assert diagnosis.failed_step != ""
    assert "expect(" in diagnosis.failed_step
    assert diagnosis.likely_root_cause.startswith("Suspected:")
    assert diagnosis.recommended_action != ""
    assert diagnosis.diagnosis_source == "deterministic"


def test_diagnosis_assertion_mismatch_category() -> None:
    diagnosis = diagnose_failure("Failed", ASSERTION_OUTPUT, ASSERTION_OUTPUT)

    assert diagnosis.failure_category == "Assertion Mismatch"
    assert "Welcome, Alice" in diagnosis.expected_result or "assert" in diagnosis.expected_result
    assert "page.locator" in diagnosis.failed_step
    assert diagnosis.likely_root_cause.startswith("Suspected:")
    assert diagnosis.likely_root_cause != diagnosis.observed_evidence


def test_diagnosis_script_error_category() -> None:
    diagnosis = diagnose_failure("Error", SYNTAX_ERROR_OUTPUT, SYNTAX_ERROR_OUTPUT)

    assert diagnosis.failure_category == "Script Error"
    assert "SyntaxError" in (diagnosis.error_message + diagnosis.stack_trace)


def test_diagnosis_is_deterministic() -> None:
    first = diagnose_failure("Failed", TIMEOUT_OUTPUT[-1500:], TIMEOUT_OUTPUT[:800])
    second = diagnose_failure("Failed", TIMEOUT_OUTPUT[-1500:], TIMEOUT_OUTPUT[:800])
    assert first == second


def test_diagnosis_passed_returns_empty() -> None:
    diagnosis = diagnose_failure("Passed", "", "")
    assert diagnosis == ExecutionDiagnosis(diagnosis_source="none")
    assert diagnosis.failure_category == ""


def test_diagnosis_root_cause_is_hypothesis_not_fact() -> None:
    """Every root-cause string is phrased as a suspicion, never a confirmed fact."""
    for status in ("Failed", "Error", "Timeout", "Skipped"):
        diagnosis = diagnose_failure(status, "assert 1 == 2", "")
        assert diagnosis.likely_root_cause.startswith("Suspected:")
        assert "confirmed" not in diagnosis.likely_root_cause.lower()


def test_ai_diagnosis_labelled() -> None:
    labelled = label_ai_diagnosis("The login route likely rejects the session cookie.")
    assert labelled.startswith("AI-Generated Hypothesis (not verified):")
    assert "session cookie" in labelled
    assert label_ai_diagnosis("") == ""


# ---------------------------------------------------------------------------
# 3. Persistence round trip + traceability
# ---------------------------------------------------------------------------

def _make_project(db_path: Path) -> int:
    project = repository.create_project(
        ProjectCreate(name="T8 Exec Project", description="T8"),
        db_path=db_path,
    )
    return project.id


def test_t8_fields_round_trip_and_traceability(tmp_path: Path) -> None:
    db_path = tmp_path / "t8_round_trip.db"
    connection.init_db(db_path)
    project_id = _make_project(db_path)

    saved = repository.save_test_execution_result(
        project_id=project_id,
        playwright_test_db_id=None,
        test_id="E2E-008",
        requirement_id="REQ-T8-01",
        scenario_id="SCN-T8-01",
        execution_status="Failed",
        duration_ms=3100,
        error_message="AssertionError: Timed out waiting for expect(locator).to_have_text(...)",
        stdout_summary="1 failed in 3.10s",
        target_url="http://127.0.0.1:8600",
        expected_result="'Invalid email or password.'",
        actual_result="''",
        relevant_assertion="expect(page.locator('#error-message')).to_have_text(...)",
        failure_category="Timeout",
        stack_trace="playwright/_impl/_errors.py:66 ...",
        failed_step="expect(page.locator('#error-message')).to_have_text(...)",
        likely_root_cause="Suspected: the awaited element did not complete in time.",
        recommended_action="Check the element responds; extend or retarget the wait.",
        db_path=db_path,
    )

    # Returned record carries the enrichment and full traceability links.
    assert saved.failure_category == "Timeout"
    assert saved.expected_result == "'Invalid email or password.'"
    assert saved.actual_result == "''"
    assert saved.failed_step.startswith("expect(")
    assert saved.likely_root_cause.startswith("Suspected:")
    assert saved.playwright_test_db_id is None
    assert saved.requirement_id == "REQ-T8-01"
    assert saved.scenario_id == "SCN-T8-01"

    history = repository.list_test_execution_results(
        project_id=project_id, db_path=db_path
    )
    assert len(history) == 1
    reloaded = history[0]
    assert reloaded.test_id == "E2E-008"
    assert reloaded.failure_category == "Timeout"
    assert reloaded.stack_trace.startswith("playwright/")
    assert reloaded.likely_root_cause == "Suspected: the awaited element did not complete in time."
    assert reloaded.recommended_action.startswith("Check the element")
    # Traceability survives the reload
    assert reloaded.playwright_test_db_id is None
    assert reloaded.requirement_id == "REQ-T8-01"
    assert reloaded.scenario_id == "SCN-T8-01"
    assert reloaded.project_name == "T8 Exec Project"


def test_runner_persist_enriches_failed_outcome(tmp_path: Path) -> None:
    """The runner's persistence helper attaches a deterministic diagnosis to failures."""
    db_path = tmp_path / "t8_runner.db"
    connection.init_db(db_path)
    project_id = _make_project(db_path)

    # Minimal record-like object exposing the fields _persist_execution needs.
    test_stub = SimpleNamespace(
        project_id=project_id,
        id=None,
        test_id="E2E-T8",
        requirement_id="REQ-T8-02",
        scenario_id="SCN-T8-02",
    )

    outcome = ExecutionOutcome(
        status="Failed",
        duration_ms=2800,
        error_message=TIMEOUT_OUTPUT[-1500:],
        stdout_summary=TIMEOUT_OUTPUT[:1500],
        target_url="http://127.0.0.1:8600",
    )

    persisted = PlaywrightTestRunner._persist_execution(test_stub, outcome, db_path)
    assert persisted.execution_status == "Failed"
    assert persisted.failure_category == "Timeout"
    assert persisted.likely_root_cause.startswith("Suspected:")
    assert persisted.failed_step != ""
    assert persisted.recommended_action != ""


def test_runner_persist_passed_outcome_has_no_diagnosis(tmp_path: Path) -> None:
    db_path = tmp_path / "t8_runner_passed.db"
    connection.init_db(db_path)
    project_id = _make_project(db_path)

    test_stub = SimpleNamespace(
        project_id=project_id,
        id=None,
        test_id="E2E-T8-P",
        requirement_id="REQ-T8-02",
        scenario_id="SCN-T8-02",
    )

    outcome = ExecutionOutcome(
        status="Passed",
        duration_ms=500,
        error_message="",
        stdout_summary="1 passed in 0.50s",
        target_url="http://127.0.0.1:8600",
    )

    persisted = PlaywrightTestRunner._persist_execution(test_stub, outcome, db_path)
    assert persisted.execution_status == "Passed"
    assert persisted.failure_category == ""
    assert persisted.likely_root_cause == ""


# ---------------------------------------------------------------------------
# 4. Legacy records (pre-T8 rows without the new columns)
# ---------------------------------------------------------------------------

def test_legacy_row_defaults_safely(tmp_path: Path) -> None:
    """A legacy row lacking T8 columns maps to a record with empty defaults."""
    legacy_db = tmp_path / "legacy.db"
    conn = sqlite3.connect(legacy_db)
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE test_execution_results (
            id INTEGER PRIMARY KEY,
            project_id INTEGER,
            playwright_test_db_id INTEGER,
            test_id TEXT,
            requirement_id TEXT,
            scenario_id TEXT,
            execution_status TEXT,
            duration_ms INTEGER,
            error_message TEXT,
            stdout_summary TEXT,
            target_url TEXT,
            executed_at TEXT
        )
        """
    )
    conn.execute(
        """
        INSERT INTO test_execution_results VALUES (
            1, 5, 3, 'E2E-LEGACY', 'REQ-OLD', 'SCN-OLD',
            'Failed', 900, 'boom', 'output', 'http://127.0.0.1:8600', '2025-01-01 00:00 UTC'
        )
        """
    )
    conn.commit()
    row = conn.execute(
        "SELECT * FROM test_execution_results WHERE id = 1"
    ).fetchone()
    conn.close()

    record = _row_to_execution_result(row)
    assert record.test_id == "E2E-LEGACY"
    assert record.execution_status == "Failed"
    # T1 fields
    assert record.test_objective == ""
    # T8 fields
    assert record.failure_category == ""
    assert record.stack_trace == ""
    assert record.failed_step == ""
    assert record.likely_root_cause == ""
    assert record.recommended_action == ""
    # Traceability survives
    assert record.requirement_id == "REQ-OLD"
    assert record.scenario_id == "SCN-OLD"
    assert record.playwright_test_db_id == 3


def test_migration_is_idempotent_on_existing_db(tmp_path: Path) -> None:
    """Running init_db twice adds the T8 columns exactly once and keeps data."""
    db_path = tmp_path / "t8_migrate.db"
    connection.init_db(db_path)
    connection.init_db(db_path)  # second run must not raise or duplicate

    conn = sqlite3.connect(db_path)
    columns = [r[1] for r in conn.execute("PRAGMA table_info(test_execution_results)")]
    conn.close()
    for col in (
        "failure_category",
        "stack_trace",
        "failed_step",
        "likely_root_cause",
        "recommended_action",
    ):
        assert columns.count(col) == 1
