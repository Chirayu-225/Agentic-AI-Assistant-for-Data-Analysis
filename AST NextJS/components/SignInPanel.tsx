"use client";

import { signIn } from "next-auth/react";
import { useEffect, useState } from "react";
import { GitHubLogo, GoogleLogo } from "@/components/landing/ProviderLogos";
import type { SignInMessage } from "@/lib/auth/messages";
import { plainError } from "@/lib/plainError";
import { forgetSessionId } from "@/lib/sessionId";

/** A box above the buttons for what happened: a notice for good news, an alert for trouble. */
function Notice({ tone, children }: { tone: "info" | "problem"; children: string }) {
  const problem = tone === "problem";
  return (
    <div
      role={problem ? "alert" : "status"}
      className={`flex items-start gap-3 rounded-md border p-3 mb-5 text-sm leading-snug ${
        problem ? "border-danger-border bg-danger-bg/30 text-danger-soft" : "border-accent/40 bg-accent/10 text-text"
      }`}
    >
      <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"
           className={`mt-px shrink-0 ${problem ? "" : "text-accent"}`} aria-hidden focusable="false">
        {problem ? (
          <>
            <path d="M10.29 3.86 1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z" />
            <path d="M12 9v4M12 17h.01" />
          </>
        ) : (
          <>
            <circle cx="12" cy="12" r="10" />
            <path d="M12 16v-4M12 8h.01" />
          </>
        )}
      </svg>
      <p className="m-0">{children}</p>
    </div>
  );
}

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
    "relative w-full flex items-center justify-center px-4 py-3 rounded-md border border-border bg-canvas text-text font-mono text-base " +
    "hover:border-accent hover:text-accent transition-colors disabled:opacity-40 " +
    "focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent";
  const logo = "absolute left-4 flex items-center";
  return (
    <section
      id="sign-in"
      aria-labelledby="sign-in-title"
      className="w-full scroll-mt-6 rounded-xl border border-border bg-panel p-6 sm:p-8 shadow-[0_24px_60px_-24px_rgb(var(--c-accent)/0.35)]"
    >
      <p className="font-mono text-sm text-accent tracking-widest mb-2">// SIGN IN</p>
      <h2 id="sign-in-title" className="text-2xl font-bold tracking-tight mb-2">Sign in to continue</h2>
      <p className="text-muted text-base mb-6">Your files and answers are saved to your account and only you see them.</p>
      {problem ? <Notice tone="problem">{problem}</Notice> : message && <Notice tone={message.tone}>{message.text}</Notice>}
      <div className="flex flex-col gap-3">
        <button type="button" disabled={busy} onClick={() => start("google")} className={button}>
          <span className={logo}><GoogleLogo /></span>
          Continue with Google
        </button>
        <button type="button" disabled={busy} onClick={() => start("github")} className={button}>
          <span className={logo}><GitHubLogo /></span>
          Continue with GitHub
        </button>
      </div>
    </section>
  );
}
