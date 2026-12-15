"""Read only the configuration FormIR consumes."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from dotenv import dotenv_values
from pydantic import BaseModel, ConfigDict, SecretStr, ValidationError, field_validator

from formir.paths import project_root


class ConfigurationError(RuntimeError):
    """Configuration could not be loaded without disclosing its contents."""


class Settings(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", hide_input_in_errors=True)

    llm_provider: Literal["anthropic", "openai", "openai_compatible"] | None = None
    llm_model: str | None = None
    llm_base_url: str | None = None
    llm_api_key: SecretStr | None = None
    anthropic_api_key: SecretStr | None = None
    openai_api_key: SecretStr | None = None
    langfuse_public_key: SecretStr | None = None
    langfuse_secret_key: SecretStr | None = None
    langfuse_host: str | None = None

    @field_validator("llm_base_url")
    @classmethod
    def _validate_base_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            return None
        if not stripped.startswith(("http://", "https://")):
            raise ValueError("LLM_BASE_URL must start with http:// or https://")
        parsed = urlsplit(stripped)
        if not parsed.netloc:
            raise ValueError("LLM_BASE_URL must include a valid host")
        return stripped


def load_settings(env_file: Path | None = None) -> Settings:
    try:
        file_values = dotenv_values(
            env_file if env_file is not None else project_root() / "local.env",
            interpolate=False,
        )
        merged = {}
        for field_name in Settings.model_fields:
            name = field_name.upper()
            raw = os.environ.get(name, file_values.get(name))
            merged[field_name] = raw.strip() if raw and raw.strip() else None
        return Settings.model_validate(merged)
    except (OSError, UnicodeError, ValidationError):
        raise ConfigurationError("Invalid FormIR environment configuration") from None
