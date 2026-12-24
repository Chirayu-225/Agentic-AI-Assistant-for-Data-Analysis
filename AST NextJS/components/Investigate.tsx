"use client";

import CleaningNotice from "@/components/CleaningNotice";
import { useEffect, useRef, useState } from "react";
import { BriefText } from "@/components/BriefPage";
import { Button, FIELD, Labelled, Problem, Waiting } from "@/components/BiParts";
import { useWorkspace, WorkspaceLink } from "@/components/OpenWorkspace";
import { WhyFacts } from "@/components/WhyPanel";
import { ask } from "@/lib/ask";
import { askBi } from "@/lib/askBi";
import type { Investigation } from "@/lib/bi";
import { followJob, type JobProgress } from "@/lib/jobProgress";
import { plainError } from "@/lib/plainError";
import type { JobStart, JobStatus } from "@/lib/pythonClient";

const STAGES: Record<string, string> = { working: "Computing and checking", finishing: "Saving" };

async function post<T>(path: string, body: object): Promise<T> {
  const res = await ask(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  return (await res.json()) as T;
}

/** The text, every step with what it found, and the figures of the change. */
export function InvestigationFacts({ found }: { found: Investigation }) {
  return (
    <div className="flex flex-col gap-6">
      <BriefText lines={found.lines} />
      {!found.why && <CleaningNotice found={found.cleaning} />}
      <div>
        <h3 className="font-mono text-[13px] text-muted tracking-widest mb-2">WHAT WAS DONE</h3>
        <ol className="flex flex-col gap-3">
          {found.steps.map((s, i) => (
            <li key={i} className="text-base text-text">
              <span className="font-mono text-sm text-muted">
                {i + 1}. {s.by}
              </span>
              {s.found.map((t, n) => (
                <p key={n} className="break-words">
                  {t}
                </p>
              ))}
            </li>
          ))}
        </ol>
        <p className="text-sm text-muted mt-3">{found.calls === 0 ? "The AI was not asked." : `The AI was asked ${found.calls === 1 ? "once" : `${found.calls} times`}. It never saw a figure.`}</p>
      </div>
      {found.why && <WhyFacts why={found.why} />}
    </div>
  );
}

/** "Why did net revenue fall last week?" The work is done in the background; the answer is saved in the History. */
export default function Investigate() {
  const { mayChange } = useWorkspace();
  const [question, setQuestion] = useState("");
  const [understood, setUnderstood] = useState("");
  const [progress, setProgress] = useState<JobProgress | null>(null);
  const [busy, setBusy] = useState(false);
  const [found, setFound] = useState<(Investigation & { saved?: { id: string } }) | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const turn = useRef(0);
  useEffect(
    () => () => {
      // eslint-disable-next-line react-hooks/exhaustive-deps -- the newest number is what must end here
      turn.current++;
    },
    [],
  );
  if (!mayChange) return null;

  async function run() {
    const mine = ++turn.current;
    setBusy(true);
    setFound(null);
    setProblem(null);
    setProgress(null);
    setUnderstood("");
    try {
      const end = await followJob<Investigation & { success: boolean; error?: string }>({
        start: async () => {
          const r = await askBi<JobStart & { understood: string }>("metrics/investigate", "POST", { question });
          if (turn.current === mine) setUnderstood(r.understood);
          return r;
        },
        poll: (jobId) => post<JobStatus>("/api/jobs/status", { jobId }),
        onProgress: setProgress,
        stopped: () => turn.current !== mine,
      });
      if (!end) return;
      if (!("result" in end)) setProblem(end.message);
      else if (end.result.success) setFound(end.result);
      else setProblem(end.result.error ?? "This could not be finished. Please try again.");
    } catch (err) {
      if (turn.current === mine) setProblem(plainError(err));
    } finally {
      if (turn.current === mine) setBusy(false);
    }
  }
  const waiting = progress?.waiting;

  return (
    <form
      className="border border-border rounded-lg bg-panel p-5 flex flex-col gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        void run();
      }}
    >
      <div className="flex flex-wrap items-end gap-3">
        <div className="flex-1 basis-80">
          <Labelled label="ASK ABOUT A METRIC">
            <input value={question} onChange={(e) => setQuestion(e.target.value)} required maxLength={500} placeholder="Why did net revenue fall last week?" className={`${FIELD} w-full`} />
          </Labelled>
        </div>
        <Button type="submit" disabled={busy}>
          {busy ? "Investigating..." : "Investigate"}
        </Button>
        {busy && progress && <Button onClick={() => void post("/api/jobs/cancel", { jobId: progress.jobId }).catch(() => undefined)}>Cancel</Button>}
      </div>
      {understood && <p className="text-base text-muted break-words">Understood as: {understood}</p>}
      {busy && <Waiting>{waiting ? (waiting.worker ? "Waiting for its turn..." : "In the queue. The program that does this work is not running.") : `${STAGES[progress?.stage ?? ""] ?? "Reading"}...`}</Waiting>}
      <Problem>{problem}</Problem>
      {found && (
        <div className="border-t border-border pt-5 flex flex-col gap-4">
          <h3 className="text-lg text-text break-words">{found.title}</h3>
          {found.saved && (
            <WorkspaceLink href={`/history/result/${found.saved.id}`} className="self-start font-mono text-sm text-accent hover:underline">
              Saved in your History
            </WorkspaceLink>
          )}
          <InvestigationFacts found={found} />
        </div>
      )}
    </form>
  );
}
