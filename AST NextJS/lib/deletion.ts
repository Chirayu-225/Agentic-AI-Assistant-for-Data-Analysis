/**
 * lib/deletion.ts — the words every delete shares: what it cannot reach, and the word that confirms deleting an account.
 */
export const CONFIRM_WORD = "DELETE";

/** A team that would be left without an owner, and who could take it over. */
export interface TeamToSettle {
  id: string;
  name: string;
  members: { id: string; email: string; role: string }[];
}
/** For each such team: the id of the new owner, or DELETE_TEAM. */
export type TeamChoices = Record<string, string>;
export const DELETE_TEAM = "delete";

export const NOT_REACHED = [
  "text that was already sent to the AI provider to answer your questions",
  "backups you made of this computer or of its database",
  "files you have downloaded",
  "places on the disk that were freed but not yet written over",
];

/** What can be deleted by itself. The names are also the addresses under /api/deletion. */
export const KINDS = { datasets: "dataset", documents: "document", history: "saved answer", results: "saved result", feeds: "regular table", metrics: "metric", kpis: "watched figure", dashboards: "dashboard", briefs: "brief", memory: "remembered entry" } as const;
export type DeletionKind = keyof typeof KINDS;
export const isKind = (kind: string): kind is DeletionKind => Object.prototype.hasOwnProperty.call(KINDS, kind);

export interface Deletion {
  success: boolean;
  name?: string;
  goes?: string[];
  stays?: string[];
  forEverybody?: string; // in a team: who added it, and that it is gone for everybody
  error?: string;
}
