"""Non-secret application settings persistence in SQLite."""

from pathlib import Path

from src.config import DEFAULT_DB_PATH, DEFAULT_PLAYWRIGHT_TIMEOUT_SECONDS, GeminiModelConfig
from src.database.connection import get_connection
from src.database.helpers import insert_activity_log, utc_now_str
from src.models.schemas import AppSettingsConfig

_ALLOWED_KEYS = frozenset(
    {
        "gemini_model",
        "gemini_temperature",
        "gemini_max_output_tokens",
        "playwright_timeout_seconds",
    }
)


def _default_settings_from_env() -> AppSettingsConfig:
    env_cfg = GeminiModelConfig.from_env()
    return AppSettingsConfig(
        gemini_model=env_cfg.model_name,
        gemini_temperature=env_cfg.temperature,
        gemini_max_output_tokens=env_cfg.max_output_tokens,
        playwright_timeout_seconds=DEFAULT_PLAYWRIGHT_TIMEOUT_SECONDS,
    )


def load_app_settings(db_path: Path = DEFAULT_DB_PATH) -> AppSettingsConfig:
    """Load non-secret settings from SQLite, falling back to environment defaults."""
    defaults = _default_settings_from_env()
    if not db_path.exists():
        return defaults

    with get_connection(db_path) as conn:
        table_exists = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='app_settings'"
        ).fetchone()
        if table_exists is None:
            return defaults
        rows = conn.execute("SELECT setting_key, setting_value FROM app_settings").fetchall()

    stored = {
        row["setting_key"]: row["setting_value"]
        for row in rows
        if row["setting_key"] in _ALLOWED_KEYS
    }
    if not stored:
        return defaults

    return AppSettingsConfig(
        gemini_model=stored.get("gemini_model", defaults.gemini_model),
        gemini_temperature=float(stored.get("gemini_temperature", defaults.gemini_temperature)),
        gemini_max_output_tokens=int(
            stored.get("gemini_max_output_tokens", defaults.gemini_max_output_tokens)
        ),
        playwright_timeout_seconds=int(
            stored.get("playwright_timeout_seconds", defaults.playwright_timeout_seconds)
        ),
    )


def save_app_settings(
    settings: AppSettingsConfig,
    db_path: Path = DEFAULT_DB_PATH,
) -> AppSettingsConfig:
    """Validate and persist non-secret settings into SQLite app_settings."""
    validated = AppSettingsConfig.model_validate(settings.model_dump())
    now = utc_now_str()
    pairs = {
        "gemini_model": validated.gemini_model,
        "gemini_temperature": str(validated.gemini_temperature),
        "gemini_max_output_tokens": str(validated.gemini_max_output_tokens),
        "playwright_timeout_seconds": str(validated.playwright_timeout_seconds),
    }

    with get_connection(db_path) as conn:
        for key, value in pairs.items():
            conn.execute(
                """
                INSERT INTO app_settings (setting_key, setting_value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(setting_key) DO UPDATE SET
                    setting_value = excluded.setting_value,
                    updated_at = excluded.updated_at
                """,
                (key, value, now),
            )
        insert_activity_log(
            conn,
            project_id=None,
            project_name="SpecFix Workspace",
            action="Settings Updated",
            details=(
                f"Model={validated.gemini_model}, Temp={validated.gemini_temperature}, "
                f"Tokens={validated.gemini_max_output_tokens}, Timeout={validated.playwright_timeout_seconds}s."
            ),
            created_at=now,
        )
    return validated
