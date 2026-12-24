import DashboardsHome from "@/components/DashboardsHome";
import PageFrame from "@/components/PageFrame";
import { requirePageUser } from "@/lib/auth/session";

export default async function DashboardsPage() {
  if ("closed" in (await requirePageUser())) return null; // the layout says why
  return (
    <PageFrame title="DASHBOARDS">
      <DashboardsHome />
    </PageFrame>
  );
}
