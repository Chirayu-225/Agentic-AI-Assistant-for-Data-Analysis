"use client";

import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { Button, Problem, Section, Waiting } from "@/components/BiParts";
import CleaningNotice from "@/components/CleaningNotice";
import DeleteDialog, { DeleteButton } from "@/components/DeleteDialog";
import KpiForm from "@/components/KpiForm";
import MetricForm from "@/components/MetricForm";
import { useWorkspace, WorkspaceLink } from "@/components/OpenWorkspace";
import PinTo from "@/components/PinTo";
import SeriesChart from "@/components/SeriesChart";
import WhyPanel from "@/components/WhyPanel";
import { askBi } from "@/lib/askBi";
import { dayWords, PERIODS, type Metric, type Outlook, type Period, type Series } from "@/lib/bi";
import type { OpenPoints } from "@/lib/openPoints";
import { change, figure } from "@/lib/figures";
import { plainError } from "@/lib/plainError";
import { inWorkspace } from "@/lib/workspaceAddress";

export interface OneMetric {
  metric: Metric;
  series: Series;
  cleaning?: OpenPoints[];
  versions: { version: number; sentence: string; at: string }[];
}

const plural = (n: number, one: string, many: string) => `${n.toLocaleString("en-US")} ${n === 1 ? one : many}`;

/** The values of one metric, with everything that has to be said about them. */
export function MetricValues({ shown, outlook }: { shown: OneMetric; outlook?: Outlook | null }) {
  const { metric, series } = shown;
  const values = series.values;
  const now = values[values.length - 1];
  const before = values[values.length - 2];
  return (
    <div className="border border-border rounded-lg bg-panel p-5 flex flex-col gap-4">
      {series.problem && <Problem>{series.problem}</Problem>}
      {!series.problem && !now && <p className="text-base text-text">No {series.period} is finished in this data yet. It is complete up to {dayWords(series.completeTo)}.</p>}
      {now && (
        <div>
          <p className="font-mono text-3xl text-text">{figure(now.value, metric.unit)}</p>
          <p className="text-base text-muted mt-1">
            {now.name}, from {plural(now.rows, "row", "rows")}
            {before && change(before.value, now.value, metric.unit) && `. ${change(before.value, now.value, metric.unit)} against ${before.name} (${figure(before.value, metric.unit)})`}.
          </p>
        </div>
      )}
      <CleaningNotice found={shown.cleaning} />
      {values.length > 0 && <SeriesChart points={[...values, ...(outlook?.steps ?? []).map((s) => ({ ...s, expected: true }))]} unit={metric.unit} title={metric.name} />}
      {outlook && (
        <p className="text-base text-text break-words">
          {outlook.why ? `No forecast. ${outlook.why}` : `${outlook.sentence} ${outlook.assumes} The range holds about 8 of 10 values.`}
        </p>
      )}
      <p className="text-sm text-muted">
        Complete up to {dayWords(series.completeTo)}. Computed twice, in two ways that agree.
        {series.withoutDate > 0 && ` ${plural(series.withoutDate, "row has no date and is", "rows have no date and are")} in no ${series.period}.`}
        {series.openRows > 0 && ` ${plural(series.openRows, "row belongs", "rows belong")} to a ${series.period} that is not finished, and ${series.openRows === 1 ? "is" : "are"} not shown.`}
      </p>
    </div>
  );
}

export default function MetricPage({ id }: { id: string }) {
  const router = useRouter();
  const workspace = useWorkspace();
  const [period, setPeriod] = useState<Period>("week");
  const [shown, setShown] = useState<OneMetric | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const [watching, setWatching] = useState(false);
  const [why, setWhy] = useState(false);
  const [outlook, setOutlook] = useState<Outlook | null>(null);
  const [deleting, setDeleting] = useState(false);

  const read = useCallback(async () => {
    try {
      setShown(await askBi<OneMetric>(`metrics/${id}?period=${period}`));
      setProblem(null);
    } catch (err) {
      setProblem(plainError(err));
    }
  }, [id, period]);
  useEffect(() => {
    setOutlook(null);
    void read();
  }, [read]);

  async function look() {
    if (outlook) return setOutlook(null);
    try {
      setOutlook((await askBi<{ forecast: Outlook }>(`metrics/${id}/forecast?period=${period}`)).forecast);
    } catch (err) {
      setProblem(plainError(err));
    }
  }

  return (
    <div className="flex flex-col gap-6">
      <WorkspaceLink href="/metrics" className="font-mono text-sm text-accent hover:underline self-start">← All metrics</WorkspaceLink>
      <Problem>{problem}</Problem>
      {!shown && !problem && <Waiting>Computing...</Waiting>}
      {shown && (
        <>
          <div className="flex flex-wrap items-start justify-between gap-4">
            <div className="min-w-0 flex-1 basis-72">
              <h2 className="text-2xl text-text break-words">{shown.metric.name}</h2>
              {shown.metric.description && <p className="text-base text-text mt-1 break-words">{shown.metric.description}</p>}
              <p className="text-base text-muted mt-1 break-words">{shown.metric.sentence}</p>
              <p className="font-mono text-[13px] text-muted mt-1 break-words">Regular table: {shown.metric.feed}</p>
            </div>
            {workspace.mayChange && (
              <div className="flex gap-3">
                <Button onClick={() => setWatching((w) => !w)}>Watch this figure</Button>
                <Button onClick={() => setEditing((e) => !e)}>Change</Button>
                <DeleteButton name={shown.metric.name} onClick={() => setDeleting(true)} />
              </div>
            )}
          </div>
          {watching && <KpiForm metricId={id} onCancel={() => setWatching(false)} onSaved={() => router.push(inWorkspace(workspace.id, "/monitor"))} />}
          {editing && <MetricForm key={shown.metric.version} feeds={[]} metric={shown.metric} onCancel={() => setEditing(false)} onSaved={() => (setEditing(false), void read())} />}
          <div role="group" aria-label="Period" className="flex gap-2">
            {PERIODS.map((p) => (
              <Button key={p} aria-pressed={period === p} onClick={() => setPeriod(p)} className={period === p ? "!border-accent" : ""}>
                {p === "day" ? "Days" : p === "week" ? "Weeks" : "Months"}
              </Button>
            ))}
          </div>
          <MetricValues shown={shown} outlook={outlook} />
          {shown.series.values.length > 0 && !shown.series.problem && (
            <div className="flex flex-wrap gap-3">
              <Button aria-expanded={why} onClick={() => setWhy((w) => !w)}>Why did it change?</Button>
              <Button aria-pressed={!!outlook} onClick={() => void look()}>{outlook ? "Hide the forecast" : "Show a forecast"}</Button>
              <PinTo key={`${period} ${!!outlook}`} what="metric" id={id} period={shown.series.period} forecast={!!outlook?.steps} />
            </div>
          )}
          {why && !shown.series.problem && <WhyPanel key={`${period} ${shown.series.period} ${shown.metric.version}`} metricId={id} period={shown.series.period} series={shown.series} />}
          {shown.versions.length > 1 && (
            <Section title="EARLIER DEFINITIONS">
              <ul className="border border-border rounded-lg bg-panel divide-y divide-border">
                {shown.versions.map((v) => (
                  <li key={v.version} className="px-5 py-3 text-base text-text break-words">
                    <span className="font-mono text-sm text-muted">Version {v.version}, {dayWords(v.at)}: </span>
                    {v.sentence}
                  </li>
                ))}
              </ul>
            </Section>
          )}
        </>
      )}
      {deleting && shown && (
        <DeleteDialog item={{ kind: "metrics", id, name: shown.metric.name }} onClose={() => setDeleting(false)} onDeleted={() => router.push(inWorkspace(workspace.id, "/metrics"))} />
      )}
    </div>
  );
}
