"""Shared SQLite repository helpers for timestamps, JSON lists, and audit logging."""

from datetime import datetime, timezone
import json
import sqlite3


def utc_now_str() -> str:
    """Return current UTC timestamp formatted consistently for SQLite records."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def parse_json_list(raw: str | None) -> list[str]:
    """Safely deserialize a JSON string array column into a list of strings."""
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            return [str(item) for item in parsed]
    except json.JSONDecodeError:
        pass
    return []


def parse_json_field(raw: str | None, default: object) -> object:
    """Safely deserialise any JSON column value, returning default on error or null."""
    if raw is None:
        return default
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, TypeError, ValueError):
        return default


def require_project_name(conn: sqlite3.Connection, project_id: int) -> str:
    """Verify that a project exists and return its name, or raise ValueError."""
    row = conn.execute(
        "SELECT id, name FROM projects WHERE id = ?",
        (project_id,),
    ).fetchone()
    if row is None:
        raise ValueError(f"Project with id={project_id} does not exist.")
    return str(row["name"])


def insert_activity_log(
    conn: sqlite3.Connection,
    project_id: int | None,
    project_name: str,
    action: str,
    details: str,
    created_at: str,
    is_sample: int = 0,
) -> None:
    """Record an entry in activity_logs within an active transaction."""
    conn.execute(
        """
        INSERT INTO activity_logs (
            project_id,
            project_name,
            action,
            details,
            is_sample,
            created_at
        )
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (project_id, project_name, action, details, is_sample, created_at),
    )


def insert_audit_event(
    conn: sqlite3.Connection,
    project_id: int,
    entity_type: str,
    entity_id: str,
    action: str,
    previous_status: str = "",
    new_status: str = "",
    reason: str = "",
    details: str = "",
    created_at: str | None = None,
) -> None:
    """Record a decision, status transition, override, or deletion in audit_events."""
    ts = created_at or utc_now_str()
    conn.execute(
        """
        INSERT INTO audit_events (
            project_id,
            entity_type,
            entity_id,
            action,
            previous_status,
            new_status,
            reason,
            details,
            created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            project_id,
            entity_type,
            entity_id,
            action,
            previous_status,
            new_status,
            reason.strip(),
            details.strip(),
            ts,
        ),
    )


def sync_project_metrics(conn: sqlite3.Connection, project_id: int) -> None:
    """Recompute cached requirement and test counters from SQLite for non-sample projects."""
    row = conn.execute(
        "SELECT is_sample FROM projects WHERE id = ?",
        (project_id,),
    ).fetchone()
    if row is None or int(row["is_sample"]) == 1:
        return

    req_cnt = conn.execute(
        "SELECT COUNT(*) FROM requirements WHERE project_id = ?",
        (project_id,),
    ).fetchone()[0]
    gherkin_cnt = conn.execute(
        "SELECT COUNT(*) FROM gherkin_scenarios WHERE project_id = ?",
        (project_id,),
    ).fetchone()[0]
    exec_row = conn.execute(
        """
        SELECT
            COUNT(*) AS total_runs,
            COALESCE(SUM(CASE WHEN execution_status = 'Passed' THEN 1 ELSE 0 END), 0) AS passed_runs
        FROM test_execution_results
        WHERE project_id = ?
        """,
        (project_id,),
    ).fetchone()

    conn.execute(
        """
        UPDATE projects
        SET requirements_count = ?,
            test_cases_count = ?,
            tests_passed = ?,
            tests_total = ?
        WHERE id = ?
        """,
        (
            int(req_cnt),
            int(gherkin_cnt),
            int(exec_row["passed_runs"]),
            int(exec_row["total_runs"]),
            project_id,
        ),
    )
