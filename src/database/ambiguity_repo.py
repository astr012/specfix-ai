"""Ambiguity detection issue persistence, filtering, and improvement approvals."""

from pathlib import Path
import json
import sqlite3

from src.config import DEFAULT_DB_PATH

EDITABLE_FINDING_FIELDS: dict[str, dict] = {
    # T7: reviewer-editable finding fields. Original AI-generated columns are
    # never modified; edits are stored in edited_finding_json instead.
    "issue_category": {"max_length": 100, "min_length": 2, "kind": "text"},
    "severity": {"max_length": 10, "min_length": 3, "kind": "severity"},
    "explanation": {"max_length": 2500, "min_length": 5, "kind": "text"},
    "why_clarification_needed": {"max_length": 2000, "min_length": 5, "kind": "text"},
    "suggested_clarification_question": {"max_length": 1500, "min_length": 5, "kind": "text"},
    "improved_requirement_example": {"max_length": 3000, "min_length": 5, "kind": "text"},
    "source_evidence": {"max_length": 2000, "min_length": 3, "kind": "text"},
    "confidence_estimate": {"max_length": 6, "min_length": 3, "kind": "confidence"},
    "potential_impact": {"max_length": 2000, "min_length": 5, "kind": "text"},
    "recommended_action": {"max_length": 2000, "min_length": 5, "kind": "text"},
}
from src.database.connection import get_connection
from src.database.helpers import (
    insert_activity_log,
    insert_audit_event,
    parse_json_field,
    require_project_name,
    utc_now_str,
)
from src.database.test_cases_repo import reconcile_criteria_in_conn
from src.models.schemas import (
    AmbiguityIssueCreate,
    AmbiguityIssueRecord,
    AmbiguityIssueStatus,
    UserReviewStatus,
)


def _row_to_ambiguity_issue(row: sqlite3.Row) -> AmbiguityIssueRecord:
    keys = set(row.keys())
    edited = _parse_edited_finding(row)
    return AmbiguityIssueRecord(
        id=row["id"],
        project_id=row["project_id"],
        project_name=row["project_name"] if "project_name" in keys else "",
        requirement_db_id=row["requirement_db_id"],
        issue_id=row["issue_id"],
        requirement_id=row["requirement_id"],
        original_requirement=row["original_requirement"],
        issue_category=row["issue_category"],
        severity=row["severity"],
        explanation=row["explanation"],
        why_clarification_needed=row["why_clarification_needed"],
        suggested_clarification_question=row["suggested_clarification_question"],
        improved_requirement_example=row["improved_requirement_example"],
        status=row["status"],
        improvement_approved=bool(row["improvement_approved"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        # T1: explainability fields — default-safe for legacy rows
        source_evidence=row["source_evidence"] if "source_evidence" in keys else "",
        confidence_estimate=row["confidence_estimate"] if "confidence_estimate" in keys else "Medium",
        user_review_status=row["user_review_status"] if "user_review_status" in keys else "Pending",
        user_review_notes=row["user_review_notes"] if "user_review_notes" in keys else "",
        # T3: explainable findings fields — default-safe for legacy rows
        potential_impact=row["potential_impact"] if "potential_impact" in keys else "",
        recommended_action=row["recommended_action"] if "recommended_action" in keys else "",
        # T7: reviewer content edits
        edited_finding=edited,
    )


def _parse_edited_finding(row: sqlite3.Row) -> dict:
    """Safely decode the T7 edited_finding_json column, tolerating legacy/invalid data."""
    keys = set(row.keys())
    if "edited_finding_json" not in keys:
        return {}
    parsed = parse_json_field(row["edited_finding_json"], {})
    if not isinstance(parsed, dict):
        return {}
    return {str(k): str(v) for k, v in parsed.items() if str(v).strip()}


def _insert_issue_in_conn(
    conn: sqlite3.Connection,
    item: AmbiguityIssueCreate,
    now: str,
) -> int:
    """Insert one ambiguity issue inside an open transaction and return its row id (T10)."""
    req_db_id = item.requirement_db_id
    if req_db_id is None:
        req_row = conn.execute(
            """
            SELECT id FROM requirements
            WHERE project_id = ? AND LOWER(requirement_id) = LOWER(?)
            ORDER BY id DESC LIMIT 1
            """,
            (item.project_id, item.requirement_id),
        ).fetchone()
        if req_row is not None:
            req_db_id = int(req_row["id"])

    cursor = conn.execute(
        """
        INSERT INTO ambiguity_issues (
            project_id,
            requirement_db_id,
            issue_id,
            requirement_id,
            original_requirement,
            issue_category,
            severity,
            explanation,
            why_clarification_needed,
            suggested_clarification_question,
            improved_requirement_example,
            status,
            improvement_approved,
            created_at,
            updated_at,
            source_evidence,
            confidence_estimate,
            user_review_status,
            user_review_notes,
            potential_impact,
            recommended_action
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            item.project_id,
            req_db_id,
            item.issue_id,
            item.requirement_id,
            item.original_requirement,
            item.issue_category,
            item.severity,
            item.explanation,
            item.why_clarification_needed,
            item.suggested_clarification_question,
            item.improved_requirement_example,
            item.status,
            now,
            now,
            item.source_evidence,
            item.confidence_estimate,
            item.user_review_status,
            item.user_review_notes,
            item.potential_impact,
            item.recommended_action,
        ),
    )
    return int(cursor.lastrowid)


def save_ambiguity_issues(
    items: list[AmbiguityIssueCreate],
    db_path: Path = DEFAULT_DB_PATH,
) -> list[AmbiguityIssueRecord]:
    """Persist detected ambiguity issues in SQLite, skipping existing duplicates."""
    if not items:
        return []

    now = utc_now_str()
    inserted_ids: list[int] = []
    project_counts: dict[int, int] = {}

    with get_connection(db_path) as conn:
        for item in items:
            require_project_name(conn, item.project_id)

            existing = conn.execute(
                """
                SELECT id FROM ambiguity_issues
                WHERE project_id = ?
                  AND LOWER(requirement_id) = LOWER(?)
                  AND LOWER(issue_category) = LOWER(?)
                  AND LOWER(explanation) = LOWER(?)
                LIMIT 1
                """,
                (
                    item.project_id,
                    item.requirement_id,
                    item.issue_category,
                    item.explanation,
                ),
            ).fetchone()
            if existing is not None:
                continue

            new_id = _insert_issue_in_conn(conn, item, now)
            inserted_ids.append(new_id)
            project_counts[item.project_id] = project_counts.get(item.project_id, 0) + 1

        for pid, count in project_counts.items():
            project_name = require_project_name(conn, pid)
            insert_activity_log(
                conn,
                project_id=pid,
                project_name=project_name,
                action="Ambiguity Analysis Saved",
                details=f"Recorded {count} ambiguity issue(s) for review.",
                created_at=now,
            )

        if not inserted_ids:
            return []

        placeholders = ",".join("?" for _ in inserted_ids)
        rows = conn.execute(
            f"""
            SELECT a.*, p.name AS project_name
            FROM ambiguity_issues a
            JOIN projects p ON p.id = a.project_id
            WHERE a.id IN ({placeholders})
            ORDER BY a.id DESC
            """,
            inserted_ids,
        ).fetchall()

    return [_row_to_ambiguity_issue(row) for row in rows]


def list_ambiguity_issues(
    project_id: int | None = None,
    severity: str | None = None,
    category: str | None = None,
    status: str | None = None,
    limit: int = 200,
    db_path: Path = DEFAULT_DB_PATH,
) -> list[AmbiguityIssueRecord]:
    """Query ambiguity issues with optional project, severity, category, and status filters."""
    clauses: list[str] = []
    params: list[object] = []

    if project_id is not None:
        clauses.append("a.project_id = ?")
        params.append(project_id)
    if severity and severity != "All":
        clauses.append("a.severity = ?")
        params.append(severity)
    if category and category != "All":
        clauses.append("a.issue_category = ?")
        params.append(category)
    if status and status != "All":
        clauses.append("a.status = ?")
        params.append(status)
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    params.append(limit)

    with get_connection(db_path) as conn:
        rows = conn.execute(
            f"""
            SELECT a.*, p.name AS project_name
            FROM ambiguity_issues a
            JOIN projects p ON p.id = a.project_id
            {where_sql}
            ORDER BY
                CASE a.severity WHEN 'High' THEN 1 WHEN 'Medium' THEN 2 ELSE 3 END,
                a.id DESC
            LIMIT ?
            """,
            params,
        ).fetchall()

    return [_row_to_ambiguity_issue(row) for row in rows]


def get_ambiguity_summary(
    project_id: int | None = None,
    db_path: Path = DEFAULT_DB_PATH,
) -> dict[str, int]:
    """Return total, high, medium, and low issue counts from SQLite."""
    where_sql = "WHERE project_id = ?" if project_id is not None else ""
    params = (project_id,) if project_id is not None else ()

    with get_connection(db_path) as conn:
        row = conn.execute(
            f"""
            SELECT
                COUNT(*) AS total,
                COALESCE(SUM(CASE WHEN severity = 'High' THEN 1 ELSE 0 END), 0) AS high,
                COALESCE(SUM(CASE WHEN severity = 'Medium' THEN 1 ELSE 0 END), 0) AS medium,
                COALESCE(SUM(CASE WHEN severity = 'Low' THEN 1 ELSE 0 END), 0) AS low
            FROM ambiguity_issues
            {where_sql}
            """,
            params,
        ).fetchone()

    return {
        "total": int(row["total"]),
        "high": int(row["high"]),
        "medium": int(row["medium"]),
        "low": int(row["low"]),
    }


def update_ambiguity_issue_status(
    issue_record_id: int,
    new_status: AmbiguityIssueStatus,
    db_path: Path = DEFAULT_DB_PATH,
) -> AmbiguityIssueRecord | None:
    """Update the review status (Open, Reviewed, Resolved) of an ambiguity issue."""
    if new_status not in ("Open", "Reviewed", "Resolved"):
        raise ValueError(f"Unsupported issue status: {new_status}")

    now = utc_now_str()
    with get_connection(db_path) as conn:
        old_row = conn.execute(
            "SELECT * FROM ambiguity_issues WHERE id = ?",
            (issue_record_id,),
        ).fetchone()
        if old_row is None:
            return None

        conn.execute(
            """
            UPDATE ambiguity_issues
            SET status = ?, updated_at = ?
            WHERE id = ?
            """,
            (new_status, now, issue_record_id),
        )
        if old_row["status"] != new_status:
            insert_audit_event(
                conn,
                project_id=int(old_row["project_id"]),
                entity_type="AmbiguityIssue",
                entity_id=str(old_row["issue_id"]),
                action="Ambiguity Status Changed",
                previous_status=str(old_row["status"]),
                new_status=new_status,
                details=f"Requirement: {old_row['requirement_id']}",
                created_at=now,
            )
        reconcile_criteria_in_conn(conn, int(old_row["project_id"]))

        row = conn.execute(
            """
            SELECT a.*, p.name AS project_name
            FROM ambiguity_issues a
            JOIN projects p ON p.id = a.project_id
            WHERE a.id = ?
            """,
            (issue_record_id,),
        ).fetchone()

    return _row_to_ambiguity_issue(row) if row is not None else None


def approve_requirement_improvement(
    issue_record_id: int,
    db_path: Path = DEFAULT_DB_PATH,
) -> AmbiguityIssueRecord | None:
    """Approve an issue's suggested requirement rewrite, update requirement text, and flag downstream criteria."""
    now = utc_now_str()
    with get_connection(db_path) as conn:
        issue_row = conn.execute(
            """
            SELECT a.*, p.name AS project_name
            FROM ambiguity_issues a
            JOIN projects p ON p.id = a.project_id
            WHERE a.id = ?
            """,
            (issue_record_id,),
        ).fetchone()
        if issue_row is None:
            return None

        project_id = int(issue_row["project_id"])
        req_db_id = issue_row["requirement_db_id"]
        req_code = str(issue_row["requirement_id"])

        conn.execute(
            """
            UPDATE ambiguity_issues
            SET improvement_approved = 1,
                status = 'Resolved',
                updated_at = ?
            WHERE id = ?
            """,
            (now, issue_record_id),
        )

        if req_db_id is not None:
            conn.execute(
                """
                UPDATE requirements
                SET requirement_description = ?,
                    analysis_status = 'Approved'
                WHERE id = ?
                """,
                (
                    issue_row["improved_requirement_example"],
                    req_db_id,
                ),
            )
        else:
            conn.execute(
                """
                UPDATE requirements
                SET requirement_description = ?,
                    analysis_status = 'Approved'
                WHERE project_id = ? AND LOWER(requirement_id) = LOWER(?)
                """,
                (
                    issue_row["improved_requirement_example"],
                    project_id,
                    req_code,
                ),
            )

        # Parent requirement text changed: flag downstream criteria and invalidate downstream approvals
        reason_msg = (
            f"Parent requirement {req_code} changed via {issue_row['issue_id']} resolution; "
            "review and re-confirm criterion before downstream synthesis."
        )
        conn.execute(
            """
            UPDATE acceptance_criteria
            SET status = CASE WHEN status = 'Rejected' THEN 'Rejected' ELSE 'Requires Clarification' END,
                clarification_reason = ?,
                manual_override_reason = '',
                updated_at = ?
            WHERE project_id = ?
              AND (requirement_db_id = ? OR LOWER(requirement_id) = LOWER(?))
              AND status != 'Rejected'
            """,
            (reason_msg, now, project_id, req_db_id, req_code),
        )
        conn.execute(
            """
            UPDATE gherkin_scenarios
            SET status = 'Draft', updated_at = ?
            WHERE project_id = ?
              AND (requirement_db_id = ? OR LOWER(requirement_id) = LOWER(?))
              AND status = 'Approved'
            """,
            (now, project_id, req_db_id, req_code),
        )
        conn.execute(
            """
            UPDATE playwright_tests
            SET status = 'Draft', updated_at = ?
            WHERE project_id = ?
              AND (requirement_db_id = ? OR LOWER(requirement_id) = LOWER(?))
              AND status = 'Approved'
            """,
            (now, project_id, req_db_id, req_code),
        )

        insert_audit_event(
            conn,
            project_id=project_id,
            entity_type="AmbiguityIssue",
            entity_id=str(issue_row["issue_id"]),
            action="Requirement Improvement Approved",
            previous_status=str(issue_row["status"]),
            new_status="Resolved",
            reason=reason_msg,
            details=f"Updated {req_code} description and flagged downstream artifacts for review.",
            created_at=now,
        )
        insert_activity_log(
            conn,
            project_id=project_id,
            project_name=issue_row["project_name"],
            action="Requirement Improved",
            details=f"Approved suggested rewrite for {req_code} ({issue_row['issue_id']}).",
            created_at=now,
        )

        updated_row = conn.execute(
            """
            SELECT a.*, p.name AS project_name
            FROM ambiguity_issues a
            JOIN projects p ON p.id = a.project_id
            WHERE a.id = ?
            """,
            (issue_record_id,),
        ).fetchone()

    return _row_to_ambiguity_issue(updated_row) if updated_row is not None else None


def submit_finding_review(
    issue_record_id: int,
    new_review_status: UserReviewStatus,
    review_notes: str = "",
    db_path: Path = DEFAULT_DB_PATH,
) -> AmbiguityIssueRecord | None:
    """Record a user review decision (Accept/Reject/Edit/Request Clarification) with a full audit trail.

    - Preserves the original AI-generated finding unchanged.
    - Writes the user decision and notes to user_review_status / user_review_notes.
    - Emits an audit_events row capturing previous status, new status, notes, and timestamp.
    - Automatically advances issue status: Accept → Resolved, Reject → Resolved,
      Requires Clarification → Reviewed (keeps open for follow-up).
    """
    valid = ("Pending", "Accepted", "Rejected", "Requires Clarification", "Edited")
    if new_review_status not in valid:
        raise ValueError(
            f"Invalid review status '{new_review_status}'. Must be one of: {', '.join(valid)}"
        )

    now = utc_now_str()
    cleaned_notes = (review_notes or "").strip()

    with get_connection(db_path) as conn:
        old_row = conn.execute(
            """
            SELECT a.*, p.name AS project_name
            FROM ambiguity_issues a
            JOIN projects p ON p.id = a.project_id
            WHERE a.id = ?
            """,
            (issue_record_id,),
        ).fetchone()
        if old_row is None:
            return None

        # Derive the new issue status based on the review decision
        issue_status_map: dict[str, str] = {
            "Accepted": "Resolved",
            "Rejected": "Resolved",
            "Requires Clarification": "Reviewed",
            "Edited": "Reviewed",
            "Pending": str(old_row["status"]),  # no-op — keep existing issue status
        }
        new_issue_status = issue_status_map[new_review_status]

        conn.execute(
            """
            UPDATE ambiguity_issues
            SET user_review_status = ?,
                user_review_notes = ?,
                status = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (new_review_status, cleaned_notes, new_issue_status, now, issue_record_id),
        )

        previous_review = str(old_row["user_review_status"]) if "user_review_status" in old_row.keys() else "Pending"
        insert_audit_event(
            conn,
            project_id=int(old_row["project_id"]),
            entity_type="AmbiguityIssue",
            entity_id=str(old_row["issue_id"]),
            action="Finding Review Decision",
            previous_status=previous_review,
            new_status=new_review_status,
            reason=cleaned_notes,
            details=(
                f"Reviewer decision: {new_review_status} for {old_row['requirement_id']} "
                f"({old_row['issue_category']}). Issue status → {new_issue_status}."
            ),
            created_at=now,
        )
        project_name = str(old_row["project_name"])
        insert_activity_log(
            conn,
            project_id=int(old_row["project_id"]),
            project_name=project_name,
            action="Finding Reviewed",
            details=(
                f"{old_row['issue_id']} ({old_row['requirement_id']}): "
                f"review decision = {new_review_status}."
            ),
            created_at=now,
        )

        updated_row = conn.execute(
            """
            SELECT a.*, p.name AS project_name
            FROM ambiguity_issues a
            JOIN projects p ON p.id = a.project_id
            WHERE a.id = ?
            """,
            (issue_record_id,),
        ).fetchone()

    return _row_to_ambiguity_issue(updated_row) if updated_row is not None else None


def _validate_edit_values(edits: dict[str, str]) -> dict[str, str]:
    """Validate and normalise a reviewer edit payload keyed by finding field name.

    - Rejects unknown field names (only EDITABLE_FINDING_FIELDS keys are allowed).
    - Rejects blank/whitespace-only values and values exceeding the field's bound.
    - Normalises severity / confidence to the canonical capitalisation.
    """
    if not isinstance(edits, dict) or not edits:
        raise ValueError("edits must be a non-empty mapping of field name to new value.")

    cleaned: dict[str, str] = {}
    for field, raw_value in edits.items():
        field_name = str(field).strip()
        spec = EDITABLE_FINDING_FIELDS.get(field_name)
        if spec is None:
            allowed = ", ".join(sorted(EDITABLE_FINDING_FIELDS))
            raise ValueError(
                f"Field '{field_name}' is not editable. Editable fields: {allowed}"
            )
        if not isinstance(raw_value, str):
            raise ValueError(f"Value for '{field_name}' must be a string.")
        value = raw_value.strip()
        if not value:
            raise ValueError(f"Value for '{field_name}' must not be empty.")
        if len(value) < spec["min_length"]:
            raise ValueError(
                f"Value for '{field_name}' must be at least {spec['min_length']} characters."
            )
        if len(value) > spec["max_length"]:
            raise ValueError(
                f"Value for '{field_name}' must not exceed {spec['max_length']} characters."
            )
        if spec["kind"] in ("severity", "confidence"):
            if value.capitalize() not in ("High", "Medium", "Low"):
                raise ValueError(f"Value for '{field_name}' must be High, Medium, or Low.")
            value = value.capitalize()
        cleaned[field_name] = value

    return cleaned


def edit_ambiguity_finding(
    issue_record_id: int,
    edits: dict[str, str],
    review_notes: str = "",
    db_path: Path = DEFAULT_DB_PATH,
) -> AmbiguityIssueRecord | None:
    """Persist reviewer content edits for a finding without touching the AI-generated columns.

    - Edits are merged into edited_finding_json (partial edits keep earlier values).
    - Sets user_review_status = 'Edited' and issue status = 'Reviewed'.
    - Original AI-generated columns (explanation, severity, …) are never modified.
    - Writes an audit event capturing the original content, the edited content,
      the reviewer notes, and the timestamp via the shared audit infrastructure.
    """
    cleaned_edits = _validate_edit_values(edits)

    now = utc_now_str()
    cleaned_notes = (review_notes or "").strip()

    with get_connection(db_path) as conn:
        old_row = conn.execute(
            """
            SELECT a.*, p.name AS project_name
            FROM ambiguity_issues a
            JOIN projects p ON p.id = a.project_id
            WHERE a.id = ?
            """,
            (issue_record_id,),
        ).fetchone()
        if old_row is None:
            return None

        # Merge with any prior edits so partial edit submissions accumulate.
        existing_edits = _parse_edited_finding(old_row)
        merged: dict[str, str] = dict(existing_edits)
        merged.update(cleaned_edits)

        new_notes = cleaned_notes or str(old_row["user_review_notes"] or "")
        previous_review = str(old_row["user_review_status"] or "Pending")

        conn.execute(
            """
            UPDATE ambiguity_issues
            SET edited_finding_json = ?,
                user_review_status = 'Edited',
                user_review_notes = ?,
                status = 'Reviewed',
                updated_at = ?
            WHERE id = ?
            """,
            (json.dumps(merged), new_notes, now, issue_record_id),
        )

        audit_details_lines = []
        for field, new_value in cleaned_edits.items():
            original_value = str(old_row[field]) if field in old_row.keys() else ""
            audit_details_lines.append(
                f"{field}: original='{original_value}' -> edited='{new_value}'"
            )
        insert_audit_event(
            conn,
            project_id=int(old_row["project_id"]),
            entity_type="AmbiguityIssue",
            entity_id=str(old_row["issue_id"]),
            action="Finding Edited",
            previous_status=previous_review,
            new_status="Edited",
            reason=cleaned_notes,
            details=" | ".join(audit_details_lines),
            created_at=now,
        )
        insert_activity_log(
            conn,
            project_id=int(old_row["project_id"]),
            project_name=str(old_row["project_name"]),
            action="Finding Edited",
            details=(
                f"{old_row['issue_id']} ({old_row['requirement_id']}): "
                f"reviewer edited field(s): {', '.join(sorted(cleaned_edits))}."
            ),
            created_at=now,
        )

        updated_row = conn.execute(
            """
            SELECT a.*, p.name AS project_name
            FROM ambiguity_issues a
            JOIN projects p ON p.id = a.project_id
            WHERE a.id = ?
            """,
            (issue_record_id,),
        ).fetchone()

    return _row_to_ambiguity_issue(updated_row) if updated_row is not None else None
