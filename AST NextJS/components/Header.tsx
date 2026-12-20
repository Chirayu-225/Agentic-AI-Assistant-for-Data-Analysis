"use client";

import AccountMenu from "@/components/AccountMenu";
import ThemeToggle from "@/components/ThemeToggle";

function Badge({ label }: { label: string }) {
  return (
    <span className="inline-flex items-center gap-2 px-3 py-1 rounded-md border border-border
                      bg-panel font-mono text-[13px] text-accent">
      <span className="w-1.5 h-1.5 rounded-full bg-accent inline-block" aria-hidden />
      {label}
    </span>
  );
}

export default function Header() {
  return (
    <header className="mb-8">
      <div className="flex items-start justify-between gap-4 mb-2">
        <p className="font-mono text-sm text-accent tracking-widest">
          // FOR FINANCE &amp; OPERATIONS ANALYSTS
        </p>
        <div className="flex items-center gap-3">
          <ThemeToggle />
          <AccountMenu />
        </div>
      </div>
      <h1 className="text-4xl font-bold tracking-tight">
        ANALYST<span className="text-accent">_</span>ASSISTANT
      </h1>
      <p className="text-muted mt-1 mb-4">
        Spreadsheet analysis computes numbers from your data and shows how. Documents and Join Datasets are marked beta,
        and their answers are not cross-checked.
      </p>

      <div className="flex flex-wrap gap-3">
        <Badge label="SPREADSHEET NUMBERS COMPUTED" />
        <Badge label="SPREADSHEET CODE SHOWN" />
        <Badge label="PERSONAL COLUMNS WITHHELD FROM THE AI" />
      </div>
    </header>
  );
}
