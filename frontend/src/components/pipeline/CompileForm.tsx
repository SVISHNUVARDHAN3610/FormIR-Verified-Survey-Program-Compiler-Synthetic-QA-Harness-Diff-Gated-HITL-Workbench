"use client";

import { useState, type FormEvent } from "react";
import { type CompileInput, type Demo, type Health } from "@/lib/api";

export function CompileForm({
  demos, health, loadError, onReload, onCompile, compiling,
}: {
  demos: Demo[];
  health: Health | null;
  loadError: string | null;
  onReload: () => void;
  onCompile: (input: CompileInput) => void;
  compiling: boolean;
}) {
  const [selection, setSelection] = useState("raw_spec");
  const [source, setSource] = useState("");
  const [seed, setSeed] = useState("42");
  const [count, setCount] = useState("1000");
  const [error, setError] = useState<string | null>(null);
  const demo = demos.find((item) => item.id === selection);
  const inputMode = selection === "formir" ? "formir" : "raw_spec";
  const rawOffline = !demo && inputMode === "raw_spec" && health?.provider_available === false;

  function choose(value: string) {
    setError(null);
    setSelection(value);
    const selected = demos.find((item) => item.id === value);
    if (selected) setSource(selected.raw_spec);
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const n = Number(count);
    const parsedSeed = Number(seed);
    if (!count || !seed || !Number.isSafeInteger(parsedSeed) || !Number.isInteger(n) || n < 1 || n > 10000) {
      setError("Enter an integer seed and 1 to 10,000 respondent attempts.");
      return;
    }
    if (!demo && !source.trim()) {
      setError("Enter a questionnaire or FormIR program.");
      return;
    }
    setError(null);
    onCompile(demo
      ? { input_kind: "demo", demo_id: demo.id, seed: parsedSeed, n }
      : { input_kind: inputMode, raw_spec: source, seed: parsedSeed, n });
  }

  return (
    <form className="panel compile-form" onSubmit={submit} aria-labelledby="input-title">
      <header className="panel-heading">
        <h2 id="input-title">Survey input</h2>
        <span className="connection-status">
          <span className={`status-dot ${health?.status === "ok" ? "status-dot-ready" : ""}`} />
          {health?.status === "ok" ? health.provider_available ? "API online" : "Offline mode" : "API status unavailable"}
        </span>
      </header>
      <div className="compile-controls">
        <label className="field input-mode">
          <span>Input</span>
          <select value={selection} onChange={(event) => choose(event.target.value)} disabled={compiling}>
            <optgroup label="Custom">
              <option value="raw_spec">Raw questionnaire</option>
              <option value="formir">FormIR source</option>
            </optgroup>
            {demos.length > 0 && (
              <optgroup label="Offline demos">
                {demos.map((example) => <option key={example.id} value={example.id}>{example.title}</option>)}
              </optgroup>
            )}
          </select>
        </label>
        <label className="field field-number"><span>Seed</span>
          <input type="number" required step="1" value={seed} onChange={(event) => setSeed(event.target.value)} disabled={compiling} />
        </label>
        <label className="field field-number"><span>Attempts</span>
          <input type="number" required min="1" max="10000" value={count} onChange={(event) => setCount(event.target.value)} disabled={compiling} />
        </label>
        <button type="submit" className="button primary compile-button" disabled={compiling}>
          {compiling ? "Compiling…" : "Compile"} <span aria-hidden="true">↗</span>
        </button>
      </div>
      <label className="field source-field">
        <span>{inputMode === "formir" ? "FormIR program" : "Raw spec"}</span>
        <textarea
          className="source-input mono"
          value={source}
          placeholder={inputMode === "formir" ? 'survey "Untitled" { … }' : "Paste a questionnaire or select an offline demo."}
          maxLength={120000}
          spellCheck={false}
          disabled={compiling}
          onChange={(event) => {
            if (demo) setSelection("raw_spec");
            setSource(event.target.value);
          }}
          rows={5}
        />
      </label>
      {demo && <p className="form-hint">{demo.description}</p>}
      {rawOffline && <p className="form-hint">Raw questionnaires require a configured provider. Demos and direct FormIR are available offline.</p>}
      {error && <p className="error-banner" role="alert">{error}</p>}
      {loadError && <p className="error-banner" role="alert">{loadError} <button type="button" className="text-button" onClick={onReload}>Retry connection</button></p>}
    </form>
  );
}
