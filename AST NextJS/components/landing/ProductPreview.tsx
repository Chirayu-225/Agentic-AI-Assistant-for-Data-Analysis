/**
 * A static picture of an answer, drawn in HTML and CSS. Everything in it is invented: it is not the user's data and
 * nothing here runs. The tag over it says "Example" so nobody takes it for a result.
 */
const SQL = [
  ["SELECT", " region, ", "SUM", "(amount) ", "AS", " revenue"],
  ["FROM", " orders"],
  ["GROUP BY", " region"],
  ["ORDER BY", " revenue ", "DESC"],
  ["LIMIT", " 3"],
];
const KEYWORDS = new Set(["SELECT", "SUM", "AS", "FROM", "GROUP BY", "ORDER BY", "DESC", "LIMIT"]);
const ROWS = [
  ["North", "48,200"],
  ["South", "39,750"],
  ["West", "31,400"],
];

export default function ProductPreview() {
  return (
    <figure aria-labelledby="preview-caption" className="m-0">
      <div className="rounded-xl border border-border bg-panel shadow-[0_24px_60px_-28px_rgb(var(--c-accent)/0.35)] overflow-hidden">
        <div className="flex items-center justify-between gap-3 border-b border-border bg-panel-2 px-4 py-2.5">
          <div className="flex items-center gap-1.5" aria-hidden>
            <span className="h-2.5 w-2.5 rounded-full bg-border" />
            <span className="h-2.5 w-2.5 rounded-full bg-border" />
            <span className="h-2.5 w-2.5 rounded-full bg-border" />
          </div>
          <span className="font-mono text-xs tracking-widest text-muted border border-border rounded px-2 py-0.5">EXAMPLE</span>
        </div>

        <div className="p-4 sm:p-6">
          <p className="font-mono text-xs tracking-widest text-muted mb-2">QUESTION</p>
          <p className="rounded-md border border-border bg-canvas px-4 py-3 font-mono text-sm sm:text-base text-text">
            <span className="text-accent" aria-hidden>&gt; </span>What are the top 3 regions by revenue?
          </p>

          <div className="mt-5 grid gap-5 lg:grid-cols-2">
            <div className="min-w-0">
              <p className="font-mono text-xs tracking-widest text-muted mb-2">HOW THIS WAS COMPUTED</p>
              <pre className="m-0 overflow-x-auto rounded-md border border-border bg-canvas px-4 py-3 font-mono text-[13px] leading-relaxed text-text">
                {SQL.map((line, i) => (
                  <code key={i} className="block whitespace-pre">
                    {line.map((part, j) => (
                      <span key={j} className={KEYWORDS.has(part.trim()) ? "text-finding font-semibold" : undefined}>{part}</span>
                    ))}
                  </code>
                ))}
              </pre>
            </div>

            <div className="min-w-0">
              <div className="flex flex-wrap items-center justify-between gap-2 mb-2">
                <p className="font-mono text-xs tracking-widest text-muted">RESULT</p>
                <span className="inline-flex items-center gap-1.5 rounded-md border border-accent/50 bg-accent/10 px-2 py-0.5 font-mono text-xs text-accent">
                  <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" aria-hidden focusable="false">
                    <path d="M20 6 9 17l-5-5" />
                  </svg>
                  CROSS-CHECKED
                </span>
              </div>
              <table className="w-full border-collapse overflow-hidden rounded-md border border-border text-sm">
                <thead>
                  <tr className="bg-panel-2 text-left font-mono text-xs tracking-widest text-muted">
                    <th scope="col" className="px-4 py-2 font-medium">REGION</th>
                    <th scope="col" className="px-4 py-2 text-right font-medium">REVENUE</th>
                  </tr>
                </thead>
                <tbody>
                  {ROWS.map(([region, revenue]) => (
                    <tr key={region} className="border-t border-border">
                      <td className="px-4 py-2 text-text">{region}</td>
                      <td className="px-4 py-2 text-right font-mono text-text">{revenue}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <p className="mt-3 text-sm text-muted">
                The same question was computed a second, separate way, and both results agree.
              </p>
            </div>
          </div>
        </div>
      </div>
      <figcaption id="preview-caption" className="mt-3 text-center font-mono text-xs text-muted">
        Example only. The question, the code and the numbers are invented sample values, not your data.
      </figcaption>
    </figure>
  );
}
