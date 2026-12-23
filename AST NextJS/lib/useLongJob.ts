"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { followJob, type JobProgress } from "@/lib/jobProgress";
import { plainError } from "@/lib/plainError";
import type { JobStart, JobStatus } from "@/lib/pythonClient";
import { ask } from "@/lib/ask";

type File = { url: string; filename: string };

async function send<T>(path: string, body: object): Promise<T> {
  const res = await ask(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  return (await res.json()) as T;
}

export interface LongJob<T> {
  state: "idle" | "running" | "done";
  report: T | null;
  finishedAt: string | null; // of a report that was finished before this page was opened
  progress: JobProgress | null;
  trouble: { message: string; next: "check" | "run" } | null;
  run: () => void;
  cancel: () => void;
  found: (job: JobStatus | undefined) => void; // what /api/jobs/latest said about this file
}

/** One of the two long jobs about a file, for its page. `path` starts it; starting one that runs already goes on with that one. */
export function useLongJob<T>(file: File | null, path: string): LongJob<T> {
  const [state, setState] = useState<LongJob<T>["state"]>("idle");
  const [report, setReport] = useState<T | null>(null);
  const [finishedAt, setFinishedAt] = useState<string | null>(null);
  const [progress, setProgress] = useState<JobProgress | null>(null);
  const [trouble, setTrouble] = useState<LongJob<T>["trouble"]>(null);
  const turn = useRef(0); // each start, and each other file, ends what was followed before
  const used = useRef(false); // something was started or shown for this file already

  useEffect(() => {
    used.current = false;
    setState("idle");
    setReport(null);
    setFinishedAt(null);
    setProgress(null);
    setTrouble(null);
    return () => {
      // eslint-disable-next-line react-hooks/exhaustive-deps -- the newest number is what must end here
      turn.current++;
    };
  }, [file]);

  const follow = useCallback(async (start: () => Promise<JobStart>) => {
    const mine = ++turn.current;
    const stopped = () => turn.current !== mine;
    used.current = true;
    setState("running");
    setReport(null);
    setFinishedAt(null);
    setProgress(null);
    setTrouble(null);
    try {
      const end = await followJob<T>({ start, poll: (jobId) => send<JobStatus>("/api/jobs/status", { jobId }), onProgress: setProgress, stopped });
      if (!end) return;
      if ("result" in end) setReport(end.result);
      else setTrouble(end);
      setState("result" in end ? "done" : "idle");
    } catch (err) {
      if (stopped()) return;
      setTrouble({ message: plainError(err), next: "run" });
      setState("idle");
    }
  }, []);

  const run = useCallback(() => {
    if (file) void follow(() => send<JobStart>(path, { fileUrl: file.url, filename: file.filename }));
  }, [file, path, follow]);

  const cancel = useCallback(() => {
    // The next answer about the job says that it was cancelled, or, when it was too late, what it answered.
    if (progress) void send("/api/jobs/cancel", { jobId: progress.jobId }).catch(() => undefined);
  }, [progress]);

  const found = useCallback((job: JobStatus | undefined) => {
    if (!job || used.current) return;
    if (job.status === "done") {
      used.current = true;
      setReport(job.result as T);
      setFinishedAt(job.endedAt ?? null);
      setState("done");
    } else if (job.status === "interrupted") {
      setTrouble({ message: job.error ?? "", next: "run" });
    } else if (job.jobId) {
      const jobId = job.jobId;
      void follow(async () => ({ success: true, jobId }));
    }
  }, [follow]);

  return { state, report, finishedAt, progress, trouble, run, cancel, found };
}
