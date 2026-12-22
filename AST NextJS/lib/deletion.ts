/**
 * lib/deletion.ts — the words every delete shares: what it cannot reach, and the word that confirms deleting an account.
 */
export const CONFIRM_WORD = "DELETE";

export const NOT_REACHED = [
  "text that was already sent to the AI provider to answer your questions",
  "backups you made of this computer or of its database",
  "files you have downloaded",
  "places on the disk that were freed but not yet written over",
];

/** What can be deleted by itself. The names are also the addresses under /api/deletion. */
export const KINDS = { datasets: "dataset", documents: "document", history: "saved answer", results: "saved result" } as const;
export type DeletionKind = keyof typeof KINDS;
export const isKind = (kind: string): kind is DeletionKind => Object.prototype.hasOwnProperty.call(KINDS, kind);

export interface Deletion {
  success: boolean;
  name?: string;
  goes?: string[];
  stays?: string[];
  error?: string;
}
