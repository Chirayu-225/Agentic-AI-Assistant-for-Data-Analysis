"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import DocumentList from "@/components/DocumentList";
import { useOpenFile } from "@/components/OpenFile";
import { plainError } from "@/lib/plainError";
import type { DatasetListResponse, OpenDatasetResponse, StoredDataset } from "@/lib/pythonClient";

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
}: {
  datasets: StoredDataset[];
  opening: string | null;
  onOpen: (d: StoredDataset) => void;
}) {
  return (
    <ul className="border border-border rounded-lg bg-panel divide-y divide-border">
      {datasets.map((d) => (
        <li key={d.id} className="flex flex-wrap items-center gap-x-6 gap-y-2 px-5 py-4">
          <div className="min-w-0 flex-1 basis-64">
            <p className="font-mono text-base text-text truncate" title={d.name}>
              {d.name}
            </p>
            <p className="font-mono text-[13px] text-muted mt-1">
              {SOURCES[d.source] ?? "Upload"} · {fileSize(d.bytes)}
            </p>
          </div>
          <p className="font-mono text-sm text-muted w-28">{d.rows === null ? "rows not counted yet" : plural(d.rows, "row")}</p>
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
        </li>
      ))}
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
  const { open } = useOpenFile();
  const [typed, setTyped] = useState("");
  const [shown, setShown] = useState<{ search: string; data: DatasetListResponse } | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [opening, setOpening] = useState<string | null>(null);

  useEffect(() => {
    let stale = false;
    const search = typed.trim();
    const timer = setTimeout(
      async () => {
        try {
          const res = await fetch(`/api/datasets?${new URLSearchParams({ search })}`, { cache: "no-store" });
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
  }, [typed]);

  async function handleOpen(d: StoredDataset) {
    setOpening(d.id);
    setProblem(null);
    try {
      const res = await fetch(`/api/datasets/${d.id}/open`, { method: "POST" });
      const data = (await res.json()) as OpenDatasetResponse;
      if (!res.ok || !data.success || !data.url || !data.filename) throw new Error(data.error ?? "This dataset could not be opened. Please try again.");
      open({ to: "analysis", file: { url: data.url, filename: data.filename } });
      router.push("/");
    } catch (err) {
      setProblem(plainError(err));
      setOpening(null);
    }
  }

  const list = shown?.data.datasets ?? [];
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
      {shown && (list.length > 0 ? <DatasetRows datasets={list} opening={opening} onOpen={handleOpen} /> : <NoDatasets search={shown.search} />)}
      {more > 0 && <p className="font-mono text-sm text-muted">{plural(more, "more dataset")}. Search by name to find them.</p>}
      <DocumentList search={typed.trim()} />
    </div>
  );
}
