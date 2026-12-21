"use client";

import { createContext, useCallback, useContext, useState, type ReactNode } from "react";
import type { UploadedFile } from "@/components/FileUpload";
import type { OpenDocumentResponse } from "@/lib/pythonClient";

export interface JoinFile extends UploadedFile {
  alias?: string | null;
}

/** A document that is indexed already: the Documents tab opens its index instead of indexing it. */
export interface OpenedDocument extends UploadedFile {
  documentId: string;
  opened?: OpenDocumentResponse; // already asked for by the page that opens it
}

/** What another page asks the workspace to open. `question` is put into the question box and not asked by itself. */
export type Opening =
  | { to: "analysis"; file: UploadedFile; question?: string }
  | { to: "join"; files: JoinFile[]; question?: string }
  | { to: "document"; file: OpenedDocument; question?: string };

const OpenFileContext = createContext<{ opening: Opening | null; open: (o: Opening) => void }>({ opening: null, open: () => {} });

/** Hands datasets opened on "My datasets" or "History" to the workspace, which stays mounted behind those pages. */
export function OpenFileProvider({ children }: { children: ReactNode }) {
  const [opening, setOpening] = useState<Opening | null>(null);
  // Always a new object: opening the same dataset again loads it again.
  const open = useCallback((o: Opening) => setOpening({ ...o }), []);
  return <OpenFileContext.Provider value={{ opening, open }}>{children}</OpenFileContext.Provider>;
}

export const useOpenFile = () => useContext(OpenFileContext);
