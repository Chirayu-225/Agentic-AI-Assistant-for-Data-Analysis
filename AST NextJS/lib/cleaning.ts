import type { HeldReason } from "@/lib/bi";
/** What a person sees and decides about the cleaning of a dataset. Made by the service (data_cleaning/clean_review.py). */
export const MOST_ANSWERS = 300;

export interface Example {
  line: number; // of the file
  before: string;
  after: string;
}

export interface Choice {
  key: string;
  words: string;
  chosen: boolean;
  kind?: "text" | "number" | "date" | "yes_no"; // what the column is afterwards
  cells?: number; // that change
  blank?: number;
  beside?: boolean; // false: the texts that are blank then are only in the uploaded file
  sum?: [string, string]; // of the column, before and after. "" before: it was text
  more?: string[]; // columns that are added
  rows?: number; // that go
  sums?: { column: string; before: string; after: string }[];
  examples?: Example[];
}

export interface CleaningItem {
  question: string;
  rule: string;
  column: string;
  words: string;
  count: number;
  choices: Choice[];
  chosen: string;
  suggested?: string; // the choice that the AI thinks is likely. Nobody checked it
  seen: string; // the digest of this card. A decision names it
}

export interface CleaningStep {
  question: string;
  rule: string;
  column: string;
  words: string;
  count: number;
  blank: number;
  unread: number;
  on: boolean;
  fixed: boolean; // cannot be taken back
  seen: string;
}

export interface CleaningPage {
  success: boolean;
  error?: string;
  name?: string;
  versionNo?: number;
  who?: string; // who added the data, in a team
  you?: boolean; // may decide
  right?: string;
  new?: boolean; // this cleaning made the table that is used now
  stopped?: string;
  waiting?: { rule: string; count: number; items: CleaningItem[] }[];
  answered?: CleaningItem[];
  steps?: { rule: string; on: boolean; count: number; items: CleaningStep[] }[];
  said?: { rule: string; column: string; count: number; words: string; failed: boolean }[];
  versions?: { number: number; words: string; at: string; now: boolean }[];
  compared?: { rows: [number, number]; columns: { column: string; words: string }[]; count: number; first?: boolean; damaged?: boolean }; // first: the file was used as it came. damaged: the table in use cannot be read
  help?: { state: "" | "offer" | "asking" | "done" | "failed"; roles: { column: string; role: string }[] }; // of the AI, one call for files with these columns
  problem?: string; // why the last Apply on a large file changed nothing
  working?: CleaningWork; // a large file: a job looks at it or applies the choices, and there are no cards yet
}

export interface CleaningWork {
  job: string;
  applies: boolean; // the choices of the last Apply, not only a look
  status: string;
  elapsed: number;
  before: number; // jobs that come first
  worker: boolean; // false: nothing works on the queue
}

/** How long to wait before asking again. A large file takes minutes. */
export const ASK_AGAIN_MS = 4_000;

export interface CleaningAnswer {
  question: string;
  choice: string;
  seen: string;
}

export interface CleaningDone {
  success: boolean;
  applied?: number;
  feeds?: { name: string; state: "current" | "held"; reasons: HeldReason[] }[]; // regular tables where this file was held
  changed?: boolean; // the cards were not the ones on the screen
  error?: string;
  page?: CleaningPage;
}

/** One line about what a choice does, for a person. */
export function effectWords(c: Choice): string {
  const n = (x: number) => x.toLocaleString("en-US");
  const out: string[] = [];
  if (c.rows) out.push(`${n(c.rows)} row${c.rows === 1 ? "" : "s"} set aside`);
  if (c.cells) out.push(`${n(c.cells)} cell${c.cells === 1 ? "" : "s"} change`);
  if (c.blank) out.push(`${n(c.blank)} blank${c.beside === false ? "" : `, with ${c.blank === 1 ? "its" : "their"} text beside`}`);
  if (c.sum) out.push(c.sum[0] && c.sum[0] !== c.sum[1] ? `the sum goes from ${c.sum[0]} to ${c.sum[1]}` : `the sum is ${c.sum[1]}`);
  for (const s of c.sums ?? []) out.push(`the sum of ${s.column} goes from ${s.before} to ${s.after}`);
  if (c.more?.length) out.push(`new column${c.more.length === 1 ? "" : "s"}: ${c.more.join(", ")}`);
  return out.join(" · ");
}
