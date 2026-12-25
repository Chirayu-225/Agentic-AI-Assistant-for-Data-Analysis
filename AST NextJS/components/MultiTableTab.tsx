"use client";

import { CHECK_TOOLTIPS } from "@/lib/checkTooltips";
import { useEffect, useState } from "react";
import type { UploadedFile } from "@/components/FileUpload";
import DataSourcePicker, { ImportedDataset } from "@/components/DataSourcePicker";
import { useWorkspace } from "@/components/OpenWorkspace";
import JoinResult, { RelationshipMap } from "@/components/JoinResult";
import type { JoinFile } from "@/components/OpenFile";
import SaveNote from "@/components/SaveNote";
import ShowWork from "@/components/ShowWork";
import { TablePiiNotice } from "@/components/PiiNotice";
import SentToAi from "@/components/SentToAi";
import type { MultiTableQueryResponse, PiiReport, PiiScanResponse } from "@/lib/pythonClient";
import { plainError } from "@/lib/plainError";
import { ask } from "@/lib/ask";
import { useStillOpen } from "@/lib/useStillOpen";
import { LONGEST_QUESTION } from "@/lib/limits";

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

export default function MultiTableTab({
  onAnalyzeResult,
  preset,
}: {
  onAnalyzeResult: (file: UploadedFile) => void;
  /** Opened on the History page: the datasets of a saved join with its question, or, without a question, one more to add. */
  preset?: { files: JoinFile[]; question?: string } | null;
}) {
  const [datasets, setDatasets] = useState<RegisteredDataset[]>([]);
  const [showUploadSlot, setShowUploadSlot] = useState(true);
  const { mayChange } = useWorkspace();
  const [query, setQuery] = useState("");
  const [running, setRunning] = useState(false);
  const tables = datasets.map((d) => d.url).join("\n");
  const sent = useStillOpen(tables);
  const [result, setResult] = useState<MultiTableQueryResponse | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  // Personal-data report per dataset, keyed by url (uploads are content-addressed, so one scan per file).
  const [pii, setPii] = useState<Record<string, PiiState>>({});

  useEffect(() => setRunning(false), [tables]); // a question about other tables is not waited for here

  useEffect(() => {
    if (!preset) return;
    if (preset.question === undefined) {
      handleDatasetsImported(preset.files);
      return;
    }
    setDatasets(preset.files.map((f) => ({ url: f.url, filename: f.filename, alias: f.alias || defaultAliasFromFilename(f.filename) })));
    setQuery(preset.question);
    setResult(null);
    setNotice(null);
    setShowUploadSlot(false);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- once for each time something is opened
  }, [preset]);

  useEffect(() => {
    const pending = datasets.filter((d) => !(d.url in pii));
    if (pending.length === 0) return;
    setPii((prev) => ({ ...prev, ...Object.fromEntries(pending.map((d) => [d.url, { status: "checking" } as PiiState])) }));
    for (const d of pending) {
      ask("/api/pii-scan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ fileUrl: d.url, filename: d.filename }),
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
    const still = sent();
    setRunning(true);
    setResult(null);
    try {
      const response = await ask("/api/multi-table/query", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          datasets: datasets.map((d) => ({ alias: d.alias, fileUrl: d.url, filename: d.filename })),
          query: query.trim(),
        }),
      });
      const data = (await response.json()) as MultiTableQueryResponse;
      if (still()) setResult(data);
    } catch (err) {
      if (still()) setResult({ success: false, error: plainError(err) });
    } finally {
      if (still()) setRunning(false);
    }
  }

  return (
    <div className="flex flex-col gap-6">
      <div className="border border-border rounded-lg bg-panel p-5">
        <p className="font-mono text-sm text-accent tracking-widest mb-1">
          // MULTI-DATASET QUERY
        </p>
        <p className="font-mono text-sm text-muted mb-4">
          {mayChange ? "Add 2 or more datasets — upload a file, paste a Google Drive link, or connect a PostgreSQL or MySQL table — give each a short name, then ask" : "Ask"} a question that spans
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
              <SentToAi item={{ fileUrl: d.url, filename: d.filename, join: true }} />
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

        {!mayChange ? null : showUploadSlot ? (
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
              maxLength={LONGEST_QUESTION}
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
        <>
          <SaveNote saved={result.saved} />
          <JoinResult result={result} onAnalyze={onAnalyzeResult} onAddToJoin={handleDatasetUploaded} />
        </>
      )}
    </div>
  );
}
