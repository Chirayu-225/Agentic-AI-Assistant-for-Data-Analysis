import { WorkspaceLink } from "@/components/OpenWorkspace";
import DeleteMyData from "@/components/DeleteMyData";
import OutsideProgramsPanel from "@/components/OutsideProgramsPanel";
import PageFrame from "@/components/PageFrame";
import SignOutEverywhere from "@/components/SignOutEverywhere";
import { requirePageUser } from "@/lib/auth/session";

const NAMES = { google: "Google", github: "GitHub" } as const;
const day = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", year: "numeric" });

export default async function AccountPage() {
  const who = await requirePageUser();
  if ("closed" in who) return null; // the layout says why
  const { email, providers, aiCalls, isAdmin } = who.user;
  return (
    <PageFrame title="ACCOUNT">
      <section className="border border-border rounded-lg bg-panel p-6 flex flex-col gap-5">
        <p className="text-text text-base">
          Signed in as <span className="font-mono text-accent">{email}</span>
        </p>
        <div>
          <p className="font-mono text-[13px] text-muted tracking-widest mb-2">SIGN-INS LINKED TO THIS ACCOUNT</p>
          <ul className="flex flex-col gap-1.5 font-mono text-sm">
            {providers.map((p) => (
              <li key={`${p.provider}-${p.linkedAt}`} className="text-text">
                <span className="text-accent">✓</span> {NAMES[p.provider]}
                <span className="text-muted">
                  {" "}
                  linked {day.format(new Date(p.linkedAt))}
                  {p.email && p.email !== email ? ` · ${p.email}` : ""}
                </span>
              </li>
            ))}
          </ul>
        </div>
        {aiCalls && (
          <div>
            <p className="text-text text-base">
              AI calls today: {aiCalls.limit === null ? aiCalls.used : `${aiCalls.used} of ${aiCalls.limit}`}
            </p>
            <p className="text-muted text-sm mt-1">The count starts again at 00:00 UTC (05:30 IST).</p>
          </div>
        )}
        <SignOutEverywhere />
        <div className="border-t border-border pt-5">
          <WorkspaceLink
            href="/activity"
            className="inline-block px-4 py-2 rounded-md border border-border bg-canvas text-accent font-mono text-sm hover:bg-border transition-colors"
          >
            My activity
          </WorkspaceLink>
          <p className="text-muted text-sm mt-2">What was done with this account, the newest first.</p>
        </div>
        {isAdmin && (
          <div>
            <WorkspaceLink
              href="/service"
              className="inline-block px-4 py-2 rounded-md border border-border bg-canvas text-accent font-mono text-sm hover:bg-border transition-colors"
            >
              Service
            </WorkspaceLink>
            <p className="text-muted text-sm mt-2">You are an administrator: how the whole service is doing, in totals.</p>
          </div>
        )}
        <OutsideProgramsPanel />
        <DeleteMyData />
      </section>
    </PageFrame>
  );
}
