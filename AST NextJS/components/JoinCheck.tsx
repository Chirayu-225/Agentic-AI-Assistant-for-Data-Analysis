"use client";

import type { JoinCheckReport } from "@/lib/pythonClient";

/**
 * "Join check" under a join result: what the join did to the rows, worked out by code from the tables themselves
 * (analysis/join_check.py). It says "matched" only when a second computation really ran and agreed.
 */
export default function JoinCheck({ check }: { check?: JoinCheckReport | null }) {
  if (!check) return null;
  const { recount } = check;
  const rows = check.tables
    .map((t) => `${t.table} ${t.rows === null ? "(very large, not counted)" : t.rows.toLocaleString()}`)
    .join(" · ");
  return (
    <div className="border border-border rounded-md bg-canvas p-3 mt-4 font-mono text-sm flex flex-col gap-1.5">
      <p className="text-xs text-muted tracking-widest">JOIN CHECK</p>
      <p className="text-text">
        <span className="text-muted">Rows in each table:</span> {rows}
        <span className="text-muted"> → rows in the result:</span> {check.resultRows.toLocaleString()}
      </p>
      {check.warnings.map((w, i) => (
        <p key={i} className="text-warn">⚠ {w}</p>
      ))}
      {check.notes.map((n, i) => (
        <p key={i} className="text-muted">ℹ {n}</p>
      ))}
      {recount.status === "matched" && <p className="text-accent">✓ {recount.text}</p>}
      {recount.status === "mismatch" && (
        <p className="text-danger border border-danger-border rounded px-2 py-1">⚠ {recount.text}</p>
      )}
      {recount.status === "not_covered" && (
        <p className="text-muted">
          <span className="text-xs tracking-widest border border-border rounded px-1 py-px mr-2">BETA</span>
          {recount.text}
        </p>
      )}
      {check.columns.length > 0 && (
        <details>
          <summary className="cursor-pointer text-muted">Empty and distinct values in each column</summary>
          <table className="mt-2 text-sm">
            <thead>
              <tr className="text-muted text-left">
                <th className="pr-6 font-normal">column</th>
                <th className="pr-6 font-normal text-right">empty</th>
                <th className="font-normal text-right">distinct</th>
              </tr>
            </thead>
            <tbody>
              {check.columns.map((c, i) => (
                <tr key={`${c.column}-${i}`}>
                  <td className="pr-6 text-text">{c.column}</td>
                  <td className={`pr-6 text-right ${c.empty > 0 ? "text-warn" : "text-text"}`}>{c.empty.toLocaleString()}</td>
                  <td className="text-right text-text">{c.distinct.toLocaleString()}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </details>
      )}
    </div>
  );
}
