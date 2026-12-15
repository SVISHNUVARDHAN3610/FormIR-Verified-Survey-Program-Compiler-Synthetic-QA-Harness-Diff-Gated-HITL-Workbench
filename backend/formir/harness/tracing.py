"""Local trace artifacts and optional Langfuse observations."""

from __future__ import annotations

import json
import logging
import re
from importlib import import_module
from pathlib import Path
from threading import Lock
from typing import Protocol
from uuid import UUID, uuid4

from formir.config import Settings
from formir.harness.models import Run, TraceEvent
from formir.paths import project_root

LOGGER = logging.getLogger(__name__)
_CREDENTIAL = re.compile(
    r"(?i)(?:\b(?:ANTHROPIC_API_KEY|OPENAI_API_KEY|LLM_API_KEY|LANGFUSE_SECRET_KEY|"
    r"LANGFUSE_PUBLIC_KEY)\b\s*[=:]\s*['\"]?|\bBearer\s+)"
    r"(?P<value>[^\s'\"\x60,;}]+)"
)
_PROVIDER_TOKEN = re.compile(r"\b(?:sk-ant-|sk-proj-|pk-lf-|sk-lf-)[A-Za-z0-9_-]{12,}")


class Tracer(Protocol):
    def emit(self, event: TraceEvent) -> None: ...

    def finish(self, run: Run) -> None: ...


class NullTracer:
    def emit(self, event: TraceEvent) -> None:
        return None

    def finish(self, run: Run) -> None:
        return None


class MemoryTracer(NullTracer):
    def __init__(self):
        self.events: list[TraceEvent] = []
        self.artifacts: dict[str, Run] = {}

    def emit(self, event: TraceEvent) -> None:
        self.events.append(event)

    def finish(self, run: Run) -> None:
        self.artifacts[run.trace_id] = run


def _trace_dir(root: Path | None) -> Path:
    return Path(root) if root is not None else project_root() / "traces"


def _trace_key(trace_id: str) -> str:
    try:
        return str(UUID(trace_id))
    except (ValueError, AttributeError, TypeError):
        raise ValueError("Invalid trace identifier") from None


def _secrets(settings: Settings) -> tuple[str, ...]:
    entries = (
        settings.llm_api_key, settings.openai_api_key, settings.anthropic_api_key,
        settings.langfuse_public_key, settings.langfuse_secret_key,
    )
    return tuple(sorted(
        {entry.get_secret_value() for entry in entries if entry and entry.get_secret_value()},
        key=lambda value: (-len(value), value),
    ))


class _Redactor:
    def __init__(self, settings: Settings):
        self.secrets = _secrets(settings)

    def text(self, value: str) -> str:
        # Preserve code-point offsets for verbatim source spans in local artifacts.
        for secret in self.secrets:
            if len(secret) >= 8:
                value = value.replace(secret, "*" * len(secret))
            elif value == secret:
                value = "*" * len(secret)
        value = _CREDENTIAL.sub(
            lambda match: match[0][:match.start("value") - match.start()] + "*" * len(match["value"]),
            value,
        )
        return _PROVIDER_TOKEN.sub(lambda match: "*" * len(match[0]), value)

    def clean(self, value):
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, dict):
            return {self.text(key): self.clean(item) for key, item in value.items()}
        if isinstance(value, list):
            return [self.clean(item) for item in value]
        return value


class JsonlTracer:
    def __init__(self, root: Path, settings: Settings | None = None):
        self.root = Path(root)
        self._redactor = _Redactor(settings or Settings())
        self._lock = Lock()

    def emit(self, event: TraceEvent) -> None:
        key = _trace_key(event.trace_id)
        data = self._redactor.clean(event.model_dump(mode="json"))
        try:
            with self._lock:
                self.root.mkdir(parents=True, exist_ok=True)
                with (self.root / f"{key}.jsonl").open("a", encoding="utf-8") as output:
                    output.write(json.dumps(data, ensure_ascii=True) + "\n")
        except OSError:
            LOGGER.warning("FormIR could not append a local trace event")

    def finish(self, run: Run) -> None:
        key = _trace_key(run.trace_id)
        target = self.root / f"{key}.artifact.json"
        temporary = self.root / f".{key}.{uuid4().hex}.tmp"
        data = self._redactor.clean(run.model_dump(mode="json"))
        with self._lock:
            try:
                self.root.mkdir(parents=True, exist_ok=True)
                with temporary.open("x", encoding="utf-8") as output:
                    json.dump(data, output, ensure_ascii=True)
                temporary.replace(target)
            except OSError:
                LOGGER.warning("FormIR could not persist the local trace artifact")
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    LOGGER.warning("FormIR could not remove an incomplete trace artifact")


class _LangfuseTracer:
    def __init__(self, local: JsonlTracer, client):
        self._local = local
        self._client = client
        self._active = {}
        self._lock = Lock()

    def _observation(self, event: TraceEvent, name: str):
        return self._client.start_observation(
            name=name, trace_context={"trace_id": UUID(event.trace_id).hex},
        )

    def emit(self, event: TraceEvent) -> None:
        self._local.emit(event)
        with self._lock:
            try:
                self._export(event)
            except Exception:
                LOGGER.warning("FormIR kept the local trace after a Langfuse observation failed")

    def _export(self, event: TraceEvent) -> None:
        # Only workflow metadata is exported. Source, prompts, and outputs stay local.
        span = None
        if event.stage is not None and event.event in {"stage_started", "stage_finished"}:
            key = event.trace_id, event.stage
            if event.event == "stage_started":
                if key not in self._active:
                    self._active[key] = self._observation(event, str(event.stage))
                return
            span = self._active.pop(key, None)
        if span is None:
            span = self._observation(event, event.event)
        try:
            span.update(metadata=self._local._redactor.clean(event.model_dump(mode="json")))
        finally:
            span.end()

    def finish(self, run: Run) -> None:
        self._local.finish(run)
        with self._lock:
            for key in tuple(key for key in self._active if key[0] == run.trace_id):
                try:
                    self._active.pop(key).end()
                except Exception:
                    LOGGER.warning("FormIR could not close a Langfuse observation")


def tracer_for_settings(settings: Settings, *, root: Path | None = None) -> Tracer:
    local = JsonlTracer(_trace_dir(root), settings)
    if not (settings.langfuse_public_key and settings.langfuse_secret_key and settings.langfuse_host):
        return local
    try:
        sdk = import_module("langfuse")
        client = sdk.Langfuse(
            public_key=settings.langfuse_public_key.get_secret_value(),
            secret_key=settings.langfuse_secret_key.get_secret_value(),
            base_url=settings.langfuse_host,
        )
        return _LangfuseTracer(local, client)
    except Exception:
        LOGGER.warning("FormIR could not initialize Langfuse and will use local traces")
        return local


def load_trace_artifact(trace_id: str, *, root: Path | None = None) -> Run:
    filename = _trace_dir(root) / f"{_trace_key(trace_id)}.artifact.json"
    return Run.model_validate_json(filename.read_text(encoding="utf-8"))
