"""Smoke-import tests: verify every service and src module loads cleanly,
and assert key configuration invariants and project-file integrity."""

from pathlib import Path


_BASE = Path(__file__).resolve().parent.parent  # project root


# ---------------------------------------------------------------------------
# Task 3.1 — Module import smoke tests
# (no API calls, no browser, no credentials required)
# ---------------------------------------------------------------------------

def test_service_modules_import_cleanly() -> None:
    """Every module in services/ must be importable without errors."""
    import services.ambiguity_service  # noqa: F401
    import services.ast_analyzer  # noqa: F401
    import services.bdd_validator  # noqa: F401
    import services.code_ingestion  # noqa: F401
    import services.code_parity_service  # noqa: F401
    import services.criteria_audit  # noqa: F401
    import services.document_parser  # noqa: F401
    import services.gemini_service  # noqa: F401
    import services.playwright_service  # noqa: F401
    import services.playwright_validator  # noqa: F401
    import services.reporting_service  # noqa: F401
    import services.settings_service  # noqa: F401
    import services.test_synthesis_service  # noqa: F401


def test_src_modules_import_cleanly() -> None:
    """Every module in src/ must be importable without errors."""
    import src.config  # noqa: F401
    import src.database.connection  # noqa: F401
    import src.database.repository  # noqa: F401
    import src.database.seed  # noqa: F401
    import src.models.schemas  # noqa: F401
    import src.ui.components  # noqa: F401
    import src.ui.sidebar  # noqa: F401
    import src.ui.styles  # noqa: F401


def test_criteria_audit_bdd_validator_import_chain() -> None:
    """bdd_validator imports from criteria_audit — verify the chain resolves."""
    from services.criteria_audit import is_semantic_duplicate  # noqa: F401
    from services.bdd_validator import validate_gherkin_text  # noqa: F401


# ---------------------------------------------------------------------------
# Task 3.2 — Configuration and project-file integrity assertions
# ---------------------------------------------------------------------------

def test_app_phase_length() -> None:
    """APP_PHASE must be 55 characters or fewer for the demo sidebar."""
    from src.config import APP_PHASE
    assert len(APP_PHASE) <= 55, (
        f"APP_PHASE is {len(APP_PHASE)} chars (max 55): {APP_PHASE!r}"
    )


def test_gitignore_contains_required_entries() -> None:
    """Key runtime artifacts must be excluded from version control."""
    gitignore = (_BASE / ".gitignore").read_text(encoding="utf-8")
    required = ["*.log", "data/*.db", "__pycache__/", ".pytest_cache/", ".venv/"]
    for entry in required:
        assert entry in gitignore, f".gitignore is missing required entry: {entry!r}"


def test_env_example_documents_all_variables() -> None:
    """Every required environment variable must appear in .env.example."""
    env_example = (_BASE / ".env.example").read_text(encoding="utf-8")
    required_vars = [
        "GEMINI_API_KEY",
        "GEMINI_MODEL=gemini-3.5-flash-lite",
        "GEMINI_TEMPERATURE",
        "GEMINI_MAX_OUTPUT_TOKENS",
    ]
    for entry in required_vars:
        assert entry in env_example, (
            f".env.example is missing required entry: {entry!r}"
        )


def test_readme_contains_startup_commands() -> None:
    """README must document the standard launch command and test command."""
    readme = (_BASE / "README.md").read_text(encoding="utf-8")
    assert "python -m streamlit run app.py" in readme, (
        "README is missing the standard launch command."
    )
    assert "--server.fileWatcherType poll" in readme, (
        "README is missing the Windows/Python 3.14 watchdog workaround."
    )
    assert "python -m pytest" in readme, (
        "README is missing the test execution command."
    )


def test_demo_requirements_document_exists() -> None:
    """The demo spec document must exist and be non-empty."""
    demo_doc = _BASE / "assets" / "demo" / "login_auth_requirements.txt"
    assert demo_doc.exists(), f"Demo requirements document not found: {demo_doc}"
    content = demo_doc.read_text(encoding="utf-8")
    word_count = len(content.split())
    assert word_count >= 300, (
        f"Demo requirements document is too short ({word_count} words, min 300)."
    )
    for keyword in ("login", "password", "email", "dashboard", "logout"):
        assert keyword in content.lower(), (
            f"Demo requirements document is missing expected keyword: {keyword!r}"
        )
