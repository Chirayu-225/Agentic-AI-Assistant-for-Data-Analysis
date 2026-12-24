"use client";

import CleaningNotice from "@/components/CleaningNotice";
import { useWorkspace, WorkspaceLink } from "@/components/OpenWorkspace";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import AutoAnalyzeReport from "@/components/AutoAnalyzeReport";
import FallbackNotice from "@/components/FallbackNotice";
import type { UploadedFile } from "@/components/FileUpload";
import { BriefText } from "@/components/BriefPage";
import { StatusLabel } from "@/components/HistoryList";
import { InvestigationFacts } from "@/components/Investigate";
import JoinResult from "@/components/JoinResult";
import MiniMarkdown from "@/components/MiniMarkdown";
import { useOpenFile } from "@/components/OpenFile";
import PinTo from "@/components/PinTo";
import RagResultDisplay from "@/components/RagResultDisplay";
import ResultDisplay from "@/components/ResultDisplay";
import { WhyFacts } from "@/components/WhyPanel";
import type { Explanation, Investigation } from "@/lib/bi";
import { plainError } from "@/lib/plainError";
import type {
  AnalyzeResponse,
  AutoAnalyzeResponse,
  FollowUpQaPair,
  FollowUpResponse,
  MultiTableQueryResponse,
  RagQueryResponse,
  RagInsightsResponse,
  SavedDocument,
  SavedItemResponse,
  SavedItemRow,
  SavedSource,
} from "@/lib/pythonClient";
import { ask } from "@/lib/ask";
import { inWorkspace } from "@/lib/workspaceAddress";

const day = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", year: "numeric" });

const isDocument = (item: SavedItemRow) => item.kind === "document_question" || item.kind === "document_insights";

/** "Saved 20 Dec 2026, version 2"; with several datasets, the version of each; for a document, its name. */
export function savedLabel(item: SavedItemRow, sources: SavedSource[], document?: SavedDocument): string {
  const on = `Saved ${day.format(new Date(item.savedAt))}`;
  if (document) return `${on} · ${document.name}`;
  return sources.length === 1 ? `${on}, version ${sources[0].versionNo}` : `${on} · ${sources.map((s) => `${s.name} version ${s.versionNo}`).join(", ")}`;
}

/** Says that the data is on another version now, and offers to ask again. Renders nothing while it is the same. */
export function VersionChanged({ sources, again, onAgain }: { sources: SavedSource[]; again: string; onAgain: () => void }) {
  const changed = sources.filter((s) => s.changed);
  if (changed.length === 0) return null;
  return (
    <div role="status" className="border border-warn-border bg-warn-bg/20 rounded-lg p-4 flex flex-col items-start gap-3">
      <div className="text-text text-base">
        {changed.map((s) => (
          <p key={s.id}>
            {s.name} has changed since: it is on version {s.currentVersionNo} now, and this was computed from version {s.versionNo}.
          </p>
        ))}
      </div>
      <button type="button" onClick={onAgain} className="px-4 py-2 rounded-md border border-accent/60 text-accent font-mono text-sm">
        {again}
      </button>
    </div>
  );
}

/** Says that the document was indexed again since the answer, or cannot be asked now, and offers to ask again. */
export function DocumentChanged({ document, onAgain }: { document?: SavedDocument; onAgain: () => void }) {
  if (!document?.changed) return null;
  return (
    <div role="status" className="border border-warn-border bg-warn-bg/20 rounded-lg p-4 flex flex-col items-start gap-3">
      <p className="text-text text-base">
        {document.ready
          ? `${document.name} was indexed again since this answer, so its passages may be different now.`
          : `${document.name} cannot be asked about right now: its last indexing did not finish. Open it to index it again.`}
      </p>
      <button type="button" onClick={onAgain} className="px-4 py-2 rounded-md border border-accent/60 text-accent font-mono text-sm">
        {document.ready ? "Ask again on the current index" : "Open the document"}
      </button>
    </div>
  );
}

/** What was saved, shown by the same components that showed it the first time. */
export function SavedAnswer({
  data,
  onAnalyze,
  onAddToJoin,
}: {
  data: SavedItemResponse;
  onAnalyze: (file: UploadedFile) => void;
  onAddToJoin: (file: UploadedFile) => void;
}) {
  const { item, sources = [], redosUsed } = data;
  const response = data.response && { ...data.response, cleaningSince: data.cleaningSince };
  if (!item || !response) return null;
  if (item.kind === "auto_analyze") {
    const report = response as unknown as AutoAnalyzeResponse & { followUps?: FollowUpQaPair[] };
    const [source] = sources;
    return (
      <AutoAnalyzeReport
        report={report}
        fileUrl={source?.url ?? ""}
        filename={source?.name ?? report.filename ?? ""}
        saved={{ reportId: item.id, followUps: report.followUps ?? [], redosUsed: redosUsed ?? {}, closed: !source || source.changed }}
      />
    );
  }
  if (isDocument(item)) {
    const answer = response as unknown as RagQueryResponse & RagInsightsResponse;
    return (
      <div className="flex flex-col gap-3">
        <p className="font-mono text-[13px] text-muted">
          <span className="text-xs tracking-widest border border-border rounded px-1 py-px mr-2">BETA</span>
          Answers about documents are not cross-checked.
        </p>
        <RagResultDisplay
          kind={item.kind === "document_insights" ? "insights" : "answer"}
          text={item.kind === "document_insights" ? answer.insights : answer.answer}
          sources={answer.sources}
          fallbackUsed={answer.llmFallbackUsed}
          figureCheck={answer.figureCheck}
        />
      </div>
    );
  }
  if (item.kind === "join") {
    return <JoinResult result={response as unknown as MultiTableQueryResponse} onAnalyze={onAnalyze} onAddToJoin={onAddToJoin} beta />;
  }
  if (item.kind === "follow_up") {
    const answer = response as unknown as FollowUpResponse & { reportId?: string };
    return (
      <div className="border border-border rounded-lg p-6 bg-panel">
        <FallbackNotice used={answer.llmFallbackUsed} />
        <MiniMarkdown text={answer.answer ?? ""} className="text-text text-base leading-relaxed" />
        <CleaningNotice found={answer.cleaning} since={answer.cleaningSince} />
        {answer.reportId && (
          <WorkspaceLink href={`/history/result/${answer.reportId}`} className="inline-block mt-4 font-mono text-sm text-accent hover:underline">
            Open the Auto-Analyze report it was asked about
          </WorkspaceLink>
        )}
      </div>
    );
  }
  if (item.kind === "outside_calculation") {
    const { program, notes = [], ...result } = response as unknown as AnalyzeResponse & { program?: string; notes?: string[] };
    return (
      <div className="flex flex-col gap-4">
        <div className="border border-border rounded-lg bg-panel p-5 text-text text-base">
          <p>Asked by an AI program outside of this app: {program || "without a name"}. It got the figures below.</p>
          {notes.map((n) => (
            <p key={n} className="text-muted mt-2">
              {n}
            </p>
          ))}
        </div>
        <ResultDisplay result={result} />
      </div>
    );
  }
  if (item.kind === "explanation") {
    const { lines, why } = response as unknown as Explanation;
    return (
      <div className="border border-border rounded-lg p-6 bg-panel flex flex-col gap-6">
        <BriefText lines={lines} />
        <WhyFacts why={why} />
      </div>
    );
  }
  if (item.kind === "investigation") {
    return (
      <div className="border border-border rounded-lg p-6 bg-panel">
        <InvestigationFacts found={response as unknown as Investigation} />
      </div>
    );
  }
  return <ResultDisplay result={response as unknown as AnalyzeResponse} />;
}

export default function SavedItem({ type, id }: { type: "answer" | "result"; id: string }) {
  const router = useRouter();
  const workspace = useWorkspace();
  const { open } = useOpenFile();
  const [data, setData] = useState<SavedItemResponse | null>(null);
  const [problem, setProblem] = useState<string | null>(null);

  useEffect(() => {
    let stale = false;
    (async () => {
      try {
        const res = await ask(`/api/${type === "answer" ? "history" : "results"}/${id}`, { cache: "no-store" });
        const body = (await res.json()) as SavedItemResponse;
        if (stale) return;
        if (!res.ok || !body.success || !body.item) throw new Error(body.error ?? "This saved answer could not be opened. Please try again.");
        setData(body);
      } catch (err) {
        if (!stale) setProblem(plainError(err));
      }
    })();
    return () => {
      stale = true;
    };
  }, [type, id]);

  const item = data?.item;
  const sources = data?.sources ?? [];

  function askAgain() {
    if (item && data?.document) {
      const d = data.document;
      const question = item.kind === "document_question" ? data.question : undefined;
      open({ to: "document", file: { url: d.url, filename: d.name, documentId: d.id }, question });
      router.push(inWorkspace(workspace.id, "/"));
      return;
    }
    if (!item || sources.length === 0) return;
    if (item.kind === "join") {
      open({ to: "join", files: sources.map((s) => ({ url: s.url, filename: s.name, alias: s.alias })), question: data?.question ?? "" });
    } else {
      const question = item.kind === "auto_analyze" || item.kind === "outside_calculation" ? undefined : data?.question;
      open({ to: "analysis", file: { url: sources[0].url, filename: sources[0].name }, question });
    }
    router.push(inWorkspace(workspace.id, "/"));
  }

  return (
    <div className="flex flex-col gap-4">
      <WorkspaceLink href="/history" className="self-start font-mono text-sm text-muted hover:text-accent">
        ← Back to the list
      </WorkspaceLink>
      {problem && (
        <p role="alert" className="border border-danger-border bg-danger-bg/30 rounded-lg p-4 text-danger-soft text-base">
          {problem}
        </p>
      )}
      {!data && !problem && <p className="font-mono text-base text-accent animate-pulse">▸ Opening...</p>}
      {data && item && (
        <>
          <div className="border border-border rounded-lg bg-panel p-5">
            <p className="text-text text-lg break-words">
              {item.kind === "follow_up" && <span className="text-muted">Follow-up: </span>}
              {data.question ?? item.title}
            </p>
            <p className="font-mono text-sm text-muted mt-2">
              {savedLabel(item, sources, data.document)}
              {sources.length === 1 && ` · ${sources[0].name}`}
            </p>
            <p className="mt-2">
              <StatusLabel item={item} />
            </p>
            {item.kind !== "auto_analyze" && (
              <div className="flex flex-wrap gap-3 mt-4">
                <PinTo what={type} id={id} />
                {workspace.mayChange && !!(data.response as { plan?: unknown })?.plan && (
                  <WorkspaceLink href={`/metrics?from=${id}`} className="px-4 py-2 rounded-md border border-border bg-canvas font-mono text-sm text-accent hover:bg-border self-start">
                    Turn into a metric
                  </WorkspaceLink>
                )}
              </div>
            )}
          </div>
          <DocumentChanged document={data.document} onAgain={askAgain} />
          {item.kind !== "explanation" && item.kind !== "investigation" && (
          <VersionChanged
            sources={sources}
            again={
              item.kind === "auto_analyze"
                ? "Open the dataset to run Auto-Analyze again"
                : item.kind === "outside_calculation"
                  ? "Open the dataset"
                  : "Ask again on the current version"
            }
            onAgain={askAgain}
          />
          )}
          <SavedAnswer
            data={data}
            onAnalyze={(file) => {
              open({ to: "analysis", file });
              router.push(inWorkspace(workspace.id, "/"));
            }}
            onAddToJoin={(file) => {
              open({ to: "join", files: [file] });
              router.push(inWorkspace(workspace.id, "/"));
            }}
          />
        </>
      )}
    </div>
  );
}
