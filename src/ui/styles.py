"""Apple-inspired minimalist CSS design system for SpecFix AI."""

import streamlit as st

from src.config import PALETTE


def inject_global_styles() -> None:
    """Inject clean light-theme CSS with consistent tokens, grids, and responsive layout."""
    bg = PALETTE["background"]
    surface = PALETTE["surface"]
    text_primary = PALETTE["text_primary"]
    text_secondary = PALETTE["text_secondary"]
    border = PALETTE["border"]
    accent = PALETTE["accent"]
    accent_hover = PALETTE["accent_hover"]
    accent_soft = PALETTE["accent_soft"]
    success = PALETTE["success"]

    st.markdown(
        f"""<style>
html, body, [class*="css"], .stApp {{
    font-family: -apple-system, BlinkMacSystemFont, "SF Pro Display", "SF Pro Text", "Inter", "Segoe UI", Roboto, sans-serif;
    background-color: {bg};
    color: {text_primary};
    -webkit-font-smoothing: antialiased;
}}

[data-testid="stDecoration"] {{ display: none; }}
footer {{ visibility: hidden; }}
[data-testid="stHeader"] {{
    background-color: rgba(245, 245, 247, 0.88);
    backdrop-filter: blur(8px);
}}

.block-container {{
    max-width: 1200px;
    padding-top: 2rem;
    padding-bottom: 3rem;
    padding-left: 2.25rem;
    padding-right: 2.25rem;
}}

/* Sidebar */
[data-testid="stSidebar"] {{
    background-color: {surface};
    border-right: 1px solid {border};
}}
[data-testid="stSidebar"] > div:first-child {{
    padding-top: 1.25rem;
}}
.sf-brand {{
    padding: 0 0.25rem 1rem 0.25rem;
    margin-bottom: 0.6rem;
    border-bottom: 1px solid {border};
}}
.sf-brand-title {{
    font-size: 1.1rem;
    font-weight: 600;
    letter-spacing: -0.02em;
    color: {text_primary};
    margin: 0;
}}
.sf-brand-subtitle {{
    font-size: 0.75rem;
    color: {text_secondary};
    margin-top: 0.2rem;
}}
.sf-nav-section-label {{
    font-size: 0.68rem;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.06em;
    color: {text_secondary};
    margin: 0.65rem 0 0.4rem 0.25rem;
}}

[data-testid="stSidebar"] button {{
    justify-content: flex-start;
    border-radius: 8px;
    font-size: 0.88rem;
    font-weight: 500;
    padding: 0.45rem 0.75rem;
    margin-bottom: 0.1rem;
    white-space: nowrap;
    box-shadow: none;
    transition: background-color 0.15s ease, border-color 0.15s ease;
}}
[data-testid="stSidebar"] button[kind="secondary"] {{
    background-color: transparent;
    border: 1px solid transparent;
    color: {text_primary};
}}
[data-testid="stSidebar"] button[kind="secondary"]:hover {{
    background-color: {bg};
    border-color: transparent;
    color: {text_primary};
}}
[data-testid="stSidebar"] button[kind="primary"] {{
    background-color: {accent_soft};
    border: 1px solid {accent};
    color: {text_primary};
    font-weight: 600;
}}
[data-testid="stSidebar"] button[kind="primary"]:hover {{
    background-color: {accent_soft};
    border-color: {accent_hover};
    color: {text_primary};
}}

/* Buttons */
.main button,
[data-testid="stDialog"] button {{
    white-space: nowrap;
    min-width: max-content;
}}
.main button[kind="primary"],
[data-testid="stDialog"] button[kind="primary"] {{
    background-color: {accent};
    border: 1px solid {accent};
    color: #FFFFFF;
    border-radius: 8px;
    font-weight: 500;
    padding: 0.48rem 1.05rem;
    box-shadow: 0 1px 2px rgba(0, 0, 0, 0.05);
}}
.main button[kind="primary"]:hover,
[data-testid="stDialog"] button[kind="primary"]:hover {{
    background-color: {accent_hover};
    border-color: {accent_hover};
    color: #FFFFFF;
}}
.main button[kind="secondary"],
[data-testid="stDialog"] button[kind="secondary"] {{
    background-color: {surface};
    border: 1px solid {border};
    color: {text_primary};
    border-radius: 8px;
    font-weight: 500;
}}
.main button[kind="secondary"]:hover,
[data-testid="stDialog"] button[kind="secondary"]:hover {{
    border-color: {accent};
    color: {text_primary};
    background-color: #FAFAFC;
}}

/* Focus overrides (zero blue accents) */
button:focus, button:focus-visible,
input:focus, textarea:focus, select:focus {{
    outline: none !important;
    box-shadow: 0 0 0 2px rgba(107, 155, 128, 0.28) !important;
}}
[data-baseweb="input"] > div:focus-within,
[data-baseweb="textarea"] > div:focus-within,
[data-baseweb="select"] > div:focus-within {{
    border-color: {accent} !important;
    box-shadow: 0 0 0 1px {accent} !important;
}}

/* Headings */
.sf-page-title {{
    font-size: 1.75rem;
    font-weight: 600;
    letter-spacing: -0.025em;
    color: {text_primary};
    margin: 0;
    line-height: 1.2;
}}
.sf-page-subtitle {{
    font-size: 0.92rem;
    color: {text_secondary};
    margin-top: 0.3rem;
    margin-bottom: 0;
}}
.sf-section-title {{
    font-size: 1.02rem;
    font-weight: 600;
    letter-spacing: -0.015em;
    color: {text_primary};
    margin: 1.35rem 0 0.75rem 0;
}}

/* Responsive equal-height KPI grid */
.sf-kpi-grid {{
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(155px, 1fr));
    gap: 0.85rem;
    align-items: stretch;
    margin-bottom: 0.5rem;
}}

/* Surface cards */
.sf-card {{
    background-color: {surface};
    border: 1px solid {border};
    border-radius: 10px;
    padding: 1.15rem 1.25rem;
    box-shadow: 0 1px 2px rgba(0, 0, 0, 0.03);
}}
.sf-metric-card {{
    background-color: {surface};
    border: 1px solid {border};
    border-radius: 10px;
    padding: 1.1rem 1.25rem;
    box-shadow: 0 1px 2px rgba(0, 0, 0, 0.03);
    display: flex;
    flex-direction: column;
    justify-content: space-between;
    min-height: 112px;
    box-sizing: border-box;
}}
.sf-metric-label {{
    font-size: 0.78rem;
    font-weight: 500;
    color: {text_secondary};
    margin-bottom: 0.45rem;
}}
.sf-metric-value {{
    font-size: 1.45rem;
    font-weight: 600;
    letter-spacing: -0.02em;
    color: {text_primary};
    line-height: 1.2;
    word-break: break-word;
}}
.sf-metric-caption {{
    font-size: 0.76rem;
    color: {text_secondary};
    margin-top: 0.45rem;
}}

/* Project & activity rows */
.sf-list-card {{
    background-color: {surface};
    border: 1px solid {border};
    border-radius: 10px;
    padding: 1rem 1.15rem;
    margin-bottom: 0.55rem;
    box-shadow: 0 1px 2px rgba(0, 0, 0, 0.025);
}}
.sf-row-header {{
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    gap: 0.75rem;
    flex-wrap: wrap;
}}
.sf-row-badges {{
    display: flex;
    gap: 0.4rem;
    align-items: center;
    flex-wrap: wrap;
}}
.sf-row-title {{
    font-size: 0.95rem;
    font-weight: 600;
    color: {text_primary};
    margin: 0;
}}
.sf-row-desc {{
    font-size: 0.85rem;
    color: {text_secondary};
    margin: 0.4rem 0 0.65rem 0;
    line-height: 1.45;
    word-break: break-word;
}}
.sf-row-meta {{
    display: flex;
    flex-wrap: wrap;
    gap: 0.45rem 1.1rem;
    font-size: 0.77rem;
    color: {text_secondary};
}}
.sf-empty-inline {{
    font-size: 0.78rem;
    color: {text_secondary};
    margin-top: 0.45rem;
    font-style: italic;
}}

/* Semantic badges */
.sf-badge {{
    display: inline-block;
    font-size: 0.71rem;
    font-weight: 500;
    padding: 0.15rem 0.55rem;
    border-radius: 999px;
    border: 1px solid {border};
    background-color: {bg};
    color: {text_secondary};
    white-space: nowrap;
}}
.sf-badge-accent {{
    background-color: {accent_soft};
    border-color: {accent};
    color: {text_primary};
}}
.sf-badge-success {{
    background-color: rgba(52, 168, 83, 0.1);
    border-color: {success};
    color: #1E6F36;
}}
.sf-badge-sample {{
    background-color: #F2F2F4;
    border-color: {border};
    color: {text_secondary};
}}

/* Activity feed */
.sf-activity-item {{
    padding: 0.75rem 0;
    border-bottom: 1px solid {border};
}}
.sf-activity-item:last-child {{
    border-bottom: none;
    padding-bottom: 0.1rem;
}}
.sf-activity-item:first-child {{
    padding-top: 0.1rem;
}}
.sf-activity-top {{
    display: flex;
    justify-content: space-between;
    align-items: baseline;
    gap: 0.5rem;
    flex-wrap: wrap;
}}
.sf-activity-action {{
    font-size: 0.85rem;
    font-weight: 600;
    color: {text_primary};
}}
.sf-activity-time {{
    font-size: 0.73rem;
    color: {text_secondary};
    white-space: nowrap;
}}
.sf-activity-detail {{
    font-size: 0.81rem;
    color: {text_secondary};
    margin-top: 0.2rem;
    line-height: 1.4;
    word-break: break-word;
}}

/* Info strip */
.sf-notice {{
    background-color: {surface};
    border: 1px solid {border};
    border-left: 3px solid {accent};
    border-radius: 8px;
    padding: 0.7rem 0.95rem;
    font-size: 0.83rem;
    color: {text_secondary};
    margin-top: 0.85rem;
    margin-bottom: 1.1rem;
}}

/* Expanders & uploader */
[data-testid="stExpander"] {{
    background-color: {surface};
    border: 1px solid {border};
    border-radius: 10px;
    overflow: hidden;
}}
[data-testid="stFileUploaderDropzone"] {{
    background-color: {surface};
    border: 1px dashed {border};
    border-radius: 10px;
}}
[data-testid="stFileUploaderDropzone"]:hover {{
    border-color: {accent};
}}

/* Responsive stacking on tablet / smaller screens */
@media (max-width: 960px) {{
    .block-container {{
        padding-left: 1.15rem;
        padding-right: 1.15rem;
        padding-top: 1.25rem;
    }}
    [data-testid="stHorizontalBlock"] {{
        flex-wrap: wrap !important;
        gap: 0.75rem !important;
    }}
    [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] {{
        min-width: min(100%, 260px) !important;
        flex: 1 1 260px !important;
    }}
}}
</style>""",
        unsafe_allow_html=True,
    )
