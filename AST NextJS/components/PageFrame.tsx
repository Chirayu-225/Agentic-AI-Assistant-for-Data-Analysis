"use client";

import { WorkspaceLink } from "@/components/OpenWorkspace";
import type { ReactNode } from "react";
import AccountMenu from "@/components/AccountMenu";
import ThemeToggle from "@/components/ThemeToggle";
import WorkspaceSwitch from "@/components/WorkspaceSwitch";

/** The frame of the pages behind the account menu. */
export default function PageFrame({ title, children }: { title: string; children: ReactNode }) {
  return (
    <main className="min-h-screen px-8 py-10 max-w-5xl mx-auto">
      <header className="mb-8">
        <div className="flex items-start justify-between gap-4 mb-2">
          <p className="font-mono text-sm text-accent tracking-widest">// {title}</p>
          <div className="flex items-center gap-3">
            <ThemeToggle />
            <WorkspaceSwitch />
            <AccountMenu />
          </div>
        </div>
        <p className="text-4xl font-bold tracking-tight">
          ANALYST<span className="text-accent">_</span>ASSISTANT
        </p>
        <WorkspaceLink href="/" className="inline-block mt-3 font-mono text-sm text-muted hover:text-accent">
          ← Back to the analysis
        </WorkspaceLink>
      </header>
      {children}
    </main>
  );
}
