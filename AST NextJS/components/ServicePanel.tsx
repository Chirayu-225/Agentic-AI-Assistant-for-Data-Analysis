"use client";

import { useEffect, useState, type ReactNode } from "react";
import { ask } from "@/lib/ask";
import { plainError } from "@/lib/plainError";
import { JOB_NAMES, size, typedLimit, type ProviderState, type ServiceChange, type ServiceJob, type ServiceJobs, type ServiceNow, type ServicePart, type ServicePeople, type ServicePerson } from "@/lib/service";

const small = "font-mono text-[13px] text-muted tracking-widest mb-3";
const cell = "py-2 pr-5 text-left whitespace-nowrap";
const box = "border border-border rounded-lg bg-panel p-6";
const when = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
const day = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", timeZone: "UTC" });
const time = (at: string | null) => (at ? when.format(new Date(at)) : "—");

/** What several processes say about one provider: the worst counts. */
export function providerWords(states: ProviderState[]): string {
  if (states.length === 0) return "not known: no process is running";
  if (states.every((s) => s === "none")) return "not set up";
  if (states.includes("open")) return "not answering, left out for a while";
  return states.includes("half_open") ? "being tried again" : "fine";
}

function Table({ head, children }: { head: string[]; children: ReactNode }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full font-mono text-sm text-text">
        <thead>
          <tr className="border-b border-border text-muted">
            {head.map((h) => (
              <th key={h} className={`${cell} font-normal`}>
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-border">{children}</tbody>
      </table>
    </div>
  );
}

export function NowView({ now }: { now: ServiceNow }) {
  const of = (kind: string) => now.processes.filter((p) => p.kind === kind);
  const today = now.days.find((d) => d.day === new Date(now.checkedAt).toISOString().slice(0, 10));
  const facts: [string, string][] = [
    ["Backends running", String(of("backend").length)],
    ["Workers running", of("worker").length ? String(of("worker").length) : "none: documents and reports wait"],
    ["Main AI provider", providerWords(now.processes.map((p) => p.main))],
    ["Backup AI provider", providerWords(now.processes.map((p) => p.backup))],
    ["AI calls today, everybody", `${today?.aiCalls ?? 0}${now.cap ? ` of ${now.cap}` : ""}`],
    ["Database", size(now.databaseBytes)],
    ["Files of all users", size(now.filesBytes)],
    ["Free on this disk", size(now.freeBytes)],
    ["Audit chain", now.auditFine ? `intact, ${now.auditEntries.toLocaleString("en-GB")} entries` : "BROKEN. Run the audit check on the machine"],
  ];
  return (
    <section className={box}>
      <p className={small}>NOW</p>
      <dl className="grid grid-cols-1 sm:grid-cols-2 gap-x-8 gap-y-2">
        {facts.map(([name, value]) => (
          <div key={name} className="flex justify-between gap-4 border-b border-border/50 py-1.5">
            <dt className="text-muted text-base">{name}</dt>
            <dd className={`font-mono text-sm text-right ${value.startsWith("BROKEN") || value.startsWith("none:") || value.startsWith("not answering") ? "text-danger-soft" : "text-text"}`}>{value}</dd>
          </div>
        ))}
      </dl>
      <p className="text-muted text-sm mt-3">The audit chain and the files were last looked at {time(now.checkedAt)}.</p>
    </section>
  );
}

export function DaysView({ now }: { now: ServiceNow }) {
  return (
    <section className={box}>
      <p className={small}>THE LAST 30 DAYS</p>
      {now.days.length === 0 ? (
        <p className="text-text text-base">Nothing was counted yet.</p>
      ) : (
        <Table head={["Day (UTC)", "AI calls", "By the backup", "Questions", "Went wrong", "Refused", "Jobs", "Jobs failed", "Average wait"]}>
          {now.days.map((d) => (
            <tr key={d.day}>
              <td className={cell}>{day.format(new Date(d.day))}</td>
              {[d.aiCalls, d.backup, d.questions, d.failures, d.refused, d.jobs, d.jobsFailed].map((n, i) => (
                <td key={i} className={cell}>
                  {n.toLocaleString("en-GB")}
                </td>
              ))}
              <td className={cell}>{d.waitSeconds === null ? "—" : `${d.waitSeconds} s`}</td>
            </tr>
          ))}
        </Table>
      )}
      <p className="text-muted text-sm mt-3">Refused: too many requests at once, or a daily limit was reached. Average wait: how long a job waited before it was started.</p>
    </section>
  );
}

export function PersonRow({ person: p, children }: { person: ServicePerson; children?: ReactNode }) {
  return (
    <tr>
      <td className={cell}>
        {p.email}
        {p.admin && <span className="text-muted"> (administrator)</span>}
        {p.paused && <span className="text-danger-soft"> (paused)</span>}
      </td>
      <td className={cell}>{time(p.lastSeen)}</td>
      <td className={cell}>
        {p.aiCalls} of {p.limit ?? "no limit"}
        {p.ownLimit && <span className="text-muted"> (set for this person)</span>}
      </td>
      <td className={cell}>{p.items.toLocaleString("en-GB")}</td>
      <td className={cell}>{size(p.bytes)}</td>
      {children}
    </tr>
  );
}

export function JobRows({ jobs }: { jobs: ServiceJob[] }) {
  return (
    <Table head={["Kind", "State", "Added", "Started", "Ended"]}>
      {jobs.map((j, i) => (
        <tr key={i}>
          <td className={cell}>{JOB_NAMES[j.kind] ?? "Other"}</td>
          <td className={cell}>
            {j.status}
            {j.attempt > 1 && <span className="text-muted"> (try {j.attempt})</span>}
          </td>
          <td className={cell}>{time(j.createdAt)}</td>
          <td className={cell}>{time(j.startedAt)}</td>
          <td className={cell}>{time(j.endedAt)}</td>
        </tr>
      ))}
    </Table>
  );
}

/** The two actions. A pause is asked for twice, because it stops what the person is doing. */
export function PersonActions({ person: p, change, busy }: { person: ServicePerson; change: (c: ServiceChange) => void; busy: boolean }) {
  const [open, setOpen] = useState<"" | "limit" | "pause">("");
  const [typed, setTyped] = useState(p.ownLimit ? String(p.limit) : "");
  const limit = typedLimit(typed);
  const button = "px-2.5 py-1 rounded-md border border-border text-accent text-sm disabled:opacity-40";
  const send = (c: ServiceChange) => {
    setOpen("");
    change(c);
  };
  if (open === "limit")
    return (
      <span className="flex flex-wrap items-center gap-2">
        <input
          aria-label={`AI calls a day for ${p.email}. Empty for the usual limit`}
          inputMode="numeric"
          placeholder="usual"
          value={typed}
          onChange={(e) => setTyped(e.target.value)}
          className="w-24 rounded-md border border-border bg-canvas px-2 py-1 text-text"
        />
        <button type="button" disabled={busy || limit === undefined} onClick={() => limit !== undefined && send({ change: "limit", person: p.id, limit })} className={button}>
          Save
        </button>
        <button type="button" onClick={() => setOpen("")} className={button}>
          Cancel
        </button>
      </span>
    );
  if (open === "pause")
    return (
      <span className="flex flex-wrap items-center gap-2">
        <span className="basis-full">Stop everything they are doing here? Nothing is deleted.</span>
        <button type="button" disabled={busy} onClick={() => send({ change: "pause", person: p.id, paused: true })} className={button}>
          Yes, pause
        </button>
        <button type="button" onClick={() => setOpen("")} className={button}>
          Cancel
        </button>
      </span>
    );
  return (
    <span className="flex flex-wrap items-center gap-2">
      <button type="button" disabled={busy} onClick={() => setOpen("limit")} className={button}>
        Change limit
      </button>
      {p.paused ? (
        <button type="button" disabled={busy} onClick={() => send({ change: "pause", person: p.id, paused: false })} className={button}>
          Resume
        </button>
      ) : (
        <button type="button" disabled={busy} onClick={() => setOpen("pause")} className={button}>
          Pause
        </button>
      )}
    </span>
  );
}

async function load<T extends { success: boolean; error?: string }>(part: ServicePart, query = ""): Promise<T> {
  const res = await ask(`/api/service/${part}${query}`, { cache: "no-store" });
  const data = (await res.json()) as T;
  if (!res.ok || !data.success) throw new Error(data.error ?? "The figures could not be loaded. Please try again.");
  return data;
}

export default function ServicePanel() {
  const [now, setNow] = useState<ServiceNow | null>(null);
  const [jobs, setJobs] = useState<ServiceJob[] | null>(null);
  const [people, setPeople] = useState<ServicePeople | null>(null);
  const [typed, setTyped] = useState("");
  const [page, setPage] = useState(1);
  const [again, setAgain] = useState(0);
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let stale = false;
    setProblem(null);
    Promise.all([load<ServiceNow>("service"), load<ServiceJobs>("jobs")]).then(
      ([n, j]) => {
        if (stale) return;
        setNow(n);
        setJobs(j.items);
      },
      (err) => !stale && setProblem(plainError(err)),
    );
    return () => {
      stale = true;
    };
  }, [again]);

  useEffect(() => {
    let stale = false;
    const search = typed.trim();
    const timer = setTimeout(() => {
      load<ServicePeople>("people", `?${new URLSearchParams({ search, page: String(page) })}`).then(
        (p) => !stale && setPeople(p),
        (err) => !stale && setProblem(plainError(err)),
      );
    }, search ? 250 : 0);
    return () => {
      stale = true;
      clearTimeout(timer);
    };
  }, [typed, page, again]);

  async function change(c: ServiceChange) {
    setBusy(true);
    setProblem(null);
    try {
      const res = await ask("/api/service/people", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(c) });
      const data = (await res.json()) as { success: boolean; error?: string };
      if (!res.ok || !data.success) throw new Error(data.error ?? "This could not be changed. Please try again.");
      setAgain((n) => n + 1);
    } catch (err) {
      setProblem(plainError(err));
    } finally {
      setBusy(false);
    }
  }

  const step = "px-3 py-1.5 rounded-md border border-border text-accent font-mono text-sm disabled:opacity-40";
  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap items-center gap-4">
        <p className="min-w-0 flex-1 basis-80 text-text text-base">
          Totals of the whole service. This page never shows file names, questions, answers, contents or the names of teams.
        </p>
        <button type="button" onClick={() => setAgain((n) => n + 1)} className={step}>
          Look again
        </button>
      </div>
      {problem && (
        <p role="alert" className="border border-danger-border bg-danger-bg/30 rounded-lg p-4 text-danger-soft text-base">
          {problem}
        </p>
      )}
      {now ? (
        <>
          <NowView now={now} />
          <DaysView now={now} />
        </>
      ) : (
        !problem && <p className="font-mono text-base text-accent animate-pulse">▸ Loading the figures...</p>
      )}
      <section className={box}>
        <p className={small}>PEOPLE</p>
        <input
          type="search"
          aria-label="Search by email address"
          value={typed}
          onChange={(e) => {
            setTyped(e.target.value);
            setPage(1);
          }}
          maxLength={200}
          placeholder="name@example.com"
          className="w-full max-w-md mb-4 rounded-md border border-border bg-canvas px-3 py-2 font-mono text-base text-text placeholder:text-muted/60 focus:outline-none focus:border-accent"
        />
        {people && people.items.length === 0 && <p className="text-text text-base">Nobody has an address like that.</p>}
        {people && people.items.length > 0 && (
          <Table head={["Email", "Last seen", "AI calls today", "Items added", "Personal files", "Change"]}>
            {people.items.map((p) => (
              <PersonRow key={p.id} person={p}>
                <td className="py-2 text-left">
                  <PersonActions person={p} change={change} busy={busy} />
                </td>
              </PersonRow>
            ))}
          </Table>
        )}
        {people && people.pages > 1 && (
          <div className="flex items-center gap-4 mt-4 font-mono text-sm text-muted">
            <button type="button" disabled={page <= 1} onClick={() => setPage((n) => n - 1)} className={step}>
              Previous
            </button>
            Page {people.page} of {people.pages}
            <button type="button" disabled={page >= people.pages} onClick={() => setPage((n) => n + 1)} className={step}>
              Next
            </button>
          </div>
        )}
      </section>
      <section className={box}>
        <p className={small}>JOBS</p>
        {jobs && (jobs.length ? <JobRows jobs={jobs} /> : <p className="text-text text-base">There are no jobs.</p>)}
      </section>
    </div>
  );
}
