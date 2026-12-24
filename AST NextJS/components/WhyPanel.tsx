"use client";

import CleaningNotice from "@/components/CleaningNotice";
import { useEffect, useState } from "react";
import { Button, FIELD, Labelled, Problem, Waiting } from "@/components/BiParts";
import { BriefText } from "@/components/BriefPage";
import { useWorkspace, WorkspaceLink } from "@/components/OpenWorkspace";
import { askBi } from "@/lib/askBi";
import type { Period, Series, Why, WhySplit } from "@/lib/bi";
import { figure } from "@/lib/figures";
import { plainError } from "@/lib/plainError";

const signed = (value: number, unit: string) => (value > 0 ? "+" : "") + figure(value, unit);

/** A part as a bar from the middle: to the left it went down, to the right up. The number stands beside it. */
function Bar({ part, most }: { part: number; most: number }) {
  const wide = most > 0 ? (Math.abs(part) / most) * 78 : 0;
  return (
    <svg viewBox="0 0 160 16" aria-hidden className="w-40 h-4 text-accent">
      <line x1={80} x2={80} y1={0} y2={16} className="stroke-border" strokeWidth={1} />
      {wide > 0 && <rect x={part < 0 ? 80 - wide : 80} y={3} width={Math.max(wide, 1)} height={10} rx={Math.min(3, wide / 2)} fill="currentColor" />}
    </svg>
  );
}

export function SplitTable({ split, unit, before, after }: { split: WhySplit; unit: string; before: string; after: string }) {
  if (split.withheld || !split.groups)
    return (
      <p className="text-base text-muted break-words">
        By {split.column}: not shown. {split.withheld}
      </p>
    );
  const parts = split.addsUp;
  const rate = split.groups.some((g) => g.itself !== null);
  const most = Math.max(0, ...split.groups.map((g) => Math.abs(g.part ?? 0)), Math.abs(split.others?.part ?? 0));
  const cell = "px-3 py-1.5 text-right tabular-nums whitespace-nowrap";
  return (
    <div className="flex flex-col gap-2">
      <p className="text-base text-text break-words">{split.sentence}</p>
      <div className="overflow-x-auto border border-border rounded-md">
        <table className="w-full text-sm font-mono text-text">
          <thead className="text-muted">
            <tr>
              <th className="px-3 py-2 font-normal text-left">{split.column}</th>
              <th className="px-3 py-2 font-normal text-right">{before}</th>
              <th className="px-3 py-2 font-normal text-right">{after}</th>
              {parts && <th className="px-3 py-2 font-normal text-right">Part of the change</th>}
              {parts && <th aria-hidden />}
              {rate && <th className="px-3 py-2 font-normal text-right">From the group itself</th>}
              {rate && <th className="px-3 py-2 font-normal text-right">From its size</th>}
            </tr>
          </thead>
          <tbody>
            {split.groups.map((g) => (
              <tr key={g.name} className="border-t border-border">
                <td className="px-3 py-1.5 break-words">
                  {g.name}
                  {g.state !== "both" && <span className="text-muted">{g.state === "new" ? " (new)" : " (ended)"}</span>}
                </td>
                <td className={cell}>{g.state === "new" ? "–" : figure(g.before, unit)}</td>
                <td className={cell}>{g.state === "ended" ? "–" : figure(g.after, unit)}</td>
                {parts && <td className={cell}>{signed(g.part ?? 0, unit)}</td>}
                {parts && (
                  <td className="px-3">
                    <Bar part={g.part ?? 0} most={most} />
                  </td>
                )}
                {rate && <td className={cell}>{g.state === "both" ? signed(g.itself ?? 0, unit) : "–"}</td>}
                {rate && <td className={cell}>{signed(g.size ?? 0, unit)}</td>}
              </tr>
            ))}
            {split.others && (
              <tr className="border-t border-border text-muted">
                <td className="px-3 py-1.5">{split.others.count} others</td>
                <td />
                <td />
                {parts && <td className={cell}>{signed(split.others.part ?? 0, unit)}</td>}
                {parts && (
                  <td className="px-3">
                    <Bar part={split.others.part ?? 0} most={most} />
                  </td>
                )}
                {rate && <td />}
                {rate && <td />}
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}

export function WhyFacts({ why }: { why: Why }) {
  return (
    <div className="flex flex-col gap-5">
      <p className="text-lg text-text break-words">{why.sentence}</p>
      <CleaningNotice found={why.cleaning} />
      <div>
        <h3 className="font-mono text-[13px] text-muted tracking-widest mb-2">IS IT THE DATA?</h3>
        {why.data.length === 0 ? (
          <p className="text-base text-text">Nothing unusual was found in the rows of this period.</p>
        ) : (
          <ul className="list-disc pl-5 text-base text-text">
            {why.data.map((d) => (
              <li key={d.text} className="break-words">{d.text}</li>
            ))}
          </ul>
        )}
      </div>
      <div className="flex flex-col gap-5">
        <h3 className="font-mono text-[13px] text-muted tracking-widest">WHERE IS IT?</h3>
        {why.splits.length === 0 && <p className="text-base text-text">This metric has no columns to split by. Change it and choose some, such as region or product.</p>}
        {why.splits.map((s) => (
          <SplitTable key={s.column} split={s} unit={why.unit} before={why.before.name} after={why.after.name} />
        ))}
      </div>
      <p className="text-base text-muted">{why.note}</p>
    </div>
  );
}

/** "Why did it change?" for one period of a metric. */
export default function WhyPanel({ metricId, period, series, first }: { metricId: string; period: Period; series: Series; first?: string }) {
  const starts = series.values.slice(1).reverse();
  const [start, setStart] = useState(first && starts.some((v) => v.start === first) ? first : (starts[0]?.start ?? ""));
  const [against, setAgainst] = useState("before");
  const [why, setWhy] = useState<Why | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const { mayChange } = useWorkspace();
  const [saving, setSaving] = useState(false);
  const [told, setTold] = useState<{ saved: string; lines: { text: string; ai?: boolean }[]; note: string } | null>(null);

  async function save() {
    setSaving(true);
    setProblem(null);
    try {
      setTold(await askBi<{ saved: string; lines: { text: string; ai?: boolean }[]; note: string }>(`metrics/${metricId}/explain`, "POST", { period, start, against }));
    } catch (err) {
      setProblem(plainError(err));
    } finally {
      setSaving(false);
    }
  }

  useEffect(() => {
    if (!start) return;
    let stale = false;
    setWhy(null);
    setTold(null);
    setProblem(null);
    askBi<{ why: Why }>(`metrics/${metricId}/why?period=${period}&start=${start}&against=${against}`).then(
      (r) => !stale && setWhy(r.why),
      (err) => !stale && setProblem(plainError(err)),
    );
    return () => {
      stale = true;
    };
  }, [metricId, period, start, against]);

  if (!start) return <p className="text-base text-text">There is nothing to compare yet: two finished periods are needed.</p>;
  return (
    <div className="border border-border rounded-lg bg-panel p-5 flex flex-col gap-5">
      <div className="flex flex-wrap items-end gap-4">
        <Labelled label="THE CHANGE IN">
          <select value={start} onChange={(e) => setStart(e.target.value)} className={FIELD}>
            {starts.slice(0, 104).map((v) => (
              <option key={v.start} value={v.start}>
                {v.name}
              </option>
            ))}
          </select>
        </Labelled>
        <Labelled label="AGAINST">
          <select value={against} onChange={(e) => setAgainst(e.target.value)} className={FIELD}>
            <option value="before">the {period} before</option>
            <option value="year">the same {period} last year</option>
          </select>
        </Labelled>
      </div>
      <Problem>{problem}</Problem>
      {!why && !problem && <Waiting>Computing...</Waiting>}
      {told && (
        <div className="flex flex-col gap-3">
          <BriefText lines={told.lines} />
          {told.note && <p className="text-sm text-muted">{told.note}</p>}
          <p role="status" className="text-base text-text">
            ✓ Saved.{" "}
            <WorkspaceLink href={`/history/result/${told.saved}`} className="text-accent hover:underline">
              Open it in your History
            </WorkspaceLink>
          </p>
        </div>
      )}
      {why && <WhyFacts why={why} />}
      {why && mayChange && !told && (
        <Button disabled={saving} onClick={() => void save()} className="self-start">
          {saving ? "Writing..." : "Save this with a short text"}
        </Button>
      )}
    </div>
  );
}
