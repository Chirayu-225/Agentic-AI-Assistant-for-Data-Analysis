/**
 * lib/bi.ts — regular tables, and what is built on them (docs/design/phase-2.md): the addresses below /api/bi, and what comes back.
 *
 *   /api/bi/<kind>               GET the list, POST a new one
 *   /api/bi/<kind>/<action>      POST something that is not about one item
 *   /api/bi/<kind>/<id>          GET, PATCH
 *   /api/bi/<kind>/<id>/<step>   GET or POST something about one
 *
 * Only the names in BI reach the Python service, which checks every value again. Deleting has its own address (lib/deletion.ts).
 */
import type { OpenPoints } from "@/lib/openPoints";

interface Offered {
  what: string; // for messages: "This regular table could not be ..."
  list: ("GET" | "POST")[];
  actions: string[];
  item: ("GET" | "PATCH")[];
  steps: Record<string, "GET" | "POST">;
}

export const BI = {
  feeds: { what: "regular table", list: ["GET", "POST"], actions: ["offer"], item: ["GET", "PATCH"], steps: { columns: "GET", files: "POST", "leave-out": "POST", daily: "POST" } },
  metrics: { what: "metric", list: ["GET", "POST"], actions: ["preview", "from-words", "suggestions", "from-answer", "investigate"], item: ["GET", "PATCH"], steps: { why: "GET", forecast: "GET", explain: "POST" } },
  kpis: { what: "watched figure", list: ["GET", "POST"], actions: [], item: ["GET", "PATCH"], steps: {} },
  alerts: { what: "alert", list: ["GET"], actions: [], item: ["GET", "PATCH"], steps: {} },
  schedules: { what: "schedule", list: ["GET"], actions: [], item: ["GET"], steps: {} },
  dashboards: { what: "dashboard", list: ["GET", "POST"], actions: [], item: ["GET", "PATCH"], steps: { pin: "POST", unpin: "POST" } },
  memory: { what: "entry", list: ["GET", "POST"], actions: ["preview"], item: ["PATCH"], steps: {} },
  briefs: { what: "brief", list: ["GET", "POST"], actions: ["schedule"], item: ["GET", "PATCH"], steps: { decide: "POST", again: "POST", write: "POST" } },
} satisfies Record<string, Offered>;

export type BiKind = keyof typeof BI;
export const biKind = (kind: string): BiKind | null => (Object.prototype.hasOwnProperty.call(BI, kind) ? (kind as BiKind) : null);
export const offered = (kind: BiKind): Offered => BI[kind];
export const MOST_TEXT = 100_000; // of a request

export interface HeldReason {
  code: string;
  text: string;
  mayAccept: boolean;
}

export interface FeedFile {
  datasetId: string;
  name: string;
  completeTo: string; // a day: 2026-12-20
  addedAt: string;
  reasons?: HeldReason[]; // of a held file
}

export interface Feed {
  id: string;
  name: string;
  dateColumn: string;
  expectedEvery: number | null; // days
  current: FeedFile | null;
  held: FeedFile[];
  earlier: number;
}

export interface FeedOffer {
  datasetId: string;
  dates: { column: string; first: string; last: string }[];
  feeds: { id: string; name: string; dateColumn: string; isCurrent: boolean; fits: boolean }[];
}

export type Answer<T = object> = { success: boolean; error?: string } & Partial<T>;

const day = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });
/** A day without a time, such as 2026-12-20, is the same day everywhere. */
export const dayWords = (iso: string): string => day.format(new Date(iso.slice(0, 10) + "T00:00:00Z"));

export interface MetricPart {
  agg: string;
  column: string | null;
}

type Cell = string | number | boolean;
export interface MetricDefinition {
  calculation: MetricPart;
  dividedBy: MetricPart | null;
  date: string;
  filters: { column: string; op: string; value: Cell | Cell[] | null }[];
  splits: string[];
  unit: string;
  better: string;
}

export interface FeedColumn {
  name: string;
  kind: string; // num, str, bool, datetime, other
  personal: boolean;
  maySplit: boolean;
  values: string[];
}

export interface Metric {
  id: string;
  feedId: string;
  feed?: string;
  name: string;
  description: string;
  version: number;
  changedAt: string;
  definition: MetricDefinition;
  sentence: string; // made by the service from the definition
  cleaning?: OpenPoints[]; // in a list
  unit: string;
  better: string;
}

export interface Series {
  period: Period;
  completeTo: string;
  withoutDate: number;
  openRows: number;
  problem: string;
  values: { start: string; name: string; value: number | null; rows: number }[];
}

export type Period = "day" | "week" | "month";
export const PERIODS: Period[] = ["day", "week", "month"];

/** A definition that the AI wrote and the service checked. Not saved. */
export interface WrittenMetric {
  name: string;
  definition: MetricDefinition;
  sentence: string;
  note: string;
}

export type RuleKind = "limit" | "change" | "unusual";
export interface KpiRule {
  kind: RuleKind;
  settings: { above?: number | null; below?: number | null; percent?: number; direction?: string; against?: string };
  enabled: boolean;
  why?: string; // why this rule cannot say anything now, in words
}

export interface Kpi {
  id: string;
  metric: Metric;
  period: Period;
  target: number | null;
  rules: KpiRule[];
  last: Series | null; // null: not computed yet
  cleaning?: OpenPoints[];
}

export interface Alert {
  id: string;
  kind: string;
  kpiId: string | null;
  feedId: string;
  start: string;
  sentence: string;
  cleaning?: OpenPoints[]; // of the file it was found in, as it is now
  state: "open" | "seen" | "closed";
  note: string;
  at: string;
  handledAt: string | null;
  handledBy: string | null;
}

/** Work that comes back by itself: the weekly brief, or the shared sheet of a regular table. */
export interface Schedule {
  id: string;
  kind: "brief" | "fetch";
  feedId: string | null;
  weekday: number | null; // 1 is Monday
  time: string; // 08:00
  timeZone: string;
  enabled: boolean;
  nextDue: string | null;
  runAs: string | null;
  stopped: string; // why it switched itself off
  hasLink: boolean;
  lastTry: string | null;
  lastState: "new" | "same" | "held" | "failed" | null;
  lastSaid: string;
}

const moment = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
export const momentWords = (iso: string): string => moment.format(new Date(iso));

export interface WhyGroup {
  name: string;
  before: number | null;
  after: number | null;
  part: number | null; // of the change. null: such parts do not add up
  itself: number | null; // of an average or a ratio: what the group changed itself ...
  size: number | null; // ... and what comes from its size
  state: "both" | "new" | "ended";
}

export interface WhySplit {
  column: string;
  withheld?: string; // why it is not shown
  addsUp?: boolean;
  groups?: WhyGroup[];
  others?: { count: number; part: number | null } | null;
  sentence?: string;
}

interface Side {
  start: string;
  name: string;
  value: number | null;
  rows: number;
}

/** Where one change is. Computed and checked by the service, without AI. */
export interface Why {
  sentence: string;
  unit: string;
  before: Side;
  after: Side;
  data: { code: string; text: string }[];
  splits: WhySplit[];
  note: string;
  cleaning?: OpenPoints[];
}

/** What the specialists found for one question, as it is saved. */
export interface Investigation {
  title: string;
  steps: { by: string; found: string[] }[];
  calls: number;
  lines: { text: string; ai?: boolean }[];
  cleaning?: OpenPoints[];
  why?: Why;
  outlook?: Outlook;
}

/** Something the workspace remembers for questions. */
export interface MemoryEntry {
  id: string;
  kind: "word" | "rule" | "note";
  sentence: string;
  enabled: boolean;
  feed: string | null; // the regular table it is for
  addedAt: string;
  addedBy: string | null; // in a team
}

/** A change that was saved, with a short text. */
export interface Explanation {
  lines: { text: string; ai?: boolean }[];
  why: Why;
  metric: string;
}

export interface Outlook {
  why?: string; // there is none, and why
  steps?: { start: string; name: string; value: number; low: number; high: number }[];
  sentence?: string;
  assumes?: string;
}

export interface Tile {
  id: string;
  what: "metric" | "answer" | "result";
  itemId: string;
  title: string;
  savedAt?: string | null; // of a pinned answer
  why?: string; // why there is no figure
  period?: Period;
  metric?: Metric;
  series?: Series | null;
  cleaning?: OpenPoints[];
  forecast?: Outlook | null;
}

export interface Dashboard {
  id: string;
  name: string;
  checking: boolean;
  tiles: Tile[];
}

export type BriefState = "draft" | "approved" | "rejected" | "expired" | "replaced";
export interface BriefRow {
  id: string;
  week: string; // its Monday
  name: string; // week of 14 Dec 2026
  revision: number;
  state: BriefState;
  madeAt: string;
  decidedAt: string | null;
  decidedBy: string | null;
}

export interface BriefFigure {
  metric: string;
  name: string;
  feed: string;
  unit: string;
  better: string;
  value: number | null;
  before: number | null;
  percent: number | null;
  target: number | null;
  problem: string;
  expected: { value: number; low: number; high: number; name: string } | null;
  noForecast: string;
}

export interface Brief extends BriefRow {
  seen: string; // the fingerprint of what is shown: approving names it
  callsLeft: number; // how often the AI may still write for it
  current: boolean; // of a draft: the data is still the same
  endsAt: string;
  lines: { text: string; typedBy: string | null; changedBy: string | null; ai?: boolean }[];
  facts: {
    name: string;
    figures: BriefFigure[];
    alerts: { sentence: string }[];
    moreAlerts: number;
    remarks: { metric: string; text: string }[];
    leftOut: { feed: string; completeTo: string | null }[];
    cleaning?: OpenPoints[]; // when it was made
  };
}

export interface BriefList {
  briefs: BriefRow[];
  schedule: Schedule | null;
  making: boolean;
  week: { start: string; name: string; missing: { feed: string; completeTo: string | null }[]; watched: boolean };
  mayDownload: boolean;
}
