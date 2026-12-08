"""T3: Explainable Findings and Review Workflow tests.

Covers:
- Finding generation: source_evidence, potential_impact, recommended_action, confidence_estimate
  populated from Gemini response and default-safe when absent.
- Validation: Pydantic rejects out-of-range confidence values; strips whitespace.
- Persistence: all T3 fields round-trip through SQLite correctly.
- Review decisions: Accept, Reject, Edit (notes), Requires Clarification.
- Audit trail: each review decision writes an audit_events row with
  previous_status, new_status, reason/notes, and timestamp.
- Status side-effects: Accept/Reject → Resolved; Requires Clarification → Reviewed.
- Original finding preserved unchanged after review.
- Invalid review status rejected.
- UI workflow: review decision submitted via AI Analysis page reflects in SQLite.
"""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from streamlit.testing.v1 import AppTest

from services.ambiguity_service import AmbiguityDetectionEngine
import src.config as config
import src.database.connection as connection
import src.database.repository as repository
import src.database.seed as seed
from src.models.schemas import (
    AmbiguityAnalysisResponse,
    AmbiguityIssueCreate,
    AmbiguityIssueRecord,
    DetectedAmbiguityIssue,
    ProjectCreate,
    SavedRequirementCreate,
)
import src.pages.ai_analysis as ai_analysis_page
import src.pages.dashboard as dashboard_page
import src.pages.reports as reports_page
import src.pages.requirements as requirements_page
import src.pages.settings as settings_page
import src.ui.components as components


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

def _patch_db_path(monkeypatch, db_path: Path) -> None:
    for module in (
        config,
        connection,
        repository,
        seed,
        ai_analysis_page,
        dashboard_page,
        reports_page,
        requirements_page,
        settings_page,
        components,
    ):
        if hasattr(module, "DEFAULT_DB_PATH"):
            monkeypatch.setattr(module, "DEFAULT_DB_PATH", db_path)


class _FakeModels:
    def __init__(self, payload: dict | str) -> None:
        self._payload = payload

    def generate_content(self, **kwargs):
        text = (
            self._payload
            if isinstance(self._payload, str)
            else json.dumps(self._payload)
        )
        return SimpleNamespace(text=text, parsed=None)


class _FakeClient:
    def __init__(self, payload: dict | str) -> None:
        self.models = _FakeModels(payload)


def _full_finding_payload(
    *,
    source_evidence: str = "must be fast and reliable",
    confidence: str = "High",
    potential_impact: str = "Automated latency tests will always pass trivially.",
    recommended_action: str = "Ask product owner for p95 latency SLA.",
) -> dict:
    return {
        "summary": "Vague performance requirement detected.",
        "issues": [
            {
                "issue_id": "AMB-T3-01",
                "requirement_id": "REQ-T3-01",
                "original_requirement": "Checkout must be fast and reliable.",
                "issue_category": "Vague Terminology",
                "severity": "High",
                "explanation": "'fast' and 'reliable' are unmeasurable without thresholds.",
                "why_clarification_needed": "Cannot write a deterministic latency assertion.",
                "suggested_clarification_question": "What is the p95 latency target in milliseconds?",
                "improved_requirement_example": "Checkout completes within 1200ms at p95 under 100 concurrent users.",
                "source_evidence": source_evidence,
                "confidence_estimate": confidence,
                "potential_impact": potential_impact,
                "recommended_action": recommended_action,
            }
        ],
    }


def _make_project_with_requirement(db_path: Path) -> tuple[int, int]:
    """Return (project_id, saved_req_id)."""
    project = repository.create_project(
        ProjectCreate(name="T3 Review Project", description="T3 test"),
        db_path=db_path,
    )
    saved = repository.save_requirements(
        [
            SavedRequirementCreate(
                project_id=project.id,
                requirement_id="REQ-T3-01",
                title="Fast Checkout",
                requirement_description="Checkout must be fast and reliable.",
                requirement_category="Performance",
            )
        ],
        db_path=db_path,
    )
    return project.id, saved[0].id


def _save_full_issue(project_id: int, req_db_id: int, db_path: Path) -> AmbiguityIssueRecord:
    saved = repository.save_ambiguity_issues(
        [
            AmbiguityIssueCreate(
                project_id=project_id,
                requirement_db_id=req_db_id,
                issue_id="AMB-T3-01",
                requirement_id="REQ-T3-01",
                original_requirement="Checkout must be fast and reliable.",
                issue_category="Vague Terminology",
                severity="High",
                explanation="'fast' and 'reliable' are unmeasurable.",
                why_clarification_needed="Cannot write deterministic latency assertion.",
                suggested_clarification_question="What p95 latency target?",
                improved_requirement_example="Checkout completes within 1200ms at p95.",
                source_evidence="must be fast and reliable",
                confidence_estimate="High",
                potential_impact="Automated tests will always pass trivially.",
                recommended_action="Ask product owner for p95 SLA.",
            )
        ],
        db_path=db_path,
    )
    return saved[0]


# ---------------------------------------------------------------------------
# 1. Finding generation: T3 fields populated from Gemini response
# ---------------------------------------------------------------------------

def test_explainable_fields_populated_from_gemini_response() -> None:
    """source_evidence, confidence_estimate, potential_impact, recommended_action
    are parsed and accessible on the DetectedAmbiguityIssue after Gemini returns them."""
    payload = _full_finding_payload()
    engine = AmbiguityDetectionEngine(client=_FakeClient(payload))

    from src.models.schemas import SavedRequirement
    req = SavedRequirement(
        id=1, project_id=1, project_name="T3",
        requirement_id="REQ-T3-01", title="Fast Checkout",
        requirement_description="Checkout must be fast and reliable.",
        requirement_category="Performance",
        analysis_status="Approved", created_at="2026-01-01 00:00 UTC",
    )
    result = engine.analyze_saved_requirements([req])

    assert len(result.issues) == 1
    issue = result.issues[0]
    assert issue.source_evidence == "must be fast and reliable"
    assert issue.confidence_estimate == "High"
    assert issue.potential_impact == "Automated latency tests will always pass trivially."
    assert issue.recommended_action == "Ask product owner for p95 latency SLA."


def test_explainable_fields_default_to_empty_when_absent() -> None:
    """When Gemini omits T3 fields the DetectedAmbiguityIssue still validates with empty defaults."""
    payload = {
        "summary": "One issue, no explainability fields.",
        "issues": [
            {
                "issue_id": "AMB-T3-02",
                "requirement_id": "REQ-T3-02",
                "original_requirement": "Login must be secure.",
                "issue_category": "Vague Terminology",
                "severity": "Medium",
                "explanation": "'secure' is undefined.",
                "why_clarification_needed": "Cannot write auth test.",
                "suggested_clarification_question": "Which auth standard is required?",
                "improved_requirement_example": "Login uses TOTP + bcrypt with min 12-char password.",
                # source_evidence, confidence_estimate, potential_impact, recommended_action omitted
            }
        ],
    }
    result = AmbiguityAnalysisResponse.model_validate(payload)
    issue = result.issues[0]
    assert issue.source_evidence == ""
    assert issue.confidence_estimate == "Medium"  # schema default
    assert issue.potential_impact == ""
    assert issue.recommended_action == ""


# ---------------------------------------------------------------------------
# 2. Pydantic validation of T3 fields
# ---------------------------------------------------------------------------

def test_confidence_estimate_normalization_and_rejection() -> None:
    """confidence_estimate normalises lowercase; rejects values outside High/Medium/Low."""
    from pydantic import ValidationError as PydanticValidationError

    # Lowercase normalises correctly
    issue = DetectedAmbiguityIssue(
        issue_id="AMB-X",
        requirement_id="REQ-X",
        original_requirement="Some requirement text.",
        issue_category="Vague Terminology",
        severity="Medium",
        explanation="Explanation text here.",
        why_clarification_needed="Needed here.",
        suggested_clarification_question="What do you mean?",
        improved_requirement_example="Improved text goes here.",
        confidence_estimate="high",
    )
    assert issue.confidence_estimate == "High"

    # Invalid value raises
    with pytest.raises(PydanticValidationError):
        DetectedAmbiguityIssue(
            issue_id="AMB-X",
            requirement_id="REQ-X",
            original_requirement="Some requirement text.",
            issue_category="Vague Terminology",
            severity="Medium",
            explanation="Explanation text here.",
            why_clarification_needed="Needed here.",
            suggested_clarification_question="What do you mean?",
            improved_requirement_example="Improved text goes here.",
            confidence_estimate="Critical",  # invalid
        )


def test_potential_impact_and_recommended_action_stripped() -> None:
    """potential_impact and recommended_action are stripped of whitespace on validation."""
    issue = DetectedAmbiguityIssue(
        issue_id="AMB-X",
        requirement_id="REQ-X",
        original_requirement="Some requirement text.",
        issue_category="Vague Terminology",
        severity="Low",
        explanation="Explanation text.",
        why_clarification_needed="Needed.",
        suggested_clarification_question="Question?",
        improved_requirement_example="Better version.",
        potential_impact="  Test coverage gap  ",
        recommended_action="  Clarify with product owner  ",
    )
    assert issue.potential_impact == "Test coverage gap"
    assert issue.recommended_action == "Clarify with product owner"


# ---------------------------------------------------------------------------
# 3. Persistence: T3 fields round-trip through SQLite
# ---------------------------------------------------------------------------

def test_t3_fields_persist_and_reload_correctly(tmp_path: Path) -> None:
    """potential_impact and recommended_action survive SQLite save/reload."""
    db_path = tmp_path / "t3_persist.db"
    connection.init_db(db_path)
    project_id, req_db_id = _make_project_with_requirement(db_path)

    issue = _save_full_issue(project_id, req_db_id, db_path)

    fetched = repository.list_ambiguity_issues(project_id=project_id, db_path=db_path)
    assert len(fetched) == 1
    row = fetched[0]

    assert row.source_evidence == "must be fast and reliable"
    assert row.confidence_estimate == "High"
    assert row.potential_impact == "Automated tests will always pass trivially."
    assert row.recommended_action == "Ask product owner for p95 SLA."
    # original finding fields untouched
    assert row.explanation == "'fast' and 'reliable' are unmeasurable."
    assert row.improved_requirement_example == "Checkout completes within 1200ms at p95."


def test_legacy_rows_without_t3_columns_read_safely(tmp_path: Path) -> None:
    """Rows that pre-date T3 columns return empty strings for the new fields."""
    db_path = tmp_path / "t3_legacy.db"
    connection.init_db(db_path)
    project_id, req_db_id = _make_project_with_requirement(db_path)

    # Insert without potential_impact / recommended_action by bypassing the ORM
    from src.database.connection import get_connection
    from src.database.helpers import utc_now_str
    now = utc_now_str()
    with get_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO ambiguity_issues (
                project_id, requirement_db_id, issue_id, requirement_id,
                original_requirement, issue_category, severity, explanation,
                why_clarification_needed, suggested_clarification_question,
                improved_requirement_example, status, improvement_approved,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Open', 0, ?, ?)
            """,
            (
                project_id, req_db_id, "AMB-LEGACY", "REQ-T3-01",
                "Old requirement text.", "Vague Terminology", "Low",
                "Old explanation.", "Old why.", "Old question?",
                "Old improved.", now, now,
            ),
        )

    rows = repository.list_ambiguity_issues(project_id=project_id, db_path=db_path)
    legacy = next(r for r in rows if r.issue_id == "AMB-LEGACY")
    assert legacy.potential_impact == ""
    assert legacy.recommended_action == ""
    assert legacy.source_evidence == ""
    assert legacy.confidence_estimate == "Medium"


# ---------------------------------------------------------------------------
# 4. Review decisions: Accept, Reject, Edit (notes), Requires Clarification
# ---------------------------------------------------------------------------

def test_accept_decision_resolves_issue_and_records_notes(tmp_path: Path) -> None:
    """Accepting a finding sets user_review_status=Accepted, issue status→Resolved, stores notes."""
    db_path = tmp_path / "t3_accept.db"
    connection.init_db(db_path)
    project_id, req_db_id = _make_project_with_requirement(db_path)
    issue = _save_full_issue(project_id, req_db_id, db_path)

    assert issue.user_review_status == "Pending"
    assert issue.status == "Open"

    updated = repository.submit_finding_review(
        issue.id, "Accepted", "Agreed — SLA is missing.", db_path=db_path
    )
    assert updated is not None
    assert updated.user_review_status == "Accepted"
    assert updated.user_review_notes == "Agreed — SLA is missing."
    assert updated.status == "Resolved"
    # original AI finding unchanged
    assert updated.explanation == "'fast' and 'reliable' are unmeasurable."
    assert updated.source_evidence == "must be fast and reliable"
    assert updated.potential_impact == "Automated tests will always pass trivially."


def test_reject_decision_resolves_issue(tmp_path: Path) -> None:
    """Rejecting a finding sets user_review_status=Rejected and issue status→Resolved."""
    db_path = tmp_path / "t3_reject.db"
    connection.init_db(db_path)
    project_id, req_db_id = _make_project_with_requirement(db_path)
    issue = _save_full_issue(project_id, req_db_id, db_path)

    updated = repository.submit_finding_review(
        issue.id, "Rejected", "Not applicable in this context.", db_path=db_path
    )
    assert updated is not None
    assert updated.user_review_status == "Rejected"
    assert updated.status == "Resolved"
    assert updated.user_review_notes == "Not applicable in this context."


def test_requires_clarification_keeps_issue_reviewed(tmp_path: Path) -> None:
    """'Requires Clarification' sets user_review_status and advances issue status to Reviewed."""
    db_path = tmp_path / "t3_clarify.db"
    connection.init_db(db_path)
    project_id, req_db_id = _make_project_with_requirement(db_path)
    issue = _save_full_issue(project_id, req_db_id, db_path)

    updated = repository.submit_finding_review(
        issue.id, "Requires Clarification", "Need to check with legal team.", db_path=db_path
    )
    assert updated is not None
    assert updated.user_review_status == "Requires Clarification"
    assert updated.status == "Reviewed"
    assert "legal" in updated.user_review_notes


def test_edit_notes_only_pending_keeps_issue_open(tmp_path: Path) -> None:
    """Submitting Pending with notes updates the notes field without changing issue status."""
    db_path = tmp_path / "t3_edit.db"
    connection.init_db(db_path)
    project_id, req_db_id = _make_project_with_requirement(db_path)
    issue = _save_full_issue(project_id, req_db_id, db_path)

    updated = repository.submit_finding_review(
        issue.id, "Pending", "Assigned to @alice for triage.", db_path=db_path
    )
    assert updated is not None
    assert updated.user_review_status == "Pending"
    assert updated.status == "Open"  # unchanged
    assert "alice" in updated.user_review_notes


def test_original_finding_text_preserved_after_review(tmp_path: Path) -> None:
    """Review decisions do not alter any AI-generated finding fields."""
    db_path = tmp_path / "t3_preserve.db"
    connection.init_db(db_path)
    project_id, req_db_id = _make_project_with_requirement(db_path)
    issue = _save_full_issue(project_id, req_db_id, db_path)

    original_explanation = issue.explanation
    original_evidence = issue.source_evidence
    original_impact = issue.potential_impact
    original_action = issue.recommended_action
    original_improved = issue.improved_requirement_example

    repository.submit_finding_review(issue.id, "Accepted", "Confirmed.", db_path=db_path)

    rows = repository.list_ambiguity_issues(project_id=project_id, db_path=db_path)
    row = rows[0]
    assert row.explanation == original_explanation
    assert row.source_evidence == original_evidence
    assert row.potential_impact == original_impact
    assert row.recommended_action == original_action
    assert row.improved_requirement_example == original_improved


def test_invalid_review_status_rejected(tmp_path: Path) -> None:
    """submit_finding_review raises ValueError for unrecognised review status values."""
    db_path = tmp_path / "t3_invalid.db"
    connection.init_db(db_path)
    project_id, req_db_id = _make_project_with_requirement(db_path)
    issue = _save_full_issue(project_id, req_db_id, db_path)

    with pytest.raises(ValueError, match="Invalid review status"):
        repository.submit_finding_review(issue.id, "Approved", db_path=db_path)  # type: ignore[arg-type]


def test_review_on_nonexistent_issue_returns_none(tmp_path: Path) -> None:
    """submit_finding_review returns None gracefully for a missing record ID."""
    db_path = tmp_path / "t3_missing.db"
    connection.init_db(db_path)
    result = repository.submit_finding_review(99999, "Accepted", db_path=db_path)
    assert result is None


# ---------------------------------------------------------------------------
# 5. Audit trail: each review decision writes a correct audit_events row
# ---------------------------------------------------------------------------

def test_audit_trail_written_for_each_review_decision(tmp_path: Path) -> None:
    """Every submit_finding_review call produces an audit_events row with correct fields."""
    db_path = tmp_path / "t3_audit.db"
    connection.init_db(db_path)
    project_id, req_db_id = _make_project_with_requirement(db_path)
    issue = _save_full_issue(project_id, req_db_id, db_path)

    # First decision: Requires Clarification
    repository.submit_finding_review(
        issue.id, "Requires Clarification", "Check with legal.", db_path=db_path
    )
    # Second decision: Accepted
    repository.submit_finding_review(
        issue.id, "Accepted", "Legal confirmed scope.", db_path=db_path
    )

    events = repository.list_audit_events(project_id=project_id, db_path=db_path)
    review_events = [e for e in events if e.action == "Finding Review Decision"]
    assert len(review_events) == 2

    # Most recent first (list_audit_events orders by id DESC)
    second_event = review_events[0]
    assert second_event.entity_type == "AmbiguityIssue"
    assert second_event.entity_id == "AMB-T3-01"
    assert second_event.previous_status == "Requires Clarification"
    assert second_event.new_status == "Accepted"
    assert "Legal confirmed scope." in second_event.reason

    first_event = review_events[1]
    assert first_event.previous_status == "Pending"
    assert first_event.new_status == "Requires Clarification"
    assert "legal" in first_event.reason.lower()


def test_audit_trail_contains_requirement_and_category_in_details(tmp_path: Path) -> None:
    """Audit event details include the requirement_id and issue_category."""
    db_path = tmp_path / "t3_audit_detail.db"
    connection.init_db(db_path)
    project_id, req_db_id = _make_project_with_requirement(db_path)
    issue = _save_full_issue(project_id, req_db_id, db_path)

    repository.submit_finding_review(issue.id, "Rejected", "Not a real issue.", db_path=db_path)

    events = repository.list_audit_events(project_id=project_id, db_path=db_path)
    review_event = next(e for e in events if e.action == "Finding Review Decision")
    assert "REQ-T3-01" in review_event.details
    assert "Vague Terminology" in review_event.details


# ---------------------------------------------------------------------------
# 6. Gemini save path: T3 fields flow from DetectedAmbiguityIssue into SQLite
# ---------------------------------------------------------------------------

def test_t3_fields_flow_from_gemini_through_save_to_sqlite(tmp_path: Path) -> None:
    """T3 fields from a fake Gemini response are persisted correctly end-to-end."""
    db_path = tmp_path / "t3_flow.db"
    connection.init_db(db_path)
    project_id, _ = _make_project_with_requirement(db_path)

    payload = _full_finding_payload(
        source_evidence="fast and reliable",
        confidence="High",
        potential_impact="Performance SLA unenforceable in test suite.",
        recommended_action="Schedule SLA workshop with product owner.",
    )
    engine = AmbiguityDetectionEngine(client=_FakeClient(payload))
    result = engine.analyze_saved_requirements(
        [
            repository.list_requirements(project_id=project_id, db_path=db_path)[0]
        ]
    )
    assert len(result.issues) == 1

    to_save = [
        AmbiguityIssueCreate(
            project_id=project_id,
            issue_id=result.issues[0].issue_id,
            requirement_id=result.issues[0].requirement_id,
            original_requirement=result.issues[0].original_requirement,
            issue_category=result.issues[0].issue_category,
            severity=result.issues[0].severity,
            explanation=result.issues[0].explanation,
            why_clarification_needed=result.issues[0].why_clarification_needed,
            suggested_clarification_question=result.issues[0].suggested_clarification_question,
            improved_requirement_example=result.issues[0].improved_requirement_example,
            source_evidence=result.issues[0].source_evidence,
            confidence_estimate=result.issues[0].confidence_estimate,
            potential_impact=result.issues[0].potential_impact,
            recommended_action=result.issues[0].recommended_action,
        )
    ]
    saved = repository.save_ambiguity_issues(to_save, db_path=db_path)
    assert len(saved) == 1

    fetched = repository.list_ambiguity_issues(project_id=project_id, db_path=db_path)
    row = fetched[0]
    assert row.source_evidence == "fast and reliable"
    assert row.confidence_estimate == "High"
    assert row.potential_impact == "Performance SLA unenforceable in test suite."
    assert row.recommended_action == "Schedule SLA workshop with product owner."


# ---------------------------------------------------------------------------
# 7. Ambiguity system prompt documents all T3 fields
# ---------------------------------------------------------------------------

def test_ambiguity_system_prompt_contains_t3_field_names() -> None:
    """AMBIGUITY_SYSTEM_INSTRUCTION names all four T3 explainability fields."""
    from services.ambiguity_service import AMBIGUITY_SYSTEM_INSTRUCTION

    for field in ("source_evidence", "confidence_estimate", "potential_impact", "recommended_action"):
        assert field in AMBIGUITY_SYSTEM_INSTRUCTION, (
            f"AMBIGUITY_SYSTEM_INSTRUCTION must mention '{field}' so Gemini knows to populate it"
        )


# ---------------------------------------------------------------------------
# 8. UI workflow: review decision submitted via AI Analysis page
# ---------------------------------------------------------------------------

def test_review_decision_submitted_via_ui_persists_to_sqlite(
    monkeypatch, tmp_path: Path
) -> None:
    """Submitting a review decision in the AI Analysis UI writes correct SQLite state."""
    db_path = tmp_path / "t3_ui.db"
    _patch_db_path(monkeypatch, db_path)
    connection.init_db(db_path)

    project = repository.create_project(
        ProjectCreate(name="UI Review Project", description=""),
        db_path=db_path,
    )
    repository.save_requirements(
        [
            SavedRequirementCreate(
                project_id=project.id,
                requirement_id="REQ-UI-01",
                title="Fast Search",
                requirement_description="Search must be fast and user-friendly.",
                requirement_category="Performance",
            )
        ],
        db_path=db_path,
    )

    mock_payload = {
        "summary": "1 issue.",
        "issues": [
            {
                "issue_id": "AMB-UI-01",
                "requirement_id": "REQ-UI-01",
                "original_requirement": "Search must be fast and user-friendly.",
                "issue_category": "Vague Terminology",
                "severity": "High",
                "explanation": "'fast' has no measurable SLA.",
                "why_clarification_needed": "Blocks automated performance tests.",
                "suggested_clarification_question": "What is the target response time?",
                "improved_requirement_example": "Search returns results within 500ms for 10k records.",
                "source_evidence": "fast and user-friendly",
                "confidence_estimate": "High",
                "potential_impact": "Performance tests will not catch regressions.",
                "recommended_action": "Define p95 response time SLA with product owner.",
            }
        ],
    }

    at = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"))
    at.session_state["ambiguity_engine"] = AmbiguityDetectionEngine(
        client=_FakeClient(mock_payload)
    )
    at.run(timeout=15)
    assert not at.exception

    nav_btn = next(b for b in at.sidebar.button if b.key == "nav_AI Analysis")
    nav_btn.click().run(timeout=15)
    assert not at.exception

    run_btn = next(b for b in at.button if b.key == "amb_run_analysis_btn")
    run_btn.click().run(timeout=15)
    assert not at.exception

    persisted = repository.list_ambiguity_issues(project_id=project.id, db_path=db_path)
    assert len(persisted) == 1
    issue_id = persisted[0].id

    # Verify T3 fields made it into SQLite via the page save path
    assert persisted[0].potential_impact == "Performance tests will not catch regressions."
    assert persisted[0].recommended_action == "Define p95 response time SLA with product owner."
    assert persisted[0].source_evidence == "fast and user-friendly"

    # Submit a review decision via the UI
    review_sel = next(
        s for s in at.selectbox if s.key == f"amb_review_decision_{issue_id}"
    )
    review_sel.set_value("Accepted")

    notes_input = next(
        t for t in at.text_input if t.key == f"amb_review_notes_{issue_id}"
    )
    notes_input.input("SLA confirmed: 500ms p95.")

    submit_btn = next(
        b for b in at.button if b.key == f"amb_review_submit_{issue_id}"
    )
    submit_btn.click().run(timeout=15)
    assert not at.exception

    after = repository.list_ambiguity_issues(project_id=project.id, db_path=db_path)
    assert after[0].user_review_status == "Accepted"
    assert after[0].status == "Resolved"
    assert "500ms" in after[0].user_review_notes

    # Verify audit trail
    events = repository.list_audit_events(project_id=project.id, db_path=db_path)
    review_event = next((e for e in events if e.action == "Finding Review Decision"), None)
    assert review_event is not None
    assert review_event.previous_status == "Pending"
    assert review_event.new_status == "Accepted"


# ---------------------------------------------------------------------------
# 7. T7: reviewer content edits (edit ? persist ? reload)
# ---------------------------------------------------------------------------

def test_t7_edit_round_trip(tmp_path: Path) -> None:
    """Reviewer edits persist to edited_finding_json and reload via edited_finding."""
    db_path = tmp_path / "t7_round_trip.db"
    connection.init_db(db_path)
    project_id, req_db_id = _make_project_with_requirement(db_path)
    issue = _save_full_issue(project_id, req_db_id, db_path)

    updated = repository.edit_ambiguity_finding(
        issue.id,
        {
            "explanation": "Edited: 'fast' needs a p95 latency threshold of 1200ms.",
            "severity": "Medium",
        },
        review_notes="Tightened wording after product review.",
        db_path=db_path,
    )
    assert updated is not None

    reloaded = repository.list_ambiguity_issues(project_id=project_id, db_path=db_path)[0]
    assert reloaded.user_review_status == "Edited"
    assert reloaded.status == "Reviewed"
    assert reloaded.edited_finding["explanation"] == (
        "Edited: 'fast' needs a p95 latency threshold of 1200ms."
    )
    assert reloaded.edited_finding["severity"] == "Medium"
    assert "Tightened wording" in reloaded.user_review_notes


def test_t7_partial_edits_merge_with_previous(tmp_path: Path) -> None:
    """A second partial edit keeps fields from the first edit."""
    db_path = tmp_path / "t7_merge.db"
    connection.init_db(db_path)
    project_id, req_db_id = _make_project_with_requirement(db_path)
    issue = _save_full_issue(project_id, req_db_id, db_path)

    repository.edit_ambiguity_finding(
        issue.id, {"explanation": "First edit explanation value."}, db_path=db_path
    )
    repository.edit_ambiguity_finding(
        issue.id, {"severity": "Low"}, db_path=db_path
    )

    reloaded = repository.list_ambiguity_issues(project_id=project_id, db_path=db_path)[0]
    assert reloaded.edited_finding["explanation"] == "First edit explanation value."
    assert reloaded.edited_finding["severity"] == "Low"


def test_t7_original_ai_content_preserved_after_edit(tmp_path: Path) -> None:
    """Every original AI-generated column stays unchanged after an edit."""
    db_path = tmp_path / "t7_preserve.db"
    connection.init_db(db_path)
    project_id, req_db_id = _make_project_with_requirement(db_path)
    issue = _save_full_issue(project_id, req_db_id, db_path)

    originals = {
        "original_requirement": issue.original_requirement,
        "issue_category": issue.issue_category,
        "severity": issue.severity,
        "explanation": issue.explanation,
        "why_clarification_needed": issue.why_clarification_needed,
        "suggested_clarification_question": issue.suggested_clarification_question,
        "improved_requirement_example": issue.improved_requirement_example,
        "source_evidence": issue.source_evidence,
        "confidence_estimate": issue.confidence_estimate,
        "potential_impact": issue.potential_impact,
        "recommended_action": issue.recommended_action,
    }

    repository.edit_ambiguity_finding(
        issue.id,
        {field: f"Reviewer rewrite {i} of this finding." for i, field in enumerate(
            ("explanation", "why_clarification_needed", "improved_requirement_example")
        )},
        db_path=db_path,
    )

    reloaded = repository.list_ambiguity_issues(project_id=project_id, db_path=db_path)[0]
    for field, original_value in originals.items():
        assert getattr(reloaded, field) == original_value, field


def test_t7_invalid_edit_fields_rejected(tmp_path: Path) -> None:
    """Unknown field names, blank values, and bad severity values raise ValueError."""
    db_path = tmp_path / "t7_invalid.db"
    connection.init_db(db_path)
    project_id, req_db_id = _make_project_with_requirement(db_path)
    issue = _save_full_issue(project_id, req_db_id, db_path)

    with pytest.raises(ValueError, match="not editable"):
        repository.edit_ambiguity_finding(
            issue.id, {"title": "Reviewer title"}, db_path=db_path
        )
    with pytest.raises(ValueError, match="must not be empty"):
        repository.edit_ambiguity_finding(
            issue.id, {"explanation": "   "}, db_path=db_path
        )
    with pytest.raises(ValueError, match="High, Medium, or Low"):
        repository.edit_ambiguity_finding(
            issue.id, {"severity": "Critical"}, db_path=db_path
        )
    with pytest.raises(ValueError, match="non-empty"):
        repository.edit_ambiguity_finding(issue.id, {}, db_path=db_path)

    # Nothing was persisted by the rejected calls
    reloaded = repository.list_ambiguity_issues(project_id=project_id, db_path=db_path)[0]
    assert reloaded.edited_finding == {}
    assert reloaded.user_review_status == "Pending"


def test_t7_edit_on_missing_issue_returns_none(tmp_path: Path) -> None:
    """Editing a non-existent issue returns None instead of raising."""
    db_path = tmp_path / "t7_missing.db"
    connection.init_db(db_path)
    result = repository.edit_ambiguity_finding(
        99999, {"explanation": "Ghost edit."}, db_path=db_path
    )
    assert result is None


def test_t7_audit_event_records_edit(tmp_path: Path) -> None:
    """The edit writes an audit event with original content, edited content, and notes."""
    db_path = tmp_path / "t7_audit.db"
    connection.init_db(db_path)
    project_id, req_db_id = _make_project_with_requirement(db_path)
    issue = _save_full_issue(project_id, req_db_id, db_path)

    repository.edit_ambiguity_finding(
        issue.id,
        {"explanation": "Edited explanation with SLA context."},
        review_notes="Reviewer aligned wording with SLA doc.",
        db_path=db_path,
    )

    events = repository.list_audit_events(project_id=project_id, db_path=db_path)
    edit_event = next(e for e in events if e.action == "Finding Edited")
    assert edit_event.entity_type == "AmbiguityIssue"
    assert edit_event.entity_id == "AMB-T3-01"
    assert edit_event.previous_status == "Pending"
    assert edit_event.new_status == "Edited"
    assert "Reviewer aligned wording" in edit_event.reason
    assert "original=" in edit_event.details
    assert "'fast' and 'reliable' are unmeasurable." in edit_event.details
    assert "Edited explanation with SLA context." in edit_event.details
    assert edit_event.created_at  # timestamp recorded


def test_t7_review_decisions_still_work_after_edit(tmp_path: Path) -> None:
    """Accept/Reject/Requires Clarification keep working on an already-edited finding."""
    db_path = tmp_path / "t7_review_after_edit.db"
    connection.init_db(db_path)
    project_id, req_db_id = _make_project_with_requirement(db_path)
    issue = _save_full_issue(project_id, req_db_id, db_path)

    repository.edit_ambiguity_finding(
        issue.id, {"severity": "Medium"}, db_path=db_path
    )

    # Requires Clarification after the edit
    updated = repository.submit_finding_review(
        issue.id, "Requires Clarification", "Need SLA owner input.", db_path=db_path
    )
    assert updated is not None
    assert updated.user_review_status == "Requires Clarification"
    assert updated.status == "Reviewed"
    assert updated.edited_finding == {"severity": "Medium"}

    # Accept still resolves the issue
    resolved = repository.submit_finding_review(
        issue.id, "Accepted", "SLA confirmed.", db_path=db_path
    )
    assert resolved is not None
    assert resolved.status == "Resolved"
    assert resolved.user_review_status == "Accepted"
    # The earlier edits survive the review decision
    assert resolved.edited_finding == {"severity": "Medium"}
