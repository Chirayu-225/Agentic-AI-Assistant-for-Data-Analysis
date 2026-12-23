/** lib/privacy.ts — the privacy level of a workspace and what goes to the AI, as the backend describes them (AST 2.0/jobs/privacy.py). */
import type { OutsideSwitch } from "@/lib/outside";

export type PrivacyLevel = "standard" | "strict" | "no_ai";
export type BackupChoice = "always" | "not_high" | "never";
export type HighRiskChoice = "refuse" | "ask" | "allow";

export interface PrivacyChoices {
  level: PrivacyLevel;
  backup: BackupChoice;
  highRisk: HighRiskChoice;
  viewersDownload: boolean;
}

export interface PrivacyAnswer extends PrivacyChoices {
  success: boolean;
  error?: string;
  mayChange: boolean;
  team: boolean;
  backupConfigured: boolean;
  outside: OutsideSwitch; // what AI programs outside of this app may get. Changed apart from the choices
}

export interface SentColumn {
  name: string;
  private: boolean; // its values are not sent
  marked: boolean; // because somebody said so
  cleared: boolean; // an owner said that it was recognised wrongly
}

/** What goes to the AI for one dataset or document. `text` is the text itself, made as it is made for a question. */
export interface SentPreview {
  success: boolean;
  error?: string;
  level: PrivacyLevel;
  allowed: boolean;
  why: string;
  canAllow: boolean;
  sentence: string;
  more?: string;
  text?: string;
  columns: SentColumn[];
  mayMark?: boolean;
  mayClear?: boolean;
}

/** Which dataset or document is meant. */
export type SentItem = { fileUrl: string; filename: string; join?: boolean } | { docId: string };

export const LEVELS: { value: PrivacyLevel; label: string; about: string; off: string }[] = [
  {
    value: "standard",
    label: "Standard",
    about: "The AI gets your question, the column names, a few values from the table, calculated results and passages of documents. Personal data is masked first.",
    off: "Every feature works.",
  },
  {
    value: "strict",
    label: "Strict",
    about: "The AI gets only your question, the names and types of the columns, and counts. No value from a cell and no text of a document.",
    off: "Questions about tables, joins and charts work, but may be less exact. Auto-Analyze, follow-ups, the Data Quality Agent and everything about documents are off.",
  },
  {
    value: "no_ai",
    label: "No AI",
    about: "Nothing goes to the AI.",
    off: "Uploading, the profile, rule-based cleaning, the data checks and everything already saved work. Questions and reports are off.",
  },
];

export const BACKUP_CHOICES: { value: BackupChoice; label: string }[] = [
  { value: "always", label: "Yes, for every file" },
  { value: "not_high", label: "Yes, but not for files with a lot of personal data" },
  { value: "never", label: "No, then the question is not answered" },
];

export const HIGH_RISK_CHOICES: { value: HighRiskChoice; label: string }[] = [
  { value: "refuse", label: "Never send them" },
  { value: "ask", label: "Ask each person first, for each file" },
  { value: "allow", label: "Send them like other files" },
];

/** What each request of the pages may carry, by its last word in the address. */
export const PRIVACY_STEPS = ["preview", "column", "allow"] as const;
export type PrivacyStep = (typeof PRIVACY_STEPS)[number];
