import { WorkspaceLink } from "@/components/OpenWorkspace";
import ActivityList from "@/components/ActivityList";
import PageFrame from "@/components/PageFrame";
import { requirePageUser } from "@/lib/auth/session";

export default async function ActivityPage() {
  if ("closed" in (await requirePageUser())) return null; // the layout says why
  return (
    <PageFrame title="MY ACTIVITY">
      <WorkspaceLink href="/account" className="inline-block mb-6 font-mono text-sm text-muted hover:text-accent">
        ← Back to your account
      </WorkspaceLink>
      <ActivityList />
    </PageFrame>
  );
}
