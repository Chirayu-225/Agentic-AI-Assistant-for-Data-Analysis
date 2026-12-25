"use client";

import { useState } from "react";
import { Button } from "@/components/BiParts";
import { effectWords, type Choice, type CleaningAnswer, type CleaningItem, type CleaningPage, type CleaningStep } from "@/lib/cleaning";

type Chosen = Record<string, string>;
const SHOWN = 12; // cards. The rest is one click away

function Examples({ choice }: { choice: Choice }) {
  if (!choice.examples?.length) return null;
  return (
    <table className="mt-2 text-sm font-mono">
      <caption className="sr-only">Examples from the file</caption>
      <thead>
        <tr className="text-muted text-left">
          <th scope="col" className="pr-4 font-normal">Line</th>
          <th scope="col" className="pr-4 font-normal">In the file</th>
          <th scope="col" className="font-normal">Afterwards</th>
        </tr>
      </thead>
      <tbody>
        {choice.examples.map((e, i) => (
          <tr key={i}>
            <td className="pr-4 text-muted">{e.line}</td>
            <td className="pr-4 break-all">{e.before}</td>
            <td className="break-all">{choice.rows ? "set aside" : e.after || "blank"}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function Item({ item, chosen, onChoose, disabled }: { item: CleaningItem; chosen: string; onChoose: (key: string) => void; disabled: boolean }) {
  return (
    <fieldset disabled={disabled} className="border-t border-border/50 pt-3">
      <legend className="float-left w-full break-words text-base text-text">{item.words}</legend>
      <div className="clear-both flex flex-col gap-2 pt-2">
        {item.choices.map((c) => (
          <label key={c.key} className="flex gap-3 items-start text-base">
            <input type="radio" name={item.question} value={c.key} checked={chosen === c.key} onChange={() => onChoose(c.key)} className="mt-1.5" />
            <span className="min-w-0">
              <span className="break-words">{c.words}</span>
              {item.suggested === c.key && <span className="block text-sm text-warn">Suggested by AI, not checked</span>}
              {effectWords(c) && <span className="block text-sm text-muted break-words">{effectWords(c)}</span>}
              {(chosen === c.key || (item.rule === "spelling" && c.key !== "keep")) && <Examples choice={c} />}
            </span>
          </label>
        ))}
      </div>
    </fieldset>
  );
}

function Steps({ page, chosen, choose, disabled }: { page: CleaningPage; chosen: Chosen; choose: (s: CleaningStep, on: boolean) => void; disabled: boolean }) {
  const groups = page.steps ?? [];
  const n = groups.reduce((sum, g) => sum + g.items.filter((s) => s.on).length, 0);
  if (!groups.length) return null;
  return (
    <details>
      <summary className="cursor-pointer text-base">{n.toLocaleString("en-US")} automatic steps. Each has one reading, loses nothing and can be taken back</summary>
      <ul className="mt-2 flex flex-col gap-2 text-sm">
        {groups.flatMap((g) => g.items).map((s) => {
          const on = chosen[s.question] ? chosen[s.question] === "on" : s.on;
          return (
            <li key={s.question} className="flex gap-3 items-start">
              {s.fixed ? (
                <span className="w-4" />
              ) : (
                <input type="checkbox" checked={on} disabled={disabled} onChange={(e) => choose(s, e.target.checked)} aria-label={s.words} className="mt-1" />
              )}
              <span className={`min-w-0 break-words ${on ? "" : "line-through text-muted"}`}>
                {s.words}
                {s.count > 0 && <span className="text-muted"> ({s.count.toLocaleString("en-US")})</span>}
                {s.unread > 0 && <span className="text-muted"> {s.unread.toLocaleString("en-US")} could not be read and stay beside the column.</span>}
              </span>
            </li>
          );
        })}
      </ul>
    </details>
  );
}

function Versions({ page, disabled, onBack }: { page: CleaningPage; disabled: boolean; onBack: (version: number, instead: number) => void }) {
  const all = page.versions ?? [];
  const now = all.find((v) => v.now);
  if (!now || all.length < 2) return null;
  return (
    <details>
      <summary className="cursor-pointer text-base">{all.length} versions of this table. An earlier one can be used again</summary>
      <ul className="mt-2 flex flex-col gap-2 text-sm">
        {all.map((v) => (
          <li key={v.number} className="flex flex-wrap items-center gap-3">
            <span>
              Version {v.number}: {v.words}, {v.at.slice(0, 16).replace("T", " ")}
            </span>
            {v.now ? (
              <span className="text-muted">in use</span>
            ) : (
              <Button disabled={disabled} onClick={() => onBack(v.number, now.number)}>
                Use version {v.number}
              </Button>
            )}
          </li>
        ))}
      </ul>
    </details>
  );
}

function Help({ page, busy, onAsk }: { page: CleaningPage; busy: boolean; onAsk: () => void }) {
  const help = page.help;
  if (!help?.state || (help.state === "offer" && !page.you)) return null;
  const roles = help.roles.map((r) => `${r.column}: ${r.role}`);
  return (
    <div className="border border-border rounded-md px-4 py-3 text-base flex flex-col items-start gap-2">
      {help.state === "offer" && (
        <>
          <p>The AI can say which answers are likely. It decides nothing.</p>
          <p className="text-sm text-muted">It gets the names and types of the columns. At the privacy level Standard it also gets how values look, and the values of columns with few different ones, such as a city. It never gets rows or columns with personal data. This uses one of today&apos;s AI calls. For files with the same columns there is no second one.</p>
          <Button disabled={busy} onClick={onAsk}>
            Ask the AI once
          </Button>
        </>
      )}
      {help.state === "asking" && <p>The AI is being asked. Open this page again in a moment.</p>}
      {help.state === "failed" && <p>The AI did not answer. The questions are the same without it.</p>}
      {help.state === "done" && <p>The AI was asked once about files with these columns. What it said is marked, and nobody checked it.</p>}
      {roles.length > 0 && <p className="text-sm text-muted break-words">What it takes the columns for: {roles.join(" · ")}</p>}
    </div>
  );
}

/** The cards themselves. No choice is ticked in advance, and nothing is sent before Apply. */
export const notesWords = (n: number) => (n === 1 ? "1 note that needs no decision" : `${n} notes that need no decision`);

/** The words of the button. `old`: the cleaning in use is not the newest one, which can be taken without a choice. */
export const applyWords = (old: boolean, choices: number) =>
  !old ? `Apply ${choices || ""}`.trim() : choices ? `Use the new cleaning with ${choices} ${choices === 1 ? "choice" : "choices"}` : "Use the new cleaning";

export default function CleaningCards({ page, busy, onApply, onBack, onAsk }: { page: CleaningPage; busy: boolean; onAsk: () => void; onApply: (answers: CleaningAnswer[], agree: boolean) => void; onBack: (version: number, instead: number) => void }) {
  const [chosen, setChosen] = useState<Chosen>({});
  const [all, setAll] = useState(false);
  const cards = page.waiting ?? [];
  const answered = page.answered ?? [];
  const locked = busy || !page.you;
  const seen: Record<string, string> = {};
  for (const c of [...cards.flatMap((g) => g.items), ...answered, ...(page.steps ?? []).flatMap((g) => g.items)]) seen[c.question] = c.seen;
  const answers = Object.entries(chosen)
    .filter(([q]) => seen[q])
    .map(([question, choice]) => ({ question, choice, seen: seen[question] }));
  const choose = (question: string, key: string) => setChosen((now) => ({ ...now, [question]: key }));
  const chooseStep = (s: CleaningStep, on: boolean) =>
    setChosen((now) => {
      const next = { ...now };
      if (on === s.on) delete next[s.question];
      else next[s.question] = on ? "on" : "off";
      return next;
    });
  const old = !page.new;
  const others = page.compared;
  return (
    <form
      className="flex flex-col gap-5"
      onSubmit={(e) => {
        e.preventDefault();
        onApply(answers, old);
      }}
    >
      {!page.you && (
        <p role="status" className="text-base text-muted break-words">
          {page.who ? `${page.who} added this data and decides about its cleaning.` : "The person who added this data decides about its cleaning."} You can look at what waits.
        </p>
      )}
      {page.right && page.right.startsWith("owner") && <p className="text-sm text-muted">You decide as an owner of the workspace. That is recorded.</p>}
      {page.stopped && <p role="alert" className="border border-warn-border bg-warn-bg/20 rounded-md px-3 py-2 text-base break-words">{page.stopped} The version before stays in use.</p>}
      {old && others && (
        <div role="status" className="border border-warn-border bg-warn-bg/20 rounded-md px-3 py-2 text-base">
          <p>
            {others.damaged ? "The table that is used now was changed or damaged outside the app and cannot be read. Go back to an earlier version below, or start again from your file with the button. " : others.first ? "This file is over 50 MB and was used as it came until now, so figures can change. " : "The cleaning rules are new. "}
            {others.first || others.damaged ? "" : others.count === 0 ? "No figure changes." : `${others.count.toLocaleString("en-US")} ${others.count === 1 ? "thing changes" : "things change"}.`} {!others.damaged && "The table that is used now stays until you press the button below."}
          </p>
          {others.count > 0 && !others.damaged && !(others.first && others.rows[0] === others.rows[1]) && (
            <ul className="list-disc pl-5 text-sm text-muted">
              {others.rows[0] !== others.rows[1] && (
                <li>
                  {others.rows[1].toLocaleString("en-US")} rows, before {others.rows[0].toLocaleString("en-US")}
                </li>
              )}
              {others.columns.slice(0, 20).map((c) => (
                <li key={c.column} className="break-words">
                  {c.column} {c.words}
                </li>
              ))}
              {others.columns.length > 20 && <li>and {others.columns.length - 20} more</li>}
            </ul>
          )}
        </div>
      )}
      <Help page={page} busy={busy} onAsk={onAsk} />
      {cards.length === 0 && <p className="text-base text-muted">Nothing waits for a decision.</p>}
      {(all ? cards : cards.slice(0, SHOWN)).map((g, i) => {
        const keys = g.items[0].choices.map((c) => c.key);
        return (
          <section key={i} className="border border-border rounded-lg bg-panel p-4 flex flex-col gap-3">
            {g.items.length > 1 && (
              <div className="flex flex-wrap items-center gap-3">
                <p className="text-base">{g.items.length} times the same question</p>
                {!locked &&
                  keys.map((k) => (
                    <Button key={k} onClick={() => g.items.forEach((x) => choose(x.question, k))}>
                      All: {g.items[0].choices.find((c) => c.key === k)?.words}
                    </Button>
                  ))}
              </div>
            )}
            {g.items.map((x) => (
              <Item key={x.question} item={x} chosen={chosen[x.question] ?? ""} onChoose={(k) => choose(x.question, k)} disabled={locked} />
            ))}
          </section>
        );
      })}
      {!all && cards.length > SHOWN && (
        <Button onClick={() => setAll(true)}>
          Show {cards.length - SHOWN} more
        </Button>
      )}
      {(page.said ?? []).length > 0 && (
        <details>
          <summary className="cursor-pointer text-base">{notesWords((page.said ?? []).length)}</summary>
          <ul className="mt-2 list-disc pl-5 text-sm">
            {(page.said ?? []).map((f, i) => (
              <li key={i} className="break-words">
                {f.failed ? `A check could not run: ${f.rule}${f.column ? ` on ${f.column}` : ""}.` : f.words}
              </li>
            ))}
          </ul>
        </details>
      )}
      <Steps page={page} chosen={chosen} choose={chooseStep} disabled={locked} />
      {answered.length > 0 && (
        <details>
          <summary className="cursor-pointer text-base">{answered.length} decided before. A decision can be changed</summary>
          <div className="mt-3 flex flex-col gap-4">
            {answered.map((x) => (
              <Item key={x.question} item={x} chosen={chosen[x.question] ?? x.chosen} onChoose={(k) => choose(x.question, k)} disabled={locked} />
            ))}
          </div>
        </details>
      )}
      <Versions page={page} disabled={locked} onBack={onBack} />
      {page.you && (
        <div className="flex flex-wrap items-center gap-3">
          <Button type="submit" disabled={busy || (answers.length === 0 && !old)}>
            {busy ? "Applying..." : applyWords(old, answers.length)}
          </Button>
          <p className="text-sm text-muted">It is done again from the file you uploaded and computed twice. If the two differ, nothing changes.</p>
        </div>
      )}
    </form>
  );
}
