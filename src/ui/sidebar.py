"""Sidebar navigation component for SpecFix AI."""

import streamlit as st

from src.config import APP_NAME, APP_PHASE, NAV_ITEMS


def render_sidebar(active_page: str) -> str:
    """Render the minimalist sidebar navigation and return the selected page key."""
    with st.sidebar:
        st.markdown(
            f'<div class="sf-brand">'
            f'<div class="sf-brand-title">{APP_NAME}</div>'
            '<div class="sf-brand-subtitle">Spec-to-Test &amp; Parity Engine</div>'
            "</div>"
            '<div class="sf-nav-section-label">Workspace</div>',
            unsafe_allow_html=True,
        )

        selected = active_page
        for item in NAV_ITEMS:
            is_active = item.key == active_page
            if st.button(
                item.label,
                icon=item.icon,
                key=f"nav_{item.key}",
                type="primary" if is_active else "secondary",
                width="stretch",
            ):
                selected = item.key

        st.markdown(
            '<div style="margin-top:2rem; padding-top:1rem; border-top:1px solid #E5E5EA;">'
            f'<div style="font-size:0.74rem; color:#86868B;">{APP_PHASE}</div>'
            "</div>",
            unsafe_allow_html=True,
        )

    return selected
