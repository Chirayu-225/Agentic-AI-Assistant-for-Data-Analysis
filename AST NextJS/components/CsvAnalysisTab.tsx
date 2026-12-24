"use client";

import CleaningNotice from "@/components/CleaningNotice";
import CleaningReview from "@/components/CleaningReview";
import { useEffect, useState } from "react";
import { UploadedFile } from "@/components/FileUpload";
import QueryPanel from "@/components/QueryPanel";
import ResultDisplay from "@/components/ResultDisplay";
import InfoCards from "@/components/InfoCards";
import SystemCapabilities from "@/components/SystemCapabilities";
import DatasetProfile from "@/components/DatasetProfile";
import SaveNote from "@/components/SaveNote";
import NewerData from "@/components/NewerData";
import VersionNotice from "@/components/VersionNotice";
import CleaningReport, { type AgentBlanks, type LiveStats } from "@/components/CleaningReport";
import CleaningAgentReport, { type FillChoice, type ScaleChoice } from "@/components/CleaningAgentReport";
import AutoAnalyzeReport from "@/components/AutoAnalyzeReport";
import LongJobProgress, { LongJobTrouble } from "@/components/LongJobProgress";
import AuditDashboard from "@/components/AuditDashboard";
import type {
  AnalyzeResponse,
  ProfileResponse,
  CleanResponse,
  CleanAgentResponse,
  FillMissingResponse,
  ScaleFixResponse,
  AutoAnalyzeResponse,
  DataCheckCard,
  JobStatus,
} from "@/lib/pythonClient";
import { formatNoteItems } from "@/lib/formatNotes";
import SentToAi from "@/components/SentToAi";
import { plainError } from "@/lib/plainError";
import { useLongJob } from "@/lib/useLongJob";
import { ask } from "@/lib/ask";

const STEPS = [
  { number: "01", label: "INGEST", description: "Upload a file, or connect Google Drive, PostgreSQL or MySQL, in the sidebar" },
  { number: "02", label: "QUERY", description: "Enter a natural language analytical question" },
  { number: "03", label: "VERIFY", description: "Spreadsheet calculations show the SQL or code that ran. Documents and Join Datasets are beta and not cross-checked" },
];

const EXAMPLE_QUERIES = [
  "What are the top 5 rows by sales?",
  "Show correlation between price and volume",
  "Find all rows where revenue > 1000",
  "Group by category and sum profit",
  "What columns have null values?",
  "Calculate mean and std of numeric cols",
];

type PipelineStage = "idle" | "profiling" | "awaiting-clean-consent" | "cleaning" | "ready";

// The agent's fills, per column, for the cleaning report (see AgentBlanks there).
function agentBlanks(r: CleanAgentResponse | null): AgentBlanks | null {
  if (!r?.success || !r.missingAfter) return null;
  const filled: AgentBlanks["filled"] = {};
  for (const f of r.fill?.filled ?? []) {
    const how =
      f.method === "inferred"
        ? `from rows with the same ${f.from ?? "key"}`
        : f.method === "derived"
          ? "by exact arithmetic"
          : f.method === "median"
            ? "with the column median"
            : `with "${String(f.value)}"`;
    const prev = filled[f.column];
    filled[f.column] = { count: (prev?.count ?? 0) + f.count, how: prev ? `${prev.how}; ${how}` : how };
  }
  return { missingNow: r.missingAfter, filled };
}

function FinishedBefore({ what, at }: { what: string; at: string | null }) {
  if (!at) return null;
  return <p className="font-mono text-sm text-muted">{what} finished on {new Date(at).toLocaleString()}. This is its result.</p>;
}

export default function CsvAnalysisTab({ file }: { file: UploadedFile | null }) {
  const [stage, setStage] = useState<PipelineStage>("idle");
  const [reviewing, setReviewing] = useState(false); // the cards about the cleaning are open
  const [profile, setProfile] = useState<ProfileResponse | null>(null);
  const [cleaning, setCleaning] = useState<CleanResponse | null>(null);
  const agent = useLongJob<CleanAgentResponse>(file, "/api/clean/agent");
  const analysis = useLongJob<AutoAnalyzeResponse>(file, "/api/auto-analyze");
  const agentReport = agent.report;
  const [fillChoices, setFillChoices] = useState<Record<string, FillChoice>>({});
  const [scaleChoices, setScaleChoices] = useState<Record<string, ScaleChoice>>({});
  // The scorecard's "after" numbers once the user removes duplicate rows or fills blanks (null = nothing changed yet).
  const [live, setLive] = useState<LiveStats | null>(null);
  const [result, setResult] = useState<AnalyzeResponse | null>(null);
  const [asked, setAsked] = useState(""); // the question that the result is about
  const [querying, setQuerying] = useState(false);
  const [dataCheckCards, setDataCheckCards] = useState<DataCheckCard[] | null>(null);
  const [dataCheckColumns, setDataCheckColumns] = useState<Record<string, unknown>[] | null>(null);

  // Runs the profile step automatically on upload (it's read-only —
  // nothing about the user's data changes), then STOPS and waits for
  // explicit consent before the clean step, which rewrites values
  // (fills nulls, reparses types, etc.) — see handleConfirmClean below.
  // The cleaning AGENT is a separate, further opt-in on top of this —
  // see CleaningAgentReport / handleRunAgent.
  useEffect(() => {
    if (!file) {
      setStage("idle");
      setProfile(null);
      setCleaning(null);
      setFillChoices({});
      setScaleChoices({});
      setLive(null);
      setResult(null);
      setDataCheckCards(null);
      setDataCheckColumns(null);
      return;
    }

    let cancelled = false;

    async function runProfile() {
      setStage("profiling");
      setProfile(null);
      setCleaning(null);
      setFillChoices({});
      setScaleChoices({});
      setLive(null);
      setResult(null);
      setDataCheckCards(null);
      setDataCheckColumns(null);

      try {
        const profileRes = await ask("/api/profile", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ fileUrl: file!.url, filename: file!.filename }),
        });
        const profileData = (await profileRes.json()) as ProfileResponse;
        if (cancelled) return;
        setProfile(profileData);
        // A dataset that was cleaned before opens on its current version: there is nothing to review first.
        setStage(profileData.success && !profileData.dataset ? "awaiting-clean-consent" : "ready");
      } catch (err) {
        if (cancelled) return;
        setProfile({ success: false, error: plainError(err) });
        setStage("ready");
      }
    }

    runProfile();
    return () => {
      cancelled = true;
    };
  }, [file]);

  // After choices about the cleaning, the table is another one: its profile is read again, and answers from before leave the page.
  async function reloadProfile() {
    if (!file) return;
    try {
      const res = await ask("/api/profile", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ fileUrl: file.url, filename: file.filename }) });
      setProfile((await res.json()) as ProfileResponse);
    } catch (err) {
      setProfile({ success: false, error: plainError(err) });
    }
    setCleaning(null);
    setFillChoices({});
    setScaleChoices({});
    setLive(null);
    setResult(null);
    setStage("ready");
  }

  // What was started for this file before: it may still run, or have finished while the page was closed.
  const { found: agentFound } = agent;
  const { found: analysisFound } = analysis;
  useEffect(() => {
    if (!file) return;
    let cancelled = false;
    (async () => {
      try {
        const res = await ask("/api/jobs/latest", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ fileUrl: file.url, filename: file.filename }),
        });
        const { jobs } = (await res.json()) as { jobs?: { clean_agent?: JobStatus; auto_analyze?: JobStatus } };
        if (cancelled) return;
        agentFound(jobs?.clean_agent);
        analysisFound(jobs?.auto_analyze);
      } catch {
        // Then the page offers to run them, and a job that runs already is not started a second time.
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [file, agentFound, analysisFound]);

  // One non-blocking fetch of the data-check cards when the pipeline reaches
  // "ready". Purely advisory: any failure just means no note is shown.
  useEffect(() => {
    if (!file || stage !== "ready") return;
    let cancelled = false;
    (async () => {
      try {
        const res = await ask("/api/data-checks", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ fileUrl: file.url, filename: file.filename }),
        });
        const data = await res.json();
        if (cancelled) return;
        const ok = data && data.success === true && Array.isArray(data.cards);
        setDataCheckCards(ok ? data.cards : null);
        setDataCheckColumns(ok && Array.isArray(data.columns) ? data.columns : null);
      } catch {
        if (!cancelled) {
          setDataCheckCards(null);
          setDataCheckColumns(null);
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [stage, file]);

  async function handleConfirmClean() {
    if (!file) return;
    setStage("cleaning");
    try {
      const cleanRes = await ask("/api/clean", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ fileUrl: file.url, filename: file.filename }),
      });
      const cleanData = (await cleanRes.json()) as CleanResponse;
      setCleaning(cleanData);
    } catch (err) {
      setCleaning({ success: false, error: plainError(err) });
    } finally {
      setStage("ready");
    }
  }

  function handleSkipClean() {
    setStage("ready");
  }

  // Records one user choice's effect on the table: the new row / null counts and a plain-language line about it.
  function applyLive(
    after: { rows: number; nullValues: number } | undefined,
    describe: (rowsDelta: number, nullsDelta: number) => string,
    fill?: FillMissingResponse,
  ) {
    if (!after) return;
    setLive((prev) => {
      const baseRows = prev?.rows ?? cleaning?.after?.rows ?? after.rows;
      const baseNulls = prev?.nullValues ?? cleaning?.after?.nullValues ?? after.nullValues;
      const line = describe(after.rows - baseRows, after.nullValues - baseNulls);
      return {
        rows: after.rows,
        nullValues: after.nullValues,
        events: [...(prev?.events ?? []), line],
        missingNow: fill?.missingAfter ?? prev?.missingNow,
        filled: [...(prev?.filled ?? []), ...(fill?.filled ?? [])],
      };
    });
  }

  function signed(n: number) {
    return (n < 0 ? "−" : "+") + Math.abs(n).toLocaleString();
  }

  function handleRunAgent() {
    setLive(null); // the agent rebuilds the working table, so the earlier choices no longer apply
    setFillChoices({});
    setScaleChoices({});
    agent.run();
  }

  // The user's answer to one of the agent's questions: fill that column's blanks with "Unknown", or leave them empty.
  async function handleFillChoice(column: string, choice: "unknown" | "empty") {
    if (!file) return;
    if (choice === "empty") {
      setFillChoices((prev) => ({ ...prev, [column]: "empty" }));
      return;
    }
    setFillChoices((prev) => ({ ...prev, [column]: "working" }));
    try {
      const res = await ask("/api/clean/fill", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          fileUrl: file.url,
          filename: file.filename,
          unknownColumns: [column],
        }),
      });
      const data = (await res.json()) as FillMissingResponse;
      setFillChoices((prev) => ({ ...prev, [column]: data.success ? "unknown" : "failed" }));
      if (data.success) {
        applyLive(data.after, (_r, n) => `Filled the blanks in '${column}' with "Unknown": null values ${signed(data.before ? data.after!.nullValues - data.before.nullValues : n)}`, data);
      }
    } catch {
      setFillChoices((prev) => ({ ...prev, [column]: "failed" }));
    }
  }

  // The user's answer to the x1000 question: divide those values by 1000, or keep them as they are.
  async function handleScaleChoice(column: string, choice: "fix" | "keep") {
    if (!file) return;
    if (choice === "keep") {
      setScaleChoices((prev) => ({ ...prev, [column]: "kept" }));
      return;
    }
    setScaleChoices((prev) => ({ ...prev, [column]: "working" }));
    try {
      const res = await ask("/api/clean/scale", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          fileUrl: file.url,
          filename: file.filename,
          columns: [column],
        }),
      });
      const data = (await res.json()) as ScaleFixResponse;
      setScaleChoices((prev) => ({ ...prev, [column]: data.success ? "fixed" : "failed" }));
      if (data.success && data.changed) {
        applyLive(data.after, () => `Divided ${data.changed!.toLocaleString()} values in '${column}' by 1000 (they looked 1000× too large)`);
      }
    } catch {
      setScaleChoices((prev) => ({ ...prev, [column]: "failed" }));
    }
  }

  async function handleQuery(query: string, withoutRules = false) {
    if (!file) return;
    setAsked(query);
    setQuerying(true);
    setResult(null);

    try {
      const res = await ask("/api/analyze", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          fileUrl: file.url,
          filename: file.filename,
          query,
          withoutRules,
        }),
      });
      const data = (await res.json()) as AnalyzeResponse;
      setResult(data);
    } catch (err) {
      setResult({
        success: false,
        resultType: "error",
        resultData: null,
        error: plainError(err),
      });
    } finally {
      setQuerying(false);
    }
  }


  return (
    <div className="flex flex-col gap-6">
      <InfoCards steps={STEPS} />

      {!file && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          <SystemCapabilities />
          <div className="border border-border rounded-lg bg-panel p-5">
            <p className="font-mono text-sm text-accent tracking-widest mb-4">// QUERY EXAMPLES</p>
            <div className="flex flex-col gap-2">
              {EXAMPLE_QUERIES.map((ex) => (
                <p key={ex} className="font-mono text-sm text-accent/80">&gt; {ex}</p>
              ))}
            </div>
          </div>
        </div>
      )}

      {file && (
        <>
          {stage === "profiling" && (
            <p className="font-mono text-base text-accent animate-pulse">
              ▸ Profiling dataset...
            </p>
          )}
          {profile?.dataset && <VersionNotice filename={file.filename} facts={profile.dataset} />}
          {profile && <CleaningNotice found={profile.cleaning} />}
          {profile?.success && profile.datasetId && !reviewing && (
            <div>
              <button onClick={() => setReviewing(true)} className="px-4 py-2 rounded-md border border-border font-mono text-base text-accent">
                Look at the cleaning
              </button>
            </div>
          )}
          {profile?.success && profile.datasetId && reviewing && <CleaningReview key={profile.datasetId} datasetId={profile.datasetId} onApplied={() => void reloadProfile()} />}
          {profile && <DatasetProfile profile={profile} />}
          {profile && <NewerData key={file.url} fileUrl={file.url} filename={file.filename} />}
          {profile?.success && <SentToAi item={{ fileUrl: file.url, filename: file.filename }} version={stage} />}

          {/* The ask, explicitly — rule-based cleaning rewrites values
              (fills nulls, reparses currency/dates/etc.), so it doesn't
              run until the user says so. */}
          {stage === "awaiting-clean-consent" && (
            <div className="border border-accent/40 rounded-lg bg-panel p-5">
              <p className="font-mono text-base text-text mb-1">
                Rule-based cleaning always runs before your questions. Review what it changes first?
              </p>
              <p className="font-mono text-sm text-muted mb-4">
                Deterministic, rule-based cleaning: normalizes column names and parses
                currency, percentages and dates. This step leaves missing values blank.
                This cleaning is applied to your questions either way: Review shows you a report of
                exactly what it changed, and Skip goes straight to your questions.
              </p>
              <div className="flex gap-3">
                <button
                  onClick={handleConfirmClean}
                  className="px-4 py-2 rounded-md bg-accent text-canvas font-mono text-base font-semibold"
                >
                  Review cleaning
                </button>
                <button
                  onClick={handleSkipClean}
                  className="px-4 py-2 rounded-md border border-border font-mono text-base text-muted"
                >
                  Skip the review
                </button>
              </div>
            </div>
          )}
          {stage === "cleaning" && (
            <p className="font-mono text-base text-accent animate-pulse">
              ▸ Running cleaning engine...
            </p>
          )}
          {cleaning && <CleaningReport report={cleaning} live={live} agent={agentBlanks(agentReport)} />}

          {/* Gated on reaching "ready" (post clean/skip decision), NOT on
              nulls remaining — the agent looks for general data quality
              defects (inconsistent categories, outliers, meaningful
              nulls) independent of whether any nulls are actually left,
              so it's still worth offering on a dataset with zero nulls. */}
          {stage === "ready" && agent.state === "idle" && (
            <div className="border border-accent/40 rounded-lg bg-panel p-5">
              <p className="font-mono text-base text-text mb-1">
                Let the model audit this dataset for defects rule-based cleaning can&apos;t catch.
              </p>
              <p className="font-mono text-sm text-muted mb-4">
                The data quality agent looks for things pattern-matching structurally
                can&apos;t — inconsistent category spellings (&quot;USA&quot; / &quot;U.S.&quot;),
                implausible-but-not-malformed values, and meaningful missing values — then
                proposes and applies fixes. It also fills the blanks your own file proves
                (for example from other rows of the same customer) and asks you what to do
                with the rest. This calls the LLM and may take longer than the instant
                rule-based pass above.
              </p>
              <button
                onClick={handleRunAgent}
                className="px-4 py-2 rounded-md bg-accent text-canvas font-mono text-base font-semibold"
              >
                Run Data Quality Agent
              </button>
            </div>
          )}
          {agent.trouble && <LongJobTrouble trouble={agent.trouble} onRun={handleRunAgent} />}
          {agent.state === "running" && <LongJobProgress title="The Data Quality Agent" progress={agent.progress} onCancel={agent.cancel} />}
          <FinishedBefore what="The Data Quality Agent" at={agent.finishedAt} />
          {agentReport && (
            <CleaningAgentReport
              report={agentReport}
              choices={fillChoices}
              onChoose={handleFillChoice}
              scaleChoices={scaleChoices}
              onScaleChoose={handleScaleChoice}
            />
          )}

          {file && stage === "ready" && (
            <AuditDashboard
              key={agentReport || profile?.dataset?.agentRan ? "agent" : "clean"}
              fileUrl={file.url}
              filename={file.filename}
              scope={agentReport || profile?.dataset?.agentRan ? "agent" : "clean"}
              onDuplicatesRemoved={(r) => {
                if (!r.removed) return;
                applyLive(r.after, (rows, nulls) =>
                  `Removed ${r.removed!.toLocaleString()} duplicate rows: rows ${signed(rows)}, null values ${signed(nulls)}`,
                );
              }}
            />
          )}


          {/* User-triggered, same reasoning as the cleaning agent above —
              costs several LLM calls, so it never runs automatically. */}
          {stage === "ready" && analysis.state === "idle" && (
            <div className="border border-accent/40 rounded-lg bg-panel p-5">
              <p className="font-mono text-base text-text mb-1">
                Let the model find what matters in this dataset on its own.
              </p>
              <p className="font-mono text-sm text-muted mb-4">
                Auto-Analyze reads the whole dataset, ranks the most impactful business
                insights, and builds up to 3 charts chosen specifically to make those
                insights visible at a glance. This calls the LLM several times and can take
                20&ndash;40s.
              </p>
              <button
                onClick={analysis.run}
                className="px-4 py-2 rounded-md bg-accent text-canvas font-mono text-base font-semibold"
              >
                Run Auto-Analyze
              </button>
            </div>
          )}
          {analysis.trouble && <LongJobTrouble trouble={analysis.trouble} onRun={analysis.run} />}
          {analysis.state === "running" && <LongJobProgress title="Auto-Analyze" progress={analysis.progress} onCancel={analysis.cancel} />}
          <FinishedBefore what="Auto-Analyze" at={analysis.finishedAt} />
          {analysis.report && file && (
            <AutoAnalyzeReport
              report={analysis.report}
              saved={
                analysis.report.saved?.id
                  ? { reportId: analysis.report.saved.id, followUps: analysis.report.followUps ?? [], redosUsed: analysis.report.redosUsed ?? {}, closed: false }
                  : undefined
              }
              fileUrl={file.url}
              filename={file.filename}
            />
          )}

          <QueryPanel disabled={stage !== "ready" || querying} onSubmit={(q) => void handleQuery(q)} suggestion={file.question} />

          {querying && (
            <p className="font-mono text-base text-accent animate-pulse">
              ▸ Executing in secure sandbox...
            </p>
          )}

          <SaveNote saved={result?.saved} />
          {result && (
            <ResultDisplay
              result={result}
              onWithoutRules={querying ? undefined : () => void handleQuery(asked, true)}
              notes={result.success && result.resultType !== "error" ? formatNoteItems(dataCheckCards, result.code, dataCheckColumns) : []}
            />
          )}
        </>
      )}
    </div>
  );
}
