"use client";

import { useEffect, useState } from "react";
import { plainError } from "@/lib/plainError";
import type { ActivityItem, ActivityResponse } from "@/lib/pythonClient";
import { ask } from "@/lib/ask";

const when = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });

export function ActivityRows({ items }: { items: ActivityItem[] }) {
  return (
    <ul className="border border-border rounded-lg bg-panel divide-y divide-border">
      {items.map((a, i) => (
        <li key={`${a.at}-${i}`} className="flex flex-wrap items-baseline gap-x-6 gap-y-1 px-5 py-3">
          <p className="font-mono text-sm text-muted w-44">
            <time dateTime={a.at}>{when.format(new Date(a.at))}</time>
          </p>
          <div className="min-w-0 flex-1 basis-64">
            <p className="text-base text-text">{a.text}</p>
            {a.file && (
              <p className="font-mono text-[13px] text-muted mt-0.5 truncate" title={a.file}>
                {a.file}
              </p>
            )}
            {a.erased && <p className="font-mono text-[13px] text-muted mt-0.5">The details of this entry were deleted.</p>}
          </div>
        </li>
      ))}
    </ul>
  );
}

export function NoActivity({ search }: { search: string }) {
  return (
    <section className="border border-border rounded-lg bg-panel p-6">
      <p className="text-text text-base">
        {search ? `Nothing in your activity mentions “${search}”.` : "Nothing is recorded yet. What you do from now on will be listed here."}
      </p>
    </section>
  );
}

export default function ActivityList() {
  const [typed, setTyped] = useState("");
  const [page, setPage] = useState(1);
  const [shown, setShown] = useState<{ search: string; data: ActivityResponse } | null>(null);
  const [problem, setProblem] = useState<string | null>(null);

  useEffect(() => {
    let stale = false;
    const search = typed.trim();
    const timer = setTimeout(
      async () => {
        try {
          const res = await ask(`/api/my-activity?${new URLSearchParams({ search, page: String(page) })}`, { cache: "no-store" });
          const data = (await res.json()) as ActivityResponse;
          if (stale) return;
          if (!res.ok || !data.success) throw new Error(data.error ?? "Your activity could not be listed. Please try again.");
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
  }, [typed, page]);

  const items = shown?.data.items ?? [];
  const pages = shown?.data.pages ?? 1;
  const step = "px-3 py-1.5 rounded-md border border-border text-accent font-mono text-sm disabled:opacity-40";
  return (
    <div className="flex flex-col gap-4">
      <label className="flex flex-col gap-2">
        <span className="font-mono text-[13px] text-muted tracking-widest">SEARCH YOUR ACTIVITY</span>
        <input
          type="search"
          value={typed}
          onChange={(e) => {
            setTyped(e.target.value);
            setPage(1);
          }}
          maxLength={200}
          placeholder="signed in"
          className="w-full max-w-md rounded-md border border-border bg-panel px-3 py-2 font-mono text-base text-text
                     placeholder:text-muted/60 focus:outline-none focus:border-accent"
        />
      </label>
      {problem && (
        <p role="alert" className="border border-danger-border bg-danger-bg/30 rounded-lg p-4 text-danger-soft text-base">
          {problem}
        </p>
      )}
      {!shown && !problem && <p className="font-mono text-base text-accent animate-pulse">▸ Loading your activity...</p>}
      {shown && (items.length > 0 ? <ActivityRows items={items} /> : <NoActivity search={shown.search} />)}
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
    </div>
  );
}
