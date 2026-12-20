"use client";

import type { DatasetFacts } from "@/lib/pythonClient";

const day = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", year: "numeric" });

/** Above a dataset that was cleaned before, however it was opened: what the page shows is its saved version. */
export default function VersionNotice({ filename, facts }: { filename: string; facts: DatasetFacts }) {
  return (
    <div role="status" className="border border-accent/40 rounded-lg bg-panel p-5">
      <p className="font-mono text-base text-text mb-1">
        {filename} is open on version {facts.versionNo}
      </p>
      <p className="font-mono text-sm text-muted">
        Last change: {facts.changedBy}, {day.format(new Date(facts.changedAt))}.
        Your questions use this version, and the audit trail below lists what was changed. Running the Data Quality Agent
        again starts from your original file.
      </p>
    </div>
  );
}
