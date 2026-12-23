/** lib/outside.ts — AI programs outside of this app: the owner's switch and the access tokens (AST 2.0/auth/outside_tokens.py). */
import type { Bridge } from "@/lib/outsideSettings";
import type { PrivacyLevel } from "@/lib/privacy";

export type OutsideSwitch = "off" | "figures" | "figures_and_text";
export type OutsideRight = "read" | "compute" | "documents";

export interface OutsideProgram {
  id: string;
  name: string;
  team: string | null; // null: the personal workspace
  rights: OutsideRight[];
  expiresAt: string;
  lastUsedAt: string | null;
}

export interface OutsidePrograms {
  success: boolean;
  error?: string;
  items: OutsideProgram[];
  outside: OutsideSwitch; // of the open workspace
  level: PrivacyLevel;
  mayCompute: boolean;
  mostDays: number;
  bridge: Bridge;
}

export interface NewOutsideToken {
  success: boolean;
  error?: string;
  token?: string; // shown once: it cannot be asked for again
}

export const OUTSIDE_CHOICES: { value: OutsideSwitch; label: string; about: string }[] = [
  { value: "off", label: "Nothing", about: "No AI program outside of this app gets anything. Every access token for this workspace ends." },
  { value: "figures", label: "Figures", about: "Names of files and columns, and calculated figures. Never a list of rows, and no text of a document." },
  { value: "figures_and_text", label: "Figures and text", about: "Also passages of documents. With many questions a whole document can be read that way. Personal data with a known form is masked first; names of people are not." },
];

export const OUTSIDE_RIGHTS: { value: OutsideRight; label: string; short: string }[] = [
  { value: "read", label: "See the list of files, their columns and the saved answers", short: "look" },
  { value: "compute", label: "Ask for calculations", short: "calculate" },
  { value: "documents", label: "Search in documents", short: "search documents" },
];

export const DAYS = [7, 30, 90];
