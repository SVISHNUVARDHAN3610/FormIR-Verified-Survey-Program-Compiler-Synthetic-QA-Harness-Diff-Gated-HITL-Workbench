"""Structured generation through replaceable providers."""

from __future__ import annotations

import json
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from typing import Literal, Protocol, TypeVar

from pydantic import BaseModel, ValidationError

from formir.config import Settings

Task = Literal["decompose", "compile", "repair", "synthesize", "judge"]
T = TypeVar("T", bound=BaseModel)
Payload = dict[str, object]
Fixture = BaseModel | Mapping[str, object] | Callable[[Payload], BaseModel | Mapping[str, object]]


class ProviderError(RuntimeError):
    """A sanitized provider failure suitable for the run report."""


class GenerationProvider(Protocol):
    name: str
    model: str
    mode: Literal["offline", "live"]
    usage: dict[str, int]

    def generate(self, task: Task, *, system: str, payload: Payload, response_model: type[T]) -> T: ...


def _validate(response: object, response_model: type[T]) -> T:
    if isinstance(response, BaseModel):
        response = response.model_dump(mode="json")
    elif isinstance(response, Mapping):
        response = dict(response)
    try:
        return response_model.model_validate_json(json.dumps(response))
    except (TypeError, ValueError, ValidationError):
        raise ProviderError("Provider returned an invalid structured response") from None


class FixtureProvider:
    name = "fixture"
    model = "offline-fixtures-v1"
    mode: Literal["offline"] = "offline"

    def __init__(self, responses: Mapping[str, Sequence[Fixture]]):
        self._responses = {task: deque(fixtures) for task, fixtures in responses.items()}
        self.calls: list[str] = []
        self.usage: dict[str, int] = {}

    def generate(self, task: Task, *, system: str, payload: Payload, response_model: type[T]) -> T:
        self.calls.append(task)
        queue = self._responses.get(task)
        if not queue:
            raise ProviderError(f"Offline fixture has no response for {task}")
        response = queue.popleft()
        return _validate(response(payload) if callable(response) else response, response_model)


def _validate_json_text(text: str, response_model: type[T]) -> T:
    cleaned = text.strip()
    try:
        data = json.loads(cleaned)
    except ValueError:
        if cleaned.startswith("```") and cleaned.endswith("```"):
            lines = cleaned.splitlines()
            if len(lines) >= 2:
                cleaned = "\n".join(lines[1:-1]).strip()
                try:
                    data = json.loads(cleaned)
                except ValueError:
                    raise ProviderError("Provider returned an invalid structured response") from None
            else:
                raise ProviderError("Provider returned an invalid structured response") from None
        else:
            raise ProviderError("Provider returned an invalid structured response") from None
    return _validate(data, response_model)


def _usage(response: object, totals: dict[str, int]) -> None:
    usage = getattr(response, "usage", None)
    if usage is None:
        return
    mappings = (
        ("input_tokens", ("input_tokens", "prompt_tokens")),
        ("output_tokens", ("output_tokens", "completion_tokens")),
        ("total_tokens", ("total_tokens",)),
    )
    for target, candidates in mappings:
        for field in candidates:
            value = getattr(usage, field, None)
            if type(value) is int:
                totals[target] = totals.get(target, 0) + value
                break


class OpenAIProvider:
    name = "openai"
    mode: Literal["live"] = "live"

    def __init__(self, client, model: str):
        self.client = client
        self.model = model
        self.usage: dict[str, int] = {}

    def generate(self, task: Task, *, system: str, payload: Payload, response_model: type[T]) -> T:
        try:
            response = self.client.responses.parse(
                model=self.model,
                input=[{"role": "system", "content": system}, {"role": "user", "content": json.dumps(payload)}],
                text_format=response_model,
                max_output_tokens=8192,
                store=False,
            )
            _usage(response, self.usage)
            if getattr(response, "status", "completed") != "completed":
                raise ProviderError("OpenAI did not complete structured generation")
            return _validate(response.output_parsed, response_model)
        except ProviderError:
            raise
        except Exception:
            raise ProviderError("OpenAI structured generation failed") from None


class OpenAICompatibleProvider:
    name = "openai_compatible"
    mode: Literal["live"] = "live"

    def __init__(self, client, model: str):
        self.client = client
        self.model = model
        self.usage: dict[str, int] = {}

    def generate(self, task: Task, *, system: str, payload: Payload, response_model: type[T]) -> T:
        user_content = json.dumps(payload)
        try:
            response = self.client.chat.completions.parse(
                model=self.model,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user_content},
                ],
                response_format=response_model,
                max_tokens=8192,
            )
        except ProviderError:
            raise
        except Exception:
            response = None

        if response is not None:
            _usage(response, self.usage)
            choices = getattr(response, "choices", ()) or ()
            if not choices:
                raise ProviderError("OpenAI-compatible provider returned no choices")
            message = choices[0].message
            if getattr(message, "refusal", None):
                raise ProviderError("OpenAI-compatible provider refused structured generation")
            parsed = getattr(message, "parsed", None)
            if parsed is not None:
                return _validate(parsed, response_model)
            content = getattr(message, "content", None)
            if isinstance(content, str) and content.strip():
                return _validate_json_text(content, response_model)
            raise ProviderError("Provider returned an invalid structured response")

        schema = json.dumps(response_model.model_json_schema(), indent=2)
        fallback_system = (
            f"{system}\n\n"
            "Respond with a single valid JSON object matching this JSON Schema:\n"
            f"{schema}"
        )
        try:
            response = self.client.chat.completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": fallback_system},
                    {"role": "user", "content": user_content},
                ],
                response_format={"type": "json_object"},
                max_tokens=8192,
            )
            _usage(response, self.usage)
            choices = getattr(response, "choices", ()) or ()
            if not choices:
                raise ProviderError("OpenAI-compatible provider returned no choices")
            message = choices[0].message
            content = getattr(message, "content", None)
            if not isinstance(content, str) or not content.strip():
                raise ProviderError("Provider returned an invalid structured response")
            return _validate_json_text(content, response_model)
        except ProviderError:
            raise
        except Exception:
            raise ProviderError("OpenAI-compatible structured generation failed") from None


class AnthropicProvider:
    name = "anthropic"
    mode: Literal["live"] = "live"

    def __init__(self, client, model: str):
        self.client = client
        self.model = model
        self.usage: dict[str, int] = {}

    def generate(self, task: Task, *, system: str, payload: Payload, response_model: type[T]) -> T:
        try:
            response = self.client.messages.parse(
                model=self.model,
                max_tokens=8192,
                system=system,
                messages=[{"role": "user", "content": json.dumps(payload)}],
                output_format=response_model,
            )
            _usage(response, self.usage)
            return _validate(response.parsed_output, response_model)
        except ProviderError:
            raise
        except Exception:
            raise ProviderError("Anthropic structured generation failed") from None


def provider_available(settings: Settings) -> bool:
    if not settings.llm_model:
        return False
    if settings.llm_provider == "openai_compatible":
        if not settings.llm_base_url:
            return False
        key = settings.llm_api_key or settings.openai_api_key
        return bool(key and key.get_secret_value())
    key = {
        "openai": settings.openai_api_key,
        "anthropic": settings.anthropic_api_key,
    }.get(settings.llm_provider)
    return bool(key and key.get_secret_value())


def provider_for_settings(settings: Settings) -> GenerationProvider:
    if not provider_available(settings):
        raise ProviderError("Configure LLM_PROVIDER, LLM_MODEL, and its API key for free-text compilation")
    try:
        if settings.llm_provider == "openai_compatible":
            from openai import OpenAI

            secret = settings.llm_api_key or settings.openai_api_key
            key = secret.get_secret_value()
            return OpenAICompatibleProvider(
                OpenAI(api_key=key, base_url=settings.llm_base_url, timeout=45, max_retries=1),
                settings.llm_model,
            )

        if settings.llm_provider == "openai":
            from openai import OpenAI

            key = settings.openai_api_key.get_secret_value()
            kwargs = {"api_key": key, "timeout": 45, "max_retries": 1}
            if settings.llm_base_url:
                kwargs["base_url"] = settings.llm_base_url
            return OpenAIProvider(OpenAI(**kwargs), settings.llm_model)

        from anthropic import Anthropic

        key = settings.anthropic_api_key.get_secret_value()
        kwargs = {"api_key": key, "timeout": 45, "max_retries": 1}
        if settings.llm_base_url:
            kwargs["base_url"] = settings.llm_base_url
        return AnthropicProvider(Anthropic(**kwargs), settings.llm_model)
    except ImportError:
        raise ProviderError("Install the FormIR live provider dependencies") from None
    except Exception:
        raise ProviderError("Could not initialize the configured provider") from None
