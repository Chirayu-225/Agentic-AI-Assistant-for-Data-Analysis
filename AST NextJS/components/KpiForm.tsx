"use client";

import { useState } from "react";
import { Button, FIELD, Labelled, Problem } from "@/components/BiParts";
import { askBi } from "@/lib/askBi";
import { PERIODS, type Kpi, type Period } from "@/lib/bi";
import { fromKpi, NEW_KPI, toKpi, type KpiFormState } from "@/lib/kpiForm";
import { plainError } from "@/lib/plainError";

const small = `${FIELD} w-32`;

/** Starts to watch a metric, or changes how it is watched. */
export default function KpiForm({ metricId, kpi, onSaved, onCancel }: { metricId: string; kpi?: Kpi; onSaved: () => void; onCancel: () => void }) {
  const [period, setPeriod] = useState<Period>(kpi?.period ?? "week");
  const [form, setForm] = useState<KpiFormState>(kpi ? fromKpi(kpi.target, kpi.rules) : NEW_KPI);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const edit = (change: Partial<KpiFormState>) => setForm((now) => ({ ...now, ...change }));

  async function save() {
    setBusy(true);
    setProblem(null);
    try {
      const body = toKpi(form);
      await (kpi ? askBi(`kpis/${kpi.id}`, "PATCH", body) : askBi("kpis", "POST", { ...body, metricId, period }));
      onSaved();
    } catch (err) {
      setProblem(plainError(err));
      setBusy(false);
    }
  }

  return (
    <form
      className="border border-border rounded-lg bg-panel p-5 flex flex-col gap-5"
      onSubmit={(e) => {
        e.preventDefault();
        void save();
      }}
    >
      <div className="flex flex-wrap items-end gap-4">
        {!kpi && (
          <Labelled label="LOOK AT EVERY">
            <select value={period} onChange={(e) => setPeriod(e.target.value as Period)} className={FIELD}>
              {PERIODS.map((p) => (
                <option key={p}>{p}</option>
              ))}
            </select>
          </Labelled>
        )}
        <Labelled label="TARGET (OPTIONAL)">
          <input inputMode="decimal" value={form.target} onChange={(e) => edit({ target: e.target.value })} className={small} />
        </Labelled>
      </div>
      <fieldset className="flex flex-col gap-4">
        <legend className="font-mono text-[13px] text-muted tracking-widest mb-3">GIVE AN ALERT WHEN IT</legend>
        <div className="flex flex-wrap items-end gap-4">
          <Labelled label="IS BELOW">
            <input inputMode="decimal" value={form.below} onChange={(e) => edit({ below: e.target.value })} className={small} />
          </Labelled>
          <Labelled label="IS ABOVE">
            <input inputMode="decimal" value={form.above} onChange={(e) => edit({ above: e.target.value })} className={small} />
          </Labelled>
        </div>
        <div className="flex flex-wrap items-end gap-4">
          <Labelled label="CHANGES BY MORE THAN (%)">
            <input inputMode="decimal" value={form.percent} onChange={(e) => edit({ percent: e.target.value })} className={small} />
          </Labelled>
          <Labelled label="DIRECTION">
            <select value={form.direction} onChange={(e) => edit({ direction: e.target.value })} className={FIELD}>
              <option value="both">up or down</option>
              <option value="down">down</option>
              <option value="up">up</option>
            </select>
          </Labelled>
          <Labelled label="AGAINST">
            <select value={form.against} onChange={(e) => edit({ against: e.target.value })} className={FIELD}>
              <option value="before">the period before</option>
              <option value="year">the same period last year</option>
            </select>
          </Labelled>
        </div>
        <label className="inline-flex items-center gap-2 text-base text-text">
          <input type="checkbox" checked={form.unusual} onChange={(e) => edit({ unusual: e.target.checked })} />
          is far outside of what it was in the last 12 periods
        </label>
      </fieldset>
      <Problem>{problem}</Problem>
      <div className="flex gap-3">
        <Button type="submit" disabled={busy}>{busy ? "Saving..." : "Save"}</Button>
        <Button onClick={onCancel} disabled={busy}>Cancel</Button>
      </div>
    </form>
  );
}
