"""Gemini API integration using the official Google Gen AI SDK."""

import os
from pathlib import Path
import time
from typing import Any, TypeVar

from dotenv import load_dotenv
from google import genai
from google.genai import errors as genai_errors
from google.genai import types
from pydantic import BaseModel, ValidationError

from src.config import ENV_FILE_PATH, GeminiModelConfig
from src.models.schemas import ConnectivityCheckResult, RequirementAnalysisResponse

ModelT = TypeVar("ModelT", bound=BaseModel)

PLACEHOLDER_KEYS = frozenset(
    {
        "your_gemini_api_key_here",
        "your_api_key_here",
        "replace_me",
    }
)

SYSTEM_INSTRUCTION = """
You are a senior software requirements engineer for SpecFix AI.
Analyze the supplied product requirements, user stories, or specification documents
and extract structured, testable software requirements.

For each distinct requirement, extract all of the following fields accurately:
1. requirement_id: Stable identifier (e.g., REQ-001, REQ-002).
2. title: Concise requirement title.
3. description: Clear, unambiguous specification description.
4. category: One of Functional, Non-Functional, Security, Performance, UI/UX, Integration, Data & Persistence, Business Logic.
5. user_story: In 'As a <role>, I want <capability>, so that <benefit>' format when applicable.
6. functional_requirements: Concrete system behaviors required.
7. non_functional_requirements: Latency, reliability, security, or scalability constraints.
8. acceptance_conditions: Clear pass/fail verification conditions.
9. business_rules: Domain policies, validations, or constraints.
10. edge_cases: Boundary inputs, failure states, or concurrency/error scenarios.

Additionally, extract the following intelligence fields for each requirement.
Each item in these lists must be an object with two string keys:
  "value"           — the extracted text (1–500 chars)
  "source_evidence" — a brief quote or reference from the input that supports it (may be empty string)

11. keywords: Domain-specific or technical terms that characterise this requirement
    (e.g., "TOTP", "rate limiting", "audit log").
12. actors: Roles, users, or systems that interact with or are affected by this requirement
    (e.g., "admin user", "authentication service", "email provider").
13. entities: Domain objects, data models, or resources involved
    (e.g., "session token", "user account", "audit record").
14. actions: Observable operations the system must perform
    (e.g., "validate TOTP code", "send reset email", "lock account").
15. conditions: Preconditions or triggering states that must be true
    (e.g., "user is authenticated", "token has not expired").
16. constraints: Explicit limits, rules, or non-negotiable boundaries
    (e.g., "maximum 3 attempts per hour", "token valid for 15 minutes").
17. outcomes: Measurable results or state changes expected after the requirement is fulfilled
    (e.g., "session created", "account locked", "email delivered").
18. dependencies: Other requirements, systems, or services this requirement relies on
    (e.g., "REQ-005 Password Policy", "SMTP gateway", "2FA provider").
19. missing_information: Gaps, unstated assumptions, or questions that need clarification
    (e.g., "recovery flow for lost authenticator not specified").
20. contradictions: Internal conflicts or inconsistencies found within the specification
    (e.g., "section 3 says 5 retries but section 7 says 3").

If a list has no relevant items, return an empty array [] for that field.
Do not invent items that are not supported by the provided specification text.
Return valid JSON conforming strictly to the response schema.
""".strip()


class GeminiServiceError(Exception):
    """Base exception for Gemini service failures."""


class GeminiConfigError(GeminiServiceError):
    """Raised when the Gemini API key is missing or invalidly configured."""


class GeminiRateLimitError(GeminiServiceError):
    """Raised when Gemini API quota or rate limits are exceeded."""


class GeminiAPIError(GeminiServiceError):
    """Raised on Gemini API authentication, connectivity, or server errors."""


class GeminiResponseError(GeminiServiceError):
    """Raised when the model returns empty, malformed, or schema-invalid output."""


def load_gemini_api_key(env_path: Path = ENV_FILE_PATH) -> str:
    """Load and validate the Gemini API key from .env, environment variables, or Streamlit secrets."""
    if env_path.exists():
        load_dotenv(dotenv_path=env_path, override=False)

    streamlit_key = ""
    try:
        import streamlit as st

        streamlit_key = st.secrets.get("GEMINI_API_KEY", "")
    except Exception:
        # Streamlit may be unavailable or have no secrets configured locally.
        streamlit_key = ""

    raw_key = (
        os.getenv("GEMINI_API_KEY")
        or os.getenv("GOOGLE_API_KEY")
        or streamlit_key
        or ""
    )

    cleaned = raw_key.strip()
    if not cleaned or cleaned.lower() in PLACEHOLDER_KEYS:
        raise GeminiConfigError(
            "GEMINI_API_KEY is not configured. Configure it in .env or Streamlit secrets."
        )
    return cleaned

class BaseGeminiService:
    """Shared Gemini SDK client management, error mapping, and schema parsing."""

    def __init__(
        self,
        config: GeminiModelConfig | None = None,
        api_key: str | None = None,
        client: Any | None = None,
        env_path: Path = ENV_FILE_PATH,
    ) -> None:
        self._env_path = env_path
        if config is None and self._env_path.exists():
            load_dotenv(dotenv_path=self._env_path, override=False)
        self.config = config or GeminiModelConfig.from_env()
        self._explicit_api_key = api_key.strip() if api_key else None
        self._client = client

    def is_configured(self) -> bool:
        """Return True if a usable non-placeholder API key or injected client exists."""
        if self._client is not None:
            return True
        if self._explicit_api_key and self._explicit_api_key.lower() not in PLACEHOLDER_KEYS:
            return True
        try:
            load_gemini_api_key(self._env_path)
            return True
        except GeminiConfigError:
            return False

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        key = self._explicit_api_key
        if not key or key.lower() in PLACEHOLDER_KEYS:
            key = load_gemini_api_key(self._env_path)
        self._client = genai.Client(api_key=key)
        return self._client

    def generate_structured(
        self,
        prompt: str,
        system_instruction: str,
        response_schema: type[ModelT],
    ) -> ModelT:
        """Call Gemini with structured JSON output validated by a Pydantic schema."""
        client = self._get_client()
        generation_config = types.GenerateContentConfig(
            system_instruction=system_instruction,
            temperature=self.config.temperature,
            max_output_tokens=self.config.max_output_tokens,
            response_mime_type="application/json",
            response_schema=response_schema,
        )

        try:
            response = client.models.generate_content(
                model=self.config.model_name,
                contents=prompt,
                config=generation_config,
            )
        except genai_errors.APIError as exc:
            raise self._map_api_error(exc) from exc
        except Exception as exc:
            raise GeminiAPIError(
                f"Gemini request failed due to a network or client error: {type(exc).__name__}"
            ) from exc

        return self._parse_response(response, response_schema)

    def verify_connectivity(self) -> ConnectivityCheckResult:
        """Perform a lightweight live API ping without exposing any credentials."""
        start = time.monotonic()
        try:
            client = self._get_client()
            response = client.models.generate_content(
                model=self.config.model_name,
                contents="Reply with OK.",
                config=types.GenerateContentConfig(
                    temperature=0.0,
                    max_output_tokens=16,
                ),
            )
            elapsed_ms = int((time.monotonic() - start) * 1000)
            text = (getattr(response, "text", None) or "").strip()
            if not text:
                return ConnectivityCheckResult(
                    ok=False,
                    model_name=self.config.model_name,
                    latency_ms=elapsed_ms,
                    message="Model returned an empty response during connectivity check.",
                )
            return ConnectivityCheckResult(
                ok=True,
                model_name=self.config.model_name,
                latency_ms=elapsed_ms,
                message=f"Connected to {self.config.model_name} ({elapsed_ms} ms).",
            )
        except GeminiServiceError as exc:
            elapsed_ms = int((time.monotonic() - start) * 1000)
            return ConnectivityCheckResult(
                ok=False,
                model_name=self.config.model_name,
                latency_ms=elapsed_ms,
                message=str(exc),
            )
        except genai_errors.APIError as exc:
            elapsed_ms = int((time.monotonic() - start) * 1000)
            return ConnectivityCheckResult(
                ok=False,
                model_name=self.config.model_name,
                latency_ms=elapsed_ms,
                message=str(self._map_api_error(exc)),
            )
        except Exception as exc:
            elapsed_ms = int((time.monotonic() - start) * 1000)
            return ConnectivityCheckResult(
                ok=False,
                model_name=self.config.model_name,
                latency_ms=elapsed_ms,
                message=f"Connectivity check failed: {type(exc).__name__}.",
            )

    def _map_api_error(self, exc: genai_errors.APIError) -> GeminiServiceError:
        code = getattr(exc, "code", None)
        status = str(getattr(exc, "status", "") or "").upper()

        if code == 429 or "RESOURCE_EXHAUSTED" in status:
            return GeminiRateLimitError(
                "Gemini API rate limit or quota exceeded. Wait briefly and retry."
            )
        if code in (401, 403) or "PERMISSION_DENIED" in status or "UNAUTHENTICATED" in status:
            return GeminiAPIError(
                "Gemini API authentication failed. Verify GEMINI_API_KEY in your .env file."
            )
        if code == 400:
            return GeminiAPIError(
                "Gemini rejected the request payload or model configuration."
            )
        if code == 404:
            return GeminiAPIError(
                f"Configured model '{self.config.model_name}' is unavailable (HTTP 404). "
                "Update GEMINI_MODEL in .env (e.g., gemini-3.5-flash-lite)."
            )
        return GeminiAPIError(
            f"Gemini API returned an error (HTTP {code or 'unknown'}). Please retry later."
        )

    @staticmethod
    def _parse_response(response: Any, response_schema: type[ModelT]) -> ModelT:
        parsed = getattr(response, "parsed", None)
        if isinstance(parsed, response_schema):
            return parsed

        raw_text = (getattr(response, "text", None) or "").strip()
        if not raw_text:
            raise GeminiResponseError(
                "Gemini returned an empty response. Try refining or shortening the input."
            )

        try:
            return response_schema.model_validate_json(raw_text)
        except ValidationError as exc:
            raise GeminiResponseError(
                f"Gemini response failed schema validation: {exc.error_count()} validation error(s)."
            ) from exc
        except Exception as exc:
            raise GeminiResponseError(
                "Gemini returned malformed JSON that could not be parsed."
            ) from exc


class GeminiRequirementAnalyzer(BaseGeminiService):
    """Client wrapper for structured requirement extraction via Google Gen AI."""

    def analyze_requirements(self, specification_text: str) -> RequirementAnalysisResponse:
        """Send specification text to Gemini and return Pydantic-validated output."""
        cleaned_input = (specification_text or "").strip()
        if len(cleaned_input) < 15:
            raise ValueError(
                "Specification input is too short. Provide at least 15 characters for analysis."
            )

        prompt = (
            "Analyze the following product specification and extract structured "
            "requirements:\n\n"
            f"{cleaned_input}"
        )
        return self.generate_structured(
            prompt=prompt,
            system_instruction=SYSTEM_INSTRUCTION,
            response_schema=RequirementAnalysisResponse,
        )
