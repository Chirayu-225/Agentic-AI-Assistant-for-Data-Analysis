"use client";

import { CHECK_TOOLTIPS } from "@/lib/checkTooltips";
import { useEffect, useState } from "react";
import type { UploadedFile } from "@/components/FileUpload";
import DataSourcePicker, { ImportedDataset } from "@/components/DataSourcePicker";
import { TableResult } from "@/components/ResultDisplay";
import ShowWork from "@/components/ShowWork";
import JoinCheck from "@/components/JoinCheck";
import { JoinChartView, JoinResultActions } from "@/components/JoinResultExtras";
import FallbackNotice from "@/components/FallbackNotice";
import { getOrCreateSessionId } from "@/lib/sessionId";
import { TablePiiNotice } from "@/components/PiiNotice";
import type { MultiTableQueryResponse, TableRelationships, PiiReport, PiiScanResponse } from "@/lib/pythonClient";
import { plainError } from "@/lib/plainError";

interface RegisteredDataset extends UploadedFile {
  alias: string;
}

type PiiState =
  | { status: "checking" }
  | { status: "done"; report: PiiReport; sampledRows: number | null }
  | { status: "error" };

/** One line under a dataset card; the full per-column notice opens from it. */
function DatasetPiiBadge({ state }: { state?: PiiState }) {
  if (!state || state.status === "checking") {
    return <p className="font-mono text-[13px] text-muted animate-pulse">checking for personal data…</p>;
  }
  if (state.status === "error") {
    return <p className="font-mono text-[13px] text-muted">personal data check unavailable for this file</p>;
  }
  const { report, sampledRows } = state;
  const sample = sampledRows ? ` (checked the first ${sampledRows.toLocaleString()} rows)` : "";
  if (report.risk === "none" || report.flaggedColumns.length === 0) {
    return (
      <p className="font-mono text-[13px] text-muted cursor-help" title={CHECK_TOOLTIPS.piiPatterns}>
        ✓ no personal data patterns found{sample}
      </p>
    );
  }
  const n = report.flaggedColumns.length;
  const color = report.risk === "high" ? "text-danger" : "text-action";
  return (
    <details>
      <summary className={`font-mono text-[13px] cursor-pointer ${color}`}>
        ⚠ {n} column{n === 1 ? "" : "s"} may contain personal data ({report.risk}){sample} — details
      </summary>
      <div className="mt-2">
        <TablePiiNotice report={report} compact />
      </div>
    </details>
  );
}

function defaultAliasFromFilename(filename: string): string {
  return filename
    .replace(/\.[^.]+$/, "") // drop extension
    .replace(/[^a-zA-Z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "")
    .toLowerCase() || "table";
}

/** Which uploaded tables link to which (from the backend's deterministic
 * check on shared ID columns), shown with every result so "these can't
 * all be joined" always comes with what CAN be joined and what's missing. */
function RelationshipMap({ rel, notes }: { rel?: TableRelationships; notes?: string[] }) {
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

export default function MultiTableTab({ onAnalyzeResult }: { onAnalyzeResult: (file: UploadedFile) => void }) {
  const [datasets, setDatasets] = useState<RegisteredDataset[]>([]);
  const [showUploadSlot, setShowUploadSlot] = useState(true);
  const [query, setQuery] = useState("");
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState<MultiTableQueryResponse | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  // Personal-data report per dataset, keyed by url (uploads are content-addressed, so one scan per file).
  const [pii, setPii] = useState<Record<string, PiiState>>({});

  useEffect(() => {
    const pending = datasets.filter((d) => !(d.url in pii));
    if (pending.length === 0) return;
    setPii((prev) => ({ ...prev, ...Object.fromEntries(pending.map((d) => [d.url, { status: "checking" } as PiiState])) }));
    for (const d of pending) {
      fetch("/api/pii-scan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ fileUrl: d.url, filename: d.filename, sessionId: getOrCreateSessionId() }),
      })
        .then((r) => r.json() as Promise<PiiScanResponse>)
        .then((data) => {
          const next: PiiState = data.success && data.piiReport
            ? { status: "done", report: data.piiReport, sampledRows: data.sampledRows ?? null }
            : { status: "error" };
          setPii((prev) => ({ ...prev, [d.url]: next }));
        })
        .catch(() => setPii((prev) => ({ ...prev, [d.url]: { status: "error" } })));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `pii` is read only to skip urls already scanned
  }, [datasets]);

  function handleDatasetUploaded(file: ImportedDataset) {
    // Uploads are content-addressed: the same file always gets the same
    // url, so a repeat is caught here instead of joining a table to itself.
    const existing = datasets.find((d) => d.url === file.url);
    if (existing) {
      setNotice(`${file.filename} is already added (as "${existing.alias}"), so it was skipped.`);
      setShowUploadSlot(false);
      return;
    }
    setNotice(file.note ?? null);
    setDatasets((prev) => {
      const base = defaultAliasFromFilename(file.filename);
      let alias = base;
      for (let n = 2; prev.some((d) => d.alias === alias); n++) alias = `${base}_${n}`;
      return [...prev, { ...file, alias }];
    });
    setShowUploadSlot(false);
  }

  // One import that brought back several files (a Drive folder, or several links): add them all, each with its own alias.
  function handleDatasetsImported(files: ImportedDataset[], note?: string) {
    const next = [...datasets];
    const repeats: string[] = [];
    for (const file of files) {
      if (next.some((d) => d.url === file.url)) {
        repeats.push(file.filename);
        continue;
      }
      const base = defaultAliasFromFilename(file.filename);
      let alias = base;
      for (let n = 2; next.some((d) => d.alias === alias); n++) alias = `${base}_${n}`;
      next.push({ ...file, alias });
    }
    setDatasets(next);
    const bits = [note ?? ""];
    if (repeats.length > 0) bits.push(`Already added, skipped: ${repeats.join(", ")}.`);
    setNotice(bits.filter(Boolean).join(" ") || null);
    setShowUploadSlot(false);
  }

  const duplicateAliases = datasets
    .map((d) => d.alias.trim().toLowerCase())
    .filter((a, i, all) => a && all.indexOf(a) !== i);

  function updateAlias(index: number, alias: string) {
    setDatasets((prev) => prev.map((d, i) => (i === index ? { ...d, alias } : d)));
  }

  function removeDataset(index: number) {
    setDatasets((prev) => prev.filter((_, i) => i !== index));
  }

  async function handleRunQuery() {
    if (datasets.length < 2 || !query.trim()) return;
    setRunning(true);
    setResult(null);
    try {
      const response = await fetch("/api/multi-table/query", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          datasets: datasets.map((d) => ({ alias: d.alias, fileUrl: d.url, filename: d.filename })),
          query: query.trim(),
          sessionId: getOrCreateSessionId(),
        }),
      });
      const data = (await response.json()) as MultiTableQueryResponse;
      setResult(data);
    } catch (err) {
      setResult({ success: false, error: plainError(err) });
    } finally {
      setRunning(false);
    }
  }

  return (
    <div className="flex flex-col gap-6">
      <div className="border border-border rounded-lg bg-panel p-5">
        <p className="font-mono text-sm text-accent tracking-widest mb-1">
          // MULTI-DATASET QUERY
        </p>
        <p className="font-mono text-sm text-muted mb-4">
          Add 2 or more datasets — upload a file, paste a Google Drive link, or connect a PostgreSQL or MySQL table — give each a short name, then ask a question that spans
          them — joins, aggregations across files, anything a SQL query could answer. Runs on
          real SQL (DuckDB) inside the same sandboxed pipeline as every other query in this
          app, not a text summary — no numbers here are guessed.
        </p>

        {datasets.length > 0 && (
          <div className="flex flex-col gap-2 mb-4">
            {datasets.map((d, i) => (
              <div key={i} className="flex flex-col gap-1.5 border border-border rounded-md px-3 py-2">
              <div className="flex items-center gap-3">
                <span className="font-mono text-[13px] text-muted shrink-0">table alias:</span>
                <input
                  type="text"
                  value={d.alias}
                  onChange={(e) => updateAlias(i, e.target.value)}
                  className="bg-canvas border border-border rounded px-2 py-1 font-mono text-sm text-accent w-32"
                />
                <span className="font-mono text-[13px] text-text truncate flex-1">
                  {d.filename}
                </span>
                <button
                  onClick={() => removeDataset(i)}
                  className="font-mono text-[13px] text-danger hover:text-danger-soft shrink-0"
                >
                  remove
                </button>
              </div>
              <DatasetPiiBadge state={pii[d.url]} />
              </div>
            ))}
          </div>
        )}

        {notice && <p className="font-mono text-sm text-warn">⚠ {notice}</p>}
        {duplicateAliases.length > 0 && (
          <p className="font-mono text-sm text-warn">
            ⚠ Two tables are named &quot;{duplicateAliases[0]}&quot; — give each a different name.
          </p>
        )}

        {showUploadSlot ? (
          <DataSourcePicker datasetNumber={datasets.length + 1} onImported={handleDatasetUploaded} onImportedMany={handleDatasetsImported} />
        ) : (
          <button
            onClick={() => setShowUploadSlot(true)}
            className="font-mono text-sm text-accent border border-accent/40 rounded-md px-3 py-1.5"
          >
            + Add another dataset
          </button>
        )}
      </div>

      {datasets.length >= 2 && (
        <div className="border border-border rounded-lg bg-panel p-5">
          <p className="font-mono text-[13px] text-muted tracking-widest mb-2">
            ASK A QUESTION ACROSS {datasets.length} DATASETS
          </p>
          <div className="flex gap-2">
            <input
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && handleRunQuery()}
              disabled={running}
              placeholder={`e.g. "top 5 ${datasets[0]?.alias ?? "rows"} joined with ${datasets[1]?.alias ?? "the other table"} by shared key"`}
              className="flex-1 bg-canvas border border-border rounded-md px-3 py-2 font-mono text-sm text-text placeholder:text-muted focus:outline-none focus:border-accent disabled:opacity-50"
            />
            <button
              onClick={handleRunQuery}
              disabled={running || !query.trim() || duplicateAliases.length > 0}
              className="px-4 py-2 rounded-md bg-accent text-canvas font-mono text-sm font-semibold disabled:opacity-40 shrink-0"
            >
              {running ? "Running..." : "Run Query"}
            </button>
          </div>
        </div>
      )}

      {running && (
        <p className="font-mono text-base text-accent animate-pulse">
          ▸ Generating SQL and querying {datasets.length} dataset(s)...
        </p>
      )}

      {result && !result.success && (
        <div className="border border-danger-border bg-danger-bg/30 rounded-lg p-4">
          <p className="font-mono text-sm text-danger mb-1">// QUERY ERROR</p>
          <p className="text-danger-soft text-base mb-3">{result.error ?? "Query failed."}</p>
          <RelationshipMap rel={result.relationships} notes={result.notes} />
          <ShowWork code={result.code} language="sql" method="generated_sql" errorDetail={result.errorDetail} label="Query that failed" />
        </div>
      )}

      {result && result.success && (
        <div className="border border-accent/40 rounded-lg bg-panel p-5">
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
          <JoinResultActions resultId={result.resultId} onAnalyze={onAnalyzeResult} onAddToJoin={handleDatasetUploaded} />
          <JoinCheck check={result.joinCheck} />
          <ShowWork code={result.code} language="sql" method="generated_sql" />
        </div>
      )}
    </div>
  );
}
