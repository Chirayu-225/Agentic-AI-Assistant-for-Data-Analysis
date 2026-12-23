"use client";

import { useCallback, useEffect, useState, type ReactNode } from "react";
import DeleteTeam from "@/components/DeleteTeam";
import { useWorkspace } from "@/components/OpenWorkspace";
import { ask } from "@/lib/ask";
import { plainError } from "@/lib/plainError";
import { ROLES, type OpenWorkspace, type Role, type TeamAnswer, type TeamChange } from "@/lib/teams";
import { inWorkspace } from "@/lib/workspaceAddress";

const day = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", year: "numeric" });
const small = "font-mono text-[13px] text-muted tracking-widest mb-2";
const field = "rounded-md border border-border bg-canvas px-3 py-2 font-mono text-base text-text placeholder:text-muted/60 focus:outline-none focus:border-accent";
const button = "px-4 py-2 rounded-md border border-border bg-canvas text-accent font-mono text-sm hover:bg-border transition-colors disabled:opacity-50";

export type Change = (what: TeamChange, body: Record<string, string>) => void;

function RoleSelect({ value, label, busy, onChange }: { value: Role; label: string; busy: boolean; onChange: (r: Role) => void }) {
  return (
    <select aria-label={label} value={value} disabled={busy} onChange={(e) => onChange(e.target.value as Role)} className={field}>
      {ROLES.map((r) => (
        <option key={r.role} value={r.role}>
          {r.label}
        </option>
      ))}
    </select>
  );
}

function TextForm({ label, action, placeholder, maxLength, first = "", busy, children, onDone }: {
  label: string;
  action: string;
  placeholder: string;
  maxLength: number;
  first?: string;
  busy: boolean;
  children?: ReactNode;
  onDone: (text: string) => void;
}) {
  const [text, setText] = useState(first);
  return (
    <form
      className="flex flex-wrap items-end gap-3"
      onSubmit={(e) => {
        e.preventDefault();
        if (text.trim() && !busy) onDone(text.trim());
      }}
    >
      <label className="flex flex-col gap-2 flex-1 basis-64 max-w-md">
        <span className="text-text text-base">{label}</span>
        <input type="text" value={text} onChange={(e) => setText(e.target.value)} maxLength={maxLength} placeholder={placeholder} className={field} />
      </label>
      {children}
      <button type="submit" disabled={busy || !text.trim()} className={button}>
        {action}
      </button>
    </form>
  );
}

/** The team itself, for a given answer of the backend. */
export function TeamView({ team, busy, onChange }: { team: OpenWorkspace; busy: boolean; onChange: Change }) {
  const owner = team.role === "owner";
  const [role, setRole] = useState<Role>("viewer");
  const [asking, setAsking] = useState<string | null>(null); // whose removal is being confirmed
  return (
    <div className="flex flex-col gap-8">
      <div>
        <p className={small}>MEMBERS</p>
        <ul className="border border-border rounded-lg divide-y divide-border">
          {team.members.map((m) => (
            <li key={m.id} className="flex flex-wrap items-center gap-x-6 gap-y-2 px-5 py-4">
              <p className="min-w-0 flex-1 basis-64 font-mono text-base text-text truncate" title={m.email}>
                {m.email}
                {m.you && <span className="text-muted"> (you)</span>}
              </p>
              <p className="font-mono text-sm text-muted">since {day.format(new Date(m.since))}</p>
              {owner ? (
                <RoleSelect value={m.role} label={`Role of ${m.email}`} busy={busy} onChange={(r) => onChange("role", { person: m.id, role: r })} />
              ) : (
                <p className="font-mono text-sm text-muted">{m.role}</p>
              )}
              {(owner || m.you) &&
                (asking === m.id ? (
                  <span className="flex flex-wrap items-center gap-3">
                    <span className="text-text text-sm">
                      {m.you ? "Leave this team? What you added stays in it." : "Remove from the team? What this person added stays in it."}
                    </span>
                    <button type="button" disabled={busy} onClick={() => onChange("remove", { person: m.id })} className={`${button} text-danger-soft`}>
                      {m.you ? "Leave" : "Remove"}
                    </button>
                    <button type="button" disabled={busy} onClick={() => setAsking(null)} className={button}>
                      Cancel
                    </button>
                  </span>
                ) : (
                  <button type="button" disabled={busy} onClick={() => setAsking(m.id)} aria-label={m.you ? "Leave this team" : `Remove ${m.email}`} className={`${button} text-danger-soft`}>
                    {m.you ? "Leave" : "Remove"}
                  </button>
                ))}
            </li>
          ))}
        </ul>
        <ul className="mt-3 text-muted text-sm">
          {ROLES.map((r) => (
            <li key={r.role}>
              {r.label}: {r.may}.
            </li>
          ))}
        </ul>
      </div>
      {owner && (
        <div className="flex flex-col gap-4">
          <p className={small}>INVITE SOMEBODY</p>
          <TextForm key={`invite-${team.invitations.length}`} label="Email address" action="Invite" placeholder="name@example.com" maxLength={320} busy={busy} onDone={(email) => onChange("invite", { email, role })}>
            <RoleSelect value={role} label="Role of the new member" busy={busy} onChange={setRole} />
          </TextForm>
          <p className="text-muted text-sm">
            No email is sent. Tell the person to sign in here with this address: the invitation is then shown to them. It ends after 14 days.
          </p>
          {team.invitations.length > 0 && (
            <ul className="border border-border rounded-lg divide-y divide-border">
              {team.invitations.map((i) => (
                <li key={i.id} className="flex flex-wrap items-center gap-x-6 gap-y-2 px-5 py-4">
                  <p className="min-w-0 flex-1 basis-64 font-mono text-base text-text truncate" title={i.email}>
                    {i.email}
                  </p>
                  <p className="font-mono text-sm text-muted">
                    {i.role}, open until {day.format(new Date(i.expiresAt))}
                  </p>
                  <button type="button" disabled={busy} onClick={() => onChange("withdraw", { id: i.id })} aria-label={`Withdraw the invitation to ${i.email}`} className={button}>
                    Withdraw
                  </button>
                </li>
              ))}
            </ul>
          )}
          <TextForm key={`name-${team.name}`} label="Name of the team" action="Rename" placeholder="Finance" maxLength={80} first={team.name} busy={busy} onDone={(name) => onChange("rename", { name })} />
          <DeleteTeam />
        </div>
      )}
    </div>
  );
}

export default function TeamPanel() {
  const { team: isTeam } = useWorkspace();
  const [team, setTeam] = useState<OpenWorkspace | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const look = useCallback(async () => {
    const res = await ask("/api/workspace", { cache: "no-store" });
    const data = (await res.json()) as OpenWorkspace;
    if (!res.ok || !data.success) throw new Error(data.error ?? "The team could not be loaded. Please try again.");
    setTeam(data);
  }, []);

  useEffect(() => {
    if (isTeam) look().catch((err) => setProblem(plainError(err)));
  }, [isTeam, look]);

  /** One change. `then` runs after it worked, with what the backend answered. */
  async function change(path: string, body: Record<string, string>, then: (a: TeamAnswer) => Promise<void> | void) {
    setBusy(true);
    setProblem(null);
    try {
      const res = await ask(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      const data = (await res.json()) as TeamAnswer;
      if (!res.ok || !data.success) throw new Error(data.error ?? "This did not work. Please try again.");
      await then(data);
    } catch (err) {
      setProblem(plainError(err));
    }
    setBusy(false);
  }

  function changeTeam(what: TeamChange, body: Record<string, string>) {
    const me = team?.members.find((m) => m.you)?.id;
    const mine = body.person === me && (what === "remove" || what === "role");
    change(`/api/workspace/${what}`, body, () => {
      if (mine && what === "remove") window.location.assign("/team");
      else if (mine || what === "rename") window.location.reload(); // the header shows the name, and the pages go by the role
      else return look();
    });
  }

  return (
    <div className="flex flex-col gap-8">
      {problem && (
        <p role="alert" className="border border-danger-border bg-danger-bg/30 rounded-lg p-4 text-danger-soft text-base">
          {problem}
        </p>
      )}
      {isTeam ? (
        <section className="border border-border rounded-lg bg-panel p-6">
          {team ? <TeamView team={team} busy={busy} onChange={changeTeam} /> : !problem && <p className="font-mono text-base text-accent animate-pulse">▸ Loading the team...</p>}
        </section>
      ) : (
        <p className="text-text text-base">This is your personal workspace. Only you can see it, and it cannot be shared.</p>
      )}
      <section className="border border-border rounded-lg bg-panel p-6">
        <p className={small}>CREATE A TEAM</p>
        <TextForm label="Name of the new team" action="Create" placeholder="Finance" maxLength={80} busy={busy}
          onDone={(name) => change("/api/workspaces", { name }, (a) => window.location.assign(inWorkspace(a.id ?? "", "/team")))} />
        <p className="text-muted text-sm mt-3">
          The members of a team see everything that is added to it, with the name of who added it. Your personal workspace stays as it is.
        </p>
      </section>
    </div>
  );
}
