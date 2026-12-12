"""Process settings for wiring. Values come from the environment only."""

from pathlib import Path
from typing import Any

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Service settings.

    The service never reads a .env file implicitly; callers that want one load it
    with python-dotenv (override=False) before constructing Settings.
    """

    model_config = SettingsConfigDict(env_prefix="JOB_MATCHING_", extra="ignore")

    # Directory holding private policy documents, normally inside the internal/
    # submodule. No default: a run that needs policy must say where it is.
    policy_dir: Path | None = None

    # Deep Agent evidence exploration is optional; the main graph runs without it.
    deep_agent_enabled: bool = False

    # Langfuse prompt label used for managed prompts.
    prompt_label: str = "production"

    @field_validator("policy_dir", mode="before")
    @classmethod
    def _blank_policy_dir_is_unset(cls, value: Any) -> Any:
        # An empty value (e.g. copied from .env.example) must not become Path(".").
        if isinstance(value, str) and not value.strip():
            return None
        return value
