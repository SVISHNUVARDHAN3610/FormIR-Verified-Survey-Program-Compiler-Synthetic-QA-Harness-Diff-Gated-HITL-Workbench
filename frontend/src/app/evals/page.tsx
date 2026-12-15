"use client";

import { useCallback, useEffect, useState } from "react";
import { api, errorMessage, type EvalReport } from "@/lib/api";
import { EvalDashboard } from "@/components/evals/EvalDashboard";

export default function EvalsPage() {
  const [status, setStatus] = useState<"loading" | "ready" | "unavailable" | "error">("loading");
  const [report, setReport] = useState<EvalReport | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [reloadNonce, setReloadNonce] = useState(0);

  const reload = useCallback(() => {
    setStatus("loading");
    setReloadNonce((n) => n + 1);
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    api.latestEval(controller.signal)
      .then((res) => {
        if (controller.signal.aborted) return;
        setReport(res.report ?? null);
        setStatus(res.status);
        setError(null);
      })
      .catch((err) => {
        if (controller.signal.aborted) return;
        setError(errorMessage(err));
        setStatus("error");
      });
    return () => controller.abort();
  }, [reloadNonce]);

  return <EvalDashboard status={status} report={report} error={error} onReload={reload} />;
}
