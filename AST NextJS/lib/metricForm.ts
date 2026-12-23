/**
 * lib/metricForm.ts — the form of a metric, and the definition it stands for. The service checks the definition and says it in words.
 */
import type { FeedColumn, MetricDefinition, MetricPart } from "@/lib/bi";

export const AGGS: Record<string, string> = {
  sum: "Sum of",
  count: "Number of rows",
  count_distinct: "Number of different values of",
  avg: "Average of",
  min: "Smallest",
  max: "Largest",
  median: "Median of",
};
const NUMERIC = ["sum", "avg", "min", "max", "median"];
export const OPS: Record<string, string> = { "=": "is", "!=": "is not", in: "is one of", not_in: "is none of", ">": "is above", ">=": "is at least", "<": "is below", "<=": "is at most", contains: "contains", is_null: "is blank", not_null: "is filled" };
export const NO_VALUE = ["is_null", "not_null"];
const LISTS = ["in", "not_in"];

export interface FilterRow {
  column: string;
  op: string;
  value: string; // of a list: separated by commas
}

export interface FormState {
  part: MetricPart;
  below: MetricPart | null;
  filters: FilterRow[];
  splits: string[];
  unit: string;
  better: string;
}

export const EMPTY: FormState = { part: { agg: "sum", column: null }, below: null, filters: [], splits: [], unit: "", better: "neither" };

export const fitting = (agg: string, columns: FeedColumn[]) => (NUMERIC.includes(agg) ? columns.filter((c) => c.kind === "num") : columns.filter((c) => c.kind !== "other"));
export const opsFor = (kind: string | undefined) => Object.keys(OPS).filter((op) => (kind === "num" ? op !== "contains" : [">", ">=", "<", "<="].includes(op) ? kind === "datetime" : op !== "contains" || kind === "str"));

function typed(text: string, kind: string | undefined): string | number | boolean {
  const value = text.trim();
  if (kind === "num" && value !== "" && Number.isFinite(Number(value))) return Number(value);
  if (kind === "bool") return ["yes", "true", "1"].includes(value.toLowerCase());
  return value;
}

export function toDefinition(form: FormState, columns: FeedColumn[]): Omit<MetricDefinition, "date"> {
  const part = (p: MetricPart) => ({ agg: p.agg, column: p.agg === "count" ? null : p.column });
  const kind = (name: string) => columns.find((c) => c.name === name)?.kind;
  return {
    calculation: part(form.part),
    dividedBy: form.below ? part(form.below) : null,
    filters: form.filters.map((f) => ({
      column: f.column,
      op: f.op,
      value: NO_VALUE.includes(f.op) ? null : LISTS.includes(f.op) ? f.value.split(",").filter((v) => v.trim()).map((v) => typed(v, kind(f.column))) : typed(f.value, kind(f.column)),
    })),
    splits: form.splits,
    unit: form.unit.trim(),
    better: form.better,
  };
}

export const toForm = (d: Omit<MetricDefinition, "date">): FormState => ({
  part: d.calculation,
  below: d.dividedBy,
  filters: d.filters.map((f) => ({ column: f.column, op: f.op, value: f.value === null ? "" : Array.isArray(f.value) ? f.value.join(", ") : f.value === true ? "yes" : f.value === false ? "no" : String(f.value) })),
  splits: d.splits,
  unit: d.unit,
  better: d.better,
});
