"use client";

import { useEffect, useState } from "react";
import { UploadedFile } from "@/components/FileUpload";
import RagQueryPanel from "@/components/RagQueryPanel";
import IndexProgress from "@/components/IndexProgress";
import { followIndexing, type Progress } from "@/lib/indexProgress";
import RagResultDisplay from "@/components/RagResultDisplay";
import { getOrCreateSessionId } from "@/lib/sessionId";
import { DocumentPiiNotice } from "@/components/PiiNotice";
import type { IndexJobStatus, IndexStart, RagQueryResponse, RagInsightsResponse, ExtractedTable, RagSource, DocumentPiiReport, FigureCheck } from "@/lib/pythonClient";
import { plainError } from "@/lib/plainError";

type IndexState =
  | { status: "idle" }
  | { status: "indexing" }
  | { status: "ready"; docId: string; filename: string; chunkCount: number; tables: ExtractedTable[]; piiReport: DocumentPiiReport | null; reused: boolean }
  | { status: "error"; message: string };

type ResultState =
  | { kind: "answer"; text?: string; error?: string; question: string; sources?: RagSource[]; fallbackUsed?: boolean; figureCheck?: FigureCheck | null }
  | { kind: "insights"; text?: string; error?: string; sources?: RagSource[]; fallbackUsed?: boolean; figureCheck?: FigureCheck | null }
  | null;

export default function DocumentIntelligenceTab({
  file,
  onAnalyzeTable,
}: {
  file: UploadedFile | null;
  onAnalyzeTable: (table: UploadedFile) => void;
}) {
  const [indexState, setIndexState] = useState<IndexState>({ status: "idle" });
  const [result, setResult] = useState<ResultState>(null);
  const [asking, setAsking] = useState(false);
  const [elapsed, setElapsed] = useState(0); // seconds spent indexing, shown while it runs

  const [progress, setProgress] = useState<Progress | null>(null); // the stage the server last reported

  useEffect(() => {
    if (indexState.status !== "indexing") return;
    const started = Date.now();
    setElapsed(0);
    const timer = setInterval(() => setElapsed(Math.floor((Date.now() - started) / 1000)), 500);
    return () => clearInterval(timer);
  }, [indexState.status, file]);

  useEffect(() => {
    if (!file) {
      setIndexState({ status: "idle" });
      setResult(null);
      return;
    }

    let cancelled = false;

    async function runIndex() {
      setIndexState({ status: "indexing" });
      setProgress(null);
      setResult(null);

      try {
        const sessionId = getOrCreateSessionId();
        const post = async (path: string, body: object) =>
          (await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })).json();
        const data = await followIndexing({
          start: () => post("/api/rag/index", { fileUrl: file!.url, filename: file!.filename, sessionId }) as Promise<IndexStart>,
          poll: (jobId) => post("/api/rag/index/status", { jobId, sessionId }) as Promise<IndexJobStatus>,
          onProgress: setProgress,
          stopped: () => cancelled,
        });
        if (cancelled || !data) return;

        if (data.success && data.doc_id) {
          setIndexState({
            status: "ready",
            docId: data.doc_id,
            filename: file!.filename,
            chunkCount: data.chunk_count ?? 0,
            tables: (data.tables ?? []).filter((t) => t.url), // only tables that made it to Blob successfully are actionable
            piiReport: data.piiReport ?? null,
            reused: data.reused === true,
          });
        } else {
          setIndexState({ status: "error", message: data.error ?? "Indexing failed" });
        }
      } catch (err) {
        if (cancelled) return;
        setIndexState({ status: "error", message: plainError(err) });
      }
    }

    runIndex();
    return () => {
      cancelled = true;
    };
  }, [file]);

  async function handleAsk(query: string) {
    if (indexState.status !== "ready") return;
    setAsking(true);
    setResult(null);

    try {
      const res = await fetch("/api/rag/query", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          docId: indexState.docId,
          filename: indexState.filename,
          query,
        }),
      });
      const data = (await res.json()) as RagQueryResponse;
      setResult({ kind: "answer", text: data.answer, error: data.error, question: query, sources: data.sources, fallbackUsed: data.llmFallbackUsed, figureCheck: data.figureCheck });
    } catch (err) {
      setResult({ kind: "answer", error: plainError(err), question: query });
    } finally {
      setAsking(false);
    }
  }

  async function handleGetInsights() {
    if (indexState.status !== "ready") return;
    setAsking(true);
    setResult(null);

    try {
      const res = await fetch("/api/rag/insights", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          docId: indexState.docId,
          filename: indexState.filename,
        }),
      });
      const data = (await res.json()) as RagInsightsResponse;
      setResult({ kind: "insights", text: data.insights, error: data.error, sources: data.sources, fallbackUsed: data.llmFallbackUsed, figureCheck: data.figureCheck });
    } catch (err) {
      setResult({ kind: "insights", error: plainError(err) });
    } finally {
      setAsking(false);
    }
  }

  return (
    <div className="flex flex-col gap-6">
      {!file && (
        <p className="font-mono text-base text-muted">
          ▸ Upload a document via the sidebar to get started.
        </p>
      )}

      {indexState.status === "indexing" && (
        <IndexProgress progress={progress} elapsed={elapsed} />
      )}
      {indexState.status === "ready" && (
        <p className="font-mono text-sm text-accent">
          ✓ Indexed: {indexState.filename} ({indexState.chunkCount} chunks)
          {indexState.reused && " · same file as before, so its index was reused"}
        </p>
      )}
      {indexState.status === "ready" && indexState.piiReport && <DocumentPiiNotice report={indexState.piiReport} />}
      {indexState.status === "ready" && indexState.tables.length > 0 && (
        <div className="border border-accent/40 rounded-lg bg-panel p-4">
          <p className="font-mono text-[13px] text-muted tracking-widest mb-1">
            STRUCTURED DATA DETECTED
          </p>
          <p className="font-mono text-sm text-muted mb-3">
            {indexState.tables.length} real table(s) found — analyzed as data (profiling,
            cleaning, visualizations, insights), not summarized as text, so no numbers here
            are guessed from a text description.
          </p>
          <div className="flex flex-col gap-2">
            {indexState.tables.map((table, i) => (
              <div
                key={i}
                className="flex items-center justify-between border border-border rounded-md px-3 py-2"
              >
                <div>
                  <p className="font-mono text-sm text-text">{table.title}</p>
                  <p className="font-mono text-[13px] text-muted">
                    {table.row_count} rows × {table.col_count} columns
                  </p>
                </div>
                <button
                  onClick={() =>
                    onAnalyzeTable({
                      url: table.url as string,
                      filename: `${table.title.replace(/[^a-z0-9]+/gi, "_")}.csv`,
                    })
                  }
                  className="px-3 py-1.5 rounded-md bg-accent text-canvas font-mono text-[13px] font-semibold shrink-0"
                >
                  Analyze as Data →
                </button>
              </div>
            ))}
          </div>
        </div>
      )}
      {indexState.status === "error" && (
        <p className="font-mono text-sm text-danger">✗ {indexState.message}</p>
      )}

      <RagQueryPanel
        disabled={indexState.status !== "ready" || asking}
        onSubmit={handleAsk}
        onGetInsights={handleGetInsights}
      />

      {asking && (
        <p className="font-mono text-base text-accent animate-pulse">
          ▸ Retrieving relevant passages and generating answer...
        </p>
      )}

      {result && result.kind === "answer" && (
        <div>
          <p className="font-mono text-[13px] text-muted mb-2">Q: {result.question}</p>
          <RagResultDisplay kind="answer" text={result.text} error={result.error} sources={result.sources} fallbackUsed={result.fallbackUsed} figureCheck={result.figureCheck} />
        </div>
      )}
      {result && result.kind === "insights" && (
        <RagResultDisplay kind="insights" text={result.text} error={result.error} sources={result.sources} fallbackUsed={result.fallbackUsed} figureCheck={result.figureCheck} />
      )}
    </div>
  );
}
