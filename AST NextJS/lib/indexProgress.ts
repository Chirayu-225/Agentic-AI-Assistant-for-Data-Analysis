/**
 * lib/indexProgress.ts — follows one indexing job: start it, ask about once a second, report each answer, and return the
 * result. No request stays open while the document is indexed.
 */
import type { IndexJobStatus, IndexStart, RagIndexResponse } from "@/lib/pythonClient";

export const POLL_MS = 1_000;
// The server ends every attempt at 170 s with its own plain message (rag/index_deadline.py), so this only matters if that never
// arrives. Kept about 10 s above it. Counted from when the job begins to run; waiting in the queue has limits of its own.
export const INDEX_GIVE_UP_MS = 180_000;
export const NO_WORKER_MS = 30_000; // how long the page asks while no worker runs. The document stays in the queue.
export const STUCK_MS = 600_000; // waiting, and its place in the queue did not change: longer than one job can take, also with a restart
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

export const NO_WORKER = "The document is in the queue, but the program that indexes documents is not running, so nothing happens with it yet.";
export const STILL_WAITING = "The document is still in the queue, and nothing has moved for a while.";
const LATER = " It stays in the queue and is indexed by itself later. You can check again here, or find it under My datasets.";

export interface Waiting {
  before: number; // jobs that come first
  worker: boolean; // false: nothing is working on the queue
}

export interface Progress {
  waiting?: Waiting; // in the queue: no stage yet
  stage: string;
  done?: number;
  total?: number;
  elapsed: number; // seconds, measured by the server
}

interface Steps {
  start: () => Promise<IndexStart>;
  poll: (jobId: string) => Promise<IndexJobStatus>;
  onStarted?: (jobId: string) => void;
  onProgress: (p: Progress) => void;
  stopped: () => boolean; // the user moved on to another file
  sleep?: (ms: number) => Promise<void>;
  now?: () => number;
}

/** The finished job's result, or null when the user moved on. Never rejects for a failed job: that is a result too. */
export async function followIndexing(steps: Steps): Promise<(RagIndexResponse & { inQueue?: boolean }) | null> {
  const sleep = steps.sleep ?? ((ms: number) => new Promise<void>((r) => setTimeout(r, ms)));
  const now = steps.now ?? Date.now;
  const started = await steps.start();
  if (steps.stopped()) return null;
  if (!started.success || !started.jobId) return { success: false, error: started.error ?? "Indexing could not be started. Please try again." };

  if (started.result) return started.result; // it was indexed before
  steps.onStarted?.(started.jobId);

  let missed = 0;
  let since = now(); // when it began to run, or last moved in the queue
  let last = "";
  let noWorkerSince: number | null = null;
  while (true) {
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
    if (job?.status === "waiting") {
      missed = 0;
      const waiting = { before: job.before ?? 0, worker: job.worker !== false };
      const at = `waiting ${waiting.before}`;
      if (at !== last) [last, since] = [at, now()];
      noWorkerSince = waiting.worker ? null : (noWorkerSince ?? now());
      steps.onProgress({ stage: "waiting", waiting, elapsed: job.elapsed ?? 0 });
      if (noWorkerSince !== null && now() - noWorkerSince >= NO_WORKER_MS) return { success: false, inQueue: true, error: NO_WORKER + LATER };
      if (now() - since >= STUCK_MS) return { success: false, inQueue: true, error: STILL_WAITING + LATER };
    } else if (job?.status === "running") {
      missed = 0;
      noWorkerSince = null;
      if (last !== "running") [last, since] = ["running", now()];
      if (now() - since >= INDEX_GIVE_UP_MS) return { success: false, error: TOO_SLOW };
      steps.onProgress({ stage: job.stage ?? "reading", done: job.done, total: job.total, elapsed: job.elapsed ?? 0 });
    } else if (++missed >= MISSED_POLLS) {
      return { success: false, error: LOST };
    }
    await sleep(POLL_MS);
    if (steps.stopped()) return null;
  }
}
