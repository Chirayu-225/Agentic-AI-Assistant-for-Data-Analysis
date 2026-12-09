/**
 * lib/ragAnswer.ts — reads the shape document answers are asked to come in: one plain line, then "- **Label:** text
 * [Passage N]" bullets; or, for a narrow question, a sentence or two ending in [Passage N].
 *
 * Only strings come out of here (rendered as ordinary React text, never as HTML). Anything that does not fit returns
 * null, and the caller shows the answer as ordinary text instead.
 */
import { parseInline } from "@/lib/miniMarkdown";

export interface Cited {
  text: string;
  passages: number[];
}
export interface RagBullet extends Cited {
  label: string | null;
}
export interface RagAnswer {
  lead: Cited | null;
  bullets: RagBullet[];
  note: Cited | null; // one closing line after the bullets, if the model added one
}

// [Passage 1], [Passage 1, 2], (Passage 1, Passage 2), 【Passage 3】, [Passages 1-3]
const CITATION =
  /[[(【]\s*passages?\s*\d+(?:\s*(?:,|;|and|&|-|–)\s*(?:passages?\s*)?\d+)*\s*[\])】]/gi;

function numbersIn(citation: string): number[] {
  const out: number[] = [];
  for (const m of citation.matchAll(/(\d+)(?:\s*[-–]\s*(?:passages?\s*)?(\d+))?/gi)) {
    const from = Number(m[1]);
    const to = m[2] ? Number(m[2]) : from;
    for (let n = from; n <= Math.min(to, from + 20); n++) out.push(n);
  }
  return out;
}

/** The text without its citations, and the passage numbers they named. */
export function takeCitations(raw: string): Cited {
  const passages: number[] = [];
  const stripped = raw.replace(CITATION, (c) => {
    passages.push(...numbersIn(c));
    return "";
  });
  const text = stripped
    .replace(/\s+([.,;:!?])/g, "$1")
    .replace(/([.!?])[.,;]+/g, "$1")
    .replace(/[ \t]{2,}/g, " ")
    .replace(/[\s,;]+$/, "")
    .trim();
  return { text, passages: [...new Set(passages)] };
}

const plain = (s: string) => parseInline(s).map((r) => r.text).join("");
const cited = (s: string): Cited => takeCitations(plain(s));

export function parseRagAnswer(answer: string): RagAnswer | null {
  const lines = answer.replace(/\r\n/g, "\n").split("\n").filter((l) => l.trim());
  if (!lines.length) return null;
  const isBullet = (l: string) => /^\s*[-*•]\s+\S/.test(l);
  const first = lines.findIndex(isBullet);

  if (first === -1) {
    // a narrow answer: short running text that cites its passages
    if (lines.length > 2 || lines.some((l) => /^\s*(#|\||\d+[.)•]\s)/.test(l))) return null;
    const one = cited(lines.map((l) => l.trim()).join(" "));
    return one.passages.length && one.text ? { lead: one, bullets: [], note: null } : null;
  }
  if (first > 1) return null; // more than one line before the list: not the shape asked for

  const items: string[] = [];
  let note: string | null = null;
  for (const line of lines.slice(first)) {
    if (note !== null) return null;
    if (isBullet(line)) items.push(line.replace(/^\s*[-*•]\s+/, ""));
    else if (/^\s{2,}/.test(line)) items[items.length - 1] += " " + line.trim(); // a wrapped bullet
    else if (/^\s*(#|\||\d+[.)•]\s)/.test(line)) return null;
    else note = line.trim();
  }

  const bullets = items.map((item): RagBullet => {
    const m = item.match(/^\*\*\s*([^*]{1,60}?)\s*:?\s*\*\*\s*[:–—-]?\s*(.*)$/);
    const body = cited(m ? m[2] : item);
    return { label: m ? m[1].replace(/:$/, "") : null, ...body };
  });
  if (bullets.some((b) => !b.text && !b.label)) return null;
  return { lead: first === 1 ? cited(lines[0].trim()) : null, bullets, note: note === null ? null : cited(note) };
}
