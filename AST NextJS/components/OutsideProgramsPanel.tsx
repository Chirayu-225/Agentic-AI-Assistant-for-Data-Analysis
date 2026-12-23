"use client";

import { useEffect, useState } from "react";
import { useWorkspace, WorkspaceLink } from "@/components/OpenWorkspace";
import { ask } from "@/lib/ask";
import { DAYS, OUTSIDE_RIGHTS, type NewOutsideToken, type OutsidePrograms, type OutsideRight } from "@/lib/outside";
import { addCommand, settingsText, type Bridge } from "@/lib/outsideSettings";
import { plainError } from "@/lib/plainError";

const day = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", year: "numeric" });
const title = "font-mono text-[13px] text-muted tracking-widest";
const button = "px-4 py-2 rounded-md border border-border bg-canvas text-accent font-mono text-sm hover:bg-border transition-colors disabled:opacity-50";

/** The programs that have access now. */
export function ProgramList({ items, busy, onEnd }: { items: OutsidePrograms["items"]; busy: boolean; onEnd: (id: string) => void }) {
  if (!items.length) return <p className="text-muted text-base">No program has access.</p>;
  return (
    <ul className="border border-border rounded-lg divide-y divide-border">
      {items.map((p) => (
        <li key={p.id} className="flex flex-wrap items-center gap-x-6 gap-y-2 px-5 py-3">
          <span className="min-w-0 flex-1">
            <span className="block text-text text-base break-words">{p.name}</span>
            <span className="block text-muted text-sm break-words">
              {p.team ? `Team “${p.team}”` : "Personal workspace"} · may {p.rights.map((r) => OUTSIDE_RIGHTS.find((o) => o.value === r)?.short).join(", ")} · until {day.format(new Date(p.expiresAt))} ·{" "}
              {p.lastUsedAt ? `last used ${day.format(new Date(p.lastUsedAt))}` : "not used yet"}
            </span>
          </span>
          <button type="button" disabled={busy} onClick={() => onEnd(p.id)} className={button} aria-label={`End the access of ${p.name}`}>
            End access
          </button>
        </li>
      ))}
    </ul>
  );
}

/** Asks for a name, the rights and the days, and says first where results go. */
export function NewProgramForm({ found, workspace, busy, onMake }: { found: OutsidePrograms; workspace: string; busy: boolean; onMake: (name: string, rights: OutsideRight[], days: number) => void }) {
  const documents = found.outside === "figures_and_text" && found.level === "standard";
  const offered = OUTSIDE_RIGHTS.filter((r) => (r.value !== "compute" || (found.mayCompute && found.level === "standard")) && (r.value !== "documents" || documents));
  const [name, setName] = useState("");
  const [rights, setRights] = useState<OutsideRight[]>(offered.map((r) => r.value).filter((r) => r !== "documents"));
  const [days, setDays] = useState(30);
  if (found.outside === "off" || found.level === "no_ai") {
    return (
      <p className="text-text text-base">
        {found.level === "no_ai" ? `The privacy level of ${workspace} is No AI, so no program can be connected to it.` : `AI programs outside of this app are switched off for ${workspace}.`} An owner can change that on the{" "}
        <WorkspaceLink href="/privacy" className="text-accent underline">
          Privacy page
        </WorkspaceLink>
        .
      </p>
    );
  }
  return (
    <form
      className="flex flex-col gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        if (name.trim() && rights.length && !busy) onMake(name.trim(), rights, days);
      }}
    >
      <p className="text-text text-base">Connect a program to {workspace}. Results go to the AI program you choose and to its provider. This app cannot call them back.</p>
      <ul className="list-disc pl-5 text-muted text-sm flex flex-col gap-1">
        <li>The access token is kept as readable text in the settings of that program. Whoever can read those settings can use it until it ends.</li>
        <li>A file from somebody else can hold text that tries to give the AI orders. Do not connect a program that can also send messages or change files without asking you.</li>
      </ul>
      <label className="flex flex-col gap-2">
        <span className="text-text text-base">Name of the program</span>
        <input type="text" value={name} onChange={(e) => setName(e.target.value)} maxLength={60} placeholder="Claude Desktop" autoComplete="off" disabled={busy}
          className="w-full max-w-md rounded-md border border-border bg-canvas px-3 py-2 font-mono text-base text-text focus:outline-none focus:border-accent" />
      </label>
      <fieldset disabled={busy} className="flex flex-col gap-2">
        <legend className="text-text text-base mb-2">It may</legend>
        {offered.map((r) => (
          <label key={r.value} className="flex items-center gap-3 text-text text-base">
            <input type="checkbox" checked={rights.includes(r.value)} onChange={(e) => setRights((now) => (e.target.checked ? [...now, r.value] : now.filter((x) => x !== r.value)))} />
            {r.label}
          </label>
        ))}
      </fieldset>
      <label className="flex items-center gap-3 text-text text-base">
        The access ends after
        <select value={days} onChange={(e) => setDays(Number(e.target.value))} disabled={busy} className="rounded-md border border-border bg-canvas px-3 py-2 font-mono text-base text-text">
          {DAYS.filter((d) => d <= found.mostDays).map((d) => (
            <option key={d} value={d}>
              {d} days
            </option>
          ))}
        </select>
      </label>
      <button type="submit" disabled={!name.trim() || !rights.length || busy} className="self-start px-5 py-2 rounded-md bg-accent text-canvas font-mono text-sm font-semibold disabled:opacity-50">
        {busy ? "One moment..." : "Make an access token"}
      </button>
    </form>
  );
}

function Copied({ label, text }: { label: string; text: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="flex flex-col gap-2">
      <pre className="overflow-x-auto rounded-md border border-border bg-canvas p-3 font-mono text-sm text-text select-all">{text}</pre>
      <button type="button" onClick={() => navigator.clipboard.writeText(text).then(() => setCopied(true), () => setCopied(false))} className={`self-start ${button}`}>
        {copied ? "Copied" : label}
      </button>
    </div>
  );
}

/** What to put where, with the token in it. The full command is shown, because the AI program will start it. */
export function ConnectSteps({ token, bridge, webPort = "" }: { token: string; bridge: Bridge; webPort?: string }) {
  return (
    <div className="flex flex-col gap-4">
      {!bridge.installed && (
        <p role="alert" className="text-danger text-base">
          The connection program is not installed yet. The commands are in the README under “Outside AI programs”. Without it the steps below do not work.
        </p>
      )}
      <p className={title}>CLAUDE DESKTOP</p>
      <p className="text-text text-base">
        Open Settings, then Developer, then Edit Config. If the file is empty, paste this. If it already has “mcpServers”, add only the part inside it. Save, close Claude Desktop completely and start it again.
      </p>
      <Copied label="Copy the settings" text={settingsText(token, bridge, webPort)} />
      <p className={title}>CLAUDE CODE</p>
      <p className="text-text text-base">Run this once in PowerShell. PowerShell keeps what you type in its history, so the token stays there too.</p>
      <Copied label="Copy the command" text={addCommand(token, bridge, webPort)} />
      <p className="text-muted text-sm">Both start the same program from this folder. It connects only to this app on this computer. Compare the two paths with your own folder before you save.</p>
    </div>
  );
}

/** The new token, for this one time. */
export function TokenShown({ token, bridge, webPort, onDone }: { token: string; bridge: Bridge; webPort?: string; onDone: () => void }) {
  return (
    <div role="status" className="border border-accent/40 rounded-lg p-5 flex flex-col gap-3">
      <p className="text-text text-base">This is the access token. It is shown only now: copy it into the settings of the program before you close this.</p>
      <code className="font-mono text-sm text-accent break-all select-all">{token}</code>
      <div className="flex flex-wrap gap-3">
        <button type="button" onClick={() => navigator.clipboard.writeText(token)} className={button}>
          Copy
        </button>
        <button type="button" onClick={onDone} className={button}>
          I have copied it
        </button>
      </div>
      <ConnectSteps token={token} bridge={bridge} webPort={webPort} />
    </div>
  );
}

export default function OutsideProgramsPanel() {
  const { name, team } = useWorkspace();
  const [found, setFound] = useState<OutsidePrograms | null>(null);
  const [token, setToken] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function look() {
    const res = await ask("/api/outside-tokens", { cache: "no-store" });
    const data = (await res.json()) as OutsidePrograms;
    if (!res.ok || !data.success) throw new Error(data.error ?? "The list could not be loaded. Please try again.");
    setFound(data);
  }
  useEffect(() => {
    look().catch((err) => setProblem(plainError(err)));
  }, []);

  async function change(path: string, body: object) {
    setBusy(true);
    setProblem(null);
    try {
      const res = await ask(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      const data = (await res.json()) as NewOutsideToken;
      if (!res.ok || !data.success) throw new Error(data.error ?? "This did not work. Please try again.");
      if (data.token) setToken(data.token);
      await look();
    } catch (err) {
      setProblem(plainError(err));
    }
    setBusy(false);
  }

  return (
    <div className="border-t border-border pt-5 flex flex-col gap-4">
      <p className={title}>AI PROGRAMS WITH ACCESS</p>
      {problem && (
        <p role="alert" className="text-danger text-base">
          {problem}
        </p>
      )}
      {!found && !problem && <p className="font-mono text-base text-accent animate-pulse">▸ Loading...</p>}
      {found && <ProgramList items={found.items} busy={busy} onEnd={(id) => change("/api/outside-tokens/end", { id })} />}
      {token && found ? (
        <TokenShown token={token} bridge={found.bridge} webPort={window.location.port} onDone={() => setToken(null)} />
      ) : (
        found && <NewProgramForm key={found.items.length} found={found} workspace={team ? `the team “${name}”` : "your personal workspace"} busy={busy} onMake={(n, rights, days) => change("/api/outside-tokens", { name: n, rights, days })} />
      )}
    </div>
  );
}
