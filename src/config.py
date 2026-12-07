"""Application-wide configuration, theme tokens, and navigation metadata."""

from dataclasses import dataclass
import os
from pathlib import Path

BASE_DIR: Path = Path(__file__).resolve().parent.parent
DATA_DIR: Path = BASE_DIR / "data"
DEFAULT_DB_PATH: Path = DATA_DIR / "specfix.db"
ENV_FILE_PATH: Path = BASE_DIR / ".env"

APP_NAME: str = "SpecFix AI"
APP_PHASE: str = "Full Pipeline · Spec → BDD → Playwright → Parity"
DEFAULT_PLAYWRIGHT_TIMEOUT_SECONDS: int = 30
MAX_UPLOAD_PY_BYTES: int = 1 * 1024 * 1024
MAX_UPLOAD_ZIP_BYTES: int = 5 * 1024 * 1024
MAX_UNCOMPRESSED_ZIP_BYTES: int = 10 * 1024 * 1024
MAX_ZIP_FILE_COUNT: int = 100
MAX_ZIP_DEPTH: int = 8

SUPPORTED_SPEC_EXTENSIONS: tuple[str, ...] = ("txt", "pdf", "docx")
MAX_SPEC_INPUT_CHARS: int = 40000


@dataclass(frozen=True)
class GeminiModelConfig:
    """Isolated Gemini model configuration loaded from environment defaults."""

    model_name: str = "gemini-3.5-flash-lite"
    temperature: float = 0.2
    max_output_tokens: int = 4096

    @classmethod
    def from_env(cls) -> "GeminiModelConfig":
        """Build configuration from environment variables with safe fallbacks."""
        model = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip() or "gemini-3.5-flash-lite"
        raw_temp = os.getenv("GEMINI_TEMPERATURE", "0.2").strip()
        raw_tokens = os.getenv("GEMINI_MAX_OUTPUT_TOKENS", "4096").strip()
        try:
            temperature = float(raw_temp)
        except ValueError:
            temperature = 0.2
        try:
            max_output_tokens = int(raw_tokens)
        except ValueError:
            max_output_tokens = 4096
        return cls(
            model_name=model,
            temperature=max(0.0, min(temperature, 1.0)),
            max_output_tokens=max(256, min(max_output_tokens, 8192)),
        )

PALETTE: dict[str, str] = {
    "background": "#F5F5F7",
    "surface": "#FFFFFF",
    "text_primary": "#1D1D1F",
    "text_secondary": "#86868B",
    "border": "#E5E5EA",
    "accent": "#6B9B80",
    "accent_hover": "#5A876E",
    "accent_soft": "#EEF4F0",
    "success": "#34A853",
}


@dataclass(frozen=True)
class NavItem:
    """Represents a single sidebar navigation entry."""

    key: str
    label: str
    icon: str
    description: str


NAV_ITEMS: tuple[NavItem, ...] = (
    NavItem(
        key="Dashboard",
        label="Dashboard",
        icon=":material/space_dashboard:",
        description="Workspace overview, project metrics, and recent activity.",
    ),
    NavItem(
        key="Requirements",
        label="Requirements",
        icon=":material/description:",
        description="Product specification ingestion and requirement breakdown.",
    ),
    NavItem(
        key="Requirement Explorer",
        label="Requirement Explorer",
        icon=":material/manage_search:",
        description="Searchable, filterable requirement browsing with intelligence and traceability.",
    ),
    NavItem(
        key="AI Analysis",
        label="AI Analysis",
        icon=":material/hub:",
        description="Specification parsing, ambiguity detection, and flow modeling.",
    ),
    NavItem(
        key="Test Cases",
        label="Test Cases",
        icon=":material/checklist:",
        description="End-to-end test case synthesis and execution tracking.",
    ),
    NavItem(
        key="Traceability Explorer",
        label="Traceability Explorer",
        icon=":material/account_tree:",
        description="Visual coverage of the requirement-to-execution relationship chain.",
    ),
    NavItem(
        key="Code Parity",
        label="Code Parity",
        icon=":material/compare_arrows:",
        description="Implementation alignment verification against product specs.",
    ),
    NavItem(
        key="Reports",
        label="Reports",
        icon=":material/analytics:",
        description="Coverage summaries, parity diagnostics, and exportable audits.",
    ),
    NavItem(
        key="Settings",
        label="Settings",
        icon=":material/tune:",
        description="Workspace configuration, database info, and system preferences.",
    ),
)

NAV_LABELS: list[str] = [item.label for item in NAV_ITEMS]
