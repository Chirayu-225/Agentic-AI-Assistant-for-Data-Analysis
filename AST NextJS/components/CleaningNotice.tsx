import type { OpenPoints } from "@/lib/openPoints";

/** What is still open in the cleaning of the data behind a figure, one line for each table. Amber when it touches the figure, else grey. */
export default function CleaningNotice({ found, since }: { found?: OpenPoints[] | null; since?: string }) {
  if ((!found || found.length === 0) && !since) return null;
  return (
    <div className="mt-3 flex flex-col gap-2 text-sm">
      {(found ?? []).map((n, i) => (
        <div key={i} role={n.strong ? "status" : undefined} className={n.strong ? "border border-warn-border bg-warn-bg/20 rounded-md px-3 py-2 text-text" : "text-muted"}>
          <p className="break-words">
            {n.strong && <span aria-hidden="true">⚠ </span>}
            {n.name && `${n.name}: `}
            {n.text}
          </p>
          {n.points.length > 0 && (
            <details>
              <summary className="cursor-pointer text-muted">What is open</summary>
              <ul className="list-disc pl-5 text-muted">
                {n.points.map((p, j) => (
                  <li key={j} className="break-words">
                    {p.text} ({p.count.toLocaleString("en-US")})
                  </li>
                ))}
              </ul>
            </details>
          )}
        </div>
      ))}
      {since && <p className="text-muted break-words">{since}</p>}
    </div>
  );
}
