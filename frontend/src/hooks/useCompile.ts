"use client";

import { useState } from "react";
import { api, errorMessage, type CompileInput, type CompileResult } from "@/lib/api";

export function useCompile() {
  const [submission, setSubmission] = useState<CompileResult | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function compile(input: CompileInput) {
    setSubmitting(true);
    setError(null);
    try {
      const result = await api.compile(input);
      setSubmission(result);
      return result;
    } catch (error) {
      setError(errorMessage(error));
      return null;
    } finally {
      setSubmitting(false);
    }
  }

  return { submission, submitting, error, compile };
}
