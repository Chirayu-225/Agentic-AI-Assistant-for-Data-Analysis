"use client";

import { useState } from "react";
import { Button, FIELD, Labelled, Problem } from "@/components/BiParts";
import { askBi } from "@/lib/askBi";
import type { Feed, WrittenMetric } from "@/lib/bi";
import { plainError } from "@/lib/plainError";

/** What the AI suggests. Nothing here is saved: each one is opened in the form first, where its values are computed. */
export function Suggestions({ found, onOpen }: { found: WrittenMetric[]; onOpen: (w: WrittenMetric) => void }) {
  return (
    <div className="flex flex-col gap-2">
      <p className="text-sm text-muted">Suggested by the AI from the columns. Nothing is saved until you check and save it.</p>
      <ul className="border border-border rounded-lg divide-y divide-border">
        {found.map((w) => (
          <li key={w.name} className="flex flex-wrap items-center gap-x-6 gap-y-2 px-4 py-3">
            <div className="min-w-0 flex-1 basis-64">
              <p className="font-mono text-base text-text break-words">{w.name}</p>
              <p className="text-sm text-muted break-words">{w.sentence}</p>
              {w.note && <p className="text-sm text-danger-soft break-words">{w.note}</p>}
            </div>
            <Button onClick={() => onOpen(w)} aria-label={`Check ${w.name}`}>Check it</Button>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** Words to a definition (1 or 2 AI calls), or suggestions for a table (1). Both only fill in the form. */
export default function MetricWords({ feeds, onOpen }: { feeds: Feed[]; onOpen: (feedId: string, w: WrittenMetric) => void }) {
  const usable = feeds.filter((f) => f.current);
  const [feedId, setFeedId] = useState(usable[0]?.id ?? "");
  const [text, setText] = useState("");
  const [found, setFound] = useState<WrittenMetric[] | null>(null);
  const [busy, setBusy] = useState("");
  const [problem, setProblem] = useState<string | null>(null);

  async function work(what: string, run: () => Promise<void>) {
    setBusy(what);
    setProblem(null);
    try {
      await run();
    } catch (err) {
      setProblem(plainError(err));
    } finally {
      setBusy("");
    }
  }
  const write = () => work("words", async () => onOpen(feedId, (await askBi<{ written: WrittenMetric }>("metrics/from-words", "POST", { feedId, text })).written));
  const suggest = () => work("suggest", async () => setFound((await askBi<{ suggestions: WrittenMetric[] }>("metrics/suggestions", "POST", { feedId })).suggestions));

  return (
    <form
      className="border border-border rounded-lg bg-panel p-5 flex flex-col gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        void write();
      }}
    >
      <div className="flex flex-wrap items-end gap-4">
        {usable.length > 1 && (
          <Labelled label="REGULAR TABLE">
            <select value={feedId} onChange={(e) => (setFeedId(e.target.value), setFound(null))} className={FIELD}>
              {usable.map((f) => (
                <option key={f.id} value={f.id}>{f.name}</option>
              ))}
            </select>
          </Labelled>
        )}
        <Labelled label="DESCRIBE A METRIC">
          <input value={text} onChange={(e) => setText(e.target.value)} required maxLength={500} placeholder="revenue without cancelled orders" className={`${FIELD} w-96 max-w-full`} />
        </Labelled>
        <Button type="submit" disabled={!!busy}>{busy === "words" ? "Writing..." : "Write it"}</Button>
        <Button onClick={() => void suggest()} disabled={!!busy}>{busy === "suggest" ? "Looking..." : "Suggest metrics"}</Button>
      </div>
      <Problem>{problem}</Problem>
      {found && <Suggestions found={found} onOpen={(w) => onOpen(feedId, w)} />}
    </form>
  );
}
