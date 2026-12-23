"use client";

import { useState } from "react";
import { NotReached } from "@/components/DeleteDialog";
import { CONFIRM_WORD } from "@/lib/deletion";
import { plainError } from "@/lib/plainError";
import type { AccountDeletionResponse } from "@/lib/pythonClient";
import { ask } from "@/lib/ask";

const list = (parts: string[]) => (parts.length < 2 ? parts.join("") : `${parts.slice(0, -1).join(", ")} and ${parts[parts.length - 1]}`);

/** The form itself, for given counts. */
export function DeleteForm({ goes, typed, busy, onType, onDelete, onKeep }: {
  goes: string[];
  typed: string;
  busy: boolean;
  onType: (text: string) => void;
  onDelete: () => void;
  onKeep: () => void;
}) {
  return (
    <form
      className="flex flex-col gap-4 mt-4"
      onSubmit={(e) => {
        e.preventDefault();
        if (typed === CONFIRM_WORD && !busy) onDelete();
      }}
    >
      <p className="text-text text-base">Removes {list(goes)}. This cannot be undone.</p>
      <p className="text-muted text-sm">
        Two things are kept, and neither says who you are: the list of what was done here, without names, file names or contents, and the number of AI
        calls made by all users together.
      </p>
      <NotReached />
      <label className="flex flex-col gap-2">
        <span className="text-text text-base">Type {CONFIRM_WORD} to confirm</span>
        <input
          type="text"
          value={typed}
          onChange={(e) => onType(e.target.value)}
          maxLength={20}
          autoComplete="off"
          disabled={busy}
          className="w-full max-w-xs rounded-md border border-border bg-canvas px-3 py-2 font-mono text-base text-text focus:outline-none focus:border-accent"
        />
      </label>
      <div className="flex flex-wrap gap-3">
        <button
          type="button"
          onClick={onKeep}
          disabled={busy}
          className="px-4 py-2 rounded-md border border-border bg-canvas text-accent font-mono text-sm hover:bg-border transition-colors disabled:opacity-50"
        >
          Keep my data
        </button>
        <button
          type="submit"
          disabled={typed !== CONFIRM_WORD || busy}
          className="px-4 py-2 rounded-md border border-danger-border bg-danger-bg/30 text-danger-soft font-mono text-sm disabled:opacity-50"
        >
          {busy ? "Deleting everything..." : "Delete everything"}
        </button>
      </div>
    </form>
  );
}

export default function DeleteMyData() {
  const [found, setFound] = useState<AccountDeletionResponse | null>(null);
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  async function send(init: RequestInit): Promise<AccountDeletionResponse | null> {
    setBusy(true);
    setProblem(null);
    try {
      const res = await ask("/api/account/delete", { cache: "no-store", ...init });
      const data = (await res.json()) as AccountDeletionResponse;
      if (!res.ok || !data.success) throw new Error(data.error ?? "This did not work. Please try again.");
      return data;
    } catch (err) {
      setProblem(plainError(err));
      setBusy(false);
      return null;
    }
  }

  async function look() {
    const data = await send({});
    if (!data) return;
    setFound(data);
    setBusy(false);
  }

  async function remove() {
    const data = await send({ method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ confirm: typed }) });
    // A full page load, so that nothing of this account stays in the browser's memory.
    if (data) window.location.assign(`/signin?message=${encodeURIComponent(data.message ?? "account-deleted")}`);
  }

  return (
    <div className="border-t border-border pt-5">
      <p className="font-mono text-sm text-accent tracking-widest mb-3">// DELETE MY DATA</p>
      {found?.goes ? (
        <DeleteForm
          goes={found.goes}
          typed={typed}
          busy={busy}
          onType={setTyped}
          onDelete={remove}
          onKeep={() => {
            setFound(null);
            setTyped("");
            setProblem(null);
          }}
        />
      ) : (
        <>
          <button
            type="button"
            onClick={look}
            disabled={busy}
            className="px-4 py-2 rounded-md border border-danger-border text-danger-soft font-mono text-sm disabled:opacity-50"
          >
            {busy ? "Counting..." : "Delete my data"}
          </button>
          <p className="text-muted text-sm mt-2">Removes your account and everything in it. You see what goes before you confirm.</p>
        </>
      )}
      {problem && (
        <p role="alert" className="text-danger text-sm mt-3">
          {problem}
        </p>
      )}
    </div>
  );
}
