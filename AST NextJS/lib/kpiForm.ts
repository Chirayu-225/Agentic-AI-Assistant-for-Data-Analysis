/**
 * lib/kpiForm.ts — the target and the rules of a watched figure, as typed. The service checks them again.
 */
import type { KpiRule } from "@/lib/bi";

export interface KpiFormState {
  target: string;
  above: string;
  below: string;
  percent: string;
  direction: string;
  against: string;
  unusual: boolean;
}

export const NEW_KPI: KpiFormState = { target: "", above: "", below: "", percent: "", direction: "both", against: "before", unusual: true };

/** "" is no number. Anything else that is none is an error with the name of the field. */
function number(text: string, what: string): number | null {
  const plain = text.replace(/[\s,]/g, "");
  if (plain === "") return null;
  if (!/^[-−]?\d*\.?\d+$/.test(plain)) throw new Error(`Type a number for ${what}.`);
  return Number(plain.replace("−", "-"));
}

export function toKpi(form: KpiFormState): { target: number | null; rules: KpiRule[] } {
  const above = number(form.above, "the upper limit");
  const below = number(form.below, "the lower limit");
  const percent = number(form.percent, "the change");
  // A rule that was emptied is switched off, so that its earlier alerts stay readable. Its settings have to be valid all the same.
  return {
    target: number(form.target, "the target"),
    rules: [
      { kind: "limit", settings: above === null && below === null ? { above: 0 } : { above, below }, enabled: above !== null || below !== null },
      { kind: "change", settings: { percent: percent ?? 10, direction: form.direction, against: form.against }, enabled: percent !== null },
      { kind: "unusual", settings: {}, enabled: form.unusual },
    ],
  };
}

export function fromKpi(target: number | null, rules: KpiRule[]): KpiFormState {
  const on = (kind: string) => rules.find((r) => r.kind === kind && r.enabled)?.settings;
  const text = (v: number | null | undefined) => (v === null || v === undefined ? "" : String(v));
  const change = on("change");
  return { target: text(target), above: text(on("limit")?.above), below: text(on("limit")?.below), percent: text(change?.percent), direction: change?.direction ?? "both", against: change?.against ?? "before", unusual: !!on("unusual") };
}

/** How a figure stands to its target, for a metric where higher or lower is better. */
export function onTarget(value: number | null | undefined, target: number | null, better: string): "met" | "missed" | null {
  if (value === null || value === undefined || target === null || better === "neither") return null;
  return (better === "higher" ? value >= target : value <= target) ? "met" : "missed";
}
