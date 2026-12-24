"use client";

import CleaningNotice from "@/components/CleaningNotice";
import FallbackNotice from "@/components/FallbackNotice";
import type { UploadedFile } from "@/components/FileUpload";
import JoinCheck from "@/components/JoinCheck";
import { JoinChartView, JoinResultActions } from "@/components/JoinResultExtras";
import { TableResult } from "@/components/ResultDisplay";
import ShowWork from "@/components/ShowWork";
import type { MultiTableQueryResponse, TableRelationships } from "@/lib/pythonClient";

/** Which uploaded tables link to which (from the backend's deterministic
 * check on shared ID columns), shown with every result so "these can't
 * all be joined" always comes with what CAN be joined and what's missing. */
export function RelationshipMap({ rel, notes }: { rel?: TableRelationships; notes?: string[] }) {
  if (!rel && !(notes && notes.length)) return null;
  return (
    <div className="border border-border rounded-md bg-canvas p-3 mb-3 font-mono text-sm flex flex-col gap-1.5">
      <p className="text-xs text-muted tracking-widest">HOW THE TABLES CONNECT</p>
      {rel?.links.map((l, i) => (
        <div key={i}>
          <p className="text-text">
            <span className="text-accent">✓</span> {l.a} ↔ {l.b}{" "}
            <span className="text-muted">
              on {l.on.join(", ")}{l.kind ? ` · ${l.kind}` : ""}{l.basis === "values" ? " · matched on values" : ""}
            </span>
          </p>
          {(l.kind === "one-to-many" || l.kind === "many-to-one") && (
            <p className="text-muted pl-4">
              one {l.kind === "one-to-many" ? l.a : l.b} row ↔ many {l.kind === "one-to-many" ? l.b : l.a} rows —
              totals of {l.kind === "one-to-many" ? l.a : l.b}-level values must be aggregated first
            </p>
          )}
          {l.kind === "many-to-many" && (
            <p className="text-warn pl-4">⚠ many-to-many: joining multiplies rows on both sides</p>
          )}
          {!!l.orphansInA && <p className="text-warn pl-4">⚠ {l.orphansInA} {l.a} row(s) have no match in {l.b}</p>}
          {!!l.orphansInB && <p className="text-warn pl-4">⚠ {l.orphansInB} {l.b} row(s) have no match in {l.a}</p>}
          {l.typeMismatch && <p className="text-warn pl-4">⚠ key is text in one table and a number in the other</p>}
        </div>
      ))}
      {rel?.nameOnly?.map((n, i) => (
        <p key={`no${i}`} className="text-warn">
          ⚠ {n.a} and {n.b} both have {n.column}, but none of its values match — it can&apos;t be used to join them
        </p>
      ))}
      {rel && rel.links.length === 0 && <p className="text-muted">No two tables share an ID column.</p>}
      {rel?.unlinked.map((u, i) => (
        <p key={`u${i}`} className="text-warn">
          ⚠ {u.table} doesn&apos;t connect to the others
          {u.idColumns.length > 0
            ? ` — add a table that also has ${u.idColumns.join(" or ")} and an ID from the other tables`
            : " — it has no ID column to join on"}
        </p>
      ))}
      {notes?.map((n, i) => (
        <p key={`n${i}`} className="text-muted">ℹ {n}</p>
      ))}
    </div>
  );
}

/** A join's answer: on the Join Datasets tab, and again when it is opened from the History page (`beta`: the tab's label). */
export default function JoinResult({
  result,
  onAnalyze,
  onAddToJoin,
  beta = false,
}: {
  result: MultiTableQueryResponse;
  onAnalyze: (file: UploadedFile) => void;
  onAddToJoin: (file: UploadedFile) => void;
  beta?: boolean;
}) {
  return (
    <div className="border border-accent/40 rounded-lg bg-panel p-5">
      {beta && (
        <p className="font-mono text-[13px] text-muted mb-3">
          <span className="text-xs tracking-widest border border-border rounded px-1 py-px mr-2">BETA</span>
          Answers from joined datasets are not cross-checked.
        </p>
      )}
      <FallbackNotice used={result.llmFallbackUsed} />
      {result.reasoning && (
        <p className="font-mono text-sm text-finding mb-3">{result.reasoning}</p>
      )}
      {result.summary && (
        <p className="font-mono text-sm text-muted mb-3">
          <span className="text-xs tracking-widest">WHAT THE QUERY DOES:</span> {result.summary}
        </p>
      )}
      <RelationshipMap rel={result.relationships} notes={result.notes} />
      {result.takeaway && <p className="text-text text-base font-semibold mb-3">{result.takeaway}</p>}
      <JoinChartView chart={result.chart} />
      <p className="font-mono text-[13px] text-muted tracking-widest mb-3">
        {result.joinCheck?.showing ?? `${(result.rowCount ?? 0).toLocaleString()} ROW(S)`}
      </p>
      <TableResult data={result.resultData} />
      <CleaningNotice found={result.cleaning} since={result.cleaningSince} />
      <JoinResultActions resultId={result.resultId} onAnalyze={onAnalyze} onAddToJoin={onAddToJoin} />
      <JoinCheck check={result.joinCheck} />
      <ShowWork code={result.code} language="sql" method="generated_sql" />
    </div>
  );
}
