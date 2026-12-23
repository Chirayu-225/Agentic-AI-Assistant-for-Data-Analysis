import PageFrame from "@/components/PageFrame";
import ServicePanel from "@/components/ServicePanel";
import { requirePageUser } from "@/lib/auth/session";

export default async function ServicePage() {
  const who = await requirePageUser();
  if ("closed" in who) return null; // the layout says why
  return (
    <PageFrame title="SERVICE">
      {who.user.isAdmin ? <ServicePanel /> : <p className="text-text text-base">Only an administrator can see this page.</p>}
    </PageFrame>
  );
}
