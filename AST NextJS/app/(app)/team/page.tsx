import PageFrame from "@/components/PageFrame";
import TeamPanel from "@/components/TeamPanel";
import { requirePageUser } from "@/lib/auth/session";

export default async function TeamPage() {
  if ("closed" in (await requirePageUser())) return null; // the layout says why
  return (
    <PageFrame title="TEAM">
      <TeamPanel />
    </PageFrame>
  );
}
