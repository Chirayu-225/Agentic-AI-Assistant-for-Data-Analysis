"use client";

import { useEffect, useState } from "react";
import { Button, Problem, Waiting } from "@/components/BiParts";
import CleaningNotice from "@/components/CleaningNotice";
import { useWorkspace, WorkspaceLink } from "@/components/OpenWorkspace";
import { SavedAnswer, savedLabel } from "@/components/SavedItem";
import SeriesChart from "@/components/SeriesChart";
import { ask } from "@/lib/ask";
import type { Tile } from "@/lib/bi";
import { dayWords } from "@/lib/bi";
import { change, figure } from "@/lib/figures";
import { plainError } from "@/lib/plainError";
import type { SavedItemResponse } from "@/lib/pythonClient";

/** A figure of the current data. When it cannot be shown, the reason stands there and no older figure. */
export function MetricTile({ tile }: { tile: Tile }) {
  const { metric, series, forecast } = tile;
  const values = series?.values ?? [];
  const now = values[values.length - 1];
  const before = values[values.length - 2];
  const unit = metric?.unit ?? "";
  return (
    <>
      {tile.why && <p className="text-base text-text">{tile.why}</p>}
      {tile.why && <CleaningNotice found={tile.cleaning} />}
      {now && series && (
        <>
          <p className="font-mono text-3xl text-text">{figure(now.value, unit)}</p>
          <p className="text-sm text-muted">
            {now.name}
            {before && change(before.value, now.value, unit) && `, ${change(before.value, now.value, unit)} against ${before.name}`}. Complete up to {dayWords(series.completeTo)}.
          </p>
          <CleaningNotice found={tile.cleaning} />
          <SeriesChart narrow points={[...values, ...(forecast?.steps ?? []).map((s) => ({ ...s, expected: true }))]} unit={unit} title={tile.title} />
          {forecast?.why && <p className="text-sm text-muted">No forecast. {forecast.why}</p>}
          {forecast?.steps && <p className="text-sm text-muted">Dashed: a forecast, with a range that holds about 8 of 10 values. {forecast.assumes}</p>}
        </>
      )}
    </>
  );
}

/** A picture of the day it was asked. It is read as it was saved, and says so. */
export function PictureNote({ data }: { data: SavedItemResponse }) {
  const changed = (data.sources ?? []).filter((s) => s.changed);
  return (
    <p className="text-sm text-muted break-words">
      {data.item && savedLabel(data.item, data.sources ?? [], data.document)}. This is a picture of that day and does not change with newer data.
      {changed.map((s) => ` ${s.name} is on version ${s.currentVersionNo} now.`)}
    </p>
  );
}

function PictureTile({ tile }: { tile: Tile }) {
  const [data, setData] = useState<SavedItemResponse | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  useEffect(() => {
    let stale = false;
    (async () => {
      try {
        const res = await ask(`/api/${tile.what === "answer" ? "history" : "results"}/${tile.itemId}`, { cache: "no-store" });
        const body = (await res.json()) as SavedItemResponse;
        if (stale) return;
        if (!res.ok || !body.success || !body.item) throw new Error(body.error ?? "This saved answer could not be opened. Please try again.");
        setData(body);
      } catch (err) {
        if (!stale) setProblem(plainError(err));
      }
    })();
    return () => {
      stale = true;
    };
  }, [tile.what, tile.itemId]);
  return (
    <>
      <Problem>{problem}</Problem>
      {!data && !problem && <Waiting>Opening...</Waiting>}
      {data && <PictureNote data={data} />}
      {data && <SavedAnswer data={data} onAnalyze={() => undefined} onAddToJoin={() => undefined} />}
    </>
  );
}

export default function DashboardTile({ tile, first, last, busy, onMove, onRemove }: { tile: Tile; first: boolean; last: boolean; busy: boolean; onMove: (by: number) => void; onRemove: () => void }) {
  const { mayChange } = useWorkspace();
  const href = tile.what === "metric" ? `/metrics/${tile.itemId}` : `/history/${tile.what}/${tile.itemId}`;
  return (
    <li className="border border-border rounded-lg bg-panel p-5 flex flex-col gap-3 min-w-0">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <WorkspaceLink href={href} className="font-mono text-base text-accent hover:underline break-words min-w-0 flex-1 basis-40">
          {tile.title || "Not available"}
        </WorkspaceLink>
        {mayChange && (
          <div className="flex gap-2">
            <Button disabled={busy || first} onClick={() => onMove(-1)} aria-label={`Move ${tile.title} forward`}>←</Button>
            <Button disabled={busy || last} onClick={() => onMove(1)} aria-label={`Move ${tile.title} back`}>→</Button>
            <Button disabled={busy} onClick={onRemove} aria-label={`Take ${tile.title} off this dashboard`}>Take off</Button>
          </div>
        )}
      </div>
      {tile.what === "metric" ? <MetricTile tile={tile} /> : <PictureTile tile={tile} />}
    </li>
  );
}
