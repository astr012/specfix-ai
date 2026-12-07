"""Tests for Gemini configuration, error handling, and Pydantic response validation."""

import json
from pathlib import Path
from types import SimpleNamespace

from google.genai import errors as genai_errors
import pytest

from services.gemini_service import (
    GeminiAPIError,
    GeminiConfigError,
    GeminiRateLimitError,
    GeminiRequirementAnalyzer,
    GeminiResponseError,
    load_gemini_api_key,
)
from src.config import GeminiModelConfig
from src.models.schemas import RequirementAnalysisResponse


class _FakeModels:
    def __init__(self, response=None, error=None) -> None:
        self._response = response
        self._error = error

    def generate_content(self, **kwargs):
        if self._error is not None:
            raise self._error
        return self._response


class _FakeClient:
    def __init__(self, response=None, error=None) -> None:
        self.models = _FakeModels(response=response, error=error)


def test_missing_and_placeholder_api_key_handling(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)

    empty_env = tmp_path / ".env"
    empty_env.write_text("", encoding="utf-8")

    with pytest.raises(GeminiConfigError):
        load_gemini_api_key(empty_env)

    placeholder_env = tmp_path / ".env.placeholder"
    placeholder_env.write_text("GEMINI_API_KEY=your_gemini_api_key_here\n", encoding="utf-8")

    with pytest.raises(GeminiConfigError):
        load_gemini_api_key(placeholder_env)

    analyzer = GeminiRequirementAnalyzer(env_path=empty_env)
    assert analyzer.is_configured() is False
    with pytest.raises(GeminiConfigError):
        analyzer.analyze_requirements("Users must be able to reset passwords via email.")


def test_gemini_model_config_loads_from_env(monkeypatch) -> None:
    monkeypatch.setenv("GEMINI_MODEL", "gemini-2.5-pro")
    monkeypatch.setenv("GEMINI_TEMPERATURE", "0.1")
    monkeypatch.setenv("GEMINI_MAX_OUTPUT_TOKENS", "2048")

    cfg = GeminiModelConfig.from_env()
    assert cfg.model_name == "gemini-2.5-pro"
    assert cfg.temperature == 0.1
    assert cfg.max_output_tokens == 2048


def test_valid_structured_response_and_pydantic_validation() -> None:
    payload = {
        "summary": "Extracted authentication requirement.",
        "requirements": [
            {
                "requirement_id": "REQ-101",
                "title": "Password Reset via Email",
                "description": "Registered users can request a time-limited password reset link.",
                "category": "Security",
                "user_story": "As a user, I want to reset my password via email, so that I can regain access.",
                "functional_requirements": ["Send reset token to verified email"],
                "non_functional_requirements": ["Deliver email within 5 seconds"],
                "acceptance_conditions": ["Token expires after 15 minutes"],
                "business_rules": ["Limit reset requests to 3 per hour"],
                "edge_cases": ["Unregistered email receives generic success message"],
            }
        ],
    }
    fake_client = _FakeClient(response=SimpleNamespace(text=json.dumps(payload), parsed=None))
    analyzer = GeminiRequirementAnalyzer(client=fake_client)

    result = analyzer.analyze_requirements("Users must be able to reset passwords via email.")
    assert isinstance(result, RequirementAnalysisResponse)
    assert len(result.requirements) == 1
    assert result.requirements[0].requirement_id == "REQ-101"
    assert result.requirements[0].acceptance_conditions == ["Token expires after 15 minutes"]


def test_invalid_or_empty_model_response_raises_response_error() -> None:
    bad_json_client = _FakeClient(response=SimpleNamespace(text="{not valid json", parsed=None))
    analyzer_bad = GeminiRequirementAnalyzer(client=bad_json_client)
    with pytest.raises(GeminiResponseError):
        analyzer_bad.analyze_requirements("Valid specification text with enough characters.")

    missing_fields_client = _FakeClient(
        response=SimpleNamespace(text=json.dumps({"summary": "Missing list"}), parsed=None)
    )
    analyzer_incomplete = GeminiRequirementAnalyzer(client=missing_fields_client)
    with pytest.raises(GeminiResponseError):
        analyzer_incomplete.analyze_requirements("Valid specification text with enough characters.")

    empty_client = _FakeClient(response=SimpleNamespace(text="", parsed=None))
    analyzer_empty = GeminiRequirementAnalyzer(client=empty_client)
    with pytest.raises(GeminiResponseError):
        analyzer_empty.analyze_requirements("Valid specification text with enough characters.")


def test_rate_limit_and_auth_api_errors() -> None:
    rate_err = genai_errors.APIError(
        429,
        {"error": {"message": "Quota exceeded", "status": "RESOURCE_EXHAUSTED"}},
    )
    analyzer_429 = GeminiRequirementAnalyzer(client=_FakeClient(error=rate_err))
    with pytest.raises(GeminiRateLimitError):
        analyzer_429.analyze_requirements("Valid specification text with enough characters.")

    auth_err = genai_errors.APIError(
        401,
        {"error": {"message": "Invalid API key", "status": "UNAUTHENTICATED"}},
    )
    analyzer_401 = GeminiRequirementAnalyzer(client=_FakeClient(error=auth_err))
    with pytest.raises(GeminiAPIError):
        analyzer_401.analyze_requirements("Valid specification text with enough characters.")

    not_found_err = genai_errors.APIError(
        404,
        {"error": {"message": "Model not found", "status": "NOT_FOUND"}},
    )
    analyzer_404 = GeminiRequirementAnalyzer(client=_FakeClient(error=not_found_err))
    with pytest.raises(GeminiAPIError, match="HTTP 404"):
        analyzer_404.analyze_requirements("Valid specification text with enough characters.")


def test_env_model_loaded_before_first_call(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text("GEMINI_MODEL=gemini-3.5-flash-lite\n", encoding="utf-8")

    analyzer = GeminiRequirementAnalyzer(env_path=env_file)
    assert analyzer.config.model_name == "gemini-3.5-flash-lite"


# ---------------------------------------------------------------------------
# T2: Requirement intelligence field extraction tests
# ---------------------------------------------------------------------------

def _build_full_intelligence_payload() -> dict:
    """Return a complete fake Gemini response that includes all 10 intelligence fields."""
    return {
        "summary": "Extracted 2FA requirement with full intelligence fields.",
        "requirements": [
            {
                "requirement_id": "REQ-500",
                "title": "TOTP Two-Factor Authentication",
                "description": "Users must verify identity with a 6-digit TOTP code on each login.",
                "category": "Security",
                "user_story": "As a user, I want 2FA, so that my account is protected.",
                "functional_requirements": ["Validate TOTP code on login"],
                "non_functional_requirements": ["Validation must complete within 300ms"],
                "acceptance_conditions": ["Valid code grants access"],
                "business_rules": ["2FA mandatory for admin accounts"],
                "edge_cases": ["Expired 30-second TOTP window"],
                "keywords": [
                    {"value": "TOTP", "source_evidence": "6-digit TOTP code"},
                    {"value": "authentication", "source_evidence": "verify identity"},
                ],
                "actors": [
                    {"value": "user", "source_evidence": "Users must verify"},
                    {"value": "authentication service", "source_evidence": ""},
                ],
                "entities": [
                    {"value": "TOTP code", "source_evidence": "6-digit TOTP code"},
                    {"value": "user account", "source_evidence": "account is protected"},
                ],
                "actions": [
                    {"value": "validate TOTP code", "source_evidence": "must verify identity"},
                    {"value": "grant access", "source_evidence": "Valid code grants access"},
                ],
                "conditions": [
                    {"value": "user is on login page", "source_evidence": "on each login"},
                ],
                "constraints": [
                    {"value": "validation within 300ms", "source_evidence": "within 300ms"},
                    {"value": "mandatory for admin accounts", "source_evidence": "mandatory for admin"},
                ],
                "outcomes": [
                    {"value": "session created", "source_evidence": "grants access"},
                ],
                "dependencies": [
                    {"value": "TOTP provider library", "source_evidence": "TOTP code"},
                ],
                "missing_information": [
                    {"value": "recovery flow for lost authenticator not specified", "source_evidence": ""},
                ],
                "contradictions": [],
            }
        ],
    }


def test_intelligence_fields_populated_from_gemini_response() -> None:
    """All 10 intelligence fields are parsed and accessible on the extracted requirement."""
    payload = _build_full_intelligence_payload()
    fake_client = _FakeClient(response=SimpleNamespace(text=json.dumps(payload), parsed=None))
    analyzer = GeminiRequirementAnalyzer(client=fake_client)

    result = analyzer.analyze_requirements("Users must verify identity with a 6-digit TOTP code.")

    req = result.requirements[0]
    assert req.requirement_id == "REQ-500"

    # keywords
    assert len(req.keywords) == 2
    assert req.keywords[0].value == "TOTP"
    assert req.keywords[0].source_evidence == "6-digit TOTP code"
    assert req.keywords[1].value == "authentication"

    # actors
    assert len(req.actors) == 2
    assert req.actors[0].value == "user"
    assert req.actors[1].source_evidence == ""

    # entities
    assert len(req.entities) == 2
    assert req.entities[0].value == "TOTP code"

    # actions
    assert len(req.actions) == 2
    assert req.actions[0].value == "validate TOTP code"

    # conditions
    assert len(req.conditions) == 1
    assert "login" in req.conditions[0].value

    # constraints
    assert len(req.constraints) == 2
    assert any("300ms" in c.value for c in req.constraints)

    # outcomes
    assert len(req.outcomes) == 1
    assert req.outcomes[0].value == "session created"

    # dependencies
    assert len(req.dependencies) == 1
    assert "TOTP" in req.dependencies[0].value

    # missing_information
    assert len(req.missing_information) == 1
    assert "recovery" in req.missing_information[0].value

    # contradictions — empty list is valid
    assert req.contradictions == []


def test_intelligence_fields_default_to_empty_when_absent() -> None:
    """When Gemini omits intelligence fields the requirement still validates with empty lists."""
    payload = {
        "summary": "Minimal response without intelligence fields.",
        "requirements": [
            {
                "requirement_id": "REQ-501",
                "title": "Basic Login",
                "description": "Users log in with email and password.",
                "category": "Functional",
                "user_story": "",
                "functional_requirements": ["Accept valid credentials"],
                "non_functional_requirements": [],
                "acceptance_conditions": ["Redirect to dashboard on success"],
                "business_rules": [],
                "edge_cases": [],
                # intelligence fields intentionally omitted
            }
        ],
    }
    fake_client = _FakeClient(response=SimpleNamespace(text=json.dumps(payload), parsed=None))
    analyzer = GeminiRequirementAnalyzer(client=fake_client)

    result = analyzer.analyze_requirements("Users log in with email and password credentials.")
    req = result.requirements[0]

    for field in (
        "keywords", "actors", "entities", "actions", "conditions",
        "constraints", "outcomes", "dependencies", "missing_information", "contradictions",
    ):
        assert getattr(req, field) == [], f"{field} should default to [] when absent"


def test_intelligence_fields_persist_through_save_and_reload(tmp_path) -> None:
    """Intelligence fields round-trip correctly through SQLite persistence."""
    from pathlib import Path as _Path
    import src.database.connection as connection
    import src.database.seed as seed
    import src.database.repository as repository
    from src.models.schemas import SavedRequirementCreate, RequirementIntelligenceItem

    db_path = tmp_path / "intel_db.db"
    connection.init_db(db_path)
    seed.seed_sample_data(db_path)
    projects = repository.list_projects(db_path=db_path)
    target_project = projects[0]

    item = SavedRequirementCreate(
        project_id=target_project.id,
        requirement_id="REQ-T2-01",
        title="Intelligence Round-trip",
        requirement_description="System must enforce TOTP on every admin login session.",
        requirement_category="Security",
        analysis_status="Approved",
        keywords=[RequirementIntelligenceItem(value="TOTP", source_evidence="TOTP on every admin login")],
        actors=[RequirementIntelligenceItem(value="admin user", source_evidence="admin login session")],
        entities=[RequirementIntelligenceItem(value="session", source_evidence="login session")],
        actions=[RequirementIntelligenceItem(value="enforce TOTP", source_evidence="must enforce TOTP")],
        conditions=[RequirementIntelligenceItem(value="user is an admin", source_evidence="admin login")],
        constraints=[RequirementIntelligenceItem(value="mandatory for all admins", source_evidence="every admin")],
        outcomes=[RequirementIntelligenceItem(value="session granted", source_evidence="login session")],
        dependencies=[RequirementIntelligenceItem(value="TOTP library", source_evidence="TOTP")],
        missing_information=[RequirementIntelligenceItem(value="lockout policy undefined", source_evidence="")],
        contradictions=[],
    )

    saved = repository.save_requirements([item], db_path=db_path)
    assert len(saved) == 1

    fetched = repository.list_requirements(project_id=target_project.id, db_path=db_path)
    row = next(r for r in fetched if r.requirement_id == "REQ-T2-01")

    assert len(row.keywords) == 1
    assert row.keywords[0].value == "TOTP"
    assert row.keywords[0].source_evidence == "TOTP on every admin login"

    assert row.actors[0].value == "admin user"
    assert row.entities[0].value == "session"
    assert row.actions[0].value == "enforce TOTP"
    assert row.conditions[0].value == "user is an admin"
    assert row.constraints[0].value == "mandatory for all admins"
    assert row.outcomes[0].value == "session granted"
    assert row.dependencies[0].value == "TOTP library"
    assert row.missing_information[0].value == "lockout policy undefined"
    assert row.contradictions == []


def test_intelligence_item_validation_rejects_empty_value() -> None:
    """RequirementIntelligenceItem rejects blank value strings."""
    from pydantic import ValidationError as PydanticValidationError
    from src.models.schemas import RequirementIntelligenceItem

    with pytest.raises(PydanticValidationError):
        RequirementIntelligenceItem(value="", source_evidence="some evidence")


def test_system_instruction_contains_all_intelligence_field_names() -> None:
    """SYSTEM_INSTRUCTION documents all 10 intelligence fields sent to Gemini."""
    from services.gemini_service import SYSTEM_INSTRUCTION

    expected_fields = [
        "keywords", "actors", "entities", "actions", "conditions",
        "constraints", "outcomes", "dependencies", "missing_information", "contradictions",
    ]
    for field in expected_fields:
        assert field in SYSTEM_INSTRUCTION, (
            f"SYSTEM_INSTRUCTION must mention '{field}' so Gemini knows to populate it"
        )
