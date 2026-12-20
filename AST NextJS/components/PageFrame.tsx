"use client";

import Link from "next/link";
import type { ReactNode } from "react";
import AccountMenu from "@/components/AccountMenu";
import ThemeToggle from "@/components/ThemeToggle";

/** The frame of the pages behind the account menu. */
export default function PageFrame({ title, children }: { title: string; children: ReactNode }) {
  return (
    <main className="min-h-screen px-8 py-10 max-w-5xl mx-auto">
      <header className="mb-8">
        <div className="flex items-start justify-between gap-4 mb-2">
          <p className="font-mono text-sm text-accent tracking-widest">// {title}</p>
          <div className="flex items-center gap-3">
            <ThemeToggle />
            <AccountMenu />
          </div>
        </div>
        <p className="text-4xl font-bold tracking-tight">
          ANALYST<span className="text-accent">_</span>ASSISTANT
        </p>
        <Link href="/" className="inline-block mt-3 font-mono text-sm text-muted hover:text-accent">
          ← Back to the analysis
        </Link>
      </header>
      {children}
    </main>
  );
}

export function ComingSoon({ text }: { text: string }) {
  return (
    <section className="border border-border rounded-lg bg-panel p-6">
      <p className="font-mono text-sm text-muted tracking-widest mb-2">COMING SOON</p>
      <p className="text-text text-base">{text}</p>
    </section>
  );
}
