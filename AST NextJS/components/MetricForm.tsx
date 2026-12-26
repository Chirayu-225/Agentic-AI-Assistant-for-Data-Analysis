"use client";

import { useEffect, useState } from "react";
import { Button, FIELD, Labelled, Problem, Waiting } from "@/components/BiParts";
import { askBi } from "@/lib/askBi";
import type { Feed, FeedColumn, Metric, MetricDefinition, MetricPart, Series } from "@/lib/bi";
import { figure } from "@/lib/figures";
import { AGGS, EMPTY, fitting, NO_VALUE, OPS, opsFor, toDefinition, toForm, type FormState } from "@/lib/metricForm";
import { plainError } from "@/lib/plainError";

function PartChoice({ label, part, columns, onChange }: { label: string; part: MetricPart; columns: FeedColumn[]; onChange: (p: MetricPart) => void }) {
  const fits = fitting(part.agg, columns);
  return (
    <div className="flex flex-wrap items-end gap-3">
      <Labelled label={label}>
        <select value={part.agg} onChange={(e) => onChange({ agg: e.target.value, column: fitting(e.target.value, columns).some((c) => c.name === part.column) ? part.column : null })} className={FIELD}>
          {Object.entries(AGGS).map(([agg, words]) => (
            <option key={agg} value={agg}>{words}</option>
          ))}
        </select>
      </Labelled>
      {part.agg !== "count" && (
        <Labelled label="COLUMN">
          <select value={part.column ?? ""} onChange={(e) => onChange({ ...part, column: e.target.value || null })} required className={FIELD}>
            <option value="">Choose a column</option>
            {fits.map((c) => (
              <option key={c.name}>{c.name}</option>
            ))}
          </select>
        </Labelled>
      )}
    </div>
  );
}

/** What was found for a definition, before it is saved. */
export function Preview({ sentence, last, unit, note }: { sentence: string; last: Series; unit: string; note?: string }) {
  const values = last.values;
  return (
    <div role="status" className="border border-accent/40 rounded-lg p-4 flex flex-col gap-2">
      <p className="text-base text-text break-words">{sentence}</p>
      {note && <p className="text-base text-text break-words">{note}</p>}
      {last.problem && <p className="text-base text-danger-soft">{last.problem}</p>}
      {values.length > 0 && (
        <p className="font-mono text-base text-text">
          {values.map((v) => `${v.name}: ${figure(v.value, unit)}`).join(" · ")}
        </p>
      )}
      {!last.problem && values.length === 0 && <p className="text-base text-muted">No week is finished in this data yet.</p>}
      {last.withoutDate > 0 && <p className="text-sm text-muted">{last.withoutDate.toLocaleString("en-US")} {last.withoutDate === 1 ? "row has no date and is" : "rows have no date and are"} in no week.</p>}
    </div>
  );
}

/** Defines a metric, or changes one. `given`: a definition to begin with, such as a suggestion. */
export default function MetricForm({ feeds, metric, given, onSaved, onCancel }: { feeds: Feed[]; metric?: Metric; given?: { feedId: string; name: string; definition: Omit<MetricDefinition, "date"> }; onSaved: (m: Metric) => void; onCancel: () => void }) {
  const start = metric ?? given;
  const [feedId, setFeedId] = useState(start?.feedId ?? feeds.find((f) => f.current)?.id ?? "");
  const [columns, setColumns] = useState<FeedColumn[] | null>(null);
  const [name, setName] = useState(start?.name ?? "");
  const [description, setDescription] = useState(metric?.description ?? "");
  const [form, setForm] = useState<FormState>(start ? toForm(start.definition) : EMPTY);
  const [seen, setSeen] = useState<{ sentence: string; last: Series; note?: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  useEffect(() => {
    let stale = false;
    setColumns(null);
    if (!feedId) return;
    askBi<{ columns: FeedColumn[] }>(`feeds/${feedId}/columns`).then(
      (r) => !stale && setColumns(r.columns),
      (err) => !stale && setProblem(plainError(err)),
    );
    return () => {
      stale = true;
    };
  }, [feedId]);

  function edit(change: Partial<FormState>) {
    setForm((now) => ({ ...now, ...change }));
    setSeen(null); // what was shown is not this definition any more
  }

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
  const definition = () => toDefinition(form, columns ?? []);
  const preview = () => work(async () => setSeen(await askBi("metrics/preview", "POST", { feedId, definition: definition() })));
  const save = () =>
    work(async () => {
      const body = { name, description, definition: definition() };
      const r = metric ? await askBi<{ metric: Metric }>(`metrics/${metric.id}`, "PATCH", { ...body, version: metric.version }) : await askBi<{ metric: Metric }>("metrics", "POST", { ...body, feedId });
      onSaved(r.metric);
    });
  const kindOf = (column: string) => columns?.find((c) => c.name === column)?.kind;

  return (
    <form
      className="border border-border rounded-lg bg-panel p-5 flex flex-col gap-5"
      onSubmit={(e) => {
        e.preventDefault();
        void (seen ? save() : preview());
      }}
    >
      <div className="flex flex-wrap items-end gap-4">
        <Labelled label="NAME">
          <input value={name} onChange={(e) => setName(e.target.value)} required maxLength={80} placeholder="Net revenue" className={FIELD} />
        </Labelled>
        {!metric && (
          <Labelled label="REGULAR TABLE">
            <select value={feedId} onChange={(e) => (setFeedId(e.target.value), edit(EMPTY))} className={FIELD}>
              {feeds.filter((f) => f.current).map((f) => (
                <option key={f.id} value={f.id}>{f.name}</option>
              ))}
            </select>
          </Labelled>
        )}
        <Labelled label="DESCRIPTION (OPTIONAL)">
          <input value={description} onChange={(e) => setDescription(e.target.value)} maxLength={300} className={`${FIELD} w-72 max-w-full`} />
        </Labelled>
      </div>
      {!columns && !problem && <Waiting>Reading the columns...</Waiting>}
      {columns && (
        <>
          <PartChoice label="CALCULATION" part={form.part} columns={columns} onChange={(part) => edit({ part })} />
          {form.below ? (
            <div className="flex flex-wrap items-end gap-3">
              <PartChoice label="DIVIDED BY" part={form.below} columns={columns} onChange={(below) => edit({ below })} />
              <Button onClick={() => edit({ below: null })}>Do not divide</Button>
            </div>
          ) : (
            <Button className="self-start" onClick={() => edit({ below: { agg: "count", column: null } })}>Divide by something</Button>
          )}
          <fieldset className="flex flex-col gap-3">
            <legend className="font-mono text-[13px] text-muted tracking-widest mb-1.5">ONLY ROWS WHERE</legend>
            {form.filters.map((f, i) => {
              const set = (change: Partial<typeof f>) => edit({ filters: form.filters.map((x, n) => (n === i ? { ...x, ...change } : x)) });
              const known = columns.find((c) => c.name === f.column)?.values ?? [];
              return (
                <div key={i} className="flex flex-wrap items-center gap-3">
                  <select aria-label="Column of the filter" value={f.column} onChange={(e) => set({ column: e.target.value, op: opsFor(kindOf(e.target.value)).includes(f.op) ? f.op : "=" })} className={FIELD}>
                    {columns.map((c) => (
                      <option key={c.name}>{c.name}</option>
                    ))}
                  </select>
                  <select aria-label="Comparison" value={f.op} onChange={(e) => set({ op: e.target.value })} className={FIELD}>
                    {opsFor(kindOf(f.column)).map((op) => (
                      <option key={op} value={op}>{OPS[op]}</option>
                    ))}
                  </select>
                  {!NO_VALUE.includes(f.op) && (
                    <>
                      <input aria-label="Value" value={f.value} list={`values-${i}`} onChange={(e) => set({ value: e.target.value })} required maxLength={500} placeholder={f.op.endsWith("in") ? "North, South" : ""} className={FIELD} />
                      <datalist id={`values-${i}`}>
                        {known.map((v) => (
                          <option key={v} value={v} />
                        ))}
                      </datalist>
                    </>
                  )}
                  <Button danger onClick={() => edit({ filters: form.filters.filter((_, n) => n !== i) })} aria-label={`Remove the filter on ${f.column}`}>Remove</Button>
                </div>
              );
            })}
            {form.filters.length < 10 && <Button className="self-start" onClick={() => edit({ filters: [...form.filters, { column: columns[0].name, op: "=", value: "" }] })}>Add a filter</Button>}
          </fieldset>
          {columns.some((c) => c.maySplit) && (
            <fieldset>
              <legend className="font-mono text-[13px] text-muted tracking-widest mb-2">MAY BE SPLIT BY (UP TO 5)</legend>
              <div className="flex flex-wrap gap-x-5 gap-y-2">
                {columns.filter((c) => c.maySplit).map((c) => (
                  <label key={c.name} className="inline-flex items-center gap-2 text-base text-text">
                    <input type="checkbox" checked={form.splits.includes(c.name)} disabled={!form.splits.includes(c.name) && form.splits.length >= 5} onChange={(e) => edit({ splits: e.target.checked ? [...form.splits, c.name] : form.splits.filter((s) => s !== c.name) })} />
                    {c.name}
                  </label>
                ))}
              </div>
            </fieldset>
          )}
          <div className="flex flex-wrap items-end gap-4">
            <Labelled label="UNIT (OPTIONAL)">
              <input value={form.unit} onChange={(e) => edit({ unit: e.target.value })} maxLength={12} placeholder="₹" className={`${FIELD} w-24`} />
            </Labelled>
            <Labelled label="BETTER WHEN">
              <select value={form.better} onChange={(e) => edit({ better: e.target.value })} className={FIELD}>
                <option value="neither">neither</option>
                <option value="higher">higher</option>
                <option value="lower">lower</option>
              </select>
            </Labelled>
          </div>
        </>
      )}
      {seen && <Preview sentence={seen.sentence} note={seen.note} last={seen.last} unit={form.unit} />}
      <Problem>{problem}</Problem>
      <div className="flex flex-wrap gap-3">
        <Button type="submit" disabled={busy || !columns}>{busy ? "Computing..." : seen ? "Save this metric" : "Check it"}</Button>
        <Button onClick={onCancel} disabled={busy}>Cancel</Button>
      </div>
    </form>
  );
}
