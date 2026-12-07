"""Requirements persistence and query operations."""

import json
from pathlib import Path
import sqlite3

from src.config import DEFAULT_DB_PATH
from src.database.connection import get_connection
from src.database.helpers import (
    insert_activity_log,
    insert_audit_event,
    parse_json_field,
    parse_json_list,
    require_project_name,
    sync_project_metrics,
    utc_now_str,
)
from src.models.schemas import SavedRequirement, SavedRequirementCreate


def _serialize_intelligence_list(items: list) -> str:
    """Serialise a list of RequirementIntelligenceItem (or dicts) to a JSON string."""
    result = []
    for item in items:
        if hasattr(item, "model_dump"):
            result.append(item.model_dump())
        elif isinstance(item, dict):
            result.append(item)
    return json.dumps(result)


def _row_to_saved_requirement(row: sqlite3.Row) -> SavedRequirement:
    keys = set(row.keys())
    return SavedRequirement(
        id=row["id"],
        project_id=row["project_id"],
        project_name=row["project_name"] if "project_name" in keys else "",
        requirement_id=row["requirement_id"],
        title=row["title"],
        requirement_description=row["requirement_description"],
        requirement_category=row["requirement_category"],
        user_story=row["user_story"],
        functional_requirements=parse_json_list(row["functional_requirements"]),
        non_functional_requirements=parse_json_list(row["non_functional_requirements"]),
        acceptance_conditions=parse_json_list(row["acceptance_conditions"]),
        business_rules=parse_json_list(row["business_rules"]),
        edge_cases=parse_json_list(row["edge_cases"]),
        analysis_status=row["analysis_status"],
        created_at=row["created_at"],
        # T1: intelligence fields — default-safe for legacy rows without these columns
        original_text=row["original_text"] if "original_text" in keys else "",
        keywords=parse_json_field(row["keywords_json"] if "keywords_json" in keys else None, []),
        actors=parse_json_field(row["actors_json"] if "actors_json" in keys else None, []),
        entities=parse_json_field(row["entities_json"] if "entities_json" in keys else None, []),
        actions=parse_json_field(row["actions_json"] if "actions_json" in keys else None, []),
        conditions=parse_json_field(row["conditions_json"] if "conditions_json" in keys else None, []),
        constraints=parse_json_field(row["constraints_json"] if "constraints_json" in keys else None, []),
        outcomes=parse_json_field(row["outcomes_json"] if "outcomes_json" in keys else None, []),
        dependencies=parse_json_field(row["dependencies_json"] if "dependencies_json" in keys else None, []),
        missing_information=parse_json_field(row["missing_information_json"] if "missing_information_json" in keys else None, []),
        contradictions=parse_json_field(row["contradictions_json"] if "contradictions_json" in keys else None, []),
    )


def save_requirements(
    items: list[SavedRequirementCreate],
    db_path: Path = DEFAULT_DB_PATH,
) -> list[SavedRequirement]:
    """Persist approved requirements into SQLite while preventing duplicate Requirement IDs."""
    if not items:
        return []

    created_at = utc_now_str()
    inserted_ids: list[int] = []
    project_counts: dict[int, int] = {}

    with get_connection(db_path) as conn:
        for item in items:
            require_project_name(conn, item.project_id)
            clean_req_id = item.requirement_id.strip()
            existing = conn.execute(
                """
                SELECT id FROM requirements
                WHERE project_id = ? AND LOWER(requirement_id) = LOWER(?)
                LIMIT 1
                """,
                (item.project_id, clean_req_id),
            ).fetchone()
            if existing is not None:
                continue

            cursor = conn.execute(
                """
                INSERT INTO requirements (
                    project_id,
                    requirement_id,
                    title,
                    requirement_description,
                    requirement_category,
                    user_story,
                    functional_requirements,
                    non_functional_requirements,
                    acceptance_conditions,
                    business_rules,
                    edge_cases,
                    analysis_status,
                    created_at,
                    original_text,
                    keywords_json,
                    actors_json,
                    entities_json,
                    actions_json,
                    conditions_json,
                    constraints_json,
                    outcomes_json,
                    dependencies_json,
                    missing_information_json,
                    contradictions_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    item.project_id,
                    clean_req_id,
                    item.title,
                    item.requirement_description,
                    item.requirement_category,
                    item.user_story,
                    json.dumps(item.functional_requirements),
                    json.dumps(item.non_functional_requirements),
                    json.dumps(item.acceptance_conditions),
                    json.dumps(item.business_rules),
                    json.dumps(item.edge_cases),
                    item.analysis_status,
                    created_at,
                    # T1: original_text is set once at INSERT and never updated
                    item.original_text if item.original_text else item.requirement_description,
                    _serialize_intelligence_list(item.keywords),
                    _serialize_intelligence_list(item.actors),
                    _serialize_intelligence_list(item.entities),
                    _serialize_intelligence_list(item.actions),
                    _serialize_intelligence_list(item.conditions),
                    _serialize_intelligence_list(item.constraints),
                    _serialize_intelligence_list(item.outcomes),
                    _serialize_intelligence_list(item.dependencies),
                    _serialize_intelligence_list(item.missing_information),
                    _serialize_intelligence_list(item.contradictions),
                ),
            )
            inserted_ids.append(int(cursor.lastrowid))
            project_counts[item.project_id] = project_counts.get(item.project_id, 0) + 1

        if not inserted_ids:
            return []

        for pid, count in project_counts.items():
            project_row = conn.execute(
                "SELECT name, status, is_sample FROM projects WHERE id = ?",
                (pid,),
            ).fetchone()
            next_status = "Active" if project_row["status"] == "Draft" else project_row["status"]
            if int(project_row["is_sample"]) == 1:
                conn.execute(
                    """
                    UPDATE projects
                    SET requirements_count = requirements_count + ?,
                        status = ?
                    WHERE id = ?
                    """,
                    (count, next_status, pid),
                )
            else:
                conn.execute(
                    "UPDATE projects SET status = ? WHERE id = ?",
                    (next_status, pid),
                )
                sync_project_metrics(conn, pid)
            insert_activity_log(
                conn,
                project_id=pid,
                project_name=project_row["name"],
                action="Requirements Saved",
                details=f"Saved {count} analyzed requirement(s) to SQLite.",
                created_at=created_at,
            )

        placeholders = ",".join("?" for _ in inserted_ids)
        rows = conn.execute(
            f"""
            SELECT r.*, p.name AS project_name
            FROM requirements r
            JOIN projects p ON p.id = r.project_id
            WHERE r.id IN ({placeholders})
            ORDER BY r.id DESC
            """,
            inserted_ids,
        ).fetchall()

    return [_row_to_saved_requirement(row) for row in rows]


def delete_requirement(
    record_id: int,
    db_path: Path = DEFAULT_DB_PATH,
) -> bool:
    """Delete a requirement and cascade-clean all child ambiguities, criteria, scenarios, tests, and parity rows."""
    now = utc_now_str()
    with get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM requirements WHERE id = ?",
            (record_id,),
        ).fetchone()
        if row is None:
            return False

        project_id = int(row["project_id"])
        req_code = str(row["requirement_id"])
        project_name = require_project_name(conn, project_id)

        pw_rows = conn.execute(
            """
            SELECT id FROM playwright_tests
            WHERE project_id = ? AND (requirement_db_id = ? OR LOWER(requirement_id) = LOWER(?))
            """,
            (project_id, record_id, req_code),
        ).fetchall()
        pw_ids = [int(p["id"]) for p in pw_rows]
        if pw_ids:
            ph = ",".join("?" for _ in pw_ids)
            conn.execute(
                f"DELETE FROM test_execution_results WHERE playwright_test_db_id IN ({ph})",
                pw_ids,
            )
            conn.execute(f"DELETE FROM playwright_tests WHERE id IN ({ph})", pw_ids)

        conn.execute(
            """
            DELETE FROM test_execution_results
            WHERE project_id = ? AND LOWER(requirement_id) = LOWER(?)
            """,
            (project_id, req_code),
        )
        conn.execute(
            """
            DELETE FROM gherkin_scenarios
            WHERE project_id = ? AND (requirement_db_id = ? OR LOWER(requirement_id) = LOWER(?))
            """,
            (project_id, record_id, req_code),
        )
        conn.execute(
            """
            DELETE FROM acceptance_criteria
            WHERE project_id = ? AND (requirement_db_id = ? OR LOWER(requirement_id) = LOWER(?))
            """,
            (project_id, record_id, req_code),
        )
        conn.execute(
            """
            DELETE FROM ambiguity_issues
            WHERE project_id = ? AND (requirement_db_id = ? OR LOWER(requirement_id) = LOWER(?))
            """,
            (project_id, record_id, req_code),
        )
        conn.execute(
            """
            DELETE FROM code_parity_results
            WHERE project_id = ? AND (requirement_db_id = ? OR LOWER(requirement_id) = LOWER(?))
            """,
            (project_id, record_id, req_code),
        )
        conn.execute("DELETE FROM requirements WHERE id = ?", (record_id,))

        sync_project_metrics(conn, project_id)
        insert_audit_event(
            conn,
            project_id=project_id,
            entity_type="Requirement",
            entity_id=req_code,
            action="Requirement Deleted",
            previous_status=str(row["analysis_status"]),
            new_status="Deleted",
            details=f"Cascade-deleted requirement {req_code} and all dependent downstream records.",
            created_at=now,
        )
        insert_activity_log(
            conn,
            project_id=project_id,
            project_name=project_name,
            action="Requirement Deleted",
            details=f"Removed {req_code} and dependent downstream artifacts cleanly.",
            created_at=now,
        )
    return True


def _query_requirements(
    project_id: int | None = None,
    only_approved: bool = False,
    limit: int = 100,
    db_path: Path = DEFAULT_DB_PATH,
) -> list[SavedRequirement]:
    clauses: list[str] = []
    params: list[object] = []

    if project_id is not None:
        clauses.append("r.project_id = ?")
        params.append(project_id)
    if only_approved:
        clauses.append("r.analysis_status = 'Approved'")

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    order_sql = "ORDER BY r.id ASC" if only_approved else "ORDER BY r.id DESC"
    params.append(limit)

    with get_connection(db_path) as conn:
        rows = conn.execute(
            f"""
            SELECT r.*, p.name AS project_name
            FROM requirements r
            JOIN projects p ON p.id = r.project_id
            {where_sql}
            {order_sql}
            LIMIT ?
            """,
            params,
        ).fetchall()
    return [_row_to_saved_requirement(row) for row in rows]


def list_requirements(
    project_id: int | None = None,
    limit: int = 100,
    db_path: Path = DEFAULT_DB_PATH,
) -> list[SavedRequirement]:
    """Retrieve saved requirements, optionally filtered by project ID."""
    return _query_requirements(
        project_id=project_id,
        only_approved=False,
        limit=limit,
        db_path=db_path,
    )


def list_approved_requirements(
    project_id: int | None = None,
    limit: int = 200,
    db_path: Path = DEFAULT_DB_PATH,
) -> list[SavedRequirement]:
    """Return only requirements with analysis_status = 'Approved'."""
    return _query_requirements(
        project_id=project_id,
        only_approved=True,
        limit=limit,
        db_path=db_path,
    )
