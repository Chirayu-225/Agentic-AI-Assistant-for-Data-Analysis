/** lib/service.ts — the figures an administrator sees, as the backend describes them (AST 2.0/auth/administration.py). Totals only. */
export type ProviderState = "closed" | "half_open" | "open" | "none"; // closed: calls go through

export interface ServiceDay {
  day: string;
  aiCalls: number;
  backup: number;
  backupFailed: number;
  questions: number;
  failures: number;
  refused: number;
  jobs: number;
  jobsFailed: number;
  waitSeconds: number | null;
}

export interface ServiceNow {
  success: boolean;
  error?: string;
  processes: { kind: "backend" | "worker"; started: string; main: ProviderState; backup: ProviderState }[];
  days: ServiceDay[]; // the newest first
  databaseBytes: number;
  filesBytes: number;
  freeBytes: number;
  cap: number; // 0: none
  auditFine: boolean;
  auditEntries: number;
  checkedAt: string;
}

export interface ServicePerson {
  id: string;
  email: string;
  lastSeen: string | null;
  aiCalls: number;
  limit: number | null;
  ownLimit: boolean; // set for this person
  items: number;
  bytes: number;
  admin: boolean;
  paused: boolean;
}

export interface ServicePeople {
  success: boolean;
  error?: string;
  items: ServicePerson[];
  page: number;
  pages: number;
  total: number;
}

export interface ServiceJob {
  kind: string;
  status: string;
  createdAt: string;
  startedAt: string | null;
  endedAt: string | null;
  attempt: number;
}

export interface ServiceJobs {
  success: boolean;
  error?: string;
  items: ServiceJob[];
}

export const SERVICE_PARTS = ["service", "people", "jobs"] as const;
export type ServicePart = (typeof SERVICE_PARTS)[number];

/** What an administrator can change. limit null: the usual one again. */
export type ServiceChange = { change: "limit"; person: string; limit: number | null } | { change: "pause"; person: string; paused: boolean };

/** "" -> null (the usual limit), "30" -> 30, anything else -> undefined */
export function typedLimit(text: string): number | null | undefined {
  const t = text.trim();
  if (!t) return null;
  return /^\d{1,7}$/.test(t) && Number(t) <= 1_000_000 ? Number(t) : undefined;
}

export const JOB_NAMES: Record<string, string> = { index_document: "Index a document", auto_analyze: "Auto-Analyze", clean_agent: "Data Quality Agent", check_feed: "Check regular data", fetch_feed: "Read a shared sheet", make_brief: "Make a weekly brief", investigate: "Investigate a metric" };

/** 1536 -> "1.5 KB" */
export function size(bytes: number): string {
  const units = ["bytes", "KB", "MB", "GB", "TB"];
  let n = bytes;
  let u = 0;
  while (n >= 1000 && u < units.length - 1) {
    n /= 1024;
    u += 1;
  }
  return `${u === 0 || n >= 100 ? Math.round(n) : n.toFixed(1)} ${units[u]}`;
}
