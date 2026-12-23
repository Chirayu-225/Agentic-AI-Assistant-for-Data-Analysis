"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import DeleteDialog, { DeleteButton } from "@/components/DeleteDialog";
import DocumentList from "@/components/DocumentList";
import { useOpenFile } from "@/components/OpenFile";
import { plainError } from "@/lib/plainError";
import type { DatasetGroup, DatasetListResponse, OpenDatasetResponse, StoredDataset } from "@/lib/pythonClient";
import { ask } from "@/lib/ask";
import { inWorkspace } from "@/lib/workspaceAddress";
import { useWorkspace } from "@/components/OpenWorkspace";

const SOURCES: Record<StoredDataset["source"], string> = {
  upload: "Upload",
  drive: "Google Drive",
  mysql: "MySQL",
  postgres: "PostgreSQL",
  document_table: "Table in a document",
  join: "Joined datasets",
};

const day = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", year: "numeric" });

export function fileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} bytes`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

const plural = (n: number, word: string) => `${n.toLocaleString("en-US")} ${word}${n === 1 ? "" : "s"}`;

/** The list itself, without its data: what the page shows for a given answer. */
export function DatasetRows({
  datasets,
  opening,
  onOpen,
  onDelete,
  bare = false,
  without = "",
}: {
  datasets: StoredDataset[];
  opening: string | null;
  onOpen: (d: StoredDataset) => void;
  onDelete?: (d: StoredDataset) => void;
  bare?: boolean; // inside a group, which has its own frame
  without?: string; // the document's name, which the group already says
}) {
  return (
    <ul className={bare ? "divide-y divide-border" : "border border-border rounded-lg bg-panel divide-y divide-border"}>
      {datasets.map((d) => (
        <li key={d.id} className="flex flex-wrap items-center gap-x-6 gap-y-2 px-5 py-4">
          <div className="min-w-0 flex-1 basis-64">
            <p className="font-mono text-base text-text truncate" title={d.name}>
              {without && d.name.startsWith(`${without} - `) ? d.name.slice(without.length + 3) : d.name}
            </p>
            <p className="font-mono text-[13px] text-muted mt-1">
              {SOURCES[d.source] ?? "Upload"} · {fileSize(d.bytes)}
              {d.addedBy && ` · added by ${d.addedBy}`}
            </p>
          </div>
          <p className="font-mono text-sm text-muted w-28">{d.rows === null ? "rows counted when opened" : plural(d.rows, "row")}</p>
          <p className="font-mono text-sm text-muted w-24">{plural(d.versions, "version")}</p>
          <p className="font-mono text-sm text-muted w-28">
            <time dateTime={d.changedAt}>{day.format(new Date(d.changedAt))}</time>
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

/** The tables taken from documents: one line per document, closed until Show is pressed. */
export function DatasetGroups({
  groups,
  openGroups,
  onToggle,
  opening,
  onOpen,
  onDelete,
}: {
  groups: DatasetGroup[];
  openGroups: Record<string, boolean>;
  onToggle: (g: DatasetGroup, open: boolean) => void;
  opening: string | null;
  onOpen: (d: StoredDataset) => void;
  onDelete?: (d: StoredDataset) => void;
}) {
  return (
    <ul className="flex flex-col gap-4">
      {groups.map((g) => {
        const open = openGroups[g.documentId] ?? g.open;
        const label = `${plural(g.total, "table")} from ${g.documentName}`;
        return (
          <li key={g.documentId} className="border border-border rounded-lg bg-panel">
            <div className="flex flex-wrap items-center gap-x-6 gap-y-2 px-5 py-4">
              <p className="min-w-0 flex-1 basis-64 font-mono text-base text-text truncate" title={label}>
                {label}
              </p>
              <button
                type="button"
                onClick={() => onToggle(g, !open)}
                aria-expanded={open}
                aria-label={`${open ? "Hide" : "Show"} ${label}`}
                className="px-4 py-2 rounded-md border border-border bg-canvas text-accent font-mono text-sm hover:bg-border transition-colors"
              >
                {open ? "Hide" : "Show"}
              </button>
            </div>
            {open && (
              <div className="border-t border-border">
                <DatasetRows datasets={g.tables} opening={opening} onOpen={onOpen} onDelete={onDelete} bare without={g.documentName} />
                {g.tables.length < g.total && (
                  <p className="font-mono text-sm text-muted px-5 pb-4">{`${g.tables.length} of ${g.total} tables match your search.`}</p>
                )}
              </div>
            )}
          </li>
        );
      })}
    </ul>
  );
}

export function NoDatasets({ search }: { search: string }) {
  return (
    <section className="border border-border rounded-lg bg-panel p-6">
      <p className="text-text text-base">
        {search
          ? `No dataset has “${search}” in its name.`
          : "You have no datasets yet. Upload a file on the analysis page and it will be listed here, with every cleaned version."}
      </p>
    </section>
  );
}

export default function DatasetList() {
  const router = useRouter();
  const workspace = useWorkspace();
  const { open } = useOpenFile();
  const [typed, setTyped] = useState("");
  const [shown, setShown] = useState<{ search: string; data: DatasetListResponse } | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [opening, setOpening] = useState<string | null>(null);
  const [openGroups, setOpenGroups] = useState<Record<string, boolean>>({}); // what the user pressed; otherwise a search opens them

  const [deleting, setDeleting] = useState<StoredDataset | null>(null);
  const [round, setRound] = useState(0); // counts up when something was deleted: the list is read again

  useEffect(() => {
    let stale = false;
    const search = typed.trim();
    const timer = setTimeout(
      async () => {
        try {
          const res = await ask(`/api/datasets?${new URLSearchParams({ search })}`, { cache: "no-store" });
          const data = (await res.json()) as DatasetListResponse;
          if (stale) return;
          if (!res.ok || !data.success) throw new Error(data.error ?? "Your datasets could not be listed. Please try again.");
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
  }, [typed, round]);

  async function handleOpen(d: StoredDataset) {
    setOpening(d.id);
    setProblem(null);
    try {
      const res = await ask(`/api/datasets/${d.id}/open`, { method: "POST" });
      const data = (await res.json()) as OpenDatasetResponse;
      if (!res.ok || !data.success || !data.url || !data.filename) throw new Error(data.error ?? "This dataset could not be opened. Please try again.");
      open({ to: "analysis", file: { url: data.url, filename: data.filename } });
      router.push(inWorkspace(workspace.id, "/"));
    } catch (err) {
      setProblem(plainError(err));
      setOpening(null);
    }
  }

  const list = shown?.data.datasets ?? [];
  const groups = shown?.data.groups ?? [];
  const more = (shown?.data.total ?? 0) - list.length;
  return (
    <div className="flex flex-col gap-4">
      <label className="flex flex-col gap-2">
        <span className="font-mono text-[13px] text-muted tracking-widest">SEARCH BY NAME</span>
        <input
          type="search"
          value={typed}
          onChange={(e) => setTyped(e.target.value)}
          maxLength={200}
          placeholder="orders"
          className="w-full max-w-md rounded-md border border-border bg-panel px-3 py-2 font-mono text-base text-text
                     placeholder:text-muted/60 focus:outline-none focus:border-accent"
        />
      </label>
      {problem && (
        <p role="alert" className="border border-danger-border bg-danger-bg/30 rounded-lg p-4 text-danger-soft text-base">
          {problem}
        </p>
      )}
      {!shown && !problem && <p className="font-mono text-base text-accent animate-pulse">▸ Loading your datasets...</p>}
      {shown && list.length > 0 && <DatasetRows datasets={list} opening={opening} onOpen={handleOpen} onDelete={workspace.mayChange ? setDeleting : undefined} />}
      {shown && groups.length > 0 && (
        <DatasetGroups
          groups={groups}
          openGroups={openGroups}
          onToggle={(g, open) => setOpenGroups((now) => ({ ...now, [g.documentId]: open }))}
          opening={opening}
          onOpen={handleOpen}
          onDelete={workspace.mayChange ? setDeleting : undefined}
        />
      )}
      {shown && list.length === 0 && groups.length === 0 && <NoDatasets search={shown.search} />}
      {more > 0 && <p className="font-mono text-sm text-muted">{plural(more, "more dataset")}. Search by name to find them.</p>}
      <DocumentList search={typed.trim()} onDeleted={() => setRound((n) => n + 1)} />
      {deleting && (
        <DeleteDialog
          item={{ kind: "datasets", id: deleting.id, name: deleting.name }}
          onClose={() => setDeleting(null)}
          onDeleted={() => {
            setDeleting(null);
            setRound((n) => n + 1);
          }}
        />
      )}
    </div>
  );
}
