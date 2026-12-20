/**
 * lib/checkTooltips.ts — one short line per badge that rests on a real check: what was checked, and what it does
 * not prove. Kept in one place so the wording stays the same everywhere it is shown.
 */
export const CHECK_TOOLTIPS = {
  // AutoAnalyzeReport "✓ VERIFIED": analysis/insight_verifier.py
  insightVerified:
    "Checked: every number in this finding matches a result computed from your data. " +
    "Not proven: that the computation answers the right question.",
  // ResultDisplay basis when the plan's SQL result and a separate pandas computation agree: analysis/plan_verify.py
  crossChecked:
    "Checked: the same plan was computed twice, by DuckDB SQL and separately in pandas, and both agree. " +
    "Not proven: that the plan matches what you meant.",
  // ResultDisplay basis for every other answer
  notCrossChecked: "No second computation was run for this answer. Open the code below to check it yourself.",
  // AuditDashboard "UNEXPLAINED" tile: audit/audit_ledger.py compares your file with the cleaned table
  auditExplained:
    "Checked: every cell that differs between your file and the cleaned table is matched to a recorded fix. " +
    "Not proven: that each fix was the right one.",
  // RagResultDisplay: rag/figure_check.py looks every number up in the cited passages
  figuresFound:
    "Checked: every number in this answer, with its unit, also stands in a passage it cites. " +
    "Not proven: that the passage says the same thing about it.",
  // PII notices: security/pii_redaction.py pattern scan
  piiPatterns:
    "Checked: patterns for emails, phone numbers, card and ID numbers. " +
    "Not proven: that no names or other personal details are in the data.",
} as const;

/** Tooltip for an answer's "basis" text. */
export function basisTooltip(basis: string | undefined): string {
  if (!basis) return CHECK_TOOLTIPS.notCrossChecked;
  return /cross-checked by/i.test(basis) && !/NOT cross-checked/.test(basis)
    ? CHECK_TOOLTIPS.crossChecked
    : CHECK_TOOLTIPS.notCrossChecked;
}
