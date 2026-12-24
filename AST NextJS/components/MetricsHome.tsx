"use client";

import CleaningNotice from "@/components/CleaningNotice";
import { useCallback, useEffect, useState } from "react";
import { Button, Note, Problem, Section, Waiting } from "@/components/BiParts";
import Investigate from "@/components/Investigate";
import MetricForm from "@/components/MetricForm";
import MetricWords from "@/components/MetricWords";
import { useWorkspace, WorkspaceLink } from "@/components/OpenWorkspace";
import RegularTables from "@/components/RegularTables";
import { askBi } from "@/lib/askBi";
import type { Feed, Metric, Series, WrittenMetric } from "@/lib/bi";
import { change, figure } from "@/lib/figures";
import { plainError } from "@/lib/plainError";

export type ListedMetric = Metric & { last: Series | null };

export function MetricRows({ metrics }: { metrics: ListedMetric[] }) {
  return (
    <ul className="border border-border rounded-lg bg-panel divide-y divide-border">
      {metrics.map((m) => {
        const values = m.last?.values ?? [];
        const now = values[values.length - 1];
        const before = values[values.length - 2];
        return (
          <li key={m.id} className="flex flex-wrap items-center gap-x-6 gap-y-2 px-5 py-4">
            <div className="min-w-0 flex-1 basis-64">
              <WorkspaceLink href={`/metrics/${m.id}`} className="font-mono text-base text-accent hover:underline break-words">
                {m.name}
              </WorkspaceLink>
              <p className="text-sm text-muted mt-1 break-words">{m.sentence}</p>
              <p className="font-mono text-[13px] text-muted mt-1 break-words">{m.feed}</p>
            </div>
            <div className="text-right">
              <p className="font-mono text-xl text-text">{now ? figure(now.value, m.unit) : m.last ? "no finished week" : "computed when opened"}</p>
              {now && (
                <p className="font-mono text-[13px] text-muted">
                  {now.name}
                  {before && change(before.value, now.value, m.unit) && ` · ${change(before.value, now.value, m.unit)}`}
                </p>
              )}
              {m.last?.problem && <p className="text-sm text-danger-soft max-w-xs">{m.last.problem}</p>}
            </div>
            <div className="basis-full"><CleaningNotice found={m.cleaning} /></div>
          </li>
        );
      })}
    </ul>
  );
}

export default function MetricsHome() {
  const { mayChange } = useWorkspace();
  const [metrics, setMetrics] = useState<ListedMetric[] | null>(null);
  const [feeds, setFeeds] = useState<Feed[]>([]);
  const [defining, setDefining] = useState<{ given?: { feedId: string } & WrittenMetric } | null>(null);
  const [problem, setProblem] = useState<string | null>(null);

  const read = useCallback(async () => {
    try {
      const [m, f] = await Promise.all([askBi<{ metrics: ListedMetric[] }>("metrics"), askBi<{ feeds: Feed[] }>("feeds")]);
      setMetrics(m.metrics);
      setFeeds(f.feeds);
      setProblem(null);
    } catch (err) {
      setProblem(plainError(err));
    }
  }, []);
  useEffect(() => void read(), [read]);
  useEffect(() => {
    // "Turn into a metric" on a saved answer: its calculation, filled into the form. Nothing is saved until somebody does.
    const from = new URLSearchParams(window.location.search).get("from");
    if (!from) return;
    window.history.replaceState(null, "", window.location.pathname);
    askBi<{ feedId: string; written: WrittenMetric }>("metrics/from-answer", "POST", { answerId: from }).then(
      (r) => setDefining({ given: { feedId: r.feedId, ...r.written } }),
      (err) => setProblem(plainError(err)),
    );
  }, []);
  const ready = feeds.some((f) => f.current);

  return (
    <div className="flex flex-col gap-10">
      <Section title="METRICS" aside={mayChange && ready && !defining && <Button onClick={() => setDefining({})}>Define a metric</Button>}>
        <Problem>{problem}</Problem>
        {mayChange && ready && !defining && <MetricWords feeds={feeds} onOpen={(feedId, w) => setDefining({ given: { feedId, ...w } })} />}
        {defining?.given?.note && <Note>{defining.given.note}</Note>}
        {defining && <MetricForm feeds={feeds} given={defining.given} onCancel={() => setDefining(null)} onSaved={() => (setDefining(null), void read())} />}
        {!metrics && !problem && <Waiting>Loading your metrics...</Waiting>}
        {metrics?.length === 0 && !defining && <Note>A metric is a calculation with a name, such as Net revenue. {ready ? "It is computed by code, twice, and never by the AI." : "It needs a regular table first."}</Note>}
        {metrics && metrics.length > 0 && <MetricRows metrics={metrics} />}
      </Section>
      {mayChange && metrics && metrics.length > 0 && (
        <Section title="INVESTIGATE">
          <Investigate />
        </Section>
      )}
      <RegularTables onChanged={read} />
    </div>
  );
}
