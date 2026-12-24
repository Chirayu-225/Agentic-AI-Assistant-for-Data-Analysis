"use client";

import { useWorkspace, WorkspaceLink } from "@/components/OpenWorkspace";
import { useEffect, useState } from "react";
import DeleteDialog, { DeleteButton } from "@/components/DeleteDialog";
import { HISTORY_TABS, type HistoryTab } from "@/lib/historyTabs";
import { plainError } from "@/lib/plainError";
import type { HistoryListResponse, SavedItemRow } from "@/lib/pythonClient";
import { ask } from "@/lib/ask";
import { inWorkspace } from "@/lib/workspaceAddress";

const when = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });

/** How far an answer was checked, in the words it was given with. */
export function StatusLabel({ item }: { item: SavedItemRow }) {
  const small = "font-mono text-[13px]";
  if (item.status === "beta") {
    return (
      <span className={`${small} text-muted`}>
        <span className="text-xs tracking-widest border border-border rounded px-1 py-px mr-2">BETA</span>
        not cross-checked
      </span>
    );
  }
  if (item.status === "cross_checked") return <span className={`${small} text-accent`}>✓ cross-checked</span>;
  if (item.status === "computed_twice") return <span className={`${small} text-accent`}>✓ computed twice</span>;
  if (item.status === "findings") {
    return (
      <span className={`${small} text-muted`}>
        {item.verified} of {item.findings} verified
      </span>
    );
  }
  return <span className={`${small} text-muted`}>{item.status === "not_answered" ? "not answered" : "not cross-checked"}</span>;
}

export function HistoryRows({ items, onDelete }: { items: SavedItemRow[]; onDelete?: (s: SavedItemRow) => void }) {
  return (
    <ul className="border border-border rounded-lg bg-panel divide-y divide-border">
      {items.map((s) => (
        <li key={s.id} className="flex flex-wrap items-center gap-x-6 gap-y-2 px-5 py-4">
          <p className="font-mono text-sm text-muted w-28">
            <time dateTime={s.savedAt}>{when.format(new Date(s.savedAt))}</time>
          </p>
          <div className="min-w-0 flex-1 basis-64">
            <p className="text-base text-text truncate" title={s.title}>
              {s.kind === "follow_up" && <span className="text-muted">Follow-up: </span>}
              {s.title}
            </p>
            <p className="font-mono text-[13px] text-muted mt-1 truncate" title={s.datasets.join(", ")}>
              {s.datasets.join(", ")}
              {s.addedBy && ` · asked by ${s.addedBy}`}
            </p>
          </div>
          <p className="w-44">
            <StatusLabel item={s} />
          </p>
          <WorkspaceLink
            href={`/history/${s.type}/${s.id}`}
            aria-label={`Open ${s.title}`}
            className="px-4 py-2 rounded-md border border-border bg-canvas text-accent font-mono text-sm hover:bg-border transition-colors"
          >
            Open
          </WorkspaceLink>
          {onDelete && <DeleteButton name={s.title} onClick={() => onDelete(s)} />}
        </li>
      ))}
    </ul>
  );
}

export function NothingSaved({ tab, search }: { tab: HistoryTab; search: string }) {
  const text = search
    ? `No saved answer mentions “${search}”.`
    : tab === "documents"
      ? "You have no saved answers about documents yet. Ask a question on the Documents tab and the answer will be listed here."
      : tab === "joins"
        ? "You have no saved join results yet. Join two datasets on the analysis page and the result will be listed here."
        : tab === "outside"
          ? "There are no calculations by AI programs outside of this app yet. When such a program asks for a figure, the calculation will be listed here."
        : tab === "metrics"
          ? "No explanation of a metric is saved yet. Open a metric, choose “Why did it change?” and save it, and it will be listed here."
        : tab === "auto_analyze"
          ? "You have no saved reports yet. Run Auto-Analyze on a dataset and the report will be listed here."
          : "Nothing is saved yet. Ask a question about a dataset and the answer will be listed here.";
  return (
    <section className="border border-border rounded-lg bg-panel p-6">
      <p className="text-text text-base">{text}</p>
    </section>
  );
}

export default function HistoryList({ firstTab, firstSearch }: { firstTab: HistoryTab; firstSearch: string }) {
  const workspace = useWorkspace();
  const [tab, setTab] = useState<HistoryTab>(firstTab);
  const [typed, setTyped] = useState(firstSearch);
  const [page, setPage] = useState(1);
  const [shown, setShown] = useState<{ tab: HistoryTab; search: string; data: HistoryListResponse } | null>(null);
  const [problem, setProblem] = useState<string | null>(null);

  const [deleting, setDeleting] = useState<SavedItemRow | null>(null);
  const [round, setRound] = useState(0); // counts up when one was deleted: the list is read again

  useEffect(() => {
    let stale = false;
    const search = typed.trim();
    const timer = setTimeout(
      async () => {
        // Going back from a saved answer returns to the same tab and search.
        const here = new URLSearchParams({ ...(tab === "all" ? {} : { kind: tab }), ...(search ? { search } : {}) }).toString();
        window.history.replaceState(null, "", inWorkspace(workspace.id, "/history") + (here ? `?${here}` : ""));
        try {
          const res = await ask(`/api/history?${new URLSearchParams({ kind: tab, search, page: String(page) })}`, { cache: "no-store" });
          const data = (await res.json()) as HistoryListResponse;
          if (stale) return;
          if (!res.ok || !data.success) throw new Error(data.error ?? "Your saved answers could not be listed. Please try again.");
          setShown({ tab, search, data });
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
  }, [tab, typed, page, round, workspace.id]);

  const items = shown?.data.items ?? [];
  const pages = shown?.data.pages ?? 1;
  const step = "px-3 py-1.5 rounded-md border border-border text-accent font-mono text-sm disabled:opacity-40";
  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap gap-x-5 gap-y-1 border-b border-border">
        {HISTORY_TABS.map((t) => (
          <button
            key={t.kind}
            type="button"
            aria-pressed={tab === t.kind}
            onClick={() => {
              setTab(t.kind);
              setPage(1);
            }}
            className={`pb-2 px-1 font-mono text-sm border-b-2 transition-colors ${
              tab === t.kind ? "border-accent text-accent" : "border-transparent text-muted hover:text-text"
            }`}
          >
            {t.label}
          </button>
        ))}
      </div>
      <label className="flex flex-col gap-2">
        <span className="font-mono text-[13px] text-muted tracking-widest">SEARCH QUESTIONS AND DATASETS</span>
        <input
          type="search"
          value={typed}
          onChange={(e) => {
            setTyped(e.target.value);
            setPage(1);
          }}
          maxLength={200}
          placeholder="revenue"
          className="w-full max-w-md rounded-md border border-border bg-panel px-3 py-2 font-mono text-base text-text
                     placeholder:text-muted/60 focus:outline-none focus:border-accent"
        />
      </label>
      {problem && (
        <p role="alert" className="border border-danger-border bg-danger-bg/30 rounded-lg p-4 text-danger-soft text-base">
          {problem}
        </p>
      )}
      {!shown && !problem && <p className="font-mono text-base text-accent animate-pulse">▸ Loading your history...</p>}
      {shown && (items.length > 0 ? <HistoryRows items={items} onDelete={workspace.mayChange ? setDeleting : undefined} /> : <NothingSaved tab={shown.tab} search={shown.search} />)}
      {pages > 1 && (
        <div className="flex items-center gap-4">
          <button type="button" className={step} disabled={page <= 1} onClick={() => setPage(page - 1)}>
            Newer
          </button>
          <p className="font-mono text-sm text-muted">
            Page {page} of {pages}
          </p>
          <button type="button" className={step} disabled={page >= pages} onClick={() => setPage(page + 1)}>
            Older
          </button>
        </div>
      )}
      {deleting && (
        <DeleteDialog
          item={{ kind: deleting.type === "answer" ? "history" : "results", id: deleting.id, name: deleting.title }}
          onClose={() => setDeleting(null)}
          onDeleted={() => {
            setDeleting(null);
            if (items.length === 1 && page > 1) setPage(page - 1); // it was the last one on this page
            setRound((n) => n + 1);
          }}
        />
      )}
    </div>
  );
}
