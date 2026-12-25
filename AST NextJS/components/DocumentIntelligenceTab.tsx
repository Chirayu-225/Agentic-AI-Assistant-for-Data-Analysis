"use client";

import { useEffect, useState } from "react";
import { UploadedFile } from "@/components/FileUpload";
import type { OpenedDocument } from "@/components/OpenFile";
import RagQueryPanel from "@/components/RagQueryPanel";
import IndexProgress from "@/components/IndexProgress";
import { followIndexing, type Progress } from "@/lib/indexProgress";
import RagResultDisplay from "@/components/RagResultDisplay";
import { DocumentPiiNotice } from "@/components/PiiNotice";
import type {
  IndexJobStatus,
  IndexStart,
  OpenDocumentResponse,
  RagQueryResponse,
  RagInsightsResponse,
  ExtractedTable,
  RagSource,
  DocumentPiiReport,
  FigureCheck,
} from "@/lib/pythonClient";
import SentToAi from "@/components/SentToAi";
import { plainError } from "@/lib/plainError";
import { ask } from "@/lib/ask";
import { useStillOpen } from "@/lib/useStillOpen";

type IndexState =
  | { status: "idle" }
  | { status: "indexing" }
  | {
      status: "ready";
      docId: string;
      filename: string;
      chunkCount: number;
      tables: ExtractedTable[];
      piiReport: DocumentPiiReport | null;
      reused: boolean;
      kept: boolean; // opened from the user's documents: its index and report are the kept ones
    }
  | { status: "error"; message: string; canIndexAgain: boolean; inQueue?: boolean }; // inQueue: it is still going to be indexed

type ResultState =
  | { kind: "answer"; text?: string; error?: string; question: string; sources?: RagSource[]; fallbackUsed?: boolean; figureCheck?: FigureCheck | null }
  | { kind: "insights"; text?: string; error?: string; sources?: RagSource[]; fallbackUsed?: boolean; figureCheck?: FigureCheck | null }
  | null;

export default function DocumentIntelligenceTab({
  file,
  onAnalyzeTable,
}: {
  file: UploadedFile | OpenedDocument | null;
  onAnalyzeTable: (table: UploadedFile) => void;
}) {
  const [indexState, setIndexState] = useState<IndexState>({ status: "idle" });
  // How often the user asked to index this very file again. Another file starts from 0.
  const [retry, setRetry] = useState<{ of: UploadedFile | OpenedDocument; n: number; look?: boolean } | null>(null); // look: only see how it is going
  const again = retry && retry.of === file ? retry.n : 0;
  const look = again > 0 && retry?.look === true;
  const [result, setResult] = useState<ResultState>(null);
  const [asking, setAsking] = useState(false);
  const sent = useStillOpen(file);
  const [elapsed, setElapsed] = useState(0); // seconds spent indexing, shown while it runs

  const [progress, setProgress] = useState<Progress | null>(null); // the stage the server last reported
  const [job, setJob] = useState<string | null>(null); // what is being indexed now, so that it can be cancelled

  useEffect(() => {
    if (indexState.status !== "indexing") return;
    const started = Date.now();
    setElapsed(0);
    const timer = setInterval(() => setElapsed(Math.floor((Date.now() - started) / 1000)), 500);
    return () => clearInterval(timer);
  }, [indexState.status, file]);

  useEffect(() => {
    setAsking(false); // a question about the document before is not waited for here
    if (!file) {
      setIndexState({ status: "idle" });
      setResult(null);
      return;
    }

    let cancelled = false;

    async function runIndex() {
      setIndexState({ status: "indexing" });
      setProgress(null);
      setJob(null);
      setResult(null);

      try {
        const post = async (path: string, body: object) =>
          (await ask(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })).json();
        // A kept document is opened, not indexed: its index, its report and its tables are the stored ones.
        const kept = file && "documentId" in file && again === 0 ? file : null;
        const follow = (start: () => Promise<IndexStart>) =>
          followIndexing({
            start,
            onStarted: setJob,
            poll: (jobId) => post("/api/rag/index/status", { jobId }) as Promise<IndexJobStatus>,
            onProgress: setProgress,
            stopped: () => cancelled,
          });
        let data: Awaited<ReturnType<typeof followIndexing>>;
        if (kept) {
          const opened = kept.opened ?? ((await post(`/api/documents/${encodeURIComponent(kept.documentId)}/open`, {})) as OpenDocumentResponse);
          // Still in the queue or being indexed: shown as it goes on, not refused.
          data = opened.status === "indexing" ? await follow(async () => ({ success: true, jobId: kept.documentId })) : opened;
        } else {
          data = await follow(() => post("/api/rag/index", { fileUrl: file!.url, filename: file!.filename, again: again > 0 && !look }) as Promise<IndexStart>);
        }
        if (cancelled || !data) return;

        if (data.success && data.doc_id) {
          setIndexState({
            status: "ready",
            docId: data.doc_id,
            filename: data.filename ?? file!.filename,
            chunkCount: data.chunk_count ?? 0,
            tables: (data.tables ?? []).filter((t) => t.url), // only tables that were stored are actionable
            piiReport: data.piiReport ?? null,
            reused: data.reused === true && !kept,
            kept: kept !== null,
          });
        } else {
          setIndexState({ status: "error", message: data.error ?? "Indexing failed", canIndexAgain: data.canIndexAgain === true || data.inQueue === true, inQueue: data.inQueue });
        }
      } catch (err) {
        if (cancelled) return;
        setIndexState({ status: "error", message: plainError(err), canIndexAgain: false });
      }
    }

    runIndex();
    return () => {
      cancelled = true;
    };
  }, [file, again, look]);

  async function handleCancel() {
    if (!job) return;
    // The next answer about the job says that it was cancelled, or that it was finished just before.
    await ask("/api/rag/index/cancel", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ jobId: job }) }).catch(() => {});
  }

  async function handleAsk(query: string) {
    if (indexState.status !== "ready") return;
    const still = sent();
    setAsking(true);
    setResult(null);

    try {
      const res = await ask("/api/rag/query", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          docId: indexState.docId,
          filename: indexState.filename,
          query,
        }),
      });
      const data = (await res.json()) as RagQueryResponse;
      if (still()) setResult({ kind: "answer", text: data.answer, error: data.error, question: query, sources: data.sources, fallbackUsed: data.llmFallbackUsed, figureCheck: data.figureCheck });
    } catch (err) {
      if (still()) setResult({ kind: "answer", error: plainError(err), question: query });
    } finally {
      if (still()) setAsking(false);
    }
  }

  async function handleGetInsights() {
    if (indexState.status !== "ready") return;
    const still = sent();
    setAsking(true);
    setResult(null);

    try {
      const res = await ask("/api/rag/insights", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          docId: indexState.docId,
          filename: indexState.filename,
        }),
      });
      const data = (await res.json()) as RagInsightsResponse;
      if (still()) setResult({ kind: "insights", text: data.insights, error: data.error, sources: data.sources, fallbackUsed: data.llmFallbackUsed, figureCheck: data.figureCheck });
    } catch (err) {
      if (still()) setResult({ kind: "insights", error: plainError(err) });
    } finally {
      if (still()) setAsking(false);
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
        <IndexProgress progress={progress} elapsed={elapsed} onCancel={job ? handleCancel : undefined} />
      )}
      {indexState.status === "ready" && (
        <p className="font-mono text-sm text-accent">
          ✓ Indexed: {indexState.filename} ({indexState.chunkCount} chunks)
          {indexState.reused && " · same file as before, so its index was reused"}
          {indexState.kept && " · opened from your documents, without indexing it again"}
        </p>
      )}
      {indexState.status === "ready" && indexState.piiReport && <DocumentPiiNotice report={indexState.piiReport} />}
      {indexState.status === "ready" && <SentToAi item={{ docId: indexState.docId }} />}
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
                      filename: table.name ?? `${table.title}.csv`,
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
        <div className="flex flex-col items-start gap-3">
          <p className="font-mono text-sm text-danger">✗ {indexState.message}</p>
          {indexState.canIndexAgain && file && (
            <button
              type="button"
              onClick={() => setRetry({ of: file, n: again + 1, look: indexState.inQueue })}
              className="px-4 py-2 rounded-md border border-accent/60 text-accent font-mono text-sm"
            >
              {indexState.inQueue ? "Check again" : "Index again"}
            </button>
          )}
        </div>
      )}

      <RagQueryPanel
        disabled={indexState.status !== "ready" || asking}
        onSubmit={handleAsk}
        onGetInsights={handleGetInsights}
        suggestion={file?.question}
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
