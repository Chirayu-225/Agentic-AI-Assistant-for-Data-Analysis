"use client";

import { useState } from "react";
import { OUTSIDE_CHOICES, type OutsideSwitch } from "@/lib/outside";

/** What AI programs outside of this app may get from the open workspace. Saved by itself, apart from the settings above it. */
export default function OutsideSwitchForm({ saved, mayChange, noAi, busy, onSave }: {
  saved: OutsideSwitch;
  mayChange: boolean;
  noAi: boolean;
  busy: boolean;
  onSave: (v: OutsideSwitch) => void;
}) {
  const [now, setNow] = useState(saved);
  const wider = OUTSIDE_CHOICES.findIndex((c) => c.value === now) > OUTSIDE_CHOICES.findIndex((c) => c.value === saved);
  return (
    <form
      className="flex flex-col gap-4 border-t border-border pt-6"
      onSubmit={(e) => {
        e.preventDefault();
        if (now !== saved && mayChange && !busy) onSave(now);
      }}
    >
      <p className="font-mono text-[13px] text-muted tracking-widest">AI PROGRAMS OUTSIDE OF THIS APP</p>
      <p className="text-text text-base">
        A member can connect an AI program of their own, such as Claude Desktop. It then asks this app for figures. What may such a program get from this workspace?
      </p>
      <fieldset disabled={!mayChange || busy} className="border border-border rounded-lg divide-y divide-border">
        <legend className="sr-only">What AI programs outside of this app may get</legend>
        {OUTSIDE_CHOICES.map((c) => (
          <label key={c.value} className="flex items-start gap-4 px-5 py-4">
            <input type="radio" name="outside" value={c.value} checked={now === c.value} onChange={() => setNow(c.value)} className="mt-1.5" />
            <span className="min-w-0">
              <span className="block font-mono text-base text-text">{c.label}</span>
              <span className="block text-text text-base">{c.about}</span>
            </span>
          </label>
        ))}
      </fieldset>
      <p className="text-muted text-sm">
        The level above counts here too: at Strict such a program gets only names, types and counts, at No AI nothing{noAi ? ". So it gets nothing now" : ""}. Results go to the AI program and to its provider. This app
        cannot call them back.
      </p>
      {wider && (
        <p role="note" className="border border-border rounded-lg p-4 text-text text-base">
          “Allow the AI for this file” will also count for these programs from now on. So everybody is asked again for each file with a lot of personal data.
        </p>
      )}
      {mayChange && (
        <button type="submit" disabled={now === saved || busy} className="self-start px-5 py-2 rounded-md bg-accent text-canvas font-mono text-sm font-semibold disabled:opacity-50">
          {busy ? "Saving..." : "Save this choice"}
        </button>
      )}
    </form>
  );
}
