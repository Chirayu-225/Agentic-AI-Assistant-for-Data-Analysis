"use client";

import { queuePlace } from "@/components/IndexProgress";
import { NO_WORKER, type JobProgress } from "@/lib/jobProgress";

function doing({ stage, aiCalls }: JobProgress): string {
  if (stage === "finishing") return "Saving the result.";
  if (stage === "reading" || aiCalls === 0) return "Reading the data.";
  return `Working: ${aiCalls} AI call${aiCalls === 1 ? "" : "s"} so far.`;
}

/** A long job while it waits and runs. `title`: what it is, such as "Auto-Analyze". */
export default function LongJobProgress({ title, progress, onCancel }: { title: string; progress: JobProgress | null; onCancel: () => void }) {
  const waiting = progress?.waiting;
  return (
    <div role="status" className="border border-border rounded-lg bg-panel p-4 font-mono text-sm flex flex-col gap-2">
      <div className="flex items-center justify-between">
        <p className="text-accent">▸ {title} {!progress ? "is being started" : waiting ? "is waiting for its turn" : "is running"}</p>
        <div className="flex items-center gap-4">
          {progress && <p className="text-muted">{Math.round(progress.elapsed)} s</p>}
          {progress && progress.stage !== "finishing" && (
            <button type="button" onClick={onCancel} className="px-3 py-1 rounded-md border border-border text-muted hover:text-text">
              Cancel
            </button>
          )}
        </div>
      </div>
      {progress && (
        <p className={waiting && !waiting.worker ? "text-warn" : "text-text"}>
          {waiting ? (waiting.worker ? queuePlace(waiting.before) : NO_WORKER) : doing(progress)}
          {(!waiting || waiting.worker) && " You can close this page: the result is here when you open the file again."}
        </p>
      )}
    </div>
  );
}

/** Why there is no result, and the button that helps. */
export function LongJobTrouble({ trouble, onRun }: { trouble: { message: string; next: "check" | "run" }; onRun: () => void }) {
  return (
    <div role="status" className="border border-warn-border bg-warn-bg/20 rounded-lg p-4 flex flex-col items-start gap-3">
      <p className="text-text text-base">{trouble.message}</p>
      <button type="button" onClick={onRun} className="px-4 py-2 rounded-md border border-accent/60 text-accent font-mono text-sm">
        {trouble.next === "check" ? "Check again" : "Run again"}
      </button>
    </div>
  );
}
