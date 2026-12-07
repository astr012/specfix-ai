"""Settings page: Gemini API status, connectivity check, model settings, and timeouts."""

from html import escape
from pathlib import Path

from pydantic import ValidationError
import streamlit as st

from services.gemini_service import BaseGeminiService
from services.settings_service import (
    check_gemini_connectivity,
    is_api_key_configured,
    sync_non_secret_settings_to_env,
    update_workspace_settings,
)
from src.config import (
    APP_NAME,
    APP_PHASE,
    DEFAULT_DB_PATH,
    ENV_FILE_PATH,
    SUPPORTED_SPEC_EXTENSIONS,
)
from src.database.repository import load_app_settings
from src.ui.components import render_metric_grid, render_page_header


def render_settings(
    db_path: Path = DEFAULT_DB_PATH,
    env_path: Path = ENV_FILE_PATH,
    connectivity_service: BaseGeminiService | None = None,
) -> None:
    """Render workspace settings, connectivity checks, and application metadata."""
    render_page_header(
        "Settings",
        "Manage Gemini model parameters, API connectivity checks, and Playwright execution timeouts",
    )

    flash = st.session_state.pop("settings_flash_message", None)
    if flash:
        st.success(flash)

    current = load_app_settings(db_path=db_path)
    api_configured = is_api_key_configured(env_path=env_path)
    env_exists = env_path.exists()

    render_metric_grid(
        [
            ("Gemini API Key", "Configured" if api_configured else "Not Configured", "Secret hidden from UI and logs"),
            ("Configured Model", current.gemini_model, f"Temp {current.gemini_temperature} · Max {current.gemini_max_output_tokens} tok"),
            ("Playwright Timeout", f"{current.playwright_timeout_seconds} s", "Isolated execution limit"),
            (".env File", "Present" if env_exists else "Missing", "Protected from silent overwrites"),
        ]
    )

    st.markdown(
        '<div class="sf-section-title">API Connectivity Verification</div>',
        unsafe_allow_html=True,
    )
    if st.button(
        "Verify Gemini API Connectivity",
        icon=":material/network_check:",
        type="secondary",
        key="settings_verify_api_btn",
    ):
        active_svc = (
            connectivity_service
            or st.session_state.get("settings_connectivity_service")
        )
        with st.spinner("Testing Gemini API connectivity..."):
            result = check_gemini_connectivity(
                db_path=db_path,
                env_path=env_path,
                service=active_svc,
            )
        if result.ok:
            st.success(result.message)
        else:
            st.error(result.message)

    st.markdown(
        '<div class="sf-section-title">Model &amp; Execution Configuration</div>',
        unsafe_allow_html=True,
    )
    with st.form("settings_config_form"):
        c1, c2 = st.columns(2, gap="medium")
        with c1:
            gemini_model = st.text_input(
                "Gemini Model Name",
                value=current.gemini_model,
                key="settings_model_input",
            )
            gemini_temperature = st.number_input(
                "Temperature (0.0 – 1.0)",
                min_value=0.0,
                max_value=1.0,
                value=float(current.gemini_temperature),
                step=0.05,
                key="settings_temp_input",
            )
        with c2:
            gemini_max_tokens = st.number_input(
                "Max Output Tokens (256 – 8192)",
                min_value=256,
                max_value=8192,
                value=int(current.gemini_max_output_tokens),
                step=256,
                key="settings_tokens_input",
            )
            playwright_timeout = st.number_input(
                "Playwright Execution Timeout (Seconds, 5 – 120)",
                min_value=5,
                max_value=120,
                value=int(current.playwright_timeout_seconds),
                step=5,
                key="settings_timeout_input",
            )

        save_clicked = st.form_submit_button(
            "Save Settings",
            type="primary",
            width="stretch",
        )

    if save_clicked:
        try:
            saved = update_workspace_settings(
                gemini_model=gemini_model,
                gemini_temperature=float(gemini_temperature),
                gemini_max_output_tokens=int(gemini_max_tokens),
                playwright_timeout_seconds=int(playwright_timeout),
                db_path=db_path,
            )
            st.session_state["settings_flash_message"] = (
                f"Settings saved to SQLite (model={saved.gemini_model}, "
                f"timeout={saved.playwright_timeout_seconds}s)."
            )
            st.rerun()
        except (ValidationError, ValueError) as exc:
            msg = exc.errors()[0]["msg"] if isinstance(exc, ValidationError) else str(exc)
            st.error(msg)

    with st.expander("Optional: Sync Non-Secret Settings to .env", expanded=False):
        st.caption(
            "Settings are persisted in SQLite by default. Checking the confirmation below "
            "updates only GEMINI_MODEL, GEMINI_TEMPERATURE, and GEMINI_MAX_OUTPUT_TOKENS in .env "
            "while leaving GEMINI_API_KEY untouched."
        )
        confirm_env = st.checkbox(
            "Confirm explicit update of non-secret model keys in .env",
            value=False,
            key="settings_confirm_env_sync",
        )
        if st.button(
            "Write Non-Secret Settings to .env",
            type="secondary",
            key="settings_sync_env_btn",
        ):
            try:
                sync_non_secret_settings_to_env(
                    settings=load_app_settings(db_path=db_path),
                    confirmed=confirm_env,
                    env_path=env_path,
                )
                st.success("Non-secret model configuration synced to .env.")
            except ValueError as exc:
                st.error(str(exc))

    st.markdown(
        '<div class="sf-section-title">Application Configuration Information</div>',
        unsafe_allow_html=True,
    )
    supported_uploads = ", ".join(ext.upper() for ext in SUPPORTED_SPEC_EXTENSIONS)
    st.markdown(
        '<div class="sf-card">'
        '<div class="sf-row-header" style="margin-bottom:0.65rem;">'
        f'<div class="sf-row-title">{escape(APP_NAME)} Environment</div>'
        '<span class="sf-badge sf-badge-accent">Operational</span>'
        "</div>"
        '<div class="sf-row-meta">'
        f"<span>Phase: {escape(APP_PHASE)}</span>"
        "<span>Storage Engine: SQLite</span>"
        f"<span>Database Path: {escape(str(db_path))}</span>"
        f"<span>Supported Spec Formats: {escape(supported_uploads)}</span>"
        "<span>Playwright Target Policy: localhost / 127.0.0.1 only</span>"
        "</div>"
        "</div>",
        unsafe_allow_html=True,
    )
