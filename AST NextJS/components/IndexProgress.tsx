"use client";

import { NO_WORKER, STAGES, type Progress, type Waiting } from "@/lib/indexProgress";

/** "2 jobs before yours", in words. */
export function queuePlace(before: number): string {
  if (before === 0) return "Yours is next.";
  return before === 1 ? "1 job before yours." : `${before.toLocaleString()} jobs before yours.`;
}

function place(waiting: Waiting): string {
  return waiting.worker ? queuePlace(waiting.before) : NO_WORKER;
}

/** The stages of indexing, the one running now, and the time so far; before that, the place in the queue. */
export default function IndexProgress({ progress, elapsed, onCancel }: { progress: Progress | null; elapsed: number; onCancel?: () => void }) {
  const waiting = progress?.waiting;
  const at = Math.max(0, STAGES.findIndex((s) => s.key === progress?.stage));
  const counted = progress?.total ? Math.min(1, (progress.done ?? 0) / progress.total) : null;
  return (
    <div role="status" className="border border-border rounded-lg bg-panel p-4 font-mono text-sm flex flex-col gap-2">
      <div className="flex items-center justify-between">
        <p className="text-accent">{waiting ? "▸ Waiting to be indexed" : "▸ Indexing the document"}</p>
        <div className="flex items-center gap-4">
          <p className="text-muted">{elapsed} s</p>
          {onCancel && (
            <button type="button" onClick={onCancel} className="px-3 py-1 rounded-md border border-border text-muted hover:text-text">
              Cancel
            </button>
          )}
        </div>
      </div>
      {waiting && (
        <p className={waiting.worker ? "text-text" : "text-warn"}>
          {place(waiting)}
          {waiting.worker && " You can leave this page: it is indexed all the same."}
        </p>
      )}
      {!waiting && <ol className="flex flex-wrap gap-x-4 gap-y-1">
        {STAGES.map((s, i) => (
          <li key={s.key} aria-current={i === at ? "step" : undefined}
            className={i < at ? "text-muted" : i === at ? "text-text font-semibold" : "text-muted opacity-60"}>
            {i < at ? "✓" : i === at ? "●" : "○"} {s.label}
            {i === at && progress?.total ? ` ${(progress.done ?? 0).toLocaleString()} of ${progress.total.toLocaleString()} passages` : ""}
          </li>
        ))}
      </ol>}
      {counted !== null && (
        <div className="h-1 rounded bg-border overflow-hidden">
          <div className="h-1 bg-accent" style={{ width: `${Math.round(counted * 100)}%` }} />
        </div>
      )}
    </div>
  );
}
