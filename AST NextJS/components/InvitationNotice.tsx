"use client";

import { useState } from "react";
import { useWorkspace } from "@/components/OpenWorkspace";
import { plainError } from "@/lib/plainError";
import { ask } from "@/lib/ask";
import type { TeamAnswer } from "@/lib/teams";
import { inWorkspace } from "@/lib/workspaceAddress";

const day = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short" });

/** Invitations to the signed-in person's verified addresses, over every page until they are answered. */
export default function InvitationNotice() {
  const { invitations } = useWorkspace();
  const [answered, setAnswered] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const open = invitations.filter((i) => !answered.includes(i.id));
  if (open.length === 0) return null;

  async function answer(id: string, accept: boolean) {
    setBusy(true);
    setProblem(null);
    try {
      const res = await ask("/api/invitations", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ id, accept }) });
      const data = (await res.json()) as TeamAnswer;
      if (!res.ok || !data.success) throw new Error(data.error ?? "This did not work. Please try again.");
      if (accept && data.id) window.location.assign(inWorkspace(data.id, "/"));
      else setAnswered((now) => [...now, id]);
    } catch (err) {
      setProblem(plainError(err));
    }
    setBusy(false);
  }

  const button = "px-4 py-2 rounded-md border border-border bg-canvas font-mono text-sm hover:bg-border transition-colors disabled:opacity-50";
  return (
    <section aria-label="Invitations" className="max-w-5xl mx-auto px-8 pt-6 flex flex-col gap-3">
      {open.map((i) => (
        <div key={i.id} className="flex flex-wrap items-center gap-4 border border-accent/60 rounded-lg bg-panel px-5 py-4">
          <p className="min-w-0 flex-1 basis-64 text-text text-base break-words">
            {i.invitedBy} invites you to the team “{i.team}” as {i.role}. The invitation ends on {day.format(new Date(i.expiresAt))}.
          </p>
          <button type="button" disabled={busy} onClick={() => answer(i.id, true)} className={`${button} text-accent`}>
            Join
          </button>
          <button type="button" disabled={busy} onClick={() => answer(i.id, false)} className={`${button} text-muted`}>
            Decline
          </button>
        </div>
      ))}
      {problem && (
        <p role="alert" className="text-danger-soft text-base">
          {problem}
        </p>
      )}
    </section>
  );
}
