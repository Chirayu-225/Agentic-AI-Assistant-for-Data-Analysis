"use client";

import { useState } from "react";
import { Button, FIELD, Labelled, Problem } from "@/components/BiParts";
import { useWorkspace, WorkspaceLink } from "@/components/OpenWorkspace";
import { askBi } from "@/lib/askBi";
import type { Dashboard, Period, Tile } from "@/lib/bi";
import { plainError } from "@/lib/plainError";

const NEW = "new";

/** "Pin to a dashboard" for a figure or a saved answer. */
export default function PinTo({ what, id, period, forecast }: { what: Tile["what"]; id: string; period?: Period; forecast?: boolean }) {
  const { mayChange } = useWorkspace();
  const [pages, setPages] = useState<{ id: string; name: string }[] | null>(null);
  const [page, setPage] = useState(NEW);
  const [name, setName] = useState("");
  const [state, setState] = useState<"busy" | "done" | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  if (!mayChange) return null;

  async function open() {
    setProblem(null);
    setState(null);
    try {
      const found = (await askBi<{ dashboards: { id: string; name: string }[] }>("dashboards")).dashboards;
      setPages(found);
      setPage(found[0]?.id ?? NEW);
    } catch (err) {
      setProblem(plainError(err));
    }
  }
  async function pin() {
    setState("busy");
    setProblem(null);
    try {
      let at = page;
      if (at === NEW) {
        const made = (await askBi<{ dashboard: Dashboard }>("dashboards", "POST", { name })).dashboard;
        at = made.id;
        setPages((now) => [...(now ?? []), { id: made.id, name: made.name }]); // when pinning fails, trying again does not make another one
        setPage(at);
      }
      await askBi(`dashboards/${at}/pin`, "POST", { what, id, ...(period ? { period } : {}), forecast: !!forecast });
      setState("done");
      setPages(null);
    } catch (err) {
      setState(null);
      setProblem(plainError(err));
    }
  }

  return (
    <div className="flex flex-col gap-3 items-start">
      {!pages && <Button onClick={() => void open()}>Pin to a dashboard</Button>}
      {state === "done" && (
        <p role="status" className="text-base text-text">
          ✓ Pinned.{" "}
          <WorkspaceLink href="/dashboards" className="text-accent hover:underline">
            Open the dashboards
          </WorkspaceLink>
        </p>
      )}
      {pages && (
        <form
          className="flex flex-wrap items-end gap-3"
          onSubmit={(e) => {
            e.preventDefault();
            void pin();
          }}
        >
          <Labelled label="DASHBOARD">
            <select value={page} onChange={(e) => setPage(e.target.value)} className={FIELD}>
              {pages.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
              <option value={NEW}>A new one</option>
            </select>
          </Labelled>
          {page === NEW && (
            <Labelled label="ITS NAME">
              <input value={name} onChange={(e) => setName(e.target.value)} required maxLength={80} className={FIELD} />
            </Labelled>
          )}
          <Button type="submit" disabled={state === "busy"}>Pin</Button>
          <Button onClick={() => setPages(null)}>Cancel</Button>
        </form>
      )}
      <Problem>{problem}</Problem>
    </div>
  );
}
