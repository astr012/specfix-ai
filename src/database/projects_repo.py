"""Project, activity log, audit event, and dashboard metric SQLite operations."""

from pathlib import Path
import sqlite3
from uuid import uuid4

from src.config import DEFAULT_DB_PATH
from src.database.connection import get_connection
from src.database.helpers import insert_activity_log, utc_now_str
from src.models.schemas import (
    ActivityLog,
    AuditEventRecord,
    DashboardMetrics,
    Project,
    ProjectCreate,
)


def _load_criteria_counts_by_project(
    conn: sqlite3.Connection,
) -> dict[int, dict[str, int]]:
    rows = conn.execute(
        """
        SELECT
            project_id,
            COUNT(*) AS total,
            COALESCE(SUM(CASE WHEN status = 'Draft' THEN 1 ELSE 0 END), 0) AS draft,
            COALESCE(SUM(CASE WHEN status = 'Approved' THEN 1 ELSE 0 END), 0) AS approved,
            COALESCE(SUM(CASE WHEN status = 'Rejected' THEN 1 ELSE 0 END), 0) AS rejected,
            COALESCE(SUM(CASE WHEN status = 'Requires Clarification' THEN 1 ELSE 0 END), 0) AS clarification
        FROM acceptance_criteria
        GROUP BY project_id
        """
    ).fetchall()
    return {
        int(r["project_id"]): {
            "total": int(r["total"]),
            "draft": int(r["draft"]),
            "approved": int(r["approved"]),
            "rejected": int(r["rejected"]),
            "clarification": int(r["clarification"]),
        }
        for r in rows
    }


def _row_to_project(
    row: sqlite3.Row,
    criteria_counts: dict[str, int] | None = None,
) -> Project:
    counts = criteria_counts or {}
    keys = set(row.keys())
    return Project(
        id=row["id"],
        project_uuid=row["project_uuid"],
        name=row["name"],
        description=row["description"],
        repository_url=row["repository_url"],
        spec_source=row["spec_source"],
        status=row["status"],
        requirements_count=row["requirements_count"],
        acceptance_criteria_count=counts.get("total", 0),
        draft_criteria_count=counts.get("draft", 0),
        approved_criteria_count=counts.get("approved", 0),
        rejected_criteria_count=counts.get("rejected", 0),
        clarification_criteria_count=counts.get("clarification", 0),
        test_cases_count=row["test_cases_count"],
        tests_passed=row["tests_passed"],
        tests_total=row["tests_total"],
        is_sample=bool(row["is_sample"]),
        archived=bool(row["archived"]) if "archived" in keys else False,
        created_at=row["created_at"],
    )


def _row_to_activity(row: sqlite3.Row) -> ActivityLog:
    return ActivityLog(
        id=row["id"],
        project_id=row["project_id"],
        project_name=row["project_name"],
        action=row["action"],
        details=row["details"],
        is_sample=bool(row["is_sample"]),
        created_at=row["created_at"],
    )


def create_project(
    payload: ProjectCreate,
    db_path: Path = DEFAULT_DB_PATH,
) -> Project:
    """Persist a new user project and record a corresponding activity log entry."""
    project_uuid = str(uuid4())
    created_at = utc_now_str()

    with get_connection(db_path) as conn:
        cursor = conn.execute(
            """
            INSERT INTO projects (
                project_uuid,
                name,
                description,
                repository_url,
                spec_source,
                status,
                requirements_count,
                test_cases_count,
                tests_passed,
                tests_total,
                is_sample,
                created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, 0, 0, 0, 0, 0, ?)
            """,
            (
                project_uuid,
                payload.name,
                payload.description,
                payload.repository_url,
                payload.spec_source,
                "Draft",
                created_at,
            ),
        )
        project_id = int(cursor.lastrowid)
        insert_activity_log(
            conn,
            project_id=project_id,
            project_name=payload.name,
            action="Project Created",
            details=f"Initialized workspace with source: {payload.spec_source}",
            created_at=created_at,
        )
        row = conn.execute(
            "SELECT * FROM projects WHERE id = ?",
            (project_id,),
        ).fetchone()

    return _row_to_project(row)


def list_projects(
    limit: int = 20,
    include_archived: bool = False,
    db_path: Path = DEFAULT_DB_PATH,
) -> list[Project]:
    """Return projects ordered from newest to oldest with live criteria counts.
    Archived projects are excluded unless include_archived=True."""
    where = "" if include_archived else "WHERE archived = 0"
    with get_connection(db_path) as conn:
        rows = conn.execute(
            f"SELECT * FROM projects {where} ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        counts_map = _load_criteria_counts_by_project(conn)
    return [_row_to_project(row, counts_map.get(int(row["id"]))) for row in rows]


def list_archived_projects(
    limit: int = 100,
    db_path: Path = DEFAULT_DB_PATH,
) -> list[Project]:
    """Return archived projects only."""
    with get_connection(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM projects WHERE archived = 1 ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        counts_map = _load_criteria_counts_by_project(conn)
    return [_row_to_project(row, counts_map.get(int(row["id"]))) for row in rows]


def archive_project(
    project_id: int,
    db_path: Path = DEFAULT_DB_PATH,
) -> bool:
    """Soft-delete a project by setting archived=1. No data is modified or deleted.
    Returns False if the project is not found."""
    now = utc_now_str()
    with get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT name, archived FROM projects WHERE id = ?", (project_id,)
        ).fetchone()
        if row is None:
            return False
        if row["archived"]:
            return True  # already archived — idempotent
        conn.execute(
            "UPDATE projects SET archived = 1 WHERE id = ?",
            (project_id,),
        )
        insert_activity_log(
            conn,
            project_id=None,
            project_name=row["name"],
            action="Project Archived",
            details=f"Project '{row['name']}' archived. All linked records remain intact.",
            created_at=now,
        )
    return True


def restore_project(
    project_id: int,
    db_path: Path = DEFAULT_DB_PATH,
) -> bool:
    """Restore an archived project to active status (archived=0).
    Returns False if the project is not found."""
    now = utc_now_str()
    with get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT name, archived FROM projects WHERE id = ?", (project_id,)
        ).fetchone()
        if row is None:
            return False
        conn.execute(
            "UPDATE projects SET archived = 0 WHERE id = ?",
            (project_id,),
        )
        insert_activity_log(
            conn,
            project_id=project_id,
            project_name=row["name"],
            action="Project Restored",
            details=f"Project '{row['name']}' restored from archive.",
            created_at=now,
        )
    return True


def list_recent_activity(
    limit: int = 10,
    db_path: Path = DEFAULT_DB_PATH,
) -> list[ActivityLog]:
    """Return recent activity events ordered from newest to oldest."""
    with get_connection(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM activity_logs ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [_row_to_activity(row) for row in rows]


def list_audit_events(
    project_id: int | None = None,
    limit: int = 100,
    db_path: Path = DEFAULT_DB_PATH,
) -> list[AuditEventRecord]:
    """Return audit decision records ordered newest first."""
    where_sql = "WHERE project_id = ?" if project_id is not None else ""
    params: tuple[object, ...] = (project_id, limit) if project_id is not None else (limit,)
    with get_connection(db_path) as conn:
        rows = conn.execute(
            f"SELECT * FROM audit_events {where_sql} ORDER BY id DESC LIMIT ?",
            params,
        ).fetchall()
    return [
        AuditEventRecord(
            id=row["id"],
            project_id=row["project_id"],
            entity_type=row["entity_type"],
            entity_id=row["entity_id"],
            action=row["action"],
            previous_status=row["previous_status"],
            new_status=row["new_status"],
            reason=row["reason"],
            details=row["details"],
            created_at=row["created_at"],
        )
        for row in rows
    ]


def delete_project(
    project_id: int,
    db_path: Path = DEFAULT_DB_PATH,
) -> bool:
    """Hard-delete a project and all its cascaded child records. Returns False if not found.

    Logs a final activity entry before deletion (project_id=None to survive the cascade).
    audit_events rows reference a project_id FK with ON DELETE CASCADE and will also be removed.
    """
    with get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT name FROM projects WHERE id = ?",
            (project_id,),
        ).fetchone()
        if row is None:
            return False
        project_name = str(row["name"])
        insert_activity_log(
            conn,
            project_id=None,
            project_name=project_name,
            action="Project Deleted",
            details=f"Project '{project_name}' (id={project_id}) and all child records were permanently deleted.",
            created_at=utc_now_str(),
        )
        conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
    return True


def get_dashboard_metrics(db_path: Path = DEFAULT_DB_PATH) -> DashboardMetrics:
    """Aggregate summary metrics and live acceptance criteria status counts from SQLite."""
    with get_connection(db_path) as conn:
        row = conn.execute(
            """
            SELECT
                COUNT(*) AS total_projects,
                COALESCE(SUM(CASE WHEN is_sample = 1 THEN requirements_count ELSE 0 END), 0) AS sample_reqs,
                COALESCE(SUM(CASE WHEN is_sample = 1 THEN test_cases_count ELSE 0 END), 0) AS sample_tests,
                COALESCE(SUM(CASE WHEN is_sample = 1 THEN tests_passed ELSE 0 END), 0) AS sample_passed,
                COALESCE(SUM(CASE WHEN is_sample = 1 THEN tests_total ELSE 0 END), 0) AS sample_total
            FROM projects
            """
        ).fetchone()
        live_reqs = conn.execute(
            """
            SELECT COUNT(*) FROM requirements r
            JOIN projects p ON p.id = r.project_id
            WHERE p.is_sample = 0
            """
        ).fetchone()[0]
        live_gherkin = conn.execute(
            """
            SELECT COUNT(*) FROM gherkin_scenarios g
            JOIN projects p ON p.id = g.project_id
            WHERE p.is_sample = 0
            """
        ).fetchone()[0]
        live_exec = conn.execute(
            """
            SELECT
                COUNT(*) AS total_runs,
                COALESCE(SUM(CASE WHEN e.execution_status = 'Passed' THEN 1 ELSE 0 END), 0) AS passed_runs
            FROM test_execution_results e
            JOIN projects p ON p.id = e.project_id
            WHERE p.is_sample = 0
            """
        ).fetchone()
        ac_row = conn.execute(
            """
            SELECT
                COUNT(*) AS total,
                COALESCE(SUM(CASE WHEN status = 'Draft' THEN 1 ELSE 0 END), 0) AS draft,
                COALESCE(SUM(CASE WHEN status = 'Approved' THEN 1 ELSE 0 END), 0) AS approved,
                COALESCE(SUM(CASE WHEN status = 'Rejected' THEN 1 ELSE 0 END), 0) AS rejected,
                COALESCE(SUM(CASE WHEN status = 'Requires Clarification' THEN 1 ELSE 0 END), 0) AS clarification
            FROM acceptance_criteria
            """
        ).fetchone()

    return DashboardMetrics(
        total_projects=int(row["total_projects"]),
        requirements_analyzed=int(row["sample_reqs"]) + int(live_reqs),
        generated_test_cases=int(row["sample_tests"]) + int(live_gherkin),
        tests_passed=int(row["sample_passed"]) + int(live_exec["passed_runs"]),
        tests_total=int(row["sample_total"]) + int(live_exec["total_runs"]),
        total_criteria=int(ac_row["total"]),
        draft_criteria=int(ac_row["draft"]),
        approved_criteria=int(ac_row["approved"]),
        rejected_criteria=int(ac_row["rejected"]),
        clarification_criteria=int(ac_row["clarification"]),
    )
