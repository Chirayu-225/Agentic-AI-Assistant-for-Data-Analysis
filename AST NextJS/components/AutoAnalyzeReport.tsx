"use client";

import CleaningNotice from "@/components/CleaningNotice";
import { useEffect, useRef, useState } from "react";
import type { AutoAnalyzeResponse, AutoAnalyzeChart, ChartRedoResponse, FollowUpQaPair, FollowUpResponse, SavedMark } from "@/lib/pythonClient";
import { Plot, themeTraces, themedLayout } from "@/components/ResultDisplay";
import { useChartTheme } from "@/lib/theme";
import ShowWork from "@/components/ShowWork";
import MiniMarkdown from "@/components/MiniMarkdown";
import { showHidden } from "@/lib/hiddenValues";
import FallbackNotice from "@/components/FallbackNotice";
import SaveNote from "@/components/SaveNote";
import { CHECK_TOOLTIPS } from "@/lib/checkTooltips";
import { plainError } from "@/lib/plainError";
import { ask } from "@/lib/ask";
import { LONGEST_QUESTION } from "@/lib/limits";

export const MAX_REDOS = 2;
export const FAILED_TEXT = "This chart could not be drawn.";
export const GAVE_UP_TEXT = "Could not be drawn. Try asking for this chart in the chat.";

/** A report opened from the History page. `closed`: the data has changed since, so nothing new is added to it. */
export interface SavedReport {
  reportId: string;
  followUps: FollowUpQaPair[];
  redosUsed: Record<number, number>;
  closed: boolean;
}

// A chart that could not be drawn: its title, one short line and a "Redo analysis" button. No error text and no
// code are shown here; the detail is in the server log only.
function FailedChartCard({
  chart,
  redosUsed,
  busy,
  notice,
  onRedo,
  closed = false,
}: {
  chart: AutoAnalyzeChart;
  redosUsed: number;
  busy: boolean;
  notice: string | null;
  onRedo: () => void;
  closed?: boolean;
}) {
  const gaveUp = chart.limitReached || redosUsed >= MAX_REDOS || !chart.spec;
  return (
    <div className="border border-border rounded-lg bg-panel p-4" data-testid="failed-chart">
      <p className="font-mono text-base text-text mb-1">{chart.title}</p>
      {chart.why && <p className="font-mono text-[13px] text-muted mb-3">supports insight {chart.why}</p>}
      <div className="border border-border rounded-md bg-canvas p-4 flex flex-col items-start gap-3">
        <p className="text-muted text-sm">{gaveUp ? GAVE_UP_TEXT : FAILED_TEXT}</p>
        {!gaveUp && !closed && (
          <button
            onClick={onRedo}
            disabled={busy}
            aria-busy={busy}
            className="px-3 py-1.5 rounded-md border border-accent/60 text-accent font-mono text-sm disabled:opacity-50"
          >
            {busy ? "Redoing…" : "Redo analysis"}
          </button>
        )}
        {notice && <p className="text-muted text-sm">{notice}</p>}
      </div>
    </div>
  );
}

function ChartPanel({
  chart,
  onGraphDiv,
}: {
  chart: AutoAnalyzeChart;
  onGraphDiv: (el: HTMLElement | null) => void;
}) {
  const chartTheme = useChartTheme();
  return (
    <div className="border border-border rounded-lg bg-panel p-4">
      <p className="font-mono text-base text-text mb-1">{chart.title}</p>
      {chart.why && (
        <p className="font-mono text-[13px] text-muted mb-3">supports insight {chart.why}</p>
      )}
      <Plot
        data={themeTraces((chart.resultData as { data: any[] }).data, chartTheme.colors)}
        layout={themedLayout((chart.resultData as any).layout, chartTheme, {
          font: { color: chartTheme.font, size: 13 },
          margin: { t: 28, l: 60, r: 20, b: 64 },
        })}
        style={{ width: "100%", height: "340px" }}
        config={{ displayModeBar: false }}
        // Captures the actual rendered chart DOM node so the PDF
        // export (lib/pdfReport.ts) can turn it into a PNG via
        // Plotly.toImage() — see that file's docstring for why this
        // runs client-side instead of a backend render.
        onInitialized={(_figure: unknown, graphDiv: HTMLElement) => onGraphDiv(graphDiv)}
        onUpdate={(_figure: unknown, graphDiv: HTMLElement) => onGraphDiv(graphDiv)}
      />
      <ShowWork code={chart.code} method="generated_python" label="Chart code" />
    </div>
  );
}

export function chartFailed(chart: AutoAnalyzeChart): boolean {
  return chart.resultType === "error" || !chart.resultData || chart.failed === true;
}

function FollowUpSection({
  insights,
  fileUrl,
  filename,
  reportId,
  first,
  closed,
  onHistoryChange,
}: {
  insights: { finding: string; action: string }[];
  fileUrl: string;
  filename: string;
  reportId?: string;
  first: FollowUpQaPair[];
  closed: boolean;
  onHistoryChange: (history: FollowUpQaPair[]) => void;
}) {
  const [qaHistory, setQaHistory] = useState<FollowUpQaPair[]>(first);
  const [saved, setSaved] = useState<SavedMark | undefined>();
  const [question, setQuestion] = useState("");
  const [asking, setAsking] = useState(false);
  const [askError, setAskError] = useState<string | null>(null);

  async function handleAsk() {
    const q = question.trim();
    if (!q || asking) return;
    setAsking(true);
    setAskError(null);
    try {
      // Direct fetch to this app's OWN /api route, not the pythonClient.ts
      // helper — that module holds the Python service's URL/secret and is
      // meant to run server-side only, inside the /api route handler
      // (app/api/auto-analyze/follow-up/route.ts), never from a client
      // component like this one.
      const response = await ask("/api/auto-analyze/follow-up", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          fileUrl,
          filename,
          insights,
          question: q,
          priorQa: qaHistory,
          reportId,
        }),
      });
      const res = (await response.json()) as FollowUpResponse;
      if (res.success && res.answer) {
        const updated = [...qaHistory, { question: q, answer: res.answer!, fallbackUsed: res.llmFallbackUsed }];
        setQaHistory(updated);
        onHistoryChange(updated);
        setSaved(res.saved);
        setQuestion("");
      } else {
        setAskError(res.error ?? "Could not answer that question.");
      }
    } catch (err) {
      setAskError(plainError(err));
    } finally {
      setAsking(false);
    }
  }

  if (closed && qaHistory.length === 0) return null;
  return (
    <div className="mb-6">
      <p className="font-mono text-[13px] text-muted tracking-widest mb-2">
        FOLLOW-UP QUESTIONS
      </p>

      {qaHistory.length > 0 && (
        <div className="flex flex-col gap-3 mb-3">
          {qaHistory.map((qa, i) => (
            <div key={i} className="border border-border rounded-lg bg-panel p-3">
              <p className="font-mono text-sm text-text mb-2">Q: {qa.question}</p>
              <FallbackNotice used={qa.fallbackUsed} className="mb-2" />
              <MiniMarkdown text={qa.answer} className="text-muted text-base leading-relaxed" />
            </div>
          ))}
        </div>
      )}

      <SaveNote saved={saved} className="mb-3" />
      {!closed && (
        <div className="flex gap-2">
          <input
            type="text"
            value={question}
            maxLength={LONGEST_QUESTION}
            onChange={(e) => setQuestion(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && handleAsk()}
            disabled={asking}
            placeholder="Ask about an insight or recommended action..."
            className="flex-1 bg-canvas border border-border rounded-md px-3 py-2 font-mono text-sm text-text placeholder:text-muted focus:outline-none focus:border-accent disabled:opacity-50"
          />
          <button
            onClick={handleAsk}
            disabled={asking || !question.trim()}
            className="px-4 py-2 rounded-md bg-accent text-canvas font-mono text-sm font-semibold disabled:opacity-40"
          >
            {asking ? "Asking..." : "Ask"}
          </button>
        </div>
      )}
      {askError && <p className="text-danger text-sm mt-2">{askError}</p>}
    </div>
  );
}

export default function AutoAnalyzeReport({
  report,
  fileUrl,
  filename,
  saved,
}: {
  report: AutoAnalyzeResponse;
  fileUrl: string;
  filename: string;
  saved?: SavedReport;
}) {
  const reportId = saved?.reportId ?? report.saved?.id;
  const closed = saved?.closed ?? false;
  const graphDivsRef = useRef<Map<number, HTMLElement>>(new Map());
  const [qaHistory, setQaHistory] = useState<FollowUpQaPair[]>(saved?.followUps ?? []);
  const [chartSaved, setChartSaved] = useState<SavedMark | undefined>();
  const [downloading, setDownloading] = useState(false);
  // Charts are kept here so one redone chart can replace its failed card; the others stay as they are.
  const [charts, setCharts] = useState<AutoAnalyzeChart[]>(report.charts ?? []);
  const [redos, setRedos] = useState<Record<number, number>>(saved?.redosUsed ?? {});
  const [redoing, setRedoing] = useState<Record<number, boolean>>({});
  const [redoNotice, setRedoNotice] = useState<Record<number, string | null>>({});
  useEffect(() => {
    setCharts(report.charts ?? []);
    setRedos(saved?.redosUsed ?? {});
    setChartSaved(undefined);
    setRedoing({});
    setRedoNotice({});
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `saved` belongs to the report and changes only with it
  }, [report]);

  async function handleRedo(i: number) {
    const chart = charts[i];
    if (!chart?.spec || redoing[i] || (redos[i] ?? 0) >= MAX_REDOS) return;
    setRedoing((r) => ({ ...r, [i]: true }));
    setRedoNotice((n) => ({ ...n, [i]: null }));
    try {
      const response = await ask("/api/auto-analyze/chart", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          fileUrl,
          filename,
          title: chart.title,
          spec: chart.spec,
          why: chart.why ?? "",
          reportId,
        }),
      });
      const res = (await response.json()) as ChartRedoResponse;
      if (res.success && res.chart) {
        const next = res.chart;
        setChartSaved(res.saved);
        setRedos((r) => ({ ...r, [i]: MAX_REDOS - (res.redosLeft ?? 0) }));
        setCharts((cs) => cs.map((c, j) => (j === i ? { ...next, spec: next.spec ?? chart.spec } : c)));
      } else {
        // The daily cap or the time limit: its own plain message, and the redo is not used up.
        setRedoNotice((n) => ({ ...n, [i]: res.error ?? FAILED_TEXT }));
      }
    } catch {
      setRedoNotice((n) => ({ ...n, [i]: FAILED_TEXT }));
    } finally {
      setRedoing((r) => ({ ...r, [i]: false }));
    }
  }

  if (!report.success) {
    return (
      <div className="border border-danger-border bg-danger-bg/30 rounded-lg p-4 mb-6">
        <p className="font-mono text-sm text-danger mb-1">// AUTO-ANALYZE ERROR</p>
        <p className="text-danger-soft text-base">{report.error ?? "Auto-analyze failed."}</p>
      </div>
    );
  }

  const insights = report.insights ?? [];

  async function handleDownloadReport() {
    setDownloading(true);
    try {
      // Dynamically imported, not a top-level import — jsPDF (~200KB+)
      // has no reason to be in the page's initial bundle when this
      // button might never be clicked. This alone moved the page's
      // First Load JS from ~146KB to ~275KB when it was a static
      // import; code-splitting it back out was a real, measured fix,
      // not just tidiness.
      const { generateAutoAnalyzeReport, captureChartImage } = await import("@/lib/pdfReport");
      const chartResults = await Promise.all(
        charts.map(async (chart, i) => {
          const graphDiv = graphDivsRef.current.get(i);
          const imageDataUrl = graphDiv ? await captureChartImage(graphDiv) : null;
          return { title: chart.title, why: chart.why, imageDataUrl };
        })
      );
      generateAutoAnalyzeReport({
        filename: report.filename ?? filename,
        insights,
        charts: chartResults,
        followUpQa: qaHistory,
        openPoints: (report.cleaning ?? []).map((n) => n.text),
      });
    } finally {
      setDownloading(false);
    }
  }

  return (
    <div className="border border-accent/40 rounded-lg bg-panel p-5 mb-6">
      <FallbackNotice used={report.llmFallbackUsed} />
      <SaveNote saved={report.saved} className="mb-4" />
      <CleaningNotice found={report.cleaning} since={report.cleaningSince} />
      <div className="flex items-center justify-between mb-4">
        <p className="font-mono text-sm text-accent tracking-widest">
          // AUTO-ANALYZE REPORT — {report.filename}
        </p>
        <button
          onClick={handleDownloadReport}
          disabled={downloading}
          className="px-3 py-1.5 rounded-md border border-accent/60 text-accent font-mono text-[13px] font-semibold disabled:opacity-40 shrink-0"
        >
          {downloading ? "Building PDF..." : "Download PDF Report"}
        </button>
      </div>

      <p className="font-mono text-[13px] text-muted tracking-widest mb-2">
        BUSINESS INSIGHTS
      </p>
      <div className="flex flex-col gap-3 mb-6">
        {insights.map((ins, i) => (
          <div key={i} className="border-l-2 border-finding/40 pl-3 border-b border-b-border/50 pb-3">
            <div className="flex items-start gap-2">
              <p className="text-finding text-base flex-1">{showHidden(ins.finding)}</p>
              {ins.verified && (
                <span
                  className="font-mono text-xs text-accent border border-accent/50 rounded px-1.5 py-0.5 shrink-0"
                  title={CHECK_TOOLTIPS.insightVerified}
                >
                  ✓ VERIFIED
                </span>
              )}
            </div>
            <p className="font-mono text-sm text-action mt-1">→ {ins.action}</p>
            <ShowWork code={ins.code} method="generated_python" evidence={ins.evidence} question={ins.question} />
          </div>
        ))}
        {(report.droppedUnverified ?? 0) > 0 && (
          <p className="font-mono text-[13px] text-muted">
            {report.droppedUnverified} candidate finding(s) were left out because their numbers
            could not be matched to a computation on your data.
          </p>
        )}
        {insights.length === 0 && (
          <p className="text-muted text-base">No insights were generated for this dataset.</p>
        )}
      </div>

      {insights.length > 0 && (
        <FollowUpSection
          insights={insights}
          fileUrl={fileUrl}
          filename={filename}
          reportId={reportId}
          first={saved?.followUps ?? []}
          closed={closed}
          onHistoryChange={setQaHistory}
        />
      )}

      {charts.length > 0 && (
        <>
          <p className="font-mono text-[13px] text-muted tracking-widest mb-2">
            VISUALIZATIONS
          </p>
          <SaveNote saved={chartSaved} className="mb-3" />
          <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
            {charts.map((chart, i) =>
              chartFailed(chart) ? (
                <FailedChartCard
                  key={i}
                  chart={chart}
                  redosUsed={redos[i] ?? 0}
                  busy={!!redoing[i]}
                  notice={redoNotice[i] ?? null}
                  onRedo={() => void handleRedo(i)}
                  closed={closed}
                />
              ) : (
                <ChartPanel
                  key={i}
                  chart={chart}
                  onGraphDiv={(el) => {
                    if (el) graphDivsRef.current.set(i, el);
                    else graphDivsRef.current.delete(i);
                  }}
                />
              ),
            )}
          </div>
        </>
      )}
      {report.timedOut && report.chartsError && (
        <p role="status" className="font-mono text-[13px] text-warn border border-warn-border bg-warn-bg/20 rounded-lg px-3 py-2 mt-4">
          {report.chartsError}
        </p>
      )}
      {charts.length === 0 && report.chartsError && !report.timedOut && (
        <div className="border border-warn-border bg-warn-bg/20 rounded-lg p-3">
          <p className="font-mono text-[13px] text-warn tracking-widest mb-1">
            VISUALIZATIONS UNAVAILABLE
          </p>
          <p className="text-warn-pale/80 text-sm">{report.chartsError} Insights above are still valid — try running Auto-Analyze again for charts.</p>
        </div>
      )}
    </div>
  );
}
