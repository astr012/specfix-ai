"""Tests for Step 6 Code Parity Engine: safe ingestion, AST extraction, mapping, and UI."""

from io import BytesIO
import json
from pathlib import Path
from types import SimpleNamespace
import zipfile

import pytest
from streamlit.testing.v1 import AppTest

from services.ast_analyzer import ASTAnalysisError, analyze_project_sources
from services.code_ingestion import (
    CodeIngestionError,
    ingest_python_files,
    ingest_zip_archive,
    load_sample_project_sources,
)
from services.code_parity_service import (
    CodeParityService,
    CodeParityValidationError,
    build_ast_summary_payload,
)
import src.config as config
import src.database.connection as connection
import src.database.repository as repository
import src.database.seed as seed
from src.models.schemas import ProjectCreate, SavedRequirementCreate
import src.pages.ai_analysis as ai_analysis_page
import src.pages.code_parity as code_parity_page
import src.pages.dashboard as dashboard_page
import src.pages.reports as reports_page
import src.pages.requirements as requirements_page
import src.pages.settings as settings_page
import src.pages.test_cases as test_cases_page
import src.ui.components as components


def _patch_db_path(monkeypatch, db_path: Path) -> None:
    for module in (
        config,
        connection,
        repository,
        seed,
        ai_analysis_page,
        code_parity_page,
        dashboard_page,
        reports_page,
        requirements_page,
        settings_page,
        test_cases_page,
        components,
    ):
        if hasattr(module, "DEFAULT_DB_PATH"):
            monkeypatch.setattr(module, "DEFAULT_DB_PATH", db_path)


class _FakeModels:
    def __init__(self, payload: dict) -> None:
        self._payload = payload

    def generate_content(self, **kwargs):
        return SimpleNamespace(text=json.dumps(self._payload), parsed=None)


class _FakeClient:
    def __init__(self, payload: dict) -> None:
        self.models = _FakeModels(payload)


def _make_zip_bytes(entries: dict[str, bytes]) -> bytes:
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


def test_python_and_zip_ingestion_and_security_guards() -> None:
    # Valid single .py file
    py_files = ingest_python_files([("auth.py", b"def login(user):\n    return True\n")])
    assert "auth.py" in py_files

    # Reject unsupported or empty files
    with pytest.raises(CodeIngestionError):
        ingest_python_files([("script.js", b"console.log(1)")])
    with pytest.raises(CodeIngestionError):
        ingest_python_files([("empty.py", b"   ")])

    # Valid ZIP archive
    good_zip = _make_zip_bytes(
        {
            "app/auth.py": b"def sign_in(email):\n    return email\n",
            "README.md": b"# ignored non-py",
        }
    )
    zip_sources = ingest_zip_archive("project.zip", good_zip)
    assert list(zip_sources.keys()) == ["app/auth.py"]

    # Reject path traversal
    traversal_zip = _make_zip_bytes({"../../evil.py": b"x = 1\n"})
    with pytest.raises(CodeIngestionError, match="traversal"):
        ingest_zip_archive("evil.zip", traversal_zip)

    abs_zip = _make_zip_bytes({"/etc/passwd.py": b"x = 1\n"})
    with pytest.raises(CodeIngestionError, match="absolute"):
        ingest_zip_archive("abs.zip", abs_zip)

    # Reject nested archives
    nested_zip = _make_zip_bytes({"inner.zip": good_zip, "ok.py": b"x = 1\n"})
    with pytest.raises(CodeIngestionError, match="Nested archive"):
        ingest_zip_archive("nested.zip", nested_zip)

    # Reject excessive nesting depth
    deep_zip = _make_zip_bytes({"a/b/c/d/e/f/g/h/i/deep.py": b"x = 1\n"})
    with pytest.raises(CodeIngestionError, match="depth"):
        ingest_zip_archive("deep.zip", deep_zip)


def test_ast_extraction_and_non_execution_guarantee() -> None:
    sample_code = (
        "import re\n"
        "from typing import Optional\n\n"
        "raise RuntimeError('MUST_NOT_EXECUTE')\n\n"
        "class AuthManager:\n"
        "    def validate_user(self, email: str, retries: int) -> bool:\n"
        "        for i in range(retries):\n"
        "            if '@' in email:\n"
        "                try:\n"
        "                    return True\n"
        "                except ValueError:\n"
        "                    raise RuntimeError('bad')\n"
        "        return False\n\n"
        "def helper(flag: bool) -> str:\n"
        "    if flag:\n"
        "        return 'ok'\n"
        "    return 'no'\n"
    )
    parsed = analyze_project_sources({"auth_manager.py": sample_code})
    assert len(parsed) == 1
    pf = parsed[0]

    assert len(pf.imports) == 2
    assert [c.name for c in pf.classes] == ["AuthManager"]
    assert [m.qualified_name for m in pf.methods] == ["AuthManager.validate_user"]
    assert pf.methods[0].arguments == ["self", "email", "retries"]
    assert [f.name for f in pf.functions] == ["helper"]
    assert len(pf.conditionals) >= 2
    assert len(pf.loops) >= 1
    assert len(pf.returns) >= 3
    assert len(pf.exception_handlers) >= 2

    with pytest.raises(ASTAnalysisError):
        analyze_project_sources({"broken.py": "def broken(:\n  pass"})


def test_parity_mapping_all_statuses_grounding_and_sqlite_persistence(tmp_path: Path) -> None:
    db_path = tmp_path / "parity_db.db"
    connection.init_db(db_path)

    project = repository.create_project(
        ProjectCreate(name="Parity Engine Project", description="Parity test"),
        db_path=db_path,
    )
    reqs = repository.save_requirements(
        [
            SavedRequirementCreate(
                project_id=project.id,
                requirement_id="REQ-1",
                title="Login Validation",
                requirement_description="Validate email and password on login.",
                requirement_category="Security",
                analysis_status="Approved",
            ),
            SavedRequirementCreate(
                project_id=project.id,
                requirement_id="REQ-2",
                title="Rate Limiting",
                requirement_description="Throttle repeated failed logins.",
                requirement_category="Security",
                analysis_status="Approved",
            ),
            SavedRequirementCreate(
                project_id=project.id,
                requirement_id="REQ-3",
                title="MFA Recovery",
                requirement_description="Support backup recovery codes.",
                requirement_category="Security",
                analysis_status="Approved",
            ),
            SavedRequirementCreate(
                project_id=project.id,
                requirement_id="REQ-4",
                title="Session Timeout",
                requirement_description="Expire idle sessions automatically.",
                requirement_category="Security",
                analysis_status="Approved",
            ),
        ],
        db_path=db_path,
    )

    _, sources = load_sample_project_sources()
    parsed_files = analyze_project_sources(sources)

    mock_payload = {
        "summary": "Mapped 4 requirements across sample_app/auth_app.py.",
        "mappings": [
            {
                "requirement_id": "REQ-1",
                "criterion_id": "AC-1",
                "related_source_file": "sample_app/auth_app.py",
                "related_symbol": "login_submit",
                "relevant_line_numbers": "L179-L234",
                "implementation_evidence": "login_submit validates email regex and password length.",
                "parity_status": "IMPLEMENTATION_EVIDENCE_FOUND",
                "confidence_level": "High",
                "explanation": "Direct validation branches observed in login_submit.",
            },
            {
                "requirement_id": "REQ-2",
                "criterion_id": "N/A",
                "related_source_file": "sample_app/auth_app.py",
                "related_symbol": "login_submit",
                "relevant_line_numbers": "L219-L227",
                "implementation_evidence": "Invalid password returns 401 without lockout counter.",
                "parity_status": "PARTIAL_IMPLEMENTATION_EVIDENCE",
                "confidence_level": "Medium",
                "explanation": "Failed login handling exists, but throttling is not observed.",
            },
            {
                "requirement_id": "REQ-3",
                "criterion_id": "N/A",
                "related_source_file": "None",
                "related_symbol": "None",
                "relevant_line_numbers": "N/A",
                "implementation_evidence": "No MFA or backup code handlers observed in AST.",
                "parity_status": "NO_IMPLEMENTATION_EVIDENCE_FOUND",
                "confidence_level": "High",
                "explanation": "No evidence of MFA recovery functionality in submitted files.",
            },
            {
                "requirement_id": "REQ-4",
                "criterion_id": "N/A",
                "related_source_file": "sample_app/auth_app.py",
                "related_symbol": "_SESSIONS",
                "relevant_line_numbers": "L237-L249",
                "implementation_evidence": "Session cookie map _SESSIONS exists without explicit TTL.",
                "parity_status": "REQUIRES_MANUAL_REVIEW",
                "confidence_level": "Low",
                "explanation": "Session storage exists, but expiration behavior requires manual review.",
            },
        ],
    }

    svc = CodeParityService(client=_FakeClient(mock_payload))
    res = svc.analyze_code_parity(reqs, [], parsed_files)
    assert len(res.mappings) == 4

    # Grounding check: fabricated source file must be rejected
    bad_payload = {
        "summary": "Hallucinated file",
        "mappings": [{**mock_payload["mappings"][0], "related_source_file": "nonexistent.py"}],
    }
    bad_svc = CodeParityService(client=_FakeClient(bad_payload))
    with pytest.raises(CodeParityValidationError, match="ungrounded"):
        bad_svc.analyze_code_parity(reqs, [], parsed_files)

    # SQLite persistence + filtering
    req_lookup = {r.requirement_id.lower(): r for r in reqs}
    run_rec, saved_rows = repository.save_code_parity_run(
        project_id=project.id,
        uploaded_project_name="Sample Auth Application",
        files_analyzed_count=len(parsed_files),
        ast_summary=build_ast_summary_payload(parsed_files),
        mappings=res.mappings,
        requirements_by_id=req_lookup,
        db_path=db_path,
    )
    assert run_rec.files_analyzed_count == 1
    assert len(saved_rows) == 4

    partial_only = repository.list_code_parity_results(
        project_id=project.id,
        parity_status="PARTIAL_IMPLEMENTATION_EVIDENCE",
        db_path=db_path,
    )
    assert len(partial_only) == 1
    assert partial_only[0].requirement_id == "REQ-2"

    # Regression: source files >400 lines include explicit truncation warning in prompt
    from services.code_parity_service import format_parity_prompt

    long_source = "\n".join(f"x_{i} = {i}" for i in range(450))
    long_parsed = analyze_project_sources({"long_module.py": long_source})
    prompt_out = format_parity_prompt(reqs[:1], [], long_parsed)
    assert "[TRUNCATED: showing lines 1-400 of 450" in prompt_out

    # Regression: duplicate mappings for the same requirement_id are deduplicated
    dup_payload = {
        "summary": "Duplicate REQ-1 rows",
        "mappings": [
            mock_payload["mappings"][0],
            {**mock_payload["mappings"][0], "criterion_id": "AC-999"},
        ],
    }
    dup_res = CodeParityService(client=_FakeClient(dup_payload)).analyze_code_parity(
        reqs, [], parsed_files
    )
    assert len(dup_res.mappings) == 1


def test_code_parity_ui_workflow_and_restart_persistence(
    monkeypatch,
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "parity_ui.db"
    _patch_db_path(monkeypatch, db_path)
    connection.init_db(db_path)

    project = repository.create_project(
        ProjectCreate(name="Auth Parity UI", description="Sample auth parity"),
        db_path=db_path,
    )
    repository.save_requirements(
        [
            SavedRequirementCreate(
                project_id=project.id,
                requirement_id="REQ-1",
                title="Login Validation",
                requirement_description="Validate email and password on login.",
                requirement_category="Security",
                analysis_status="Approved",
            )
        ],
        db_path=db_path,
    )

    mock_payload = {
        "summary": "Mapped REQ-1.",
        "mappings": [
            {
                "requirement_id": "REQ-1",
                "criterion_id": "N/A",
                "related_source_file": "sample_app/auth_app.py",
                "related_symbol": "login_submit",
                "relevant_line_numbers": "L179-L234",
                "implementation_evidence": "login_submit checks email format and password length.",
                "parity_status": "IMPLEMENTATION_EVIDENCE_FOUND",
                "confidence_level": "High",
                "explanation": "Validated in login_submit.",
            }
        ],
    }

    at = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"))
    at.session_state["code_parity_service"] = CodeParityService(client=_FakeClient(mock_payload))
    at.run(timeout=15)
    assert not at.exception

    cp_nav = next(b for b in at.sidebar.button if b.key == "nav_Code Parity")
    cp_nav.click().run(timeout=15)
    assert not at.exception

    run_btn = next(b for b in at.button if b.key == "cp_run_analysis_btn")
    run_btn.click().run(timeout=15)
    assert not at.exception

    persisted = repository.list_code_parity_results(project_id=project.id, db_path=db_path)
    assert len(persisted) == 1
    assert persisted[0].parity_status == "IMPLEMENTATION_EVIDENCE_FOUND"

    # Restart simulation
    restarted = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"))
    restarted.run(timeout=15)
    assert not restarted.exception
    cp_nav_2 = next(b for b in restarted.sidebar.button if b.key == "nav_Code Parity")
    cp_nav_2.click().run(timeout=15)
    assert not restarted.exception
