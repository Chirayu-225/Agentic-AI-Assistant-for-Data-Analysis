"use client";

import { useState } from "react";
import { Button, FIELD, Problem } from "@/components/BiParts";
import CleaningNotice from "@/components/CleaningNotice";
import { useWorkspace, WorkspaceLink } from "@/components/OpenWorkspace";
import { askBi } from "@/lib/askBi";
import { dayWords, type Alert } from "@/lib/bi";
import { plainError } from "@/lib/plainError";

const STATE = { open: "● Open", seen: "○ Seen", closed: "✓ Closed" };

export function AlertRow({ alert, metricId, onChanged }: { alert: Alert; metricId?: string; onChanged: () => void }) {
  const { mayChange } = useWorkspace();
  const [note, setNote] = useState(alert.note);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  async function mark(state: Alert["state"]) {
    setBusy(true);
    setProblem(null);
    try {
      await askBi(`alerts/${alert.id}`, "PATCH", { state, note });
      onChanged();
    } catch (err) {
      setProblem(plainError(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <li className="px-5 py-4 flex flex-col gap-2">
      <CleaningNotice found={alert.cleaning} />
      <p className="text-base text-text break-words">{alert.sentence}</p>
      <p className="font-mono text-[13px] text-muted break-words">
        <span className={alert.state === "open" ? "text-danger-soft" : ""}>{STATE[alert.state]}</span> · found on {dayWords(alert.at)}
        {alert.handledAt && ` · ${alert.state === "open" ? "changed" : alert.state} on ${dayWords(alert.handledAt)}${alert.handledBy ? ` by ${alert.handledBy}` : ""}`}
        {metricId && (
          <>
            {" · "}
            <WorkspaceLink href={`/metrics/${metricId}`} className="text-accent hover:underline">
              Look at the metric
            </WorkspaceLink>
          </>
        )}
      </p>
      {mayChange ? (
        <div className="flex flex-wrap items-center gap-3">
          <input aria-label="Note" value={note} onChange={(e) => setNote(e.target.value)} maxLength={500} placeholder="Note (optional)" className={`${FIELD} w-72 max-w-full`} />
          {alert.state !== "seen" && <Button disabled={busy} onClick={() => void mark("seen")}>Mark as seen</Button>}
          {alert.state !== "closed" && <Button disabled={busy} onClick={() => void mark("closed")}>Close</Button>}
          {alert.state !== "open" && <Button disabled={busy} onClick={() => void mark("open")}>Open again</Button>}
        </div>
      ) : (
        alert.note && <p className="text-sm text-text break-words">Note: {alert.note}</p>
      )}
      <Problem>{problem}</Problem>
    </li>
  );
}
