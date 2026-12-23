"use client";

import { useCallback, useEffect, useState } from "react";
import { Button, FIELD, Labelled, Note, Problem, Section, Waiting } from "@/components/BiParts";
import { useWorkspace, WorkspaceLink } from "@/components/OpenWorkspace";
import { askBi } from "@/lib/askBi";
import { dayWords, momentWords, type BriefList, type BriefRow, type BriefState } from "@/lib/bi";
import { plainError } from "@/lib/plainError";

const DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
export const STATE: Record<BriefState, string> = {
  draft: "◷ Draft, waits for approval",
  approved: "✓ Approved",
  rejected: "✕ Rejected",
  expired: "◌ Ended, nobody approved it",
  replaced: "↻ Replaced by a newer revision",
};

export function BriefRows({ briefs }: { briefs: BriefRow[] }) {
  return (
    <ul className="border border-border rounded-lg bg-panel divide-y divide-border">
      {briefs.map((b) => (
        <li key={b.id} className="flex flex-wrap items-center gap-x-6 gap-y-1 px-5 py-4">
          <WorkspaceLink href={`/briefs/${b.id}`} className="font-mono text-base text-accent hover:underline flex-1 basis-52">
            {b.name}, revision {b.revision}
          </WorkspaceLink>
          <span className="text-sm text-text">{STATE[b.state]}</span>
          <span className="font-mono text-[13px] text-muted">
            {b.decidedAt ? `${momentWords(b.decidedAt)}${b.decidedBy ? `, ${b.decidedBy}` : ""}` : `made ${momentWords(b.madeAt)}`}
          </span>
        </li>
      ))}
    </ul>
  );
}

/** What stands between the last week and its brief. */
export function WeekNote({ list, mayChange }: { list: BriefList; mayChange: boolean }) {
  const { week, briefs, making } = list;
  if (making) return <Waiting>A draft is being made...</Waiting>;
  if (briefs.some((b) => b.week === week.start) || !mayChange) return null;
  if (!week.watched)
    return (
      <Note>
        The brief is about the watched figures. Watch a figure first, on the{" "}
        <WorkspaceLink href="/monitor" className="text-accent hover:underline">
          Monitor page
        </WorkspaceLink>
        .
      </Note>
    );
  if (!week.missing.length) return <Note>There is no brief for the {week.name} yet.</Note>;
  return (
    <Note>
      There is no draft for the {week.name}, because its data is not complete:{" "}
      {week.missing.map((m) => `${m.feed} ${m.completeTo ? `ends on ${dayWords(m.completeTo)}` : "has no file"}`).join(", ")}.
      {list.schedule?.enabled && " The draft is made when newer data arrives."}
    </Note>
  );
}

function BriefTime({ list, onChanged }: { list: BriefList; onChanged: () => void }) {
  const { schedule } = list;
  const [editing, setEditing] = useState(false);
  const [weekday, setWeekday] = useState(schedule?.weekday ?? 1);
  const [time, setTime] = useState(schedule?.time ?? "08:00");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  async function save(enabled: boolean) {
    setBusy(true);
    setProblem(null);
    try {
      await askBi("briefs/schedule", "POST", { weekday, time, timeZone: schedule?.timeZone ?? "Asia/Kolkata", enabled });
      setEditing(false);
      onChanged();
    } catch (err) {
      setProblem(plainError(err));
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="flex flex-col gap-3">
      <p className="text-base text-muted">
        {schedule?.enabled
          ? `A draft is made every ${DAYS[(schedule.weekday ?? 1) - 1]} at ${schedule.time} (${schedule.timeZone})${schedule.runAs ? `, for ${schedule.runAs}` : ""}, while the app runs.`
          : schedule?.stopped || "No draft is made by itself. An owner can switch that on."}
      </p>
      {!editing && (
        <div className="flex gap-3">
          <Button onClick={() => setEditing(true)}>{schedule?.enabled ? "Change the time" : "Make a draft every week"}</Button>
          {schedule?.enabled && <Button disabled={busy} onClick={() => void save(false)}>Switch off</Button>}
        </div>
      )}
      {editing && (
        <form
          className="flex flex-wrap items-end gap-3"
          onSubmit={(e) => {
            e.preventDefault();
            void save(true);
          }}
        >
          <Labelled label="DAY">
            <select value={weekday} onChange={(e) => setWeekday(Number(e.target.value))} className={FIELD}>
              {DAYS.map((d, i) => (
                <option key={d} value={i + 1}>{d}</option>
              ))}
            </select>
          </Labelled>
          <Labelled label="TIME">
            <input type="time" required value={time} onChange={(e) => setTime(e.target.value)} className={FIELD} />
          </Labelled>
          <Button type="submit" disabled={busy}>Save</Button>
          <Button disabled={busy} onClick={() => setEditing(false)}>Cancel</Button>
        </form>
      )}
      <Problem>{problem}</Problem>
    </div>
  );
}

export default function BriefsHome() {
  const { mayChange } = useWorkspace();
  const [list, setList] = useState<BriefList | null>(null);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  const read = useCallback(async () => {
    try {
      setList(await askBi<BriefList>("briefs"));
    } catch (err) {
      setProblem(plainError(err));
    }
  }, []);
  useEffect(() => void read(), [read]);
  const making = list?.making;
  useEffect(() => {
    if (!making) return;
    const timer = setInterval(() => void read(), 3000);
    return () => clearInterval(timer);
  }, [making, read]);

  async function make(without: boolean) {
    setBusy(true);
    setProblem(null);
    try {
      await askBi("briefs", "POST", { without });
      await read();
    } catch (err) {
      setProblem(plainError(err));
    } finally {
      setBusy(false);
    }
  }
  const open = list && mayChange && !list.making && list.week.watched && !list.briefs.some((b) => b.week === list.week.start);
  return (
    <div className="flex flex-col gap-10">
      <Section title="BRIEFS">
        <Problem>{problem}</Problem>
        {!list && !problem && <Waiting>Loading the briefs...</Waiting>}
        {list && <WeekNote list={list} mayChange={mayChange} />}
        {open && (
          <div className="flex gap-3">
            {list.week.missing.length ? (
              <Button disabled={busy} onClick={() => void make(true)}>Make it without {list.week.missing.length === 1 ? list.week.missing[0].feed : "them"}</Button>
            ) : (
              <Button disabled={busy} onClick={() => void make(false)}>Make the draft now</Button>
            )}
          </div>
        )}
        {list && list.briefs.length > 0 && <BriefRows briefs={list.briefs} />}
        {list?.briefs.length === 0 && !mayChange && <Note>There is no approved brief yet. Drafts are only for those who can approve them.</Note>}
      </Section>
      {list && mayChange && (
        <Section title="EVERY WEEK">
          <BriefTime list={list} onChanged={read} />
        </Section>
      )}
    </div>
  );
}
