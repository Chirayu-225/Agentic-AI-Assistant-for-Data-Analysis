"use client";

import { useState } from "react";
import { NotReached } from "@/components/DeleteDialog";
import { ask } from "@/lib/ask";
import { plainError } from "@/lib/plainError";
import type { TeamDeletion } from "@/lib/teams";

/** Asks for the name of the team before it is deleted for everybody in it. */
export function DeleteTeamForm({ found, typed, busy, onType, onDelete, onKeep }: {
  found: TeamDeletion;
  typed: string;
  busy: boolean;
  onType: (text: string) => void;
  onDelete: () => void;
  onKeep: () => void;
}) {
  const ready = typed === found.name && !busy;
  return (
    <form
      className="flex flex-col gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        if (ready) onDelete();
      }}
    >
      <p className="text-text text-base">Deletes the team for everybody in it, with {(found.goes ?? []).join(", ")}. This cannot be undone.</p>
      {(found.members ?? []).map((m) => (
        <p key={m} className="text-text text-base">
          {m}
        </p>
      ))}
      <NotReached />
      <label className="flex flex-col gap-2">
        <span className="text-text text-base break-words">Type the name of the team to confirm: {found.name}</span>
        <input
          type="text"
          value={typed}
          onChange={(e) => onType(e.target.value)}
          maxLength={80}
          autoComplete="off"
          disabled={busy}
          className="w-full max-w-md rounded-md border border-border bg-canvas px-3 py-2 font-mono text-base text-text focus:outline-none focus:border-accent"
        />
      </label>
      <div className="flex flex-wrap gap-3">
        <button type="button" onClick={onKeep} disabled={busy} className="px-4 py-2 rounded-md border border-border bg-canvas text-accent font-mono text-sm hover:bg-border transition-colors disabled:opacity-50">
          Keep the team
        </button>
        <button type="submit" disabled={!ready} className="px-4 py-2 rounded-md border border-danger-border bg-danger-bg/30 text-danger-soft font-mono text-sm disabled:opacity-50">
          {busy ? "Deleting the team..." : "Delete the team"}
        </button>
      </div>
    </form>
  );
}

export default function DeleteTeam() {
  const [found, setFound] = useState<TeamDeletion | null>(null);
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  async function send(init: RequestInit, then: (d: TeamDeletion) => void) {
    setBusy(true);
    setProblem(null);
    try {
      const res = await ask("/api/workspace/delete", { cache: "no-store", ...init });
      const data = (await res.json()) as TeamDeletion;
      if (!res.ok || !data.success) throw new Error(data.error ?? "This did not work. Please try again.");
      then(data);
    } catch (err) {
      setProblem(plainError(err));
    }
    setBusy(false);
  }

  return (
    <div className="flex flex-col gap-3">
      <p className="font-mono text-[13px] text-muted tracking-widest">DELETE THE TEAM</p>
      {found ? (
        <DeleteTeamForm
          found={found}
          typed={typed}
          busy={busy}
          onType={setTyped}
          // A full page load of the personal workspace, so that nothing of the team stays in the browser's memory.
          onDelete={() => send({ method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name: typed }) }, () => window.location.assign("/team"))}
          onKeep={() => {
            setFound(null);
            setTyped("");
            setProblem(null);
          }}
        />
      ) : (
        <div>
          <button type="button" onClick={() => send({}, setFound)} disabled={busy} className="px-4 py-2 rounded-md border border-danger-border text-danger-soft font-mono text-sm disabled:opacity-50">
            {busy ? "Counting..." : "Delete this team"}
          </button>
        </div>
      )}
      {problem && (
        <p role="alert" className="text-danger text-sm">
          {problem}
        </p>
      )}
    </div>
  );
}
