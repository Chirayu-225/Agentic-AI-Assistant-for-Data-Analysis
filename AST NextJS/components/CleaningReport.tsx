"use client";

import type { CleanAction, CleanResponse, FilledColumn } from "@/lib/pythonClient";

function DeltaStat({
  label,
  before,
  after,
  lowerIsBetter = false,
}: {
  label: string;
  before: number;
  after: number;
  lowerIsBetter?: boolean;
}) {
  const changed = before !== after;
  const improved = lowerIsBetter ? after < before : after !== before;
  const diff = after - before;

  return (
    <div className="border border-border rounded-lg bg-panel px-5 py-4">
      <p className="font-mono text-[13px] text-muted tracking-widest mb-1">{label}</p>
      <div className="flex items-baseline gap-2">
        <p className="font-mono text-lg text-muted line-through opacity-60">
          {before.toLocaleString()}
        </p>
        <span className="text-muted text-base">→</span>
        <p className={`font-mono text-xl font-bold transition-all ${changed && improved ? "text-accent" : "text-text"}`}>
          {after.toLocaleString()}
        </p>
        {changed && (
          <span className={`font-mono text-sm ${improved ? "text-accent" : "text-action"}`}>
            {diff < 0 ? "▼" : "▲"} {Math.abs(diff).toLocaleString()}
          </span>
        )}
      </div>
    </div>
  );
}

// What the table looks like NOW, after the user's own choices (removing duplicate rows). Kept by the parent.
export interface LiveStats {
  rows: number;
  nullValues: number;
  events: string[];
}

const VISIBLE_ITEMS = 5;

interface Group {
  key: string;
  items: CleanAction[];
  warn: boolean;
}

export function groupActions(actions: CleanAction[]): Group[] {
  const map = new Map<string, CleanAction[]>();
  for (const a of actions) {
    const key = a.columns.length ? a.columns.join(", ") : "Whole table";
    map.set(key, [...(map.get(key) ?? []), a]);
  }
  const groups = Array.from(map, ([key, items]) => ({
    key,
    items: [...items.filter((i) => i.warn), ...items.filter((i) => !i.warn)],
    warn: items.some((i) => i.warn),
  }));
  // Warnings first, then the rest in the order the cleaning ran.
  return [...groups.filter((g) => g.warn), ...groups.filter((g) => !g.warn)];
}

function GroupView({ g }: { g: Group }) {
  return (
    <div className="border-b border-border/50 pb-2">
      <p className="font-mono text-sm font-semibold text-text">{g.key}</p>
      {g.items.map((a, i) => (
        <p key={i} className={`font-mono text-sm pl-3 ${a.warn ? "text-action" : "text-text"}`}>
          {a.warn ? "⚠" : "✓"} {a.text}
          {a.rows !== null && a.rows !== undefined && (
            <span className="text-muted"> · {a.rows.toLocaleString()} row{a.rows === 1 ? "" : "s"}</span>
          )}
        </p>
      ))}
    </div>
  );
}

function ActionsTaken({ actions }: { actions: CleanAction[] }) {
  const groups = groupActions(actions);
  // Every group with a warning stays visible; the others fill up to VISIBLE_ITEMS lines, the rest fold away.
  const shown: Group[] = [];
  const folded: Group[] = [];
  let used = 0;
  for (const g of groups) {
    if (g.warn || used + g.items.length <= VISIBLE_ITEMS) {
      shown.push(g);
      used += g.items.length;
    } else {
      folded.push(g);
    }
  }
  const foldedCount = folded.reduce((n, g) => n + g.items.length, 0);
  return (
    <div className="flex flex-col gap-2">
      {shown.map((g) => (
        <GroupView key={g.key} g={g} />
      ))}
      {folded.length > 0 && (
        <details>
          <summary className="cursor-pointer font-mono text-[13px] text-muted tracking-widest">
            SHOW {foldedCount} MORE
          </summary>
          <div className="flex flex-col gap-2 mt-2">
            {folded.map((g) => (
              <GroupView key={g.key} g={g} />
            ))}
          </div>
        </details>
      )}
    </div>
  );
}

export default function CleaningReport({
  report,
  live,
}: {
  report: CleanResponse;
  live?: LiveStats | null;
}) {
  if (!report.success) {
    return (
      <div className="border border-danger-border bg-danger-bg/30 rounded-lg p-4 mb-6">
        <p className="font-mono text-sm text-danger mb-1">// CLEANING ERROR</p>
        <p className="text-danger-soft text-base">{report.error ?? "Cleaning failed."}</p>
      </div>
    );
  }

  const { before, after, log } = report;
  const nullsNow = live ? live.nullValues : after?.nullValues ?? 0;

  return (
    <div className="border border-border rounded-lg bg-panel p-5 mb-6">
      <p className="font-mono text-sm text-accent tracking-widest mb-4">
        // CLEANING REPORT — {report.filename}
      </p>

      {before && after && (
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-4 mb-5">
          <DeltaStat label="ROWS" before={before.rows} after={live ? live.rows : after.rows} />
          <DeltaStat label="COLUMNS" before={before.columns} after={after.columns} />
          <DeltaStat label="NULL VALUES" before={before.nullValues} after={nullsNow} lowerIsBetter />
        </div>
      )}

      {live && live.events.length > 0 && (
        <div className="mb-5 border border-accent/30 rounded-md bg-canvas px-4 py-3">
          <p className="font-mono text-[13px] text-accent tracking-widest mb-2">AFTER YOUR CHOICES</p>
          <div className="flex flex-col gap-1 font-mono text-sm text-text">
            {live.events.map((e, i) => (
              <p key={i}>• {e}</p>
            ))}
          </div>
        </div>
      )}

      <p className="font-mono text-[13px] text-muted tracking-widest mb-2">ACTIONS TAKEN, BY COLUMN</p>
      {report.actions ? (
        <ActionsTaken actions={report.actions} />
      ) : (
        <div className="flex flex-col gap-1.5 font-mono text-sm">
          {(log ?? []).map((line: string, i: number) => (
            <p key={i} className={line.startsWith("⚠") ? "text-action" : "text-text"}>
              {line}
            </p>
          ))}
        </div>
      )}
    </div>
  );
}
