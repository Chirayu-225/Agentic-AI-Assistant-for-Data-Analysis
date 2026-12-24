"use client";

import { useCallback, useEffect, useState } from "react";
import { Button, FIELD, Labelled, Note, Problem, Section, Waiting } from "@/components/BiParts";
import DeleteDialog, { DeleteButton } from "@/components/DeleteDialog";
import { useWorkspace } from "@/components/OpenWorkspace";
import { askBi } from "@/lib/askBi";
import type { Feed, FeedColumn, MemoryEntry, Metric } from "@/lib/bi";
import { NO_VALUE, OPS, opsFor, toDefinition, EMPTY, type FilterRow } from "@/lib/metricForm";
import { plainError } from "@/lib/plainError";

const KIND = { word: "WORD", rule: "RULE", note: "NOTE" } as const;
const EXPLAINED = {
  word: "Another word for a metric. The app puts the name of the metric in its place before a question is answered.",
  rule: "Rows that are left out of every question about a regular table. The app takes them out itself, and each answer says so. A metric keeps its own definition.",
  note: "A sentence about your data. It goes to the AI with a question that shares a word with it, only at the privacy level Standard.",
} as const;

export function EntryRow({ entry, mayChange, busy, onSwitch, onDelete }: { entry: MemoryEntry; mayChange: boolean; busy: boolean; onSwitch: () => void; onDelete: () => void }) {
  return (
    <li className="border border-border rounded-lg bg-panel p-4 flex flex-wrap items-start justify-between gap-3">
      <div className="min-w-0 flex-1">
        <p className={`text-base break-words ${entry.enabled ? "text-text" : "text-muted"}`}>{entry.sentence}</p>
        <p className="font-mono text-sm text-muted mt-1.5 break-words">
          {KIND[entry.kind]}
          {entry.feed && ` · ${entry.feed}`}
          {entry.addedBy && ` · added by ${entry.addedBy}`}
          {!entry.enabled && " · switched off"}
        </p>
      </div>
      {mayChange && (
        <div className="flex gap-3">
          <Button disabled={busy} onClick={onSwitch}>
            {entry.enabled ? "Switch off" : "Switch on"}
          </Button>
          <DeleteButton name={entry.sentence} onClick={onDelete} />
        </div>
      )}
    </li>
  );
}

type Asked = { kind: MemoryEntry["kind"]; text: string; feedId: string | null; metricId: string | null; rule: unknown };

function RememberForm({ feeds, metrics, onSaved, onCancel }: { feeds: Feed[]; metrics: Metric[]; onSaved: () => void; onCancel: () => void }) {
  const ready = feeds.filter((f) => f.current);
  const [kind, setKind] = useState<MemoryEntry["kind"]>("note");
  const [text, setText] = useState("");
  const [feedId, setFeedId] = useState("");
  const [metricId, setMetricId] = useState(metrics[0]?.id ?? "");
  const [columns, setColumns] = useState<FeedColumn[] | null>(null);
  const [row, setRow] = useState<FilterRow>({ column: "", op: "=", value: "" });
  const [seen, setSeen] = useState<{ sentence: string; rows: number | null; of: number | null } | null>(null);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const table = kind === "rule" ? feedId || (ready[0]?.id ?? "") : feedId;

  useEffect(() => {
    let stale = false;
    setColumns(null);
    if (kind !== "rule" || !table) return;
    askBi<{ columns: FeedColumn[] }>(`feeds/${table}/columns`).then(
      (r) => {
        if (stale) return;
        const free = r.columns.filter((c) => !c.personal);
        setColumns(free);
        setRow({ column: free[0]?.name ?? "", op: "=", value: "" });
      },
      (err) => !stale && setProblem(plainError(err)),
    );
    return () => {
      stale = true;
    };
  }, [kind, table]);

  const edit = (run: () => void) => {
    run();
    setSeen(null); // what was shown is not this any more
  };
  const body = (): Asked => ({ kind, text: kind === "rule" ? "" : text, feedId: kind === "word" ? null : table || null, metricId: kind === "word" ? metricId : null, rule: kind === "rule" ? toDefinition({ ...EMPTY, filters: [row] }, columns ?? []).filters[0] : null });
  async function send() {
    setBusy(true);
    setProblem(null);
    try {
      if (!seen) setSeen(await askBi("memory/preview", "POST", body()));
      else {
        await askBi("memory", "POST", body());
        onSaved();
      }
    } catch (err) {
      setProblem(plainError(err));
    } finally {
      setBusy(false);
    }
  }
  const of = columns?.find((c) => c.name === row.column);
  const possible = kind === "rule" ? ready.length > 0 && !!row.column : kind === "word" ? metrics.length > 0 : true;

  return (
    <form
      className="border border-border rounded-lg bg-panel p-5 flex flex-col gap-5"
      onSubmit={(e) => {
        e.preventDefault();
        void send();
      }}
    >
      <fieldset className="flex flex-wrap gap-x-6 gap-y-2">
        <legend className="font-mono text-[13px] text-muted tracking-widest mb-2">WHAT TO REMEMBER</legend>
        {(["note", "rule", "word"] as const).map((k) => (
          <label key={k} className="inline-flex items-center gap-2 text-base text-text">
            <input type="radio" name="kind" checked={kind === k} onChange={() => edit(() => setKind(k))} />
            {k === "note" ? "A note" : k === "rule" ? "A rule" : "A word"}
          </label>
        ))}
      </fieldset>
      <p className="text-base text-muted">{EXPLAINED[kind]}</p>
      <div className="flex flex-wrap items-end gap-4">
        {kind !== "rule" && (
          <Labelled label={kind === "word" ? "WORD" : "NOTE"}>
            <input value={text} onChange={(e) => edit(() => setText(e.target.value))} required maxLength={kind === "word" ? 80 : 300} placeholder={kind === "word" ? "turnover" : "The south office opened in March"} className={`${FIELD} ${kind === "note" ? "w-96 max-w-full" : ""}`} />
          </Labelled>
        )}
        {kind === "word" && (
          <Labelled label="MEANS THE METRIC">
            <select value={metricId} onChange={(e) => edit(() => setMetricId(e.target.value))} className={FIELD}>
              {metrics.map((m) => (
                <option key={m.id} value={m.id}>{m.name}</option>
              ))}
            </select>
          </Labelled>
        )}
        {kind !== "word" && (
          <Labelled label="FOR">
            <select value={table} onChange={(e) => edit(() => setFeedId(e.target.value))} className={FIELD}>
              {kind === "note" && <option value="">every dataset</option>}
              {ready.map((f) => (
                <option key={f.id} value={f.id}>{f.name}</option>
              ))}
            </select>
          </Labelled>
        )}
      </div>
      {kind === "word" && metrics.length === 0 && <p className="text-base text-text">There is no metric yet. Define one on the Metrics page first.</p>}
      {kind === "rule" && ready.length === 0 && <p className="text-base text-text">There is no regular table yet. Make one on the Metrics page first.</p>}
      {kind === "rule" && table && !columns && !problem && <Waiting>Reading the columns...</Waiting>}
      {kind === "rule" && columns && row.column && (
        <fieldset className="flex flex-wrap items-center gap-3">
          <legend className="font-mono text-[13px] text-muted tracking-widest mb-2">LEAVE OUT ROWS WHERE</legend>
          <select aria-label="Column" value={row.column} onChange={(e) => edit(() => setRow({ column: e.target.value, op: "=", value: "" }))} className={FIELD}>
            {columns.map((c) => (
              <option key={c.name}>{c.name}</option>
            ))}
          </select>
          <select aria-label="Comparison" value={row.op} onChange={(e) => edit(() => setRow({ ...row, op: e.target.value }))} className={FIELD}>
            {opsFor(of?.kind).map((op) => (
              <option key={op} value={op}>{OPS[op]}</option>
            ))}
          </select>
          {!NO_VALUE.includes(row.op) && (
            <>
              <input aria-label="Value" value={row.value} list="rule-values" onChange={(e) => edit(() => setRow({ ...row, value: e.target.value }))} required maxLength={200} placeholder={of?.kind === "bool" ? "yes or no" : row.op.endsWith("in") ? "North, South" : ""} className={FIELD} />
              <datalist id="rule-values">
                {(of?.values ?? []).map((v) => (
                  <option key={v} value={v} />
                ))}
              </datalist>
            </>
          )}
        </fieldset>
      )}
      {seen && (
        <div role="status" className="border border-accent/40 rounded-lg p-4 text-base text-text break-words">
          <p>This is saved: {seen.sentence}</p>
          {seen.rows !== null && (
            <p className="text-muted mt-1">
              It leaves out {seen.rows.toLocaleString("en-US")} of {(seen.of ?? 0).toLocaleString("en-US")} rows now.
            </p>
          )}
        </div>
      )}
      <Problem>{problem}</Problem>
      <div className="flex flex-wrap gap-3">
        <Button type="submit" disabled={busy || !possible}>
          {busy ? "Checking..." : seen ? "Remember this" : "Show what is saved"}
        </Button>
        <Button onClick={onCancel}>Cancel</Button>
      </div>
    </form>
  );
}

export default function MemoryHome() {
  const { mayChange } = useWorkspace();
  const [entries, setEntries] = useState<MemoryEntry[] | null>(null);
  const [most, setMost] = useState(50);
  const [choices, setChoices] = useState<{ feeds: Feed[]; metrics: Metric[] } | null>(null);
  const [busy, setBusy] = useState(false);
  const [deleting, setDeleting] = useState<MemoryEntry | null>(null);
  const [problem, setProblem] = useState<string | null>(null);

  const read = useCallback(async () => {
    try {
      const found = await askBi<{ entries: MemoryEntry[]; most: number }>("memory");
      setEntries(found.entries);
      setMost(found.most);
    } catch (err) {
      setProblem(plainError(err));
    }
  }, []);
  useEffect(() => void read(), [read]);

  async function run(work: () => Promise<void>) {
    setBusy(true);
    setProblem(null);
    try {
      await work();
    } catch (err) {
      setProblem(plainError(err));
    } finally {
      setBusy(false);
    }
  }
  const open = () =>
    run(async () => {
      const [f, m] = await Promise.all([askBi<{ feeds: Feed[] }>("feeds"), askBi<{ metrics: Metric[] }>("metrics")]);
      setChoices({ feeds: f.feeds, metrics: m.metrics });
    });

  return (
    <div className="flex flex-col gap-6">
      <p className="text-base text-muted">Words, rules and notes for questions about your data. Nothing is added by itself: a person saves each entry, and every answer says which ones it used.</p>
      <Problem>{problem}</Problem>
      {choices ? (
        <RememberForm {...choices} onCancel={() => setChoices(null)} onSaved={() => (setChoices(null), void read())} />
      ) : (
        mayChange && entries && (
          <Button disabled={busy || entries.length >= most} onClick={() => void open()} className="self-start">
            Remember something
          </Button>
        )
      )}
      {!entries && !problem && <Waiting>Opening...</Waiting>}
      {entries && (
        <Section title={`REMEMBERED (${entries.length} OF ${most})`}>
          {entries.length === 0 ? (
            <Note>Nothing is remembered yet.</Note>
          ) : (
            <ul className="flex flex-col gap-3">
              {entries.map((e) => (
                <EntryRow key={e.id} entry={e} mayChange={mayChange} busy={busy} onDelete={() => setDeleting(e)} onSwitch={() => void run(async () => (await askBi(`memory/${e.id}`, "PATCH", { enabled: !e.enabled }), await read()))} />
              ))}
            </ul>
          )}
        </Section>
      )}
      {deleting && <DeleteDialog item={{ kind: "memory", id: deleting.id, name: deleting.sentence }} onClose={() => setDeleting(null)} onDeleted={() => (setDeleting(null), void read())} />}
    </div>
  );
}
