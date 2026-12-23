"use client";

import { useEffect, useState, type ReactNode } from "react";
import { usePathname } from "next/navigation";
import Sidebar from "@/components/Sidebar";
import Header from "@/components/Header";
import CsvAnalysisTab from "@/components/CsvAnalysisTab";
import DocumentIntelligenceTab from "@/components/DocumentIntelligenceTab";
import MultiTableTab from "@/components/MultiTableTab";
import type { UploadedFile } from "@/components/FileUpload";
import { ViewerNotice } from "@/components/OpenWorkspace";
import { splitWorkspace } from "@/lib/workspaceAddress";
import { useOpenFile, type JoinFile, type OpenedDocument } from "@/components/OpenFile";

type Tab = "csv" | "document" | "multi";

/**
 * The three analysis tabs. app/(app)/layout.tsx keeps this mounted on every page and only hides it on the others, so opening
 * "Account" and coming back does not throw away an analysis in progress.
 */
export default function Workspace() {
  const visible = splitWorkspace(usePathname()).path === "/";
  const [tab, setTab] = useState<Tab>("csv");
  const [csvFile, setCsvFile] = useState<UploadedFile | null>(null);
  const [docFile, setDocFile] = useState<UploadedFile | OpenedDocument | null>(null);

  const [joinPreset, setJoinPreset] = useState<{ files: JoinFile[]; question?: string } | null>(null);

  // A dataset opened on "My datasets" or "History" takes the same way as an upload.
  const { opening } = useOpenFile();
  useEffect(() => {
    if (!opening) return;
    if (opening.to === "join") {
      setJoinPreset({ files: opening.files, question: opening.question });
      setTab("multi");
    } else if (opening.to === "document") {
      setDocFile({ ...opening.file, question: opening.question });
      setTab("document");
    } else {
      setCsvFile({ ...opening.file, question: opening.question });
      setTab("csv");
    }
  }, [opening]);

  return (
    <div className={visible ? "min-h-screen flex" : "hidden"}>
      <Sidebar
        onCsvUploaded={(f: UploadedFile) => {
          setCsvFile(f);
          setTab("csv");
        }}
        onDocUploaded={(f: UploadedFile) => {
          setDocFile(f);
          setTab("document");
        }}
      />

      <main className="flex-1 min-w-0 px-8 py-10">
        <Header />
        <ViewerNotice />

        <div className="flex gap-6 border-b border-border mb-6">
          <TabButton active={tab === "csv"} onClick={() => setTab("csv")}>
            ⚡ Spreadsheet Analysis
          </TabButton>
          <TabButton active={tab === "document"} onClick={() => setTab("document")}>
            📄 Documents <BetaTag />
          </TabButton>
          <TabButton active={tab === "multi"} onClick={() => setTab("multi")}>
            🔗 Join Datasets <BetaTag />
          </TabButton>
        </div>

        {/*
          All three tabs stay MOUNTED at all times — only CSS visibility
          switches between them (`hidden` vs not), rather than the old
          ternary that rendered just one and let React unmount the
          others.

          WHY THIS CHANGED (live bug): CsvAnalysisTab and
          DocumentIntelligenceTab each run a real network call inside a
          useEffect keyed on their `file`/`file` prop the moment they
          mount (/api/profile, /api/rag/index respectively) — see those
          components' own effects. Unmounting on tab-switch and
          remounting on switch-back doesn't preserve React state across
          that gap; it throws it away, so the component's effect fires
          again from scratch as if it were seeing the file for the first
          time. Concretely: pick a table on the Document Intelligence
          tab (→ CSV Analysis, correct), then click back to Document
          Intelligence — the old code unmounted DocumentIntelligenceTab
          when you left and remounted a BRAND NEW instance when you
          returned, which re-ran /api/rag/index (re-parsing, re-chunking,
          re-embedding the same PDF) instead of just showing the table
          list you'd already gotten back — from the user's side, "you
          can't go back to choosing a different table," since it looked
          like the app lost track of what it already found until that
          full re-index finished. Keeping all three mounted and just
          hiding the inactive ones with CSS fixes this for every tab
          pair, not only Document Intelligence → CSV, and is the
          standard fix for "switching tabs shouldn't cost a re-fetch."
        */}
        <div className={tab === "csv" ? "" : "hidden"}>
          <CsvAnalysisTab file={csvFile} />
        </div>
        <div className={tab === "document" ? "" : "hidden"}>
          <DocumentIntelligenceTab
            file={docFile}
            onAnalyzeTable={(table) => {
              // A table extracted from a PDF (table_extraction.py) is an
              // ordinary CSV Blob URL by the time it gets here — handing
              // it to the SAME CsvAnalysisTab a regular upload uses, no
              // different code path, so it gets full profiling/cleaning/
              // auto-analyze/follow-up for free.
              setCsvFile(table);
              setTab("csv");
            }}
          />
        </div>
        <div className={tab === "multi" ? "" : "hidden"}>
          {/* A join result used as a new dataset is an ordinary stored file by the time it gets here. */}
          <MultiTableTab
            preset={joinPreset}
            onAnalyzeResult={(f) => {
              setCsvFile(f);
              setTab("csv");
            }}
          />
        </div>
      </main>
    </div>
  );
}

// Spreadsheet Analysis is the product; the other two tabs are useful
// extensions but are not yet covered by the held-out evals to the same
// standard, so they're labelled as beta rather than presented as equals.
function BetaTag() {
  return (
    <span className="ml-1 align-middle text-xs tracking-widest border border-border rounded px-1 py-px text-muted">
      BETA
    </span>
  );
}

function TabButton({
  active,
  onClick,
  children,
}: {
  active: boolean;
  onClick: () => void;
  children: ReactNode;
}) {
  return (
    <button
      onClick={onClick}
      className={`pb-3 px-1 font-mono text-base border-b-2 transition-colors ${
        active
          ? "border-accent text-accent"
          : "border-transparent text-muted hover:text-text"
      }`}
    >
      {children}
    </button>
  );
}
