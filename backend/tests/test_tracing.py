from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import SecretStr

from formir.config import ConfigurationError, Settings, load_settings
from formir.harness.models import Run, TraceEvent
from formir.harness.tracing import JsonlTracer, load_trace_artifact, tracer_for_settings


def _run(source: str) -> Run:
    return Run(
        id=str(uuid4()), trace_id=str(uuid4()), status="verified", input_kind="demo",
        mode="offline", source=source, stages=(), gates=(),
    )


def _event(run: Run, status="passed", name=None) -> TraceEvent:
    return TraceEvent(
        trace_id=run.trace_id, run_id=run.id, timestamp="2026-01-01T00:00:00Z",
        event=name or ("stage_started" if status == "running" else "stage_finished"),
        status=status, stage="compile",
    )


def test_load_settings_respects_dotenv_and_process_precedence(tmp_path: Path, monkeypatch):
    env = tmp_path / "local.env"
    env.write_text("LLM_PROVIDER=openai\nOPENAI_API_KEY=sample-test-credential\n", encoding="utf-8")
    monkeypatch.setenv("LLM_PROVIDER", "anthropic")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    settings = load_settings(env)
    assert settings.llm_provider == "anthropic"
    assert settings.openai_api_key.get_secret_value() == "sample-test-credential"
    assert "sample-test-credential" not in repr(settings)
    monkeypatch.setenv("LLM_PROVIDER", "invalid-and-sensitive")
    with pytest.raises(ConfigurationError, match="Invalid FormIR") as error:
        load_settings(env)
    assert "invalid-and-sensitive" not in str(error.value)


def test_load_settings_supports_openai_compatible_and_rejects_bad_base_url(tmp_path: Path, monkeypatch):
    for var in ("LLM_PROVIDER", "LLM_MODEL", "LLM_BASE_URL", "LLM_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    env = tmp_path / "local.env"
    env.write_text(
        "LLM_PROVIDER=openai_compatible\n"
        "LLM_MODEL=llama3.1\n"
        "LLM_BASE_URL=http://127.0.0.1:11434/v1\n"
        "LLM_API_KEY=compat-secret-token\n",
        encoding="utf-8",
    )
    settings = load_settings(env)
    assert settings.llm_provider == "openai_compatible"
    assert settings.llm_model == "llama3.1"
    assert settings.llm_base_url == "http://127.0.0.1:11434/v1"
    assert settings.llm_api_key is not None
    assert settings.llm_api_key.get_secret_value() == "compat-secret-token"
    assert "compat-secret-token" not in repr(settings)

    monkeypatch.setenv("LLM_BASE_URL", "ftp://sensitive-internal.invalid/v1")
    with pytest.raises(ConfigurationError, match="Invalid FormIR") as error:
        load_settings(env)
    assert "sensitive-internal" not in str(error.value)


def test_offline_jsonl_and_artifact_redact_configured_and_labeled_credentials(tmp_path):
    settings = Settings(openai_api_key=SecretStr("configured-test-key"))
    run = _run("Q1 Source configured-test-key and Bearer token-from-source")
    tracer = tracer_for_settings(settings, root=tmp_path)
    assert isinstance(tracer, JsonlTracer)
    tracer.emit(_event(run))
    tracer.finish(run)
    restored = load_trace_artifact(run.trace_id, root=tmp_path)
    assert len(restored.source) == len(run.source)
    assert "configured-test-key" not in restored.source
    assert "token-from-source" not in restored.source
    assert (tmp_path / f"{run.trace_id}.jsonl").read_text(encoding="utf-8").count("\n") == 1
    with pytest.raises(ValueError, match="Invalid trace identifier"):
        load_trace_artifact("../outside", root=tmp_path)


def test_langfuse_pairs_stage_events_without_sending_source_and_mirrors_jsonl(tmp_path, monkeypatch):
    calls = []

    class FakeSpan:
        def update(self, **kwargs):
            calls.append(("update", kwargs))

        def end(self):
            calls.append(("end", {}))

    class FakeClient:
        def __init__(self, **kwargs):
            pass

        def start_observation(self, **kwargs):
            calls.append(("start", kwargs))
            return FakeSpan()

    monkeypatch.setattr("formir.harness.tracing.import_module",
                        lambda _: SimpleNamespace(Langfuse=FakeClient))
    settings = Settings(
        langfuse_public_key=SecretStr("test-public-key"),
        langfuse_secret_key=SecretStr("test-secret-key"),
        langfuse_host="https://example.invalid",
    )
    run = _run("Q1 Private questionnaire")
    tracer = tracer_for_settings(settings, root=tmp_path)
    tracer.emit(_event(run, "running"))
    tracer.emit(_event(run, "applied", "repair_attempt"))
    tracer.emit(_event(run))
    tracer.finish(run)
    assert [call[0] for call in calls] == ["start", "start", "update", "end", "update", "end"]
    assert calls[1][1]["name"] == "repair_attempt"
    assert "Private questionnaire" not in repr(calls)
    assert (tmp_path / f"{run.trace_id}.jsonl").is_file()
    assert load_trace_artifact(run.trace_id, root=tmp_path) == run


def test_langfuse_export_failure_preserves_local_trace(tmp_path, monkeypatch, caplog):
    class BrokenClient:
        def __init__(self, **kwargs):
            pass

        def start_observation(self, **kwargs):
            raise RuntimeError("sensitive error payload")

    monkeypatch.setattr("formir.harness.tracing.import_module",
                        lambda _: SimpleNamespace(Langfuse=BrokenClient))
    settings = Settings(
        langfuse_public_key=SecretStr("test-public-key"),
        langfuse_secret_key=SecretStr("test-secret-key"),
        langfuse_host="https://example.invalid",
    )
    run = _run("Q1 Local trace")
    tracer = tracer_for_settings(settings, root=tmp_path)
    tracer.emit(_event(run))
    tracer.finish(run)
    assert "sensitive error payload" not in caplog.text
    assert load_trace_artifact(run.trace_id, root=tmp_path) == run
