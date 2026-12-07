"""T10: Duplicate-safe re-analysis of requirements.

A re-analysis pass for a requirement produces four categories of findings from Gemini:
  - Ambiguity issues
  - Acceptance criteria
  - Gherkin scenarios
  - Playwright tests

Re-running the same analysis must be idempotent.  Running it again after the
requirement text or spec changes must:

  - Insert new records for genuinely new findings.
  - Leave matched (fingerprint-identical) records entirely untouched.
  - Mark disappeared findings as Superseded (ambiguities) or add a
    reanalysis_note (gherkin / playwright) rather than deleting them.
  - Preserve reviewer decisions, edited_finding_json, audit history,
    and all original AI-generated columns.

A partial failure must roll back every change made in that run so the database
is never left in a partially updated state; each requirement is committed
independently so a failure on one requirement does not block others.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from src.config import DEFAULT_DB_PATH
from src.database.ambiguity_repo import EDITABLE_FINDING_FIELDS, _insert_issue_in_conn
from src.database.connection import get_connection
from src.database.helpers import (
    insert_activity_log,
    insert_audit_event,
    parse_json_list,
    require_project_name,
    utc_now_str,
)
from src.models.schemas import (
    AmbiguityIssueCreate,
    GeneratedAcceptanceCriterion,
    GeneratedGherkinScenario,
    GeneratedPlaywrightTest,


)

# ---------------------------------------------------------------------------
# Fingerprint helpers (all comparisons are case-insensitive / normalised)
# ---------------------------------------------------------------------------

def _norm(s: str) -> str:
    return " ".join((s or "").lower().split())


def ambiguity_fingerprint(item: AmbiguityIssueCreate) -> tuple[str, str, str]:
    """Stable fingerprint for an ambiguity finding: (req_id, category, explanation)."""
    return (
        _norm(item.requirement_id),
        _norm(item.issue_category),
        _norm(item.explanation),
    )


def criterion_fingerprint(item: GeneratedAcceptanceCriterion) -> tuple[str, str]:
    """Stable fingerprint for a criterion: (criterion_id, req_id).
    criterion_id is the primary key; a changed ID means a genuinely new record."""
    return (_norm(item.criterion_id), _norm(item.requirement_id))


def scenario_fingerprint(item: GeneratedGherkinScenario) -> tuple[str, str, str]:
    """Stable fingerprint for a scenario: (scenario_id, criterion_id, req_id)."""
    return (
        _norm(item.scenario_id),
        _norm(item.criterion_id),
        _norm(item.requirement_id),
    )


def test_fingerprint(item: GeneratedPlaywrightTest) -> tuple[str, str]:
    """Stable fingerprint for a Playwright test: (test_id, scenario_id)."""
    return (_norm(item.test_id), _norm(item.scenario_id))


# ---------------------------------------------------------------------------
# Per-requirement re-analysis result
# ---------------------------------------------------------------------------

@dataclass
class RequirementReanalysisResult:
    """Summary of one requirement's re-analysis pass."""

    requirement_id: str
    ambiguity_matched: int = 0
    ambiguity_new: int = 0
    ambiguity_superseded: int = 0
    criteria_matched: int = 0
    criteria_new: int = 0
    criteria_stale_noted: int = 0
    scenario_matched: int = 0
    scenario_new: int = 0
    scenario_stale_noted: int = 0
    test_matched: int = 0
    test_new: int = 0
    test_stale_noted: int = 0
    errors: list[str] = field(default_factory=list)

    @property
    def any_changed(self) -> bool:
        return any([
            self.ambiguity_new, self.ambiguity_superseded,
            self.criteria_new, self.criteria_stale_noted,
            self.scenario_new, self.scenario_stale_noted,
            self.test_new, self.test_stale_noted,
        ])


# ---------------------------------------------------------------------------
# Main re-analysis entry point
# ---------------------------------------------------------------------------

def reanalyze_requirement(
    project_id: int,
    requirement_id: str,
    new_ambiguity_issues: list[AmbiguityIssueCreate],
    new_criteria: list[GeneratedAcceptanceCriterion],
    new_scenarios: list[GeneratedGherkinScenario],
    new_tests: list[GeneratedPlaywrightTest],
    db_path: Path = DEFAULT_DB_PATH,
) -> RequirementReanalysisResult:
    """Reconcile a fresh AI analysis pass against existing persisted records.

    All writes for one requirement happen inside a single transaction.
    If anything raises, the transaction rolls back and the error is captured in the
    result rather than propagated, so callers can process other requirements.

    Rules:
    - Identical fingerprint → skip (idempotent).
    - New fingerprint → insert.
    - Existing fingerprint not in new results → mark stale / superseded.
    - Reviewer decisions, edited_finding_json, and audit events are never modified.
    """
    result = RequirementReanalysisResult(requirement_id=requirement_id)
    req_key = _norm(requirement_id)

    # Filter incoming items to this requirement only (defensive).
    new_ambiguity_issues = [
        i for i in new_ambiguity_issues
        if _norm(i.requirement_id) == req_key
    ]
    new_criteria = [
        c for c in new_criteria
        if _norm(c.requirement_id) == req_key
    ]
    new_scenarios = [
        s for s in new_scenarios
        if _norm(s.requirement_id) == req_key
    ]
    new_tests = [
        t for t in new_tests
        if _norm(t.requirement_id) == req_key
    ]

    try:
        with get_connection(db_path) as conn:
            project_name = require_project_name(conn, project_id)
            now = utc_now_str()

            _reconcile_ambiguities(
                conn, project_id, req_key, new_ambiguity_issues, result, now
            )
            _reconcile_criteria(
                conn, project_id, req_key, new_criteria, result, now
            )
            _reconcile_scenarios(
                conn, project_id, req_key, new_scenarios, result, now
            )
            _reconcile_tests(
                conn, project_id, req_key, new_tests, result, now
            )

            if result.any_changed:
                insert_activity_log(
                    conn,
                    project_id=project_id,
                    project_name=project_name,
                    action="Re-analysis Completed",
                    details=(
                        f"{requirement_id}: "
                        f"+{result.ambiguity_new} ambiguity, "
                        f"+{result.criteria_new} criteria, "
                        f"+{result.scenario_new} gherkin, "
                        f"+{result.test_new} tests; "
                        f"superseded/stale: {result.ambiguity_superseded}/"
                        f"{result.criteria_stale_noted}/"
                        f"{result.scenario_stale_noted}/"
                        f"{result.test_stale_noted}."
                    ),
                    created_at=now,
                )
    except Exception as exc:
        result.errors.append(str(exc))

    return result


# ---------------------------------------------------------------------------
# Stage reconcilers
# ---------------------------------------------------------------------------

def _reconcile_ambiguities(
    conn,
    project_id: int,
    req_key: str,
    new_items: list[AmbiguityIssueCreate],
    result: RequirementReanalysisResult,
    now: str,
) -> None:
    existing_rows = conn.execute(
        """
        SELECT id, requirement_id, issue_category, explanation,
               status, user_review_status, user_review_notes, edited_finding_json
        FROM ambiguity_issues
        WHERE project_id = ? AND LOWER(requirement_id) = ?
          AND status != 'Superseded'
        """,
        (project_id, req_key),
    ).fetchall()

    existing_fps: dict[tuple, int] = {}
    for row in existing_rows:
        fp = (
            _norm(row["requirement_id"]),
            _norm(row["issue_category"]),
            _norm(row["explanation"]),
        )
        existing_fps[fp] = int(row["id"])

    new_fps: set[tuple] = {ambiguity_fingerprint(i) for i in new_items}

    # Insert genuinely new findings.
    for item in new_items:
        fp = ambiguity_fingerprint(item)
        if fp not in existing_fps:
            _insert_issue_in_conn(conn, item, now)
            result.ambiguity_new += 1
        else:
            result.ambiguity_matched += 1

    # Mark disappeared findings Superseded (preserves reviewer decisions & edits).
    for fp, row_id in existing_fps.items():
        if fp not in new_fps:
            conn.execute(
                """
                UPDATE ambiguity_issues
                SET status = 'Superseded', updated_at = ?
                WHERE id = ? AND status NOT IN ('Resolved', 'Superseded')
                """,
                (now, row_id),
            )
            if conn.execute(
                "SELECT changes()"
            ).fetchone()[0]:
                result.ambiguity_superseded += 1
                insert_audit_event(
                    conn,
                    project_id=project_id,
                    entity_type="AmbiguityIssue",
                    entity_id=str(row_id),
                    action="Superseded by Re-analysis",
                    previous_status="Open",
                    new_status="Superseded",
                    reason="Finding not present in latest AI analysis pass.",
                    created_at=now,
                )


def _reconcile_criteria(
    conn,
    project_id: int,
    req_key: str,
    new_items: list[GeneratedAcceptanceCriterion],
    result: RequirementReanalysisResult,
    now: str,
) -> None:
    existing_rows = conn.execute(
        """
        SELECT id, criterion_id, requirement_id, status
        FROM acceptance_criteria
        WHERE project_id = ? AND LOWER(requirement_id) = ?
        """,
        (project_id, req_key),
    ).fetchall()

    # Build indexes.
    existing_by_fp: dict[tuple, dict] = {}
    for row in existing_rows:
        fp = (_norm(row["criterion_id"]), _norm(row["requirement_id"]))
        existing_by_fp[fp] = {"id": int(row["id"]), "status": row["status"]}

    new_fps: set[tuple] = set()
    for item in new_items:
        fp = criterion_fingerprint(item)
        new_fps.add(fp)
        if fp not in existing_by_fp:
            # Insert as a new criterion using the existing save path's INSERT
            # (without the full dedup + audit overhead – criteria are inserted raw
            # here; the reconcile_criteria_in_conn pass handles clarification audit).
            req_row = conn.execute(
                "SELECT id FROM requirements WHERE project_id = ? AND LOWER(requirement_id) = ? LIMIT 1",
                (project_id, req_key),
            ).fetchone()
            req_db_id = int(req_row["id"]) if req_row else None
            conn.execute(
                """
                INSERT INTO acceptance_criteria (
                    project_id, requirement_db_id, criterion_id, requirement_id,
                    title, description, preconditions, expected_behavior,
                    expected_outcome, priority, scenario_type, status,
                    clarification_reason, manual_override_reason, quality_flags,
                    overlap_with, test_objective, source_requirement_ref,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Draft', '', '', '[]', '', ?, ?, ?, ?)
                """,
                (
                    project_id, req_db_id, item.criterion_id, item.requirement_id,
                    item.title, item.description, json.dumps(item.preconditions),
                    item.expected_behavior, item.expected_outcome,
                    item.priority, item.scenario_type,
                    item.test_objective or f"Verify {item.title.strip().rstrip('.')}"[:500],
                    item.source_requirement_ref or item.requirement_id,
                    now, now,
                ),
            )
            result.criteria_new += 1
        else:
            result.criteria_matched += 1

    # Annotate stale criteria (not Rejected) that vanished from new analysis.
    # acceptance_criteria uses clarification_reason to surface the stale note
    # (no reanalysis_note column on that table; only gherkin/playwright have one).
    for fp, info in existing_by_fp.items():
        if fp not in new_fps and info["status"] != "Rejected":
            conn.execute(
                """
                UPDATE acceptance_criteria
                SET clarification_reason = CASE
                    WHEN clarification_reason = '' OR clarification_reason IS NULL
                    THEN 'Not present in latest re-analysis pass; review before use.'
                    ELSE clarification_reason || ' | Not present in latest re-analysis pass.'
                    END,
                    updated_at = ?
                WHERE id = ?
                """,
                (now, info["id"]),
            )
            result.criteria_stale_noted += 1


def _reconcile_scenarios(
    conn,
    project_id: int,
    req_key: str,
    new_items: list[GeneratedGherkinScenario],
    result: RequirementReanalysisResult,
    now: str,
) -> None:
    existing_rows = conn.execute(
        """
        SELECT id, scenario_id, criterion_id, requirement_id, status, reanalysis_note
        FROM gherkin_scenarios
        WHERE project_id = ? AND LOWER(requirement_id) = ?
        """,
        (project_id, req_key),
    ).fetchall()

    existing_by_fp: dict[tuple, dict] = {}
    for row in existing_rows:
        fp = (
            _norm(row["scenario_id"]),
            _norm(row["criterion_id"]),
            _norm(row["requirement_id"]),
        )
        existing_by_fp[fp] = {"id": int(row["id"]), "status": row["status"]}

    new_fps: set[tuple] = set()
    for item in new_items:
        fp = scenario_fingerprint(item)
        new_fps.add(fp)
        if fp not in existing_by_fp:
            req_row = conn.execute(
                "SELECT id FROM requirements WHERE project_id = ? AND LOWER(requirement_id) = ? LIMIT 1",
                (project_id, req_key),
            ).fetchone()
            req_db_id = int(req_row["id"]) if req_row else None
            crit_row = conn.execute(
                "SELECT id FROM acceptance_criteria WHERE project_id = ? AND LOWER(criterion_id) = ? LIMIT 1",
                (project_id, _norm(item.criterion_id)),
            ).fetchone()
            crit_db_id = int(crit_row["id"]) if crit_row else None
            conn.execute(
                """
                INSERT INTO gherkin_scenarios (
                    project_id, requirement_db_id, criterion_db_id,
                    scenario_id, requirement_id, criterion_id,
                    feature_title, scenario_title, scenario_type,
                    test_category, gherkin_text, status,
                    reanalysis_note, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Draft', '', ?, ?)
                """,
                (
                    project_id, req_db_id, crit_db_id,
                    item.scenario_id, item.requirement_id, item.criterion_id,
                    item.feature_title, item.scenario_title, item.scenario_type,
                    item.test_category, item.gherkin_text, now, now,
                ),
            )
            result.scenario_new += 1
        else:
            result.scenario_matched += 1

    for fp, info in existing_by_fp.items():
        if fp not in new_fps and info["status"] != "Rejected":
            note = "Not present in latest re-analysis pass; review before use."
            conn.execute(
                "UPDATE gherkin_scenarios SET reanalysis_note = ?, updated_at = ? WHERE id = ?",
                (note, now, info["id"]),
            )
            result.scenario_stale_noted += 1


def _reconcile_tests(
    conn,
    project_id: int,
    req_key: str,
    new_items: list[GeneratedPlaywrightTest],
    result: RequirementReanalysisResult,
    now: str,
) -> None:
    existing_rows = conn.execute(
        """
        SELECT id, test_id, scenario_id, requirement_id, status, reanalysis_note
        FROM playwright_tests
        WHERE project_id = ? AND LOWER(requirement_id) = ?
        """,
        (project_id, req_key),
    ).fetchall()

    existing_by_fp: dict[tuple, dict] = {}
    for row in existing_rows:
        fp = (_norm(row["test_id"]), _norm(row["scenario_id"]))
        existing_by_fp[fp] = {"id": int(row["id"]), "status": row["status"]}

    new_fps: set[tuple] = set()
    for item in new_items:
        fp = test_fingerprint(item)
        new_fps.add(fp)
        if fp not in existing_by_fp:
            req_row = conn.execute(
                "SELECT id FROM requirements WHERE project_id = ? AND LOWER(requirement_id) = ? LIMIT 1",
                (project_id, req_key),
            ).fetchone()
            req_db_id = int(req_row["id"]) if req_row else None
            scn_row = conn.execute(
                "SELECT id FROM gherkin_scenarios WHERE project_id = ? AND LOWER(scenario_id) = ? LIMIT 1",
                (project_id, _norm(item.scenario_id)),
            ).fetchone()
            scn_db_id = int(scn_row["id"]) if scn_row else None
            conn.execute(
                """
                INSERT INTO playwright_tests (
                    project_id, requirement_db_id, scenario_db_id,
                    test_id, requirement_id, criterion_id, scenario_id,
                    test_description, assertions, script_code, status,
                    reanalysis_note, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Draft', '', ?, ?)
                """,
                (
                    project_id, req_db_id, scn_db_id,
                    item.test_id, item.requirement_id, item.criterion_id,
                    item.scenario_id, item.test_description,
                    json.dumps(item.assertions), item.script_code, now, now,
                ),
            )
            result.test_new += 1
        else:
            result.test_matched += 1

    for fp, info in existing_by_fp.items():
        if fp not in new_fps and info["status"] != "Rejected":
            note = "Not present in latest re-analysis pass; review before use."
            conn.execute(
                "UPDATE playwright_tests SET reanalysis_note = ?, updated_at = ? WHERE id = ?",
                (note, now, info["id"]),
            )
            result.test_stale_noted += 1
