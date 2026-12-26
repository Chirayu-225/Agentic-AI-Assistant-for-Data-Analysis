"use client";

import dynamic from "next/dynamic";
import type { AnalyzeResponse } from "@/lib/pythonClient";
import CleaningNotice from "@/components/CleaningNotice";
import Remembered from "@/components/Remembered";
import ShowWork from "@/components/ShowWork";
import { basisTooltip } from "@/lib/checkTooltips";
import FallbackNotice from "@/components/FallbackNotice";
import type { FormatNote } from "@/lib/formatNotes";
import { useChartTheme, type ChartTheme } from "@/lib/theme";

// Plotly touches `window` at import time, so it can only load client-side —
// dynamic() with ssr:false is required here, not just a style preference.
// Exported so other chart-rendering components (e.g. AutoAnalyzeReport)
// reuse this same client-only load instead of re-declaring it.
export const Plot = dynamic(() => import("react-plotly.js"), { ssr: false });

// Brand palette, teal-first to match the accent color used everywhere else.
// Dark-mode values; the active theme's palette comes from useChartTheme().
export const CHART_COLORS = ["#2DD4BF", "#818CF8", "#F472B6", "#FBBF24", "#34D399", "#60A5FA"];

/** Plotly layout colors for the active theme, merged over the figure's own layout. */
export function themedLayout(layout: any, t: ChartTheme, extra: object = {}) {
  return {
    ...layout,
    paper_bgcolor: t.paper,
    plot_bgcolor: t.plot,
    font: { color: t.font, size: 13 },
    colorway: t.colors,
    ...extra,
    xaxis: { ...layout?.xaxis, gridcolor: t.grid, linecolor: t.grid, zerolinecolor: t.grid, tickfont: { size: 13, color: t.font }, title: layout?.xaxis?.title && { ...(typeof layout.xaxis.title === 'string' ? { text: layout.xaxis.title } : layout.xaxis.title), font: { size: 14, color: t.font } } },
    yaxis: { ...layout?.yaxis, gridcolor: t.grid, linecolor: t.grid, zerolinecolor: t.grid, tickfont: { size: 13, color: t.font }, title: layout?.yaxis?.title && { ...(typeof layout.yaxis.title === 'string' ? { text: layout.yaxis.title } : layout.yaxis.title), font: { size: 14, color: t.font } } },
    legend: { ...layout?.legend, font: { color: t.font, size: 13 } },
  };
}

// The Python side sends raw fig.to_json() output through untouched — a
// trace with no explicit marker/line color renders solid black in
// plotly.js when only `data` + a partial `layout` are supplied without a
// `layout.template` (this is what caused the black bars). Fixing it at
// render time here, rather than on the Python side, keeps the chart data
// itself provider-agnostic and puts all frontend theming in one place.
export function themeTraces(traces: any[], palette: readonly string[] = CHART_COLORS): any[] {
  return traces.map((trace, i) => {
    const color = palette[i % palette.length];
    const themed = { ...trace };

    if (themed.type === "bar" || themed.type === "histogram") {
      themed.marker = { ...themed.marker, color: themed.marker?.color ?? color };
    } else if (themed.type === "scatter" || themed.type === "scatterpolar") {
      themed.marker = { ...themed.marker, color: themed.marker?.color ?? color };
      themed.line = { ...themed.line, color: themed.line?.color ?? color };
    } else if (themed.type === "pie") {
      // Pie charts want one color per slice, not per trace.
      const n = (themed.labels?.length as number) ?? palette.length;
      themed.marker = {
        ...themed.marker,
        colors: themed.marker?.colors ?? Array.from({ length: n }, (_, j) => palette[j % palette.length]),
      };
    } else {
      themed.marker = { ...themed.marker, color: themed.marker?.color ?? color };
    }

    return themed;
  });
}

export default function ResultDisplay({ result, notes, onWithoutRules }: { result: AnalyzeResponse; notes?: FormatNote[]; onWithoutRules?: () => void }) {
  const chartTheme = useChartTheme(); // before the early return: hooks must run every render
  if (result.unmappable) {
    return (
      <div className="border border-border rounded-lg p-6 bg-panel">
        <FallbackNotice used={result.llmFallbackUsed} />
        <p className="font-mono text-base text-muted mb-2">// NOT ANSWERED</p>
        <p className="text-text text-base">{result.error}</p>
        <Remembered found={result.remembered} onWithoutRules={onWithoutRules} />
      </div>
    );
  }

  if (!result.success || result.resultType === "error") {
    return (
      <div className="border border-danger-border bg-danger-bg/30 rounded-lg p-4">
        <p className="font-mono text-sm text-danger mb-1">// ERROR</p>
        <p className="text-danger-soft text-base">{result.error ?? "Unknown error"}</p>
        <ShowWork code={result.code} method={result.method} errorDetail={result.errorDetail} label="Code that failed" />
        <Remembered found={result.remembered} onWithoutRules={onWithoutRules} />
      </div>
    );
  }

  return (
    <div className="border border-border rounded-lg p-6 bg-panel">
      <FallbackNotice used={result.llmFallbackUsed} />
      <div className="flex items-center justify-between mb-4">
        <p className="font-mono text-base text-muted">
          {result.method === "profile" ? "// DATASET PROFILE" : "// RESULT"}
        </p>
        {result.basis && (
          <span className="font-mono text-[13px] text-muted text-right cursor-help" title={basisTooltip(result.basis)}>
            {result.basis}
            {typeof result.rowsAnalyzed === "number" && ` · the table has ${result.rowsAnalyzed.toLocaleString()} rows`}
          </span>
        )}
      </div>

      {result.description && <p className="text-text text-base mb-4">{result.description}</p>}

      {result.resultType === "scalar" && (
        <p className="text-2xl font-mono text-text">{shown(result.resultData)}</p>
      )}

      {result.resultType === "table" && <TableResult data={result.resultData} />}

      {result.remarks && result.remarks.length > 0 && (
        <div className="mt-3 space-y-1">
          {result.remarks.map((remark) => (
            <p key={remark} className="text-base text-text break-words">{remark}</p>
          ))}
        </div>
      )}

      {result.resultType === "chart" && (
        <Plot
          data={themeTraces((result.resultData as { data: any[] }).data, chartTheme.colors)}
          layout={themedLayout((result.resultData as any).layout, chartTheme)}
          style={{ width: "100%" }}
          config={{ displayModeBar: false }}
        />
      )}

      {notes && notes.length > 0 && (
        <div className="mt-3 space-y-1">
          {notes.map((note, i) => (
            <div key={i}>
              <p className="text-sm text-muted">{note.text}</p>
              {note.formats.length > 0 && (
                <details className="text-sm text-muted">
                  <summary className="cursor-pointer">Show formats</summary>
                  <ul className="mt-1 space-y-0.5">
                    {note.formats.map((f) => (
                      <li key={f.signature} className="font-mono whitespace-pre-wrap">
                        {f.signature}  {f.count.toLocaleString()} rows  e.g. {f.example}
                      </li>
                    ))}
                    {note.moreFormats > 0 && (
                      <li>and {note.moreFormats.toLocaleString()} more formats</li>
                    )}
                  </ul>
                </details>
              )}
            </div>
          ))}
        </div>
      )}

      <CleaningNotice found={result.cleaning} since={result.cleaningSince} />
      <Remembered found={result.remembered} onWithoutRules={onWithoutRules} />
      <ShowWork code={result.code} method={result.method} />
    </div>
  );
}

/** A blank cell, or a sum of no rows, has no value. "null" is a word of programs. */
const shown = (value: unknown): string => (value === null || value === undefined ? "no value" : String(value));

export function TableResult({ data }: { data: unknown }) {
  const rows = Array.isArray(data) ? (data as Record<string, unknown>[]) : [];
  if (rows.length === 0) return <p className="text-muted text-base">No rows returned.</p>;

  const columns = Object.keys(rows[0]);

  return (
    <div className="overflow-x-auto">
      <table className="w-full text-base font-mono">
        <thead>
          <tr className="border-b border-border text-muted">
            {columns.map((col) => (
              <th key={col} className="text-left py-2 pr-4">
                {col}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={i} className="border-b border-border/50">
              {columns.map((col) => (
                <td key={col} className="py-2 pr-4 text-text">
                  {shown(row[col])}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
