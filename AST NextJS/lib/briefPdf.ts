/**
 * lib/briefPdf.ts — a weekly brief as a PDF, made in the browser. Nothing is sent anywhere.
 *
 * The fonts inside jsPDF know the letters of Western Europe only. A sign that they do not know is never left out in silence: a minus
 * or a currency that disappeared would change a figure. The common ones are written in another way, and for the others the PDF says so.
 */
import jsPDF from "jspdf";
import type { Brief } from "@/lib/bi";
import { dayWords, momentWords } from "@/lib/bi";
import { change, figure } from "@/lib/figures";

const KNOWN: [RegExp, string][] = [
  [/[\u00A0\u1680\u2000-\u200A\u202F\u205F\u3000]/g, " "],
  [/₹\s?/g, "Rs "],
  [/€\s?/g, "EUR "],
  [/[\u2212\u2010-\u2015]/g, "-"],
  [/[‘’]/g, "'"],
  [/[“”]/g, '"'],
  [/…/g, "..."],
];
/** [the text with signs that the PDF can show, whether something could not be shown]. */
export function forPdf(text: string): [string, boolean] {
  let out = text;
  for (const [from, to] of KNOWN) out = out.replace(from, to);
  const shown = out.replace(/[^\x20-\x7E\xA1-\xFF]/gu, "?");
  return [shown, shown !== out];
}

export interface PdfPart {
  kind: "title" | "head" | "text" | "small";
  text: string;
}

/** What stands in the PDF, in its order: the same words and figures as the page. */
export function briefParts(b: Brief): PdfPart[] {
  const out: PdfPart[] = [{ kind: "title", text: `Weekly brief, ${b.name}` }];
  const add = (kind: PdfPart["kind"], text: string) => out.push({ kind, text });
  add("small", `Revision ${b.revision}. ${b.state === "approved" ? `Approved${b.decidedBy ? ` by ${b.decidedBy}` : ""} on ${momentWords(b.decidedAt!)}.` : b.state === "replaced" ? "REPLACED by a newer revision." : "NOT APPROVED."}`);
  for (const line of b.lines) add("text", line.text + (line.typedBy ? ` [typed by ${line.typedBy}, not computed]` : line.changedBy ? ` [written by ${line.changedBy}]` : ""));
  add("head", "Figures");
  for (const f of b.facts.figures) {
    const moved = f.before !== null ? change(f.before, f.value, f.unit) : "";
    add("text", `${f.name}: ${f.problem || figure(f.value, f.unit)}${moved ? `, ${moved} against ${figure(f.before, f.unit)} the week before` : ""}${f.target !== null ? `, target ${figure(f.target, f.unit)}` : ""}`);
  }
  if (b.facts.alerts.length) add("head", "Open alerts when this was made");
  for (const a of b.facts.alerts) add("text", a.sentence);
  if (b.facts.moreAlerts) add("text", `And ${b.facts.moreAlerts} more.`);
  const open = b.facts.cleaning ?? [];
  if (b.facts.remarks.length || b.facts.leftOut.length || open.length) add("head", "About the data");
  for (const n of open) add("text", `${n.name ? `${n.name}: ` : ""}${n.text}`);
  for (const r of b.facts.remarks) add("text", `${r.metric}: ${r.text}`);
  for (const l of b.facts.leftOut) add("text", `${l.feed} is left out: ${l.completeTo ? `its data ends on ${dayWords(l.completeTo)}` : "it has no file"}.`);
  add("small", "Every figure was computed by code, except where it says typed.");
  return out;
}

export function saveBriefPdf(b: Brief): void {
  const doc = new jsPDF({ unit: "mm", format: "a4" });
  const [left, right, bottom] = [18, 192, 280];
  const size = { title: 17, head: 12, text: 10.5, small: 9 };
  let y = 22;
  let lost = false;
  const write = (p: PdfPart) => {
    const [text, unknown] = forPdf(p.text);
    lost ||= unknown;
    doc.setFont("helvetica", p.kind === "title" || p.kind === "head" ? "bold" : "normal");
    doc.setFontSize(size[p.kind]);
    doc.setTextColor(p.kind === "small" ? 90 : 20);
    if (p.kind === "head") y += 4;
    for (const line of doc.splitTextToSize(text, right - left) as string[]) {
      if (y > bottom) {
        doc.addPage();
        y = 22;
      }
      doc.text(line, left, y);
      y += size[p.kind] * 0.48;
    }
    y += 2.2;
  };
  briefParts(b).forEach(write);
  if (lost) write({ kind: "small", text: "Some letters cannot be shown in a PDF of this kind and stand as a question mark. The page in the app shows them." });
  doc.save(`weekly_brief_${b.week}_revision_${b.revision}.pdf`);
}
