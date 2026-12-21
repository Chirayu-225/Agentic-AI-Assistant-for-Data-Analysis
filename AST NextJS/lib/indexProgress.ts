/**
 * lib/indexProgress.ts — follows one indexing job: start it, ask about once a second, report each answer, and return the
 * result. No request stays open while the document is indexed.
 */
import type { IndexJobStatus, IndexStart, RagIndexResponse } from "@/lib/pythonClient";

export const POLL_MS = 1_000;
// The server ends every job at 170 s with its own plain message (rag/index_deadline.py), so this only matters if that never
// arrives. Kept about 10 s above it.
export const INDEX_GIVE_UP_MS = 180_000;
const MISSED_POLLS = 5; // in a row: a short hiccup must not lose a job that is still running

export const STAGES: { key: string; label: string }[] = [
  { key: "reading", label: "Reading" },
  { key: "splitting", label: "Splitting" },
  { key: "embedding", label: "Embedding" },
  { key: "saving", label: "Saving" },
  { key: "checking", label: "Checking for tables and personal data" },
];

export const TOO_SLOW = "Indexing took too long. Try a smaller file or try again.";
export const LOST = "The connection was lost while the document was being indexed. Please upload it again.";

export interface Progress {
  stage: string;
  done?: number;
  total?: number;
  elapsed: number; // seconds, measured by the server
}

interface Steps {
  start: () => Promise<IndexStart>;
  poll: (jobId: string) => Promise<IndexJobStatus>;
  onProgress: (p: Progress) => void;
  stopped: () => boolean; // the user moved on to another file
  sleep?: (ms: number) => Promise<void>;
  now?: () => number;
}

/** The finished job's result, or null when the user moved on. Never rejects for a failed job: that is a result too. */
export async function followIndexing(steps: Steps): Promise<RagIndexResponse | null> {
  const sleep = steps.sleep ?? ((ms: number) => new Promise<void>((r) => setTimeout(r, ms)));
  const now = steps.now ?? Date.now;
  const began = now();
  const started = await steps.start();
  if (steps.stopped()) return null;
  if (!started.success || !started.jobId) return { success: false, error: started.error ?? "Indexing could not be started. Please try again." };

  let missed = 0;
  while (now() - began < INDEX_GIVE_UP_MS) {
    let job: IndexJobStatus | null = null;
    try {
      job = await steps.poll(started.jobId);
    } catch {
      job = null;
    }
    if (steps.stopped()) return null;
    if (job?.status === "done") return job.result ?? { success: false, error: LOST };
    if (job?.status === "lost") return { success: false, error: job.error ?? LOST };
    if (job?.status === "interrupted") return { success: false, error: job.error ?? LOST, documentId: job.documentId, canIndexAgain: true };
    if (job?.status === "running") {
      missed = 0;
      steps.onProgress({ stage: job.stage ?? "reading", done: job.done, total: job.total, elapsed: job.elapsed ?? 0 });
    } else if (++missed >= MISSED_POLLS) {
      return { success: false, error: LOST };
    }
    await sleep(POLL_MS);
    if (steps.stopped()) return null;
  }
  return { success: false, error: TOO_SLOW };
}
