"use client";

import { useState } from "react";
import { signOut } from "@/lib/signOut";

export default function SignOutEverywhere() {
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  return (
    <div className="border-t border-border pt-5">
      <button
        type="button"
        disabled={busy}
        onClick={async () => {
          setBusy(true);
          setProblem(await signOut(true));
          setBusy(false);
        }}
        className="px-4 py-2 rounded-md border border-accent/40 text-accent font-mono text-sm disabled:opacity-40"
      >
        {busy ? "Signing out..." : "Sign out everywhere"}
      </button>
      <p className="text-muted text-sm mt-2">Ends every session of this account, in this browser and on other devices, and the access of every AI program below.</p>
      {problem && <p className="text-danger text-sm mt-2">{problem}</p>}
    </div>
  );
}
