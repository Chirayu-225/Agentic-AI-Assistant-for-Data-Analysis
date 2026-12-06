"use client";

import type { RagSource } from "@/lib/pythonClient";
import MiniMarkdown from "@/components/MiniMarkdown";
import FallbackNotice from "@/components/FallbackNotice";

interface RagResultDisplayProps {
  kind: "answer" | "insights";
  text?: string;
  error?: string;
  sources?: RagSource[];
  fallbackUsed?: boolean;
}

function Sources({ sources }: { sources: RagSource[] }) {
  return (
    <div className="mt-5 border-t border-border pt-4">
      <p className="font-mono text-[13px] text-muted tracking-widest mb-2">
        SOURCE PASSAGES ({sources.length})
      </p>
      <div className="flex flex-col gap-2">
        {sources.map((s) => (
          <details key={s.passage} className="border border-border rounded-md bg-canvas px-3 py-2">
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

// Insights come back formatted as "1• finding → implication" per line,
// per rag_engine.py's build_insight_extraction_prompt — parse and style
// that structure instead of dumping it as a flat paragraph. Same
// indigo/amber split as AutoAnalyzeReport.tsx's finding/action cards,
// for one consistent visual language across both insight-generating
// features rather than two different treatments for the same pattern.
function InsightLines({ text }: { text: string }) {
  const lines = text.split("\n").map((l) => l.trim()).filter(Boolean);

  return (
    <div className="flex flex-col gap-3">
      {lines.map((line, i) => {
        const match = line.match(/^(\d+)[•.\-:]\s*(.*)/);
        if (!match) {
          return (
            <p key={i} className="text-text text-base leading-relaxed">
              {line}
            </p>
          );
        }
        const [, rank, body] = match;
        const arrowIndex = body.indexOf("→");
        const finding = arrowIndex === -1 ? body : body.slice(0, arrowIndex).trim();
        const implication = arrowIndex === -1 ? null : body.slice(arrowIndex + 1).trim();

        return (
          <div
            key={i}
            className="flex gap-3 items-start border-l-2 border-finding/40 pl-3 border-b border-b-border/50 pb-3"
          >
            <span className="font-mono text-accent font-bold text-base shrink-0">{rank}</span>
            <div>
              <span className="text-finding text-base leading-relaxed">{finding}</span>
              {implication && (
                <p className="font-mono text-sm text-action mt-1">→ {implication}</p>
              )}
            </div>
          </div>
        );
      })}
    </div>
  );
}

export default function RagResultDisplay({ kind, text, error, sources, fallbackUsed }: RagResultDisplayProps) {
  if (error || !text) {
    return (
      <div className="border border-danger-border bg-danger-bg/30 rounded-lg p-4">
        <p className="font-mono text-sm text-danger mb-1">// ERROR</p>
        <p className="text-danger-soft text-base">{error ?? "No answer returned."}</p>
      </div>
    );
  }

  return (
    <div className="border border-border rounded-lg p-6 bg-panel">
      <FallbackNotice used={fallbackUsed} />
      <p className="font-mono text-base text-muted mb-4">
        {kind === "insights" ? "// KEY INSIGHTS" : "// ANSWER"}
      </p>
      {kind === "insights" ? (
        <InsightLines text={text} />
      ) : (
        <MiniMarkdown text={text} className="text-text text-base leading-relaxed" />
      )}
      {kind === "answer" && sources && sources.length > 0 && <Sources sources={sources} />}
    </div>
  );
}
