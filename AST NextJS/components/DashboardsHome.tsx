"use client";

import { useCallback, useEffect, useState } from "react";
import { Button, FIELD, Labelled, Note, Problem, Waiting } from "@/components/BiParts";
import DashboardTile from "@/components/DashboardTile";
import DeleteDialog, { DeleteButton } from "@/components/DeleteDialog";
import { useWorkspace } from "@/components/OpenWorkspace";
import { askBi } from "@/lib/askBi";
import type { Dashboard } from "@/lib/bi";
import { plainError } from "@/lib/plainError";

type Listed = { id: string; name: string; tiles: number };

export default function DashboardsHome() {
  const { mayChange } = useWorkspace();
  const [pages, setPages] = useState<Listed[] | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [shown, setShown] = useState<Dashboard | null>(null);
  const [naming, setNaming] = useState<"new" | "rename" | null>(null);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  const list = useCallback(async (wanted?: string) => {
    try {
      const found = (await askBi<{ dashboards: Listed[] }>("dashboards")).dashboards;
      setPages(found);
      setOpen((now) => found.find((p) => p.id === (wanted ?? now))?.id ?? found[0]?.id ?? null);
    } catch (err) {
      setProblem(plainError(err));
    }
  }, []);
  useEffect(() => void list(), [list]);

  const read = useCallback(async () => {
    if (!open) return setShown(null);
    try {
      setShown((await askBi<{ dashboard: Dashboard }>(`dashboards/${open}`)).dashboard);
      setProblem(null);
    } catch (err) {
      setProblem(plainError(err));
    }
  }, [open]);
  useEffect(() => void read(), [read]);
  const checking = shown?.checking;
  useEffect(() => {
    if (!checking) return;
    const timer = setInterval(() => void read(), 3000);
    return () => clearInterval(timer);
  }, [checking, read]);

  async function change(path: string, method: "POST" | "PATCH", body: object) {
    setBusy(true);
    setProblem(null);
    try {
      const now = (await askBi<{ dashboard: Dashboard }>(path, method, body)).dashboard;
      setShown(now);
      setNaming(null);
      if (path === "dashboards" || "name" in body) await list(now.id);
    } catch (err) {
      setProblem(plainError(err));
    } finally {
      setBusy(false);
    }
  }
  const move = (at: number, by: number) => {
    const order = shown!.tiles.map((t) => t.id);
    [order[at], order[at + by]] = [order[at + by], order[at]];
    void change(`dashboards/${shown!.id}`, "PATCH", { order });
  };

  return (
    <div className="flex flex-col gap-6">
      <Problem>{problem}</Problem>
      {!pages && !problem && <Waiting>Loading your dashboards...</Waiting>}
      {pages && (
        <div className="flex flex-wrap items-center gap-3">
          {pages.map((p) => (
            <Button key={p.id} aria-pressed={open === p.id} onClick={() => setOpen(p.id)} className={open === p.id ? "!border-accent" : ""}>
              {p.name}
            </Button>
          ))}
          {mayChange && <Button onClick={() => (setNaming("new"), setName(""))}>+ New dashboard</Button>}
        </div>
      )}
      {naming && (
        <form
          className="flex flex-wrap items-end gap-3"
          onSubmit={(e) => {
            e.preventDefault();
            void (naming === "new" ? change("dashboards", "POST", { name }) : change(`dashboards/${open}`, "PATCH", { name }));
          }}
        >
          <Labelled label="NAME">
            <input value={name} onChange={(e) => setName(e.target.value)} maxLength={80} required className={FIELD} />
          </Labelled>
          <Button type="submit" disabled={busy}>Save</Button>
          <Button disabled={busy} onClick={() => setNaming(null)}>Cancel</Button>
        </form>
      )}
      {pages?.length === 0 && !naming && <Note>There is no dashboard yet. {mayChange ? "Make one, then open a metric or a saved answer and choose “Pin to a dashboard”." : "An owner or editor can make one."}</Note>}
      {shown && pages && pages.length > 0 && (
        <>
          {mayChange && (
            <div className="flex gap-3">
              <Button onClick={() => (setNaming("rename"), setName(shown.name))}>Rename</Button>
              <DeleteButton name={shown.name} onClick={() => setDeleting(true)} />
            </div>
          )}
          {shown.checking && <Waiting>New values are being computed...</Waiting>}
          {shown.tiles.length === 0 && <Note>Nothing is on this dashboard yet. {mayChange && "Open a metric or a saved answer and choose “Pin to a dashboard”."}</Note>}
          <ul className="grid gap-4 lg:grid-cols-2">
            {shown.tiles.map((t, i) => (
              <DashboardTile
                key={t.id}
                tile={t}
                first={i === 0}
                last={i === shown.tiles.length - 1}
                busy={busy}
                onMove={(by) => move(i, by)}
                onRemove={() => void change(`dashboards/${shown.id}/unpin`, "POST", { tileId: t.id })}
              />
            ))}
          </ul>
        </>
      )}
      {deleting && shown && <DeleteDialog item={{ kind: "dashboards", id: shown.id, name: shown.name }} onClose={() => setDeleting(false)} onDeleted={() => (setDeleting(false), setShown(null), void list())} />}
    </div>
  );
}
