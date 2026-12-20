"use client";

import { useState } from "react";
import type { JoinChart, JoinExportResponse } from "@/lib/pythonClient";
import { Plot, themedLayout } from "@/components/ResultDisplay";
import { useChartTheme } from "@/lib/theme";
import { getOrCreateSessionId } from "@/lib/sessionId";
import { plainError } from "@/lib/plainError";
import type { UploadedFile } from "@/components/FileUpload";

const NEUTRAL = "#7C8BA1"; // one colour: the bars differ by length, not by colour

/** The chart a fixed rule chose for this result (analysis/join_present.py), drawn here. No model is involved. */
export function chartTrace(chart: JoinChart) {
  return chart.type === "bar"
    ? { type: "bar", x: chart.x, y: chart.y, marker: { color: NEUTRAL } }
    : { type: "scatter", mode: "lines+markers", x: chart.x, y: chart.y, line: { color: NEUTRAL }, marker: { color: NEUTRAL } };
}

export function JoinChartView({ chart }: { chart?: JoinChart | null }) {
  const theme = useChartTheme();
  if (!chart) return null;
  const layout = {
    title: { text: chart.title },
    xaxis: { title: { text: chart.xName }, type: chart.type === "bar" ? "category" : undefined, automargin: true },
    yaxis: { title: { text: chart.yName }, automargin: true },
    showlegend: false,
    height: 360,
  };
  return (
    <div className="mb-4">
      <Plot data={[chartTrace(chart)] as any[]} layout={themedLayout(layout, theme)} style={{ width: "100%" }} config={{ displayModeBar: false }} />
    </div>
  );
}

/** Export the whole result, or carry on with it as a dataset of its own. */
export function JoinResultActions({
  resultId,
  onAnalyze,
  onAddToJoin,
}: {
  resultId?: string | null;
  onAnalyze: (file: UploadedFile) => void;
  onAddToJoin: (file: UploadedFile) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  if (!resultId) return null;

  async function request(kind: "csv" | "xlsx" | "dataset") {
    const res = await fetch("/api/multi-table/result", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ resultId, kind, sessionId: getOrCreateSessionId() }),
    });
    const isJson = (res.headers.get("Content-Type") ?? "").includes("application/json");
    if (!res.ok || isJson) {
      const data = (await res.json()) as JoinExportResponse;
      if (!res.ok || !data.success) throw new Error(data.error ?? "The result could not be exported. Please try again.");
      return data;
    }
    const link = document.createElement("a");
    link.href = URL.createObjectURL(await res.blob());
    link.download = `join_result.${kind}`;
    link.click();
    URL.revokeObjectURL(link.href);
    return null;
  }

  async function run(kind: "csv" | "xlsx" | "dataset", then?: (file: UploadedFile) => void) {
    setBusy(true);
    setMessage(null);
    try {
      const data = await request(kind);
      if (data?.url && data.filename) then?.({ url: data.url, filename: data.filename });
    } catch (err) {
      setMessage(plainError(err));
    } finally {
      setBusy(false);
    }
  }

  const button = "px-3 py-1.5 rounded-md border border-accent/40 text-accent font-mono text-[13px] disabled:opacity-40";
  return (
    <div className="mt-4 flex flex-col gap-2">
      <div className="flex flex-wrap items-center gap-2">
        <button disabled={busy} onClick={() => run("csv")} className={button}>Download CSV</button>
        <button disabled={busy} onClick={() => run("xlsx")} className={button}>Download Excel</button>
        <span className="font-mono text-[13px] text-muted ml-2">Use this result as a new dataset:</span>
        <button disabled={busy} onClick={() => run("dataset", onAnalyze)} className={button}>Clean and analyse it</button>
        <button disabled={busy} onClick={() => run("dataset", onAddToJoin)} className={button}>Join it again</button>
      </div>
      {message && <p className="font-mono text-sm text-danger">{message}</p>}
    </div>
  );
}
