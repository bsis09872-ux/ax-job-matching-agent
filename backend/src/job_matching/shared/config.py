"""Process settings for wiring. Values come from the environment only."""

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import (
    Field,
    SecretStr,
    ValidationInfo,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict

from job_matching.shared.errors import ConfigurationError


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

    # Langfuse run tracing (metadata only, guides/langfuse-guide.md §8). Off by default.
    tracing_enabled: bool = False

    # Langfuse prompt label used for managed prompts.
    prompt_label: str = "production"

    @field_validator("policy_dir", mode="before")
    @classmethod
    def _blank_policy_dir_is_unset(cls, value: Any) -> Any:
        # An empty value (e.g. copied from .env.example) must not become Path(".").
        if isinstance(value, str) and not value.strip():
            return None
        return value


class MCPServerSettings(BaseSettings):
    """Where one of this project's own MCP servers listens and how to reach it.

    The server side reads host, port, allowed_hosts and auth_token; the client side
    reads url and auth_token. Each server has its own prefix and its own token.
    Nothing here has a usable default except the loopback bind address.
    """

    model_config = SettingsConfigDict(extra="ignore")

    host: str = "127.0.0.1"
    port: int | None = Field(default=None, ge=1, le=65535)
    url: str | None = None
    auth_token: SecretStr | None = None
    # Comma-separated Host header values; required only for a non-loopback bind.
    allowed_hosts: str = ""

    @field_validator("port", "url", "auth_token", mode="before")
    @classmethod
    def _blank_is_unset(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    def _name(self) -> str:
        return self.model_config.get("env_prefix", "") or type(self).__name__

    def require_port(self) -> int:
        if self.port is None:
            raise ConfigurationError(f"{self._name()}PORT is not set")
        return self.port

    def require_url(self) -> str:
        if self.url is None:
            raise ConfigurationError(f"{self._name()}URL is not set")
        return self.url

    def require_token(self) -> str:
        if self.auth_token is None:
            raise ConfigurationError(f"{self._name()}AUTH_TOKEN is not set")
        return self.auth_token.get_secret_value()

    def host_allowlist(self) -> list[str]:
        return [h.strip() for h in self.allowed_hosts.split(",") if h.strip()]


class ApiServerSettings(BaseSettings):
    """Where the batch API listens: JOB_MATCHING_API_* (python -m job_matching.serve).

    Loopback by default; the API has no authentication. A non-loopback host must
    list the Host header values it accepts (checked in the serve root).
    """

    model_config = SettingsConfigDict(env_prefix="JOB_MATCHING_API_", extra="ignore")

    host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1, le=65535)
    allowed_hosts: str = ""

    @field_validator("host", "port", mode="before")
    @classmethod
    def _blank_is_default(cls, value: Any, info: ValidationInfo) -> Any:
        if isinstance(value, str) and not value.strip():
            return cls.model_fields[info.field_name].default
        return value

    def listed_hosts(self) -> list[str]:
        return [h.strip() for h in self.allowed_hosts.split(",") if h.strip()]


class SalaryMCPSettings(MCPServerSettings):
    """Salary reference MCP server (WBS 4.1): SALARY_MCP_* variables."""

    model_config = SettingsConfigDict(env_prefix="SALARY_MCP_", extra="ignore")


class NotionMCPSettings(MCPServerSettings):
    """Notion MCP server (WBS 4.4): NOTION_MCP_* variables, its own bearer token."""

    model_config = SettingsConfigDict(env_prefix="NOTION_MCP_", extra="ignore")

    # Card write tools on the server (NOTION_MCP_CARD_WRITES). Off by default.
    card_writes: bool = False

    @field_validator("card_writes", mode="before")
    @classmethod
    def _blank_is_off(cls, value: Any) -> Any:
        return _blank_to_false(value)


def _blank_to_false(value: Any) -> Any:
    return False if isinstance(value, str) and not value.strip() else value


_NOTION_ID = re.compile(r"[0-9a-f]{32}|[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")


@dataclass(frozen=True)
class NotionTarget:
    environment: Literal["dev", "prod"]
    token: SecretStr
    database_id: str

    def __repr__(self) -> str:
        return f"NotionTarget(environment={self.environment!r})"


class NotionSettings(BaseSettings):
    """Notion integration pairs. NOTION_ENV picks one; the other is never used.

    Only the Notion MCP server process reads these. A missing value in the chosen
    environment is an error; there is no fallback to the other environment.
    """

    model_config = SettingsConfigDict(env_prefix="NOTION_", extra="ignore")

    env: Literal["dev", "prod"] | None = None
    dev_token: SecretStr | None = None
    dev_database_id: str | None = None
    prod_token: SecretStr | None = None
    prod_database_id: str | None = None
    # Unlocks writes when NOTION_ENV=prod (NOTION_PROD_WRITES_ENABLED). Separate
    # approval; DEV is unaffected.
    prod_writes_enabled: bool = False

    @field_validator("prod_writes_enabled", mode="before")
    @classmethod
    def _blank_is_locked(cls, value: Any) -> Any:
        return _blank_to_false(value)

    @field_validator(
        "env",
        "dev_token",
        "dev_database_id",
        "prod_token",
        "prod_database_id",
        mode="before",
    )
    @classmethod
    def _blank_is_unset(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    def target(self) -> NotionTarget:
        if self.env is None:
            raise ConfigurationError("NOTION_ENV must be 'dev' or 'prod'")
        token: SecretStr | None = getattr(self, f"{self.env}_token")
        database_id: str | None = getattr(self, f"{self.env}_database_id")
        prefix = f"NOTION_{self.env.upper()}"
        if token is None or not token.get_secret_value().strip():
            raise ConfigurationError(f"{prefix}_TOKEN is not set")
        if database_id is None:
            raise ConfigurationError(f"{prefix}_DATABASE_ID is not set")
        if not _NOTION_ID.fullmatch(database_id.strip().lower()):
            raise ConfigurationError(f"{prefix}_DATABASE_ID is not a Notion ID")
        return NotionTarget(self.env, token, database_id.strip().lower())


CheckpointBackend = Literal["memory", "postgres"]


class CheckpointSettings(BaseSettings):
    """Where LangGraph keeps run checkpoints.

    The backend is always chosen explicitly with JOB_MATCHING_CHECKPOINTER; an unset
    value is an error, and "postgres" never falls back to memory. "memory" loses
    every checkpoint when the process ends and is meant for tests and quick runs.
    """

    model_config = SettingsConfigDict(extra="ignore", populate_by_name=True)

    checkpointer: CheckpointBackend | None = Field(
        default=None, validation_alias="JOB_MATCHING_CHECKPOINTER"
    )
    database_url: SecretStr | None = Field(
        default=None, validation_alias="DATABASE_URL"
    )
    pool_min_size: int = Field(
        default=1, ge=1, validation_alias="JOB_MATCHING_DB_POOL_MIN_SIZE"
    )
    pool_max_size: int = Field(
        default=5, ge=1, validation_alias="JOB_MATCHING_DB_POOL_MAX_SIZE"
    )
    # Seconds to wait for a connection, at start-up and for each checkout.
    pool_timeout: float = Field(
        default=10.0, gt=0, validation_alias="JOB_MATCHING_DB_POOL_TIMEOUT_SECONDS"
    )

    @field_validator("checkpointer", "database_url", mode="before")
    @classmethod
    def _blank_is_unset(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("pool_min_size", "pool_max_size", "pool_timeout", mode="before")
    @classmethod
    def _blank_keeps_default(cls, value: Any, info: ValidationInfo) -> Any:
        if isinstance(value, str) and not value.strip():
            return cls.model_fields[info.field_name].default
        return value

    @model_validator(mode="after")
    def _pool_bounds(self) -> "CheckpointSettings":
        if self.pool_max_size < self.pool_min_size:
            raise ValueError("JOB_MATCHING_DB_POOL_MAX_SIZE is below the minimum size")
        return self

    def require_backend(self) -> CheckpointBackend:
        if self.checkpointer is None:
            raise ConfigurationError(
                "JOB_MATCHING_CHECKPOINTER must be 'memory' or 'postgres'"
            )
        return self.checkpointer

    def require_database_url(self) -> str:
        if self.database_url is None:
            raise ConfigurationError("DATABASE_URL is not set")
        url = self.database_url.get_secret_value().strip()
        # The value is never echoed: it carries the password.
        if not url.startswith(("postgresql://", "postgres://")):
            raise ConfigurationError("DATABASE_URL must be a postgresql:// URL")
        return url


def _blank_to_none(value: Any) -> Any:
    if isinstance(value, str) and not value.strip():
        return None
    return value


class LLMSettings(BaseSettings):
    """The chat model behind extraction, the evaluators, the reviewer and questions.

    No model or effort default: the deployment names them (.env.example shows the
    agreed values). The API key is read from OPENAI_API_KEY and never echoed.
    """

    model_config = SettingsConfigDict(extra="ignore")

    provider: Literal["openai"] | None = Field(
        default=None, validation_alias="JOB_MATCHING_LLM_PROVIDER"
    )
    model: str | None = Field(default=None, validation_alias="JOB_MATCHING_LLM_MODEL")
    reasoning_effort: (
        Literal["none", "low", "medium", "high", "xhigh", "max"] | None
    ) = Field(default=None, validation_alias="JOB_MATCHING_LLM_REASONING_EFFORT")
    # Per request. Unset: the SDK default. Retries belong to the graph (llm_retry).
    timeout_seconds: float | None = Field(
        default=None, gt=0, validation_alias="JOB_MATCHING_LLM_TIMEOUT_SECONDS"
    )
    api_key: SecretStr | None = Field(default=None, validation_alias="OPENAI_API_KEY")

    @field_validator(
        "provider",
        "model",
        "reasoning_effort",
        "timeout_seconds",
        "api_key",
        mode="before",
    )
    @classmethod
    def _blank_is_unset(cls, value: Any) -> Any:
        return _blank_to_none(value)

    def require(self) -> tuple[str, str, str, str]:
        """(provider, model, reasoning effort, API key); names what is missing."""
        missing = [
            name
            for name, value in [
                ("JOB_MATCHING_LLM_PROVIDER", self.provider),
                ("JOB_MATCHING_LLM_MODEL", self.model),
                ("JOB_MATCHING_LLM_REASONING_EFFORT", self.reasoning_effort),
                ("OPENAI_API_KEY", self.api_key),
            ]
            if value is None
        ]
        if missing:
            raise ConfigurationError(f"{', '.join(missing)} not set")
        return (
            self.provider,
            self.model,
            self.reasoning_effort,
            self.api_key.get_secret_value(),
        )


class PromptNames(BaseSettings):
    """Langfuse prompt names per model call. Names are not agreed yet, so none has
    a default (guides/langfuse-guide.md §3): JOB_MATCHING_PROMPT_* variables.

    ``explorer`` (Deep Agent evidence exploration) is needed only when
    JOB_MATCHING_DEEP_AGENT_ENABLED is true, so ``require()`` leaves it out and
    ``require_explorer()`` asks for it.
    """

    model_config = SettingsConfigDict(env_prefix="JOB_MATCHING_PROMPT_", extra="ignore")

    extraction: str | None = None
    tech_lead: str | None = None
    hr_agent: str | None = None
    screening: str | None = None
    chair: str | None = None
    questions: str | None = None
    explorer: str | None = None

    @field_validator(
        "extraction",
        "tech_lead",
        "hr_agent",
        "screening",
        "chair",
        "questions",
        "explorer",
        mode="before",
    )
    @classmethod
    def _blank_is_unset(cls, value: Any) -> Any:
        return _blank_to_none(value)

    def require(self) -> dict[str, str]:
        """Every prompt of the evaluation graph (not the optional explorer)."""
        values = self.model_dump(exclude={"explorer"})
        missing = [
            f"JOB_MATCHING_PROMPT_{k.upper()}" for k, v in values.items() if not v
        ]
        if missing:
            raise ConfigurationError(f"{', '.join(missing)} not set")
        return values

    def require_explorer(self) -> str:
        if not self.explorer:
            raise ConfigurationError("JOB_MATCHING_PROMPT_EXPLORER not set")
        return self.explorer


class KordocRuntimeSettings(BaseSettings):
    """Where the KorDoc engine is and how to call it: JOB_MATCHING_KORDOC_*.

    Agreed: Markdown output, OCR off. Paths and the per-document timeout have no
    default; a run without them stops instead of guessing.
    """

    model_config = SettingsConfigDict(env_prefix="JOB_MATCHING_KORDOC_", extra="ignore")

    node_path: Path | None = None
    cli_path: Path | None = None
    timeout_seconds: float | None = Field(default=None, gt=0)
    output: Literal["markdown", "plain", "paged"] = "markdown"
    ocr: Literal["off", "auto", "force"] = "off"
    max_workers: int = Field(default=1, ge=1)

    @field_validator("node_path", "cli_path", "timeout_seconds", mode="before")
    @classmethod
    def _blank_is_unset(cls, value: Any) -> Any:
        return _blank_to_none(value)

    def require(self) -> tuple[Path, Path, float]:
        missing = [
            f"JOB_MATCHING_KORDOC_{name.upper()}"
            for name in ("node_path", "cli_path", "timeout_seconds")
            if getattr(self, name) is None
        ]
        if missing:
            raise ConfigurationError(f"{', '.join(missing)} not set")
        return self.node_path, self.cli_path, self.timeout_seconds
