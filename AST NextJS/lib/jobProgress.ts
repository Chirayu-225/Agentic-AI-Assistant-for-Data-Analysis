/**
 * lib/jobProgress.ts — follows Auto-Analyze or the Data Quality Agent while the worker does it: start it or take one that runs
 * already, ask every two seconds, report each answer, and return what it answered. The page may be closed meanwhile: the job goes on,
 * and the page finds it again through /api/jobs/latest.
 */
import { NO_WORKER_MS, STUCK_MS, type Waiting } from "@/lib/indexProgress";
import type { JobStart, JobStatus } from "@/lib/pythonClient";

export const JOB_POLL_MS = 2_000;
// The server ends each of them at 300 s (AUTO_ANALYZE_DEADLINE_S), so this only matters if its answer never arrives.
export const JOB_GIVE_UP_MS = 330_000;
const MISSED_POLLS = 5; // in a row

export const NO_WORKER = "This is in the queue, but the program that does this work is not running, so nothing happens with it yet.";
const LATER = " It stays in the queue. The result will be here when you open this file again.";
const STUCK = "This is still in the queue, and nothing has moved for a while.";
const SLOW = "This takes longer than expected. It may still finish: the result will then be here when you open this file again.";
const LOST = "The connection was lost while this was running. It goes on without this page. Check again in a moment.";

export interface JobProgress {
  jobId: string;
  waiting?: Waiting;
  stage: string; // reading, working or finishing
  aiCalls: number;
  elapsed: number;
}

/** What it answered, or a sentence and what can be done: ask how it goes, or run it again. */
export type JobEnd<T> = { result: T } | { message: string; next: "check" | "run" };

interface Steps {
  start: () => Promise<JobStart>;
  poll: (jobId: string) => Promise<JobStatus>;
  onProgress: (p: JobProgress) => void;
  stopped: () => boolean; // the user moved on to another file
  sleep?: (ms: number) => Promise<void>;
  now?: () => number;
}

/** null when the user moved on. */
export async function followJob<T>(steps: Steps): Promise<JobEnd<T> | null> {
  const sleep = steps.sleep ?? ((ms: number) => new Promise<void>((r) => setTimeout(r, ms)));
  const now = steps.now ?? Date.now;
  const started = await steps.start();
  if (steps.stopped()) return null;
  if (!started.success || !started.jobId) return { message: started.error ?? "This could not be started. Please try again.", next: "run" };

  const jobId = started.jobId;
  let missed = 0;
  let since = now(); // when it began to run, or last moved in the queue
  let last = "";
  let noWorkerSince: number | null = null;
  while (true) {
    const job = await steps.poll(jobId).catch(() => null);
    if (steps.stopped()) return null;
    if (job?.status === "done") return { result: job.result as T };
    if (job?.status === "interrupted" || job?.status === "lost") return { message: job.error ?? LOST, next: "run" };
    if (job?.status === "waiting") {
      missed = 0;
      const waiting = { before: job.before ?? 0, worker: job.worker !== false };
      const at = `waiting ${waiting.before}`;
      if (at !== last) [last, since] = [at, now()];
      noWorkerSince = waiting.worker ? null : (noWorkerSince ?? now());
      steps.onProgress({ jobId, stage: "waiting", waiting, aiCalls: 0, elapsed: job.elapsed ?? 0 });
      if (noWorkerSince !== null && now() - noWorkerSince >= NO_WORKER_MS) return { message: NO_WORKER + LATER, next: "check" };
      if (now() - since >= STUCK_MS) return { message: STUCK + LATER, next: "check" };
    } else if (job?.status === "running") {
      missed = 0;
      noWorkerSince = null;
      if (last !== "running") [last, since] = ["running", now()];
      if (now() - since >= JOB_GIVE_UP_MS) return { message: SLOW, next: "check" };
      steps.onProgress({ jobId, stage: job.stage ?? "reading", aiCalls: job.aiCalls ?? 0, elapsed: job.elapsed ?? 0 });
    } else if (++missed >= MISSED_POLLS) {
      return { message: job?.error ?? LOST, next: "check" };
    }
    await sleep(JOB_POLL_MS);
    if (steps.stopped()) return null;
  }
}
