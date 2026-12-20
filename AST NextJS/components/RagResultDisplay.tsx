"use client";

import { useId, useState } from "react";
import type { FigureCheck, RagSource } from "@/lib/pythonClient";
import { CHECK_TOOLTIPS } from "@/lib/checkTooltips";
import MiniMarkdown from "@/components/MiniMarkdown";
import FallbackNotice from "@/components/FallbackNotice";
import { showHidden } from "@/lib/hiddenValues";
import { parseRagAnswer, type Cited, type RagAnswer } from "@/lib/ragAnswer";

interface RagResultDisplayProps {
  kind: "answer" | "insights";
  text?: string;
  error?: string;
  sources?: RagSource[];
  fallbackUsed?: boolean;
  figureCheck?: FigureCheck | null;
}

// A quiet line when every number stands in the cited passages; a plain notice naming the ones that do not. The answer
// itself is always shown.
function Figures({ check }: { check?: FigureCheck | null }) {
  if (!check) return null;
  if (check.status === "found") {
    return (
      <p className="font-mono text-[13px] text-muted mt-3 cursor-help" title={CHECK_TOOLTIPS.figuresFound}>
        Figures found in the cited passages
      </p>
    );
  }
  return (
    <p role="status" className="font-mono text-[13px] text-action border border-action/40 bg-action/10 rounded-md px-3 py-2 mt-3">
      These figures were not found in the cited passages: {check.missing.join(", ")}
    </p>
  );
}

function Sources({ sources, idFor, active }: { sources: RagSource[]; idFor: (n: number) => string; active: number | null }) {
  return (
    <div className="mt-5 border-t border-border pt-4">
      <p className="font-mono text-[13px] text-muted tracking-widest mb-2">
        SOURCE PASSAGES ({sources.length})
      </p>
      <div className="flex flex-col gap-2">
        {sources.map((s) => (
          <details
            key={s.passage}
            id={idFor(s.passage)}
            className={`border rounded-md bg-canvas px-3 py-2 ${active === s.passage ? "border-accent" : "border-border"}`}
          >
            <summary className="font-mono text-sm text-accent cursor-pointer">
              Passage {s.passage}
              <span className="text-muted"> — {s.text.slice(0, 90)}{s.text.length > 90 ? "…" : ""}</span>
            </summary>
            <p className="text-text text-sm leading-relaxed mt-2 whitespace-pre-wrap">{s.text}</p>
          </details>
        ))}
      </div>
    </div>
  );
}

type ChipProps = { sources: RagSource[]; idFor: (n: number) => string; onOpen: (n: number) => void };

// One chip per cited passage. A number with no passage below it is shown, but is not a link.
function Chips({ passages, sources, idFor, onOpen }: { passages: number[] } & ChipProps) {
  return (
    <>
      {passages.map((n) => {
        const look = "inline-block ml-1.5 align-baseline font-mono text-[12px] leading-5 px-1.5 rounded border";
        if (!sources.some((s) => s.passage === n))
          return <span key={n} className={`${look} border-border text-muted`}>Passage {n}</span>;
        return (
          <a
            key={n}
            href={`#${idFor(n)}`}
            data-passage={n}
            onClick={(e) => {
              e.preventDefault();
              onOpen(n);
            }}
            className={`${look} border-accent/40 text-accent hover:bg-accent/10`}
          >
            Passage {n}
          </a>
        );
      })}
    </>
  );
}

function CitedText({ value, ...chips }: { value: Cited } & ChipProps) {
  return (
    <>
      {value.text}
      <Chips passages={value.passages} {...chips} />
    </>
  );
}

// The one bullet style for both document answers and insights.
function Structured({ answer, ...chips }: { answer: RagAnswer } & ChipProps) {
  return (
    <div className="flex flex-col gap-3 text-text text-base leading-relaxed">
      {answer.lead && (
        <p>
          <CitedText value={answer.lead} {...chips} />
        </p>
      )}
      {answer.bullets.length > 0 && (
        <ul className="list-disc pl-5 flex flex-col gap-2">
          {answer.bullets.map((b, i) => (
            <li key={i}>
              {b.label && <strong className="font-semibold">{b.label}: </strong>}
              <CitedText value={b} {...chips} />
            </li>
          ))}
        </ul>
      )}
      {answer.note && (
        <p>
          <CitedText value={answer.note} {...chips} />
        </p>
      )}
    </div>
  );
}

export default function RagResultDisplay({ kind, text, error, sources, fallbackUsed, figureCheck }: RagResultDisplayProps) {
  const uid = useId().replace(/[^a-zA-Z0-9_-]/g, "");
  const [active, setActive] = useState<number | null>(null);

  if (error || !text) {
    return (
      <div className="border border-danger-border bg-danger-bg/30 rounded-lg p-4">
        <p className="font-mono text-sm text-danger mb-1">// ERROR</p>
        <p className="text-danger-soft text-base">{error ?? "No answer returned."}</p>
      </div>
    );
  }

  const list = (sources ?? []).map((s) => ({ ...s, text: showHidden(s.text) }));
  const idFor = (n: number) => `source-${uid}-${n}`;
  const onOpen = (n: number) => {
    setActive(n);
    const el = document.getElementById(idFor(n)) as HTMLDetailsElement | null;
    if (!el) return;
    el.open = true;
    el.scrollIntoView({ behavior: "smooth", block: "nearest" });
  };
  const parsed = parseRagAnswer(showHidden(text));

  return (
    <div className="border border-border rounded-lg p-6 bg-panel">
      <FallbackNotice used={fallbackUsed} />
      <p className="font-mono text-base text-muted mb-4">
        {kind === "insights" ? "// KEY INSIGHTS" : "// ANSWER"}
      </p>
      {parsed ? (
        <Structured answer={parsed} sources={list} idFor={idFor} onOpen={onOpen} />
      ) : (
        // Not the shape asked for: show what the model wrote as ordinary text (never HTML, never an error).
        <MiniMarkdown text={text} className="text-text text-base leading-relaxed" />
      )}
      <Figures check={figureCheck} />
      {list.length > 0 && <Sources sources={list} idFor={idFor} active={active} />}
    </div>
  );
}
