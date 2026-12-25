/**
 * lib/figures.ts — how a figure is written on a page. The figures themselves come from the service, computed and checked there.
 */
const full = new Intl.NumberFormat("en-US", { maximumFractionDigits: 2 });
const fine = new Intl.NumberFormat("en-US", { maximumSignificantDigits: 3 });
const short = new Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 1 });
const BEFORE = ["₹", "$", "€", "£", "¥"]; // these stand before the number

const signed = (text: string, unit: string) => (BEFORE.includes(unit) ? (text.startsWith("−") ? `−${unit}${text.slice(1)}` : unit + text) : unit === "%" ? `${text}%` : unit ? `${text} ${unit}` : text);
const minus = (text: string) => text.replace("-", "−");

/** null: there is no value, which is never written as 0. */
export function figure(value: number | null | undefined, unit = ""): string {
  if (value === null || value === undefined) return "not available";
  const text = minus((value !== 0 && Math.abs(value) < 0.1 ? fine : full).format(value));
  return signed(BEFORE.includes(unit) && /\.\d$/.test(text) ? `${text}0` : text, unit); // money with decimals has two: ₹2,246.40
}

export const tick = (value: number): string => minus((Math.abs(value) >= 10_000 ? short : full).format(value));

/** "+12.5%" or, from 0 or from a number below 0, the plain difference: a percentage would say nothing there. */
export function change(before: number | null | undefined, after: number | null | undefined, unit = ""): string {
  if (before === null || before === undefined || after === null || after === undefined) return "";
  const by = after - before;
  const sign = by > 0 ? "+" : "";
  if (by === 0) return "no change";
  return before > 0 ? `${sign}${minus(new Intl.NumberFormat("en-US", { maximumFractionDigits: 1 }).format((by / before) * 100))}%` : sign + figure(by, unit);
}

/** Clean steps for the left axis, from at or below the smallest value to at or above the largest. */
export function ticks(low: number, high: number, about = 4): number[] {
  if (low === high) return low === 0 ? [0, 1] : low > 0 ? [0, low] : [low, 0];
  const raw = (high - low) / about;
  const size = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * size).find((s) => s >= raw * 0.999) ?? size * 10;
  const first = Math.floor(low / step + 1e-9);
  const last = Math.ceil(high / step - 1e-9);
  return Array.from({ length: last - first + 1 }, (_, i) => Number(((first + i) * step).toPrecision(12)));
}
