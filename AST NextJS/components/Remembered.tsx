"use client";

import { WorkspaceLink } from "@/components/OpenWorkspace";
import type { AnalyzeResponse } from "@/lib/pythonClient";

/** Which words, rules and notes of the workspace an answer used, and a way to ask without the rules. */
export default function Remembered({ found, onWithoutRules }: { found: AnalyzeResponse["remembered"]; onWithoutRules?: () => void }) {
  if (!found) return null;
  return (
    <div className="mt-4 border-t border-border pt-3 text-sm text-muted flex flex-col gap-2">
      <p className="break-words">
        {found.sentence}{" "}
        <WorkspaceLink href="/memory" className="text-accent hover:underline">
          What is remembered
        </WorkspaceLink>
      </p>
      {found.used.length > 0 && (
        <ul className="list-disc pl-5">
          {found.used.map((e) => (
            <li key={e.id} className="break-words">
              {e.text}
            </li>
          ))}
        </ul>
      )}
      {found.rules && onWithoutRules && (
        <button type="button" onClick={onWithoutRules} className="self-start font-mono text-sm text-accent hover:underline">
          Ask again without the rules
        </button>
      )}
    </div>
  );
}
