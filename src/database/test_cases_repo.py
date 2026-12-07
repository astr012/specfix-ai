"""Acceptance criteria, Gherkin scenarios, Playwright scripts, and execution results persistence."""

import json
from pathlib import Path
import sqlite3

from services.criteria_audit import (
    audit_criterion_against_requirement,
    find_overlapping_criteria,
    is_semantic_duplicate,
)
from src.config import DEFAULT_DB_PATH
from src.database.connection import get_connection
from src.database.helpers import (
    insert_activity_log,
    insert_audit_event,
    parse_json_list,
    require_project_name,
    sync_project_metrics,
    utc_now_str,
)
from src.models.schemas import (
    AcceptanceCriterionRecord,
    AmbiguityIssueRecord,
    ApprovalStatus,
    GeneratedAcceptanceCriterion,
    GeneratedGherkinScenario,
    GeneratedPlaywrightTest,
    GherkinScenarioRecord,
    PlaywrightTestRecord,
    SavedRequirement,
    TestExecutionRecord,
    TestExecutionStatus,
)


def _row_to_acceptance_criterion(row: sqlite3.Row) -> AcceptanceCriterionRecord:
    keys = set(row.keys())
    return AcceptanceCriterionRecord(
        id=row["id"],
        project_id=row["project_id"],
        project_name=row["project_name"] if "project_name" in keys else "",
        requirement_db_id=row["requirement_db_id"],
        criterion_id=row["criterion_id"],
        requirement_id=row["requirement_id"],
        title=row["title"],
        description=row["description"],
        preconditions=parse_json_list(row["preconditions"]),
        expected_behavior=row["expected_behavior"],
        expected_outcome=row["expected_outcome"],
        priority=row["priority"],
        scenario_type=row["scenario_type"],
        status=row["status"],
        clarification_reason=row["clarification_reason"] if "clarification_reason" in keys else "",
        manual_override_reason=row["manual_override_reason"] if "manual_override_reason" in keys else "",
        quality_flags=parse_json_list(row["quality_flags"]) if "quality_flags" in keys else [],
        overlap_with=row["overlap_with"] if "overlap_with" in keys else "",
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        # T1: traceable criterion fields — default-safe for legacy rows
        test_objective=row["test_objective"] if "test_objective" in keys else "",
        source_requirement_ref=row["source_requirement_ref"] if "source_requirement_ref" in keys else "",
    )


def _load_audit_context(
    conn: sqlite3.Connection,
    project_id: int,
) -> tuple[dict[str, SavedRequirement], list[AmbiguityIssueRecord]]:
    req_rows = conn.execute(
        "SELECT * FROM requirements WHERE project_id = ? ORDER BY id ASC",
        (project_id,),
    ).fetchall()
    reqs_by_id: dict[str, SavedRequirement] = {}
    for r in req_rows:
        reqs_by_id[r["requirement_id"].strip().lower()] = SavedRequirement(
            id=r["id"],
            project_id=r["project_id"],
            requirement_id=r["requirement_id"],
            title=r["title"],
            requirement_description=r["requirement_description"],
            requirement_category=r["requirement_category"],
            user_story=r["user_story"],
            functional_requirements=parse_json_list(r["functional_requirements"]),
            non_functional_requirements=parse_json_list(r["non_functional_requirements"]),
            acceptance_conditions=parse_json_list(r["acceptance_conditions"]),
            business_rules=parse_json_list(r["business_rules"]),
            edge_cases=parse_json_list(r["edge_cases"]),
            analysis_status=r["analysis_status"],
            created_at=r["created_at"],
        )

    issue_rows = conn.execute(
        "SELECT * FROM ambiguity_issues WHERE project_id = ? ORDER BY id ASC",
        (project_id,),
    ).fetchall()
    issues = [
        AmbiguityIssueRecord(
            id=ir["id"],
            project_id=ir["project_id"],
            requirement_db_id=ir["requirement_db_id"],
            issue_id=ir["issue_id"],
            requirement_id=ir["requirement_id"],
            original_requirement=ir["original_requirement"],
            issue_category=ir["issue_category"],
            severity=ir["severity"],
            explanation=ir["explanation"],
            why_clarification_needed=ir["why_clarification_needed"],
            suggested_clarification_question=ir["suggested_clarification_question"],
            improved_requirement_example=ir["improved_requirement_example"],
            status=ir["status"],
            improvement_approved=bool(ir["improvement_approved"]),
            created_at=ir["created_at"],
            updated_at=ir["updated_at"],
        )
        for ir in issue_rows
    ]
    return reqs_by_id, issues


def reconcile_criteria_in_conn(conn: sqlite3.Connection, project_id: int) -> int:
    """Re-audit criteria in a project, repair parent FKs, flag overlaps, and enforce clarification status."""
    reqs_by_id, issues = _load_audit_context(conn, project_id)
    rows = conn.execute(
        "SELECT * FROM acceptance_criteria WHERE project_id = ? ORDER BY id ASC",
        (project_id,),
    ).fetchall()
    if not rows:
        return 0

    records = [_row_to_acceptance_criterion(r) for r in rows]
    overlaps = find_overlapping_criteria(records)
    now = utc_now_str()
    updated_count = 0

    for crit in records:
        req_obj = reqs_by_id.get(crit.requirement_id.strip().lower())
        expected_req_db_id = req_obj.id if req_obj is not None else None
        overlap_id = overlaps.get(crit.criterion_id, "")
        audit = audit_criterion_against_requirement(
            crit,
            requirement=req_obj,
            open_issues=issues,
            overlap_with=overlap_id,
        )

        new_status = crit.status
        new_clar_reason = "; ".join(audit.clarification_reasons)
        if crit.status != "Rejected":
            if audit.requires_clarification and not crit.manual_override_reason.strip():
                new_status = "Requires Clarification"
            elif crit.status == "Requires Clarification" and not audit.requires_clarification:
                new_status = "Draft"
                new_clar_reason = ""

        new_flags_json = json.dumps(audit.quality_flags)
        old_flags_json = json.dumps(crit.quality_flags)
        changed = (
            crit.requirement_db_id != expected_req_db_id
            or crit.status != new_status
            or crit.clarification_reason != new_clar_reason
            or old_flags_json != new_flags_json
            or crit.overlap_with != overlap_id
        )
        if not changed:
            continue

        conn.execute(
            """
            UPDATE acceptance_criteria
            SET requirement_db_id = ?,
                status = ?,
                clarification_reason = ?,
                quality_flags = ?,
                overlap_with = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (
                expected_req_db_id,
                new_status,
                new_clar_reason,
                new_flags_json,
                overlap_id,
                now,
                crit.id,
            ),
        )
        if crit.status != new_status:
            insert_audit_event(
                conn,
                project_id=project_id,
                entity_type="AcceptanceCriterion",
                entity_id=crit.criterion_id,
                action="Clarification Audit Transition",
                previous_status=crit.status,
                new_status=new_status,
                reason=new_clar_reason or "Ambiguity resolved",
                created_at=now,
            )
            if new_status != "Approved":
                conn.execute(
                    """
                    UPDATE gherkin_scenarios
                    SET status = 'Draft', updated_at = ?
                    WHERE project_id = ? AND (criterion_db_id = ? OR LOWER(criterion_id) = LOWER(?))
                      AND status = 'Approved'
                    """,
                    (now, project_id, crit.id, crit.criterion_id),
                )
        updated_count += 1

    sync_project_metrics(conn, project_id)
    return updated_count


def reconcile_project_criteria(
    project_id: int,
    db_path: Path = DEFAULT_DB_PATH,
) -> int:
    """Public wrapper running quality, duplicate, and ambiguity reconciliation for a project."""
    with get_connection(db_path) as conn:
        require_project_name(conn, project_id)
        return reconcile_criteria_in_conn(conn, project_id)


def save_acceptance_criteria(
    project_id: int,
    items: list[GeneratedAcceptanceCriterion],
    db_path: Path = DEFAULT_DB_PATH,
) -> list[AcceptanceCriterionRecord]:
    """Persist generated acceptance criteria, blocking duplicates and flagging unresolved ambiguity."""
    if not items:
        return []

    now = utc_now_str()
    inserted_ids: list[int] = []

    with get_connection(db_path) as conn:
        project_name = require_project_name(conn, project_id)
        reqs_by_id, issues = _load_audit_context(conn, project_id)

        existing_rows = conn.execute(
            "SELECT * FROM acceptance_criteria WHERE project_id = ? ORDER BY id ASC",
            (project_id,),
        ).fetchall()
        existing_records = [_row_to_acceptance_criterion(r) for r in existing_rows]

        for item in items:
            if any(
                ex.criterion_id.strip().lower() == item.criterion_id.strip().lower()
                or is_semantic_duplicate(ex, item)
                for ex in existing_records
            ):
                continue

            req_obj = reqs_by_id.get(item.requirement_id.strip().lower())
            req_db_id = req_obj.id if req_obj is not None else None
            audit = audit_criterion_against_requirement(
                item,
                requirement=req_obj,
                open_issues=issues,
            )
            initial_status: ApprovalStatus = (
                "Requires Clarification" if audit.requires_clarification else "Draft"
            )
            clar_reason = "; ".join(audit.clarification_reasons)
            flags_json = json.dumps(audit.quality_flags)

            cursor = conn.execute(
                """
                INSERT INTO acceptance_criteria (
                    project_id,
                    requirement_db_id,
                    criterion_id,
                    requirement_id,
                    title,
                    description,
                    preconditions,
                    expected_behavior,
                    expected_outcome,
                    priority,
                    scenario_type,
                    status,
                    clarification_reason,
                    manual_override_reason,
                    quality_flags,
                    overlap_with,
                    test_objective,
                    source_requirement_ref,
                    created_at,
                    updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, '', ?, ?, ?, ?)
                """,
                (
                    project_id,
                    req_db_id,
                    item.criterion_id,
                    item.requirement_id,
                    item.title,
                    item.description,
                    json.dumps(item.preconditions),
                    item.expected_behavior,
                    item.expected_outcome,
                    item.priority,
                    item.scenario_type,
                    initial_status,
                    clar_reason,
                    flags_json,
                    item.test_objective or f"Verify {item.title.strip().rstrip('.')}"[:500],
                    item.source_requirement_ref or item.requirement_id,
                    now,
                    now,
                ),
            )
            new_id = int(cursor.lastrowid)
            inserted_ids.append(new_id)
            existing_records.append(
                AcceptanceCriterionRecord(
                    id=new_id,
                    project_id=project_id,
                    requirement_db_id=req_db_id,
                    criterion_id=item.criterion_id,
                    requirement_id=item.requirement_id,
                    title=item.title,
                    description=item.description,
                    preconditions=item.preconditions,
                    expected_behavior=item.expected_behavior,
                    expected_outcome=item.expected_outcome,
                    priority=item.priority,
                    scenario_type=item.scenario_type,
                    status=initial_status,
                    clarification_reason=clar_reason,
                    quality_flags=audit.quality_flags,
                    created_at=now,
                    updated_at=now,
                    test_objective=item.test_objective or f"Verify {item.title.strip().rstrip('.')}"[:500],
                    source_requirement_ref=item.source_requirement_ref or item.requirement_id,
                )
            )
            if initial_status == "Requires Clarification":
                insert_audit_event(
                    conn,
                    project_id=project_id,
                    entity_type="AcceptanceCriterion",
                    entity_id=item.criterion_id,
                    action="Flagged Requires Clarification",
                    new_status=initial_status,
                    reason=clar_reason,
                    created_at=now,
                )

        if not inserted_ids:
            return []

        sync_project_metrics(conn, project_id)
        insert_activity_log(
            conn,
            project_id=project_id,
            project_name=project_name,
            action="Acceptance Criteria Generated",
            details=f"Saved {len(inserted_ids)} acceptance criterion(s) to SQLite.",
            created_at=now,
        )

        placeholders = ",".join("?" for _ in inserted_ids)
        rows = conn.execute(
            f"""
            SELECT ac.*, p.name AS project_name
            FROM acceptance_criteria ac
            JOIN projects p ON p.id = ac.project_id
            WHERE ac.id IN ({placeholders})
            ORDER BY ac.id DESC
            """,
            inserted_ids,
        ).fetchall()

    return [_row_to_acceptance_criterion(row) for row in rows]


def list_acceptance_criteria(
    project_id: int | None = None,
    priority: str | None = None,
    status: str | None = None,
    scenario_type: str | None = None,
    limit: int = 200,
    db_path: Path = DEFAULT_DB_PATH,
) -> list[AcceptanceCriterionRecord]:
    """Query stored acceptance criteria with optional project, priority, status, and scenario-type filters."""
    clauses: list[str] = []
    params: list[object] = []

    if project_id is not None:
        clauses.append("ac.project_id = ?")
        params.append(project_id)
    if priority and priority != "All":
        clauses.append("ac.priority = ?")
        params.append(priority)
    if status and status != "All":
        clauses.append("ac.status = ?")
        params.append(status)
    if scenario_type and scenario_type != "All":
        clauses.append("ac.scenario_type = ?")
        params.append(scenario_type)

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    params.append(limit)

    with get_connection(db_path) as conn:
        rows = conn.execute(
            f"""
            SELECT ac.*, p.name AS project_name
            FROM acceptance_criteria ac
            JOIN projects p ON p.id = ac.project_id
            {where_sql}
            ORDER BY
                CASE ac.priority WHEN 'High' THEN 1 WHEN 'Medium' THEN 2 ELSE 3 END,
                ac.id DESC
            LIMIT ?
            """,
            params,
        ).fetchall()

    return [_row_to_acceptance_criterion(row) for row in rows]


def update_acceptance_criterion(
    record_id: int,
    title: str,
    description: str,
    expected_behavior: str,
    expected_outcome: str,
    priority: str,
    status: ApprovalStatus,
    db_path: Path = DEFAULT_DB_PATH,
    manual_override_reason: str = "",
    reconfirm_approval: bool = False,
) -> AcceptanceCriterionRecord | None:
    """Update an acceptance criterion, enforcing ambiguity gates, material-edit invalidation, and audit logs."""
    now = utc_now_str()
    clean_title = title.strip()
    clean_desc = description.strip()
    clean_behavior = expected_behavior.strip()
    clean_outcome = expected_outcome.strip()
    clean_override = (manual_override_reason or "").strip()

    with get_connection(db_path) as conn:
        old_row = conn.execute(
            "SELECT * FROM acceptance_criteria WHERE id = ?",
            (record_id,),
        ).fetchone()
        if old_row is None:
            return None

        old = _row_to_acceptance_criterion(old_row)
        reqs_by_id, issues = _load_audit_context(conn, old.project_id)
        req_obj = reqs_by_id.get(old.requirement_id.strip().lower())

        candidate = old.model_copy(
            update={
                "title": clean_title,
                "description": clean_desc,
                "expected_behavior": clean_behavior,
                "expected_outcome": clean_outcome,
                "priority": priority,
            }
        )
        audit = audit_criterion_against_requirement(
            candidate,
            requirement=req_obj,
            open_issues=issues,
            overlap_with=old.overlap_with,
        )

        materially_edited = (
            clean_title != old.title
            or clean_desc != old.description
            or clean_behavior != old.expected_behavior
            or clean_outcome != old.expected_outcome
            or priority != old.priority
        )

        effective_status: ApprovalStatus = status
        effective_override = clean_override or (
            old.manual_override_reason if not materially_edited else ""
        )
        clar_reason = "; ".join(audit.clarification_reasons)
        action_label = "Criterion Updated"

        # Invalidate prior approval when an already-Approved criterion is materially edited
        if old.status == "Approved" and materially_edited and status == "Approved" and not reconfirm_approval:
            effective_status = "Requires Clarification" if audit.requires_clarification else "Draft"
            effective_override = ""
            action_label = "Material Edit Invalidated Approval"
        elif effective_status == "Approved" and audit.requires_clarification:
            if len(effective_override) < 10:
                raise ValueError(
                    "Cannot approve criterion with unresolved ambiguity or unmeasurable thresholds "
                    "without a documented override reason (at least 10 characters)."
                )
            action_label = "Manual Override Approved"
        elif effective_status != old.status:
            action_label = f"Status Changed ({old.status} -> {effective_status})"

        if effective_status == "Rejected":
            clar_reason = ""

        conn.execute(
            """
            UPDATE acceptance_criteria
            SET title = ?,
                description = ?,
                expected_behavior = ?,
                expected_outcome = ?,
                priority = ?,
                status = ?,
                clarification_reason = ?,
                manual_override_reason = ?,
                quality_flags = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (
                clean_title,
                clean_desc,
                clean_behavior,
                clean_outcome,
                priority,
                effective_status,
                clar_reason,
                effective_override,
                json.dumps(audit.quality_flags),
                now,
                record_id,
            ),
        )

        # Invalidate downstream approved scenarios if criterion is no longer Approved or materially edited
        if old.status == "Approved" and (effective_status != "Approved" or materially_edited):
            conn.execute(
                """
                UPDATE gherkin_scenarios
                SET status = 'Draft', updated_at = ?
                WHERE project_id = ? AND (criterion_db_id = ? OR LOWER(criterion_id) = LOWER(?))
                  AND status = 'Approved'
                """,
                (now, old.project_id, record_id, old.criterion_id),
            )

        if old.status != effective_status or materially_edited:
            insert_audit_event(
                conn,
                project_id=old.project_id,
                entity_type="AcceptanceCriterion",
                entity_id=old.criterion_id,
                action=action_label,
                previous_status=old.status,
                new_status=effective_status,
                reason=effective_override or clar_reason,
                details=f"Title: {clean_title}",
                created_at=now,
            )

        sync_project_metrics(conn, old.project_id)
        row = conn.execute(
            """
            SELECT ac.*, p.name AS project_name
            FROM acceptance_criteria ac
            JOIN projects p ON p.id = ac.project_id
            WHERE ac.id = ?
            """,
            (record_id,),
        ).fetchone()

    return _row_to_acceptance_criterion(row) if row is not None else None


def delete_acceptance_criterion(
    record_id: int,
    db_path: Path = DEFAULT_DB_PATH,
) -> bool:
    """Delete an acceptance criterion and cascade-clean dependent Gherkin/Playwright children."""
    now = utc_now_str()
    with get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM acceptance_criteria WHERE id = ?",
            (record_id,),
        ).fetchone()
        if row is None:
            return False

        project_id = int(row["project_id"])
        criterion_id = str(row["criterion_id"])
        project_name = require_project_name(conn, project_id)

        scn_rows = conn.execute(
            """
            SELECT id, scenario_id FROM gherkin_scenarios
            WHERE project_id = ? AND (criterion_db_id = ? OR LOWER(criterion_id) = LOWER(?))
            """,
            (project_id, record_id, criterion_id),
        ).fetchall()
        scn_ids = [int(s["id"]) for s in scn_rows]
        scn_codes = [str(s["scenario_id"]).lower() for s in scn_rows]

        if scn_ids or scn_codes:
            pw_rows = conn.execute(
                "SELECT id, scenario_db_id, scenario_id FROM playwright_tests WHERE project_id = ?",
                (project_id,),
            ).fetchall()
            pw_ids_to_del = [
                int(pw["id"])
                for pw in pw_rows
                if pw["scenario_db_id"] in scn_ids or str(pw["scenario_id"]).lower() in scn_codes
            ]
            if pw_ids_to_del:
                ph = ",".join("?" for _ in pw_ids_to_del)
                conn.execute(
                    f"DELETE FROM test_execution_results WHERE playwright_test_db_id IN ({ph})",
                    pw_ids_to_del,
                )
                conn.execute(
                    f"DELETE FROM playwright_tests WHERE id IN ({ph})",
                    pw_ids_to_del,
                )
            if scn_ids:
                ph_s = ",".join("?" for _ in scn_ids)
                conn.execute(
                    f"DELETE FROM gherkin_scenarios WHERE id IN ({ph_s})",
                    scn_ids,
                )

        conn.execute("DELETE FROM acceptance_criteria WHERE id = ?", (record_id,))
        reconcile_criteria_in_conn(conn, project_id)
        insert_audit_event(
            conn,
            project_id=project_id,
            entity_type="AcceptanceCriterion",
            entity_id=criterion_id,
            action="Criterion Deleted",
            previous_status=str(row["status"]),
            new_status="Deleted",
            details=f"Deleted criterion and {len(scn_ids)} linked scenario(s).",
            created_at=now,
        )
        insert_activity_log(
            conn,
            project_id=project_id,
            project_name=project_name,
            action="Acceptance Criterion Deleted",
            details=f"Removed {criterion_id} and dependent downstream items.",
            created_at=now,
        )
    return True


def _row_to_gherkin_scenario(row: sqlite3.Row) -> GherkinScenarioRecord:
    return GherkinScenarioRecord(
        id=row["id"],
        project_id=row["project_id"],
        project_name=row["project_name"] if "project_name" in row.keys() else "",
        requirement_db_id=row["requirement_db_id"],
        criterion_db_id=row["criterion_db_id"],
        scenario_id=row["scenario_id"],
        requirement_id=row["requirement_id"],
        criterion_id=row["criterion_id"],
        feature_title=row["feature_title"],
        scenario_title=row["scenario_title"],
        scenario_type=row["scenario_type"],
        test_category=row["test_category"],
        gherkin_text=row["gherkin_text"],
        status=row["status"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        reanalysis_note=row["reanalysis_note"] if "reanalysis_note" in row.keys() else "",
    )


def save_gherkin_scenarios(
    project_id: int,
    items: list[GeneratedGherkinScenario],
    db_path: Path = DEFAULT_DB_PATH,
) -> list[GherkinScenarioRecord]:
    """Persist Gherkin BDD scenarios linked strictly to Approved requirements and criteria."""
    if not items:
        return []

    now = utc_now_str()
    inserted_ids: list[int] = []

    with get_connection(db_path) as conn:
        project_name = require_project_name(conn, project_id)

        for item in items:
            existing = conn.execute(
                """
                SELECT id FROM gherkin_scenarios
                WHERE project_id = ?
                  AND (
                    LOWER(scenario_id) = LOWER(?)
                    OR (
                        LOWER(requirement_id) = LOWER(?)
                        AND LOWER(criterion_id) = LOWER(?)
                        AND LOWER(scenario_title) = LOWER(?)
                    )
                  )
                LIMIT 1
                """,
                (
                    project_id,
                    item.scenario_id,
                    item.requirement_id,
                    item.criterion_id,
                    item.scenario_title,
                ),
            ).fetchone()
            if existing is not None:
                continue

            req_row = conn.execute(
                """
                SELECT id, analysis_status FROM requirements
                WHERE project_id = ? AND LOWER(requirement_id) = LOWER(?)
                ORDER BY id DESC LIMIT 1
                """,
                (project_id, item.requirement_id),
            ).fetchone()
            req_db_id = int(req_row["id"]) if req_row is not None else None

            crit_row = conn.execute(
                """
                SELECT id, status FROM acceptance_criteria
                WHERE project_id = ? AND LOWER(criterion_id) = LOWER(?)
                ORDER BY id DESC LIMIT 1
                """,
                (project_id, item.criterion_id),
            ).fetchone()
            if crit_row is not None and crit_row["status"] != "Approved":
                raise ValueError(
                    f"Cannot save scenario '{item.scenario_id}': linked criterion "
                    f"'{item.criterion_id}' has status '{crit_row['status']}'."
                )
            crit_db_id = int(crit_row["id"]) if crit_row is not None else None

            cursor = conn.execute(
                """
                INSERT INTO gherkin_scenarios (
                    project_id,
                    requirement_db_id,
                    criterion_db_id,
                    scenario_id,
                    requirement_id,
                    criterion_id,
                    feature_title,
                    scenario_title,
                    scenario_type,
                    test_category,
                    gherkin_text,
                    status,
                    created_at,
                    updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Draft', ?, ?)
                """,
                (
                    project_id,
                    req_db_id,
                    crit_db_id,
                    item.scenario_id,
                    item.requirement_id,
                    item.criterion_id,
                    item.feature_title,
                    item.scenario_title,
                    item.scenario_type,
                    item.test_category,
                    item.gherkin_text,
                    now,
                    now,
                ),
            )
            inserted_ids.append(int(cursor.lastrowid))

        if not inserted_ids:
            return []

        sync_project_metrics(conn, project_id)
        insert_activity_log(
            conn,
            project_id=project_id,
            project_name=project_name,
            action="Gherkin Scenarios Generated",
            details=f"Saved {len(inserted_ids)} BDD scenario(s) to SQLite.",
            created_at=now,
        )

        placeholders = ",".join("?" for _ in inserted_ids)
        rows = conn.execute(
            f"""
            SELECT gs.*, p.name AS project_name
            FROM gherkin_scenarios gs
            JOIN projects p ON p.id = gs.project_id
            WHERE gs.id IN ({placeholders})
            ORDER BY gs.id DESC
            """,
            inserted_ids,
        ).fetchall()

    return [_row_to_gherkin_scenario(row) for row in rows]


def list_gherkin_scenarios(
    project_id: int | None = None,
    status: str | None = None,
    limit: int = 200,
    db_path: Path = DEFAULT_DB_PATH,
) -> list[GherkinScenarioRecord]:
    """Query persisted Gherkin scenarios with optional project and status filters."""
    clauses: list[str] = []
    params: list[object] = []

    if project_id is not None:
        clauses.append("gs.project_id = ?")
        params.append(project_id)
    if status and status != "All":
        clauses.append("gs.status = ?")
        params.append(status)

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    params.append(limit)

    with get_connection(db_path) as conn:
        rows = conn.execute(
            f"""
            SELECT gs.*, p.name AS project_name
            FROM gherkin_scenarios gs
            JOIN projects p ON p.id = gs.project_id
            {where_sql}
            ORDER BY gs.id DESC
            LIMIT ?
            """,
            params,
        ).fetchall()

    return [_row_to_gherkin_scenario(row) for row in rows]


def list_approved_gherkin_scenarios(
    project_id: int | None = None,
    limit: int = 200,
    db_path: Path = DEFAULT_DB_PATH,
) -> list[GherkinScenarioRecord]:
    """Return Approved Gherkin scenarios whose parent criterion (if linked) is still Approved."""
    clauses = ["gs.status = 'Approved'"]
    params: list[object] = []
    if project_id is not None:
        clauses.append("gs.project_id = ?")
        params.append(project_id)
    clauses.append("(ac.id IS NULL OR ac.status = 'Approved')")
    where_sql = f"WHERE {' AND '.join(clauses)}"
    params.append(limit)

    with get_connection(db_path) as conn:
        rows = conn.execute(
            f"""
            SELECT gs.*, p.name AS project_name
            FROM gherkin_scenarios gs
            JOIN projects p ON p.id = gs.project_id
            LEFT JOIN acceptance_criteria ac ON ac.id = gs.criterion_db_id
            {where_sql}
            ORDER BY gs.id DESC
            LIMIT ?
            """,
            params,
        ).fetchall()

    return [_row_to_gherkin_scenario(row) for row in rows]


def update_gherkin_scenario(
    record_id: int,
    scenario_title: str,
    gherkin_text: str,
    status: ApprovalStatus,
    db_path: Path = DEFAULT_DB_PATH,
    reconfirm_approval: bool = False,
) -> GherkinScenarioRecord | None:
    """Update an edited Gherkin scenario, invalidating prior approval on material edits."""
    now = utc_now_str()
    clean_title = scenario_title.strip()
    clean_text = gherkin_text.strip()

    with get_connection(db_path) as conn:
        old_row = conn.execute(
            "SELECT * FROM gherkin_scenarios WHERE id = ?",
            (record_id,),
        ).fetchone()
        if old_row is None:
            return None

        materially_edited = (
            clean_title != old_row["scenario_title"]
            or clean_text != old_row["gherkin_text"]
        )
        effective_status: ApprovalStatus = status
        if old_row["status"] == "Approved" and materially_edited and status == "Approved" and not reconfirm_approval:
            effective_status = "Draft"

        if effective_status == "Approved" and old_row["criterion_db_id"] is not None:
            crit_row = conn.execute(
                "SELECT status FROM acceptance_criteria WHERE id = ?",
                (old_row["criterion_db_id"],),
            ).fetchone()
            if crit_row is not None and crit_row["status"] != "Approved":
                raise ValueError(
                    f"Cannot approve scenario: parent criterion has status '{crit_row['status']}'."
                )

        conn.execute(
            """
            UPDATE gherkin_scenarios
            SET scenario_title = ?,
                gherkin_text = ?,
                status = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (clean_title, clean_text, effective_status, now, record_id),
        )

        if old_row["status"] == "Approved" and (effective_status != "Approved" or materially_edited):
            conn.execute(
                """
                UPDATE playwright_tests
                SET status = 'Draft', updated_at = ?
                WHERE project_id = ? AND (scenario_db_id = ? OR LOWER(scenario_id) = LOWER(?))
                  AND status = 'Approved'
                """,
                (now, old_row["project_id"], record_id, old_row["scenario_id"]),
            )

        if old_row["status"] != effective_status or materially_edited:
            insert_audit_event(
                conn,
                project_id=int(old_row["project_id"]),
                entity_type="GherkinScenario",
                entity_id=str(old_row["scenario_id"]),
                action="Scenario Updated",
                previous_status=str(old_row["status"]),
                new_status=effective_status,
                details=clean_title,
                created_at=now,
            )

        row = conn.execute(
            """
            SELECT gs.*, p.name AS project_name
            FROM gherkin_scenarios gs
            JOIN projects p ON p.id = gs.project_id
            WHERE gs.id = ?
            """,
            (record_id,),
        ).fetchone()

    return _row_to_gherkin_scenario(row) if row is not None else None


def delete_gherkin_scenario(
    record_id: int,
    db_path: Path = DEFAULT_DB_PATH,
) -> bool:
    """Delete a Gherkin scenario and cascade-clean dependent Playwright tests/results."""
    now = utc_now_str()
    with get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM gherkin_scenarios WHERE id = ?",
            (record_id,),
        ).fetchone()
        if row is None:
            return False
        project_id = int(row["project_id"])
        scenario_id = str(row["scenario_id"])

        pw_rows = conn.execute(
            """
            SELECT id FROM playwright_tests
            WHERE project_id = ? AND (scenario_db_id = ? OR LOWER(scenario_id) = LOWER(?))
            """,
            (project_id, record_id, scenario_id),
        ).fetchall()
        pw_ids = [int(p["id"]) for p in pw_rows]
        if pw_ids:
            ph = ",".join("?" for _ in pw_ids)
            conn.execute(
                f"DELETE FROM test_execution_results WHERE playwright_test_db_id IN ({ph})",
                pw_ids,
            )
            conn.execute(f"DELETE FROM playwright_tests WHERE id IN ({ph})", pw_ids)

        conn.execute("DELETE FROM gherkin_scenarios WHERE id = ?", (record_id,))
        sync_project_metrics(conn, project_id)
        insert_audit_event(
            conn,
            project_id=project_id,
            entity_type="GherkinScenario",
            entity_id=scenario_id,
            action="Scenario Deleted",
            previous_status=str(row["status"]),
            new_status="Deleted",
            created_at=now,
        )
    return True


def _row_to_playwright_test(row: sqlite3.Row) -> PlaywrightTestRecord:
    return PlaywrightTestRecord(
        id=row["id"],
        project_id=row["project_id"],
        project_name=row["project_name"] if "project_name" in row.keys() else "",
        requirement_db_id=row["requirement_db_id"],
        scenario_db_id=row["scenario_db_id"],
        test_id=row["test_id"],
        requirement_id=row["requirement_id"],
        criterion_id=row["criterion_id"],
        scenario_id=row["scenario_id"],
        test_description=row["test_description"],
        assertions=parse_json_list(row["assertions"]),
        script_code=row["script_code"],
        status=row["status"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        reanalysis_note=row["reanalysis_note"] if "reanalysis_note" in row.keys() else "",
    )


def _row_to_execution_result(row: sqlite3.Row) -> TestExecutionRecord:
    keys = set(row.keys())
    return TestExecutionRecord(
        id=row["id"],
        project_id=row["project_id"],
        project_name=row["project_name"] if "project_name" in keys else "",
        playwright_test_db_id=row["playwright_test_db_id"],
        test_id=row["test_id"],
        requirement_id=row["requirement_id"],
        scenario_id=row["scenario_id"],
        execution_status=row["execution_status"],
        duration_ms=int(row["duration_ms"]),
        error_message=row["error_message"],
        stdout_summary=row["stdout_summary"],
        target_url=row["target_url"],
        executed_at=row["executed_at"],
        # T1: enrichment fields — default-safe for legacy rows
        test_objective=row["test_objective"] if "test_objective" in keys else "",
        expected_result=row["expected_result"] if "expected_result" in keys else "",
        actual_result=row["actual_result"] if "actual_result" in keys else "",
        relevant_assertion=row["relevant_assertion"] if "relevant_assertion" in keys else "",
        browser_evidence=row["browser_evidence"] if "browser_evidence" in keys else "",
        ai_diagnosis=row["ai_diagnosis"] if "ai_diagnosis" in keys else "",
        # T8: structured failure details — default-safe for legacy rows
        failure_category=row["failure_category"] if "failure_category" in keys else "",
        stack_trace=row["stack_trace"] if "stack_trace" in keys else "",
        failed_step=row["failed_step"] if "failed_step" in keys else "",
        likely_root_cause=row["likely_root_cause"] if "likely_root_cause" in keys else "",
        recommended_action=row["recommended_action"] if "recommended_action" in keys else "",
    )


def save_playwright_tests(
    project_id: int,
    items: list[GeneratedPlaywrightTest],
    db_path: Path = DEFAULT_DB_PATH,
) -> list[PlaywrightTestRecord]:
    """Persist generated Playwright E2E scripts linked to requirements and approved scenarios."""
    if not items:
        return []

    now = utc_now_str()
    inserted_ids: list[int] = []

    with get_connection(db_path) as conn:
        project_name = require_project_name(conn, project_id)

        for item in items:
            existing = conn.execute(
                """
                SELECT id FROM playwright_tests
                WHERE project_id = ?
                  AND (
                    LOWER(test_id) = LOWER(?)
                    OR (LOWER(scenario_id) = LOWER(?) AND LOWER(test_description) = LOWER(?))
                  )
                LIMIT 1
                """,
                (project_id, item.test_id, item.scenario_id, item.test_description),
            ).fetchone()
            if existing is not None:
                continue

            req_row = conn.execute(
                """
                SELECT id FROM requirements
                WHERE project_id = ? AND LOWER(requirement_id) = LOWER(?)
                ORDER BY id DESC LIMIT 1
                """,
                (project_id, item.requirement_id),
            ).fetchone()
            req_db_id = int(req_row["id"]) if req_row is not None else None

            scn_row = conn.execute(
                """
                SELECT id, status FROM gherkin_scenarios
                WHERE project_id = ? AND LOWER(scenario_id) = LOWER(?)
                ORDER BY id DESC LIMIT 1
                """,
                (project_id, item.scenario_id),
            ).fetchone()
            if scn_row is not None and scn_row["status"] != "Approved":
                raise ValueError(
                    f"Cannot save Playwright test '{item.test_id}': scenario '{item.scenario_id}' is '{scn_row['status']}'."
                )
            scn_db_id = int(scn_row["id"]) if scn_row is not None else None

            cursor = conn.execute(
                """
                INSERT INTO playwright_tests (
                    project_id,
                    requirement_db_id,
                    scenario_db_id,
                    test_id,
                    requirement_id,
                    criterion_id,
                    scenario_id,
                    test_description,
                    assertions,
                    script_code,
                    status,
                    created_at,
                    updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Draft', ?, ?)
                """,
                (
                    project_id,
                    req_db_id,
                    scn_db_id,
                    item.test_id,
                    item.requirement_id,
                    item.criterion_id,
                    item.scenario_id,
                    item.test_description,
                    json.dumps(item.assertions),
                    item.script_code,
                    now,
                    now,
                ),
            )
            inserted_ids.append(int(cursor.lastrowid))

        if not inserted_ids:
            return []

        insert_activity_log(
            conn,
            project_id=project_id,
            project_name=project_name,
            action="Playwright Tests Generated",
            details=f"Saved {len(inserted_ids)} Playwright E2E test script(s) to SQLite.",
            created_at=now,
        )

        placeholders = ",".join("?" for _ in inserted_ids)
        rows = conn.execute(
            f"""
            SELECT pt.*, p.name AS project_name
            FROM playwright_tests pt
            JOIN projects p ON p.id = pt.project_id
            WHERE pt.id IN ({placeholders})
            ORDER BY pt.id DESC
            """,
            inserted_ids,
        ).fetchall()

    return [_row_to_playwright_test(row) for row in rows]


def list_playwright_tests(
    project_id: int | None = None,
    status: str | None = None,
    limit: int = 200,
    db_path: Path = DEFAULT_DB_PATH,
) -> list[PlaywrightTestRecord]:
    """Query saved Playwright E2E scripts with optional project and status filters."""
    clauses: list[str] = []
    params: list[object] = []

    if project_id is not None:
        clauses.append("pt.project_id = ?")
        params.append(project_id)
    if status and status != "All":
        clauses.append("pt.status = ?")
        params.append(status)

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    params.append(limit)

    with get_connection(db_path) as conn:
        rows = conn.execute(
            f"""
            SELECT pt.*, p.name AS project_name
            FROM playwright_tests pt
            JOIN projects p ON p.id = pt.project_id
            {where_sql}
            ORDER BY pt.id DESC
            LIMIT ?
            """,
            params,
        ).fetchall()

    return [_row_to_playwright_test(row) for row in rows]


def update_playwright_test(
    record_id: int,
    test_description: str,
    script_code: str,
    status: ApprovalStatus,
    db_path: Path = DEFAULT_DB_PATH,
    reconfirm_approval: bool = False,
) -> PlaywrightTestRecord | None:
    """Update a Playwright test script, invalidating approval on material edits."""
    now = utc_now_str()
    clean_desc = test_description.strip()
    clean_code = script_code.strip()

    with get_connection(db_path) as conn:
        old_row = conn.execute(
            "SELECT * FROM playwright_tests WHERE id = ?",
            (record_id,),
        ).fetchone()
        if old_row is None:
            return None

        materially_edited = (
            clean_desc != old_row["test_description"]
            or clean_code != old_row["script_code"]
        )
        effective_status: ApprovalStatus = status
        if old_row["status"] == "Approved" and materially_edited and status == "Approved" and not reconfirm_approval:
            effective_status = "Draft"

        conn.execute(
            """
            UPDATE playwright_tests
            SET test_description = ?,
                script_code = ?,
                status = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (clean_desc, clean_code, effective_status, now, record_id),
        )

        if old_row["status"] != effective_status or materially_edited:
            insert_audit_event(
                conn,
                project_id=int(old_row["project_id"]),
                entity_type="PlaywrightTest",
                entity_id=str(old_row["test_id"]),
                action="Playwright Script Updated",
                previous_status=str(old_row["status"]),
                new_status=effective_status,
                details=clean_desc,
                created_at=now,
            )

        row = conn.execute(
            """
            SELECT pt.*, p.name AS project_name
            FROM playwright_tests pt
            JOIN projects p ON p.id = pt.project_id
            WHERE pt.id = ?
            """,
            (record_id,),
        ).fetchone()

    return _row_to_playwright_test(row) if row is not None else None


def delete_playwright_test(
    record_id: int,
    db_path: Path = DEFAULT_DB_PATH,
) -> bool:
    """Delete a Playwright test and its execution history cleanly."""
    now = utc_now_str()
    with get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM playwright_tests WHERE id = ?",
            (record_id,),
        ).fetchone()
        if row is None:
            return False
        project_id = int(row["project_id"])
        conn.execute(
            "DELETE FROM test_execution_results WHERE playwright_test_db_id = ?",
            (record_id,),
        )
        conn.execute("DELETE FROM playwright_tests WHERE id = ?", (record_id,))
        sync_project_metrics(conn, project_id)
        insert_audit_event(
            conn,
            project_id=project_id,
            entity_type="PlaywrightTest",
            entity_id=str(row["test_id"]),
            action="Playwright Test Deleted",
            previous_status=str(row["status"]),
            new_status="Deleted",
            created_at=now,
        )
    return True


def save_test_execution_result(
    project_id: int,
    playwright_test_db_id: int | None,
    test_id: str,
    requirement_id: str,
    scenario_id: str,
    execution_status: TestExecutionStatus,
    duration_ms: int,
    error_message: str = "",
    stdout_summary: str = "",
    target_url: str = "",
    # T1: execution enrichment fields — all optional, default ""
    test_objective: str = "",
    expected_result: str = "",
    actual_result: str = "",
    relevant_assertion: str = "",
    browser_evidence: str = "",
    ai_diagnosis: str = "",
    # T8: structured failure details — all optional, default ""
    failure_category: str = "",
    stack_trace: str = "",
    failed_step: str = "",
    likely_root_cause: str = "",
    recommended_action: str = "",
    db_path: Path = DEFAULT_DB_PATH,
) -> TestExecutionRecord:
    """Persist a Playwright execution run and update project pass/total metrics."""
    now = utc_now_str()
    with get_connection(db_path) as conn:
        project_name = require_project_name(conn, project_id)

        cursor = conn.execute(
            """
            INSERT INTO test_execution_results (
                project_id,
                playwright_test_db_id,
                test_id,
                requirement_id,
                scenario_id,
                execution_status,
                duration_ms,
                error_message,
                stdout_summary,
                target_url,
                executed_at,
                test_objective,
                expected_result,
                actual_result,
                relevant_assertion,
                browser_evidence,
                ai_diagnosis,
                failure_category,
                stack_trace,
                failed_step,
                likely_root_cause,
                recommended_action
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                project_id,
                playwright_test_db_id,
                test_id,
                requirement_id,
                scenario_id,
                execution_status,
                max(0, int(duration_ms)),
                error_message.strip(),
                stdout_summary.strip(),
                target_url.strip(),
                now,
                test_objective.strip(),
                expected_result.strip(),
                actual_result.strip(),
                relevant_assertion.strip(),
                browser_evidence.strip(),
                ai_diagnosis.strip(),
                failure_category.strip(),
                stack_trace.strip(),
                failed_step.strip(),
                likely_root_cause.strip(),
                recommended_action.strip(),
            ),
        )
        result_id = int(cursor.lastrowid)

        sync_project_metrics(conn, project_id)
        insert_activity_log(
            conn,
            project_id=project_id,
            project_name=project_name,
            action="Playwright Execution",
            details=f"{test_id} ({scenario_id}) finished with status {execution_status} in {duration_ms}ms.",
            created_at=now,
        )

        row = conn.execute(
            """
            SELECT ter.*, p.name AS project_name
            FROM test_execution_results ter
            JOIN projects p ON p.id = ter.project_id
            WHERE ter.id = ?
            """,
            (result_id,),
        ).fetchone()

    return _row_to_execution_result(row)


def list_test_execution_results(
    project_id: int | None = None,
    limit: int = 100,
    db_path: Path = DEFAULT_DB_PATH,
) -> list[TestExecutionRecord]:
    """Retrieve execution history ordered from most recent to oldest."""
    where_sql = "WHERE ter.project_id = ?" if project_id is not None else ""
    params: tuple[object, ...] = (project_id, limit) if project_id is not None else (limit,)

    with get_connection(db_path) as conn:
        rows = conn.execute(
            f"""
            SELECT ter.*, p.name AS project_name
            FROM test_execution_results ter
            JOIN projects p ON p.id = ter.project_id
            {where_sql}
            ORDER BY ter.id DESC
            LIMIT ?
            """,
            params,
        ).fetchall()

    return [_row_to_execution_result(row) for row in rows]
