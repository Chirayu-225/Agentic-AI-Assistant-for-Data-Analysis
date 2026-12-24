"use client";

import type { ComponentProps, ReactNode } from "react";
import type { AgentSummary, CleanAgentResponse, DataQualityDefect, ScaleReviewItem } from "@/lib/pythonClient";
import FallbackNotice from "@/components/FallbackNotice";

// The user's answer to one question from the agent: fill that column's blanks with "Unknown", or leave them empty.
export type FillChoice = "unknown" | "empty" | "working" | "failed";
export type ScaleChoice = "fixed" | "kept" | "working" | "failed";

const DEFECT_TYPE_LABELS: Record<string, string> = {
  missing_values: "MISSING VALUES",
  inconsistent_categories: "INCONSISTENT CATEGORIES",
  outlier: "OUTLIER",
  mixed_format: "MIXED FORMAT",
  structural: "STRUCTURAL",
};

function DefectCard({ defect }: { defect: DataQualityDefect }) {
  return (
    <div className="border-l-2 border-finding/40 pl-3 border border-border rounded-lg bg-panel p-3">
      <div className="flex items-center gap-2 mb-1">
        <span className="font-mono text-xs px-2 py-0.5 rounded bg-accent/15 text-accent tracking-widest">
          {DEFECT_TYPE_LABELS[defect.type] ?? defect.type.replace(/_/g, " ").toUpperCase()}
        </span>
        <span className="font-mono text-sm text-text">{defect.column}</span>
        <span className="font-mono text-xs text-muted ml-auto">model-suggested, unverified</span>
      </div>
      <p className="text-finding text-sm mb-1">{defect.evidence}</p>
      <p className="font-mono text-sm text-action">→ {defect.action}</p>
    </div>
  );
}

function AgentFillSection({
  fill,
  choices,
  onChoose,
  hideFilled = false,
}: {
  fill: CleanAgentResponse["fill"];
  choices?: Record<string, FillChoice>;
  onChoose?: (column: string, choice: "unknown" | "empty") => void;
  hideFilled?: boolean; // the summary table already lists what was filled
}) {
  if (!fill) return null;
  const filled = hideFilled ? [] : fill.filled ?? [];
  const skipped = fill.skipped ?? [];
  const questions = skipped.filter((s) => s.kind === "no_evidence" && !s.numeric);
  // number columns cannot be "Unknown": no question, just an honest note that they stay empty
  const never = skipped.filter((s) => s.kind !== "no_evidence" || s.numeric);
  if (filled.length === 0 && questions.length === 0 && never.length === 0) return null;

  return (
    <div className="mb-5">
      {filled.length > 0 && (
        <>
          <p className="font-mono text-[13px] text-muted tracking-widest mb-2">
            FILLED BY THE AGENT (no AI, nothing invented)
          </p>
          <ul className="font-mono text-sm text-text flex flex-col gap-1 mb-4">
            {filled.map((f, i) => (
              <li key={`${f.column}-${i}`}>
                ✓ {f.column}: {f.count.toLocaleString()} filled{" "}
                {f.method === "inferred"
                  ? `from the other rows with the same ${f.from ?? "key"}`
                  : f.method === "derived"
                  ? `by exact arithmetic: ${String(f.value)}`
                  : f.method === "median"
                    ? `with the column median (${String(f.value)})`
                    : `with "${String(f.value)}"`}
              </li>
            ))}
          </ul>
        </>
      )}

      {questions.length > 0 && (
        <>
          <p className="font-mono text-[13px] text-action tracking-widest mb-2">
            QUESTIONS FOR YOU — NOTHING IN THE FILE TELLS ME THESE VALUES
          </p>
          <div className="flex flex-col gap-2 mb-4">
            {questions.map((q) => {
              const choice = choices?.[q.column];
              return (
                <div key={q.column} className="border border-action/40 rounded-lg bg-action/5 p-3">
                  <p className="font-mono text-sm text-text mb-2">
                    {q.column}: {q.count.toLocaleString()} blank. Fill them with &quot;Unknown&quot;, or leave them
                    empty?
                  </p>
                  {choice === "unknown" && (
                    <p className="font-mono text-sm text-accent">
                      ✓ filled with &quot;Unknown&quot;, used for your questions
                    </p>
                  )}
                  {choice === "empty" && <p className="font-mono text-sm text-muted">✓ left empty</p>}
                  {choice === "working" && (
                    <p className="font-mono text-sm text-accent animate-pulse">▸ filling...</p>
                  )}
                  {(choice === undefined || choice === "failed") && onChoose && (
                    <div className="flex flex-wrap items-center gap-2">
                      <button
                        onClick={() => onChoose(q.column, "unknown")}
                        className="px-3 py-1.5 rounded-md bg-accent text-canvas font-mono text-sm font-semibold"
                      >
                        Fill with &quot;Unknown&quot;
                      </button>
                      <button
                        onClick={() => onChoose(q.column, "empty")}
                        className="px-3 py-1.5 rounded-md border border-border text-text font-mono text-sm"
                      >
                        Leave empty
                      </button>
                      {choice === "failed" && (
                        <span className="font-mono text-sm text-danger">could not fill, try again</span>
                      )}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </>
      )}

      {never.length > 0 && (
        <>
          <p className="font-mono text-[13px] text-muted tracking-widest mb-1">LEFT BLANK ON PURPOSE</p>
          <ul className="font-mono text-sm text-muted flex flex-col gap-1">
            {never.map((s, i) => (
              <li key={`${s.column}-${i}`}>
                ⚠ {s.column}: {s.count.toLocaleString()} blank, {s.reason}
              </li>
            ))}
          </ul>
        </>
      )}
    </div>
  );
}

// What the deterministic repairs did (value_validators.py). Every line says what in the table justified it, with examples,
// so nothing is changed silently. Blanks are never filled back in: these run after the fill step.
function AgentRepairSection({ validators }: { validators: CleanAgentResponse["validators"] }) {
  const entries = validators?.entries ?? [];
  if (!validators || entries.length === 0) return null;
  return (
    <div className="mb-5">
      <p className="font-mono text-[13px] text-muted tracking-widest mb-2">
        REPAIRED BY THE AGENT (no AI — each repair needed evidence in the table)
      </p>
      <ul className="font-mono text-sm text-text flex flex-col gap-3">
        {entries.map((e, i) => (
          <li key={`${e.column}-${e.rule}-${i}`}>
            <span className="text-accent">✓</span> <span className="font-semibold">{e.column}</span>:{" "}
            {e.count.toLocaleString()} {e.action}
            <p className="text-muted mt-0.5">{e.evidence}</p>
            {e.examples.length > 0 && (
              <p className="text-muted mt-0.5">
                e.g.{" "}
                {e.examples
                  .map((x) => `${String(x.before)} → ${x.after === null ? "left blank" : String(x.after)}`)
                  .join("; ")}
              </p>
            )}
          </li>
        ))}
      </ul>
      {validators.kept === false && (
        <p className="font-mono text-[13px] text-action mt-2">
          These repairs could not be kept for your questions.
        </p>
      )}
    </div>
  );
}

function ScaleReviewSection({
  items,
  choices,
  onChoose,
}: {
  items?: ScaleReviewItem[];
  choices?: Record<string, ScaleChoice>;
  onChoose?: (column: string, choice: "fix" | "keep") => void;
}) {
  if (!items || items.length === 0) return null;
  return (
    <>
      <p className="font-mono text-[13px] text-action tracking-widest mb-2">
        PLEASE CHECK — THESE NUMBERS LOOK 1000× TOO LARGE
      </p>
      <div className="flex flex-col gap-2 mb-4">
        {items.map((it) => {
          const choice = choices?.[it.column];
          const ex = it.examples
            .map((e) => `${e.value.toLocaleString()}${e.row ? ` (row ${e.row})` : ""}`)
            .join(", ");
          return (
            <div key={it.column} className="border border-action/40 rounded-lg bg-action/5 p-3">
              <p className="font-mono text-sm text-text mb-1">
                {it.column}: {it.count.toLocaleString()} value{it.count === 1 ? "" : "s"} are exact multiples of 1000
                {it.typical !== null ? ` while most are around ${it.typical.toLocaleString()}` : ""}, e.g. {ex}.
                A typo, or a real bulk order? Nothing in the file says.
              </p>
              {choice === "fixed" && <p className="font-mono text-sm text-accent">✓ divided by 1000, used for your questions</p>}
              {choice === "kept" && <p className="font-mono text-sm text-muted">✓ kept as they are</p>}
              {choice === "working" && <p className="font-mono text-sm text-accent animate-pulse">▸ applying...</p>}
              {(choice === undefined || choice === "failed") && onChoose && (
                <div className="flex flex-wrap items-center gap-2 mt-2">
                  <button
                    onClick={() => onChoose(it.column, "fix")}
                    className="px-3 py-1.5 rounded-md bg-accent text-canvas font-mono text-sm font-semibold"
                  >
                    Divide by 1000
                  </button>
                  <button
                    onClick={() => onChoose(it.column, "keep")}
                    className="px-3 py-1.5 rounded-md border border-border text-text font-mono text-sm"
                  >
                    Keep as is
                  </button>
                  {choice === "failed" && <span className="font-mono text-sm text-danger">could not apply, try again</span>}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </>
  );
}

function plural(n: number, one: string, many: string) {
  return `${n.toLocaleString()} ${n === 1 ? one : many}`;
}

// One line of counts. "saved as a new version" is said here and nowhere else in the report.
export function summaryLine(s: AgentSummary): string {
  const bits: string[] = [];
  if (s.repaired) bits.push(`${plural(s.repaired, "value", "values")} repaired`);
  if (s.filled) bits.push(`${plural(s.filled, "missing value", "missing values")} filled`);
  if (s.duplicatesRemoved) bits.push(`${plural(s.duplicatesRemoved, "duplicate", "duplicates")} removed`);
  if (s.flagColumns) bits.push(`${plural(s.flagColumns, "flag column", "flag columns")} added`);
  if (bits.length === 0) bits.push("No values changed");
  if (s.saved) bits.push("saved as a new version");
  return bits.join(" · ");
}

function AgentSummaryView({ summary, children }: { summary: AgentSummary; children?: ReactNode }) {
  return (
    <div className="mb-5">
      <p className="font-mono text-base text-text mb-3" data-testid="agent-summary-line">
        {summaryLine(summary)}
      </p>
      {(summary.failedChecks ?? []).length > 0 && (
        <p className="font-mono text-sm text-danger mb-3" data-testid="agent-failed-checks">
          {plural(summary.failedChecks!.length, "check", "checks")} could not run: {summary.failedChecks!.join(", ")}
        </p>
      )}
      {(summary.reported ?? []).length > 0 && (
        <div className="border border-action/40 rounded-lg bg-action/5 p-3 mb-3" data-testid="agent-reported">
          <p className="font-mono text-[13px] text-muted tracking-widest mb-1">FOUND, NOT CHANGED</p>
          {summary.reported!.map((r, i) => (
            <p key={`${r.column}-${i}`} className="text-text text-sm">
              {r.text}
            </p>
          ))}
        </div>
      )}
      {summary.columns.length > 0 && (
        <table className="w-full font-mono text-sm mb-3 border-collapse">
          <thead>
            <tr className="text-muted text-[13px] tracking-widest text-left">
              <th className="py-1 pr-4 font-normal">COLUMN</th>
              <th className="py-1 pr-4 font-normal">WHAT CHANGED</th>
              <th className="py-1 font-normal text-right">ROWS AFFECTED</th>
            </tr>
          </thead>
          <tbody>
            {summary.columns.map((c, i) => (
              <tr key={`${c.column}-${i}`} className="border-t border-border/60">
                <td className="py-1.5 pr-4 text-text">{c.column}</td>
                <td className="py-1.5 pr-4 text-text">{c.change}</td>
                <td className="py-1.5 text-right text-text">{c.rows.toLocaleString()}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {summary.flags.length > 0 && (
        <div className="flex flex-wrap items-center gap-2 mb-3">
          <span className="font-mono text-[13px] text-muted tracking-widest">FLAG COLUMNS</span>
          {summary.flags.map((f) => (
            <span
              key={f.column}
              title={f.meaning}
              className="font-mono text-xs px-2 py-0.5 rounded border border-border text-text cursor-help"
            >
              {f.column}
            </span>
          ))}
        </div>
      )}
      {(summary.details.length > 0 || children) && (
        <details className="font-mono text-sm">
          <summary className="cursor-pointer text-muted text-[13px] tracking-widest">DETAILS</summary>
          <div className="mt-2 flex flex-col gap-2">
            {summary.details.map((d, i) => (
              <p key={`${d.column}-${i}`} className="text-muted">
                <span className="text-text">{d.column}:</span> {d.text}
              </p>
            ))}
            {children}
          </div>
        </details>
      )}
    </div>
  );
}

function CleaningAgentReportBody({
  report,
  choices,
  onChoose,
  scaleChoices,
  onScaleChoose,
}: {
  report: CleanAgentResponse;
  choices?: Record<string, FillChoice>;
  onChoose?: (column: string, choice: "unknown" | "empty") => void;
  scaleChoices?: Record<string, ScaleChoice>;
  onScaleChoose?: (column: string, choice: "fix" | "keep") => void;
}) {
  if (!report.success) {
    return (
      <>
      <div className="border border-danger-border bg-danger-bg/30 rounded-lg p-4 mb-6">
        <p className="font-mono text-sm text-danger mb-1">// DATA QUALITY AGENT ERROR</p>
        <p className="text-danger-soft text-base">{report.error ?? "Data quality agent failed."}</p>
        {(report.defects ?? []).length > 0 && (
          <>
            <p className="font-mono text-[13px] text-danger/80 tracking-widest mt-3 mb-2">
              DIAGNOSIS COMPLETED BEFORE THE FAILURE
            </p>
            <div className="flex flex-col gap-2">
              {(report.defects ?? []).map((d, i) => (
                <DefectCard key={i} defect={d} />
              ))}
            </div>
          </>
        )}
      </div>
      <AgentRepairSection validators={report.validators} />
      <AgentFillSection fill={report.fill} choices={choices} onChoose={onChoose} />
      </>
    );
  }

  const defects = report.defects ?? [];

  if (!report.agentUsed) {
    return (
      <>
        <div className="border border-border rounded-lg bg-panel p-4 mb-6">
          {report.summary ? (
            <AgentSummaryView summary={report.summary} />
          ) : (
            report.message && <p className="font-mono text-sm text-text mb-2">{report.message}</p>
          )}
          <p className="font-mono text-sm text-accent">✓ The agent found no other defects.</p>
        </div>
        {!report.summary && <AgentRepairSection validators={report.validators} />}
        <AgentFillSection fill={report.fill} choices={choices} onChoose={onChoose} hideFilled={!!report.summary} />
      </>
    );
  }

  const { reasoning } = report;
  const reverted = report.reverted ?? [];
  // Green: safe changes were applied and nothing was reverted. Amber: nothing was changed, or something was reverted.
  const filledSomething = (report.fill?.totalFilled ?? 0) > 0 || (report.validators?.entries?.length ?? 0) > 0;
  const bannerIsGreen = (report.applied === true || filledSomething) && reverted.length === 0;

  return (
    <div className="border border-accent/40 rounded-lg bg-panel p-5 mb-6">
      <p className="font-mono text-sm text-accent tracking-widest mb-4">
        // DATA QUALITY AGENT REPORT — {report.filename}
      </p>

      {report.summary ? (
        <AgentSummaryView summary={report.summary}>
          {defects.length > 0 && (
            <>
              <p className="text-[13px] text-muted tracking-widest mt-2">DIAGNOSED DEFECTS</p>
              {defects.map((d, i) => (
                <DefectCard key={i} defect={d} />
              ))}
            </>
          )}
          {(reasoning ?? []).length > 0 && (
            <>
              <p className="text-[13px] text-muted tracking-widest mt-2">METHOD (THE AGENT&apos;S FIX REASONING)</p>
              {(reasoning ?? []).map((line: string, i: number) => (
                <p key={i} className="text-muted">
                  {line.replace(/^-\s*/, "")}
                </p>
              ))}
            </>
          )}
        </AgentSummaryView>
      ) : (
        report.message && (
          <div className={`rounded-lg border px-4 py-3 mb-5 ${bannerIsGreen ? "border-accent/40 bg-accent/10 text-accent" : "border-action/40 bg-action/10 text-action"}`}>
            <p className="text-base">{report.message}</p>
          </div>
        )
      )}

      {reverted.length > 0 && (
        <div className="rounded-lg border border-action/40 bg-action/10 text-action px-4 py-3 mb-5">
          <p className="font-mono text-[13px] tracking-widest mb-1">⚠ CHANGES THE AGENT WAS NOT ALLOWED TO MAKE (UNDONE)</p>
          <ul className="list-disc pl-5 font-mono text-sm space-y-0.5">
            {reverted.map((line, i) => (
              <li key={i}>{line}</li>
            ))}
          </ul>
        </div>
      )}

      {!report.summary && <AgentRepairSection validators={report.validators} />}
      <AgentFillSection fill={report.fill} choices={choices} onChoose={onChoose} hideFilled={!!report.summary} />
      <ScaleReviewSection items={report.scaleReview} choices={scaleChoices} onChoose={onScaleChoose} />

      {!report.summary && defects.length > 0 && (
        <div className="flex flex-col gap-2 mb-5">
          {defects.map((d, i) => (
            <DefectCard key={i} defect={d} />
          ))}
        </div>
      )}
    </div>
  );
}

export default function CleaningAgentReport(props: ComponentProps<typeof CleaningAgentReportBody>) {
  return (
    <>
      <FallbackNotice used={props.report.llmFallbackUsed} />
      <CleaningAgentReportBody {...props} />
    </>
  );
}
