"""SpecFix AI Streamlit entrypoint."""

import streamlit as st

from src.config import APP_NAME, DEFAULT_DB_PATH
from src.database.connection import init_db
from src.database.seed import seed_sample_data
from src.pages.ai_analysis import render_ai_analysis
from src.pages.code_parity import render_code_parity
from src.pages.dashboard import render_dashboard
from src.pages.reports import render_reports
from src.pages.requirement_explorer import render_requirement_explorer
from src.pages.requirements import render_requirements
from src.pages.settings import render_settings
from src.pages.test_cases import render_test_cases
from src.pages.traceability_explorer import render_traceability_explorer
from src.ui.sidebar import render_sidebar
from src.ui.styles import inject_global_styles


def main() -> None:
    """Configure page, initialize SQLite workspace, and route active view."""
    st.set_page_config(
        page_title=APP_NAME,
        page_icon=":material/verified:",
        layout="wide",
        initial_sidebar_state="expanded",
    )

    inject_global_styles()

    init_db(DEFAULT_DB_PATH)
    seed_sample_data(DEFAULT_DB_PATH)

    if "active_page" not in st.session_state:
        st.session_state["active_page"] = "Dashboard"

    selected_page = render_sidebar(st.session_state["active_page"])
    if selected_page != st.session_state["active_page"]:
        st.session_state["active_page"] = selected_page
        st.session_state["new_project_open"] = False
        st.rerun()

    if st.session_state["active_page"] == "Dashboard":
        render_dashboard(DEFAULT_DB_PATH)
    elif st.session_state["active_page"] == "Requirements":
        render_requirements(DEFAULT_DB_PATH)
    elif st.session_state["active_page"] == "Requirement Explorer":
        render_requirement_explorer(DEFAULT_DB_PATH)
    elif st.session_state["active_page"] == "AI Analysis":
        render_ai_analysis(DEFAULT_DB_PATH)
    elif st.session_state["active_page"] == "Test Cases":
        render_test_cases(DEFAULT_DB_PATH)
    elif st.session_state["active_page"] == "Traceability Explorer":
        render_traceability_explorer(DEFAULT_DB_PATH)
    elif st.session_state["active_page"] == "Code Parity":
        render_code_parity(DEFAULT_DB_PATH)
    elif st.session_state["active_page"] == "Reports":
        render_reports(DEFAULT_DB_PATH)
    elif st.session_state["active_page"] == "Settings":
        render_settings(DEFAULT_DB_PATH)
    else:
        render_dashboard(DEFAULT_DB_PATH)


if __name__ == "__main__":
    main()
