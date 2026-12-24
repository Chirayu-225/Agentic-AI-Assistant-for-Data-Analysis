/**
 * lib/pythonClient.ts — the analysis routes of the Python service. Server only.
 *
 * Every call is made for a signed-in user, who is its first argument (`who`, from requireUser()). The user's id travels in
 * the signed token fetchAs() adds, never in a request body, so nothing the browser sends can say who is asking.
 *
 * Two env vars required (see .env.example):
 *   PYTHON_SERVICE_URL   — e.g. http://127.0.0.1:8000
 *   PYTHON_SERVICE_SECRET — a shared secret, checked by the Python service: without it anyone who finds that address
 *                          could call the service directly
 */

import type { CleaningAnswer, CleaningDone, CleaningPage } from "@/lib/cleaning";
import type { OpenPoints } from "@/lib/openPoints";
import { MOST_TEXT } from "@/lib/bi";
import type { ServiceChange, ServicePart } from "@/lib/service";
import type { NewOutsideToken, OutsidePrograms, OutsideRight, OutsideSwitch } from "@/lib/outside";
import type { PrivacyAnswer, PrivacyChoices, PrivacyStep } from "@/lib/privacy";
import { NextResponse } from "next/server";
import { fetchAs, type SignedIn } from "@/lib/auth/backend";
import { DATABASE_DOWN, SIGNED_OUT, tooManyRequests } from "@/lib/auth/messages";
import type { Deletion, DeletionKind, TeamChoices, TeamToSettle } from "@/lib/deletion";
import type { TeamDeletion, MyWorkspaces, OpenWorkspace, TeamAnswer, TeamChange } from "@/lib/teams";

if (!process.env.PYTHON_SERVICE_URL || !process.env.PYTHON_SERVICE_SECRET) {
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
// budget for it (REQUEST_DEADLINE_S 120 s),
// so the backend gives up first and the user sees its plain message instead of a generic client abort.
// Keep it about 10 s above the backend's number if that is changed. Auto-Analyze and the Data Quality Agent take longer; no request waits for them (lib/jobProgress.ts).
const MODEL_TIMEOUT_MS = 130_000;

/** What became of saving an answer: where it is in the history, or a sentence for the user when it is not (fully) there. */
export interface SavedMark {
  type?: "answer" | "result";
  id?: string;
  note?: string;
}

export interface AnalyzeRequest {
  fileUrl: string; // "local://<id>" from /api/upload (or any http(s) URL) — the Python service loads the file from here
  filename: string;
  query: string;
  withoutRules?: boolean; // the saved rules of the workspace are switched off for this question
}

export interface AnalyzeResponse {
  cleaning?: OpenPoints[]; // what is open in the cleaning of its data
  cleaningSince?: string; // of a saved answer that was opened again
  saved?: SavedMark;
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
  // What the workspace remembers and this answer used: words, rules and notes that a person saved.
  remembered?: { used: { id: string; kind: "word" | "rule" | "note"; text: string }[]; sentence: string; rules: boolean; rulesOff: boolean };
}

export interface RagIndexRequest {
  fileUrl: string;
  filename: string;
  again?: boolean; // index it again although it is indexed: a new index and a new personal-data scan
}

export interface ExtractedTable {
  title: string;
  page: number;
  row_count: number;
  col_count: number;
  preview: Record<string, unknown>[];
  name?: string; // the dataset's name: "<document name> - Table 2, page 3.csv" (older ones: the title and .csv)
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
  reused?: boolean; // this user indexed the same file earlier, so its index was used again
  documentId?: string; // the kept document (storage/documents.py); also on a failure, so it can be indexed again
  canIndexAgain?: boolean; // indexing failed or was interrupted: the page offers to index it again
  error?: string;
}

export interface IndexStart {
  success: boolean;
  jobId?: string;
  result?: RagIndexResponse; // it was indexed before, so there is nothing to wait for
  error?: string;
}

/** One answer about an indexing job (storage/job_queue.py). */
export interface IndexJobStatus {
  status?: "waiting" | "running" | "done" | "lost" | "interrupted"; // interrupted: stopped twice while it ran, or cancelled
  before?: number; // waiting: how many jobs come first
  worker?: boolean; // waiting: whether anything is working on the queue
  documentId?: string;
  canIndexAgain?: boolean;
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
  cleaning?: OpenPoints[]; // what is open in the cleaning of its data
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
  datasetId?: string;
  dataset?: DatasetFacts; // absent while the dataset is still the original file
  error?: string;
}

/** A dataset that was cleaned before: which version the page works on, what made it and when. */
export interface DatasetFacts {
  versionNo: number;
  changedBy: string;
  changedAt: string;
  agentRan: boolean;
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
  saved: boolean; // the result is a new version of the dataset
  missingLeft: number;
  columns: { column: string; change: string; rows: number }[];
  reported?: { column: string; text: string; rows: number }[]; // found and left alone: the user has to decide
  failedChecks?: string[]; // checks that crashed: not the same as "nothing found"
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
    super(tooManyRequests(retryAfterSeconds));
    this.name = "RateLimitedError";
    this.retryAfterSeconds = retryAfterSeconds;
  }
}

/** The session ended, saved data went away, or the person may not do this in the open workspace. */
export class NotAnsweredError extends Error {
  constructor(message: string, readonly status: 401 | 403 | 404 | 503) {
    super(message);
    this.name = "NotAnsweredError";
  }
}

/** Throws the error that fits a refusal every route of the service can give; does nothing for any other response. */
async function throwIfRefused(res: Response): Promise<void> {
  if (res.status === 429) throw new RateLimitedError(Number(res.headers.get("Retry-After")) || 30);
  if (![401, 403, 404, 503].includes(res.status)) return;
  const { detail } = (await res.clone().json().catch(() => ({}))) as { detail?: string };
  if (res.status === 401 && detail === SIGNED_OUT) throw new NotAnsweredError(SIGNED_OUT, 401);
  if (res.status === 503 && detail === DATABASE_DOWN) throw new NotAnsweredError(DATABASE_DOWN, 503);
  // Which workspace it is and what this person may do there: the backend's own sentence (api.py, _workspace and _changes).
  if ((res.status === 403 || (res.status === 404 && detail !== "Not Found")) && detail) throw new NotAnsweredError(detail, res.status);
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
  if (err instanceof NotAnsweredError) return NextResponse.json({ success: false, error: err.message }, { status: err.status });
  console.error(`[pythonClient] ${label}:`, err);
  return NextResponse.json({ error: `${label}. ${plainReason(err)}` }, { status: 502 });
}

async function send(who: SignedIn, method: "GET" | "POST" | "PATCH" | "DELETE", path: string, body: unknown, timeoutMs: number): Promise<Response> {
  const res = await fetchAs(who, path, {
    method,
    ...(method === "GET" || method === "DELETE" ? {} : { headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
    signal: AbortSignal.timeout(timeoutMs),
  });
  await throwIfRefused(res);
  if (!res.ok) {
    const text = await res.text().catch(() => "");
    throw new Error(`Python service error (${res.status}): ${text || res.statusText}`);
  }
  return res;
}

const post = (who: SignedIn, path: string, body: unknown, timeoutMs: number) => send(who, "POST", path, body, timeoutMs);

async function callPythonService<TResponse>(
  who: SignedIn,
  path: string,
  body: unknown,
  timeoutMs: number = FETCH_TIMEOUT_MS
): Promise<TResponse> {
  return (await post(who, path, body, timeoutMs)).json() as Promise<TResponse>;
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
  who: SignedIn,
  body: ReadableStream<Uint8Array> | Uint8Array,
  filename: string,
  { declaredSize, source }: { declaredSize?: string; source?: "document_table" } = {}
): Promise<UploadResult> {
  const init: RequestInit & { duplex?: "half"; headers: Record<string, string> } = {
    method: "POST",
    headers: {
      "Content-Type": "application/octet-stream",
      "X-Filename": encodeURIComponent(filename),
      ...(source ? { "X-Source": source } : {}),
      // The browser's own file.size, so the backend can reject a truncated upload.
      ...(declaredSize && /^\d+$/.test(declaredSize) ? { "X-File-Size": declaredSize } : {}),
    },
    body: body as BodyInit,
    signal: AbortSignal.timeout(UPLOAD_TIMEOUT_MS),
  };
  // Node's fetch requires this flag when the body is a stream.
  if (!(body instanceof Uint8Array)) init.duplex = "half";

  const res = await fetchAs(who, "/upload", init);
  await throwIfRefused(res);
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

export function analyzeCsv(who: SignedIn, req: AnalyzeRequest): Promise<AnalyzeResponse> {
  return callPythonService<AnalyzeResponse>(who, "/analyze", req, MODEL_TIMEOUT_MS);
}

// Indexing is a background job: neither call waits for it (lib/indexProgress.ts does the waiting, in the page).
export function startIndexing(who: SignedIn, req: RagIndexRequest): Promise<IndexStart> {
  return callPythonService<IndexStart>(who, "/rag/index/start", req);
}

export function indexStatus(who: SignedIn, req: { jobId: string }): Promise<IndexJobStatus> {
  return callPythonService<IndexJobStatus>(who, "/rag/index/status", req);
}

export function cancelIndexing(who: SignedIn, req: { jobId: string }): Promise<{ success: boolean; cancelled?: boolean; error?: string }> {
  return callPythonService(who, "/rag/index/cancel", req);
}

export function scanPii(who: SignedIn, req: PiiScanRequest): Promise<PiiScanResponse> {
  return callPythonService<PiiScanResponse>(who, "/pii/scan", req);
}

export function queryDocument(who: SignedIn, req: RagQueryRequest): Promise<RagQueryResponse> {
  return callPythonService<RagQueryResponse>(who, "/rag/query", req, MODEL_TIMEOUT_MS);
}

export function getDocumentInsights(who: SignedIn, req: RagInsightsRequest): Promise<RagInsightsResponse> {
  return callPythonService<RagInsightsResponse>(who, "/rag/insights", req, MODEL_TIMEOUT_MS);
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

export function getProfile(who: SignedIn, req: ProfileRequest): Promise<ProfileResponse> {
  return callPythonService<ProfileResponse>(who, "/profile", req, FILE_READ_TIMEOUT_MS);
}

export interface CleanAgentRequest {
  fileUrl: string;
  filename: string;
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

export function scaleFix(who: SignedIn, req: { fileUrl: string; filename: string; columns: string[] }): Promise<ScaleFixResponse> {
  return callPythonService<ScaleFixResponse>(who, "/clean/scale", req, FILE_READ_TIMEOUT_MS);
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

export function getCleaningReport(who: SignedIn, req: CleanRequest): Promise<CleanResponse> {
  // Same read_tabular_file() cost as /profile, same reasoning — see
  // FILE_READ_TIMEOUT_MS's comment above.
  return callPythonService<CleanResponse>(who, "/clean", req, FILE_READ_TIMEOUT_MS);
}

export function getDataChecks(who: SignedIn, req: CleanRequest): Promise<DataChecksResponse> {
  return callPythonService<DataChecksResponse>(who, "/data-checks", req, FILE_READ_TIMEOUT_MS);
}

export interface FillMissingRequest {
  fileUrl: string;
  filename: string;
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
export function fillMissing(who: SignedIn, req: FillMissingRequest): Promise<FillMissingResponse> {
  return callPythonService<FillMissingResponse>(who, "/clean/fill", req, FILE_READ_TIMEOUT_MS);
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

export function getAudit(who: SignedIn, req: AuditRequest): Promise<AuditResponse> {
  return callPythonService<AuditResponse>(who, "/clean/audit", req, FILE_READ_TIMEOUT_MS);
}

export async function getAuditCsv(who: SignedIn, req: AuditRequest): Promise<string> {
  const res = await post(who, "/clean/audit/csv", req, FILE_READ_TIMEOUT_MS);
  return res.text();
}

export function removeDuplicates(who: SignedIn, req: { fileUrl: string; filename: string }): Promise<RemoveDuplicatesResponse> {
  return callPythonService<RemoveDuplicatesResponse>(who, "/clean/duplicates", req, FILE_READ_TIMEOUT_MS);
}

/** Auto-Analyze and the Data Quality Agent are done by the worker: starting one returns its id at once, and the page asks how it goes. */
export type LongJobKind = "auto_analyze" | "clean_agent";

export interface JobStart {
  success: boolean;
  jobId?: string;
  error?: string;
}

export interface JobStatus {
  success: boolean;
  jobId?: string;
  kind?: LongJobKind;
  status?: "waiting" | "running" | "done" | "interrupted" | "lost";
  stage?: string;
  aiCalls?: number; // asked so far
  elapsed?: number;
  before?: number; // waiting: jobs that come first
  worker?: boolean; // waiting: false when no worker runs
  cancelled?: boolean;
  canRunAgain?: boolean;
  result?: unknown; // what the kind answers: AutoAnalyzeResponse or CleanAgentResponse
  changed?: boolean; // the data has changed since
  endedAt?: string | null;
  error?: string;
}

export function startCleaningAgent(who: SignedIn, req: CleanAgentRequest): Promise<JobStart> {
  return callPythonService<JobStart>(who, "/clean/agent/start", req);
}

export function startAutoAnalyze(who: SignedIn, req: AutoAnalyzeRequest): Promise<JobStart> {
  return callPythonService<JobStart>(who, "/auto-analyze/start", req);
}

export function jobStatus(who: SignedIn, req: { jobId: string }): Promise<JobStatus> {
  return callPythonService<JobStatus>(who, "/jobs/status", req);
}

export function cancelJob(who: SignedIn, req: { jobId: string }): Promise<{ success: boolean; cancelled?: boolean; error?: string }> {
  return callPythonService(who, "/jobs/cancel", req);
}

export function latestJobs(who: SignedIn, req: AutoAnalyzeRequest): Promise<{ success: boolean; jobs?: Partial<Record<LongJobKind, JobStatus>>; error?: string }> {
  return callPythonService(who, "/jobs/latest", req);
}

export interface AutoAnalyzeRequest {
  fileUrl: string;
  filename: string;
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
  reportId?: string; // the saved report the chart belongs to
  fileUrl: string;
  filename: string;
  title: string;
  spec: string;
  why?: string;
}

export interface ChartRedoResponse {
  saved?: SavedMark;
  success: boolean;
  chart?: AutoAnalyzeChart;
  redosLeft?: number;
  error?: string; // the plain daily-cap / time-limit message
  llmFallbackUsed?: boolean;
}

// One chart again ("Redo analysis"): the same request budget as any single model-backed request.
export function redoChart(who: SignedIn, req: ChartRedoRequest): Promise<ChartRedoResponse> {
  return callPythonService<ChartRedoResponse>(who, "/auto-analyze/chart", req, MODEL_TIMEOUT_MS);
}

export interface AutoAnalyzeResponse {
  cleaning?: OpenPoints[]; // what is open in the cleaning of its data
  cleaningSince?: string; // of a saved answer that was opened again
  saved?: SavedMark;
  success: boolean;
  filename?: string;
  insights?: AutoAnalyzeInsight[];
  droppedUnverified?: number;
  charts?: AutoAnalyzeChart[];
  chartsError?: string | null;
  redosUsed?: Record<number, number>; // of a report that was opened again
  followUps?: FollowUpQaPair[];
  timedOut?: boolean; // the request ran out of time part-way: what finished is returned, chartsError says how far it got
  error?: string;
  llmFallbackUsed?: boolean;
}

export interface FollowUpQaPair {
  question: string;
  answer: string;
  fallbackUsed?: boolean; // the backup model wrote this answer (display only)
}

export interface FollowUpRequest {
  reportId?: string;
  fileUrl: string;
  filename: string;
  insights: AutoAnalyzeInsight[];
  question: string;
  priorQa: FollowUpQaPair[];
}

export interface FollowUpResponse {
  cleaning?: OpenPoints[]; // what is open in the cleaning of its data
  cleaningSince?: string; // of a saved answer that was opened again
  saved?: SavedMark;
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

export function askFollowUp(who: SignedIn, req: FollowUpRequest): Promise<FollowUpResponse> {
  return callPythonService<FollowUpResponse>(who, "/auto-analyze/follow-up", req, FOLLOWUP_TIMEOUT_MS);
}

export interface DatasetRef {
  alias: string;
  fileUrl: string;
  filename: string;
}

export interface MultiTableQueryRequest {
  datasets: DatasetRef[];
  query: string;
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
export function exportJoinResult(who: SignedIn, req: { resultId: string; kind: "csv" | "xlsx" | "dataset" }): Promise<Response> {
  return post(who, "/multi-table/result", req, FILE_READ_TIMEOUT_MS);
}

export interface MultiTableQueryResponse {
  cleaning?: OpenPoints[]; // what is open in the cleaning of its data
  cleaningSince?: string; // of a saved answer that was opened again
  saved?: SavedMark;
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
  resultId?: string | null; // the whole result, for the download; null when it is too large to keep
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

export function runMultiTableQuery(who: SignedIn, req: MultiTableQueryRequest): Promise<MultiTableQueryResponse> {
  return callPythonService<MultiTableQueryResponse>(who, "/multi-table/query", req, MULTI_TABLE_TIMEOUT_MS);
}

// ── My datasets (storage/datasets.py) ────────────────────────────────────────
export interface StoredDataset {
  id: string;
  addedBy?: string; // in a team: the address of a member, or "a former member"
  name: string;
  source: "upload" | "drive" | "mysql" | "postgres" | "document_table" | "join";
  bytes: number;
  rows: number | null; // of the current version; null until the file was read for the first time
  columns: number | null;
  versions: number;
  createdAt: string;
  changedAt: string;
}

/** The tables taken from one document, listed together. */
export interface DatasetGroup {
  documentId: string;
  documentName: string;
  total: number; // all its tables, of which `tables` are the ones shown while searching
  open: boolean; // a search is on: the group shows what matched
  tables: StoredDataset[];
}

export interface DatasetListResponse {
  success: boolean;
  datasets?: StoredDataset[]; // the user's own files and imports
  groups?: DatasetGroup[];
  total?: number; // how many match, of which at most 500 are listed
  error?: string;
}

export interface DatasetResponse {
  success: boolean;
  dataset?: StoredDataset;
  versions?: { versionNo: number; madeBy: string; rows: number | null; columns: number | null; createdAt: string; current: boolean }[];
  error?: string;
}

export interface OpenDatasetResponse {
  success: boolean;
  url?: string; // the same kind of address an upload gets
  filename?: string;
  versionNo?: number;
  error?: string;
}

// Anything that is not an id is asked for as one that does not exist, so it can never name another route.
export const idOrNone = (id: string) => (/^[0-9a-f-]{36}$/i.test(id) ? id : "none");
const datasetPath = (id: string) => `/datasets/${idOrNone(id)}`;

export async function listDatasets(who: SignedIn, search: string): Promise<DatasetListResponse> {
  return (await send(who, "GET", `/datasets?${new URLSearchParams({ search })}`, null, FETCH_TIMEOUT_MS)).json();
}

export async function getDataset(who: SignedIn, id: string): Promise<DatasetResponse> {
  return (await send(who, "GET", datasetPath(id), null, FETCH_TIMEOUT_MS)).json();
}

export async function renameDataset(who: SignedIn, id: string, name: string): Promise<{ success: boolean; name?: string; error?: string }> {
  return (await send(who, "PATCH", datasetPath(id), { name }, FETCH_TIMEOUT_MS)).json();
}

export function openDataset(who: SignedIn, id: string): Promise<OpenDatasetResponse> {
  return callPythonService<OpenDatasetResponse>(who, `${datasetPath(id)}/open`, {}, FILE_READ_TIMEOUT_MS);
}

export async function getCleaning(who: SignedIn, id: string, again = false): Promise<CleaningPage> {
  return (await send(who, "GET", `${datasetPath(id)}/cleaning${again ? "?again=true" : ""}`, undefined, FILE_READ_TIMEOUT_MS)).json();
}

export function goBackInCleaning(who: SignedIn, id: string, version: number, instead: number): Promise<CleaningDone> {
  return callPythonService<CleaningDone>(who, `${datasetPath(id)}/cleaning/back`, { version, instead }, FILE_READ_TIMEOUT_MS);
}

export function decideCleaning(who: SignedIn, id: string, answers: CleaningAnswer[], agree: boolean): Promise<CleaningDone> {
  return callPythonService<CleaningDone>(who, `${datasetPath(id)}/cleaning`, { answers, agree }, FILE_READ_TIMEOUT_MS);
}

// ── Documents (storage/documents.py) ─────────────────────────────────────────
export interface StoredDocument {
  id: string;
  addedBy?: string; // in a team
  name: string;
  fileType: string;
  status: "indexing" | "ready" | "failed" | "interrupted";
  passages: number | null;
  personalData: "none" | "medium" | "high" | null; // null: no report could be made
  tables: number;
  createdAt: string;
  indexedAt: string | null;
}

export interface DocumentListResponse {
  success: boolean;
  documents?: StoredDocument[];
  total?: number;
  error?: string;
}

/** Opening a kept document: what indexing answers with, from its record and its index on disk, without indexing again. */
export interface OpenDocumentResponse extends RagIndexResponse {
  fileUrl?: string;
  status?: string;
}

const documentPath = (id: string) => `/documents/${idOrNone(id)}`;

export async function listDocuments(who: SignedIn, search: string): Promise<DocumentListResponse> {
  return (await send(who, "GET", `/documents?${new URLSearchParams({ search })}`, null, FETCH_TIMEOUT_MS)).json();
}

export async function getDocument(who: SignedIn, id: string): Promise<Record<string, unknown>> {
  return (await send(who, "GET", documentPath(id), null, FETCH_TIMEOUT_MS)).json();
}

export function openDocument(who: SignedIn, id: string): Promise<OpenDocumentResponse> {
  return callPythonService<OpenDocumentResponse>(who, `${documentPath(id)}/open`, {}, FILE_READ_TIMEOUT_MS);
}

// ── History (storage/saved.py) ───────────────────────────────────────────────
export interface SavedItemRow {
  id: string;
  addedBy?: string; // in a team: who asked
  type: "answer" | "result"; // which address opens it: /history or /results
  kind: "question" | "follow_up" | "auto_analyze" | "join" | "document_question" | "document_insights" | "explanation" | "investigation" | "outside_calculation";
  title: string;
  status: "cross_checked" | "not_checked" | "not_answered" | "beta" | "findings" | "computed_twice";
  findings?: number; // with status "findings": how many there are, and how many were verified
  verified?: number;
  datasets: string[]; // for an answer about a document: the document's name
  versionNo: number | null; // null when several datasets, or a document, were used
  savedAt: string;
}

export interface HistoryListResponse {
  success: boolean;
  items?: SavedItemRow[];
  total?: number;
  page?: number;
  pages?: number;
  error?: string;
}

/** One line of My activity: the user's own audit entry in plain words. */
export interface ActivityItem {
  at: string;
  text: string;
  file: string; // "" when the entry is not about a file, or its details were deleted
  erased: boolean;
}

export interface ActivityResponse {
  success: boolean;
  items?: ActivityItem[];
  total?: number;
  page?: number;
  pages?: number;
  error?: string;
}

/** A dataset a saved answer was computed from, then and now. */
export interface SavedSource {
  id: string;
  name: string;
  url: string;
  alias: string | null; // the table name it had in a join
  versionNo: number;
  currentVersionNo: number;
  changed: boolean;
}

/** The document a saved answer was about, and whether its index is the same one now. */
export interface SavedDocument {
  id: string;
  name: string;
  url: string;
  indexedAt: string | null;
  currentIndexedAt: string | null;
  ready: boolean;
  changed: boolean; // indexed again since, or not ready to be asked now
}

export interface SavedItemResponse {
  success: boolean;
  document?: SavedDocument;
  item?: SavedItemRow;
  question?: string;
  response?: Record<string, unknown>; // the answer as it was: the shape depends on item.kind
  cleaningSince?: string; // what became of the open points it was shown with
  redosUsed?: Record<number, number>;
  sources?: SavedSource[];
  error?: string;
}

/** The filters of a list, from this app's own address: only the three that exist, within their limits. */
export function listQuery(given: URLSearchParams): string {
  const page = Number(given.get("page"));
  return new URLSearchParams({
    kind: (given.get("kind") ?? "all").slice(0, 20),
    search: (given.get("search") ?? "").slice(0, 200),
    page: String(Number.isInteger(page) && page >= 1 && page <= 100_000 ? page : 1),
  }).toString();
}

export async function listHistory(who: SignedIn, query: string): Promise<HistoryListResponse> {
  return (await send(who, "GET", `/history?${query}`, null, FETCH_TIMEOUT_MS)).json();
}

export async function listResults(who: SignedIn, query: string): Promise<HistoryListResponse> {
  return (await send(who, "GET", `/results?${query}`, null, FETCH_TIMEOUT_MS)).json();
}

export async function listActivity(who: SignedIn, query: string): Promise<ActivityResponse> {
  return (await send(who, "GET", `/my-activity?${query}`, null, FETCH_TIMEOUT_MS)).json();
}

/** The administrator's figures: ServiceNow, ServicePeople or ServiceJobs (lib/service.ts). */
export async function getServicePart(who: SignedIn, part: ServicePart, query: string): Promise<{ success: boolean; error?: string }> {
  return (await send(who, "GET", `/admin/${part}${query && `?${query}`}`, null, FILE_READ_TIMEOUT_MS)).json();
}

export async function changePerson(who: SignedIn, { change, ...body }: ServiceChange): Promise<{ success: boolean; error?: string }> {
  return callPythonService(who, `/admin/${change}`, body);
}

// ── Regular tables and what is built on them (lib/bi.ts, bi_routes.py) ─────────
/** The JSON object of a request, or null when there is none or it is too long. */
export async function bodyOf(request: Request): Promise<Record<string, unknown> | null> {
  const text = await request.text().catch(() => "");
  if (!text || text.length > MOST_TEXT) return null;
  try {
    const body: unknown = JSON.parse(text);
    return typeof body === "object" && body !== null && !Array.isArray(body) ? (body as Record<string, unknown>) : null;
  } catch {
    return null;
  }
}

/** `parts` are names from lib/bi.ts and checked ids: the routes below app/api/bi pass nothing else. */
export async function callBi(who: SignedIn, method: "GET" | "POST" | "PATCH", parts: string[], body: object | null, query?: URLSearchParams): Promise<{ success: boolean; error?: string }> {
  const asked = query?.toString().slice(0, 1000);
  return (await send(who, method, `/${parts.join("/")}${asked ? `?${asked}` : ""}`, body, FILE_READ_TIMEOUT_MS)).json();
}

export async function getAnswer(who: SignedIn, id: string): Promise<SavedItemResponse> {
  return (await send(who, "GET", `/history/${idOrNone(id)}`, null, FETCH_TIMEOUT_MS)).json();
}

export async function getResult(who: SignedIn, id: string): Promise<SavedItemResponse> {
  return (await send(who, "GET", `/results/${idOrNone(id)}`, null, FETCH_TIMEOUT_MS)).json();
}

// ── Deleting (erasure/) ──────────────────────────────────────────────────────
// Deleting waits for running work to end and may make a document index new, so it gets the longer limit.
export async function getDeletion(who: SignedIn, kind: DeletionKind, id: string): Promise<Deletion> {
  return (await send(who, "GET", `/${kind}/${idOrNone(id)}/deletion`, null, FETCH_TIMEOUT_MS)).json();
}

export async function deleteItem(who: SignedIn, kind: DeletionKind, id: string): Promise<Deletion> {
  return (await send(who, "DELETE", `/${kind}/${idOrNone(id)}`, null, FILE_READ_TIMEOUT_MS)).json();
}

export interface AccountDeletionResponse {
  success: boolean;
  goes?: string[]; // what is removed, with counts
  stays?: string[];
  teams?: TeamToSettle[];
  finished?: boolean; // false: some files are still in use and are removed later
  message?: string; // from this app, once it is done: a key of lib/auth/messages.ts
  error?: string;
}

export async function getAccountDeletion(who: SignedIn): Promise<AccountDeletionResponse> {
  return (await send(who, "GET", "/me/deletion", null, FETCH_TIMEOUT_MS)).json();
}

export function deleteAccount(who: SignedIn, confirm: string, teams: TeamChoices): Promise<AccountDeletionResponse> {
  return callPythonService<AccountDeletionResponse>(who, "/me/delete", { confirm, teams }, FILE_READ_TIMEOUT_MS);
}

export async function getTeamDeletion(who: SignedIn): Promise<TeamDeletion> {
  return (await send(who, "GET", "/workspace/deletion", null, FETCH_TIMEOUT_MS)).json();
}

export function deleteTeam(who: SignedIn, name: string): Promise<TeamDeletion> {
  return callPythonService<TeamDeletion>(who, "/workspace/delete", { name }, FILE_READ_TIMEOUT_MS);
}

// ── What goes to the AI (lib/privacy.ts) ─────────────────────────────────────

export async function getPrivacy(who: SignedIn): Promise<PrivacyAnswer> {
  return (await send(who, "GET", "/privacy", null, FETCH_TIMEOUT_MS)).json();
}

export function changePrivacy(who: SignedIn, choices: PrivacyChoices): Promise<{ success: boolean; error?: string }> {
  return callPythonService(who, "/privacy", choices);
}

export function privacyStep(who: SignedIn, step: PrivacyStep, about: object): Promise<{ success: boolean; error?: string }> {
  return callPythonService(who, `/privacy/${step}`, about, FILE_READ_TIMEOUT_MS);
}

// ── AI programs outside of this app (lib/outside.ts) ─────────────────────────

export function changeOutside(who: SignedIn, outside: OutsideSwitch): Promise<{ success: boolean; error?: string }> {
  return callPythonService(who, "/privacy/outside", { outside });
}

export async function listOutsidePrograms(who: SignedIn): Promise<OutsidePrograms> {
  return (await send(who, "GET", "/outside-tokens", null, FETCH_TIMEOUT_MS)).json();
}

export function makeOutsideToken(who: SignedIn, name: string, rights: OutsideRight[], days: number): Promise<NewOutsideToken> {
  return callPythonService(who, "/outside-tokens", { name, rights, days });
}

export function endOutsideToken(who: SignedIn, id: string): Promise<{ success: boolean; error?: string }> {
  return callPythonService(who, "/outside-tokens/end", { id });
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
}

const CONNECTOR_TIMEOUT_MS = 60_000;
const DRIVE_TIMEOUT_MS = 120_000; // a folder imports several files, one after another (the backend gives up on its own at 90 s)

export function importFromGoogleDrive(who: SignedIn, req: { link: string }): Promise<ConnectorImportResponse> {
  return callPythonService<ConnectorImportResponse>(who, "/connect/google-drive", req, DRIVE_TIMEOUT_MS);
}

export function importFromMySql(who: SignedIn, req: MySqlImportRequest): Promise<ConnectorImportResponse> {
  return callPythonService<ConnectorImportResponse>(who, "/connect/mysql", req, CONNECTOR_TIMEOUT_MS);
}

export interface PostgresImportRequest extends MySqlImportRequest {
  schema?: string; // optional; "schema.table" in `table` also works, default "public"
}

export function importFromPostgres(who: SignedIn, req: PostgresImportRequest): Promise<ConnectorImportResponse> {
  return callPythonService<ConnectorImportResponse>(who, "/connect/postgres", req, CONNECTOR_TIMEOUT_MS);
}

// ── Workspaces and teams (auth/workspaces.py) ───────────────────────────────
export async function myWorkspaces(who: SignedIn): Promise<MyWorkspaces> {
  return (await send(who, "GET", "/workspaces", null, FETCH_TIMEOUT_MS)).json();
}

export async function getWorkspace(who: SignedIn): Promise<OpenWorkspace> {
  return (await send(who, "GET", "/workspace", null, FETCH_TIMEOUT_MS)).json();
}

export function createTeam(who: SignedIn, name: string): Promise<TeamAnswer> {
  return callPythonService<TeamAnswer>(who, "/workspaces", { name });
}

export function changeTeam(who: SignedIn, change: TeamChange, given: Record<string, string>): Promise<TeamAnswer> {
  return callPythonService<TeamAnswer>(who, `/workspace/${change}`, given);
}

export function answerInvitation(who: SignedIn, id: string, accept: boolean): Promise<TeamAnswer> {
  return callPythonService<TeamAnswer>(who, "/invitations/answer", { id, accept });
}
