"use client";

import { useCallback, useEffect, useState } from "react";
import { useWorkspace, WorkspaceLink } from "@/components/OpenWorkspace";
import { ask } from "@/lib/ask";
import { plainError } from "@/lib/plainError";
import type { PrivacyStep, SentItem, SentPreview } from "@/lib/privacy";

const button = "px-3 py-1.5 rounded-md border border-border bg-canvas text-accent font-mono text-sm hover:bg-border transition-colors disabled:opacity-50";

/** What goes to the AI, for a given answer of the backend. */
export function SentLine({ sent, busy, onAllow, onMark }: {
  sent: SentPreview;
  busy: boolean;
  onAllow: () => void;
  onMark: (column: string, isPrivate: boolean) => void;
}) {
  return (
    <div className="border border-border rounded-lg bg-panel px-5 py-4 flex flex-col gap-3">
      <p className="text-text text-base">{sent.sentence}</p>
      {!sent.allowed && sent.why && !sent.why.startsWith("The privacy level") && (
        <div className="flex flex-wrap items-center gap-3">
          <p className="min-w-0 flex-1 basis-64 text-action text-base">{sent.why}</p>
          {sent.canAllow && (
            <button type="button" disabled={busy} onClick={onAllow} className={button}>
              Allow the AI for this file
            </button>
          )}
        </div>
      )}
      {(sent.text || sent.columns.length > 0) && (
        <details>
          <summary className="font-mono text-sm text-muted cursor-pointer">Show exactly what is sent, or mark private columns</summary>
          {sent.text && <pre className="mt-3 max-h-64 overflow-auto rounded-md border border-border bg-canvas p-3 font-mono text-[13px] text-text whitespace-pre-wrap break-words">{sent.text}</pre>}
          {sent.more && <p className="text-muted text-sm mt-3">{sent.more}</p>}
          {sent.columns.length > 0 && (
            <ul className="mt-3 max-h-72 overflow-auto divide-y divide-border">
              {sent.columns.map((c) => (
                <li key={c.name} className="flex flex-wrap items-center gap-3 py-2">
                  <span className="min-w-0 flex-1 basis-40 font-mono text-sm text-text truncate" title={c.name}>
                    {c.name}
                  </span>
                  <span className="font-mono text-[13px] text-muted">
                    {c.private ? (c.marked ? "private: marked by a person" : "private: recognised by its name") : c.cleared ? "not private, says an owner" : "not private"}
                  </span>
                  {!c.private && sent.mayMark && (
                    <button type="button" disabled={busy} onClick={() => onMark(c.name, true)} aria-label={`Mark ${c.name} as private`} className={button}>
                      Mark as private
                    </button>
                  )}
                  {c.private && sent.mayClear && (
                    <button type="button" disabled={busy} onClick={() => onMark(c.name, false)} aria-label={`${c.name} is not private`} className={button}>
                      Not private
                    </button>
                  )}
                </li>
              ))}
            </ul>
          )}
        </details>
      )}
      <WorkspaceLink href="/privacy" className="self-start font-mono text-sm text-muted hover:text-accent">
        Privacy settings →
      </WorkspaceLink>
    </div>
  );
}

/** The line before the first AI step. `version` changes when the table was cleaned, because then something else is sent. */
export default function SentToAi({ item, version = "" }: { item: SentItem; version?: string }) {
  const { mayChange } = useWorkspace(); // a viewer asks the AI nothing
  const [sent, setSent] = useState<SentPreview | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const which = JSON.stringify(item);

  const step = useCallback(async <T extends { success: boolean; error?: string }>(what: PrivacyStep, more: object = {}): Promise<T> => {
    const res = await ask(`/api/privacy/${what}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ...JSON.parse(which), ...more }) });
    const data = (await res.json()) as T;
    if (!res.ok || !data.success) throw new Error(data.error ?? "What goes to the AI could not be shown.");
    return data;
  }, [which]);

  useEffect(() => {
    if (!mayChange) return;
    let gone = false;
    setProblem(null);
    step<SentPreview>("preview").then((s) => !gone && setSent(s), (err) => !gone && setProblem(plainError(err)));
    return () => {
      gone = true;
    };
  }, [step, version, mayChange]);

  async function change(what: PrivacyStep, more: object = {}) {
    setBusy(true);
    setProblem(null);
    try {
      await step(what, more);
      setSent(await step<SentPreview>("preview"));
    } catch (err) {
      setProblem(plainError(err));
    }
    setBusy(false);
  }

  return (
    <div className="mb-6 flex flex-col gap-2">
      {sent && <SentLine sent={sent} busy={busy} onAllow={() => change("allow")} onMark={(column, isPrivate) => change("column", { column, private: isPrivate })} />}
      {problem && (
        <p role="alert" className="text-danger-soft text-base">
          {problem}
        </p>
      )}
    </div>
  );
}
