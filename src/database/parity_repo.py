"""Code Parity run and mapping persistence operations."""

import json
from pathlib import Path
import sqlite3
from uuid import uuid4

from src.config import DEFAULT_DB_PATH
from src.database.connection import get_connection
from src.database.helpers import insert_activity_log, require_project_name, utc_now_str
from src.models.schemas import (
    CodeParityRecord,
    CodeParityRunRecord,
    ParityMappingItem,
    SavedRequirement,
)


def _row_to_parity_run(row: sqlite3.Row) -> CodeParityRunRecord:
    return CodeParityRunRecord(
        id=row["id"],
        analysis_id=row["analysis_id"],
        project_id=row["project_id"],
        project_name=row["project_name"] if "project_name" in row.keys() else "",
        uploaded_project_name=row["uploaded_project_name"],
        files_analyzed_count=int(row["files_analyzed_count"]),
        ast_summary_json=row["ast_summary_json"],
        analyzed_at=row["analyzed_at"],
    )


def _row_to_parity_record(row: sqlite3.Row) -> CodeParityRecord:
    return CodeParityRecord(
        id=row["id"],
        analysis_id=row["analysis_id"],
        project_id=row["project_id"],
        project_name=row["project_name"] if "project_name" in row.keys() else "",
        requirement_db_id=row["requirement_db_id"],
        requirement_id=row["requirement_id"],
        requirement_description=row["requirement_description"],
        criterion_id=row["criterion_id"],
        source_file=row["source_file"],
        symbol_name=row["symbol_name"],
        line_references=row["line_references"],
        evidence_description=row["evidence_description"],
        parity_status=row["parity_status"],
        confidence=row["confidence"],
        explanation=row["explanation"],
        analyzed_at=row["analyzed_at"],
    )


def save_code_parity_run(
    project_id: int,
    uploaded_project_name: str,
    files_analyzed_count: int,
    ast_summary: list[dict[str, object]],
    mappings: list[ParityMappingItem],
    requirements_by_id: dict[str, SavedRequirement],
    db_path: Path = DEFAULT_DB_PATH,
) -> tuple[CodeParityRunRecord, list[CodeParityRecord]]:
    """Persist a Code Parity analysis run and all requirement-to-code mapping rows."""
    analysis_id = f"PAR-{str(uuid4())[:8].upper()}"
    now = utc_now_str()

    with get_connection(db_path) as conn:
        project_name = require_project_name(conn, project_id)

        conn.execute(
            """
            INSERT INTO code_parity_runs (
                analysis_id,
                project_id,
                uploaded_project_name,
                files_analyzed_count,
                ast_summary_json,
                analyzed_at
            )
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                analysis_id,
                project_id,
                uploaded_project_name.strip(),
                int(files_analyzed_count),
                json.dumps(ast_summary),
                now,
            ),
        )

        inserted_ids: list[int] = []
        for item in mappings:
            matched_req = requirements_by_id.get(item.requirement_id.lower())
            req_db_id = matched_req.id if matched_req else None
            req_desc = matched_req.requirement_description if matched_req else ""

            cursor = conn.execute(
                """
                INSERT INTO code_parity_results (
                    analysis_id,
                    project_id,
                    requirement_db_id,
                    requirement_id,
                    requirement_description,
                    criterion_id,
                    source_file,
                    symbol_name,
                    line_references,
                    evidence_description,
                    parity_status,
                    confidence,
                    explanation,
                    analyzed_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    analysis_id,
                    project_id,
                    req_db_id,
                    item.requirement_id,
                    req_desc,
                    item.criterion_id or "N/A",
                    item.related_source_file or "None",
                    item.related_symbol or "None",
                    item.relevant_line_numbers or "N/A",
                    item.implementation_evidence,
                    item.parity_status,
                    item.confidence_level,
                    item.explanation,
                    now,
                ),
            )
            inserted_ids.append(int(cursor.lastrowid))

        insert_activity_log(
            conn,
            project_id=project_id,
            project_name=project_name,
            action="Code Parity Analyzed",
            details=(
                f"Mapped {len(mappings)} requirement(s) across "
                f"{files_analyzed_count} Python file(s) ({analysis_id})."
            ),
            created_at=now,
        )

        run_row = conn.execute(
            """
            SELECT r.*, p.name AS project_name
            FROM code_parity_runs r
            JOIN projects p ON p.id = r.project_id
            WHERE r.analysis_id = ?
            """,
            (analysis_id,),
        ).fetchone()

        if inserted_ids:
            placeholders = ",".join("?" for _ in inserted_ids)
            result_rows = conn.execute(
                f"""
                SELECT cp.*, p.name AS project_name
                FROM code_parity_results cp
                JOIN projects p ON p.id = cp.project_id
                WHERE cp.id IN ({placeholders})
                ORDER BY cp.id ASC
                """,
                inserted_ids,
            ).fetchall()
        else:
            result_rows = []

    return (
        _row_to_parity_run(run_row),
        [_row_to_parity_record(r) for r in result_rows],
    )


def list_code_parity_runs(
    project_id: int | None = None,
    limit: int = 50,
    db_path: Path = DEFAULT_DB_PATH,
) -> list[CodeParityRunRecord]:
    """Retrieve Code Parity runs ordered newest first."""
    where_sql = "WHERE r.project_id = ?" if project_id is not None else ""
    params: tuple[object, ...] = (project_id, limit) if project_id is not None else (limit,)

    with get_connection(db_path) as conn:
        rows = conn.execute(
            f"""
            SELECT r.*, p.name AS project_name
            FROM code_parity_runs r
            JOIN projects p ON p.id = r.project_id
            {where_sql}
            ORDER BY r.id DESC
            LIMIT ?
            """,
            params,
        ).fetchall()
    return [_row_to_parity_run(row) for row in rows]


def list_code_parity_results(
    project_id: int | None = None,
    analysis_id: str | None = None,
    parity_status: str | None = None,
    limit: int = 200,
    db_path: Path = DEFAULT_DB_PATH,
) -> list[CodeParityRecord]:
    """Query persisted Code Parity mapping rows with optional filters."""
    clauses: list[str] = []
    params: list[object] = []

    if project_id is not None:
        clauses.append("cp.project_id = ?")
        params.append(project_id)
    if analysis_id:
        clauses.append("cp.analysis_id = ?")
        params.append(analysis_id)
    if parity_status and parity_status != "All":
        clauses.append("cp.parity_status = ?")
        params.append(parity_status)

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    params.append(limit)

    with get_connection(db_path) as conn:
        rows = conn.execute(
            f"""
            SELECT cp.*, p.name AS project_name
            FROM code_parity_results cp
            JOIN projects p ON p.id = cp.project_id
            {where_sql}
            ORDER BY cp.id DESC
            LIMIT ?
            """,
            params,
        ).fetchall()

    return [_row_to_parity_record(row) for row in rows]
