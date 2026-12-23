"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import DeleteDialog, { DeleteButton } from "@/components/DeleteDialog";
import { useOpenFile } from "@/components/OpenFile";
import { plainError } from "@/lib/plainError";
import type { DocumentListResponse, OpenDocumentResponse, StoredDocument } from "@/lib/pythonClient";
import { ask } from "@/lib/ask";
import { inWorkspace } from "@/lib/workspaceAddress";
import { useWorkspace } from "@/components/OpenWorkspace";

const day = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", year: "numeric" });
const plural = (n: number, word: string) => `${n.toLocaleString("en-US")} ${word}${n === 1 ? "" : "s"}`;

const STATUS: Record<StoredDocument["status"], string> = {
  ready: "ready",
  indexing: "in the queue or being indexed",
  failed: "indexing failed",
  interrupted: "indexing was interrupted",
};

/** "personal data: high", in the words of the notice shown after indexing. */
export function personalData(level: StoredDocument["personalData"]): string {
  if (level === "high" || level === "medium") return `personal data: ${level}`;
  return level === "none" ? "no personal data found" : "personal data not checked";
}

/** The list itself, without its data: what the page shows for a given answer. */
export function DocumentRows({
  documents,
  opening,
  onOpen,
  onDelete,
}: {
  documents: StoredDocument[];
  opening: string | null;
  onOpen: (d: StoredDocument) => void;
  onDelete?: (d: StoredDocument) => void;
}) {
  return (
    <ul className="border border-border rounded-lg bg-panel divide-y divide-border">
      {documents.map((d) => (
        <li key={d.id} className="flex flex-wrap items-center gap-x-6 gap-y-2 px-5 py-4">
          <div className="min-w-0 flex-1 basis-48">
            <p className="font-mono text-base text-text truncate" title={d.name}>
              {d.name}
            </p>
            <p className={`font-mono text-[13px] mt-1 ${d.status === "ready" ? "text-muted" : "text-warn"}`}>{STATUS[d.status] ?? "not ready"}{d.addedBy && ` · added by ${d.addedBy}`}</p>
          </div>
          <p className="font-mono text-sm text-muted w-32">{d.passages === null ? "no passages yet" : plural(d.passages, "passage")}</p>
          <p className="font-mono text-sm text-muted w-48">{personalData(d.personalData)}</p>
          <p className="font-mono text-sm text-muted w-28">
            <time dateTime={d.createdAt}>{day.format(new Date(d.createdAt))}</time>
          </p>
          <button
            type="button"
            onClick={() => onOpen(d)}
            disabled={opening !== null}
            aria-label={`Open ${d.name}`}
            className="px-4 py-2 rounded-md border border-border bg-canvas text-accent font-mono text-sm
                       hover:bg-border transition-colors disabled:opacity-50"
          >
            {opening === d.id ? "Opening..." : "Open"}
          </button>
          {onDelete && <DeleteButton name={d.name} disabled={opening !== null} onClick={() => onDelete(d)} />}
        </li>
      ))}
    </ul>
  );
}

export function NoDocuments({ search }: { search: string }) {
  return (
    <section className="border border-border rounded-lg bg-panel p-6">
      <p className="text-text text-base">
        {search
          ? `No document has “${search}” in its name.`
          : "You have no documents yet. Upload a PDF, Word or text file on the Documents tab and it will be listed here once it is indexed."}
      </p>
    </section>
  );
}

/** The "// DOCUMENTS" part of My datasets. Opening one uses its kept index: nothing is indexed or scanned again. */
export default function DocumentList({ search, onDeleted }: { search: string; onDeleted: () => void }) {
  const router = useRouter();
  const workspace = useWorkspace();
  const { open } = useOpenFile();
  const [shown, setShown] = useState<{ search: string; data: DocumentListResponse } | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [opening, setOpening] = useState<string | null>(null);

  const [deleting, setDeleting] = useState<StoredDocument | null>(null);
  const [round, setRound] = useState(0); // counts up when one was deleted: the list is read again

  useEffect(() => {
    let stale = false;
    const timer = setTimeout(
      async () => {
        try {
          const res = await ask(`/api/documents?${new URLSearchParams({ search })}`, { cache: "no-store" });
          const data = (await res.json()) as DocumentListResponse;
          if (stale) return;
          if (!res.ok || !data.success) throw new Error(data.error ?? "Your documents could not be listed. Please try again.");
          setShown({ search, data });
          setProblem(null);
        } catch (err) {
          if (!stale) setProblem(plainError(err));
        }
      },
      search ? 250 : 0,
    );
    return () => {
      stale = true;
      clearTimeout(timer);
    };
  }, [search, round]);

  async function handleOpen(d: StoredDocument) {
    setOpening(d.id);
    setProblem(null);
    try {
      const res = await ask(`/api/documents/${d.id}/open`, { method: "POST" });
      const data = (await res.json()) as OpenDocumentResponse;
      // A document that cannot be asked about is opened too: the Documents tab says why and offers to index it again.
      if (!res.ok || !data.fileUrl) throw new Error(data.error ?? "This document could not be opened. Please try again.");
      open({ to: "document", file: { url: data.fileUrl, filename: data.filename ?? d.name, documentId: d.id, opened: data } });
      router.push(inWorkspace(workspace.id, "/"));
    } catch (err) {
      setProblem(plainError(err));
      setOpening(null);
    }
  }

  const list = shown?.data.documents ?? [];
  const more = (shown?.data.total ?? 0) - list.length;
  return (
    <section className="flex flex-col gap-4 mt-6" aria-label="Documents">
      <p className="font-mono text-sm text-accent tracking-widest">// DOCUMENTS</p>
      {problem && (
        <p role="alert" className="border border-danger-border bg-danger-bg/30 rounded-lg p-4 text-danger-soft text-base">
          {problem}
        </p>
      )}
      {!shown && !problem && <p className="font-mono text-base text-accent animate-pulse">▸ Loading your documents...</p>}
      {shown && (list.length > 0 ? <DocumentRows documents={list} opening={opening} onOpen={handleOpen} onDelete={workspace.mayChange ? setDeleting : undefined} /> : <NoDocuments search={shown.search} />)}
      {more > 0 && <p className="font-mono text-sm text-muted">{plural(more, "more document")}. Search by name to find them.</p>}
      {deleting && (
        <DeleteDialog
          item={{ kind: "documents", id: deleting.id, name: deleting.name }}
          onClose={() => setDeleting(null)}
          onDeleted={() => {
            setDeleting(null);
            setRound((n) => n + 1);
            onDeleted(); // the tables taken from it are gone too
          }}
        />
      )}
    </section>
  );
}
