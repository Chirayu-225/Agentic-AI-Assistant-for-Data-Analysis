"use client";

import { useState } from "react";
import { figure, tick, ticks } from "@/lib/figures";

export interface Point {
  name: string; // of the period
  value: number | null;
  expected?: boolean; // a forecast, drawn dashed
  low?: number;
  high?: number;
}

const LEFT = 64;
const RIGHT = 16;
const TOP = 16;
const BOTTOM = 28;

/** One figure over time as a line, with a table of the same numbers. A period without a value is a gap, never 0. `narrow` is for a
 * place of half the width: the drawing is scaled to its place, and its text would become too small to read. */
export default function SeriesChart({ points, unit, title, narrow = false }: { points: Point[]; unit: string; title: string; narrow?: boolean }) {
  const [W, H] = narrow ? [400, 200] : [760, 240];
  const [at, setAt] = useState<number | null>(null);
  const [table, setTable] = useState(false);
  const all = points.flatMap((p) => [p.value, p.low, p.high]).filter((v): v is number => typeof v === "number");
  if (all.length === 0) return <p className="text-base text-muted">There is no value to draw yet.</p>;
  const steps = ticks(Math.min(0, ...all), Math.max(0, ...all));
  const [bottom, top] = [steps[0], steps[steps.length - 1]];
  const x = (i: number) => LEFT + (points.length === 1 ? 0.5 : i / (points.length - 1)) * (W - LEFT - RIGHT);
  const y = (v: number) => TOP + (1 - (v - bottom) / (top - bottom)) * (H - TOP - BOTTOM);
  const line = (wanted: (p: Point, i: number) => boolean) => {
    let down = false;
    return points
      .map((p, i) => {
        if (p.value === null || !wanted(p, i)) {
          down = false;
          return "";
        }
        const part = `${down ? "L" : "M"}${x(i).toFixed(1)} ${y(p.value).toFixed(1)}`;
        down = true;
        return part;
      })
      .join("");
  };
  const firstExpected = points.findIndex((p) => p.expected);
  const ranged = points.map((p, i) => ({ ...p, i })).filter((p) => p.low !== undefined && p.high !== undefined);
  const band = ranged.length > 0 ? `M${ranged.map((p) => `${x(p.i).toFixed(1)} ${y(p.high!).toFixed(1)}`).join("L")}L${[...ranged].reverse().map((p) => `${x(p.i).toFixed(1)} ${y(p.low!).toFixed(1)}`).join("L")}Z` : "";
  const last = points.reduce((found, p, i) => (p.value !== null && !p.expected ? i : found), -1);
  const shown = at === null ? null : points[at];
  const labels = [...new Set(narrow ? [0, points.length - 1] : [0, Math.floor((points.length - 1) / 2), points.length - 1])];
  const move = (clientX: number, box: DOMRect) => {
    const part = ((clientX - box.left) / box.width) * W;
    setAt(Math.max(0, Math.min(points.length - 1, Math.round(((part - LEFT) / (W - LEFT - RIGHT)) * (points.length - 1)))));
  };
  return (
    <figure className="flex flex-col gap-2">
      <div className="relative">
        <svg
          viewBox={`0 0 ${W} ${H}`}
          role="img"
          aria-label={`${title}, ${points.length} periods. The same numbers are in the table below.`}
          tabIndex={0}
          className="w-full h-auto text-accent focus:outline-none focus-visible:outline focus-visible:outline-1 focus-visible:outline-accent"
          onPointerMove={(e) => move(e.clientX, e.currentTarget.getBoundingClientRect())}
          onPointerLeave={() => setAt(null)}
          onFocus={() => setAt(points.length - 1)}
          onBlur={() => setAt(null)}
          onKeyDown={(e) => {
            const by = e.key === "ArrowLeft" ? -1 : e.key === "ArrowRight" ? 1 : 0;
            if (by) setAt((now) => Math.max(0, Math.min(points.length - 1, (now ?? points.length - 1) + by)));
          }}
        >
          {steps.map((s) => (
            <g key={s}>
              <line x1={LEFT} x2={W - RIGHT} y1={y(s)} y2={y(s)} className="stroke-border" strokeWidth={1} />
              <text x={LEFT - 8} y={y(s) + 4} textAnchor="end" className="fill-muted font-mono text-[11px]">
                {tick(s)}
              </text>
            </g>
          ))}
          {labels.map((i) => (
            <text key={i} x={x(i)} y={H - 8} textAnchor={points.length === 1 ? "middle" : i === 0 ? "start" : i === points.length - 1 ? "end" : "middle"} className="fill-muted font-mono text-[11px]">
              {points[i].name}
            </text>
          ))}
          {band && <path d={band} fill="currentColor" opacity={0.12} />}
          {at !== null && <line x1={x(at)} x2={x(at)} y1={TOP} y2={H - BOTTOM} className="stroke-muted" strokeWidth={1} />}
          <path d={line((p) => !p.expected)} fill="none" stroke="currentColor" strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
          {firstExpected >= 0 && <path d={line((p, i) => !!p.expected || i === firstExpected - 1)} fill="none" stroke="currentColor" strokeWidth={2} strokeDasharray="6 4" strokeLinejoin="round" />}
          {last >= 0 && <circle cx={x(last)} cy={y(points[last].value!)} r={4} fill="currentColor" className="stroke-panel" strokeWidth={2} />}
          {at !== null && points[at].value !== null && <circle cx={x(at)} cy={y(points[at].value!)} r={5} fill="currentColor" className="stroke-panel" strokeWidth={2} />}
        </svg>
        {shown && (
          <div
            role="status"
            className="pointer-events-none absolute top-0 border border-border rounded-md bg-panel-2 px-3 py-2 text-sm"
            style={x(at!) > W / 2 ? { right: `${100 - (x(at!) / W) * 100 + 1.5}%` } : { left: `${(x(at!) / W) * 100 + 1.5}%` }}
          >
            <p className="font-mono text-text font-bold">
              {figure(shown.value, unit)}
              {shown.expected && " expected"}
            </p>
            {shown.low !== undefined && shown.high !== undefined && (
              <p className="font-mono text-muted">
                {figure(shown.low, unit)} to {figure(shown.high, unit)}
              </p>
            )}
            <p className="text-muted">{shown.name}</p>
          </div>
        )}
      </div>
      <button type="button" onClick={() => setTable((t) => !t)} aria-expanded={table} className="self-start font-mono text-sm text-accent hover:underline">
        {table ? "Hide the table" : "Show as a table"}
      </button>
      {table && (
        <div className="max-h-80 overflow-y-auto border border-border rounded-md">
          <table className="w-full text-sm font-mono">
            <thead className="text-muted text-left">
              <tr>
                <th className="px-3 py-2 font-normal">Period</th>
                <th className="px-3 py-2 font-normal text-right">{title}</th>
              </tr>
            </thead>
            <tbody>
              {[...points].reverse().map((p) => (
                <tr key={p.name} className="border-t border-border">
                  <td className="px-3 py-1.5 text-text">{p.name}</td>
                  <td className="px-3 py-1.5 text-right text-text tabular-nums">
                    {figure(p.value, unit)}
                    {p.low !== undefined && p.high !== undefined && ` (${figure(p.low, unit)} to ${figure(p.high, unit)})`}
                    {p.expected && " expected"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </figure>
  );
}
