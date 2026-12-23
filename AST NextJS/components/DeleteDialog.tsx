"use client";

import { useEffect, useRef, useState } from "react";
import { KINDS, NOT_REACHED, type Deletion, type DeletionKind } from "@/lib/deletion";
import { plainError } from "@/lib/plainError";
import { ask } from "@/lib/ask";

export interface ToDelete {
  kind: DeletionKind;
  id: string;
  name: string;
}

const small = "font-mono text-[13px] text-muted tracking-widest mb-1.5";

/** What goes, what stays and what no deletion can reach. */
export function DeletionText({ goes, stays, forEverybody }: { goes: string[]; stays: string[]; forEverybody?: string }) {
  return (
    <div className="flex flex-col gap-4 text-base text-text">
      {forEverybody && <p className="break-words">{forEverybody}</p>}
      <div>
        <p className={small}>THIS ALSO DELETES</p>
        <ul className="list-disc pl-5 flex flex-col gap-1">
          {goes.map((g) => (
            <li key={g} className="break-words">
              {g}
            </li>
          ))}
        </ul>
      </div>
      {stays.length > 0 && (
        <div>
          <p className={small}>THIS STAYS</p>
          <ul className="list-disc pl-5 flex flex-col gap-1">
            {stays.map((s) => (
              <li key={s} className="break-words">
                {s}
              </li>
            ))}
          </ul>
        </div>
      )}
      <NotReached />
    </div>
  );
}

export function NotReached() {
  return (
    <div className="text-sm text-muted">
      <p>Deleting cannot reach:</p>
      <ul className="list-disc pl-5 mt-1">
        {NOT_REACHED.map((n) => (
          <li key={n}>{n}</li>
        ))}
      </ul>
    </div>
  );
}

/** Asks before one item is deleted. It first looks up what goes with it, and only then can it be confirmed. */
export default function DeleteDialog({ item, onClose, onDeleted }: { item: ToDelete; onClose: () => void; onDeleted: () => void }) {
  const box = useRef<HTMLDialogElement>(null);
  const [found, setFound] = useState<Deletion | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const address = `/api/deletion/${item.kind}/${item.id}`;

  useEffect(() => {
    const dialog = box.current;
    if (dialog && !dialog.open) dialog.showModal();
    let stale = false;
    (async () => {
      try {
        const res = await ask(address, { cache: "no-store" });
        const data = (await res.json()) as Deletion;
        if (stale) return;
        if (!res.ok || !data.success) throw new Error(data.error ?? "This could not be looked up. Please try again.");
        setFound(data);
      } catch (err) {
        if (!stale) setProblem(plainError(err));
      }
    })();
    return () => {
      stale = true;
    };
  }, [address]);

  async function confirm() {
    setBusy(true);
    setProblem(null);
    try {
      const res = await ask(address, { method: "DELETE" });
      const data = (await res.json()) as Deletion;
      if (!res.ok || !data.success) throw new Error(data.error ?? "This could not be deleted. Please try again.");
      onDeleted();
    } catch (err) {
      setProblem(plainError(err));
      setBusy(false);
    }
  }

  return (
    <dialog
      ref={box}
      aria-label={`Delete ${item.name}`}
      onCancel={(e) => {
        e.preventDefault(); // Escape: not while it is being deleted
        if (!busy) onClose();
      }}
      className="m-auto w-full max-w-xl max-h-[85vh] overflow-y-auto rounded-lg border border-border bg-panel p-6 text-text backdrop:bg-black/60"
    >
      <h2 className="text-lg text-text break-words mb-4">
        Delete the {KINDS[item.kind]} “{item.name}”?
      </h2>
      {!found && !problem && <p className="font-mono text-base text-accent animate-pulse">▸ Looking up what goes with it...</p>}
      {found && <DeletionText goes={found.goes ?? []} stays={found.stays ?? []} forEverybody={found.forEverybody} />}
      {problem && (
        <p role="alert" className="border border-danger-border bg-danger-bg/30 rounded-lg p-4 mt-4 text-danger-soft text-base">
          {problem}
        </p>
      )}
      <p className="text-base text-text mt-4">This cannot be undone.</p>
      <div className="flex flex-wrap gap-3 mt-4">
        <button
          type="button"
          onClick={onClose}
          disabled={busy}
          className="px-4 py-2 rounded-md border border-border bg-canvas text-accent font-mono text-sm hover:bg-border transition-colors disabled:opacity-50"
        >
          Keep it
        </button>
        <button
          type="button"
          onClick={confirm}
          disabled={!found || busy}
          className="px-4 py-2 rounded-md border border-danger-border bg-danger-bg/30 text-danger-soft font-mono text-sm disabled:opacity-50"
        >
          {busy ? "Deleting..." : "Delete"}
        </button>
      </div>
    </dialog>
  );
}

/** The Delete button of a row in a list. */
export function DeleteButton({ name, disabled, onClick }: { name: string; disabled?: boolean; onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      aria-label={`Delete ${name}`}
      className="px-4 py-2 rounded-md border border-border bg-canvas text-danger-soft font-mono text-sm hover:bg-border transition-colors disabled:opacity-50"
    >
      Delete
    </button>
  );
}
