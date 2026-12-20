import type { ReactNode } from "react";
import Badge from "@/components/Badge";
import ThemeToggle from "@/components/ThemeToggle";
import ProductPreview from "@/components/landing/ProductPreview";

const FOCUS = "focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent";
const WRAP = "mx-auto w-full max-w-6xl px-4 sm:px-8";

export function Wordmark({ className = "" }: { className?: string }) {
  return (
    <span className={`font-bold tracking-tight ${className}`}>
      ANALYST<span className="text-accent">_</span>ASSISTANT
    </span>
  );
}

const FEATURES = [
  {
    title: "Spreadsheet analysis",
    beta: false,
    text: "Ask about a CSV or Excel file in plain English. Totals, breakdowns, rankings, filters and charts are computed by code run on your file, and that code is shown.",
  },
  {
    title: "Documents",
    beta: true,
    text: "Ask questions about PDF, Word and text files, with answers that point to the passages they came from. Beta: these answers are not cross-checked.",
  },
  {
    title: "Join datasets",
    beta: true,
    text: "Combine two files on a shared column and see how well they match before you rely on the result. Beta: these answers are not cross-checked.",
  },
];

const STEPS = [
  { n: "01", title: "Ask in plain English", text: "Type a question about your file the way you would ask a colleague." },
  {
    n: "02",
    title: "The code or SQL that ran is shown",
    text: "Open “How this was computed” on a calculated answer to read exactly what ran.",
  },
  {
    n: "03",
    title: "The result is cross-checked",
    text: "Where a second, separate computation can be run, the answer says whether both agree. Documents and Join Datasets are not cross-checked.",
  },
];

/** The signed-out page. `children` is the sign-in card. */
export default function Landing({ children }: { children: ReactNode }) {
  return (
    <div className="landing min-h-screen flex flex-col">
      <header className="border-b border-border/60">
        <div className={`${WRAP} flex items-center justify-between gap-3 py-4`}>
          <Wordmark className="text-sm sm:text-lg whitespace-nowrap" />
          <nav aria-label="Page" className="flex shrink-0 items-center gap-2 sm:gap-3 whitespace-nowrap">
            <a
              href="#sign-in"
              className={`inline-flex items-center px-3 py-1.5 rounded-md border border-accent/60 bg-accent/10 font-mono text-sm text-accent
                          hover:bg-accent/20 transition-colors ${FOCUS}`}
            >
              Sign in
            </a>
            <ThemeToggle />
          </nav>
        </div>
      </header>

      <main className="flex-1">
        <section
          className="border-b border-border/60"
          style={{ backgroundImage: "radial-gradient(52rem 26rem at 85% -8%, rgb(var(--c-accent) / 0.12), transparent 65%)" }}
        >
          <div className={`${WRAP} grid items-center gap-10 lg:gap-14 py-12 sm:py-16 lg:py-24 lg:grid-cols-[minmax(0,1.15fr)_minmax(0,0.85fr)]`}>
            <div className="landing-fade">
              <p className="font-mono text-sm text-accent tracking-widest mb-4">// FOR FINANCE &amp; OPERATIONS ANALYSTS</p>
              <h1 className="text-4xl sm:text-5xl lg:text-6xl font-bold tracking-tight leading-[1.08]">
                Numbers computed from your data, with the work <span className="text-accent">shown</span>.
              </h1>
              <p className="mt-5 max-w-xl text-lg text-muted leading-relaxed">
                Ask a question about a spreadsheet in plain English. Analyst Assistant runs code on your file and shows you the
                SQL or code that ran. Documents and Join Datasets are beta, and their answers are not cross-checked.
              </p>
              <ul className="mt-7 flex flex-wrap gap-3 list-none p-0 m-0">
                {["SPREADSHEET NUMBERS COMPUTED", "SPREADSHEET CODE SHOWN", "PERSONAL COLUMNS WITHHELD FROM THE AI"].map((label) => (
                  <li key={label}>
                    <Badge label={label} />
                  </li>
                ))}
              </ul>
            </div>
            <div className="landing-fade justify-self-center lg:justify-self-end w-full max-w-md">{children}</div>
          </div>
        </section>

        <section aria-labelledby="example-title" className={`${WRAP} py-14 sm:py-20`}>
          <p className="font-mono text-sm text-accent tracking-widest mb-2">// SEE AN ANSWER</p>
          <h2 id="example-title" className="text-2xl sm:text-3xl font-bold tracking-tight mb-8">
            A question, the code that answered it, and the result
          </h2>
          <ProductPreview />
        </section>

        <section aria-labelledby="features-title" className="border-y border-border/60 bg-panel/40">
          <div className={`${WRAP} py-14 sm:py-20`}>
            <p className="font-mono text-sm text-accent tracking-widest mb-2">// WHAT IT DOES</p>
            <h2 id="features-title" className="text-2xl sm:text-3xl font-bold tracking-tight mb-8">
              Three ways to work with your files
            </h2>
            <ul className="grid gap-5 md:grid-cols-3 list-none p-0 m-0">
              {FEATURES.map((f) => (
                <li key={f.title} className="rounded-lg border border-border bg-panel p-6 transition-colors hover:border-accent/50">
                  <h3 className="flex flex-wrap items-center gap-2 text-lg font-semibold tracking-tight mb-2">
                    {f.title}
                    {f.beta && (
                      <span className="font-mono text-xs tracking-widest border border-border rounded px-1.5 py-px text-muted">BETA</span>
                    )}
                  </h3>
                  <p className="text-muted text-base leading-relaxed">{f.text}</p>
                </li>
              ))}
            </ul>
          </div>
        </section>

        <section aria-labelledby="steps-title" className={`${WRAP} py-14 sm:py-20`}>
          <p className="font-mono text-sm text-accent tracking-widest mb-2">// VERIFY</p>
          <h2 id="steps-title" className="text-2xl sm:text-3xl font-bold tracking-tight mb-8">
            How a number is checked
          </h2>
          <ol className="grid list-none p-0 m-0 rounded-lg border border-border bg-panel divide-y md:divide-y-0 md:divide-x divide-border md:grid-cols-3">
            {STEPS.map((s) => (
              <li key={s.n} className="p-6">
                <p className="font-mono text-3xl font-bold text-accent mb-3" aria-hidden>{s.n}</p>
                <h3 className="text-lg font-semibold tracking-tight mb-2">
                  <span className="sr-only">Step {Number(s.n)}: </span>
                  {s.title}
                </h3>
                <p className="text-muted text-base leading-relaxed">{s.text}</p>
              </li>
            ))}
          </ol>
        </section>
      </main>

      <footer className="border-t border-border/60">
        <div className={`${WRAP} flex flex-col gap-1 sm:flex-row sm:items-center sm:justify-between py-6 font-mono text-sm text-muted`}>
          <p className="m-0">
            <Wordmark className="text-text" /> · v1.0
          </p>
          <p className="m-0">Runs locally on your own computer.</p>
        </div>
      </footer>
    </div>
  );
}
