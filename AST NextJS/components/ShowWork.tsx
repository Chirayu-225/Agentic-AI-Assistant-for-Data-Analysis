"use client";

import { useState } from "react";

// The heading over the code says how the answer was really computed. A query plan runs as DuckDB SQL in the app's own
// process, not in the sandbox, so it must not say "sandbox". With no method, or one not listed here, claim nothing.
export function computedHeading(method?: string | null): string {
  switch (method) {
    case "query_plan":
      return "COMPUTED FROM A VALIDATED QUERY PLAN (DUCKDB SQL)";
    case "generated_python":
      return "CODE RUN IN SANDBOX";
    case "generated_sql":
      return "SQL RUN IN SANDBOX";
    case "shortcut":
      return "FIXED BUILT-IN CODE, NO AI MODEL (RUN IN SANDBOX)";
    default:
      return "HOW THIS WAS COMPUTED";
  }
}

/**
 * "How this was computed" — the product's core promise is that answers
 * come from real computation, so the computation has to be inspectable.
 * Collapsed by default so it doesn't crowd the answer, one click away
 * for anyone who wants to check it.
 */
export default function ShowWork({
  code,
  method,
  evidence,
  question,
  errorDetail,
  label = "How this was computed",
}: {
  code?: string | null;
  language?: "python" | "sql"; // still passed by some callers; the heading comes from `method` only
  method?: string | null;
  evidence?: string | null;
  question?: string | null;
  errorDetail?: string | null; // the technical error, for the failed-code panel only
  label?: string;
}) {
  const [open, setOpen] = useState(false);
  const [copied, setCopied] = useState(false);
  if (!code && !evidence) return null;

  async function copy() {
    if (!code) return;
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      /* clipboard unavailable — ignore */
    }
  }

  return (
    <div className="mt-3">
      <button
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        className="font-mono text-[13px] text-muted hover:text-accent tracking-wide"
      >
        {open ? "▾" : "▸"} {label}
      </button>
      {open && (
        <div className="mt-2 border border-border rounded-md bg-canvas p-3 flex flex-col gap-3">
          {question && (
            <p className="font-mono text-[13px] text-muted">
              QUESTION ASKED OF THE DATA: <span className="text-text">{question}</span>
            </p>
          )}
          {code && (
            <div>
              <div className="flex items-center justify-between mb-1">
                <p className="font-mono text-xs text-muted tracking-widest">
                  {computedHeading(method)}
                </p>
                <button onClick={copy} className="font-mono text-xs text-muted hover:text-accent">
                  {copied ? "copied" : "copy"}
                </button>
              </div>
              <pre className="text-sm font-mono text-text overflow-x-auto whitespace-pre">{code}</pre>
            </div>
          )}
          {errorDetail && (
            <div>
              <p className="font-mono text-xs text-muted tracking-widest mb-1">ERROR REPORTED</p>
              <pre className="text-sm font-mono text-text overflow-x-auto whitespace-pre-wrap">{errorDetail}</pre>
            </div>
          )}
          {evidence && (
            <div>
              <p className="font-mono text-xs text-muted tracking-widest mb-1">COMPUTED RESULT</p>
              <pre className="text-sm font-mono text-text overflow-x-auto whitespace-pre">{evidence}</pre>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
