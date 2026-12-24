"use client";

import { useEffect, useState } from "react";
import { Button, FIELD, Labelled, Problem, Waiting } from "@/components/BiParts";
import { useWorkspace, WorkspaceLink } from "@/components/OpenWorkspace";
import { askBi } from "@/lib/askBi";
import { dayWords, type Feed, type FeedOffer, type HeldReason } from "@/lib/bi";
import { plainError } from "@/lib/plainError";

/** The question itself, for what the service said about the file. */
export function NewerDataForm({ offer, busy, onSend }: { offer: FeedOffer; busy: boolean; onSend: (feedId: string, name: string, column: string, completeTo: string) => void }) {
  const fitting = offer.feeds.filter((f) => !f.isCurrent);
  const [feedId, setFeedId] = useState(fitting.find((f) => f.fits)?.id ?? "");
  const [name, setName] = useState("");
  const [column, setColumn] = useState(offer.dates[0]?.column ?? "");
  const chosen = feedId ? fitting.find((f) => f.id === feedId)?.dateColumn ?? "" : column;
  const last = offer.dates.find((d) => d.column === chosen)?.last;
  const [to, setTo] = useState<Record<string, string>>({}); // what was typed, for each date column
  const completeTo = to[chosen] ?? last ?? "";
  if (offer.dates.length === 0) return <p className="text-base text-muted">This file has no column with dates, so it cannot be a regular table.</p>;
  return (
    <form
      className="flex flex-col gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        onSend(feedId, name, column, completeTo);
      }}
    >
      <div className="flex flex-wrap items-end gap-4">
        <Labelled label="REGULAR TABLE">
          <select value={feedId} onChange={(e) => setFeedId(e.target.value)} className={FIELD}>
            {fitting.map((f) => (
              <option key={f.id} value={f.id}>
                Newer data for {f.name}
                {f.fits ? "" : " (columns are missing)"}
              </option>
            ))}
            <option value="">A new regular table</option>
          </select>
        </Labelled>
        {!feedId && (
          <>
            <Labelled label="ITS NAME">
              <input value={name} onChange={(e) => setName(e.target.value)} required maxLength={80} placeholder="Sales" className={FIELD} />
            </Labelled>
            <Labelled label="DATE COLUMN">
              <select value={column} onChange={(e) => setColumn(e.target.value)} className={FIELD}>
                {offer.dates.map((d) => (
                  <option key={d.column}>{d.column}</option>
                ))}
              </select>
            </Labelled>
          </>
        )}
        <Labelled label="DATA IS COMPLETE UP TO">
          <input type="date" value={completeTo} onChange={(e) => setTo((now) => ({ ...now, [chosen]: e.target.value }))} required className={FIELD} />
        </Labelled>
        <Button type="submit" disabled={busy}>{busy ? "Saving..." : "Save"}</Button>
      </div>
      <p className="text-sm text-muted">
        {last ? `The last date in this file is ${dayWords(last)}. ` : ""}Weeks and months that end after the day you confirm count as not finished and are not compared.
      </p>
    </form>
  );
}

export function HeldNotice({ name, reasons }: { name: string; reasons: HeldReason[] }) {
  return (
    <div role="status" className="text-base text-text flex flex-col gap-2">
      <p>This file is held for {name}. The file before is still used.</p>
      <ul className="list-disc pl-5 text-muted">
        {reasons.map((r) => (
          <li key={r.code + r.text} className="break-words">{r.text}</li>
        ))}
      </ul>
      <p>
        Decide on the page <WorkspaceLink href="/metrics" className="text-accent underline">Metrics</WorkspaceLink>.
      </p>
    </div>
  );
}

/** On the page of an open dataset: "Is this newer data for Sales?" */
export default function NewerData({ fileUrl, filename }: { fileUrl: string; filename: string }) {
  const { mayChange } = useWorkspace();
  const [names, setNames] = useState<string[] | null>(null);
  const [offer, setOffer] = useState<FeedOffer | null>(null);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [done, setDone] = useState<{ state: string; name: string; reasons: HeldReason[]; said: string[] } | null>(null);

  useEffect(() => {
    let stale = false;
    askBi<{ feeds: Feed[] }>("feeds").then(
      (r) => !stale && setNames(r.feeds.map((f) => f.name)),
      () => undefined, // the page works without this card
    );
    return () => {
      stale = true;
    };
  }, []);

  if (!mayChange || !names) return null;

  async function work(run: () => Promise<void>) {
    setBusy(true);
    setProblem(null);
    try {
      await run();
    } catch (err) {
      setProblem(plainError(err));
    } finally {
      setBusy(false);
    }
  }
  const look = () => work(async () => setOffer(await askBi<FeedOffer>("feeds/offer", "POST", { fileUrl, filename })));
  const send = (feedId: string, name: string, dateColumn: string, completeTo: string) =>
    work(async () => {
      const datasetId = offer!.datasetId;
      const r = feedId
        ? await askBi<{ state: string; reasons: HeldReason[]; said: string[]; feed: Feed }>(`feeds/${feedId}/files`, "POST", { datasetId, completeTo })
        : { ...(await askBi<{ feed: Feed }>("feeds", "POST", { name, datasetId, dateColumn, completeTo })), state: "current", reasons: [], said: [] };
      setDone({ state: r.state, name: r.feed.name, reasons: r.reasons, said: r.said });
    });

  return (
    <section aria-label="Regular table" className="border border-border rounded-lg bg-panel p-5 flex flex-col gap-4">
      {done ? (
        <>
          {done.state === "held" ? <HeldNotice name={done.name} reasons={done.reasons} /> : <p role="status" className="text-base text-text">{done.name} uses this file now.</p>}
          {done.said.length > 0 && (
            <ul className="list-disc pl-5 text-base text-muted">
              {done.said.map((s) => (
                <li key={s} className="break-words">{s}</li>
              ))}
            </ul>
          )}
        </>
      ) : (
        <>
          <div className="flex flex-wrap items-center justify-between gap-3">
            <p className="text-base text-text break-words">
              {names.length === 0 ? "Does data like this come again?" : names.length === 1 ? `Is this newer data for ${names[0]}?` : "Is this newer data for one of your regular tables?"}
            </p>
            {!offer && <Button onClick={look} disabled={busy}>Use for a regular table</Button>}
          </div>
          {busy && !offer && <Waiting>Looking at the columns...</Waiting>}
          {offer && <NewerDataForm offer={offer} busy={busy} onSend={send} />}
        </>
      )}
      <Problem>{problem}</Problem>
    </section>
  );
}
