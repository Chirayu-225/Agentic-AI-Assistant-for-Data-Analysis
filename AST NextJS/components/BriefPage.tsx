"use client";

import CleaningNotice from "@/components/CleaningNotice";
import { useCallback, useEffect, useState } from "react";
import { Button, FIELD, Problem, Section, Waiting } from "@/components/BiParts";
import { STATE } from "@/components/BriefsHome";
import DeleteDialog, { DeleteButton } from "@/components/DeleteDialog";
import { useWorkspace, WorkspaceLink } from "@/components/OpenWorkspace";
import { askBi } from "@/lib/askBi";
import { dayWords, momentWords, type Brief, type BriefList } from "@/lib/bi";
import { change, figure } from "@/lib/figures";
import { onTarget } from "@/lib/kpiForm";
import { plainError } from "@/lib/plainError";

/** The text, with a mark on everything that a person wrote. */
export function BriefText({ lines }: { lines: (Pick<Brief["lines"][number], "text"> & Partial<Brief["lines"][number]>)[] }) {
  return (
    <div className="flex flex-col gap-3">
      {lines.map((line, i) => (
        <p key={i} className="text-base text-text break-words">
          {line.text}
          {line.ai && <span className="text-muted text-sm"> ◇ put together by the AI, figures by code</span>}
          {line.typedBy && <span className="text-danger-soft text-sm"> ✎ typed by {line.typedBy}, not computed</span>}
          {line.changedBy && <span className="text-muted text-sm"> ✎ written by {line.changedBy}</span>}
        </p>
      ))}
    </div>
  );
}

export function BriefFacts({ facts }: { facts: Brief["facts"] }) {
  const cell = "px-4 py-2 text-left align-top";
  return (
    <>
      <Section title="FIGURES">
        <div className="overflow-x-auto border border-border rounded-lg bg-panel">
          <table className="w-full text-sm">
            <thead className="font-mono text-[13px] text-muted">
              <tr>
                {["Figure", "This week", "Week before", "Change", "Target", "Next week, expected"].map((t) => (
                  <th key={t} scope="col" className={cell}>{t}</th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {facts.figures.map((f) => {
                const target = onTarget(f.value, f.target, f.better);
                return (
                  <tr key={f.metric}>
                    <th scope="row" className={`${cell} font-normal text-text break-words`}>
                      {f.name}
                      <span className="block text-muted font-mono text-[13px]">{f.feed}</span>
                      {f.problem && <span className="block text-danger-soft">{f.problem}</span>}
                    </th>
                    <td className={`${cell} font-mono text-text`}>{figure(f.value, f.unit)}</td>
                    <td className={`${cell} font-mono text-muted`}>{figure(f.before, f.unit)}</td>
                    <td className={`${cell} font-mono text-text`}>{change(f.before, f.value, f.unit) || "–"}</td>
                    <td className={`${cell} font-mono text-text`}>
                      {f.target === null ? "–" : figure(f.target, f.unit)}
                      {target && <span className={target === "met" ? "text-accent" : "text-danger-soft"}>{target === "met" ? " ✓ met" : " ✕ not met"}</span>}
                    </td>
                    <td className={`${cell} text-muted`}>
                      {f.expected ? `${figure(f.expected.value, f.unit)} (${figure(f.expected.low, f.unit)} to ${figure(f.expected.high, f.unit)})` : f.noForecast || "–"}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </Section>
      {facts.alerts.length > 0 && (
        <Section title="OPEN ALERTS WHEN THIS WAS MADE">
          <ul className="flex flex-col gap-2 text-base text-text list-disc pl-5">
            {facts.alerts.map((a, i) => <li key={i} className="break-words">{a.sentence}</li>)}
            {facts.moreAlerts > 0 && <li>And {facts.moreAlerts} more.</li>}
          </ul>
        </Section>
      )}
      {(facts.remarks.length > 0 || facts.leftOut.length > 0 || (facts.cleaning ?? []).length > 0) && (
        <Section title="ABOUT THE DATA">
          <CleaningNotice found={facts.cleaning} />
          <ul className="flex flex-col gap-2 text-base text-text list-disc pl-5">
            {facts.remarks.map((r, i) => <li key={i} className="break-words">{r.metric}: {r.text}</li>)}
            {facts.leftOut.map((l) => <li key={l.feed} className="break-words">{l.feed} is left out: {l.completeTo ? `its data ends on ${dayWords(l.completeTo)}` : "it has no file"}.</li>)}
          </ul>
        </Section>
      )}
    </>
  );
}

export default function BriefPage({ id }: { id: string }) {
  const { mayChange } = useWorkspace();
  const [brief, setBrief] = useState<Brief | null>(null);
  const [mayDownload, setMayDownload] = useState(false);
  const [draft, setDraft] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [making, setMaking] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [gone, setGone] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  const read = useCallback(async () => {
    try {
      const [b, all] = await Promise.all([askBi<{ brief: Brief }>(`briefs/${id}`), askBi<BriefList>("briefs")]);
      setBrief(b.brief);
      setMayDownload(all.mayDownload);
    } catch (err) {
      setProblem(plainError(err));
    }
  }, [id]);
  useEffect(() => void read(), [read]);

  async function send(path: string, method: "POST" | "PATCH", body: object, then: (r: { brief: Brief }) => void) {
    setBusy(true);
    setProblem(null);
    try {
      then(await askBi<{ brief: Brief }>(path, method, body));
    } catch (err) {
      setProblem(plainError(err));
      void read(); // it may have been changed or decided by somebody else, or its data has changed
    } finally {
      setBusy(false);
    }
  }
  const decide = (approve: boolean) => send(`briefs/${id}/decide`, "POST", { seen: brief!.seen, approve }, (r) => setBrief(r.brief));
  const [note, setNote] = useState("");
  const write = () => send(`briefs/${id}/write`, "POST", {}, (r) => (setBrief(r.brief), setNote((r as { note?: string }).note ?? "")));
  const again = () => send(`briefs/${id}/again`, "POST", { without: brief!.facts.leftOut.length > 0 }, () => setMaking(true));
  async function download() {
    const { saveBriefPdf } = await import("@/lib/briefPdf");
    saveBriefPdf(brief!);
  }

  return (
    <div className="flex flex-col gap-8">
      <WorkspaceLink href="/briefs" className="font-mono text-sm text-accent hover:underline self-start">← All briefs</WorkspaceLink>
      <Problem>{problem}</Problem>
      {gone && <p role="status" className="text-base text-text">The brief is deleted.</p>}
      {!brief && !problem && !gone && <Waiting>Opening...</Waiting>}
      {brief && (
        <>
          <div className="flex flex-col gap-2">
            <h1 className="text-2xl text-text">Weekly brief, {brief.name}</h1>
            <p className="text-base text-text">
              {STATE[brief.state]}
              {brief.decidedAt && ` on ${momentWords(brief.decidedAt)}${brief.decidedBy ? ` by ${brief.decidedBy}` : ""}`}
              <span className="text-muted"> · revision {brief.revision}{brief.state === "draft" && `, ends on ${dayWords(brief.endsAt)} if nobody approves it`}</span>
            </p>
            {!brief.current && <p role="note" className="text-base text-danger-soft">⚠ The data, a definition or a target has changed since this draft was made. It cannot be approved. Make a new draft.</p>}
            {making && (
              <p role="status" className="text-base text-text">
                A new draft is being made. It appears in{" "}
                <WorkspaceLink href="/briefs" className="text-accent hover:underline">the list of briefs</WorkspaceLink>.
              </p>
            )}
          </div>
          {draft === null ? (
            <Section title="TEXT" aside={mayChange && brief.state === "draft" && <Button onClick={() => setDraft(brief.lines.map((l) => l.text).join("\n\n"))}>Change the text</Button>}>
              <BriefText lines={brief.lines} />
              {note && <p role="status" className="text-sm text-muted">{note}</p>}
              {mayChange && brief.state === "draft" && (
                <Button disabled={busy || brief.callsLeft < 1} onClick={() => void write()} className="self-start">
                  {busy ? "Writing..." : brief.lines.some((l) => l.ai) ? "Let the AI write the summary again" : "Let the AI write a summary"} ({brief.callsLeft} left)
                </Button>
              )}
            </Section>
          ) : (
            <Section title="TEXT">
              <p className="text-sm text-muted">One paragraph on each line. A paragraph that you change and that holds a figure is marked “typed by you, not computed”.</p>
              <textarea aria-label="The text of the brief" value={draft} onChange={(e) => setDraft(e.target.value)} rows={14} className={`${FIELD} w-full`} />
              <div className="flex gap-3">
                <Button disabled={busy} onClick={() => void send(`briefs/${id}`, "PATCH", { seen: brief.seen, lines: draft.split("\n").filter((l) => l.trim()) }, (r) => (setBrief(r.brief), setDraft(null)))}>Save</Button>
                <Button disabled={busy} onClick={() => setDraft(null)}>Cancel</Button>
              </div>
            </Section>
          )}
          <BriefFacts facts={brief.facts} />
          {draft === null && (
            <div className="flex flex-wrap gap-3 border-t border-border pt-6">
              {mayChange && brief.state === "draft" && (
                <>
                  <Button disabled={busy || !brief.current} onClick={() => void decide(true)}>✓ Approve</Button>
                  <Button danger disabled={busy} onClick={() => void decide(false)}>✕ Reject</Button>
                </>
              )}
              {mayChange && brief.state !== "replaced" && <Button disabled={busy || making} onClick={() => void again()}>{brief.state === "approved" ? "Make a correction" : "Make a new draft"}</Button>}
              {mayDownload && <Button onClick={() => void download()}>Download as PDF</Button>}
              {mayChange && <DeleteButton name={`the brief for the ${brief.name}`} onClick={() => setDeleting(true)} />}
            </div>
          )}
        </>
      )}
      {deleting && brief && <DeleteDialog item={{ kind: "briefs", id, name: `the brief for the ${brief.name}` }} onClose={() => setDeleting(false)} onDeleted={() => (setDeleting(false), setBrief(null), setGone(true))} />}
    </div>
  );
}
