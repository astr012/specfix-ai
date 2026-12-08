"""Streamlit AppTest verification for navigation and project creation."""

from pathlib import Path

from streamlit.testing.v1 import AppTest

from src.config import NAV_LABELS
import src.config as config
import src.database.connection as connection
import src.database.repository as repository
import src.database.seed as seed
from src.models.schemas import ProjectCreate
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


def test_sidebar_navigation_all_pages(monkeypatch, tmp_path: Path) -> None:
    db_path = tmp_path / "ui_nav.db"
    _patch_db_path(monkeypatch, db_path)

    at = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"))
    at.run()
    assert not at.exception

    for label in NAV_LABELS:
        nav_btn = next(b for b in at.sidebar.button if b.key == f"nav_{label}")
        nav_btn.click().run()
        assert not at.exception
        assert at.session_state["active_page"] == label


def test_new_project_button_opens_dialog_and_persists(
    monkeypatch,
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "ui_create.db"
    _patch_db_path(monkeypatch, db_path)

    at = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"))
    at.run()
    assert not at.exception

    new_btn = next(
        b for b in at.button if b.key == "dashboard_new_project_btn"
    )
    new_btn.click().run()
    assert not at.exception

    # Fill the dialog form fields and submit
    name_input = next(t for t in at.text_input if "Project Name" in t.label)
    name_input.input("Inventory Sync Spec")

    desc_input = next(t for t in at.text_area if "Description" in t.label)
    desc_input.input("Warehouse stock synchronization rules.")

    submit_btn = next(b for b in at.button if b.label == "Create Project")
    submit_btn.click().run()
    assert not at.exception

    projects = repository.list_projects(db_path=db_path)
    assert any(p.name == "Inventory Sync Spec" and not p.is_sample for p in projects)



def test_dashboard_open_project_and_no_raw_html_in_markdown(
    monkeypatch,
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "ui_open_proj.db"
    _patch_db_path(monkeypatch, db_path)
    connection.init_db(db_path)

    user_proj = repository.create_project(
        ProjectCreate(name="Portal Alpha", description="User project with no sample badge"),
        db_path=db_path,
    )

    at = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"))
    at.run(timeout=15)
    assert not at.exception

    # Ensure zero indented HTML lines or unrendered code blocks exist in Dashboard markdown
    for md in at.markdown:
        if "<style>" in md.value:
            continue
        for line in md.value.splitlines():
            assert not line.startswith("    "), f"Indented HTML line risk: {line}"

    open_btn = next(b for b in at.button if b.key == f"dash_open_project_{user_proj.id}")
    open_btn.click().run(timeout=15)
    assert not at.exception
    assert at.session_state["active_page"] == "Requirements"
    assert at.session_state["active_project_id"] == user_proj.id
