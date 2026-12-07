"""Tests for Pydantic validation, SQLite initialization, seeding, and persistence."""

import json
from pathlib import Path
import sqlite3

from pydantic import ValidationError
import pytest

from src.database.connection import init_db, SCHEMA_SQL
from src.database.repository import (
    create_project,
    get_dashboard_metrics,
    list_projects,
    list_recent_activity,
    save_ambiguity_issues,
    save_requirements,
    save_test_execution_result,
)
from src.database.seed import seed_sample_data
from src.database.requirements_repo import _row_to_saved_requirement
from src.database.ambiguity_repo import _row_to_ambiguity_issue
from src.database.test_cases_repo import _row_to_execution_result
from src.models.schemas import (
    AmbiguityIssueCreate,
    ProjectCreate,
    ProjectReportSummary,
    RequirementIntelligenceItem,
    RequirementTraceabilityRow,
    SavedRequirementCreate,
    TestExecutionRecord,
)


def test_init_and_idempotent_seeding(tmp_path: Path) -> None:
    db_path = tmp_path / "test_specfix.db"
    init_db(db_path)

    first_seed = seed_sample_data(db_path)
    second_seed = seed_sample_data(db_path)

    assert first_seed is True
    assert second_seed is False

    projects = list_projects(db_path=db_path)
    assert len(projects) == 3
    assert all(p.is_sample for p in projects)

    activities = list_recent_activity(db_path=db_path)
    assert len(activities) == 4
    assert all(a.is_sample for a in activities)


def test_create_project_persists_and_updates_metrics(tmp_path: Path) -> None:
    db_path = tmp_path / "test_specfix.db"
    init_db(db_path)
    seed_sample_data(db_path)

    payload = ProjectCreate(
        name="Order Fulfillment API",
        description="End-to-end order state machine specification.",
        repository_url="https://github.com/example/order-api",
        spec_source="OpenAPI Specification",
    )
    created = create_project(payload, db_path=db_path)

    assert created.id > 0
    assert created.name == "Order Fulfillment API"
    assert created.status == "Draft"
    assert created.is_sample is False

    projects = list_projects(db_path=db_path)
    assert len(projects) == 4
    assert projects[0].name == "Order Fulfillment API"

    metrics = get_dashboard_metrics(db_path=db_path)
    assert metrics.total_projects == 4
    assert metrics.requirements_analyzed == 42
    assert metrics.generated_test_cases == 82
    assert metrics.tests_passed == 76
    assert metrics.tests_total == 82

    activities = list_recent_activity(db_path=db_path)
    assert activities[0].action == "Project Created"
    assert activities[0].project_name == "Order Fulfillment API"
    assert activities[0].is_sample is False


def test_project_create_rejects_blank_name() -> None:
    with pytest.raises(ValidationError):
        ProjectCreate(name="   ", description="Invalid")


# ---------------------------------------------------------------------------
# T1: Migration and schema tests
# ---------------------------------------------------------------------------

def _get_column_names(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def test_migration_idempotency(tmp_path: Path) -> None:
    """init_db() must be callable twice without raising or duplicating columns."""
    db_path = tmp_path / "test_idempotent.db"
    init_db(db_path)
    init_db(db_path)  # second call must not raise
    with sqlite3.connect(str(db_path)) as conn:
        cols = _get_column_names(conn, "requirements")
    assert "original_text" in cols
    assert "keywords_json" in cols


def test_requirements_intelligence_columns_exist(tmp_path: Path) -> None:
    """All 11 intelligence columns must be present on the requirements table after migration."""
    db_path = tmp_path / "test_req_cols.db"
    init_db(db_path)
    expected = {
        "original_text", "keywords_json", "actors_json", "entities_json",
        "actions_json", "conditions_json", "constraints_json", "outcomes_json",
        "dependencies_json", "missing_information_json", "contradictions_json",
    }
    with sqlite3.connect(str(db_path)) as conn:
        cols = _get_column_names(conn, "requirements")
    assert expected.issubset(cols), f"Missing columns: {expected - cols}"


def test_ambiguity_explainability_columns_exist(tmp_path: Path) -> None:
    """All 4 explainability columns must be present on ambiguity_issues after migration."""
    db_path = tmp_path / "test_amb_cols.db"
    init_db(db_path)
    expected = {"source_evidence", "confidence_estimate", "user_review_status", "user_review_notes"}
    with sqlite3.connect(str(db_path)) as conn:
        cols = _get_column_names(conn, "ambiguity_issues")
    assert expected.issubset(cols), f"Missing columns: {expected - cols}"


def test_acceptance_criteria_extended_columns_exist(tmp_path: Path) -> None:
    """test_objective and source_requirement_ref must be present on acceptance_criteria after migration."""
    db_path = tmp_path / "test_ac_cols.db"
    init_db(db_path)
    expected = {
        "clarification_reason", "manual_override_reason", "quality_flags",
        "overlap_with", "test_objective", "source_requirement_ref",
    }
    with sqlite3.connect(str(db_path)) as conn:
        cols = _get_column_names(conn, "acceptance_criteria")
    assert expected.issubset(cols), f"Missing columns: {expected - cols}"


def test_execution_enrichment_columns_exist(tmp_path: Path) -> None:
    """All 6 enrichment columns must be present on test_execution_results after migration."""
    db_path = tmp_path / "test_exec_cols.db"
    init_db(db_path)
    expected = {
        "test_objective", "expected_result", "actual_result",
        "relevant_assertion", "browser_evidence", "ai_diagnosis",
    }
    with sqlite3.connect(str(db_path)) as conn:
        cols = _get_column_names(conn, "test_execution_results")
    assert expected.issubset(cols), f"Missing columns: {expected - cols}"


def test_old_requirement_row_deserializes_without_new_columns(tmp_path: Path) -> None:
    """A requirements row from a pre-T1 database (no intelligence columns) must deserialise
    with safe empty defaults — keywords=[], original_text="" — without raising."""
    db_path = tmp_path / "test_legacy_req.db"
    # Create the table using base SCHEMA_SQL only — do NOT run migrations
    with sqlite3.connect(str(db_path)) as conn:
        conn.row_factory = sqlite3.Row
        conn.executescript(SCHEMA_SQL)
        # Insert a project so the FK resolves
        conn.execute(
            "INSERT INTO projects (project_uuid, name, description, repository_url, "
            "spec_source, status, requirements_count, test_cases_count, tests_passed, "
            "tests_total, is_sample, created_at) VALUES (?,?,?,?,?,?,0,0,0,0,0,?)",
            ("uuid-1", "LegacyProj", "", "", "PRD", "Draft", "2024-01-01 00:00 UTC"),
        )
        conn.execute(
            "INSERT INTO requirements (project_id, requirement_id, title, "
            "requirement_description, requirement_category, user_story, "
            "functional_requirements, non_functional_requirements, acceptance_conditions, "
            "business_rules, edge_cases, analysis_status, created_at) "
            "VALUES (1,'REQ-001','Title','Desc','Functional','','[]','[]','[]','[]','[]','Approved','2024-01-01')",
        )
        conn.commit()
        row = conn.execute(
            "SELECT r.*, p.name AS project_name FROM requirements r "
            "JOIN projects p ON p.id = r.project_id WHERE r.id = 1"
        ).fetchone()

    req = _row_to_saved_requirement(row)
    assert req.requirement_id == "REQ-001"
    assert req.original_text == ""
    assert req.keywords == []
    assert req.actors == []
    assert req.outcomes == []


def test_old_ambiguity_row_deserializes_without_new_columns(tmp_path: Path) -> None:
    """An ambiguity_issues row from a pre-T1 database must deserialise with
    user_review_status='Pending', confidence_estimate='Medium', source_evidence=''."""
    db_path = tmp_path / "test_legacy_amb.db"
    with sqlite3.connect(str(db_path)) as conn:
        conn.row_factory = sqlite3.Row
        conn.executescript(SCHEMA_SQL)
        conn.execute(
            "INSERT INTO projects (project_uuid, name, description, repository_url, "
            "spec_source, status, requirements_count, test_cases_count, tests_passed, "
            "tests_total, is_sample, created_at) VALUES (?,?,?,?,?,?,0,0,0,0,0,?)",
            ("uuid-2", "Proj2", "", "", "PRD", "Draft", "2024-01-01 00:00 UTC"),
        )
        conn.execute(
            "INSERT INTO ambiguity_issues (project_id, requirement_db_id, issue_id, "
            "requirement_id, original_requirement, issue_category, severity, explanation, "
            "why_clarification_needed, suggested_clarification_question, "
            "improved_requirement_example, status, improvement_approved, created_at, updated_at) "
            "VALUES (1,NULL,'AMB-001','REQ-001','Orig text','Vague Terminology','High',"
            "'Explanation','Why','Question','Improved','Open',0,'2024-01-01','2024-01-01')",
        )
        conn.commit()
        row = conn.execute(
            "SELECT a.*, p.name AS project_name FROM ambiguity_issues a "
            "JOIN projects p ON p.id = a.project_id WHERE a.id = 1"
        ).fetchone()

    issue = _row_to_ambiguity_issue(row)
    assert issue.issue_id == "AMB-001"
    assert issue.source_evidence == ""
    assert issue.confidence_estimate == "Medium"
    assert issue.user_review_status == "Pending"
    assert issue.user_review_notes == ""


def test_old_execution_row_deserializes_without_new_columns(tmp_path: Path) -> None:
    """A test_execution_results row from a pre-T1 database must deserialise with
    all 6 new enrichment fields defaulting to ''."""
    db_path = tmp_path / "test_legacy_exec.db"
    with sqlite3.connect(str(db_path)) as conn:
        conn.row_factory = sqlite3.Row
        conn.executescript(SCHEMA_SQL)
        conn.execute(
            "INSERT INTO projects (project_uuid, name, description, repository_url, "
            "spec_source, status, requirements_count, test_cases_count, tests_passed, "
            "tests_total, is_sample, created_at) VALUES (?,?,?,?,?,?,0,0,0,0,0,?)",
            ("uuid-3", "Proj3", "", "", "PRD", "Draft", "2024-01-01 00:00 UTC"),
        )
        conn.execute(
            "INSERT INTO test_execution_results (project_id, playwright_test_db_id, "
            "test_id, requirement_id, scenario_id, execution_status, duration_ms, "
            "error_message, stdout_summary, target_url, executed_at) "
            "VALUES (1,NULL,'E2E-001','REQ-001','SCN-001','Passed',1500,'','','http://localhost:8080','2024-01-01')",
        )
        conn.commit()
        row = conn.execute(
            "SELECT ter.*, p.name AS project_name FROM test_execution_results ter "
            "JOIN projects p ON p.id = ter.project_id WHERE ter.id = 1"
        ).fetchone()

    result = _row_to_execution_result(row)
    assert result.test_id == "E2E-001"
    assert result.test_objective == ""
    assert result.expected_result == ""
    assert result.actual_result == ""
    assert result.relevant_assertion == ""
    assert result.browser_evidence == ""
    assert result.ai_diagnosis == ""


def test_save_execution_result_with_new_fields(tmp_path: Path) -> None:
    """save_test_execution_result() must persist and round-trip all 6 new enrichment fields."""
    db_path = tmp_path / "test_exec_new.db"
    init_db(db_path)
    # Create a project to satisfy FK
    project = create_project(
        ProjectCreate(name="ExecTestProj", description="", spec_source="PRD"),
        db_path=db_path,
    )
    result = save_test_execution_result(
        project_id=project.id,
        playwright_test_db_id=None,
        test_id="E2E-999",
        requirement_id="REQ-001",
        scenario_id="SCN-001",
        execution_status="Failed",
        duration_ms=1234,
        error_message="AssertionError: expected True",
        stdout_summary="FAILED test_login",
        target_url="http://localhost:9999",
        test_objective="Verify login rejects invalid credentials",
        expected_result="Error message displayed",
        actual_result="E AssertionError: got None",
        relevant_assertion="expect(error_banner).to_be_visible()",
        browser_evidence="data/screenshots/1/E2E-999_20240101.png",
        ai_diagnosis="The error banner selector may be incorrect.",
        db_path=db_path,
    )
    assert result.test_id == "E2E-999"
    assert result.execution_status == "Failed"
    assert result.test_objective == "Verify login rejects invalid credentials"
    assert result.expected_result == "Error message displayed"
    assert result.actual_result == "E AssertionError: got None"
    assert result.relevant_assertion == "expect(error_banner).to_be_visible()"
    assert result.browser_evidence == "data/screenshots/1/E2E-999_20240101.png"
    assert result.ai_diagnosis == "The error banner selector may be incorrect."


def test_original_text_immutable_after_improvement_approval(tmp_path: Path) -> None:
    """original_text must equal the description set at INSERT time and remain unchanged
    after approve_requirement_improvement() updates requirement_description."""
    from src.database.repository import approve_requirement_improvement
    from src.database.connection import get_connection

    db_path = tmp_path / "test_original_text.db"
    init_db(db_path)
    project = create_project(
        ProjectCreate(name="ImmuteProj", description="", spec_source="PRD"),
        db_path=db_path,
    )
    saved = save_requirements(
        [SavedRequirementCreate(
            project_id=project.id,
            requirement_id="REQ-IM-001",
            title="Immutability Test",
            requirement_description="The original requirement text that must never change.",
            requirement_category="Functional",
        )],
        db_path=db_path,
    )
    assert len(saved) == 1
    req = saved[0]

    # Save an ambiguity issue whose improvement will overwrite requirement_description
    issues = save_ambiguity_issues(
        [AmbiguityIssueCreate(
            project_id=project.id,
            requirement_db_id=req.id,
            issue_id="AMB-IM-001",
            requirement_id="REQ-IM-001",
            original_requirement="The original requirement text that must never change.",
            issue_category="Vague Terminology",
            severity="Medium",
            explanation="Vague wording.",
            why_clarification_needed="Cannot test without measurable criterion.",
            suggested_clarification_question="What is the threshold?",
            improved_requirement_example="The improved requirement text with a threshold of 200 ms.",
        )],
        db_path=db_path,
    )
    assert len(issues) == 1
    approve_requirement_improvement(issues[0].id, db_path=db_path)

    # Read raw row to verify original_text is unchanged
    with get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT requirement_description, original_text FROM requirements WHERE id = ?",
            (req.id,),
        ).fetchone()

    # requirement_description was updated by approve_requirement_improvement
    assert "threshold of 200 ms" in row["requirement_description"]
    # original_text must still be the value set at INSERT time
    assert row["original_text"] == "The original requirement text that must never change."


def test_requirement_intelligence_fields_round_trip(tmp_path: Path) -> None:
    """SavedRequirementCreate with intelligence items must persist and deserialise correctly."""
    db_path = tmp_path / "test_intel_rt.db"
    init_db(db_path)
    project = create_project(
        ProjectCreate(name="IntelProj", description="", spec_source="PRD"),
        db_path=db_path,
    )
    items = [RequirementIntelligenceItem(value="login", source_evidence="user must login")]
    saved = save_requirements(
        [SavedRequirementCreate(
            project_id=project.id,
            requirement_id="REQ-INTEL-001",
            title="Intelligence Round-Trip",
            requirement_description="Users must authenticate before accessing the dashboard.",
            requirement_category="Security",
            keywords=items,
            actors=[RequirementIntelligenceItem(value="user", source_evidence="user must")],
        )],
        db_path=db_path,
    )
    assert len(saved) == 1
    req = saved[0]
    assert len(req.keywords) == 1
    assert req.keywords[0].value == "login"
    assert req.keywords[0].source_evidence == "user must login"
    assert len(req.actors) == 1
    assert req.actors[0].value == "user"
    assert req.original_text == "Users must authenticate before accessing the dashboard."


def test_project_report_summary_has_spec_readiness_fields() -> None:
    """ProjectReportSummary must have spec_readiness_count and fully_spec_ready_count."""
    summary = ProjectReportSummary(project_id=1, project_name="Test")
    assert hasattr(summary, "spec_readiness_count")
    assert hasattr(summary, "fully_spec_ready_count")
    assert summary.spec_readiness_count == 0
    assert summary.fully_spec_ready_count == 0


def test_requirement_traceability_row_has_spec_readiness_status() -> None:
    """RequirementTraceabilityRow must have spec_readiness_status and spec_readiness_gaps."""
    row = RequirementTraceabilityRow(
        requirement_id="REQ-001",
        title="Test",
        requirement_category="Functional",
        analysis_status="Approved",
        requirement_description="A test requirement.",
    )
    assert hasattr(row, "spec_readiness_status")
    assert hasattr(row, "spec_readiness_gaps")
    assert row.spec_readiness_status == "Not Ready"
    assert row.spec_readiness_gaps == ""


def test_nine_criterion_types_are_valid() -> None:
    """All 9 CriterionType values must be accepted by GeneratedAcceptanceCriterion."""
    from src.models.schemas import GeneratedAcceptanceCriterion
    all_types = [
        "Positive", "Negative", "Boundary", "Validation", "Error Handling",
        "Security", "Session", "Performance", "Regression",
    ]
    for t in all_types:
        c = GeneratedAcceptanceCriterion(
            criterion_id=f"AC-{t[:3].upper()}",
            requirement_id="REQ-001",
            title=f"{t} test",
            description=f"A {t} test criterion.",
            expected_behavior="System behaves as expected.",
            expected_outcome="Pass.",
            priority="Medium",
            scenario_type=t,
        )
        assert c.scenario_type == t, f"scenario_type={t!r} was not accepted"


def test_criterion_type_aliases_resolve_new_types() -> None:
    """_CRITERION_TYPE_ALIASES must resolve synonyms for the 4 new category types."""
    from src.models.schemas import _CRITERION_TYPE_ALIASES
    assert _CRITERION_TYPE_ALIASES.get("security") == "Security"
    assert _CRITERION_TYPE_ALIASES.get("authentication") == "Security"
    assert _CRITERION_TYPE_ALIASES.get("session") == "Session"
    assert _CRITERION_TYPE_ALIASES.get("performance") == "Performance"
    assert _CRITERION_TYPE_ALIASES.get("regression") == "Regression"
    assert _CRITERION_TYPE_ALIASES.get("latency") == "Performance"


def test_requirement_intelligence_item_validation() -> None:
    """RequirementIntelligenceItem must require a non-empty value and strip whitespace."""
    from pydantic import ValidationError as PydanticValidationError
    item = RequirementIntelligenceItem(value="  login  ", source_evidence="  evidence  ")
    assert item.value == "login"
    assert item.source_evidence == "evidence"
    with pytest.raises(PydanticValidationError):
        RequirementIntelligenceItem(value="")

