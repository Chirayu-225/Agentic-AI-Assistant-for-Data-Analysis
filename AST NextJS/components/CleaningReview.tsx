"use client";

import { useCallback, useEffect, useState } from "react";
import { Button, Problem, Waiting } from "@/components/BiParts";
import CleaningCards from "@/components/CleaningCards";
import { HeldNotice } from "@/components/NewerData";
import { ask } from "@/lib/ask";
import { ASK_AGAIN_MS, type CleaningAnswer, type CleaningDone, type CleaningPage, type CleaningWork } from "@/lib/cleaning";
import { NO_WORKER } from "@/lib/jobProgress";
import { plainError } from "@/lib/plainError";

/** A large file, while a job is at it. */
export function Working({ work, onStop }: { work: CleaningWork; onStop: () => void }) {
  return (
    <div role="status" className="border border-border rounded-md px-4 py-3 text-base flex flex-col items-start gap-3">
      <p className={work.worker ? "" : "text-warn"}>
        {!work.worker
          ? NO_WORKER
          : work.status === "waiting"
            ? `This large file waits for its turn${work.before ? `, after ${work.before} other${work.before === 1 ? "" : "s"}` : ""}.`
            : `${work.applies ? "Your choices are being applied and checked" : "This large file is being looked at"}: ${Math.round(work.elapsed)} s so far.`}
      </p>
      <p className="text-sm text-muted">This can take some minutes. You can close this page. Until it is done, the table that is used now stays.</p>
      <Button onClick={onStop}>Stop</Button>
    </div>
  );
}

/** Asks for the cards of a dataset and sends the choices. `onApplied`: the table is another one now. */
export default function CleaningReview({ datasetId, onApplied }: { datasetId: string; onApplied: () => void }) {
  const [page, setPage] = useState<CleaningPage | null>(null);
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  const [arrived, setArrived] = useState<CleaningDone["feeds"]>([]);
  const [opened, setOpened] = useState(0); // new cards start without old ticks
  const address = `/api/datasets/${encodeURIComponent(datasetId)}/cleaning`;

  const read = useCallback(async (again = false) => {
    setProblem("");
    try {
      const got = (await (await ask(again ? `${address}?again=true` : address)).json()) as CleaningPage;
      if (got.success) setPage(got);
      else setProblem(got.error ?? "The cleaning of this dataset could not be read.");
    } catch (err) {
      setProblem(plainError(err));
    }
  }, [address]);

  useEffect(() => {
    void read();
  }, [read]);

  // A large file is worked on by a job. The page asks until there are cards.
  const working = page?.working;
  useEffect(() => {
    if (!working) return;
    const timer = setTimeout(async () => {
      try {
        const got = (await (await ask(address)).json()) as CleaningPage;
        if (!got.success) {
          setPage(null);
          setProblem(got.error ?? "The cleaning of this dataset could not be read.");
          return;
        }
        setPage(got);
        if (working.applies && !got.working?.applies && !got.problem) onApplied();
      } catch {
        setPage((now) => (now ? { ...now } : now)); // asked again
      }
    }, ASK_AGAIN_MS);
    return () => clearTimeout(timer);
  }, [page, working, address, onApplied]);

  async function stop(job: string) {
    try {
      await ask("/api/jobs/cancel", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ jobId: job }) });
      setPage(null);
      setProblem("This was stopped. Nothing was changed.");
    } catch (err) {
      setProblem(plainError(err));
    }
  }

  async function askTheAi() {
    setBusy(true);
    setProblem("");
    try {
      const got = (await (await ask(`${address}/help`, { method: "POST" })).json()) as CleaningDone;
      if (got.page?.success) setPage(got.page);
      else setProblem(got.error ?? "The AI could not be asked.");
    } catch (err) {
      setProblem(plainError(err));
    } finally {
      setBusy(false);
    }
  }

  async function send(to: string, body: { answers: CleaningAnswer[]; agree: boolean } | { version: number; instead: number }) {
    setBusy(true);
    setProblem("");
    try {
      const res = await ask(to, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      const done = (await res.json()) as CleaningDone;
      if (done.page?.success) {
        setPage(done.page);
        setOpened((n) => n + 1);
      }
      setArrived(done.feeds ?? []);
      if (done.success && !done.page?.working) onApplied();
      else if (done.success) return;
      else setProblem(done.error ?? "Nothing was applied.");
    } catch (err) {
      setProblem(plainError(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section aria-label="Cleaning" className="border border-border rounded-lg bg-panel p-5 flex flex-col gap-4">
      <p className="font-mono text-sm text-accent tracking-widest">// CLEANING</p>
      <Problem>{problem}</Problem>
      {(arrived ?? []).map((f) =>
        f.state === "held" ? <HeldNotice key={f.name} name={f.name} reasons={f.reasons} /> : <p key={f.name} role="status" className="text-base text-text">{f.name} uses this file now.</p>,
      )}
      {!page && !problem && <Waiting>Looking at the file...</Waiting>}
      {!page && problem && (
        <div>
          <Button onClick={() => void read(true)}>
            Try again
          </Button>
        </div>
      )}
      {page?.problem && <Problem>{page.problem}</Problem>}
      {working && <Working work={working} onStop={() => void stop(working.job)} />}
      {page && !working && <CleaningCards key={opened} page={page} busy={busy} onAsk={() => void askTheAi()} onApply={(answers, agree) => void send(address, { answers, agree })} onBack={(version, instead) => void send(`${address}/back`, { version, instead })} />}
    </section>
  );
}
