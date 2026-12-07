"""Settings resolution, validation, connectivity verification, and safe .env sync."""

from pathlib import Path

from services.gemini_service import BaseGeminiService, GeminiConfigError, load_gemini_api_key
from src.config import DEFAULT_DB_PATH, ENV_FILE_PATH, GeminiModelConfig
from src.database.repository import load_app_settings, save_app_settings
from src.models.schemas import AppSettingsConfig, ConnectivityCheckResult


def get_effective_model_config(db_path: Path = DEFAULT_DB_PATH) -> GeminiModelConfig:
    """Resolve Gemini model configuration from persisted settings with env fallback."""
    settings = load_app_settings(db_path=db_path)
    return GeminiModelConfig(
        model_name=settings.gemini_model,
        temperature=settings.gemini_temperature,
        max_output_tokens=settings.gemini_max_output_tokens,
    )


def get_effective_playwright_timeout(db_path: Path = DEFAULT_DB_PATH) -> int:
    """Resolve configured Playwright execution timeout in seconds."""
    return load_app_settings(db_path=db_path).playwright_timeout_seconds


def is_api_key_configured(env_path: Path = ENV_FILE_PATH) -> bool:
    """Return True if a valid non-placeholder API key is present without exposing it."""
    try:
        load_gemini_api_key(env_path=env_path)
        return True
    except GeminiConfigError:
        return False


def check_gemini_connectivity(
    db_path: Path = DEFAULT_DB_PATH,
    env_path: Path = ENV_FILE_PATH,
    service: BaseGeminiService | None = None,
) -> ConnectivityCheckResult:
    """Verify Gemini API connectivity using the active model configuration."""
    if service is not None:
        return service.verify_connectivity()
    cfg = get_effective_model_config(db_path=db_path)
    return BaseGeminiService(config=cfg, env_path=env_path).verify_connectivity()


def update_workspace_settings(
    gemini_model: str,
    gemini_temperature: float,
    gemini_max_output_tokens: int,
    playwright_timeout_seconds: int,
    db_path: Path = DEFAULT_DB_PATH,
) -> AppSettingsConfig:
    """Validate and save non-secret workspace settings into SQLite."""
    payload = AppSettingsConfig(
        gemini_model=gemini_model,
        gemini_temperature=gemini_temperature,
        gemini_max_output_tokens=gemini_max_output_tokens,
        playwright_timeout_seconds=playwright_timeout_seconds,
    )
    return save_app_settings(payload, db_path=db_path)


def sync_non_secret_settings_to_env(
    settings: AppSettingsConfig,
    confirmed: bool,
    env_path: Path = ENV_FILE_PATH,
) -> bool:
    """Explicitly update non-secret model keys in .env only when user confirms."""
    if not confirmed:
        raise ValueError("Explicit confirmation is required before modifying .env.")

    updates = {
        "GEMINI_MODEL": settings.gemini_model,
        "GEMINI_TEMPERATURE": str(settings.gemini_temperature),
        "GEMINI_MAX_OUTPUT_TOKENS": str(settings.gemini_max_output_tokens),
    }

    existing_lines: list[str] = []
    if env_path.exists():
        existing_lines = env_path.read_text(encoding="utf-8").splitlines()

    seen_keys: set[str] = set()
    new_lines: list[str] = []
    for line in existing_lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            new_lines.append(line)
            continue
        key, _ = stripped.split("=", 1)
        key_clean = key.strip()
        if key_clean in updates:
            new_lines.append(f"{key_clean}={updates[key_clean]}")
            seen_keys.add(key_clean)
        else:
            # Preserve existing lines (including GEMINI_API_KEY) verbatim without reading/logging secrets.
            new_lines.append(line)

    for key, val in updates.items():
        if key not in seen_keys:
            new_lines.append(f"{key}={val}")

    env_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
    return True
