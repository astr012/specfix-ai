"""SQLite connection management and schema initialization."""

from contextlib import contextmanager
from pathlib import Path
import sqlite3
from typing import Iterator

from src.config import DEFAULT_DB_PATH


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS projects (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_uuid TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    repository_url TEXT NOT NULL DEFAULT '',
    spec_source TEXT NOT NULL DEFAULT 'Product Spec Document',
    status TEXT NOT NULL DEFAULT 'Draft',
    requirements_count INTEGER NOT NULL DEFAULT 0,
    test_cases_count INTEGER NOT NULL DEFAULT 0,
    tests_passed INTEGER NOT NULL DEFAULT 0,
    tests_total INTEGER NOT NULL DEFAULT 0,
    is_sample INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS activity_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER,
    project_name TEXT NOT NULL,
    action TEXT NOT NULL,
    details TEXT NOT NULL,
    is_sample INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS requirements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL,
    requirement_id TEXT NOT NULL,
    title TEXT NOT NULL,
    requirement_description TEXT NOT NULL,
    requirement_category TEXT NOT NULL,
    user_story TEXT NOT NULL DEFAULT '',
    functional_requirements TEXT NOT NULL DEFAULT '[]',
    non_functional_requirements TEXT NOT NULL DEFAULT '[]',
    acceptance_conditions TEXT NOT NULL DEFAULT '[]',
    business_rules TEXT NOT NULL DEFAULT '[]',
    edge_cases TEXT NOT NULL DEFAULT '[]',
    analysis_status TEXT NOT NULL DEFAULT 'Approved',
    created_at TEXT NOT NULL,
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS ambiguity_issues (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL,
    requirement_db_id INTEGER,
    issue_id TEXT NOT NULL,
    requirement_id TEXT NOT NULL,
    original_requirement TEXT NOT NULL,
    issue_category TEXT NOT NULL,
    severity TEXT NOT NULL,
    explanation TEXT NOT NULL,
    why_clarification_needed TEXT NOT NULL,
    suggested_clarification_question TEXT NOT NULL,
    improved_requirement_example TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'Open',
    improvement_approved INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE,
    FOREIGN KEY (requirement_db_id) REFERENCES requirements(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS acceptance_criteria (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL,
    requirement_db_id INTEGER,
    criterion_id TEXT NOT NULL,
    requirement_id TEXT NOT NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    preconditions TEXT NOT NULL DEFAULT '[]',
    expected_behavior TEXT NOT NULL,
    expected_outcome TEXT NOT NULL,
    priority TEXT NOT NULL,
    scenario_type TEXT NOT NULL DEFAULT 'Positive',
    status TEXT NOT NULL DEFAULT 'Draft',
    clarification_reason TEXT NOT NULL DEFAULT '',
    manual_override_reason TEXT NOT NULL DEFAULT '',
    quality_flags TEXT NOT NULL DEFAULT '[]',
    overlap_with TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE,
    FOREIGN KEY (requirement_db_id) REFERENCES requirements(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS gherkin_scenarios (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL,
    requirement_db_id INTEGER,
    criterion_db_id INTEGER,
    scenario_id TEXT NOT NULL,
    requirement_id TEXT NOT NULL,
    criterion_id TEXT NOT NULL,
    feature_title TEXT NOT NULL,
    scenario_title TEXT NOT NULL,
    scenario_type TEXT NOT NULL DEFAULT 'Scenario',
    test_category TEXT NOT NULL DEFAULT 'Positive',
    gherkin_text TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'Draft',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE,
    FOREIGN KEY (requirement_db_id) REFERENCES requirements(id) ON DELETE SET NULL,
    FOREIGN KEY (criterion_db_id) REFERENCES acceptance_criteria(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS playwright_tests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL,
    requirement_db_id INTEGER,
    scenario_db_id INTEGER,
    test_id TEXT NOT NULL,
    requirement_id TEXT NOT NULL,
    criterion_id TEXT NOT NULL,
    scenario_id TEXT NOT NULL,
    test_description TEXT NOT NULL,
    assertions TEXT NOT NULL DEFAULT '[]',
    script_code TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'Draft',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE,
    FOREIGN KEY (requirement_db_id) REFERENCES requirements(id) ON DELETE SET NULL,
    FOREIGN KEY (scenario_db_id) REFERENCES gherkin_scenarios(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS test_execution_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL,
    playwright_test_db_id INTEGER,
    test_id TEXT NOT NULL,
    requirement_id TEXT NOT NULL,
    scenario_id TEXT NOT NULL,
    execution_status TEXT NOT NULL,
    duration_ms INTEGER NOT NULL DEFAULT 0,
    error_message TEXT NOT NULL DEFAULT '',
    stdout_summary TEXT NOT NULL DEFAULT '',
    target_url TEXT NOT NULL DEFAULT '',
    executed_at TEXT NOT NULL,
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE,
    FOREIGN KEY (playwright_test_db_id) REFERENCES playwright_tests(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS code_parity_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    analysis_id TEXT NOT NULL UNIQUE,
    project_id INTEGER NOT NULL,
    uploaded_project_name TEXT NOT NULL,
    files_analyzed_count INTEGER NOT NULL DEFAULT 0,
    ast_summary_json TEXT NOT NULL DEFAULT '[]',
    analyzed_at TEXT NOT NULL,
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS code_parity_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    analysis_id TEXT NOT NULL,
    project_id INTEGER NOT NULL,
    requirement_db_id INTEGER,
    requirement_id TEXT NOT NULL,
    requirement_description TEXT NOT NULL DEFAULT '',
    criterion_id TEXT NOT NULL DEFAULT 'N/A',
    source_file TEXT NOT NULL DEFAULT 'None',
    symbol_name TEXT NOT NULL DEFAULT 'None',
    line_references TEXT NOT NULL DEFAULT 'N/A',
    evidence_description TEXT NOT NULL,
    parity_status TEXT NOT NULL,
    confidence TEXT NOT NULL,
    explanation TEXT NOT NULL,
    analyzed_at TEXT NOT NULL,
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE,
    FOREIGN KEY (requirement_db_id) REFERENCES requirements(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS app_settings (
    setting_key TEXT PRIMARY KEY,
    setting_value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL,
    entity_type TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    action TEXT NOT NULL,
    previous_status TEXT NOT NULL DEFAULT '',
    new_status TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT '',
    details TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
);
"""


@contextmanager
def get_connection(db_path: Path = DEFAULT_DB_PATH) -> Iterator[sqlite3.Connection]:
    """Yield a configured SQLite connection and guarantee cleanup."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _ensure_acceptance_criteria_extended_columns(conn: sqlite3.Connection) -> None:
    """Safely add audit/clarification and traceable criterion columns to existing SQLite databases."""
    existing = {
        row["name"]
        for row in conn.execute("PRAGMA table_info(acceptance_criteria)").fetchall()
    }
    migrations = (
        ("clarification_reason", "TEXT NOT NULL DEFAULT ''"),
        ("manual_override_reason", "TEXT NOT NULL DEFAULT ''"),
        ("quality_flags", "TEXT NOT NULL DEFAULT '[]'"),
        ("overlap_with", "TEXT NOT NULL DEFAULT ''"),
        # T1: traceable criterion fields
        ("test_objective", "TEXT NOT NULL DEFAULT ''"),
        ("source_requirement_ref", "TEXT NOT NULL DEFAULT ''"),
    )
    for col_name, col_def in migrations:
        if col_name not in existing:
            conn.execute(
                f"ALTER TABLE acceptance_criteria ADD COLUMN {col_name} {col_def}"
            )


def _ensure_requirements_intelligence_columns(conn: sqlite3.Connection) -> None:
    """Safely add requirement intelligence and original_text columns to existing SQLite databases."""
    existing = {
        row["name"]
        for row in conn.execute("PRAGMA table_info(requirements)").fetchall()
    }
    migrations = (
        ("original_text", "TEXT NOT NULL DEFAULT ''"),
        ("keywords_json", "TEXT NOT NULL DEFAULT '[]'"),
        ("actors_json", "TEXT NOT NULL DEFAULT '[]'"),
        ("entities_json", "TEXT NOT NULL DEFAULT '[]'"),
        ("actions_json", "TEXT NOT NULL DEFAULT '[]'"),
        ("conditions_json", "TEXT NOT NULL DEFAULT '[]'"),
        ("constraints_json", "TEXT NOT NULL DEFAULT '[]'"),
        ("outcomes_json", "TEXT NOT NULL DEFAULT '[]'"),
        ("dependencies_json", "TEXT NOT NULL DEFAULT '[]'"),
        ("missing_information_json", "TEXT NOT NULL DEFAULT '[]'"),
        ("contradictions_json", "TEXT NOT NULL DEFAULT '[]'"),
    )
    for col_name, col_def in migrations:
        if col_name not in existing:
            conn.execute(
                f"ALTER TABLE requirements ADD COLUMN {col_name} {col_def}"
            )


def _ensure_ambiguity_issues_explainability_columns(conn: sqlite3.Connection) -> None:
    """Safely add explainability, user review, and T3 finding columns to existing ambiguity_issues table."""
    existing = {
        row["name"]
        for row in conn.execute("PRAGMA table_info(ambiguity_issues)").fetchall()
    }
    migrations = (
        ("source_evidence", "TEXT NOT NULL DEFAULT ''"),
        ("confidence_estimate", "TEXT NOT NULL DEFAULT 'Medium'"),
        ("user_review_status", "TEXT NOT NULL DEFAULT 'Pending'"),
        ("user_review_notes", "TEXT NOT NULL DEFAULT ''"),
        # T3: explainable findings fields
        ("potential_impact", "TEXT NOT NULL DEFAULT ''"),
        ("recommended_action", "TEXT NOT NULL DEFAULT ''"),
        # T7: reviewer content edits (JSON of user-edited finding fields;
        # original AI-generated columns are never modified)
        ("edited_finding_json", "TEXT NOT NULL DEFAULT '{}'"),
    )
    for col_name, col_def in migrations:
        if col_name not in existing:
            conn.execute(
                f"ALTER TABLE ambiguity_issues ADD COLUMN {col_name} {col_def}"
            )


def _ensure_execution_results_enrichment_columns(conn: sqlite3.Connection) -> None:
    """Safely add execution enrichment columns to existing test_execution_results table."""
    existing = {
        row["name"]
        for row in conn.execute("PRAGMA table_info(test_execution_results)").fetchall()
    }
    migrations = (
        ("test_objective", "TEXT NOT NULL DEFAULT ''"),
        ("expected_result", "TEXT NOT NULL DEFAULT ''"),
        ("actual_result", "TEXT NOT NULL DEFAULT ''"),
        ("relevant_assertion", "TEXT NOT NULL DEFAULT ''"),
        ("browser_evidence", "TEXT NOT NULL DEFAULT ''"),
        ("ai_diagnosis", "TEXT NOT NULL DEFAULT ''"),
        # T8: structured failure details
        ("failure_category", "TEXT NOT NULL DEFAULT ''"),
        ("stack_trace", "TEXT NOT NULL DEFAULT ''"),
        ("failed_step", "TEXT NOT NULL DEFAULT ''"),
        ("likely_root_cause", "TEXT NOT NULL DEFAULT ''"),
        ("recommended_action", "TEXT NOT NULL DEFAULT ''"),
    )
    for col_name, col_def in migrations:
        if col_name not in existing:
            conn.execute(
                f"ALTER TABLE test_execution_results ADD COLUMN {col_name} {col_def}"
            )


def _ensure_gherkin_playwright_reanalysis_columns(conn: sqlite3.Connection) -> None:
    """T10: add re-analysis annotation columns to gherkin_scenarios and playwright_tests."""
    for table in ("gherkin_scenarios", "playwright_tests"):
        existing = {
            row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()
        }
        if "reanalysis_note" not in existing:
            conn.execute(
                f"ALTER TABLE {table} ADD COLUMN reanalysis_note TEXT NOT NULL DEFAULT ''"
            )


def _ensure_project_archived_column(conn: sqlite3.Connection) -> None:
    """T11: add soft-delete archived column to projects table."""
    existing = {
        row["name"] for row in conn.execute("PRAGMA table_info(projects)").fetchall()
    }
    if "archived" not in existing:
        conn.execute(
            "ALTER TABLE projects ADD COLUMN archived INTEGER NOT NULL DEFAULT 0"
        )


def init_db(db_path: Path = DEFAULT_DB_PATH) -> None:
    """Create database tables if they do not already exist."""
    with get_connection(db_path) as conn:
        conn.executescript(SCHEMA_SQL)
        _ensure_acceptance_criteria_extended_columns(conn)
        _ensure_requirements_intelligence_columns(conn)
        _ensure_ambiguity_issues_explainability_columns(conn)
        _ensure_execution_results_enrichment_columns(conn)
        _ensure_gherkin_playwright_reanalysis_columns(conn)
        _ensure_project_archived_column(conn)
