"use client";

import CleaningNotice from "@/components/CleaningNotice";
import { useCallback, useEffect, useState } from "react";
import { AlertRow } from "@/components/Alerts";
import { ALERTS_CHANGED } from "@/components/AlertsBadge";
import { Button, Note, Problem, Section, Waiting } from "@/components/BiParts";
import DeleteDialog from "@/components/DeleteDialog";
import KpiForm from "@/components/KpiForm";
import { useWorkspace, WorkspaceLink } from "@/components/OpenWorkspace";
import SmallLine from "@/components/SmallLine";
import { askBi } from "@/lib/askBi";
import type { Alert, Kpi } from "@/lib/bi";
import { change, figure } from "@/lib/figures";
import { onTarget } from "@/lib/kpiForm";
import { plainError } from "@/lib/plainError";

/** One watched figure: its value, what it was before, its target, and what its rules cannot say. */
export function KpiCard({ kpi, onChange, onStop }: { kpi: Kpi; onChange?: () => void; onStop?: () => void }) {
  const { metric } = kpi;
  const values = kpi.last?.values ?? [];
  const now = values[values.length - 1];
  const before = values[values.length - 2];
  const target = onTarget(now?.value, kpi.target, metric.better);
  const active = kpi.rules.filter((r) => r.enabled);
  return (
    <li className="border border-border rounded-lg bg-panel p-5 flex flex-col gap-2">
      <WorkspaceLink href={`/metrics/${metric.id}`} className="font-mono text-base text-accent hover:underline break-words">
        {metric.name}
      </WorkspaceLink>
      <div className="flex flex-wrap items-end justify-between gap-3">
        <p className="font-mono text-3xl text-text">{now ? figure(now.value, metric.unit) : "—"}</p>
        <SmallLine values={values.map((v) => v.value)} target={kpi.target} />
      </div>
      {kpi.last?.problem && <p className="text-sm text-danger-soft">{kpi.last.problem}</p>}
      <CleaningNotice found={kpi.cleaning} />
      {!kpi.last && <p className="text-sm text-muted">Not computed yet.</p>}
      {kpi.last && !kpi.last.problem && !now && <p className="text-sm text-muted">No {kpi.period} is finished in this data yet.</p>}
      {now && (
        <p className="text-sm text-muted">
          {now.name}
          {before && change(before.value, now.value, metric.unit) && `, ${change(before.value, now.value, metric.unit)} against ${before.name}`}
        </p>
      )}
      {kpi.target !== null && (
        <p className="text-sm text-text">
          Target {figure(kpi.target, metric.unit)}
          {target && <span className={target === "met" ? "text-accent" : "text-danger-soft"}>{target === "met" ? " ✓ met" : " ✕ not met"}</span>}
        </p>
      )}
      {active.length === 0 && <p className="text-sm text-muted">No rule gives an alert for it.</p>}
      {active.filter((r) => r.why).map((r) => (
        <p key={r.kind} className="text-sm text-muted">
          {r.kind === "unusual" ? "Unusual values" : r.kind === "change" ? "Changes" : "Limits"} cannot be watched now: {r.why}
        </p>
      ))}
      {onChange && onStop && (
        <div className="flex gap-3 mt-1">
          <Button onClick={onChange} aria-label={`Change how ${metric.name} is watched`}>Change</Button>
          <Button danger onClick={onStop} aria-label={`Stop watching ${metric.name}`}>Stop watching</Button>
        </div>
      )}
    </li>
  );
}

export default function MonitorHome() {
  const { mayChange } = useWorkspace();
  const [kpis, setKpis] = useState<Kpi[] | null>(null);
  const [checking, setChecking] = useState(false);
  const [alerts, setAlerts] = useState<Alert[]>([]);
  const [all, setAll] = useState(false);
  const [editing, setEditing] = useState<string | null>(null);
  const [stopping, setStopping] = useState<Kpi | null>(null);
  const [problem, setProblem] = useState<string | null>(null);

  const read = useCallback(async () => {
    try {
      const [k, a] = await Promise.all([askBi<{ kpis: Kpi[]; checking: boolean }>("kpis"), askBi<{ alerts: Alert[] }>(`alerts?state=${all ? "all" : "open"}`)]);
      setKpis(k.kpis);
      setChecking(k.checking);
      setAlerts(a.alerts);
      setProblem(null);
      window.dispatchEvent(new Event(ALERTS_CHANGED));
    } catch (err) {
      setChecking(false);
      setProblem(plainError(err));
    }
  }, [all]);
  useEffect(() => void read(), [read]);
  useEffect(() => {
    if (!checking) return;
    const timer = setInterval(() => void read(), 3000);
    return () => clearInterval(timer);
  }, [checking, read]);

  return (
    <div className="flex flex-col gap-10">
      <Problem>{problem}</Problem>
      {!kpis && !problem && <Waiting>Loading...</Waiting>}
      {checking && <Waiting>New values are being computed...</Waiting>}
      {kpis && (
        <Section title={all ? "ALL ALERTS" : "OPEN ALERTS"} aside={<Button onClick={() => setAll((a) => !a)}>{all ? "Only open ones" : "Show all"}</Button>}>
          {alerts.length === 0 ? (
            <Note>{all ? "There were no alerts yet." : "No open alerts."}</Note>
          ) : (
            <ul className="border border-border rounded-lg bg-panel divide-y divide-border">
              {alerts.map((a) => (
                <AlertRow key={a.id + a.state} alert={a} metricId={kpis.find((k) => k.id === a.kpiId)?.metric.id} onChanged={read} />
              ))}
            </ul>
          )}
        </Section>
      )}
      {kpis && (
        <Section title="WATCHED FIGURES">
          {kpis.length === 0 && (
            <Note>
              Nothing is watched yet. Open one of your{" "}
              <WorkspaceLink href="/metrics" className="text-accent hover:underline">
                metrics
              </WorkspaceLink>{" "}
              and choose “Watch this figure”.
            </Note>
          )}
          <ul className="grid gap-4 sm:grid-cols-2">
            {kpis.map((k) =>
              editing === k.id ? (
                <li key={k.id} className="sm:col-span-2">
                  <KpiForm metricId={k.metric.id} kpi={k} onCancel={() => setEditing(null)} onSaved={() => (setEditing(null), void read())} />
                </li>
              ) : (
                <KpiCard key={k.id} kpi={k} {...(mayChange ? { onChange: () => setEditing(k.id), onStop: () => setStopping(k) } : {})} />
              ),
            )}
          </ul>
        </Section>
      )}
      {stopping && <DeleteDialog item={{ kind: "kpis", id: stopping.id, name: stopping.metric.name }} onClose={() => setStopping(null)} onDeleted={() => (setStopping(null), void read())} />}
    </div>
  );
}
