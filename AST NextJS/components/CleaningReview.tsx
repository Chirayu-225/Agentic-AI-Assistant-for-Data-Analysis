"use client";

import { useCallback, useEffect, useState } from "react";
import { Button, Problem, Waiting } from "@/components/BiParts";
import CleaningCards from "@/components/CleaningCards";
import { HeldNotice } from "@/components/NewerData";
import { ask } from "@/lib/ask";
import type { CleaningAnswer, CleaningDone, CleaningPage } from "@/lib/cleaning";
import { plainError } from "@/lib/plainError";

/** Asks for the cards of a dataset and sends the choices. `onApplied`: the table is another one now. */
export default function CleaningReview({ datasetId, onApplied }: { datasetId: string; onApplied: () => void }) {
  const [page, setPage] = useState<CleaningPage | null>(null);
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  const [arrived, setArrived] = useState<CleaningDone["feeds"]>([]);
  const [opened, setOpened] = useState(0); // new cards start without old ticks
  const address = `/api/datasets/${encodeURIComponent(datasetId)}/cleaning`;

  const read = useCallback(async () => {
    setProblem("");
    try {
      const got = (await (await ask(address)).json()) as CleaningPage;
      if (got.success) setPage(got);
      else setProblem(got.error ?? "The cleaning of this dataset could not be read.");
    } catch (err) {
      setProblem(plainError(err));
    }
  }, [address]);

  useEffect(() => {
    void read();
  }, [read]);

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
      if (done.success) onApplied();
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
          <Button onClick={() => void read()}>
            Try again
          </Button>
        </div>
      )}
      {page && <CleaningCards key={opened} page={page} busy={busy} onApply={(answers, agree) => void send(address, { answers, agree })} onBack={(version, instead) => void send(`${address}/back`, { version, instead })} />}
    </section>
  );
}
