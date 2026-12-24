import MonitorHome from "@/components/MonitorHome";
import PageFrame from "@/components/PageFrame";
import { requirePageUser } from "@/lib/auth/session";

export default async function MonitorPage() {
  if ("closed" in (await requirePageUser())) return null; // the layout says why
  return (
    <PageFrame title="MONITOR">
      <MonitorHome />
    </PageFrame>
  );
}
