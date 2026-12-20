"use client";

import { signIn } from "next-auth/react";
import { useEffect, useState } from "react";
import type { SignInMessage } from "@/lib/auth/messages";
import { plainError } from "@/lib/plainError";
import { forgetSessionId } from "@/lib/sessionId";

export default function SignInPanel({ next, message }: { next: string; message: SignInMessage | null }) {
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  // The next person to sign in here must not start with the previous one's browser id (lib/sessionId.ts).
  useEffect(forgetSessionId, []);

  async function start(provider: "google" | "github") {
    setBusy(true);
    setProblem(null);
    try {
      await signIn(provider, { callbackUrl: next }); // leaves this page
    } catch (err) {
      setProblem(plainError(err));
      setBusy(false);
    }
  }

  const button =
    "w-full px-4 py-2 rounded-md border border-border bg-canvas text-text font-mono text-base " +
    "hover:border-accent hover:text-accent transition-colors disabled:opacity-40";
  return (
    <section className="w-full max-w-sm border border-border rounded-lg bg-panel p-6">
      <p className="font-mono text-sm text-accent tracking-widest mb-2">// SIGN IN</p>
      <h1 className="text-2xl font-bold tracking-tight mb-1">
        ANALYST<span className="text-accent">_</span>ASSISTANT
      </h1>
      <p className="text-muted text-base mb-5">Your files and answers are saved to your account and only you see them.</p>
      <div className="flex flex-col gap-3">
        <button type="button" disabled={busy} onClick={() => start("google")} className={button}>
          Continue with Google
        </button>
        <button type="button" disabled={busy} onClick={() => start("github")} className={button}>
          Continue with GitHub
        </button>
      </div>
      {problem ? (
        <p role="alert" className="text-danger text-sm mt-4">{problem}</p>
      ) : (
        message && (
          <p role="status" className={`text-sm mt-4 ${message.tone === "info" ? "text-muted" : "text-danger"}`}>{message.text}</p>
        )
      )}
    </section>
  );
}
