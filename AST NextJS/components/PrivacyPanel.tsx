"use client";

import { useEffect, useState } from "react";
import OutsideSwitchForm from "@/components/OutsideSwitchForm";
import { useWorkspace } from "@/components/OpenWorkspace";
import { ask } from "@/lib/ask";
import { plainError } from "@/lib/plainError";
import { BACKUP_CHOICES, HIGH_RISK_CHOICES, LEVELS, type PrivacyAnswer, type PrivacyChoices } from "@/lib/privacy";

const small = "font-mono text-[13px] text-muted tracking-widest mb-2";

function Choice<T extends string>({ name, title, note, options, value, disabled, onChange }: {
  name: string;
  title: string;
  note?: string;
  options: { value: T; label: string }[];
  value: T;
  disabled: boolean;
  onChange: (v: T) => void;
}) {
  return (
    <fieldset disabled={disabled} className="flex flex-col gap-2">
      <legend className="text-text text-base mb-2">{title}</legend>
      {options.map((o) => (
        <label key={o.value} className="flex items-center gap-3 text-text text-base">
          <input type="radio" name={name} value={o.value} checked={value === o.value} onChange={() => onChange(o.value)} />
          {o.label}
        </label>
      ))}
      {note && <p className="text-muted text-sm">{note}</p>}
    </fieldset>
  );
}

/** The settings, for a given answer of the backend. */
export function PrivacyForm({ saved, workspace, busy, onSave }: { saved: PrivacyAnswer; workspace: string; busy: boolean; onSave: (c: PrivacyChoices) => void }) {
  const [now, setNow] = useState<PrivacyChoices>(saved);
  const changed = (["level", "backup", "highRisk", "viewersDownload"] as const).some((k) => now[k] !== saved[k]);
  const locked = !saved.mayChange || busy;
  const set = (some: Partial<PrivacyChoices>) => setNow((n) => ({ ...n, ...some }));
  return (
    <form
      className="flex flex-col gap-8"
      onSubmit={(e) => {
        e.preventDefault();
        if (changed && !locked) onSave(now);
      }}
    >
      {!saved.mayChange && <p className="text-muted text-base">Only an owner of {workspace} can change these settings.</p>}
      <fieldset disabled={locked}>
        <legend className={small}>WHAT GOES TO THE AI</legend>
        <div className="border border-border rounded-lg divide-y divide-border">
          {LEVELS.map((l) => (
            <label key={l.value} className="flex items-start gap-4 px-5 py-4">
              <input type="radio" name="level" value={l.value} checked={now.level === l.value} onChange={() => set({ level: l.value })} className="mt-1.5" />
              <span className="min-w-0">
                <span className="block font-mono text-base text-text">{l.label}</span>
                <span className="block text-text text-base">{l.about}</span>
                <span className="block text-muted text-sm mt-1">{l.off}</span>
              </span>
            </label>
          ))}
        </div>
      </fieldset>
      {now.level === "standard" && (
        <>
          <Choice name="highRisk" title="Files whose report says that they hold a lot of personal data (high)" options={HIGH_RISK_CHOICES} value={now.highRisk} disabled={locked} onChange={(highRisk) => set({ highRisk })} />
          <Choice name="backup" title="May the backup AI provider be used when the main one does not answer?" options={BACKUP_CHOICES} value={now.backup} disabled={locked}
            note={saved.backupConfigured ? undefined : "No backup provider is set up at the moment."} onChange={(backup) => set({ backup })} />
        </>
      )}
      {now.level === "strict" && (
        <Choice name="highRisk" title="Files whose report says that they hold a lot of personal data (high)" options={HIGH_RISK_CHOICES} value={now.highRisk} disabled={locked}
          note="The backup provider is never used at this level." onChange={(highRisk) => set({ highRisk })} />
      )}
      {saved.team && (
        <label className="flex items-center gap-3 text-text text-base">
          <input type="checkbox" checked={now.viewersDownload} disabled={locked} onChange={(e) => set({ viewersDownload: e.target.checked })} />
          Viewers may download results
        </label>
      )}
      <p className="text-muted text-sm">
        A change counts from the next AI step on, also for work that is already waiting. It cannot take back what was sent before. Every
        change and every text that is sent is listed under My activity of the person it was for, without the text itself.
      </p>
      {saved.mayChange && (
        <button type="submit" disabled={!changed || busy} className="self-start px-5 py-2 rounded-md bg-accent text-canvas font-mono text-sm font-semibold disabled:opacity-50">
          {busy ? "Saving..." : "Save"}
        </button>
      )}
    </form>
  );
}

export default function PrivacyPanel() {
  const { name, team } = useWorkspace();
  const [saved, setSaved] = useState<PrivacyAnswer | null>(null);
  const [message, setMessage] = useState<{ bad: boolean; text: string } | null>(null);
  const [busy, setBusy] = useState(false);

  async function look() {
    const res = await ask("/api/privacy", { cache: "no-store" });
    const data = (await res.json()) as PrivacyAnswer;
    if (!res.ok || !data.success) throw new Error(data.error ?? "The privacy settings could not be loaded. Please try again.");
    setSaved(data);
  }
  useEffect(() => {
    look().catch((err) => setMessage({ bad: true, text: plainError(err) }));
  }, []);

  async function save(path: string, body: object) {
    setBusy(true);
    setMessage(null);
    try {
      const res = await ask(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      const data = (await res.json()) as { success: boolean; error?: string };
      if (!res.ok || !data.success) throw new Error(data.error ?? "This did not work. Please try again.");
      await look();
      setMessage({ bad: false, text: "Saved. It counts from the next AI step on." });
    } catch (err) {
      setMessage({ bad: true, text: plainError(err) });
    }
    setBusy(false);
  }

  return (
    <section className="border border-border rounded-lg bg-panel p-6 flex flex-col gap-6">
      <p className="text-text text-base">
        These settings are for {team ? `the team “${name}” and everybody in it` : "your personal workspace"}. The answers themselves are calculated on this
        computer; the AI only helps to turn a question into a calculation and to write texts.
      </p>
      {message && (
        <p role={message.bad ? "alert" : "status"} className={`border rounded-lg p-4 text-base ${message.bad ? "border-danger-border bg-danger-bg/30 text-danger-soft" : "border-border text-accent"}`}>
          {message.text}
        </p>
      )}
      {saved ? (
        <>
          <PrivacyForm key={JSON.stringify(saved)} saved={saved} workspace={team ? name : "this workspace"} busy={busy}
            onSave={({ level, backup, highRisk, viewersDownload }) => save("/api/privacy", { level, backup, highRisk, viewersDownload })} />
          <OutsideSwitchForm key={saved.outside} saved={saved.outside} mayChange={saved.mayChange} noAi={saved.level === "no_ai"} busy={busy} onSave={(outside) => save("/api/privacy/outside", { outside })} />
        </>
      ) : (
        !message && <p className="font-mono text-base text-accent animate-pulse">▸ Loading the settings...</p>
      )}
    </section>
  );
}
