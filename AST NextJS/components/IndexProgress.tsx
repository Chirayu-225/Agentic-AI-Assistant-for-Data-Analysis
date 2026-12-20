"use client";

import { STAGES, type Progress } from "@/lib/indexProgress";

/** The stages of indexing, the one running now, and the time so far. */
export default function IndexProgress({ progress, elapsed }: { progress: Progress | null; elapsed: number }) {
  const at = Math.max(0, STAGES.findIndex((s) => s.key === progress?.stage));
  const counted = progress?.total ? Math.min(1, (progress.done ?? 0) / progress.total) : null;
  return (
    <div role="status" className="border border-border rounded-lg bg-panel p-4 font-mono text-sm flex flex-col gap-2">
      <div className="flex items-center justify-between">
        <p className="text-accent">▸ Indexing the document</p>
        <p className="text-muted">{elapsed} s</p>
      </div>
      <ol className="flex flex-wrap gap-x-4 gap-y-1">
        {STAGES.map((s, i) => (
          <li key={s.key} aria-current={i === at ? "step" : undefined}
            className={i < at ? "text-muted" : i === at ? "text-text font-semibold" : "text-muted opacity-60"}>
            {i < at ? "✓" : i === at ? "●" : "○"} {s.label}
            {i === at && progress?.total ? ` ${(progress.done ?? 0).toLocaleString()} of ${progress.total.toLocaleString()} passages` : ""}
          </li>
        ))}
      </ol>
      {counted !== null && (
        <div className="h-1 rounded bg-border overflow-hidden">
          <div className="h-1 bg-accent" style={{ width: `${Math.round(counted * 100)}%` }} />
        </div>
      )}
    </div>
  );
}
