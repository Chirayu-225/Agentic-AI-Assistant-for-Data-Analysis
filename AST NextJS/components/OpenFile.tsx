"use client";

import { createContext, useCallback, useContext, useState, type ReactNode } from "react";
import type { UploadedFile } from "@/components/FileUpload";

interface Opened {
  file: UploadedFile | null;
  open: (file: UploadedFile) => void;
}

const OpenFileContext = createContext<Opened>({ file: null, open: () => {} });

/** Hands a dataset opened on "My datasets" to the workspace, which stays mounted behind that page. */
export function OpenFileProvider({ children }: { children: ReactNode }) {
  const [file, setFile] = useState<UploadedFile | null>(null);
  // Always a new object: opening the same dataset again loads it again.
  const open = useCallback((f: UploadedFile) => setFile({ ...f }), []);
  return <OpenFileContext.Provider value={{ file, open }}>{children}</OpenFileContext.Provider>;
}

export const useOpenFile = () => useContext(OpenFileContext);
