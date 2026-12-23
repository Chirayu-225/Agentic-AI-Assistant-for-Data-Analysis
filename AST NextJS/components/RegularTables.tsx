"use client";

import { useCallback, useEffect, useState, type ReactNode } from "react";
import { Button, FIELD, Labelled, Note, Problem, Section, Waiting } from "@/components/BiParts";
import DailySheet from "@/components/DailySheet";
import DeleteDialog, { DeleteButton } from "@/components/DeleteDialog";
import { useWorkspace } from "@/components/OpenWorkspace";
import { askBi } from "@/lib/askBi";
import { dayWords, type Feed, type FeedFile, type Schedule } from "@/lib/bi";
import { plainError } from "@/lib/plainError";

export function FeedRow({
  feed,
  mayChange,
  busy,
  onUse,
  onLeaveOut,
  onChange,
  onDelete,
  daily,
}: {
  feed: Feed;
  mayChange: boolean;
  busy: boolean;
  onUse: (file: FeedFile) => void;
  onLeaveOut: (file: FeedFile) => void;
  onChange: (change: { name?: string; expectedEvery?: number }) => void;
  onDelete: () => void;
  daily?: ReactNode;
}) {
  const [editing, setEditing] = useState(false);
  const [name, setName] = useState(feed.name);
  const [every, setEvery] = useState(String(feed.expectedEvery ?? ""));
  return (
    <li className="px-5 py-4 flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-x-6 gap-y-2">
        <div className="min-w-0 flex-1 basis-64">
          <p className="font-mono text-base text-text break-words">{feed.name}</p>
          <p className="font-mono text-[13px] text-muted mt-1 break-words">
            {feed.current ? `${feed.current.name} · complete up to ${dayWords(feed.current.completeTo)}` : "Waiting for a file: open one on the analysis page and choose this regular table."}
          </p>
          <p className="font-mono text-[13px] text-muted mt-1 break-words">
            Date column: {feed.dateColumn}
            {feed.expectedEvery ? ` · newer data expected every ${feed.expectedEvery === 1 ? "day" : `${feed.expectedEvery} days`}` : ""}
            {feed.earlier > 0 && ` · ${feed.earlier} earlier ${feed.earlier === 1 ? "file" : "files"}`}
          </p>
        </div>
        {mayChange && <Button onClick={() => setEditing((e) => !e)} aria-label={`Change ${feed.name}`} aria-expanded={editing}>Change</Button>}
        {mayChange && <DeleteButton name={feed.name} disabled={busy} onClick={onDelete} />}
      </div>
      {editing && (
        <form
          className="flex flex-wrap items-end gap-4"
          onSubmit={(e) => {
            e.preventDefault();
            onChange({ name, expectedEvery: Number(every) || 0 });
            setEditing(false);
          }}
        >
          <Labelled label="NAME">
            <input value={name} onChange={(e) => setName(e.target.value)} maxLength={80} required className={FIELD} />
          </Labelled>
          <Labelled label="NEWER DATA EVERY ... DAYS (EMPTY: NO WARNING)">
            <input type="number" min={0} max={400} value={every} onChange={(e) => setEvery(e.target.value)} className={FIELD} />
          </Labelled>
          <Button type="submit" disabled={busy}>Save</Button>
        </form>
      )}
      {daily}
      {feed.held.map((file) => (
        <div key={file.datasetId} role="status" className="border border-accent/40 rounded-lg p-4 flex flex-col gap-3">
          <p className="text-base text-text break-words">
            {file.name} is held. {feed.current ? `${feed.current.name} is still used.` : ""}
          </p>
          <ul className="list-disc pl-5 text-base text-muted">
            {(file.reasons ?? []).map((r) => (
              <li key={r.code + r.text} className="break-words">{r.text}</li>
            ))}
          </ul>
          {mayChange && (
            <div className="flex flex-wrap gap-3">
              {(file.reasons ?? []).every((r) => r.mayAccept) && <Button disabled={busy} onClick={() => onUse(file)}>Use it as it is</Button>}
              <Button disabled={busy} onClick={() => onLeaveOut(file)}>Do not use it</Button>
            </div>
          )}
        </div>
      ))}
    </li>
  );
}

export default function RegularTables({ onChanged }: { onChanged?: () => void }) {
  const { mayChange } = useWorkspace();
  const [feeds, setFeeds] = useState<Feed[] | null>(null);
  const [daily, setDaily] = useState<{ mayChange: boolean; schedules: Schedule[] }>({ mayChange: false, schedules: [] });
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [deleting, setDeleting] = useState<Feed | null>(null);

  const read = useCallback(async () => {
    try {
      const [found, plans] = await Promise.all([askBi<{ feeds: Feed[] }>("feeds"), askBi<{ mayChange: boolean; schedules: Schedule[] }>("schedules")]);
      setFeeds(found.feeds);
      setDaily(plans);
      setProblem(null);
    } catch (err) {
      setProblem(plainError(err));
    }
  }, []);
  useEffect(() => void read(), [read]);

  async function change(work: () => Promise<unknown>) {
    setBusy(true);
    try {
      await work();
      await read();
      onChanged?.();
    } catch (err) {
      setProblem(plainError(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Section title="REGULAR TABLES">
      <Problem>{problem}</Problem>
      {!feeds && !problem && <Waiting>Loading your regular tables...</Waiting>}
      {feeds?.length === 0 && (
        <Note>
          A regular table is a name for data that comes again, such as Sales. Open a file on the analysis page and choose “Use for a regular table”. When the next file comes, you
          say that it is newer data for the same table.
        </Note>
      )}
      {feeds && feeds.length > 0 && (
        <ul className="border border-border rounded-lg bg-panel divide-y divide-border">
          {feeds.map((f) => (
            <FeedRow
              key={f.id}
              feed={f}
              mayChange={mayChange}
              busy={busy}
              onUse={(file) => change(() => askBi(`feeds/${f.id}/files`, "POST", { datasetId: file.datasetId, completeTo: file.completeTo, accept: (file.reasons ?? []).map((r) => r.code) }))}
              onLeaveOut={(file) => change(() => askBi(`feeds/${f.id}/leave-out`, "POST", { datasetId: file.datasetId }))}
              onChange={(c) => change(() => askBi(`feeds/${f.id}`, "PATCH", c))}
              onDelete={() => setDeleting(f)}
              daily={<DailySheet feedId={f.id} schedule={daily.schedules.find((s) => s.feedId === f.id) ?? null} mayChange={daily.mayChange} onChanged={() => void change(async () => undefined)} />}
            />
          ))}
        </ul>
      )}
      {deleting && (
        <DeleteDialog
          item={{ kind: "feeds", id: deleting.id, name: deleting.name }}
          onClose={() => setDeleting(null)}
          onDeleted={() => {
            setDeleting(null);
            void change(async () => undefined);
          }}
        />
      )}
    </Section>
  );
}
