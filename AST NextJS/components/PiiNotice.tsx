"use client";

import { CHECK_TOOLTIPS } from "@/lib/checkTooltips";
import type { PiiReport, DocumentPiiReport } from "@/lib/pythonClient";

/**
 * Personal-data notices, shared by all three features. The scans run on the Python side
 * (pii_redaction.scan_dataframe / scan_text), change nothing, and return only counts,
 * percentages and masked examples — never a full value. They exist so the user can see,
 * BEFORE any AI call, what was found and how it will be treated.
 *
 *   TablePiiNotice     Spreadsheet Analysis (inside DatasetProfile) and each Join Datasets card
 *   DocumentPiiNotice  Document Intelligence, after indexing
 */

const SEVERITY_STYLE: Record<string, string> = {
  high: "text-danger border-danger-border/60",
  medium: "text-action border-warn-border/60",
  low: "text-muted border-border",
};

const LABEL_TEXT: Record<string, string> = {
  EMAIL: "email", UPI_ID: "UPI ID", CREDIT_CARD: "card number", AADHAAR: "Aadhaar", SSN: "SSN", PAN: "PAN",
  INDIAN_MOBILE: "mobile", PHONE: "phone", NAME: "name",
};
const labelText = (label: string) => LABEL_TEXT[label] ?? label.replace(/_/g, " ").toLowerCase();

export function TablePiiNotice({ report, compact = false }: { report: PiiReport; compact?: boolean }) {
  if (report.risk === "none" || report.flaggedColumns.length === 0) return null;

  return (
    <div className={`border border-warn-border/60 bg-warn-bg/20 rounded-lg ${compact ? "p-3" : "p-4"}`}>
      {!compact && <p className="font-mono text-sm text-action tracking-widest mb-2">// PERSONAL DATA CHECK</p>}
      <p className={`${compact ? "text-sm" : "text-base"} text-text mb-3`}>{report.summary}</p>
      <div className="flex flex-col divide-y divide-border/50">
        {report.flaggedColumns.map((col) => {
          const found = Object.entries(col.categories).map(([label, info]) => `${labelText(label)} (${info.pct}%)`);
          return (
            <div key={col.column} className="flex flex-wrap items-center justify-between gap-2 py-1.5 font-mono text-sm">
              <span className="text-accent">{col.column}</span>
              <span className="flex flex-wrap items-center gap-2">
                {found.length > 0 && <span className="text-muted">{found.join(", ")}</span>}
                {col.nameHint === "personal" && <span className="text-muted">name looks personal</span>}
                {col.nameHint === "review" && <span className="text-muted">generic name — review</span>}
                <span className={`border rounded px-1.5 py-0.5 ${SEVERITY_STYLE[col.severity]}`}>{col.severity}</span>
                {col.withheldFromLlm && (
                  <span className="border border-border rounded px-1.5 py-0.5 text-muted">withheld from AI</span>
                )}
              </span>
            </div>
          );
        })}
      </div>
      <p className="text-muted text-[13px] mt-3">
        Your data is never altered. Emails, phone numbers, card and ID numbers are masked in everything sent to the
        AI model, and withheld columns are not sent at all.
      </p>
    </div>
  );
}

export function DocumentPiiNotice({ report }: { report: DocumentPiiReport }) {
  if (report.risk === "none" || report.totalFound === 0) {
    // Still worth one quiet line: the user should know the check ran, and what it can't see.
    return (
      <p className="font-mono text-[13px] text-muted cursor-help" title={CHECK_TOOLTIPS.piiPatterns}>
        ✓ Personal data check: no emails, phone numbers, card or ID numbers found.
        {!report.namesDetected && " Person names are not checked."}
        {report.truncated && ` Only the first ${report.scannedChars.toLocaleString()} characters were checked.`}
      </p>
    );
  }

  const style = report.risk === "high" ? SEVERITY_STYLE.high : SEVERITY_STYLE.medium;
  return (
    <div className="border border-warn-border/60 bg-warn-bg/20 rounded-lg p-4">
      <div className="flex items-center justify-between gap-2 mb-2">
        <p className="font-mono text-sm text-action tracking-widest">// PERSONAL DATA CHECK</p>
        <span className={`font-mono text-sm border rounded px-1.5 py-0.5 ${style}`}>{report.risk}</span>
      </div>
      <p className="text-base text-text mb-3">{report.summary}</p>
      <div className="flex flex-col divide-y divide-border/50">
        {Object.entries(report.categories).map(([label, info]) => (
          <div key={label} className="flex flex-wrap items-center justify-between gap-2 py-1.5 font-mono text-sm">
            <span className="text-accent">
              {labelText(label)} <span className="text-muted">× {info.count}</span>
            </span>
            {info.examples.length > 0 && (
              <span className="text-muted">e.g. {info.examples.join(", ")}</span>
            )}
          </div>
        ))}
      </div>
      <p className="text-muted text-[13px] mt-3">
        Examples are masked on purpose. The document is never altered; these values are replaced with placeholders
        in every passage sent to the AI model and in the sources shown with answers.
      </p>
    </div>
  );
}
