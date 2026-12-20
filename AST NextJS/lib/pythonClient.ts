/**
 * lib/pythonClient.ts — the ONLY place that talks to the Python service.
 *
 * Two env vars required (see .env.example):
 *   PYTHON_SERVICE_URL   — e.g. https://your-python-service.onrender.com
 *   PYTHON_SERVICE_SECRET — a shared secret, checked by the Python service
 *
 * WHY THE SHARED SECRET
 *   Render's free tier has no private networking between services — the
 *   Python service is reachable on the open internet the same as this
 *   Next.js app is. Without a secret, anyone who finds that URL could call
 *   your sandboxed exec endpoint directly, bypassing this app's auth/rate
 *   limiting entirely. The Python service should reject any request
 *   missing or mismatching this header — see the FastAPI wrapper's
 *   dependency for the corresponding check.
 */

import { NextResponse } from "next/server";

const PYTHON_SERVICE_URL = process.env.PYTHON_SERVICE_URL?.replace(/\/+$/, "");
const PYTHON_SERVICE_SECRET = process.env.PYTHON_SERVICE_SECRET;

if (!PYTHON_SERVICE_URL || !PYTHON_SERVICE_SECRET) {
  // Fails loudly at import time in dev rather than silently 500ing later.
  console.warn(
    "[pythonClient] PYTHON_SERVICE_URL or PYTHON_SERVICE_SECRET is not set — " +
      "requests to the Python service will fail. See .env.example."
  );
}

// Default timeout for most calls. analysis_service.py gives chart-generation
// queries up to 25s (Windows spawn cold-start overhead in local dev) — this
// MUST stay above that, or Next.js aborts the fetch first and you see a
// generic timeout error here instead of Python's own, more specific one.
const FETCH_TIMEOUT_MS = 35_000;

// Every route that calls a language model gets a little more time than the Python service's own request
// budget for it (REQUEST_DEADLINE_S 120 s, CLEANING_AGENT_DEADLINE_S 180 s, AUTO_ANALYZE_DEADLINE_S 300 s),
// so the backend gives up first and the user sees its plain message instead of a generic client abort.
// Keep these about 10 s above the backend numbers if those are changed.
const MODEL_TIMEOUT_MS = 130_000;
const CLEAN_AGENT_MODEL_TIMEOUT_MS = 190_000;
const AUTO_ANALYZE_MODEL_TIMEOUT_MS = 310_000;

export interface AnalyzeRequest {
  fileUrl: string; // "local://<id>" from /api/upload (or any http(s) URL) — the Python service loads the file from here
  filename: string;
  query: string;
  sessionId: string; // per-user namespace — see the isolation work in sandbox_proxy/rag_engine
}

export interface AnalyzeResponse {
  success: boolean;
  resultType: "table" | "scalar" | "chart" | "error";
  resultData: unknown; // shape depends on resultType — table rows, a number/string, or a Plotly figure JSON
  error?: string;
  errorDetail?: string; // the calculation's own technical error; shown only in the code panel the user opens
  // How the answer was produced — replaces the old HIGH/MEDIUM/LOW
  // "confidence", which only measured whether code ran, not correctness.
  code?: string;
  method?: "shortcut" | "generated_python" | "generated_sql" | "query_plan" | "profile";
  basis?: string;
  description?: string; // method "profile": a plain description assembled from the table's own facts
  unmappable?: boolean; // the question could not be turned into a calculation; `error` suggests others
  rowsAnalyzed?: number | null;
  resultRows?: number | null;
  llmFallbackUsed?: boolean; // true when the backup model produced this answer
}

export interface RagIndexRequest {
  fileUrl: string;
  filename: string;
  sessionId: string;
}

export interface ExtractedTable {
  title: string;
  page: number;
  row_count: number;
  col_count: number;
  preview: Record<string, unknown>[];
  csv_base64?: string; // present only if the Blob upload step failed
  url?: string; // Vercel Blob URL — present on success, ready to feed straight into the CSV Analysis pipeline
}

export interface RagIndexResponse {
  success: boolean;
  doc_id?: string;
  filename?: string;
  char_count?: number;
  chunk_count?: number;
  word_count?: number;
  tables?: ExtractedTable[];
  piiReport?: DocumentPiiReport | null;
  reused?: boolean; // the same file was indexed earlier in this session, so its index was used again
  error?: string;
}

export interface IndexStart {
  success: boolean;
  jobId?: string;
  error?: string;
}

/** One answer about an indexing job (rag/index_jobs.py). */
export interface IndexJobStatus {
  status?: "running" | "done" | "lost";
  stage?: string;
  done?: number; // passages embedded so far, and of how many
  total?: number;
  elapsed?: number; // seconds
  result?: RagIndexResponse; // when done
  error?: string;
}

/** pii_redaction.scan_text: counts + MASKED examples only, never a full value. */
export interface DocumentPiiReport {
  kind: "document";
  risk: "none" | "medium" | "high";
  totalFound: number;
  categories: Record<string, { count: number; examples: string[] }>;
  sectionsWithPii: number | null;
  sectionCount: number | null;
  scannedChars: number;
  totalChars: number;
  truncated: boolean;
  namesDetected: boolean;
  summary: string;
}

export interface RagQueryRequest {
  docId: string;
  filename: string;
  query: string;
}

export interface RagSource {
  passage: number;
  text: string;
  distance?: number | null;
}

/** Which numbers in an answer stand in the passages it cites (rag/figure_check.py). Absent when there are none. */
export interface FigureCheck {
  status: "found" | "missing";
  missing: string[];
}

export interface RagQueryResponse {
  success: boolean;
  answer?: string;
  sources?: RagSource[];
  figureCheck?: FigureCheck | null;
  error?: string;
  llmFallbackUsed?: boolean;
}

export interface RagInsightsRequest {
  docId: string;
  filename: string;
}

export interface RagInsightsResponse {
  success: boolean;
  insights?: string;
  sources?: RagSource[]; // the passages the insights were drawn from
  figureCheck?: FigureCheck | null;
  error?: string;
  llmFallbackUsed?: boolean;
}

export interface SchemaColumn {
  column: string;
  dtype: string;
  nulls: number;
}

export interface ProfileRequest {
  fileUrl: string;
  filename: string;
}

export interface ProfileResponse {
  success: boolean;
  filename?: string;
  totalRows?: number;
  totalColumns?: number;
  numericCols?: number;
  nullValues?: number;
  schema?: SchemaColumn[];
  preview?: Record<string, unknown>[];
  previewCount?: number;
  piiReport?: PiiReport | null;
  error?: string;
}

export interface PiiFlaggedColumn {
  column: string;
  severity: "high" | "medium" | "low";
  categories: Record<string, { count: number; pct: number }>;
  nameHint: "personal" | "review" | null;
  withheldFromLlm: boolean;
}

export interface PiiReport {
  risk: "none" | "low" | "medium" | "high";
  flaggedColumns: PiiFlaggedColumn[];
  summary: string;
  scannedValuesPerColumn: number;
}

export interface PiiScanRequest {
  fileUrl: string;
  filename: string;
  sessionId?: string;
}

export interface PiiScanResponse {
  success: boolean;
  filename?: string;
  piiReport?: PiiReport;
  sampledRows?: number | null; // set when a large CSV was checked from its first N rows
  error?: string;
}

export interface CleanRequest {
  fileUrl: string;
  filename: string;
}

export interface CleanResponse {
  success: boolean;
  filename?: string;
  log?: string[];
  actions?: CleanAction[]; // the same log, one entry per action, each naming its column(s) and row count
  before?: { rows: number; columns: number; nullValues: number };
  after?: { rows: number; columns: number; nullValues: number };
  schema?: SchemaColumn[];
  preview?: Record<string, unknown>[];
  previewCount?: number;
  error?: string;
}

export interface CleanAction {
  columns: string[]; // empty: an action on whole rows
  text: string;
  rows: number | null;
  warn: boolean;
  kind?: "missing" | "other"; // "missing": blanks left in the column by this step
}

export interface AgentSummary {
  repaired: number;
  filled: number;
  duplicatesRemoved: number;
  flagColumns: number;
  keptMinutes: number | null;
  missingLeft: number;
  columns: { column: string; change: string; rows: number }[];
  flags: { column: string; meaning: string }[];
  details: { column: string; text: string }[];
}

export interface DataCheckCard {
  reason: "format_drift" | "format_variance" | "encoding_artifact";
  column: string | number;
  column_index: number;
  signature: string | null;
  count: number;
  of: number;
  example: string;
  message: string;
  kinds?: string[];
}

export interface DataChecksResponse {
  success: boolean;
  filename?: string;
  nRows?: number;
  cards?: DataCheckCard[];
  columns?: Record<string, unknown>[];
  error?: string;
}

export class RateLimitedError extends Error {
  retryAfterSeconds: number;
  constructor(retryAfterSeconds: number) {
    super(`Too many requests. Please wait ${retryAfterSeconds}s and try again.`);
    this.name = "RateLimitedError";
    this.retryAfterSeconds = retryAfterSeconds;
  }
}

/** Shown when a request reaches this app without what it needs: only a stale page or a hand-made request does that. */
export const INCOMPLETE_REQUEST = "Something was missing from that request. Reload the page and try again.";

/** Why a call to the Python service failed, in words for the user. The technical text goes to the server log. */
function plainReason(err: unknown): string {
  const name = (err as Error)?.name;
  if (name === "TimeoutError" || name === "AbortError") return "It took too long and was stopped. Please try again.";
  return "Please try again in a moment.";
}

/**
 * Shared catch-block response for every route that forwards to the Python
 * service. A rate-limit rejection becomes a real HTTP 429 with Retry-After
 * (the user did nothing wrong and the service is fine); anything else keeps
 * a 502 with "<label>." and a plain reason; the technical message is logged.
 */
export function upstreamErrorResponse(err: unknown, label: string): NextResponse {
  if (err instanceof RateLimitedError) {
    return NextResponse.json(
      { error: err.message },
      { status: 429, headers: { "Retry-After": String(err.retryAfterSeconds) } }
    );
  }
  console.error(`[pythonClient] ${label}:`, err);
  return NextResponse.json({ error: `${label}. ${plainReason(err)}` }, { status: 502 });
}

async function callPythonService<TResponse>(
  path: string,
  body: unknown,
  timeoutMs: number = FETCH_TIMEOUT_MS
): Promise<TResponse> {
  const res = await fetch(`${PYTHON_SERVICE_URL}${path}`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-Service-Secret": PYTHON_SERVICE_SECRET ?? "",
    },
    body: JSON.stringify(body),
    signal: AbortSignal.timeout(timeoutMs),
  });

  if (res.status === 429) {
    // The Python service's rate limiter (rate_limiter.py) said slow down.
    // This is a normal, expected outcome — not an outage — so it gets its
    // own error type and a plain-language message instead of a raw
    // "Python service error (429): {...json...}" string.
    const retryAfter = Number(res.headers.get("Retry-After")) || 30;
    throw new RateLimitedError(retryAfter);
  }

  if (!res.ok) {
    const text = await res.text().catch(() => "");
    throw new Error(`Python service error (${res.status}): ${text || res.statusText}`);
  }

  return res.json() as Promise<TResponse>;
}

// ── File upload (replaces the Vercel Blob direct-upload step) ────────────────
// The browser sends the file to /api/upload, which streams it here to the
// Python service's POST /upload. The service stores it on local disk and
// returns {url: "local://<id>"}; every other call keeps taking that string as
// `fileUrl`, so nothing downstream had to change. Large files are streamed, not
// buffered, so memory stays flat regardless of size.
const UPLOAD_TIMEOUT_MS = 10 * 60_000;

export class UploadRejectedError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.name = "UploadRejectedError";
    this.status = status;
  }
}

export interface UploadResult {
  url: string;
  bytes: number;
}

export async function uploadToPython(
  body: ReadableStream<Uint8Array> | Uint8Array,
  filename: string,
  declaredSize?: string
): Promise<UploadResult> {
  const init: RequestInit & { duplex?: "half" } = {
    method: "POST",
    headers: {
      "Content-Type": "application/octet-stream",
      "X-Service-Secret": PYTHON_SERVICE_SECRET ?? "",
      "X-Filename": encodeURIComponent(filename),
      // The browser's own file.size, so the backend can reject a truncated upload.
      ...(declaredSize && /^\d+$/.test(declaredSize) ? { "X-File-Size": declaredSize } : {}),
    },
    body: body as BodyInit,
    signal: AbortSignal.timeout(UPLOAD_TIMEOUT_MS),
  };
  // Node's fetch requires this flag when the body is a stream.
  if (!(body instanceof Uint8Array)) init.duplex = "half";

  const res = await fetch(`${PYTHON_SERVICE_URL}/upload`, init);

  if (res.status === 429) {
    throw new RateLimitedError(Number(res.headers.get("Retry-After")) || 30);
  }
  if (!res.ok) {
    const text = await res.text().catch(() => "");
    let message = "The file could not be stored. Please try again.";
    try {
      const j = JSON.parse(text);
      message = j.error || j.detail || message;
    } catch {
      console.error(`[pythonClient] upload failed (${res.status}): ${text || res.statusText}`);
    }
    throw new UploadRejectedError(message, res.status);
  }
  const j = (await res.json()) as { url: string; bytes: number };
  return { url: j.url, bytes: j.bytes };
}

export function analyzeCsv(req: AnalyzeRequest): Promise<AnalyzeResponse> {
  return callPythonService<AnalyzeResponse>("/analyze", req, MODEL_TIMEOUT_MS);
}

// Indexing is a background job: neither call waits for it (lib/indexProgress.ts does the waiting, in the page).
export function startIndexing(req: RagIndexRequest): Promise<IndexStart> {
  return callPythonService<IndexStart>("/rag/index/start", req);
}

export function indexStatus(req: { jobId: string; sessionId: string }): Promise<IndexJobStatus> {
  return callPythonService<IndexJobStatus>("/rag/index/status", req);
}

export function scanPii(req: PiiScanRequest): Promise<PiiScanResponse> {
  return callPythonService<PiiScanResponse>("/pii/scan", req);
}

export function queryDocument(req: RagQueryRequest): Promise<RagQueryResponse> {
  return callPythonService<RagQueryResponse>("/rag/query", req, MODEL_TIMEOUT_MS);
}

export function getDocumentInsights(req: RagInsightsRequest): Promise<RagInsightsResponse> {
  return callPythonService<RagInsightsResponse>("/rag/insights", req, MODEL_TIMEOUT_MS);
}

// /profile and /clean both do real work before any LLM call: read_tabular_file()
// on the Python side, which for a multi-sheet Excel workbook means real
// openpyxl/pandas parse time (was much worse before file_reader.py's
// sheet-selection fix — see that file's _pick_best_excel_sheet docstring
// for the live bug this was filed from: a 5-sheet, 18MB workbook took
// 42s just to pick which sheet to use, well past the old default 35s
// here, which is exactly what "Profiling service unavailable: The
// operation was aborted due to timeout" meant — our own client-side
// abort firing before Python ever got to answer, same as INDEX_TIMEOUT_MS's
// note above). Even after that fix, a large single sheet still takes
// real time to parse (that same workbook's winning sheet alone: ~24s) —
// this constant gives that genuine parse time headroom instead of
// assuming a CSV-speed read.
const FILE_READ_TIMEOUT_MS = 150_000; // large Excel workbooks can take 60s+ to parse; was 60_000

export function getProfile(req: ProfileRequest): Promise<ProfileResponse> {
  return callPythonService<ProfileResponse>("/profile", req, FILE_READ_TIMEOUT_MS);
}

export interface CleanAgentRequest {
  fileUrl: string;
  filename: string;
  sessionId: string;
}

export interface DataQualityDefect {
  column: string;
  type: string;
  evidence: string;
  action: string;
}

export interface CleanAgentResponse {
  success: boolean;
  filename?: string;
  ruleLog?: string[];
  defects?: DataQualityDefect[];
  agentUsed?: boolean;
  reasoning?: string[];
  before?: { rows: number; columns: number; nullValues: number };
  after?: { rows: number; columns: number; nullValues: number };
  preview?: Record<string, unknown>[];
  previewCount?: number;
  error?: string;
  // Set by the backend's verifier, which checks the model's fix against the table it ran on. All optional so an
  // older response (without them) still type-checks and renders.
  applied?: boolean; // true if at least one safe change was applied
  reverted?: string[]; // plain-English summaries, e.g. "state: 1,267 existing values would have been blanked"
  keptChanges?: AgentKeptChange[];
  newColumns?: string[]; // flag columns the agent added (their empty cells are not counted in nullValues)
  message?: string; // the one-line summary built from the verifier result
  fill?: AgentFillSummary; // what the agent filled first, and the questions it could not answer itself
  validators?: AgentValidatorSummary; // the deterministic value repairs that ran after the fill (no model involved)
  scaleReview?: ScaleReviewItem[]; // columns with a few values exactly 1000x too large: a question, never a change
  summary?: AgentSummary; // counts, per-column changes, flag columns and details, for the report layout
  missingAfter?: Record<string, number>; // blanks left per original column in the table the agent produced
  llmFallbackUsed?: boolean; // true when the backup model produced (part of) this report
}

export interface ScaleReviewItem {
  column: string;
  count: number;
  typical: number | null;
  examples: { row: number | null; value: number; suggested: number }[];
}

export interface ScaleFixResponse {
  success: boolean;
  changed?: number;
  before?: { rows: number; columns: number; nullValues: number };
  after?: { rows: number; columns: number; nullValues: number };
  message?: string;
  error?: string;
}

export function scaleFix(req: { fileUrl: string; filename: string; sessionId: string; columns: string[] }): Promise<ScaleFixResponse> {
  return callPythonService<ScaleFixResponse>("/clean/scale", req, FILE_READ_TIMEOUT_MS);
}

export interface AgentRepairExample {
  row: number;
  before: string | number | null;
  after: string | number | null; // null = left blank
}

export interface AgentRepair {
  column: string;
  rule: string; // e.g. "impossible_negative", "future_date", "mixed_date_formats", "unit_in_text", "swapped_values"
  action: string; // "blanked" | "converted" | "rescaled" | "parsed" | "swapped back" | "dropped" | ...
  count: number;
  evidence: string; // plain English: what in the table justified the repair
  examples: AgentRepairExample[]; // at most three
}

export interface AgentValidatorSummary {
  entries: AgentRepair[];
  changed: number; // cells changed
  rowsDropped: number;
  kept?: boolean | null; // true = the repaired table is used for the user's questions
}

export interface AgentFillSummary {
  filled: FilledColumn[];
  skipped: SkippedColumn[]; // kind "no_evidence" = a question for the user (fill with "Unknown" or leave empty)
  totalFilled: number;
  remainingText: number;
  kept?: boolean | null; // true = the filled table is used for the user's questions
}

export interface AgentKeptChange {
  column: string;
  count: number; // cells tidied, or rows for an added column
  kind: "tidied" | "added";
}

export function getCleaningReport(req: CleanRequest): Promise<CleanResponse> {
  // Same read_tabular_file() cost as /profile, same reasoning — see
  // FILE_READ_TIMEOUT_MS's comment above.
  return callPythonService<CleanResponse>("/clean", req, FILE_READ_TIMEOUT_MS);
}

export function getDataChecks(req: CleanRequest): Promise<DataChecksResponse> {
  return callPythonService<DataChecksResponse>("/data-checks", req, FILE_READ_TIMEOUT_MS);
}

export interface FillMissingRequest {
  fileUrl: string;
  filename: string;
  sessionId: string;
  unknown?: boolean; // also label every text blank nothing in the file can fill with "Unknown"
  unknownColumns?: string[]; // label just these columns' text blanks "Unknown" (the user's per-column answer)
}

export interface FilledColumn {
  column: string;
  count: number;
  method: "inferred" | "median" | "text" | "derived";
  value: number | string;
  from?: string; // for "inferred": the column that proved the value
}

export interface SkippedColumn {
  column: string;
  count: number;
  reason: string;
  kind?: string; // "no_evidence" for blanks nothing in the file can fill
  numeric?: boolean; // true for a number column: it cannot be filled with "Unknown", so it is shown as a note
}

export interface FillMissingResponse {
  success: boolean;
  filename?: string;
  before?: { rows: number; columns: number; nullValues: number };
  after?: { rows: number; columns: number; nullValues: number };
  filled?: FilledColumn[];
  skipped?: SkippedColumn[];
  remainingText?: number; // text blanks left because nothing in the file tells us the value
  message?: string;
  error?: string;
  missingAfter?: Record<string, number>; // blanks left per column after this fill
}

// Deterministic fill of the remaining blanks (no model): the column median for numbers, "Unknown" for text.
export function fillMissing(req: FillMissingRequest): Promise<FillMissingResponse> {
  return callPythonService<FillMissingResponse>("/clean/fill", req, FILE_READ_TIMEOUT_MS);
}

// ── Audit trail: every change the pipeline made, row by row (audit_service.py) ──────────────────────────────────────
export interface AuditEntry {
  stage: string;
  rule: string;
  action: "changed" | "blanked" | "filled" | "removed";
  row: number; // the row in the user's file as a spreadsheet shows it (header = row 1)
  key: string;
  column: string | null;
  before: string;
  after: string;
}

export interface AuditRuleRow {
  stage: string;
  rule: string;
  action: string;
  column: string | null;
  count: number;
  evidence: string;
}

export interface AuditDuplicateGroup {
  rows: number[];
  count: number;
  values: Record<string, string>;
}

export interface AuditSummary {
  scope: "clean" | "agent";
  filename: string;
  stages: string[];
  totals: {
    cellsChanged: number;
    cellsBlanked: number;
    cellsFilled: number;
    rowsRemoved: number;
    rowsTouched: number;
    rowsRaw: number;
    rowsFinal: number;
    columnsDropped: string[];
    columnsAdded: string[];
  };
  byRule: AuditRuleRow[];
  conversions: { stage: string; column: string; count: number; to: string }[];
  unexplained: { count: number; examples: { row: number; column: string | null; before: string; after: string }[]; checked: boolean; reason: string };
  duplicates: { groups: number; rows: number; extra: number; sample: AuditDuplicateGroup[] };
  entryCount: number;
  truncated: boolean;
  notes: string[];
  builtAt?: string; // when the audit was recorded (ISO time); every step is recorded in that one pass
}

export interface AuditRequest {
  fileUrl: string;
  filename: string;
  sessionId: string;
  scope?: "clean" | "agent";
  offset?: number;
  limit?: number;
  rule?: string;
  column?: string;
  action?: string;
  q?: string;
  refresh?: boolean;
}

export interface AuditResponse {
  success: boolean;
  summary?: AuditSummary;
  total?: number;
  offset?: number;
  entries?: AuditEntry[];
  error?: string;
}

export interface RemoveDuplicatesResponse {
  success: boolean;
  removed?: number;
  rows?: number;
  before?: { rows: number; columns: number; nullValues: number };
  after?: { rows: number; columns: number; nullValues: number };
  message?: string;
  error?: string;
}

export function getAudit(req: AuditRequest): Promise<AuditResponse> {
  return callPythonService<AuditResponse>("/clean/audit", req, FILE_READ_TIMEOUT_MS);
}

export async function getAuditCsv(req: AuditRequest): Promise<string> {
  const res = await fetch(`${PYTHON_SERVICE_URL}/clean/audit/csv`, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Service-Secret": PYTHON_SERVICE_SECRET ?? "" },
    body: JSON.stringify(req),
    signal: AbortSignal.timeout(FILE_READ_TIMEOUT_MS),
  });
  if (!res.ok) throw new Error(`Python service error (${res.status})`);
  return res.text();
}

export function removeDuplicates(req: { fileUrl: string; filename: string; sessionId: string }): Promise<RemoveDuplicatesResponse> {
  return callPythonService<RemoveDuplicatesResponse>("/clean/duplicates", req, FILE_READ_TIMEOUT_MS);
}

// LIVE BUG: a 5-sheet, 18MB workbook (hotel_revenue_historical_full-2.xlsx,
// the same file that filed the /profile timeout above) took 46253ms here
// and got aborted at the old 45s ceiling — "Cleaning agent service
// unavailable: The operation was aborted due to timeout", again our own
// client-side abort, not a Python crash (backend log showed the request
// reached the LLM stage and printed "[cleaning-agent] 0 defects
// diagnosed" — it was still running, just past our deadline).
//
// WHY THIS ROUTE IS SLOWER THAN /profile'S FILE_READ_TIMEOUT_MS ALONE:
// cleaning_agent.py's run_cleaning_agent() does NOT share session_cache
// (that cache only covers /analyze) and does NOT reuse the /profile or
// /clean call the user already made — it calls read_tabular_file() on
// its own, fresh, every time. So this endpoint pays that same ~24s
// large-sheet parse cost (see file_reader.py's _pick_best_excel_sheet
// docstring) EVERY time it's invoked, THEN does rule_based_clean(),
// THEN one LLM call to diagnose defects, and — only if defects are
// found — a SECOND LLM call to generate a fix plus a sandboxed exec
// (run_sandboxed(..., timeout_seconds=20)) on top of that. 45s was sized
// as if this were one LLM call over a small in-memory frame; it doesn't
// have room for a real file parse plus up to two LLM calls plus a
// sandbox exec, stacked sequentially. 120s covers the worst realistic
// case (large-sheet parse + diagnose call + fix call + a full 20s
// sandbox timeout) with headroom, same order of magnitude as this app's
// other worst-case budget (FETCH_TIMEOUT_SECONDS on the Python side is
// already 120s for exactly this class of large-file cost).
const CLEAN_AGENT_TIMEOUT_MS = CLEAN_AGENT_MODEL_TIMEOUT_MS;

export function runCleaningAgent(req: CleanAgentRequest): Promise<CleanAgentResponse> {
  return callPythonService<CleanAgentResponse>("/clean/agent", req, CLEAN_AGENT_TIMEOUT_MS);
}

export interface AutoAnalyzeRequest {
  fileUrl: string;
  filename: string;
  sessionId: string;
}

export interface AutoAnalyzeInsight {
  finding: string;
  action: string;
  // Present on verified insights: the question asked of the data, the
  // code that computed the evidence, and the computed result itself.
  question?: string;
  code?: string;
  evidence?: string;
  verified?: boolean;
}

export interface AutoAnalyzeChart {
  title: string;
  why: string;
  resultType: "chart" | "error";
  resultData: unknown; // Plotly figure JSON when resultType is "chart"
  error?: string | null; // never set on a failed chart: the detail stays in the server log
  code?: string;
  failed?: boolean; // could not be drawn: the report shows a neutral card with a "Redo analysis" button
  spec?: string; // what "Redo analysis" sends back to draw this one chart again
  limitReached?: boolean; // no redos left for this chart
}

export interface ChartRedoRequest {
  fileUrl: string;
  filename: string;
  sessionId: string;
  title: string;
  spec: string;
  why?: string;
}

export interface ChartRedoResponse {
  success: boolean;
  chart?: AutoAnalyzeChart;
  redosLeft?: number;
  error?: string; // the plain daily-cap / time-limit message
  llmFallbackUsed?: boolean;
}

// One chart again ("Redo analysis"): the same request budget as any single model-backed request.
export function redoChart(req: ChartRedoRequest): Promise<ChartRedoResponse> {
  return callPythonService<ChartRedoResponse>("/auto-analyze/chart", req, MODEL_TIMEOUT_MS);
}

export interface AutoAnalyzeResponse {
  success: boolean;
  filename?: string;
  insights?: AutoAnalyzeInsight[];
  droppedUnverified?: number;
  charts?: AutoAnalyzeChart[];
  chartsError?: string | null;
  timedOut?: boolean; // the request ran out of time part-way: what finished is returned, chartsError says how far it got
  error?: string;
  llmFallbackUsed?: boolean;
}

// Costs the most of any endpoint here: 1 LLM call for insights, 1 for the
// chart plan, then up to 3 more LLM calls + sandboxed execs (one per
// chart), all sequential. Give it more room than the cleaning agent's
// single LLM call + single sandbox exec.
const AUTO_ANALYZE_TIMEOUT_MS = AUTO_ANALYZE_MODEL_TIMEOUT_MS;

export function runAutoAnalyze(req: AutoAnalyzeRequest): Promise<AutoAnalyzeResponse> {
  return callPythonService<AutoAnalyzeResponse>("/auto-analyze", req, AUTO_ANALYZE_TIMEOUT_MS);
}

export interface FollowUpQaPair {
  question: string;
  answer: string;
  fallbackUsed?: boolean; // the backup model wrote this answer (display only)
}

export interface FollowUpRequest {
  fileUrl: string;
  filename: string;
  sessionId: string;
  insights: AutoAnalyzeInsight[];
  question: string;
  priorQa: FollowUpQaPair[];
}

export interface FollowUpResponse {
  success: boolean;
  answer?: string;
  error?: string;
  llmFallbackUsed?: boolean;
}

// LIVE BUG: same file as the /clean/agent and /profile bugs above
// (hotel_revenue_historical_full-2.xlsx) 502'd here too — "Follow-up
// service unavailable: The operation was aborted due to timeout" at
// 30522ms, just past the old 30s ceiling. Same root cause as
// /clean/agent: auto_analyze_service.answer_followup() calls
// _read_csv()/read_tabular_file() fresh on every single follow-up
// question — it does NOT share session_cache (/analyze-only) and does
// NOT reuse the file the user already loaded for the auto-analyze run
// that produced the insights being asked about. So every follow-up
// pays the same ~24s large-sheet parse cost (see file_reader.py's
// _pick_best_excel_sheet docstring) on top of up to 2 LLM calls
// (decide, then answer) plus up to 3 sandboxed code execs for the
// "explanatory angles" the decision step can request. 30s was sized
// for that LLM+sandbox work alone, assuming a cheap, already-parsed
// dataset — it was never going to survive a large multi-sheet Excel
// file's own read cost. 90s gives room for the read plus that full
// LLM/sandbox chain, mirroring the /clean/agent fix above for the
// same reason.
const FOLLOWUP_TIMEOUT_MS = MODEL_TIMEOUT_MS;

export function askFollowUp(req: FollowUpRequest): Promise<FollowUpResponse> {
  return callPythonService<FollowUpResponse>("/auto-analyze/follow-up", req, FOLLOWUP_TIMEOUT_MS);
}

export interface DatasetRef {
  alias: string;
  fileUrl: string;
  filename: string;
}

export interface MultiTableQueryRequest {
  datasets: DatasetRef[];
  query: string;
  sessionId: string;
}

export interface TableRelationships {
  links: {
    a: string;
    b: string;
    on: string[];
    basis?: "name" | "values"; // "values": linked because the values match, though the column name isn't ID-like
    kind?: string; // one-to-one | one-to-many | many-to-one | many-to-many | unknown (...)
    orphansInA?: number | null;
    orphansInB?: number | null;
    typeMismatch?: boolean;
  }[];
  groups: string[][];
  allConnected: boolean;
  unlinked: { table: string; idColumns: string[] }[];
  nameOnly?: { a: string; b: string; column: string }[]; // shared key name, but no values match
}

/** What a join did to the rows (analysis/join_check.py): facts worked out by code, with no model. */
export interface JoinCheckReport {
  tables: { table: string; rows: number | null }[]; // null: a very large file, not counted
  resultRows: number;
  showing: string | null; // e.g. "Showing the first 5 of 37 rows."; null when every row is shown
  warnings: string[];
  notes: string[]; // what could not be checked, and why
  columns: { column: string; empty: number; distinct: number }[];
  recount: { status: "matched" | "mismatch" | "not_covered"; text: string };
}

/** A chart chosen by a fixed rule, with its points. The page draws it. */
export interface JoinChart {
  type: "bar" | "line";
  x: string[];
  y: number[];
  xName: string;
  yName: string;
  title: string;
}

export interface JoinExportResponse {
  success: boolean;
  url?: string; // for a new dataset: the same kind of address an upload gets
  filename?: string;
  rows?: number;
  columns?: number;
  error?: string;
}

/** The raw response: a file to pass on to the browser, or JSON for a new dataset or a refusal. */
export async function exportJoinResult(req: { resultId: string; sessionId: string; kind: "csv" | "xlsx" | "dataset" }): Promise<Response> {
  const res = await fetch(`${PYTHON_SERVICE_URL}/multi-table/result`, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Service-Secret": PYTHON_SERVICE_SECRET ?? "" },
    body: JSON.stringify(req),
    signal: AbortSignal.timeout(FILE_READ_TIMEOUT_MS),
  });
  if (res.status === 429) throw new RateLimitedError(Number(res.headers.get("Retry-After")) || 30);
  if (!res.ok) throw new Error(`Python service error (${res.status})`);
  return res;
}

export interface MultiTableQueryResponse {
  success: boolean;
  reasoning?: string;
  code?: string;
  relationships?: TableRelationships;
  notes?: string[];
  tables?: string[];
  resultType?: "table";
  resultData?: Record<string, unknown>[];
  rowCount?: number;
  joinCheck?: JoinCheckReport;
  resultId?: string | null; // the whole result, kept for half an hour for export; null when it is too large
  chart?: JoinChart | null;
  takeaway?: string | null;
  summary?: string | null; // the query in plain English; null when any part of it was not recognised
  columns?: string[];
  error?: string;
  errorDetail?: string; // the query's own technical error; shown only in the code panel the user opens
  llmFallbackUsed?: boolean;
}

// Not live-bug-confirmed yet, but bumped preemptively for the same
// reason as /clean/agent and /auto-analyze/follow-up above: every
// dataset in the join that ISN'T routed through the large-CSV/DuckDB
// path (should_use_large_csv_path is CSV/TXT-only — see file_reader.py
// — so ANY Excel file in a join always goes through pandas/openpyxl
// regardless of size) gets a fresh, uncached read_tabular_file() call
// here too. Join a workbook shaped like hotel_revenue_historical_full-2
// .xlsx (the file behind all three confirmed timeouts above) into a
// multi-table query, and this endpoint pays that same ~24s parse cost
// on top of the SQL-generation LLM call and the sandboxed join exec —
// 45s was sized like the other endpoints were, without that cost in
// mind. Matching the other fixes' order of magnitude rather than
// waiting for this to also 502 in the field.
const MULTI_TABLE_TIMEOUT_MS = MODEL_TIMEOUT_MS;

export function runMultiTableQuery(req: MultiTableQueryRequest): Promise<MultiTableQueryResponse> {
  return callPythonService<MultiTableQueryResponse>("/multi-table/query", req, MULTI_TABLE_TIMEOUT_MS);
}

// ── Data connectors (Join SQL Analysis: Google Drive / MySQL) ────────────────
// Both import the data into the backend's local storage and return the same
// {url: "local://<id>", filename} an upload does, so the dataset joins the
// multi-table query like any uploaded file. See AST 2.0/data_connectors.py.

export interface ConnectorImportedFile {
  url: string;
  filename: string;
  bytes?: number;
}

export interface ConnectorSkippedFile {
  name: string;
  reason: string; // plain English: why this file was not imported
}

export interface ConnectorImportResponse {
  success: boolean;
  url?: string; // for a folder / several links this is the FIRST file, so older callers keep working
  filename?: string;
  files?: ConnectorImportedFile[]; // present for a folder link or several links
  skipped?: ConnectorSkippedFile[];
  count?: number;
  bytes?: number;
  rows?: number;
  columns?: number;
  truncated?: boolean;
  note?: string;
  error?: string;
}

export interface MySqlImportRequest {
  host: string;
  port: number;
  user: string;
  password: string;
  database: string;
  table: string;
  limit?: number;
  ssl: boolean;
  sessionId: string;
}

const CONNECTOR_TIMEOUT_MS = 60_000;
const DRIVE_TIMEOUT_MS = 120_000; // a folder imports several files, one after another (the backend gives up on its own at 90 s)

export function importFromGoogleDrive(req: { link: string; sessionId: string }): Promise<ConnectorImportResponse> {
  return callPythonService<ConnectorImportResponse>("/connect/google-drive", req, DRIVE_TIMEOUT_MS);
}

export function importFromMySql(req: MySqlImportRequest): Promise<ConnectorImportResponse> {
  return callPythonService<ConnectorImportResponse>("/connect/mysql", req, CONNECTOR_TIMEOUT_MS);
}

export interface PostgresImportRequest extends MySqlImportRequest {
  schema?: string; // optional; "schema.table" in `table` also works, default "public"
}

export function importFromPostgres(req: PostgresImportRequest): Promise<ConnectorImportResponse> {
  return callPythonService<ConnectorImportResponse>("/connect/postgres", req, CONNECTOR_TIMEOUT_MS);
}
