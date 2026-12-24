/** lib/historyTabs.ts — the tabs of the History page, for the page itself and the list in it. */
export const HISTORY_TABS = [
  { kind: "all", label: "All" },
  { kind: "questions", label: "Questions" },
  { kind: "auto_analyze", label: "Auto-Analyze" },
  { kind: "joins", label: "Joins" },
  { kind: "documents", label: "Documents" },
  { kind: "metrics", label: "Metrics" },
  { kind: "outside", label: "AI programs" },
] as const;

export type HistoryTab = (typeof HISTORY_TABS)[number]["kind"];

export const isTab = (v: unknown): v is HistoryTab => HISTORY_TABS.some((t) => t.kind === v);
