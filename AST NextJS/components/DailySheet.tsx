"use client";

import { useState } from "react";
import { Button, FIELD, Labelled, Problem } from "@/components/BiParts";
import { askBi } from "@/lib/askBi";
import { momentWords, type Schedule } from "@/lib/bi";
import { plainError } from "@/lib/plainError";

const LAST = { new: "It brought newer data.", same: "It had not changed.", held: "It is held.", failed: "It could not be read." };

/** The shared sheet of a regular table. Everybody sees whether there is one; an owner sets it. */
export default function DailySheet({ feedId, schedule, mayChange, onChanged }: { feedId: string; schedule: Schedule | null; mayChange: boolean; onChanged: () => void }) {
  const [editing, setEditing] = useState(false);
  const [link, setLink] = useState("");
  const [time, setTime] = useState(schedule?.time ?? "06:00");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  async function save(enabled: boolean) {
    setBusy(true);
    setProblem(null);
    try {
      const timeZone = Intl.DateTimeFormat().resolvedOptions().timeZone;
      await askBi(`feeds/${feedId}/daily`, "POST", { ...(link.trim() ? { link: link.trim() } : {}), time, timeZone, enabled });
      setLink("");
      setEditing(false);
      onChanged();
    } catch (err) {
      setProblem(plainError(err));
    } finally {
      setBusy(false);
    }
  }

  if (!schedule && !mayChange) return null;
  return (
    <div className="flex flex-col gap-3">
      {schedule && (
        <p className="font-mono text-[13px] text-muted break-words">
          {schedule.enabled ? `Read from a shared sheet every day at ${schedule.time}${schedule.runAs ? `, for ${schedule.runAs}` : ""}.` : schedule.stopped || "The daily sheet is switched off."}
          {schedule.lastTry && schedule.lastState && ` Last read on ${momentWords(schedule.lastTry)}: ${LAST[schedule.lastState]} ${schedule.lastSaid}`}
        </p>
      )}
      {mayChange && !editing && (
        <div className="flex flex-wrap gap-3">
          <Button onClick={() => setEditing(true)}>{schedule ? "Change the daily sheet" : "Read a shared sheet every day"}</Button>
          {schedule?.enabled && <Button disabled={busy} onClick={() => void save(false)}>Switch off</Button>}
          {schedule && !schedule.enabled && <Button disabled={busy} onClick={() => void save(true)}>Switch on</Button>}
        </div>
      )}
      {editing && (
        <form
          className="flex flex-col gap-4"
          onSubmit={(e) => {
            e.preventDefault();
            void save(true);
          }}
        >
          <p className="text-base text-muted">
            The sheet has to be shared with “Anyone with the link”. So anyone who has the link can read it, also outside of this app. The link is kept in the database of this computer
            and is not shown again. It is read only while the app runs.
          </p>
          <div className="flex flex-wrap items-end gap-4">
            <Labelled label={schedule?.hasLink ? "NEW LINK (EMPTY: KEEP THE ONE THAT IS THERE)" : "LINK OF THE GOOGLE SHEET OR DRIVE FILE"}>
              <input value={link} onChange={(e) => setLink(e.target.value)} maxLength={500} required={!schedule?.hasLink} autoComplete="off" className={`${FIELD} w-96 max-w-full`} />
            </Labelled>
            <Labelled label="EVERY DAY AT">
              <input type="time" value={time} onChange={(e) => setTime(e.target.value)} required className={FIELD} />
            </Labelled>
          </div>
          <div className="flex gap-3">
            <Button type="submit" disabled={busy}>{busy ? "Saving..." : "Save and read it now"}</Button>
            <Button disabled={busy} onClick={() => setEditing(false)}>Cancel</Button>
          </div>
        </form>
      )}
      <Problem>{problem}</Problem>
    </div>
  );
}
